# -*- coding: utf-8 -*-
"""测试方案 · 条件分支 / 循环跳转节点回归。

覆盖：
1. 流程字段 coerce / 落盘往返；
2. 节点类型归类与摘要、流程对话框字段读取；
3. 条件分支：满足分支跳过中间步骤；不满足分支跳到结束本轮；
4. 循环跳转：固定次数循环体执行 N 次；条件循环到上限后退出；
5. 应答报文解析字段条件（注入 parse_dict_provider）；
6. 防死循环：控制跳转超上限自动中止；
7. 表格与流程图对流程节点的展示。

运行: python test/test_test_plan_flow_control.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Qt, Signal  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import _config_sandbox  # noqa: E402

_config_sandbox.install()

import test_plan_widget as tp  # noqa: E402
import test_plan_flow_view as fv  # noqa: E402
from test_plan_flow_dialogs import FlowControlDialog  # noqa: E402

PASS = 0
FAIL = 0
FRAME = "AA BB CC"


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f"  -- {detail}" if detail else ""))


class FakeWorker(QObject):
    frame_received = Signal(bytes)
    log_message = Signal(str)

    def __init__(self):
        super().__init__()
        self._open = True
        self.sent = []

    def is_open(self):
        return self._open

    def is_connected(self):
        return self._open

    def send_hex_string(self, text):
        self.sent.append(str(text).replace(" ", "").upper())


def make_widget():
    path = Path(tempfile.mkdtemp(prefix="tp_flow_")) / "test_plan.json"
    w = tp.TestPlanWidget(file_path=path)
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    w.show()
    chk = getattr(w, "chk_log_autosave", None)
    if chk is not None:
        chk.setChecked(False)
    worker = FakeWorker()
    w.set_serial_worker(worker)
    w.chk_stop_on_fail.setChecked(False)
    w.spin_rounds.setValue(1)
    w.spin_round_gap.setValue(0)
    QApplication.processEvents()
    return w, worker, path


def drive(app, w, worker, frame_hex=FRAME, max_steps=600):
    data = bytes.fromhex(frame_hex.replace(" ", "")) if frame_hex else b""
    for _ in range(max_steps):
        app.processEvents()
        if not w._testing:
            return
        if w._waiting_for_response:
            if frame_hex:
                worker.frame_received.emit(data)
            else:
                QTest.qWait(10)
            continue
        if w._round_gap_timer is not None and w._round_gap_timer.isActive():
            QTest.qWait(10)
            continue
        QTest.qWait(5)


def close_widget(app, w):
    w.shutdown()
    w.close()
    w.deleteLater()
    app.processEvents()


def _add_step(w, item):
    w._items.append(tp.coerce_item(item))
    w._refresh_table()
    return w._items[-1]


def test_model_and_dialog():
    cond = tp.coerce_item({
        "name": "分支", "flow_type": "condition", "step_id": "c1",
        "cond_mode": "parse", "condition": {
            "logic": "all",
            "conditions": [{"field": "字段A", "op": "等于", "expected": "01"}],
        },
        "true_target": "s2", "false_target": "__end__",
    })
    check("coerce 保留 step_id", cond["step_id"] == "c1")
    check("coerce 识别 flow_type", cond["flow_type"] == "condition")
    check("coerce 规范化 condition",
          cond["condition"] and cond["condition"]["conditions"][0]["op"] == "eq")
    data = tp.item_to_dict(cond)
    back = tp.coerce_item(data)
    check("流程字段落盘往返",
          back["cond_mode"] == "parse" and back["true_target"] == "s2"
          and back["false_target"] == "__end__"
          and back["condition"]["conditions"][0]["expected"] == "01")
    loop = tp.coerce_item({
        "name": "循环", "flow_type": "loop", "loop_mode": "count",
        "loop_count": 99999, "loop_start": "s1", "loop_max": 0,
    })
    check("循环次数夹紧 1..999", loop["loop_count"] == 999, loop["loop_count"])
    check("最大迭代夹紧 1..9999", loop["loop_max"] == 1, loop["loop_max"])
    check("旧条目自动生成 step_id", bool(tp.coerce_item({})["step_id"]))

    check("step_kind 条件分支", fv.step_kind(cond) == "condition")
    check("step_kind 循环跳转", fv.step_kind(loop) == "loop")
    steps = [
        {"step_id": "s1", "name": "发送", "frame_hex": "AA BB"},
        {"step_id": "s2", "name": "处理", "frame_hex": "CC DD"},
    ]
    _label, sub, foot = fv.node_summary(cond, steps)
    check("条件摘要含字段条件", "应答条件" in sub, sub)
    check("条件摘要含分支目标", "第 2 步" in foot and "结束本轮" in foot, foot)
    loop["loop_start"] = "s1"
    _label, sub, foot = fv.node_summary(loop, steps)
    check("循环摘要含固定次数", "999" in sub, sub)
    check("循环摘要含跳回目标", "第 1 步" in foot, foot)

    dlg = FlowControlDialog(
        item={"name": "分支", "flow_type": "condition", "step_id": "c1",
              "true_target": "s2", "false_target": "__end__"},
        steps=steps, flow_type="condition",
    )
    check("条件对话框回填真分支目标", dlg.true_combo.currentData() == "s2",
          dlg.true_combo.currentData())
    check("条件对话框回填假分支目标", dlg.false_combo.currentData() == "__end__",
          dlg.false_combo.currentData())
    dlg.name_edit.setText("判定分支")
    dlg._on_ok()
    res = dlg.get_result()
    check("条件对话框确定返回完整字段",
          res is not None and res["flow_type"] == "condition"
          and res["true_target"] == "s2" and res["false_target"] == "__end__",
          res)
    dlg2 = FlowControlDialog(
        item={"name": "循环", "flow_type": "loop", "step_id": "L",
              "loop_mode": "count", "loop_count": 4, "loop_start": "s1"},
        steps=steps + [{"step_id": "L", "name": "循环", "flow_type": "loop"}],
        flow_type="loop",
    )
    check("循环对话框回填目标与次数",
          dlg2.loop_start_combo.currentData() == "s1"
          and dlg2.loop_count_spin.value() == 4)
    dlg2._on_ok()
    res2 = dlg2.get_result()
    check("循环对话框确定返回完整字段",
          res2 is not None and res2["flow_type"] == "loop"
          and res2["loop_count"] == 4 and res2["loop_start"] == "s1", res2)
    dlg.deleteLater()
    dlg2.deleteLater()


def test_condition_true_skips_decoy(app):
    w, worker, _ = make_widget()
    try:
        w.add_item("ping", FRAME)
        w._items[0]["timeout_ms"] = 200
        cond = tp.coerce_item({
            "name": "判断上一步", "flow_type": "condition", "step_id": "cond1",
            "cond_mode": "result", "cond_result": "pass",
            "true_target": "okstep", "false_target": "failstep",
        })
        w._items.append(cond)
        _add_step(w, {"name": "失败步骤", "frame_hex": "11 22", "step_id": "failstep",
                      "match_rule": "11 22", "timeout_ms": 50})
        _add_step(w, {"name": "通过步骤", "frame_hex": FRAME, "step_id": "okstep"})
        w._refresh_table()
        QApplication.processEvents()
        w._on_start_test()
        drive(app, w, worker, FRAME)
        names = [h["item_name"] for h in w._run_history]
        check("条件满足分支：执行 ping + 通过步骤（跳过失败步骤）",
              names == ["ping", "通过步骤"], names)
        check("条件分支节点不计入执行历史",
              all(h["item_name"] not in ("判断上一步",) for h in w._run_history))
        log = w.log_edit.toPlainText()
        check("日志含 [条件分支] 跳转说明", "[条件分支]" in log and "条件满足" in log)
        check("条件节点状态=已测试", cond["status"] == "已测试" and cond["test_result"] == "通过")
        close_widget(app, w)
    except Exception:
        close_widget(app, w)
        raise


def test_condition_false_ends_round(app):
    w, worker, _ = make_widget()
    try:
        w.add_item("ping", FRAME)
        w._items[0]["timeout_ms"] = 30
        w._items.append(tp.coerce_item({
            "name": "失败就结束", "flow_type": "condition", "step_id": "cond2",
            "cond_mode": "result", "cond_result": "pass",
            "true_target": "decoy", "false_target": "__end__",
        }))
        _add_step(w, {"name": "不应执行", "frame_hex": FRAME, "step_id": "decoy"})
        w._refresh_table()
        QApplication.processEvents()
        w._on_start_test()
        drive(app, w, worker, None)  # 不注入应答，ping 超时 → 条件不满足 → 结束本轮
        names = [h["item_name"] for h in w._run_history]
        check("条件不满足跳到结束本轮：只执行 ping",
              names == ["ping"], names)
        check("ping 超时结果记录", w._run_history[0]["result"] == "超时",
              w._run_history[0]["result"])
        check("日志含 条件不满足", "条件不满足" in w.log_edit.toPlainText())
        check("超时不触发失败停止时正常收尾", not w._testing)
        close_widget(app, w)
    except Exception:
        close_widget(app, w)
        raise


def test_loop_count(app):
    w, worker, _ = make_widget()
    try:
        w.add_item("循环体", FRAME)
        w._items[0]["timeout_ms"] = 200
        w._items[0]["step_id"] = "body1"
        w._items.append(tp.coerce_item({
            "name": "循环3次", "flow_type": "loop", "step_id": "loop1",
            "loop_mode": "count", "loop_count": 3, "loop_start": "body1",
        }))
        w._refresh_table()
        QApplication.processEvents()
        w._on_start_test()
        drive(app, w, worker, FRAME)
        names = [h["item_name"] for h in w._run_history]
        check("固定 3 次循环：循环体执行 3 次",
              names == ["循环体", "循环体", "循环体"], names)
        check("循环节点不写入执行历史", len(w._run_history) == 3, len(w._run_history))
        log = w.log_edit.toPlainText()
        check("日志含 [循环] 与跳回说明",
              "[循环]" in log and "跳回" in log and "固定次数" in log)
        check("循环结束后正常收尾", not w._testing and w.round_table.rowCount() == 1,
              w.round_table.rowCount())
        close_widget(app, w)
    except Exception:
        close_widget(app, w)
        raise


def test_loop_condition_max(app):
    w, worker, _ = make_widget()
    try:
        w.add_item("循环体", FRAME)
        w._items[0]["timeout_ms"] = 200
        w._items[0]["step_id"] = "body2"
        w._items.append(tp.coerce_item({
            "name": "条件循环", "flow_type": "loop", "step_id": "loop2",
            "loop_mode": "condition", "cond_mode": "result", "cond_result": "pass",
            "loop_max": 3, "loop_start": "body2",
        }))
        w._refresh_table()
        QApplication.processEvents()
        w._on_start_test()
        drive(app, w, worker, FRAME)
        names = [h["item_name"] for h in w._run_history]
        check("条件循环达到上限 3 次后退出",
              names == ["循环体", "循环体", "循环体"], names)
        log = w.log_edit.toPlainText()
        check("日志写明达到最大循环次数", "已达最大循环次数 3" in log, log[-500:])
        check("条件循环正常收尾", not w._testing)
        close_widget(app, w)
    except Exception:
        close_widget(app, w)
        raise


def test_condition_parse_provider(app):
    w, worker, _ = make_widget()
    try:
        calls = []

        def provider(hexs):
            calls.append(hexs)
            return {"字段A": {"原始值": "01", "解析值": "01"}}

        w.set_parse_dict_provider(provider)
        w.add_item("查询", FRAME)
        w._items[0]["timeout_ms"] = 200
        w._items.append(tp.coerce_item({
            "name": "应答字段判断", "flow_type": "condition", "step_id": "condp",
            "cond_mode": "parse",
            "condition": {"logic": "all", "conditions": [
                {"field": "字段A", "op": "eq", "expected": "01"}]},
            "true_target": "thenstep", "false_target": "__end__",
        }))
        _add_step(w, {"name": "不应执行", "frame_hex": FRAME, "step_id": "decoyp"})
        _add_step(w, {"name": "字段命中分支", "frame_hex": FRAME, "step_id": "thenstep"})
        w._refresh_table()
        QApplication.processEvents()
        w._on_start_test()
        drive(app, w, worker, FRAME)
        names = [h["item_name"] for h in w._run_history]
        check("应答字段条件满足 → 进入真分支",
              names == ["查询", "字段命中分支"], names)
        check("条件求值调用了 parse_dict_provider", len(calls) >= 1, len(calls))
        log = w.log_edit.toPlainText()
        check("日志含应答条件满足", "应答条件" in log and "满足" in log)
        close_widget(app, w)
    except Exception:
        close_widget(app, w)
        raise


def test_guard_against_infinite_loop(app):
    w, worker, _ = make_widget()
    old_limit = tp.FLOW_MAX_TRANSITIONS
    tp.FLOW_MAX_TRANSITIONS = 15
    try:
        w.add_item("ping", FRAME)
        w._items[0]["timeout_ms"] = 200
        w._items.append(tp.coerce_item({
            "name": "死循环", "flow_type": "condition", "step_id": "selfcond",
            "cond_mode": "result", "cond_result": "pass",
            "true_target": "selfcond", "false_target": "",
        }))
        w._refresh_table()
        QApplication.processEvents()
        w._on_start_test()
        drive(app, w, worker, FRAME)
        log = w.log_edit.toPlainText()
        check("死循环触发跳转上限保护并收尾",
              (not w._testing) and "跳转次数超过上限 15" in log, log[-300:])
        check("死循环保护后节点结果=失败", w._items[1]["test_result"] == "失败",
              w._items[1]["test_result"])
        close_widget(app, w)
    finally:
        tp.FLOW_MAX_TRANSITIONS = old_limit


def test_ui_display(app):
    w, _worker, path = make_widget()
    try:
        w.add_item("步骤1", FRAME)
        _add_step(w, {"name": "条件节点", "flow_type": "condition", "step_id": "u1",
                      "true_target": "", "false_target": "__end__"})
        _add_step(w, {"name": "循环节点", "flow_type": "loop", "step_id": "u2",
                      "loop_mode": "count", "loop_count": 2, "loop_start": "u1"})
        w._refresh_table()
        w._switch_view("flow")
        QApplication.processEvents()
        check("流程面板含条件分支与循环跳转拖拽项",
              any(k == "condition" for k, _l, _t in fv.STEP_PALETTE_ITEMS)
              and any(k == "loop" for k, _l, _t in fv.STEP_PALETTE_ITEMS))
        check("流程图节点数=3", len(w.flow_view.flow_scene.nodes) == 3)
        check("条件节点类型渲染",
              fv.step_kind(w.flow_view.flow_scene.nodes[1]._item) == "condition")
        check("循环节点类型渲染",
              fv.step_kind(w.flow_view.flow_scene.nodes[2]._item) == "loop")
        w._switch_view("table")
        QApplication.processEvents()
        check("表格条件行显示 [条件分支]",
              "[条件分支]" in w.table.item(1, 2).text(), w.table.item(1, 2).text())
        check("表格循环行显示 [循环跳转]",
              "[循环跳转]" in w.table.item(2, 2).text(), w.table.item(2, 2).text())
        btn1 = w.table.cellWidget(1, 3)
        btn2 = w.table.cellWidget(2, 3)
        check("表格条件行按钮文字=条件", btn1 is not None and btn1.text() == "条件")
        check("表格循环行按钮文字=循环", btn2 is not None and btn2.text() == "循环")
        check("流程行第 8 列无匹配模式下拉框",
              w.table.cellWidget(1, 8) is None and w.table.cellWidget(2, 8) is None)
        # 触发流程画布实际绘制（含条件分支线/循环回跳线），确认不抛异常
        w._switch_view("flow")
        QApplication.processEvents()
        pix = w.flow_view.grab()
        check("流程图节点/分支连线可正常绘制", not pix.isNull() and pix.width() > 0,
              (pix.width(), pix.height()))
        w._switch_view("table")
        QApplication.processEvents()

        # 持久化往返
        w._auto_save()
        w2 = tp.TestPlanWidget(file_path=path)
        w2.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        w2.show()
        chk = getattr(w2, "chk_log_autosave", None)
        if chk is not None:
            chk.setChecked(False)
        QApplication.processEvents()
        try:
            check("重开后流程节点保留",
                  len(w2._items) == 3
                  and w2._items[1]["flow_type"] == "condition"
                  and w2._items[2]["flow_type"] == "loop"
                  and w2._items[2]["loop_count"] == 2)
        finally:
            close_widget(app, w2)
        close_widget(app, w)
    except Exception:
        close_widget(app, w)
        raise


def run_all():
    app = QApplication.instance() or QApplication([])
    failures = 0
    tests = [
        (test_model_and_dialog, False),
        (test_condition_true_skips_decoy, True),
        (test_condition_false_ends_round, True),
        (test_loop_count, True),
        (test_loop_condition_max, True),
        (test_condition_parse_provider, True),
        (test_guard_against_infinite_loop, True),
        (test_ui_display, True),
    ]
    for fn, needs_app in tests:
        print(f"[{fn.__name__}]")
        try:
            fn(app) if needs_app else fn()
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"ERR   {fn.__name__}: {type(exc).__name__}: {exc}")
            import traceback

            traceback.print_exc()
    print(f"\n结果: PASS={PASS} FAIL={FAIL}")
    return 1 if (FAIL or failures) else 0


if __name__ == "__main__":
    code = run_all()
    sys.stdout.flush()
    os._exit(code)
