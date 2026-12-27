# -*- coding: utf-8 -*-
"""LLM 模型 API 管理对话框

支持多供应商预设、多配置增删改、测试连接、活跃配置选择。
配置持久化到 config.json 的 llm_profiles 段。
"""

from atomic_io import atomic_write_json
import json
import os
import threading
from typing import Dict, Any, List, Optional

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QTableWidget, QTableWidgetItem,
    QPushButton, QLabel, QLineEdit, QComboBox, QGroupBox,
    QMessageBox, QHeaderView, QAbstractItemView, QDialogButtonBox,
    QFormLayout, QFrame, QSpacerItem, QSizePolicy, QCheckBox, QSpinBox,
)
from PySide6.QtCore import Qt, QObject, Signal as QtSignal
from PySide6.QtGui import QFont, QColor
from gui_utils import ZoomableTableWidget
from agent_core.llm_client import (
    DEFAULT_AZURE_API_VERSION,
    PROTOCOLS,
    PROTOCOL_AZURE_OPENAI,
    PROTOCOL_LABELS,
    format_context_window,
    guess_context_window,
    is_local_endpoint,
    normalize_protocol,
)


def resolve_profile_context_window(profile: Dict[str, Any]):
    """返回 (tokens, is_custom)。优先 profile.context_window，否则按模型名估算。"""
    profile = profile if isinstance(profile, dict) else {}
    try:
        override = int(profile.get("context_window") or 0)
    except (TypeError, ValueError):
        override = 0
    if override > 0:
        return override, True
    return guess_context_window(
        str(profile.get("model") or ""),
        str(profile.get("protocol") or ""),
    ), False


def _style_action_btn(btn: QPushButton, height: int = 24, min_width: int = 0):
    """统一操作按钮尺寸。"""
    btn.setMinimumHeight(height)
    if min_width:
        btn.setMinimumWidth(min_width)


# ═══════════════════════════════════════════════════════════
# 供应商预设
# ═══════════════════════════════════════════════════════════

PROVIDER_PRESETS: Dict[str, Dict[str, str]] = {
    "OpenAI": {
        "protocol": "openai",
        "endpoint": "https://api.openai.com/v1",
        "models": "gpt-4o,gpt-4o-mini,gpt-3.5-turbo",
    },
    "Anthropic Claude": {
        "protocol": "anthropic",
        "endpoint": "https://api.anthropic.com",
        "models": "claude-sonnet-4-20250514,claude-opus-4-20250514,claude-3-5-haiku-20241022",
    },
    "Azure OpenAI": {
        "protocol": "azure_openai",
        "endpoint": "",
        "api_version": DEFAULT_AZURE_API_VERSION,
        "models": "gpt-4o,gpt-4o-mini,gpt-4-turbo",
    },
    "OpenCode Zen": {
        "protocol": "openai",
        "endpoint": "https://api.opencode.ai/v1",
        "models": "gpt-4o,claude-3.5-sonnet,gpt-4o-mini",
    },
    "DeepSeek": {
        "protocol": "openai",
        "endpoint": "https://api.deepseek.com/v1",
        "models": "deepseek-chat,deepseek-coder",
    },
    "Google Gemini": {
        "protocol": "gemini",
        "endpoint": "https://generativelanguage.googleapis.com/v1beta",
        "models": "gemini-2.0-flash,gemini-1.5-pro,gemini-1.5-flash",
    },
    "Groq": {
        "protocol": "openai",
        "endpoint": "https://api.groq.com/openai/v1",
        "models": "llama-3.1-70b-versatile,llama-3.1-8b-instant,mixtral-8x7b-32768",
    },
    "SiliconFlow": {
        "protocol": "openai",
        "endpoint": "https://api.siliconflow.cn/v1",
        "models": "Qwen/Qwen2.5-7B-Instruct,deepseek-ai/DeepSeek-V3",
    },
    "Together AI": {
        "protocol": "openai",
        "endpoint": "https://api.together.xyz/v1",
        "models": "meta-llama/Llama-3-70b-chat-hf,mistralai/Mixtral-8x22B-Instruct-v0.1",
    },
    "Ollama (本地)": {
        "protocol": "ollama",
        "endpoint": "http://localhost:11434",
        "models": "llama3,qwen2,codellama,mistral",
    },
    "LM Studio (本地)": {
        "protocol": "openai",
        "endpoint": "http://localhost:1234/v1",
        "models": "",
    },
    "OpenRouter (免费)": {
        "protocol": "openai",
        "endpoint": "https://openrouter.ai/api/v1",
        "models": "meta-llama/llama-3.1-8b-instruct:free,google/gemma-2-9b-it:free,qwen/qwen-2.5-7b-instruct:free,mistralai/mistral-7b-instruct:free",
    },
    "自定义": {
        "protocol": "openai",
        "endpoint": "",
        "models": "",
    },
}


