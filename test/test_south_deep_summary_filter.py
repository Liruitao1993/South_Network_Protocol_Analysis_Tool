# -*- coding: utf-8 -*-
"""协议0（南网）深度解析、批量业务摘要与搜索/业务过滤回归。

用户口径（2026-12-23）：
- 批量摘要直接体现业务细节（是上报抄读数据、曲线信息、还是上报从节点事件内容），
  不能只写「DI:上报从节点 / DI:上报任务数据」让人逐条点详情；
- 完善解析深度，不只是完善停电事件上报；
- 摘要区支持搜索与过滤，能高效定位停电事件等目标帧位置。

运行：QT_QPA_PLATFORM=offscreen python test/test_south_deep_summary_filter.py
"""
from __future__ import annotations

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "test"))
sys.path.insert(0, os.path.join(ROOT, "reflex_web"))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["NW_NO_SINGLE_INSTANCE"] = "1"

import _path_setup  # noqa: E402,F401
import _config_sandbox  # noqa: E402,F401

_config_sandbox.install()

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402

for _m in ("warning", "information", "critical", "question"):
    setattr(QMessageBox, _m, staticmethod(lambda *a, **k: 0))

import batch_core  # noqa: E402
import main_gui  # noqa: E402
import nested_frame_detect as nfd  # noqa: E402
from dlt645_frame_gen import DLT645FrameGenerator  # noqa: E402
from protocol_parser import ProtocolFrameParser  # noqa: E402
from protocol_tool import ControlField, Frame  # noqa: E402
from _batch_wait import wait_batch  # noqa: E402
from reflex_web import web_utils  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail="") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} | {str(detail)[:240]}")


def section(title: str) -> None:
    print(f"\n== {title} ==")


P = ProtocolFrameParser()
GEN645 = DLT645FrameGenerator()

# 固定外层地址（书写序）
SRC_HEX = "002100000001"
DST_HEX = "002100000005"


def build_south(di, content: bytes, add: int = 1, seq: int = 17, dir_flag: int = 1) -> bytes:
    di3, di2, di1, di0 = di
    di_int = (di3 << 24) | (di2 << 16) | (di1 << 8) | di0
    return Frame(
        control=ControlField(dir=dir_flag, prm=0, add=add),
        src_addr=bytes.fromhex(SRC_HEX),
        dst_addr=bytes.fromhex(DST_HEX),
        afn=di1,
        seq=seq,
        di=di_int,
        data=content,
    ).frame_pack()


def row_val(rows, name: str):
    for r in rows:
        if str(r[0]).strip() == name:
            return r
    return None


# ══════════════════════════════════════════════════════════════════════════
section("[1] 解析深度：DI 名称、事件 7B 组格式、PLUZ 2B 兼容、确认值、扩展事件")
# ══════════════════════════════════════════════════════════════════════════
check("DI 0502 名为「上报从节点事件」",
      P.DI_COMBINATION_MAP[(0xE8, 0x05, 0x05, 0x02)] == "上报从节点事件")
check("DI 0503 名为「上报从节点信息」",
      P.DI_COMBINATION_MAP[(0xE8, 0x05, 0x05, 0x03)] == "上报从节点信息")

# 用户截图中的真实事件内容：82 00 + 地址 050000002100（1B 长度 L=8，总长 33B）
f_ev_pwr_on = build_south((0xE8, 0x05, 0x05, 0x02), bytes.fromhex("08") + bytes.fromhex("8200050000002100"))
r_ev = P.parse(f_ev_pwr_on)
check("截图同款事件帧外层解析成功（33B、CS 通过）",
      len(f_ev_pwr_on) == 33 and r_ev.get("解析状态") == "成功", f"len={len(f_ev_pwr_on)} st={r_ev.get('解析状态')}")
rows_pwr_on = P.parse_to_table(f_ev_pwr_on)
check("事件类型行解析值为「上电事件」", row_val(rows_pwr_on, "事件类型")[2] == "上电事件")
check("单节点地址显示书写序 002100000005", row_val(rows_pwr_on, "电表地址(A0~A5)")[2] == DST_HEX)
s_pwr_on = batch_core.south_summary(rows_pwr_on)
check("截图同款帧摘要直接写出上电事件与地址", "上电事件" in s_pwr_on and DST_HEX in s_pwr_on, s_pwr_on)

