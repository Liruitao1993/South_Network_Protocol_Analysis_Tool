# -*- coding: utf-8 -*-
"""桌面 GUI / 档案管理 Agent 桥（类似 Chrome DevTools 的界面操作面）。

AgentSession 在后台线程调用工具，Qt 控件只能在主线程操作。本桥：
- 用 queued signal 把 GUI / 档案页动作排回主线程执行；
- 通用 GUI：列出标签页、切换标签页、控件树快照（带 ref）、按 ref/objectName/文本
  点击、改值、切协议、截图；
- 档案管理：把 ``archive_*`` 操作转交 ``archive_agent.dispatch``；
- 所有返回值都是 JSON 可序列化 dict，失败不抛异常。
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QGroupBox,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QRadioButton, QSpinBox,
    QTabWidget, QTextEdit, QToolButton, QWidget,
)

import archive_agent

_ARCHIVE_OPS = {
    "archive.get_state", "archive.get_log", "archive.set_config",
    "archive.get_copy_items", "archive.set_copy_items",
    "archive.add_meter", "archive.delete_meters", "archive.select_rows",
    "archive.export_archive", "archive.import_archive", "archive.action",
}

_GUI_OPS = {
    "gui.get_state", "gui.list_tabs", "gui.select_tab", "gui.list_widgets",
    "gui.inspect_widget", "gui.click", "gui.set_value", "gui.set_protocol",
    "gui.screenshot",
}


def _j(obj: Any) -> Any:
    """保证结果 JSON 可序列化。"""
    try:
        return json.loads(json.dumps(obj, ensure_ascii=False, default=str))
    except Exception:
        return str(obj)


def _short(value: Any, limit: Optional[int] = 160) -> str:
    text = str(value if value is not None else "")
    if limit is not None and len(text) > limit:
        return text[:limit].rstrip() + "…"
    return text


class DesktopGuiBackend(QObject):
    """主窗口 GUI / 档案页的线程安全适配器。"""

    _request = Signal(object)

    def __init__(self, window: Any):
        super().__init__(window)
        self._window = window
        self._owner_thread = threading.current_thread()
        self._closed = False
        self._request.connect(self._handle_request, Qt.ConnectionType.QueuedConnection)
        self._widget_refs: Dict[str, QWidget] = {}
        self._ref_seq = 0

    # ── 主线程调度 ──────────────────────────────────────────
    def call(self, op: str, **kwargs: Any) -> Dict[str, Any]:
        """线程安全入口：返回 dict，永不抛异常。"""
        if self._closed:
            return {"ok": False, "error": "桌面 GUI 桥已关闭"}
        if threading.current_thread() is self._owner_thread:
            return self._safe_dispatch(op, kwargs)
        req: Dict[str, Any] = {
            "op": op,
            "kwargs": kwargs,
            "event": threading.Event(),
            "result": None,
        }
        self._request.emit(req)
        timeout_s = 15.0
        if not req["event"].wait(timeout_s):
            return {"ok": False, "error": f"等待主线程执行 GUI 操作超时（{op}）"}
        result = req.get("result")
        if not isinstance(result, dict):
            return {"ok": False, "error": "GUI 桥返回格式异常"}
        return _j(result)

    def _handle_request(self, req: Any) -> None:
        if not isinstance(req, dict):
            return
        try:
            result = self._safe_dispatch(str(req.get("op") or ""), dict(req.get("kwargs") or {}))
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        req["result"] = result
        event = req.get("event")
        if event is not None:
            event.set()

    def _safe_dispatch(self, op: str, kwargs: Dict[str, Any]) -> Dict[str, Any]:
        try:
            return _j(self._dispatch(op, kwargs))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def shutdown(self) -> None:
        self._closed = True
        self._widget_refs = {}

    # ── 分发 ────────────────────────────────────────────────
    def _dispatch(self, op: str, kwargs: Dict[str, Any]) -> Dict[str, Any]:
        if op in _ARCHIVE_OPS:
            return self._dispatch_archive(op[len("archive."):], kwargs)
        if op == "gui.get_state":
            return self._gui_get_state()
        if op == "gui.list_tabs":
            return self._gui_list_tabs()
        if op == "gui.select_tab":
            return self._gui_select_tab(kwargs.get("tab"))
        if op == "gui.list_widgets":
            return self._gui_list_widgets(
                tab=kwargs.get("tab"),
                scope=str(kwargs.get("scope") or "tab"),
                include_hidden=bool(kwargs.get("include_hidden", False)),
                filter_text=str(kwargs.get("filter") or ""),
                limit=int(kwargs.get("limit") or 200),
            )
        if op == "gui.inspect_widget":
            return self._gui_inspect_widget(str(kwargs.get("ref") or kwargs.get("target") or ""))
        if op == "gui.click":
            return self._gui_click(str(kwargs.get("target") or ""))
        if op == "gui.set_value":
            return self._gui_set_value(str(kwargs.get("target") or ""), kwargs.get("value"))
        if op == "gui.set_protocol":
            return self._gui_set_protocol(kwargs.get("protocol"))
        if op == "gui.screenshot":
            return self._gui_screenshot(kwargs.get("path"))
        return {"ok": False, "error": f"未知 GUI 操作：{op}"}

    def _dispatch_archive(self, op_name: str, kwargs: Dict[str, Any]) -> Dict[str, Any]:
        window = self._window
        widget = None
        try:
            if hasattr(window, "_ensure_archive_tab"):
                widget = window._ensure_archive_tab()
            else:
                widget = getattr(window, "archive_tab", None)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"打开档案管理页失败：{exc}"}
        if widget is None:
            return {"ok": False, "error": "当前主窗口没有档案管理页"}
        return archive_agent.dispatch(widget, op_name, kwargs)

    # ── 通用 GUI 实现 ───────────────────────────────────────
    def _tabs(self) -> Optional[QTabWidget]:
        return getattr(self._window, "tab_widget", None)

    def _tab_entry(self, index: int) -> Dict[str, Any]:
        tabs = self._tabs()
        w = tabs.widget(index) if tabs is not None else None
        return {
            "index": index,
            "text": tabs.tabText(index) if tabs is not None else "",
            "visible": bool(tabs.isTabVisible(index)) if tabs is not None and hasattr(tabs, "isTabVisible") else True,
            "enabled": bool(tabs.isTabEnabled(index)) if tabs is not None else True,
            "current": bool(tabs is not None and tabs.currentIndex() == index),
            "widget_class": type(w).__name__ if w is not None else "",
        }

    def _resolve_tab_index(self, tab: Any) -> Optional[int]:
        tabs = self._tabs()
        if tabs is None:
            return None
        if tab is None or str(tab).strip() == "":
            return tabs.currentIndex()
        if isinstance(tab, int):
            return tab if 0 <= tab < tabs.count() else None
        raw = str(tab).strip()
        if raw.isdigit():
            idx = int(raw)
            return idx if 0 <= idx < tabs.count() else None
        low = raw.lower()
        _ALIASES = {
            "archive": "档案管理", "档案": "档案管理", "档案管理": "档案管理",
            "agent": "AI 助手", "ai": "AI 助手", "助手": "AI 助手",
            "single": "单帧解析", "单帧": "单帧解析", "预设": "预设命令",
            "测试方案": "测试方案", "拓扑": "拓扑信息", "串口": "串口工具",
        }
        title = _ALIASES.get(low, raw)
        for i in range(tabs.count()):
            if tabs.tabText(i) == title:
                return i
        for i in range(tabs.count()):
            text = tabs.tabText(i)
            if title in text or raw in text or raw.lower() in text.lower():
                return i
        return None

    def _gui_list_tabs(self) -> Dict[str, Any]:
        tabs = self._tabs()
        if tabs is None:
            return {"ok": False, "error": "主窗口没有 tab_widget"}
        items = []
        for i in range(tabs.count()):
            entry = self._tab_entry(i)
            if entry["visible"]:
                items.append(entry)
        all_count = tabs.count()
        return {"ok": True, "count": len(items), "total_tabs": all_count,
                "tabs": items, "current": tabs.currentIndex()}

    def _gui_select_tab(self, tab: Any) -> Dict[str, Any]:
        tabs = self._tabs()
        if tabs is None:
            return {"ok": False, "error": "主窗口没有 tab_widget"}
        idx = self._resolve_tab_index(tab)
        if idx is None:
            return {"ok": False, "error": f"未找到标签页：{tab!r}"}
        window = self._window
        if hasattr(window, "_ensure_lazy_tab"):
            try:
                window._ensure_lazy_tab(idx)
            except Exception:
                pass
        tabs.setCurrentIndex(idx)
        try:
            QApplication.processEvents()
        except Exception:
            pass
        return {"ok": True, "selected": self._tab_entry(idx)}

    def _gui_set_protocol(self, protocol: Any) -> Dict[str, Any]:
        window = self._window
        combo = getattr(window, "protocol_combo", None)
        if combo is None:
            return {"ok": False, "error": "主窗口没有 protocol_combo"}
        target = None
        if isinstance(protocol, bool):
            return {"ok": False, "error": "protocol 参数非法"}
        if isinstance(protocol, int):
            target = protocol if 0 <= protocol < combo.count() else None
        else:
            raw = str(protocol or "").strip()
            if not raw:
                return {"ok": False, "error": "protocol 不能为空"}
            if raw.isdigit():
                n = int(raw)
                if 0 <= n < combo.count():
                    target = n
            if target is None:
                for i in range(combo.count()):
                    if raw in combo.itemText(i):
                        target = i
                        break
            if target is None:
                try:
                    import mcp_service as _svc

                    idx = _svc.resolve_protocol(raw)
                    if 0 <= idx < combo.count():
                        target = idx
                except Exception:
                    target = None
        if target is None:
            return {"ok": False, "error": f"无法匹配协议：{protocol!r}"}
        combo.setCurrentIndex(target)
        try:
            QApplication.processEvents()
        except Exception:
            pass
        return {
            "ok": True,
            "protocol_index": combo.currentIndex(),
            "protocol_text": combo.currentText(),
            "current_protocol": getattr(window, "current_protocol", combo.currentIndex()),
        }

    def _widget_text(self, w: QWidget) -> str:
        try:
            if isinstance(w, QLineEdit):
                return w.text()
            if isinstance(w, (QTextEdit, QPlainTextEdit)):
                return w.toPlainText()
            if isinstance(w, QComboBox):
                return w.currentText()
            if isinstance(w, QGroupBox):
                return w.title()
            if isinstance(w, (QCheckBox, QRadioButton)):
                return w.text()
            if hasattr(w, "text") and callable(getattr(w, "text")):
                return str(w.text())
            if hasattr(w, "windowTitle") and w.windowTitle():
                return str(w.windowTitle())
        except Exception:
            return ""
        return ""

    def _widget_value(self, w: QWidget) -> Any:
        try:
            if isinstance(w, QLineEdit):
                return w.text()
            if isinstance(w, (QTextEdit, QPlainTextEdit)):
                return w.toPlainText()
            if isinstance(w, QComboBox):
                return {"text": w.currentText(), "index": w.currentIndex(),
                        "data": w.currentData()}
            if isinstance(w, (QCheckBox, QRadioButton)):
                return bool(w.isChecked())
            if isinstance(w, (QSpinBox, QDoubleSpinBox)):
                return w.value()
        except Exception:
            return None
        return None

    def _widget_summary(self, w: QWidget, *, ref: str = "", limit: Optional[int] = 160) -> Dict[str, Any]:
        try:
            geo = w.geometry()
            geometry = [geo.x(), geo.y(), geo.width(), geo.height()]
        except Exception:
            geometry = None
        text = self._widget_text(w)
        value = self._widget_value(w)
        if isinstance(value, str) and limit is not None:
            value = _short(value, limit)
        summary: Dict[str, Any] = {
            "ref": ref,
            "class": type(w).__name__,
            "objectName": w.objectName(),
            "text": _short(text, limit),
            "value": value,
            "tooltip": _short(w.toolTip() if hasattr(w, "toolTip") else "", 200),
            "enabled": bool(w.isEnabled()),
            "visible": bool(w.isVisible()),
            "checked": bool(w.isChecked()) if hasattr(w, "isChecked") else None,
            "geometry": geometry,
            "parent_class": type(w.parent()).__name__ if w.parent() is not None else "",
        }
        if hasattr(w, "count") and isinstance(w, QComboBox):
            summary["options"] = [w.itemText(i) for i in range(w.count())]
        if w.__class__.__name__ == "QTableWidget":
            summary["rows"] = w.rowCount()
            summary["columns"] = w.columnCount()
        return summary

    def _iter_widgets(self, root: QWidget) -> List[QWidget]:
        out: List[QWidget] = []
        stack = list(root.findChildren(QWidget))
        # 保持稳定的父子顺序
        stack.sort(key=lambda x: (id(x.parent()), x.y(), x.x()))
        for w in stack:
            out.append(w)
        return out

    def _register(self, w: QWidget) -> str:
        self._ref_seq += 1
        ref = f"w{self._ref_seq}"
        self._widget_refs[ref] = w
        return ref

    def _gui_list_widgets(
        self,
        tab: Any = None,
        scope: str = "tab",
        include_hidden: bool = False,
        filter_text: str = "",
        limit: int = 200,
    ) -> Dict[str, Any]:
        window = self._window
        roots: List[QWidget] = []
        scope = str(scope or "tab").lower()
        if scope == "dialogs":
            for w in QApplication.topLevelWidgets():
                if isinstance(w, QDialog) and w.isVisible():
                    roots.append(w)
            if not roots:
                return {"ok": True, "count": 0, "total": 0, "truncated": False,
                        "scope": "dialogs", "widgets": [],
                        "hint": "当前没有可见对话框"}
        elif scope == "dialog":
            active = QApplication.activeModalWidget() or QApplication.activeWindow()
            if not isinstance(active, QDialog):
                for w in QApplication.topLevelWidgets():
                    if isinstance(w, QDialog) and w.isVisible():
                        active = w
                        break
            if not isinstance(active, QDialog):
                return {"ok": False, "error": "当前没有可见对话框"}
            roots = [active]
        elif scope == "window":
            roots = [window]
        else:  # tab
            tabs = self._tabs()
            if tabs is None:
                return {"ok": False, "error": "主窗口没有 tab_widget"}
            idx = self._resolve_tab_index(tab)
            if idx is None:
                return {"ok": False, "error": f"未找到标签页：{tab!r}"}
            w = tabs.widget(idx)
            if w is None:
                return {"ok": False, "error": "目标标签页还没有控件"}
            roots = [w]

        flt = str(filter_text or "").strip().lower()
        self._widget_refs = {}
        self._ref_seq = 0
        entries: List[Dict[str, Any]] = []
        total = 0
        max_items = max(1, int(limit or 200))
        for root in roots:
            widgets = self._iter_widgets(root) if scope != "dialog" and scope != "dialogs" else \
                [root] + self._iter_widgets(root)
            for w in widgets:
                try:
                    if not include_hidden:
                        visible = (w.isVisible() if scope in ("dialog", "dialogs")
                                   else w.isVisibleTo(window))
                        if not visible:
                            continue
                    if flt:
                        hay = " ".join([
                            w.objectName(), type(w).__name__,
                            self._widget_text(w), w.toolTip() if hasattr(w, "toolTip") else "",
                        ]).lower()
                        if flt not in hay:
                            continue
                except Exception:
                    continue
                total += 1
                if len(entries) >= max_items:
                    continue
                ref = self._register(w)
                entries.append(self._widget_summary(w, ref=ref))
        return {
            "ok": True,
            "scope": scope,
            "count": len(entries),
            "total": total,
            "truncated": total > len(entries),
            "hint": "用 ref 作为 gui_click / gui_set_value / gui_inspect_widget 的 target；"
                    "也可直接传 objectName 或 \"text:按钮文字\"（无需先 list）。",
            "widgets": entries,
        }

    def _resolve_widget(self, target: str, root: Optional[QWidget] = None) -> Optional[QWidget]:
        target = str(target or "").strip()
        if not target:
            return None
        if target in self._widget_refs:
            w = self._widget_refs[target]
            try:
                if w is not None:
                    return w
            except Exception:
                pass
        base = root or self._window
        if target.startswith("name:"):
            name = target[5:].strip()
            return base.findChild(QWidget, name) if name else None
        is_text = target.startswith("text:")
        needle = target[5:].strip() if is_text else target
        # 先按 objectName 精确找
        if not is_text:
            found = base.findChild(QWidget, needle)
            if found is not None:
                return found
        # 再按文本匹配（可见控件优先）
        candidates: List[QWidget] = [base] + self._iter_widgets(base)
        exact = []
        partial = []
        for w in candidates:
            txt = self._widget_text(w)
            if not txt:
                continue
            if txt == needle:
                exact.append(w)
            elif needle in txt:
                partial.append(w)
        for w in exact + partial:
            try:
                if w.isVisibleTo(base):
                    return w
            except Exception:
                continue
        return exact[0] if exact else (partial[0] if partial else None)

    def _gui_inspect_widget(self, ref: str) -> Dict[str, Any]:
        w = self._resolve_widget(ref)
        if w is None:
            return {"ok": False, "error": f"未找到控件：{ref!r}"}
        summary = self._widget_summary(w, ref=ref, limit=None)
        summary.update({
            "children_count": len(w.findChildren(QWidget)),
            "parent_objectName": w.parent().objectName() if w.parent() is not None else "",
            "window_title": w.windowTitle() if hasattr(w, "windowTitle") else "",
            "clickable": isinstance(w, (QPushButton, QToolButton, QCheckBox, QRadioButton)),
            "editable": isinstance(w, (QLineEdit, QTextEdit, QPlainTextEdit, QComboBox,
                                       QCheckBox, QRadioButton, QSpinBox, QDoubleSpinBox)),
        })
        return {"ok": True, "widget": summary}

    def _gui_click(self, target: str) -> Dict[str, Any]:
        w = self._resolve_widget(target)
        if w is None:
            return {"ok": False, "error": f"未找到控件：{target!r}"}
        if not w.isEnabled():
            return {"ok": False, "error": f"控件当前不可用：{self._widget_text(w) or target}"}
        if not isinstance(w, (QPushButton, QToolButton, QCheckBox, QRadioButton)):
            return {"ok": False, "error": f"该控件不支持 click（{type(w).__name__}）；"
                                          "输入类请用 gui_set_value，表格/业务请用 archive_* 工具"}
        summary = self._widget_summary(w, ref=target)
        # 异步排到事件循环下一拍，避免按钮打开模态对话框时卡住桥接调用
        def _do_click() -> None:
            try:
                w.click()
            except Exception:
                pass
        QTimer.singleShot(0, _do_click)
        return {
            "ok": True,
            "scheduled": True,
            "clicked": summary,
            "hint": "点击已排入事件循环（下一拍生效）；如有弹窗，用 gui_list_widgets(scope='dialogs') 查看并操作",
        }

    def _gui_set_value(self, target: str, value: Any) -> Dict[str, Any]:
        w = self._resolve_widget(target)
        if w is None:
            return {"ok": False, "error": f"未找到控件：{target!r}"}
        if isinstance(w, QLineEdit):
            w.setText("" if value is None else str(value))
        elif isinstance(w, QTextEdit):
            w.setPlainText("" if value is None else str(value))
        elif isinstance(w, QPlainTextEdit):
            w.setPlainText("" if value is None else str(value))
        elif isinstance(w, QComboBox):
            idx = -1
            if isinstance(value, bool):
                return {"ok": False, "error": "value 参数非法"}
            if isinstance(value, int):
                idx = value if 0 <= value < w.count() else -1
                if idx < 0:
                    idx = w.findData(value)
            else:
                raw = "" if value is None else str(value)
                idx = w.findText(raw)
                if idx < 0:
                    try:
                        idx = w.findData(int(raw, 0))
                    except ValueError:
                        pass
                if idx < 0:
                    for i in range(w.count()):
                        if raw in w.itemText(i):
                            idx = i
                            break
            if idx < 0:
                return {"ok": False, "error": f"下拉框无此选项：{value!r}（可选：{ [w.itemText(i) for i in range(w.count())] }）"}
            w.setCurrentIndex(idx)
        elif isinstance(w, QCheckBox):
            if isinstance(value, str):
                w.setChecked(value.strip().lower() in ("1", "true", "yes", "on", "checked"))
            else:
                w.setChecked(bool(value))
        elif isinstance(w, QRadioButton):
            if isinstance(value, str):
                w.setChecked(value.strip().lower() in ("1", "true", "yes", "on", "checked"))
            else:
                w.setChecked(bool(value))
        elif isinstance(w, (QSpinBox, QDoubleSpinBox)):
            try:
                w.setValue(float(value) if isinstance(w, QDoubleSpinBox) else int(value))
            except (TypeError, ValueError):
                return {"ok": False, "error": f"数值非法：{value!r}"}
        else:
            return {"ok": False, "error": f"该控件不支持 set_value（{type(w).__name__}）"}
        try:
            QApplication.processEvents()
        except Exception:
            pass
        return {"ok": True, "widget": self._widget_summary(w, ref=target)}

    def _dialog_entries(self) -> List[Dict[str, Any]]:
        out = []
        for w in QApplication.topLevelWidgets():
            try:
                if w is self._window or not w.isVisible():
                    continue
                if isinstance(w, QDialog):
                    out.append({
                        "title": w.windowTitle(),
                        "class": type(w).__name__,
                        "modal": bool(w.isModal()),
                        "visible": bool(w.isVisible()),
                    })
            except Exception:
                continue
        return out

    def _gui_get_state(self) -> Dict[str, Any]:
        window = self._window
        tabs = self._tabs()
        current_tab = self._tab_entry(tabs.currentIndex()) if tabs is not None else {}
        combo = getattr(window, "protocol_combo", None)
        serial = {}
        if hasattr(window, "_agent_serial_status"):
            try:
                raw = window._agent_serial_status()
                if isinstance(raw, dict):
                    serial = {
                        "connected": bool(raw.get("connected")),
                        "port": raw.get("port", ""),
                        "baudrate": raw.get("baudrate", 0),
                        "parity_label": raw.get("parity_label", ""),
                    }
            except Exception:
                serial = {}
        geo = window.geometry()
        return {
            "ok": True,
            "window_title": window.windowTitle(),
            "window_size": [geo.width(), geo.height()],
            "current_tab": current_tab,
            "protocol_index": getattr(window, "current_protocol", None),
            "protocol_text": combo.currentText() if combo is not None else "",
            "serial": serial,
            "dialogs": self._dialog_entries(),
            "hint": "先 gui_list_tabs / gui_select_tab 切页，再 gui_list_widgets 拿 ref；"
                    "档案管理页可直接用 archive_* 语义工具（更稳，不用记控件文字）",
        }

    def _gui_screenshot(self, path: Any = None) -> Dict[str, Any]:
        window = self._window
        target = str(path or "").strip()
        if not target:
            base = os.path.join(os.getcwd(), "agent_screenshots")
            os.makedirs(base, exist_ok=True)
            target = os.path.join(base, time.strftime("gui_%Y%m%d_%H%M%S.png"))
        else:
            parent = os.path.dirname(os.path.abspath(target))
            if parent:
                os.makedirs(parent, exist_ok=True)
        try:
            pixmap = window.grab()
            ok = pixmap.save(target, "PNG")
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"截图失败：{exc}"}
        if not ok:
            return {"ok": False, "error": f"截图保存失败：{target}"}
        return {"ok": True, "path": os.path.abspath(target),
                "width": pixmap.width(), "height": pixmap.height()}
