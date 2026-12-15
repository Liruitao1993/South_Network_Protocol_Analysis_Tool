# -*- coding: utf-8 -*-
"""「测试方案」页：测试日志浮动窗口 + 自动保存日志（1.26.39 用户口径）。

用户口径（2026-12-14）：
- 测试日志窗口可以**浮动拖动到主窗口（左右下），也能拖到主窗口外**；
- 支持**日志自动存储**，方便后续核查流程与测试结果。

本测试锁住：
1. `log_edit` 是**本体**搬进/搬出浮动窗口（同一控件、内容与滚动不丢），浮动窗是
   **无父的顶层窗口**（因此能拖到主窗口之外）；
2. 关闭浮动窗口 = 停靠回页面，不会销毁日志内容；
3. 自动保存与界面**逐行同源**（`_append_log_line` 是唯一写入点），文件头/文件尾齐全；
4. 关闭自动保存后不再写文件；`shutdown()` 幂等（浮动窗停靠 + 文件收尾）；
5. 主窗口退出链里真的调了 `test_plan_tab.shutdown()`；新增图标键存在。

运行: python test/test_test_plan_log_window.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

import _config_sandbox  # noqa: E402

SANDBOX = Path(_config_sandbox.install())

import gui_utils  # noqa: E402
import test_plan_widget as tp  # noqa: E402

PASS = 0
FAIL = 0


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  OK  {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}  {detail}")


def _new_widget(app):
    """建一个独立页面（临时方案文件，不碰真实配置）。"""
    path = Path(tempfile.mkdtemp(prefix="tp_log_")) / "test_plan.json"
    w = tp.TestPlanWidget(file_path=path)
    w.resize(1000, 700)
    w.show()
    for _ in range(2):
        app.processEvents()
    return w


def _file_body(path: str) -> list[str]:
    """日志文件正文（去掉 # 头的方案元信息行）。"""
    return [
        line
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    ]


# ----------------------------------------------------------------------
# 1. 自动保存
# ----------------------------------------------------------------------
def test_autosave_mirrors_ui(app):
    w = _new_widget(app)
    check("自动保存默认开启", w.chk_log_autosave.isChecked() and w._log_auto_save)

    w._log("第一步：设置主节点频段")
    w._append_parse_log("解析 <-", "协议：p\n  起始字符  0x68")
    app.processEvents()

    writer = w._log_writer
    check("写入后日志文件已打开", writer is not None and writer.is_open)
    if writer is None:
        return
    raw = Path(writer.path).read_text(encoding="utf-8")
    check("文件头含方案文件", "# 方案文件:" in raw, raw[:200])
    check("文件头含开始时间", "# 开始时间:" in raw, raw[:200])
    check("文件写在 <数据目录>/Output 下",
          Path(writer.path).parent.name == "Output", str(writer.path))
    check("文件名带 test_plan 前缀",
          Path(writer.path).name.startswith("test_plan_"), Path(writer.path).name)

    widget_lines = w.log_edit.toPlainText().splitlines()
    body = _file_body(writer.path)
    check("界面行数 == 文件正文行数", len(widget_lines) == len(body),
          (len(widget_lines), len(body)))
    check("逐行同源（界面每一行都在文件里）",
          all(a.strip() and a in b for a, b in zip(widget_lines, body)),
          list(zip(widget_lines, body))[:3])
    check("业务日志落盘", any("设置主节点频段" in line for line in body))
    check("解析块落盘", any("起始字符" in line for line in body))
    check("状态标签显示保存中", "自动保存中" in w.lbl_log_state.text(),
          w.lbl_log_state.text())

    # 关闭自动保存 → 文件尾 + 关闭
    path = writer.path
    w.chk_log_autosave.setChecked(False)
    app.processEvents()
    raw = Path(path).read_text(encoding="utf-8")
    check("关闭后有结束时间", "# 结束时间:" in raw, raw[-200:])
    check("关闭后有总行数", "# 共" in raw, raw[-200:])
    check("writer 已置空", w._log_writer is None)

    w._log("关闭后的日志不应落盘")
    check("关闭后不再写文件", "关闭后的日志不应落盘" not in Path(path).read_text(encoding="utf-8"))
    check("关闭后界面仍显示该行", "关闭后的日志不应落盘" in w.log_edit.toPlainText())
    w.shutdown()


