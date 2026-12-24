# -*- coding: utf-8 -*-
"""协议6 山东量测开关扩展 DI ``02810000`` 解析回归。

规范来源：
- ``协议文档/6.645协议/山东量测开关载波模块开发技术要求-正泰-v20241104.docx``
- ``协议文档/11.HDC协议/2024年2批HDC模块即装即采增补协议要求(山东).md``

覆盖：
  [1] DI 元数据 / 合并 / 查询页
  [2] 用户截图读请求（11H，仅 DI）
  [3] 文档应答原帧（91H，14 台下挂电表）
  [4] 边界：0 台、截断、数量超限、非 BCD、保留协议、多余字节、写请求

运行：``python test/test_dlt645_sd_switch_ext.py``
"""

import _path_setup  # noqa: E402,F401

import sys  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import dlt645_sd_switch_ext as ext  # noqa: E402
from dlt645_di_lookup import get_dlt645_di_lookup  # noqa: E402
from dlt645_parser import DLT645Parser  # noqa: E402
from protocol_registry import build_gui_parser  # noqa: E402

PASS = 0
FAIL = 0


def check(cond, msg):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {msg}")
    else:
        FAIL += 1
        print(f"  [FAIL] {msg}")


def rows_map(rows):
    out = {}
    for row in rows:
        if len(row) == 4:
            out[row[0]] = (row[1], row[2], row[3])
        else:
            out[row[0]] = (row[1], "", row[2])
    return out


def parse_hex(text: str) -> dict:
    return DLT645Parser().parse(bytes.fromhex(text.replace(" ", "").replace("\n", "")))


REQ_HEX = "68 AA AA AA AA AA AA 68 11 04 33 33 B4 35 30 16"
RESP_HEX = (
    "68 07 00 00 00 00 00 68 91 67 33 33 B4 35 41 67 33 33 33 33 33 36 "
    "34 33 33 33 33 33 36 35 33 33 33 33 33 36 36 33 33 33 33 33 36 37 "
    "33 33 33 33 33 36 38 33 33 33 33 33 36 39 33 33 33 33 33 35 3B 33 "
    "33 33 33 33 35 3C 33 33 33 33 33 35 43 33 33 33 33 33 35 44 33 33 "
    "33 33 33 35 45 33 33 33 33 33 35 46 33 33 33 33 33 35 47 33 33 33 "
    "33 33 35 BB 16"
)
DI_LOGICAL = "00 00 81 02"


print("[1] DI 元数据 / 合并 / 查询页")
check(len(ext.SWITCH_DI_MAP) == 1, "扩展表只定义 1 个 DI")
check(ext.is_switch_di("02810000"), "识别 02810000")
check(ext.is_switch_di("02810000".lower()), "DI 判定大小写不敏感")
check(not ext.is_switch_di("028100FF"), "不误认无线在网状态 028100FF")
base = {"00010000": {"name": "保底"}}
merged = ext.merge_switch_di_map(base)
check("00010000" in merged and "02810000" in merged, "合并保留基础 DI 并加入扩展 DI")
check("02810000" not in base, "合并不修改入参")
check(merged["02810000"]["name"] == "量测开关单元下挂电表地址", "DI 名称正确")
parser_map = DLT645Parser._load_di_map()
check("02810000" in parser_map, "解析器 DI 表含 02810000")
check("00010000" in parser_map, "解析器 DI 表仍含标准 DI")
lookup = get_dlt645_di_lookup()
info = lookup.get_di_info("02810000") or {}
check(info.get("name") == "量测开关单元下挂电表地址", "查询页 get_di_info 命中")
check(any(item[0] == "02810000" for item in lookup.search("量测开关")),
      "查询页搜索「量测开关」命中 02810000")


print("[2] 用户截图读请求（11H，仅 DI）")
req = parse_hex(REQ_HEX)
check(req["valid"] is True, "读请求结构/校验通过")
check(req["control"] == 0x11, "控制码 11H")
check(req["di_code"] == "02810000", "DI 识别 02810000")
check(req["di_desc"] == "量测开关单元下挂电表地址", "DI 名称已替换「未知数据标识」")
req_fields = rows_map(req["fields"])
check("  └ 数据单元" in req_fields, "读请求输出数据单元说明")
check("读请求" in req_fields["  └ 数据单元"][1], "读请求说明明确无数据单元")
check("  └ 下挂电表数量" not in req_fields, "读请求不伪造数量/地址字段")
rows_resp_empty, _ = ext.parse_switch_di(
    "02810000", 0x91, bytes.fromhex(DI_LOGICAL.replace(" ", "")))
rf_resp_empty = rows_map(rows_resp_empty)
check(rf_resp_empty["  └ 数据单元"][1] == "无（应答未带数据）",
      "91H 空数据应答不误报为读请求")
gui = build_gui_parser(6, DLT645Parser())
gui_table = gui.parse_to_table(bytes.fromhex(REQ_HEX.replace(" ", "")))
di_row = [r for r in gui_table if r[0] == "数据标识 DI"]
check(bool(di_row) and "量测开关单元下挂电表地址" in str(di_row[0][2]),
      "GUI 转表后 DI 行显示业务名称")