def _config_path() -> str:
    from app_paths import data_path
    return str(data_path("config.json"))


def load_profiles() -> Dict[str, Any]:
    """从 config.json 加载 LLM profiles 配置

    自动迁移：如果 llm_profiles 为空但旧 llm 段有 endpoint/key/model，
    自动创建一个默认配置。
    """
    try:
        with open(_config_path(), encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        return {"profiles": [], "active": ""}

    data = cfg.get("llm_profiles", {"profiles": [], "active": ""})

    # 自动迁移旧配置
    if not data.get("profiles"):
        old_llm = cfg.get("llm", {})
        ep = old_llm.get("endpoint", "")
        key = old_llm.get("api_key", "")
        model = old_llm.get("model", "")
        if ep and key:
            profile = {
                "name": "默认配置",
                "provider": "自定义",
                "protocol": "openai",
                "endpoint": ep,
                "api_key": key,
                "model": model,
            }
            data["profiles"] = [profile]
            data["active"] = "默认配置"
            # 回写，下次不再迁移
            save_profiles(data)

    return data


def save_profiles(data: Dict[str, Any]):
    """保存 LLM profiles 到 config.json"""
    try:
        with open(_config_path(), encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}
    cfg["llm_profiles"] = data
    atomic_write_json(_config_path(), cfg)


def get_active_profile() -> Optional[Dict[str, str]]:
    """获取当前活跃的 API 配置"""
    data = load_profiles()
    active_name = data.get("active", "")
    for p in data.get("profiles", []):
        if p.get("name") == active_name:
            return p
    # 如果没有活跃配置，返回第一个
    profiles = data.get("profiles", [])
    return profiles[0] if profiles else None


# ═══════════════════════════════════════════════════════════
# 后台调用（守护线程 + Qt 信号回主线程）
# ═══════════════════════════════════════════════════════════

class _AsyncCall(QObject):
    """在守护线程中执行阻塞调用，结果通过 Qt 信号回到 GUI 线程。

    不用 QThread：网络请求可能阻塞到超时，关闭对话框/退出进程时 QThread
    析构会触发 "QThread: Destroyed while thread is still running"。
    守护线程随进程退出，不阻塞关闭。
    """

    result = QtSignal(object)
    error = QtSignal(str)
    finished = QtSignal()

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def isRunning(self):
        return self._thread.is_alive()

    def wait(self, ms=None):
        self._thread.join(None if ms is None else ms / 1000.0)
        return not self._thread.is_alive()

    def _run(self):
        try:
            value = self._fn()
            self.result.emit(value)
        except Exception as e:
            self.error.emit(str(e))
        finally:
            self.finished.emit()


# ═══════════════════════════════════════════════════════════
# 编辑对话框
# ═══════════════════════════════════════════════════════════

class _ProfileEditDialog(QDialog):
    """新增/编辑单个 API 配置"""

    def __init__(self, parent=None, profile: Optional[Dict[str, str]] = None):
        super().__init__(parent)
        self.setWindowTitle("编辑 API 配置" if profile else "新增 API 配置")
        self.setMinimumWidth(520)
        self._profile = profile or {}
        self._test_call = None
        self._fetch_call = None
        self._build_ui()
        self._load_data()

    def _build_ui(self):
        root = QVBoxLayout(self)

        # 供应商预设
        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("供应商预设:"))
        self.preset_combo = QComboBox()
        self.preset_combo.setMinimumWidth(200)
        for name in PROVIDER_PRESETS:
            self.preset_combo.addItem(name)
        self.preset_combo.currentTextChanged.connect(self._on_preset_changed)
        preset_row.addWidget(self.preset_combo)
        preset_row.addStretch()
        root.addLayout(preset_row)

        root.addWidget(self._separator())

        # 表单
        form = QFormLayout()
        form.setSpacing(8)
        self.form = form

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("给这个配置起个名字，如 'DeepSeek V3'")
        form.addRow("配置名称:", self.name_edit)

        self.protocol_combo = QComboBox()
        for proto in PROTOCOLS:
            self.protocol_combo.addItem(PROTOCOL_LABELS.get(proto, proto), proto)
        self.protocol_combo.setToolTip(
            "API 协议类型。OpenAI 兼容协议覆盖 DeepSeek / Groq / SiliconFlow / LM Studio 等；\n"
            "Anthropic / Google Gemini / Ollama 走各自原生协议。"
        )
        self.protocol_combo.currentIndexChanged.connect(self._on_protocol_changed)
        form.addRow("API 协议:", self.protocol_combo)

        self.endpoint_edit = QLineEdit()
        self.endpoint_edit.setPlaceholderText("https://api.deepseek.com/v1")
        self.endpoint_edit.setToolTip(
            "API 基础 URL。OpenAI 兼容协议填到 /v1 即可，不要包含 /chat/completions 后缀。"
        )
        form.addRow("Endpoint:", self.endpoint_edit)

        self.api_key_edit = QLineEdit()
        self.api_key_edit.setPlaceholderText("sk-...")
        self.api_key_edit.setEchoMode(QLineEdit.Password)
        form.addRow("API Key:", self.api_key_edit)

        # 显示/隐藏 key
        self.show_key_cb = QCheckBox("显示")
        self.show_key_cb.toggled.connect(
            lambda on: self.api_key_edit.setEchoMode(
                QLineEdit.Normal if on else QLineEdit.Password
            )
        )
        key_row = QHBoxLayout()
        key_row.addWidget(self.api_key_edit)
        key_row.addWidget(self.show_key_cb)
        key_row.addStretch()
        form.addRow("", key_row)

        self.api_version_label = QLabel("API Version:")
        self.api_version_edit = QLineEdit()
        self.api_version_edit.setPlaceholderText(DEFAULT_AZURE_API_VERSION)
        self.api_version_edit.setToolTip("仅 Azure OpenAI 需要，例如 2024-10-21")
        form.addRow(self.api_version_label, self.api_version_edit)

        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.setPlaceholderText("点击「获取模型」自动加载，或手动输入")
        model_row = QHBoxLayout()
        model_row.addWidget(self.model_combo, 1)
        self.fetch_models_btn = QPushButton("获取模型")
        _style_action_btn(self.fetch_models_btn, min_width=80)
        self.fetch_models_btn.setToolTip(
            "从当前协议对应的模型列表接口自动获取可用模型列表\n"
            "（按上方选择的 API 协议自动适配）"
        )
        self.fetch_models_btn.clicked.connect(self._fetch_models)
        model_row.addWidget(self.fetch_models_btn)
        form.addRow("模型:", model_row)
        self.model_status = QLabel("")
        self.model_status.setStyleSheet("color: #666; font-size: 10px;")
        form.addRow("", self.model_status)

        self.context_window_spin = QSpinBox()
        self.context_window_spin.setRange(0, 10_000_000)
        self.context_window_spin.setSingleStep(1024)
        self.context_window_spin.setSuffix(" tokens")
        self.context_window_spin.setSpecialValueText("自动（按模型估算）")
        try:
            self.context_window_spin.setGroupSeparatorShown(True)
        except Exception:
            pass
        self.context_window_spin.setToolTip(
            "模型上下文窗口大小（tokens）。0=按模型名自动估算（如 GPT-4o 128K、Claude 200K、Gemini 1M）；可手动填写覆盖。"
        )
        self.context_window_spin.valueChanged.connect(self._update_context_window_hint)
        self.model_combo.currentTextChanged.connect(self._update_context_window_hint)
        form.addRow("上下文窗口:", self.context_window_spin)
        self.context_window_hint = QLabel("")
        self.context_window_hint.setStyleSheet("color: #666; font-size: 10px;")
        form.addRow("", self.context_window_hint)

        root.addLayout(form)
        self._on_protocol_changed(self.protocol_combo.currentIndex())

        root.addWidget(self._separator())

        # 测试连接
        test_row = QHBoxLayout()
        self.test_btn = QPushButton("🔗 测试连接")
        _style_action_btn(self.test_btn, min_width=100)
        self.test_btn.clicked.connect(self._test_connection)
        test_row.addWidget(self.test_btn)
        self.test_status = QLabel("")
        test_row.addWidget(self.test_status)
        test_row.addStretch()
        root.addLayout(test_row)

        # 按钮
        btn_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btn_box.accepted.connect(self._on_accept)
        btn_box.rejected.connect(self.reject)
        root.addWidget(btn_box)

    def _separator(self):
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Sunken)
        return line

    def _on_protocol_changed(self, index: int):
        proto = normalize_protocol(self.protocol_combo.itemData(index))
        show_ver = proto == PROTOCOL_AZURE_OPENAI
        if hasattr(self.form, "setRowVisible"):
            self.form.setRowVisible(self.api_version_edit, show_ver)
        else:
            self.api_version_label.setVisible(show_ver)
            self.api_version_edit.setVisible(show_ver)
        hints = {
            "openai": (
                "https://api.deepseek.com/v1",
                "API 基础 URL。OpenAI 兼容协议填到 /v1 即可，不要包含 /chat/completions 后缀。",
            ),
            "anthropic": (
                "https://api.anthropic.com",
                "Anthropic 基础地址，默认自动补 /v1/messages；填到 /v1 也可以。",
            ),
            "gemini": (
                "https://generativelanguage.googleapis.com/v1beta",
                "Gemini 基础地址，默认自动补 /v1beta/models/{model}:generateContent。",
            ),
            "ollama": (
                "http://localhost:11434",
                "Ollama 原生地址（默认 http://localhost:11434），填 /v1 也会自动换算成 /api/chat。",
            ),
            "azure_openai": (
                "https://你的资源名.openai.azure.com",
                "Azure OpenAI 资源 Endpoint（不含 /openai/deployments）；模型字段填部署名 deployment。",
            ),
        }
        placeholder, tip = hints.get(proto, hints["openai"])
        self.endpoint_edit.setPlaceholderText(placeholder)
        self.endpoint_edit.setToolTip(tip)
        self._update_context_window_hint()

    def _update_context_window_hint(self, *_args):
        if not hasattr(self, "context_window_hint"):
            return
        model = self.model_combo.currentText().strip()
        protocol = normalize_protocol(self.protocol_combo.currentData())
        guessed = guess_context_window(model, protocol)
        try:
            custom = int(self.context_window_spin.value() or 0)
        except (TypeError, ValueError):
            custom = 0
        if custom > 0:
            self.context_window_hint.setText(
                f"使用自定义：{format_context_window(custom)} tokens（{custom:,}）"
            )
        else:
            self.context_window_hint.setText(
                f"自动估算：{format_context_window(guessed)} tokens（{guessed:,}）"
            )

    def _load_data(self):
        """加载已有配置数据"""
        if not self._profile:
            self._update_context_window_hint()
            return
        self.name_edit.setText(self._profile.get("name", ""))
        self.endpoint_edit.setText(self._profile.get("endpoint", ""))
        self.api_key_edit.setText(self._profile.get("api_key", ""))
        proto = normalize_protocol(self._profile.get("protocol"))
        pidx = self.protocol_combo.findData(proto)
        if pidx >= 0:
            self.protocol_combo.blockSignals(True)
            self.protocol_combo.setCurrentIndex(pidx)
            self.protocol_combo.blockSignals(False)
        self._on_protocol_changed(self.protocol_combo.currentIndex())
        api_version = str(self._profile.get("api_version") or "")
        if not api_version and proto == PROTOCOL_AZURE_OPENAI:
            api_version = DEFAULT_AZURE_API_VERSION
        self.api_version_edit.setText(api_version)
        model = self._profile.get("model", "")
        # 尝试匹配供应商（仅切换下拉，不覆盖已保存的 endpoint/model）
        provider = self._profile.get("provider", "")
        idx = self.preset_combo.findText(provider)
        if idx >= 0:
            self.preset_combo.blockSignals(True)
            self.preset_combo.setCurrentIndex(idx)
            self.preset_combo.blockSignals(False)
            models_str = PROVIDER_PRESETS.get(provider, {}).get("models", "")
            if models_str:
                for m in models_str.split(","):
                    m = m.strip()
                    if m:
                        self.model_combo.addItem(m)
        self.model_combo.setEditText(model)
        try:
            override = int(self._profile.get("context_window") or 0)
        except (TypeError, ValueError):
            override = 0
        self.context_window_spin.setValue(max(0, override))
        self._update_context_window_hint()

    def _on_preset_changed(self, name: str):
        preset = PROVIDER_PRESETS.get(name, {})
        proto = normalize_protocol(preset.get("protocol") or "openai")
        pidx = self.protocol_combo.findData(proto)
        if pidx >= 0:
            self.protocol_combo.blockSignals(True)
            self.protocol_combo.setCurrentIndex(pidx)
            self.protocol_combo.blockSignals(False)
        self._on_protocol_changed(self.protocol_combo.currentIndex())
        endpoint = preset.get("endpoint", "")
        if endpoint:
            self.endpoint_edit.setText(endpoint)
        if proto == PROTOCOL_AZURE_OPENAI:
            self.api_version_edit.setText(
                preset.get("api_version", DEFAULT_AZURE_API_VERSION)
            )
        models_str = preset.get("models", "")
        # 填充模型下拉
        self.model_combo.clear()
        if models_str:
            for m in models_str.split(","):
                m = m.strip()
                if m:
                    self.model_combo.addItem(m)
        # 自动填充配置名（仅新增时）
        if not self._profile and name != "自定义":
            self.name_edit.setText(name)

    def _test_connection(self):
        endpoint = self.endpoint_edit.text().strip()
        api_key = self.api_key_edit.text().strip()
        model = self.model_combo.currentText().strip()
        protocol = normalize_protocol(self.protocol_combo.currentData())
        api_version = self.api_version_edit.text().strip()
        if not endpoint or not model:
            QMessageBox.warning(self, "配置不完整", "请填写 Endpoint 和模型名称")
            return
        if not api_key and not is_local_endpoint(endpoint, protocol):
            QMessageBox.warning(self, "配置不完整", "请填写 API Key")
            return
        self.test_btn.setEnabled(False)
        self.test_btn.setText("测试中...")
        self.test_status.setText("")

        def _run():
            from agent_core.llm_client import LLMClient
            ok, msg = LLMClient(
                endpoint=endpoint,
                api_key=api_key,
                model=model,
                protocol=protocol,
                api_version=api_version,
                timeout=30,
            ).test_connection()
            if not ok:
                raise RuntimeError(msg)
            return msg

        self._test_call = _AsyncCall(_run)
        self._test_call.result.connect(self._on_test_ok)
        self._test_call.error.connect(self._on_test_err)
        self._test_call.finished.connect(self._on_test_finished)
        self._test_call.start()

    def _on_test_ok(self, msg: str):
        self.test_status.setText(f"✅ {msg}")
        self.test_status.setStyleSheet("color: green; font-weight: bold;")

    def _on_test_err(self, msg: str):
        self.test_status.setText(f"❌ {msg[:80]}")
        self.test_status.setStyleSheet("color: red;")
        self.test_status.setToolTip(msg)

    def _on_test_finished(self):
        self.test_btn.setEnabled(True)
        self.test_btn.setText("🔗 测试连接")
        self._test_call = None

    # ── 自动获取模型列表 ──────────────────────────────────────
    def _fetch_models(self):
        endpoint = self.endpoint_edit.text().strip()
        if not endpoint:
            QMessageBox.warning(self, "配置不完整", "请先填写 Endpoint")
            return
        api_key = self.api_key_edit.text().strip()
        protocol = normalize_protocol(self.protocol_combo.currentData())
        api_version = self.api_version_edit.text().strip()
        self.fetch_models_btn.setEnabled(False)
        self.fetch_models_btn.setText("获取中...")
        self.model_status.setText("正在获取模型列表...")
        self.model_status.setStyleSheet("color: #666; font-size: 10px;")
        self.model_status.setToolTip("")

        def _run():
            from agent_core.llm_client import LLMClient
            return LLMClient(
                endpoint=endpoint,
                api_key=api_key,
                model="",
                protocol=protocol,
                api_version=api_version,
                timeout=30,
            ).list_models()

        self._fetch_call = _AsyncCall(_run)
        self._fetch_call.result.connect(self._on_models_fetched)
        self._fetch_call.error.connect(self._on_models_error)
        self._fetch_call.finished.connect(self._on_fetch_finished)
        self._fetch_call.start()

    def _on_models_fetched(self, models: list):
        current = self.model_combo.currentText().strip()
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        for m in models or []:
            self.model_combo.addItem(str(m))
        if current:
            idx = self.model_combo.findText(current)
            if idx >= 0:
                self.model_combo.setCurrentIndex(idx)
            else:
                self.model_combo.setEditText(current)
        elif models:
            self.model_combo.setCurrentIndex(0)
        self.model_combo.blockSignals(False)
        if models:
            self.model_status.setText(f"✅ 获取到 {len(models)} 个模型")
            self.model_status.setStyleSheet("color: green; font-size: 10px;")
        else:
            self.model_status.setText("⚠ 未获取到模型列表（服务可能不支持模型列表接口）")
            self.model_status.setStyleSheet("color: #b45309; font-size: 10px;")

    def _on_models_error(self, msg: str):
        self.model_status.setText(f"❌ {msg[:100]}")
        self.model_status.setStyleSheet("color: red; font-size: 10px;")
        self.model_status.setToolTip(msg)

    def _on_fetch_finished(self):
        self.fetch_models_btn.setEnabled(True)
        self.fetch_models_btn.setText("获取模型")
        self._fetch_call = None

    def done(self, r):
        # 对话框关闭时断开结果回调，避免后台线程结束后更新已关闭的界面
        for call in (self._fetch_call, self._test_call):
            if call is not None and call.isRunning():
                try:
                    call.result.disconnect()
                    call.error.disconnect()
                except Exception:
                    pass
        super().done(r)

    def _on_accept(self):
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "名称为空", "请填写配置名称")
            return
        self.accept()

    def get_profile(self) -> Dict[str, str]:
        protocol = normalize_protocol(self.protocol_combo.currentData())
        profile = {
            "name": self.name_edit.text().strip(),
            "provider": self.preset_combo.currentText(),
            "protocol": protocol,
            "endpoint": self.endpoint_edit.text().strip(),
            "api_key": self.api_key_edit.text().strip(),
            "model": self.model_combo.currentText().strip(),
        }
        if protocol == PROTOCOL_AZURE_OPENAI:
            profile["api_version"] = (
                self.api_version_edit.text().strip() or DEFAULT_AZURE_API_VERSION
            )
        try:
            custom_window = int(self.context_window_spin.value() or 0)
        except (TypeError, ValueError):
            custom_window = 0
        if custom_window > 0:
            profile["context_window"] = custom_window
        return profile