# 停电事件 0x81
f_outage = build_south((0xE8, 0x05, 0x05, 0x02), bytes.fromhex("08") + bytes.fromhex("8100050000002100"), seq=166)
rows_outage = P.parse_to_table(f_outage)
s_outage = batch_core.south_summary(rows_outage)
check("停电事件摘要含「停电」关键词与地址（可直接搜索定位）",
      "停电事件" in s_outage and DST_HEX in s_outage, s_outage)
check("停电事件类型列 = 停电事件", batch_core.south_type_name(rows_outage) == "停电事件")
check("上电事件类型列 = 上电事件", batch_core.south_type_name(rows_pwr_on) == "上电事件")

# 1-1.md 表45 规范多节点示例：事件类型 0x82 + 3 组 [类型+6B地址] = 22B
ex_content = bytes.fromhex("82011100000000000211000000000002120000000000")
check("规范示例事件体为 22 字节（1 + 3×7）", len(ex_content) == 22)
f_multi = build_south((0xE8, 0x05, 0x05, 0x02), bytes([len(ex_content)]) + ex_content)
rows_multi = P.parse_to_table(f_multi)
cnt_r = row_val(rows_multi, "节点数量")
check("多节点事件解出节点数量 3", cnt_r is not None and str(cnt_r[2]) == "3", str(cnt_r))
addr_rows = [r for r in rows_multi if str(r[0]).strip() == "电表地址(A0~A5)"]
check("3 组地址按各自 7B 组精确切分（不吞下一组类型字节）",
      len(addr_rows) == 3
      and addr_rows[0][1] == ex_content[2:8].hex().upper()
      and addr_rows[1][1] == ex_content[9:15].hex().upper()
      and addr_rows[2][1] == ex_content[16:22].hex().upper(),
      str([(r[1], r[2]) for r in addr_rows]))
check("22B 整倍数消费后无「剩余数据」", row_val(rows_multi, "剩余数据") is None)
type_rows_in_list = [r for r in rows_multi if str(r[0]).strip() == "节点类型"]
check("3 组节点类型依次为 采集器 / 下接电表 / 下接电表",
      [r[2] for r in type_rows_in_list] == ["采集器", "采集器下接电表", "采集器下接电表"],
      str([r[2] for r in type_rows_in_list]))
s_multi = batch_core.south_summary(rows_multi)
check("多节点摘要同时列出 3 个节点的类型与地址",
      "3节点" in s_multi and "采集器" in s_multi and "下接电表" in s_multi, s_multi)

# 拒绝上报事件 0xA1 类型 00 单相模块 / 01 三相模块
f_a1 = build_south((0xE8, 0x05, 0x05, 0x02), bytes([8, 0xA1, 0x01]) + bytes.fromhex("050000002100"))
rows_a1 = P.parse_to_table(f_a1)
check("拒绝上报事件 01 → 三相模块",
      row_val(rows_a1, "类型")[2] == "三相模块" and "拒绝" in batch_core.south_summary(rows_a1))

# PLUZ 2B 长度域事件（自洽识别为 2B，内容不混 00）
f_ev2b = build_south((0xE8, 0x05, 0x05, 0x02), (8).to_bytes(2, "little") + bytes.fromhex("8100050000002100"))
rows_ev2b = P.parse_to_table(f_ev2b)
check("PLUZ 2B 长度事件自证切出干净 8B 内容",
      row_val(rows_ev2b, "报文内容")[1] == "8100050000002100"
      and "停电事件" in batch_core.south_summary(rows_ev2b), str(row_val(rows_ev2b, "报文内容")))

# 1B 事件长度声明不符（尾部多 1 字节）：仍按 1B 解不吞首字节，且给出长度不符说明
f_ev_trail = build_south((0xE8, 0x05, 0x05, 0x02), bytes([8]) + bytes.fromhex("8100050000002100") + b"\xEE")
rows_ev_trail = P.parse_to_table(f_ev_trail)
check("1B 长度不吻合时不盲切 2B（事件首字节 81 不丢）",
      row_val(rows_ev_trail, "事件类型")[1] == "0x81", str(row_val(rows_ev_trail, "事件类型")))

