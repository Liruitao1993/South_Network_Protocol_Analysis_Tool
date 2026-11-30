"""645 负荷曲线多点解析 + 批量摘要数据项名/解析值（1.26.35）

依据：国网计量中心第4号补遗 附件二 2.2「上行报文的数据域格式」——
数据标识(4B) + 曲线时标 YYMMDDhhmm(5B，线上低字节在前：分/时/日/月/年) + 时间点1..n 数据值
（每点长度 = 该 DI 的「数据长度（字节）」列）。注1 点间隔=负荷记录存储间隔；注5 无记录瞬时量补 FF。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _path_setup  # noqa: E402,F401,E501

from dlt645_data_codec import (  # noqa: E402
    curve_time_label, decode_curve, is_curve_di,
)
from dlt645_parser import DLT645Parser  # noqa: E402
import nested_frame_detect as nfd  # noqa: E402

PASSED = 0
FAILED = 0
DETAILS = []


def check(name, cond, detail: object = ""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
    else:
        FAILED += 1
        DETAILS.append(f"{name} :: {detail}")


def frame(di_wire, body, addr=b"\x74\x80\x60\x03\x19\x00", ctrl=0x91):
    """组一帧 645（DI 线上序 + 数据体，整体 +0x33 混淆）。"""
    data = bytes(di_wire) + bytes(body)
    scram = bytes((b + 0x33) & 0xFF for b in data)
    head = b"\x68" + addr + b"\x68" + bytes([ctrl]) + bytes([len(data)])
    cs = sum(head + scram) & 0xFF
    return head + scram + bytes([cs]) + b"\x16"


def rows_of(result, key):
    out = []
    for row in result["fields"]:
        if key in str(row[0]):
            out.append(row)
    return out


# ── [1] 基础判据 ─────────────────────────────────────────────────────────
check("is_curve_di 正常", is_curve_di("06100300") is True)
check("is_curve_di 数据块排除", is_curve_di("061003FF") is False, "0610xxFF 是数据块")
check("is_curve_di 非曲线", is_curve_di("00010000") is False)
check("is_curve_di 空值", is_curve_di("") is False)

check("时标正常", curve_time_label(bytes([0x30, 0x17, 0x28, 0x11, 0x26])) == "2026-11-28 17:30",
      curve_time_label(bytes([0x30, 0x17, 0x28, 0x11, 0x26])))
check("时标非法半字节", curve_time_label(bytes([0x30, 0x1A, 0x28, 0x11, 0x26])) is None)
check("时标月份越界", curve_time_label(bytes([0x30, 0x17, 0x28, 0x13, 0x26])) is None)
check("时标不足 5B", curve_time_label(bytes([0x30, 0x17])) is None, "少于 5 字节返回 None")

# ── [2] 现场形态：06100300（3B/点，4 点）────────────────────────────────
BODY = bytes([0x30, 0x17, 0x28, 0x11, 0x26]) + bytes([
    0x26, 0x30, 0x24,   # 24.3026
    0x01, 0x57, 0x54,   # 54.5701
    0x01, 0x56, 0x69,   # 69.5601
    0x01, 0x59, 0x72,   # 72.5901
])
rows, meta = decode_curve("06100300", BODY, "XX.XXXX", "kW", "负荷曲线-总有功功率", 3)
rows = rows or []
meta = meta or {}
check("decode_curve 返回 rows", bool(rows))
check("decode_curve 返回 meta", bool(meta))
check("时标行文本", rows and rows[0][0] == "曲线时标" and rows[0][2] == "2026-11-28 17:30", rows[:1])
check("点数 = 4", meta.get("points") == 4, meta)
check("第1点", len(rows) > 1 and rows[1][2] == "24.3026 kW", rows[1:2])
check("第2点", len(rows) > 2 and rows[2][2] == "54.5701 kW", rows[2:2] and rows[2][2])
check("第3点", len(rows) > 3 and rows[3][2] == "69.5601 kW", rows[3:3] and rows[3][2])
check("第4点", len(rows) > 4 and rows[4][2] == "72.5901 kW", rows[4:4] and rows[4][2])
check("时间点行数", len(rows_of({"fields": rows}, "时间点")) == 4)
check("无多余字节行", not rows_of({"fields": rows}, "多余字节"), "17 = 5 + 4×3")
check("meta.values 与行一致", meta.get("values") == ["24.3026 kW", "54.5701 kW",
                                                   "69.5601 kW", "72.5901 kW"], meta.get("values"))

# ── [3] 解析器端到端（读数据应答）────────────────────────────────────────
res = DLT645Parser().parse(frame(bytes([0x00, 0x03, 0x10, 0x06]), BODY))
check("解析有效", res["valid"] is True, res.get("checksum_valid"))
check("DI 书写序", res["di_code"] == "06100300", res["di_code"])
check("DI 名称", res["di_desc"] == "负荷曲线-总有功功率", res["di_desc"])
check("带 curve meta", bool(res.get("curve")), res.get("curve"))
check("时标行", len(rows_of(res, "曲线时标")) == 1)
check("时间点 4 行", len(rows_of(res, "时间点")) == 4)
单值 = rows_of(res, "数据值")
check("不再生成单值行", not 单值, f"曲线应逐点展开，却仍有数据值行：{单值}")
拼接数 = any("1725901695" in str(r) for r in res["fields"])
check("不出现 34 位拼接数", not 拼接数, "旧实现把 17B 当一个 BCD 解，得到超长数字")

# ── [4] 余数字节 ────────────────────────────────────────────────────────
BODY_LEFT = BODY + bytes([0x12])
rows2, meta2 = decode_curve("06100300", BODY_LEFT, "XX.XXXX", "kW", "负荷曲线-总有功功率", 3)
rows2 = rows2 or []
meta2 = meta2 or {}
check("余数字节仍出 rows", bool(rows2))
left = rows_of({"fields": rows2}, "多余字节")
check("多余字节行存在", len(left) == 1, left)
check("多余字节提示写清剩余量", bool(left) and "剩余 1B" in left[0][3], left[:1])
check("点名 DI 长度列", bool(left) and "数据长度" in left[0][3], left[:1])
check("多余字节只影响行数", meta2.get("points") == 4, meta2)

# ── [5] 全 FF 点（补遗注5：该时刻无记录）────────────────────────────────
BODY_FF = bytes([0x30, 0x17, 0x28, 0x11, 0x26]) + bytes([
    0xFF, 0xFF, 0xFF,
    0x01, 0x57, 0x54,
    0x01, 0x56, 0x69,
    0x01, 0x59, 0x72,
])
rows3, meta3 = decode_curve("06100300", BODY_FF, "XX.XXXX", "kW", "负荷曲线-总有功功率", 3)
rows3 = rows3 or []
meta3 = meta3 or {}
check("全FF 点不硬解码", len(rows3) > 1 and rows3[1][2].startswith("该时刻无记录"), rows3[1:2])
check("全FF 说明带注5", len(rows3) > 1 and "注5" in rows3[1][3], rows3[1:2])
check("后续点正常", len(rows3) > 2 and rows3[2][2] == "54.5701 kW", rows3[2:3])
check("meta 保留全FF 语义", bool(meta3.get("values")) and
      str(meta3["values"][0]).startswith("该时刻无记录"), meta3.get("values"))

# ── [6] 非曲线 / 形状不成立 → 回退旧行为 ────────────────────────────────
check("数据体不足 5B 返回 None", decode_curve("06100300", bytes([0x01, 0x02]), "XX.XXXX", "kW", "", 3) == (None, None))
check("点长为 0 返回 None", decode_curve("06100300", BODY, "XX.XXXX", "kW", "", 0) == (None, None))
check("非曲线 DI 返回 None", decode_curve("00010000", BODY, "XXXXXX.XX", "kWh", "", 4) == (None, None))
check("数据块 DI 返回 None", decode_curve("061001FF", BODY, "XXX.X", "V", "", 2) == (None, None))

# 电能（4B）非曲线：输出与改动前逐字相同（只有一行「数据值」）
res_e = DLT645Parser().parse(frame(bytes([0x00, 0x00, 0x01, 0x00]),
                                     bytes([0x78, 0x56, 0x34, 0x12])))
check("电能仍是单值行", len(rows_of(res_e, "数据值")) == 1)
check("电能值正确", rows_of(res_e, "数据值")[0][2] == "123456.78 kWh",
      rows_of(res_e, "数据值")[0][2])
check("电能无 curve", not res_e.get("curve"))

# ── [7] 电压曲线（2B/点）与短数据体 ─────────────────────────────────────
BODY_V = bytes([0x15, 0x00, 0x28, 0x11, 0x26]) + bytes([0x51, 0x13, 0x50, 0x23])
rows_v, meta_v = decode_curve("06100101", BODY_V, "XXX.X", "V", "负荷曲线-A相电压", 2)
rows_v = rows_v or []
meta_v = meta_v or {}
check("电压曲线 2 点", meta_v.get("points") == 2, meta_v)
check("电压点1", len(rows_v) > 1 and rows_v[1][2] == "135.1 V", rows_v[1:2])
check("电压点2", len(rows_v) > 2 and rows_v[2][2] == "235.0 V", rows_v[2:3])

# ── [8] 批量摘要：数据项名 + 解析值 ─────────────────────────────────────
表 = [("报文内容", frame(bytes([0x00, 0x03, 0x10, 0x06]), BODY).hex().upper(), "", "")]
suffix = nfd.summary_item_ids(表, 0)
check("摘要含 DI", "DI:06100300" in suffix, suffix)
check("摘要含数据项名", "负荷曲线-总有功功率" in suffix, suffix)
check("摘要含点数", "4点" in suffix, suffix)
check("摘要含起始时标", "起2026-11-28 17:30" in suffix, suffix)
check("摘要拼接前缀", suffix.startswith(" | "), suffix)

表_单值 = [("报文内容", frame(bytes([0x00, 0x00, 0x01, 0x00]),
                              bytes([0x78, 0x56, 0x34, 0x12])).hex().upper(), "", "")]
suffix_s = nfd.summary_item_ids(表_单值, 0)
check("单值摘要含名称=值", "DI:00010000" in suffix_s and "=" in suffix_s, suffix_s)

表_未知 = [("报文内容", frame(bytes([0xDD, 0xCC, 0xBB, 0xAA]),
                              bytes([0x01, 0x02, 0x03, 0x04])).hex().upper(), "", "")]
suffix_u = nfd.summary_item_ids(表_未知, 0)
check("未知 DI 不编造名称", "DI:AABBCCDD" in suffix_u and "=" not in suffix_u, suffix_u)

# 无内嵌报文的帧：一个字都不加（既有摘要逐字不变）
表_空 = [("数据长度", "21 字节", "", "数据域字节数")]
check("无内嵌报文返回空串", nfd.summary_item_ids(表_空, 0) == "")

# 脏表不抛异常
for bad in ([("报文内容", None)], [("报文内容", "ZZ")], [(None, "68")], [()]):
    try:
        nfd.summary_item_ids(bad, 0)
        check("脏表不抛异常 " + str(len(bad)), True)
    except Exception as exc:  # noqa: BLE001
        check("脏表不抛异常 " + str(len(bad)), False, repr(exc))

print(f"结果: PASS={PASSED} FAIL={FAILED}")
for line in DETAILS:
    print("  ✗", line)
if FAILED:
    sys.exit(1)
