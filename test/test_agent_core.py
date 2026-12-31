# -*- coding: utf-8 -*-
"""agent_core 回归测试（独立脚本）。

覆盖：
  [1] 公开导出 + 导入卫生（不拖入 PySide6 / fastmcp / mcp_server）
  [2] Agent 配置：默认值 / 部分合并 / 未知键 / 原子写 / 损坏容错
  [3] 模型 Profile：active 标记 / 回退第一个 / 空 / 不修改配置文件
  [4] MemoryStore：增删查、中文检索、持久化、损坏容错、默认路径沙箱
  [5] SkillRegistry：frontmatter 解析、回退规则、目录优先级去重、get/reload、内置技能
  [6] 工具：33 MCP + 6 Agent、schema、writes 标记、真实解析/组帧/校验/方案/串口、错误兜底
  [7] build_system_prompt
  [8] LLMClient（mock 网络）：URL 规范化、tool_calls 归一化、HTTP 错误
  [9] AgentSession（fake client）：工具循环、事件序列、审批拒绝、最大轮数、会话保存
  [10] SessionStore

运行: python test/test_agent_core.py
"""

import sys

import _path_setup  # noqa: E402,F401 —— 路径引导

import copy  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import urllib.error  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

import agent_core as AC  # noqa: E402
from agent_core import config as AC_CONFIG  # noqa: E402
from agent_core import llm_client as AC_LLM  # noqa: E402
from agent_core import session as AC_SESSION  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


SOUTH_FRAME = "68 0E 00 00 00 00 01 00 01 E8 00 05 EF 16"
PROFILE = {"name": "P", "provider": "自定义", "endpoint": "https://x/v1",
           "api_key": "k", "model": "m", "active": True}


class _Sandbox:
    """重定向 app_paths.data_path 到临时目录。"""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="nw_agent_")
        self.dir = Path(self.tmp.name)

    def __enter__(self):
        import app_paths

        self._patch = patch.object(app_paths, "data_path", lambda name: self.dir / str(name))
        self._patch.start()
        return self.dir

    def __exit__(self, *exc):
        self._patch.stop()
        self.tmp.cleanup()


