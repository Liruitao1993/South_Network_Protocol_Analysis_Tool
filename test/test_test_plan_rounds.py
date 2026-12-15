# -*- coding: utf-8 -*-
"""「测试方案」轮次执行 + 判决条件 的 offscreen 端到端测试（假串口，无硬件）。

覆盖：
  1. 旧方案（JSON 数组）兼容 / v2 落盘往返 / templates 读取
  2. 整表 2 轮 × 条目重复 3 次 = 6 帧、轮次统计 2 行、日志带 [轮/项/重复]
  3. 轮间间隔：定时器真的等、第二轮开始时间晚于第一轮结束
  4. 失败时停止：只跑 1 次、统计表 1 行、首个失败项点名
  5. 判决通过（真实 ProtocolFrameParser + 相位帧 12 条条件）
  6. 判决不符：立即失败、日志点名分组地址·字段·期望/实际
  7. 无解析器：判「无法判定」= 失败（不冒充通过）
  8. 重复次数中失败：跳过剩余重复（只发 1 帧）
  9. 判决对话框（VerdictDialog）读写与校验
 10. Excel 轮次明细 sheet（有/无 round_history 两种）
"""

import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import _config_sandbox  # noqa: E402

_config_sandbox.install()

import test_plan_widget as tpmod  # noqa: E402
from protocol_parser import ProtocolFrameParser  # noqa: E402
from templates.test_templates import load_template_from_json  # noqa: E402

PASS = 0
FAIL = 0


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f"  -- {detail}" if detail else ""))


PHASE_FRAME = (
    "68 2F 00 80 03 00 0D 03 04 E8 04 00 04 33 86 10 20 10 00 02 42 21 00 00 00 00 00 47 82 "
    "43 09 99 11 21 04 87 82 32 00 00 00 00 00 C1 42 07 16"
)

EXPECTED = [
    ("001020108633", "三相表ABC(正常相序)", "B相", "单相表"),
    ("000000000021", "三相表BAC(逆相序)", "A相,B相,C相", "三相表"),
    ("042111990943", "三相表CAB(逆相序)", "A相,B相,C相", "三相表"),
    ("000000000032", "零火反接", "A相", "单相表"),
]


def user_verdict(bad=False):
    conds = []
    for addr, seq, line, module in EXPECTED:
        conds.append({"enabled": True, "group": addr, "field": "相序类型",
                      "op": "eq", "expected": seq})
        conds.append({"enabled": True, "group": addr, "field": "相线标识",
                      "op": "eq", "expected": line})
        conds.append({"enabled": True, "group": addr, "field": "模块类型",
                      "op": "eq", "expected": module})
    if bad:
        conds[3]["expected"] = "三相表ABC(正常相序)"   # 第 2 组相序类型写错
    return {"logic": "all", "conditions": conds}


# ------------------------------------------------------------------------------
# 假串口
# ------------------------------------------------------------------------------
class _FakeSignal:
    def __init__(self):
        self._slots = []

    def connect(self, slot):
        self._slots.append(slot)

    def emit(self, *args):
        for slot in list(self._slots):
            slot(*args)


class FakeWorker:
    def __init__(self, is_open=True):
        self.frame_received = _FakeSignal()
        self.log_message = _FakeSignal()
        self.sent = []
        self._open = is_open

    def is_open(self):
        return self._open

    def is_connected(self):
        return self._open

    def send_hex_string(self, text):
        self.sent.append(str(text).replace(" ", "").upper())


def make_widget():
    path = Path(tempfile.mkdtemp(prefix="tp_rounds_")) / "test_plan.json"
    w = tpmod.TestPlanWidget(file_path=path)
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    w.show()
    # 日志自动保存属于「日志窗口」特性：HEAD 上可能还没有该控件，存在才关掉
    chk_log = getattr(w, "chk_log_autosave", None)
    if chk_log is not None:
        chk_log.setChecked(False)
    worker = FakeWorker()
    w.set_serial_worker(worker)
    QApplication.processEvents()
    return w, worker, path


