"""测试方案日志窗口：自动滚动开关 + 搜索（用户口径 2026-12-15）。

覆盖：
- 纯逻辑：log_search_hits（不区分/区分大小写、不重叠、上限、空值）、clamp_search_index、
  load/save_log_ui_state（缺失/坏 JSON/类型过滤/原子写）
- offscreen UI：自动滚动开/关行为、偏好持久化、搜索计数/高亮/上一处下一处环回、
  大小写开关、Esc/Enter/Shift+Enter、搜索期间新增日志、浮动后搜索仍可用
"""

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, ".")
sys.path.insert(0, "test")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _path_setup  # noqa: E402,F401
import _config_sandbox  # noqa: E402,F401

_config_sandbox.install()

from PySide6.QtWidgets import QApplication  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402

import test_plan_widget as T  # noqa: E402

APP = None
PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"[OK] {name}")
    else:
        FAIL += 1
        print(f"[NG] {name}  {detail}")


def check_eq(name, got, want):
    check(name, got == want, f"got={got!r} want={want!r}")


def new_widget(app, tmpdir):
    w = T.TestPlanWidget(
        file_path=Path(tmpdir) / "test_plan.json",
        log_ui_path=Path(tmpdir) / "test_plan_log_ui.json",
    )
    w.resize(980, 640)
    w.show()
    app.processEvents()
    return w


# ----------------------------------------------------------------------
# 1. 纯逻辑
# ----------------------------------------------------------------------
def test_pure_helpers():
    hits = T.log_search_hits("Alpha beta ALPHA", "alpha")
    check_eq("默认不区分大小写：2 处命中", [h[0] for h in hits], [0, 11])
    hits = T.log_search_hits("Alpha beta ALPHA", "alpha", case_sensitive=True)
    check_eq("区分大小写：无全小写 alpha", hits, [])
    hits = T.log_search_hits("Alpha beta ALPHA", "ALPHA", case_sensitive=True)
    check_eq("区分大小写：仅大写 ALPHA", hits, [(11, 16)])
    hits = T.log_search_hits("Alpha beta ALPHA", "Alpha", case_sensitive=True)
    check_eq("区分大小写：仅首词 Alpha", hits, [(0, 5)])
    check_eq("空 needle → 空", T.log_search_hits("abc", ""), [])
    check_eq("空文本 → 空", T.log_search_hits("", "a"), [])
    check_eq("不重叠命中", len(T.log_search_hits("aaaa", "aa")), 2)
    check_eq("中文命中", T.log_search_hits("第1轮 超时；第2轮 超时", "超时"),
             [(4, 6), (11, 13)])

    many = T.log_search_hits("a" * 5000, "a")
    check_eq("命中上限", len(many), T.LOG_SEARCH_MAX_HITS)

    check_eq("clamp 负值环回", T.clamp_search_index(-1, 3), 2)
    check_eq("clamp 越界环回", T.clamp_search_index(4, 3), 1)
    check_eq("clamp total=0", T.clamp_search_index(5, 0), 0)

    tmp = Path(tempfile.mkdtemp())
    p = tmp / "log_ui.json"
    check_eq("缺失文件 → {}", T.load_log_ui_state(p), {})
    T.save_log_ui_state({"autoscroll": False, "search_case": True}, p)
    check("原子写落盘", p.exists())
    check_eq("往返一致", T.load_log_ui_state(p), {"autoscroll": False, "search_case": True})
    p.write_text("{bad json", encoding="utf-8")
    check_eq("坏 JSON → {}", T.load_log_ui_state(p), {})
    p.write_text(json.dumps({"autoscroll": "no", "search_case": 1}), encoding="utf-8")
    check_eq("类型不对的字段被丢弃", T.load_log_ui_state(p), {})