# ── [1] 导出与导入卫生 ─────────────────────────────────────────────
def test_exports():
    print("== [1] 公开导出与导入卫生 ==")
    expected = {
        "DEFAULT_AGENT_CONFIG", "load_agent_config", "save_agent_config",
        "list_model_profiles", "get_active_profile",
        "LLMClient", "LLMError",
        "AgentTool", "build_builtin_tools", "build_tool_schemas", "call_tool",
        "summarize_tool_result", "MemoryStore", "SkillRegistry", "build_system_prompt",
        "AgentSession", "SessionStore",
        "AgentMdStore", "ensure_agent_md", "default_agent_md_path",
        "DEFAULT_AGENT_MD_CONTENT", "parse_experience_json",
    }
    check("__all__ 包含契约全部名称", expected.issubset(set(AC.__all__)), str(expected - set(AC.__all__)))
    missing = [n for n in expected if not hasattr(AC, n)]
    check("契约名称均可导入", not missing, str(missing))
    check("DEFAULT_AGENT_CONFIG 字段", AC.DEFAULT_AGENT_CONFIG == {
        "temperature": 0.3, "max_tokens": 4096,
        "max_tool_result_chars": 6000, "memory_enabled": True, "skills_enabled": True,
        "auto_approve_writes": False, "permission_mode": "ask",
        "thinking_enabled": False, "thinking_level": "medium",
        "system_prompt_extra": "",
        "history_max_messages": 40, "request_timeout": 120,
        "agent_md": {
            "enabled": True,
            "auto_learn": True,
            "path": "",
            "max_chars": 6000,
            "detail_inline_chars": 800,
        },
        "evolution": {
            "enabled": True,
            "docs_dirs": ["协议文档", "docs", "国网新一代协议", "南网新一代20260226校对"],
            "auto_promote": False,
            "min_confidence": 0.8,
            "allow_code_patch": False,
            "plugin_timeout_s": 5.0,
        },
    }, str(AC.DEFAULT_AGENT_CONFIG))

    code = (
        "import sys; "
        "import agent_core; "
        "bad=[m for m in ('PySide6','fastmcp','mcp_server','openai','httpx') if m in sys.modules]; "
        "print('BAD=' + ','.join(bad))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         cwd=str(Path(__file__).resolve().parent.parent), timeout=60)
    check("子进程 import agent_core 成功", out.returncode == 0, out.stderr[-300:])
    check("import agent_core 不拖入 PySide6/fastmcp/mcp_server/openai/httpx",
          "BAD=\n" in out.stdout or out.stdout.strip() == "BAD=", out.stdout.strip())


# ── [2] 配置 ──────────────────────────────────────────────────────
def test_config():
    print("== [2] Agent 配置 ==")
    with tempfile.TemporaryDirectory(prefix="nw_agent_cfg_") as tmp:
        p = Path(tmp) / "agent_config.json"
        cfg = AC.load_agent_config(str(p))
        check("缺失文件 → 默认值", cfg == AC.DEFAULT_AGENT_CONFIG)
        cfg["temperature"] = 0.7
        cfg["custom_key"] = {"x": 1}
        AC.save_agent_config(cfg, str(p))
        raw = json.loads(p.read_text(encoding="utf-8"))
        check("保存内容含未知键", raw.get("custom_key") == {"x": 1})
        text = p.read_text(encoding="utf-8")
        check("UTF-8 非转义中文/indent=2", "\n  " in text)
        p.write_text('{"max_tokens": 100, "extra_unknown": true}', encoding="utf-8")
        cfg2 = AC.load_agent_config(str(p))
        check("部分字段合并", cfg2["max_tokens"] == 100 and cfg2["temperature"] == 0.3)
        check("未知键保留", cfg2.get("extra_unknown") is True)
        p.write_text("{not json", encoding="utf-8")
        check("损坏文件 → 默认值", AC.load_agent_config(str(p)) == AC.DEFAULT_AGENT_CONFIG)
        check("默认路径在 app_paths.data_path 下（类型正确）",
              isinstance(AC.load_agent_config().get("max_tool_result_chars"), int))


# ── [3] 模型 Profile ──────────────────────────────────────────────
def test_profiles():
    print("== [3] 模型 Profile ==")
    with _Sandbox() as db:
        check("无 config.json → []", AC.list_model_profiles() == [])
        check("无 config.json → None", AC.get_active_profile() is None)
        data = {
            "llm_profiles": {
                "profiles": [
                    {"name": "A", "provider": "自定义", "endpoint": "https://a/v1", "api_key": "k1", "model": "m1"},
                    {"name": "B", "provider": "DeepSeek", "endpoint": "https://b/v1", "api_key": "k2", "model": "m2"},
                ],
                "active": "B",
            },
            "other": 1,
        }
        cfg_file = db / "config.json"
        cfg_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        before = cfg_file.read_text(encoding="utf-8")
        profiles = AC.list_model_profiles()
        check("返回 2 个 profile", len(profiles) == 2, str(len(profiles)))
        check("字段齐全", all({"name", "provider", "endpoint", "api_key", "model", "active"} <= set(p)
                            for p in profiles), str(profiles))
        check("active 标记正确", [p["active"] for p in profiles] == [False, True])
        active = AC.get_active_profile()
        check("get_active_profile 命中 B", active and active["name"] == "B" and active["model"] == "m2")
        check("读取不修改 config.json", cfg_file.read_text(encoding="utf-8") == before)
        # 调用方改副本不影响源
        profiles[1]["model"] = "hacked"
        check("返回副本可安全修改", AC.get_active_profile()["model"] == "m2")

        data["llm_profiles"]["active"] = "不存在"
        cfg_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        active = AC.get_active_profile()
        check("active 不匹配 → 第一个", active and active["name"] == "A" and active["active"] is True)

        data["llm_profiles"]["profiles"] = []
        data["llm_profiles"]["active"] = ""
        cfg_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        check("空 profiles → None", AC.get_active_profile() is None)


# ── [4] MemoryStore ───────────────────────────────────────────────
def test_memory():
    print("== [4] MemoryStore ==")
    with tempfile.TemporaryDirectory(prefix="nw_agent_mem_") as tmp:
        path = Path(tmp) / "mem.json"
        m = AC.MemoryStore(str(path))
        a = m.add("用户常用协议是南网协议，默认按小端解析", tags="协议, 南网 偏好")
        b = m.add("DLT645 表地址低字节在前", tags=["645"])
        c = m.add("项目发版前需跑 test_mcp_server.py", tags="测试")
        check("add 返回完整条目", {"id", "content", "tags", "created"} <= set(a) and len(a["id"]) >= 6)
        check("tags 逗号/空格解析", a["tags"] == ["协议", "南网", "偏好"], str(a["tags"]))
        check("count=3", m.count() == 3)
        hits = m.search("南网协议")
        check("中文检索命中首条", hits and hits[0]["id"] == a["id"], str([h["content"] for h in hits]))
        hits2 = m.search("645 地址")
        check("多词检索命中 645", hits2 and hits2[0]["id"] == b["id"])
        check("无命中返回空", m.search("zzz不存在的词zzz") == [])
        check("search 空查询回退 list", len(m.search("")) == 3)
        check("list 最新在前", [x["id"] for x in m.list()] == [c["id"], b["id"], a["id"]])
        check("list limit", len(m.list(limit=2)) == 2 and m.list(limit=2)[0]["id"] == c["id"])

        # 持久化
        m2 = AC.MemoryStore(str(path))
        check("新实例读取持久化", m2.count() == 3)
        check("delete 成功", m2.delete(b["id"]) is True)
        check("delete 不存在 → False", m2.delete("nope") is False)
        check("delete 后 count=2", m2.count() == 2)
        m2.clear()
        check("clear 后 count=0", m2.count() == 0)
        path.write_text("not-json", encoding="utf-8")
        m3 = AC.MemoryStore(str(path))
        check("损坏文件容错", m3.count() == 0)
        try:
            m3.add("   ")
            check("空内容应报错", False)
        except ValueError:
            check("空内容报错", True)

    with _Sandbox() as db:
        md = AC.MemoryStore()
        md.add("默认路径测试", "a")
        check("默认路径 = data_path('agent_memory.json')", (db / "agent_memory.json").is_file())


# ── [4b] AgentMdStore（agent.md 与经验库）──────────────────────────
def test_agent_md():
    print("== [4b] AgentMdStore（agent.md 与分层经验库）==")
    with tempfile.TemporaryDirectory(prefix="nw_agent_md_") as tmp:
        root = Path(tmp)
        md_path = root / "agent" / "agent.md"
        store = AC.AgentMdStore(md_path, max_chars=6000, detail_inline_chars=800)

        check("初始文件不存在", not md_path.is_file())
        text = store.ensure()
        check("ensure 自动创建默认 agent.md", md_path.is_file() and "核心工作规范" in text
              and "AGENT_MD_EXPERIENCES_START" in text, text[:120])

        # 已有自定义内容时 ensure 不覆盖
        manual = "# 自定义规则\n- 总是输出完整表格\n"
        md_path.write_text(manual, encoding="utf-8")
        store2 = AC.AgentMdStore(md_path)
        t2 = store2.ensure()
        check("已有文件保留用户原文", t2.startswith("# 自定义规则") and "总是输出完整表格" in t2)

        # 新增内联经验
        r1 = store.record_experience(
            "国网 CCO 详细版本用 240:62",
            detail="国网协议(7) 扩展命令 240:62（AFN=F0H F62），不要用南网 E800F032。",
            tags="国网, CCO, 版本",
            triggers="CCO 详细版本, 240:62, AFN=F0H",
        )
        exp1 = r1["item"]
        check("record_experience 新增内联条目", r1["created"] is True and not r1["compacted"]
              and exp1["summary"] == "国网 CCO 详细版本用 240:62"
              and exp1["external"] is False and exp1["tags"] == ["国网", "CCO", "版本"],
              str(exp1)[:200])
        now_text = md_path.read_text(encoding="utf-8")
        check("内联详情写入 agent.md", exp1["id"] in now_text and "240:62" in now_text
              and "E800F032" in now_text)
        check("用户自定义段落保留", "总是输出完整表格" in now_text)

        # 去重：相同/近似摘要合并而非新增
        r1b = store.record_experience(
            "国网 CCO 详细版本用 240:62",
            detail="补充：返回 TLV 条目常见 66 条 / 1919 字节。",
            tags="CCO, 分页",
            triggers="CCO版本",
        )
        check("重复摘要合并更新", r1b["created"] is False and r1b["updated"] is True
              and r1b["experience_count"] == 1, str(r1b)[:200])
        merged = store.get_experience(exp1["id"])
        check("合并保留新旧详情与标签触发词",
              merged and "E800F032" in merged["detail"] and "1919" in merged["detail"]
              and "分页" in merged["tags"] and "CCO版本" in merged["triggers"],
              str(merged)[:260])

        # 检索
        hits = store.search("国网 CCO 详细版本")
        check("search 命中摘要/触发词", hits and hits[0]["id"] == exp1["id"],
              str([h["summary"] for h in hits]))
        hits2 = store.search("1919 字节")
        check("search 可命中详情", hits2 and hits2[0]["id"] == exp1["id"])
        got = store.get_experience(exp1["id"])
        check("get_experience 返回完整详情", got and "240:62" in got["detail"])
        check("get_experience 未知 → None", store.get_experience("exp_nope") is None)
        listed = store.list_experiences()
        check("list_experiences 返回摘要列表", len(listed) == 1 and listed[0]["id"] == exp1["id"])

        # 单条详情超长 → 自动移入经验库
        long_detail = "详细步骤：" + "先调用 diagnose_frame 再查文档；" * 40
        r2 = store.record_experience(
            "未知协议字段先诊断后自进化",
            detail=long_detail,
            tags="自进化, 诊断",
            triggers="字段不认识, 解析失败",
        )
        exp2 = r2["item"]
        check("超长详情自动分层移入经验库", r2["compacted"] is True
              and exp2["external"] is True
              and (store.experience_dir / exp2["detail_file"]).is_file()
              and store.index_path.is_file(), str(r2)[:220])
        md_external = md_path.read_text(encoding="utf-8")
        check("agent.md 仅保留摘要与触发词/指针",
              exp2["summary"] in md_external and "先调用 diagnose_frame 再查文档" not in md_external
              and "experience/" in md_external)
        full2 = store.get_experience(exp2["id"])
        check("经验库可读回完整详情", full2 and "先调用 diagnose_frame 再查文档" in full2["detail"])
        check("search 检索经验库详情命中", any(h["id"] == exp2["id"]
              for h in store.search("diagnose_frame 查文档")))

        # 摘要匹配触发经验库详情（用较小 detail_inline_chars 强制外置）
        trigger_store = AC.AgentMdStore(root / "trigger" / "agent.md", detail_inline_chars=80)
        trig_res = trigger_store.record_experience(
            "国网 CCO 详细版本用 240:62",
            detail="国网协议(7) 扩展命令 240:62（AFN=F0H F62），不要用南网 E800F032；返回 66 条 TLV / 1919 字节，长帧按 parse_ref 分页读完。",
            tags="国网, CCO, 版本",
            triggers="CCO 详细版本, 240:62, AFN=F0H",
        )
        trig_id = trig_res["item"]["id"]
        check("触发测试条目已外置到经验库", trig_res["item"]["external"] is True
              and trig_res["compacted"] is True)

        matches = trigger_store.match_external("帮我查一下国网 CCO 详细版本命令")
        check("match_external 命中外置摘要", any(m["id"] == trig_id for m in matches),
              str([(m["id"], m["score"]) for m in matches]))
        prompt_hit = trigger_store.load_for_prompt(message="国网 CCO 详细版本怎么读？")
        check("load_for_prompt 触发加载经验库详情",
              "相关经验详情" in prompt_hit and trig_id in prompt_hit
              and "1919 字节" in prompt_hit, prompt_hit[-300:])
        prompt_miss = trigger_store.load_for_prompt(message="今天天气怎么样")
        check("不相关消息不注入经验详情", "相关经验详情" not in prompt_miss)
        check("不相关消息仍加载 agent.md", "核心工作规范" in prompt_miss)

        # 总量超过 max_chars → 多条目压缩到阈值内，摘要保留
        small_md = root / "small" / "agent.md"
        small = AC.AgentMdStore(small_md, max_chars=1300, detail_inline_chars=900)
        for i in range(8):
            small.record_experience(
                f"测试经验条目{i}：处理协议{i}的长帧分页规则",
                detail=f"第{i}条详细经验内容：" + "长帧必须分页读完直到 has_more=false；" * 8,
                tags=f"协议{i}, 分页",
                triggers=f"long_frame_{i}, 分页{i}",
            )
        small_text = small_md.read_text(encoding="utf-8")
        small_status = small.status()
        check("多条经验压缩后 agent.md 不超过 max_chars", len(small_text) <= 1300,
              f"chars={len(small_text)} max=1300")
        check("压缩后摘要仍在 agent.md，详情进入经验库",
              small_status["experience_count"] == 8 and small_status["external_count"] >= 1,
              str(small_status))
        check("最新摘要保留在 agent.md（或归档提示）",
              "测试经验条目7" in small_text and ("归档" in small_text or small_status["external_count"] >= 1))

        # 索引缺失时从 agent.md 恢复
        saved_index = store.index_path.read_text(encoding="utf-8")
        store.index_path.unlink()
        recovered = store.list_experiences(include_detail=True)
        check("index.json 缺失可从 agent.md 恢复条目", len(recovered) >= 2,
              str([r["id"] for r in recovered]))
        store.index_path.write_text(saved_index, encoding="utf-8")

        # parse_experience_json
        parsed = AC.parse_experience_json(
            '```json\n[{"summary":"规则A","detail":"细节A","tags":["t1"],"triggers":["k1"]}]\n```'
        )
        check("parse_experience_json 解析围栏 JSON 数组", len(parsed) == 1 and parsed[0]["summary"] == "规则A")
        parsed2 = AC.parse_experience_json('{"experiences":[{"summary":"规则B","tags":"a,b"}]}')
        check("parse_experience_json 解析对象包装与字符串标签",
              len(parsed2) == 1 and parsed2[0]["tags"] == ["a", "b"])
        check("parse_experience_json 非 JSON 返回空", AC.parse_experience_json("没有 json") == [])

    with _Sandbox() as db:
        default_store = AC.AgentMdStore()
        default_store.ensure()
        check("默认路径 = data_path('agent')/agent.md", (db / "agent" / "agent.md").is_file())
        check("默认经验库目录在 agent/experience", default_store.experience_dir == db / "agent" / "experience")
        ensured = AC.ensure_agent_md()
        check("ensure_agent_md 可用", ensured.exists())


# ── [5] SkillRegistry ─────────────────────────────────────────────
def test_skills():
    print("== [5] SkillRegistry ==")
    with tempfile.TemporaryDirectory(prefix="nw_agent_sk_") as tmp:
        root = Path(tmp)
        d1 = root / "d1"
        d2 = root / "d2"
        (d1 / "alpha").mkdir(parents=True)
        (d2 / "alpha").mkdir(parents=True)
        (d1 / "beta").mkdir(parents=True)
        (d1 / "alpha" / "SKILL.md").write_text(
            "---\nname: alpha\ndescription: 来自 d1 的 alpha\n---\n\n# Alpha\n正文 A1\n", encoding="utf-8")
        (d2 / "alpha" / "SKILL.md").write_text(
            "---\nname: alpha\ndescription: 来自 d2 的 alpha\n---\n正文 A2\n", encoding="utf-8")
        (d1 / "beta" / "SKILL.md").write_text(
            "# Beta 标题\n这是 beta 的描述行。\n\n更多内容\n", encoding="utf-8")
        (d1 / "empty").mkdir()

        reg = AC.SkillRegistry([str(d1), str(d2)])
        skills = reg.list_skills()
        names = [s["name"] for s in skills]
        check("发现 2 个技能（忽略无 SKILL.md）", names == ["alpha", "beta"], str(names))
        alpha = next(s for s in skills if s["name"] == "alpha")
        check("目录优先级 d1 胜出", alpha["description"] == "来自 d1 的 alpha")
        beta = next(s for s in skills if s["name"] == "beta")
        check("无 frontmatter 回退 name=目录名", beta["name"] == "beta")
        check("无 frontmatter 回退 description=首行非标题", beta["description"] == "这是 beta 的描述行。", beta["description"])
        g = reg.get("alpha")
        check("get 返回 body 去掉 frontmatter", g and g["body"].lstrip().startswith("# Alpha") and "---" not in g["body"], str(g))
        check("get 未知 → None", reg.get("no-such") is None)
        (d1 / "gamma").mkdir()
        (d1 / "gamma" / "SKILL.md").write_text("---\nname: gamma\ndescription: g\n---\n正文", encoding="utf-8")
        check("reload 前缓存", [s["name"] for s in reg.list_skills()] == ["alpha", "beta"])
        reg.reload()
        check("reload 后新技能可见", [s["name"] for s in reg.list_skills()] == ["alpha", "beta", "gamma"])

    default_reg = AC.SkillRegistry()
    names = [s["name"] for s in default_reg.list_skills()]
    check("默认目录包含 repo agent_skills/nanwang-protocol", "nanwang-protocol" in names, str(names))
    sk = default_reg.get("nanwang-protocol")
    check("内置技能正文含 parse_frame / 表格", sk and "parse_frame" in sk["body"] and "Markdown" in sk["body"])


# ── [6] 工具注册表 ────────────────────────────────────────────────
MCP_NAMES = [
    "list_protocols", "detect_protocol", "parse_frame", "parse_stream", "extract_frames",
    "validate_frame", "list_frame_commands", "get_frame_command_schema", "generate_frame",
    "replace_frame_address", "lookup_dictionary", "get_test_plan", "save_test_case",
    "delete_test_case", "evaluate_verdict", "check_test_step",
    "serial_list_ports", "serial_status", "serial_open", "serial_send",
    "serial_read", "serial_close",
    "gui_get_state", "gui_list_tabs", "gui_select_tab", "gui_list_widgets",
    "gui_inspect_widget", "gui_click", "gui_set_value", "gui_set_protocol",
    "gui_screenshot",
    "archive_get_state", "archive_get_log", "archive_set_config",
    "archive_add_meter", "archive_delete_meters", "archive_select_rows",
    "archive_get_copy_items", "archive_set_copy_items",
    "archive_export", "archive_import", "archive_action", "archive_wait_idle",
    "diagnose_frame", "search_protocol_docs", "get_doc_section",
    "list_evolution_assets", "propose_overlay", "validate_overlay", "promote_overlay",
    "propose_parser_plugin", "validate_parser_plugin", "promote_parser_plugin",
    "rollback_evolution_asset",
]


def test_tools():
    print("== [6] 工具注册表 ==")
    with _Sandbox() as db:
        mem = AC.MemoryStore(str(db / "mem.json"))
        reg = AC.SkillRegistry([str(Path(__file__).resolve().parent.parent / "agent_skills")])
        tools = AC.build_builtin_tools(memory=mem, skills=reg)
        by_name = {t.name: t for t in tools}
        check("54 MCP + 6 Agent = 60 个工具", len(tools) == 60, str(len(tools)))
        check("54 个 MCP 工具名与 mcp_server 一致",
              all(n in by_name for n in MCP_NAMES) and
              sorted(t.name for t in tools if t.source == "mcp") == sorted(MCP_NAMES),
              str([t.name for t in tools if t.source == "mcp"]))
        writes = sorted(t.name for t in tools if t.writes)
        check("writes 含测试方案、协议资产与串口写工具",
              writes == sorted([
                  "save_test_case", "delete_test_case",
                  "propose_overlay", "promote_overlay",
                  "propose_parser_plugin", "promote_parser_plugin",
                  "rollback_evolution_asset",
                  "serial_open", "serial_send", "serial_close",
                  "gui_click", "gui_set_value", "gui_set_protocol", "gui_screenshot",
                  "archive_set_config", "archive_add_meter", "archive_delete_meters",
                  "archive_select_rows", "archive_set_copy_items",
                  "archive_export", "archive_import", "archive_action",
              ]), str(writes))
        check("串口只读工具未标记 writes",
              all(by_name[n].writes is False for n in
                  ("serial_list_ports", "serial_status", "serial_read")))
        check("Agent 工具齐全且 source=agent",
              sorted(t.name for t in tools if t.source == "agent") ==
              sorted(["memory_add", "memory_search", "memory_list", "memory_delete", "list_skills", "load_skill"]))
        only_mcp = AC.build_builtin_tools(include_agent_tools=False)
        check("include_agent_tools=False → 54 个", len(only_mcp) == 54)
        no_mem = AC.build_builtin_tools(skills=reg)
        check("无 memory 不附记忆工具", not any(t.name.startswith("memory_") for t in no_mem))

        # schema
        schemas = AC.build_tool_schemas(tools)
        check("schemas 数量一致", len(schemas) == len(tools))
        sf = next(s for s in schemas if s["function"]["name"] == "parse_frame")
        check("OpenAI schema 结构", sf["type"] == "function" and sf["function"]["description"] and sf["function"]["parameters"]["type"] == "object")
        props = sf["function"]["parameters"]["properties"]
        req = sf["function"]["parameters"]["required"]
        check("frame_hex 为 string 且非必填（parse_ref 分页时可不传）",
              props["frame_hex"]["type"] == "string" and "frame_hex" not in req)
        check("parse_ref 非必填 string",
              props.get("parse_ref", {}).get("type") == "string" and "parse_ref" not in req)
        check("row_offset 非必填 integer",
              props.get("row_offset", {}).get("type") == "integer" and "row_offset" not in req)
        check("protocol 非必填且含 int/str", "protocol" not in req and
              (props["protocol"].get("anyOf") or props["protocol"].get("type")), str(props.get("protocol")))
        check("max_rows integer 非必填", props["max_rows"]["type"] == "integer" and "max_rows" not in req)
        check("include_rows boolean", props["include_rows"]["type"] == "boolean")
        check("参数描述取自 docstring Args", "十六进制报文" in props["frame_hex"]["description"], props["frame_hex"]["description"])
        save_schema = next(s for s in schemas if s["function"]["name"] == "save_test_case")
        sp = save_schema["function"]["parameters"]
        check("save_test_case.steps 为 array 非必填", sp["properties"]["steps"]["type"] == "array" and "steps" not in sp["required"])
        check("save_test_case 参数描述来自 Args", "用例名称" in sp["properties"]["name"]["description"])
        ga = next(s for s in schemas if s["function"]["name"] == "memory_add")
        check("agent 工具 schema 正确", ga["function"]["parameters"]["required"] == ["content"] and
              ga["function"]["parameters"]["properties"]["tags"]["type"] == "string")

        # call_tool 真实调用
        r = AC.call_tool(tools, "list_protocols", {})
        check("call_tool list_protocols ok", r.get("ok") is True and r.get("protocol_count") == 16)
        r = AC.call_tool(tools, "parse_frame", {"frame_hex": SOUTH_FRAME, "protocol": 0})
        check("call_tool parse_frame 成功", r.get("ok") is True and r.get("status") == "成功", str(r)[:200])
        r = AC.call_tool(tools, "parse_frame", {"frame_hex": SOUTH_FRAME})
        check("parse_frame 自动识别协议成功", r.get("ok") is True and r.get("status") == "成功")
        r = AC.call_tool(tools, "validate_frame", {"frame_hex": SOUTH_FRAME, "protocol": 0})
        check("validate_frame 成功", r.get("ok") is True and "valid" in r)
        r = AC.call_tool(tools, "generate_frame", {"protocol": 6, "command": "req:11",
                                                   "params": {"fields": {"数据标识 DI": "00010000"}}})
        check("generate_frame 生成并自检", r.get("ok") is True and r.get("frame_hex"), str(r)[:200])
        gen_hex = r.get("frame_hex")
        if gen_hex:
            r2 = AC.call_tool(tools, "parse_frame", {"frame_hex": gen_hex, "protocol": 6})
            check("生成帧可被 parse_frame 再解析", r2.get("ok") is True and r2.get("status") == "成功", str(r2)[:200])
        r = AC.call_tool(tools, "lookup_dictionary", {"protocol": 6, "keyword": "正向有功"})
        check("lookup_dictionary 成功", r.get("ok") is True)

        # 测试方案写入（沙箱内）
        r = AC.call_tool(tools, "save_test_case", {
            "name": "Agent用例", "active": True,
            "steps": [{"name": "步骤1", "frame_hex": SOUTH_FRAME, "match_rule": "68", "match_mode": "HEX"}],
        })
        check("save_test_case 写入沙箱", r.get("ok") is True and r.get("case_id"), str(r)[:200])
        check("test_plan.json 落在沙箱", (db / "test_plan.json").is_file())
        check("真实 test_plan.json 未被改动", not Path("test_plan.json").exists() or
              "Agent用例" not in Path("test_plan.json").read_text(encoding="utf-8"))
        case_id = r.get("case_id")
        r = AC.call_tool(tools, "get_test_plan", {"case_id": case_id})
        check("get_test_plan 读回", r.get("ok") is True and r.get("case") and r["case"].get("name") == "Agent用例")
        r = AC.call_tool(tools, "check_test_step", {
            "response_hex": SOUTH_FRAME, "protocol": 0,
            "step": {"match_rule": "68", "match_mode": "HEX包含",
                     "verdict": {"logic": "all", "conditions": [{"group": "", "field": "协议", "op": "exists", "expected": "", "enabled": True}]}},
        })
        check("check_test_step 可调用", "passed" in r, str(r)[:200])
        # 至少保留一个用例：先建第二个再删第一个
        r_second = AC.call_tool(tools, "save_test_case", {"name": "Agent用例2"})
        r = AC.call_tool(tools, "delete_test_case", {"case_id": case_id})
        check("delete_test_case 成功", r.get("ok") is True and r_second.get("ok") is True, str(r)[:200])

        # agent 工具调用
        r = AC.call_tool(tools, "memory_add", {"content": "记住南网默认小端", "tags": "协议,南网"})
        check("memory_add 返回 ok", r.get("ok") is True and r.get("item", {}).get("tags") == ["协议", "南网"])
        mid = r["item"]["id"]
        r = AC.call_tool(tools, "memory_search", {"query": "南网"})
        check("memory_search 命中", r.get("ok") is True and r.get("count", 0) >= 1)
        r = AC.call_tool(tools, "memory_list", {})
        check("memory_list 返回 1 条", r.get("ok") is True and r.get("count") == 1)
        r = AC.call_tool(tools, "memory_delete", {"id": mid})
        check("memory_delete", r.get("ok") is True and r.get("deleted") is True)
        r = AC.call_tool(tools, "list_skills", {})
        check("list_skills", r.get("ok") is True and any(s["name"] == "nanwang-protocol" for s in r.get("skills", [])))
        r = AC.call_tool(tools, "load_skill", {"name": "nanwang-protocol"})
        check("load_skill 返回正文", r.get("ok") is True and "parse_frame" in r["skill"]["body"])
        r = AC.call_tool(tools, "load_skill", {"name": "no-such"})
        check("load_skill 未知 → ok False", r.get("ok") is False and "未知技能" in r.get("error", ""))

        # agent.md 经验工具（传入 agent_md 后附加）
        md_store = AC.AgentMdStore(str(db / "agent" / "agent.md"), detail_inline_chars=100)
        tools_md = AC.build_builtin_tools(memory=mem, skills=reg, agent_md=md_store)
        by_name_md = {t.name: t for t in tools_md}
        check("传入 agent_md 后工具数 64（+4 经验工具）", len(tools_md) == 64, str(len(tools_md)))
        check("经验工具名与 source=agent",
              all(n in by_name_md and by_name_md[n].source == "agent"
                  and by_name_md[n].writes is False
                  for n in ("experience_search", "experience_get", "experience_list", "experience_add")))
        schemas_md = AC.build_tool_schemas(tools_md)
        add_schema = next(s for s in schemas_md if s["function"]["name"] == "experience_add")
        check("experience_add schema 参数正确",
              add_schema["function"]["parameters"]["required"] == ["summary"]
              and "detail" in add_schema["function"]["parameters"]["properties"])
        r = AC.call_tool(tools_md, "experience_add", {
            "summary": "国网 CCO 详细版本用 240:62",
            "detail": "国网协议(7) 扩展命令 240:62（AFN=F0H F62），不要发南网 E800F032；详细步骤：先用 list_frame_commands 再 generate_frame 最后 serial_send 并分页读完。",
            "tags": "国网,CCO,版本",
            "triggers": "CCO 详细版本,240:62",
        })
        check("experience_add 成功写入", r.get("ok") is True and r.get("item", {}).get("summary") == "国网 CCO 详细版本用 240:62",
              str(r)[:200])
        eid = r["item"]["id"]
        check("detail 超阈值自动压缩到经验库", r.get("compacted") is True and r["item"].get("external") is True)
        r = AC.call_tool(tools_md, "experience_search", {"query": "CCO 详细版本"})
        check("experience_search 命中", r.get("ok") is True and r.get("count", 0) >= 1
              and any(i["id"] == eid for i in r.get("items", [])), str(r)[:200])
        r = AC.call_tool(tools_md, "experience_get", {"id": eid})
        check("experience_get 返回完整详情", r.get("ok") is True and "list_frame_commands" in r["item"]["detail"])
        r = AC.call_tool(tools_md, "experience_get", {"id": "exp_missing"})
        check("experience_get 未知 → ok False", r.get("ok") is False and "未找到经验" in r.get("error", ""))
        r = AC.call_tool(tools_md, "experience_list", {"limit": 10})
        check("experience_list 返回摘要与状态", r.get("ok") is True and r.get("count") == 1
              and r.get("status", {}).get("experience_count") == 1)

        # 错误兜底
        r = AC.call_tool(tools, "no_such_tool", {})
        check("未知工具 → ok False + 中文错误", r == {"ok": False, "error": "未知工具: no_such_tool"}, str(r))
        r = AC.call_tool(tools, "parse_frame", {"frame_hex": SOUTH_FRAME, "bogus_arg": 1})
        check("多余参数 → TypeError 被捕获", r.get("ok") is False and "bogus_arg" in r.get("error", ""), str(r))
        r = AC.call_tool(tools, "parse_frame", {"protocol": 0})
        check("缺必填参数 → ok False", r.get("ok") is False and "frame_hex" in r.get("error", ""), str(r))
        check("arguments 非 dict → ok False", AC.call_tool(tools, "list_protocols", ["x"]).get("ok") is False)

        from agent_core import AgentTool
        r = AC.call_tool([AgentTool("plain", "t", {"type": "object", "properties": {}}, lambda: {"a": 1})], "plain", {})
        check("无 ok 键结果被包装", r == {"ok": True, "result": {"a": 1}}, str(r))
        r = AC.call_tool([AgentTool("obj", "t", {"type": "object", "properties": {}}, lambda: object())], "obj", {})
        check("不可序列化结果兜底为 JSON dict", isinstance(r, dict) and r.get("ok") is True, str(r)[:100])

        # summarize
        s = AC.summarize_tool_result({"ok": True, "text": "你好"})
        check("summarize 保留中文原样", '"你好"' in s)
        big = {"ok": True, "data": "x" * 1000}
        s2 = AC.summarize_tool_result(big, max_chars=100)
        p2 = json.loads(s2)
        check("summarize 超长输出仍是合法 JSON 且受控",
              len(s2) <= 100 and p2.get("_truncated") is True and p2.get("ok") is True,
              s2)
        rows = [
            {"字段": f"行{i}", "原始值": "0x01", "解析值": str(i), "说明": "说明" * 10,
             "起始偏移": i, "结束偏移": i, "子字段": False}
            for i in range(12)
        ]
        long_res = {
            "ok": True, "protocol": 7, "status": "成功", "summary": "上行",
            "rx_hex": "68 7F 07 " * 400, "rx_byte_length": 1919,
            "parse_ref": "ref123456789", "row_count": 120,
            "rows": rows, "row_offset": 0, "rows_returned": 12,
            "has_more": True, "next_row_offset": 12, "rows_truncated": True,
        }
        s3 = AC.summarize_tool_result(long_res, max_chars=1200)
        p3 = json.loads(s3)
        shown3 = len(p3.get("rows") or [])
        check("summarize 长结果保留 parse_ref/分页字段并缩短 rx_hex",
              len(s3) <= 1200 and p3.get("parse_ref") == "ref123456789"
              and p3.get("has_more") is True and p3.get("row_count") == 120
              and p3.get("rx_byte_length") == 1919
              and len(str(p3.get("rx_hex", ""))) < 200,
              s3[:200])
        check("summarize 截断了 rows 且 next_row_offset 连续",
              shown3 < 12 and p3.get("rows_shown") == shown3
              and p3.get("next_row_offset") == shown3,
              f"shown={shown3} next={p3.get('next_row_offset')}")


# ── [7] 系统提示词 ────────────────────────────────────────────────
def test_system_prompt():
    print("== [7] build_system_prompt ==")
    with _Sandbox() as db:
        reg = AC.SkillRegistry([str(Path(__file__).resolve().parent.parent / "agent_skills")])
        cfg = copy.deepcopy(AC.DEFAULT_AGENT_CONFIG)
        cfg["system_prompt_extra"] = "总是先问用户表号"
        prompt = AC.build_system_prompt(cfg, skills=reg.list_skills(),
                                        context={"protocol": "南网协议", "protocol_index": 0, "empty": ""})
        check("包含基础角色", "南网解析工具" in prompt and "16 种协议" in prompt)
        check("skills 传 list[dict] 可用", "nanwang-protocol" in prompt)
        check("context dict 注入界面上下文", "当前界面上下文" in prompt and "南网协议" in prompt and "当前界面协议" in prompt)
        check("context 空值不注入", "empty" not in prompt)
        prompt2 = AC.build_system_prompt(cfg, skills=reg, context={"page": "解析"})
        check("skills 传 SkillRegistry 亦可", "nanwang-protocol" in prompt2)
        check("包含附加指令", "总是先问用户表号" in prompt2)
        check("无 context 时无上下文段", "当前界面上下文" not in AC.build_system_prompt(cfg, skills=None))
        check("无附加指令时无附加段", "## 附加指令" not in AC.build_system_prompt({}, skills=None))
        check("context 非 dict 容错", isinstance(AC.build_system_prompt(cfg, skills=None, context="bad"), str))
        check("chat 语气约束", "中文" in prompt and "Markdown" in prompt)
        check("串口工作流写入系统提示词",
              "serial_open" in prompt and "serial_send" in prompt
              and "serial_close" in prompt and "串口" in prompt)
        check("系统提示词自动加载 agent.md（缺失自动创建）",
              "系统提示词与经验（agent.md）" in prompt and "核心工作规范" in prompt
              and (db / "agent" / "agent.md").is_file())
        md_store = AC.AgentMdStore(str(db / "prompt_agent" / "agent.md"), detail_inline_chars=50)
        md_store.record_experience(
            "国网 CCO 详细版本用 240:62",
            detail="扩展命令 240:62（AFN=F0H F62），禁止使用南网 E800F032 发到国网设备；返回 TLV 需完整展示表格。",
            tags="国网, CCO",
            triggers="CCO 详细版本, 240:62",
        )
        prompt_md = AC.build_system_prompt(cfg, skills=None, agent_md=md_store,
                                           user_message="国网 CCO 详细版本怎么查询")
        check("外部经验按摘要触发注入详情",
              "系统提示词与经验（agent.md）" in prompt_md
              and "相关经验详情" in prompt_md and "E800F032" in prompt_md)
        prompt_off = AC.build_system_prompt({**cfg, "agent_md": {"enabled": False}})
        check("agent_md 禁用时不注入", "系统提示词与经验（agent.md）" not in prompt_off)


# ── [8] LLMClient（mock 网络）────────────────────────────────────
class _FakeResp:
    def __init__(self, payload):
        self._data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeSSEResp:
    """模拟 SSE 流式响应：逐行产出 data: 行。"""

    def __init__(self, lines):
        self._lines = list(lines)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        for line in self._lines:
            yield line.encode("utf-8")

    def read(self):
        return b""


def _sse(obj):
    return "data: " + (obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)) + "\n"


