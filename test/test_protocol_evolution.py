# -*- coding: utf-8 -*-
"""协议自进化（文档检索 / overlay / 本地解析脚本 / 诊断）回归测试（独立脚本）。

运行: python test/test_protocol_evolution.py
"""

import _path_setup  # noqa: E402,F401 —— 项目根加入 sys.path

import json  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import app_paths  # noqa: E402
import agent_core.config as AC  # noqa: E402
import mcp_service as S  # noqa: E402
import protocol_docs_index as DI  # noqa: E402
import protocol_overlay as OV  # noqa: E402
import protocol_plugin as PL  # noqa: E402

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


SOUTH = "68 0E 00 00 00 00 01 00 01 E8 00 05 EF 16"
SOUTH_DATA = bytes.fromhex(SOUTH.replace(" ", ""))


class Sandbox:
    def __enter__(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="nw_evolve_test_"))
        self.docs = self.tmp / "docs"
        self.docs.mkdir()
        (self.docs / "proto.md").write_text(
            "# 南网示例协议\n\n## 字段定义\n\n字段A 位于偏移 12，2 字节，大端。\n",
            encoding="utf-8",
        )
        self._orig_data_path = app_paths.data_path
        self._orig_load_cfg = AC.load_agent_config
        app_paths.data_path = lambda name: self.tmp / name
        cfg = json.loads(json.dumps(AC.DEFAULT_AGENT_CONFIG))
        cfg["evolution"]["docs_dirs"] = [str(self.docs)]
        AC.load_agent_config = lambda path=None: json.loads(json.dumps(cfg))
        return self

    def __exit__(self, *exc):
        app_paths.data_path = self._orig_data_path
        AC.load_agent_config = self._orig_load_cfg
        shutil.rmtree(self.tmp, ignore_errors=True)
        return False


# ── [1] 文档索引 ─────────────────────────────────────────────

def test_docs_index():
    print("== [1] 协议文档索引 ==")
    with Sandbox() as sb:
        idx = DI.ProtocolDocsIndex(repo_root=sb.tmp, extra_dirs=[sb.docs], index_path=sb.tmp / "d.sqlite")
        st = idx.status(rebuild=True)
        check("构建索引成功", st.get("ok") and st.get("built") and st.get("doc_count") == 1, str(st))
        res = idx.search("字段A 偏移 12", limit=5)
        check("中文+数字检索命中", res.get("ok") and res.get("hits"), str(res)[:300])
        if res.get("hits"):
            hit = res["hits"][0]
            check("命中带章节/行号/片段", hit.get("heading") == "字段定义" and hit.get("start_line", 0) > 0 and "字段A" in hit.get("snippet", ""), str(hit))
            sec = idx.get_section(hit["doc_path"], heading="字段定义")
            check("按章节读取原文", sec.get("ok") and "字段A" in sec.get("text", ""), str(sec)[:200])
        bad = idx.get_section("../../outside.md")
        check("拒绝越界路径", bad.get("ok") is False, str(bad)[:120])


# ── [2] overlay 规则 ─────────────────────────────────────────

