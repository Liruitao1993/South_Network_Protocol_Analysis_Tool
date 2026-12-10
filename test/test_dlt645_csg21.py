# -*- coding: utf-8 -*-
"""协议6 南网21（Q/CSG 1XXXXXX.1-2021）数据项表 + 曲线多点回归。

覆盖：
  A. 生成物结构不变量（条目数/族数/名称非空/费率族 65 条/时间序号不自相矛盾）
  B. ``csg21_lookup`` 命中与未命中
  C. ``merge_csg21_di_map`` 不覆盖既有键
  D. ``decode_body``：记录类逐字段解码 + 长度不符时按同格式重复切
  E. 端到端：现场负荷曲线帧 → 时标 + 4 个点
  F. GUI 转表（``DLT645GuiParser``）行内容
"""
import sys

import _path_setup  # noqa: E402,F401

import re  # noqa: E402

import dlt645_csg21_di as tbl  # noqa: E402
from dlt645_csg21_decode import decode_body  # noqa: E402
from dlt645_parser import DLT645Parser  # noqa: E402
from protocol_registry import DLT645GuiParser  # noqa: E402

DI = tbl.CSG21_DI
FAILS = []


def check(cond, label, detail=object()):
    """断言一条；失败记入 FAILS（detail 可为任意类型，内部转字符串）。"""
    if cond:
        return True
    text = "" if detail is object() else str(detail)
    FAILS.append("{}: {}".format(label, text))
    print("FAIL {}: {}".format(label, text))
    return False


# ---------- A. 表结构不变量 ----------
check(len(DI) >= 2000, "A1 条目数", len(DI))
fams = {k[:4] for k in DI}
check(len(fams) >= 120, "A2 族数", len(fams))
check(all(v.get("name") for v in DI.values()), "A3 名称非空")

# 费率族：每族必须同时有 总(00) / 费率1(01) / 费率63(3F)。
# 数据块位 FF 不纳入：文档个别行只写了「总/费率N」而漏写「数据块」名称，
# 那种行整组不入库（宁缺勿猜）——已知 004F 族缺 004FFF01（上1日数据块）。
for fam in ("004E", "004F", "0050"):
    keys = [k for k in DI if k.startswith(fam)]
    per_time = [k for k in keys if k[4:6] in ("00", "01", "3F")]
    check(len(per_time) >= 9, "A4 {} 费率位齐全".format(fam), len(per_time))
    names = [DI[k]["name"] for k in keys]
    check(not any("费率64" in n for n in names), "A5 {} 无越界费率".format(fam))

# 时间序号不变量：名称「上N小时/日/结算周期」的 N 必须等于 DI0
AGO_RE = re.compile(r"上(\d+)(?:小时|日|结算周期|月)")
bad_ago = []
for di, item in DI.items():
    m = AGO_RE.search(item.get("name") or "")
    if m and di[6:8] != "{:02X}".format(int(m.group(1))):
        bad_ago.append(di)
check(not bad_ago, "A6 时间序号与 DI0 一致", bad_ago[:5])

# ---------- B. lookup ----------
check(tbl.csg21_lookup("004e0000") is not None, "B1 大小写不敏感")
check(tbl.csg21_lookup("FFFFFFFE") is None, "B2 未收录返回 None")
check(tbl.csg21_lookup("") is None, "B3 空串返回 None")

# ---------- C. merge 不覆盖 ----------
base = {"004E0000": {"name": "既有条目"}}
merged, conflicts = tbl.merge_csg21_di_map(base)
check(merged["004E0000"]["name"] == "既有条目", "C1 既有键不被覆盖")
check("004E0000" in conflicts, "C2 冲突键被记录")
check(len(merged) == len(base) + len(DI) - len(conflicts), "C3 合并条数")

# ---------- D. decode_body ----------
rec = tbl.csg21_lookup("03300401")          # (上1次)校时记录内容，9 个字段
check(rec is not None and len(rec.get("fields") or []) >= 9, "D1 记录类字段数")
if rec:
    body = bytes.fromhex(
        "11223344"                          # 操作者代码 C0C1C2C3（4B）
        "2611251730"                        # 校时前时间 YYMMDDhhmmss 的前 5 字节
        "00"
        "2611251735" "00"                   # 校时后时间
    )
    rows = decode_body(rec["fields"] and body or body, rec)
    check(isinstance(rows, list) and rows, "D2 记录类可解码", len(rows))

# 多行同格式重复切：fields 每值 5 字节，实际 10 字节 ⇒ 2 点
item_rep = {"name": "测试重复", "fields": [
    {"name": "A", "data_type": "XXXXXX.XXXX", "length": 5, "unit": "kWh"},
    {"name": "B", "data_type": "XXXXXX.XXXX", "length": 5, "unit": "kWh"},
    {"name": "C", "data_type": "XXXXXX.XXXX", "length": 5, "unit": "kWh"},
]}
rows_rep = decode_body(bytes.fromhex("0102030405" "060708090A"), item_rep)
check(len(rows_rep) == 3, "D3 重复切点数含标题行", len(rows_rep))
check(any("解析点数" in str(r[0]) for r in rows_rep), "D4 给出解析点数")

