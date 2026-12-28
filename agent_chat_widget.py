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
import time
from datetime import datetime
from pathlib import Path
from string import Template
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QRectF,
    QSize,
    QThread,
    QTimer,
    Qt,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QIcon,
    QKeyEvent,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

import thread_registry


_CONFIRM_TIMEOUT_SECONDS = 180
_MAX_ARGS_CHARS = 240
_MAX_SUMMARY_CHARS = 480
_MAX_ATTACHMENT_BYTES = 256 * 1024
_MAX_ATTACHMENT_CHARS = 180 * 1024
_FALLBACK_AGENT_CONFIG: Dict[str, Any] = {
    "auto_approve_writes": False,
    "permission_mode": "ask",
    "thinking_enabled": False,
    "thinking_level": "medium",
}

_THINKING_LEVELS: List[Tuple[str, str]] = [
    ("low", "低"),
    ("medium", "中"),
    ("high", "高"),
]
_PERMISSION_MODES: List[Tuple[str, str]] = [
    ("ask", "询问写操作"),
    ("auto", "自动允许"),
    ("readonly", "只读模式"),
]

#: 斜杠命令：(命令, 说明, 是否需要参数)
_SLASH_COMMANDS: List[Tuple[str, str, bool]] = [
    ("/help", "显示全部斜杠命令", False),
    ("/context", "查看模型上下文与 token 估算", False),
    ("/model", "查看或切换模型：/model [名称|序号]", True),
    ("/think", "开关思考等级：/think [on|off|low|medium|high]", True),
    ("/permission", "切换权限：/permission [ask|auto|readonly]", True),
    ("/file", "加载文本文件为附件：/file <路径>", True),
    ("/skill", "查看或指定技能：/skill [list|名称 问题]", True),
    ("/experience", "查看或检索 agent.md 经验：/experience [list|search 词|show id|add 摘要]", True),
    ("/tool", "查看或直接调用工具：/tool [list|名称 JSON]", True),
    ("/new", "新建对话（/clear 等价）", False),
    ("/stop", "停止当前生成", False),
]
_SLASH_ALIASES: Dict[str, str] = {
    "clear": "/new",
    "reset": "/new",
    "ctx": "/context",
    "thinking": "/think",
    "perm": "/permission",
    "attach": "/file",
    "ref": "/file",
    "skills": "/skill",
    "tools": "/tool",
    "exp": "/experience",
}

#: 空态建议：点击后把示例提示词填入输入框（不自动发送，避免误触发 API 请求）
_AGENT_SUGGESTIONS: Dict[str, str] = {
    "parse": "请帮我解析这条报文：\n",
    "validate": "请帮我校验这条报文的帧结构：\n",
    "lookup": "请帮我查询协议字典：",
    "testplan": "请帮我查看测试方案并给出改进建议。",
    "capabilities": "你能做什么？",
}

_AGENT_PALETTES: Dict[str, Dict[str, str]] = {
    "light": {
        "window_bg": "#f6f8fb",
        "surface": "#ffffff",
        "surface_alt": "#f1f5f9",
        "border": "#e2e8f0",
        "border_strong": "#cbd5e1",
        "text": "#0f172a",
        "muted": "#64748b",
        "subtle": "#94a3b8",
        "accent": "#2563eb",
        "accent_hover": "#1d4ed8",
        "accent_text": "#ffffff",
        "user_bg": "#eff6ff",
        "user_border": "#bfdbfe",
        "user_text": "#0f172a",
        "user_muted": "#2563eb",
        "user_avatar_bg": "#2563eb",
        "user_avatar_text": "#ffffff",
        "assistant_bg": "#ffffff",
        "assistant_border": "#e5e7eb",
        "avatar_bg": "#e5e7eb",
        "avatar_text": "#334155",
        "tool_bg": "#ffffff",
        "tool_border": "#dbe3ee",
        "code_bg": "#f1f5f9",
        "code_border": "#e2e8f0",
        "error_bg": "#fef2f2",
        "error_border": "#fecaca",
        "error_text": "#b91c1c",
        "success": "#15803d",
        "warning": "#b45309",
        "link": "#2563eb",
        "chip_bg": "#eff6ff",
        "chip_border": "#bfdbfe",
        "chip_text": "#1d4ed8",
        "input_bg": "#ffffff",
        "input_border": "#cbd5e1",
        "chat_bg": "#f8fafc",
        "status_bg": "#f1f5f9",
        "status_text": "#475569",
    },
    "dark": {
        "window_bg": "#0b1220",
        "surface": "#111827",
        "surface_alt": "#1e293b",
        "border": "#1f2937",
        "border_strong": "#334155",
        "text": "#e5e7eb",
        "muted": "#94a3b8",
        "subtle": "#64748b",
        "accent": "#3b82f6",
        "accent_hover": "#60a5fa",
        "accent_text": "#ffffff",
        "user_bg": "#172554",
        "user_border": "#1e40af",
        "user_text": "#dbeafe",
        "user_muted": "#93c5fd",
        "user_avatar_bg": "#2563eb",
        "user_avatar_text": "#ffffff",
        "assistant_bg": "#1f2937",
        "assistant_border": "#374151",
        "avatar_bg": "#1e293b",
        "avatar_text": "#cbd5e1",
        "tool_bg": "#111827",
        "tool_border": "#334155",
        "code_bg": "#0b1220",
        "code_border": "#1f2937",
        "error_bg": "#2a1215",
        "error_border": "#7f1d1d",
        "error_text": "#fca5a5",
        "success": "#4ade80",
        "warning": "#fbbf24",
        "link": "#60a5fa",
        "chip_bg": "#172554",
        "chip_border": "#1e40af",
        "chip_text": "#93c5fd",
        "input_bg": "#0f172a",
        "input_border": "#334155",
        "chat_bg": "#0b1220",
        "status_bg": "#1e293b",
        "status_text": "#cbd5e1",
    },
}

_AGENT_QSS_TEMPLATE = Template(
    """
QWidget#agentChatRoot { background-color: $window_bg; }
QFrame#agentHeader { background-color: transparent; border: none; }
QLabel#agentAvatar {
    background-color: $avatar_bg;
    color: $avatar_text;
    border-radius: 16px;
    font-size: 13px;
    font-weight: 700;
}
QLabel#agentTitle { color: $text; font-size: 16px; font-weight: 700; }
QLabel#agentSubtitle { color: $muted; font-size: 11px; }
QLabel#agentStatus {
    color: $status_text;
    background-color: $status_bg;
    border: 1px solid $border;
    border-radius: 9px;
    padding: 2px 8px;
    font-size: 11px;
}
QLabel#agentStatus[running="true"] {
    color: $chip_text;
    background-color: $chip_bg;
    border-color: $chip_border;
}
QLabel#agentStatusElapsed { color: $muted; font-size: 10px; }
QLabel#agentModelLabel { color: $muted; font-size: 11px; }
QComboBox#agentModelCombo {
    background-color: $surface;
    color: $text;
    border: 1px solid $border;
    border-radius: 8px;
    padding: 5px 10px;
    min-height: 24px;
}
QComboBox#agentModelCombo:hover { border-color: $border_strong; }
QComboBox#agentModelCombo::drop-down { border: none; width: 18px; }
QPushButton[agentRole="header"] {
    background-color: transparent;
    color: $text;
    border: 1px solid $border;
    border-radius: 8px;
    padding: 5px 10px;
    font-size: 12px;
}
QPushButton[agentRole="header"]:hover {
    background-color: $surface_alt;
    border-color: $border_strong;
}
QPushButton[agentRole="header"]:disabled { color: $subtle; }
QScrollArea#agentChatBrowser {
    background-color: $chat_bg;
    border: 1px solid $border;
    border-radius: 14px;
    padding: 0px;
}
QWidget#agentChatViewport { background-color: $chat_bg; }
QWidget#agentChatContainer { background-color: transparent; }
QFrame#agentComposer {
    background-color: $input_bg;
    border: 1px solid $input_border;
    border-radius: 16px;
}
QPlainTextEdit#agentInput {
    background-color: transparent;
    color: $text;
    border: none;
    padding: 4px 2px;
    font-size: 13px;
}
QPushButton#agentSendBtn {
    background-color: $accent;
    color: $accent_text;
    border: none;
    border-radius: 10px;
    padding: 8px 16px;
    font-weight: 600;
}
QPushButton#agentSendBtn:hover { background-color: $accent_hover; }
QPushButton#agentSendBtn:disabled { background-color: $border; color: $muted; }
QPushButton#agentStopBtn {
    background-color: transparent;
    color: $error_text;
    border: 1px solid $error_border;
    border-radius: 10px;
    padding: 8px 12px;
}
QPushButton#agentStopBtn:hover { background-color: $error_bg; }
QPushButton#agentStopBtn:disabled { color: $subtle; border-color: $border; }

/* 圆角卡片式外观 */
QFrame#agentHeader {
    background-color: $surface;
    border: 1px solid $border;
    border-radius: 18px;
}
QFrame#agentContextBar {
    background-color: $surface;
    border: 1px solid $border;
    border-radius: 16px;
}
QScrollArea#agentChatBrowser { border-radius: 18px; }
QFrame#agentComposer { border-radius: 20px; }
QComboBox#agentModelCombo { border-radius: 11px; }
QPushButton[agentRole="header"] { border-radius: 12px; }
QLabel#agentAvatar { border-radius: 17px; }
QPushButton[agentRole="pill"] {
    background-color: $surface_alt;
    color: $text;
    border: 1px solid $border;
    border-radius: 13px;
    padding: 5px 10px;
    font-size: 12px;
}
QPushButton[agentRole="pill"]:hover { border-color: $border_strong; }
QPushButton[agentRole="pill"]:checked {
    background-color: $chip_bg;
    color: $chip_text;
    border-color: $chip_border;
}
QPushButton[agentRole="pill"]:disabled { color: $subtle; }
QPushButton[agentRole="attachment"] {
    background-color: $surface_alt;
    color: $text;
    border: 1px solid $border;
    border-radius: 11px;
    padding: 4px 10px;
    font-size: 11px;
    text-align: left;
}
QPushButton[agentRole="attachment"]:hover { border-color: $border_strong; }
QLabel[agentRole="chip"] {
    background-color: $chip_bg;
    color: $chip_text;
    border: 1px solid $chip_border;
    border-radius: 10px;
    padding: 3px 8px;
    font-size: 11px;
}
QLabel#agentContextUsage { color: $muted; font-size: 11px; }
QComboBox[agentRole="compact"] {
    background-color: $surface_alt;
    color: $text;
    border: 1px solid $border;
    border-radius: 11px;
    padding: 4px 8px;
    min-height: 22px;
    font-size: 12px;
}
QComboBox[agentRole="compact"]:hover { border-color: $border_strong; }
QComboBox[agentRole="compact"]:disabled { color: $subtle; }
QComboBox[agentRole="compact"]::drop-down { border: none; width: 16px; }
QProgressBar#agentContextProgress {
    background-color: $surface_alt;
    border: none;
    border-radius: 4px;
    max-height: 7px;
}
QProgressBar#agentContextProgress::chunk {
    background-color: $accent;
    border-radius: 4px;
}
QFrame#agentAttachments { background-color: transparent; border: none; }
QFrame#agentSlashPopup {
    background-color: $surface;
    border: 1px solid $border_strong;
    border-radius: 14px;
}
QListWidget#agentSlashList {
    background-color: transparent;
    color: $text;
    border: none;
    outline: none;
    font-size: 12px;
}
QListWidget#agentSlashList::item {
    padding: 7px 10px;
    border-radius: 9px;
}
QListWidget#agentSlashList::item:selected {
    background-color: $chip_bg;
    color: $chip_text;
}

/* 紧凑 · 主流 Agent 气泡与图标按钮（蓝色主题用户气泡） */
QFrame#agentComposer[focused="true"] { border: 1px solid $accent; }
QFrame#agentComposer:hover { border-color: $border_strong; }
QPlainTextEdit#agentInput { font-size: 12px; padding: 2px 4px; }
QLabel#agentFooterHint { color: $subtle; font-size: 10px; }
QPushButton#agentSendBtn { border-radius: 16px; padding: 0px; }
QPushButton#agentStopBtn { border-radius: 16px; padding: 0px; }
QPushButton[agentRole="icon"] {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 14px;
    padding: 0px;
}
QPushButton[agentRole="icon"]:hover {
    background-color: $surface_alt;
    border-color: $border;
}
QPushButton[agentRole="icon"]:checked {
    background-color: $chip_bg;
    border-color: $chip_border;
}
QPushButton[agentRole="icon"]:disabled { color: $subtle; }
QLabel#agentTitle { font-size: 14px; }
QLabel#agentSubtitle { font-size: 10px; }
QLabel#agentStatus { font-size: 10px; padding: 1px 6px; border-radius: 8px; }
QComboBox#agentModelCombo { border-radius: 10px; padding: 4px 8px; min-height: 22px; font-size: 11px; }
QPushButton[agentRole="header"] { border-radius: 10px; padding: 4px 8px; font-size: 11px; }
QPushButton[agentRole="pill"] { padding: 4px 8px; font-size: 11px; border-radius: 11px; }
QComboBox[agentRole="compact"] { padding: 3px 6px; min-height: 20px; font-size: 11px; border-radius: 10px; }
QComboBox[agentRole="compact"]::drop-down { width: 14px; }
QLabel#agentContextUsage { font-size: 10px; }
QLabel[agentRole="chip"] { font-size: 10px; padding: 2px 7px; border-radius: 9px; }
QPushButton[agentRole="attachment"] { font-size: 10px; padding: 3px 8px; border-radius: 10px; }
QListWidget#agentSlashList { font-size: 11px; }
QListWidget#agentSlashList::item { padding: 6px 9px; }
QScrollArea#agentChatBrowser { border-radius: 16px; }
QFrame#agentUserBubble {
    background-color: $user_bg;
    border: 1px solid $user_border;
    border-radius: 14px;
}
QFrame#agentAssistantBubble {
    background-color: $assistant_bg;
    border: 1px solid $assistant_border;
    border-radius: 14px;
}
QFrame#agentAssistantBubble[thinkingOnly="true"] {
    background-color: transparent;
    border: none;
    border-radius: 0px;
}
QFrame#agentToolCard {
    background-color: transparent;
    border: none;
    border-bottom: 1px solid $border;
    border-radius: 0px;
}
QFrame#agentToolCard:hover { border-bottom-color: $border_strong; }
QFrame#agentErrorCard {
    background-color: $error_bg;
    border: 1px solid $error_border;
    border-radius: 14px;
}
QLabel#agentInfoPill {
    background-color: $status_bg;
    color: $status_text;
    border: 1px solid $border;
    border-radius: 9px;
    padding: 5px 12px;
    font-size: 10px;
}
QPushButton#agentSuggestBtn {
    background-color: $chip_bg;
    color: $chip_text;
    border: 1px solid $chip_border;
    border-radius: 12px;
    padding: 8px 12px;
    text-align: left;
    font-size: 11px;
    font-weight: 600;
}
QPushButton#agentSuggestBtn:hover { background-color: $chip_border; }
"""
)

_AGENT_DOCUMENT_CSS_TEMPLATE = Template(
    """
body { color: $text; font-size: 12px; }
p { margin: 4px 0; }
h1 { font-size: 16px; margin: 10px 0 6px 0; color: $text; }
h2 { font-size: 15px; margin: 9px 0 5px 0; color: $text; }
h3 { font-size: 13px; margin: 8px 0 4px 0; color: $text; }
h4, h5, h6 { font-size: 12px; margin: 6px 0 3px 0; color: $text; }
a { color: $link; text-decoration: none; }
code { background-color: $code_bg; color: $text; font-size: 11px; font-family: Consolas, "Cascadia Code", monospace; }
pre {
    background-color: $code_bg;
    border: 1px solid $code_border;
    border-radius: 8px;
    padding: 7px 9px;
    margin: 6px 0;
    font-size: 11px;
}
pre code { background-color: transparent; font-size: 11px; }
ul, ol { margin: 3px 0 6px 0; }
li { margin: 1px 0; }
table.md-table th {
    background-color: $surface_alt;
    color: $text;
    border: 1px solid $border;
    padding: 4px 6px;
    text-align: left;
    font-weight: 700;
    font-size: 11px;
}
table.md-table td {
    border: 1px solid $border;
    padding: 4px 6px;
    font-size: 11px;
}
blockquote {
    background-color: $surface_alt;
    color: $muted;
    margin: 6px 0;
    padding: 6px 9px;
    font-size: 11px;
}
"""
)


def _agent_palette(dark: bool) -> Dict[str, str]:
    return _AGENT_PALETTES["dark" if dark else "light"]


def _agent_qss(palette: Dict[str, str]) -> str:
    return _AGENT_QSS_TEMPLATE.substitute(palette)


def _agent_document_css(palette: Dict[str, str]) -> str:
    return _AGENT_DOCUMENT_CSS_TEMPLATE.substitute(palette)


def _estimate_tokens(text: str) -> int:
    """粗略估算 token：中文约 1.5 字/token，英文约 4 字符/token。"""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return int(cjk / 1.5 + other / 4.0) + 1


def _format_token_count(n: int) -> str:
    n = max(0, int(n or 0))
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 10_000:
        return f"{n // 1000}k"
    if n >= 1000:
        return f"{n / 1000:.1f}k"
    return str(n)


def _guess_context_window(model: str = "", protocol: str = "") -> int:
    try:
        from agent_core.llm_client import guess_context_window

        return guess_context_window(model, protocol)
    except Exception:
        return 128_000


def _permission_label(mode: str) -> str:
    mapping = {key: label for key, label in _PERMISSION_MODES}
    return mapping.get(mode, mode or "询问写操作")


def _thinking_label(level: str) -> str:
    mapping = {key: label for key, label in _THINKING_LEVELS}
    return mapping.get(level, level or "中")


def _md_cell(text: Any) -> str:
    return str(text or "").replace("|", "\\|").replace("\n", " ")


def _lucide_icon(name: str):
    try:
        import app_icons

        icon = app_icons.load_icon(name)
        return None if icon.isNull() else icon
    except Exception:
        return None


def _set_widget_icon(widget: Any, name: str, size: int = 14):
    icon = _lucide_icon(name)
    if icon is None:
        return
    try:
        widget.setIcon(icon)
        widget.setIconSize(QSize(size, size))
    except Exception:
        pass


def _set_colored_widget_icon(widget: Any, name: str, size: int, color: str):
    try:
        import app_icons

        pixmap = app_icons.render_pixmap(name, size, color)
        if pixmap.isNull():
            return
        widget.setIcon(QIcon(pixmap))
        widget.setIconSize(QSize(size, size))
    except Exception:
        _set_widget_icon(widget, name, size)