def test_autosave_reopen_creates_second_file(app):
    w = _new_widget(app)
    w._log("第一段")
    first = w._log_writer.path if w._log_writer else ""
    w.chk_log_autosave.setChecked(False)
    app.processEvents()
    w.chk_log_autosave.setChecked(True)
    app.processEvents()
    w._log("第二段")
    app.processEvents()
    second = w._log_writer.path if w._log_writer else ""
    check("重新开启会新建文件", bool(first) and bool(second) and first != second,
          (first, second))
    check("第二个文件含「第二段」",
          "第二段" in Path(second).read_text(encoding="utf-8") if second else False)
    w.shutdown()


# ----------------------------------------------------------------------
# 2. 浮动 / 停靠
# ----------------------------------------------------------------------
def test_float_and_dock(app):
    w = _new_widget(app)
    w._log("浮动前的日志")
    app.processEvents()

    check("初始未浮动", w._float_log is None)
    check("初始按钮文字为「浮动」", w.btn_float_log.text() == "浮动", w.btn_float_log.text())

    w._on_toggle_float_log()
    app.processEvents()
    win = w._float_log
    check("点击后生成浮动窗口", win is not None)
    if win is None:
        return
    check("浮动窗口是顶层窗口（无父 → 可拖出主窗口）", win.parent() is None)
    check("日志面板已搬进浮动窗口（面板 = 工具条+搜索条+文本框）", w.log_panel.parent() is win)
    check("日志文本与搜索框随面板一起浮动（浮动后仍可搜索）",
          w.log_edit.window() is win and w.edit_log_search.window() is win)
    check("按钮文字变「停靠」", w.btn_float_log.text() == "停靠", w.btn_float_log.text())
    check("浮动后日志内容不丢", "浮动前的日志" in w.log_edit.toPlainText())

    # 模拟拖到主窗口之外（原位置之外仍可用）
    win.move(2000, 300)
    app.processEvents()
    check("可移动到主窗口外", win.pos().x() == 2000 and win.pos().y() == 300,
          (win.pos().x(), win.pos().y()))

    # 浮动期间继续写日志：控件与文件都继续
    before = w.log_edit.blockCount()
    w._log("浮动中的日志")
    app.processEvents()
    check("浮动中日志仍写入控件", w.log_edit.blockCount() > before)
    if w._log_writer is not None:
        check("浮动中日志仍落盘",
              "浮动中的日志" in Path(w._log_writer.path).read_text(encoding="utf-8"))

    # 主题切换（深色）不应因浮动而崩
    w.restyle_for_theme(True)
    w.restyle_for_theme(False)
    check("浮动期间切主题不崩", True)

    # 关闭浮动窗口 = 停靠回来
    win.close()
    app.processEvents()
    check("停靠后不再持有浮动窗口", w._float_log is None)
    check("日志控件回到页面（父对象变化）", w.log_edit.parent() is not win)
    check("停靠后内容仍在", "浮动前的日志" in w.log_edit.toPlainText()
          and "浮动中的日志" in w.log_edit.toPlainText())
    check("按钮文字回「浮动」", w.btn_float_log.text() == "浮动", w.btn_float_log.text())

    # 再点一次仍能浮动（复用不残留）
    w._on_toggle_float_log()
    app.processEvents()
    check("可再次浮动", w._float_log is not None)
    w._on_toggle_float_log()   # 已浮动 → 走 close() → 停靠
    app.processEvents()
    check("再次停靠成功", w._float_log is None)
    w.shutdown()


def test_shutdown_while_floating(app):
    w = _new_widget(app)
    w._log("关机前的日志")
    w._on_toggle_float_log()
    app.processEvents()
    path = w._log_writer.path if w._log_writer else ""
    w.shutdown()
    app.processEvents()
    check("shutdown 会停靠浮动窗口", w._float_log is None)
    check("shutdown 关闭日志文件", w._log_writer is None)
    if path:
        raw = Path(path).read_text(encoding="utf-8")
        check("shutdown 写了文件尾", "# 结束时间:" in raw, raw[-120:])
        check("shutdown 后内容完整", "关机前的日志" in raw)
    # 幂等
    w.shutdown()
    check("shutdown 幂等", w._log_writer is None and w._float_log is None)


