# -*- coding: utf-8 -*-
"""桌面端 AI 助手面板（PySide6）。

本模块只依赖 ``agent_core`` 的冻结契约（在发送时懒导入），测试可注入
``session_factory`` 替换为假会话。网络/模型调用全部在 ``AgentWorker`` 线程中执行，
UI 线程只处理 Qt 信号。
"""

from __future__ import annotations

import copy
import html
import json
import re
import threading
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

import thread_registry


_CONFIRM_TIMEOUT_SECONDS = 180
_MAX_ARGS_CHARS = 240
_MAX_SUMMARY_CHARS = 480
_FALLBACK_AGENT_CONFIG: Dict[str, Any] = {"auto_approve_writes": False}

# 关闭时若等待超时仍存活的线程对象，必须保留强引用防止 QThread 被析构。
_ORPHAN_WORKERS: set = set()


# ═══════════════════════════════════════════════════════════
# Markdown → QTextBrowser HTML
# ═══════════════════════════════════════════════════════════

_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_UL_RE = re.compile(r"^\s*[-*+]\s+(.*)$")
_OL_RE = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_TABLE_SEP_CELL_RE = re.compile(r"^:?-{3,}:?$")


def _escape(text: Any) -> str:
    return html.escape(str(text if text is not None else ""), quote=True)