def test_overlay_rules():
    print("== [2] overlay 规则 ==")
    with Sandbox():
        # 字段解码矩阵
        data = bytes.fromhex("01 02 03 04 31 32 33 34 12 34 9A BC")
        f_uint = OV.decode_field(data, {"name": "u", "offset": 0, "length": 2, "dtype": "uint", "endian": "big"})
        check("uint 大端", f_uint["解析值"] == "258", str(f_uint))
        f_le = OV.decode_field(data, {"name": "le", "offset": 0, "length": 2, "dtype": "uint", "endian": "little"})
        check("uint 小端", f_le["解析值"] == "513", str(f_le))
        f_ascii = OV.decode_field(data, {"name": "s", "offset": 4, "length": 4, "dtype": "ascii"})
        check("ascii", f_ascii["解析值"] == "1234", str(f_ascii))
        f_bcd = OV.decode_field(data, {"name": "b", "offset": 8, "length": 2, "dtype": "bcd"})
        check("BCD", f_bcd["解析值"] == "1234", str(f_bcd))
        f_bits = OV.decode_field(data, {"name": "bits", "offset": 10, "length": 2, "dtype": "uint", "endian": "big", "bit_offset": 12, "bit_length": 4, "enum": {"9": "九"}})
        check("位域+枚举", f_bits["解析值"] == "九", str(f_bits))
        f_scale = OV.decode_field(data, {"name": "sc", "offset": 0, "length": 1, "dtype": "uint", "scale": 0.5, "unit": "V"})
        check("scale+unit", f_scale["解析值"] == "0.5 V", str(f_scale))

        # merge_rows：append 跳过重叠、allow_overlap 允许；replace 替换
        base = [("A", "00", "0", "", 0, 0, False)]
        merged, st1 = OV.merge_rows(base, [("B", "", "", "", 0, 0, False)])
        check("append 跳过重叠", st1["rows_added"] == 0 and len(merged) == 1, str(st1))
        merged, st2 = OV.merge_rows(base, [("B", "", "", "", 0, 0, False)], allow_overlap=True)
        check("allow_overlap 允许脚本补充", st2["rows_added"] == 1 and len(merged) == 2, str(st2))
        merged, st3 = OV.merge_rows(base, [("B", "", "", "", 0, 0, False)], replace=True)
        check("replace 替换重叠行", st3["rows_replaced"] == 1 and len(merged) == 1 and merged[0][0] == "B", str(st3))

        # propose → validate → promote → parse → rollback
        made = S.propose_overlay(
            protocol=0, name="测试字段规则", apply_mode="replace",
            match={"prefix": "68 0E"},
            fields=[{
                "name": "测试字段", "offset": 12, "length": 2, "dtype": "uint",
                "endian": "big", "description": "文档字段A",
                "source": {"doc": "docs/proto.md", "heading": "字段定义", "line": 5},
            }],
            dictionary=[{"code": "F0F0F0F0", "name": "测试DI"}],
            examples=[{"frame_hex": SOUTH, "expect_rows": [{"字段": "测试字段", "解析值": "61206"}]}],
            source_docs=["docs/proto.md"], id="ov_smoke",
        )
        check("propose_overlay 成功", made.get("ok") and made.get("status") == "candidate", str(made)[:240])
        cand = S.list_evolution_assets(kind="overlay", protocol=0)
        check("候选不生效（列表可见）", any(x["id"] == "ov_smoke" for x in cand.get("overlays", [])), str(cand)[:200])
        r = S.parse_frame(SOUTH, 0)
        check("candidate 阶段 parse 不应用", not any(x["字段"] == "测试字段" for x in r.get("rows", [])), str(r.get("overlays")))

        val = S.validate_overlay(overlay_id="ov_smoke")
        check("validate_overlay 通过", val.get("ok") and val.get("valid") is True, str(val)[:400])
        bad = S.promote_overlay("no_such_id")
        check("提升不存在 id 报错", bad.get("ok") is False, str(bad)[:120])
        promoted = S.promote_overlay("ov_smoke")
        check("promote_overlay 生效", promoted.get("ok") and promoted.get("status") == "active", str(promoted)[:240])

        r = S.parse_frame(SOUTH, 0)
        check("active overlay 参与解析", any(x["字段"] == "测试字段" and x["解析值"] == "61206" for x in r.get("rows", [])), str(r.get("rows"))[:300])
        check("parse 返回 overlays 元数据", bool(r.get("overlays")), str(r.get("overlays")))
        ld = S.lookup_dictionary(0, "F0F0F0F0")
        check("active overlay 字典合并", ld.get("ok") and any(x.get("name") == "测试DI" for x in ld.get("items", [])), str(ld)[:300])

        rb = S.rollback_evolution_asset("overlay", "ov_smoke")
        check("rollback overlay 成功", rb.get("ok") and rb.get("status") == "candidate", str(rb))
        r2 = S.parse_frame(SOUTH, 0)
        check("回滚后不再应用", not any(x["字段"] == "测试字段" for x in r2.get("rows", [])), str(r2.get("rows"))[:200])

        # 验证失败：缺样例的字段规则不能提升
        made2 = S.propose_overlay(protocol=0, name="无样例规则", fields=[{"name": "X", "offset": 0, "length": 1, "dtype": "hex"}], id="ov_bad")
        check("propose 无样例也写候选", made2.get("ok"), str(made2)[:200])
        val2 = S.validate_overlay(overlay_id="ov_bad")
        check("无样例字段规则验证失败", val2.get("ok") and val2.get("valid") is False, str(val2)[:300])
        prom2 = S.promote_overlay("ov_bad")
        check("验证失败拒绝提升", prom2.get("ok") is False and "验证未通过" in prom2.get("error", ""), str(prom2)[:200])


