# -*- coding: utf-8 -*-
"""MCP 服务器（mcp_service.py / mcp_server.py）回归测试（独立脚本）。

覆盖：
  [1] 协议清单与别名解析：16 个协议、组帧能力集合、resolve_protocol
  [2] hex 输入容错：空格/换行/0x 前缀/日志前缀取最长 hex 段/奇数位报错
  [3] 协议自动识别：南网/645/698.45/南网上行/Modbus/HDLC
  [4] parse_frame：多协议真帧解析（0/6/8/9/14/15 + HDC 1.0 ED 包装帧），
      失败帧 status=失败、非法输入 ok=False、自动识别协议
  [5] extract_frames / parse_stream：多帧提取 + 逐帧摘要 + 自动猜协议
  [6] validate_frame：合法帧 valid=True，改坏校验和 valid=False
  [7] list_frame_commands / get_frame_command_schema：九个组帧协议全覆盖
  [8] generate_frame 闭环：九协议组帧 → 自动回读自检 status=成功 → parse_frame 再解析成功
  [9] replace_frame_address：645 改表地址并重算校验（校验器通过）、不支持协议可读报错
  [10] lookup_dictionary：645 DI / 698 OI / 南网上行 DI
  [11] MCP 接线：mcp_server 注册 54 个工具、--list-tools 子进程输出可解析

运行: python test/test_mcp_server.py
"""

import sys

import _path_setup  # noqa: E402,F401 —— 路径引导

import asyncio  # noqa: E402
import importlib.util  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import subprocess  # noqa: E402

import mcp_service as S  # noqa: E402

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
DLT645_FRAME = "68 33 00 00 00 00 00 68 11 04 33 33 34 33 E5 16"
MODBUS_FRAME = "01 03 00 00 00 02 C4 0B"


# ── [1] 协议清单 ──────────────────────────────────────────────────────
def test_protocols():
    print("== [1] 协议清单与别名 ==")
    info = S.list_protocols()
    check("ok=True", info.get("ok") is True)
    check("协议数=16", info.get("protocol_count") == 16, str(info.get("protocol_count")))
    by_idx = {p["index"]: p for p in info["protocols"]}
    check("索引 0~15 连续", sorted(by_idx) == list(range(16)))
    gen = sorted(p["index"] for p in info["protocols"] if p["can_generate_frame"])
    check("组帧协议集合 = {0,6,7,8,9,12,13,14,15}", gen == [0, 6, 7, 8, 9, 12, 13, 14, 15], str(gen))
    check("0 南网 can_validate", by_idx[0]["can_validate"] is True)
    check("9 有解析级别", "auto" in by_idx[9]["parse_levels"])
    check("8 有解析级别", set(by_idx[8]["parse_levels"]) == {"auto", "frame", "apdu", "data"})

    check("别名 南网→0", S.resolve_protocol("南网") == 0)
    check("别名 645→6", S.resolve_protocol("645") == 6)
    check("别名 698→8", S.resolve_protocol("698") == 8)
    check("数字串 '14'→14", S.resolve_protocol("14") == 14)
    for bad in ("不存在协议", 99, -1, True):
        try:
            S.resolve_protocol(bad)
            check(f"非法协议 {bad!r} 应报错", False)
        except ValueError:
            check(f"非法协议 {bad!r} 报错", True)


# ── [2] hex 输入容错 ──────────────────────────────────────────────────
def test_hex_input():
    print("== [2] hex 输入容错 ==")
    d1, h1 = S.parse_hex_text(SOUTH_FRAME)
    d2, h2 = S.parse_hex_text("680e00000000010001e80005ef16")
    d3, h3 = S.parse_hex_text("0x68, 0x0E, 0x00\n0x00 0x00 0x00 0x01 0x00 0x01 0xE8 0x00 0x05 0xEF 0x16")
    check("空格/无分隔/0x 三种写法等价", d1 == d2 == d3 and h1 == h2 == h3)
    check("bytes 输入", S.parse_hex_text(d1)[0] == d1)
    d4, _ = S.parse_hex_text("15:49:51 254 -> 接收机 Has Get " + SOUTH_FRAME + " tail")
    check("日志前缀取最长 hex 段", d4 == d1, d4.hex())
    for bad in ("", "68 0", "zz zz"):
        try:
            S.parse_hex_text(bad)
            check(f"非法 hex {bad!r} 应报错", False)
        except ValueError:
            check(f"非法 hex {bad!r} 报错", True)


# ── [3] 协议自动识别 ──────────────────────────────────────────────────
def test_detect():
    print("== [3] 协议自动识别 ==")
    check("南网帧 → 0", S.detect_protocol(SOUTH_FRAME)["protocol"] == 0)
    check("645 帧 → 6", S.detect_protocol(DLT645_FRAME)["protocol"] == 6)
    g8 = S.generate_frame(8, "GET-Request/get_normal", {"fields": {"OI": "4300"}})
    d8 = S.detect_protocol(g8["frame_hex"])
    check("698 帧 → 8", d8["protocol"] == 8, str(d8))
    g14 = S.generate_frame(14, "tpl:0")
    d14 = S.detect_protocol(g14["frame_hex"])
    check("南网上行帧 → 14", d14["protocol"] == 14, str(d14))
    d15 = S.detect_protocol(MODBUS_FRAME)
    check("Modbus RTU 帧 → 15", d15["protocol"] == 15, str(d15))
    d2 = S.detect_protocol("7E A0 07 01 01 93 12 34 7E")
    check("HDLC 7E 开头 → 2", d2["protocol"] == 2, str(d2))
    check("非 hex 输入 ok=False", S.detect_protocol("hello world")["ok"] is False)
    check("检测结果带 reason", bool(S.detect_protocol(SOUTH_FRAME).get("reason")))


