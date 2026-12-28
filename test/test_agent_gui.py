# -*- coding: utf-8 -*-
"""桌面端 AI 助手面板回归测试（offscreen，独立脚本）。

覆盖：
  [1] render_markdown：转义 / 代码块 / 标题 / 粗体 / 行内码 / 列表 / 表格 / 换行
  [2] 工具栏：模型列表与切换写回 active、模型管理关闭后刷新、设置对话框保存
  [3] 假会话控件收发：流式 delta、工具卡片、summary 截断、失败保留历史
  [4] Enter 发送 / Shift+Enter 换行
  [5] 跨线程 confirm_write 确认/拒绝/关闭拒绝
  [6] 停止与 shutdown 线程回收
  [7] 默认 session_factory 的 context_provider
  [8] agent_core 已对齐时的 AgentSession + 假 LLM 真实集成

运行: PYTHONIOENCODING=utf-8 python test/test_agent_gui.py
"""

import _path_setup  # noqa: E402,F401 —— 项目根加入 sys.path

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import contextlib  # noqa: E402
import copy  # noqa: E402
import inspect  # noqa: E402
import json  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from PySide6.QtCore import QPoint, QUrl, Qt  # noqa: E402
from PySide6.QtGui import QPalette  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QFrame,
    QLabel,
    QMessageBox,
    QTextBrowser,
)

import _config_sandbox  # noqa: E402

# 先建立沙箱：agent_chat_widget / agent_core 的配置读写都落到临时目录
SANDBOX_DIR = _config_sandbox.install()

import agent_chat_widget as W  # noqa: E402
import llm_api_manager as LAM  # noqa: E402

try:
    import agent_core as AC

    CORE_IMPORT_ERROR = None
except Exception as exc:  # noqa: BLE001 - 允许先完成 UI 假会话测试
    AC = None
    CORE_IMPORT_ERROR = exc


PASS = 0
FAIL = 0
SKIP = 0

PROFILE = {
    "name": "测试模型",
    "provider": "自定义",
    "endpoint": "http://127.0.0.1:1/v1",
    "api_key": "sk-test",
    "model": "fake-model",
    "active": True,
}


def _default_config(**overrides):
    cfg = {
        "temperature": 0.3,
        "max_tokens": 4096,
        "max_tool_result_chars": 6000,
        "memory_enabled": False,
        "skills_enabled": False,
        "auto_approve_writes": False,
        "permission_mode": "ask",
        "thinking_enabled": False,
        "thinking_level": "medium",
        "system_prompt_extra": "",
        "history_max_messages": 40,
        "request_timeout": 120,
    }
    cfg.update(overrides)
    return cfg


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}" + (f"  -- {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f"  -- {detail}" if detail else ""))


def section(title):
    print(f"\n{title}")


def _wait_until(app, predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.005)
    app.processEvents()
    return bool(predicate())