# ── [3] 本地解析脚本插件 ─────────────────────────────────────

def test_parser_plugins():
    print("== [3] 本地解析脚本插件 ==")
    with Sandbox():
        code_post = '''
def parse(frame_hex, protocol=0, parse_level=None, context=None):
    return {"rows": [{"字段": "脚本字段", "原始值": "00", "解析值": "123", "说明": "来自脚本", "起始偏移": 0, "结束偏移": 0}], "status": "成功"}
'''
        made = S.propose_parser_plugin(
            protocol=0, name="post 脚本", code=code_post, mode="post",
            examples=[{"frame_hex": SOUTH, "expect_rows": [{"字段": "脚本字段", "解析值": "123"}]}],
            id="pl_post",
        )
        check("propose post 脚本成功", made.get("ok") and made.get("status") == "candidate", str(made)[:240])
        val = S.validate_parser_plugin("pl_post")
        check("post 脚本验证通过", val.get("ok") and val.get("valid") is True, str(val)[:500])
        prom = S.promote_parser_plugin("pl_post")
        check("post 脚本提升成功", prom.get("ok") and prom.get("status") == "active", str(prom)[:240])
        r = S.parse_frame(SOUTH, 0)
        check("post 脚本参与解析", any(x["字段"] == "脚本字段" for x in r.get("rows", [])), str(r.get("rows"))[:300])
        check("parse 返回 plugins 元数据", bool(r.get("plugins")), str(r.get("plugins")))
        rb = S.rollback_evolution_asset("plugin", "pl_post")
        check("rollback 插件成功", rb.get("ok") and rb.get("status") == "candidate", str(rb))
        r2 = S.parse_frame(SOUTH, 0)
        check("插件回滚后不再调用", not any(x["字段"] == "脚本字段" for x in r2.get("rows", [])), str(r2.get("rows"))[:200])

        code_replace = '''
def parse(frame_hex, protocol=0, parse_level=None, context=None):
    return {"rows": [{"字段": "替换字段", "原始值": frame_hex[:2], "解析值": "ok", "说明": "replace", "起始偏移": 0, "结束偏移": 0}], "status": "成功", "summary": "script-summary"}
'''
        made = S.propose_parser_plugin(
            protocol=0, name="replace 脚本", code=code_replace, mode="replace",
            match={"prefix": "68 0E"},
            examples=[{"frame_hex": SOUTH, "expect_rows": [{"字段": "替换字段", "解析值": "ok"}]}],
            id="pl_replace",
        )
        check("propose replace 脚本成功", made.get("ok"), str(made)[:200])
        val = S.validate_parser_plugin("pl_replace")
        check("replace 脚本验证通过", val.get("ok") and val.get("valid") is True, str(val)[:500])
        check("replace 脚本提升成功", S.promote_parser_plugin("pl_replace").get("ok"))
        r = S.parse_frame(SOUTH, 0)
        check("replace 脚本接管帧解析", r.get("ok") and [x["字段"] for x in r.get("rows", [])] == ["替换字段"], str(r.get("rows"))[:200])

        # 不安全脚本被拒
        bad = S.propose_parser_plugin(protocol=0, name="bad", code="import os\ndef parse(frame_hex, protocol=0, parse_level=None, context=None):\n    return []\n")
        check("禁止 import os", bad.get("ok") is False and "禁止" in bad.get("error", ""), str(bad)[:200])
        bad2 = S.propose_parser_plugin(protocol=0, name="bad2", code="def parse(frame_hex, protocol=0, parse_level=None, context=None):\n    open('x','w')\n    return []\n")
        check("禁止 open()", bad2.get("ok") is False and "禁止" in bad2.get("error", ""), str(bad2)[:200])

        # 超时脚本验证失败
        code_timeout = '''
def parse(frame_hex, protocol=0, parse_level=None, context=None):
    while True:
        pass
'''
        made = S.propose_parser_plugin(
            protocol=0, name="timeout 脚本", code=code_timeout, mode="post",
            timeout_s=0.2,
            examples=[{"frame_hex": SOUTH, "expect_rows": []}],
            id="pl_timeout",
        )
        check("propose timeout 脚本成功", made.get("ok"), str(made)[:200])
        val = S.validate_parser_plugin("pl_timeout", include_regression=False)
        check("超时脚本验证失败并给超时原因", val.get("ok") and val.get("valid") is False and any("超时" in str(x) for x in (val.get("errors") or [])), str(val)[:300])