# ── [4] parse_frame ───────────────────────────────────────────────────
def test_parse_frame():
    print("== [4] parse_frame ==")
    r = S.parse_frame(SOUTH_FRAME, 0)
    check("南网解析成功", r["ok"] and r["status"] == "成功", str(r)[:200])
    check("南网 rows 非空且带统一字段", r["row_count"] > 0 and all(
        set(x) >= {"字段", "原始值", "解析值", "说明", "起始偏移", "结束偏移", "子字段"}
        for x in r["rows"]
    ))
    check("南网摘要/帧类型", bool(r["summary"]) and r["frame_type"] == "确认")

    r = S.parse_frame(DLT645_FRAME, "645")
    check("645 解析成功", r["ok"] and r["status"] == "成功" and r["protocol"] == 6)
    check("645 摘要含表号", "000000000033" in r["summary"], r["summary"])

    r = S.parse_frame(SOUTH_FRAME)  # 自动识别
    check("protocol 留空自动识别南网", r["ok"] and r["protocol"] == 0 and "detected" in r)
    r = S.parse_frame(DLT645_FRAME)
    check("protocol 留空自动识别 645", r["ok"] and r["protocol"] == 6)

    r = S.parse_frame(MODBUS_FRAME, 15)
    check("Modbus 解析成功", r["ok"] and r["status"] == "成功")

    g8 = S.generate_frame(8, "GET-Request/get_normal", {"fields": {"OI": "4300", "属性标识": 2, "索引": 0}})
    r = S.parse_frame(g8["frame_hex"], 8)
    check("698 解析成功", r["ok"] and r["status"] == "成功", r.get("summary"))

    g14 = S.generate_frame(14, "tpl:0")
    r = S.parse_frame(g14["frame_hex"], 14)
    check("南网上行解析成功", r["ok"] and r["status"] == "成功")

    g9 = S.generate_frame(9, "loopback")
    r = S.parse_frame(g9["frame_hex"], 9)
    check("新一代应用层帧解析成功", r["ok"] and r["status"] == "成功", r.get("summary"))
    g9link = S.generate_frame(9, "link", {"msdu_payload": bytes.fromhex(g9["frame_hex"].replace(" ", ""))})
    r = S.parse_frame(g9link["frame_hex"], 9)
    check("新一代链路层 MPDU 解析成功", r["ok"] and r["status"] == "成功", r.get("summary"))

    # HDC 1.0 ED 包装真帧（test/hdc10_tcp_ed_frames.py 固件）
    spec = importlib.util.spec_from_file_location(
        "hdc10_tcp_ed_frames", os.path.join(os.path.dirname(__file__), "hdc10_tcp_ed_frames.py")
    )
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    ed_hex = m.FRAMES[0][1]
    r = S.parse_frame(ed_hex, 11)
    check("HDC 1.0 ED 包装帧解析成功", r["ok"] and r["status"] == "成功", str(r.get("summary"))[:80])
    check("ED 包装头已解出", bool(r.get("ed_wrapper")) and r["ed_wrapper"].get("has_business") is True)
    check("ED 头行 + 业务行合并", r["row_count"] > 30, str(r["row_count"]))

    r = S.parse_frame("68 00 00 00 16", 0)
    check("坏帧 status=失败 且带原因", r["ok"] and r["status"] == "失败" and bool(r["summary"]), str(r)[:200])

    r = S.parse_frame("not hex", 0)
    check("非法输入 ok=False", r["ok"] is False and "error" in r)

    r = S.parse_frame(SOUTH_FRAME, 0, include_rows=False, max_rows=3)
    check("include_rows=False 不返回 rows", "rows" not in r)

    r = S.parse_frame(SOUTH_FRAME, 0, max_rows=3)
    check("max_rows 截断并标记", len(r["rows"]) == 3 and r.get("rows_truncated") is True and r["row_count"] > 3)

    r = S.parse_frame(SOUTH_FRAME, 0, verify=True)
    check("verify=True 附带校验结果", r.get("validation", {}).get("valid") is True)

    r = S.parse_frame(SOUTH_FRAME, 0, include_parsed=True)
    check("include_parsed=True 附带结构化 parse()", isinstance(r.get("parsed"), dict), str(r.get("parsed_error")))

    # parse_ref 分页：先取 3 行，再按 row_offset 续读直到 has_more=false
    p1 = S.parse_frame(SOUTH_FRAME, 0, max_rows=3)
    ref = p1.get("parse_ref")
    check("parse_frame 返回 parse_ref + has_more/next_row_offset",
          bool(ref) and p1.get("has_more") is True
          and p1.get("next_row_offset") == 3 and p1.get("rows_truncated") is True,
          str(p1)[:200])
    p2 = S.parse_frame(parse_ref=ref, row_offset=p1["next_row_offset"], max_rows=10)
    check("parse_ref 分页页 ok（不重传 frame_hex）",
          p2.get("ok") is True and p2.get("from_parse_ref") is True
          and p2.get("frame_hex_omitted") is True and "frame_hex" not in p2,
          str(p2)[:200])
    merged = list(p1.get("rows") or []) + list(p2.get("rows") or [])
    next_off = p2.get("next_row_offset")
    for _ in range(20):
        if not next_off or next_off >= p1["row_count"]:
            break
        page = S.parse_frame(parse_ref=ref, row_offset=next_off, max_rows=50)
        merged.extend(page.get("rows") or [])
        next_off = page.get("next_row_offset") if page.get("has_more") else None
    check("parse_ref 分页合并行数 = row_count",
          len(merged) == p1.get("row_count"),
          f"{len(merged)} vs {p1.get('row_count')}")
    bad_ref = S.parse_frame(parse_ref="no-such-ref")
    check("无效 parse_ref 可读报错",
          bad_ref.get("ok") is False and "parse_ref" in bad_ref.get("error", ""))


# ── [5] 帧提取 / 流式解析 ──────────────────────────────────────────────
def test_extract_and_stream():
    print("== [5] extract_frames / parse_stream ==")
    log = (
        "2026-12-26 10:00:00 发送 " + SOUTH_FRAME + "\n"
        "2026-12-26 10:00:01 接收 " + SOUTH_FRAME + "\n"
        "无关日志行\n"
    )
    ex = S.extract_frames(log, 0)
    check("南网日志提取 2 帧", ex["ok"] and ex["frame_count"] == 2, str(ex.get("frame_count")))
    check("帧 hex 去空格输出", ex["frames"][0]["frame_hex"] == SOUTH_FRAME)

    st = S.parse_stream(log, 0)
    check("parse_stream 成功 2 帧", st["ok"] and st["frame_count"] == 2 and st["success_count"] == 2 and st["failed_count"] == 0)
    check("每帧带摘要", all(f.get("summary") for f in st["frames"]))

    st_rows = S.parse_stream(log, 0, include_rows=True, max_rows=5)
    check("include_rows=True 每帧带截断 rows", all(len(f.get("rows", [])) == 5 for f in st_rows["frames"]))

    st_auto = S.parse_stream(log, None)
    check("parse_stream protocol 留空自动猜协议", st_auto["ok"] and st_auto["protocol"] == 0, str(st_auto.get("detected")))

    st_limit = S.parse_stream(log, 0, max_frames=1)
    check("max_frames 截断", st_limit["parsed_count"] == 1 and st_limit.get("truncated") is True)

    ex6 = S.extract_frames("前缀 " + DLT645_FRAME + " 后缀", 6)
    check("645 日志前缀提取", ex6["ok"] and ex6["frame_count"] == 1 and
          ex6["frames"][0]["frame_hex"] == DLT645_FRAME)

    bad = S.parse_stream("一行\n两行\n", 0)
    check("无可提取帧可读报错", bad["ok"] is False and "未提取到" in bad["error"])


# ── [6] 校验 ─────────────────────────────────────────────────────────
def test_validate():
    print("== [6] validate_frame ==")
    r = S.validate_frame(SOUTH_FRAME, 0)
    check("南网合法帧 valid=True", r["ok"] and r["valid"] is True, str(r.get("summary")))
    check("checks 带中文键", r["checks"] and set(r["checks"][0]) >= {"名称", "状态", "期望", "实际", "说明"})

    r = S.validate_frame(DLT645_FRAME, 6)
    check("645 合法帧 valid=True", r["ok"] and r["valid"] is True)

    broken = DLT645_FRAME.replace("E5", "E6")
    r = S.validate_frame(broken, 6)
    check("改坏校验和 → valid=False", r["ok"] and r["valid"] is False)

    bad_modbus = "01 05 00 03 FF 01 7C 3A"  # 改坏 05 写单线圈帧（保持 0xFF01）→ CRC 不匹配
    r = S.validate_frame(bad_modbus, 15)
    check("Modbus 坏 CRC → valid=False", r["ok"] and r["valid"] is False, str(r.get("summary")))

    r = S.validate_frame("bad", 0)
    check("非法输入 ok=False", r["ok"] is False)

    r = S.validate_frame(SOUTH_FRAME, 1)  # PLC RF 有校验器，但这不是 RF 帧
    check("协议不符 → valid=False", r["ok"] is True and r["valid"] is False)