def _render_inline(text: str) -> str:
    """转义并渲染行内 Markdown（行内码、粗体）。"""
    out: List[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "`":
            j = text.find("`", i + 1)
            if j > i + 1:
                out.append("<code>" + _escape(text[i + 1:j]) + "</code>")
                i = j + 1
                continue
            out.append("`")
            i += 1
            continue
        if text.startswith("**", i):
            j = text.find("**", i + 2)
            if j > i + 2:
                out.append("<b>" + _render_inline(text[i + 2:j]) + "</b>")
                i = j + 2
                continue
            out.append("**")
            i += 2
            continue
        next_tick = text.find("`", i + 1)
        next_bold = text.find("**", i + 1)
        candidates = [p for p in (next_tick, next_bold) if p != -1]
        j = min(candidates) if candidates else n
        out.append(_escape(text[i:j]))
        i = j
    return "".join(out)


def _split_table_row(line: str) -> List[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    marker = "\x00"
    s = s.replace("\\|", marker)
    return [cell.strip().replace(marker, "|") for cell in s.split("|")]


def _is_table_separator(line: str) -> bool:
    if "|" not in line:
        return False
    cells = _split_table_row(line)
    return len(cells) >= 2 and all(_TABLE_SEP_CELL_RE.match(c) for c in cells)


def render_markdown(text: Any) -> str:
    """把助手输出安全地渲染为 QTextBrowser 可显示的 HTML。

    支持：HTML 转义、围栏代码块、标题、粗体、行内码、无序/有序列表、
    管道表格与普通换行。不支持原始 HTML（一律转义）。
    """
    if text is None:
        return ""
    source = str(text).replace("\r\n", "\n").replace("\r", "\n")
    if not source.strip():
        return ""
    lines = source.split("\n")
    blocks: List[str] = []
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            fence = fence_match.group(1)
            fence_char = fence[0]
            fence_len = len(fence)
            close_re = re.compile(
                r"^\s*" + re.escape(fence_char) + "{" + str(fence_len) + r",}\s*$"
            )
            code_lines: List[str] = []
            i += 1
            while i < n and not close_re.match(lines[i]):
                code_lines.append(lines[i])
                i += 1
            if i < n:
                i += 1
            blocks.append(
                "<pre><code>" + _escape("\n".join(code_lines)) + "</code></pre>"
            )
            continue

        if not line.strip():
            i += 1
            continue

        heading_match = _HEADING_RE.match(line)
        if heading_match:
            level = len(heading_match.group(1))
            blocks.append(
                f"<h{level}>" + _render_inline(heading_match.group(2)) + f"</h{level}>"
            )
            i += 1
            continue

        if "|" in line and i + 1 < n and _is_table_separator(lines[i + 1]):
            headers = _split_table_row(line)
            cols = len(headers)
            rows: List[List[str]] = []
            i += 2
            while i < n and lines[i].strip() and "|" in lines[i]:
                if _FENCE_RE.match(lines[i]) or _HEADING_RE.match(lines[i]):
                    break
                rows.append(_split_table_row(lines[i]))
                i += 1
            parts = ['<table border="1" cellspacing="0" cellpadding="4">', "<tr>"]
            for cell in headers:
                parts.append("<th>" + _render_inline(cell) + "</th>")
            parts.append("</tr>")
            for row in rows:
                padded = (row + [""] * cols)[:cols]
                parts.append("<tr>")
                for cell in padded:
                    parts.append("<td>" + _render_inline(cell) + "</td>")
                parts.append("</tr>")
            parts.append("</table>")
            blocks.append("".join(parts))
            continue

        ul_match = _UL_RE.match(line)
        ol_match = _OL_RE.match(line)
        if ul_match or ol_match:
            ordered = ol_match is not None
            item_re = _OL_RE if ordered else _UL_RE
            tag = "ol" if ordered else "ul"
            items: List[str] = []
            while i < n:
                item_match = item_re.match(lines[i])
                if not item_match:
                    break
                items.append("<li>" + _render_inline(item_match.group(1)) + "</li>")
                i += 1
            blocks.append(f"<{tag}>" + "".join(items) + f"</{tag}>")
            continue

        para = [line]
        i += 1
        while i < n and lines[i].strip():
            nxt = lines[i]
            if (
                _FENCE_RE.match(nxt)
                or _HEADING_RE.match(nxt)
                or _UL_RE.match(nxt)
                or _OL_RE.match(nxt)
            ):
                break
            if "|" in nxt and i + 1 < n and _is_table_separator(lines[i + 1]):
                break
            para.append(nxt)
            i += 1
        blocks.append("<p>" + "<br>".join(_render_inline(x) for x in para) + "</p>")

    return "".join(blocks)


# ═══════════════════════════════════════════════════════════
# 后台工作线程
# ═══════════════════════════════════════════════════════════

class AgentWorker(QThread):
    """在后台运行一次 ``AgentSession.run``，事件与结果经 Qt 信号回主线程。"""

    event = Signal(object)
    done = Signal(object)

    def __init__(self, session, user_message, history, stop_event=None):
        super().__init__()
        self.session = session
        self.user_message = user_message
        self.history = history
        self.stop_event = stop_event if stop_event is not None else threading.Event()
        try:
            thread_registry.track(self, "AgentChatWorker")
        except Exception:
            pass

    def stop(self):
        self.stop_event.set()

    def run(self):
        try:
            result = self.session.run(
                self.user_message,
                history=self.history,
                stop_event=self.stop_event,
            )
        except Exception as exc:  # noqa: BLE001 - 工作线程异常必须转成结果返回 UI
            message = str(exc) or type(exc).__name__
            self.event.emit({"type": "error", "message": message})
            result = {
                "ok": False,
                "content": "",
                "messages": self.history,
                "error": message,
                "tool_calls": [],
            }
        if not isinstance(result, dict):
            result = {
                "ok": False,
                "content": "",
                "messages": self.history,
                "error": "会话返回格式异常",
                "tool_calls": [],
            }
        self.done.emit(result)


# ═══════════════════════════════════════════════════════════
# 输入控件（Enter 发送、Shift+Enter 换行）
# ═══════════════════════════════════════════════════════════

class ChatInputEdit(QPlainTextEdit):
    send_requested = Signal()

    def keyPressEvent(self, event: QKeyEvent):
        key = event.key()
        modifiers = event.modifiers()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            modifiers & Qt.KeyboardModifier.ShiftModifier
        ):
            event.accept()
            self.send_requested.emit()
            return
        super().keyPressEvent(event)


# ═══════════════════════════════════════════════════════════
# 设置对话框
# ═══════════════════════════════════════════════════════════

class AgentSettingsDialog(QDialog):
    """AI 助手配置（system_prompt_extra / 温度 / 工具轮数 / 开关）。"""

    def __init__(self, parent=None, config: Optional[Dict[str, Any]] = None):
        super().__init__(parent)
        if config is None:
            try:
                from agent_core import load_agent_config

                config = load_agent_config()
            except Exception:  # noqa: BLE001 - 配置读失败时回退空配置
                config = {}
        self._config: Dict[str, Any] = copy.deepcopy(dict(config or {}))
        self.setWindowTitle("AI 助手设置")
        self.setMinimumWidth(520)
        self._build_ui()
        self._load_values()

    def _build_ui(self):
        root = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(8)

        self.prompt_edit = QPlainTextEdit()
        self.prompt_edit.setPlaceholderText("例如：回答尽量简洁；优先使用表格。")
        self.prompt_edit.setMinimumHeight(96)
        form.addRow("系统提示词补充:", self.prompt_edit)

        self.temperature_spin = QDoubleSpinBox()
        self.temperature_spin.setRange(0.0, 2.0)
        self.temperature_spin.setDecimals(2)
        self.temperature_spin.setSingleStep(0.1)
        form.addRow("温度:", self.temperature_spin)

        self.max_iterations_spin = QSpinBox()
        self.max_iterations_spin.setRange(1, 50)
        form.addRow("最大工具轮数:", self.max_iterations_spin)

        self.memory_cb = QCheckBox("开启记忆")
        self.skills_cb = QCheckBox("开启技能")
        self.auto_approve_cb = QCheckBox("写操作自动批准（保存/删除测试用例不再确认）")
        self.auto_approve_cb.setToolTip(
            "勾选后，AI 调用 save_test_case / delete_test_case 会直接执行，不再弹窗确认。"
        )
        form.addRow("", self.memory_cb)
        form.addRow("", self.skills_cb)
        form.addRow("", self.auto_approve_cb)
        root.addLayout(form)

        btn_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        btn_box.button(QDialogButtonBox.StandardButton.Ok).setText("保存")
        btn_box.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        btn_box.accepted.connect(self._save)
        btn_box.rejected.connect(self.reject)
        root.addWidget(btn_box)

    def _load_values(self):
        cfg = self._config
        self.prompt_edit.setPlainText(str(cfg.get("system_prompt_extra", "") or ""))
        try:
            temperature = float(cfg.get("temperature", 0.3))
        except (TypeError, ValueError):
            temperature = 0.3
        self.temperature_spin.setValue(temperature)
        try:
            iterations = int(cfg.get("max_iterations", 8))
        except (TypeError, ValueError):
            iterations = 8
        self.max_iterations_spin.setValue(iterations)
        self.memory_cb.setChecked(bool(cfg.get("memory_enabled", True)))
        self.skills_cb.setChecked(bool(cfg.get("skills_enabled", True)))
        self.auto_approve_cb.setChecked(bool(cfg.get("auto_approve_writes", False)))

    def result_config(self) -> Dict[str, Any]:
        cfg = copy.deepcopy(self._config)
        cfg.update(
            {
                "system_prompt_extra": self.prompt_edit.toPlainText().strip(),
                "temperature": self.temperature_spin.value(),
                "max_iterations": self.max_iterations_spin.value(),
                "memory_enabled": self.memory_cb.isChecked(),
                "skills_enabled": self.skills_cb.isChecked(),
                "auto_approve_writes": self.auto_approve_cb.isChecked(),
            }
        )
        return cfg

    def _save(self):
        cfg = self.result_config()
        try:
            from agent_core import save_agent_config

            save_agent_config(cfg)
        except Exception as exc:  # noqa: BLE001 - 保存失败保持对话框打开
            QMessageBox.warning(self, "保存失败", f"无法保存 AI 助手设置：{exc}")
            return
        self._config = cfg
        self.accept()


# ═══════════════════════════════════════════════════════════
# AI 助手面板
# ═══════════════════════════════════════════════════════════

class AgentChatWidget(QWidget):
    """桌面端 AI 助手标签页。"""

    _confirm_requested = Signal(object)

    def __init__(
        self,
        parent=None,
        get_context: Optional[Callable[[], Dict[str, Any]]] = None,
        session_factory: Optional[Callable[..., Any]] = None,
    ):
        super().__init__(parent)
        self._get_context = get_context
        self._session_factory = session_factory
        self._history: List[Dict[str, Any]] = []
        self._entries: List[Dict[str, Any]] = []
        self._run_token = 0
        self._run_errors: List[str] = []
        self._running = False
        self._closing = False
        self._has_profiles = False
        self._refreshing_models = False
        self._worker: Optional[AgentWorker] = None
        self._live_workers: List[AgentWorker] = []
        self._confirm_lock = threading.Lock()
        self._pending_confirms: List[Dict[str, Any]] = []

        self._build_ui()
        self._confirm_requested.connect(
            self._on_confirm_requested,
            Qt.ConnectionType.QueuedConnection,
        )
        self.refresh_models()
        self._set_running(False)
        self._render_conversation()

    # ── UI 构建 ─────────────────────────────────────────────
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(6)
        toolbar.addWidget(QLabel("模型:"))
        self.model_combo = QComboBox()
        self.model_combo.setMinimumWidth(180)
        self.model_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.model_combo.setMinimumContentsLength(14)
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        toolbar.addWidget(self.model_combo)

        self.manage_models_btn = QPushButton("模型管理…")
        self.manage_models_btn.clicked.connect(self.open_model_manager)
        toolbar.addWidget(self.manage_models_btn)

        self.settings_btn = QPushButton("设置…")
        self.settings_btn.clicked.connect(self.open_settings)
        toolbar.addWidget(self.settings_btn)

        toolbar.addStretch()

        self.new_btn = QPushButton("新建对话")
        self.new_btn.clicked.connect(self.new_conversation)
        toolbar.addWidget(self.new_btn)

        self.stop_btn = QPushButton("停止")
        self.stop_btn.clicked.connect(self.stop)
        toolbar.addWidget(self.stop_btn)
        root.addLayout(toolbar)

        self.status_label = QLabel("就绪")
        self.status_label.setStyleSheet("color: #6b7280; font-size: 11px;")
        root.addWidget(self.status_label)

        self.chat_browser = QTextBrowser()
        self.chat_browser.setOpenExternalLinks(True)
        self.chat_browser.setMinimumHeight(240)
        root.addWidget(self.chat_browser, 1)

        input_row = QHBoxLayout()
        input_row.setSpacing(6)
        self.input_edit = ChatInputEdit()
        self.input_edit.setPlaceholderText(
            "输入问题，Enter 发送，Shift+Enter 换行"
        )
        self.input_edit.setMinimumHeight(58)
        self.input_edit.setMaximumHeight(110)
        self.input_edit.send_requested.connect(self.send_message)
        input_row.addWidget(self.input_edit, 1)

        self.send_btn = QPushButton("发送")
        self.send_btn.setMinimumWidth(72)
        self.send_btn.clicked.connect(self.send_message)
        input_row.addWidget(self.send_btn, 0, Qt.AlignmentFlag.AlignBottom)
        root.addLayout(input_row)

    # ── 模型列表 ────────────────────────────────────────────
    def refresh_models(self):
        """刷新模型下拉（MainWindow 在模型管理对话框关闭后调用）。"""
        self._refreshing_models = True
        self.model_combo.blockSignals(True)
        try:
            self.model_combo.clear()
            try:
                from agent_core import list_model_profiles

                profiles = list_model_profiles()
            except Exception as exc:  # noqa: BLE001 - 启动时不能让模型列表阻断面板
                profiles = []
                self._has_profiles = False
                self.model_combo.addItem("模型列表不可用", "")
                self.model_combo.setToolTip(str(exc))
                return

            clean_profiles = [
                p for p in (profiles or []) if isinstance(p, dict)
            ]
            self._has_profiles = bool(clean_profiles)
            if not clean_profiles:
                self.model_combo.addItem("未配置模型（点击「模型管理…」）", "")
                self.model_combo.setToolTip("请先配置 OpenAI 兼容模型 API")
                return

            active_index = 0
            for idx, profile in enumerate(clean_profiles):
                name = str(profile.get("name", "") or "").strip()
                model = str(profile.get("model", "") or "").strip()
                provider = str(profile.get("provider", "") or "").strip()
                label = name or model or f"配置 {idx + 1}"
                self.model_combo.addItem(label, name)
                tooltip_parts = [part for part in (provider, model) if part]
                if tooltip_parts:
                    self.model_combo.setItemData(
                        idx, " · ".join(tooltip_parts), Qt.ItemDataRole.ToolTipRole
                    )
                if profile.get("active") is True:
                    active_index = idx
            self.model_combo.setCurrentIndex(active_index)
            self.model_combo.setToolTip(
                self.model_combo.itemData(
                    active_index, Qt.ItemDataRole.ToolTipRole
                )
                or self.model_combo.currentText()
            )
        finally:
            self.model_combo.blockSignals(False)
            self._refreshing_models = False
            self.model_combo.setEnabled(self._has_profiles and not self._running)

    def _on_model_changed(self, index: int):
        if self._refreshing_models or self._running or self._closing:
            return
        profile_name = str(self.model_combo.itemData(index) or "").strip()
        if not profile_name:
            return
        try:
            import llm_api_manager as manager

            data = manager.load_profiles()
            if not isinstance(data, dict):
                data = {"profiles": [], "active": ""}
            data["active"] = profile_name
            manager.save_profiles(data)
        except Exception as exc:  # noqa: BLE001
            self.status_label.setText(f"切换模型失败：{exc}")
            self.refresh_models()
            return
        self.refresh_models()
        self.status_label.setText("就绪")

    def open_model_manager(self):
        if self._running or self._closing:
            return
        try:
            from llm_api_manager import LLMApiManagerDialog

            dlg = LLMApiManagerDialog(self)
            dlg.exec()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "模型管理", f"无法打开模型管理：{exc}")
        finally:
            self.refresh_models()

    def open_settings(self):
        if self._running or self._closing:
            return
        dlg = AgentSettingsDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.status_label.setText("就绪")

    # ── 对话状态 ────────────────────────────────────────────
    @property
    def history(self) -> List[Dict[str, Any]]:
        return copy.deepcopy(self._history)

    @property
    def is_running(self) -> bool:
        return self._running

    def focus_input(self):
        self.input_edit.setFocus()

    def _set_running(self, running: bool):
        self._running = bool(running)
        enabled = not self._running
        self.input_edit.setEnabled(enabled)
        self.send_btn.setEnabled(enabled)
        self.stop_btn.setEnabled(self._running)
        self.new_btn.setEnabled(enabled)
        self.settings_btn.setEnabled(enabled)
        self.manage_models_btn.setEnabled(enabled)
        self.model_combo.setEnabled(enabled and self._has_profiles)

    def new_conversation(self):
        if self._running or self._closing:
            return
        self._history = []
        self._entries = []
        self._run_errors = []
        self.input_edit.clear()
        self.status_label.setText("就绪")
        self._render_conversation()
        self.input_edit.setFocus()

    def stop(self):
        if not self._running:
            return
        self.status_label.setText("正在停止…")
        self.stop_btn.setEnabled(False)
        worker = self._worker
        if worker is not None:
            worker.stop()

    # ── 上下文 / 会话构造 ───────────────────────────────────
    def _current_context(self) -> Dict[str, Any]:
        if self._get_context is None:
            return {}
        try:
            context = self._get_context()
        except Exception:
            return {}
        return context if isinstance(context, dict) else {}

    def _load_agent_runtime(self):
        """返回 (profile, config, error)。"""
        try:
            import agent_core
        except Exception as exc:  # noqa: BLE001
            return None, dict(_FALLBACK_AGENT_CONFIG), exc
        try:
            profile = agent_core.get_active_profile()
            config = agent_core.load_agent_config()
        except Exception as exc:  # noqa: BLE001
            return None, dict(_FALLBACK_AGENT_CONFIG), exc
        if not isinstance(config, dict):
            config = dict(_FALLBACK_AGENT_CONFIG)
        return profile, config, None

    def _make_session(self, profile, config, on_event, confirm_write):
        if self._session_factory is not None:
            return self._session_factory(profile, config, on_event, confirm_write)
        from agent_core import AgentSession

        return AgentSession(
            profile=profile,
            config=config,
            on_event=on_event,
            confirm_write=confirm_write,
            context_provider=self._current_context,
        )

    # ── 发送 ────────────────────────────────────────────────
    def send_message(self):
        if self._running or self._closing:
            return
        text = self.input_edit.toPlainText().strip()
        if not text:
            return

        profile, config, load_error = self._load_agent_runtime()
        if load_error is not None and self._session_factory is None:
            self._append_error(f"无法加载 Agent 配置：{load_error}")
            return
        if (
            load_error is not None
            and self._session_factory is not None
        ):
            profile, config = None, dict(_FALLBACK_AGENT_CONFIG)
        if profile is None and self._session_factory is None:
            self._append_error("尚未配置模型，请先点击「模型管理…」添加 API 配置。")
            return

        self._run_token += 1
        run_id = self._run_token
        self._run_errors = []
        self.input_edit.clear()
        self._entries.append({"kind": "user", "text": text, "run": run_id})
        self.status_label.setText("正在思考…")
        self._set_running(True)
        self._render_conversation()

        worker_box: List[Optional[AgentWorker]] = [None]

        def on_event(event):
            worker = worker_box[0]
            if worker is not None:
                worker.event.emit(event)

        auto_approve = bool(config.get("auto_approve_writes", False))
        confirm_cb = None if auto_approve else self._confirm_write
        try:
            session = self._make_session(profile, config, on_event, confirm_cb)
            worker = AgentWorker(
                session,
                text,
                copy.deepcopy(self._history),
                threading.Event(),
            )
            worker_box[0] = worker
            worker.event.connect(
                self._on_worker_event, Qt.ConnectionType.QueuedConnection
            )
            worker.done.connect(
                self._on_worker_done, Qt.ConnectionType.QueuedConnection
            )
            worker.finished.connect(
                self._on_worker_finished, Qt.ConnectionType.QueuedConnection
            )
            self._worker = worker
            self._live_workers.append(worker)
            worker.start()
        except Exception as exc:  # noqa: BLE001
            self._append_error(f"无法启动 AI 会话：{exc}")
            self._set_running(False)
            self.status_label.setText("就绪")
            self._render_conversation()

    # ── 确认写入（worker → 主线程）─────────────────────────
    def _confirm_write(self, tool_name: str, arguments: Any) -> bool:
        """在 worker 线程调用：发信号请主线程弹 QMessageBox，阻塞等待结果。"""
        if self._closing:
            return False
        req = {
            "tool_name": str(tool_name or ""),
            "arguments": arguments,
            "approved": False,
            "event": threading.Event(),
        }
        with self._confirm_lock:
            if self._closing:
                return False
            self._pending_confirms.append(req)
        try:
            self._confirm_requested.emit(req)
            if not req["event"].wait(_CONFIRM_TIMEOUT_SECONDS):
                return False
            return bool(req["approved"])
        finally:
            with self._confirm_lock:
                if req in self._pending_confirms:
                    self._pending_confirms.remove(req)

    def _on_confirm_requested(self, req: Dict[str, Any]):
        if not isinstance(req, dict):
            return
        event = req.get("event")
        if self._closing or event is None or event.is_set():
            return
        tool_name = str(req.get("tool_name") or "")
        try:
            args_text = json.dumps(
                req.get("arguments"),
                ensure_ascii=False,
                indent=2,
                default=str,
            )
        except Exception:
            args_text = str(req.get("arguments"))
        if len(args_text) > 1600:
            args_text = args_text[:1600] + "\n…（已截断）"
        message = (
            "AI 助手请求执行写入操作：\n\n"
            f"工具：{tool_name}\n\n"
            f"参数：\n{args_text}\n\n"
            "是否允许执行？"
        )
        try:
            answer = QMessageBox.question(
                self,
                "确认写入操作",
                message,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            approved = answer == QMessageBox.StandardButton.Yes
        except Exception:
            approved = False
        if self._closing:
            approved = False
        req["approved"] = approved
        event.set()
        with self._confirm_lock:
            if req in self._pending_confirms:
                self._pending_confirms.remove(req)

    def _reject_pending_confirms(self):
        with self._confirm_lock:
            pending = list(self._pending_confirms)
            self._pending_confirms.clear()
        for req in pending:
            try:
                req["approved"] = False
                req["event"].set()
            except Exception:
                pass

    # ── worker 事件 → UI ────────────────────────────────────
    def _on_worker_event(self, event: Any):
        if self._closing or not isinstance(event, dict):
            return
        event_type = str(event.get("type") or "")
        run_id = self._run_token

        if event_type == "assistant_delta":
            piece = str(event.get("text") or "")
            if piece:
                if (
                    self._entries
                    and self._entries[-1].get("kind") == "assistant"
                    and self._entries[-1].get("streaming")
                ):
                    self._entries[-1]["text"] += piece
                else:
                    self._entries.append(
                        {
                            "kind": "assistant",
                            "text": piece,
                            "streaming": True,
                            "run": run_id,
                        }
                    )
                self._render_conversation()
            return

        if event_type == "assistant_complete":
            content = str(event.get("content") or "")
            last = self._entries[-1] if self._entries else None
            if (
                last is not None
                and last.get("kind") == "assistant"
                and last.get("streaming")
            ):
                if content:
                    last["text"] = content
                last["streaming"] = False
                if not str(last.get("text") or "").strip():
                    self._entries.pop()
            elif content:
                self._entries.append(
                    {
                        "kind": "assistant",
                        "text": content,
                        "streaming": False,
                        "run": run_id,
                    }
                )
            self._render_conversation()
            return

        if event_type == "tool_call":
            name = str(event.get("name") or "unknown")
            self._entries.append(
                {
                    "kind": "tool",
                    "id": str(event.get("id") or ""),
                    "name": name,
                    "arguments": self._format_arguments(event.get("arguments")),
                    "status": "running",
                    "summary": "",
                    "run": run_id,
                }
            )
            self.status_label.setText(f"正在调用工具 {name}…")
            self._render_conversation()
            return

        if event_type == "tool_denied":
            name = str(event.get("name") or "unknown")
            entry = self._find_tool_entry(name=name)
            if entry is None:
                entry = {
                    "kind": "tool",
                    "id": "",
                    "name": name,
                    "arguments": self._format_arguments(event.get("arguments")),
                    "status": "denied",
                    "summary": "用户拒绝执行，工具未运行",
                    "run": run_id,
                }
                self._entries.append(entry)
            else:
                entry["status"] = "denied"
                entry["summary"] = "用户拒绝执行，工具未运行"
            self.status_label.setText("正在思考…")
            self._render_conversation()
            return

        if event_type == "tool_result":
            name = str(event.get("name") or "unknown")
            tool_id = str(event.get("id") or "")
            entry = self._find_tool_entry(tool_id=tool_id, name=name)
            if entry is None:
                entry = {
                    "kind": "tool",
                    "id": tool_id,
                    "name": name,
                    "arguments": "",
                    "status": "running",
                    "summary": "",
                    "run": run_id,
                }
                self._entries.append(entry)
            ok = bool(event.get("ok"))
            if entry.get("status") != "denied" or ok:
                entry["status"] = "ok" if ok else "failed"
            summary = event.get("summary")
            if summary is None:
                summary = event.get("result")
            if isinstance(summary, (dict, list)):
                try:
                    summary = json.dumps(summary, ensure_ascii=False, default=str)
                except Exception:
                    summary = str(summary)
            entry["summary"] = str(summary or "")
            self.status_label.setText("正在思考…")
            self._render_conversation()
            return

        if event_type == "final":
            content = str(event.get("content") or "")
            if content:
                self._apply_final_content(content)
                self._render_conversation()
            return

        if event_type == "error":
            message = str(event.get("message") or event.get("error") or "未知错误")
            if message not in self._run_errors:
                self._append_error(message)
                self._run_errors.append(message)
                self._render_conversation()
            return

        if event_type == "cancelled":
            if not any(
                e.get("kind") == "info" and e.get("text") == "已停止生成"
                for e in self._entries
            ):
                self._entries.append(
                    {"kind": "info", "text": "已停止生成", "run": run_id}
                )
            self.status_label.setText("已停止")
            self._render_conversation()
            return

    def _find_tool_entry(self, tool_id: str = "", name: str = ""):
        for entry in reversed(self._entries):
            if entry.get("kind") != "tool":
                continue
            if tool_id and entry.get("id") == tool_id:
                return entry
            if not tool_id and name and entry.get("name") == name:
                return entry
        return None

    def _apply_final_content(self, content: str):
        if not content:
            return
        for entry in reversed(self._entries):
            if entry.get("kind") != "assistant":
                continue
            if entry.get("text") == content:
                entry["streaming"] = False
                return
            if entry.get("streaming"):
                entry["text"] = content
                entry["streaming"] = False
                return
            break
        self._entries.append(
            {
                "kind": "assistant",
                "text": content,
                "streaming": False,
                "run": self._run_token,
            }
        )

    def _on_worker_done(self, result: Any):
        if self._closing:
            return
        if not isinstance(result, dict):
            result = {
                "ok": False,
                "content": "",
                "messages": self._history,
                "error": "会话返回格式异常",
                "tool_calls": [],
            }
        self._set_running(False)
        ok = bool(result.get("ok"))
        content = str(result.get("content") or "")
        if ok:
            if content:
                self._apply_final_content(content)
            messages = result.get("messages")
            if isinstance(messages, list):
                self._history = copy.deepcopy(messages)
            self.status_label.setText("就绪")
        else:
            error = str(result.get("error") or "请求失败")
            if error.strip().lower() == "cancelled":
                if not any(
                    e.get("kind") == "info" and e.get("text") == "已停止生成"
                    for e in self._entries
                ):
                    self._entries.append(
                        {
                            "kind": "info",
                            "text": "已停止生成",
                            "run": self._run_token,
                        }
                    )
                self.status_label.setText("已停止")
            else:
                if error and error not in self._run_errors:
                    self._append_error(error)
                    self._run_errors.append(error)
                self.status_label.setText("就绪")
        self._render_conversation()

    def _on_worker_finished(self):
        worker = self.sender()
        if not isinstance(worker, AgentWorker):
            return
        if worker in self._live_workers:
            self._live_workers.remove(worker)
        if self._worker is worker:
            self._worker = None
        try:
            worker.deleteLater()
        except RuntimeError:
            pass

    # ── 展示 ────────────────────────────────────────────────
    def _append_error(self, message: str):
        self._entries.append(
            {"kind": "error", "text": str(message or "未知错误"), "run": self._run_token}
        )
        self._render_conversation()

    def _format_arguments(self, arguments: Any) -> str:
        if isinstance(arguments, dict):
            try:
                text = json.dumps(
                    arguments,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    default=str,
                )
            except Exception:
                text = str(arguments)
        elif arguments is None:
            text = "{}"
        else:
            text = str(arguments)
        text = re.sub(r"\s+", " ", text).strip()
        return _truncate(text, _MAX_ARGS_CHARS)

    def _entry_html(self, entry: Dict[str, Any]) -> str:
        kind = entry.get("kind")
        if kind == "user":
            body = _escape(entry.get("text", "")).replace("\n", "<br>")
            return f"<p><b>你</b></p><p>{body}</p><hr>"
        if kind == "assistant":
            text = str(entry.get("text") or "")
            if text:
                body = render_markdown(text)
            else:
                body = "<p><i>正在思考…</i></p>"
            if entry.get("streaming"):
                body += "<p><i>（生成中…）</i></p>"
            return f"<p><b>AI 助手</b></p>{body}<hr>"
        if kind == "tool":
            status_map = {
                "ok": "成功",
                "failed": "失败",
                "denied": "已拒绝",
                "running": "执行中…",
            }
            status = status_map.get(str(entry.get("status")), "执行中…")
            name = _escape(entry.get("name", ""))
            args = _escape(entry.get("arguments", ""))
            summary = _truncate(
                re.sub(r"\s+", " ", str(entry.get("summary") or "")).strip(),
                _MAX_SUMMARY_CHARS,
            )
            summary_html = (
                "<br>" + _escape(summary) if summary else ""
            )
            return (
                '<table border="1" cellspacing="0" cellpadding="6" width="100%">'
                f"<tr><td><b>🔧 {name}</b>(<code>{args}</code>) → "
                f"<b>{status}</b>{summary_html}</td></tr></table><hr>"
            )
        if kind == "error":
            body = _escape(entry.get("text", "")).replace("\n", "<br>")
            return (
                '<p style="color:#dc2626;"><b>错误：</b>'
                f"{body}</p><hr>"
            )
        if kind == "info":
            body = _escape(entry.get("text", "")).replace("\n", "<br>")
            return f"<p><i>{body}</i></p><hr>"
        return ""

    def _render_conversation(self):
        if not self._entries:
            self.chat_browser.setHtml(
                '<p style="color:#6b7280;">你好，我是 AI 助手。可以帮你解析报文、'
                "组帧、校验、查询协议字典或整理测试方案。请选择模型后输入问题。</p>"
            )
            return
        html_parts = [self._entry_html(entry) for entry in self._entries]
        self.chat_browser.setHtml("".join(html_parts))
        bar = self.chat_browser.verticalScrollBar()
        if bar is not None:
            bar.setValue(bar.maximum())

    # ── 关闭 ────────────────────────────────────────────────
    def shutdown(self):
        """停止并回收所有工作线程；closeEvent 调用。"""
        self._closing = True
        self._reject_pending_confirms()
        workers = list(self._live_workers)
        self._live_workers.clear()
        for worker in workers:
            try:
                worker.stop()
            except Exception:
                pass
        for worker in workers:
            try:
                if worker.isRunning():
                    worker.wait(3000)
            except RuntimeError:
                pass
        for worker in workers:
            try:
                if worker.isRunning():
                    _ORPHAN_WORKERS.add(worker)
                    worker.finished.connect(
                        lambda _w=worker: _ORPHAN_WORKERS.discard(_w)
                    )
                else:
                    worker.deleteLater()
            except RuntimeError:
                pass
        self._worker = None
        self._set_running(False)

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)


def _truncate(text: str, limit: int) -> str:
    text = str(text or "")
    if limit > 0 and len(text) > limit:
        return text[: max(0, limit - 1)] + "…"
    return text


__all__ = [
    "AgentChatWidget",
    "AgentSettingsDialog",
    "AgentWorker",
    "ChatInputEdit",
    "render_markdown",
]