# ---------- E. 现场负荷曲线帧（DI 06100300） ----------
CURVE = bytes.fromhex(
    "6874806003190068911533364339634A5844596357348A8734899C348CA5346116")
parsed = DLT645Parser().parse(CURVE)
check(parsed.get("di_code") == "06100300", "E1 DI", parsed.get("di_code"))
rows = DLT645GuiParser(DLT645Parser()).parse_to_table(CURVE)
labels = [str(r[0]) for r in rows]
check(any("曲线时标" in x for x in labels), "E2 有时标行", labels)
points = [r for r in rows if str(r[0]).startswith("时间点")]
check(len(points) == 4, "E3 曲线 4 点", len(points))
if len(points) == 4:
    vals = [str(r[2]) for r in points]
    check(vals[0].startswith("1.2430"), "E4 第1点数值", vals[0])
    check(vals[3].startswith("1.7259"), "E5 第4点数值", vals[3])

# ---------- F. 转表偏移不越界 ----------
check(all(isinstance(r[4], int) and r[4] >= 0 for r in rows), "F1 偏移为非负整数")

# ---------- G. 三类派生展开（省略号模板 / ZZ+同上 / 跨页续行） ----------
def _name(di):
    item = tbl.csg21_lookup(di)
    return (item or {}).get("name") or ""

# G1 数值序号模板：谐波群 01…29(41次) + FF 数据块
check("1次谐波群" in _name("020A0101"), "G1 谐波首点", _name("020A0101"))
check("41次谐波群" in _name("020A0129"), "G2 谐波末点", _name("020A0129"))
check("数据块" in _name("020A01FF"), "G3 谐波数据块", _name("020A01FF"))
check("间谐波" in _name("021B0101"), "G4 间谐波族", _name("021B0101"))
# G5 数据块不参与序号校验（只有执行点参与）

# G6/G7/G8 「ZZ + (同上)」事件族：按基准行逐字段复制，序号 2..100
check("上2次" in _name("03110102"), "G6 上2次事件", _name("03110102"))
check("上100次" in _name("03112264"), "G7 上100次事件", _name("03112264"))
check("数据块" in _name("0311FF64"), "G8 上N次数据块", _name("0311FF64"))

# G9 记录类「(同上)」必须带完整字段结构（不能只剩标题）
rec_clear = tbl.csg21_lookup("03300102")
check(rec_clear is not None and len(rec_clear.get("fields") or []) >= 9,
      "G9 同上记录保留字段", len((rec_clear or {}).get("fields") or []))

# G10 省略行（起点 … 终点）补齐中间序号
mid = tbl.csg21_lookup("05001102")
check(mid is not None and "上2次" in mid.get("name", ""), "G10 冻结曲线中间点", _name("05001102"))
check(len((mid or {}).get("fields") or []) ==
      len((tbl.csg21_lookup("05001101") or {}).get("fields") or []), "G11 中间点沿用字段结构")

# G12 跨页续行继承 DI3/DI2/DI1
check("负荷记录间隔" in _name("04000A09"), "G12 续行继承(04000A09)", _name("04000A09"))
check("低电压" in _name("04091202"), "G13 续行继承(04091202)", _name("04091202"))
check("组合有功费率8" in _name("06100D04"), "G14 续行继承(06100D04)", _name("06100D04"))

# G15 C 相电能族（只给 DI2 的续行按 00 补齐）
check("C相" in _name("003E0000"), "G15 C相电能", _name("003E0000"))
check("C相" in _name("00440000"), "G16 C相电能末点", _name("00440000"))

# G17 日统计族（本日 = 第 0 天，上N日模板）
check("本日" in _name("03700200"), "G17 本日统计", _name("03700200"))
check("上92日" in _name("0370025C"), "G18 上92日统计", _name("0370025C"))
check(len((tbl.csg21_lookup("03700205") or {}).get("fields") or []) >= 5,
      "G19 统计记录字段")

# G20 端到端：新事件 DI 解析出中文名（不落「未知数据标识」）
from dlt645_frame_gen import DLT645FrameGenerator  # noqa: E402

_evt = bytes(DLT645FrameGenerator().build_frame(
    "123456789012", 0x91, bytes.fromhex("02011103") + b"\x00" * 12))
_evt_res = DLT645Parser().parse(_evt)
check(_evt_res.get("di_code") == "03110102", "G20 事件 DI", _evt_res.get("di_code"))
check("停电发生" in (_evt_res.get("di_desc") or ""), "G21 事件中文名", _evt_res.get("di_desc"))

print("=" * 60)
if FAILS:
    print("失败 {} 项".format(len(FAILS)))
    for f in FAILS:
        print("  -", f)
    sys.exit(1)
print("全部通过")