def drive(app, w, worker, frame_hex, max_steps=400):
    """反复「有等待就注入应答帧 / 等轮间间隔」，直到测试结束。"""
    data = bytes.fromhex(frame_hex.replace(" ", ""))
    for _ in range(max_steps):
        app.processEvents()
        if not w._testing:
            return
        if w._waiting_for_response:
            worker.frame_received.emit(data)
            continue
        if w._round_gap_timer is not None and w._round_gap_timer.isActive():
            QTest.qWait(15)
            continue
        QTest.qWait(5)


def close_widget(app, w):
    w.close()
    w.deleteLater()
    app.processEvents()


# ------------------------------------------------------------------------------
# 1. 兼容与落盘
# ------------------------------------------------------------------------------
def test_payload_compat(app):
    legacy = [{"name": "旧项", "frame_hex": "AA BB", "match_rule": "AA BB"}]
    items, settings = tpmod.plan_from_payload(legacy)
    check("旧数组方案可读", len(items) == 1 and items[0]["name"] == "旧项", items)
    check("旧方案默认 1 轮 0 间隔",
          settings == {"round_count": 1, "round_gap_ms": 0}, settings)
    check("旧方案无判决", items[0]["verdict"] is None)
    check("旧方案重复次数默认 1", items[0]["repeat_count"] == 1)

    payload = {
        "version": 2, "round_count": 5, "round_gap_ms": 300,
        "items": [{"name": "新项", "frame_hex": "AA BB", "repeat_count": 4,
                   "verdict": {"logic": "any", "conditions": [
                       {"field": "相序类型", "op": "等于", "expected": "x"}]}}],
    }
    items2, settings2 = tpmod.plan_from_payload(payload)
    check("v2 读 round_count/gap",
          settings2 == {"round_count": 5, "round_gap_ms": 300}, settings2)
    check("v2 读 repeat_count", items2[0]["repeat_count"] == 4, items2[0]["repeat_count"])
    check("v2 读 verdict（中文运算符转键）",
          items2[0]["verdict"]["logic"] == "any"
          and items2[0]["verdict"]["conditions"][0]["op"] == "eq",
          items2[0]["verdict"])
    check("坏数值夹紧/回落",
          tpmod.coerce_repeat_count("abc") == 1
          and tpmod.coerce_repeat_count(99999) == 999
          and tpmod.plan_from_payload({"round_count": 0, "round_gap_ms": -5,
                                       "items": []})[1]
          == {"round_count": 1, "round_gap_ms": 0})

    # 落盘往返 + templates 兼容
    w, worker, path = make_widget()
    w.add_item("相位", PHASE_FRAME)
    w._items[0]["repeat_count"] = 2
    w._items[0]["verdict"] = user_verdict()
    w.spin_rounds.setValue(3)
    w.spin_round_gap.setValue(250)
    w._auto_save()
    import json

    with open(path, encoding="utf-8") as f:
        saved = json.load(f)
    check("落盘为 v2 对象", isinstance(saved, dict) and saved.get("version") == 2,
          type(saved).__name__)
    check("落盘含轮次设置", saved.get("round_count") == 3 and saved.get("round_gap_ms") == 250,
          (saved.get("round_count"), saved.get("round_gap_ms")))
    check("落盘含 repeat_count/verdict",
          saved["items"][0]["repeat_count"] == 2
          and len(saved["items"][0]["verdict"]["conditions"]) == 12)
    check("运行态字段不落盘",
          "test_result" not in saved["items"][0] and "status" not in saved["items"][0])

    # 重新加载（新控件）
    w2 = tpmod.TestPlanWidget(file_path=path)
    w2.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    w2.show()
    chk_log2 = getattr(w2, "chk_log_autosave", None)
    if chk_log2 is not None:
        chk_log2.setChecked(False)
    QApplication.processEvents()
    check("重载后轮次/间隔回填",
          w2.spin_rounds.value() == 3 and w2.spin_round_gap.value() == 250,
          (w2.spin_rounds.value(), w2.spin_round_gap.value()))
    check("重载后条目设置保留",
          len(w2._items) == 1 and w2._items[0]["repeat_count"] == 2
          and len(w2._items[0]["verdict"]["conditions"]) == 12)
    close_widget(app, w2)

    tpl = load_template_from_json(str(path))
    check("templates 能读 v2 方案", tpl is not None and len(tpl.items) == 1,
          None if tpl is None else len(tpl.items))
    close_widget(app, w)
    check("工具栏轮次控件存在且统计默认折叠",
          hasattr(w, "spin_rounds") and hasattr(w, "spin_round_gap")
          and hasattr(w, "lbl_round_status") and hasattr(w, "round_table"))


