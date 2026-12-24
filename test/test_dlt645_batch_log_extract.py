# -*- coding: utf-8 -*-
"""协议6（DLT645-2007）批量从混杂日志自证抽帧与端到端解析回归。

现场报障样例（用户原样日志，25 行）：
  261223-135302-145: C2C[3] mrd:ms[16]:6811002570391168110433333635A616
  261223-135302-485: C2D[3] mrd:mr[13]:6811002570391168D10135C716
  ...
原实现协议6 extract_strategy="line"：整行原文入帧 → bytes.fromhex 直接异常，全批失败。

本测试钉住：
  [1] 纯逻辑 extract_dlt645_frames：现场 25 行原样全提出（顺序、字节逐字一致）
  [2] 边界矩阵：FE 前导/空格分隔/0x 前缀/一行多帧/内层数据含 16H/坏长度帧不吞后续好帧/
      奇数 hex 字母前缀对齐/非 645 的 68 帧不误提/非报文文本返回空
  [3] 桌面 MainWindow、共享 batch_core、Web web_utils 三处提取同源；无 645 帧时回落原行模式
  [4] 协议6 摘要单一实现：桌面 / Web / batch_core 一致，含表号、DI 名=值、ERR 异常说明、CS 提示
  [5] 真实 MainWindow 批量链路（文件加载预览 → parse_batch + wait_batch）25 帧全部解析成功；
      详情含 DI 名、正常读数 231353.06 kWh、异常 ERR「无请求数据」；带「Line N:」编号也照常解析

运行：QT_QPA_PLATFORM=offscreen python test/test_dlt645_batch_log_extract.py
"""
from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["NW_NO_SINGLE_INSTANCE"] = "1"

import _path_setup  # noqa: E402,F401
import _config_sandbox  # noqa: E402,F401

_config_sandbox.install()

from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox  # noqa: E402

for _m in ("warning", "information", "critical", "question"):
    setattr(QMessageBox, _m, staticmethod(lambda *a, **k: 0))

import batch_core  # noqa: E402
import frame_deframe  # noqa: E402
import main_gui  # noqa: E402
import protocol_registry  # noqa: E402
from dlt645_frame_gen import DLT645FrameGenerator  # noqa: E402
from dlt645_parser import DLT645Parser  # noqa: E402
from protocol_registry import DLT645GuiParser  # noqa: E402
from _batch_wait import wait_batch  # noqa: E402

# Web 纯工具层（不启动 Reflex 服务，仅 import web_utils 纯函数模块）
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reflex_web"))
from reflex_web import web_utils  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} | {str(detail)[:240]}")


def section(title: str) -> None:
    print(f"\n== {title} ==")


# ── 现场原样日志与期望帧（硬编码 25 条期望 hex，不从被测函数反推）───────────────
EXPECTED_FRAMES = [
    "6811002570391168110433333635A616",
    "6811002570391168D10135C716",
    "6811002570391168110433343635A716",
    "6811002570391168D10135C716",
    "6811002570391168D10135C716",
    "6811002570391168110433363635A916",
    "6811002570391168D10135C716",
    "6811002570391168110433333735A716",
    "6811002570391168D10135C716",
    "6811002570391168110433343735A816",
    "6811002570391168D10135C716",
    "6811002570391168110433353735A916",
    "6811002570391168D10135C716",
    "6811002570391168110433363735AA16",
    "6811002570391168D10135C716",
    "6811002570391168110433333935A916",
    "6811002570391168D10135C716",
    "6811002570391168110433343935AA16",
    "6811002570391168D10135C716",
    "6811002570391168110433353935AB16",
    "6811002570391168D10135C716",
    "6811002570391168110433363935AC16",
    "6811002570391168D10135C716",
    "6811002570391168110433333433A216",
    "6811002570391168910833333433398646568116",
]