# E8 05 05 12 事件扩展：既有长度/内容保留，又深度展开事件体
f_ext = build_south((0xE8, 0x05, 0x05, 0x12), len(ex_content).to_bytes(2, "little") + ex_content)
rows_ext = P.parse_to_table(f_ext)
check("事件扩展 0512 保留 2B 报文长度与报文内容",
      str(row_val(rows_ext, "报文长度")[2]) == str(len(ex_content)) and row_val(rows_ext, "报文内容")[1] == ex_content.hex().upper(),
      str(row_val(rows_ext, "报文长度")))
check("事件扩展 0512 展开事件类型与 3 节点",
      row_val(rows_ext, "事件类型")[2] == "上电事件" and len([r for r in rows_ext if str(r[0]).strip() == "电表地址(A0~A5)"]) == 3)
check("事件扩展 0512 类型列识别为「上电事件」", batch_core.south_type_name(rows_ext) == "上电事件")

# 确认帧等待时间解析值
f_ack = build_south((0xE8, 0x01, 0x00, 0x01), (5).to_bytes(2, "little"), add=0, dir_flag=0)
rows_ack = P.parse_to_table(f_ack)
check("确认帧「等待时间」解析值显示 5（不再是 -）", row_val(rows_ack, "等待时间")[2] == "5")
check("确认摘要含「确认」与「等待:5秒」",
      batch_core.south_summary(rows_ack) == "确认 | 等待:5秒 | SEQ:17", batch_core.south_summary(rows_ack))

# 否认与任务状态
f_deny = build_south((0xE8, 0x01, 0x00, 0x02), b"\x07", add=0)
rows_deny = P.parse_to_table(f_deny)
check("否认摘要写明原因「表号不存在」",
      "表号不存在" in batch_core.south_summary(rows_deny) and "表号不存在" in batch_core.south_type_name(rows_deny))
f_ts_fail = build_south((0xE8, 0x05, 0x05, 0x05), (0x1234).to_bytes(2, "little") + bytes.fromhex("050000002100") + b"\x01")
rows_ts_fail = P.parse_to_table(f_ts_fail)
s_ts_fail = batch_core.south_summary(rows_ts_fail)
check("任务状态失败摘要含 失败原因/任务ID/地址",
      "失败" in s_ts_fail and "从节点无响应" in s_ts_fail and "任务ID:4660" in s_ts_fail and DST_HEX in s_ts_fail, s_ts_fail)

# 上报从节点信息 0503（不再与 0502 同名）
f_info3 = build_south((0xE8, 0x05, 0x05, 0x03), bytes([2]) + bytes.fromhex("010000000021020000000021"))
rows_info3 = P.parse_to_table(f_info3)
s_info3 = batch_core.south_summary(rows_info3)
check("上报从节点信息摘要含「上报从节点信息」、数量 2 和地址",
      "上报从节点信息" in s_info3 and "数量" in s_info3 and "210000000002" in s_info3, s_info3)


# ══════════════════════════════════════════════════════════════════════════
section("[2] 抄读数据内层、负荷曲线与其它参数摘要深度")
# ══════════════════════════════════════════════════════════════════════════
inner645 = GEN645.build_frame("002100000005", 0x91, bytes.fromhex("00000100") + b"\x01\x02\x03\x04", scramble=True)
f_task645 = build_south((0xE8, 0x05, 0x05, 0x01), (0x0105).to_bytes(2, "little") + bytes([len(inner645)]) + inner645, seq=177)
rows_task645 = P.parse_to_table(f_task645)
# 与 MainWindow 完全同一包装入口（借助绑定 current_protocol 的轻量对象）
_host = main_gui.MainWindow.__new__(main_gui.MainWindow)
_host.current_protocol = 0
desk_task = main_gui.MainWindow._get_summary_from_table_data(_host, rows_task645, 0, frame_bytes=f_task645)
web_task = web_utils.get_frame_summary(rows_task645, 0, frame_bytes=f_task645)
shared_task = batch_core.get_summary_from_table_data(rows_task645, 0)
check("上报任务数据摘要含任务ID + 内层长度 + SEQ + 内层 645 DI 与解析值",
      "上报任务数据" in desk_task and "任务ID:261" in desk_task
      and "DI:00010000" in desk_task and "当前正向有功总电能" in desk_task and "40302.01" in desk_task,
      desk_task)
