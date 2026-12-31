"""AI模组通信协议 V1.1（26-12-15，力合微）邻居节点通信质量信息 解析测试

依据文档：协议文档/7.国网本地接口协议/AI模组通信协议 V1.1 261215.pdf
- 附录1（协议7 国网本地接口扩展）：AFN=F0H、F315 查询CCO邻居节点通信质量信息
- 附录2（协议8 DL/T 698.45 扩展）：OAD=EB030313 STA 邻居节点通信质量信息（GET 0x05 / 0x85）
- 附录3：参考报文

运行：python test/test_ai_module_neighbor.py
"""

import _path_setup  # noqa: E402,F401

from ai_module_neighbor import (  # noqa: E402
    METRIC_FIELDS, NEIGHBOR_MAX_NODES, NEIGHBOR_NODE_LEN, parse_neighbor_quality,
)
from dl_t698_45_apdu_parser import DLT69845APDUParser  # noqa: E402
from dl_t698_45_parser import DLT69845Parser  # noqa: E402
from gdw10376_parser import GDW10376Parser  # noqa: E402
from gdw_frame_generator_schema import GDW_AFNFN_SCHEMA  # noqa: E402
from gdw_send_frame_lib import GDWFrameGenerator  # noqa: E402

passed = 0
failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ✓ {name}")
    else:
        failed += 1
        print(f"  ✗ {name} — {detail}")


def hx(text):
    return bytes.fromhex(text.replace(" ", "").replace("\n", ""))


def section(title):
    print(f"\n{title}")


def rows_matching(rows, needle):
    return [r for r in rows if needle in str(r[0])]


def find_row(rows, name):
    for r in rows:
        if str(r[0]).strip() == name:
            return r
    return None


# ── 文档附录3 参考报文 ────────────────────────────────────────────────────
# 3.1 查询 CCO 邻居节点通信质量信息（协议7：AFN=F0H F315）
GDW_F315_SEND = "68 0F 00 43 00 00 00 00 00 01 F0 04 27 5F 16"
GDW_F315_RECV = ("68 28 00 83 00 00 10 00 00 01 F0 04 27 02 03 12 88 06 00 00 "
                 "64 43 64 00 00 00 52 09 99 11 21 04 62 42 60 64 32 3B 5E 16")
# 3.2 查询 STA 邻居节点通信质量信息（协议8：内层 698.45 OAD=EB030313）
T698_REQ = ("68 18 00 43 05 52 09 99 11 21 04 00 D5 8B "
            "05 02 01 01 EB 03 03 13 00 07 F4 16")
T698_RESP = ("68 29 00 C3 05 52 09 99 11 21 04 00 5C 89 "
             "85 02 01 01 EB 03 03 13 01 09 0D 01 00 00 06 88 12 03 "
             "64 43 64 00 00 00 00 00 39 D0 16")

# 协议7 F315 上行数据单元：节点数量(1) + 节点1(地址小端 23 12 88 06 00 00 + 6 指标) + 节点2
F315_NODE1 = bytes.fromhex("031288060000") + bytes([100, 67, 100, 0, 0, 0])
F315_NODE2 = bytes.fromhex("520999112104") + bytes([98, 66, 96, 100, 50, 59])
F315_PAYLOAD = bytes([2]) + F315_NODE1 + F315_NODE2

# 协议8 EB030313 octet-string 内容：地址大端（文档参考报文：00 00 06 88 12 03）
T698_NODE1 = bytes.fromhex("000006881203") + bytes([100, 67, 100, 0, 0, 0])
T698_PAYLOAD1 = bytes([1]) + T698_NODE1


def build_gdw_f315(data, upstream=True, seq=1):
    """构造协议7 F315 帧（无地址域布局，同文档参考报文）。"""
    ctrl = 0x83 if upstream else 0x43
    info = bytes([0x00, 0x00, 0x10, 0x00, 0x00, seq]) if upstream else bytes([0x00, 0x00, 0x00, 0x00, 0x00, seq])
    payload = bytes([ctrl]) + info + bytes([0xF0, 0x04, 0x27]) + data
    total = 3 + len(payload) + 2
    frame = bytes([0x68]) + total.to_bytes(2, "little") + payload
    cs = sum(frame[3:]) & 0xFF
    return frame + bytes([cs, 0x16])


