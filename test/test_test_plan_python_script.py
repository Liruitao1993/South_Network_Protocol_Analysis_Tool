# -*- coding: utf-8 -*-
"""测试方案「Python 脚本」测试项 offscreen 端到端测试（假串口，无硬件）。

覆盖：
  1. 数据模型 script_kind 兼容（旧 is_lua_script / 落盘 / _derive_nature）
  2. 编辑对话框：Python脚本 性质、Python 高亮器、模板下拉、_on_ok 输出 script_kind
  3. 2 轮 × 重复 3 = 脚本执行 6 次（共享变量计数）、日志前缀、轮次统计 2 行
  4. PASS / IGNORE / FAIL 三态映射与后续项继续；失败时停止只跑 1 项
  5. 真实相位帧：parse + parse_rows + 模板脚本 → 通过
  6. item.timeout_ms 到点打断阻塞脚本，接着跑下一项
  7. 停止按钮打断脚本；Lua 项仍「每轮 1 次」（不回归）
"""

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402
from PySide6.QtGui import QTextCursor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

import _config_sandbox  # noqa: E402

_config_sandbox.install()

import test_plan_widget as tpmod  # noqa: E402
from protocol_parser import ProtocolFrameParser  # noqa: E402

PASS = 0
FAIL = 0
APP = None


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


class _Signal:
    def __init__(self):
        self._cbs = []

    def connect(self, cb, *_args, **_kwargs):
        self._cbs.append(cb)

    def emit(self, *args):
        for cb in list(self._cbs):
            cb(*args)


class FakeWorker:
    """假 SerialWorker：同时驱动 frame_received（普通项）与 raw_data_received（脚本）。"""

    def __init__(self):
        self.frame_received = _Signal()
        self.raw_data_received = _Signal()
        self.log_message = _Signal()
        self.sent_hex = []
        self.sent_bytes = []

    def is_open(self):
        return True

    def is_connected(self):
        return True

    def send_hex_string(self, text):
        self.sent_hex.append(str(text).replace(" ", "").upper())
        return True

    def send_frame(self, data):
        self.sent_bytes.append(bytes(data))
        return True

    def push_frame(self, hex_text):
        raw = bytes.fromhex(hex_text.replace(" ", ""))
        self.frame_received.emit(raw)
        self.raw_data_received.emit(raw)


