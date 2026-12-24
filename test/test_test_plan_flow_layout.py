# -*- coding: utf-8 -*-
"""测试方案 · 流程图画布多列布局 / 自由拖拽位置 / 插入步骤回归。

覆盖：
1. 节点坐标字段 coerce 与落盘往返；
2. 默认规律排列自动选择列数（6 步 → 2 列，按列自上而下）；
3. 布局下拉切换 3 列立即重排且持久化坐标；
4. 拖拽节点只改显示位置、不改 _items 执行顺序，并写回坐标；
5. 自由位置重开控件后恢复；「整齐排列」重排；
6. 插入步骤：在指定位置插入普通步骤 / 流程控制节点 / 拖到节点上插入入口；
7. 表格/流程右键与拖放插入信号存在。

运行: python test/test_test_plan_flow_layout.py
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

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import _config_sandbox  # noqa: E402

_config_sandbox.install()

import test_plan_widget as tp  # noqa: E402
import test_plan_flow_view as fv  # noqa: E402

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


class FakeDlg:
    def __init__(self, result):
        self._result = result

    def get_result(self):
        return self._result


def make_widget(path=None):
    path = path or (Path(tempfile.mkdtemp(prefix="tp_layout_")) / "test_plan.json")
    w = tp.TestPlanWidget(file_path=path)
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    w.show()
    chk = getattr(w, "chk_log_autosave", None)
    if chk is not None:
        chk.setChecked(False)
    QApplication.processEvents()
    return w, path


def close_widget(app, w):
    w.shutdown()
    w.close()
    w.deleteLater()
    app.processEvents()


def _add_steps(w, names):
    for name in names:
        w.add_item(name, FRAME)
    w._refresh_table()
    QApplication.processEvents()


def test_model_coords():
    item = tp.coerce_item({"name": "A", "flow_x": 120, "flow_y": 240.5})
    check("coerce 保留 flow_x/flow_y", item["flow_x"] == 120.0 and item["flow_y"] == 240.5)
    check("无坐标默认 None", tp.coerce_item({"name": "B"})["flow_x"] is None)
    check("非法坐标回落 None",
          tp.coerce_item({"name": "C", "flow_x": "abc"})["flow_x"] is None)
    d = tp.item_to_dict(item)
    back = tp.coerce_item(d)
    check("坐标落盘往返", back["flow_x"] == 120.0 and back["flow_y"] == 240.5)
    check("自动列数规则",
          fv.auto_columns_for_count(3) == 1
          and fv.auto_columns_for_count(6) == 2
          and fv.auto_columns_for_count(12) == 3)


def test_default_multicolumn_and_switch(app):
    w, _path = make_widget()
    try:
        _add_steps(w, [f"步骤{i + 1}" for i in range(6)])
        w._switch_view("flow")
        QApplication.processEvents()
        nodes = w.flow_view.flow_scene.nodes
        check("6 个步骤生成 6 个节点", len(nodes) == 6, len(nodes))
        xs = [round(n.pos().x()) for n in nodes]
        ys = [round(n.pos().y()) for n in nodes]
        check("默认自动 2 列（前 3 步同列）",
              xs[0] == xs[1] == xs[2] and xs[3] == xs[4] == xs[5],
              xs)
        check("第二列在第一列右侧", xs[3] > xs[0], (xs[0], xs[3]))
        check("同列按步骤顺序自上而下", ys[0] < ys[1] < ys[2], ys)
        check("布局下拉包含自动/1/2/3/4 列",
              w.flow_layout_combo.count() == 5
              and w.flow_layout_combo.itemData(0) == 0,
              w.flow_layout_combo.count())

        # 切换为 3 列
        idx3 = w.flow_layout_combo.findData(3)
        w.flow_layout_combo.setCurrentIndex(idx3)
        QTest.qWait(20)
        QApplication.processEvents()
        nodes = w.flow_view.flow_scene.nodes
        xs3 = [round(n.pos().x()) for n in nodes]
        check("切到 3 列后均匀分为 3 列", len(set(xs3)) == 3, xs3)
        check("3 列布局每列 2 步（0/1 同列）", xs3[0] == xs3[1], xs3)
        check("切布局后坐标写回步骤并落盘",
              all(it.get("flow_x") is not None for it in w._items),
              [it.get("flow_x") for it in w._items])
    finally:
        close_widget(app, w)


def test_drag_position_persist(app):
    w, path = make_widget()
    try:
        _add_steps(w, ["步骤1", "步骤2", "步骤3"])
        w._switch_view("flow")
        QApplication.processEvents()
        names_before = [it["name"] for it in w._items]
        node = w.flow_view.flow_scene.nodes[0]
        node.setPos(424, 264)
        w.flow_view.flow_scene.commit_positions()
        QTest.qWait(30)
        QApplication.processEvents()
        check("拖拽只改显示位置，不改变执行顺序",
              [it["name"] for it in w._items] == names_before)
        check("拖拽位置写回步骤坐标",
              w._items[0]["flow_x"] == 424 and w._items[0]["flow_y"] == 264,
              (w._items[0]["flow_x"], w._items[0]["flow_y"]))
        check("拖拽后节点位置已吸附网格对齐",
              round(w.flow_view.flow_scene.nodes[0].pos().x()) == 424)
        w._auto_save()
        saved = json.loads(path.read_text(encoding="utf-8"))
        check("自由坐标已落盘",
              saved["cases"][0]["steps"][0]["flow_x"] == 424
              and saved["cases"][0]["steps"][0]["flow_y"] == 264)

        # 重开控件恢复自由位置
        w2, _p2 = make_widget(path)
        try:
            w2._open_case(0)
            QApplication.processEvents()
            w2._switch_view("flow")
            QApplication.processEvents()
            n2 = w2.flow_view.flow_scene.nodes[0]
            check("重开后恢复自由摆放位置",
                  round(n2.pos().x()) == 424 and round(n2.pos().y()) == 264,
                  (n2.pos().x(), n2.pos().y()))
        finally:
            close_widget(app, w2)

        # 整齐排列恢复规律位置
        w._on_flow_tidy()
        QTest.qWait(30)
        QApplication.processEvents()
        n0 = w.flow_view.flow_scene.nodes[0]
        check("整齐排列回到默认网格位置",
              round(n0.pos().x()) == fv.CANVAS_LEFT
              and round(n0.pos().y()) == fv.CANVAS_TOP,
              (n0.pos().x(), n0.pos().y()))
    finally:
        close_widget(app, w)


def test_insert_steps(app):
    w, _path = make_widget()
    try:
        _add_steps(w, ["A", "B", "C"])
        check("编辑页有插入步骤按钮", hasattr(w, "btn_insert_item"))
        check("流程画布提供插入信号",
              hasattr(w.flow_view, "insert_requested")
              and hasattr(w.flow_view, "insert_step_requested"))

        # 在索引 1 插入普通步骤
        w._apply_item_dialog_result(
            FakeDlg({"name": "插入步骤", "frame_hex": FRAME, "match_rule": FRAME,
                     "match_mode": "HEX", "timeout_ms": 2000,
                     "send_enabled": True, "match_enabled": True}),
            None, insert_at=1,
        )
        QApplication.processEvents()
        check("普通步骤插入到指定位置",
              [it["name"] for it in w._items] == ["A", "插入步骤", "B", "C"],
              [it["name"] for it in w._items])

        # 在开头插入条件分支节点
        w._apply_flow_dialog_result(
            FakeDlg({"name": "分支", "flow_type": "condition", "step_id": "ins_cond",
                     "cond_mode": "result", "cond_result": "pass",
                     "true_target": "", "false_target": "__end__"}),
            None, insert_at=0,
        )
        QApplication.processEvents()
        check("流程节点插入到指定位置",
              w._items[0]["name"] == "分支"
              and w._items[0]["flow_type"] == "condition"
              and len(w._items) == 5,
              ([it["name"] for it in w._items], len(w._items)))
        check("插入不会复用已有步骤 ID",
              len({it["step_id"] for it in w._items}) == len(w._items),
              [it["step_id"] for it in w._items])

        # 拖到节点上插入入口：调用后打开测试项对话框
        w._on_flow_insert_after(0)
        QApplication.processEvents()
        dlg = getattr(w, "_item_dialog", None)
        check("流程右键插入打开测试项对话框", dlg is not None)
        if dlg is not None:
            dlg.close()
            dlg.deleteLater()
            QApplication.processEvents()
    finally:
        close_widget(app, w)


def run_all():
    app = QApplication.instance() or QApplication([])
    failures = 0
    for fn, needs_app in ((test_model_coords, False),
                          (test_default_multicolumn_and_switch, True),
                          (test_drag_position_persist, True),
                          (test_insert_steps, True)):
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