LOG_TIMES = [
    "261223-135302-145", "261223-135302-485", "261223-135302-485", "261223-135302-850",
    "261223-135303-206", "261223-135303-206", "261223-135303-572", "261223-135303-572",
    "261223-135303-934", "261223-135303-937", "261223-135304-297", "261223-135304-297",
    "261223-135304-641", "261223-135304-644", "261223-135304-988", "261223-135304-988",
    "261223-135305-357", "261223-135305-357", "261223-135305-754", "261223-135305-754",
    "261223-135306-138", "261223-135306-138", "261223-135306-480", "261223-135306-480",
    "261223-135306-863",
]

USER_LINES = []
for i, fh in enumerate(EXPECTED_FRAMES):
    b = bytes.fromhex(fh)
    tag = f"ms[{len(b)}]" if i % 2 == 0 else f"mr[{len(b)}]"
    direction = "C2C" if i % 2 == 0 else "C2D"
    USER_LINES.append(f"{LOG_TIMES[i]}: {direction}[3] mrd:{tag}:{fh}")

USER_LOG = "\n".join(USER_LINES)


# ══════════════════════════════════════════════════════════════════════════
section("[1] 现场 25 行原样日志纯逻辑提取")
# ══════════════════════════════════════════════════════════════════════════
got = frame_deframe.extract_dlt645_frames(USER_LOG)
check("原样 25 行提取出 25 条", len(got) == 25, f"got={len(got)}")
check("25 条 hex 与期望逐字、按序一致", got == EXPECTED_FRAMES, str([x[:12] for x in got[:4]]))

# 带编辑器行号「Line 78664:\t」前缀也能原样提取
numbered = "\n".join(
    f"Line {78664 + i}:\t{line}" for i, line in enumerate(USER_LINES)
)
check("带「Line N:\\t」前缀仍提出 25 条", frame_deframe.extract_dlt645_frames(numbered) == EXPECTED_FRAMES)

# 纯 hex 每行一帧、无分隔连续拼串：两种既有输入习惯不回归
plain_lines = "\n".join(EXPECTED_FRAMES)
check("纯 hex 每行一帧仍提取 25 条", frame_deframe.extract_dlt645_frames(plain_lines) == EXPECTED_FRAMES)
check("整段连续无换行粘包 25 帧全切出",
      frame_deframe.extract_dlt645_frames("".join(EXPECTED_FRAMES)) == EXPECTED_FRAMES)


# ══════════════════════════════════════════════════════════════════════════
section("[2] 边界判据矩阵")
# ══════════════════════════════════════════════════════════════════════════
f_req = EXPECTED_FRAMES[0]
f_rsp = EXPECTED_FRAMES[24]

# 一行里混多个帧 + 非报文文字行
mixed = (
    "一些普通日志文字，没有任何帧\n"
    + f"2026-12-23 13:53:02 RECV: {f_req} {f_rsp}\n"
    + "处理完成\n"
)
check("一行两帧 + 非报文文字行 → 精确出 2 帧",
      frame_deframe.extract_dlt645_frames(mixed) == [f_req, f_rsp])

# 空格分隔 hex 与 0x 字节前缀
spaced = " ".join(f_req[j:j + 2] for j in range(0, len(f_req), 2))
check("空格分隔 hex 行 → 提取紧凑 hex", frame_deframe.extract_dlt645_frames(spaced) == [f_req])
with_0x = " ".join("0x" + f_req[j:j + 2] for j in range(0, len(f_req), 2))
check("带 0x 字节前缀 → 提取紧凑 hex", frame_deframe.extract_dlt645_frames(with_0x) == [f_req])

# FE 前导：提取帧体（645 解析器/CS 均以 68 起算，不含 FE）
with_fe = "2026-12-23 RX: FE FE FE FE " + f_req + "\nRX: FE " + f_rsp
fe_got = frame_deframe.extract_dlt645_frames(with_fe)
check("带 FE 唤醒前导的日志行 → 提取完整 68 帧体", fe_got == [f_req, f_rsp], str(fe_got))
p645 = DLT645Parser()
check("提取结果 CS 校验仍全部通过",
      all(p645.parse(bytes.fromhex(h))["valid"] for h in fe_got), "CS invalid")

