# -*- coding: utf-8 -*-
"""测试方案 · 用例页运行控制迁移 + 流程图单步运行回归。

覆盖：
1. 启动/停止/测试次数/轮间间隔/收发时解析/失败时停止等运行控制位于用例列表页，
   而不是步骤编辑页；
2. 用例「执行」勾选写回 enabled 并落盘；
3. 勾选多个用例启动测试：按列表顺序依次执行各自测试次数；
4. 取消勾选后只跑勾选用例；
5. 流程图普通步骤单步运行：只跑该步，不推进下一步；
6. 流程图条件节点单步运行：仅判定并输出日志，不实际跳转；
7. 流程画布具备运行信号/F5 与单步运行按钮。

运行: python test/test_test_plan_run_controls.py
"""

from __future__ import annotations

import json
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
    path = Path(tempfile.mkdtemp(prefix="tp_runctl_")) / "test_plan.json"
    w = tp.TestPlanWidget(file_path=path)
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    w.show()
    chk = getattr(w, "chk_log_autosave", None)
    if chk is not None:
        chk.setChecked(False)
    worker = FakeWorker()
    w.set_serial_worker(worker)
    w.chk_stop_on_fail.setChecked(False)
    QApplication.processEvents()
    return w, worker, path


def drive(app, w, worker, frame_hex=FRAME, max_steps=800):
    data = bytes.fromhex(frame_hex.replace(" ", ""))
    for _ in range(max_steps):
        app.processEvents()
        if not w._testing:
            return
        if w._waiting_for_response:
            worker.frame_received.emit(data)
            continue
        QTest.qWait(5)


def close_widget(app, w):
    w.shutdown()
    w.close()
    w.deleteLater()
    app.processEvents()


def test_controls_on_case_page(app):
    w, _worker, path = make_widget()
    try:
        for name in ("btn_start", "btn_stop", "spin_rounds", "spin_round_gap",
                     "chk_parse_traffic", "chk_stop_on_fail", "lbl_round_status",
                     "lbl_bg_status", "btn_clear_bg", "btn_clear_results",
                     "btn_export_report"):
            widget = getattr(w, name, None)
            check(f"运行控件 {name} 位于用例列表页",
                  widget is not None and w.case_list_page.isAncestorOf(widget),
                  name)
        check("运行控件不在步骤编辑页",
              not w.editor_page.isAncestorOf(w.btn_start)
              and not w.editor_page.isAncestorOf(w.spin_rounds)
              and not w.editor_page.isAncestorOf(w.chk_parse_traffic))
        # 步骤编辑页仍保留编辑按钮
        for name in ("btn_add", "btn_del", "btn_up", "btn_down", "btn_edit_item"):
            check(f"编辑页保留 {name}", w.editor_page.isAncestorOf(getattr(w, name)))
        check("流程图有单步运行按钮",
              hasattr(w, "btn_run_flow_step")
              and w.editor_page.isAncestorOf(w.btn_run_flow_step))
        check("流程画布提供 run_requested 信号",
              hasattr(w.flow_view, "run_requested"))
        check("用例页可见共享测试日志面板（底部常驻）",
              hasattr(w, "log_group")
              and w.isAncestorOf(w.log_group)
              and not w.editor_page.isAncestorOf(w.log_group),
              None if not hasattr(w, "log_group") else w.log_group.parent())
        check("测试日志文本框在用例页同样可访问",
              w.isAncestorOf(w.log_edit) and hasattr(w, "log_edit"))

        # 按钮高度统一（曾因 sm/默认混用出现 20px 与 28px 高低不齐）
        btn_names = (
            "btn_new_case", "btn_open_case", "btn_rename_case", "btn_dup_case",
            "btn_del_case", "btn_import_case", "btn_export_case",
            "btn_start", "btn_stop", "btn_case_all", "btn_case_none",
            "btn_clear_bg", "btn_clear_results", "btn_export_report",
            "btn_run_flow_step", "btn_flow_tidy",
        )
        heights = {n: getattr(w, n).height() for n in btn_names}
        check("用例页所有按钮高度统一且不低于 28px",
              len(set(heights.values())) == 1 and next(iter(heights.values())) >= 28,
              heights)
        check("新建/删除用例不再使用小号 sm 样式",
              w.btn_new_case.property("btnSize") is None
              and w.btn_del_case.property("btnSize") is None)
        w.restyle_for_theme(True)
        QApplication.processEvents()
        heights2 = {n: getattr(w, n).height() for n in btn_names}
        check("切深色主题后按钮高度仍统一",
              len(set(heights2.values())) == 1 and next(iter(heights2.values())) >= 28,
              heights2)
        w.restyle_for_theme(False)
        QApplication.processEvents()

        # 勾选写回 enabled 并落盘
        w.case_table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
        QApplication.processEvents()
        check("取消勾选写回 enabled=False", w._cases[0]["enabled"] is False,
              w._cases[0].get("enabled"))
        w._auto_save()
        saved = json.loads(path.read_text(encoding="utf-8"))
        check("勾选状态落盘", saved["cases"][0].get("enabled") is False,
              saved["cases"][0].get("enabled"))
        w._set_all_cases_enabled(True)
        check("全选恢复 enabled=True", w._cases[0]["enabled"] is True)
    finally:
        close_widget(app, w)