def _make_avatar_pixmap(text: str, bg: str, fg: str, size: int = 44) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawEllipse(0, 0, size, size)
        font = QFont()
        font.setPixelSize(18 if len(str(text)) <= 1 else 16)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(fg))
        painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, str(text))
    finally:
        painter.end()
    return pixmap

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


def _safe_href(url: str) -> Optional[str]:
    value = str(url or "").strip()
    lower = value.lower()
    if lower.startswith(("http://", "https://", "mailto:")):
        return value
    return None


def _render_inline(text: str) -> str:
    """转义并渲染行内 Markdown（行内码、粗体、斜体、删除线、链接）。

    只允许 http/https/mailto 链接，其它协议按普通文本处理（不生成可点击链接）。
    """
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
        if text.startswith("**", i):
            j = text.find("**", i + 2)
            if j > i + 2:
                out.append("<b>" + _render_inline(text[i + 2:j]) + "</b>")
                i = j + 2
                continue
        if text.startswith("~~", i):
            j = text.find("~~", i + 2)
            if j > i + 2:
                out.append("<s>" + _render_inline(text[i + 2:j]) + "</s>")
                i = j + 2
                continue
        if text[i] == "[":
            close = text.find("](", i + 1)
            if close > i + 1:
                end = text.find(")", close + 2)
                if end > close + 2:
                    href = _safe_href(text[close + 2:end])
                    if href is not None:
                        label = _render_inline(text[i + 1:close])
                        out.append(
                            f'<a href="{html.escape(href, quote=True)}">{label}</a>'
                        )
                        i = end + 1
                        continue
        if text[i] == "*" and not text.startswith("**", i):
            j = text.find("*", i + 1)
            if j > i + 1 and not text.startswith("**", j):
                out.append("<i>" + _render_inline(text[i + 1:j]) + "</i>")
                i = j + 1
                continue
        if text[i] == "_":
            prev_ok = i == 0 or not text[i - 1].isalnum()
            if prev_ok:
                j = text.find("_", i + 1)
                if j > i + 1 and (j + 1 >= n or not text[j + 1].isalnum()):
                    out.append("<i>" + _render_inline(text[i + 1:j]) + "</i>")
                    i = j + 1
                    continue
        candidates: List[int] = []
        for token in ("`", "**", "~~", "*", "[", "_"):
            pos = text.find(token, i + 1)
            if pos != -1:
                candidates.append(pos)
        j = min(candidates) if candidates else n
        if j <= i:
            j = i + 1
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

        if line.lstrip().startswith(">"):
            quote_lines: List[str] = []
            while i < n and lines[i].lstrip().startswith(">"):
                content = lines[i].lstrip()[1:]
                if content.startswith(" "):
                    content = content[1:]
                quote_lines.append(content)
                i += 1
            blocks.append(
                "<blockquote>"
                + "<br>".join(_render_inline(q) for q in quote_lines)
                + "</blockquote>"
            )
            continue

        if re.match(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$", line):
            blocks.append("<hr>")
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
            parts = ['<table class="md-table" border="1" cellspacing="0" cellpadding="6">', "<tr>"]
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
    files_dropped = Signal(list)

    def dragEnterEvent(self, event):
        try:
            if event.mimeData().hasUrls():
                event.acceptProposedAction()
                return
        except Exception:
            pass
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        try:
            if event.mimeData().hasUrls():
                event.acceptProposedAction()
                return
        except Exception:
            pass
        super().dragMoveEvent(event)

    def dropEvent(self, event):
        try:
            urls = list(event.mimeData().urls() or [])
            paths = [u.toLocalFile() for u in urls if u.isLocalFile()]
            if paths:
                event.acceptProposedAction()
                self.files_dropped.emit(paths)
                return
        except Exception:
            pass
        super().dropEvent(event)
    MIN_HEIGHT = 54
    MAX_HEIGHT = 140

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.setMinimumHeight(self.MIN_HEIGHT)
        self.setMaximumHeight(self.MAX_HEIGHT)
        self.textChanged.connect(self.updateGeometry)

    def _content_height(self) -> float:
        doc = self.document()
        layout = doc.documentLayout()
        total = 0.0
        block = doc.begin()
        while block.isValid():
            try:
                total += float(layout.blockBoundingRect(block).height())
            except Exception:
                total += float(self.fontMetrics().lineSpacing())
            block = block.next()
        return total

    def sizeHint(self) -> QSize:
        base = super().sizeHint()
        try:
            doc_h = self._content_height()
        except Exception:
            doc_h = 0.0
        height = int(max(self.MIN_HEIGHT, min(self.MAX_HEIGHT, doc_h + 18)))
        return QSize(base.width(), height)

    def minimumSizeHint(self) -> QSize:
        return QSize(120, self.MIN_HEIGHT)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.updateGeometry()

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
# 斜杠命令弹层 / 上下文对话框 / 直接工具调用
# ═══════════════════════════════════════════════════════════

class SlashCommandPopup(QFrame):
    """输入框上方的斜杠命令候选弹层。"""

    commandSelected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("agentSlashPopup")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVisible(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(0)
        self.list_widget = QListWidget(self)
        self.list_widget.setObjectName("agentSlashList")
        self.list_widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list_widget.setUniformItemSizes(True)
        self.list_widget.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.list_widget.itemClicked.connect(self._on_item_clicked)
        layout.addWidget(self.list_widget)
        self._visible_commands: List[str] = []

    def _on_item_clicked(self, item: QListWidgetItem):
        command = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if command:
            self.commandSelected.emit(command)

    def show_above(self, anchor: Optional[QWidget], query: str):
        q = str(query or "").strip().lstrip("/").lower()
        matches = [
            (name, desc, takes_args)
            for name, desc, takes_args in _SLASH_COMMANDS
            if not q or q in name.lstrip("/").lower() or q in desc.lower()
        ]
        self._visible_commands = [name for name, _, _ in matches]
        self.list_widget.clear()
        if not matches:
            self.hide()
            return
        for name, desc, _ in matches:
            item = QListWidgetItem(f"{name}    {desc}")
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setSizeHint(QSize(0, 34))
            self.list_widget.addItem(item)
        self.list_widget.setCurrentRow(0)
        parent = self.parentWidget()
        if parent is None or anchor is None:
            self.setFixedWidth(420)
            self.setFixedHeight(min(360, 34 * len(matches) + 14))
            self.show()
            return
        try:
            anchor_pos = anchor.mapTo(parent, QPoint(0, 0))
        except Exception:
            anchor_pos = QPoint(0, 0)
        width = max(360, min(600, int(anchor.width())))
        height = min(360, 34 * len(matches) + 14)
        self.setFixedWidth(width)
        self.setFixedHeight(height)
        x = max(0, anchor_pos.x())
        y = max(0, anchor_pos.y() - height - 6)
        self.move(x, y)
        self.show()
        self.raise_()

    def move_selection(self, delta: int):
        if not self.isVisible() or self.list_widget.count() <= 0:
            return
        row = self.list_widget.currentRow()
        row = max(0, min(self.list_widget.count() - 1, row + delta))
        self.list_widget.setCurrentRow(row)

    def current_command(self) -> Optional[str]:
        item = self.list_widget.currentItem()
        if item is None:
            return None
        return str(item.data(Qt.ItemDataRole.UserRole) or "") or None

    def hide_popup(self):
        self.hide()


class AgentContextDialog(QDialog):
    """模型上下文详情（只读）。"""

    def __init__(self, text: str, palette: Dict[str, str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("模型上下文")
        self.resize(760, 580)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)
        self.text_view = QPlainTextEdit(self)
        self.text_view.setObjectName("agentContextText")
        self.text_view.setReadOnly(True)
        self.text_view.setPlainText(text)
        layout.addWidget(self.text_view, 1)
        btn_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btn_box.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        btn_box.rejected.connect(self.accept)
        layout.addWidget(btn_box)
        self.setStyleSheet(
            f"QDialog {{ background-color: {palette['window_bg']}; }}"
            f"QPlainTextEdit#agentContextText {{ background-color: {palette['surface']}; "
            f"color: {palette['text']}; border: 1px solid {palette['border']}; "
            f"border-radius: 12px; padding: 10px; font-family: Consolas, 'Cascadia Code', monospace; }}"
        )


class DirectToolWorker(QThread):
    """斜杠命令 /tool 直接执行单个工具（不经过模型）。"""

    done = Signal(object)

    def __init__(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        tools: List[Any],
        parent=None,
    ):
        super().__init__(parent)
        self.tool_name = str(tool_name)
        self.arguments = dict(arguments or {})
        self.tools = list(tools or [])
        self._stopped = False
        thread_registry.track(self, "AgentDirectToolWorker")

    def stop(self):
        self._stopped = True

    def run(self):
        try:
            from agent_core.tool_registry import call_tool

            result = call_tool(self.tools, self.tool_name, self.arguments)
            if not isinstance(result, dict):
                result = {"ok": True, "result": result}
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        self.done.emit(result)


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
        self.setMinimumWidth(540)
        self._build_ui()
        self._load_values()
        try:
            dark = self.palette().color(QPalette.ColorRole.Window).lightness() < 128
            pal = _agent_palette(dark)
            self.setStyleSheet(
                f"QDialog {{ background-color: {pal['window_bg']}; }}"
                f"QLabel, QCheckBox {{ color: {pal['text']}; }}"
                f"QPlainTextEdit, QComboBox, QDoubleSpinBox, QSpinBox {{ "
                f"background-color: {pal['input_bg']}; color: {pal['text']}; "
                f"border: 1px solid {pal['input_border']}; border-radius: 10px; padding: 5px 8px; }}"
                f"QPushButton {{ background-color: {pal['surface_alt']}; color: {pal['text']}; "
                f"border: 1px solid {pal['border_strong']}; border-radius: 10px; padding: 5px 14px; }}"
            )
        except Exception:
            pass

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

        thinking_row = QHBoxLayout()
        thinking_row.setContentsMargins(0, 0, 0, 0)
        thinking_row.setSpacing(8)
        self.thinking_cb = QCheckBox("启用思考等级")
        self.thinking_cb.setToolTip(
            "开启后把思考等级作为 reasoning_effort 传给支持该参数的模型（OpenAI 兼容 / Azure）。"
        )
        self.thinking_level_combo = QComboBox()
        self.thinking_level_combo.setMinimumWidth(110)
        for key, label in _THINKING_LEVELS:
            self.thinking_level_combo.addItem(label, key)
        self.thinking_cb.toggled.connect(self.thinking_level_combo.setEnabled)
        thinking_row.addWidget(self.thinking_cb)
        thinking_row.addWidget(self.thinking_level_combo)
        thinking_row.addStretch(1)
        form.addRow("思考:", thinking_row)

        self.permission_combo = QComboBox()
        for key, label in _PERMISSION_MODES:
            self.permission_combo.addItem(label, key)
        self.permission_combo.setToolTip(
            "询问：写操作弹窗确认；自动允许：写操作直接执行；只读：禁止所有写操作。"
        )
        form.addRow("权限模式:", self.permission_combo)

        self.memory_cb = QCheckBox("开启记忆")
        self.skills_cb = QCheckBox("开启技能")
        self.agent_md_cb = QCheckBox("启用 agent.md 系统提示词与经验记录")
        self.agent_md_auto_cb = QCheckBox("对话结束后自动总结经验并更新 agent.md")
        self.agent_md_cb.toggled.connect(self.agent_md_auto_cb.setEnabled)
        form.addRow("", self.memory_cb)
        form.addRow("", self.skills_cb)
        form.addRow("", self.agent_md_cb)
        form.addRow("", self.agent_md_auto_cb)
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
        self.memory_cb.setChecked(bool(cfg.get("memory_enabled", True)))
        self.skills_cb.setChecked(bool(cfg.get("skills_enabled", True)))
        md_cfg = cfg.get("agent_md") if isinstance(cfg.get("agent_md"), dict) else {}
        md_enabled = bool(md_cfg.get("enabled", True))
        self.agent_md_cb.setChecked(md_enabled)
        self.agent_md_auto_cb.setChecked(bool(md_cfg.get("auto_learn", True)))
        self.agent_md_auto_cb.setEnabled(md_enabled)

        thinking_enabled = bool(cfg.get("thinking_enabled", False))
        thinking_level = str(cfg.get("thinking_level") or "medium").strip().lower()
        if thinking_level not in {key for key, _ in _THINKING_LEVELS}:
            thinking_level = "medium"
        self.thinking_cb.setChecked(thinking_enabled)
        idx = self.thinking_level_combo.findData(thinking_level)
        if idx >= 0:
            self.thinking_level_combo.setCurrentIndex(idx)
        self.thinking_level_combo.setEnabled(thinking_enabled)

        permission_mode = str(cfg.get("permission_mode") or "").strip().lower()
        if permission_mode not in {key for key, _ in _PERMISSION_MODES}:
            permission_mode = "auto" if bool(cfg.get("auto_approve_writes", False)) else "ask"
        idx = self.permission_combo.findData(permission_mode)
        if idx >= 0:
            self.permission_combo.setCurrentIndex(idx)

    def result_config(self) -> Dict[str, Any]:
        cfg = copy.deepcopy(self._config)
        permission_mode = str(self.permission_combo.currentData() or "ask")
        md_cfg = cfg.get("agent_md") if isinstance(cfg.get("agent_md"), dict) else {}
        md_cfg = copy.deepcopy(md_cfg)
        md_cfg["enabled"] = self.agent_md_cb.isChecked()
        md_cfg["auto_learn"] = self.agent_md_auto_cb.isChecked()
        cfg.update(
            {
                "system_prompt_extra": self.prompt_edit.toPlainText().strip(),
                "temperature": self.temperature_spin.value(),
                "memory_enabled": self.memory_cb.isChecked(),
                "skills_enabled": self.skills_cb.isChecked(),
                "agent_md": md_cfg,
                "thinking_enabled": self.thinking_cb.isChecked(),
                "thinking_level": str(self.thinking_level_combo.currentData() or "medium"),
                "permission_mode": permission_mode,
                "auto_approve_writes": permission_mode == "auto",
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
# 圆角气泡 / 卡片式对话区（QTextDocument 不支持 border-radius，
# 因此用 QFrame 卡片承载每条消息，确保圆角真实生效）
# ═══════════════════════════════════════════════════════════

class _ActivitySpinner(QWidget):
    """轻量活动指示器：空闲画小圆环，运行态由主定时器推进旋转弧。

    不自带 QTimer，避免同一时刻创建多个定时器；由 ``AgentChatWidget``
    的 80ms 活动定时器统一调用 ``advance()``。空闲时不重绘、不占 CPU。
    """

    def __init__(
        self,
        palette: Optional[Dict[str, str]] = None,
        size: int = 14,
        parent=None,
    ):
        super().__init__(parent)
        self._size = max(8, int(size))
        self.setFixedSize(self._size, self._size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setStyleSheet("background: transparent; border: none;")
        self._frame = 0
        self._active = False
        pal = palette if palette is not None else _agent_palette(False)
        self._active_color = QColor(
            pal.get("link") or pal.get("accent") or "#60a5fa"
        )
        self._idle_color = QColor(pal.get("muted") or "#94a3b8")

    @property
    def frame(self) -> int:
        return self._frame

    def set_palette(self, palette: Dict[str, str]) -> None:
        self._active_color = QColor(
            palette.get("link") or palette.get("accent") or "#60a5fa"
        )
        self._idle_color = QColor(palette.get("muted") or "#94a3b8")
        self.update()

    def set_active(self, active: bool) -> None:
        active = bool(active)
        if active == self._active:
            return
        self._active = active
        if not active:
            self._frame = 0
        self.update()

    def is_active(self) -> bool:
        return self._active

    def advance(self) -> None:
        if not self._active:
            return
        self._frame = (self._frame + 1) % 12
        self.update()

    def paintEvent(self, event):  # noqa: N802 - Qt 接口
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if self._active:
                pen = QPen(self._active_color, max(1.6, self._size * 0.15))
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(pen)
                inset = self._size * 0.16
                rect = QRectF(
                    inset,
                    inset,
                    self._size - 2 * inset,
                    self._size - 2 * inset,
                )
                start_angle = int((-self._frame * 30) * 16)
                painter.drawArc(rect, start_angle, int(260 * 16))
            else:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(self._idle_color)
                radius = max(1.6, self._size * 0.18)
                center = self.rect().center()
                painter.drawEllipse(
                    QRectF(
                        center.x() - radius,
                        center.y() - radius,
                        radius * 2,
                        radius * 2,
                    )
                )
        finally:
            painter.end()


class _ThinkingActivityStrip(QWidget):
    """无气泡的思考活动条：旋转图标 + 灰色小字 + 已用时间。"""

    def __init__(self, palette: Dict[str, str], parent=None):
        super().__init__(parent)
        self.setObjectName("agentThinkingStrip")
        self.setStyleSheet(
            "QWidget#agentThinkingStrip { background: transparent; }"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.spinner = _ActivitySpinner(palette, 11, self)
        layout.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        self.text_label = QLabel("正在思考…")
        self.text_label.setStyleSheet(
            f"color: {palette['muted']}; font-size: 11px; "
            "background: transparent; border: none;"
        )
        layout.addWidget(self.text_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.elapsed_label = QLabel("")
        self.elapsed_label.setStyleSheet(
            f"color: {palette['muted']}; font-size: 10px; "
            "background: transparent; border: none;"
        )
        self.elapsed_label.setMinimumWidth(34)
        layout.addWidget(self.elapsed_label, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addStretch(1)

    def set_active(self, active: bool) -> None:
        self.spinner.set_active(active)

    def advance(self) -> None:
        self.spinner.advance()


class _BubbleTextView(QTextBrowser):
    """助手气泡内的 Markdown 渲染视图：透明背景、宽度自适应、无滚动条。"""

    def __init__(self, palette: Dict[str, str], parent=None):
        super().__init__(parent)
        self.setObjectName("agentBubbleText")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setOpenExternalLinks(False)
        self.setOpenLinks(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setStyleSheet(
            "QTextBrowser#agentBubbleText { background: transparent; border: none; }"
        )
        try:
            pal = self.palette()
            pal.setColor(QPalette.ColorRole.Text, QColor(palette["text"]))
            pal.setColor(QPalette.ColorRole.WindowText, QColor(palette["text"]))
            self.setPalette(pal)
        except Exception:
            pass
        self.viewport().setAutoFillBackground(False)
        self.viewport().setObjectName("agentBubbleViewport")
        self.viewport().setStyleSheet(
            "QWidget#agentBubbleViewport { background: transparent; }"
        )
        self.document().setDocumentMargin(0)
        self.document().setDefaultStyleSheet(_agent_document_css(palette))
        try:
            option = self.document().defaultTextOption()
            option.setWrapMode(option.WrapMode.WrapAtWordBoundaryOrAnywhere)
            self.document().setDefaultTextOption(option)
        except Exception:
            pass
        self._max_width = 620

    def set_max_width(self, width: int):
        target = int(max(160, width))
        if target == self._max_width:
            return
        self._max_width = target
        self._sync_geometry()

    def set_bubble_html(self, html_text: str):
        self.setUpdatesEnabled(False)
        try:
            self.setHtml(str(html_text or ""))
            self._sync_geometry()
        finally:
            self.setUpdatesEnabled(True)

    def wheelEvent(self, event):
        # 气泡内部不滚动，滚轮交还给外层对话滚动区
        event.ignore()

    def _sync_geometry(self):
        max_width = int(max(160, self._max_width))
        doc = self.document()
        # 先按上限排版，再取文档理想宽度：短文本/窄表格气泡贴合内容，
        # 长文本与宽表格再按上限换行或收缩，避免气泡右侧出现大片空白。
        doc.setTextWidth(max_width)
        ideal = int(doc.idealWidth() + 0.999)
        width = min(max_width, max(48, ideal + 2))
        self.setFixedWidth(width)
        doc.setTextWidth(width)
        # QTextDocument 对末行行高/降部常少算几像素，固定高度需留余量；
        # 否则最后一行底部会被 QTextBrowser 视口裁掉（真实长消息实测 ≈4px）。
        self.setFixedHeight(max(20, int(doc.size().height() + 0.999) + 12))


class _ShrinkBubble(QFrame):
    """按内容自适应宽度的气泡：宽度 = min(内容自然宽, 可用最大宽)。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._max_width = 520
        self._content_labels: List[QLabel] = []

    def add_content_label(self, label: QLabel) -> None:
        self._content_labels.append(label)

    def set_max_width(self, width: int) -> None:
        target = int(max(120, width))
        if target == self._max_width:
            return
        self._max_width = target
        self._sync_width()

    def _sync_width(self) -> None:
        margins = self.layout().contentsMargins() if self.layout() is not None else None
        pad = (margins.left() + margins.right()) if margins is not None else 0
        natural = 0
        for label in self._content_labels:
            try:
                label.ensurePolished()
                metrics = label.fontMetrics()
                text = label.text() or ""
                for line in (text.splitlines() or [""]):
                    natural = max(natural, metrics.horizontalAdvance(line))
            except RuntimeError:
                pass
        width = min(self._max_width, max(56, natural + pad + 2))
        self.setFixedWidth(width)


class _ClickableFrame(QFrame):
    """可点击卡片（工具调用整行切换折叠）。"""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event):
        try:
            if (
                event.button() == Qt.MouseButton.LeftButton
                and self.rect().contains(event.position().toPoint())
            ):
                self.clicked.emit()
        except Exception:
            pass
        super().mouseReleaseEvent(event)


class ChatTranscriptView(QScrollArea):
    """圆角气泡/卡片列表；对外保留原 chat_browser 的滚动与文本读取接口。"""

    anchorClicked = Signal(QUrl)

    def __init__(self, plain_text_provider: Optional[Callable[[], str]] = None, parent=None):
        super().__init__(parent)
        self._plain_text_provider = plain_text_provider
        self.setObjectName("agentChatBrowser")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumHeight(240)
        self.viewport().setObjectName("agentChatViewport")
        self._container = QWidget()
        self._container.setObjectName("agentChatContainer")
        self._layout = QVBoxLayout(self._container)
        self._layout.setContentsMargins(10, 10, 10, 10)
        self._layout.setSpacing(6)
        self._layout.addStretch(1)
        self.setWidget(self._container)
        self._rows: List[QWidget] = []
        self._width_items: List[Tuple[QWidget, float, int]] = []
        self._width_timer = QTimer(self)
        self._width_timer.setSingleShot(True)
        self._width_timer.timeout.connect(self.apply_widths)

    def toPlainText(self) -> str:
        if callable(self._plain_text_provider):
            try:
                return str(self._plain_text_provider() or "")
            except Exception:
                return ""
        return ""

    def _clear_rows(self):
        while self._layout.count() > 1:
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._rows = []
        self._width_items = []

    def _sync_container(self):
        try:
            self._layout.invalidate()
            self._layout.activate()
            self._container.adjustSize()
        except RuntimeError:
            pass

    def _apply_widths_to(self, items: List[Tuple[QWidget, float, int]]):
        avail = max(240, self.viewport().width() - 24)
        for widget, ratio, extra in list(items):
            try:
                if isinstance(widget, (_BubbleTextView, _ShrinkBubble)):
                    widget.set_max_width(int(avail * ratio) - extra)
                else:
                    widget.setMaximumWidth(int(avail * ratio))
            except RuntimeError:
                pass

    def set_rows(
        self,
        rows: List[QWidget],
        width_items: Optional[List[Tuple[QWidget, float, int]]] = None,
    ):
        self._clear_rows()
        self._rows = list(rows)
        self._width_items = list(width_items or [])
        for row in rows:
            self._layout.insertWidget(self._layout.count() - 1, row)
            row.show()
        self.apply_widths()
        self._sync_container()
        self._width_timer.start(0)

    def append_rows(
        self,
        rows: List[QWidget],
        row_specs: Optional[List[List[Tuple[QWidget, float, int]]]] = None,
    ):
        """只向尾部追加新行，不清空/重建已有行（防止交互时整块对话区闪烁）。"""
        if not rows:
            return
        new_items: List[Tuple[QWidget, float, int]] = []
        for idx, row in enumerate(rows):
            self._layout.insertWidget(self._layout.count() - 1, row)
            row.show()
            if row_specs is not None and idx < len(row_specs):
                new_items.extend(row_specs[idx] or [])
        self._rows.extend(rows)
        if new_items:
            self._width_items.extend(new_items)
            self._apply_widths_to(new_items)
        self._sync_container()

    @staticmethod
    def _widget_in_row(widget: Optional[QWidget], row: Optional[QWidget]) -> bool:
        current = widget
        while current is not None:
            if current is row:
                return True
            current = current.parentWidget()
        return False

    def remove_rows_from(self, index: int) -> None:
        """移除尾部行（用于撤回临时“思考中”占位行），不重建其余行。"""
        index = max(0, min(int(index), len(self._rows)))
        removed = self._rows[index:]
        if not removed:
            return
        self._width_items = [
            item
            for item in self._width_items
            if not any(self._widget_in_row(item[0], row) for row in removed)
        ]
        for row in removed:
            try:
                self._layout.removeWidget(row)
                row.setParent(None)
                row.deleteLater()
            except RuntimeError:
                pass
        self._rows = self._rows[:index]
        self._sync_container()

    def replace_row(
        self,
        index: int,
        row: QWidget,
        spec: Optional[List[Tuple[QWidget, float, int]]] = None,
    ) -> None:
        """原地替换单行（条目类型变化时使用），其余行对象保持不变。"""
        if not (0 <= index < len(self._rows)):
            return
        old = self._rows[index]
        self._width_items = [
            item
            for item in self._width_items
            if not self._widget_in_row(item[0], old)
        ]
        try:
            self._layout.removeWidget(old)
        except RuntimeError:
            pass
        self._layout.insertWidget(index, row)
        row.show()
        self._rows[index] = row
        if spec:
            self._width_items.extend(spec)
            self._apply_widths_to(spec)
        try:
            old.setParent(None)
            old.deleteLater()
        except RuntimeError:
            pass
        self._sync_container()

    def relayout(self):
        """已有行内容/显隐变化后刷新容器布局，不销毁任何子控件。"""
        self._sync_container()

    def apply_widths(self):
        self._apply_widths_to(self._width_items)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.apply_widths()

    def showEvent(self, event):
        super().showEvent(event)
        self._width_timer.start(0)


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
        self._assistant_views: Dict[int, _BubbleTextView] = {}
        self._assistant_activity: Dict[int, _ThinkingActivityStrip] = {}
        self._tool_cards: Dict[int, Dict[str, Any]] = {}
        self._row_widgets: List[QWidget] = []
        self._row_width_specs: List[List[Tuple[QWidget, float, int]]] = []
        self._row_entries: List[Dict[str, Any]] = []
        self._row_fingerprints: List[Any] = []
        self._rendered_dark: Optional[bool] = None
        self._empty_state_shown: bool = False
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
        self._dark = False
        self._palette = _agent_palette(False)
        self._attachments: List[Dict[str, Any]] = []
        self._pending_skill: Optional[Dict[str, Any]] = None
        self._last_usage: Optional[Dict[str, Any]] = None
        self._direct_tool_worker: Optional[DirectToolWorker] = None
        self._builtin_tools_cache: Optional[List[Any]] = None
        self._thinking_enabled = False
        self._thinking_level = "medium"
        self._permission_mode = "ask"
        self._run_started_at: Optional[float] = None
        self._status_pixmap_cache: Dict[Tuple[str, str, int], QPixmap] = {}

        self._build_ui()
        self._stream_timer = QTimer(self)
        self._stream_timer.setSingleShot(True)
        self._stream_timer.setInterval(33)
        self._stream_timer.timeout.connect(self._flush_stream_render)
        self._activity_timer = QTimer(self)
        self._activity_timer.setInterval(80)
        self._activity_timer.timeout.connect(self._on_activity_tick)
        self._thinking_timer = QTimer(self)
        self._thinking_timer.setSingleShot(True)
        self._thinking_timer.setInterval(120)
        self._thinking_timer.timeout.connect(self._on_thinking_timer)
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setInterval(16)
        self._scroll_timer.timeout.connect(self._on_scroll_tick)
        self._scroll_target = 0
        self._auto_scroll_enabled = True
        self._suppress_scroll_track = False
        try:
            scroll_bar = self.chat_browser.verticalScrollBar()
            if scroll_bar is not None:
                scroll_bar.valueChanged.connect(self._on_scroll_value_changed)
                scroll_bar.rangeChanged.connect(self._on_scroll_range_changed)
        except Exception:
            pass
        self._confirm_requested.connect(
            self._on_confirm_requested,
            Qt.ConnectionType.QueuedConnection,
        )
        self._ensure_agent_md_on_startup()
        self._load_agent_preferences()
        self.refresh_models()
        self._set_running(False)
        self.restyle_for_theme(False)

    def _ensure_agent_md_on_startup(self) -> None:
        """启动时加载 agent.md；缺失则自动创建默认模板。"""
        try:
            from agent_core import ensure_agent_md

            cfg = self._load_agent_config_safe()
            md_cfg = cfg.get("agent_md") if isinstance(cfg, dict) else None
            if isinstance(md_cfg, dict) and md_cfg.get("enabled", True) is False:
                return
            ensure_agent_md(config=cfg if isinstance(cfg, dict) else None)
        except Exception:
            pass

    # ── UI 构建 ─────────────────────────────────────────────
    def _build_ui(self):
        self.setObjectName("agentChatRoot")
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # 顶部栏：助手身份 + 模型选择 + 操作按钮
        header = QFrame()
        header.setObjectName("agentHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(10, 6, 10, 6)
        header_layout.setSpacing(8)

        self.avatar_label = QLabel("AI")
        self.avatar_label.setObjectName("agentAvatar")
        self.avatar_label.setFixedSize(32, 32)
        self.avatar_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header_layout.addWidget(self.avatar_label)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)
        self.title_label = QLabel("AI 助手")
        self.title_label.setObjectName("agentTitle")
        title_col.addWidget(self.title_label)
        self.subtitle_label = QLabel("多协议报文解析 · 组帧 · 校验 · 测试方案")
        self.subtitle_label.setObjectName("agentSubtitle")
        title_col.addWidget(self.subtitle_label)
        header_layout.addLayout(title_col)
        header_layout.addStretch(1)

        self.log_btn = QPushButton("")
        self.log_btn.setObjectName("agentLogBtn")
        self.log_btn.setProperty("agentRole", "icon")
        self.log_btn.setFixedSize(26, 26)
        self.log_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _set_widget_icon(self.log_btn, "file-text", 14)
        self.log_btn.setToolTip("打开交互日志（agent_chat_log.jsonl）")
        self.log_btn.clicked.connect(self._open_chat_log)
        header_layout.addWidget(self.log_btn)

        self.settings_btn = QPushButton("设置")
        self.settings_btn.setProperty("agentRole", "header")
        self.settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _set_widget_icon(self.settings_btn, "settings", 13)
        self.settings_btn.clicked.connect(self.open_settings)
        header_layout.addWidget(self.settings_btn)

        self.new_btn = QPushButton("新建对话")
        self.new_btn.setProperty("agentRole", "header")
        self.new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _set_widget_icon(self.new_btn, "plus", 13)
        self.new_btn.clicked.connect(self.new_conversation)
        header_layout.addWidget(self.new_btn)
        root.addWidget(header)

        # 对话区：滚动区内的圆角气泡 / 卡片（保留 chat_browser 名称与读取接口）
        self.chat_browser = ChatTranscriptView(self._transcript_plain_text)
        self.chat_browser.anchorClicked.connect(self._on_anchor_clicked)
        root.addWidget(self.chat_browser, 1)

        # 输入区：输入框全宽在最上方（文本从最左开始），上下文与工具图标在下，状态在容器下方
        self.composer_frame = QFrame()
        self.composer_frame.setObjectName("agentComposer")
        self.composer_frame.setProperty("focused", False)
        composer_layout = QVBoxLayout(self.composer_frame)
        composer_layout.setContentsMargins(10, 8, 8, 6)
        composer_layout.setSpacing(4)

        self.input_edit = ChatInputEdit()
        self.input_edit.setObjectName("agentInput")
        self.input_edit.setPlaceholderText("发消息，输入 / 调用命令…")
        self.input_edit.setFrameShape(QFrame.Shape.NoFrame)
        self.input_edit.document().setDocumentMargin(4)
        self.input_edit.send_requested.connect(self.send_message)
        self.input_edit.textChanged.connect(self._update_slash_popup)
        self.input_edit.files_dropped.connect(self._on_files_dropped)
        self.input_edit.installEventFilter(self)
        composer_layout.addWidget(self.input_edit)

        # 附件栏（位于输入框内、工具栏上方；有附件时才显示）
        self.attachments_frame = QFrame()
        self.attachments_frame.setObjectName("agentAttachments")
        self.attachment_layout = QHBoxLayout(self.attachments_frame)
        self.attachment_layout.setContentsMargins(0, 0, 0, 2)
        self.attachment_layout.setSpacing(6)
        self.attachments_frame.setVisible(False)
        composer_layout.addWidget(self.attachments_frame)

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(4)

        self.model_combo = QComboBox()
        self.model_combo.setObjectName("agentModelCombo")
        self.model_combo.setMinimumWidth(132)
        self.model_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.model_combo.setMinimumContentsLength(10)
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        toolbar.addWidget(self.model_combo)

        self.manage_models_btn = QPushButton("")
        self.manage_models_btn.setObjectName("agentModelManageBtn")
        self.manage_models_btn.setProperty("agentRole", "icon")
        self.manage_models_btn.setFixedSize(26, 26)
        self.manage_models_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _set_widget_icon(self.manage_models_btn, "sliders-horizontal", 14)
        self.manage_models_btn.setToolTip("模型管理")
        self.manage_models_btn.clicked.connect(self.open_model_manager)
        toolbar.addWidget(self.manage_models_btn)

        self.context_usage_label = QLabel("上下文 — / —")
        self.context_usage_label.setObjectName("agentContextUsage")
        toolbar.addWidget(self.context_usage_label)

        self.context_progress = QProgressBar()
        self.context_progress.setObjectName("agentContextProgress")
        self.context_progress.setRange(0, 1000)
        self.context_progress.setTextVisible(False)
        self.context_progress.setFixedWidth(56)
        self.context_progress.setFixedHeight(6)
        toolbar.addWidget(self.context_progress)

        self.context_btn = QPushButton("")
        self.context_btn.setObjectName("agentContextBtn")
        self.context_btn.setProperty("agentRole", "icon")
        self.context_btn.setFixedSize(26, 26)
        self.context_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _set_widget_icon(self.context_btn, "gauge-circle", 14)
        self.context_btn.setToolTip("查看模型上下文、窗口预算、历史消息与系统提示词")
        self.context_btn.clicked.connect(self.open_context_dialog)
        toolbar.addWidget(self.context_btn)

        self.context_chip = QLabel("")
        self.context_chip.setProperty("agentRole", "chip")
        self.context_chip.setToolTip("发送消息时附带的界面上下文")
        toolbar.addWidget(self.context_chip)

        self.skill_chip = QLabel("")
        self.skill_chip.setProperty("agentRole", "chip")
        self.skill_chip.setVisible(False)
        toolbar.addWidget(self.skill_chip)

        toolbar.addStretch(1)

        self.attach_btn = QPushButton("")
        self.attach_btn.setObjectName("agentAttachBtn")
        self.attach_btn.setProperty("agentRole", "icon")
        self.attach_btn.setFixedSize(28, 28)
        self.attach_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _set_widget_icon(self.attach_btn, "paperclip", 15)
        self.attach_btn.setToolTip("添加附件（选择文件，或把文本/日志拖入输入框）")
        self.attach_btn.clicked.connect(self._choose_attachments)
        toolbar.addWidget(self.attach_btn)

        self.thinking_btn = QPushButton("")
        self.thinking_btn.setProperty("agentRole", "icon")
        self.thinking_btn.setCheckable(True)
        self.thinking_btn.setFixedSize(28, 28)
        self.thinking_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _set_widget_icon(self.thinking_btn, "brain", 15)
        self.thinking_btn.setToolTip("思考模式：关（点击开启，把思考等级传给模型）")
        self.thinking_btn.toggled.connect(self._on_thinking_toggled)
        toolbar.addWidget(self.thinking_btn)

        self.thinking_level_combo = QComboBox()
        self.thinking_level_combo.setProperty("agentRole", "compact")
        self.thinking_level_combo.setToolTip("思考等级：低 / 中 / 高")
        self.thinking_level_combo.setFixedWidth(52)
        for key, label in _THINKING_LEVELS:
            self.thinking_level_combo.addItem(label, key)
        self.thinking_level_combo.currentIndexChanged.connect(
            self._on_thinking_level_changed
        )
        toolbar.addWidget(self.thinking_level_combo)

        self.permission_combo = QComboBox()
        self.permission_combo.setProperty("agentRole", "compact")
        self.permission_combo.setToolTip("权限模式：询问 / 自动允许 / 只读")
        self.permission_combo.setIconSize(QSize(13, 13))
        permission_icons = {
            "ask": "shield-question",
            "auto": "shield-check",
            "readonly": "shield-ban",
        }
        for key, label in _PERMISSION_MODES:
            item_icon = _lucide_icon(permission_icons.get(key, "shield"))
            if item_icon is not None:
                self.permission_combo.addItem(item_icon, label, key)
            else:
                self.permission_combo.addItem(label, key)
        self.permission_combo.currentIndexChanged.connect(
            self._on_permission_changed
        )
        toolbar.addWidget(self.permission_combo)

        self.stop_btn = QPushButton("")
        self.stop_btn.setObjectName("agentStopBtn")
        self.stop_btn.setFixedSize(32, 32)
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _set_widget_icon(self.stop_btn, "square", 14)
        self.stop_btn.setToolTip("停止生成")
        self.stop_btn.clicked.connect(self.stop)
        toolbar.addWidget(self.stop_btn)

        self.send_btn = QPushButton("")
        self.send_btn.setObjectName("agentSendBtn")
        self.send_btn.setFixedSize(32, 32)
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _set_colored_widget_icon(self.send_btn, "send", 15, "#ffffff")
        self.send_btn.setToolTip("发送（Enter）")
        self.send_btn.clicked.connect(self.send_message)
        toolbar.addWidget(self.send_btn)

        composer_layout.addLayout(toolbar)
        root.addWidget(self.composer_frame)

        # 状态栏：位于输入框下方
        footer_row = QHBoxLayout()
        footer_row.setContentsMargins(4, 0, 4, 0)
        footer_row.setSpacing(8)
        self.status_spinner = _ActivitySpinner(self._palette, 14)
        footer_row.addWidget(self.status_spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        self.status_label = QLabel("就绪")
        self.status_label.setObjectName("agentStatus")
        footer_row.addWidget(self.status_label)
        self.status_elapsed = QLabel("")
        self.status_elapsed.setObjectName("agentStatusElapsed")
        self.status_elapsed.setMinimumWidth(44)
        self.status_elapsed.setVisible(False)
        footer_row.addWidget(self.status_elapsed, 0, Qt.AlignmentFlag.AlignVCenter)
        footer_row.addStretch(1)
        self.footer_hint = QLabel("Enter 发送 · Shift+Enter 换行 · / 命令")
        self.footer_hint.setObjectName("agentFooterHint")
        footer_row.addWidget(self.footer_hint)
        root.addLayout(footer_row)

        # 斜杠命令弹层（浮在输入框上方）
        self.slash_popup = SlashCommandPopup(self)
        self.slash_popup.commandSelected.connect(self._insert_slash_command)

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
                self.model_combo.setToolTip("请先配置模型 API 与协议")
                return

            try:
                from agent_core.llm_client import (
                    PROTOCOL_LABELS,
                    format_context_window,
                    guess_context_window,
                    normalize_protocol,
                )
            except Exception:  # noqa: BLE001
                PROTOCOL_LABELS = {}
                normalize_protocol = lambda v: str(v or "openai")
                guess_context_window = lambda model="", protocol="": 128_000
                format_context_window = lambda tokens: "128K"

            active_index = 0
            for idx, profile in enumerate(clean_profiles):
                name = str(profile.get("name", "") or "").strip()
                model = str(profile.get("model", "") or "").strip()
                provider = str(profile.get("provider", "") or "").strip()
                protocol = normalize_protocol(profile.get("protocol"))
                proto_label = PROTOCOL_LABELS.get(protocol, protocol)
                label = name or model or f"配置 {idx + 1}"
                self.model_combo.addItem(label, name)
                try:
                    override_window = int(profile.get("context_window") or 0)
                except (TypeError, ValueError):
                    override_window = 0
                window = override_window or guess_context_window(model, protocol)
                tooltip_parts = [
                    part for part in (
                        proto_label, provider, model,
                        f"上下文 {format_context_window(window)}",
                    ) if part
                ]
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
            self._refresh_context_usage()

    def _set_active_model_name(self, profile_name: str) -> bool:
        profile_name = str(profile_name or "").strip()
        if not profile_name:
            return False
        import llm_api_manager as manager

        data = manager.load_profiles()
        if not isinstance(data, dict):
            data = {"profiles": [], "active": ""}
        data["active"] = profile_name
        manager.save_profiles(data)
        return True

    def _on_model_changed(self, index: int):
        if self._refreshing_models or self._running or self._closing:
            return
        profile_name = str(self.model_combo.itemData(index) or "").strip()
        if not profile_name:
            return
        try:
            self._set_active_model_name(profile_name)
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
            self._load_agent_preferences()
            self.status_label.setText("就绪")

    # ── 偏好：思考等级 / 权限模式 ───────────────────────────
    def _load_agent_config_safe(self) -> Dict[str, Any]:
        try:
            from agent_core import load_agent_config

            cfg = load_agent_config()
            if isinstance(cfg, dict):
                return copy.deepcopy(cfg)
        except Exception:  # noqa: BLE001
            pass
        return copy.deepcopy(_FALLBACK_AGENT_CONFIG)

    def _load_agent_preferences(self):
        cfg = self._load_agent_config_safe()
        self._thinking_enabled = bool(cfg.get("thinking_enabled", False))
        level = str(cfg.get("thinking_level") or "medium").strip().lower()
        if level not in {key for key, _ in _THINKING_LEVELS}:
            level = "medium"
        self._thinking_level = level
        mode = str(cfg.get("permission_mode") or "").strip().lower()
        if mode not in {key for key, _ in _PERMISSION_MODES}:
            mode = "auto" if bool(cfg.get("auto_approve_writes", False)) else "ask"
        self._permission_mode = mode
        try:
            self.thinking_btn.blockSignals(True)
            self.thinking_btn.setChecked(self._thinking_enabled)
            self.thinking_btn.blockSignals(False)
            self.thinking_btn.setToolTip(
                f"思考模式：{'开' if self._thinking_enabled else '关'}"
                f" · {_thinking_label(self._thinking_level)}（点击切换）"
            )
            idx = self.thinking_level_combo.findData(self._thinking_level)
            if idx >= 0:
                self.thinking_level_combo.blockSignals(True)
                self.thinking_level_combo.setCurrentIndex(idx)
                self.thinking_level_combo.blockSignals(False)
            self.thinking_level_combo.setEnabled(self._thinking_enabled)
            idx = self.permission_combo.findData(self._permission_mode)
            if idx >= 0:
                self.permission_combo.blockSignals(True)
                self.permission_combo.setCurrentIndex(idx)
                self.permission_combo.blockSignals(False)
            self._refresh_skill_chip()
            self._refresh_context_usage()
        except Exception:
            pass

    def _save_agent_preferences(self, updates: Dict[str, Any]):
        cfg = self._load_agent_config_safe()
        cfg.update(dict(updates or {}))
        if "permission_mode" in updates:
            cfg["auto_approve_writes"] = updates.get("permission_mode") == "auto"
        try:
            from agent_core import save_agent_config

            save_agent_config(cfg)
        except Exception as exc:  # noqa: BLE001
            self.status_label.setText(f"保存偏好失败：{exc}")

    def _on_thinking_toggled(self, checked: bool):
        if self._running or self._closing:
            return
        self._thinking_enabled = bool(checked)
        self.thinking_level_combo.setEnabled(self._thinking_enabled)
        self.thinking_btn.setToolTip(
            f"思考模式：{'开' if self._thinking_enabled else '关'}"
            f" · {_thinking_label(self._thinking_level)}（点击切换）"
        )
        self._save_agent_preferences({"thinking_enabled": self._thinking_enabled})
        self._refresh_context_usage()

    def _on_thinking_level_changed(self, index: int):
        if self._running or self._closing:
            return
        level = str(self.thinking_level_combo.itemData(index) or "medium")
        if level not in {key for key, _ in _THINKING_LEVELS}:
            level = "medium"
        self._thinking_level = level
        self.thinking_btn.setToolTip(
            f"思考模式：{'开' if self._thinking_enabled else '关'}"
            f" · {_thinking_label(self._thinking_level)}（点击切换）"
        )
        self._save_agent_preferences({"thinking_level": self._thinking_level})
        self._refresh_context_usage()

    def _on_permission_changed(self, index: int):
        if self._running or self._closing:
            return
        mode = str(self.permission_combo.itemData(index) or "ask")
        if mode not in {key for key, _ in _PERMISSION_MODES}:
            mode = "ask"
        self._permission_mode = mode
        self._save_agent_preferences({"permission_mode": self._permission_mode})
        self.status_label.setText(f"权限：{_permission_label(self._permission_mode)}")

    def _set_thinking_state(self, enabled: Optional[bool] = None, level: Optional[str] = None):
        updates: Dict[str, Any] = {}
        if enabled is not None:
            self._thinking_enabled = bool(enabled)
            updates["thinking_enabled"] = self._thinking_enabled
        if level is not None:
            if level not in {key for key, _ in _THINKING_LEVELS}:
                level = "medium"
            self._thinking_level = level
            updates["thinking_level"] = self._thinking_level
        if updates:
            self._save_agent_preferences(updates)
        self._load_agent_preferences()

    def _set_permission_mode(self, mode: str):
        if mode not in {key for key, _ in _PERMISSION_MODES}:
            mode = "ask"
        self._permission_mode = mode
        self._save_agent_preferences({"permission_mode": mode})
        self._load_agent_preferences()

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
        was_running = self._running
        self._running = bool(running)
        enabled = not self._running
        self.input_edit.setEnabled(enabled)
        self.send_btn.setEnabled(enabled)
        self.send_btn.setVisible(enabled)
        self.stop_btn.setEnabled(self._running)
        self.stop_btn.setVisible(self._running)
        self.new_btn.setEnabled(enabled)
        self.settings_btn.setEnabled(enabled)
        self.manage_models_btn.setEnabled(enabled)
        self.model_combo.setEnabled(enabled and self._has_profiles)
        self.attach_btn.setEnabled(enabled)
        self.thinking_btn.setEnabled(enabled)
        self.thinking_level_combo.setEnabled(enabled and self._thinking_enabled)
        self.permission_combo.setEnabled(enabled)
        self.context_btn.setEnabled(True)
        try:
            self.status_label.setProperty("running", self._running)
            style = self.status_label.style()
            if style is not None:
                style.unpolish(self.status_label)
                style.polish(self.status_label)
        except Exception:
            pass
        try:
            if self._running:
                if not was_running:
                    self._run_started_at = time.monotonic()
                self.status_elapsed.setVisible(True)
                self.status_elapsed.setText(self._elapsed_text())
                self.status_spinner.set_active(True)
                if not self._activity_timer.isActive():
                    self._activity_timer.start()
            else:
                self._run_started_at = None
                self._activity_timer.stop()
                self.status_spinner.set_active(False)
                self.status_elapsed.setText("")
                self.status_elapsed.setVisible(False)
                for refs in list(self._tool_cards.values()):
                    spinner = refs.get("spinner")
                    if spinner is not None:
                        spinner.set_active(False)
                for strip in list(self._assistant_activity.values()):
                    if strip is not None:
                        strip.set_active(False)
        except Exception:
            pass

    # ── 活动状态动效 ────────────────────────────────────────
    def _elapsed_text(self) -> str:
        if self._run_started_at is None:
            return ""
        seconds = max(0.0, time.monotonic() - self._run_started_at)
        if seconds < 60:
            return f"{seconds:.1f}s"
        if seconds < 3600:
            return f"{int(seconds // 60)}m{int(seconds % 60):02d}s"
        return f"{int(seconds // 3600)}h{int((seconds % 3600) // 60):02d}m"

    def _on_activity_tick(self):
        if self._closing:
            return
        try:
            self.status_spinner.advance()
        except RuntimeError:
            return
        elapsed = self._elapsed_text()
        if self._running and self.status_elapsed.text() != elapsed:
            self.status_elapsed.setText(elapsed)
        for refs in list(self._tool_cards.values()):
            spinner = refs.get("spinner")
            if spinner is not None:
                try:
                    spinner.advance()
                except RuntimeError:
                    pass
        for strip in list(self._assistant_activity.values()):
            if strip is None:
                continue
            try:
                strip.advance()
                if (
                    strip.spinner.is_active()
                    and strip.elapsed_label.text() != elapsed
                ):
                    strip.elapsed_label.setText(elapsed)
            except RuntimeError:
                pass

    # ── 主题 ────────────────────────────────────────────────
    def restyle_for_theme(self, dark: bool = False):
        """按当前主题切换整体配色（主窗口主题切换 / 创建时调用）。"""
        self._dark = bool(dark)
        self._palette = _agent_palette(self._dark)
        self._status_pixmap_cache = {}
        self.setStyleSheet(_agent_qss(self._palette))
        try:
            self.status_spinner.set_palette(self._palette)
        except Exception:
            pass
        try:
            pal = self.input_edit.palette()
            pal.setColor(
                QPalette.ColorRole.PlaceholderText,
                QColor(self._palette["muted"]),
            )
            self.input_edit.setPalette(pal)
        except RuntimeError:
            pass
        self._render_conversation()

    def _avatar_pixmap(self, role: str) -> QPixmap:
        p = self._palette
        if role == "user":
            text, bg, fg = "我", p["user_avatar_bg"], p["user_avatar_text"]
        else:
            text, bg, fg = "AI", p["avatar_bg"], p["avatar_text"]
        key = (text, bg, fg)
        cache = getattr(self, "_avatar_cache", None)
        if cache is None:
            cache = {}
            self._avatar_cache = cache
        pixmap = cache.get(key)
        if pixmap is None or pixmap.isNull():
            pixmap = _make_avatar_pixmap(text, bg, fg)
            cache[key] = pixmap
        return pixmap

    def _avatar_label(self, role: str) -> QLabel:
        label = QLabel()
        label.setObjectName("agentUserAvatar" if role == "user" else "agentAssistantAvatar")
        label.setFixedSize(26, 26)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet("background: transparent; border: none;")
        pixmap = self._avatar_pixmap(role).scaled(
            26,
            26,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        label.setPixmap(pixmap)
        return label

    def _on_anchor_clicked(self, url: QUrl):
        scheme = url.scheme().lower()
        if scheme == "tooltoggle":
            raw = url.toString().split(":", 1)[-1].strip("/")
            try:
                self._toggle_tool_entry(int(raw))
            except (TypeError, ValueError):
                pass
            return
        if scheme == "suggest":
            key = url.path().lstrip("/")
            prompt = _AGENT_SUGGESTIONS.get(key)
            if prompt:
                self.input_edit.setPlainText(prompt)
                self.focus_input()
            return
        if scheme in ("http", "https", "mailto"):
            QDesktopServices.openUrl(url)

    def new_conversation(self):
        if self._running or self._closing:
            return
        self._cancel_stream_render()
        self._cancel_thinking_timer()
        try:
            if hasattr(self, "_scroll_timer"):
                self._scroll_timer.stop()
        except Exception:
            pass
        self._auto_scroll_enabled = True
        self._history = []
        self._entries = []
        self._run_errors = []
        self._attachments = []
        self._pending_skill = None
        self._last_usage = None
        self.input_edit.clear()
        self.slash_popup.hide_popup()
        self._render_attachments()
        self._refresh_skill_chip()
        self._refresh_context_usage()
        self.status_label.setText("就绪")
        self.status_elapsed.setText("")
        self.status_elapsed.setVisible(False)
        self._persist_chat_log("clear", "新建对话")
        self._render_conversation()
        self.input_edit.setFocus()

    def stop(self):
        if not self._running:
            return
        self._cancel_thinking_timer()
        if self._direct_tool_worker is not None:
            self._direct_tool_worker.stop()
            self.status_label.setText("工具执行中…")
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

    # ── 上下文估算 / 展示 ───────────────────────────────────
    def _history_token_estimate(self) -> int:
        total = 0
        for msg in self._history:
            if not isinstance(msg, dict):
                continue
            total += _estimate_tokens(str(msg.get("content") or ""))
            tool_calls = msg.get("tool_calls")
            if tool_calls:
                try:
                    total += _estimate_tokens(json.dumps(tool_calls, ensure_ascii=False, default=str))
                except Exception:
                    total += 64
        return total

    def _system_prompt_snapshot(self, profile: Optional[Dict[str, Any]] = None,
                                config: Optional[Dict[str, Any]] = None) -> str:
        if profile is None or config is None:
            profile, config, err = self._load_agent_runtime()
            if err is not None:
                return ""
        try:
            from agent_core import AgentMdStore, build_system_prompt, MemoryStore, SkillRegistry

            skills = SkillRegistry().list_skills() if config.get("skills_enabled", True) else []
            tools = self._get_builtin_tools() if config.get("skills_enabled", True) else []
            memory = MemoryStore() if config.get("memory_enabled", True) else None
            md_cfg = config.get("agent_md") if isinstance(config.get("agent_md"), dict) else {}
            agent_md = (
                AgentMdStore.from_config(config)
                if md_cfg.get("enabled", True) is not False
                else False
            )
            return build_system_prompt(
                config=config,
                skills=skills,
                context=self._current_context(),
                tools=tools,
                memory=memory,
                agent_md=agent_md,
            )
        except Exception:
            return ""

    def _context_snapshot(self) -> Dict[str, Any]:
        profile, config, _err = self._load_agent_runtime()
        profile = profile if isinstance(profile, dict) else {}
        config = config if isinstance(config, dict) else dict(_FALLBACK_AGENT_CONFIG)
        model = str(profile.get("model") or "").strip()
        window = _guess_context_window(model, str(profile.get("protocol") or ""))
        try:
            override = int(profile.get("context_window") or 0)
            if override > 0:
                window = override
        except (TypeError, ValueError):
            pass
        system_prompt = self._system_prompt_snapshot(profile, config)
        used = _estimate_tokens(system_prompt) + self._history_token_estimate()
        for attachment in self._attachments:
            used += _estimate_tokens(str(attachment.get("text") or ""))
        if self._pending_skill:
            used += _estimate_tokens(str(self._pending_skill.get("body") or ""))
        pct = min(1000, int(round(used / max(1, window) * 1000)))
        try:
            tools = self._get_builtin_tools()
        except Exception:
            tools = []
        agent_md_status: Dict[str, Any] = {}
        try:
            from agent_core import AgentMdStore

            agent_md_status = AgentMdStore.from_config(config).status()
        except Exception:
            agent_md_status = {}
        return {
            "profile": profile,
            "model": model,
            "model_name": str(profile.get("name") or model or "未配置"),
            "provider": str(profile.get("provider") or ""),
            "protocol": str(profile.get("protocol") or ""),
            "context_window": window,
            "estimated_tokens": used,
            "percent": pct,
            "history_count": len(self._history),
            "tool_count": len(tools),
            "attachment_count": len(self._attachments),
            "thinking_enabled": self._thinking_enabled,
            "thinking_level": self._thinking_level,
            "permission_mode": self._permission_mode,
            "system_prompt": system_prompt,
            "agent_md": agent_md_status,
            "context": self._current_context(),
            "last_usage": copy.deepcopy(self._last_usage)
            if isinstance(self._last_usage, dict)
            else None,
        }

    def _refresh_context_usage(self):
        try:
            snap = self._context_snapshot()
            self.context_usage_label.setText(
                f"上下文 {_format_token_count(snap['estimated_tokens'])} / "
                f"{_format_token_count(snap['context_window'])}"
            )
            self.context_progress.setValue(int(snap.get("percent") or 0))
            tip_parts = [
                f"模型：{snap['model'] or '未配置'}",
                f"估算：{snap['estimated_tokens']} tokens（{snap['percent'] / 10:.1f}%）",
                f"历史消息：{snap['history_count']} 条",
                f"附件：{snap['attachment_count']} 个",
                f"思考：{'开' if snap['thinking_enabled'] else '关'} · {_thinking_label(snap['thinking_level'])}",
                f"权限：{_permission_label(snap['permission_mode'])}",
            ]
            usage = snap.get("last_usage")
            if isinstance(usage, dict):
                prompt_t = usage.get("prompt_tokens")
                completion_t = usage.get("completion_tokens")
                total_t = usage.get("total_tokens")
                if prompt_t is not None or total_t is not None:
                    tip_parts.append(
                        f"最近请求：prompt={prompt_t or 0} completion={completion_t or 0} total={total_t or 0}"
                    )
            self.context_usage_label.setToolTip("\n".join(tip_parts))
            ctx = snap.get("context") or {}
            summary_parts: List[str] = []
            if isinstance(ctx, dict) and ctx:
                proto = ctx.get("protocol") or ctx.get("protocol_name") or ctx.get("current_protocol")
                if proto not in (None, ""):
                    summary_parts.append(str(proto))
                frame = ctx.get("frame_hex") or ctx.get("current_frame") or ctx.get("last_frame")
                if frame not in (None, ""):
                    compact = re.sub(r"\s+", "", str(frame))
                    summary_parts.append("报文 " + _truncate(compact, 18))
                if not summary_parts:
                    summary_parts.append(f"上下文 {len(ctx)} 项")
            self.context_chip.setText(" · ".join(summary_parts))
            self.context_chip.setVisible(bool(summary_parts))
        except Exception:
            pass

    def _context_dialog_text(self) -> str:
        snap = self._context_snapshot()
        profile = snap.get("profile") or {}
        lines = [
            "【模型】",
            f"名称：{snap.get('model_name') or '未配置'}",
            f"模型：{snap.get('model') or '（未配置）'}",
            f"提供方：{snap.get('provider') or '—'}",
            f"协议：{snap.get('protocol') or '—'}",
            "",
            "【上下文预算】",
            f"窗口：{_format_token_count(snap.get('context_window', 0))} tokens",
            f"估算占用：{snap.get('estimated_tokens', 0)} tokens（{snap.get('percent', 0) / 10:.1f}%）",
            f"历史消息：{snap.get('history_count', 0)} 条",
            f"附件：{snap.get('attachment_count', 0)} 个",
            f"可用工具：{snap.get('tool_count', 0)} 个",
            "",
            "【运行偏好】",
            f"思考等级：{'开启' if snap.get('thinking_enabled') else '关闭'} · {_thinking_label(snap.get('thinking_level', 'medium'))}",
            f"权限模式：{_permission_label(snap.get('permission_mode', 'ask'))}",
        ]
        usage = snap.get("last_usage")
        if isinstance(usage, dict):
            lines.extend([
                "",
                "【最近请求用量】",
                f"prompt_tokens：{usage.get('prompt_tokens', 0)}",
                f"completion_tokens：{usage.get('completion_tokens', 0)}",
                f"total_tokens：{usage.get('total_tokens', 0)}",
            ])
        ctx = snap.get("context") or {}
        lines.extend(["", "【当前界面上下文】"])
        if isinstance(ctx, dict) and ctx:
            try:
                lines.append(json.dumps(ctx, ensure_ascii=False, indent=2, default=str))
            except Exception:
                lines.append(str(ctx))
        else:
            lines.append("（空）")
        md_status = snap.get("agent_md") if isinstance(snap.get("agent_md"), dict) else {}
        if md_status:
            lines.extend([
                "",
                "【Agent 经验文件（agent.md）】",
                f"路径：{md_status.get('path', '—')}",
                f"大小：{md_status.get('chars', 0)} / {md_status.get('max_chars', 0)} 字符",
                f"经验条目：{md_status.get('experience_count', 0)} 条"
                f"（内联 {md_status.get('inline_count', 0)} / 经验库 {md_status.get('external_count', 0)}）",
                f"经验库目录：{md_status.get('experience_dir', '—')}",
            ])
        lines.extend([
            "",
            "【交互日志】",
            str(self._chat_log_path()),
            "",
            "【系统提示词】",
            snap.get("system_prompt") or "（无法构建）",
        ])
        return "\n".join(lines)

    def open_context_dialog(self):
        try:
            dlg = AgentContextDialog(self._context_dialog_text(), self._palette, self)
            dlg.exec()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "模型上下文", f"无法打开上下文详情：{exc}")

    # ── 附件 ────────────────────────────────────────────────
    def _choose_attachments(self):
        if self._running or self._closing:
            return
        try:
            paths, _ = QFileDialog.getOpenFileNames(
                self,
                "选择附件",
                "",
                "文本/日志文件 (*.txt *.log *.md *.json *.csv *.hex *.py *.xml *.yaml *.yml);;所有文件 (*.*)",
            )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "添加附件", f"无法打开文件选择框：{exc}")
            return
        for path in paths or []:
            err = self._add_attachment(path)
            if err:
                self._append_info(f"附件未加载（{Path(path).name}）：{err}")

    def _on_files_dropped(self, paths: List[str]):
        if self._running or self._closing:
            return
        loaded = 0
        for path in paths or []:
            err = self._add_attachment(path)
            if err:
                self._append_info(f"附件未加载（{Path(path).name}）：{err}")
            else:
                loaded += 1
        if loaded:
            self.status_label.setText(f"已添加 {loaded} 个附件")

    def _add_attachment(self, path: str) -> Optional[str]:
        try:
            p = Path(str(path)).expanduser()
            if not p.exists() or not p.is_file():
                return "文件不存在或不是普通文件"
            size = p.stat().st_size
            with p.open("rb") as fh:
                raw = fh.read(_MAX_ATTACHMENT_BYTES + 1)
            truncated = False
            if len(raw) > _MAX_ATTACHMENT_BYTES:
                raw = raw[:_MAX_ATTACHMENT_BYTES]
                truncated = True
            if b"\x00" in raw[:8192]:
                return "仅支持文本/日志文件（检测到二进制内容）"
            text = None
            for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
                try:
                    text = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            if text is None:
                return "无法按 UTF-8/GBK 解码文件内容"
            if len(text) > _MAX_ATTACHMENT_CHARS:
                text = text[:_MAX_ATTACHMENT_CHARS]
                truncated = True
            entry = {
                "path": str(p),
                "name": p.name,
                "text": text,
                "size": size,
                "truncated": truncated,
            }
            self._attachments = [
                a for a in self._attachments if a.get("path") != entry["path"]
            ]
            self._attachments.append(entry)
            self._render_attachments()
            self._refresh_context_usage()
            return None
        except Exception as exc:  # noqa: BLE001
            return str(exc)

    def _remove_attachment(self, index: int):
        if self._running:
            return
        if 0 <= index < len(self._attachments):
            name = self._attachments[index].get("name", "")
            self._attachments.pop(index)
            self._render_attachments()
            self._refresh_context_usage()
            self.status_label.setText(f"已移除附件：{name}")

    def _render_attachments(self):
        try:
            while self.attachment_layout.count():
                item = self.attachment_layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()
            for idx, attachment in enumerate(self._attachments):
                name = str(attachment.get("name") or "附件")
                suffix = "（截断）" if attachment.get("truncated") else ""
                btn = QPushButton(f"{name}{suffix}  ×")
                btn.setProperty("agentRole", "attachment")
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                _set_widget_icon(btn, "paperclip", 12)
                btn.setToolTip(
                    f"{attachment.get('path', '')}\n原始大小 {attachment.get('size', 0)} 字节"
                )
                btn.clicked.connect(
                    lambda checked=False, i=idx: self._remove_attachment(i)
                )
                self.attachment_layout.addWidget(btn)
            self.attachments_frame.setVisible(bool(self._attachments))
        except Exception:
            pass

    def _refresh_skill_chip(self):
        try:
            skill = self._pending_skill
            if isinstance(skill, dict) and skill.get("name"):
                self.skill_chip.setText(f"技能：{skill.get('name')}")
                self.skill_chip.setToolTip(
                    str(skill.get("description") or "发送下一条消息时将附带该技能说明")
                )
                self.skill_chip.setVisible(True)
            else:
                self.skill_chip.setVisible(False)
        except Exception:
            pass

    # ── 斜杠命令 ────────────────────────────────────────────
    def _update_slash_popup(self):
        try:
            if not self.input_edit.isEnabled():
                self.slash_popup.hide_popup()
                return
            text = self.input_edit.toPlainText()
            if not text.startswith("/") or "\n" in text or " " in text or "\t" in text:
                self.slash_popup.hide_popup()
                return
            self.slash_popup.show_above(self.composer_frame, text)
        except Exception:
            pass

    def _insert_slash_command(self, command: str):
        command = str(command or "").strip()
        if not command:
            return
        takes_args = any(
            name == command and needs_args
            for name, _desc, needs_args in _SLASH_COMMANDS
        )
        self.slash_popup.hide_popup()
        self.input_edit.setPlainText(command + (" " if takes_args else ""))
        if not takes_args:
            self.slash_popup.hide_popup()
        cursor = self.input_edit.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.input_edit.setTextCursor(cursor)
        self.input_edit.setFocus()

    def eventFilter(self, watched, event):
        if watched is self.input_edit and event.type() in (
            QEvent.Type.FocusIn,
            QEvent.Type.FocusOut,
        ):
            try:
                self.composer_frame.setProperty(
                    "focused", event.type() == QEvent.Type.FocusIn
                )
                style = self.composer_frame.style()
                if style is not None:
                    style.unpolish(self.composer_frame)
                    style.polish(self.composer_frame)
            except Exception:
                pass
            return super().eventFilter(watched, event)
        if (
            watched is self.input_edit
            and event.type() == QEvent.Type.KeyPress
            and self.slash_popup.isVisible()
        ):
            key = event.key()
            if key == Qt.Key.Key_Down:
                self.slash_popup.move_selection(1)
                event.accept()
                return True
            if key == Qt.Key.Key_Up:
                self.slash_popup.move_selection(-1)
                event.accept()
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab):
                if not (
                    key == Qt.Key.Key_Return
                    and (event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                ):
                    command = self.slash_popup.current_command()
                    if command:
                        typed = self.input_edit.toPlainText().strip()
                        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and typed == command:
                            # 已输入完整命令 → 直接执行（交由 keyPressEvent 发 send_requested）
                            self.slash_popup.hide_popup()
                            return super().eventFilter(watched, event)
                        self._insert_slash_command(command)
                        event.accept()
                        return True
            if key == Qt.Key.Key_Escape:
                self.slash_popup.hide_popup()
                event.accept()
                return True
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        try:
            if hasattr(self, "slash_popup") and not self.slash_popup.isHidden():
                self.slash_popup.show_above(
                    self.composer_frame, self.input_edit.toPlainText()
                )
        except Exception:
            pass

    def _parse_slash(self, text: str) -> Tuple[str, str]:
        body = str(text or "").strip()
        if body.startswith("/"):
            body = body[1:].strip()
        if not body:
            return "", ""
        parts = body.split(None, 1)
        cmd = parts[0].lower()
        cmd = _SLASH_ALIASES.get(cmd, "/" + cmd)
        args = parts[1].strip() if len(parts) > 1 else ""
        return cmd, args

    def _chat_log_path(self) -> Path:
        try:
            import app_paths

            return Path(app_paths.data_path("agent_chat_log.jsonl"))
        except Exception:
            return Path("agent_chat_log.jsonl")

    def _open_chat_log(self):
        path = self._chat_log_path()
        if not path.exists():
            self._append_info(f"交互日志尚未生成：{path}")
            return
        try:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        except Exception as exc:  # noqa: BLE001
            self._append_info(f"无法打开交互日志：{exc}（路径：{path}）")

    def _persist_chat_log(self, kind: str, text: str = "", **extra):
        """把交互事件追加到持久日志（JSONL）；失败不影响界面。"""
        try:
            record = {
                "ts": datetime.now().isoformat(timespec="seconds"),
                "kind": str(kind or ""),
                "text": str(text or ""),
                "run": self._run_token,
            }
            for key, value in (extra or {}).items():
                if value not in (None, "", [], {}):
                    record[key] = value
            path = self._chat_log_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
                fh.flush()
        except Exception:
            pass

    def _append_info(self, text: str):
        self._entries.append(
            {"kind": "info", "text": str(text or ""), "run": self._run_token}
        )
        self._persist_chat_log("info", text)
        self._render_conversation()

    def _append_assistant_text(self, text: str):
        self._entries.append(
            {
                "kind": "assistant",
                "text": str(text or ""),
                "streaming": False,
                "run": self._run_token,
            }
        )
        self._persist_chat_log("assistant", text)
        self._render_conversation()

    def _slash_help_markdown(self) -> str:
        lines = [
            "### 斜杠命令",
            "",
            "| 命令 | 说明 |",
            "| --- | --- |",
        ]
        for name, desc, _takes_args in _SLASH_COMMANDS:
            lines.append(f"| `{name}` | {desc} |")
        lines.extend([
            "",
            "提示：输入 `/` 会弹出候选列表（↑/↓ 选择，Enter/Tab 确认，Esc 关闭）；"
            "也可把文本/日志文件直接拖进输入框作为附件。",
        ])
        return "\n".join(lines)

    def _slash_models_markdown(self) -> str:
        try:
            from agent_core import list_model_profiles
            from agent_core.llm_client import PROTOCOL_LABELS, normalize_protocol

            profiles = [p for p in (list_model_profiles() or []) if isinstance(p, dict)]
        except Exception as exc:  # noqa: BLE001
            return f"读取模型列表失败：{exc}"
        if not profiles:
            return "尚未配置模型，请点击「模型管理」添加。"
        lines = ["### 可用模型", "", "| # | 名称 | 协议 | 模型 |", "| --- | --- | --- | --- |"]
        for idx, profile in enumerate(profiles, 1):
            name = str(profile.get("name") or "").strip() or f"配置 {idx}"
            if profile.get("active") is True:
                name += "（当前）"
            proto = normalize_protocol(profile.get("protocol"))
            proto_label = PROTOCOL_LABELS.get(proto, proto)
            model = str(profile.get("model") or "")
            lines.append(
                f"| {idx} | {_md_cell(name)} | "
                f"{_md_cell(proto_label)} | {_md_cell(model)} |"
            )
        lines.append("")
        lines.append("使用 `/model <名称|序号>` 切换。")
        return "\n".join(lines)

    def _slash_skill(self, args: str) -> Tuple[bool, Optional[str]]:
        arg = str(args or "").strip()
        try:
            from agent_core import SkillRegistry

            registry = SkillRegistry()
            if not arg or arg.lower() in ("list", "ls"):
                skills = registry.list_skills()
                if not skills:
                    self._append_info("没有可用技能。")
                    return True, None
                lines = ["### 可用技能", "", "| 名称 | 说明 |", "| --- | --- |"]
                for skill in skills:
                    name = str(skill.get("name") or "")
                    desc = str(skill.get("description") or "").replace("\n", " ")
                    lines.append(f"| `{name}` | {_md_cell(desc)} |")
                lines.extend([
                    "",
                    "用法：`/skill <名称>` 让下一条消息携带技能说明；"
                    "或 `/skill <名称> <问题>` 立即发送。",
                ])
                self._append_assistant_text("\n".join(lines))
                return True, None
            if arg.lower() in ("clear", "none", "off"):
                self._pending_skill = None
                self._refresh_skill_chip()
                self._append_info("已取消待发送的技能。")
                return True, None
            parts = arg.split(None, 1)
            name = parts[0]
            prompt = parts[1].strip() if len(parts) > 1 else ""
            skill = registry.get(name)
            if skill is None:
                self._append_info(f"未找到技能：{name}（输入 /skill list 查看全部）")
                return True, None
            if prompt:
                self._pending_skill = None
                self._refresh_skill_chip()
                transformed = (
                    f"【使用技能：{skill.get('name')}】\n"
                    f"{skill.get('body') or ''}\n\n"
                    f"【用户请求】\n{prompt}"
                )
                return False, transformed
            self._pending_skill = skill
            self._refresh_skill_chip()
            self._refresh_context_usage()
            self._append_info(
                f"已指定技能：{skill.get('name')}（发送下一条消息时附带）"
            )
            return True, None
        except Exception as exc:  # noqa: BLE001
            self._append_info(f"技能命令失败：{exc}")
            return True, None

    def _slash_experience(self, args: str) -> Tuple[bool, Optional[str]]:
        arg = str(args or "").strip()
        try:
            from agent_core import AgentMdStore

            cfg = self._load_agent_config_safe()
            store = AgentMdStore.from_config(cfg)
            store.ensure()
            if not arg or arg.lower() in ("list", "ls"):
                status = store.status()
                items = store.list_experiences(limit=30)
                lines = [
                    "### agent.md 经验库",
                    "",
                    f"- 文件：`{status['path']}`",
                    f"- 大小：{status['chars']} / {status['max_chars']} 字符",
                    f"- 经验条目：{status['experience_count']} 条"
                    f"（内联 {status['inline_count']} / 经验库 {status['external_count']}）",
                ]
                if not items:
                    lines.append("\n_暂无经验记录。_")
                else:
                    lines.extend(["", "| ID | 摘要 | 标签 | 位置 |", "| --- | --- | --- | --- |"])
                    for e in items:
                        loc = "经验库" if e.get("external") else "内联"
                        lines.append(
                            f"| `{_md_cell(e.get('id', ''))}` | {_md_cell(e.get('summary', ''))} | "
                            f"{_md_cell('、'.join(e.get('tags') or []))} | {loc} |"
                        )
                lines.extend([
                    "",
                    "用法：`/experience search <关键词>`、`/experience show <id>`、"
                    "`/experience add <摘要>`。",
                ])
                self._append_assistant_text("\n".join(lines))
                return True, None
            parts = arg.split(None, 1)
            sub = parts[0].lower()
            rest = parts[1].strip() if len(parts) > 1 else ""
            if sub == "search":
                if not rest:
                    self._append_info("用法：/experience search <关键词>")
                    return True, None
                hits = store.search(rest, limit=8)
                if not hits:
                    self._append_assistant_text(f"未检索到与「{rest}」相关的经验。")
                    return True, None
                lines = [f"### 经验检索：{rest}", "", "| ID | 摘要 | 标签 |", "| --- | --- | --- |"]
                for h in hits:
                    lines.append(
                        f"| `{_md_cell(h.get('id', ''))}` | {_md_cell(h.get('summary', ''))} | "
                        f"{_md_cell('、'.join(h.get('tags') or []))} |"
                    )
                lines.append("\n查看详情：`/experience show <id>`")
                self._append_assistant_text("\n".join(lines))
                return True, None
            if sub == "show":
                if not rest:
                    self._append_info("用法：/experience show <id>")
                    return True, None
                item = store.get_experience(rest)
                if item is None:
                    self._append_info(f"未找到经验：{rest}")
                    return True, None
                lines = [
                    f"### [{item.get('id')}] {item.get('summary')}",
                    "",
                    f"- 标签：{'、'.join(item.get('tags') or []) or '无'}",
                    f"- 触发词：{'、'.join(item.get('triggers') or []) or '无'}",
                    f"- 位置：{'经验库 ' + str(item.get('detail_file') or '') if item.get('external') else 'agent.md 内联'}",
                    f"- 更新时间：{item.get('updated', '')}",
                    "",
                    str(item.get("detail") or "（无详情）"),
                ]
                self._append_assistant_text("\n".join(lines))
                return True, None
            if sub == "add":
                if not rest:
                    self._append_info("用法：/experience add <摘要>")
                    return True, None
                res = store.record_experience(summary=rest, source="manual")
                item = res.get("item") or {}
                self._append_info(
                    f"已记录经验 [{item.get('id', '')}]：{item.get('summary', '')}"
                    + ("（已分层压缩到经验库）" if res.get("compacted") else "")
                )
                self._refresh_context_usage()
                return True, None
            self._append_info("用法：/experience [list|search <词>|show <id>|add <摘要>]")
            return True, None
        except Exception as exc:  # noqa: BLE001
            self._append_info(f"经验命令失败：{exc}")
            return True, None

    def _get_builtin_tools(self) -> List[Any]:
        if self._builtin_tools_cache is not None:
            return list(self._builtin_tools_cache)
        tools: List[Any] = []
        try:
            from agent_core import AgentMdStore, MemoryStore, SkillRegistry, build_builtin_tools

            cfg = self._load_agent_config_safe()
            memory = MemoryStore() if cfg.get("memory_enabled", True) else None
            skills = SkillRegistry() if cfg.get("skills_enabled", True) else None
            md_cfg = cfg.get("agent_md") if isinstance(cfg.get("agent_md"), dict) else {}
            agent_md = (
                AgentMdStore.from_config(cfg)
                if md_cfg.get("enabled", True) is not False
                else None
            )
            tools = build_builtin_tools(
                memory=memory,
                skills=skills,
                include_agent_tools=True,
                agent_md=agent_md,
            )
        except Exception:
            try:
                from agent_core.tool_registry import build_builtin_tools

                tools = build_builtin_tools(include_agent_tools=True)
            except Exception:
                tools = []
        self._builtin_tools_cache = list(tools or [])
        return list(self._builtin_tools_cache)

    def _find_builtin_tool(self, name: str):
        for tool in self._get_builtin_tools():
            if getattr(tool, "name", "") == name:
                return tool
        return None

    def _tools_markdown(self) -> str:
        tools = self._get_builtin_tools()
        if not tools:
            return "当前没有可用工具。"
        lines = ["### 可用工具", "", "| 名称 | 写操作 | 说明 |", "| --- | --- | --- |"]
        for tool in tools:
            name = str(getattr(tool, "name", "") or "")
            writes = "是" if bool(getattr(tool, "writes", False)) else "否"
            desc = str(getattr(tool, "description", "") or "").splitlines()[0].strip()
            lines.append(f"| `{name}` | {writes} | {_md_cell(desc)} |")
        lines.extend([
            "",
            "用法：`/tool <名称> {JSON参数}` 直接调用；"
            "`/tool <名称> --schema` 查看参数结构。",
        ])
        return "\n".join(lines)

    def _ask_write_permission_sync(self, tool_name: str, arguments: Any) -> bool:
        try:
            args_text = json.dumps(
                arguments,
                ensure_ascii=False,
                indent=2,
                default=str,
            )
        except Exception:
            args_text = str(arguments)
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
            return answer == QMessageBox.StandardButton.Yes
        except Exception:
            return False

    def _start_direct_tool(self, tool_name: str, arguments: Dict[str, Any]):
        tool = self._find_builtin_tool(tool_name)
        if tool is None:
            self._append_info(
                f"未找到工具：{tool_name}（输入 /tool list 查看全部）"
            )
            return
        if bool(getattr(tool, "writes", False)):
            if self._permission_mode == "readonly":
                self._append_info(f"只读模式禁止写操作：{tool_name}")
                return
            if self._permission_mode == "ask":
                if not self._ask_write_permission_sync(tool_name, arguments):
                    self._append_info(f"用户拒绝执行写入工具：{tool_name}")
                    return
        entry_id = f"slash-tool-{len(self._entries)}-{self._run_token}"
        self._entries.append(
            {
                "kind": "tool",
                "id": entry_id,
                "name": tool_name,
                "arguments": self._format_arguments(arguments),
                "status": "running",
                "summary": "",
                "collapsed": True,
                "run": self._run_token,
            }
        )
        self._persist_chat_log("tool_call", tool_name, arguments=arguments)
        self.status_label.setText(f"正在调用工具 {tool_name}…")
        self._set_running(True)
        self._render_conversation()
        worker = DirectToolWorker(tool_name, arguments, self._get_builtin_tools(), self)
        worker.done.connect(self._on_direct_tool_done, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(self._on_worker_finished, Qt.ConnectionType.QueuedConnection)
        self._direct_tool_worker = worker
        self._live_workers.append(worker)
        worker.start()

    def _on_direct_tool_done(self, result: Any):
        if self._closing:
            return
        if not isinstance(result, dict):
            result = {"ok": False, "error": str(result)}
        ok = bool(result.get("ok"))
        entry = None
        for candidate in reversed(self._entries):
            if candidate.get("kind") == "tool" and candidate.get("status") == "running":
                entry = candidate
                break
        if entry is not None:
            entry["status"] = "ok" if ok else "failed"
            summary = result.get("result") if ok else result.get("error")
            if summary is None:
                summary = result.get("error") or result
            if isinstance(summary, (dict, list)):
                try:
                    summary = json.dumps(summary, ensure_ascii=False, default=str)
                except Exception:
                    summary = str(summary)
            entry["summary"] = _truncate(
                re.sub(r"\s+", " ", str(summary or "")).strip(), _MAX_SUMMARY_CHARS
            )
            self._persist_chat_log(
                "tool_result",
                str(entry.get("name") or ""),
                ok=ok,
                summary=entry.get("summary", ""),
            )
        self._direct_tool_worker = None
        self._set_running(False)
        self.status_label.setText("就绪" if ok else "工具调用失败")
        self._render_conversation()

    def _slash_tool(self, args: str) -> bool:
        arg = str(args or "").strip()
        if not arg or arg.lower() in ("list", "ls"):
            self._append_assistant_text(self._tools_markdown())
            return True
        parts = arg.split(None, 1)
        name = parts[0]
        rest = parts[1].strip() if len(parts) > 1 else ""
        tool = self._find_builtin_tool(name)
        if tool is None:
            self._append_info(
                f"未找到工具：{name}（输入 /tool list 查看全部）"
            )
            return True
        if rest.lower() in ("--schema", "schema"):
            try:
                schema_text = json.dumps(
                    getattr(tool, "parameters", {}), ensure_ascii=False, indent=2
                )
            except Exception:
                schema_text = str(getattr(tool, "parameters", {}))
            self._append_assistant_text(
                f"### 工具 `{name}` 参数结构\n\n```json\n{schema_text}\n```"
            )
            return True
        arguments: Dict[str, Any] = {}
        if rest:
            try:
                parsed = json.loads(rest)
            except Exception as exc:  # noqa: BLE001
                self._append_info(f"工具参数不是合法 JSON：{exc}")
                return True
            if not isinstance(parsed, dict):
                self._append_info("工具参数必须是 JSON 对象（例如 {\"query\": \"...\"}）")
                return True
            arguments = parsed
        self._start_direct_tool(name, arguments)
        return True

    def _slash_model(self, args: str) -> bool:
        arg = str(args or "").strip()
        if not arg:
            self._append_assistant_text(self._slash_models_markdown())
            return True
        try:
            from agent_core import list_model_profiles

            profiles = [p for p in (list_model_profiles() or []) if isinstance(p, dict)]
        except Exception as exc:  # noqa: BLE001
            self._append_info(f"读取模型列表失败：{exc}")
            return True
        target = None
        if arg.isdigit():
            idx = int(arg)
            if 1 <= idx <= len(profiles):
                target = profiles[idx - 1]
        if target is None:
            lowered = arg.lower()
            for profile in profiles:
                if str(profile.get("name") or "").strip().lower() == lowered:
                    target = profile
                    break
        if target is None:
            for profile in profiles:
                if arg.lower() in str(profile.get("name") or "").lower():
                    target = profile
                    break
        if target is None:
            self._append_info(f"未找到模型：{arg}（输入 /model 查看列表）")
            return True
        name = str(target.get("name") or "").strip()
        try:
            self._set_active_model_name(name)
        except Exception as exc:  # noqa: BLE001
            self._append_info(f"切换模型失败：{exc}")
            return True
        self.refresh_models()
        self._append_info(f"已切换模型：{name}")
        return True

    def _slash_think(self, args: str) -> bool:
        arg = str(args or "").strip().lower()
        if not arg:
            self._append_info(
                f"思考等级：{'开启' if self._thinking_enabled else '关闭'}"
                f" · {_thinking_label(self._thinking_level)}"
            )
            return True
        if arg in ("on", "true", "1", "enable"):
            self._set_thinking_state(enabled=True)
        elif arg in ("off", "false", "0", "disable"):
            self._set_thinking_state(enabled=False)
        elif arg in ("low", "medium", "high"):
            self._set_thinking_state(enabled=True, level=arg)
        else:
            self._append_info("用法：/think [on|off|low|medium|high]")
            return True
        self._append_info(
            f"思考等级已设为：{'开启' if self._thinking_enabled else '关闭'}"
            f" · {_thinking_label(self._thinking_level)}"
        )
        return True

    def _slash_permission(self, args: str) -> bool:
        arg = str(args or "").strip().lower()
        if not arg:
            self._append_info(f"权限模式：{_permission_label(self._permission_mode)}")
            return True
        mapping = {
            "ask": "ask", "询问": "ask", "确认": "ask",
            "auto": "auto", "自动": "auto", "允许": "auto",
            "readonly": "readonly", "只读": "readonly", "read": "readonly",
        }
        mode = mapping.get(arg)
        if not mode:
            self._append_info("用法：/permission [ask|auto|readonly]")
            return True
        self._set_permission_mode(mode)
        self._append_info(f"权限模式已设为：{_permission_label(mode)}")
        return True

    def _slash_file(self, args: str) -> bool:
        path = str(args or "").strip()
        if len(path) >= 2 and path[0] == path[-1] and path[0] in ("'", '"'):
            path = path[1:-1].strip()
        if not path:
            self._append_info("用法：/file <文本文件路径>")
            return True
        err = self._add_attachment(path)
        if err:
            self._append_info(f"加载附件失败：{err}")
        else:
            self._append_info(f"已加载附件：{Path(path).name}")
        return True

    def _handle_slash_command(self, text: str) -> Tuple[bool, Optional[str]]:
        cmd, args = self._parse_slash(text)
        if cmd == "/help":
            self._append_assistant_text(self._slash_help_markdown())
            return True, None
        if cmd == "/new":
            self.new_conversation()
            return True, None
        if cmd == "/stop":
            self.stop()
            return True, None
        if cmd == "/context":
            self.open_context_dialog()
            return True, None
        if cmd == "/model":
            return self._slash_model(args), None
        if cmd == "/think":
            return self._slash_think(args), None
        if cmd == "/permission":
            return self._slash_permission(args), None
        if cmd == "/file":
            return self._slash_file(args), None
        if cmd == "/skill":
            return self._slash_skill(args)
        if cmd == "/experience":
            return self._slash_experience(args)
        if cmd == "/tool":
            return self._slash_tool(args), None
        self._append_info(f"未知命令：/{cmd.lstrip('/')}（输入 /help 查看全部命令）")
        return True, None

    # ── 思考占位与活动状态 ──────────────────────────────────
    def _append_thinking_placeholder(self, run_id: Optional[int] = None):
        if self._entries:
            last = self._entries[-1]
            if (
                last.get("kind") == "assistant"
                and last.get("streaming")
                and not str(last.get("text") or "").strip()
            ):
                return
        self._entries.append(
            {
                "kind": "assistant",
                "text": "",
                "streaming": True,
                "placeholder": True,
                "run": self._run_token if run_id is None else run_id,
            }
        )

    def _drop_thinking_placeholder(self) -> bool:
        """移除末尾尚未产出内容的思考占位条目；返回是否发生移除。"""
        changed = False
        while (
            self._entries
            and self._entries[-1].get("kind") == "assistant"
            and self._entries[-1].get("streaming")
            and not str(self._entries[-1].get("text") or "").strip()
        ):
            self._entries.pop()
            changed = True
        return changed

    def _cancel_thinking_timer(self):
        try:
            self._thinking_timer.stop()
        except Exception:
            pass

    def _schedule_thinking_placeholder(self, delay_ms: int = 120):
        if self._closing or not self._running:
            return
        try:
            self._thinking_timer.start(max(0, int(delay_ms)))
        except Exception:
            pass

    def _on_thinking_timer(self):
        if self._closing or not self._running:
            return
        if (
            self._entries
            and self._entries[-1].get("kind") == "assistant"
            and self._entries[-1].get("streaming")
        ):
            return
        self._append_thinking_placeholder(self._run_token)
        self._render_conversation()

    def _status_pixmap(self, name: str, color: str, size: int = 13) -> QPixmap:
        key = (name, color, int(size))
        cached = self._status_pixmap_cache.get(key)
        if cached is not None and not cached.isNull():
            return cached
        try:
            import app_icons

            pixmap = app_icons.render_pixmap(name, int(size), color)
        except Exception:
            pixmap = QPixmap()
        self._status_pixmap_cache[key] = pixmap
        return pixmap

    # ── 发送 ────────────────────────────────────────────────
    def send_message(self):
        if self._running or self._closing:
            return
        text = self.input_edit.toPlainText().strip()
        if not text and not self._attachments:
            return
        if text.startswith("/"):
            self._persist_chat_log("command", text)
            handled, transformed = self._handle_slash_command(text)
            if handled:
                self.input_edit.clear()
                self.slash_popup.hide_popup()
                return
            if transformed is not None:
                self.input_edit.clear()
                self.slash_popup.hide_popup()
                self._send_message_text(text, transformed)
                return
        # 纯附件场景补一个可读气泡文案
        display_text = text or "请查看附件"
        self.input_edit.clear()
        self.slash_popup.hide_popup()
        self._send_message_text(display_text)

    def _send_message_text(self, display_text: str, engine_text: Optional[str] = None):
        if self._running or self._closing:
            return
        profile, config, load_error = self._load_agent_runtime()
        if load_error is not None and self._session_factory is None:
            self._append_error(f"无法加载 Agent 配置：{load_error}")
            return
        if load_error is not None and self._session_factory is not None:
            profile, config = None, dict(_FALLBACK_AGENT_CONFIG)
        if profile is None and self._session_factory is None:
            self._append_error("尚未配置模型，请先点击「模型管理…」添加 API 配置。")
            return

        engine = engine_text if engine_text is not None else display_text
        skill_name = ""
        if self._pending_skill and engine_text is None:
            skill = self._pending_skill
            skill_name = str(skill.get("name") or "")
            engine = (
                f"【使用技能：{skill_name}】\n"
                f"{skill.get('body') or ''}\n\n"
                f"【用户请求】\n{engine}"
            )
        attachment_names = [str(a.get("name") or "附件") for a in self._attachments]
        if self._attachments:
            blocks = []
            for attachment in self._attachments:
                blocks.append(
                    f"\n\n【附件：{attachment.get('name', '附件')}】\n"
                    f"{attachment.get('text', '')}"
                )
            engine += "".join(blocks)

        self._run_token += 1
        run_id = self._run_token
        self._run_errors = []
        self._entries.append(
            {
                "kind": "user",
                "text": display_text,
                "run": run_id,
                "attachments": attachment_names,
                "skill": skill_name,
            }
        )
        self._persist_chat_log(
            "user",
            display_text,
            attachments=attachment_names,
            skill=skill_name,
        )
        self._attachments = []
        self._pending_skill = None
        self._render_attachments()
        self._refresh_skill_chip()

        self._cancel_stream_render()
        self._cancel_thinking_timer()
        self._auto_scroll_enabled = True
        self.status_label.setText("正在思考…")
        self._set_running(True)
        self._append_thinking_placeholder(run_id)
        self._refresh_context_usage()
        self._render_conversation()

        worker_box: List[Optional[AgentWorker]] = [None]

        def on_event(event):
            worker = worker_box[0]
            if worker is not None:
                worker.event.emit(event)

        permission_mode = str(config.get("permission_mode") or "").strip().lower()
        if permission_mode not in ("ask", "auto", "readonly"):
            permission_mode = "auto" if bool(config.get("auto_approve_writes", False)) else "ask"
        confirm_cb = self._confirm_write if permission_mode == "ask" else None
        try:
            session = self._make_session(profile, config, on_event, confirm_cb)
            worker = AgentWorker(
                session,
                engine,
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
        approved = self._ask_write_permission_sync(tool_name, req.get("arguments"))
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

        if event_type == "usage":
            usage = event.get("usage")
            if isinstance(usage, dict):
                self._last_usage = copy.deepcopy(usage)
                self._refresh_context_usage()
            return

        if event_type == "assistant_delta":
            self._cancel_thinking_timer()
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
                self._schedule_stream_render()
            return

        if event_type == "assistant_complete":
            self._cancel_stream_render()
            self._cancel_thinking_timer()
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
            self._cancel_stream_render()
            self._cancel_thinking_timer()
            self._drop_thinking_placeholder()
            name = str(event.get("name") or "unknown")
            self._entries.append(
                {
                    "kind": "tool",
                    "id": str(event.get("id") or ""),
                    "name": name,
                    "arguments": self._format_arguments(event.get("arguments")),
                    "status": "running",
                    "summary": "",
                    "collapsed": True,
                    "run": run_id,
                }
            )
            self._persist_chat_log(
                "tool_call",
                name,
                arguments=event.get("arguments"),
            )
            self.status_label.setText(f"正在调用工具 {name}…")
            self._render_conversation()
            return

        if event_type == "tool_denied":
            self._cancel_stream_render()
            self._cancel_thinking_timer()
            self._drop_thinking_placeholder()
            name = str(event.get("name") or "unknown")
            deny_summary = (
                "只读模式禁止写操作，工具未运行"
                if str(event.get("reason") or "") == "readonly"
                else "用户拒绝执行，工具未运行"
            )
            entry = self._find_tool_entry(name=name)
            if entry is None:
                entry = {
                    "kind": "tool",
                    "id": "",
                    "name": name,
                    "arguments": self._format_arguments(event.get("arguments")),
                    "status": "denied",
                    "summary": deny_summary,
                    "collapsed": True,
                    "run": run_id,
                }
                self._entries.append(entry)
            else:
                entry["status"] = "denied"
                entry["summary"] = deny_summary
                entry.setdefault("collapsed", True)
            self._persist_chat_log(
                "tool_denied", name, summary=deny_summary, reason=event.get("reason")
            )
            self.status_label.setText("正在思考…")
            self._schedule_thinking_placeholder()
            self._render_conversation()
            return

        if event_type == "tool_result":
            self._cancel_stream_render()
            self._cancel_thinking_timer()
            self._drop_thinking_placeholder()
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
                    "collapsed": True,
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
            self._persist_chat_log(
                "tool_result", name, ok=ok, summary=entry["summary"]
            )
            self.status_label.setText("正在思考…")
            self._schedule_thinking_placeholder()
            self._render_conversation()
            return

        if event_type == "final":
            self._cancel_stream_render()
            self._cancel_thinking_timer()
            content = str(event.get("content") or "")
            if content:
                self._apply_final_content(content)
            self._drop_thinking_placeholder()
            self._render_conversation()
            return

        if event_type == "error":
            self._cancel_stream_render()
            self._cancel_thinking_timer()
            self._drop_thinking_placeholder()
            message = str(event.get("message") or event.get("error") or "未知错误")
            if message not in self._run_errors:
                self._append_error(message)
                self._run_errors.append(message)
            else:
                self._render_conversation()
            return

        if event_type == "cancelled":
            self._cancel_stream_render()
            self._cancel_thinking_timer()
            self._drop_thinking_placeholder()
            if not any(
                e.get("kind") == "info" and e.get("text") == "已停止生成"
                for e in self._entries
            ):
                self._entries.append(
                    {"kind": "info", "text": "已停止生成", "run": run_id}
                )
            self.status_label.setText("已停止")
            self._persist_chat_log("cancelled", "已停止生成")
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
        self._cancel_stream_render()
        self._cancel_thinking_timer()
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
                self._persist_chat_log("assistant", content)
            self._drop_thinking_placeholder()
            messages = result.get("messages")
            if isinstance(messages, list):
                self._history = copy.deepcopy(messages)
            self.status_label.setText("就绪")
        else:
            self._drop_thinking_placeholder()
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
        self._refresh_context_usage()
        self._render_conversation()

    def _on_worker_finished(self):
        worker = self.sender()
        if not isinstance(worker, (AgentWorker, DirectToolWorker)):
            return
        if worker in self._live_workers:
            self._live_workers.remove(worker)
        if self._worker is worker:
            self._worker = None
        if self._direct_tool_worker is worker:
            self._direct_tool_worker = None
        try:
            worker.deleteLater()
        except RuntimeError:
            pass

    # ── 展示 ────────────────────────────────────────────────
    def _append_error(self, message: str):
        text = str(message or "未知错误")
        self._entries.append(
            {"kind": "error", "text": text, "run": self._run_token}
        )
        self._persist_chat_log("error", text)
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

    @staticmethod
    def _message_row(align: str = "left") -> Tuple[QWidget, QHBoxLayout]:
        row = QWidget()
        row.setObjectName("agentMessageRow")
        row.setStyleSheet("QWidget#agentMessageRow { background: transparent; }")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        if align == "right":
            layout.addStretch(1)
        return row, layout

    def _tool_status(self, entry: Dict[str, Any]) -> Tuple[str, str]:
        p = self._palette
        status_map = {
            "ok": ("成功", p["success"]),
            "failed": ("失败", p["error_text"]),
            "denied": ("已拒绝", p["warning"]),
            "running": ("执行中…", p["link"]),
        }
        return status_map.get(str(entry.get("status")), ("执行中…", p["link"]))

    def _assistant_body_html(self, entry: Dict[str, Any]) -> str:
        p = self._palette
        text = str(entry.get("text") or "")
        if text:
            body = render_markdown(text)
        elif entry.get("streaming"):
            body = ""
        else:
            body = f'<p style="color: {p["muted"]}; margin: 0;"><i>（无内容）</i></p>'
        if entry.get("streaming") and text:
            body += f'<span style="color: {p["accent"]}; font-size: 11px;"> ▍</span>'
        return body

    def _empty_state_widget(self) -> QWidget:
        p = self._palette
        root = QWidget()
        root.setObjectName("agentEmptyState")
        root.setStyleSheet(
            "QWidget#agentEmptyState { background: transparent; }"
        )
        outer = QVBoxLayout(root)
        outer.setContentsMargins(16, 32, 16, 16)
        outer.setSpacing(6)
        avatar = QLabel()
        avatar.setObjectName("agentAssistantAvatar")
        avatar.setFixedSize(44, 44)
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar.setStyleSheet("background: transparent; border: none;")
        avatar.setPixmap(
            self._avatar_pixmap("assistant").scaled(
                44, 44,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        outer.addWidget(avatar, 0, Qt.AlignmentFlag.AlignHCenter)
        title = QLabel("有什么可以帮你？")
        title.setStyleSheet(
            f"color: {p['text']}; font-size: 15px; font-weight: 700; background: transparent;"
        )
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(title)
        subtitle = QLabel(
            "我可以解析报文、生成帧、校验结构、查询协议字典或整理测试方案。"
        )
        subtitle.setWordWrap(True)
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle.setStyleSheet(f"color: {p['muted']}; font-size: 11px; background: transparent;")
        outer.addWidget(subtitle)

        chips = [
            ("parse", "解析报文", "粘贴一条十六进制报文"),
            ("validate", "校验帧结构", "检查起始符 / 长度 / 校验"),
            ("lookup", "查询协议字典", "DI / OI / AFN / Fn"),
            ("testplan", "查看测试方案", "读取当前 test_plan.json"),
        ]
        grid_host = QWidget()
        grid_host.setObjectName("agentSuggestGrid")
        grid_host.setMaximumWidth(560)
        grid_host.setStyleSheet(
            "QWidget#agentSuggestGrid { background: transparent; }"
        )
        grid = QVBoxLayout(grid_host)
        grid.setContentsMargins(0, 12, 0, 0)
        grid.setSpacing(8)
        for i in range(0, len(chips), 2):
            chip_row = QHBoxLayout()
            chip_row.setContentsMargins(0, 0, 0, 0)
            chip_row.setSpacing(8)
            for key, label, tip in chips[i:i + 2]:
                btn = QPushButton(f"{label}\n{tip}")
                btn.setObjectName("agentSuggestBtn")
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.setMinimumHeight(46)
                btn.setSizePolicy(
                    QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
                )
                btn.clicked.connect(
                    lambda _checked=False, k=key: self._on_anchor_clicked(
                        QUrl(f"suggest:{k}")
                    )
                )
                chip_row.addWidget(btn, 1)
            if len(chips[i:i + 2]) < 2:
                chip_row.addStretch(1)
            grid.addLayout(chip_row)
        outer.addWidget(grid_host, 0, Qt.AlignmentFlag.AlignHCenter)
        outer.addStretch(1)
        return root

    def _make_user_widget(
        self, entry: Dict[str, Any]
    ) -> Tuple[QWidget, List[Tuple[QWidget, float, int]]]:
        p = self._palette
        row, layout = self._message_row(align="left")
        bubble = _ShrinkBubble()
        bubble.setObjectName("agentUserBubble")
        vbox = QVBoxLayout(bubble)
        vbox.setContentsMargins(10, 6, 10, 6)
        vbox.setSpacing(2)
        text_label = QLabel(str(entry.get("text") or ""))
        text_label.setWordWrap(True)
        text_label.setTextFormat(Qt.TextFormat.PlainText)
        text_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        text_label.setStyleSheet(
            f"color: {p['user_text']}; font-size: 12px; "
            "background: transparent; border: none;"
        )
        vbox.addWidget(text_label)
        bubble.add_content_label(text_label)
        meta_parts: List[str] = []
        skill_name = str(entry.get("skill") or "").strip()
        if skill_name:
            meta_parts.append(f"技能：{skill_name}")
        attachments = entry.get("attachments") or []
        if isinstance(attachments, list) and attachments:
            meta_parts.append("附件：" + "、".join(str(a) for a in attachments))
        if meta_parts:
            meta = QLabel(" · ".join(meta_parts))
            meta.setWordWrap(True)
            meta.setStyleSheet(
                f"color: {p['user_muted']}; font-size: 10px; "
                "background: transparent; border: none;"
            )
            vbox.addWidget(meta)
            bubble.add_content_label(meta)
        bubble.set_max_width(520)
        layout.addWidget(self._avatar_label("user"), 0, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(bubble, 0, Qt.AlignmentFlag.AlignTop)
        layout.addStretch(1)
        return row, [(bubble, 0.72, 0)]

    def _make_assistant_widget(
        self, entry: Dict[str, Any]
    ) -> Tuple[QWidget, List[Tuple[QWidget, float, int]], _BubbleTextView]:
        p = self._palette
        row, layout = self._message_row(align="left")
        bubble = QFrame()
        bubble.setObjectName("agentAssistantBubble")
        vbox = QVBoxLayout(bubble)
        vbox.setContentsMargins(10, 7, 10, 7)
        vbox.setSpacing(4)
        strip = _ThinkingActivityStrip(p, bubble)
        vbox.addWidget(strip)
        view = _BubbleTextView(p)
        view.anchorClicked.connect(self._on_anchor_clicked)
        view.set_bubble_html(self._assistant_body_html(entry))
        vbox.addWidget(view)
        try:
            view._activity_strip = strip
            view._bubble = bubble
        except Exception:
            pass
        thinking_only = (
            bool(entry.get("streaming"))
            and not str(entry.get("text") or "").strip()
        )
        bubble.setProperty("thinkingOnly", thinking_only)
        if thinking_only:
            vbox.setContentsMargins(2, 0, 0, 2)
        strip.setVisible(thinking_only)
        strip.set_active(thinking_only and self._running)
        if thinking_only:
            strip.elapsed_label.setText(self._elapsed_text())
        layout.addWidget(self._avatar_label("assistant"), 0, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(bubble, 0, Qt.AlignmentFlag.AlignTop)
        layout.addStretch(1)
        return row, [(view, 0.86, 28)], view

    def _make_tool_widget(
        self, entry: Dict[str, Any], index: int
    ) -> Tuple[QWidget, List[Tuple[QWidget, float, int]]]:
        """紧凑工具调用行：小字 + 细分隔线，整行可点击展开，不再用圆角气泡。"""
        p = self._palette
        row = QWidget()
        row.setObjectName("agentMessageRow")
        row.setStyleSheet("QWidget#agentMessageRow { background: transparent; }")
        hbox = QHBoxLayout(row)
        hbox.setContentsMargins(34, 0, 0, 0)
        hbox.setSpacing(0)
        card = _ClickableFrame()
        card.setObjectName("agentToolCard")
        card.setToolTip("点击展开 / 收起参数与结果")
        vbox = QVBoxLayout(card)
        vbox.setContentsMargins(0, 3, 0, 5)
        vbox.setSpacing(1)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(4)
        chev_label = QLabel("▸")
        chev_label.setFixedWidth(9)
        chev_label.setStyleSheet(
            f"color: {p['muted']}; font-size: 9px; background: transparent; border: none;"
        )
        name_label = QLabel(str(entry.get("name", "")))
        name_label.setStyleSheet(
            f"color: {p['text']}; font-size: 10px; font-weight: 600; "
            "background: transparent; border: none;"
        )
        spinner = _ActivitySpinner(p, 10, card)
        status_icon = QLabel()
        status_icon.setFixedSize(11, 11)
        status_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        status_icon.setStyleSheet("background: transparent; border: none;")
        status_label = QLabel("")
        status_label.setStyleSheet(
            f"color: {p['muted']}; font-size: 10px; font-weight: 600; "
            "background: transparent; border: none;"
        )
        header.addWidget(chev_label)
        header.addWidget(name_label)
        header.addWidget(spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(status_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(status_label)
        header.addStretch(1)
        vbox.addLayout(header)

        preview_label = QLabel("")
        preview_label.setWordWrap(True)
        preview_label.setContentsMargins(13, 0, 0, 0)
        preview_label.setStyleSheet(
            f"color: {p['muted']}; font-size: 10px; "
            "background: transparent; border: none;"
        )
        vbox.addWidget(preview_label)

        args_label = QLabel("")
        args_label.setWordWrap(True)
        args_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        args_label.setStyleSheet(
            f"background-color: {p['code_bg']}; color: {p['text']}; "
            f"border: 1px solid {p['code_border']}; border-radius: 4px; "
            "padding: 4px 6px; margin-left: 13px; font-size: 10px; "
            "font-family: Consolas, 'Cascadia Code', monospace;"
        )
        vbox.addWidget(args_label)

        summary_label = QLabel("")
        summary_label.setWordWrap(True)
        summary_label.setContentsMargins(13, 0, 0, 0)
        summary_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        summary_label.setStyleSheet(
            f"color: {p['muted']}; font-size: 10px; "
            "background: transparent; border: none;"
        )
        vbox.addWidget(summary_label)

        refs = {
            "row": row,
            "card": card,
            "chevron": chev_label,
            "name": name_label,
            "spinner": spinner,
            "status_icon": status_icon,
            "status": status_label,
            "preview": preview_label,
            "args": args_label,
            "summary": summary_label,
        }
        self._tool_cards[index] = refs
        self._update_tool_card(refs, entry)
        card.clicked.connect(lambda idx=index: self._toggle_tool_entry(idx))
        hbox.addWidget(card, 1)
        return row, [(card, 1.0, 0)]

    def _update_tool_card(self, refs: Dict[str, Any], entry: Dict[str, Any]) -> None:
        """原地更新工具调用行的状态/摘要/展开内容，不销毁控件。"""
        p = self._palette
        status, status_color = self._tool_status(entry)
        collapsed = bool(entry.get("collapsed", True))
        refs["chevron"].setText("▸" if collapsed else "▾")
        refs["name"].setText(str(entry.get("name", "")))
        refs["status"].setText(status)
        refs["status"].setStyleSheet(
            f"color: {status_color}; font-size: 10px; font-weight: 600; "
            "background: transparent; border: none;"
        )
        status_key = str(entry.get("status") or "")
        running = status_key == "running"
        spinner = refs.get("spinner")
        if spinner is not None:
            spinner.setVisible(running)
            spinner.set_active(running and self._running)
        status_icon = refs.get("status_icon")
        if status_icon is not None:
            status_icon.setVisible(not running)
            if running:
                status_icon.clear()
            else:
                icon_name, icon_color = {
                    "ok": ("circle-check", p["success"]),
                    "failed": ("circle-x", p["error_text"]),
                    "denied": ("circle-slash", p["warning"]),
                }.get(status_key, ("circle-dot", p["muted"]))
                status_icon.setPixmap(
                    self._status_pixmap(icon_name, icon_color, 11)
                )
        raw_summary = re.sub(
            r"\s+", " ", str(entry.get("summary") or "")
        ).strip()
        if collapsed:
            preview = _truncate(raw_summary, 110)
            args = ""
            summary = ""
        else:
            preview = ""
            args = str(entry.get("arguments") or "")
            summary = _truncate(raw_summary, _MAX_SUMMARY_CHARS)
        for key, text in (
            ("preview", preview),
            ("args", args),
            ("summary", summary),
        ):
            label = refs[key]
            label.setText(text)
            label.setHidden(not bool(text))

    def _make_error_widget(
        self, entry: Dict[str, Any]
    ) -> Tuple[QWidget, List[Tuple[QWidget, float, int]]]:
        p = self._palette
        row = QWidget()
        row.setObjectName("agentMessageRow")
        row.setStyleSheet("QWidget#agentMessageRow { background: transparent; }")
        hbox = QHBoxLayout(row)
        hbox.setContentsMargins(34, 0, 0, 0)
        hbox.setSpacing(0)
        card = QFrame()
        card.setObjectName("agentErrorCard")
        vbox = QVBoxLayout(card)
        vbox.setContentsMargins(10, 8, 10, 8)
        vbox.setSpacing(3)
        title = QLabel("⚠ 错误")
        title.setStyleSheet(
            f"color: {p['error_text']}; font-size: 11px; font-weight: 700; "
            "background: transparent; border: none;"
        )
        vbox.addWidget(title)
        body = QLabel(str(entry.get("text") or ""))
        body.setWordWrap(True)
        body.setTextFormat(Qt.TextFormat.PlainText)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.setStyleSheet(
            f"color: {p['error_text']}; font-size: 11px; "
            "background: transparent; border: none;"
        )
        vbox.addWidget(body)
        hbox.addWidget(card, 1)
        hbox.addStretch(1)
        return row, [(card, 0.78, 0)]

    def _make_info_widget(
        self, entry: Dict[str, Any]
    ) -> Tuple[QWidget, List[Tuple[QWidget, float, int]]]:
        row = QWidget()
        row.setObjectName("agentMessageRow")
        row.setStyleSheet("QWidget#agentMessageRow { background: transparent; }")
        hbox = QHBoxLayout(row)
        hbox.setContentsMargins(0, 2, 0, 2)
        hbox.setSpacing(0)
        hbox.addStretch(1)
        pill = QLabel(str(entry.get("text") or ""))
        pill.setObjectName("agentInfoPill")
        pill.setWordWrap(True)
        pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hbox.addWidget(pill, 0, Qt.AlignmentFlag.AlignHCenter)
        hbox.addStretch(1)
        return row, [(pill, 0.85, 0)]

    def _transcript_plain_text(self) -> str:
        if not self._entries:
            return (
                "有什么可以帮你？\n"
                "我可以解析报文、生成帧、校验结构、查询协议字典或整理测试方案。\n"
                "解析报文 粘贴一条十六进制报文\n"
                "校验帧结构 检查起始符 / 长度 / 校验\n"
                "查询协议字典 DI / OI / AFN / Fn\n"
                "查看测试方案 读取当前 test_plan.json"
            )
        parts: List[str] = []
        for entry in self._entries:
            kind = entry.get("kind")
            if kind == "user":
                text = str(entry.get("text") or "")
                meta_parts: List[str] = []
                skill_name = str(entry.get("skill") or "").strip()
                if skill_name:
                    meta_parts.append(f"技能：{skill_name}")
                attachments = entry.get("attachments") or []
                if isinstance(attachments, list) and attachments:
                    meta_parts.append("附件：" + "、".join(str(a) for a in attachments))
                if meta_parts:
                    text += "\n" + " · ".join(meta_parts)
                parts.append(text)
            elif kind == "assistant":
                raw_text = str(entry.get("text") or "")
                if raw_text:
                    try:
                        doc = QTextDocument()
                        doc.setHtml(render_markdown(raw_text))
                        text = doc.toPlainText()
                    except Exception:
                        text = re.sub(r"\*\*|__|~~|`", "", raw_text)
                else:
                    text = "正在思考…"
                if entry.get("streaming"):
                    text += " ▍"
                parts.append(text)
            elif kind == "tool":
                status, _ = self._tool_status(entry)
                collapsed = bool(entry.get("collapsed", True))
                chevron = "▸" if collapsed else "▾"
                lines = [f"{chevron} 🔧 {entry.get('name', '')} {status}"]
                raw_summary = re.sub(
                    r"\s+", " ", str(entry.get("summary") or "")
                ).strip()
                if collapsed:
                    preview = _truncate(raw_summary, 110)
                    if preview:
                        lines.append(preview)
                else:
                    args = str(entry.get("arguments") or "")
                    if args:
                        lines.append(args)
                    summary = _truncate(raw_summary, _MAX_SUMMARY_CHARS)
                    if summary:
                        lines.append(summary)
                parts.append("\n".join(lines))
            elif kind == "error":
                parts.append("⚠ 错误\n" + str(entry.get("text") or ""))
            elif kind == "info":
                parts.append(str(entry.get("text") or ""))
        return "\n\n".join(parts)

    def _is_at_bottom(self, threshold: int = 48) -> bool:
        try:
            bar = self.chat_browser.verticalScrollBar()
            if bar is None:
                return True
            return (bar.maximum() - bar.value()) <= threshold
        except Exception:
            return True

    def _set_scroll_value_suppressed(self, value: int):
        try:
            bar = self.chat_browser.verticalScrollBar()
            if bar is None:
                return
            self._suppress_scroll_track = True
            try:
                bar.setValue(max(0, min(int(value), bar.maximum())))
            finally:
                self._suppress_scroll_track = False
        except Exception:
            pass

    def _on_scroll_value_changed(self, value: int):
        if self._suppress_scroll_track:
            return
        try:
            bar = self.chat_browser.verticalScrollBar()
            if bar is None:
                return
            self._auto_scroll_enabled = (bar.maximum() - value) <= 48
        except Exception:
            pass

    def _on_scroll_range_changed(self, _minimum: int, _maximum: int):
        if self._closing:
            return
        if self._auto_scroll_enabled:
            self._begin_scroll_animation()

    def _begin_scroll_animation(self):
        if self._closing:
            return
        try:
            bar = self.chat_browser.verticalScrollBar()
            if bar is None:
                return
            if not self._auto_scroll_enabled:
                self._scroll_timer.stop()
                return
            maximum = bar.maximum()
            if not self.isVisible():
                self._scroll_timer.stop()
                self._set_scroll_value_suppressed(maximum)
                return
            self._scroll_target = maximum
            if bar.value() >= maximum:
                self._scroll_timer.stop()
                return
            if not self._scroll_timer.isActive():
                self._scroll_timer.start()
        except Exception:
            pass

    def _on_scroll_tick(self):
        try:
            bar = self.chat_browser.verticalScrollBar()
            if bar is None or not self._auto_scroll_enabled:
                self._scroll_timer.stop()
                return
            target = bar.maximum()
            self._scroll_target = target
            current = bar.value()
            diff = target - current
            if diff <= 1:
                self._set_scroll_value_suppressed(target)
                self._scroll_timer.stop()
                return
            # 缓出曲线：大间距快速靠近，接近底部时每帧 1px，避免生硬跳底
            step = max(1, int(diff * 0.22))
            self._set_scroll_value_suppressed(min(target, current + step))
        except Exception:
            self._scroll_timer.stop()

    def _cancel_stream_render(self):
        try:
            if hasattr(self, "_stream_timer"):
                self._stream_timer.stop()
        except Exception:
            pass

    def _schedule_stream_render(self):
        try:
            if not self._stream_timer.isActive():
                self._stream_timer.start()
        except Exception:
            pass

    def _flush_stream_render(self):
        if self._closing:
            return
        if (
            self._entries
            and self._entries[-1].get("kind") == "assistant"
            and self._entries[-1].get("streaming")
        ):
            last_index = len(self._entries) - 1
            view = self._assistant_views.get(last_index)
            if view is not None:
                try:
                    entry = self._entries[-1]
                    self._apply_assistant_view(last_index, entry)
                    if last_index < len(self._row_fingerprints):
                        self._row_fingerprints[last_index] = self._entry_fingerprint(entry)
                    self._begin_scroll_animation()
                    QTimer.singleShot(0, self._begin_scroll_animation)
                    return
                except RuntimeError:
                    pass
            self._render_conversation()

    @staticmethod
    def _entry_fingerprint(entry: Dict[str, Any]):
        """条目轻量指纹：用于判断已有行是否需要原地更新。"""
        kind = entry.get("kind")
        if kind == "user":
            attachments = entry.get("attachments") or []
            if not isinstance(attachments, (list, tuple)):
                attachments = [attachments]
            return (
                "user",
                str(entry.get("text") or ""),
                tuple(str(a) for a in attachments),
                str(entry.get("skill") or ""),
            )
        if kind == "assistant":
            return (
                "assistant",
                str(entry.get("text") or ""),
                bool(entry.get("streaming")),
            )
        if kind == "tool":
            return (
                "tool",
                str(entry.get("name") or ""),
                str(entry.get("arguments") or ""),
                str(entry.get("status") or ""),
                str(entry.get("summary") or ""),
                bool(entry.get("collapsed", True)),
            )
        if kind in ("error", "info"):
            return (str(kind), str(entry.get("text") or ""))
        return (str(kind or ""),)

    def _reset_render_state(self):
        self._assistant_views = {}
        self._assistant_activity = {}
        self._tool_cards = {}
        self._row_widgets = []
        self._row_width_specs = []
        self._row_entries = []
        self._row_fingerprints = []
        self._rendered_dark = self._dark

    def _build_entry_row(
        self, entry: Dict[str, Any], idx: int
    ) -> Tuple[Optional[QWidget], List[Tuple[QWidget, float, int]]]:
        kind = entry.get("kind")
        try:
            if kind == "user":
                row, spec = self._make_user_widget(entry)
            elif kind == "assistant":
                row, spec, view = self._make_assistant_widget(entry)
                self._assistant_views[idx] = view
                strip = getattr(view, "_activity_strip", None)
                if strip is not None:
                    self._assistant_activity[idx] = strip
            elif kind == "tool":
                row, spec = self._make_tool_widget(entry, idx)
            elif kind == "error":
                row, spec = self._make_error_widget(entry)
            elif kind == "info":
                row, spec = self._make_info_widget(entry)
            else:
                return None, []
            return row, spec
        except Exception as exc:  # noqa: BLE001 - 单条渲染失败不能拖垮整段对话
            self._assistant_views.pop(idx, None)
            self._assistant_activity.pop(idx, None)
            self._tool_cards.pop(idx, None)
            row, spec = self._make_info_widget(
                {"kind": "info", "text": f"该条消息渲染失败：{exc}"}
            )
            return row, spec

    def _apply_assistant_view(self, idx: int, entry: Dict[str, Any]) -> bool:
        """原地更新助手气泡与活动条；不销毁/重建气泡控件。"""
        view = self._assistant_views.get(idx)
        if view is None:
            return False
        view.set_bubble_html(self._assistant_body_html(entry))
        show_strip = (
            bool(entry.get("streaming"))
            and not str(entry.get("text") or "").strip()
        )
        self._sync_assistant_chrome(view, show_strip)
        strip = self._assistant_activity.get(idx)
        if strip is not None:
            was_hidden = strip.isHidden()
            strip.setVisible(show_strip)
            strip.set_active(show_strip and self._running)
            elapsed = self._elapsed_text()
            if show_strip:
                if strip.elapsed_label.text() != elapsed:
                    strip.elapsed_label.setText(elapsed)
            elif strip.elapsed_label.text():
                strip.elapsed_label.setText("")
            if was_hidden == show_strip:
                self.chat_browser.relayout()
        return True

    def _sync_assistant_chrome(self, view: _BubbleTextView, thinking_only: bool) -> None:
        """思考占位阶段去掉助手气泡（纯灰字），正文出现后恢复气泡。"""
        bubble = getattr(view, "_bubble", None)
        if bubble is None:
            return
        try:
            if bool(bubble.property("thinkingOnly")) == bool(thinking_only):
                return
            bubble.setProperty("thinkingOnly", bool(thinking_only))
            layout = bubble.layout()
            if layout is not None:
                if thinking_only:
                    layout.setContentsMargins(2, 0, 0, 2)
                else:
                    layout.setContentsMargins(10, 7, 10, 7)
            bubble.style().unpolish(bubble)
            bubble.style().polish(bubble)
            bubble.update()
        except RuntimeError:
            pass

    def _truncate_rows(self, new_count: int):
        """移除尾部行（如临时思考占位），保持其余行控件不变。"""
        old_count = len(self._row_entries)
        if new_count >= old_count:
            return
        try:
            self.chat_browser.remove_rows_from(new_count)
        except Exception:
            pass
        for idx in range(new_count, old_count):
            self._assistant_views.pop(idx, None)
            self._assistant_activity.pop(idx, None)
            self._tool_cards.pop(idx, None)
        del self._row_widgets[new_count:]
        del self._row_width_specs[new_count:]
        del self._row_entries[new_count:]
        del self._row_fingerprints[new_count:]

    def _replace_row_entry(self, idx: int, entry: Dict[str, Any]):
        """把单行替换为新条目（如占位行 → 错误/信息行），其余行不重建。"""
        self._assistant_views.pop(idx, None)
        self._assistant_activity.pop(idx, None)
        self._tool_cards.pop(idx, None)
        row, spec = self._build_entry_row(entry, idx)
        if row is None:
            row, spec = self._make_info_widget(
                {
                    "kind": "info",
                    "text": f"未知消息类型：{entry.get('kind')}",
                }
            )
        self.chat_browser.replace_row(idx, row, spec)
        self._row_widgets[idx] = row
        self._row_width_specs[idx] = spec
        self._row_entries[idx] = entry
        self._row_fingerprints[idx] = self._entry_fingerprint(entry)

    def _full_rebuild_conversation(self):
        """仅在主题切换 / 清空 / 条目身份不匹配时执行整段重建。"""
        self._reset_render_state()
        rows: List[QWidget] = []
        row_specs: List[List[Tuple[QWidget, float, int]]] = []
        width_items: List[Tuple[QWidget, float, int]] = []
        fingerprints: List[Any] = []
        for idx, entry in enumerate(self._entries):
            row, spec = self._build_entry_row(entry, idx)
            if row is None:
                row, spec = self._make_info_widget(
                    {"kind": "info", "text": f"未知消息类型：{entry.get('kind')}"}
                )
            rows.append(row)
            row_specs.append(spec)
            width_items.extend(spec)
            fingerprints.append(self._entry_fingerprint(entry))
        self._row_widgets = rows
        self._row_width_specs = row_specs
        self._row_entries = list(self._entries)
        self._row_fingerprints = fingerprints
        self._empty_state_shown = False
        self._suppress_scroll_track = True
        try:
            self.chat_browser.setUpdatesEnabled(False)
            try:
                self.chat_browser.set_rows(rows, width_items)
            finally:
                self.chat_browser.setUpdatesEnabled(True)
        finally:
            self._suppress_scroll_track = False

    def _render_conversation(self, auto_scroll: bool = True):
        if not self._entries:
            try:
                if hasattr(self, "_scroll_timer"):
                    self._scroll_timer.stop()
            except Exception:
                pass
            if self._empty_state_shown and self._rendered_dark == self._dark:
                return
            self._reset_render_state()
            self._empty_state_shown = True
            self._suppress_scroll_track = True
            try:
                self.chat_browser.setUpdatesEnabled(False)
                try:
                    self.chat_browser.set_rows([self._empty_state_widget()], [])
                finally:
                    self.chat_browser.setUpdatesEnabled(True)
                bar = self.chat_browser.verticalScrollBar()
                if bar is not None:
                    bar.setValue(0)
            finally:
                self._suppress_scroll_track = False
            return
        bar = None
        old_value = 0
        keep_auto = True
        try:
            bar = self.chat_browser.verticalScrollBar()
            if bar is not None:
                old_value = bar.value()
            keep_auto = bool(self._auto_scroll_enabled or self._is_at_bottom())
        except Exception:
            pass

        n_old = len(self._row_entries)
        n_new = len(self._entries)
        need_full = (
            self._empty_state_shown
            or self._rendered_dark != self._dark
            or n_old != len(self._row_widgets)
            or n_old != len(self._row_width_specs)
            or n_old != len(self._row_fingerprints)
        )
        replace_index = -1
        if not need_full:
            common = min(n_old, n_new)
            mismatched: List[int] = []
            for i in range(common):
                if self._entries[i] is not self._row_entries[i]:
                    mismatched.append(i)
            if mismatched:
                if (
                    len(mismatched) == 1
                    and n_new == n_old
                    and mismatched[0] == n_new - 1
                ):
                    replace_index = mismatched[0]
                else:
                    need_full = True

        if need_full:
            self._full_rebuild_conversation()
        else:
            changed = False
            if replace_index >= 0:
                try:
                    self._replace_row_entry(
                        replace_index, self._entries[replace_index]
                    )
                    changed = True
                except Exception:  # noqa: BLE001
                    need_full = True
            if not need_full and n_new < n_old:
                self._truncate_rows(n_new)
                n_old = n_new
                changed = True
            if not need_full:
                for idx in range(min(n_old, n_new)):
                    entry = self._entries[idx]
                    fp = self._entry_fingerprint(entry)
                    if fp == self._row_fingerprints[idx]:
                        continue
                    kind = entry.get("kind")
                    try:
                        if kind == "assistant":
                            view = self._assistant_views.get(idx)
                            if view is None:
                                need_full = True
                                break
                            self._apply_assistant_view(idx, entry)
                        elif kind == "tool":
                            refs = self._tool_cards.get(idx)
                            if refs is None:
                                need_full = True
                                break
                            self._update_tool_card(refs, entry)
                        else:
                            # 用户/错误/信息条目正文变化很少见：整段兜底重建，避免半更新。
                            need_full = True
                            break
                        self._row_fingerprints[idx] = fp
                        changed = True
                    except RuntimeError:
                        need_full = True
                        break
            if need_full:
                self._full_rebuild_conversation()
            elif n_new > n_old:
                new_rows: List[QWidget] = []
                new_specs: List[List[Tuple[QWidget, float, int]]] = []
                new_fps: List[Any] = []
                for offset, entry in enumerate(self._entries[n_old:]):
                    idx = n_old + offset
                    row, spec = self._build_entry_row(entry, idx)
                    if row is None:
                        row, spec = self._make_info_widget(
                            {
                                "kind": "info",
                                "text": f"未知消息类型：{entry.get('kind')}",
                            }
                        )
                    new_rows.append(row)
                    new_specs.append(spec)
                    new_fps.append(self._entry_fingerprint(entry))
                self.chat_browser.append_rows(new_rows, new_specs)
                self._row_widgets.extend(new_rows)
                self._row_width_specs.extend(new_specs)
                self._row_entries.extend(self._entries[n_old:])
                self._row_fingerprints.extend(new_fps)
                changed = True
            elif changed:
                self.chat_browser.relayout()

        if auto_scroll:
            self._auto_scroll_enabled = keep_auto
        if bar is None:
            return
        if not auto_scroll:
            self._set_scroll_value_suppressed(old_value)
            QTimer.singleShot(
                0,
                lambda value=old_value: self._set_scroll_value_suppressed(value),
            )
            return
        self._auto_scroll_enabled = keep_auto
        self._begin_scroll_animation()
        # 布局可能延后到下一轮事件循环，再补一次目标刷新
        QTimer.singleShot(0, self._begin_scroll_animation)

    def _toggle_tool_entry(self, index: int):
        if not (0 <= index < len(self._entries)):
            return
        entry = self._entries[index]
        if entry.get("kind") != "tool":
            return
        entry["collapsed"] = not bool(entry.get("collapsed", True))
        self._render_conversation(auto_scroll=False)

    # ── 关闭 ────────────────────────────────────────────────
    def shutdown(self):
        """停止并回收所有工作线程；closeEvent 调用。"""
        self._closing = True
        try:
            if hasattr(self, "_stream_timer"):
                self._stream_timer.stop()
            if hasattr(self, "_thinking_timer"):
                self._thinking_timer.stop()
            if hasattr(self, "_activity_timer"):
                self._activity_timer.stop()
            if hasattr(self, "_scroll_timer"):
                self._scroll_timer.stop()
        except Exception:
            pass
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
    "AgentContextDialog",
    "AgentSettingsDialog",
    "AgentWorker",
    "ChatInputEdit",
    "DirectToolWorker",
    "SlashCommandPopup",
    "render_markdown",
]