# ── [7] 命令清单 / 字段 schema ────────────────────────────────────────
def test_commands_and_schema():
    print("== [7] list_frame_commands / get_frame_command_schema ==")
    expect_counts = {0: 97, 6: 33, 7: 104, 8: 9, 9: 26, 12: 13, 13: 6, 14: 13, 15: 8}
    for idx, cnt in expect_counts.items():
        r = S.list_frame_commands(idx)
        check(f"[{idx}] 命令清单 {cnt} 条", r["ok"] and r["command_count"] == cnt,
              f"got {r.get('command_count')}")

    r = S.list_frame_commands(0, keyword="配置运行参数")
    check("keyword 过滤（南网）", r["command_count"] >= 1 and all("E8020474" in c["id"] for c in r["commands"]))
    r = S.list_frame_commands(8, keyword="get_normal")
    check("keyword 过滤（698）", r["command_count"] >= 1 and "GET-Request/get_normal" in [c["id"] for c in r["commands"]])
    r = S.list_frame_commands(0, limit=2)
    check("limit 截断", len(r["commands"]) == 2 and r["truncated"] is True)
    r = S.list_frame_commands(1)
    check("不支持组帧协议可读报错", r["ok"] is False and "不支持组帧" in r["error"])

    cases = [
        (0, "E8020474", ["站点MAC地址", "参数列表"]),
        (6, "req:14", ["数据标识 DI", "写入数据"]),
        (7, "3:1", None),
        (8, "GET-Request/get_normal", ["PIID", "OI", "属性标识", "索引"]),
        (9, "loopback", ["band"]),
        (9, "link", ["frame_kind", "msdu_payload"]),
        (12, "get_module_info", ["fid"]),
        (13, "read_dev_type", ["addr"]),
        (14, "tpl:0", ["bodies", "info"]),
        (15, "03", ["slave", "address", "quantity"]),
    ]
    for idx, cmd, want_fields in cases:
        r = S.get_frame_command_schema(idx, cmd)
        ok = r.get("ok") is True and isinstance(r.get("fields"), list)
        if ok and want_fields:
            names = [f["name"] for f in r["fields"]]
            ok = all(w in names for w in want_fields)
        check(f"[{idx}] schema {cmd} ok", ok, str(r)[:200])

    r = S.get_frame_command_schema(0, "DEADBEEF")
    check("未知 DI → ok=False 可读", r["ok"] is False and "未知 DI" in r["error"])
    r = S.get_frame_command_schema(6, "badcmd")
    check("645 非法命令格式 → ok=False", r["ok"] is False)

    # 国网 CCO 版本命令可检索（自然语言 / 别名 / 编号 / AFN·Fn）
    r = S.list_frame_commands(7, keyword="CCO 版本")
    check("国网 CCO 版本检索首选 240:62",
          r.get("ok") is True and r.get("commands")
          and r["commands"][0]["id"] == "240:62",
          str(r.get("commands", [])[:3]))
    for kw in ("CCO详细版本", "CCO版本", "详细版本", "国网 CCO 详细版本",
               "240:62", "F0H F62", "CCO version", "version"):
        r = S.list_frame_commands(7, keyword=kw)
        check(f"国网 CCO 检索 {kw} 首选 240:62",
              bool(r.get("commands")) and r["commands"][0]["id"] == "240:62",
              str(r.get("commands", [])[:2]))
    r = S.lookup_dictionary(7, "CCO 详细版本")
    check("国网字典 CCO 详细版本命中 240:62",
          r.get("ok") is True and r.get("items")
          and r["items"][0]["id"] == "240:62",
          str(r.get("items", [])[:2]))
    sc = S.get_frame_command_schema(7, "240:62")
    check("240:62 schema 名称/别名/优先级/纯文本 doc",
          sc.get("ok") is True and "CCO详细版本" in sc.get("name", "")
          and any("CCO" in a for a in sc.get("aliases") or [])
          and sc.get("priority") == 100 and "AFN=F0H F62" in sc.get("doc", ""),
          str(sc)[:300])


# ── [8] 组帧闭环 ─────────────────────────────────────────────────────
def test_generate():
    print("== [8] generate_frame 闭环 ==")
    cases = [
        (0, "E8000203", None),
        (0, "E8020474", {"fields": {"站点MAC地址": "111111111111"}, "src_addr": "000000000001",
                         "dst_addr": "000000000002"}),
        (6, "req:11", {"fields": {"数据标识 DI": "00010000"}, "addr": "000000000033"}),
        (6, "req:08", {"fields": {"校时时间": "2026-12-26 10:00:00"}}),
        (7, "1:1", None),
        (7, "3:1", {"src_addr": "000000000001", "dst_addr": "000000000002"}),
        (7, "240:62", None),
        (8, "GET-Request/get_normal", {"fields": {"OI": "4300", "属性标识": 2, "索引": 0}}),
        (8, "LINK-Request/link_request", None),
        (8, "CONNECT-Request/connect_request", None),
        (8, "GET-Request/get_normal_list", {"fields": {"OAD项数": 1, "OAD列表": "40000200"}}),
        (12, "get_module_info", None),
        (12, "raw", {"data_hex": "0000"}),
        (13, "read_dev_type", None),
        (13, "read_rsp_sample", {"addr": "103000000010"}),
        (14, "tpl:0", None),
        (14, "读当前数据·正向有功总电能（AFN=0C）", {"a1": "000001", "a2": 2}),
        (9, "loopback", None),
        (9, "ext_bitloading_table", {"fields": {"src_tei": 1, "dst_tei": 2}}),
        (9, "link", {"msdu_payload": "130101000260F001000005000000010000"}),
        (15, "03", {"slave": 1, "address": 0, "quantity": 2}),
        (15, "10", {"slave": 1, "address": 0, "values": [1, 2], "mode": "tcp"}),
        (15, "05", {"address": 3, "value": 1}),
    ]
    for idx, cmd, params in cases:
        r = S.generate_frame(idx, cmd, params)
        ok = r.get("ok") is True and bool(r.get("frame_hex"))
        if ok:
            ver = r.get("verification") or {}
            ok = ver.get("status") == "成功"
        check(f"[{idx}] {cmd} 组帧 + 自检成功", ok, str(r)[:260])
        if ok:
            back = S.parse_frame(r["frame_hex"], idx, include_rows=False)
            check(f"[{idx}] {cmd} 再解析成功", back.get("status") == "成功", str(back)[:200])

    r62 = S.generate_frame(7, "240:62")
    check(
        "240:62 默认模板帧含保留 2B（17 字节，与预设一致）",
        r62.get("frame_hex") == "68 11 00 40 00 00 00 00 00 00 F0 20 07 00 00 57 16",
        str(r62.get("frame_hex")),
    )

    # 645 golden：读数据请求应与仓库既有实现逐字节一致
    r = S.generate_frame(6, "req:11", {"fields": {"数据标识 DI": "00010000"}, "addr": "000000000033"})
    check("645 组帧 golden", r["frame_hex"] == DLT645_FRAME, r.get("frame_hex"))

    # Modbus golden
    r = S.generate_frame(15, "03", {"slave": 1, "address": 0, "quantity": 2})
    check("Modbus 03 组帧 golden", r["frame_hex"] == MODBUS_FRAME, r.get("frame_hex"))

    # 698 SA 两种写法自洽：sa_raw（书写序）应得到与 sa（在线序含特征字节）相同帧
    a = S.generate_frame(8, "GET-Request/get_normal",
                         {"fields": {"OI": "4300", "属性标识": 2, "索引": 0},
                          "sa_raw": "000000000001", "sa_len": 6, "sa_addr_type": 0,
                          "sa_logic_addr": 0})
    # 在线序：特征字节 0x05 + 书写序逆序 6 字节 000000000001 → 01 00 00 00 00 00
    b = S.generate_frame(8, "GET-Request/get_normal",
                         {"fields": {"OI": "4300", "属性标识": 2, "索引": 0},
                          "sa": "05 01 00 00 00 00 00"})
    check("698 sa_raw 与 sa(在线序) 字节一致", a["ok"] and b["ok"] and a["frame_hex"] == b["frame_hex"],
          f"{a.get('frame_hex')} vs {b.get('frame_hex')}")

    # 错误返回
    r = S.generate_frame(0, "DEADBEEF")
    check("未知 DI → ok=False", r["ok"] is False and "未知 DI" in r["error"])
    r = S.generate_frame(6, "req:11", {"fields": {}})
    check("645 缺 DI → ok=False 可读", r["ok"] is False and "error" in r)
    r = S.generate_frame(1, "x")
    check("不支持组帧协议 → ok=False", r["ok"] is False)
    r = S.generate_frame(0, "E8000203", {"src_addr": "1234"})
    check("南网地址长度错误 → ok=False", r["ok"] is False and "6 字节" in r["error"])
    r = S.generate_frame(15, "99", {})
    check("Modbus 未知未给 pdu_hex → ok=False", r["ok"] is False)
    r = S.generate_frame(15, "99", {"pdu_hex": "63 00 01"})
    check("Modbus 自定义 pdu_hex → 成功", r["ok"] is True and r["frame_hex"].startswith("01 63 00 01"),
          r.get("frame_hex"))


