"""批量详情「嵌套报文」协议自动识别 — 回归测试（`nested_frame_detect` + main_gui 接线）。

覆盖三组：
  A 单元格 HEX 解析（含与 `message_tool_widget.hex_text_to_bytes` 的 parity，防口径漂移）
  B 识别矩阵（真帧：645 / 依瓦 / 698.45 / 南网上行 / HDLC / Wrapper / 南网·国网同形）
  C GUI 接线（真实 MainWindow offscreen：详情表双击 → 自动识别 → 弹该协议详细解析）

运行：python test/test_nested_frame_detect.py      （返回码 0 = 全过）
"""

import os
import sys
import tempfile

import _path_setup  # noqa: E402,F401

# 先切 offscreen：本文件 C 组要构造真实 MainWindow（不应弹真窗口）
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QDialog,
    QLabel,
    QTableWidgetItem,
)

import nested_frame_detect as nfd  # noqa: E402
import yw645_frame_gen as yw_frame_gen  # noqa: E402
from csg_uplink_wire import encode_addr, encode_frame  # noqa: E402
from dl_t698_45_frame_gen import DLT69845FrameGenerator  # noqa: E402
from dlt645_frame_gen import DLT645FrameGenerator  # noqa: E402
from frame_deframe import frame_length_for  # noqa: E402

_PASS = 0
_FAIL = 0
_FAILED = []


def check(name, cond, detail=""):
    global _PASS, _FAIL
    if cond:
        _PASS += 1
        print("  ✓ " + name)
    else:
        _FAIL += 1
        _FAILED.append(name)
        print("  ✗ " + name + (("  [" + str(detail) + "]") if detail else ""))


def eq(name, got, want):
    check(name, got == want, "got=%r want=%r" % (got, want))


def section(title):
    print("\n=== " + title + " ===")


def spaced(frame, prefix=""):
    """字节 → 单元格常见的「空格分隔 HEX」文本（prefix 可给 0x）。"""
    hexs = frame.hex()
    return " ".join(
        prefix + hexs[i : i + 2] for i in range(0, len(hexs), 2)
    )


GEN645 = DLT645FrameGenerator()
GEN698 = DLT69845FrameGenerator()

# ── 真帧素材（全部由既有组帧器/语料生成，不手拼）─────────────────────────
F645_REQ = GEN645.generate_frame(
    ("req", 0x11), {"数据标识 DI": "00010000"}, addr="738006031900"
)
F645_RSP = GEN645.generate_frame(
    ("rsp", 0x11), {"数据标识 DI": "00010000", "数据内容": "00"}, addr="738006031900"
)
F645_FE = b"\xfe" * 4 + F645_REQ
F698 = GEN698.generate_get_request_normal(
    b"\x05" + b"\xaa" * 6, 0, 1, b"\x43\x00\x03\x00", time_tag_none=True
)
FYW = yw_frame_gen.build_frame(addr="1234567890123", mode="read_req", items=[{"id": "0010"}])
FUPLINK = encode_frame(0x40, encode_addr("440306", 1, 0), bytes(6))
FHDLC = b"\x7e" + b"\x00" * 10 + b"\x7e"
FWRAP = b"\x00\x01\x00\x00\x00\x00\x00\x05" + b"\x00" * 5
# 南网 D5=1（地址域 12B，AFN 在 16）：AFN=0x02 命中 AFN_MAP ⇒ 位置自证
FSOUTH_ADDR = bytes(range(1, 13))
FSOUTH_D5 = (
    bytes([0x68, 0x18, 0x00, 0x60])
    + FSOUTH_ADDR
    + bytes([0x02, 0x81, 0xE8, 0x02, 0x02, 0x01, 0x00, 0x16])
)
BROKEN = bytes([0x68, 0x05, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00])


def corpus(name):
    """读 test/frames/<name>/*.hex（跳过 # 注释行），返回首个帧的字节。"""
    d = os.path.join("test", "frames", name)
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".hex"):
            continue
        path = os.path.join(d, fn)
        with open(path, encoding="utf-8") as fh:
            lines = [ln.strip() for ln in fh.read().splitlines()]
        hexstr = "".join(
            ln
            for ln in lines
            if ln and not ln.startswith("#") and not ln.startswith("//")
        )
        return bytes.fromhex(hexstr.replace(" ", ""))
    raise AssertionError("语料库为空: " + d)