check("上报任务数据摘要末尾为内层 DI 后缀且干净", desk_task.endswith(" | DI:00010000 当前正向有功总电能=40302.01 kWh"), desk_task)
check("桌面 / Web / batch_core 摘要口径统一（内层后缀一致）",
      desk_task == web_task and batch_core.south_summary(rows_task645) == shared_task,
      f"desk={desk_task}\nweb={web_task}\nshared={shared_task}")
check("内层 645 摘要后缀以末尾追加（既有 endsWith 契约）",
      desk_task == batch_core.south_summary(rows_task645) + nfd.summary_item_ids(rows_task645, 0, f_task645))

# 负荷曲线：业务码 02 + 功能码 02 + 表类型 00 + 5B 时间 + n=2 + 间隔15 + m=1 + DI(01 01 12 06) + 数据
# 时间字节序：content[3:8] = mm hh dd MM YY ⇒ 30 10 15 12 26 反序显示 26-12-15 10:30
curve_content = (
    b"\x02\x02\x00" + bytes.fromhex("3010151226") + bytes([2, 15, 1])
    + bytes.fromhex("01011206") + b"\x10\x00\x20\x00"
)
f_curve = build_south((0xE8, 0x05, 0x05, 0x01), (34).to_bytes(2, "little") + bytes([len(curve_content)]) + curve_content)
rows_curve = P.parse_to_table(f_curve)
s_curve = batch_core.south_summary(rows_curve)
check("负荷曲线类型列 = 负荷曲线", batch_core.south_type_name(rows_curve) == "负荷曲线", batch_core.south_type_name(rows_curve))
check("负荷曲线摘要含 起点/点数/间隔/曲线数据项名(A相电压)",
      "负荷曲线" in s_curve and "起点:" in s_curve and "2点" in s_curve and "间隔15分" in s_curve and "A相电压" in s_curve,
      s_curve)
check("曲线摘要不含控制域位噪声（D4~D3 / D5）",
      "D4~D3" not in s_curve and "协议版本(VER)" not in s_curve, s_curve)

# 真实其它 DI 应答（返回查询未完成任务列表 E8 04 02 04）
f_tasklist = build_south((0xE8, 0x04, 0x02, 0x04), (2).to_bytes(2, "little") + (0x1001).to_bytes(2, "little") + (0x1002).to_bytes(2, "little"), seq=9)
rows_tasklist = P.parse_to_table(f_tasklist)
s_tasklist = batch_core.south_summary(rows_tasklist)
check("参数/列表应答摘要显示 DI 名与数量字段（不是只写 AFN）",
      "返回查询未完成任务列表" in s_tasklist and "数量" in s_tasklist and "SEQ:9" in s_tasklist, s_tasklist)

# 合成参数表：高价值语义字段优先于长 HEX 与无关字段
synth_param = [
    ("数据标识 (DI)", "010103E8", "0xE8030101", "返回查询厂商代码和版本信息", 18, 21),
    ("    厂商代码", "4C48", "HL", "厂商", 22, 23),
    ("    软件版本号", "0102", "1.02", "版本", 24, 25),
    ("    最大支持的协议报文长度", "2000", "32", "字节", 26, 27),
    ("    原始块", "ABCD" * 30, "ABCD" * 30, "", 28, 80),
    ("  D7 传输方向(DIR)", "1", "1", "上行", 3, 3),
    ("帧序列号 (SEQ)", "0x21", "33", "", 17, 17),
]
s_synth = batch_core.south_summary(synth_param)
check("合成参数摘要挑出语义字段且跳过控制位/超长 hex",
      "D7" not in s_synth and "ABCDABCD" not in s_synth and len(s_synth) <= 220, s_synth)
for dirty in ([], None, [("数据标识 (DI)",)], [("报文内容", None, None, None, None, None)]):
    out = batch_core.south_summary(dirty)
    check("脏表输入不抛异常且不以竖线结尾", isinstance(out, str) and bool(out) and not out.endswith(" | "), repr(out))