def make_widget():
    import tempfile

    path = Path(tempfile.mkdtemp(prefix="tp_pyscript_")) / "test_plan.json"
    w = tpmod.TestPlanWidget(file_path=path)
    w.setAttribute(tpmod.Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    w.show()
    chk_log = getattr(w, "chk_log_autosave", None)
    if chk_log is not None:
        chk_log.setChecked(False)
    worker = FakeWorker()
    w.set_serial_worker(worker)
    APP.processEvents()
    return w, worker, path


def pump(w, worker, seconds=6.0, push_hex=None, push_every=0.08):
    """泵 GUI 事件直到 w._testing 结束（或超时）；可选周期性注入应答帧。"""
    end = time.monotonic() + seconds
    next_push = 0.0
    while time.monotonic() < end:
        APP.processEvents()
        if (
            push_hex is not None
            and worker is not None
            and time.monotonic() >= next_push
        ):
            worker.push_frame(push_hex)
            next_push = time.monotonic() + push_every
        if not w._testing:
            break
        time.sleep(0.005)
    APP.processEvents()


def close_widget(w):
    w.close()
    w.deleteLater()
    APP.processEvents()


# ------------------------------------------------------------------------------
def test_model_and_dialog():
    legacy = tpmod.coerce_item({"name": "lua", "is_lua_script": True, "script": "log('x')"})
    check("旧 is_lua_script=True → script_kind=lua",
          legacy["script_kind"] == "lua" and legacy["is_lua_script"] is True, legacy)
    py = tpmod.coerce_item({"name": "py", "script_kind": "python", "script": "pass_case()"})
    check("script_kind=python → is_lua_script=False",
          py["script_kind"] == "python" and py["is_lua_script"] is False, py)
    plain = tpmod.coerce_item({"name": "p", "frame_hex": "AA"})
    check("普通项 script_kind 为空", plain["script_kind"] == "")
    d = tpmod.item_to_dict(py)
    check("落盘保留 script_kind", d["script_kind"] == "python", d)
    items, _ = tpmod.plan_from_payload({"version": 2, "items": [d]})
    check("v2 往返 script_kind", items[0]["script_kind"] == "python")
    check("_derive_nature 推导 Python脚本",
          tpmod.AddTestItemDialog._derive_nature(py) == "Python脚本"
          and tpmod.AddTestItemDialog._derive_nature(legacy) == "Lua脚本")

    dlg = tpmod.AddTestItemDialog({"name": "相位", "script_kind": "python",
                                   "script": "pass_case('ok')"})
    dlg.setAttribute(tpmod.Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    dlg.show()
    APP.processEvents()
    check("对话框性质=Python脚本", dlg.nature_combo.currentText() == "Python脚本")
    check("Python 模式：帧字段隐藏/脚本区显示",
          dlg.frame_input.isHidden() and not dlg.script_input.isHidden())
    check("高亮器切换为 Python", isinstance(dlg.script_input._highlighter,
                                            tpmod.PythonSyntaxHighlighter))
    n_tpl = len(tpmod.PY_TEMPLATES)
    names = [dlg.template_combo.itemData(i) for i in range(1, n_tpl + 1)]
    check(f"模板下拉 {n_tpl} 个模板（含完整流程演示）",
          dlg.template_combo.count() == n_tpl + 1 and dlg.template_combo.isVisible())
    check("模板名对得上", names == list(tpmod.PY_TEMPLATES.keys()), names)
    check("完整流程模板在列", "完整流程：发送→重试→解析→判决" in names, names)
    before = dlg.script_input.toPlainText()
    dlg.template_combo.setCurrentIndex(1)
    APP.processEvents()
    check("插入模板写进编辑器", dlg.script_input.toPlainText() != before
          and "pass_case" in dlg.script_input.toPlainText())
    dlg.nature_combo.setCurrentText("Lua脚本")
    APP.processEvents()
    check("切回 Lua：高亮器恢复 Lua",
          isinstance(dlg.script_input._highlighter, tpmod.LuaSyntaxHighlighter))
    dlg.nature_combo.setCurrentText("Python脚本")
    APP.processEvents()
    dlg._on_ok()
    res = dlg.get_result()
    check("_on_ok 输出 script_kind=python",
          res is not None and res["script_kind"] == "python"
          and res["is_lua_script"] is False and res["script"], res)
    dlg.close()
    dlg.deleteLater()
    APP.processEvents()


def test_rounds_repeat3():
    w, worker, _ = make_widget()
    w.add_item("计数", "AA BB")
    w._items[0].update({
        "script_kind": "python",
        "script": 'set_var("runs", get_var("runs", 0) + 1)\npass_case("ok")',
        "repeat_count": 3,
        "timeout_ms": 5000,
    })
    w.chk_stop_on_fail.setChecked(False)
    w.spin_rounds.setValue(2)
    w.spin_round_gap.setValue(0)
    w._on_start_test()
    pump(w, worker, seconds=8.0)
    check("2 轮 × 重复 3 = 脚本执行 6 次", w._test_vars.get("runs") == 6,
          w._test_vars.get("runs"))
    check("历史 6 条且全通过",
          len(w._run_history) == 6
          and all(h["result"] == "通过" for h in w._run_history),
          [h["result"] for h in w._run_history])
    check("轮次统计 2 行", w.round_table.rowCount() == 2, w.round_table.rowCount())
    log = w.log_edit.toPlainText()
    check("日志带 [轮 1/2][项 1/1][重复 3/3]",
          "[轮 1/2][项 1/1][重复 3/3]" in log)
    check("日志带引擎输出", "脚本开始执行" in log and "脚本结束" in log)
    close_widget(w)


def test_verdict_mapping_and_continue():
    w, worker, _ = make_widget()
    scripts = [
        ("通过项", "pass_case('ok')"),
        ("忽略项", 'wait(30)\nignore_case("skip")'),
        ("失败项", 'fail_case("bad")'),
    ]
    for name, script in scripts:
        w.add_item(name, "AA BB")
        w._items[-1].update({"script_kind": "python", "script": script,
                             "timeout_ms": 3000})
    w.add_item("普通项", "AA BB CC")
    w._items[-1]["match_rule"] = "AA BB CC"
    w._items[-1]["timeout_ms"] = 300
    w.chk_stop_on_fail.setChecked(False)
    w.spin_rounds.setValue(1)
    w._on_start_test()
    pump(w, worker, seconds=8.0, push_hex="AA BB CC")
    got = [h["result"] for h in w._run_history]
    check("PASS/IGNORE/FAIL 映射 + 后续项继续",
          got == ["通过", "忽略", "失败", "通过"], got)
    log = w.log_edit.toPlainText()
    check("忽略日志", "Python -> 忽略: skip" in log, log[-600:])
    check("轮次汇总写忽略数", "忽略 1" in log, [l for l in log.splitlines() if "完成]" in l])
    check("成功率分母排除忽略（2/3 = 66.7%）", "66.7%" in log,
          [l for l in log.splitlines() if "测试完成" in l])
    close_widget(w)

    # 失败时停止：只跑第一个脚本项
    w, worker, _ = make_widget()
    w.add_item("失败项", "AA BB")
    w._items[-1].update({"script_kind": "python", "script": 'fail_case("stop")',
                         "timeout_ms": 3000})
    w.add_item("不该跑", "AA BB")
    w._items[-1].update({"script_kind": "python",
                         "script": 'set_var("ran2", 1)\npass_case("ok")',
                         "timeout_ms": 3000})
    w.chk_stop_on_fail.setChecked(True)
    w.spin_rounds.setValue(3)
    w._on_start_test()
    pump(w, worker, seconds=6.0)
    check("失败时停止：只执行 1 项", len(w._run_history) == 1
          and w._run_history[0]["result"] == "失败", w._run_history)
    check("第二项未执行", "ran2" not in w._test_vars, w._test_vars)
    close_widget(w)

    # 勾了「失败时停止」时，「忽略」不算失败：后续项必须照常执行
    w, worker, _ = make_widget()
    w.add_item("忽略项", "AA BB")
    w._items[-1].update({"script_kind": "python",
                         "script": 'ignore_case("skip")', "timeout_ms": 3000})
    w.add_item("后续项", "AA BB")
    w._items[-1].update({"script_kind": "python",
                         "script": 'pass_case("after-ignore")', "timeout_ms": 3000})
    w.chk_stop_on_fail.setChecked(True)
    w.spin_rounds.setValue(1)
    w._on_start_test()
    pump(w, worker, seconds=6.0)
    got2 = [h["result"] for h in w._run_history]
    check("失败时停止开启时忽略不中断整表", got2 == ["忽略", "通过"], got2)
    close_widget(w)


def test_phase_real_parse():
    parser = ProtocolFrameParser()
    w, worker, _ = make_widget()
    w.set_parse_dict_provider(lambda h: parser.parse(bytes.fromhex(h)))
    w.add_item("相位识别", "AA")
    w._items[-1].update({
        "script_kind": "python",
        "script": tpmod.PY_TEMPLATES["相位识别四节点判定"],
        "timeout_ms": 4000,
    })
    w.spin_rounds.setValue(1)
    w._on_start_test()
    pump(w, worker, seconds=6.0, push_hex=PHASE_FRAME, push_every=0.05)
    check("模板脚本 + 真实解析 → 通过",
          len(w._run_history) == 1 and w._run_history[0]["result"] == "通过",
          w._run_history)
    check("判决原因写进日志", "4 个节点相位判定通过" in w.log_edit.toPlainText(),
          w.log_edit.toPlainText()[-400:])
    close_widget(w)


def test_timeout_interrupt_and_next():
    w, worker, _ = make_widget()
    w.add_item("阻塞脚本", "AA BB")
    w._items[-1].update({"script_kind": "python", "script": "wait(60000)",
                         "timeout_ms": 400})
    w.add_item("下一项", "AA BB")
    w._items[-1].update({"script_kind": "python", "script": 'pass_case("ok")',
                         "timeout_ms": 3000})
    w.chk_stop_on_fail.setChecked(False)
    w.spin_rounds.setValue(1)
    started = time.monotonic()
    w._on_start_test()
    pump(w, worker, seconds=6.0)
    elapsed = time.monotonic() - started
    got = [h["result"] for h in w._run_history]
    check("超时打断阻塞脚本并跑下一项", got == ["失败", "通过"], got)
    check("未耗尽 60s（<4s）", elapsed < 4.0, round(elapsed, 2))
    check("日志写明超时", "超时" in w.log_edit.toPlainText())
    close_widget(w)


def test_stop_button_interrupts():
    w, worker, _ = make_widget()
    w.add_item("长脚本", "AA BB")
    w._items[-1].update({"script_kind": "python", "script": "wait(60000)",
                         "timeout_ms": 60000})
    w.spin_rounds.setValue(1)
    w._on_start_test()
    engine = w._python_engine
    check("脚本引擎已启动", engine is not None)
    time.sleep(0.25)
    APP.processEvents()
    w._on_stop_test()
    deadline = time.monotonic() + 3.0
    while w._python_engine is not None and time.monotonic() < deadline:
        APP.processEvents()
        time.sleep(0.01)
    check("停止按钮让脚本线程退出", w._python_engine is None)
    check("停止后测试态结束", not w._testing)
    close_widget(w)


def test_modeless_dialogs():
    """测试项编辑 / 判决条件 对话框都是非模态：主窗口保持可交互（可跨窗口复制）。"""
    w, worker, _ = make_widget()
    w._on_add_item()
    APP.processEvents()
    dlg = getattr(w, "_item_dialog", None)
    check("编辑测试项对话框已打开", dlg is not None and dlg.isVisible())
    check("非模态：不阻塞主窗口", dlg.isModal() is False and w.isEnabled())
    check("对话框仍挂在页面上（拥有窗口，父窗口置前时浮在其上）", dlg.parent() is w)
    # 对话框开着时主窗口仍能选中/复制文本
    w.log_edit.setPlainText("可复制的文本")
    w.log_edit.selectAll()
    check("对话框打开时主窗口文本仍可选中复制",
          w.log_edit.textCursor().hasSelection()
          and w.log_edit.textCursor().selectedText() == "可复制的文本")
    first = dlg
    w._on_add_item()
    APP.processEvents()
    check("重复打开复用同一对话框（不叠加）", w._item_dialog is first)
    same_class = [tl for tl in QApplication.topLevelWidgets()
                  if isinstance(tl, tpmod.AddTestItemDialog) and tl.parent() is w]
    check("重复打开不留孤儿对话框（从未 show 的子 QDialog）",
          all(tl is first for tl in same_class), len(same_class))
    dlg.name_input.setText("新项")
    dlg.frame_input.setText("AA BB")
    dlg._on_ok()
    APP.processEvents()
    check("确定后新增测试项", len(w._items) == 1 and w._items[0]["name"] == "新项",
          [i.get("name") for i in w._items])
    check("关闭后引用清空", getattr(w, "_item_dialog", None) is None)

    w.table.selectRow(0)
    w._on_edit_item()
    APP.processEvents()
    dlg2 = getattr(w, "_item_dialog", None)
    check("编辑测试项对话框非模态", dlg2 is not None and dlg2.isModal() is False)
    dlg2.name_input.setText("改名后")
    dlg2._on_ok()
    APP.processEvents()
    check("编辑结果已应用", w._items[0]["name"] == "改名后", w._items[0].get("name"))

    w._on_edit_verdict_row(0)
    APP.processEvents()
    vdlg = getattr(w, "_verdict_dialog", None)
    check("判决条件对话框非模态", vdlg is not None and vdlg.isModal() is False)
    vdlg._add_row({"enabled": True, "group": "", "field": "解析状态",
                   "op": "eq", "expected": "成功"})
    vdlg._on_ok()
    APP.processEvents()
    verdict = w._items[0].get("verdict")
    check("判决条件已应用",
          verdict is not None and verdict["conditions"][0]["field"] == "解析状态",
          verdict)
    check("判决对话框引用清空", getattr(w, "_verdict_dialog", None) is None)

    w._on_edit_item()
    APP.processEvents()
    dlg3 = getattr(w, "_item_dialog", None)
    dlg3._on_edit_verdict()
    APP.processEvents()
    sub = getattr(dlg3, "_verdict_dialog", None)
    check("编辑项内「判决条件」也非模态", sub is not None and sub.isModal() is False)
    sub.reject()
    APP.processEvents()
    dlg3.reject()
    APP.processEvents()
    check("reject 不改数据且引用清空", getattr(w, "_item_dialog", None) is None
          and w._items[0]["name"] == "改名后")
    shutdown = getattr(w, "shutdown", None)   # 日志窗口特性里才有的收尾入口（有就调）
    if shutdown is not None:
        shutdown()
    close_widget(w)
    # 非模态对话框是独立顶层窗口：测试里显式丢掉 Python 包装对象再收集，
    # 否则带 deleteLater 的 C++ 对话框在 os._exit 的 DLL 卸载期会触发 0xC0000005。
    del first, dlg, dlg2, vdlg, dlg3, sub
    import gc

    gc.collect()
    APP.processEvents()


def test_editor_bracket_match():
    """脚本编辑器括号匹配（历史缺陷：从 QtGui 导入 QPlainTextEdit → ImportError → 崩溃弹窗）。"""
    editor = tpmod.LuaCodeEditor()
    editor.setAttribute(tpmod.Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    editor.show()
    editor.setPlainText("f()")
    editor.moveCursor(QTextCursor.MoveOperation.End)
    editor._update_bracket_match()
    APP.processEvents()
    sels = editor.extraSelections()          # 先持有（PySide6 值类型拷贝，shiboken 生命周期）
    check("括号匹配：光标在 ) 后给出两处高亮", len(sels) == 2, len(sels))
    check("括号高亮由 Python 列表持有（下次刷新不会丢）",
          len(editor._bracket_selections) == 2, len(editor._bracket_selections))

    editor.clear()
    editor.moveCursor(QTextCursor.MoveOperation.End)
    QTest.keyClicks(editor, "(")     # 真实按键路径（此前正好在这里抛 ImportError → 崩溃弹窗）
    APP.processEvents()
    text = editor.toPlainText()
    check("括号自动补全（按键路径）", text == "()", text)
    sels = editor.extraSelections()
    check("按键路径产生配对高亮（不再 ImportError）", len(sels) == 2, len(sels))

    src = Path(tpmod.__file__).read_text(encoding="utf-8")
    check("源码守卫：不得从 QtGui 导入控件类（QPlainTextEdit 在 QtWidgets）",
          "from PySide6.QtGui import QPlainTextEdit" not in src)
    check("源码守卫：ExtraSelection 只能来自 QTextEdit（QPlainTextEdit 没有该属性）",
          "QPlainTextEdit.ExtraSelection" not in src)
    editor.hide()
    editor.deleteLater()
    APP.processEvents()


def test_lua_not_repeated():
    w, worker, _ = make_widget()
    w.add_item("Lua项", "AA BB")
    w._items[-1].update({"script_kind": "lua", "is_lua_script": True,
                         "script": "send('AA BB')", "repeat_count": 3,
                         "timeout_ms": 3000})
    w.chk_stop_on_fail.setChecked(False)
    w.spin_rounds.setValue(2)
    w._on_start_test()
    pump(w, worker, seconds=8.0)
    check("Lua 项每轮只跑 1 次（2 轮 = 2 次）", len(w._run_history) == 2,
          [h["result"] for h in w._run_history])
    check("Lua 发送走 send_frame 2 次", len(worker.sent_bytes) == 2,
          len(worker.sent_bytes))
    close_widget(w)


def run_all():
    global APP
    APP = QApplication.instance() or QApplication([])
    for fn in [test_model_and_dialog, test_rounds_repeat3,
               test_verdict_mapping_and_continue, test_phase_real_parse,
               test_timeout_interrupt_and_next, test_stop_button_interrupts,
               test_modeless_dialogs, test_editor_bracket_match,
               test_lua_not_repeated]:
        print(f"[{fn.__name__}]")
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            global FAIL
            FAIL += 1
            import traceback

            traceback.print_exc()
            print(f"  [ERR] {type(exc).__name__}: {exc}")
    # 退出前把残留顶层窗口（非模态对话框等）清干净再 os._exit：
    # 否则 offscreen 下 PySide6 在 DLL 卸载期会偶发 0xC0000005（删完 C++ 但包装对象仍在）。
    try:
        import gc

        for tl in QApplication.topLevelWidgets():
            tl.close()
            tl.deleteLater()
        APP.processEvents()
        gc.collect()
        APP.processEvents()
    except Exception:  # noqa: BLE001
        pass
    print(f"\n结果: PASS={PASS} FAIL={FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    code = run_all()
    sys.stdout.flush()
    os._exit(code)