def build_apdu_eb030313(payload, *, normal=False):
    """构造 OAD=EB030313 的 GET-Response（85 01 Normal / 85 02 NormalList）。"""
    octet = bytes([0x09, len(payload)]) + payload
    if normal:
        return bytes([0x85, 0x01, 0x01]) + bytes.fromhex("EB030313") + bytes([0x01]) + octet
    return bytes([0x85, 0x02, 0x01, 0x01]) + bytes.fromhex("EB030313") + bytes([0x01]) + octet


def test_shared_parser():
    section("[1] 共享纯逻辑 parse_neighbor_quality")
    p = parse_neighbor_quality(F315_PAYLOAD, address_big_endian=False)
    check("空载荷返回 None", parse_neighbor_quality(b"", address_big_endian=False) is None)
    check("节点数量 = 2", p and p["count"] == 2, p and p["count"])
    check("解析出 2 个节点", len(p["nodes"]) == 2, len(p["nodes"]))
    check("小端地址还原 000006881203", p["nodes"][0]["address"] == "000006881203", p["nodes"][0]["address"])
    check("线序原始地址保留 031288060000", p["nodes"][0]["address_raw"] == "031288060000", p["nodes"][0]["address_raw"])
    check("节点1 6 项指标值", [m["value"] for m in p["nodes"][0]["metrics"]] == [100, 67, 100, 0, 0, 0],
          [m["value"] for m in p["nodes"][0]["metrics"]])
    check("指标字段名与常量一致",
          [m["name"] for m in p["nodes"][0]["metrics"]] == [n for n, _ in METRIC_FIELDS])
    check("节点2 小端地址 042111990952", p["nodes"][1]["address"] == "042111990952", p["nodes"][1]["address"])
    check("节点2 指标值", [m["value"] for m in p["nodes"][1]["metrics"]] == [98, 66, 96, 100, 50, 59],
          [m["value"] for m in p["nodes"][1]["metrics"]])

    be = parse_neighbor_quality(bytes([1]) + T698_NODE1, address_big_endian=True)
    check("大端地址按线序显示 000006881203", be["nodes"][0]["address"] == "000006881203", be["nodes"][0]["address"])
    le = parse_neighbor_quality(bytes([1]) + T698_NODE1, address_big_endian=False)
    check("同字节按小端解释为 031288060000", le["nodes"][0]["address"] == "031288060000", le["nodes"][0]["address"])

    over = parse_neighbor_quality(bytes([NEIGHBOR_MAX_NODES + 1]), address_big_endian=True)
    check("超过 100 节点标记 over_limit", over["over_limit"] is True, over["over_limit"])
    check("超上限仍按声明数给出 count", over["count"] == 101 and over["nodes"] == [], over)

    trunc = parse_neighbor_quality(bytes([2]) + T698_NODE1 + b"\x01\x02", address_big_endian=True)
    check("截断标志 truncated", trunc["truncated"] is True)
    check("截断时仅返回完整节点", len(trunc["nodes"]) == 1, len(trunc["nodes"]))
    check("截断剩余字节数 = 2", trunc["remaining"] == 2, trunc["remaining"])
    check("截断缺口偏移 = 13", trunc["next_offset"] == 1 + NEIGHBOR_NODE_LEN, trunc["next_offset"])

    trail = parse_neighbor_quality(bytes([1]) + T698_NODE1 + b"\xAA\xBB", address_big_endian=True)
    check("节点后多余字节进入 trailing", trail["trailing"] == b"\xAA\xBB" and not trail["truncated"], trail["trailing"])