# ══════════════════════════════════════════════════════════════════════════
section("[3] 真实 MainWindow 端到端：CSG Uart 日志批量 + 搜索 + 业务过滤")
# ══════════════════════════════════════════════════════════════════════════
app = QApplication.instance() or QApplication(sys.argv[:1])
win = main_gui.MainWindow()
win.protocol_combo.setCurrentIndex(0)
app.processEvents()

check("新业务过滤下拉默认不启用（currentData() is None）",
      hasattr(win, "batch_biz_filter") and win.batch_biz_filter.currentData() is None)

# 构造含协议0业务混合的日志（用户同款 CSG: Uart 前缀 + 纯文字日志行）
want_outage_frames = []
want_pwr_on_frames = []
want_curve_frames = []
want_task645_frames = []
log_lines = []
seq = 100
plan = (
    ["outage", "task645", "pwr_on", "curve", "ts_fail", "deny", "multi"] * 3
    + ["outage", "pwr_on", "curve", "task645"]
)
families = {
    "outage": f_outage,
    "task645": f_task645,
    "pwr_on": f_ev_pwr_on,
    "curve": f_curve,
    "ts_fail": f_ts_fail,
    "deny": f_deny,
    "multi": f_multi,
}
# 不同 SEQ 生成，避免全同帧但同类都测到
for i, kind in enumerate(plan):
    seq = 100 + i
    if kind == "outage":
        f = build_south((0xE8, 0x05, 0x05, 0x02), bytes.fromhex("088100050000002100"), seq=seq)
        want_outage_frames.append(f)
    elif kind == "pwr_on":
        f = build_south((0xE8, 0x05, 0x05, 0x02), bytes.fromhex("088200050000002100"), seq=seq)
        want_pwr_on_frames.append(f)
    elif kind == "curve":
        f = build_south((0xE8, 0x05, 0x05, 0x01), (34 + i).to_bytes(2, "little") + bytes([len(curve_content)]) + curve_content, seq=seq)
        want_curve_frames.append(f)
    elif kind == "task645":
        f = build_south((0xE8, 0x05, 0x05, 0x01), (261 + i).to_bytes(2, "little") + bytes([len(inner645)]) + inner645, seq=seq)
        want_task645_frames.append(f)
    elif kind == "ts_fail":
        f = build_south((0xE8, 0x05, 0x05, 0x05), (seq).to_bytes(2, "little") + bytes.fromhex("050000002100") + b"\x01", seq=seq)
    elif kind == "deny":
        f = build_south((0xE8, 0x01, 0x00, 0x02), b"\x07", add=0, seq=seq)
    else:
        f = build_south((0xE8, 0x05, 0x05, 0x02), bytes([len(ex_content)]) + ex_content, seq=seq)
    ts_ms = (i * 137) % 1000
    direction = "Recv" if (f[3] & 0x80) else "Send"
    log_lines.append(
        f"Line {9650 + i}: 261216-113929-{ts_ms:03d}: 1E2[3] CSG: Uart {direction}[{len(f)}]:{f.hex().upper()}"
    )
    if i % 5 == 0:
        log_lines.append(f"261216-113929-{ts_ms:03d}: CSG: 从节点应答信息查询")

MIXED_LOG = "\n".join(log_lines)
expected_total = len(plan)

win.batch_input.setPlainText(MIXED_LOG)
win.parse_batch()
check("混合日志后台批量在 30s 内完成", wait_batch(win, timeout=30.0))
check(f"批量结果正好 {expected_total} 帧（非帧文字行未混入）",
      len(win.batch_results) == expected_total, f"n={len(win.batch_results)} exp={expected_total}")
check("全部帧解析成功",
      all(r["_status"] == "成功" for r in win.batch_results), str(set(r["_status"] for r in win.batch_results)))
win._do_count_frames()  # 显式触发一次（输入框计数标签本身有防抖计时器）
check("帧数标签区分真实帧数与日志行数",
      f"共 {expected_total} 帧" in win.batch_frame_count_label.text() and "日志" in win.batch_frame_count_label.text(),
      win.batch_frame_count_label.text())