# ------------------------------------------------------------------------------
# 2. 2 轮 × 重复 3
# ------------------------------------------------------------------------------
def test_rounds_and_repeats(app):
    w, worker, _ = make_widget()
    w.add_item("回环", "AA BB CC")
    w._items[0]["repeat_count"] = 3
    w._items[0]["timeout_ms"] = 200
    w.chk_stop_on_fail.setChecked(False)
    w.spin_rounds.setValue(2)
    w.spin_round_gap.setValue(0)
    w._on_start_test()
    drive(app, w, worker, "AA BB CC")

    check("2 轮 × 重复 3 = 发送 6 帧", len(worker.sent) == 6, len(worker.sent))
    check("执行历史 6 条", len(w._run_history) == 6, len(w._run_history))
    check("每轮 3 次、attempt 1..3",
          [h["attempt"] for h in w._run_history] == [1, 2, 3, 1, 2, 3],
          [h["attempt"] for h in w._run_history])
    check("轮次字段 1/1/1/2/2/2",
          [h["round"] for h in w._run_history] == [1, 1, 1, 2, 2, 2],
          [h["round"] for h in w._run_history])
    check("全部通过", all(h["result"] == "通过" for h in w._run_history))
    check("轮次统计 2 行", w.round_table.rowCount() == 2, w.round_table.rowCount())
    check("轮次统计通过列 = 1",
          [w.round_table.item(r, 3).text() for r in range(2)] == ["1", "1"],
          [w.round_table.item(r, 3).text() for r in range(2)])
    log = w.log_edit.toPlainText()
    check("日志带 [轮 1/2][项 1/1][重复 3/3]",
          "[轮 1/2][项 1/1][重复 3/3]" in log)
    check("日志带 [轮 2/2][项 1/1][重复 3/3]",
          "[轮 2/2][项 1/1][重复 3/3]" in log)
    check("日志有每轮汇总行", "[轮 1/2 完成]" in log and "[轮 2/2 完成]" in log, log[-400:])
    check("收尾日志含执行次数与成功率",
          "[测试完成] 共 2 轮 · 执行 6 次" in log, log[-300:])
    check("结束后按钮复位", w.btn_start.isEnabled() and not w.btn_stop.isEnabled())
    close_widget(app, w)


# ------------------------------------------------------------------------------
# 3. 轮间间隔
# ------------------------------------------------------------------------------
def test_round_gap(app):
    w, worker, _ = make_widget()
    w.add_item("回环", "AA BB CC")
    w._items[0]["timeout_ms"] = 200
    w.chk_stop_on_fail.setChecked(False)
    w.spin_rounds.setValue(2)
    w.spin_round_gap.setValue(300)
    w._on_start_test()
    QApplication.processEvents()
    check("第 1 轮已开始且等待应答", w._waiting_for_response and w._round_index == 0)

    t_round1_end = time.monotonic()
    worker.frame_received.emit(bytes.fromhex("AABBCC"))
    QApplication.processEvents()
    check("第 1 轮结束进入轮间等待",
          w._round_index == 0 and w._round_gap_timer is not None
          and w._round_gap_timer.isActive(),
          (w._round_index, bool(w._round_gap_timer and w._round_gap_timer.isActive())))
    check("等待期不进入第 2 轮", w._round_index == 0)
    QTest.qWait(150)
    check("150ms 时仍在等待（间隔生效）",
          w._round_index == 0 and w._round_gap_timer.isActive())
    QTest.qWait(260)
    elapsed = time.monotonic() - t_round1_end
    check("间隔后进入第 2 轮", w._round_index == 1 and w._waiting_for_response,
          (w._round_index, w._waiting_for_response))
    check("第 2 轮开始时间晚于间隔（>=0.25s）", elapsed >= 0.25, round(elapsed, 3))
    worker.frame_received.emit(bytes.fromhex("AABBCC"))
    QApplication.processEvents()
    try:
        drive(app, w, worker, "AA BB CC")
    except Exception:
        pass
    check("两轮跑完后收尾",
          (not w._testing) and len(w._run_history) == 2, len(w._run_history))
    close_widget(app, w)