def test_gdw_f315_name_and_generation():
    section("[2] 协议7 AFN=F0H F315 名称 / 组帧 / 下行查询")
    parser = GDW10376Parser()
    check("FN_MAP[0xF0][315] 已登记",
          parser.FN_MAP[0xF0].get(315) == "查询CCO邻居节点通信质量信息",
          parser.FN_MAP[0xF0].get(315))
    check("get_fn_name(0xF0,315) 返回中文名",
          parser.get_fn_name(0xF0, 315) == "查询CCO邻居节点通信质量信息")
    fn_entries = parser.get_afn_fn_list()
    check("AFN 查询列表包含 (0xF0, F315)",
          any(a == 0xF0 and f == 315 for a, _an, f, _fn in fn_entries))

    schema = GDW_AFNFN_SCHEMA.get((0xF0, 315))
    check("组帧 schema 已定义（下行、无数据单元）",
          schema is not None and schema.get("direction") == "down" and schema.get("fields") == [],
          schema)

    info = {
        "dir": 0, "prm": 1, "通信方式": 3, "路由标识": 0, "附属节点标识": 0,
        "通信模块标识": 0, "冲突检测": 0, "中继级别": 0, "纠错编码标识": 0,
        "信道标识": 0, "预计应答字节数": 0, "通信速率": 0, "速率单位标识": 0,
        "报文序列号": 1,
    }
    gen = GDWFrameGenerator()
    frame = gen.generate_frame(afn=0xF0, fn=315, field_values={}, info_config=info)
    check("生成帧与文档参考发送帧逐字节一致", frame == hx(GDW_F315_SEND), frame.hex(" ").upper())

    rows = parser.parse_to_table(hx(GDW_F315_SEND))
    check("AFN=F0H 内部调试", (find_row(rows, "应用功能码(AFN)") or [""])[3].startswith("AFN=F0H"))
    dt_row = find_row(rows, "数据单元标识(DT)")
    check("DT 解析为 F315 名称",
          dt_row and "F315=查询CCO邻居节点通信质量信息" in dt_row[3], dt_row)
    desc_row = find_row(rows, "说明")
    check("下行显示无数据单元", desc_row and desc_row[2] == "无数据单元", desc_row)
    cs_row = find_row(rows, "校验和(CS)")
    check("发送帧 CS 校验正确", cs_row and cs_row[3] == "校验正确", cs_row)
    check("已识别 F315，不再回退 HEX 展示",
          not rows_matching(rows, "用户数据(HEX)"))


def test_gdw_f315_response():
    section("[3] 协议7 F315 上行应答解析（文档参考接收帧）")
    parser = GDW10376Parser()
    frame = hx(GDW_F315_RECV)
    rows = parser.parse_to_table(frame)
    check("解析到节点数量行", find_row(rows, "节点数量") is not None)
    check("CS 校验正确", (find_row(rows, "校验和(CS)") or [""])[3] == "校验正确")
    count_row = find_row(rows, "节点数量")
    check("节点数量 = 2", count_row and count_row[2] == "2" and count_row[1] == "0x02", count_row)
    check("节点数量说明含 ≤100", count_row and "≤100" in count_row[3], count_row)

    addr1 = find_row(rows, "节点1地址")
    check("节点1地址 = 000006881203（小端还原）",
          addr1 and addr1[2] == "000006881203" and addr1[1] == "000006881203", addr1)
    check("节点1地址偏移 14~19 对应原帧 03 12 88 06 00 00",
          addr1 and (addr1[4], addr1[5]) == (14, 19) and frame[14:20] == bytes.fromhex("031288060000"),
          addr1 and (addr1[4], addr1[5], frame[14:20].hex()))
    check("节点1地址说明标注小端",
          addr1 and "小端" in addr1[3], addr1 and addr1[3])

    expected1 = {
        "节点1载波上下行通信成功率": ("0x64", "100%"),
        "节点1载波信噪比SNR": ("0x43", "67%"),
        "节点1载波信号质量RSSI": ("0x64", "100%"),
        "节点1无线上下行通信成功率": ("0x00", "0%"),
        "节点1无线信噪比SNR": ("0x00", "0%"),
        "节点1无线信号质量RSSI": ("0x00", "0%"),
    }
    for name, (raw, val) in expected1.items():
        r = find_row(rows, name)
        ok = r is not None and r[1] == raw and r[2] == val
        off_ok = r is not None and frame[r[4]] == int(raw, 16) and r[4] == r[5]
        check(f"{name} = {val}（原始 {raw}，偏移指向原字节）", ok and off_ok, r)

    addr2 = find_row(rows, "节点2地址")
    check("节点2地址 = 042111990952", addr2 and addr2[2] == "042111990952", addr2)
    expected2 = {
        "节点2载波上下行通信成功率": "98%",
        "节点2载波信噪比SNR": "66%",
        "节点2载波信号质量RSSI": "96%",
        "节点2无线上下行通信成功率": "100%",
        "节点2无线信噪比SNR": "50%",
        "节点2无线信号质量RSSI": "59%",
    }
    for name, val in expected2.items():
        r = find_row(rows, name)
        check(f"{name} = {val}", r is not None and r[2] == val, r)
    check("全部节点解析完成，无数据不足/剩余数据行",
          not rows_matching(rows, "数据不足") and not rows_matching(rows, "剩余数据"))
    check("已识别 F315，不回退 HEX 展示", not rows_matching(rows, "用户数据(HEX)"))