def _make_client(**kw):
    prof = {"name": "T", "endpoint": "https://api.example.com/v1/", "api_key": "sk-secret-key", "model": "m"}
    return AC.LLMClient(prof, timeout=30, **kw)


def test_llm_client():
    print("== [8] LLMClient（mock 网络）==")
    c = _make_client(temperature=0.5, max_tokens=256)
    check("profile 字典构造", c.endpoint == "https://api.example.com/v1/" and c.model == "m")
    check("timeout/temperature/max_tokens 保存", c.timeout == 30.0 and c.temperature == 0.5 and c.max_tokens == 256)
    check("_chat_url 去尾斜杠拼接", c._chat_url() == "https://api.example.com/v1/chat/completions", c._chat_url())
    c2 = AC.LLMClient(endpoint="https://api.example.com/v1/chat/completions", api_key="k", model="m")
    check("_chat_url 不重复拼接", c2._chat_url() == "https://api.example.com/v1/chat/completions", c2._chat_url())
    c3 = AC.LLMClient(endpoint="https://api.example.com/v1", api_key="k", model="m")
    check("关键字参数 endpoint/api_key/model", c3.api_key == "k" and c3.model == "m")
    try:
        AC.LLMClient(endpoint="", api_key="k", model="m")._chat_url()
        check("空 endpoint 应抛 LLMError", False)
    except AC.LLMError:
        check("空 endpoint 抛 LLMError", True)

    # ── SSE 流式：content 分片 + on_delta ────────────────
    sse_lines = [
        _sse({"choices": [{"delta": {"content": "你好"}, "finish_reason": None}]}),
        ": keep-alive\n",
        _sse({"choices": [{"delta": {"content": "，南网"}, "finish_reason": None}]}),
        _sse({"choices": [{"delta": {}, "finish_reason": "stop"}]}),
        _sse("[DONE]"),
    ]
    captured = {}

    def fake_stream_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["headers"] = dict(req.header_items())
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return _FakeSSEResp(sse_lines)

    deltas = []
    tools_schema = AC.build_tool_schemas(AC.build_builtin_tools(include_agent_tools=False))
    with patch.object(AC_LLM.urllib.request, "urlopen", fake_stream_urlopen):
        res = c.chat([{"role": "user", "content": "hi"}], tools=tools_schema,
                     stream=True, on_delta=deltas.append)
    check("SSE 请求 URL 正确", captured["url"] == "https://api.example.com/v1/chat/completions")
    check("带 Bearer 头", captured["headers"].get("Authorization") == "Bearer sk-secret-key", str(captured["headers"]))
    check("流式 payload: stream=True、带 tools、不发 stream_options",
          captured["body"].get("stream") is True and "tools" in captured["body"]
          and "stream_options" not in captured["body"])
    check("payload 采用构造器 temperature/max_tokens",
          captured["body"].get("temperature") == 0.5 and captured["body"].get("max_tokens") == 256)
    check("SSE content 拼接", res["content"] == "你好，南网", str(res))
    check("on_delta 逐片回调", deltas == ["你好", "，南网"], str(deltas))
    check("finish_reason 提取", res["finish_reason"] == "stop")
    check("返回契约键", set(res) >= {"content", "tool_calls", "finish_reason"} and res["tool_calls"] == [])

    # ── SSE tool_call 增量聚合 ───────────────────────────
    tc_lines = [
        _sse({"choices": [{"delta": {"tool_calls": [
            {"index": 0, "id": "call_a", "type": "function", "function": {"name": "parse_frame", "arguments": "{\"frame_hex\":"}}]}}]}),
        _sse({"choices": [{"delta": {"tool_calls": [
            {"index": 0, "function": {"arguments": " \"68 0E\"}"}}]}}]}),
        _sse({"choices": [{"delta": {"tool_calls": [
            {"index": 1, "id": "call_b", "type": "function", "function": {"name": "validate_frame", "arguments": "{bad"}}]}}]}),
        _sse({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}),
        _sse("[DONE]"),
    ]
    with patch.object(AC_LLM.urllib.request, "urlopen", lambda req, timeout=None: _FakeSSEResp(tc_lines)):
        res = c.chat([{"role": "user", "content": "x"}], stream=True)
    tcs = res["tool_calls"]
    check("聚合 2 个 tool_call", len(tcs) == 2, str(tcs))
    check("按 index 聚合 arguments 为 dict", tcs[0]["id"] == "call_a" and tcs[0]["name"] == "parse_frame"
          and tcs[0]["arguments"] == {"frame_hex": "68 0E"}, str(tcs[0]))
    check("坏 JSON arguments → {'_raw': 串}", tcs[1]["arguments"] == {"_raw": "{bad"}, str(tcs[1]))
    check("finish_reason=tool_calls", res["finish_reason"] == "tool_calls")

    # ── tools 为空不传 tools 字段 ────────────────────────
    cap2 = {}

    def cap_urlopen(req, timeout=None):
        cap2["body"] = json.loads(req.data.decode("utf-8"))
        return _FakeSSEResp([_sse({"choices": [{"delta": {"content": "ok"}}]}), _sse("[DONE]")])

    with patch.object(AC_LLM.urllib.request, "urlopen", cap_urlopen):
        c.chat([{"role": "user", "content": "hi"}], tools=[], stream=True)
    check("tools 空列表不传 tools 字段", "tools" not in cap2["body"] and "tool_choice" not in cap2["body"])

    # ── stop_event 调用前置位 → 不发请求直接取消 ─────────
    ev = threading.Event()
    ev.set()
    called = []
    with patch.object(AC_LLM.urllib.request, "urlopen", lambda req, timeout=None: called.append(1) or _FakeResp({})):
        res = c.chat([{"role": "user", "content": "x"}], stream=True, stop_event=ev)
    check("stop_event 前置位 → cancelled 且不发请求",
          res.get("cancelled") is True and res["content"] == "" and not called, str(res))

    # ── stop_event 流式中置位 → 保留已收内容并 cancelled ─
    ev2 = threading.Event()

    def on_delta_stop(text):
        deltas2.append(text)
        ev2.set()

    deltas2 = []
    with patch.object(AC_LLM.urllib.request, "urlopen",
                      lambda req, timeout=None: _FakeSSEResp(sse_lines)):
        res = c.chat([{"role": "user", "content": "x"}], stream=True,
                     on_delta=on_delta_stop, stop_event=ev2)
    check("流式中 stop_event → cancelled 带已收内容",
          res.get("cancelled") is True and res["content"] == "你好" and deltas2 == ["你好"], str(res))

    # ── 流式 400 → 回退非流式一次 ────────────────────────
    attempts = []

    def urlopen_400_then_ok(req, timeout=None):
        attempts.append(json.loads(req.data.decode("utf-8")))
        if len(attempts) == 1:
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {},
                                         io.BytesIO(b'{"error":"stream not supported"}'))
        return _FakeResp({"choices": [{"message": {"role": "assistant", "content": "非流式回复",
                                                   "tool_calls": [{"id": "t1", "type": "function",
                                                                   "function": {"name": "list_protocols",
                                                                                "arguments": "{}"}}]},
                                      "finish_reason": "tool_calls"}]})

    with patch.object(AC_LLM.urllib.request, "urlopen", urlopen_400_then_ok):
        res = c.chat([{"role": "user", "content": "x"}], tools=tools_schema, stream=True)
    check("流式 400 回退非流式（请求 2 次）", len(attempts) == 2, str(len(attempts)))
    check("第一次带 stream=True，回退不带 stream",
          attempts[0].get("stream") is True and "stream" not in attempts[1])
    check("回退结果正确解析", res["content"] == "非流式回复" and res["tool_calls"][0]["name"] == "list_protocols"
          and res["tool_calls"][0]["arguments"] == {} and res["finish_reason"] == "tool_calls", str(res))

    # ── 非流式直调（stream=False）────────────────────────
    cap3 = {}
    with patch.object(AC_LLM.urllib.request, "urlopen", lambda req, timeout=None: (
            cap3.setdefault("body", json.loads(req.data.decode("utf-8"))) and None
            or _FakeResp({"choices": [{"message": {"role": "assistant", "content": "直连"}, "finish_reason": "stop"}]}))):
        res = c.chat([{"role": "user", "content": "x"}], stream=False)
    check("stream=False 不带 stream 字段", "stream" not in cap3.get("body", {}))
    check("非流式结果", res["content"] == "直连" and res["tool_calls"] == [] and res["finish_reason"] == "stop")

    # ── list_models ──────────────────────────────────────
    lcap = {}

    def fake_models(req, timeout=None):
        lcap["url"] = req.full_url
        lcap["method"] = req.get_method()
        lcap["headers"] = dict(req.header_items())
        return _FakeResp({"data": [{"id": "m-b"}, {"id": "m-a"}, {"id": "m-b"}]})

    with patch.object(AC_LLM.urllib.request, "urlopen", fake_models):
        models = c.list_models()
    check("list_models GET {base}/models", lcap.get("method") == "GET" and lcap.get("url") == "https://api.example.com/v1/models", str(lcap))
    check("list_models 带 Bearer", lcap["headers"].get("Authorization") == "Bearer sk-secret-key")
    check("list_models 排序去重", models == ["m-a", "m-b"], str(models))

    def models_fail(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"{}"))

    with patch.object(AC_LLM.urllib.request, "urlopen", models_fail):
        try:
            c.list_models()
            check("list_models 失败抛 LLMError", False)
        except AC.LLMError as exc:
            check("list_models 失败抛 LLMError", True)
            check("错误信息不泄露 key", "sk-secret-key" not in str(exc), str(exc))

    # ── test_connection → (bool, str) ───────────────────
    with patch.object(AC_LLM.urllib.request, "urlopen", lambda req, timeout=None: _FakeResp(
            {"model": "m2", "choices": [{"message": {"role": "assistant", "content": "hi"}}]})):
        ok, msg = c.test_connection()
    check("test_connection 成功 → (True, msg)", ok is True and "m2" in msg, f"{ok} {msg}")

    def raise_401(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b'{"error":"bad key"}'))

    with patch.object(AC_LLM.urllib.request, "urlopen", raise_401):
        ok, msg = c.test_connection()
    check("test_connection 401 → (False, msg) 不抛", ok is False and "401" in msg, f"{ok} {msg}")
    check("test_connection 错误不含 key", "sk-secret-key" not in msg)
    ok, msg = AC.LLMClient(endpoint="", api_key="k", model="m").test_connection()
    check("test_connection 空 endpoint → (False, msg)", ok is False and "Endpoint" in msg)

    # ── 错误处理 ────────────────────────────────────────
    def raise_urlerr(req, timeout=None):
        raise urllib.error.URLError("connection refused")

    with patch.object(AC_LLM.urllib.request, "urlopen", raise_urlerr):
        try:
            c.chat([{"role": "user", "content": "hi"}], stream=False)
            check("网络错误抛 LLMError", False)
        except AC.LLMError as exc:
            check("网络错误抛 LLMError", "refused" in str(exc))
            check("网络错误信息不泄露 key", "sk-secret-key" not in str(exc))

    with patch.object(AC_LLM.urllib.request, "urlopen", raise_401):
        try:
            c.chat([{"role": "user", "content": "hi"}], stream=False)
            check("401 抛 LLMError", False)
        except AC.LLMError as exc:
            check("401 抛 LLMError 且中文可读", "401" in str(exc) and "API key" in str(exc), str(exc))
            check("401 错误信息不泄露 key", "sk-secret-key" not in str(exc))

    try:
        AC.LLMClient(endpoint="https://x/v1", api_key="k", model="").chat([{"role": "user", "content": "x"}])
        check("缺 model 应抛 LLMError", False)
    except AC.LLMError:
        check("缺 model 抛 LLMError", True)

    from agent_core.llm_client import format_context_window, guess_context_window
    check("上下文窗口估算：常见模型",
          guess_context_window("gpt-4o") == 128_000
          and guess_context_window("gpt-4.1") == 1_000_000
          and guess_context_window("claude-sonnet-4") == 200_000
          and guess_context_window("gemini-2.0-flash") == 1_000_000
          and guess_context_window("unknown-model") == 128_000)
    check("上下文窗口格式化",
          format_context_window(128_000) == "128K"
          and format_context_window(200_000) == "200K"
          and format_context_window(1_000_000) == "1M"
          and format_context_window(1_500_000) == "1.5M"
          and format_context_window(0) == "—")