SOUTH = corpus("south")
D645 = corpus("dlt645")
D698 = corpus("dl_t698_45")

# ── A. 单元格 HEX 解析 ────────────────────────────────────────────────────
section("A 单元格 HEX 解析")

eq("空格分隔", nfd.hex_cell_to_bytes(spaced(F645_REQ)), F645_REQ)
eq("连续无分隔", nfd.hex_cell_to_bytes(F645_REQ.hex()), F645_REQ)
eq(
    "大写+0x 前缀",
    nfd.hex_cell_to_bytes(spaced(F645_REQ, "0x").upper().replace("0X", "0x")),
    F645_REQ,
)
eq(
    "全角逗号分隔",
    nfd.hex_cell_to_bytes(
        "，".join(F645_REQ.hex()[i : i + 2] for i in range(0, len(F645_REQ.hex()), 2))
    ),
    F645_REQ,
)
check("截断判据：半角三点", nfd.is_truncated_hex_text("68 0E 00 ... 16"))
check("截断判据：全角省略号", nfd.is_truncated_hex_text("68 0E 00…16"))
eq("截断判据：完整文本", nfd.is_truncated_hex_text("68 0E 00 16"), False)
eq("截断判据：None", nfd.is_truncated_hex_text(None), False)
eq("frame_at：帧起点切出整帧", nfd.frame_at(F645_REQ + b"\xff\xff", 0), F645_REQ)
eq("frame_at：非帧起点返回 None", nfd.frame_at(b"\x00\x01" + F645_REQ, 0), None)
eq("frame_at：偏移落在内层帧起点",
   nfd.frame_at(b"\xaa\xbb\xcc" + F645_REQ + b"\x11", 3), F645_REQ)
eq("空串", nfd.hex_cell_to_bytes(""), None)
eq("None", nfd.hex_cell_to_bytes(None), None)
eq("中文「22字节」", nfd.hex_cell_to_bytes("22字节"), None)
eq("中文「添加任务」", nfd.hex_cell_to_bytes("添加任务"), None)
eq("短帧 68 12", nfd.hex_cell_to_bytes("68 12"), None)
eq("奇数位", nfd.hex_cell_to_bytes("68 00 19 03 06 80 73"), None)
eq("含非 HEX 字符", nfd.hex_cell_to_bytes("68 00 19 03 06 80 73 G6 16"), None)

# parity：与报文工具同一语义（本模块无 Qt 依赖，不能直接 import 复用 ⇒ 对拍守卫）
from message_tool_widget import hex_text_to_bytes  # noqa: E402

for label, text in [
    ("紧凑", F645_REQ.hex()),
    ("空格", spaced(F645_REQ)),
    ("0x", spaced(F645_REQ, "0x")),
]:
    eq("parity·" + label, nfd.hex_cell_to_bytes(text), hex_text_to_bytes(text))

# ── B. 识别矩阵 ──────────────────────────────────────────────────────────
section("B 识别矩阵")

eq("645 读请求", nfd.detect_frame_protocol(F645_REQ, 0)[0], 6)
eq("645 读应答", nfd.detect_frame_protocol(F645_RSP, 0)[0], 6)
eq("645 带 FEH 前导", nfd.detect_frame_protocol(F645_FE, 0)[0], 6)
_645note = nfd.detect_frame_protocol(F645_FE, 0)[1]
check("645 依据写明前导与校验和", "FEH" in _645note and "校验和通过" in _645note, _645note)
eq("依瓦定制645", nfd.detect_frame_protocol(FYW, 0)[0], 13)
eq("698.45", nfd.detect_frame_protocol(F698, 0)[0], 8)
eq("南网上行通信规约", nfd.detect_frame_protocol(FUPLINK, 0)[0], 14)
eq("HDLC 7E 定界", nfd.detect_frame_protocol(FHDLC, 0)[0], 2)
eq("DLMS Wrapper", nfd.detect_frame_protocol(FWRAP, 0)[0], 4)

eq("语料·南网（默认 0）", nfd.detect_frame_protocol(SOUTH, 0)[0], 0)
eq("语料·南网（默认 7 → 随默认）", nfd.detect_frame_protocol(SOUTH, 7)[0], 7)
_snote = nfd.detect_frame_protocol(SOUTH, 0)[1]
check("南网·国网同形必须给出「不确定」说明", "无法区分" in _snote, _snote)
eq("语料·645", nfd.detect_frame_protocol(D645, 0)[0], 6)
eq("语料·698.45", nfd.detect_frame_protocol(D698, 0)[0], 8)

