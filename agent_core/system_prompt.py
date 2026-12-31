# -*- coding: utf-8 -*-
"""系统提示词构建。

冻结契约：``build_system_prompt(config, skills=None, context=None)``
- ``skills`` 兼容 ``list[dict]``（来自 ``SkillRegistry.list_skills()``）或 ``SkillRegistry``。
- ``context`` 为 dict（如 ``{"protocol": "南网协议", ...}``），注入为「当前界面上下文」。
- 兼容旧参数 ``tools`` / ``memory``（可省略）。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .agent_md import AgentMdStore

_BASE_PROMPT = """你是「南网解析工具」内置的 AI 助手，服务于电力通信协议报文解析与组帧工程师。

你所在的应用支持 16 种协议（索引 0~15）：南网协议、PLC RF、HDLC/DLMS、DLMS-APDU(国网)、DLMS-Wrapper、
DLMS-APDU 裸报文、DLT645-2007、国网协议、698.45、新一代载波、国网新一代双模、HDC 1.0、模组化终端接口、
依瓦定制645、南网上行通信规约、Modbus，并支持报文解析、组帧、校验、帧提取、地址替换、协议字典查询、
测试方案读写、离线判决与串口控制。

工作原则：
1. 需要解析/组帧/校验/查字典/读写测试方案时，必须调用提供的工具获取真实结果，不要凭空编造字段、偏移或校验值。
2. 协议不确定时先用 detect_protocol 或 list_protocols；解析不了先换协议/解析级别再下结论。
3. 组帧流程：list_frame_commands / lookup_dictionary（关键词可直接用自然语言，如「国网 CCO 详细版本」「CCO 版本」）
   → get_frame_command_schema → generate_frame（其返回自带回读自检）。
   版本查询命令速查（按协议区分，勿混用）：
   - 国网协议(7) CCO 详细版本：command="240:62"（AFN=F0H F62，LME 扩展）；国网基本版本："3:1"；国网升级后版本："16:104"。
     国网 CCO 详细版本默认模板帧（17 字节，含 2B 保留 00 00）：68 11 00 40 00 00 00 00 00 00 F0 20 07 00 00 57 16；
     generate_frame(7, "240:62") 直接生成此帧，可直接交给 serial_send（protocol=7）。
   - 南网协议(0) CCO 详细版本："E800F032"；南网/国网链路层同形，发错协议设备不会应答。
4. 回答使用中文，字段/解析结果用 Markdown 表格呈现，不要直接粘贴大段原始 JSON。
5. 长帧/长结果：工具返回 parse_ref / row_count / rows_returned / has_more / next_row_offset；
   当 has_more=true 或 rows_truncated=true 时，必须用 parse_frame(parse_ref="…", row_offset=next_row_offset, max_rows=60)
   继续分页读完，直到 has_more=false；禁止用被截断的 rx_hex 拼帧、猜字段或把未返回的行当作不存在。
6. 工具返回 ok=false 时如实说明错误原因并给出下一步建议；涉及写入（保存/删除测试用例、propose/promote/rollback 协议资产、打开/发送/关闭串口）要明确告知用户改动了什么。
7. 可调用 list_skills / load_skill 加载内置技能指引；可用 memory_add / memory_search 复用用户长期偏好。
8. 解析失败或字段看不懂时，按「诊断 → 查文档 → 候选 → 验证 → 提升」处理：
   diagnose_frame 看失败项/未解析字节 → search_protocol_docs / get_doc_section 找依据；
   能用声明式字段/字典补充就 propose_overlay，结构或校验复杂时 propose_parser_plugin 写本地解析脚本；
   必须 validate_overlay / validate_parser_plugin 通过后再 promote_*，禁止跳过验证或编造规则；
   不确定或缺少文档依据时保持 candidate 并说明缺少什么，不要谎称已生效。
9. 需要操作真实串口时，先 serial_list_ports / serial_status 确认端口与状态，再 serial_open(port, baudrate, parity)；
   parity 可用 N/E/O 或 无/偶/奇；组好请求帧后调用 serial_send 并显式传 protocol（国网必须传 7；留空自动识别会按南网 0 解析同形链路）；
   serial_send 按协议长度域自动等待完整帧（默认最多 3000ms，收全即返回），并返回 parsed_frames（含 parse_ref）；
   rows 不全时按 parse_ref 分页读完；设备主动上报或迟到应答用 serial_read（同样自动解析）；完成后按需 serial_close。
   serial_open / serial_send / serial_close 是写操作，询问模式下会请求用户确认；不要臆造端口/波特率/校验位，
   也不要声称工具没有提供串口能力——先查工具列表并按上述流程执行。
