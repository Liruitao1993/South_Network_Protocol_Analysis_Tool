# -*- coding: utf-8 -*-
"""「测试方案」用例列表 + 表格/流程图双视图回归。

覆盖：
1. 数据模型：case 往返、多用例 payload（保留 v2 顶层兼容字段）、旧 v2/数组包成默认用例；
2. 用例列表页：初始显示用例列表，新建用例后进入编辑页，返回列表后列表行数正确；
3. 表格/流程图双视图：切换不丢数据，流程图节点数与步骤数一致；
4. 流程图拖拽重排：order_changed 后 _items 顺序同步，表格同步；
5. 流程图删除步骤；
6. 多用例持久化往返（重开控件恢复用例数与当前用例步骤）；
7. 步骤类型归类 step_kind。

运行: python test/test_test_plan_cases_flow.py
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
from PySide6.QtWidgets import QApplication  # noqa: E402

import _config_sandbox  # noqa: E402

_config_sandbox.install()

import test_plan_widget as tp  # noqa: E402
import test_plan_flow_view as fv  # noqa: E402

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


def _new_widget(path):
    w = tp.TestPlanWidget(file_path=path)
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    w.show()
    chk = getattr(w, "chk_log_autosave", None)
    if chk is not None:
        chk.setChecked(False)
    QApplication.processEvents()
    return w


def test_payload_cases():
    c1 = tp.coerce_case({"name": "用例A", "steps": [
        {"name": "发帧", "frame_hex": "68 0E 16"},
        {"name": "等待", "send_enabled": False, "match_enabled": False},
    ], "round_count": 2, "round_gap_ms": 100})
    c2 = tp.coerce_case({"name": "用例B", "steps": [{"name": "脚本", "script_kind": "python", "script": "log(1)"}]})
    payload = tp.cases_to_payload([c1, c2], c2["id"])
    check("多用例 payload 顶层 version 仍为 2", payload.get("version") == 2, payload.get("version"))
    check("多用例 payload 含 cases 列表", len(payload.get("cases", [])) == 2)
    check("顶层 items = 当前用例步骤", payload["items"][0]["name"] == "脚本")
    cases, active = tp.cases_from_payload(payload)
    check("多用例往返用例数", len(cases) == 2)
    check("多用例往返 active id", active == c2["id"])
    check("多用例往返步骤保留", cases[0]["steps"][0]["name"] == "发帧" and cases[0]["round_count"] == 2)

    legacy = {"version": 2, "round_count": 3, "round_gap_ms": 0,
              "items": [{"name": "旧步骤", "frame_hex": "68 16"}]}
    cases2, active2 = tp.cases_from_payload(legacy)
    check("旧 v2 自动包成 1 个默认用例",
          len(cases2) == 1 and cases2[0]["name"] == "默认测试用例"
          and cases2[0]["steps"][0]["name"] == "旧步骤" and cases2[0]["round_count"] == 3)
    check("旧 v2 active 有效", active2 == cases2[0]["id"])
    cases3, _ = tp.cases_from_payload([{"name": "旧数组", "frame_hex": "01 02"}])
    check("旧数组包成 1 个默认用例", len(cases3) == 1 and cases3[0]["steps"][0]["name"] == "旧数组")

    check("step_kind 发送帧", fv.step_kind({"send_enabled": True, "match_enabled": True}) == "send")
    check("step_kind 纯等待", fv.step_kind({"send_enabled": False, "match_enabled": False}) == "wait")
    check("step_kind 后台监听", fv.step_kind({"persistent": True}) == "listen")
    check("step_kind Lua", fv.step_kind({"is_lua_script": True}) == "lua")
    check("step_kind Python", fv.step_kind({"script_kind": "python"}) == "python")
    check("节点摘要生成", fv.node_summary({"name": "x", "frame_hex": "68 16"})[0] == "发送帧")


def test_ui_flow():
    path = Path(tempfile.mkdtemp(prefix="tp_cases_")) / "test_plan.json"
    w = _new_widget(path)
    try:
        check("初始停在用例列表页", w.stack.currentWidget() is w.case_list_page)
        check("用例列表初始 1 个用例", w.case_table.rowCount() == 1, w.case_table.rowCount())
        check("用例表列数 6（含执行勾选）", w.case_table.columnCount() == 6)
        check("用例默认勾选执行",
              w.case_table.item(0, 0).checkState() == Qt.CheckState.Checked)

        # 新建用例 → 自动进入编辑页
        before_cases = len(w._cases)
        w._on_new_case()
        QApplication.processEvents()
        check("新建用例后用例数 +1", len(w._cases) == before_cases + 1)
        check("新建后进入编辑页", w.stack.currentWidget() is w.editor_page)
        check("新建用例名进入标题", "测试用例" in w.lbl_case_title.text(), w.lbl_case_title.text())

        # 添加步骤
        w.add_item("步骤一", "68 0E 00 00 16")
        w.add_item("步骤二", "68 0E 00 01 16")
        w.add_item("步骤三", "68 0E 00 02 16")
        QApplication.processEvents()
        check("编辑页表格 3 行", w.table.rowCount() == 3, w.table.rowCount())

        # 流程图视图
        w._switch_view("flow")
        QApplication.processEvents()
        check("切到流程图视图", w.view_stack.currentIndex() == 1)
        check("流程图节点数=步骤数", len(w.flow_view.flow_scene.nodes) == 3,
              len(w.flow_view.flow_scene.nodes))
        w._switch_view("table")
        QApplication.processEvents()
        check("切回表格视图", w.view_stack.currentIndex() == 0)

        # 流程图拖拽重排（把第 3 个节点拖到最上面）
        w._on_flow_reorder([2, 0, 1])
        QApplication.processEvents()
        names = [it["name"] for it in w._items]
        check("重排后 _items 顺序", names == ["步骤三", "步骤一", "步骤二"], names)
        check("重排后表格同步", w.table.item(0, 1).text() == "步骤三", w.table.item(0, 1).text())
        check("重排后流程图同步", w.flow_view.flow_scene.nodes[0]._item["name"] == "步骤三")

        # 删除步骤（流程图）
        w._on_flow_delete(1)
        QApplication.processEvents()
        check("流程图删除后剩 2 步", len(w._items) == 2 and w.table.rowCount() == 2)

        # 返回用例列表
        w._back_to_case_list()
        QApplication.processEvents()
        check("返回用例列表页", w.stack.currentWidget() is w.case_list_page)
        check("用例列表行数与用例数一致", w.case_table.rowCount() == len(w._cases))
        current_row = w.case_table.rowCount() - 1
        check("当前用例步骤数显示 2",
              w.case_table.item(current_row, 3).text() == "2",
              w.case_table.item(current_row, 3).text())

        # 复制用例（直接操作当前最后一个用例）
        w.case_table.selectRow(current_row)
        w._on_duplicate_case()
        QApplication.processEvents()
        check("复制用例后用例数 +1", len(w._cases) == before_cases + 2)
        dup = w._cases[current_row + 1]
        check("副本名字含「副本」", "副本" in dup["name"], dup["name"])
        check("副本步骤深拷贝", len(dup["steps"]) == 2 and dup["steps"] is not w._cases[current_row]["steps"])
        dup["steps"][0]["name"] = "改副本"
        check("改副本不影响原用例",
              w._cases[current_row]["steps"][0]["name"] != "改副本")

        # 持久化（当前 active 仍为新建的那个用例）
        w._auto_save()
        data = json.loads(path.read_text(encoding="utf-8"))
        check("落盘 version=2 兼容", data.get("version") == 2)
        check("落盘含 cases", len(data.get("cases", [])) == len(w._cases))
        saved_name = w._active_case()["name"]
        saved_steps = [s["name"] for s in w._items]

        w2 = _new_widget(path)
        try:
            check("重开加载全部用例", len(w2._cases) == len(w._cases), len(w2._cases))
            check("重开恢复当前用例", w2._active_case()["name"] == saved_name,
                  w2._active_case()["name"])
            check("重开恢复当前用例步骤", [s["name"] for s in w2._items] == saved_steps)
            check("重开用例列表行数一致", w2.case_table.rowCount() == len(w2._cases))
        finally:
            w2.shutdown()
            w2.close()
            w2.deleteLater()
            QApplication.processEvents()
    finally:
        w.shutdown()
        w.close()
        w.deleteLater()
        QApplication.processEvents()


def run_all():
    app = QApplication.instance() or QApplication([])
    failures = 0
    for fn in (test_payload_cases, test_ui_flow):
        try:
            if fn is test_payload_cases:
                fn()
            else:
                fn()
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