# 直接检查摘要表第 4 列（摘要）与第 3 列（类型）的文字
sum_items = [win.batch_summary_table.item(r, 4).text() for r in range(win.batch_summary_table.rowCount())]
type_items = [win.batch_summary_table.item(r, 3).text() for r in range(win.batch_summary_table.rowCount())]
check("摘要表含具体停电/上电/曲线/内层读数摘要（无需点开详情）",
      any("停电事件" in s for s in sum_items)
      and any("上电事件" in s and "3节点" in s for s in sum_items)
      and any("负荷曲线" in s and "A相电压" in s for s in sum_items)
      and any("当前正向有功总电能" in s and "40302.01" in s for s in sum_items),
      str(sum_items[:8]))
check("类型列直接显示细分业务类型（停电事件/上电事件/负荷曲线）",
      "停电事件" in type_items and "上电事件" in type_items and "负荷曲线" in type_items)


def visible_indices():
    t = win.batch_summary_table
    return [
        t.item(r, 0).data(Qt.UserRole) for r in range(t.rowCount()) if not t.isRowHidden(r)
    ]


def set_biz_filter(label_or_none):
    cb = win.batch_biz_filter
    if label_or_none is None:
        cb.setCurrentIndex(0)
        return
    pos = cb.findData(label_or_none)
    assert pos >= 0, f"业务过滤下拉缺少项 {label_or_none}（现有 {[cb.itemData(i) for i in range(cb.count())]}）"
    cb.setCurrentIndex(pos)


# 业务过滤下拉包含事件类型与曲线类型
biz_options = [win.batch_biz_filter.itemData(i) for i in range(win.batch_biz_filter.count())]
check("业务过滤下拉已填充细分业务项",
      "停电事件" in biz_options and "上电事件" in biz_options and "负荷曲线" in biz_options, str(biz_options))

# 1) 关键词「停电」
win.batch_search_edit.setText("停电")
win._on_batch_filter_changed()
vis = visible_indices()
vis_types = [win.batch_results[i]["_type_name"] for i in vis]
check("搜索「停电」命中全部且仅命中停电事件帧",
      len(vis) == len(want_outage_frames) and set(vis_types) == {"停电事件"},
      f"n={len(vis)} want={len(want_outage_frames)} types={set(vis_types)}")
check("有过滤条件时显示「显示 N / 总数」计数",
      win.batch_filter_count.text().startswith(f"显示 {len(want_outage_frames)} / {expected_total}"),
      win.batch_filter_count.text())

# 2) 多关键词 AND
win.batch_search_edit.setText("停电 电表")
win._on_batch_filter_changed()
vis2 = visible_indices()
check("多关键词「停电 电表」AND 匹配命中停电电表帧", len(vis2) == len(want_outage_frames), str(len(vis2)))
win.batch_search_edit.setText("停电 绝对不存在的关键字XYZ")
win._on_batch_filter_changed()
check("多关键词中一个不匹配即不显示", visible_indices() == [])

# 3) 关键词清空后业务过滤只显示停电事件
win.batch_search_edit.setText("")
win._on_batch_filter_changed()
set_biz_filter("停电事件")
win._on_batch_filter_changed()
vis3 = visible_indices()
check("业务过滤选「停电事件」只显示停电事件行",
      len(vis3) == len(want_outage_frames) and all(win.batch_results[i]["_type_name"] == "停电事件" for i in vis3))

# 4) 业务过滤 + 关键词 + 状态 三者叠加
win.batch_search_edit.setText(DST_HEX)
win._on_batch_filter_changed()
check("业务过滤与关键词叠加（地址命中停电帧）",
      len(visible_indices()) == len(want_outage_frames))
win.batch_search_edit.setText("绝不存在xyz")
win._on_batch_filter_changed()
check("叠加后关键词不匹配 → 0 行可见", visible_indices() == [])
win.batch_search_edit.setText("")
win._on_batch_filter_changed()

# 5) 业务过滤选曲线、内层 DI 关键词搜索
set_biz_filter("负荷曲线")
check("业务过滤选「负荷曲线」只显示曲线帧",
      len(visible_indices()) == len(want_curve_frames), str(len(visible_indices())))