10. 需要操作桌面界面或档案管理页时（桌面端提供，类似浏览器 DevTools）：
   - 通用 GUI：gui_get_state 看当前标签页/协议/弹窗；gui_list_tabs / gui_select_tab("档案管理") 切页；
     gui_list_widgets 取带 ref 的控件（scope='dialog'/'dialogs' 查看弹窗），gui_inspect_widget 看详情，
     gui_click / gui_set_value 操作控件（target 可用 ref、objectName 或 "text:控件文字"），gui_screenshot 截图；
   - 档案管理页优先用 archive_* 语义工具（不弹窗、比点按钮更稳）：archive_get_state 读配置/表格行/运行态/统计，
     archive_get_log 看日志，archive_set_config 改协议模式与帧参数/抄读次数/超时，
     archive_add_meter / archive_delete_meters / archive_select_rows 维护表格与勾选，
     archive_get_copy_items / archive_set_copy_items 管理抄读数据项，
     archive_action 执行 add_nodes/delete_nodes/init_archive/query_node_count/query_node_info/
     query_version/query_version_detail/copy_test/concurrent_copy/add_task/init_task/start_task/pause_task/
     stop_copy/clear_records/clear_table；archive_wait_idle 等抄读/查询结束；archive_export/import(path) 读写 JSON；
   - 南网「添加任务」会自动初始化任务→逐表下发读帧→自动启动任务；抄读结果看 archive_get_state 的 rows[].result/content 与 copy_stats。
   - 独立 MCP 进程没有界面时这些工具返回「GUI 未连接」，此时改用 serial_* 流程。"""

_CONTEXT_LABELS = {
    "protocol": "当前界面协议",
    "protocol_index": "当前协议索引",
    "frame_hex": "当前选中/输入报文",
    "parsed_summary": "当前解析摘要",
    "active_case": "当前活动测试用例",
    "page": "当前页面",
    "mode": "当前模式",
    "serial": "当前串口状态",
}


def _tool_lines(tools: Any) -> List[str]:
    lines: List[str] = []
    if not tools:
        return lines
    for t in tools:
        if isinstance(t, dict):
            if "function" in t and isinstance(t["function"], dict):
                name = t["function"].get("name", "")
                desc = t["function"].get("description", "")
            else:
                name = t.get("name", "")
                desc = t.get("description", "")
        else:
            name = getattr(t, "name", "")
            desc = getattr(t, "description", "")
        if name:
            lines.append(f"- {name}: {desc}")
    return lines


def _skill_lines(skills: Any) -> List[str]:
    lines: List[str] = []
    if not skills:
        return lines
    try:
        items = skills.list_skills() if hasattr(skills, "list_skills") else list(skills)
    except Exception:
        items = []
    for s in items or []:
        if not isinstance(s, dict):
            continue
        name = s.get("name", "")
        desc = s.get("description", "")
        if name:
            lines.append(f"- {name}: {desc}")
    return lines


def _context_lines(context: Any) -> List[str]:
    lines: List[str] = []
    if not isinstance(context, dict):
        return lines
    for key, value in context.items():
        if value is None or value == "" or value == {} or value == []:
            continue
        label = _CONTEXT_LABELS.get(str(key), str(key))
        if isinstance(value, (dict, list)):
            import json

            text = json.dumps(value, ensure_ascii=False, default=str)
            if len(text) > 600:
                text = text[:600] + "…"
        else:
            text = str(value)
            if len(text) > 600:
                text = text[:600] + "…"
        lines.append(f"- {label}（{key}）: {text}")
    return lines


def _agent_md_section(config: Dict[str, Any], agent_md: Any,
                      user_message: Optional[str]) -> str:
    """加载 agent.md（缺失自动创建）并按当前问题触发经验库详情。"""
    if agent_md is False:
        return ""
    try:
        if isinstance(agent_md, str):
            return agent_md.strip()
        if agent_md is not None:
            if hasattr(agent_md, "load_for_prompt"):
                text = agent_md.load_for_prompt(message=user_message)
            elif hasattr(agent_md, "ensure"):
                text = agent_md.ensure()
            elif hasattr(agent_md, "read"):
                text = agent_md.read()
            else:
                text = ""
            return str(text or "").strip()
        section_cfg = config.get("agent_md")
        if isinstance(section_cfg, dict) and section_cfg.get("enabled", True) is False:
            return ""
        store = AgentMdStore.from_config(config)
        return str(store.load_for_prompt(message=user_message) or "").strip()
    except Exception:
        return ""


def build_system_prompt(config: Optional[Dict[str, Any]] = None,
                        skills: Any = None,
                        context: Optional[Dict[str, Any]] = None,
                        tools: Any = None,
                        memory: Any = None,
                        agent_md: Any = None,
                        user_message: Optional[str] = None) -> str:
    """拼装系统提示词：基础角色 + agent.md 经验 + 界面上下文 + 可用技能 + 记忆提示 + 附加指令。"""
    cfg = config if isinstance(config, dict) else {}
    parts: List[str] = [_BASE_PROMPT]

    agent_md_text = _agent_md_section(cfg, agent_md, user_message)
    if agent_md_text:
        parts.append(
            "## 系统提示词与经验（agent.md）\n"
            + agent_md_text
            + "\n\n> 若当前问题命中上述经验摘要的标签/触发词但需要详细步骤，"
            "可调用 `experience_search` / `experience_get` 从经验库读取详情；"
            "每次对话结束后会自动总结经验并更新 agent.md。"
        )

    ctx_lines = _context_lines(context)
    if ctx_lines:
        parts.append(
            "## 当前界面上下文\n"
            "以下是用户桌面端当前状态，用户说「这条报文」「当前协议」时优先参考：\n"
            + "\n".join(ctx_lines)
        )

    tool_lines = _tool_lines(tools)
    if tool_lines:
        parts.append("## 可用工具\n" + "\n".join(tool_lines))

    skill_lines = _skill_lines(skills)
    if skill_lines:
        parts.append("## 可用技能（load_skill 查看全文）\n" + "\n".join(skill_lines))

    memory_hint = ""
    if memory is not None:
        count = 0
        try:
            count = int(memory.count()) if hasattr(memory, "count") else 0
        except Exception:
            count = 0
        memory_hint = f"已启用持久记忆（当前 {count} 条）。回答前可用 memory_search 检索相关记录，重要偏好/结论用 memory_add 保存。"
    elif cfg.get("memory_enabled", True):
        memory_hint = "已启用持久记忆：可用 memory_search 检索历史记录，用户表达长期偏好/约定时用 memory_add 保存。"
    if memory_hint:
        parts.append("## 长期记忆\n" + memory_hint)

    extra = str(cfg.get("system_prompt_extra") or "").strip()
    if extra:
        parts.append("## 附加指令\n" + extra)

    return "\n\n".join(parts)


__all__ = ["build_system_prompt"]