# 奇数个 hex 字母前缀（如 abc / d 单独前缀）不产生半字节错位
odd_prefix_log = f"abc: def: 123: {f_req}\nC2C: a: {f_rsp}"
check("奇数 hex 字母前缀不造成半字节错位",
      frame_deframe.extract_dlt645_frames(odd_prefix_log) == [f_req, f_rsp])

# 数据域中含线上 0x16 字节：必须按 L 长度切尾，不能提前在 16 处截断
gen645 = DLT645FrameGenerator()
# 线上字节 = (原值 + 0x33)&0xFF ⇒ 要线上为 0x16，原值取 0xE3
data_with_16 = bytes.fromhex("00010000") + b"\xE3\xE3\x11\x22"
f_inner16 = gen645.build_frame("113970250011", 0x91, data_with_16, scramble=True)
assert b"\x16" in bytes(f_inner16)[10:-2], "测试前提：数据域内应含 0x16"
f_inner16_hex = bytes(f_inner16).hex().upper()
check("数据域内嵌 0x16 字节不提前截尾",
      frame_deframe.extract_dlt645_frames("LOG RX: " + f_inner16_hex) == [f_inner16_hex])

# 坏长度帧（L=250 装不下后续字节）夹在两条真帧中间：不能吞掉后面的好帧
bad_len = bytes.fromhex("6811002570391168" + "11FA") + b"\x33" * 10 + bytes([0x16])
bad_buf = bytes(bad_len)
bad_line_hex = bad_buf.hex().upper() + "16"  # 声明 262 字节远超实收
sandwich = f"bad: {bad_line_hex}\ngood1: {f_req}\ngood2: {f_rsp}"
check("坏长度残帧不吞后续真实 645 帧",
      frame_deframe.extract_dlt645_frames(sandwich) == [f_req, f_rsp],
      str(frame_deframe.extract_dlt645_frames(sandwich)))

# 非 645 的 68 帧（南网 FT1.2 无第二 68 结构）与随机 68 不混提
from protocol_tool import Frame, ControlField  # noqa: E402
south_frame = Frame(control=ControlField(dir=0, prm=1, add=0), afn=3, seq=1, di=0xE8000305).frame_pack().hex().upper()
noise_mix = f"south: {south_frame}\njunk: 68FFFF0099AABBCCDDEEFF00112233445566\nreal: {f_req}\n"
check("南网 FT1.2 帧与非 645 噪声不误提，只提真 645",
      frame_deframe.extract_dlt645_frames(noise_mix) == [f_req])
check("纯文本无帧返回 []", frame_deframe.extract_dlt645_frames("今日晴，无数据 12:30") == [])


# ══════════════════════════════════════════════════════════════════════════
section("[3] 注册表策略与桌面 / 共享 / Web 三处提取同源")
# ══════════════════════════════════════════════════════════════════════════
check("注册表协议6 extract_strategy='dlt645'",
      protocol_registry.get_protocol(6).extract_strategy == "dlt645")
check("分帧策略表协议6 也是 dlt645（口径一致）",
      frame_deframe.STRATEGY_BY_PROTOCOL.get(6) == "dlt645")

core_out = batch_core.extract_frames_for_protocol(USER_LOG, 6)
check("batch_core 三元组契约且内容一致",
      core_out == [(h, "", i) for i, h in enumerate(EXPECTED_FRAMES)], str(core_out[:2]))

app = QApplication.instance() or QApplication(sys.argv[:1])
win = main_gui.MainWindow()
win.protocol_combo.setCurrentIndex(6)
check("GUI current_protocol 切到 6", int(win.current_protocol) == 6, str(win.current_protocol))
mw_out = win._extract_frames_for_protocol(USER_LOG, 6)
check("桌面 _extract_frames_for_protocol 输出 25 条干净 hex", mw_out == EXPECTED_FRAMES, str(mw_out[:2]))