# ------------------------------------------------------------------------------
# 4. 失败时停止（超时）
# ------------------------------------------------------------------------------
def test_stop_on_fail(app):
    w, worker, _ = make_widget()
    w.add_item("会超时", "AA BB CC")
    w._items[0]["timeout_ms"] = 50
    w.chk_stop_on_fail.setChecked(True)
    w.spin_rounds.setValue(3)
    w.spin_round_gap.setValue(0)
    w._on_start_test()
    for _ in range(60):
        app.processEvents()
        QTest.qWait(15)
        if not w._testing:
            break
    check("失败即停：只发 1 帧", len(worker.sent) == 1, len(worker.sent))
    check("只跑 1 轮（未继续）", not w._testing and len(w._run_history) == 1)
    check("历史结果为超时", w._run_history[0]["result"] == "超时",
          w._run_history[0]["result"])
    check("统计表 1 行（中止轮也记）", w.round_table.rowCount() == 1,
          w.round_table.rowCount())
    first_fail = w.round_table.item(0, 6).text()
    check("首个失败项点名", "会超时" in first_fail, first_fail)
    check("日志写明失败时停止", "[测试停止] 失败时停止已启用" in w.log_edit.toPlainText())
    close_widget(app, w)


# ------------------------------------------------------------------------------
# 5/6/7. 判决
# ------------------------------------------------------------------------------
def test_verdict_pass_and_fail(app):
    parser = ProtocolFrameParser()

    def provider(hexs):
        return parser.parse(bytes.fromhex(hexs))

    w, worker, _ = make_widget()
    w.set_parse_dict_provider(provider)
    w.add_item("相位识别", PHASE_FRAME)
    w._items[0]["verdict"] = user_verdict()
    w._items[0]["timeout_ms"] = 200
    w.chk_stop_on_fail.setChecked(False)
    w.spin_rounds.setValue(1)
    w._on_start_test()
    worker.frame_received.emit(bytes.fromhex(PHASE_FRAME.replace(" ", "")))
    QApplication.processEvents()
    check("12 条条件全过 → 通过", w._run_history
          and w._run_history[-1]["result"] == "通过", w._run_history)
    check("判决明细入历史", len(w._run_history[-1]["verdict_lines"]) == 12)
    log = w.log_edit.toPlainText()
    check("日志有判决结果通过", "判决结果 -> 通过" in log and "12 条（AND）" in log)
    close_widget(app, w)

    # 变异：第 2 组相序类型期望写错
    w, worker, _ = make_widget()
    w.set_parse_dict_provider(provider)
    w.add_item("相位识别", PHASE_FRAME)
    w._items[0]["verdict"] = user_verdict(bad=True)
    w._items[0]["timeout_ms"] = 200
    w.chk_stop_on_fail.setChecked(False)
    w._on_start_test()
    worker.frame_received.emit(bytes.fromhex(PHASE_FRAME.replace(" ", "")))
    QApplication.processEvents()
    check("改错一条期望 → 失败", w._run_history
          and w._run_history[-1]["result"] == "失败", w._run_history)
    log = w.log_edit.toPlainText()
    check("日志点名分组地址与字段",
          "000000000021 · 相序类型" in log, log[-500:])
    check("日志给出期望与实际", "期望 三相表ABC(正常相序)" in log and "实际" in log)
    check("日志有判决不通过", "判决结果 -> 不通过" in log)
    close_widget(app, w)

    # 无解析器 → 无法判定 = 失败
    w, worker, _ = make_widget()
    w._parse_dict_provider = None
    w.add_item("相位识别", PHASE_FRAME)
    w._items[0]["verdict"] = user_verdict()
    w._items[0]["timeout_ms"] = 200
    w.chk_stop_on_fail.setChecked(False)
    w._on_start_test()
    worker.frame_received.emit(bytes.fromhex(PHASE_FRAME.replace(" ", "")))
    QApplication.processEvents()
    check("无解析器 → 判失败（不冒充通过）",
          w._run_history and w._run_history[-1]["result"] == "失败",
          w._run_history)
    check("日志写明无法判定", "无法判定" in w.log_edit.toPlainText())
    close_widget(app, w)