# ── [4] 诊断与工具接线 ───────────────────────────────────────

def test_diagnose_and_wiring():
    print("== [4] 诊断 / 工具接线 ==")
    with Sandbox():
        diag = S.diagnose_frame(SOUTH, 0)
        check("diagnose_frame 返回诊断", diag.get("ok") and diag.get("protocol") == 0 and "uncovered" in diag, str(diag)[:240])
        check("diagnose 返回建议", bool(diag.get("suggestions")), str(diag.get("suggestions")))

        # 解析失败帧也有诊断（坏帧），并带文档命中
        bad = S.diagnose_frame("68 00 00 00 16", 0)
        check("坏帧诊断不崩", isinstance(bad, dict) and "ok" in bad, str(bad)[:200])
        check("失败帧诊断带文档命中", bool(bad.get("doc_hits")), str(bad.get("doc_hits"))[:200])

        # MCP 工具接线
        import mcp_server
        expected_new = {
            "diagnose_frame", "search_protocol_docs", "get_doc_section",
            "list_evolution_assets", "propose_overlay", "validate_overlay",
            "promote_overlay", "propose_parser_plugin", "validate_parser_plugin",
            "promote_parser_plugin", "rollback_evolution_asset",
        }
        check("mcp_server 已注册进化工具", expected_new <= set(mcp_server._DIRECT_CALLS.keys()), str(sorted(set(mcp_server._DIRECT_CALLS) & expected_new)))

        # 工具 schema 能被 agent_core 内省（无 fastmcp 也可）
        from agent_core.tool_registry import build_builtin_tools, build_tool_schemas
        tools = build_builtin_tools(include_agent_tools=False)
        names = {t.name for t in tools}
        check("agent_core 内省到进化工具", expected_new <= names, str(sorted(names & expected_new)))
        schemas = build_tool_schemas([t for t in tools if t.name == "propose_overlay"])
        check("propose_overlay 生成 schema", bool(schemas) and "parameters" in schemas[0]["function"], str(schemas)[:200])

        # 写入类工具在 _WRITE_TOOLS 中（桌面 Agent 会触发确认）
        import agent_core.tool_registry as TR
        write_names = {"propose_overlay", "promote_overlay", "propose_parser_plugin", "promote_parser_plugin", "rollback_evolution_asset"}
        check("写入类进化工具标记为 writes", write_names <= TR._WRITE_TOOLS, str(TR._WRITE_TOOLS))


# ── [5] agent 配置递归合并 ───────────────────────────────────