print("[3] 文档应答原帧（91H，14 台下挂电表）")
resp = parse_hex(RESP_HEX)
check(resp["valid"] is True, "应答结构/校验通过")
check(resp["data_length"] == 103, "数据长度 103")
check(resp["di_code"] == "02810000", "应答 DI 识别 02810000")
check(resp["di_desc"] == "量测开关单元下挂电表地址", "应答 DI 名称正确")
rf = rows_map(resp["fields"])
check("  └ 下挂电表数量" in rf, "输出下挂电表数量")
check(rf["  └ 下挂电表数量"][1] == "14 台", "数量 M=14 台")
for i in range(1, 15):
    key = f"  └ 下挂电表{i} 通信地址"
    check(key in rf, f"下挂电表{i} 地址行存在")
check(rf["  └ 下挂电表1 通信地址"][1] == "000000000034",
      "电表1地址 000000000034（BCD 低位在前）")
check(rf["  └ 下挂电表2 通信地址"][1] == "000000000001",
      "电表2地址 000000000001")
check(rf["  └ 下挂电表14 通信地址"][1] == "000000000014",
      "电表14地址 000000000014")
for i in range(1, 7):
    val = rf[f"  └ 下挂电表{i} 协议类型"][1]
    check(val == "DL/T698.45", f"电表{i} 协议类型 03H → DL/T698.45")
for i in range(7, 15):
    val = rf[f"  └ 下挂电表{i} 协议类型"][1]
    check(val == "DL/T645-2007", f"电表{i} 协议类型 02H → DL/T645-2007")
check("数据内容(原始)" in rf and rf["数据内容(原始)"][0].startswith("0E34000000000003"),
      "保留减 33H 后原始数据域备查")
resp_gui = build_gui_parser(6, DLT645Parser()).parse_to_table(
    bytes.fromhex(RESP_HEX.replace(" ", "")))
check(any("量测开关单元下挂电表地址" in str(r[2]) for r in resp_gui if r[0] == "数据标识 DI"),
      "GUI 转表后应答 DI 行显示业务名称")


def parse_body(ctrl: int, body: bytes):
    di = bytes.fromhex(DI_LOGICAL)
    return ext.parse_switch_di("02810000", ctrl, di + body)


print("[4] 边界与异常")
rows0, name0 = parse_body(0x91, bytes([0]))
rf0 = rows_map(rows0)
check(name0 == "量测开关单元下挂电表地址", "0 台返回业务名")
check(rf0["  └ 下挂电表数量"][1] == "0 台（无下挂）", "0 台提示明确")
check(not any(" 通信地址" in k for k in rf0), "0 台不输出地址行")

rows1, _ = parse_body(0x91, bytes([1]) + bytes.fromhex("112233445566") + bytes([0x00]))
rf1 = rows_map(rows1)
check(rf1["  └ 下挂电表1 通信地址"][1] == "665544332211",
      "1 台地址反转 BCD 正确")
check(rf1["  └ 下挂电表1 协议类型"][1] == "透明传输", "00H → 透明传输")

bad_addr = bytes([1]) + bytes([0x0F, 0, 0, 0, 0, 0]) + bytes([0x02])
rows_bad, _ = parse_body(0x91, bad_addr)
rf_bad = rows_map(rows_bad)
check(rf_bad["  └ 下挂电表1 通信地址"][1] == "（BCD 非法）",
      "非 BCD 地址标「（BCD 非法）」")

reserved = bytes([1]) + bytes(6) + bytes([0x7F])
rows_rsv, _ = parse_body(0x91, reserved)
rf_rsv = rows_map(rows_rsv)
check("保留/未知" in rf_rsv["  └ 下挂电表1 协议类型"][1],
      "未定义协议值标「保留/未知」")

short = bytes([2]) + bytes.fromhex("01000000000002") + bytes([0xAA, 0xBB, 0xCC])
rows_short, _ = parse_body(0x91, short)
rf_short = rows_map(rows_short)
check("  └ ⚠ 数据域不足" in rf_short, "记录不足给出数据域不足")
check("  └ 下挂电表1 通信地址" in rf_short, "完整记录仍解析")
check("  └ ⚠ 下挂电表2（不完整）" in rf_short, "残记录单独告警")

rows_over, _ = parse_body(0x91, bytes([33]))
rf_over = rows_map(rows_over)
check("  └ ⚠ 数量超限" in rf_over, "M>32 给出数量超限告警")

rows_extra, _ = parse_body(0x91, bytes([0, 0xAA, 0xBB]))
rf_extra = rows_map(rows_extra)
check("  └ 多余字节" in rf_extra, "超出 M×7 的尾部数据单独列出")

rows_wr, _ = parse_body(0x14, bytes([1, 2, 3, 4]))
rf_wr = rows_map(rows_wr)
check("  └ 写数据请求" in rf_wr, "14H 写请求标注未定义写入格式")
check("  └ 下挂电表数量" not in rf_wr, "14H 不把密码字节误当数量")

rows_short_di, _ = ext.parse_switch_di("02810000", 0x91, b"\x00")
check("  └ ⚠ 数据域不足" in rows_map(rows_short_di), "数据域不足 4B 不崩溃")
check(ext.parse_switch_di("00010000", 0x91, b"\x00" * 8) == ([], ""),
      "非本扩展 DI 返回空")

print()
if FAIL:
    print(f"❌ {FAIL} 项失败 / {PASS} 项通过")
    sys.exit(1)
print(f"✅ 全部通过（{PASS} 项）")