def test_repeat_skips_after_fail(app):
    w, worker, _ = make_widget()
    w.add_item("不匹配", "AA BB CC")
    w._items[0]["repeat_count"] = 3
    w._items[0]["match_rule"] = "11 22 33"      # 应答不会匹配
    w._items[0]["timeout_ms"] = 50
    w.chk_stop_on_fail.setChecked(False)
    w.spin_rounds.setValue(1)
    w._on_start_test()
    # 先注入一个不匹配帧，再等超时
    QApplication.processEvents()
    worker.frame_received.emit(bytes.fromhex("DEADBEEF"))
    for _ in range(60):
        app.processEvents()
        QTest.qWait(15)
        if not w._testing:
            break
    check("重复中失败：只发 1 帧（不跑剩余 2 次）", len(worker.sent) == 1,
          len(worker.sent))
    check("该项本轮判失败", len(w._run_history) == 1
          and w._run_history[0]["result"] == "失败", w._run_history)
    check("日志写跳过剩余重复", "跳过剩余 2 次重复" in w.log_edit.toPlainText())
    close_widget(app, w)


# ------------------------------------------------------------------------------
# 9. 判决对话框
# ------------------------------------------------------------------------------
def test_single_and_stop(app):
    """单条测试仍记结果（不推进轮次）；停止按钮不进入下一轮。"""
    w, worker, _ = make_widget()
    w.add_item("单条", "AA BB CC")
    w._items[0]["timeout_ms"] = 200
    w.spin_rounds.setValue(3)
    w._on_send_single(0)
    check("单条测试进入等待", w._waiting_for_response and not w._testing)
    worker.frame_received.emit(bytes.fromhex("AABBCC"))
    QApplication.processEvents()
    check("单条测试结果=通过", w._items[0]["test_result"] == "通过",
          w._items[0]["test_result"])
    check("单条测试不推进轮次",
          w._round_index == 0 and len(w._round_stats) == 0)
    check("单条测试未进入顺序测试态", not w._testing)
    close_widget(app, w)

    w2, worker2, _ = make_widget()
    w2.add_item("回环", "AA BB CC")
    w2._items[0]["timeout_ms"] = 200
    w2.chk_stop_on_fail.setChecked(False)
    w2.spin_rounds.setValue(5)
    w2.spin_round_gap.setValue(100)
    w2._on_start_test()
    QApplication.processEvents()
    worker2.frame_received.emit(bytes.fromhex("AABBCC"))   # 第 1 轮结束 → 轮间等待
    QApplication.processEvents()
    check("轮间间隔期处于等待",
          w2._round_gap_timer is not None and w2._round_gap_timer.isActive())
    w2._on_stop_test()
    QTest.qWait(200)
    app.processEvents()
    check("停止后不再进入下一轮",
          w2._round_index == 0 and not w2._waiting_for_response)
    check("停止后按钮复位",
          w2.btn_start.isEnabled() and not w2.btn_stop.isEnabled())
    # 停止后再单条测试仍能记录结果（_stop_requested 已复位）
    w2._on_send_single(0)
    QApplication.processEvents()
    worker2.frame_received.emit(bytes.fromhex("AABBCC"))
    QApplication.processEvents()
    check("停止后单条测试仍记录结果", w2._items[0]["test_result"] == "通过",
          w2._items[0]["test_result"])
    close_widget(app, w2)