# ----------------------------------------------------------------------
# 3. 接线与图标
# ----------------------------------------------------------------------
def test_new_log_file_button(app):
    """一键新建日志：立刻生成新文件（按时间命名），旧文件保留并写尾。"""
    w = _new_widget(app)
    w._log("旧日志内容")
    app.processEvents()
    old_path = w._log_writer.path if w._log_writer else ""
    check("先有旧文件", bool(old_path), old_path)
    old_name = Path(old_path).name if old_path else ""

    w._on_new_log_file()
    app.processEvents()
    new_path = w._log_writer.path if w._log_writer else ""
    check("点一次就切到新文件", bool(new_path) and new_path != old_path,
          (old_path, new_path))
    check("新文件已立刻生成", Path(new_path).exists() if new_path else False)
    check("新文件按时间命名（test_plan_<日期>_<时分秒>.log）",
          bool(new_path) and Path(new_path).name.startswith("test_plan_"), new_path)
    check("状态标签显示新文件名",
          Path(new_path).name in w.lbl_log_state.text() if new_path else False,
          w.lbl_log_state.text())

    # 旧文件保留且写尾（结束时间）
    if old_path:
        old_raw = Path(old_path).read_text(encoding="utf-8")
        check("旧文件保留且写尾", "# 结束时间:" in old_raw and "旧日志内容" in old_raw,
              old_raw[-160:])
    # 新文件有文件头 + 「已新建」行；旧内容不再追加到新文件
    if new_path:
        new_raw = Path(new_path).read_text(encoding="utf-8")
        check("新文件有文件头", "# 开始时间:" in new_raw, new_raw[:160])
        check("新文件记录「已新建日志文件」", "已新建日志文件" in new_raw)
        check("旧内容不重复写进新文件", "旧日志内容" not in new_raw)

    # 关掉自动保存后再点：视为开启，并立刻建文件
    w.chk_log_autosave.setChecked(False)
    app.processEvents()
    check("关掉自动保存后 writer 为空", w._log_writer is None)
    w._on_new_log_file()
    app.processEvents()
    third = w._log_writer.path if w._log_writer else ""
    check("未开自动保存时点它=开启并建文件", bool(third) and Path(third).exists(), third)
    check("勾选框被同步为选中", w.chk_log_autosave.isChecked())

    # 同一秒连点两次：两个不同文件（不覆盖）
    before = w._log_writer.path if w._log_writer else ""
    w._on_new_log_file()
    after = w._log_writer.path if w._log_writer else ""
    check("连点两次仍另起新文件（同名不覆盖）", bool(before) and bool(after) and before != after,
          (Path(before).name if before else "", Path(after).name if after else ""))
    check("旧的两个文件都还在",
          all(Path(p).exists() for p in (old_path, third) if p))
    check("工具栏有「新建日志」按钮", hasattr(w, "btn_new_log"))
    w.shutdown()


def test_wiring_and_icons():
    root = Path(__file__).resolve().parent.parent
    gui_src = (root / "main_gui.py").read_text(encoding="utf-8")
    # 只在 `_shutdown_threads` 函数体内找：CHANGELOG 文本里也会出现同名调用串，
    # 直接 find() 会命中 CHANGELOG（曾误判一次）
    body_start = gui_src.find("    def _shutdown_threads(self):")
    body_end = gui_src.find("\n    def ", body_start + 10)
    body = gui_src[body_start:body_end] if body_start >= 0 else ""
    check("主窗口退出链调用 test_plan_tab.shutdown()",
          "test_plan_tab.shutdown()" in body)

    for key in ("float", "dock", "folder"):
        check(f"图标键 {key} 已登记", key in gui_utils._STANDARD_ICON_MAP)

    src = (root / "test_plan_widget.py").read_text(encoding="utf-8")
    check("日志写入只有一个入口（_append_log_line）",
          src.count("self.log_edit.appendPlainText(") == 1,
          src.count("self.log_edit.appendPlainText("))
    check("浮动窗口类存在", "class FloatingLogWindow(" in src)


def main():
    app = QApplication.instance() or QApplication([])
    for fn in (
        test_autosave_mirrors_ui,
        test_autosave_reopen_creates_second_file,
        test_float_and_dock,
        test_shutdown_while_floating,
        test_new_log_file_button,
    ):
        print(f"\n[{fn.__name__}]")
        fn(app)
    print("\n[test_wiring_and_icons]")
    test_wiring_and_icons()
    print(f"\n{'=' * 50}\n{PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