# ═══════════════════════════════════════════════════════════
# 主管理对话框
# ═══════════════════════════════════════════════════════════

class LLMApiManagerDialog(QDialog):
    """LLM 模型 API 管理对话框"""

    # 信号：活跃配置变更时发出
    active_changed = QtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("LLM 模型 API 管理")
        self.setMinimumSize(980, 480)
        self.resize(1080, 520)
        self._data = load_profiles()
        self._test_call = None
        self._build_ui()
        self._refresh_table()

    def _build_ui(self):
        root = QVBoxLayout(self)

        # 标题
        title = QLabel("管理 LLM API 配置 — 支持多供应商、多模型，可随时切换")
        title.setStyleSheet("font-size: 11px; color: #666;")
        root.addWidget(title)

        # 配置表格
        self.table = ZoomableTableWidget()
        self.table.setColumnCount(7)
        self.table.setHorizontalHeaderLabels(
            ["名称", "协议", "供应商", "Endpoint", "模型", "上下文窗口", "状态"]
        )
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Interactive)
        self.table.setColumnWidth(4, 180)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeToContents)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.doubleClicked.connect(self._on_edit)
        self.table.currentCellChanged.connect(self._on_selection_changed)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        root.addWidget(self.table, 1)

        # 按钮栏
        btn_layout = QHBoxLayout()

        self.add_btn = QPushButton("➕ 新增")
        _style_action_btn(self.add_btn, min_width=70)
        self.add_btn.clicked.connect(self._on_add)
        btn_layout.addWidget(self.add_btn)

        self.edit_btn = QPushButton("✏️ 编辑")
        _style_action_btn(self.edit_btn, min_width=70)
        self.edit_btn.clicked.connect(self._on_edit)
        self.edit_btn.setEnabled(False)
        btn_layout.addWidget(self.edit_btn)

        self.delete_btn = QPushButton("🗑️ 删除")
        _style_action_btn(self.delete_btn, min_width=70)
        self.delete_btn.clicked.connect(self._on_delete)
        self.delete_btn.setEnabled(False)
        btn_layout.addWidget(self.delete_btn)

        btn_layout.addSpacing(20)

        self.test_btn = QPushButton("🔗 测试连接")
        _style_action_btn(self.test_btn, min_width=100)
        self.test_btn.clicked.connect(self._on_test)
        self.test_btn.setEnabled(False)
        btn_layout.addWidget(self.test_btn)

        btn_layout.addStretch()

        self.set_active_btn = QPushButton("⭐ 设为当前使用")
        _style_action_btn(self.set_active_btn, min_width=110)
        self.set_active_btn.clicked.connect(self._on_set_active)
        self.set_active_btn.setEnabled(False)
        btn_layout.addWidget(self.set_active_btn)

        root.addLayout(btn_layout)

        # 状态栏
        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: #666; font-size: 10px;")
        root.addWidget(self.status_label)

        # 关闭按钮
        close_btn = QPushButton("关闭")
        _style_action_btn(close_btn, min_width=80)
        close_btn.clicked.connect(self.accept)
        root.addWidget(close_btn, 0, Qt.AlignRight)

    def _refresh_table(self):
        profiles = self._data.get("profiles", [])
        active = self._data.get("active", "")
        self.table.setRowCount(len(profiles))
        for i, p in enumerate(profiles):
            protocol = normalize_protocol(p.get("protocol"))
            self.table.setItem(i, 0, QTableWidgetItem(p.get("name", "")))
            self.table.setItem(i, 1, QTableWidgetItem(PROTOCOL_LABELS.get(protocol, protocol)))
            self.table.setItem(i, 2, QTableWidgetItem(p.get("provider", "")))
            self.table.setItem(i, 3, QTableWidgetItem(p.get("endpoint", "")))
            self.table.setItem(i, 4, QTableWidgetItem(p.get("model", "")))
            window_tokens, is_custom = resolve_profile_context_window(p)
            window_item = QTableWidgetItem(format_context_window(window_tokens))
            window_item.setToolTip(
                f"{window_tokens:,} tokens · "
                + ("自定义（编辑配置可修改）" if is_custom else "按模型名自动估算（编辑配置可覆盖）")
            )
            self.table.setItem(i, 5, window_item)
            # 状态标记
            is_active = p.get("name") == active
            status_item = QTableWidgetItem("⭐ 当前使用" if is_active else "")
            if is_active:
                status_item.setForeground(QColor("#FF9800"))
                status_item.setFont(QFont("Microsoft YaHei", 9, QFont.Bold))
            self.table.setItem(i, 6, status_item)
        self._update_status()

    def _update_status(self):
        profiles = self._data.get("profiles", [])
        active = self._data.get("active", "")
        if not profiles:
            self.status_label.setText("尚未配置任何 API。点击「新增」添加。")
        elif not active:
            self.status_label.setText(f"共 {len(profiles)} 个配置，未选择活跃配置。")
        else:
            self.status_label.setText(f"共 {len(profiles)} 个配置，当前使用: {active}")

    def _selected_row(self) -> int:
        rows = self.table.selectionModel().selectedRows()
        return rows[0].row() if rows else -1

    def _on_selection_changed(self):
        row = self._selected_row()
        has = row >= 0
        self.edit_btn.setEnabled(has)
        self.delete_btn.setEnabled(has)
        self.test_btn.setEnabled(has)
        self.set_active_btn.setEnabled(has)

    def _on_add(self):
        dlg = _ProfileEditDialog(self)
        if dlg.exec() == QDialog.Accepted:
            profile = dlg.get_profile()
            self._data["profiles"].append(profile)
            # 如果是第一个配置，自动设为活跃
            if len(self._data["profiles"]) == 1:
                self._data["active"] = profile["name"]
            save_profiles(self._data)
            self._refresh_table()

    def _on_edit(self):
        row = self._selected_row()
        if row < 0:
            return
        profiles = self._data.get("profiles", [])
        if row >= len(profiles):
            return
        old_name = profiles[row].get("name", "")
        dlg = _ProfileEditDialog(self, profile=profiles[row])
        if dlg.exec() == QDialog.Accepted:
            new_profile = dlg.get_profile()
            profiles[row] = new_profile
            # 如果编辑的是活跃配置，更新活跃名称
            if self._data.get("active") == old_name:
                self._data["active"] = new_profile["name"]
            save_profiles(self._data)
            self._refresh_table()

    def _on_delete(self):
        row = self._selected_row()
        if row < 0:
            return
        profiles = self._data.get("profiles", [])
        if row >= len(profiles):
            return
        name = profiles[row].get("name", "")
        reply = QMessageBox.question(
            self, "确认删除",
            f"确定删除配置「{name}」？",
            QMessageBox.Yes | QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            profiles.pop(row)
            if self._data.get("active") == name:
                self._data["active"] = profiles[0]["name"] if profiles else ""
            save_profiles(self._data)
            self._refresh_table()

    def _on_test(self):
        row = self._selected_row()
        if row < 0:
            return
        profiles = self._data.get("profiles", [])
        if row >= len(profiles):
            return
        p = profiles[row]
        endpoint = p.get("endpoint", "")
        api_key = p.get("api_key", "")
        model = p.get("model", "")
        protocol = normalize_protocol(p.get("protocol"))
        api_version = str(p.get("api_version") or "")
        if not endpoint or not model:
            QMessageBox.warning(self, "配置不完整", "该配置缺少 Endpoint 或模型名称")
            return
        if not api_key and not is_local_endpoint(endpoint, protocol):
            QMessageBox.warning(self, "配置不完整", "该配置缺少 API Key")
            return
        self.test_btn.setEnabled(False)
        self.test_btn.setText("测试中...")

        def _run():
            from agent_core.llm_client import LLMClient
            ok, msg = LLMClient(
                endpoint=endpoint,
                api_key=api_key,
                model=model,
                protocol=protocol,
                api_version=api_version,
                timeout=30,
            ).test_connection()
            if not ok:
                raise RuntimeError(msg)
            return msg

        self._test_call = _AsyncCall(_run)
        self._test_call.result.connect(
            lambda msg: self._on_test_result(row, True, msg)
        )
        self._test_call.error.connect(
            lambda msg: self._on_test_result(row, False, msg)
        )
        self._test_call.finished.connect(self._on_test_finished)
        self._test_call.start()

    def _on_test_finished(self):
        self.test_btn.setEnabled(True)
        self.test_btn.setText("🔗 测试连接")
        self._test_call = None

    def _on_test_result(self, row: int, ok: bool, msg: str):
        status_item = self.table.item(row, 6)
        if status_item is None:
            return
        if ok:
            status_item.setText(f"✅ {msg}")
            status_item.setForeground(QColor("#4CAF50"))
            status_item.setToolTip(msg)
        else:
            status_item.setText(f"❌ {msg[:40]}")
            status_item.setForeground(QColor("#F44336"))
            status_item.setToolTip(msg)

    def done(self, r):
        call = self._test_call
        if call is not None and call.isRunning():
            try:
                call.result.disconnect()
                call.error.disconnect()
            except Exception:
                pass
        super().done(r)

    def _on_set_active(self):
        row = self._selected_row()
        if row < 0:
            return
        profiles = self._data.get("profiles", [])
        if row >= len(profiles):
            return
        name = profiles[row].get("name", "")
        self._data["active"] = name
        save_profiles(self._data)
        self._refresh_table()
        self.active_changed.emit(name)
        self.status_label.setText(f"已切换到: {name}")