def test_agent_config_deep_merge():
    print("== [5] agent 配置 evolution 默认值/递归合并 ==")
    with tempfile.TemporaryDirectory(prefix="nw_agent_cfg_") as td:
        p = Path(td) / "agent_config.json"
        p.write_text(json.dumps({"evolution": {"auto_promote": True}}, ensure_ascii=False), encoding="utf-8")
        cfg = AC.load_agent_config(str(p))
        evo = cfg.get("evolution") or {}
        check("默认 docs_dirs 保留", isinstance(evo.get("docs_dirs"), list) and "docs" in evo.get("docs_dirs", []), str(evo))
        check("用户 auto_promote 覆盖生效", evo.get("auto_promote") is True, str(evo))
        check("默认 plugin_timeout_s 保留", evo.get("plugin_timeout_s") == 5.0, str(evo))


def test_auto_promote_and_enabled():
    print("== [6] evolution.auto_promote / enabled ==")
    with Sandbox():
        cfg = json.loads(json.dumps(AC.DEFAULT_AGENT_CONFIG))
        cfg["evolution"]["auto_promote"] = True
        cfg["evolution"]["min_confidence"] = 0.8
        AC.load_agent_config = lambda path=None: json.loads(json.dumps(cfg))
        S._EVO_CFG_CACHE.update(path=None, mtime=None, value={})
        made = S.propose_overlay(
            protocol=0, name="自动提升", apply_mode="replace",
            match={"prefix": "68 0E"},
            fields=[{"name": "自动字段", "offset": 12, "length": 2, "dtype": "uint", "endian": "big"}],
            examples=[{"frame_hex": SOUTH, "expect_rows": [{"字段": "自动字段", "解析值": "61206"}]}],
            confidence=0.9, id="ov_auto",
        )
        check("auto_promote+高置信度 → active", made.get("ok") and made.get("auto_promoted") is True and made.get("status") == "active", str(made)[:300])
        r = S.parse_frame(SOUTH, 0)
        check("自动提升后立即生效", any(x["字段"] == "自动字段" for x in r.get("rows", [])), str(r.get("rows"))[:200])

        made_low = S.propose_overlay(
            protocol=0, name="低置信度", apply_mode="replace",
            fields=[{"name": "低置信字段", "offset": 0, "length": 1, "dtype": "hex"}],
            examples=[{"frame_hex": SOUTH, "expect_rows": [{"字段": "低置信字段", "解析值": "68"}]}],
            confidence=0.5, id="ov_low",
        )
        check("auto_promote 但置信度低 → candidate", made_low.get("ok") and made_low.get("status") == "candidate" and "confidence" in made_low.get("auto_promote_error", ""), str(made_low)[:300])

        code_auto = '''
def parse(frame_hex, protocol=0, parse_level=None, context=None):
    return {"rows": [{"字段": "自动脚本字段", "原始值": "00", "解析值": "1", "说明": "", "起始偏移": None, "结束偏移": None}], "status": "成功"}
'''
        made_pl = S.propose_parser_plugin(
            protocol=0, name="自动脚本", code=code_auto, mode="post",
            examples=[{"frame_hex": SOUTH, "expect_rows": [{"字段": "自动脚本字段", "解析值": "1"}]}],
            id="pl_auto",
        )
        check("插件 auto_promote → active", made_pl.get("ok") and made_pl.get("auto_promoted") is True and made_pl.get("status") == "active", str(made_pl)[:300])
        r = S.parse_frame(SOUTH, 0)
        check("插件自动提升后立即生效", any(x["字段"] == "自动脚本字段" for x in r.get("rows", [])), str(r.get("rows"))[:200])

        cfg["evolution"]["enabled"] = False
        S._EVO_CFG_CACHE.update(path=None, mtime=None, value={})
        r = S.parse_frame(SOUTH, 0)
        check("evolution.enabled=false 时不再应用资产", not any(x["字段"] in ("自动字段", "自动脚本字段") for x in r.get("rows", [])), str(r.get("rows"))[:200])


def main():
    test_docs_index()
    test_overlay_rules()
    test_parser_plugins()
    test_diagnose_and_wiring()
    test_agent_config_deep_merge()
    test_auto_promote_and_enabled()
    print("=" * 60)
    print(f"PASS={PASS} FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