# ── [9] AgentSession（fake llm）──────────────────────────────────
class _FakeLLM:
    """符合新契约的 fake LLMClient。

    自动识别经验总结器（system 含 EXPERIENCE_SUMMARIZER）调用并记录到 summary_calls，
    不消耗主对话的 scripted replies，保证既有对话循环断言不受影响。
    """

    def __init__(self, replies, summary_replies=None):
        self.replies = list(replies)
        self.summary_replies = list(summary_replies or [])
        self.calls = []
        self.summary_calls = []

    def chat(self, messages, tools=None, stream=True, on_delta=None, stop_event=None):
        first_system = ""
        if messages and isinstance(messages[0], dict) and messages[0].get("role") == "system":
            first_system = str(messages[0].get("content") or "")
        if "EXPERIENCE_SUMMARIZER" in first_system:
            self.summary_calls.append({
                "messages": copy.deepcopy(messages), "tools": tools,
                "stream": stream, "stop_event": stop_event,
            })
            if not self.summary_replies:
                return _reply("[]")
            reply = self.summary_replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return copy.deepcopy(reply)
        self.calls.append({"messages": copy.deepcopy(messages), "tools": tools,
                           "stream": stream, "stop_event": stop_event})
        if not self.replies:
            raise AC.LLMError("no more scripted replies")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if callable(reply):
            return reply(messages, on_delta, stop_event)
        if on_delta is not None and reply.get("content"):
            piece = reply["content"]
            # 模拟流式分片回调
            for i in range(0, len(piece), max(1, len(piece) // 2 or 1)):
                on_delta(piece[i:i + max(1, len(piece) // 2 or 1)])
        return reply


def _reply(content="", tool_calls=None, finish_reason="stop", **extra):
    return {"content": content, "tool_calls": list(tool_calls or []),
            "finish_reason": finish_reason, **extra}


def _tc(call_id, name, args):
    return {"id": call_id, "name": name, "arguments": args}


def test_agent_session():
    print("== [9] AgentSession（fake llm / 契约 API）==")
    with _Sandbox() as db:
        mem = AC.MemoryStore(str(db / "m.json"))
        reg = AC.SkillRegistry([str(Path(__file__).resolve().parent.parent / "agent_skills")])
        cfg = copy.deepcopy(AC.DEFAULT_AGENT_CONFIG)
        cfg["system_prompt_extra"] = "测试附加指令"

        # 无 profile 且无 llm → 不崩，ok False error "未配置模型"
        events0 = []
        s0 = AC.AgentSession(profile=None, config=cfg, tools=[], memory=mem, skills=reg,
                             on_event=events0.append)
        r0 = s0.run("你好")
        check("无模型 → 返回键完整", set(r0) >= {"ok", "content", "messages", "error", "tool_calls"}, str(r0))
        check("无模型 → ok False error 未配置模型", r0["ok"] is False and r0["error"] == "未配置模型")
        check("无模型 → error 事件", events0 and events0[-1] == {"type": "error", "message": "未配置模型"})

        # profile 非空且 llm None → 自动构造 LLMClient
        with patch.object(AC_SESSION, "LLMClient", lambda *a, **kw: ("client", a, kw)):
            s1 = AC.AgentSession(profile={"name": "P", "endpoint": "https://x/v1", "api_key": "k", "model": "m"},
                                 config=cfg, tools=[], memory=mem, skills=reg)
        check("profile 非空自动构造 LLMClient", isinstance(s1.llm, tuple) and s1.llm[0] == "client"
              and s1.llm[2]["timeout"] == cfg["request_timeout"] and s1.llm[2]["temperature"] == cfg["temperature"], str(s1.llm))

        # ── 工具调用闭环 + 事件 + 返回值 ───────────────────
        events = []
        llm = _FakeLLM([
            _reply("", [_tc("c1", "parse_frame", {"frame_hex": SOUTH_FRAME, "protocol": 0}),
                        _tc("c2", "memory_add", {"content": "用户关注南网帧", "tags": "南网"})],
                   finish_reason="tool_calls"),
            _reply("解析完成：南网协议，链路层帧。"),
        ])
        sess = AC.AgentSession(profile=None, config=cfg, llm=llm, tools=None, memory=mem, skills=reg,
                               on_event=events.append, history=[])
        tool_names = sorted(t.name for t in sess.tools)
        check("默认工具 64 个（54 MCP + 6 Agent + 4 agent.md 经验）", len(sess.tools) == 64, str(len(sess.tools)))
        check("默认工具含经验检索/记录工具",
              all(n in tool_names for n in ("experience_search", "experience_get", "experience_list", "experience_add")),
              str(tool_names[-6:]))
        check("Agent 启动自动创建 agent/agent.md",
              (db / "agent" / "agent.md").is_file() and "核心工作规范" in (db / "agent" / "agent.md").read_text(encoding="utf-8"))

        res = sess.run("帮我解析 " + SOUTH_FRAME)
        check("run 返回键完整", set(res) == {"ok", "content", "messages", "error", "tool_calls"}, str(set(res)))
        check("run 成功", res["ok"] is True and res["content"] == "解析完成：南网协议，链路层帧。" and res["error"] is None)
        check("llm 调用 2 次", len(llm.calls) == 2)
        check("chat 以 stream=True 调用", all(c["stream"] is True for c in llm.calls))
        check("请求携带全部工具 schema", llm.calls[0]["tools"] and len(llm.calls[0]["tools"]) == 64)
        first_msgs = llm.calls[0]["messages"]
        check("首条 system 含技能/附加指令/agent.md/上下文段无 context",
              first_msgs[0]["role"] == "system" and "nanwang-protocol" in first_msgs[0]["content"]
              and "测试附加指令" in first_msgs[0]["content"]
              and "agent.md" in first_msgs[0]["content"])
        check("system 不带 tools 列表（按契约调用 build_system_prompt(config, skills, context)）",
              "## 可用工具" not in first_msgs[0]["content"])
        check("首轮 msgs = [system, user]", [m["role"] for m in first_msgs] == ["system", "user"]
              and first_msgs[1]["content"] == "帮我解析 " + SOUTH_FRAME)

        second_msgs = llm.calls[1]["messages"]
        check("第二轮消息结构 [system,user,assistant,tool,tool]",
              [m["role"] for m in second_msgs] == ["system", "user", "assistant", "tool", "tool"],
              str([m["role"] for m in second_msgs]))
        asst_tc = second_msgs[2]["tool_calls"]
        check("assistant tool_calls 结构", len(asst_tc) == 2 and asst_tc[0]["type"] == "function"
              and asst_tc[0]["function"]["name"] == "parse_frame"
              and json.loads(asst_tc[0]["function"]["arguments"]) == {"frame_hex": SOUTH_FRAME, "protocol": 0}, str(asst_tc[0]))
        tool_msgs = [m for m in second_msgs if m["role"] == "tool"]
        parsed_tool = json.loads(tool_msgs[0]["content"])
        check("parse_frame 结果回填成功", parsed_tool.get("ok") is True and parsed_tool.get("status") == "成功")
        check("tool 消息 tool_call_id/name 正确", tool_msgs[0]["tool_call_id"] == "c1" and tool_msgs[0]["name"] == "parse_frame")
        check("memory_add 结果回填 + 记忆落盘", json.loads(tool_msgs[1]["content"]).get("ok") is True and mem.count() == 1)

        types = [e["type"] for e in events]
        check("事件序列含 delta/complete/tool/final",
              types[0] == "assistant_complete" and "tool_call" in types and "tool_result" in types
              and types[-1] == "final" and types[-2] == "assistant_complete", str(types))
        check("assistant_delta 事件在首轮出现", types.count("assistant_delta") >= 2, str(types[:6]))
        ev_tc = next(e for e in events if e["type"] == "tool_call")
        check("tool_call 事件字段", ev_tc == {"type": "tool_call", "id": "c1", "name": "parse_frame",
                                          "arguments": {"frame_hex": SOUTH_FRAME, "protocol": 0}})
        ev_tr = [e for e in events if e["type"] == "tool_result"]
        check("tool_result 事件字段", ev_tr[0]["id"] == "c1" and ev_tr[0]["name"] == "parse_frame"
              and ev_tr[0]["ok"] is True and isinstance(ev_tr[0]["summary"], str)
              and isinstance(ev_tr[0]["result"], dict))
        check("tool_result summary 截断上限 1500", len(ev_tr[0]["summary"]) <= 1500 + len("…(已截断)"))
        final_ev = events[-1]
        check("final 事件", final_ev == {"type": "final", "content": "解析完成：南网协议，链路层帧。"})
        comp = [e for e in events if e["type"] == "assistant_complete"]
        check("assistant_complete 每轮全文", len(comp) == 2 and comp[-1]["content"] == "解析完成：南网协议，链路层帧。")

        # messages：history + user + assistant(tool_calls) + tool + tool + assistant
        new_msgs = res["messages"]
        check("messages 结构 [user,assistant,tool,tool,assistant]",
              [m["role"] for m in new_msgs] == ["user", "assistant", "tool", "tool", "assistant"], str([m["role"] for m in new_msgs]))
        check("messages 以 assistant 文本结尾", new_msgs[-1] == {"role": "assistant", "content": "解析完成：南网协议，链路层帧。"})
        check("run.tool_calls 记录", res["tool_calls"] == [
            {"name": "parse_frame", "arguments": {"frame_hex": SOUTH_FRAME, "protocol": 0}, "ok": True},
            {"name": "memory_add", "arguments": {"content": "用户关注南网帧", "tags": "南网"}, "ok": True},
        ], str(res["tool_calls"]))
        check("自动经验总结器已被调用一次（返回 [] 不写经验）",
              len(llm.summary_calls) == 1 and llm.summary_calls[0]["stream"] is False,
              str(len(llm.summary_calls)))
        check("sess.messages 已更新", len(sess.messages) == 5)

        # ── 二次 run：传回 messages 作为 history 往返 ────────
        llm2 = _FakeLLM([_reply("继续回答")])
        sess.llm = llm2
        res2 = sess.run("继续", history=new_msgs)
        check("二次 run 请求 = system + 5 历史 + 新 user", len(llm2.calls[0]["messages"]) == 7
              and [m["role"] for m in llm2.calls[0]["messages"][:6]] == ["system", "user", "assistant", "tool", "tool", "assistant"]
              and llm2.calls[0]["messages"][-1] == {"role": "user", "content": "继续"},
              str([m["role"] for m in llm2.calls[0]["messages"]]))
        check("二次 run messages = 历史 + 新 user + 新 assistant", len(res2["messages"]) == 7 and res2["messages"][-1]["content"] == "继续回答")
        # 不传 history 时沿用内部 messages（sess 已在首次 run 末尾更新；这次 run 用 res["messages"] 覆盖）
        llm3 = _FakeLLM([_reply("第三轮")])
        sess.llm = llm3
        res3 = sess.run("再来")
        check("不传 history 沿用 sess.messages", len(llm3.calls[0]["messages"]) == 1 + len(res2["messages"]) + 1)
        check("三轮后 messages 继续增长", len(res3["messages"]) == len(res2["messages"]) + 2)

        # ── context_provider 注入 ─────────────────────────
        llm4 = _FakeLLM([_reply("好")])
        s_ctx = AC.AgentSession(profile=None, config=cfg, llm=llm4, tools=[], memory=mem, skills=reg,
                                context_provider=lambda: {"protocol": "南网协议", "protocol_index": 0})
        r_ctx = s_ctx.run("这条报文是什么协议")
        sys_content = llm4.calls[0]["messages"][0]["content"]
        check("context_provider 注入系统提示词", "当前界面上下文" in sys_content and "南网协议" in sys_content
              and r_ctx["ok"] is True, sys_content[-200:])
        llm5 = _FakeLLM([_reply("ok")])

        def bad_ctx():
            raise RuntimeError("ctx boom")

        s_ctx2 = AC.AgentSession(profile=None, config=cfg, llm=llm5, tools=[], memory=mem, skills=reg,
                                 context_provider=bad_ctx)
        r_ctx2 = s_ctx2.run("hi")
        check("context_provider 异常 → {} 不崩", r_ctx2["ok"] is True and "当前界面上下文" not in llm5.calls[0]["messages"][0]["content"])

        # ── 写入确认拒绝 → tool_denied ────────────────────
        approvals = []

        def deny(name, args):
            approvals.append((name, args))
            return False

        llm6 = _FakeLLM([
            _reply("", [_tc("w1", "list_protocols", {})], finish_reason="tool_calls"),
            _reply("", [_tc("w2", "delete_test_case", {"case_id": "x"})], finish_reason="tool_calls"),
            _reply("好的，已取消。"),
        ])
        events6 = []
        s_deny = AC.AgentSession(profile=None, config=cfg, llm=llm6, tools=None, memory=mem, skills=reg,
                                 confirm_write=deny, on_event=events6.append, history=[])
        r6 = s_deny.run("删掉用例 x")
        check("只读工具不触发 confirm_write", approvals == [("delete_test_case", {"case_id": "x"})], str(approvals))
        check("拒绝后 tool_denied 事件", any(e == {"type": "tool_denied", "name": "delete_test_case",
                                                   "arguments": {"case_id": "x"}} for e in events6), str([e["type"] for e in events6]))
        tool_msgs6 = [m for m in r6["messages"] if m["role"] == "tool"]
        denied_res = json.loads(tool_msgs6[1]["content"])
        check("拒绝结果 = ok False 用户拒绝了该操作", denied_res == {"ok": False, "error": "用户拒绝了该操作"}, str(denied_res))
        check("拒绝后 run 仍成功完成", r6["ok"] is True and r6["content"] == "好的，已取消。")
        check("run.tool_calls ok 标记", r6["tool_calls"][0]["ok"] is True and r6["tool_calls"][1]["ok"] is False)

        # confirm_write 抛异常 → 视为拒绝
        def explode(name, args):
            raise RuntimeError("boom")

        llm6b = _FakeLLM([
            _reply("", [_tc("w3", "delete_test_case", {"case_id": "x"})], finish_reason="tool_calls"),
            _reply("已取消"),
        ])
        s_ex = AC.AgentSession(profile=None, config=cfg, llm=llm6b, tools=None, memory=mem, skills=reg,
                               confirm_write=explode, history=[])
        r6b = s_ex.run("删")
        check("confirm_write 异常视为拒绝", r6b["ok"] is True and r6b["tool_calls"][0]["ok"] is False)

        # confirm_write 批准 → 真正执行写入（沙箱内）
        llm6c = _FakeLLM([
            _reply("", [_tc("w4", "save_test_case", {"name": "ApprovedCase",
                                                     "steps": [{"name": "s1", "frame_hex": SOUTH_FRAME, "match_rule": "68"}]})],
                   finish_reason="tool_calls"),
            _reply("已保存"),
        ])
        s_ok = AC.AgentSession(profile=None, config=cfg, llm=llm6c, tools=None, memory=mem, skills=reg,
                               confirm_write=lambda n, a: True, history=[])
        r6c = s_ok.run("保存用例")
        tool_msgs6c = [m for m in r6c["messages"] if m["role"] == "tool"]
        check("confirm_write 批准后执行写入", json.loads(tool_msgs6c[0]["content"]).get("ok") is True
              and (db / "test_plan.json").is_file() and r6c["tool_calls"][0]["ok"] is True, r6c["messages"][-1])

        # 旧配置 auto_approve_writes=True（无 permission_mode）跳过 confirm_write
        cfg_a = copy.deepcopy(cfg)
        cfg_a.pop("permission_mode", None)
        cfg_a["auto_approve_writes"] = True
        called_a = []
        llm6d = _FakeLLM([
            _reply("", [_tc("w5", "list_protocols", {})], finish_reason="tool_calls"),
            _reply("完成"),
        ])
        s_auto = AC.AgentSession(profile=None, config=cfg_a, llm=llm6d, tools=None, memory=mem, skills=reg,
                                 confirm_write=lambda n, a: called_a.append(n) or False, history=[])
        r6d = s_auto.run("hi")
        check("auto_approve_writes=True 跳过 confirm_write", called_a == [] and r6d["tool_calls"][0]["ok"] is True)

        # ── stop_event：调用前 / 调用后 / 流式中 ────────────
        ev_before = threading.Event()
        ev_before.set()
        events_c = []
        llm7 = _FakeLLM([_reply("不应调用")])
        s_c = AC.AgentSession(profile=None, config=cfg, llm=llm7, tools=[], memory=mem, skills=reg,
                              on_event=events_c.append, history=[{"role": "user", "content": "旧"}])
        r_c = s_c.run("新问题", stop_event=ev_before)
        check("stop_event 调用前 → cancelled", r_c["ok"] is False and r_c["error"] == "cancelled"
              and r_c["content"] == "" and len(llm7.calls) == 0, str(r_c))
        check("stop_event 调用前 → messages=history", r_c["messages"] == [{"role": "user", "content": "旧"}])
        check("stop_event → cancelled 事件", events_c == [{"type": "cancelled"}], str(events_c))

        ev_after = threading.Event()

        def reply_sets_stop(messages, on_delta, stop_event):
            if on_delta:
                on_delta("部分")
            ev_after.set()
            return {"content": "部分内容", "tool_calls": [], "finish_reason": "stop"}

        llm8 = _FakeLLM([reply_sets_stop])
        events_c2 = []
        s_c2 = AC.AgentSession(profile=None, config=cfg, llm=llm8, tools=[], memory=mem, skills=reg,
                               on_event=events_c2.append, history=[{"role": "user", "content": "旧"}])
        r_c2 = s_c2.run("问题", stop_event=ev_after)
        check("stop_event 调用后置位 → cancelled", r_c2["ok"] is False and r_c2["error"] == "cancelled"
              and r_c2["content"] == "" and r_c2["messages"] == [{"role": "user", "content": "旧"}], str(r_c2))
        check("stop_event 后置位 → cancelled 事件为最后一条", events_c2[-1] == {"type": "cancelled"})

        ev_mid = threading.Event()
        llm9 = _FakeLLM([_reply("ab", cancelled=True)])
        s_c3 = AC.AgentSession(profile=None, config=cfg, llm=llm9, tools=[], memory=mem, skills=reg, history=[])
        r_c3 = s_c3.run("x", stop_event=ev_mid)
        check("llm 返回 cancelled=True → cancelled", r_c3["ok"] is False and r_c3["error"] == "cancelled")

        # ── 无限工具循环（旧配置 max_iterations 不再生效）────────
        cfg_u = copy.deepcopy(cfg)
        cfg_u["max_iterations"] = 2  # 旧键：故意给一个很小的值，验证会被忽略
        llm_unlimited = _FakeLLM([
            _reply("", [_tc("u1", "list_protocols", {})], finish_reason="tool_calls"),
            _reply("", [_tc("u2", "list_protocols", {})], finish_reason="tool_calls"),
            _reply("", [_tc("u3", "list_protocols", {})], finish_reason="tool_calls"),
            _reply("", [_tc("u4", "list_protocols", {})], finish_reason="tool_calls"),
            _reply("", [_tc("u5", "list_protocols", {})], finish_reason="tool_calls"),
            _reply("最终答复"),
        ])
        events_u = []
        s_u = AC.AgentSession(profile=None, config=cfg_u, llm=llm_unlimited, tools=None, memory=mem, skills=reg,
                              on_event=events_u.append, history=[])
        r_u = s_u.run("无限工具循环")
        check("工具循环不受旧 max_iterations 限制（6 次 LLM 调用）",
              len(llm_unlimited.calls) == 6, str(len(llm_unlimited.calls)))
        check("无限工具循环最终成功且无轮数错误",
              r_u["ok"] is True and r_u["content"] == "最终答复"
              and not any(e.get("type") == "error" for e in events_u),
              str((r_u.get("ok"), r_u.get("error"), events_u[-2:] if events_u else [])))

        ev_stop = threading.Event()
        ev_stop.set()
        llm_stop = _FakeLLM([_reply("", [_tc("s1", "list_protocols", {})], finish_reason="tool_calls")])
        s_stop = AC.AgentSession(profile=None, config=cfg, llm=llm_stop, tools=None, memory=mem, skills=reg,
                                 on_event=[].append, history=[])
        r_stop = s_stop.run("x", stop_event=ev_stop)
        check("无限循环可由 stop_event 中断",
              r_stop["ok"] is False and r_stop["error"] == "cancelled" and len(llm_stop.calls) == 0,
              str((r_stop.get("error"), len(llm_stop.calls))))

        # ── 异常兜底：绝不抛 ──────────────────────────────
        events_e = []
        llm_err = _FakeLLM([AC.LLMError("boom 网络错误")])
        s_e = AC.AgentSession(profile=None, config=cfg, llm=llm_err, tools=[], memory=mem, skills=reg,
                              on_event=events_e.append, history=[{"role": "user", "content": "旧"}])
        r_e = s_e.run("x")
        check("llm 异常 → ok False error=str", r_e["ok"] is False and r_e["error"] == "boom 网络错误"
              and r_e["content"] == "" and r_e["messages"] == [{"role": "user", "content": "旧"}], str(r_e))
        check("llm 异常 → error 事件", events_e[-1] == {"type": "error", "message": "boom 网络错误"})

        # on_event 可替换 + 回调异常被吞
        seen_after = []
        s_e.llm = _FakeLLM([AC.LLMError("boom 网络错误")])
        s_e.on_event = seen_after.append
        s_e.run("again")
        check("构造后替换 on_event 生效", len(seen_after) >= 1 and seen_after[-1] == {"type": "error", "message": "boom 网络错误"},
              str(seen_after))

        def bad_cb(ev):
            raise RuntimeError("callback boom")

        s_e.llm = _FakeLLM([AC.LLMError("boom 网络错误")])
        s_e.on_event = bad_cb
        r_bad_cb = s_e.run("again")
        check("on_event 异常被吞掉不崩", r_bad_cb["ok"] is False and r_bad_cb["error"] == "boom 网络错误")

        # ── session_store 自动保存 + 标题前 40 字 ──────────
        store = AC.SessionStore(str(db / "sessions.json"))
        llm_s = _FakeLLM([_reply("好的")])
        s_store = AC.AgentSession(profile=None, config=cfg, llm=llm_s, tools=[], memory=mem, skills=reg,
                                  session_store=store, history=[])
        long_q = "请帮我把这条南网报文的地址改成新的表号并重新计算校验和然后再解析一次看看字段对不对"
        r_s = s_store.run(long_q)
        check("session_store → 自动生成 session_id", bool(s_store.session_id))
        loaded = store.load_session(s_store.session_id)
        check("run 后已保存会话", loaded is not None and len(loaded["messages"]) == 2)
        check("标题 = 首条用户消息前 40 字", loaded["title"] == long_q[:40] and len(loaded["title"]) == 40, loaded.get("title"))
        llm_s.replies.append(_reply("第二轮回复"))
        s_store.run("第二轮")
        loaded2 = store.load_session(s_store.session_id)
        check("同 session 第二次 run 更新而非新建", len(store.list_sessions()) == 1 and len(loaded2["messages"]) == 4)
        # 指定 session_id
        s_named = AC.AgentSession(profile=None, config=cfg, llm=_FakeLLM([_reply("x")]), tools=[],
                                  memory=mem, skills=reg, session_store=store, session_id="fixed-id")
        s_named.run("标题")
        check("指定 session_id 被使用", store.load_session("fixed-id") is not None and s_named.session_id == "fixed-id")


def test_permissions_and_thinking():
    print("== [9b] 权限模式 / 思考等级 / usage 事件 ==")
    with _Sandbox() as db:
        mem = AC.MemoryStore(str(db / "m.json"))
        reg = AC.SkillRegistry([str(Path(__file__).resolve().parent.parent / "agent_skills")])
        log = {"called": 0}

        def write_func():
            log["called"] += 1
            return {"ok": True, "saved": True}

        tool = AC.AgentTool("write_thing", "写操作测试", {"type": "object", "properties": {}},
                            write_func, writes=True)
        base_cfg = copy.deepcopy(AC.DEFAULT_AGENT_CONFIG)
        base_cfg["skills_enabled"] = False

        # readonly：不弹确认、不执行，事件带 reason=readonly
        cfg_ro = copy.deepcopy(base_cfg)
        cfg_ro["permission_mode"] = "readonly"
        cfg_ro["auto_approve_writes"] = True  # 必须被 permission_mode 覆盖
        asked_ro = []
        events_ro = []
        llm_ro = _FakeLLM([_reply("", [_tc("w1", "write_thing", {})], finish_reason="tool_calls"),
                           _reply("完成")])
        s_ro = AC.AgentSession(profile=None, config=cfg_ro, llm=llm_ro, tools=[tool],
                               memory=mem, skills=reg,
                               confirm_write=lambda n, a: asked_ro.append(n) or True,
                               on_event=events_ro.append, history=[])
        r_ro = s_ro.run("写一下")
        tool_msgs_ro = [m for m in r_ro["messages"] if m["role"] == "tool"]
        denied_ro = [e for e in events_ro if e.get("type") == "tool_denied"]
        check("readonly 不调用 confirm_write", asked_ro == [], str(asked_ro))
        check("readonly 不执行写工具", log["called"] == 0, str(log))
        check("readonly 工具调用记录 ok False", r_ro["tool_calls"][0]["ok"] is False)
        check("readonly tool_denied 带 reason", denied_ro and denied_ro[0].get("reason") == "readonly", str(denied_ro))
        check("readonly 回填错误明确",
              json.loads(tool_msgs_ro[0]["content"]).get("error") == "只读模式禁止写操作",
              tool_msgs_ro[0]["content"])

        # ask：用户拒绝 → 不执行
        cfg_ask = copy.deepcopy(base_cfg)
        cfg_ask["permission_mode"] = "ask"
        asked_no = []
        llm_no = _FakeLLM([_reply("", [_tc("w2", "write_thing", {})], finish_reason="tool_calls"),
                           _reply("完成")])
        s_no = AC.AgentSession(profile=None, config=cfg_ask, llm=llm_no, tools=[tool],
                               memory=mem, skills=reg,
                               confirm_write=lambda n, a: asked_no.append(n) or False,
                               history=[])
        r_no = s_no.run("写一下")
        check("ask 拒绝前询问 confirm_write", asked_no == ["write_thing"], str(asked_no))
        check("ask 拒绝后不执行", log["called"] == 0 and r_no["tool_calls"][0]["ok"] is False)

        # ask：用户批准 → 执行
        asked_yes = []
        llm_yes = _FakeLLM([_reply("", [_tc("w3", "write_thing", {})], finish_reason="tool_calls"),
                            _reply("完成")])
        s_yes = AC.AgentSession(profile=None, config=cfg_ask, llm=llm_yes, tools=[tool],
                                memory=mem, skills=reg,
                                confirm_write=lambda n, a: asked_yes.append(n) or True,
                                history=[])
        r_yes = s_yes.run("写一下")
        check("ask 批准后执行", asked_yes == ["write_thing"] and log["called"] == 1
              and r_yes["tool_calls"][0]["ok"] is True)

        # auto：不询问直接执行
        cfg_auto = copy.deepcopy(base_cfg)
        cfg_auto["permission_mode"] = "auto"
        asked_auto = []
        llm_auto = _FakeLLM([_reply("", [_tc("w4", "write_thing", {})], finish_reason="tool_calls"),
                             _reply("完成")])
        s_auto2 = AC.AgentSession(profile=None, config=cfg_auto, llm=llm_auto, tools=[tool],
                                  memory=mem, skills=reg,
                                  confirm_write=lambda n, a: asked_auto.append(n) or False,
                                  history=[])
        s_auto2.run("写一下")
        check("auto 跳过 confirm_write 直接执行",
              asked_auto == [] and log["called"] == 2)

        # thinking → reasoning_effort
        captured = []

        def fake_client(*args, **kwargs):
            captured.append(kwargs)
            return ("client", args, kwargs)

        with patch.object(AC_SESSION, "LLMClient", fake_client):
            cfg_off = copy.deepcopy(base_cfg)
            cfg_off["thinking_enabled"] = False
            cfg_off["thinking_level"] = "high"
            AC.AgentSession(profile=PROFILE, config=cfg_off, tools=[], memory=mem, skills=reg)
            check("thinking 关闭 → reasoning_effort=None",
                  captured and captured[-1].get("reasoning_effort") is None, str(captured[-1:]))

            cfg_high = copy.deepcopy(base_cfg)
            cfg_high["thinking_enabled"] = True
            cfg_high["thinking_level"] = "high"
            s_think = AC.AgentSession(profile=PROFILE, config=cfg_high, tools=[], memory=mem, skills=reg)
            check("thinking 开启 high → reasoning_effort=high",
                  captured and captured[-1].get("reasoning_effort") == "high", str(captured[-1:]))
            s_think.set_profile(dict(PROFILE))
            check("set_profile 重新构造仍带 reasoning_effort",
                  len(captured) >= 3 and captured[-1].get("reasoning_effort") == "high")

            cfg_bad = copy.deepcopy(base_cfg)
            cfg_bad["thinking_enabled"] = True
            cfg_bad["thinking_level"] = "bogus"
            AC.AgentSession(profile=PROFILE, config=cfg_bad, tools=[], memory=mem, skills=reg)
            check("thinking 非法等级回落 medium",
                  captured and captured[-1].get("reasoning_effort") == "medium")

        # usage 事件 + last_usage
        cfg_usage = copy.deepcopy(base_cfg)
        events_u = []
        llm_u = _FakeLLM([_reply("ok", usage={"prompt_tokens": 12, "completion_tokens": 3,
                                              "total_tokens": 15})])
        s_u = AC.AgentSession(profile=None, config=cfg_usage, llm=llm_u, tools=[],
                              memory=mem, skills=reg, on_event=events_u.append, history=[])
        r_u = s_u.run("hi")
        usage_events = [e for e in events_u if e.get("type") == "usage"]
        check("usage 事件发出", len(usage_events) == 1
              and usage_events[0]["usage"]["total_tokens"] == 15, str(usage_events))
        check("last_usage 记录", s_u.last_usage and s_u.last_usage.get("prompt_tokens") == 12)
        check("usage 事件不改变 run 返回键", set(r_u) == {"ok", "content", "messages", "error", "tool_calls"})


# ── [10] SessionStore ─────────────────────────────────────────────
def test_session_store():
    print("== [10] SessionStore ==")
    with tempfile.TemporaryDirectory(prefix="nw_agent_ss_") as tmp:
        path = Path(tmp) / "sessions.json"
        st = AC.SessionStore(str(path))
        check("初始为空", st.list_sessions() == [] and st.active() is None)
        a = st.create("会话A")
        b = st.create("会话B")
        check("create 持久化", path.is_file() and len(st.list_sessions()) == 2)
        check("active 指向最新", st.active()["id"] == b["id"])
        a["messages"] = [{"role": "user", "content": "hi"}]
        st.save(a)
        check("save 更新消息", st.load(a["id"])["messages"][0]["content"] == "hi")
        check("save 设为 active", st.active()["id"] == a["id"])
        check("list 最近更新在前", st.list_sessions()[0]["id"] == a["id"])
        check("list 含 message_count", st.list_sessions()[0]["message_count"] == 1)
        check("delete 成功", st.delete(b["id"]) is True)
        check("delete 不存在 → False", st.delete(b["id"]) is False)
        check("delete 后剩 1 个", len(st.list_sessions()) == 1)

        # 契约别名
        saved = st.save_session("s1", "标题1", [{"role": "user", "content": "q"}])
        check("save_session 返回会话", saved["id"] == "s1" and saved["title"] == "标题1" and len(saved["messages"]) == 1)
        loaded = st.load_session("s1")
        check("load_session 读回", loaded and loaded["title"] == "标题1" and loaded["messages"][0]["content"] == "q")
        saved2 = st.save_session("s1", "标题1改", [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}])
        check("同 id save_session 更新", len(st.load_session("s1")["messages"]) == 2 and saved2["title"] == "标题1改"
              and saved2["created"] == saved["created"])
        saved_new = st.save_session(None, "自动ID", [])
        check("save_session id 为空自动生成", saved_new["id"] and st.load_session(saved_new["id"]) is not None)
        check("load_session 未知 → None", st.load_session("nope") is None)
        check("delete_session 成功", st.delete_session("s1") is True and st.load_session("s1") is None)
        check("delete_session 不存在 → False", st.delete_session("s1") is False)
        path.write_text("broken", encoding="utf-8")
        check("损坏文件容错", st.list_sessions() == [])

    with _Sandbox() as db:
        st = AC.SessionStore()
        st.create("默认路径")
        check("默认路径 = data_path('agent_sessions.json')", (db / "agent_sessions.json").is_file())


# ── [9c] AgentMd 对话结束自动总结与触发检索 ──────────────────────
def test_agent_md_session_learning():
    print("== [9c] AgentMd 对话自动总结 / 分层经验库触发检索 ==")
    with _Sandbox() as db:
        reg = AC.SkillRegistry([str(Path(__file__).resolve().parent.parent / "agent_skills")])
        cfg = copy.deepcopy(AC.DEFAULT_AGENT_CONFIG)
        md_path = db / "learn" / "agent.md"
        md = AC.AgentMdStore(str(md_path))
        lesson_json = json.dumps([
            {
                "summary": "国网 CCO 详细版本用 240:62",
                "detail": "国网协议(7) 扩展命令 240:62（AFN=F0H F62），不要用南网 E800F032。",
                "tags": ["国网", "CCO"],
                "triggers": ["CCO 详细版本", "240:62"],
            }
        ], ensure_ascii=False)

        events = []
        llm = _FakeLLM(
            [_reply("已确认：国网 CCO 详细版本用 240:62。")],
            summary_replies=[_reply(lesson_json)],
        )
        sess = AC.AgentSession(
            profile=None, config=cfg, llm=llm, tools=[], memory=None, skills=reg,
            agent_md=md, on_event=events.append, history=[],
        )
        res = sess.run("怎么查国网 CCO 详细版本？")
        check("自动总结轮次成功返回", res["ok"] is True and res["content"] == "已确认：国网 CCO 详细版本用 240:62。")
        check("对话结束调用经验总结 LLM（非流式）",
              len(llm.summary_calls) == 1 and llm.summary_calls[0]["stream"] is False
              and llm.summary_calls[0]["tools"] is None,
              str(len(llm.summary_calls)))
        check("总结消息包含用户请求/回答/已有经验",
              "怎么查国网 CCO 详细版本" in llm.summary_calls[0]["messages"][1]["content"]
              and "已确认" in llm.summary_calls[0]["messages"][1]["content"])
        check("agent.md 已写入总结的经验",
              md_path.is_file() and "国网 CCO 详细版本用 240:62" in md_path.read_text(encoding="utf-8"))
        exp_list = md.list_experiences(include_detail=True)
        check("经验条目带标签/触发词/详情",
              len(exp_list) == 1 and exp_list[0]["tags"] == ["国网", "CCO"]
              and "240:62" in exp_list[0]["triggers"] and "E800F032" in exp_list[0]["detail"],
              str(exp_list)[:200])
        check("final 仍为最后事件", events[-1]["type"] == "final"
              and events[-2]["type"] == "assistant_complete")

        # 第二轮再次返回同一经验 → 去重合并，不重复添加
        llm.replies.append(_reply("再次确认。"))
        llm.summary_replies.append(_reply(json.dumps([
            {
                "summary": "国网 CCO 详细版本用 240:62",
                "detail": "补充：返回 TLV 常见 66 条 / 1919 字节。",
                "tags": "CCO,分页",
                "triggers": "CCO版本",
            }
        ], ensure_ascii=False)))
        res2 = sess.run("再查一次 CCO 版本")
        check("第二轮自动总结去重", res2["ok"] is True and len(md.list_experiences()) == 1,
              str(len(md.list_experiences())))
        merged = md.list_experiences(include_detail=True)[0]
        check("去重后详情/标签/触发词合并",
              "E800F032" in merged["detail"] and "1919" in merged["detail"]
              and "分页" in merged["tags"] and "CCO版本" in merged["triggers"],
              str(merged)[:260])

        # 分层压缩 + 下一轮自动触发经验库检索
        md2 = AC.AgentMdStore(str(db / "learn2" / "agent.md"),
                              max_chars=1600, detail_inline_chars=80)
        long_detail = (
            "国网 CCO 详细版本应使用协议7的 240:62（AFN=F0H F62），"
            "不要使用南网 E800F032；返回 TLV 条目约 66 条、1919 字节，"
            "长帧需要按 parse_ref 分页读完直到 has_more=false，再用表格完整展示。"
        )
        llm2 = _FakeLLM(
            [_reply("好的，本轮采用完整流程。")],
            summary_replies=[_reply(json.dumps([
                {
                    "summary": "国网 CCO 详细版本用 240:62 且长帧分页读完",
                    "detail": long_detail,
                    "tags": ["国网", "CCO", "分页"],
                    "triggers": ["CCO 详细版本", "240:62", "长帧分页"],
                }
            ], ensure_ascii=False))],
        )
        sess2 = AC.AgentSession(
            profile=None, config=cfg, llm=llm2, tools=[], memory=None, skills=reg,
            agent_md=md2, history=[],
        )
        sess2.run("记录 CCO 详细版本经验")
        ext_items = md2.list_experiences()
        check("超出 detail_inline_chars 自动分层到经验库",
              len(ext_items) == 1 and ext_items[0]["external"] is True
              and (md2.experience_dir / ext_items[0]["detail_file"]).is_file(),
              str(ext_items)[:200])
        md2_text = (db / "learn2" / "agent.md").read_text(encoding="utf-8")
        check("agent.md 保留摘要/触发词，体验库保存细节",
              "国网 CCO 详细版本用 240:62 且长帧分页读完" in md2_text
              and "CCO 详细版本" in md2_text and "长帧需要按 parse_ref 分页读完" not in md2_text)

        # 下一轮问题命中摘要触发词 → 自动从经验库注入详情
        llm3 = _FakeLLM([_reply("根据经验库，用 240:62 并分页读完。")])
        sess2.llm = llm3
        res3 = sess2.run("CCO 详细版本怎么读？")
        sys_msg = llm3.calls[0]["messages"][0]["content"]
        check("下一轮按 agent.md 摘要触发经验库详情加载",
              res3["ok"] is True and "相关经验详情" in sys_msg
              and "长帧需要按 parse_ref 分页读完" in sys_msg and "240:62" in sys_msg,
              sys_msg[-300:])

        # 总结器异常不影响主流程
        llm_fail = _FakeLLM(
            [_reply("正常回答")],
            summary_replies=[AC.LLMError("summary network boom")],
        )
        sess_fail = AC.AgentSession(
            profile=None, config=cfg, llm=llm_fail, tools=[], memory=None, skills=reg,
            agent_md=md, history=[],
        )
        res_fail = sess_fail.run("测试失败容错")
        check("总结器失败不破坏主回复",
              res_fail["ok"] is True and res_fail["content"] == "正常回答"
              and set(res_fail) == {"ok", "content", "messages", "error", "tool_calls"})

        # auto_learn=False：仍加载/创建 agent.md，但不调用总结器
        cfg_no_learn = copy.deepcopy(cfg)
        cfg_no_learn["agent_md"] = dict(cfg.get("agent_md") or {}, auto_learn=False)
        llm_nl = _FakeLLM([_reply("不总结")])
        sess_nl = AC.AgentSession(
            profile=None, config=cfg_no_learn, llm=llm_nl, memory=None, skills=reg,
            agent_md=md, history=[],
        )
        res_nl = sess_nl.run("hi")
        check("auto_learn=False 跳过经验总结调用",
              res_nl["ok"] is True and len(llm_nl.summary_calls) == 0)

        # stop_event 已置位：不调用总结器
        ev = threading.Event()
        llm_stop = _FakeLLM([_reply("已停止")], summary_replies=[_reply(lesson_json)])
        sess_stop = AC.AgentSession(
            profile=None, config=cfg, llm=llm_stop, tools=[], memory=None, skills=reg,
            agent_md=md, history=[],
        )

        def reply_and_stop(messages, on_delta, stop_event):
            if on_delta:
                on_delta("已停止")
            ev.set()
            return _reply("已停止")

        llm_stop.replies = [reply_and_stop]
        sess_stop.run("取消后不总结", stop_event=ev)
        check("stop_event 置位时不调用经验总结器", len(llm_stop.summary_calls) == 0)

    with _Sandbox() as db2:
        cfg_off = copy.deepcopy(AC.DEFAULT_AGENT_CONFIG)
        cfg_off["agent_md"] = dict(cfg_off.get("agent_md") or {}, enabled=False)
        llm_off = _FakeLLM([_reply("ok")])
        sess_off = AC.AgentSession(
            profile=None, config=cfg_off, llm=llm_off, memory=None, skills=None,
            on_event=None, history=[],
        )
        res_off = sess_off.run("hi")
        check("agent_md.enabled=False 不自动创建/不加载经验工具",
              res_off["ok"] is True
              and not (db2 / "agent" / "agent.md").exists()
              and not any(t.name.startswith("experience_") for t in sess_off.tools)
              and len(llm_off.summary_calls) == 0)


def main():
    test_exports()
    test_config()
    test_profiles()
    test_memory()
    test_agent_md()
    test_skills()
    test_tools()
    test_system_prompt()
    test_llm_client()
    test_agent_session()
    test_permissions_and_thinking()
    test_agent_md_session_learning()
    test_session_store()
    print(f"\n==== 结果: PASS={PASS} FAIL={FAIL} ====")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
