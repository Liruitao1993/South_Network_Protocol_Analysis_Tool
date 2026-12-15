# -*- coding: utf-8 -*-
"""「测试方案」页两项新能力回归（2026-12-14 用户口径）。

1. **包含匹配**：匹配模式新增「HEX包含」——只要响应报文**包含**规则子串即通过
   （XX 仍可作通配，支持滑动窗口）；``HEX`` / ``ASCII`` 的**整帧等长**语义不变。
2. **日志报文解析**：按当前选中协议把日志/响应报文解析成**纯文字**
   （`testplan_parse.render_log_parse` + 主窗口 `_test_plan_parse_text`），
   带时间戳/前缀的日志行先剥离前缀再提取帧；页面按钮与「接收时解析」接线。

运行: python test/test_test_plan_parse_and_contains.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

import _config_sandbox  # noqa: E402

SANDBOX = Path(_config_sandbox.install())

import parser_registry as _reg  # noqa: E402
import test_plan_widget as tp  # noqa: E402
from testplan_parse import RAW_KEEP, render_log_parse  # noqa: E402

PASS = 0
FAIL = 0

#: 现场截图里的真实南网帧（设置主节点频段，13 字节）
SOUTH_FRAME = "680D0040F00101F004E8021016"
#: 带时间戳/前缀的日志行（用户现场日志形态）
LOG_LINE = (
    "2026-04-30 03:11:06 978: --RX(3)@MSDESKTOP-0QQGTJ7: \"-- Rx_Send -rx send "
    "packet data: { client_id := omit, data := '" + SOUTH_FRAME + "' }}\""
)


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  OK  {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}  {detail}")


MATCH = tp.TestPlanWidget._match_frame


# ----------------------------------------------------------------------
# 1. 包含匹配
# ----------------------------------------------------------------------
def test_contains_mode():
    check("HEX包含：子串命中", MATCH("0101F0", SOUTH_FRAME, "HEX包含") is True)
    check("HEX包含：不命中", MATCH("0202F0", SOUTH_FRAME, "HEX包含") is False)
    check("HEX包含：规则比响应长 → 不命中",
          MATCH("00" + SOUTH_FRAME, SOUTH_FRAME, "HEX包含") is False)
    check("HEX包含：规则与响应等长且相同 → 命中",
          MATCH(SOUTH_FRAME, SOUTH_FRAME, "HEX包含") is True)
    check("HEX包含：带空格规则（按字节忽略空格）",
          MATCH("01 01 F0", SOUTH_FRAME, "HEX包含") is True)
    check("HEX包含：小写规则也能命中",
          MATCH("e802 10", SOUTH_FRAME.lower(), "HEX包含") is True)
    check("HEX包含：空规则不通过（不能「什么都匹配」）",
          MATCH("", SOUTH_FRAME, "HEX包含") is False)


def test_contains_with_wildcard():
    check("HEX包含 + XX 通配命中",
          MATCH("01XXF0", SOUTH_FRAME, "HEX包含") is True)
    check("HEX包含 + XX 通配（跨位置）",
          MATCH("XXE80210", SOUTH_FRAME, "HEX包含") is True)
    check("HEX包含 + XX 通配不命中",
          MATCH("01XX99", SOUTH_FRAME, "HEX包含") is False)
    check("HEX包含 + 首字节 XX 命中",
          MATCH("XX0D0040", SOUTH_FRAME, "HEX包含") is True)


def test_exact_modes_unchanged():
    """旧语义必须逐字不变：整帧等长 + XX 通配。"""
    check("HEX 等长相同 → 通过", MATCH(SOUTH_FRAME, SOUTH_FRAME, "HEX") is True)
    check("HEX 长度不同 → 不通过",
          MATCH("0101F0", SOUTH_FRAME, "HEX") is False)
    check("HEX 差一字节 → 不通过",
          MATCH(SOUTH_FRAME, SOUTH_FRAME[:-2] + "17", "HEX") is False)
    check("HEX 等长 + XX 通配 → 通过",
          MATCH("680D0040F00101F0XXE8021016", SOUTH_FRAME, "HEX") is True)
    check("HEX 空格容错", MATCH("68 0D 00 40 F0 01 01 F0 04 E8 02 10 16",
                                SOUTH_FRAME, "HEX") is True)
    check("ASCII 等长相同 → 通过", MATCH("ABCD", "ABCD", "ASCII") is True)
    check("ASCII 长度不同 → 不通过", MATCH("ABC", "ABCD", "ASCII") is False)
    # 未知/空模式按 HEX 处理（旧数据里只有 HEX/ASCII，行为不变）
    check("空模式按 HEX", MATCH(SOUTH_FRAME, SOUTH_FRAME, "") is True)


def test_mode_list_and_wiring_static():
    check("下拉模式含 HEX包含", "HEX包含" in tp.MATCH_MODES, tp.MATCH_MODES)
    check("HEX/ASCII 仍在列表", "HEX" in tp.MATCH_MODES and "ASCII" in tp.MATCH_MODES)
    src = Path(tp.__file__).read_text(encoding="utf-8")
    check("表格模式下拉用 MATCH_MODES", "mode_combo.addItems(MATCH_MODES)" in src)
    check("新增项目对话框也用 MATCH_MODES",
          src.count("addItems(MATCH_MODES)") >= 2, src.count("addItems(MATCH_MODES)"))


# ----------------------------------------------------------------------
# 2. 纯文字解析渲染
# ----------------------------------------------------------------------
def test_render_single_frame():
    parser = _reg.get_parser("south")
    out = render_log_parse(LOG_LINE, "[0] 南网协议", [SOUTH_FRAME], parser.parse_to_table)
    check("有协议标题", "协议：[0] 南网协议" in out, out[:80])
    check("有帧头摘要", "===== 帧 1（13 字节）=====" in out, out[:200])
    check("有原始报文行", "原始：68 0D 00 40 F0 01 01 F0 04 E8 02 10 16" in out)
    for field in ("起始字符", "长度域", "控制域", "应用功能码", "校验和", "结束符"):
        check(f"展开字段 {field}", field in out)
    check("含业务解码（设置主节点频段）", "设置主节点频段" in out, out)
    check("四列对齐：字段列后有连续空格", "  起始字符               0x68" in out, out[:400])


def test_render_multiple_frames_and_cap():
    parser = _reg.get_parser("south")
    frames = [SOUTH_FRAME] * 3
    out = render_log_parse("x" * 10, "p", frames, parser.parse_to_table)
    check("多帧都展开", "帧 1（" in out and "帧 2（" in out and "帧 3（" in out)

    from testplan_parse import MAX_FRAMES

    many = [SOUTH_FRAME] * (MAX_FRAMES + 3)
    out2 = render_log_parse("x", "p", many, parser.parse_to_table)
    check("超出上限只展开 MAX_FRAMES", out2.count("原始：") == MAX_FRAMES,
          out2.count("原始："))
    check("超限有省略提示", "此处只展开前" in out2, out2[-80:])


def test_render_no_frames_and_errors():
    parser = _reg.get_parser("south")
    out = render_log_parse("这不是报文", "p", [], parser.parse_to_table)
    check("无帧给原因", "未识别到报文帧" in out and "可能原因" in out)
    out2 = render_log_parse("zz", "p", ["ZZZZ"], parser.parse_to_table)
    check("非法 hex 单帧给提示", "不是有效十六进制" in out2, out2)

    def _boom(_data):
        raise RuntimeError("boom")

    out3 = render_log_parse("x", "p", [SOUTH_FRAME], _boom)
    check("解析异常被兜住并显示原因", "解析异常：boom" in out3, out3)


def test_render_truncates_long_raw():
    parser = _reg.get_parser("south")
    long_hex = "68" + "00" * 200 + "16"
    out = render_log_parse("x", "p", [long_hex], parser.parse_to_table)
    raw_line = next(l for l in out.splitlines() if l.startswith("原始："))
    check("超长原始报文被截断并标长度", "…（共" in raw_line and len(raw_line) < RAW_KEEP + 40,
          raw_line[:120])


# ----------------------------------------------------------------------
# 3. 页面/主窗口接线
# ----------------------------------------------------------------------
def test_render_accepts_extractor_tuples():
    """协议9/10 的提取器输出是 ``(hex, ed_type, line_no)`` 元组，渲染要能吃。"""
    parser = _reg.get_parser("south")
    out = render_log_parse("x", "p", [(SOUTH_FRAME, "FC数据", 7)], parser.parse_to_table)
    check("元组帧取 hex（不看行号/ED 类型）",
          "===== 帧 1（13 字节）=====" in out and "起始字符" in out, out[:200])


def test_widget_and_window_wiring():
    import main_gui

    app = QApplication.instance() or QApplication([])
    win = main_gui.MainWindow()
    for _ in range(2):
        app.processEvents()

    tab = win.test_plan_tab
    check("页面已注入解析回调", getattr(tab, "_parse_provider", None) is not None)
    check("页面有「解析日志」按钮", hasattr(tab, "btn_parse_log"))
    check("页面有「收发时解析」勾选框", hasattr(tab, "chk_parse_traffic"))
    check("工具按钮已入工具栏（父对象为页面）",
          tab.btn_parse_log.parent() is not None)

    win.current_protocol = 0
    win.protocol_combo.setCurrentIndex(0)
    out = win._test_plan_parse_text(LOG_LINE)
    check("主窗口按协议0 解析日志行 → 纯文字",
          "协议：[0]" in out and "起始字符" in out and "===== 帧 1（13 字节）" in out,
          out[:200])
    check("日志行前缀被剥离后只识别 1 帧", "识别 1 帧" in out, out[:120])

    # 纯 hex（响应帧原文）也能解析
    out2 = win._test_plan_parse_text(SOUTH_FRAME)
    check("纯 hex 也能解析", "===== 帧 1（13 字节）" in out2, out2[:160])

    # 接收帧：记录最近报文 + 勾选「收发时解析」后写日志
    tab._on_frame_received(bytes.fromhex(SOUTH_FRAME))
    check("记录最近一次收到的报文",
          tab._last_received_hex == SOUTH_FRAME, tab._last_received_hex)
    tab.log_edit.clear()
    tab.chk_parse_traffic.setChecked(True)
    tab._on_frame_received(bytes.fromhex(SOUTH_FRAME))
    log_text = tab.log_edit.toPlainText()
    check("收发时解析写入测试日志（接收方向）", "解析 <-" in log_text, log_text[:200])
    check("日志里是纯文字解析（含字段名）", "起始字符" in log_text)

    # 关闭开关后不再追加
    tab.chk_parse_traffic.setChecked(False)
    tab.log_edit.clear()
    tab._on_frame_received(bytes.fromhex(SOUTH_FRAME))
    check("关闭开关后不追加解析", "解析 <-" not in tab.log_edit.toPlainText())

    # 对话框：输入框预填 + 自动解析 + 复制按钮存在
    dlg = tp.LogParseDialog(SOUTH_FRAME, tab._parse_text, tab)
    check("对话框自动解析出文本", "起始字符" in dlg.result_edit.toPlainText(),
          dlg.result_edit.toPlainText()[:120])
    check("对话框有复制结果按钮", hasattr(dlg, "btn_copy"))
    dlg.close()

    # 收尾：主窗口带全局热键线程，不 close 会在解释器退出时报
    # "QThread: Destroyed while thread is still running"（进程非零退出）
    win.close()
    for _ in range(3):
        app.processEvents()


# ----------------------------------------------------------------------
# 4. 内嵌 645 / 698 报文继续解析
# ----------------------------------------------------------------------
def _inner_645() -> bytes:
    """内层 645 读数据帧（正向有功总电能 DI=00010000，表地址 738006031900）。"""
    from dlt645_frame_gen import DLT645FrameGenerator

    return DLT645FrameGenerator().generate_frame(
        ("req", 0x11), {"数据标识 DI": "00010000"}, addr="738006031900"
    )


def _inner_698() -> bytes:
    """内层 698.45 GET-Request（读 OAD 43000300 版本信息，SA=通配）。"""
    from dl_t698_45_frame_gen import DLT69845FrameGenerator

    return DLT69845FrameGenerator().generate_get_request_normal(
        b"\x05" + b"\xaa" * 6, 0, 1, b"\x43\x00\x03\x00", time_tag_none=True
    )


def _outer_52f1(inner: bytes) -> bytes:
    """外层国网福建增补 52H F1 透明转发帧，``报文内容`` = 内层报文。"""
    import gdw_send_frame_lib as gdw_gen

    return gdw_gen.GDWFrameGenerator().generate_frame(
        0x52,
        1,
        {
            "通信对象类型": 1,
            "通信对象地址": "738006031900",
            "透明转发通信控制字": 0,
            "接收等待报文超时时间": 1,
            "接收等待字节超时时间": 10,
            "报文内容": inner.hex().upper(),
        },
        {"通信模块标识": 1, "中继级别": 0, "报文序列号": 1},
        src_addr="001122334455",
        dst_addr="738006031900",
    )


def test_embedded_frames_dedup():
    import nested_frame_detect as nfd
    from gdw10376_parser import GDW10376Parser

    inner = _inner_645()
    check("内层 645 golden 帧逐字节一致",
          inner == bytes.fromhex("6800190306807368110433333433C716"),
          inner.hex(" ").upper())
    outer = _outer_52f1(inner)
    rows = GDW10376Parser().parse_to_table(outer)
    found = nfd.embedded_frames(rows, frame_bytes=outer, default_index=7)
    check("内嵌候选只 1 条（报文长度/通信对象地址不重复命中）",
          len(found) == 1, [(f[0], f[1].hex()) for f in found])
    check("内嵌候选是那条 645 帧",
          bool(found) and found[0][0] == 6 and found[0][1] == inner,
          found[:1])
    check("内嵌依据写明 645 自证",
          bool(found) and "645" in found[0][2], found[:1])
    # 与外层报文自身完全相同的字节不算内嵌
    same = nfd.embedded_frames(
        [("报文内容", outer.hex().upper(), "55字节", "", 0, len(outer) - 1)],
        frame_bytes=outer,
        default_index=7,
    )
    check("与外层帧相同的字节不算内嵌", same == [], same)
    # 已展开的内嵌明细行（字段名含 [内嵌）不得再被当候选
    marked = nfd.embedded_frames(
        [("  [内嵌645]报文内容", inner.hex().upper(), "16字节", "", 40, 55)],
        frame_bytes=outer,
        default_index=7,
    )
    check("已展开的内嵌明细行不再当候选", marked == [], marked)


def test_render_embedded_645():
    from gdw10376_parser import GDW10376Parser

    inner = _inner_645()
    outer = _outer_52f1(inner)
    gdw_parser = GDW10376Parser()

    import protocol_registry as _preg

    p645 = _preg.build_gui_parser(6, _reg.get_parser("dlt645"))

    def nested(data, idx):
        if idx != 6:
            raise AssertionError(f"意外协议索引 {idx}")
        return "DLT645-2007", p645.parse_to_table(data)

    out = render_log_parse(
        "x", "[7] 国网", [outer.hex().upper()], gdw_parser.parse_to_table,
        nested_parse=nested, default_index=7,
    )
    check("内嵌段标题含协议名与字节数",
          "===== 内嵌报文 1：DLT645-2007（16 字节）=====" in out, out[-500:])
    check("内嵌段给出识别依据", "内嵌依据：" in out, out[-500:])
    check("内嵌段有自己的原始报文行",
          f"原始：{inner.hex(' ').upper()}" in out, out[-500:])
    check("内嵌 645 字段继续展开（数据标识）", "数据标识" in out, out[-800:])

    before = render_log_parse(
        "x", "[7] 国网", [outer.hex().upper()], gdw_parser.parse_to_table
    )
    check("未注入 nested_parse 时没有内嵌段", "内嵌报文" not in before, before[-300:])
    check("未注入时外层行数更少（内嵌段确实是新增内容）",
          len(before.splitlines()) < len(out.splitlines()),
          (len(before.splitlines()), len(out.splitlines())))


def test_render_embedded_698():
    from gdw10376_parser import GDW10376Parser

    inner = _inner_698()
    check("内层 698 golden 帧逐字节一致",
          inner == bytes.fromhex("6817004305AAAAAAAAAAAA00AA2A05010143000300006D5C16"),
          inner.hex(" ").upper())
    outer = _outer_52f1(inner)
    p698 = _reg.get_parser("dl_t698_45")

    def nested(data, idx):
        if idx != 8:
            raise AssertionError(f"意外协议索引 {idx}")
        return "698.45协议", p698.parse_to_table(data, parse_level="frame")

    out = render_log_parse(
        "x", "[7] 国网", [outer.hex().upper()], GDW10376Parser().parse_to_table,
        nested_parse=nested, default_index=7,
    )
    check("698 内嵌段标题", "内嵌报文 1：698.45协议（25 字节）" in out, out[-500:])
    check("698 内嵌展开出 APDU 类型", "APDU类型" in out, out[-900:])
    check("698 内嵌展开出 OAD 行", "OAD" in out and "43000300" in out, out[-900:])

    # 内层解析抛异常时只标注该候选，不影响外层与外层输出
    def broken(_data, _idx):
        raise RuntimeError("boom")

    out2 = render_log_parse(
        "x", "[7] 国网", [outer.hex().upper()], GDW10376Parser().parse_to_table,
        nested_parse=broken, default_index=7,
    )
    check("内嵌解析异常被兜住并给原因",
          "内嵌报文 1 解析异常：boom" in out2, out2[-400:])
    check("内嵌异常不影响外层字段", "AFN" in out2, out2[:500])


class _FakeSerial:
    """假串口：只记录下发的帧（够测「发送是否真的发生 + 是否写解析」）。"""

    def __init__(self):
        self.sent = []

    def is_open(self):
        return True

    def send_hex_string(self, hex_str):
        self.sent.append(str(hex_str))
        return True


def test_widget_tx_rx_parse():
    app = QApplication.instance() or QApplication([])
    tab = tp.TestPlanWidget()
    tab.set_parse_provider(lambda text: f"PARSE:{str(text)[:16]}")
    fake = _FakeSerial()
    tab._serial_worker = fake
    tab.add_item("回归项", SOUTH_FRAME)
    row = len(tab._items) - 1
    check("测试项已加入", row >= 0, row)

    # 勾选「收发时解析」：发送 -> 真下发 + 写「解析 ->」
    tab.chk_parse_traffic.setChecked(True)
    tab.log_edit.clear()
    tab._run_single_test(row, tab._items[row])
    tab._wait_timer.stop()
    tab._waiting_for_response = False
    check("发送报文真的下发", fake.sent == [SOUTH_FRAME], fake.sent)
    check("记住最近一次发送帧", tab._last_sent_hex == SOUTH_FRAME,
          tab._last_sent_hex)
    tx_log = tab.log_edit.toPlainText()
    check("勾选后发送写「解析 ->」", "解析 ->" in tx_log, tx_log[:300])
    check("发送解析内容是纯文字解析", "PARSE:" in tx_log, tx_log[:300])

    # 接收方向
    tab.log_edit.clear()
    tab._on_frame_received(bytes.fromhex(SOUTH_FRAME))
    check("勾选后接收写「解析 <-」",
          "解析 <-" in tab.log_edit.toPlainText(),
          tab.log_edit.toPlainText()[:300])

    # 关闭开关：两个方向都不再追加解析，但发送仍真实下发
    tab.chk_parse_traffic.setChecked(False)
    tab.log_edit.clear()
    tab._on_frame_received(bytes.fromhex(SOUTH_FRAME))
    check("关闭开关后接收不写解析",
          "解析 <-" not in tab.log_edit.toPlainText())
    fake.sent.clear()
    tab._run_single_test(row, tab._items[row])
    tab._wait_timer.stop()
    tab._waiting_for_response = False
    off_log = tab.log_edit.toPlainText()
    check("关闭开关后发送仍下发", fake.sent == [SOUTH_FRAME], fake.sent)
    check("关闭开关后发送不写解析", "解析 ->" not in off_log, off_log[:300])

    tab.close()
    tab.deleteLater()
    for _ in range(2):
        app.processEvents()


def test_window_embedded_end_to_end():
    import main_gui

    app = QApplication.instance() or QApplication([])
    win = main_gui.MainWindow()
    for _ in range(2):
        app.processEvents()

    win.protocol_combo.setCurrentIndex(7)
    win.current_protocol = 7
    outer = _outer_52f1(_inner_645())
    out = win._test_plan_parse_text(outer.hex().upper())
    check("外层国网帧按协议7 展开", "AFN=52H" in out, out[:600])
    check("主窗口注入的内嵌回调真的生效",
          "内嵌报文 1：DLT645-2007" in out, out[-700:])
    check("内嵌 645 字段出现在输出里", "数据标识" in out, out[-700:])

    # 内嵌 698 固定按完整链路帧解析：主界面选「仅APDU」也不影响
    win._dl698_parse_level = "apdu"
    name, rows = win._test_plan_nested_parse(_inner_698(), 8)
    check("内嵌 698 用固定 frame 级别（名字为协议短名）", name == "698.45协议", name)
    check("内嵌 698 解析出 APDU 类型行",
          any("APDU类型" in str(r[0]) for r in rows), rows[:3])
    win._dl698_parse_level = "frame"

    win.close()
    for _ in range(3):
        app.processEvents()


def _capture_parse_seed(tab):
    """替换 LogParseDialog，只捕获「解析日志」的种子（不弹模态框）。"""
    captured = {}

    class _Recorder:
        def __init__(self, seed, render_fn, parent=None):
            captured["seed"] = seed

        def exec(self):
            return 0

    original = tp.LogParseDialog
    tp.LogParseDialog = _Recorder
    try:
        tab._on_parse_log()
    finally:
        tp.LogParseDialog = original
    return str(captured.get("seed") or "")


def _norm(hex_text: str) -> str:
    return "".join(ch for ch in str(hex_text or "") if ch not in " ").upper()


def test_parse_log_seed_prefers_sent_frame():
    app = QApplication.instance() or QApplication([])
    tab = tp.TestPlanWidget()
    tab.set_parse_provider(lambda text: f"PARSE:{str(text)[:16]}")
    tab.add_item("只有发送帧", SOUTH_FRAME)
    row = len(tab._items) - 1
    tab._items[row]["response_frame"] = ""
    tab.table.selectRow(row)
    check("种子取选中行的发送帧（无响应帧时）",
          _norm(_capture_parse_seed(tab)) == SOUTH_FRAME, row)

    # 选中行有响应帧时仍优先响应帧
    tab._items[row]["response_frame"] = "68 11 04 33 33 34 33"
    seed_resp = _norm(_capture_parse_seed(tab))
    check("有响应帧时优先响应帧", seed_resp == "68110433333433", seed_resp)

    # 没有选中行/选中行无帧 → 最近一次收到的帧
    tab.table.setCurrentCell(-1, -1)
    tab.table.clearSelection()
    tab._items.clear()
    tab._last_received_hex = SOUTH_FRAME
    tab._last_sent_hex = "68 11 04"
    check("无选中行时回落到最近接收帧",
          _norm(_capture_parse_seed(tab)) == SOUTH_FRAME, _norm(_capture_parse_seed(tab)))

    tab._last_received_hex = ""
    seed_sent = _norm(_capture_parse_seed(tab))
    check("最后回落到最近发送帧", seed_sent == "681104", seed_sent)

    tab.close()
    tab.deleteLater()
    for _ in range(2):
        app.processEvents()


def main():
    for fn in (
        test_contains_mode,
        test_contains_with_wildcard,
        test_exact_modes_unchanged,
        test_mode_list_and_wiring_static,
        test_render_single_frame,
        test_render_multiple_frames_and_cap,
        test_render_no_frames_and_errors,
        test_render_truncates_long_raw,
        test_render_accepts_extractor_tuples,
        test_widget_and_window_wiring,
        test_embedded_frames_dedup,
        test_render_embedded_645,
        test_render_embedded_698,
        test_widget_tx_rx_parse,
        test_window_embedded_end_to_end,
        test_parse_log_seed_prefers_sent_frame,
    ):
        print(f"\n[{fn.__name__}]")
        fn()
    print(f"\n{'=' * 50}\n{PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