eq("南网 D5=1 AFN 自证（默认 7 仍判 0）", nfd.detect_frame_protocol(FSOUTH_D5, 7)[0], 0)
_d5note = nfd.detect_frame_protocol(FSOUTH_D5, 7)[1]
check("南网 D5=1 依据写明地址域与 AFN",
      "地址域 12B" in _d5note and "管理任务" in _d5note, _d5note)

bad645 = bytearray(F645_REQ)
bad645[9] = 0x7F
eq("坏 L 的 645 结构仍判 645", nfd.detect_frame_protocol(bytes(bad645), 0)[0], 6)
_badnote = nfd.detect_frame_protocol(bytes(bad645), 0)[1]
check("坏 L 说明长度不符", "长度域声明" in _badnote, _badnote)

eq("空内容", nfd.detect_frame_protocol(b"", 0)[0], None)
eq("短内容", nfd.detect_frame_protocol(b"\xe8\x02", 0)[0], None)
eq("68 开头但三种结构都不符", nfd.detect_frame_protocol(BROKEN, 0)[0], None)
_bn = nfd.detect_frame_protocol(BROKEN, 0)[1]
check("认不出时给出原因", "无法确定协议" in _bn, _bn)

# 顺序前提：645 帧按 ft12 口径必须不成立（否则「先判 ft12」会误判成南网）
eq("ft12 口径对 645 帧不成立", frame_length_for("ft12_68", F645_REQ), 0)

# ── C. GUI 接线（真实 MainWindow，offscreen）──────────────────────────────
section("C GUI 接线（MainWindow offscreen）")

tmpdir = tempfile.mkdtemp(prefix="nfd_")
from pathlib import Path  # noqa: E402

import app_paths  # noqa: E402

def _tmp_path(name):
    return Path(tmpdir) / name


app_paths.data_path = _tmp_path  # type: ignore[assignment]
import main_gui  # noqa: E402

main_gui.data_path = _tmp_path  # type: ignore[assignment]

_app = QApplication.instance() or QApplication(sys.argv[:1])
win = main_gui.MainWindow()

check("详情表存在", hasattr(win, "batch_detail_table"))
check("详情表 tooltip 说明双击用法",
      "双击" in win.batch_detail_table.toolTip(), win.batch_detail_table.toolTip())

captured = []


def _fake_dialog(frame_bytes, initial_protocol=None, detect_note=""):
    captured.append((bytes(frame_bytes), initial_protocol, detect_note))


win._parse_and_show_dialog = _fake_dialog  # type: ignore[method-assign]


def put_cell(text, col=2):
    win.batch_detail_table.setRowCount(1)
    win.batch_detail_table.setItem(0, col, QTableWidgetItem(text))


# ① 信号真的接上了（emit 信号，不是直接调方法）
put_cell(spaced(F645_REQ))
win.batch_detail_table.cellDoubleClicked.emit(0, 2)
check("cellDoubleClicked 已接到 _on_batch_detail_cell_double_clicked",
      len(captured) == 1, "captured=%d" % len(captured))
check("传入 645 字节与协议索引 6",
      bool(captured) and captured[0][0] == F645_REQ and captured[0][1] == 6,
      str(captured[:1]))
check("传入自动识别依据", bool(captured) and "DL/T645" in captured[0][2], str(captured[:1]))

# ② 698 单元格 → 索引 8
put_cell(F698.hex().upper())
win.batch_detail_table.cellDoubleClicked.emit(0, 2)
check("698 单元格 → 索引 8", len(captured) == 2 and captured[1][1] == 8, str(captured[1:2]))

# ③ 非报文单元格：不弹窗
for text in ("添加任务", "22字节", "", "0xE8020201"):
    put_cell(text)
    win.batch_detail_table.cellDoubleClicked.emit(0, 2)
check("非报文单元格不触发弹窗", len(captured) == 2, "captured=%d" % len(captured))