def test_verdict_dialog(app):
    dlg = tpmod.VerdictDialog(user_verdict())
    check("对话框载入 12 行", dlg.table.rowCount() == 12, dlg.table.rowCount())
    check("对话框默认 AND",
          dlg.logic_combo.currentIndex() == 0, dlg.logic_combo.currentText())
    conds = dlg._collect()
    check("_collect 读回条件", len(conds) == 12 and conds[0]["field"] == "相序类型"
          and conds[0]["expected"] == "三相表ABC(正常相序)", conds[0])

    # 加一行空条件 → 校验失败（QMessageBox.warning 打桩避免模态）
    warnings = []
    orig_warning = QMessageBox.warning
    QMessageBox.warning = staticmethod(lambda *a, **k: warnings.append(a))
    try:
        dlg._add_row()
        dlg._on_ok()
    finally:
        QMessageBox.warning = orig_warning
    check("空条件保存被拦", len(warnings) == 1 and dlg.result() != 1, len(warnings))

    dlg.table.removeRow(12)
    dlg.logic_combo.setCurrentIndex(1)
    dlg._on_ok()
    got = dlg.get_verdict()
    check("合法条件保存成功", dlg.result() == 1 and got is not None
          and got["logic"] == "any" and len(got["conditions"]) == 12, got)
    check("无条件 = 关闭判决", tpmod.VerdictDialog(None).get_verdict() is None)
    dlg.deleteLater()


# ------------------------------------------------------------------------------
# 10. Excel 轮次明细
# ------------------------------------------------------------------------------
def test_excel_rounds_sheet(app):
    from openpyxl import load_workbook
    from report.excel_reporter import ExcelReporter

    tmp = Path(tempfile.mkdtemp(prefix="tp_xlsx_"))
    history = [{"round": 1, "item_index": 1, "item_name": "相位识别", "attempt": 1,
                "result": "通过", "elapsed_ms": 12, "verdict_lines": ["✓ a"]},
               {"round": 2, "item_index": 1, "item_name": "相位识别", "attempt": 1,
                "result": "失败", "elapsed_ms": 20, "verdict_lines": ["✗ b"]}]
    items = [{"name": "相位识别", "test_result": "失败", "frame_hex": "AA", "match_rule": "AA"}]
    p1 = str(tmp / "with_rounds.xlsx")
    ExcelReporter().export(p1, items, test_log="log", round_history=history)
    wb = load_workbook(p1)
    check("有轮次历史 → 生成「轮次明细」", "轮次明细" in wb.sheetnames, wb.sheetnames)
    ws = wb["轮次明细"]
    check("轮次明细表头 + 2 行数据",
          ws.max_row == 3 and ws.cell(1, 1).value == "轮次"
          and ws.cell(2, 5).value == "通过" and ws.cell(3, 5).value == "失败",
          (ws.max_row, ws.cell(2, 5).value, ws.cell(3, 5).value))
    check("原 3 个 sheet 仍在",
          {"测试概要", "详细结果", "测试日志"} <= set(wb.sheetnames), wb.sheetnames)
    p2 = str(tmp / "no_rounds.xlsx")
    ExcelReporter().export(p2, items, test_log="log")
    wb2 = load_workbook(p2)
    check("无轮次历史 → 不生成该 sheet", "轮次明细" not in wb2.sheetnames, wb2.sheetnames)


def run_all():
    app = QApplication.instance() or QApplication([])
    for fn in [test_payload_compat, test_rounds_and_repeats, test_round_gap,
               test_stop_on_fail, test_verdict_pass_and_fail,
               test_repeat_skips_after_fail, test_single_and_stop,
               test_verdict_dialog, test_excel_rounds_sheet]:
        print(f"[{fn.__name__}]")
        try:
            fn(app)
        except Exception as exc:  # noqa: BLE001
            global FAIL
            FAIL += 1
            import traceback

            traceback.print_exc()
            print(f"  [ERR] {type(exc).__name__}: {exc}")
    print(f"\n结果: PASS={PASS} FAIL={FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    code = run_all()
    sys.stdout.flush()
    os._exit(code)
