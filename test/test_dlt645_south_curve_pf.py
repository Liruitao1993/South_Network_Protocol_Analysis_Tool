# -*- coding: utf-8 -*-
"""南网 645 功率因数 DI 与负荷曲线数据点值/单位回归（协议0 + 协议6）。"""

import _path_setup  # noqa: E402,F401

import sys  # noqa: E402

from dlt645_di_lookup import get_dlt645_di_lookup  # noqa: E402
from dlt645_parser import DLT645Parser  # noqa: E402
from protocol_parser import ProtocolFrameParser  # noqa: E402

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


def build_645_frame(di: str, value: bytes = b"\x02\x02") -> bytes:
    payload = bytes.fromhex(di)[::-1] + value
    data = bytes((b + 0x33) & 0xFF for b in payload)
    body = bytes.fromhex("68") + bytes.fromhex("000000000001") + bytes.fromhex("68") + bytes([0x91, len(data)]) + data
    return body + bytes([sum(body) & 0xFF, 0x16])


print("[1] 协议6 南网061205xx功率因数 DI")
for di, expected in (
    ("06120500", "总功率因数"),
    ("06120501", "A功率因数"),
    ("06120502", "B功率因数"),
    ("06120503", "C功率因数"),
    ("061205FF", "功率因数曲线数据块"),
):
    result = DLT645Parser.parse(build_645_frame(di, b"" if di.endswith("FF") else b"\x02\x02"))
    check(result.get("di_code") == di, f"{di} 识别成功")
    check(result.get("di_desc") == expected, f"{di} -> {expected}")

lookup = get_dlt645_di_lookup()
info = lookup.get_di_info("06120500") or {}
check(info.get("name") == "总功率因数", "查询页命中 06120500")
check(any(item[0] == "06120500" for item in lookup.search("功率因数")), "查询页搜索功率因数命中 06120500")

print("[2] 协议0 负荷曲线数据项")
parser = ProtocolFrameParser()
content = bytes.fromhex(
    "02 02 00 25 17 24 12 26 01 01 04 "
    "00 03 12 06 11 11 11 "
    "00 04 12 06 22 22 22 "
    "00 05 12 06 12 34 "
    "FF 05 12 06 00 00 00 00 00 00 00 00"
)
parsed = parser._parse_load_curve_data(content)
names = [item["数据标识"]["说明"] for item in parsed["数据项列表"]]
check(names[0] == "总有功功率", "06120300 -> 总有功功率")
check(names[1] == "总无功功率", "06120400 -> 总无功功率")
check(names[2] == "总功率因数", "06120500 -> 总功率因数")
check(names[3] == "功率因数曲线数据块", "061205FF -> 功率因数曲线数据块")
check(parsed["数据项列表"][0]["数据点"]["解析值"] == "点1: 11.1111 kW", "总有功功率按 XX.XXXX 解码")
check(parsed["数据项列表"][1]["数据点"]["解析值"] == "点1: 22.2222 kvar", "总无功功率按 XX.XXXX 解码")
check(parsed["数据项列表"][2]["数据点"]["解析值"] == "点1: 3.412", "总功率因数按 X.XXX 解码")
check(parsed["数据项列表"][2]["数据点"]["原始值"] == "点1: 1234", "原始值列保留原始 HEX")
check(parsed["数据项列表"][3]["数据点"]["解析值"] ==
      "点1: 总功率因数=0.000, A相功率因数=0.000, B相功率因数=0.000, C相功率因数=0.000",
      "功率因数数据块逐子项解码")
check("未知数据项" not in " ".join(names), "负荷曲线功率因数不再显示未知")