web_out = web_utils.extract_frames_for_protocol(USER_LOG, 6)
check("Web web_utils.extract_frames_for_protocol 与桌面同源", web_out == EXPECTED_FRAMES, str(web_out[:2]))

# 非 645 输入回落原「一行一帧」（守住 test_hdc10_ed_wrapper 与旧行为契约）
non645_line = "ED1200010203040506FC0102"
core_fb = batch_core.extract_frames_for_protocol(non645_line, 6)
check("batch_core 无 645 帧时回落一行一帧",
      len(core_fb) == 1 and core_fb[0][0] == non645_line, str(core_fb))
web_fb = web_utils.extract_frames_for_protocol(non645_line, 6)
check("Web 无 645 帧时回落行清洗（可 fromhex）",
      web_fb == [non645_line] and len(bytes.fromhex(web_fb[0])) >= 1, str(web_fb))

# 源码守卫：批量执行/桌面预处理没有在调用前把协议6原文洗掉分隔符
import inspect  # noqa: E402
with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "reflex_web", "reflex_web", "reflex_web.py"), encoding="utf-8") as fh:
    web_mw_src = fh.read()
check("Web 批量在 hex 清洗前保留协议6原文抽帧",
      "raw_before_hex_clean if self.current_protocol == 6" in web_mw_src)


# ══════════════════════════════════════════════════════════════════════════
section("[4] 协议6 摘要：桌面 / Web / batch_core 单一来源一致")
# ══════════════════════════════════════════════════════════════════════════
gui645 = DLT645GuiParser(DLT645Parser())
rows_req = gui645.parse_to_table(bytes.fromhex(f_req))
rows_err = gui645.parse_to_table(bytes.fromhex(EXPECTED_FRAMES[1]))
rows_ok = gui645.parse_to_table(bytes.fromhex(f_rsp))

s_req = batch_core.dlt645_summary(rows_req)
s_err = batch_core.dlt645_summary(rows_err)
s_ok = batch_core.dlt645_summary(rows_ok)
check("读请求摘要含表号 + DI 名称、无前导竖线",
      s_req.startswith("表号:113970250011") and "02030000 瞬时总有功功率" in s_req, s_req)
check("D1 异常应答摘要写明 ERR 无请求数据（不冒充读数）",
      "异常:" in s_err and "无请求数据" in s_err and "ERR=0x02" in s_err, s_err)
check("正常应答摘要含 DI 名称与数值 kWh",
      "00010000" in s_ok and "231353.06 kWh" in s_ok, s_ok)

for label, rows, fh, expected_s in (
    ("读请求", rows_req, f_req, s_req),
    ("异常应答", rows_err, EXPECTED_FRAMES[1], s_err),
    ("正常应答", rows_ok, f_rsp, s_ok),
):
    desk_s = win._get_summary_from_table_data(rows, 6, frame_bytes=bytes.fromhex(fh))
    web_s = web_utils.get_frame_summary(rows, 6, bytes.fromhex(fh))
    shared_s = batch_core.get_summary_from_table_data(rows, 6)
    check(f"{label}摘要符合统一实现输出", desk_s == expected_s, f"desk={desk_s} exp={expected_s}")
    check(f"{label}Web 与桌面摘要一致", web_s == desk_s and shared_s == desk_s,
          f"web={web_s} shared={shared_s} desk={desk_s}")

# CS 错误帧：详情仍解出字段，摘要带 CS 提示
bad_cs = bytearray(bytes.fromhex(f_rsp))
bad_cs[-2] ^= 0xFF
rows_bad_cs = gui645.parse_to_table(bytes(bad_cs))
s_bad_cs = batch_core.dlt645_summary(rows_bad_cs)
check("CS 错误摘要带「⚠CS校验不符」提示", s_bad_cs.startswith("⚠CS校验不符"), s_bad_cs)