# ----------------------------------------------------------------------
# 2. 自动滚动 + 持久化
# ----------------------------------------------------------------------
def test_autoscroll(app):
    tmp = tempfile.mkdtemp()
    w = new_widget(app, tmp)
    try:
        check("自动滚动默认开启", w.chk_log_autoscroll.isChecked() and w._log_autoscroll is True)
        for i in range(240):
            w._append_log_line(f"第 {i} 行日志内容")
        app.processEvents()
        sb = w.log_edit.verticalScrollBar()
        check("长日志可滚动", sb.maximum() > 0, sb.maximum())
        check_eq("开启自动滚动：停在最底部", sb.value(), sb.maximum())

        w.chk_log_autoscroll.setChecked(False)
        app.processEvents()
        check("取消勾选 → _log_autoscroll=False", w._log_autoscroll is False)
        sb.setValue(0)
        before = sb.maximum()
        for i in range(20):
            w._append_log_line(f"关滚动后第 {i} 行")
        app.processEvents()
        check("关滚动：视图不被抢走", sb.value() == 0, sb.value())
        check("关滚动：内容仍继续追加", sb.maximum() > before, (before, sb.maximum()))

        w.chk_log_autoscroll.setChecked(True)
        app.processEvents()
        check_eq("重新勾选：立刻回到底部", sb.value(), sb.maximum())

        # 偏好落盘：同一路径新建 widget 后仍是「关」
        w.chk_log_autoscroll.setChecked(False)
        w.shutdown()
        w2 = new_widget(app, tmp)
        try:
            check("偏好持久化：重开仍是关",
                  w2.chk_log_autoscroll.isChecked() is False and w2._log_autoscroll is False)
        finally:
            w2.shutdown()
    finally:
        w.shutdown()