# ── [9] 地址替换 ────────────────────────────────────────────────────
def test_replace_address():
    print("== [9] replace_frame_address ==")
    r = S.replace_frame_address(DLT645_FRAME, 6, {"addr": "000000000099"})
    check("645 替换地址成功", r["ok"] is True and r["changed"] is True, str(r)[:200])
    check("新帧表地址为 99 00 00 00 00 00", r["frame_hex"].startswith("68 99 00 00 00 00 00 68"))
    check("重算后校验器通过", S.validate_frame(r["frame_hex"], 6)["valid"] is True)

    g0 = S.generate_frame(0, "E8000203", {"src_addr": "000000000001", "dst_addr": "000000000002",
                                          "add_flag": 1})
    r = S.replace_frame_address(g0["frame_hex"], 0, {"src": "000000000011", "dst": "000000000022"})
    check("南网替换地址成功且校验通过", r["ok"] and r["changed"] and S.validate_frame(r["frame_hex"], 0)["valid"])

    r = S.replace_frame_address(DLT645_FRAME, 2, {"addr": "000000000099"})
    check("不支持协议 → ok=False 带说明", r["ok"] is False and "不支持地址替换" in r["error"])

    r = S.replace_frame_address(DLT645_FRAME, 6, {"addr": "000000000099"})
    noop = S.replace_frame_address(r["frame_hex"], 6, {"addr": "000000000099"})
    check("替换为相同地址 changed=False", noop["ok"] and noop["changed"] is False)


# ── [10] 字典查询 ────────────────────────────────────────────────────
def test_lookup():
    print("== [10] lookup_dictionary ==")
    r = S.lookup_dictionary(6, "正向有功总电能", 5)
    check("645 DI 查询", r["ok"] and r["count"] > 0 and any("正向有功总电能" in x["name"] for x in r["items"]))
    r = S.lookup_dictionary(6, "00010000", 5)
    check("645 按 DI 编码查询", r["ok"] and any(x["di"] == "00010000" for x in r["items"]))
    r = S.lookup_dictionary(8, "有功", 5)
    check("698 OI 查询", r["ok"] and r["count"] > 0 and all(x["oi"].startswith("0x") for x in r["items"]))
    r = S.lookup_dictionary(0, "查询", 5)
    check("南网 DI 查询", r["ok"] and r["count"] > 0)
    r = S.lookup_dictionary(14, "电压", 5)
    check("南网上行 DI 查询", r["ok"])
    r = S.lookup_dictionary(2, "x")
    check("无字典协议 → ok=False 可读", r["ok"] is False)