# ══════════════════════════════════════════════════════════════════════════
section("[5] 真实 MainWindow 批量链路端到端（load_from_file / parse_batch）")
# ══════════════════════════════════════════════════════════════════════════
tmpdir = tempfile.mkdtemp(prefix="dlt645_batch_")
log_path = os.path.join(tmpdir, "现场645日志.log")
with open(log_path, "w", encoding="utf-8") as fh:
    fh.write(USER_LOG)

# 模拟文件对话框选中日志文件，走真实「从文件加载」入口
orig_open = QFileDialog.getOpenFileName
QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (log_path, "文本文件 (*.log)"))
try:
    win.load_from_file()
finally:
    QFileDialog.getOpenFileName = orig_open

check("文件加载后 batch_input 为原始日志", win.batch_input.toPlainText() == USER_LOG)
check("文件加载预览提示识别到 25 帧（不再提示 0 帧）",
      "25" in win.batch_status_bar.text(), win.batch_status_bar.text())
win._do_count_frames()
check("批量帧数标签显示 25 帧（与真实解析帧数一致）",
      "25" in win.batch_frame_count_label.text(), win.batch_frame_count_label.text())

win.parse_batch()
check("后台批量 worker 在 30s 内收尾", wait_batch(win, timeout=30.0), "worker timeout")
results = win.batch_results
check("批量结果共 25 条（不多不少）", len(results) == 25, f"n={len(results)}")
if len(results) == 25:
    check("25 条全部状态「成功」（无异常 / 无解析失败）",
          all(r["_status"] == "成功" for r in results),
          str([(r["_status"], r.get("摘要")) for r in results[:4]]))
    check("批量记录 _input 与 25 条原始帧逐条一致",
          [str(r.get("_input", "")).replace(" ", "").upper() for r in results] == EXPECTED_FRAMES)

    td0 = win._get_frame_table_data(0)
    td1 = win._get_frame_table_data(1)
    td24 = win._get_frame_table_data(24)
    check("第 1 帧详情含 02030000 瞬时总有功功率",
          any("02030000" in str(r[1]) or "02030000" in str(r[2]) for r in td0)
          and any("瞬时总有功功率" in str(r[3]) or "瞬时总有功功率" in str(r[2]) for r in td0))
    check("第 2 帧详情解出异常应答 ERR=无请求数据",
          any("无请求数据" in str(r[2]) or "无请求数据" in str(r[3]) for r in td1))
    check("第 25 帧详情解出正常电能值 231353.06 kWh",
          any("231353.06" in str(r[2]) for r in td24))
    check("摘要表第 25 行摘要含 231353.06 kWh",
          "231353.06" in str(results[24].get("摘要")), str(results[24].get("摘要")))

# 带「Line N:」前缀的同一批日志再跑一次端到端
win.batch_input.setPlainText(numbered)
win.parse_batch()
check("带 Line N 前缀日志第二次批量收尾", wait_batch(win, timeout=30.0))
check("带 Line N 前缀批量仍 25 条且全部成功",
      len(win.batch_results) == 25
      and all(r["_status"] == "成功" for r in win.batch_results),
      f"n={len(win.batch_results)} status={[r['_status'] for r in win.batch_results[:5]]}")

# 源码守卫：桌面批量预处理在 hex 清洗前保留协议6原文
mg_src = inspect.getsource(main_gui.MainWindow._prepare_batch_input) if hasattr(main_gui.MainWindow, "_prepare_batch_input") else inspect.getsource(main_gui.MainWindow)
check("桌面批量 extract_source 对协议6使用清洗前原文",
      "raw_for_frames if self.current_protocol in (6, 15)" in mg_src)

print(f"\n结果: PASS={PASS} FAIL={FAIL}")
sys.stdout.flush()
os._exit(1 if FAIL else 0)