def test_gdw_f315_edge_cases():
    section("[4] 协议7 F315 边界与容错")
    parser = GDW10376Parser()

    frame = build_gdw_f315(bytes([1]) + b"\x01\x02\x03\x04\x05")
    rows = parser.parse_to_table(frame)
    short = find_row(rows, "节点1")
    check("节点数据不足仍给出提示行",
          short is not None and short[2] == "数据不足" and "剩余5字节" in short[3], short)
    check("数据不足提示保留声明节点数量",
          short is not None and "节点数量=1" in short[3], short)

    frame = build_gdw_f315(bytes([NEIGHBOR_MAX_NODES + 1]))
    rows = parser.parse_to_table(frame)
    cnt = find_row(rows, "节点数量")
    check("节点数量 101 标注超过规范上限",
          cnt and cnt[2] == "101" and "超过规范上限" in cnt[3], cnt)

    frame = build_gdw_f315(b"")
    rows = parser.parse_to_table(frame)
    empty = find_row(rows, "说明")
    check("上行空数据单元提示数据单元为空", empty and empty[2] == "数据单元为空", empty)

    frame = build_gdw_f315(bytes([1]) + F315_NODE1 + b"\xAA\xBB")
    rows = parser.parse_to_table(frame)
    rest = find_row(rows, "剩余数据")
    check("节点数据后多余字节单独列出",
          rest and rest[2] == "2字节" and "AA BB" in rest[1], rest)