# ── [11] MCP 接线 ────────────────────────────────────────────────────
def test_mcp_wiring():
    print("== [11] MCP 工具注册 / CLI ==")
    import inspect
    import mcp_server

    expected = sorted([
        "list_protocols", "detect_protocol", "parse_frame", "parse_stream", "extract_frames",
        "validate_frame", "list_frame_commands", "get_frame_command_schema",
        "generate_frame", "replace_frame_address", "lookup_dictionary",
        "get_test_plan", "save_test_case", "delete_test_case",
        "evaluate_verdict", "check_test_step",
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
        "list_evolution_assets", "propose_overlay", "validate_overlay",
        "promote_overlay", "propose_parser_plugin", "validate_parser_plugin",
        "promote_parser_plugin", "rollback_evolution_asset",
    ])
    mcp_obj = getattr(mcp_server, "mcp", None)
    if mcp_obj is None:
        # fastmcp 未安装：mcp_server 仍可导入（供 agent_core 内省工具），只验证函数清单
        names = sorted(mcp_server._DIRECT_CALLS.keys())
        check("注册 54 个 MCP 工具（无 fastmcp 回退）", names == expected, str(names))
        parse_tool = mcp_server._DIRECT_CALLS.get("parse_frame")
        params = inspect.signature(parse_tool).parameters if parse_tool else {}
        check("parse_frame 有 inputSchema 且含 frame_hex", "frame_hex" in params, str(list(params)))
        desc = getattr(parse_tool, "__doc__", "") or ""
        check("parse_frame 有中文说明", "解析单帧报文" in desc)
    else:
        tools = asyncio.run(mcp_obj.get_tools())
        names = sorted(tools.keys()) if isinstance(tools, dict) else sorted(getattr(t, "name", str(t)) for t in tools)
        check("注册 54 个 MCP 工具", names == expected, str(names))

        # 工具 schema 带参数说明（客户端据此生成入参）
        parse_tool = tools["parse_frame"] if isinstance(tools, dict) else next(t for t in tools if t.name == "parse_frame")
        schema = getattr(parse_tool, "parameters", None) or getattr(parse_tool, "inputSchema", None)
        check("parse_frame 有 inputSchema 且含 frame_hex", bool(schema) and "frame_hex" in json.dumps(schema))
        desc = getattr(parse_tool, "description", "") or ""
        check("parse_frame 有中文说明", "解析单帧报文" in desc)

    # 命令行 --list-tools
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    proc = subprocess.run(
        [sys.executable, os.path.join(root, "mcp_server.py"), "--list-tools"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        cwd=root,
    )
    ok = proc.returncode == 0
    data = None
    if ok:
        try:
            data = json.loads(proc.stdout)
        except Exception:
            ok = False
    check("--list-tools 输出可解析 JSON", ok and isinstance(data, dict), proc.stdout[:100] + proc.stderr[:200])
    if ok and data:
        check("--list-tools 列出 54 个工具", data.get("tools") == expected, str(data.get("tools")))

    # 命令行 --call
    proc = subprocess.run(
        [sys.executable, os.path.join(root, "mcp_server.py"), "--call", "parse_frame",
         json.dumps({"frame_hex": SOUTH_FRAME, "protocol": 0, "include_rows": False})],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        cwd=root,
    )
    ok = proc.returncode == 0
    out = None
    if ok:
        try:
            out = json.loads(proc.stdout)
        except Exception:
            ok = False
    check("--call parse_frame 输出 JSON 且 status=成功",
          ok and out.get("ok") is True and out.get("status") == "成功", proc.stdout[:100] + proc.stderr[:200])

    # 无 Qt 依赖：mcp_service / mcp_server 不导入 PySide6
    probe = subprocess.run(
        [sys.executable, "-c",
         "import sys; sys.path.insert(0, r'%s'); import mcp_service, mcp_server; "
         "print('QT' if any(k.startswith('PySide6') for k in sys.modules) else 'CLEAN')" % root],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, cwd=root,
    )
    check("mcp_server 无 Qt 依赖", probe.stdout.strip().endswith("CLEAN"), probe.stdout + probe.stderr[:200])


# ── [12] 安装脚本 ────────────────────────────────────────────────────
def _run_installer(root, *args):
    proc = subprocess.run(
        [sys.executable, os.path.join(root, "scripts", "install_mcp.py"), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, cwd=root,
    )
    data = None
    try:
        data = json.loads(proc.stdout)
    except Exception:
        pass
    return proc.returncode, data, proc.stdout, proc.stderr


def test_install_script():
    print("== [12] scripts/install_mcp.py ==")
    import tempfile
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    code, data, out, err = _run_installer(root, "--list-targets")
    targets = (data or {}).get("targets") or {}
    check("--list-targets 列出 5 个客户端",
          code == 0 and sorted(targets) == sorted(["claude-desktop", "cursor", "cursor-project", "claude-code", "codex"]),
          out[:200] + err[:200])
    check("cursor 目标路径以 mcp.json 结尾", str(targets.get("cursor", "")).replace("\\", "/").endswith(".cursor/mcp.json"))

    with tempfile.TemporaryDirectory() as td:
        cfg = os.path.join(td, "mcp.json")
        with open(cfg, "w", encoding="utf-8") as f:
            json.dump({"mcpServers": {"other": {"command": "x"}}, "keep": 1}, f)

        code, data, out, err = _run_installer(root, "--config", cfg)
        check("JSON 安装 ok/installed/写盘",
              code == 0 and data and data.get("ok") and data.get("action") == "installed" and data.get("wrote") is True,
              out[:200] + err[:200])
        saved = json.load(open(cfg, encoding="utf-8"))
        entry = (saved.get("mcpServers") or {}).get("nanwang-frame-tool") or {}
        check("保留已有 server 与顶层键", "other" in saved["mcpServers"] and saved.get("keep") == 1)
        check("写入命令/参数/编码 env",
              os.path.basename(entry.get("args", [""])[0]).lower() == "mcp_server.py"
              and str(entry.get("command", "")).lower().endswith("python.exe")
              and entry.get("env", {}).get("PYTHONIOENCODING") == "utf-8", str(entry))
        check("写入的 mcp_server.py 路径存在", os.path.exists(entry.get("args", [""])[0]))

        # 重复安装：幂等、不产生重复项
        code, data, out, err = _run_installer(root, "--config", cfg)
        saved2 = json.load(open(cfg, encoding="utf-8"))
        check("重复安装幂等（updated 且无重复）",
              code == 0 and data.get("action") == "updated" and list(saved2["mcpServers"]).count("nanwang-frame-tool") == 1)

        # 打印模式：不写盘
        cfg_print = os.path.join(td, "print.json")
        code, data, out, err = _run_installer(root, "--config", cfg_print, "--print")
        check("--print 不创建目标文件",
              code == 0 and data.get("action") == "preview" and data.get("wrote") is False
              and not os.path.exists(cfg_print), out[:200])
        check("--print 输出 entry 预览", bool((data.get("entry") or {}).get("args")))

        # HTTP URL 模式
        cfg_url = os.path.join(td, "url.json")
        code, data, out, err = _run_installer(root, "--config", cfg_url, "--url", "http://127.0.0.1:8765/mcp")
        saved_url = json.load(open(cfg_url, encoding="utf-8"))
        entry_url = saved_url["mcpServers"]["nanwang-frame-tool"]
        check("--url 写入 url 形式", code == 0 and entry_url == {"url": "http://127.0.0.1:8765/mcp"}, str(entry_url))

        # 卸载
        code, data, out, err = _run_installer(root, "--config", cfg, "--uninstall")
        saved3 = json.load(open(cfg, encoding="utf-8"))
        check("--uninstall 只移除本服务",
              code == 0 and data.get("action") == "uninstalled"
              and "nanwang-frame-tool" not in saved3["mcpServers"] and "other" in saved3["mcpServers"])
        code, data, out, err = _run_installer(root, "--config", cfg, "--uninstall")
        check("重复卸载 → not_present 不写盘",
              code == 0 and data.get("action") == "not_present" and data.get("wrote") is False)

        # 损坏 JSON：不覆盖原文件、可读报错
        bad = os.path.join(td, "bad.json")
        with open(bad, "w", encoding="utf-8") as f:
            f.write("{broken json")
        code, data, out, err = _run_installer(root, "--config", bad)
        check("损坏 JSON 安装失败且不覆盖",
              code == 1 and data and data.get("ok") is False and "不是合法 JSON" in data.get("error", "")
              and open(bad, encoding="utf-8").read() == "{broken json", out[:200] + err[:100])

        # Codex TOML：保留其它节点/子表，可解析，重复安装不重复
        import tomllib  # Python 3.11+

        toml_path = os.path.join(td, "config.toml")
        with open(toml_path, "w", encoding="utf-8") as f:
            f.write('[mcp_servers.other]\ncommand = "x"\n\n[other]\nfoo = 1\n')
        code, data, out, err = _run_installer(root, "--client", "codex", "--config", toml_path)
        parsed = tomllib.loads(open(toml_path, encoding="utf-8").read())
        srv = (parsed.get("mcp_servers") or {}).get("nanwang-frame-tool") or {}
        check("codex TOML 安装可解析且字段正确",
              code == 0 and data.get("action") == "installed"
              and os.path.basename(srv.get("args", [""])[0]).lower() == "mcp_server.py"
              and srv.get("env", {}).get("PYTHONIOENCODING") == "utf-8", out[:300] + err[:200])
        check("codex TOML 保留已有节点", srv.get("command") and parsed["mcp_servers"]["other"]["command"] == "x"
              and parsed.get("other", {}).get("foo") == 1)

        # 更新：改写已有块而不是追加第二块
        code, data, out, err = _run_installer(root, "--client", "codex", "--config", toml_path,
                                               "--python", "C:\\Py\\python.exe")
        text_toml = open(toml_path, encoding="utf-8").read()
        parsed2 = tomllib.loads(text_toml)
        check("codex TOML 重复安装 → updated 且无重复节",
              code == 0 and data.get("action") == "updated"
              and text_toml.count("[mcp_servers.nanwang-frame-tool]") == 1
              and parsed2["mcp_servers"]["nanwang-frame-tool"]["command"] == "C:\\Py\\python.exe")

        code, data, out, err = _run_installer(root, "--client", "codex", "--config", toml_path, "--uninstall")
        parsed3 = tomllib.loads(open(toml_path, encoding="utf-8").read())
        text3 = open(toml_path, encoding="utf-8").read()
        check("codex TOML 卸载只删本服务",
              code == 0 and data.get("action") == "uninstalled"
              and "nanwang-frame-tool" not in text3
              and parsed3["mcp_servers"]["other"]["command"] == "x" and parsed3["other"]["foo"] == 1)

    # 默认客户端路径解析（不写真实文件）
    code, data, out, err = _run_installer(root, "--client", "cursor", "--print")
    check("cursor --print 指向 ~/.cursor/mcp.json",
          code == 0 and data.get("action") == "preview"
          and str(data.get("config_path", "")).replace("\\", "/").endswith(".cursor/mcp.json"), out[:200])


# ── [13] 测试方案（读写 + 离线判决）──────────────────────────────────
PHASE_FRAME = (
    "68 2F 00 80 03 00 0D 03 04 E8 04 00 04 33 86 10 20 10 00 02 42 21 00 00 00 00 00 47 82 "
    "43 09 99 11 21 04 87 82 32 00 00 00 00 00 C1 42 07 16"
)
FRAME_645_PLAN = "68 00 00 00 00 00 00 68 11 04 33 34 34 35 B5 16"


def test_test_plan():
    print("== [13] 测试方案（get_test_plan / save_test_case / delete_test_case / evaluate_verdict / check_test_step）==")
    import tempfile

    # 13.1 读取仓库现有方案（只读，不写）
    r = S.get_test_plan(include_steps=False)
    check("读取仓库测试方案成功", r.get("ok") is True and r.get("case_count", 0) >= 1, str(r)[:200])
    check("概要模式不带 steps", r.get("ok") and "steps" not in r.get("case", {}))
    check("概要含用例元数据", all(k in r["cases"][0] for k in ("id", "name", "step_count", "round_count", "round_gap_ms", "updated_at")))

    r2 = S.get_test_plan()
    case0 = r2.get("case", {})
    check("默认返回活动用例完整步骤", r2.get("ok") and len(case0.get("steps", [])) == case0.get("step_count") and len(case0["steps"]) > 0)
    if case0.get("steps"):
        check("步骤带页面字段（step_id/name/frame_hex/match_rule/match_mode/timeout_ms/verdict）",
              all(k in case0["steps"][0] for k in ("step_id", "name", "frame_hex", "match_rule", "match_mode", "timeout_ms", "verdict")))
    check("未知 case_id → ok=False 可读", S.get_test_plan(case_id="no-such-case")["ok"] is False)

    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "plan.json")

        # 13.2 新建用例（文件不存在）
        step_read = {
            "name": "读正向有功",
            "frame_hex": "68 33 00 00 00 00 00 68 11 04 33 33 34 33 E5 16",
            "match_rule": "680000000000006811",
            "match_mode": "HEX包含",
            "verdict": {"logic": "all", "conditions": [
                {"field": "valid", "op": "eq", "expected": "True"},
                {"field": "di_code", "op": "eq", "expected": "02010100"},
            ]},
        }
        a = S.save_test_case(name="联调用例", steps=[step_read], active=True, plan_path=path)
        check("新建用例 ok/created/无告警", a.get("ok") and a.get("action") == "created" and a.get("case_count") == 1 and a.get("warnings") == [], str(a)[:240])
        check("新建用例写入文件", os.path.exists(path))
        disk = json.load(open(path, encoding="utf-8"))
        check("落盘结构为 v2 + cases + active_case", disk.get("version") == 2 and len(disk.get("items", [])) == 1
              and len(disk.get("cases", [])) == 1 and disk.get("active_case") == a.get("case_id"))
        check("步骤缺省字段按页面默认补齐", a["steps"][0]["timeout_ms"] == 2000 and bool(a["steps"][0]["step_id"])
              and a["steps"][0]["match_mode"] == "HEX包含")
        check("无临时文件残留", sorted(os.listdir(td)) == ["plan.json"], str(os.listdir(td)))

        # 13.3 追加 / 更新 / 活动用例
        sid0 = a["steps"][0]["step_id"]
        b = S.save_test_case(case_id="active", steps=[
            {"name": "读A相电压", "frame_hex": "68 11 01 01 00 00 00 00 01 00 01 00 00"},
        ], append=True, plan_path=path)
        check("追加步骤（append=True）", b.get("ok") and b.get("action") == "updated" and b.get("step_count") == 2
              and b["steps"][0]["step_id"] == sid0 and b["steps"][1]["name"] == "读A相电压", str(b)[:200])

        step_read_same = dict(step_read, step_id=sid0)
        c = S.save_test_case(case_id="联调用例", steps=[step_read_same], plan_path=path)
        check("按名称更新用例并替换步骤", c.get("ok") and c.get("action") == "updated" and c.get("step_count") == 1
              and c.get("case_id") == a.get("case_id"))
        check("带 step_id 更新时保留原 step_id", c["steps"][0]["step_id"] == sid0, str(c["steps"][0]["step_id"]))
        c_newid = S.save_test_case(case_id="联调用例", steps=[dict(step_read)], plan_path=path)
        check("不带 step_id 替换 → 生成新 step_id", c_newid.get("ok") and c_newid["steps"][0]["step_id"] != sid0)
        # 还原为带原 step_id 的步骤，供后续核对用例
        S.save_test_case(case_id="联调用例", steps=[step_read_same], plan_path=path)

        d = S.save_test_case(name="第二用例", steps=[{"name": "空步骤"}], plan_path=path)
        check("新建第二用例不改变活动用例", d.get("ok") and d.get("case_count") == 2 and d.get("active_case") == a.get("case_id"))
        e = S.save_test_case(name="第三用例", active=True, plan_path=path)
        check("active=True 切活动用例", e.get("ok") and e.get("active_case") == e.get("case_id") and e.get("step_count") == 0)
        react = S.save_test_case(case_id="联调用例", active=True, plan_path=path)
        check("把活动用例切回「联调用例」", react.get("ok") and react.get("active_case") == a.get("case_id")
              and react.get("step_count") == 1 and react["steps"][0]["step_id"] == sid0)
        check("活动用例按 id 读取默认命中", S.get_test_plan(plan_path=path)["case"]["id"] == a.get("case_id"))
        g = S.get_test_plan(case_id="联调用例", plan_path=path)
        check("按名称读取用例（含步骤）", g.get("ok") and g["case"]["name"] == "联调用例" and len(g["case"]["steps"]) == 1)
        check("更新未知 case_id → ok=False", S.save_test_case(case_id="nope", plan_path=path)["ok"] is False)
        check("steps 非数组 → ok=False", S.save_test_case(steps="oops", plan_path=path)["ok"] is False)
        check("steps 元素非对象 → ok=False", S.save_test_case(steps=["x"], plan_path=path)["ok"] is False)

        # 13.4 判决条件校验告警
        w = S.save_test_case(name="坏条件", steps=[{"name": "s", "verdict": {"logic": "all", "conditions": [
            {"field": "a", "op": "eq", "expected": ""}]}}], plan_path=path)
        check("无效判决条件 → 保存但给 warnings", w.get("ok") and any("缺少期望值" in x for x in w.get("warnings", [])), str(w.get("warnings")))
        S.delete_test_case("坏条件", plan_path=path)

        # 13.5 evaluate_verdict：南网相位帧 golden（与 test_verdict_engine 同帧同条件）
        phase_conds = [
            {"group": "001020108633", "field": "相序类型", "op": "eq", "expected": "三相表ABC(正常相序)"},
            {"group": "001020108633", "field": "相线标识", "op": "eq", "expected": "B相"},
            {"group": "000000000021", "field": "相序类型", "op": "eq", "expected": "三相表BAC(逆相序)"},
        ]
        v = S.evaluate_verdict(PHASE_FRAME, 0, phase_conds)
        check("相位帧判决通过 3/3", v.get("ok") and v.get("passed") is True and v.get("passed_count") == 3 and v.get("failed_count") == 0,
              str(v)[:240])
        check("判决逐条明细可读", len(v.get("lines", [])) == 3 and all(isinstance(x, str) and x for x in v["lines"]))
        v_bad = S.evaluate_verdict(PHASE_FRAME, 0, [dict(phase_conds[0], expected="不存在")])
        check("改一条期望 → 不通过并点名", v_bad.get("passed") is False and "相序类型" in "".join(v_bad.get("lines", [])), str(v_bad.get("lines")))
        v_any = S.evaluate_verdict(PHASE_FRAME, 0, [
            dict(phase_conds[0], expected="不存在"), phase_conds[1]], logic="any")
        check("logic=any：任一满足即通过", v_any.get("passed") is True and v_any.get("logic") == "any")
        v_645 = S.evaluate_verdict(FRAME_645_PLAN, 6, [
            {"field": "valid", "op": "eq", "expected": "True"},
            {"field": "di_code", "op": "eq", "expected": "02010100"},
        ])
        check("645 判决通过（valid=True + di_code）", v_645.get("passed") is True, str(v_645)[:240])
        v_645_bad = S.evaluate_verdict(FRAME_645_PLAN, 6, [{"field": "di_code", "op": "eq", "expected": "00010000"}])
        check("645 判决不通过", v_645_bad.get("passed") is False and "di_code" in "".join(v_645_bad.get("lines", [])))
        check("空条件 → ok=False", S.evaluate_verdict(FRAME_645_PLAN, 6, [])["ok"] is False)
        check("非法帧 → ok=False", S.evaluate_verdict("zz", 6, [{"field": "a", "op": "eq", "expected": "b"}])["ok"] is False)
        v_gdw = S.evaluate_verdict("68 0F 00 40 00 00 00 00 00 00 01 01 00 42 16", 7,
                                   [{"field": "x", "op": "exists", "expected": ""}])
        check("无 parse() 的协议 → 无法判定（passed=None）", v_gdw.get("ok") and v_gdw.get("passed") is None
              and v_gdw.get("result") == "无法判定" and "parse()" in str(v_gdw.get("parse_error")), str(v_gdw)[:200])

        # 13.6 check_test_step：方案步骤 / step_id / 序号 / 内联对象
        c1 = S.check_test_step(FRAME_645_PLAN, 1, protocol=6, plan_path=path)
        check("按序号核对步骤 1 → 通过", c1.get("ok") and c1.get("passed") is True and c1.get("result") == "通过"
              and c1["match"]["ok"] is True and c1["verdict"]["ok"] is True, str(c1)[:260])
        check("核对结果带 step/case 上下文", c1["step"]["index"] == 1 and c1["step"]["name"] == "读正向有功"
              and c1["case"]["name"] == "联调用例" and c1["step"]["step_id"] == sid0)

        c_by_id = S.check_test_step(FRAME_645_PLAN, sid0, protocol=6, plan_path=path)
        check("按 step_id 核对 → 通过", c_by_id.get("passed") is True and c_by_id["step"]["index"] == 1)
        c_by_name = S.check_test_step(FRAME_645_PLAN, "读正向有功", protocol=6, plan_path=path)
        check("按步骤名核对 → 通过", c_by_name.get("passed") is True)

        c_miss = S.check_test_step("68 11 01 01 00 00 00 00 01 00 01 00 00", 1, protocol=6, plan_path=path)
        check("不满足匹配规则 → passed=False + 原因", c_miss.get("ok") and c_miss.get("passed") is False
              and c_miss["match"]["ok"] is False and "匹配规则" in c_miss.get("reason", ""), str(c_miss)[:220])

        inline = {"name": "内联", "match_rule": "680000000000006811", "match_mode": "HEX包含",
                  "verdict": {"logic": "all", "conditions": [{"field": "di_code", "op": "eq", "expected": "00010000"}]}}
        c_ver = S.check_test_step(FRAME_645_PLAN, inline, protocol=6, plan_path=path)
        check("内联步骤：匹配通过但判决不通过 → 不通过", c_ver.get("ok") and c_ver.get("passed") is False
              and c_ver["match"]["ok"] is True and c_ver["verdict"]["ok"] is False
              and c_ver.get("reason") == "判决条件不通过", str(c_ver)[:260])

        inline_nov = {"name": "只看匹配", "match_rule": "681104", "match_mode": "HEX包含"}
        c_nov = S.check_test_step(FRAME_645_PLAN, inline_nov)
        check("无判决条件：匹配通过即通过", c_nov.get("ok") and c_nov.get("passed") is True
              and c_nov["verdict"]["configured"] is False)

        c_auto = S.check_test_step(FRAME_645_PLAN, inline, plan_path=path)  # 不给 protocol → 自动识别
        check("protocol 省略时自动识别用于判决", c_auto.get("passed") is False
              and c_auto.get("protocol", {}).get("source") == "auto"
              and c_auto.get("protocol", {}).get("protocol") == 6, str(c_auto.get("protocol")))

        c_gdw = S.check_test_step(
            "68 0F 00 40 00 00 00 00 00 00 01 01 00 42 16",
            {"name": "国网步骤", "match_rule": "680F0040", "match_mode": "HEX包含",
             "verdict": {"logic": "all", "conditions": [{"field": "x", "op": "exists", "expected": ""}]}},
            protocol=7, plan_path=path,
        )
        check("步骤含判决但协议无 parse() → 无法判定（passed=None）",
              c_gdw.get("ok") and c_gdw.get("passed") is None and c_gdw.get("result") == "无法判定", str(c_gdw)[:220])

        c_ignore = S.check_test_step(FRAME_645_PLAN, {"name": "纯等待", "send_enabled": False, "match_enabled": False})
        check("未启用匹配且不发送 → 忽略（passed=None）",
              c_ignore.get("ok") and c_ignore.get("passed") is None and c_ignore.get("result") == "忽略", str(c_ignore)[:200])

        c_script = S.check_test_step(FRAME_645_PLAN, {"name": "脚本步骤", "match_rule": "681104", "match_mode": "HEX包含",
                                                      "script_kind": "lua", "script": "return true"})
        check("含脚本步骤给出 script_warning", "script_warning" in c_script and "lua" in c_script["script_warning"])

        path_numid = os.path.join(td, "numeric_id.json")
        S.save_test_case(name="数字ID用例", steps=[
            {"step_id": "1234567890", "name": "数字ID步骤", "match_rule": "681104", "match_mode": "HEX包含"},
        ], active=True, plan_path=path_numid)
        c_numid = S.check_test_step(FRAME_645_PLAN, "1234567890", protocol=6, plan_path=path_numid)
        check("纯数字 step_id 优先于序号解释",
              c_numid.get("ok") and c_numid.get("passed") is True and c_numid["step"]["index"] == 1
              and c_numid["step"]["step_id"] == "1234567890", str(c_numid)[:220])
        check("步骤序号越界 → ok=False", S.check_test_step(FRAME_645_PLAN, 99, plan_path=path)["ok"] is False)
        check("未知 step_id → ok=False", S.check_test_step(FRAME_645_PLAN, "deadbeef", plan_path=path)["ok"] is False)
        check("非法响应 hex → ok=False", S.check_test_step("zz", 1, plan_path=path)["ok"] is False)
        check("step 类型非法 → ok=False", S.check_test_step(FRAME_645_PLAN, None, plan_path=path)["ok"] is False)

        # 13.7 删除与保护
        del2 = S.delete_test_case("第二用例", plan_path=path)
        check("删除用例成功（保留其它用例）", del2.get("ok") and del2.get("case_count") == 2
              and del2.get("deleted_name") == "第二用例", str(del2)[:200])
        check("删除不存在的用例 → ok=False", S.delete_test_case("不存在", plan_path=path)["ok"] is False)
        cases_now = S.get_test_plan(plan_path=path)["cases"]
        for c_over in cases_now[1:]:
            S.delete_test_case(c_over["id"], plan_path=path)
        last = S.get_test_plan(plan_path=path)["cases"]
        check("删到只剩一个用例", len(last) == 1, str([c["name"] for c in last]))
        dl = S.delete_test_case(last[0]["id"], plan_path=path)
        check("最后一个用例受保护（ok=False）", dl.get("ok") is False and "至少保留一个" in dl.get("error", ""))

    # 13.8 损坏方案文件：可读报错且不覆盖
    with tempfile.TemporaryDirectory() as td:
        bad = os.path.join(td, "bad.json")
        with open(bad, "w", encoding="utf-8") as f:
            f.write("{broken")
        r = S.get_test_plan(plan_path=bad)
        check("损坏方案 JSON → get ok=False 可读", r.get("ok") is False and "不是合法 JSON" in r.get("error", ""), str(r)[:160])
        w = S.save_test_case(name="x", plan_path=bad)
        check("损坏方案文件 → save ok=False 且不覆盖原文件",
              w.get("ok") is False and open(bad, encoding="utf-8").read() == "{broken", str(w)[:160])


# ── [14] 技能文件（SKILL.md）──────────────────────────────────────────
def test_skill_markdown_rule():
    print("== [14] 技能文件：Markdown 展示规范 + 多目录副本一致 ==")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    base = os.path.join(root, ".agents", "skills", "nanwang-mcp", "SKILL.md")
    check("主技能文件存在", os.path.exists(base))
    text = open(base, encoding="utf-8").read()
    check("含『回复展示规范』章节", "## 4. 回复展示规范" in text and "Markdown" in text)
    check("解析结果要求用 Markdown 表格（字段/原始值/解析值/说明）",
          "| 字段 | 原始值 | 解析值 | 说明 |" in text)
    check("要求不要把原始 JSON 整段贴给用户", "不要整段贴 JSON" in text)
    check("校验/判决/组帧都有展示约定",
          "| 校验项 | 结果 | 期望 | 实际 | 说明 |" in text and "`text` 代码块" in text and "passed=null" in text)
    check("工具数已同步为 54 个", "54 个 MCP 工具" in text or "54 个工具" in text)
    for plat in (".claude", ".codex", ".kilocode", ".lingma", ".omp", ".opencode",
                 ".qoder", ".reasonix", ".trae", ".zcode"):
        copy = os.path.join(root, plat, "skills", "nanwang-mcp", "SKILL.md")
        if os.path.exists(copy):
            check(f"{plat} 技能副本与主文件一致", open(copy, encoding="utf-8").read() == text)


# ── [15] 编译版 --mcp 入口 / 打包元数据 ─────────────────────────────
def test_compiled_entry():
    print("== [15] 编译版 --mcp 入口（main_gui.py --mcp + PyInstaller 元数据）==")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    proc = subprocess.run(
        [sys.executable, os.path.join(root, "main_gui.py"), "--mcp", "--list-tools"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, cwd=root,
    )
    ok = proc.returncode == 0
    data = None
    if ok:
        try:
            data = json.loads(proc.stdout)
        except Exception:
            ok = False
    check("main_gui.py --mcp --list-tools 输出可解析 JSON", ok and isinstance(data, dict),
          proc.stdout[:120] + proc.stderr[:200])
    if ok and isinstance(data, dict):
        check("main_gui.py --mcp 列出 54 个工具", len(data.get("tools", [])) == 54, str(data.get("tools")))

    import pyinstaller_meta as pm

    hi = set(pm.HIDDENIMPORTS)
    check("HIDDENIMPORTS 含 mcp_server / mcp_service", {"mcp_server", "mcp_service"} <= hi)
    check("HIDDENIMPORTS 含 anyio 后端（动态 import）", any(h.startswith("anyio._backends") for h in hi))
    check("HIDDENIMPORTS 含 uvicorn HTTP 协议（动态 import）", any(h.startswith("uvicorn.protocols") for h in hi))
    datas_flat = " ".join(f"{a} {b}" for a, b in pm.DATAS)
    check("DATAS 含 fastmcp / mcp 元数据", "fastmcp" in datas_flat and "mcp-" in datas_flat.replace("\\", "-"),
          datas_flat[:200])
    check("DATAS 含 jsonschema_specifications schemas",
          "jsonschema_specifications" in datas_flat and "metaschema.json" in datas_flat)
    check("EXCLUDES 未排除 cryptography / pygments（fastmcp 依赖）",
          "cryptography" not in pm.EXCLUDES and "pygments" not in pm.EXCLUDES)


def main():
    test_protocols()
    test_hex_input()
    test_detect()
    test_parse_frame()
    test_extract_and_stream()
    test_validate()
    test_commands_and_schema()
    test_generate()
    test_replace_address()
    test_lookup()
    test_mcp_wiring()
    test_install_script()
    test_test_plan()
    test_skill_markdown_rule()
    test_compiled_entry()
    print(f"\nPASS={PASS} FAIL={FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