# ----------------------------------------------------------------------
# 3. 搜索
# ----------------------------------------------------------------------
def test_search(app):
    tmp = tempfile.mkdtemp()
    w = new_widget(app, tmp)
    try:
        w.log_edit.clear()
        w._append_log_line("Alpha beta")
        w._append_log_line("gamma ALPHA")
        w._append_log_line("no hit here")
        app.processEvents()

        w.edit_log_search.setText("alpha")
        app.processEvents()
        check_eq("搜索命中 2 处", len(w._log_search_hits), 2)
        check_eq("计数标签 1/2", w.lbl_log_search_count.text(), "1/2")
        check_eq("高亮条数 = 命中数", len(w.log_edit.extraSelections()), 2)
        check_eq("当前命中被选中", w.log_edit.textCursor().selectedText().lower(), "alpha")

        w._on_log_search_next()
        app.processEvents()
        check_eq("下一处 → 2/2", w.lbl_log_search_count.text(), "2/2")
        w._on_log_search_next()
        app.processEvents()
        check_eq("末处再下一处 → 环回 1/2", w.lbl_log_search_count.text(), "1/2")
        w._on_log_search_prev()
        app.processEvents()
        check_eq("上一处 → 环回 2/2", w.lbl_log_search_count.text(), "2/2")

        # Enter / Shift+Enter
        w._log_search_index = 0
        QTest.keyClick(w.edit_log_search, Qt.Key.Key_Return)
        app.processEvents()
        check_eq("Enter = 下一处", w.lbl_log_search_count.text(), "2/2")
        QTest.keyClick(w.edit_log_search, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        app.processEvents()
        check_eq("Shift+Enter = 上一处", w.lbl_log_search_count.text(), "1/2")

        # 全部命中高亮（当前命中颜色不同）
        sels = w._log_search_selections
        check_eq("全部命中都有高亮", len(sels), 2)
        cur_colors = [s.format.background().color().getRgb()[:3] for s in sels]
        check("当前命中与其它命中颜色不同（橙色 vs 黄色）",
              cur_colors[0] != cur_colors[1], f"{cur_colors}")

        # 焦点在日志文本里：F3 / Shift+F3 上下切换
        w.log_edit.setFocus()
        app.processEvents()
        QTest.keyClick(w.log_edit, Qt.Key.Key_F3)
        app.processEvents()
        check_eq("日志区 F3 = 下一处", w.lbl_log_search_count.text(), "2/2")
        check_eq("F3 后当前命中仍 2 处高亮都在", len(w.log_edit.extraSelections()), 2)
        QTest.keyClick(w.log_edit, Qt.Key.Key_F3, Qt.KeyboardModifier.ShiftModifier)
        app.processEvents()
        check_eq("日志区 Shift+F3 = 上一处", w.lbl_log_search_count.text(), "1/2")

        # Ctrl+G / Ctrl+Shift+G
        QTest.keyClick(w.log_edit, Qt.Key.Key_G, Qt.KeyboardModifier.ControlModifier)
        app.processEvents()
        check_eq("Ctrl+G = 下一处", w.lbl_log_search_count.text(), "2/2")
        QTest.keyClick(w.log_edit, Qt.Key.Key_G,
                       Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        app.processEvents()
        check_eq("Ctrl+Shift+G = 上一处", w.lbl_log_search_count.text(), "1/2")

        # Alt+↓ / Alt+↑ 不抢普通方向键滚动
        QTest.keyClick(w.log_edit, Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)
        app.processEvents()
        check_eq("Alt+↓ = 下一处", w.lbl_log_search_count.text(), "2/2")
        QTest.keyClick(w.log_edit, Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier)
        app.processEvents()
        check_eq("Alt+↑ = 上一处", w.lbl_log_search_count.text(), "1/2")

        # 搜索框内 ↑ / ↓ 切换命中
        w.edit_log_search.setFocus()
        app.processEvents()
        QTest.keyClick(w.edit_log_search, Qt.Key.Key_Down)
        app.processEvents()
        check_eq("搜索框 ↓ = 下一处", w.lbl_log_search_count.text(), "2/2")
        QTest.keyClick(w.edit_log_search, Qt.Key.Key_Up)
        app.processEvents()
        check_eq("搜索框 ↑ = 上一处", w.lbl_log_search_count.text(), "1/2")
        QTest.keyClick(w.edit_log_search, Qt.Key.Key_F3)
        app.processEvents()
        check_eq("搜索框 F3 = 下一处", w.lbl_log_search_count.text(), "2/2")
        QTest.keyClick(w.edit_log_search, Qt.Key.Key_F3, Qt.KeyboardModifier.ShiftModifier)
        app.processEvents()
        check_eq("搜索框 Shift+F3 = 上一处", w.lbl_log_search_count.text(), "1/2")

        # 大小写
        w.edit_log_search.setText("Alpha")
        app.processEvents()
        check_eq("默认不区分大小写：2 处", len(w._log_search_hits), 2)
        w.chk_log_search_case.setChecked(True)
        app.processEvents()
        check_eq("区分大小写：仅 1 处", len(w._log_search_hits), 1)
        check_eq("大小写命中计数", w.lbl_log_search_count.text(), "1/1")
        w.chk_log_search_case.setChecked(False)
        app.processEvents()

        # 无匹配
        w.edit_log_search.setText("zzz-not-exist")
        app.processEvents()
        check_eq("无匹配文案", w.lbl_log_search_count.text(), "无匹配")
        check_eq("无匹配时无高亮", len(w.log_edit.extraSelections()), 0)

        # 搜索期间新增日志 → 命中数增加，且不打断当前命中
        w.edit_log_search.setText("alpha")
        app.processEvents()
        w._append_log_line("another ALPHA arrives")
        app.processEvents()
        check_eq("新增日志后命中数更新为 3", len(w._log_search_hits), 3)
        check_eq("计数同步 3", w.lbl_log_search_count.text().split("/")[1], "3")

        # Esc 清空
        w.edit_log_search.setFocus()
        QTest.keyClick(w.edit_log_search, Qt.Key.Key_Escape)
        app.processEvents()
        check_eq("Esc 清空搜索框", w.edit_log_search.text(), "")
        check_eq("Esc 清除高亮", len(w.log_edit.extraSelections()), 0)
        check_eq("Esc 清空计数", w.lbl_log_search_count.text(), "")

        # 浮动后搜索仍可用（面板整体搬走）
        w.edit_log_search.setText("alpha")
        app.processEvents()
        w._on_toggle_float_log()
        app.processEvents()
        win = w._float_log
        check("浮动窗口已打开", win is not None)
        if win is not None:
            check("搜索框随面板进浮动窗口", w.edit_log_search.window() is win)
            check_eq("浮动后命中仍在", len(w._log_search_hits), 3)
            w._on_log_search_next()
            app.processEvents()
            check("浮动后仍能跳转命中", w.lbl_log_search_count.text().startswith("2/"), 
                  w.lbl_log_search_count.text())
            # 浮动窗口内焦点在日志文本框：F3 / Shift+F3 同样生效
            w.log_edit.setFocus()
            app.processEvents()
            QTest.keyClick(w.log_edit, Qt.Key.Key_F3)
            app.processEvents()
            check("浮动后 F3 仍能切换命中",
                  w.lbl_log_search_count.text().startswith("3/"), 
                  w.lbl_log_search_count.text())
            QTest.keyClick(w.log_edit, Qt.Key.Key_F3, Qt.KeyboardModifier.ShiftModifier)
            app.processEvents()
            check("浮动后 Shift+F3 仍能切换命中",
                  w.lbl_log_search_count.text().startswith("2/"),
                  w.lbl_log_search_count.text())
            win.close()
            app.processEvents()
            check("关闭浮动窗口即停靠", w._float_log is None)
            check("停靠后搜索框回到页面", w.edit_log_search.window() is w.window())
    finally:
        w.shutdown()


def main():
    global APP
    APP = QApplication.instance() or QApplication([])
    test_pure_helpers()
    test_autoscroll(APP)
    test_search(APP)
    print(f"结果: PASS={PASS} FAIL={FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)