def test_t698_reference_frames():
    section("[5] 协议8 OAD=EB030313 文档参考报文（GET-Request / GET-Response）")
    parser = DLT69845Parser()

    req = parser.parse(hx(T698_REQ))
    check("GET-Request 解析状态成功", req.get("解析状态") == "成功")
    apdu = req.get("链路用户数据", {}).get("APDU", {})
    check("APDU 类型 = GET-Request", apdu.get("APDU类型") == "GET-Request", apdu.get("APDU类型"))
    check("子类型 = GetRequestNormalList", apdu.get("子类型") == "GetRequestNormalList", apdu.get("子类型"))
    oads = apdu.get("OAD列表", [])
    check("请求 OAD = EB030313", oads and oads[0].get("原始值") == "EB030313", oads)
    check("OAD 语义说明含通信质量",
          oads and "通信质量" in oads[0].get("语义说明", ""), oads and oads[0].get("语义说明"))
    check("请求帧 HCS/FCS 通过",
          req["帧头校验HCS"]["校验结果"] == "通过" and req["帧校验FCS"]["校验结果"] == "通过")

    resp = parser.parse(hx(T698_RESP))
    check("GET-Response 解析状态成功", resp.get("解析状态") == "成功")
    apdu = resp.get("链路用户数据", {}).get("APDU", {})
    check("APDU 类型 = GET-Response", apdu.get("APDU类型") == "GET-Response", apdu.get("APDU类型"))
    check("子类型 = GetResponseNormalList", apdu.get("子类型") == "GetResponseNormalList", apdu.get("子类型"))
    items = apdu.get("列表", [])
    check("响应列表含 1 项", len(items) == 1, len(items))
    item = items[0] if items else {}
    check("响应 OAD = EB030313", item.get("OAD", {}).get("原始值") == "EB030313", item.get("OAD"))
    check("数据 A-XDR 类型为 octet-string",
          item.get("数据", {}).get("类型") == "octet-string", item.get("数据", {}).get("类型"))
    biz = item.get("数据业务") or {}
    check("产生数据业务解码", bool(biz), item.get("数据业务"))
    check("节点数量 = 1（原始 01）",
          biz.get("节点数量", {}).get("值") == 1 and biz.get("节点数量", {}).get("原始值") == "01",
          biz.get("节点数量"))
    check("节点1地址 = 000006881203（大端）",
          biz.get("节点1地址", {}).get("值") == "000006881203"
          and biz.get("节点1地址", {}).get("原始值") == "000006881203",
          biz.get("节点1地址"))
    check("地址说明标注大端",
          "大端" in biz.get("节点1地址", {}).get("说明", ""), biz.get("节点1地址"))
    expected = {
        "节点1载波上下行通信成功率": ("100%", "64"),
        "节点1载波信噪比SNR": ("67%", "43"),
        "节点1载波信号质量RSSI": ("100%", "64"),
        "节点1无线上下行通信成功率": ("0%", "00"),
        "节点1无线信噪比SNR": ("0%", "00"),
        "节点1无线信号质量RSSI": ("0%", "00"),
    }
    for name, (val, raw) in expected.items():
        f = biz.get(name, {})
        check(f"{name} = {val}（原始 {raw}）",
              f.get("值") == val and f.get("原始值") == raw, f)
    check("响应帧 HCS/FCS 通过",
          resp["帧头校验HCS"]["校验结果"] == "通过" and resp["帧校验FCS"]["校验结果"] == "通过")

    rows = parser.parse_to_table(hx(T698_RESP))
    r_addr = find_row(rows, "节点1地址")
    check("表格展示节点1地址行",
          r_addr is not None and str(r_addr[2]) == "000006881203", r_addr)
    r_succ = find_row(rows, "节点1载波上下行通信成功率")
    check("表格展示节点1载波成功率 = 100%",
          r_succ is not None and str(r_succ[2]) == "100%", r_succ)
    check("表格展示节点数量 = 1",
          (find_row(rows, "节点数量") or [None, None, None])[2] in ("1", 1),
          find_row(rows, "节点数量"))