set_biz_filter(None)
win.batch_search_edit.setText("当前正向有功总电能")
win._on_batch_filter_changed()
check("按内层抄读数据项名称搜索能定位上报任务数据帧",
      len(visible_indices()) == len(want_task645_frames), f"{len(visible_indices())} vs {len(want_task645_frames)}")

# 6) 按类型全选配合业务类型列
win.batch_search_edit.setText("")
win._on_batch_filter_changed()
pos_t = win.batch_type_combo.findData("停电事件")
check("「按类型全选」下拉含「停电事件」类型", pos_t >= 0)
if pos_t >= 0:
    win.batch_type_combo.setCurrentIndex(pos_t)
    win._on_batch_select_by_type()
    selected = win._get_selected_batch_indices()
    check("按类型全选一键选中全部停电事件帧",
          len(selected) == len(want_outage_frames)
          and all(win.batch_results[i]["_type_name"] == "停电事件" for i in selected),
          f"selected={len(selected)}")
    check("选中计数标签显示对应帧数",
          win.batch_selected_count.text() == f"已选 {len(want_outage_frames)} 帧",
          win.batch_selected_count.text())

# 7) clear_batch 重置业务过滤下拉与搜索
win.clear_batch()
check("清空后业务过滤下拉复位为全部业务",
      win.batch_biz_filter.count() == 1 and win.batch_biz_filter.currentData() is None)
check("清空后搜索框为空", win.batch_search_edit.text() == "")

# 8) 大表过滤性能冒烟（复用同一窗口避免全局热键冲突；2600 行单次 < 200ms）
win.clear_batch()
perf_rows = [f_outage if i % 10 == 0 else f_task645 for i in range(2600)]
win.batch_input.setPlainText("\n".join(f.hex().upper() for f in perf_rows))
win.parse_batch()
check("性能用批量收尾", wait_batch(win, timeout=60.0))
win.batch_search_edit.setText("停电 电表")
t0 = time.monotonic()
win._on_batch_filter_changed()
elapsed_ms = (time.monotonic() - t0) * 1000
check(f"开启多关键词时 2600 行单次过滤 < 200 ms（实测 {elapsed_ms:.1f} ms）", elapsed_ms < 200, f"{elapsed_ms:.1f} ms")

# 9) 两行过滤栏在窄屏（1366 / 1280）且带过滤计数文字时：两行各自无重叠、搜索框保持宽可用
win.batch_input.setPlainText("\n".join(f.hex().upper() for f in [f_outage, f_task645, f_ev_pwr_on]))
win.parse_batch()
wait_batch(win, timeout=30.0)
win.batch_search_edit.setText("停电 电表")
win._on_batch_filter_changed()  # 让「显示 N / M」计数文字真正出现（最挤搜索框的状态）
for _ti in range(win.tab_widget.count()):
    if "批量" in win.tab_widget.tabText(_ti):
        win.tab_widget.setCurrentIndex(_ti)
        break
for w, h in [(1366, 768), (1280, 800)]:
    win.resize(w, h)
    win.show()
    app.processEvents()
    if win.tab_widget.currentWidget() is not None:
        win.tab_widget.currentWidget().layout().activate()
    app.processEvents()
    rows_groups = [
        [win.batch_search_edit, win.batch_status_filter, win.batch_filter_count],
        [win.batch_biz_filter, win.batch_type_combo, win.batch_select_type_btn, win.batch_selected_count],
    ]
    ok_layout = True
    for grp in rows_groups:
        prev_right = None
        for wd in grp:
            g = wd.geometry()
            if wd.width() <= 0:
                ok_layout = False
                continue
            if prev_right is not None and g.x() < prev_right - 1:
                ok_layout = False
            prev_right = g.x() + wd.width()
    check(f"{w}×{h} 两行过滤栏无重叠且搜索框宽度 ≥200px（实测 {win.batch_search_edit.width()}px）",
          ok_layout and win.batch_search_edit.width() >= 200,
          f"search_w={win.batch_search_edit.width()}")

print(f"\n结果: PASS={PASS} FAIL={FAIL}")
sys.stdout.flush()
os._exit(1 if FAIL else 0)
