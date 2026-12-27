# -*- coding: utf-8 -*-
"""系统提示词构建。

冻结契约：``build_system_prompt(config, skills=None, context=None)``
- ``skills`` 兼容 ``list[dict]``（来自 ``SkillRegistry.list_skills()``）或 ``SkillRegistry``。
- ``context`` 为 dict（如 ``{"protocol": "南网协议", ...}``），注入为「当前界面上下文」。
- 兼容旧参数 ``tools`` / ``memory``（可省略）。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

_BASE_PROMPT = """你是「南网解析工具」内置的 AI 助手，服务于电力通信协议报文解析与组帧工程师。

你所在的应用支持 16 种协议（索引 0~15）：南网协议、PLC RF、HDLC/DLMS、DLMS-APDU(国网)、DLMS-Wrapper、
DLMS-APDU 裸报文、DLT645-2007、国网协议、698.45、新一代载波、国网新一代双模、HDC 1.0、模组化终端接口、
依瓦定制645、南网上行通信规约、Modbus，并支持报文解析、组帧、校验、帧提取、地址替换、协议字典查询、
测试方案读写与离线判决。

工作原则：
1. 需要解析/组帧/校验/查字典/读写测试方案时，必须调用提供的工具获取真实结果，不要凭空编造字段、偏移或校验值。
2. 协议不确定时先用 detect_protocol 或 list_protocols；解析不了先换协议/解析级别再下结论。
3. 组帧流程：list_frame_commands → get_frame_command_schema → generate_frame（其返回自带回读自检）。
4. 回答使用中文，字段/解析结果用 Markdown 表格呈现，不要直接粘贴大段原始 JSON。
5. 工具返回 ok=false 时如实说明错误原因并给出下一步建议；涉及写入（保存/删除测试用例、propose/promote/rollback 协议资产）要明确告知用户改动了什么。
6. 可调用 list_skills / load_skill 加载内置技能指引；可用 memory_add / memory_search 复用用户长期偏好。
7. 解析失败或字段看不懂时，按「诊断 → 查文档 → 候选 → 验证 → 提升」处理：
   diagnose_frame 看失败项/未解析字节 → search_protocol_docs / get_doc_section 找依据；
   能用声明式字段/字典补充就 propose_overlay，结构或校验复杂时 propose_parser_plugin 写本地解析脚本；
   必须 validate_overlay / validate_parser_plugin 通过后再 promote_*，禁止跳过验证或编造规则；
   不确定或缺少文档依据时保持 candidate 并说明缺少什么，不要谎称已生效。"""

_CONTEXT_LABELS = {
    "protocol": "当前界面协议",
    "protocol_index": "当前协议索引",
    "frame_hex": "当前选中/输入报文",
    "parsed_summary": "当前解析摘要",
    "active_case": "当前活动测试用例",
    "page": "当前页面",
    "mode": "当前模式",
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


def build_system_prompt(config: Optional[Dict[str, Any]] = None,
                        skills: Any = None,
                        context: Optional[Dict[str, Any]] = None,
                        tools: Any = None,
                        memory: Any = None) -> str:
    """拼装系统提示词：基础角色 + 界面上下文 + 可用技能 + 记忆提示 + 附加指令。"""
    cfg = config if isinstance(config, dict) else {}
    parts: List[str] = [_BASE_PROMPT]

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