# ④ 结构像 68 但协议认不出：仍要弹窗，交给用户在弹窗内选协议（用户口径：不能不弹）
put_cell(BROKEN.hex().upper())
win.batch_detail_table.cellDoubleClicked.emit(0, 2)
check("认不出协议时同样弹窗", len(captured) == 3, "captured=%d" % len(captured))
check("认不出时以当前协议为初始值（None = 弹窗回落当前协议）",
      len(captured) == 3 and captured[2][1] is None, str(captured[2:3]))
check("认不出时提示写明自动识别失败",
      len(captured) == 3 and "自动识别失败" in captured[2][2], str(captured[2:3]))

# ④b 长报文原始值被省略号截断：按行偏移从原始帧切片，取到完整帧再解析
win.batch_results.append({"_input": F645_REQ.hex().upper()})
_idx_trunc = len(win.batch_results) - 1
_trunc_text = (
    " ".join(F645_REQ[i : i + 6].hex().upper() for i in (0,))
    + " ... "
    + F645_REQ[-1:].hex().upper()
)
put_cell(_trunc_text)
win.batch_detail_table.item(0, 2).setData(
    Qt.UserRole, (_idx_trunc, 0, len(F645_REQ) - 1)
)
win.batch_detail_table.cellDoubleClicked.emit(0, 2)
check("截断单元格按偏移切出完整帧",
      len(captured) == 4 and captured[3][0] == F645_REQ,
      "captured=%d len=%s" % (len(captured), captured[3][0][:6] if len(captured) > 3 else "-"))
check("截断单元格识别为 645",
      len(captured) == 4 and captured[3][1] == 6, str(captured[3:4]))

# ④c 行偏移落在报文前（如透传业务码/前导）：在起点附近定位帧头并按自身长度切帧
_prefixed = b"\xaa\xbb" + F645_REQ
win.batch_results.append({"_input": _prefixed.hex().upper()})
_idx_off = len(win.batch_results) - 1
put_cell(_trunc_text)
win.batch_detail_table.item(0, 2).setData(Qt.UserRole, (_idx_off, 0, 0))
win.batch_detail_table.cellDoubleClicked.emit(0, 2)
check("偏移落在报文前时附近定位帧头",
      len(captured) == 5 and captured[4][0] == F645_REQ and captured[4][1] == 6,
      str(captured[4:5])[:80])

# ⑤ 真实弹窗跑一遍：645 必须解析出字段，并显示「自动识别：」依据行
# 注意：上面把 win._parse_and_show_dialog 换成了捕获用的假函数，pyright 会把该属性
# 的类型收窄到假函数签名 ⇒ 这里取「真方法」到独立变量，避免误报（运行时并无差别）
real_dialog = main_gui.MainWindow._parse_and_show_dialog.__get__(win)
real_dialog(F645_REQ, 6, detect_note="DL/T645-2007：双 68H 长度自证")
dialogs = [d for d in win.findChildren(QDialog) if d.isVisible() or d.isHidden()]
check("弹出解析对话框", len(dialogs) >= 1, "dialogs=%d" % len(dialogs))
if dialogs:
    dlg = dialogs[-1]
    tables = dlg.findChildren(main_gui.ZoomableTableWidget)
    row_counts = [t.rowCount() for t in tables]
    check("645 解析出字段行", any(c >= 6 for c in row_counts), "rows=%s" % row_counts)
    labels = [lb.text() for lb in dlg.findChildren(QLabel)]
    check("显示自动识别依据行",
          any(t.startswith("自动识别：") for t in labels),
          str([t for t in labels if t.startswith("自动识别")]))
    fields = []
    if tables:
        for r in range(tables[0].rowCount()):
            item = tables[0].item(r, 0)
            if item is not None:
                fields.append(item.text())
    check("解析表含 645 特征字段",
          any(("数据标识" in f) or ("控制码" in f) for f in fields),
          str(fields[:6]))
    dlg.hide()

# ⑥ 源护栏：识别顺序（645 严格分支必须在 ft12 之上）与单一来源
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "..", "nested_frame_detect.py"), encoding="utf-8") as fh:
    src = fh.read()
order_645 = src.find("_detect_strict_645(raw, body, total, head_note)")
order_ft12 = src.find('frame_length_for("ft12_68", raw)')
check("645 严格判据排在 ft12 之前", 0 < order_645 < order_ft12,
      "645@%d ft12@%d" % (order_645, order_ft12))
