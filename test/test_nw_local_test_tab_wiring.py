# -*- coding: utf-8 -*-
"""「南网协议测试」页在真实 MainWindow 里的接线回归（offscreen）。

覆盖：
  [1] 注册表能力：has_nw_local_test 只有协议 0；其它测试页能力位不变
  [2] tab 存在/标题/启动即隐藏/按协议显隐（仅 0 显示）
  [3] 懒加载：未点开前不构造；点开只建一次；注入共享串口、主题、单帧解析
  [4] 页面可读数据：37 条用例/分组树；cleanup 幂等且不关闭共享串口

运行: python test/test_nw_local_test_tab_wiring.py   （QT_QPA_PLATFORM=offscreen）
"""

import _path_setup  # noqa: E402,F401

import os  # noqa: E402
import shutil  # noqa: E402
import sys  # noqa: E402
from unittest.mock import patch  # noqa: E402

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

import app_paths  # noqa: E402

# 本环境的系统临时目录对 Python 子进程不可写（atomic_io 的 mkstemp 会卡住），
# 因此把 app_paths.data_path 重定向到工作区内临时目录（用完删除）。
ROOT = Path(__file__).resolve().parent.parent
_SANDBOX = ROOT / ".nw_local_test_wiring_tmp"
_SANDBOX.mkdir(exist_ok=True)


def _fake_data_path(name):
    return _SANDBOX / str(name)


patch.object(app_paths, "data_path", _fake_data_path).start()

for _name in ("warning", "information", "critical"):
    patch.object(QMessageBox, _name, lambda *a, **k: 0).start()

import protocol_registry as registry  # noqa: E402
import main_gui  # noqa: E402

patch.object(main_gui, "data_path", _fake_data_path).start()

FAILED = []
CHECKS = [0]


def check(name, cond, detail=""):
    CHECKS[0] += 1
    if cond:
        return True
    FAILED.append(f"{name}" + (f"\n    {detail}" if detail else ""))
    return False


def section(title):
    print()
    print(f"-- {title} " + "-" * max(0, 60 - len(title)))


def app():
    return QApplication.instance() or QApplication([])


def test_registry():
    section("[1] 注册表能力位")
    check("has_nw_local_test 只在协议0",
          [p.index for p in registry.all_protocols() if p.has_nw_local_test] == [0],
          str([p.index for p in registry.all_protocols() if p.has_nw_local_test]))
    check("protocols_with_nw_local_test()==(0,)", registry.protocols_with_nw_local_test() == (0,),
          str(registry.protocols_with_nw_local_test()))
    check("既有测试页能力位不变：test=8 / dlt645=6 / gdw=7",
          registry.protocols_with_test() == (8,)
          and registry.protocols_with_dlt645_test() == (6,)
          and registry.protocols_with_gdw_test() == (7,),
          f"{registry.protocols_with_test()} {registry.protocols_with_dlt645_test()} {registry.protocols_with_gdw_test()}")


def test_wiring():
    section("[2]-[4] MainWindow 接线")
    app_ = app()
    win = main_gui.MainWindow()
    try:
        win._on_protocol_changed(0)
        app_.processEvents()
        index = getattr(win, "_nw_local_test_tab_index", -1)
        check("tab 存在", index >= 0, str(index))
        check("标题为「南网协议测试」", win.tab_widget.tabText(index) == "南网协议测试",
              win.tab_widget.tabText(index))
        check("协议0 下可见", win.tab_widget.isTabVisible(index))
        win._on_protocol_changed(6)
        app_.processEvents()
        check("协议6 下隐藏（645 测试页仍显示）",
              not win.tab_widget.isTabVisible(index)
              and win.tab_widget.isTabVisible(win._dlt645_test_tab_index))
        win._on_protocol_changed(8)
        app_.processEvents()
        check("协议8 下隐藏（698 测试页仍显示）",
              not win.tab_widget.isTabVisible(index) and win.tab_widget.isTabVisible(win._test_tab_index))
        win._on_protocol_changed(7)
        app_.processEvents()
        check("协议7 下隐藏（国网测试页仍显示）",
              not win.tab_widget.isTabVisible(index) and win.tab_widget.isTabVisible(win._gdw_test_tab_index))
        win._on_protocol_changed(10)
        app_.processEvents()
        check("协议10 下隐藏", not win.tab_widget.isTabVisible(index))
        win._on_protocol_changed(0)
        app_.processEvents()
        check("切回协议0 显示", win.tab_widget.isTabVisible(index))

        check("未点开前不构造控件", not hasattr(win, "nw_local_test_tab"))
        win.tab_widget.setCurrentIndex(index)
        app_.processEvents()
        tab = getattr(win, "nw_local_test_tab", None)
        check("点开后惰性创建", tab is not None)
        check("只建一次", tab is not None and win._ensure_nw_local_test_tab() is tab)
        check("注入共享串口", tab is not None and tab._serial_worker is win.serial_worker,
              type(getattr(tab, "_serial_worker", None)).__name__)
        check("创建即按当前主题初始化（_dark 为 bool）", isinstance(getattr(tab, "_dark", None), bool))
        check("用例库已加载 37 条、分组树 7 项",
              tab is not None and tab._model.rowCount() == 37 and tab.group_tree.topLevelItemCount() == 7,
              f"{getattr(tab, '_model', None).rowCount() if tab else '-'}")
        check("未连接时运行按钮禁用", tab is not None and not tab.run_all_btn.isEnabled())
        check("报告版本注入主程序版本", tab is not None and tab._app_version == main_gui.APP_VERSION,
              getattr(tab, "_app_version", "?"))

        frame_hex = "68 0C 00 40 03 00 01 03 00 E8 2F 16"
        tab.frame_to_single_parse.emit(frame_hex)
        app_.processEvents()
        check("双击证据→单帧解析页拿到该帧", win.single_input.toPlainText() == frame_hex,
              win.single_input.toPlainText()[:60])
        check("并切到单帧解析页", win.tab_widget.currentIndex() == 0, str(win.tab_widget.currentIndex()))

        tab.restyle_for_theme(True)
        check("restyle_for_theme(dark) 可调用", tab._dark is True)
        tab.restyle_for_theme(False)
        check("restyle_for_theme(light) 可调用", tab._dark is False)

        check("协议切换安全停止入口存在", callable(getattr(tab, "on_protocol_hidden", None))
              and callable(getattr(tab, "stop_run", None)))
        opened_before = win.serial_worker.is_open()
        tab.cleanup()
        tab.cleanup()  # 幂等
        check("cleanup 幂等且不关闭共享串口", win.serial_worker.is_open() == opened_before)
        check("cleanup 后串口引用已摘除", tab._serial_worker is None)
    finally:
        win.close()
        app_.processEvents()


def main():
    tests = [("[1] 注册表", test_registry), ("[2]-[4] 接线", test_wiring)]
    for name, fn in tests:
        before = len(FAILED)
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            FAILED.append(f"{name} 抛异常：{type(exc).__name__}: {exc}\n{traceback.format_exc()}")
        print(("OK   " if len(FAILED) == before else "FAIL ") + name)
    print()
    if FAILED:
        print(f"失败 {len(FAILED)} 项 / 共 {CHECKS[0]} 项检查")
        for item in FAILED:
            print(" - " + item)
        shutil.rmtree(_SANDBOX, ignore_errors=True)
        return 1
    print(f"全部通过：{CHECKS[0]} 项检查")
    shutil.rmtree(_SANDBOX, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