def test_multi_case_checked_run(app):
    w, worker, _path = make_widget()
    try:
        # 默认用例：步骤 A，测试次数 2
        w.add_item("步骤A", FRAME)
        w._items[0]["timeout_ms"] = 200
        w.spin_rounds.setValue(2)
        # 新建用例 2：步骤 B，测试次数 1
        w._on_new_case()
        QApplication.processEvents()
        w.add_item("步骤B", FRAME)
        w._items[0]["timeout_ms"] = 200
        w.spin_rounds.setValue(1)
        QApplication.processEvents()
        w._back_to_case_list()
        QApplication.processEvents()
        check("两个用例默认都勾选",
              w.case_table.item(0, 0).checkState() == Qt.CheckState.Checked
              and w.case_table.item(1, 0).checkState() == Qt.CheckState.Checked)
        check("用例测试次数列正确",
              [w.case_table.item(r, 4).text() for r in range(2)] == ["2", "1"],
              [w.case_table.item(r, 4).text() for r in range(2)])

        w._on_start_test()
        drive(app, w, worker, FRAME)
        names = [h["item_name"] for h in w._run_history]
        check("勾选两个用例依次执行各自次数",
              names == ["步骤A", "步骤A", "步骤B"], names)
        log = w.log_edit.toPlainText()
        check("日志写明多用例执行顺序",
              "将依次执行 2 个勾选用例" in log and "[用例 1/2]" in log
              and "[用例 2/2]" in log, log[-600:])
        check("多用例轮次统计累计 3 轮", w.round_table.rowCount() == 3,
              w.round_table.rowCount())
        check("测试完成后队列清空", not w._testing and w._run_queue == [])

        # 只勾选用例 2：应只跑步骤B 1 次
        w._run_history = []
        w.case_table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
        w.case_table.item(1, 0).setCheckState(Qt.CheckState.Checked)
        QApplication.processEvents()
        w._on_start_test()
        drive(app, w, worker, FRAME)
        names2 = [h["item_name"] for h in w._run_history]
        check("取消勾选后只跑勾选用例", names2 == ["步骤B"], names2)
    finally:
        close_widget(app, w)


def test_flow_single_run(app):
    w, worker, _path = make_widget()
    try:
        w.add_item("第一步", FRAME)
        w._items[0]["timeout_ms"] = 200
        w.add_item("第二步", FRAME)
        w._items[1]["timeout_ms"] = 200
        QApplication.processEvents()
        w._switch_view("flow")
        QApplication.processEvents()
        check("流程图节点数 2", len(w.flow_view.flow_scene.nodes) == 2)

        # 单步运行第 1 步：只跑第 1 步，不推进第 2 步
        w._on_flow_run(0)
        check("单步运行进入等待应答", w._waiting_for_response and not w._testing)
        worker.frame_received.emit(bytes.fromhex(FRAME.replace(" ", "")))
        QApplication.processEvents()
        check("单步第 1 步结果=通过", w._items[0]["test_result"] == "通过",
              w._items[0]["test_result"])
        check("单步运行不推进第 2 步",
              w._items[1]["test_result"] == "未测"
              and w._items[1]["status"] == "待测",
              (w._items[1]["test_result"], w._items[1]["status"]))
        check("单步运行不进入顺序测试态", w._testing is False)

        # 条件节点单步运行：仅判定并写日志，不跳转
        cond = tp.coerce_item({
            "name": "判断", "flow_type": "condition", "step_id": "c_single",
            "cond_mode": "result", "cond_result": "pass",
            "true_target": "s_first", "false_target": "__end__",
        })
        w._items.append(cond)
        w._items[0]["step_id"] = "s_first"
        w._refresh_table()
        w._switch_view("flow")
        QApplication.processEvents()
        w._last_step_result = "通过"
        before_idx = w._current_test_index
        w._on_flow_run(2)
        QApplication.processEvents()
        log = w.log_edit.toPlainText()
        check("条件节点单步日志含 [单步][条件分支]",
              "[单步][条件分支]" in log and "满足" in log, log[-400:])
        check("条件节点单步注明仅判定不跳转", "不跳转" in log)
        check("条件节点单步状态=已测试",
              cond["status"] == "已测试" and cond["test_result"] == "通过")
        check("条件节点单步不改变当前项索引", w._current_test_index == before_idx,
              (before_idx, w._current_test_index))

        # 流程画布选中节点 + F5 也能触发单步运行（可运行信号存在）
        check("流程画布支持选中节点查询", hasattr(w.flow_view, "selected_step_index"))
        w.flow_view.select_step(0)
        check("选中节点索引正确", w.flow_view.selected_step_index() == 0,
              w.flow_view.selected_step_index())

        # 直接点击节点右上角「▶ 发送帧」按钮单步运行，无需先选节点再点工具栏按钮
        w._waiting_for_response = False
        w.flow_view.centerOn(w.flow_view.flow_scene.nodes[1])
        QApplication.processEvents()
        node = w.flow_view.flow_scene.nodes[1]
        badge_scene_pos = node.mapToScene(node.badge_rect().center())
        view_pos = w.flow_view.mapFromScene(badge_scene_pos)
        QTest.mouseClick(
            w.flow_view.viewport(), Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier, view_pos,
        )
        QApplication.processEvents()
        check("点击节点右上角▶按钮直接进入单步运行", w._waiting_for_response is True,
              (node.step_index, view_pos.x(), view_pos.y(), w._waiting_for_response))
        if w._waiting_for_response:
            worker.frame_received.emit(bytes.fromhex(FRAME.replace(" ", "")))
            QApplication.processEvents()
    finally:
        close_widget(app, w)


def run_all():
    app = QApplication.instance() or QApplication([])
    failures = 0
    for fn in (test_controls_on_case_page, test_multi_case_checked_run,
               test_flow_single_run):
        print(f"[{fn.__name__}]")
        try:
            fn(app)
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