def test_t698_normal_and_variants():
    section("[6] 协议8 GET-Response Normal / 多节点 / 截断 / 报告")
    apdu_parser = DLT69845APDUParser()

    normal = apdu_parser.parse(build_apdu_eb030313(T698_PAYLOAD1, normal=True))
    check("GET-Response Normal 解析成功", normal.get("解析状态") == "成功", normal.get("解析状态"))
    check("子类型 = GetResponseNormal", normal.get("子类型") == "GetResponseNormal", normal.get("子类型"))
    biz = normal.get("数据业务") or {}
    check("Normal 分支节点1地址正确",
          biz.get("节点1地址", {}).get("值") == "000006881203", biz.get("节点1地址"))
    check("Normal 分支成功率 100%",
          biz.get("节点1载波上下行通信成功率", {}).get("值") == "100%", biz.get("节点1载波上下行通信成功率"))

    node1_be = bytes.fromhex("000006881203") + bytes([90, 80, 70, 85, 75, 65])
    node2_be = bytes.fromhex("520999112104") + bytes([62, 66, 96, 100, 50, 59])
    payload2 = bytes([2]) + node1_be + node2_be
    res2 = apdu_parser.parse(build_apdu_eb030313(payload2, normal=False))
    item2 = res2["列表"][0]
    biz2 = item2.get("数据业务") or {}
    check("多节点：节点数量 = 2", biz2.get("节点数量", {}).get("值") == 2, biz2.get("节点数量"))
    check("多节点：节点1地址/成功率",
          biz2.get("节点1地址", {}).get("值") == "000006881203"
          and biz2.get("节点1载波上下行通信成功率", {}).get("值") == "90%", biz2)
    check("多节点：节点2地址/指标",
          biz2.get("节点2地址", {}).get("值") == "520999112104"
          and biz2.get("节点2载波信噪比SNR", {}).get("值") == "66%"
          and biz2.get("节点2无线信号质量RSSI", {}).get("值") == "59%", biz2)

    trunc_payload = bytes([2]) + node1_be + b"\x01\x02\x03"
    res3 = apdu_parser.parse(build_apdu_eb030313(trunc_payload))
    biz3 = res3["列表"][0].get("数据业务") or {}
    trunc_key = "节点2 (解析截断)"
    check("截断：仅解析完整节点1",
          biz3.get("节点1地址", {}).get("值") == "000006881203" and "节点2地址" not in biz3, list(biz3))
    check("截断：给出节点2数据不足提示",
          trunc_key in biz3 and "剩余3字节" in biz3[trunc_key].get("值", ""), biz3.get(trunc_key))

    trail_payload = bytes([1]) + node1_be + b"\xAA"
    res4 = apdu_parser.parse(build_apdu_eb030313(trail_payload))
    biz4 = res4["列表"][0].get("数据业务") or {}
    check("多余字节列入剩余数据", biz4.get("剩余数据", {}).get("值") == "AA", biz4.get("剩余数据"))

    res5 = apdu_parser.parse(build_apdu_eb030313(bytes([101])))
    biz5 = res5["列表"][0].get("数据业务") or {}
    check("超过 100 节点给上限说明",
          "超过规范上限" in biz5.get("节点数量", {}).get("说明", ""), biz5.get("节点数量"))

    report_apdu = (bytes([0x88, 0x01, 0x00, 0x01]) + bytes.fromhex("EB030313")
                   + bytes([0x01, 0x09, 0x0D]) + T698_PAYLOAD1 + bytes([0x00, 0x00]))
    report = apdu_parser.parse(report_apdu)
    check("REPORT-Notification 解析成功", report.get("解析状态") == "成功", report.get("解析状态"))
    rbiz = report.get("数据业务") or {}
    check("REPORT 分支 EB030313 业务解码",
          rbiz.get("节点1地址", {}).get("值") == "000006881203"
          and rbiz.get("节点1载波信噪比SNR", {}).get("值") == "67%", rbiz)

    check("非 octet-string 内容不误判为节点数据",
          apdu_parser._decode_eb030313_neighbor_quality({"类型": "uint8", "解析值": "01"}) is None)
    non_octet = apdu_parser.parse(bytes([0x85, 0x01, 0x01]) + bytes.fromhex("EB030313")
                                  + bytes([0x01, 0x03, 0x01]))
    check("非 octet-string 仍可解析且不误生成节点业务",
          non_octet.get("解析状态") == "成功" and not non_octet.get("数据业务"),
          non_octet.get("解析状态"))
    check("空 octet-string 不崩溃",
          apdu_parser.parse(bytes([0x85, 0x01, 0x01]) + bytes.fromhex("EB030313")
                            + bytes([0x01, 0x09, 0x00])).get("解析状态") == "成功")


if __name__ == "__main__":
    test_shared_parser()
    test_gdw_f315_name_and_generation()
    test_gdw_f315_response()
    test_gdw_f315_edge_cases()
    test_t698_reference_frames()
    test_t698_normal_and_variants()
    print(f"\n全部 {passed} 项测试通过" if failed == 0 else f"\n失败 {failed} 项 / 通过 {passed} 项")
    raise SystemExit(1 if failed else 0)