print("[3] 截图报文：A相电流 0.003A + 总功率因数 1.000")
jump_content = (
    bytes.fromhex("02 02 00 50 17 24 12 26 05 01 02 01 02 12 06")
    + bytes.fromhex("03 00 00") * 5
    + bytes.fromhex("00 05 12 06")
    + bytes.fromhex("00 10") * 5
)
jump_parsed = parser._parse_load_curve_data(jump_content)
jump_items = jump_parsed["数据项列表"]
check([it["数据标识"]["说明"] for it in jump_items] == ["A相电流", "总功率因数"],
      "截图数据项识别为 A相电流 / 总功率因数")
check(jump_items[0]["数据"] == "030000" * 5, "数据行保留原始 HEX 供核对")
check(jump_items[0]["数据点"]["解析值"] == "; ".join(f"点{i}: 0.003 A" for i in range(1, 6)),
      "A相电流每个点显示 0.003 A")
check(jump_items[0]["数据点"]["原始值"] == "; ".join(f"点{i}: 030000" for i in range(1, 6)),
      "数据点原始值列保留逐点 HEX")
check(jump_items[1]["数据点"]["解析值"] == "; ".join(f"点{i}: 1.000" for i in range(1, 6)),
      "总功率因数每个点显示 1.000")

print("[4] 数据块逐字段单位 / 无数据 / 非法 BCD 回退")
energy_content = (
    bytes.fromhex("02 02 00 50 17 24 12 26 01 01 01 FF 06 12 06")
    + bytes.fromhex("78 56 34 12 00 00 00 00 01 00 00 00 02 00 00 00")
)
energy_items = parser._parse_load_curve_data(energy_content)["数据项列表"]
check(energy_items[0]["数据点"]["解析值"] ==
      "点1: 正向有功总电能=123456.78 kWh, 反向有功总电能=0.00 kWh, "
      "组合无功1总电能=0.01 kvarh, 组合无功2总电能=0.02 kvarh",
      "电能数据块各子项使用各自单位")

no_data_content = (
    bytes.fromhex("02 02 00 50 17 24 12 26 01 01 01 FF 06 12 06")
    + b"\xFF" * 16
)
no_data_items = parser._parse_load_curve_data(no_data_content)["数据项列表"]
check(no_data_items[0]["数据点"]["解析值"] == "点1: 无数据", "全 FF 数据块仍显示无数据")

partial_content = (
    bytes.fromhex("02 02 00 50 17 24 12 26 01 01 01 FF 02 12 06")
    + bytes.fromhex("03 00 00 FF FF FF 05 00 00")
)
partial_items = parser._parse_load_curve_data(partial_content)["数据项列表"]
check(partial_items[0]["数据点"]["解析值"] ==
      "点1: A相电流=0.003 A, B相电流=无数据, C相电流=0.005 A",
      "块内单个 FF 子项显示无数据且其它子项正常解码")

bad_content = bytes.fromhex("02 02 00 50 17 24 12 26 01 01 01 00 05 12 06 FA 0F")
bad_items = parser._parse_load_curve_data(bad_content)["数据项列表"]
check(bad_items[0]["数据点"]["解析值"] == "点1: FA0F", "非法 BCD 回退原始 HEX")

print("[5] 截图完整帧端到端")
frame_body = bytes.fromhex(
    "68 47 00 E0 22 00 25 70 39 11 65 27 99 02 33 00 05 26 01 05 05 E8 09 00 2C"
) + jump_content
frame = frame_body + bytes([sum(frame_body[3:]) & 0xFF, 0x16])
frame_res = parser.parse(frame)
check(frame_res.get("解析状态") == "成功", "截图完整帧解析成功")
frame_items = frame_res["用户数据区"]["数据标识内容"]["报文内容解析"]["数据项列表"]
check(frame_items[0]["数据点"]["解析值"] == jump_items[0]["数据点"]["解析值"],
      "端到端 A相电流数据点一致")
check(frame_items[1]["数据点"]["解析值"] == jump_items[1]["数据点"]["解析值"],
      "端到端 总功率因数数据点一致")

print()
if FAIL:
    print(f"FAILED: {FAIL} / PASS: {PASS}")
    sys.exit(1)
print(f"ALL PASS: {PASS}")