check("长度算术引用 frame_deframe（不自行实现）", "import frame_deframe" in src)
check("依瓦/南网上行长度转调各自 wire 模块",
      "yw645_wire.frame_total_len" in src and "csg_uplink_wire.frame_total_len" in src)

# ══════════════════════════════════════════════════════
# D 数据项标识（批量摘要追加 645 DI / 698 OAD）
# ══════════════════════════════════════════════════════
section("D 数据项标识与摘要拼接")

from dl_t698_45_upgrade import build_read_version, build_sa  # noqa: E402

SA_698 = build_sa(0, 0, 6, bytes.fromhex("075506980033"))


def frame_645(plain_di_hex, payload=b"\x00" * 8, ctrl=0x91, addr="123456789012"):
    """构造 645 帧。`plain_di_hex` 给**未加 0x33**的线上字节序（DI 书写序的反向）。

    例：书写序 `10030000` ⇒ 线上低字节在前 `00 00 03 10` ⇒ 传 "00000310"。
    
    """
    data = bytes.fromhex(plain_di_hex) + payload
    return bytes(DLT645FrameGenerator().build_frame(addr, ctrl, data))


F645_DI1 = frame_645("00000310")  # DI = 10030000
F645_DI2 = frame_645("00000410")  # DI = 10040000
F698_OAD = build_read_version(SA_698, 0, 1, oad=bytes.fromhex("00100200"))

# D1 645 → DI（书写序 8 位）；解析器 di_code 就是单一取字口径
eq("645 识别为协议6", nfd.detect_frame_protocol(F645_DI1)[0], 6)
eq("645 item_ids = [DI]", nfd.item_ids(F645_DI1, 6), ["10030000"])
req645 = bytes(DLT645FrameGenerator().build_frame("123456789012", 0x11, b""))
eq("645 请求帧（无数据域）不产出 DI", nfd.item_ids(req645, 6), [])

# D2 698 → OAD
eq("698 识别为协议8", nfd.detect_frame_protocol(F698_OAD)[0], 8)
eq("698 item_ids = [OAD]", nfd.item_ids(F698_OAD, 8), ["00100200"])

# D3 其它协议不取标识
eq("未知协议不取标识", nfd.item_ids(F645_DI1, 0), [])


def row(name, raw):
    return (name, raw, "", "", 0, 0)


# D4/D5 摘要后缀：报文内容 / 数据内容两种行名都能命中
eq("摘要追加 DI", nfd.summary_item_ids([row("报文内容", spaced(F645_DI1))]), " | DI:10030000")
eq("摘要追加 OAD", nfd.summary_item_ids([row("数据内容", spaced(F698_OAD))]), " | OAD:00100200")

# D5b 长报文单元格被省略号截断：传原始帧后按行偏移取全帧再识别（摘要与详情同源）
_outer_trunc = b"\x00" * 10 + F645_DI1 + b"\xff\xff"
_trunc_raw = spaced(F645_DI1[:6]) + " ..."
_row_trunc = ("报文内容", _trunc_raw, "", "", 10, 10 + len(F645_DI1) - 1)
eq("截断且无原始帧：取不出标识", nfd.summary_item_ids([_row_trunc]), "")
eq("截断但传原始帧：按偏移取全帧",
   nfd.summary_item_ids([_row_trunc], 0, frame_bytes=_outer_trunc), " | DI:10030000")
eq("cell_frame_bytes 与摘要同源",
   nfd.cell_frame_bytes(_trunc_raw, frame=_outer_trunc, start=10, end=10 + len(F645_DI1) - 1),
   F645_DI1)

# D6 无内嵌报文 ⇒ 一个字都不加（PRD R1）
no_nested = [
    ("应用功能码 (AFN)", "0x02", "2", "管理任务", 0, 0),
    ("帧序列号 (SEQ)", "0x03", "3", "", 0, 0),
    ("报文内容", "6873 80 06 03 19 00", "22", "字节", 0, 0),
]
eq("无内嵌报文不加字", nfd.summary_item_ids(no_nested), "")
eq("纯说明格不误判", nfd.summary_item_ids([row("报文内容", "22字节")]), "")