def _wait_raw(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return bool(predicate())


@contextlib.contextmanager
def _runtime_patch(profile=PROFILE, config=None):
    """隔离 agent_core 的配置/Profile 读取；agent_core 尚缺接口时允许假会话先跑。"""
    if AC is None:
        yield
        return
    cfg = _default_config() if config is None else config
    profiles = [dict(profile)] if profile else []
    with patch.object(AC, "get_active_profile", return_value=profile, create=True), \
            patch.object(AC, "load_agent_config", return_value=cfg, create=True), \
            patch.object(AC, "list_model_profiles", return_value=profiles, create=True):
        yield


# ── [1] Markdown ───────────────────────────────────────────────
def test_render_markdown():
    print("== [1] render_markdown ==")
    md = """# 标题一
正文 <script>alert("x")</script> & **粗体** `行内码`

```python
if a < b:
    s = "**不是粗体**"
```

- 项一
- 项二

1. 第一
2. 第二

| 字段 | 解析值 |
| --- | --- |
| A | **B** |

第一行
第二行
"""
    out = W.render_markdown(md)
    check("HTML 转义 script/引号/与号",
          "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in out
          and "<script>" not in out and " & " not in out)
    check("围栏代码块", "<pre><code>" in out and "if a &lt; b:" in out)
    check("代码块内不误渲染粗体", "**不是粗体**" in out)
    check("标题", "<h1>标题一</h1>" in out)
    check("粗体", "<b>粗体</b>" in out and "<td><b>B</b></td>" in out)
    check("行内码", "<code>行内码</code>" in out)
    check("无序列表", "<ul><li>项一</li><li>项二</li></ul>" in out)
    check("有序列表", "<ol><li>第一</li><li>第二</li></ol>" in out)
    check("管道表格", "<table" in out and "<th>字段</th>" in out
          and "<th>解析值</th>" in out and "<td><b>B</b></td>" in out)
    check("普通换行", "第一行<br>第二行" in out)
    check("空输入", W.render_markdown("   ") == "")

    browser = QTextBrowser()
    browser.setHtml(out)
    plain = browser.toPlainText()
    # 代码块内容里的 **不是粗体** 属预期保留；仅需确认正文粗体标记已被消费、表格文本已落地
    check("QTextBrowser 可显示内容", "粗体" in plain and "第一行" in plain
          and "解析值" in plain and "**" not in plain.replace("**不是粗体**", "")
          and "|" not in plain)


# ── [2] 模型工具栏与设置对话框 ─────────────────────────────────
def test_toolbar_and_settings(app):
    print("== [2] 模型工具栏与设置 ==")
    if AC is None:
        global SKIP
        SKIP += 1
        print(f"  [SKIPPED] agent_core 无法导入：{CORE_IMPORT_ERROR}")
        return

    profiles = [
        {"name": "配置A", "provider": "P1", "endpoint": "http://a", "api_key": "k1",
         "model": "m1", "active": True},
        {"name": "配置B", "provider": "P2", "endpoint": "http://b", "api_key": "k2",
         "model": "m2", "active": False},
    ]
    state = {"active": "配置A", "list_calls": 0}
    saved_profiles = []

    def fake_list_models():
        state["list_calls"] += 1
        return [
            dict(p, active=(p["name"] == state["active"]))
            for p in profiles
        ]

    def fake_load_profiles():
        return {"profiles": copy.deepcopy(profiles), "active": state["active"]}

    def fake_save_profiles(data):
        saved_profiles.append(copy.deepcopy(data))
        state["active"] = str(data.get("active") or "")

    with patch.object(AC, "list_model_profiles", side_effect=fake_list_models, create=True), \
            patch("llm_api_manager.load_profiles", side_effect=fake_load_profiles), \
            patch("llm_api_manager.save_profiles", side_effect=fake_save_profiles):
        w = W.AgentChatWidget()
        app.processEvents()
        check("模型下拉列出 2 个配置", w.model_combo.count() == 2)
        check("当前 active 配置被选中", w.model_combo.currentText() == "配置A")

        w.model_combo.setCurrentIndex(1)
        app.processEvents()
        check("切换模型写回 active=配置B",
              saved_profiles and saved_profiles[-1].get("active") == "配置B",
              str(saved_profiles[-1:] if saved_profiles else []))
        check("切换后下拉刷新为配置B", w.model_combo.currentText() == "配置B")

        before_calls = state["list_calls"]

        class FakeManagerDialog:
            exec_count = 0

            def __init__(self, parent=None):
                pass

            def exec(self):
                FakeManagerDialog.exec_count += 1
                return 0

        with patch("llm_api_manager.LLMApiManagerDialog", FakeManagerDialog):
            w.open_model_manager()
            app.processEvents()
        check("模型管理对话框可打开", FakeManagerDialog.exec_count == 1)
        check("模型管理关闭后刷新模型列表", state["list_calls"] > before_calls)
        w.shutdown()

    mgr_profiles = [
        {"name": "配置A", "provider": "DeepSeek", "protocol": "openai",
         "endpoint": "http://a", "api_key": "k1", "model": "deepseek-chat",
         "active": True},
        {"name": "配置B", "provider": "Claude", "protocol": "anthropic",
         "endpoint": "http://b", "api_key": "k2",
         "model": "claude-sonnet-4-20250514", "context_window": 512000},
    ]
    with patch.object(LAM, "load_profiles",
                      return_value={"profiles": copy.deepcopy(mgr_profiles),
                                    "active": "配置A"}):
        mgr = LAM.LLMApiManagerDialog()
        app.processEvents()
        check("模型管理表含上下文窗口列",
              mgr.table.columnCount() == 7
              and mgr.table.horizontalHeaderItem(5).text() == "上下文窗口")
        check("上下文窗口列显示估算与自定义值",
              mgr.table.item(0, 5).text() == "128K"
              and mgr.table.item(1, 5).text() == "512K"
              and "128,000 tokens" in mgr.table.item(0, 5).toolTip()
              and "自定义" in mgr.table.item(1, 5).toolTip(),
              f"{mgr.table.item(0, 5).text()} / {mgr.table.item(1, 5).text()}")
        mgr.close()
    edit = LAM._ProfileEditDialog(profile=copy.deepcopy(mgr_profiles[1]))
    check("编辑配置回显自定义上下文窗口",
          edit.context_window_spin.value() == 512000
          and "自定义" in edit.context_window_hint.text())
    edit.close()
    edit2 = LAM._ProfileEditDialog(profile={
        "name": "配置C", "provider": "OpenAI", "protocol": "openai",
        "endpoint": "http://c", "api_key": "k", "model": "gpt-4.1",
    })
    check("编辑配置自动估算上下文窗口",
          edit2.context_window_spin.value() == 0
          and "1M" in edit2.context_window_hint.text(),
          edit2.context_window_hint.text())
    edit2.context_window_spin.setValue(256000)
    saved_profile = edit2.get_profile()
    check("编辑配置保存自定义上下文窗口",
          saved_profile.get("context_window") == 256000,
          str(saved_profile))
    edit2.close()

    base_cfg = _default_config(system_prompt_extra="旧提示")
    base_cfg["custom_keep"] = "保留"
    saved_cfg = []
    with patch.object(AC, "save_agent_config",
                      side_effect=lambda cfg: saved_cfg.append(copy.deepcopy(cfg)),
                      create=True):
        dlg = W.AgentSettingsDialog(config=base_cfg)
        check("设置界面不再提供工具轮数上限",
              not hasattr(dlg, "max_iterations_spin"))
        dlg.prompt_edit.setPlainText("请简洁回答")
        dlg.temperature_spin.setValue(0.7)
        dlg.memory_cb.setChecked(False)
        dlg.skills_cb.setChecked(True)
        dlg.thinking_cb.setChecked(True)
        dlg.thinking_level_combo.setCurrentIndex(dlg.thinking_level_combo.findData("high"))
        dlg.permission_combo.setCurrentIndex(dlg.permission_combo.findData("auto"))
        dlg._save()
    check("设置保存调用 save_agent_config", len(saved_cfg) == 1)
    if saved_cfg:
        cfg = saved_cfg[0]
        check("设置字段全部写回",
              cfg.get("system_prompt_extra") == "请简洁回答"
              and abs(float(cfg.get("temperature")) - 0.7) < 1e-6
              and cfg.get("memory_enabled") is False
              and cfg.get("skills_enabled") is True
              and cfg.get("permission_mode") == "auto"
              and cfg.get("auto_approve_writes") is True
              and cfg.get("thinking_enabled") is True
              and cfg.get("thinking_level") == "high")
        check("不再写入 max_iterations", "max_iterations" not in cfg, str(cfg))
        check("未知配置键保留", cfg.get("custom_keep") == "保留")


# ── [3] 假会话控件收发 ────────────────────────────────────────
def test_fake_session_flow(app):
    print("== [3] 假会话：流式回复 / 工具卡片 / 历史 ==")
    runs = []
    scripts = []
    state = {"gate": threading.Event(), "release": threading.Event()}

    class FakeSession:
        def __init__(self, profile, config, on_event, confirm_write, script):
            self.profile = profile
            self.config = config
            self.on_event = on_event
            self.confirm_write = confirm_write
            self.script = script

        def run(self, user_message, history=None, stop_event=None):
            runs.append({
                "message": user_message,
                "history": copy.deepcopy(history),
                "profile": copy.deepcopy(self.profile),
                "config": copy.deepcopy(self.config),
                "confirm_write": self.confirm_write,
            })
            return self.script(self, user_message, history, stop_event)

    def factory(profile, config, on_event, confirm_write):
        script = scripts.pop(0)
        return FakeSession(profile, config, on_event, confirm_write, script)

    def first_script(session, msg, history, stop_event):
        session.on_event({"type": "assistant_delta", "text": "**解析"})
        state["gate"].set()
        state["release"].wait(3)
        session.on_event({"type": "assistant_delta", "text": "完成**"})
        session.on_event({"type": "assistant_complete", "content": "**解析完成**"})
        session.on_event({
            "type": "tool_call",
            "id": "t1",
            "name": "parse_frame",
            "arguments": {"protocol": 0, "frame_hex": "68 0E 00 16"},
        })
        session.on_event({
            "type": "tool_result",
            "id": "t1",
            "name": "parse_frame",
            "ok": True,
            "summary": "成功 " + ("x" * 900),
            "result": {"ok": True},
        })
        session.on_event({"type": "final", "content": "**解析完成**"})
        msgs = copy.deepcopy(history or []) + [
            {"role": "user", "content": msg},
            {"role": "assistant", "content": "解析完成"},
        ]
        return {
            "ok": True,
            "content": "解析完成",
            "messages": msgs,
            "error": None,
            "tool_calls": [{"name": "parse_frame", "arguments": {"protocol": 0}, "ok": True}],
        }

    def simple_script(answer):
        def _run(session, msg, history, stop_event):
            session.on_event({"type": "assistant_delta", "text": answer})
            session.on_event({"type": "assistant_complete", "content": answer})
            session.on_event({"type": "final", "content": answer})
            msgs = copy.deepcopy(history or []) + [
                {"role": "user", "content": msg},
                {"role": "assistant", "content": answer},
            ]
            return {"ok": True, "content": answer, "messages": msgs,
                    "error": None, "tool_calls": []}
        return _run

    def fail_script(session, msg, history, stop_event):
        session.on_event({"type": "error", "message": "模拟失败 boom"})
        return {
            "ok": False,
            "content": "",
            "messages": [{"role": "user", "content": "不应保存"}],
            "error": "模拟失败 boom",
            "tool_calls": [],
        }

    scripts.extend([first_script, simple_script("继续"), fail_script])
    with _runtime_patch():
        w = W.AgentChatWidget(
            get_context=lambda: {"protocol": "南网协议"},
            session_factory=factory,
        )
        app.processEvents()
        check("假会话工具栏可用", w.model_combo.count() == 1)

        w.input_edit.setPlainText("请解析")
        w.send_btn.click()
        check("发送后进入运行态", w.is_running)
        check("流式 delta 实时显示",
              _wait_until(app, lambda: "解析" in w.chat_browser.toPlainText()),
              w.chat_browser.toPlainText()[:120])
        check("运行中禁用输入/启用停止",
              not w.input_edit.isEnabled() and not w.send_btn.isEnabled()
              and w.stop_btn.isEnabled())
        check("运行状态为正在思考", w.status_label.text() == "正在思考…",
              w.status_label.text())

        state["release"].set()
        check("完成后恢复就绪", _wait_until(
            app, lambda: not w.is_running and w.status_label.text() == "就绪"))
        plain = w.chat_browser.toPlainText()
        check("助手回复经过 Markdown 定稿",
              "解析完成" in plain and "**" not in plain, plain[:160])
        check("工具调用卡片显示成功",
              "🔧" in plain and "parse_frame" in plain and "成功" in plain)
        check("工具 summary 被截断", "x" * 600 not in plain and "…" in plain)
        check("输入恢复可用", w.input_edit.isEnabled() and w.send_btn.isEnabled())
        check("首轮 history 为空", runs and runs[0]["history"] == [],
              str(runs[0]["history"] if runs else None))
        check("发送时传入当前 profile/config",
              runs and runs[0]["profile"].get("name") == "测试模型"
              and runs[0]["config"].get("auto_approve_writes") is False)
        first_messages = copy.deepcopy(w.history)
        check("成功结果保存为新 history", len(first_messages) == 2, str(first_messages))

        # 第二轮：带历史
        w.input_edit.setPlainText("继续")
        w.send_btn.click()
        check("第二轮完成", _wait_until(app, lambda: not w.is_running))
        check("第二次发送携带上次完整 messages",
              len(runs) >= 2 and runs[1]["history"] == first_messages,
              str(runs[1]["history"] if len(runs) >= 2 else None))
        good_history = copy.deepcopy(w.history)
        check("第二轮 history 累加", len(good_history) == 4, str(good_history))

        # 第三轮：失败保留旧 history
        w.input_edit.setPlainText("这次会失败")
        w.send_btn.click()
        check("失败轮结束并回到就绪", _wait_until(
            app, lambda: not w.is_running and w.status_label.text() == "就绪"))
        check("错误以红字提示（文本可见）",
              "模拟失败 boom" in w.chat_browser.toPlainText())
        check("失败不覆盖旧 history", w.history == good_history)

        # 第四轮：确认失败后仍带旧 history；并检查 auto_approve 时 confirm_write=None
        scripts.append(simple_script("最终回复"))
        auto_cfg = _default_config(permission_mode="auto", auto_approve_writes=True)
        with patch.object(AC, "load_agent_config", return_value=auto_cfg, create=True):
            w.input_edit.setPlainText("再来一次")
            w.send_btn.click()
            check("失败后的下一次发送完成", _wait_until(
                app, lambda: not w.is_running and w.status_label.text() == "就绪"))
        check("失败后下一次仍携带最后成功 history",
              len(runs) >= 4 and runs[-1]["history"] == good_history)
        check("auto_approve_writes=True 时 confirm_write=None",
              len(runs) >= 4 and runs[-1]["confirm_write"] is None)
        w.shutdown()


# ── [4] Enter / Shift+Enter ──────────────────────────────────
def test_input_keys():
    print("== [4] 输入快捷键 ==")
    edit = W.ChatInputEdit()
    sent = []
    edit.send_requested.connect(lambda: sent.append(True))
    edit.setPlainText("第一行")
    QTest.keyClick(edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    check("Shift+Enter 换行不发送", not sent and "\n" in edit.toPlainText(),
          repr(edit.toPlainText()))
    QTest.keyClick(edit, Qt.Key.Key_Return)
    check("Enter 发送", sent == [True])


# ── [5] confirm_write 跨线程 ─────────────────────────────────
def test_confirm_write_cross_thread(app):
    print("== [5] confirm_write 跨线程确认 ==")
    w = W.AgentChatWidget()
    app.processEvents()
    result = {}
    asked = []

    def fake_yes(parent, title, text, buttons, default_button=None):
        asked.append(text)
        return QMessageBox.StandardButton.Yes

    with patch.object(QMessageBox, "question", side_effect=fake_yes):
        t = threading.Thread(
            target=lambda: result.setdefault(
                "yes", w._confirm_write("save_test_case", {"name": "用例A"})
            )
        )
        t.start()
        _wait_until(app, lambda: not t.is_alive())
        t.join(1)
    check("主线程弹窗并批准", result.get("yes") is True, str(result))
    check("确认框显示工具名与参数",
          asked and "save_test_case" in asked[0] and "用例A" in asked[0],
          asked[0][:160] if asked else "")

    result.clear()
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
        t = threading.Thread(
            target=lambda: result.setdefault("no", w._confirm_write("delete_test_case", {}))
        )
        t.start()
        _wait_until(app, lambda: not t.is_alive())
        t.join(1)
    check("用户拒绝返回 False", result.get("no") is False, str(result))

    # 关闭时拒绝：不处理事件循环（不弹窗），pending 被 shutdown 置为拒绝
    w2 = W.AgentChatWidget()
    app.processEvents()
    asked2 = []
    with patch.object(QMessageBox, "question",
                      side_effect=lambda *a, **k: asked2.append(a) or QMessageBox.StandardButton.Yes):
        result.clear()
        t = threading.Thread(
            target=lambda: result.setdefault(
                "closing", w2._confirm_write("save_test_case", {"name": "不会执行"})
            )
        )
        t.start()
        _wait_raw(lambda: bool(w2._pending_confirms) or not t.is_alive())
        w2.shutdown()
        t.join(2)
    check("关闭时拒绝待确认写入", result.get("closing") is False, str(result))
    check("关闭后不再弹确认框", not asked2)


# ── [6] 停止 / shutdown ──────────────────────────────────────
def test_stop_and_shutdown(app):
    print("== [6] 停止与 shutdown ==")
    state = {"started": threading.Event(), "stopped": threading.Event(),
             "stop_event": None}

    def script(session, msg, history, stop_event):
        state["started"].set()
        state["stop_event"] = stop_event
        stop_event.wait(5)
        state["stopped"].set()
        session.on_event({"type": "cancelled"})
        return {
            "ok": False,
            "content": "",
            "messages": copy.deepcopy(history or []),
            "error": "cancelled",
            "tool_calls": [],
        }

    class FakeSession:
        def __init__(self, on_event):
            self.on_event = on_event

        def run(self, user_message, history=None, stop_event=None):
            return script(self, user_message, history, stop_event)

    def factory(profile, config, on_event, confirm_write):
        return FakeSession(on_event)

    with _runtime_patch():
        w = W.AgentChatWidget(session_factory=factory)
        app.processEvents()
        w.input_edit.setPlainText("等一会")
        w.send_btn.click()
        check("后台会话已启动", _wait_until(app, state["started"].is_set))
        w.stop_btn.click()
        check("停止后恢复就绪且状态已停止", _wait_until(
            app, lambda: not w.is_running and w.status_label.text() == "已停止"))
        check("stop 置位 stop_event",
              state["stop_event"] is not None and state["stop_event"].is_set())
        check("取消后不保存 history", w.history == [])

        # shutdown：运行中调用，必须等线程退出
        state2 = {"started": threading.Event(), "stopped": threading.Event(),
                  "stop_event": None}

        def script2(session, msg, history, stop_event):
            state2["started"].set()
            state2["stop_event"] = stop_event
            stop_event.wait(5)
            state2["stopped"].set()
            return {"ok": False, "content": "",
                    "messages": copy.deepcopy(history or []),
                    "error": "cancelled", "tool_calls": []}

        class FakeSession2:
            def __init__(self, on_event):
                self.on_event = on_event

            def run(self, user_message, history=None, stop_event=None):
                return script2(self, user_message, history, stop_event)

        w2 = W.AgentChatWidget(
            session_factory=lambda p, c, ev, cf: FakeSession2(ev)
        )
        app.processEvents()
        w2.input_edit.setPlainText("关闭测试")
        w2.send_btn.click()
        check("shutdown 前会话已启动", _wait_until(app, state2["started"].is_set))
        worker_before = w2._worker
        w2.shutdown()
        check("shutdown 置位 stop_event",
              state2["stop_event"] is not None and state2["stop_event"].is_set())
        check("shutdown 等待线程结束",
              state2["stopped"].is_set()
              and (worker_before is None or not worker_before.isRunning()))
        check("shutdown 后可重复调用", w2.shutdown() is None)


# ── [7] 默认 factory / context_provider ──────────────────────
def test_default_factory_context(app):
    print("== [7] 默认 session_factory ==")
    if AC is None:
        global SKIP
        SKIP += 1
        print(f"  [SKIPPED] agent_core 无法导入：{CORE_IMPORT_ERROR}")
        return

    captured = {}

    class CaptureSession:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def run(self, user_message, history=None, stop_event=None):
            return {
                "ok": True,
                "content": "ok",
                "messages": copy.deepcopy(history or []) + [
                    {"role": "user", "content": user_message},
                    {"role": "assistant", "content": "ok"},
                ],
                "error": None,
                "tool_calls": [],
            }

    with _runtime_patch(), patch.object(AC, "AgentSession", CaptureSession, create=True):
        w = W.AgentChatWidget(get_context=lambda: {"protocol": "南网协议"})
        app.processEvents()
        w.input_edit.setPlainText("你好")
        w.send_btn.click()
        _wait_until(app, lambda: not w.is_running)
        w.shutdown()
    provider = captured.get("context_provider")
    check("默认 factory 传入 on_event", callable(captured.get("on_event")))
    check("默认 factory 传入 context_provider",
          callable(provider) and provider() == {"protocol": "南网协议"})
    check("默认 factory 接受 confirm_write 参数", "confirm_write" in captured)


# ── [8] AgentSession + 假 LLM 真实集成 ───────────────────────
def _agent_core_aligned():
    if AC is None:
        return False
    try:
        init_params = inspect.signature(AC.AgentSession.__init__).parameters
        run_params = inspect.signature(AC.AgentSession.run).parameters
    except Exception:
        return False
    return (
        all(k in init_params for k in ("on_event", "context_provider", "confirm_write"))
        and all(k in run_params for k in ("history", "stop_event"))
    )


def test_agent_session_integration(app):
    print("== [8] AgentSession + 假 LLM 真实集成 ==")
    if not _agent_core_aligned():
        global SKIP
        SKIP += 1
        print("  [SKIPPED] agent_core 尚未对齐（缺 on_event/context_provider/confirm_write 或 run history/stop_event）")
        return

    class FakeLLM:
        def __init__(self, replies):
            self.replies = list(replies)
            self.calls = []

        def chat(self, messages, tools=None, stream=True, on_delta=None, stop_event=None):
            self.calls.append({
                "messages": copy.deepcopy(messages),
                "tools": copy.deepcopy(tools),
            })
            reply = self.replies.pop(0)
            if on_delta is not None and reply.get("content"):
                on_delta(reply["content"])
            return copy.deepcopy(reply)

    class EchoWriteTool:
        def __init__(self):
            self.name = "save_test_case"
            self.description = "测试写入工具"
            self.parameters = {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            }
            self.writes = True
            self.source = "test"
            self.called = []

        def func(self, name=""):
            self.called.append(name)
            return {"ok": True, "saved": name}

    llm = FakeLLM([
        {
            "content": "",
            "tool_calls": [{
                "id": "w1",
                "name": "save_test_case",
                "arguments": {"name": "集成用例"},
            }],
        },
        {"content": "已保存集成用例", "tool_calls": []},
    ])
    tool = EchoWriteTool()
    questions = []

    def fake_question(parent, title, text, buttons, default_button=None):
        questions.append(text)
        return QMessageBox.StandardButton.Yes

    def factory(profile, config, on_event, confirm_write):
        return AC.AgentSession(
            profile=None,
            config=config,
            llm=llm,
            tools=[tool],
            on_event=on_event,
            confirm_write=confirm_write,
            context_provider=lambda: {"protocol": "南网协议"},
        )

    cfg = _default_config(auto_approve_writes=False)
    with _runtime_patch(config=cfg), \
            patch.object(QMessageBox, "question", side_effect=fake_question):
        w = W.AgentChatWidget(session_factory=factory)
        app.processEvents()
        w.input_edit.setPlainText("请保存集成用例")
        w.send_btn.click()
        ok = _wait_until(
            app, lambda: not w.is_running and w.status_label.text() == "就绪",
            timeout=8.0,
        )
        plain = w.chat_browser.toPlainText()
        history = copy.deepcopy(w.history)
        w.shutdown()

    check("集成会话完成", ok)
    check("写入工具执行前弹确认框",
          questions and "save_test_case" in questions[0] and "集成用例" in questions[0],
          questions[0][:160] if questions else "")
    check("确认后写入工具真正执行", tool.called == ["集成用例"], str(tool.called))
    check("回复与工具卡片显示", "已保存集成用例" in plain and "成功" in plain)
    check("系统提示词注入 context_provider",
          llm.calls and llm.calls[0]["messages"][0]["role"] == "system"
          and "南网协议" in llm.calls[0]["messages"][0]["content"])
    check("工具 schema 传给 LLM",
          llm.calls and any(
              t.get("function", {}).get("name") == "save_test_case"
              for t in (llm.calls[0]["tools"] or [])
          ))
    check("第二轮请求携带工具结果",
          len(llm.calls) >= 2
          and [m.get("role") for m in llm.calls[1]["messages"][-2:]] == ["assistant", "tool"])
    check("集成 history 消息角色完整",
          [m.get("role") for m in history] == ["user", "assistant", "tool", "assistant"],
          str([m.get("role") for m in history]))


def test_preferences_and_context(app):
    print("== [9] 上下文栏 / 思考等级 / 权限模式 ==")
    cfg_state = _default_config()
    saved_cfgs = []

    def fake_load():
        return copy.deepcopy(cfg_state)

    def fake_save(cfg):
        cfg_state.clear()
        cfg_state.update(copy.deepcopy(cfg))
        saved_cfgs.append(copy.deepcopy(cfg))

    with patch.object(AC, "get_active_profile", return_value=PROFILE, create=True), \
            patch.object(AC, "load_agent_config", side_effect=fake_load, create=True), \
            patch.object(AC, "save_agent_config", side_effect=fake_save, create=True), \
            patch.object(AC, "list_model_profiles", return_value=[dict(PROFILE)], create=True):
        w = W.AgentChatWidget(
            get_context=lambda: {"protocol": "南网协议", "frame_hex": "68 0E 00 16"}
        )
        app.processEvents()
        check("上下文栏显示估算用量",
              w.context_usage_label.text().startswith("上下文 ")
              and "/" in w.context_usage_label.text(),
              w.context_usage_label.text())
        check("上下文摘要显示当前协议",
              "南网协议" in w.context_chip.text(), w.context_chip.text())
        w.resize(1000, 700)
        w.show()
        app.processEvents()
        check("上下文/思考/权限控件位于输入框容器内",
              all(obj.parentWidget() is w.composer_frame for obj in (
                  w.context_usage_label, w.context_chip, w.thinking_btn,
                  w.permission_combo, w.attach_btn,
              )))
        check("输入框全宽且图标在下方不占用左侧",
              w.input_edit.geometry().x() <= 12
              and w.attach_btn.geometry().y() > w.input_edit.geometry().bottom()
              and w.input_edit.cursorRect().x() <= 6)
        check("状态显示位于输入框下方",
              w.status_label.mapTo(w, QPoint(0, 0)).y()
              > w.composer_frame.geometry().bottom(),
              str(w.status_label.mapTo(w, QPoint(0, 0)).y()))
        check("模型选择与管理位于输入框工具条",
              w.model_combo.parentWidget() is w.composer_frame
              and w.manage_models_btn.parentWidget() is w.composer_frame)
        w.hide()
        check("思考默认关闭", not w.thinking_btn.isChecked()
              and not w.thinking_level_combo.isEnabled())
        check("权限默认询问写操作", w.permission_combo.currentData() == "ask")
        check("输入区/思考/发送/停止使用图标",
              all(not btn.icon().isNull() for btn in (
                  w.attach_btn, w.thinking_btn, w.send_btn, w.stop_btn, w.log_btn
              )))
        check("权限下拉与头部按钮带图标",
              not w.permission_combo.itemIcon(0).isNull()
              and all(not btn.icon().isNull() for btn in (
                  w.manage_models_btn, w.settings_btn, w.new_btn, w.context_btn
              )))
        check("主流 Agent 用户气泡配色（蓝色系）",
              W._agent_palette(False)["user_bg"] == "#eff6ff"
              and W._agent_palette(True)["user_bg"] == "#172554")

        w.thinking_btn.setChecked(True)
        app.processEvents()
        check("开启思考写回配置并启用等级",
              cfg_state.get("thinking_enabled") is True
              and w.thinking_level_combo.isEnabled())
        w.thinking_level_combo.setCurrentIndex(w.thinking_level_combo.findData("high"))
        app.processEvents()
        check("思考等级 high 写回配置", cfg_state.get("thinking_level") == "high")

        w.permission_combo.setCurrentIndex(w.permission_combo.findData("readonly"))
        app.processEvents()
        check("只读模式写回配置", cfg_state.get("permission_mode") == "readonly"
              and cfg_state.get("auto_approve_writes") is False)
        w.permission_combo.setCurrentIndex(w.permission_combo.findData("auto"))
        app.processEvents()
        check("自动允许写回旧兼容键",
              cfg_state.get("permission_mode") == "auto"
              and cfg_state.get("auto_approve_writes") is True)

        snap = w._context_snapshot()
        check("上下文快照含模型/窗口/工具数",
              snap.get("model") == "fake-model" and snap.get("context_window", 0) >= 128000
              and snap.get("tool_count", 0) > 0,
              str({k: snap.get(k) for k in ("model", "context_window", "tool_count")}))
        text = w._context_dialog_text()
        check("上下文详情含系统提示词与界面上下文",
              "【模型】" in text and "【系统提示词】" in text and "南网协议" in text)
        dlg = W.AgentContextDialog(text, w._palette, w)
        check("上下文对话框可显示文本",
              "fake-model" in dlg.text_view.toPlainText())
        dlg.close()

        dlg2 = W.AgentSettingsDialog(config=copy.deepcopy(cfg_state))
        check("设置对话框回显思考与权限",
              dlg2.thinking_cb.isChecked()
              and dlg2.thinking_level_combo.currentData() == "high"
              and dlg2.permission_combo.currentData() == "auto")
        dlg2.close()
        check("偏好保存次数", len(saved_cfgs) >= 3, str(len(saved_cfgs)))
        w.shutdown()


def test_slash_commands_attachments(app):
    print("== [10] 斜杠命令 / 附件 / 直接工具调用 ==")
    cfg_state = _default_config()
    runs = []

    def fake_load():
        return copy.deepcopy(cfg_state)

    def fake_save(cfg):
        cfg_state.clear()
        cfg_state.update(copy.deepcopy(cfg))

    class RecordingSession:
        def __init__(self, profile, config, on_event, confirm_write):
            self.profile = profile
            self.config = config
            self.on_event = on_event
            self.confirm_write = confirm_write

        def run(self, user_message, history=None, stop_event=None):
            runs.append({
                "message": user_message,
                "history": copy.deepcopy(history or []),
                "config": copy.deepcopy(self.config),
                "confirm_write": self.confirm_write,
            })
            return {
                "ok": True,
                "content": "收到",
                "messages": list(history or []) + [
                    {"role": "user", "content": user_message},
                    {"role": "assistant", "content": "收到"},
                ],
                "error": None,
                "tool_calls": [],
            }

    def factory(profile, config, on_event, confirm_write):
        return RecordingSession(profile, config, on_event, confirm_write)

    attach_path = Path(SANDBOX_DIR) / "attach_demo.txt"
    attach_path.write_text("报文内容：68 0E 00 16\n请解析这条报文", encoding="utf-8")
    attach_path2 = Path(SANDBOX_DIR) / "attach_demo2.log"
    attach_path2.write_text("第二条日志内容", encoding="utf-8")
    bin_path = Path(SANDBOX_DIR) / "binary.bin"
    bin_path.write_bytes(b"\x00\x01\x02binary")

    with patch.object(AC, "get_active_profile", return_value=PROFILE, create=True), \
            patch.object(AC, "load_agent_config", side_effect=fake_load, create=True), \
            patch.object(AC, "save_agent_config", side_effect=fake_save, create=True), \
            patch.object(AC, "list_model_profiles", return_value=[dict(PROFILE)], create=True):
        w = W.AgentChatWidget(session_factory=factory)
        app.processEvents()

        # 斜杠候选弹层
        w.input_edit.setPlainText("/")
        app.processEvents()
        check("输入 / 弹出全部候选",
              not w.slash_popup.isHidden()
              and w.slash_popup.list_widget.count() == len(W._SLASH_COMMANDS),
              str(w.slash_popup.list_widget.count()))
        w.input_edit.setPlainText("/fi")
        app.processEvents()
        check("候选按前缀过滤", not w.slash_popup.isHidden()
              and w.slash_popup.current_command() == "/file",
              str(w.slash_popup.current_command()))
        w._insert_slash_command("/file")
        check("带参命令插入占位并收起弹层",
              w.input_edit.toPlainText() == "/file " and not w.slash_popup.isVisible())

        # /help（完整命令直接按 Enter 执行）
        w.input_edit.setPlainText("/help")
        app.processEvents()
        check("完整命令候选可见", not w.slash_popup.isHidden()
              and w.slash_popup.current_command() == "/help")
        QTest.keyClick(w.input_edit, Qt.Key.Key_Return)
        app.processEvents()
        plain = w.chat_browser.toPlainText()
        check("/help 输出命令表", "斜杠命令" in plain and "/tool" in plain and len(runs) == 0)
        check("完整命令 Enter 后候选收起", w.slash_popup.isHidden())
        check("/help 清空输入框", w.input_edit.toPlainText() == "")

        # /think /permission
        w.input_edit.setPlainText("/think high")
        w.send_btn.click()
        app.processEvents()
        check("/think high 生效", w._thinking_enabled and w._thinking_level == "high"
              and cfg_state.get("thinking_enabled") is True
              and cfg_state.get("thinking_level") == "high")
        w.input_edit.setPlainText("/permission readonly")
        w.send_btn.click()
        app.processEvents()
        check("/permission readonly 生效", w._permission_mode == "readonly"
              and cfg_state.get("permission_mode") == "readonly")
        w.input_edit.setPlainText("/permission auto")
        w.send_btn.click()
        app.processEvents()
        check("/permission auto 生效", w._permission_mode == "auto")

        # /model（不真正写 profiles）
        picked = []
        with patch.object(w, "_set_active_model_name",
                          side_effect=lambda name: picked.append(name) or True):
            w.input_edit.setPlainText("/model 测试模型")
            w.send_btn.click()
            app.processEvents()
        check("/model 切换模型", picked == ["测试模型"])

        # /file + 发送附件
        w.input_edit.setPlainText(f'/file "{attach_path}"')
        w.send_btn.click()
        app.processEvents()
        check("/file 加载附件",
              len(w._attachments) == 1 and w._attachments[0]["name"] == "attach_demo.txt"
              and not w.attachments_frame.isHidden(),
              str(w._attachments))
        check("附件卡片显示文件名",
              any("attach_demo.txt" in b.text() for b in
                  [w.attachment_layout.itemAt(i).widget() for i in range(w.attachment_layout.count())
                   if w.attachment_layout.itemAt(i).widget() is not None]))

        w.input_edit.setPlainText("请总结附件")
        w.send_btn.click()
        ok = _wait_until(app, lambda: not w.is_running, timeout=5.0)
        check("附件消息发送完成", ok and len(runs) == 1, str(len(runs)))
        check("附件内容注入模型消息",
              runs and "请总结附件" in runs[-1]["message"]
              and "报文内容：68 0E 00 16" in runs[-1]["message"],
              runs[-1]["message"][:120] if runs else "")
        check("发送后附件清空并隐藏",
              w._attachments == [] and w.attachments_frame.isHidden())
        user_entries = [e for e in w._entries if e.get("kind") == "user"]
        check("用户气泡记录附件名",
              user_entries and user_entries[-1].get("attachments") == ["attach_demo.txt"],
              str(user_entries[-1] if user_entries else None))
        plain_rendered = w.chat_browser.toPlainText()
        qss = w.styleSheet().lower()
        user_bubble = w.findChild(QFrame, "agentUserBubble")
        assistant_bubble = w.findChild(QFrame, "agentAssistantBubble")
        check("消息使用真实可圆角的气泡控件",
              user_bubble is not None and assistant_bubble is not None
              and "qframe#agentuserbubble" in qss
              and "border-radius: 14px" in qss
              and "#eff6ff" in qss
              and "请总结附件" in plain_rendered,
              str((user_bubble is not None, assistant_bubble is not None)))
        user_avatar = w._avatar_pixmap("user")
        ai_avatar = w._avatar_pixmap("assistant")
        user_img = user_avatar.toImage()
        user_avatar_label = w.findChild(QLabel, "agentUserAvatar")
        assistant_avatar_label = w.findChild(QLabel, "agentAssistantAvatar")
        check("我和 AI 头像为圆形图标并带文字",
              not user_avatar.isNull() and not ai_avatar.isNull()
              and user_img.pixelColor(0, 0).alpha() == 0
              and user_img.pixelColor(22, 22).alpha() > 0
              and user_avatar_label is not None
              and assistant_avatar_label is not None
              and not user_avatar_label.pixmap().isNull()
              and not assistant_avatar_label.pixmap().isNull())

        # 拖放文件 + 二进制拒绝
        w._on_files_dropped([str(attach_path2)])
        app.processEvents()
        check("拖入文本文件成为附件",
              len(w._attachments) == 1 and w._attachments[0]["name"] == "attach_demo2.log")
        err = w._add_attachment(str(bin_path))
        check("二进制文件被拒绝", bool(err) and len(w._attachments) == 1, str(err))
        w._remove_attachment(0)
        app.processEvents()
        check("移除附件后隐藏附件栏", w._attachments == [] and w.attachments_frame.isHidden())

        # /skill
        w.input_edit.setPlainText("/skill list")
        w.send_btn.click()
        app.processEvents()
        check("/skill list 列出技能", "nanwang-protocol" in w.chat_browser.toPlainText())
        w.input_edit.setPlainText("/skill nanwang-protocol")
        w.send_btn.click()
        app.processEvents()
        check("/skill 指定待发送技能",
              w._pending_skill is not None and not w.skill_chip.isHidden()
              and "nanwang-protocol" in w.skill_chip.text())
        w.input_edit.setPlainText("请继续")
        w.send_btn.click()
        ok = _wait_until(app, lambda: not w.is_running, timeout=5.0)
        check("待发送技能随下一条消息注入",
              ok and len(runs) == 2 and "【使用技能：nanwang-protocol】" in runs[-1]["message"]
              and w._pending_skill is None and w.skill_chip.isHidden())
        w.input_edit.setPlainText("/skill nanwang-protocol 请解析")
        w.send_btn.click()
        ok = _wait_until(app, lambda: not w.is_running, timeout=5.0)
        check("/skill 带问题立即发送",
              ok and len(runs) == 3 and "【使用技能：nanwang-protocol】" in runs[-1]["message"]
              and "请解析" in runs[-1]["message"])

        # /tool list + 直接调用只读工具
        w.input_edit.setPlainText("/tool list")
        w.send_btn.click()
        app.processEvents()
        check("/tool list 列出工具",
              "可用工具" in w.chat_browser.toPlainText()
              and "list_protocols" in w.chat_browser.toPlainText())
        w.input_edit.setPlainText("/tool list_protocols {}")
        w.send_btn.click()
        ok = _wait_until(
            app,
            lambda: not w.is_running and any(
                e.get("kind") == "tool" and e.get("status") in ("ok", "failed")
                for e in w._entries
            ),
            timeout=8.0,
        )
        tool_entries = [e for e in w._entries if e.get("kind") == "tool"]
        check("/tool 直接调用可读工具", ok and tool_entries
              and tool_entries[-1].get("name") == "list_protocols"
              and tool_entries[-1].get("status") == "ok",
              str(tool_entries[-1] if tool_entries else None))
        check("工具卡片显示成功",
              "成功" in w.chat_browser.toPlainText() or "list_protocols" in w.chat_browser.toPlainText())

        # 只读模式拦截写工具
        w.input_edit.setPlainText("/permission readonly")
        w.send_btn.click()
        app.processEvents()
        before_tools = len([e for e in w._entries if e.get("kind") == "tool"])
        w.input_edit.setPlainText('/tool save_test_case {"name":"x","steps":[]}')
        w.send_btn.click()
        app.processEvents()
        after_tools = len([e for e in w._entries if e.get("kind") == "tool"])
        check("只读模式拦截直接写工具",
              after_tools == before_tools
              and any(e.get("kind") == "info" and "只读模式禁止写操作" in e.get("text", "")
                      for e in w._entries))
        w.input_edit.setPlainText("/permission ask")
        w.send_btn.click()
        app.processEvents()

        # /context 打开详情（mock exec 以免模态阻塞）
        opened = []
        with patch.object(W.AgentContextDialog, "exec",
                          lambda self: opened.append(self.text_view.toPlainText()) or 0):
            w.input_edit.setPlainText("/context")
            w.send_btn.click()
            app.processEvents()
        check("/context 打开上下文详情", opened and "【模型】" in opened[0])

        # 未知命令 + /new
        w.input_edit.setPlainText("/no-such-cmd")
        w.send_btn.click()
        app.processEvents()
        check("未知命令给提示", any(e.get("kind") == "info" and "未知命令" in e.get("text", "")
                                   for e in w._entries))
        w.input_edit.setPlainText("/new")
        w.send_btn.click()
        app.processEvents()
        check("/new 清空对话", w._entries == [] and w.history == []
              and "有什么可以帮你" in w.chat_browser.toPlainText())

        log_path = Path(SANDBOX_DIR) / "agent_chat_log.jsonl"
        records = []
        if log_path.is_file():
            records = [
                json.loads(line)
                for line in log_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        kinds = {r.get("kind") for r in records}
        check("交互日志持久化为 JSONL",
              log_path.is_file()
              and {"command", "user", "assistant", "tool_call", "tool_result", "info"} <= kinds
              and all(r.get("ts") for r in records),
              str(kinds))
        check("日志记录用户附件与助手回复",
              any(r.get("kind") == "user" and r.get("text") == "请总结附件"
                  and r.get("attachments") == ["attach_demo.txt"] for r in records)
              and any(r.get("kind") == "assistant" and r.get("text") == "收到"
                      for r in records))
        w.shutdown()


def test_streaming_scroll_and_tool_collapse(app):
    print("== [11] 流式平滑渲染 / 顺滑滚动 / 工具折叠 ==")
    with _runtime_patch():
        w = W.AgentChatWidget()
        app.processEvents()
        w._entries.append({"kind": "user", "text": "请解析测试", "run": 1})
        w._render_conversation()
        check("流式开始前用户消息可见",
              "请解析测试" in w.chat_browser.toPlainText())

        # 连续 delta 只安排一次定时渲染，不立刻清屏
        for ch in "ABCDEF":
            w._on_worker_event({"type": "assistant_delta", "text": ch})
        check("连续 delta 合并到流式定时渲染",
              w._stream_timer.isActive()
              and w._entries[-1].get("streaming") is True
              and w._entries[-1].get("text") == "ABCDEF")
        check("流式期间界面不清空",
              "请解析测试" in w.chat_browser.toPlainText())
        w._flush_stream_render()
        check("流式刷新显示递增内容",
              "ABCDEF" in w.chat_browser.toPlainText()
              and "请解析测试" in w.chat_browser.toPlainText())
        bubble_views = w.findChildren(W._BubbleTextView)
        check("气泡文本留足底边余量且跟随主题文字色",
              bool(bubble_views)
              and all(
                  v.viewport().height() >= int(v.document().size().height()) + 8
                  and v.palette().color(QPalette.ColorRole.Text).name()
                  == w._palette["text"]
                  for v in bubble_views
              ),
              str([(v.height(), v.document().size().height(),
                    v.palette().color(QPalette.ColorRole.Text).name())
                   for v in bubble_views]))
        w._cancel_stream_render()

        # 工具卡片默认折叠，点击锚点可展开/收起
        w._on_worker_event({
            "type": "tool_call", "id": "t1", "name": "parse_frame",
            "arguments": {"protocol": 0, "frame_hex": "68 0E"},
        })
        w._on_worker_event({
            "type": "tool_result", "id": "t1", "name": "parse_frame",
            "ok": True, "summary": "解析成功，字段 3 个",
        })
        tool_idx = next(
            i for i, e in enumerate(w._entries) if e.get("kind") == "tool"
        )
        collapsed_plain = w.chat_browser.toPlainText()
        tool_qss = w.styleSheet().lower()
        check("工具卡片为圆角卡片",
              w.findChild(QFrame, "agentToolCard") is not None
              and "qframe#agenttoolcard" in tool_qss
              and "border-radius: 14px" in tool_qss)
        check("工具卡片默认折叠",
              w._entries[tool_idx].get("collapsed") is True
              and "parse_frame" in collapsed_plain
              and "成功" in collapsed_plain
              and "▸" in collapsed_plain
              and '"protocol":0' not in collapsed_plain)
        w._on_anchor_clicked(QUrl(f"tooltoggle:{tool_idx}"))
        app.processEvents()
        expanded_plain = w.chat_browser.toPlainText()
        check("点击工具卡片展开参数与详情",
              w._entries[tool_idx].get("collapsed") is False
              and "▾" in expanded_plain
              and "protocol" in expanded_plain
              and "68 0E" in expanded_plain
              and "字段 3 个" in expanded_plain)
        w._on_anchor_clicked(QUrl(f"tooltoggle:{tool_idx}"))
        app.processEvents()
        check("再次点击工具卡片收起",
              w._entries[tool_idx].get("collapsed") is True
              and "▸" in w.chat_browser.toPlainText())

        # 长对话自动滚动：平滑跟随底部
        w._entries = [
            {"kind": "assistant", "text": f"段落 {i} " + ("内容 " * 30), "run": 1}
            for i in range(36)
        ]
        w.resize(900, 360)
        w.show()
        app.processEvents()
        w._auto_scroll_enabled = True
        w._render_conversation()
        app.processEvents()
        bar = w.chat_browser.verticalScrollBar()
        check("长内容产生滚动条", bar is not None and bar.maximum() > 100,
              str(bar.maximum() if bar else None))
        reached = _wait_until(
            app, lambda: bar.value() >= bar.maximum(), timeout=2.0
        )
        check("自动滚动平滑到达底部", reached,
              f"{bar.value()}/{bar.maximum()}")
        if bar is not None:
            bar.setValue(0)
            app.processEvents()
        w._auto_scroll_enabled = False
        w._entries.append({"kind": "assistant", "text": "追加内容", "run": 1})
        w._render_conversation()
        app.processEvents()
        check("用户上滚后不强行拉回底部", bar is not None and bar.value() <= 5,
              str(bar.value() if bar else None))
        w.hide()
        w.shutdown()


def test_incremental_render_no_flicker(app):
    print("== [12] 增量渲染防闪烁（已有行/卡片对象不重建）==")
    with _runtime_patch():
        w = W.AgentChatWidget()
        app.processEvents()
        w._entries = [
            {"kind": "user", "text": "读取 COM16 的详细版本", "run": 1},
            {"kind": "assistant", "text": "我先打开串口。", "streaming": False, "run": 1},
        ]
        w._render_conversation()
        app.processEvents()
        user_row = w._row_widgets[0]
        assistant_row = w._row_widgets[1]
        assistant_view = w._assistant_views[1]

        w._on_worker_event({
            "type": "tool_call", "id": "serial-1", "name": "serial_open",
            "arguments": {"port": "COM16", "baudrate": 9600, "parity": "E"},
        })
        app.processEvents()
        tool_idx = next(
            i for i, e in enumerate(w._entries) if e.get("kind") == "tool"
        )
        card_refs = w._tool_cards[tool_idx]
        card_obj = card_refs["card"]
        check("新增工具卡片时已有消息行不重建",
              w._row_widgets[0] is user_row
              and w._row_widgets[1] is assistant_row
              and w._assistant_views[1] is assistant_view)

        w._on_worker_event({
            "type": "tool_result", "id": "serial-1", "name": "serial_open",
            "ok": True, "summary": "已打开 COM16 @ 9600 偶校验",
        })
        app.processEvents()
        check("工具结果原地更新同一张卡片",
              w._tool_cards[tool_idx]["card"] is card_obj
              and "成功" in w._tool_cards[tool_idx]["status"].text()
              and "COM16" in w._tool_cards[tool_idx]["preview"].text())
        check("工具结果刷新不动已有消息行",
              w._row_widgets[0] is user_row
              and w._row_widgets[1] is assistant_row
              and w._assistant_views[1] is assistant_view)

        w._entries.append({
            "kind": "assistant",
            "text": "正在读取版本",
            "streaming": True,
            "run": 1,
        })
        w._render_conversation()
        app.processEvents()
        stream_idx = len(w._entries) - 1
        stream_view = w._assistant_views[stream_idx]
        for ch in "信息":
            w._on_worker_event({"type": "assistant_delta", "text": ch})
        w._flush_stream_render()
        app.processEvents()
        check("流式增量只更新最后一条气泡",
              w._assistant_views[stream_idx] is stream_view
              and "正在读取版本信息" in stream_view.toPlainText()
              and w._row_widgets[0] is user_row
              and w._row_widgets[1] is assistant_row
              and w._tool_cards[tool_idx]["card"] is card_obj)
        w.shutdown()


def test_activity_indicator_animation(app):
    print("== [13] 运行态活动指示（旋转图标 / 用时 / 原地更新）==")
    gate1 = threading.Event()
    gate2 = threading.Event()
    gate3 = threading.Event()
    gate4 = threading.Event()

    class BlockingSession:
        def __init__(self, profile, config, on_event, confirm_write):
            self.on_event = on_event

        def run(self, user_message, history=None, stop_event=None):
            gate1.wait(3)
            self.on_event({"type": "assistant_delta", "text": "我先打开串口"})
            gate2.wait(3)
            self.on_event(
                {"type": "assistant_complete", "content": "我先打开串口"}
            )
            self.on_event({
                "type": "tool_call",
                "id": "t1",
                "name": "serial_open",
                "arguments": {"port": "COM16"},
            })
            gate3.wait(3)
            self.on_event({
                "type": "tool_result",
                "id": "t1",
                "name": "serial_open",
                "ok": True,
                "summary": "已打开 COM16",
            })
            gate4.wait(3)
            self.on_event({"type": "assistant_delta", "text": "串口已打开"})
            self.on_event({"type": "assistant_complete", "content": "串口已打开"})
            self.on_event({"type": "final", "content": "串口已打开"})
            msgs = copy.deepcopy(history or []) + [
                {"role": "user", "content": user_message},
                {"role": "assistant", "content": "串口已打开"},
            ]
            return {
                "ok": True,
                "content": "串口已打开",
                "messages": msgs,
                "error": None,
                "tool_calls": [],
            }

    def factory(profile, config, on_event, confirm_write):
        return BlockingSession(profile, config, on_event, confirm_write)

    with _runtime_patch():
        w = W.AgentChatWidget(session_factory=factory)
        app.processEvents()
        check("空闲时状态图标未旋转",
              not w.status_spinner.is_active()
              and not w._activity_timer.isActive()
              and w.status_elapsed.isHidden())

        w.input_edit.setPlainText("读取 COM16 版本")
        w.send_btn.click()
        check("发送后状态图标立即旋转",
              w.is_running and w.status_spinner.is_active()
              and w._activity_timer.isActive())
        check("状态栏显示已用时间",
              not w.status_elapsed.isHidden()
              and w.status_elapsed.text().endswith("s"),
              w.status_elapsed.text())
        idx = len(w._entries) - 1
        strip = w._assistant_activity.get(idx)
        check("发送后立即出现思考占位气泡",
              w._entries[idx].get("kind") == "assistant"
              and w._entries[idx].get("streaming") is True
              and w._entries[idx].get("text") == ""
              and "正在思考…" in w.chat_browser.toPlainText())
        check("占位气泡内显示旋转图标",
              strip is not None and strip.spinner.is_active()
              and not strip.isHidden())
        row_obj = w._row_widgets[idx]
        view_obj = w._assistant_views[idx]

        f0 = w.status_spinner.frame
        s0 = strip.spinner.frame if strip is not None else 0
        w._run_started_at = time.monotonic() - 2.0
        for _ in range(3):
            w._on_activity_tick()
        check("旋转图标帧持续推进",
              w.status_spinner.frame != f0
              and strip is not None and strip.spinner.frame != s0,
              f"{w.status_spinner.frame}/{strip.spinner.frame if strip else None}")
        check("活动条用时实时更新",
              strip is not None and strip.elapsed_label.text().endswith("s"),
              strip.elapsed_label.text() if strip is not None else "")

        gate1.set()
        check("首个 delta 到达后同一气泡显示文本",
              _wait_until(
                  app, lambda: "我先打开串口" in w.chat_browser.toPlainText()
              ))
        check("占位态→文本态不重建同一行",
              w._row_widgets[idx] is row_obj
              and w._assistant_views[idx] is view_obj)
        check("文本出现后隐藏旋转活动条", _wait_until(
            app,
            lambda: strip is not None and strip.isHidden()
            and not strip.spinner.is_active(),
        ))

        gate2.set()
        check("工具调用卡片出现",
              _wait_until(app, lambda: len(w._tool_cards) >= 1))
        tool_idx = next(iter(w._tool_cards))
        refs = w._tool_cards[tool_idx]
        card_obj = refs["card"]
        spinner = refs.get("spinner")
        icon = refs.get("status_icon")
        check("工具执行中显示旋转图标",
              spinner is not None and spinner.is_active()
              and not spinner.isHidden()
              and icon is not None and icon.isHidden())
        tf0 = spinner.frame if spinner is not None else 0
        w._on_activity_tick()
        check("工具执行图标帧推进",
              spinner is not None and spinner.frame != tf0)
        check("追加工具卡片不动已有助手行",
              w._row_widgets[idx] is row_obj)

        gate3.set()
        check("工具完成后切换为成功勾图标",
              _wait_until(
                  app,
                  lambda: not w._tool_cards[tool_idx]["spinner"].is_active()
                  and not w._tool_cards[tool_idx]["status_icon"].isHidden(),
              ))
        refs = w._tool_cards[tool_idx]
        check("工具卡片原地更新同一控件",
              refs["card"] is card_obj
              and "成功" in refs["status"].text())
        check("工具成功后显示完成图标",
              not refs["status_icon"].pixmap().isNull()
              and refs["spinner"].isHidden())
        check("工具结果后重新出现思考占位",
              _wait_until(
                  app,
                  lambda: bool(w._entries)
                  and w._entries[-1].get("kind") == "assistant"
                  and bool(w._entries[-1].get("streaming"))
                  and not str(w._entries[-1].get("text") or "").strip(),
                  timeout=2.0,
              ))
        check("工具完成后仍保持运行态定位",
              w.is_running and w.status_spinner.is_active())

        gate4.set()
        check("会话完成后停止动效", _wait_until(
            app, lambda: not w.is_running and not w.status_spinner.is_active()))
        check("完成后活动定时器停止且用时隐藏",
              not w._activity_timer.isActive()
              and w.status_elapsed.isHidden()
              and w.status_label.text() == "就绪")
        check("完成后无残留思考占位",
              not any(
                  e.get("kind") == "assistant" and e.get("streaming")
                  and not str(e.get("text") or "").strip()
                  for e in w._entries
              ))

        # 撤回临时占位行不触发整段重建
        keep_row = w._row_widgets[0]
        w._entries.append(
            {"kind": "assistant", "text": "", "streaming": True, "run": 99}
        )
        w._render_conversation()
        app.processEvents()
        p_idx = len(w._entries) - 1
        p_row = w._row_widgets[p_idx]
        w._entries.pop()
        w._render_conversation()
        app.processEvents()
        check("撤回临时占位行不重建已有行",
              w._row_widgets[0] is keep_row
              and len(w._row_widgets) == p_idx
              and all(row is not p_row for row in w._row_widgets))

        # 占位行被错误行替换时也只替换该行
        w._entries.append(
            {"kind": "assistant", "text": "", "streaming": True, "run": 99}
        )
        w._render_conversation()
        app.processEvents()
        w._entries[-1] = {"kind": "error", "text": "模拟错误", "run": 99}
        w._render_conversation()
        app.processEvents()
        check("占位行替换为错误行不重建其他行",
              w._row_widgets[0] is keep_row
              and "模拟错误" in w.chat_browser.toPlainText())

        w._run_started_at = time.monotonic() - 65
        check("用时格式分钟秒",
              w._elapsed_text() == "1m05s", w._elapsed_text())
        w._run_started_at = None
        w.shutdown()


def test_agent_md_gui(app):
    print("== [14] agent.md 启动加载 / 上下文展示 / /experience 命令 ==")
    if AC is None:
        global SKIP
        SKIP += 1
        print("  [SKIPPED] agent_core 无法导入")
        return
    custom_md = SANDBOX_DIR / "agent_gui_test" / "agent.md"
    if custom_md.parent.exists():
        for f in custom_md.parent.rglob("*"):
            if f.is_file():
                try:
                    f.unlink()
                except OSError:
                    pass
    cfg = _default_config(
        agent_md={
            "enabled": True,
            "auto_learn": True,
            "path": str(custom_md),
            "max_chars": 6000,
            "detail_inline_chars": 50,
        }
    )
    with _runtime_patch(config=cfg):
        w = W.AgentChatWidget(get_context=lambda: {"protocol": "南网协议"})
        app.processEvents()
        check("启动时自动创建 agent.md",
              custom_md.is_file()
              and "核心工作规范" in custom_md.read_text(encoding="utf-8"),
              str(custom_md))
        snap = w._context_snapshot()
        check("上下文快照含 agent_md 状态",
              snap.get("agent_md", {}).get("path") == str(custom_md)
              and snap.get("agent_md", {}).get("experience_count") == 0,
              str(snap.get("agent_md")))
        text = w._context_dialog_text()
        check("上下文详情显示 Agent 经验文件段",
              "【Agent 经验文件（agent.md）】" in text and str(custom_md) in text)
        tool_names = [getattr(t, "name", "") for t in w._get_builtin_tools()]
        check("内置工具含经验检索/记录工具",
              all(n in tool_names for n in
                  ("experience_search", "experience_get", "experience_list", "experience_add")),
              str(tool_names[-6:]))

        # 预置一条长详情经验（自动进入经验库），测试 /experience list/search/show
        store = AC.AgentMdStore(str(custom_md), detail_inline_chars=50)
        rec = store.record_experience(
            "国网 CCO 详细版本用 240:62",
            detail="国网协议(7) 扩展命令 240:62（AFN=F0H F62），不要使用南网 E800F032；长详情应进入经验库目录并由摘要触发检索。",
            tags="国网,CCO",
            triggers="CCO 详细版本,240:62",
        )
        eid = rec["item"]["id"]
        check("预置经验自动外置到经验库", rec["item"]["external"] is True)

        w.input_edit.setPlainText("/experience list")
        w.send_btn.click()
        app.processEvents()
        plain_list = w.chat_browser.toPlainText()
        check("/experience list 列出路径与条目",
              "agent.md 经验库" in plain_list and "国网 CCO 详细版本用 240:62" in plain_list)

        w.input_edit.setPlainText("/experience search CCO 详细版本")
        w.send_btn.click()
        app.processEvents()
        plain_search = w.chat_browser.toPlainText()
        check("/experience search 命中条目", "经验检索" in plain_search and eid in plain_search)

        w.input_edit.setPlainText(f"/experience show {eid}")
        w.send_btn.click()
        app.processEvents()
        plain_show = w.chat_browser.toPlainText()
        check("/experience show 显示经验库详情",
              "国网 CCO 详细版本用 240:62" in plain_show
              and "不要使用南网 E800F032" in plain_show)

        w.input_edit.setPlainText("/experience add 解析结果必须完整展示全部字段")
        w.send_btn.click()
        app.processEvents()
        check("/experience add 新增经验并提示",
              any(e.get("kind") == "info" and "已记录经验" in e.get("text", "")
                  for e in w._entries))

        # 设置对话框读写 agent_md 配置
        dlg = W.AgentSettingsDialog(config=copy.deepcopy(cfg))
        check("设置对话框回显 agent_md 开关",
              dlg.agent_md_cb.isChecked() and dlg.agent_md_auto_cb.isChecked())
        dlg.agent_md_auto_cb.setChecked(False)
        res_cfg = dlg.result_config()
        check("设置对话框写回 agent_md.auto_learn",
              res_cfg.get("agent_md", {}).get("auto_learn") is False
              and res_cfg.get("agent_md", {}).get("path") == str(custom_md))
        dlg.close()
        w.shutdown()


def main():
    print("=" * 64)
    print("AI 助手桌面面板回归（offscreen）")
    print(f"沙箱目录: {SANDBOX_DIR}")
    print("=" * 64)

    app = QApplication.instance() or QApplication([])
    test_render_markdown()
    test_toolbar_and_settings(app)
    test_fake_session_flow(app)
    test_input_keys()
    test_confirm_write_cross_thread(app)
    test_stop_and_shutdown(app)
    test_default_factory_context(app)
    test_agent_session_integration(app)
    test_preferences_and_context(app)
    test_slash_commands_attachments(app)
    test_streaming_scroll_and_tool_collapse(app)
    test_incremental_render_no_flicker(app)
    test_activity_indicator_animation(app)
    test_agent_md_gui(app)

    print()
    print("=" * 64)
    print(f"PASS={PASS} FAIL={FAIL}" + (f" SKIP={SKIP}" if SKIP else ""))
    print("=" * 64)
    sys.stdout.flush()
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