# D7 多个 + 上限 3 + 去重
four = [
    row("报文内容", spaced(frame_645("00000310"))),
    row("报文内容", spaced(frame_645("00000410"))),
    row("报文内容", spaced(frame_645("00000510"))),
    row("报文内容", spaced(frame_645("00000610"))),
]
eq("每个标识独立出现", nfd.summary_item_ids([row("报文内容", spaced(F645_DI1))] * 2), " | DI:10030000")
eq("多标识逗号拼接", nfd.summary_item_ids(four[:2]), " | DI:10030000,10040000")
check("超过 3 个给 (+N)", nfd.summary_item_ids(four) == " | DI:10030000,10040000,10050000(+1)", nfd.summary_item_ids(four))

# D8 脏数据不抛异常（批量后台线程逐帧调用，抛异常会中断整批）
weird_tables = [None, [], [("报文内容",)], [("报文内容", "zz")], [("报文内容", None)]]
for i, tbl in enumerate(weird_tables):
    try:
        nfd.summary_item_ids(tbl)
        ok = True
    except Exception as exc:  # noqa: BLE001
        ok = False
        print("    ! %r -> %r" % (tbl, exc))
    check("脏表不抛异常 #%d" % i, ok)

# D9 桌面摘要包装：有内层追加、无内层逐字不变
win = main_gui.MainWindow.__new__(main_gui.MainWindow)
win.current_protocol = 0
base_no_nested = main_gui.MainWindow._summary_core(win, no_nested, 0)
check("无内层：包装层与核心层一致",
      main_gui.MainWindow._get_summary_from_table_data(win, no_nested, 0) == base_no_nested,
      base_no_nested)
with_nested = no_nested + [row("报文内容", spaced(F645_DI1))]
wrapped = main_gui.MainWindow._get_summary_from_table_data(win, with_nested, 0)
check("有内层：摘要末尾追加 DI", wrapped.endswith(" | DI:10030000"), wrapped)

# D10 桌面 ↔ Web 同源对拍（比的是**追加片段**，两端基础摘要本来就分属不同实现）
try:
    if os.path.join(here, "..", "reflex_web") not in sys.path:
        sys.path.insert(0, os.path.join(here, "..", "reflex_web"))
    from reflex_web import web_utils  # noqa: E402

    for name, tbl, proto in (
        ("无内层", no_nested, 0),
        ("645 内层", with_nested, 0),
        ("698 内层", [row("数据内容", spaced(F698_OAD))], 0),
    ):
        suffix = nfd.summary_item_ids(tbl, proto)
        web_sum = web_utils.get_frame_summary(tbl, proto)
        desk_sum = main_gui.MainWindow._get_summary_from_table_data(win, tbl, proto)
        if suffix:
            # 两端都可「基础摘要 + 片段」或「片段自身作为摘要」（基础为空时），
            # 共同契约是：尾部是同一个标识文本
            tail = suffix.lstrip(" |")
            ok = web_sum.endswith(tail) and desk_sum.endswith(tail)
        else:
            ok = (not web_sum.endswith(" | ")) and (not desk_sum.endswith(" | "))
        check("桌面/Web 同源追加（%s）" % name, ok,
              "suffix=%r web=%r desk=%r" % (suffix, web_sum, desk_sum))
except ImportError as exc:
    check("Web 摘要同源对拍", False, "import 失败: %r" % (exc,))

# D11 性能/单一来源护栏
check("645/698 解析器带模块级缓存（不得每帧构造）",
      "_PARSER_645 = None" in src and "_PARSER_698 = None" in src)
check("摘要路径有异常兑底", "def summary_item_ids" in src and "except Exception" in src)
check("数据项标识不二次解 APDU（复用解析器输出）",
      '_collect_oads' in src and "原始值" in src)

# ── 收尾 ────────────────────────────────────────────────────────────────
# ⚠ 不调 win.deleteLater()/processEvents、不关弹窗：本机 offscreen 下 Qt 退出期
# 析构会原生崩溃（0xC0000409，AGENTS §8 陷阱 62/73）——下面直接 os._exit 跳过析构。
print("\n结果: PASS=%d FAIL=%d" % (_PASS, _FAIL))
if _FAILED:
    print("失败项:")
    for name in _FAILED:
        print("  -", name)
# MainWindow 在 offscreen 退出期可能原生崩溃（0xC0000409，见 AGENTS §8 陷阱 62/73）
# ⇒ 断言已跑完，用 os._exit 跳过 Qt 析构；必须先 flush（Buffered stdout 会丢输出）
sys.stdout.flush()
os._exit(0 if _FAIL == 0 else 1)
