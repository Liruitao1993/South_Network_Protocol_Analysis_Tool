# -*- coding: utf-8 -*-
"""南网协议测试页 —— 本地通信模块接口一致性与互换性测试（PySide6）。

接线约定与 698/645/国网协议测试页一致：
- 复用主窗口共享 SerialWorker（只订阅 raw_data_received / connection_changed，
  经 write_raw 发送；不打开/关闭端口）；
- 不 import main_gui；解析、组帧、校验全部在 nw_local_test 纯逻辑包内完成；
- 懒加载；创建后由主窗口调用 restyle_for_theme；退出/隐藏页时调用 cleanup()/stop_run()。

页面结构：顶栏（共享串口状态、参数、运行/停止、进度与统计）→ 筛选行 →
左（AFN 分组树）/ 中（用例结果表）/ 右（用例说明、断言、证据）→ 底部运行日志。
"""

from __future__ import annotations

import html
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from PySide6.QtCore import (
    QAbstractTableModel, QModelIndex, QSize, QSortFilterProxyModel, Qt, QTimer, Signal,
)
from PySide6.QtGui import QColor, QFont, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QMessageBox,
    QProgressBar, QPushButton, QSpinBox, QSplitter, QTableView, QTableWidget,
    QTableWidgetItem, QTabWidget, QTextBrowser, QTextEdit, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

import app_icons
from app_paths import data_path
from atomic_io import atomic_write_json, read_json
from nw_local_test import report as report_mod
from nw_local_test.catalog import (
    CASES_DIR, SUITE_NAME, SUITE_VERSION, CatalogError, default_params, group_cases,
    load_cases, merge_params, validate_params,
)
from nw_local_test.engine import CaseRunner
from nw_local_test.frames import build_frame, describe_frame, hex_spaced
from nw_local_test.models import CaseResult, CaseStatus
from nw_local_test.frames import extract_header
from frame_deframe import frame_length_for

COL_CHECK, COL_ID, COL_NAME, COL_ATTR, COL_STATUS, COL_ELAPSED, COL_SUMMARY = range(7)
HEADERS = ("选择", "编号", "用例", "属性", "状态", "耗时", "结论 / 说明")
STATUS_FILTERS = ("全部状态", "未测", "通过", "失败", "未判定", "跳过", "错误", "已停止")
ATTR_FILTERS = ("全部属性", "必测", "选配", "只读", "写操作")
_STATUS_PREFIX = {
    "未测": "○", "运行中": "…", "通过": "✔", "失败": "✘",
    "未判定": "?", "跳过": "–", "错误": "!", "已停止": "■",
}
_STATUS_ORDER = {"运行中": 0, "未测": 1, "失败": 2, "错误": 3, "未判定": 4, "跳过": 5, "通过": 6, "已停止": 7}
_STATUS_COLORS = {
    False: {"未测": "#6E7781", "运行中": "#0969DA", "通过": "#0A7D28", "失败": "#B42318",
            "未判定": "#9A6700", "跳过": "#6E7781", "错误": "#B42318", "已停止": "#6E7781"},
    True: {"未测": "#9CA3AF", "运行中": "#79C0FF", "通过": "#5DD37A", "失败": "#FF7B72",
           "未判定": "#E3B341", "跳过": "#9CA3AF", "错误": "#FF7B72", "已停止": "#9CA3AF"},
}
_LOG_COLORS = {
    False: {"tx": "#0969DA", "rx": "#8250DF", "error": "#B42318", "assert_fail": "#B42318",
            "assert_pass": "#0A7D28", "assert_warn": "#9A6700", "finish": "#57606A", "info": "#1F2328"},
    True: {"tx": "#79C0FF", "rx": "#D2A8FF", "error": "#FF7B72", "assert_fail": "#FF7B72",
           "assert_pass": "#5DD37A", "assert_warn": "#E3B341", "finish": "#9CA3AF", "info": "#E6EDF3"},
}
_PLANNED_CHECKS = {
    "frame_valid": "帧结构/校验合法（起始 68、长度域、校验和、结束 16）",
    "decodes": "主解析器能成功解析业务字段",
    "reply_control": "应答控制域合规（DIR=1、PRM=0）",
    "control": "控制域位符合期望",
    "seq_echo": "SEQ 回显请求帧",
    "afn_is": "AFN 符合协议预期",
    "di_is": "DI 符合协议预期（或正确返回标识）",
    "confirm": "确认帧（非否认，含等待时间）",
    "data_present": "数据标识内容非空且可解析",
    "field_exists": "业务字段存在",
    "field_equals": "业务字段等于期望值",
    "field_not_empty": "业务字段非空",
}
_PARAM_FIELDS = (
    ("master_addr", "主节点/源地址（12 位 HEX）", "addr"),
    ("slave_addr", "从节点地址（12 位 HEX）", "addr"),
    ("slave_addr_2", "第二从节点地址（多播用，12 位 HEX）", "addr"),
    ("file_dest", "文件传输目的地址（12 位 HEX）", "addr"),
    ("file_total_segments", "文件总段数", "int:0:65535"),
    ("file_size", "文件大小（字节）", "int:0:2147483647"),
    ("file_checksum", "文件校验和（0~65535）", "int:0:65535"),
    ("file_timeout_s", "文件超时时间（秒）", "int:0:255"),
    ("request_timeout_ms", "普通请求等待（毫秒）", "int:50:600000"),
    ("time_request_timeout_ms", "等待模块请求时间（毫秒）", "int:50:600000"),
    ("mode_report_timeout_ms", "等待运行模式上报（毫秒）", "int:50:600000"),
    ("task_report_timeout_ms", "等待任务状态上报（毫秒）", "int:50:600000"),
    ("test_time", "固定测试时间（留空=当前时间）", "text"),
)


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def _fmt_clock(ms: float) -> str:
    try:
        dt = datetime.fromtimestamp(float(ms) / 1000.0)
        return dt.strftime("%H:%M:%S.") + f"{dt.microsecond // 1000:03d}"
    except (OverflowError, OSError, ValueError):
        return "—"


class CaseTableModel(QAbstractTableModel):
    """用例表模型：行=用例，列见 COL_*；持有已选集合与最近一次结果。"""

    check_state_changed = Signal()

    def __init__(self, cases: List[dict], parent=None):
        super().__init__(parent)
        self._cases = list(cases)
        self._row_by_id = {str(c["id"]): i for i, c in enumerate(self._cases)}
        self._results: Dict[str, CaseResult] = {}
        self._checked = {str(c["id"]) for c in self._cases}
        self._dark = False

    # ---- 数据访问
    def case_at(self, row: int) -> dict:
        return self._cases[row]

    def row_for_id(self, case_id: str) -> int:
        return self._row_by_id.get(str(case_id), -1)

    def result_for(self, case_id: str) -> Optional[CaseResult]:
        return self._results.get(str(case_id))

    def all_results(self) -> Dict[str, CaseResult]:
        return dict(self._results)

    def set_result(self, result: CaseResult) -> None:
        cid = str(result.case_id)
        self._results[cid] = result
        row = self._row_by_id.get(cid, -1)
        if row >= 0:
            self.dataChanged.emit(self.index(row, 0), self.index(row, COL_SUMMARY),
                                  [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole,
                                   Qt.ItemDataRole.ForegroundRole])

    def clear_result(self, case_id: str) -> None:
        self._results.pop(str(case_id), None)
        row = self.row_for_id(str(case_id))
        if row >= 0:
            self.dataChanged.emit(self.index(row, 0), self.index(row, COL_SUMMARY),
                                  [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole,
                                   Qt.ItemDataRole.ForegroundRole])

    def set_dark(self, dark: bool) -> None:
        self._dark = bool(dark)
        if self._cases:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._cases) - 1, COL_SUMMARY),
                                  [Qt.ItemDataRole.ForegroundRole])

    # ---- 勾选
    def checked_ids(self) -> List[str]:
        return [str(c["id"]) for c in self._cases if str(c["id"]) in self._checked]

    def checked_cases(self) -> List[dict]:
        return [c for c in self._cases if str(c["id"]) in self._checked]

    def set_checked(self, case_id: str, checked: bool) -> None:
        cid = str(case_id)
        if checked:
            self._checked.add(cid)
        else:
            self._checked.discard(cid)
        row = self._row_by_id.get(cid, -1)
        if row >= 0:
            idx = self.index(row, COL_CHECK)
            self.dataChanged.emit(idx, idx, [Qt.ItemDataRole.CheckStateRole])

    def set_checked_ids(self, ids: List[str]) -> None:
        valid = set(self._row_by_id)
        self._checked = {str(i) for i in ids if str(i) in valid}
        if self._cases:
            self.dataChanged.emit(self.index(0, COL_CHECK), self.index(len(self._cases) - 1, COL_CHECK),
                                  [Qt.ItemDataRole.CheckStateRole])

    def set_all_checked(self, checked: bool) -> None:
        self._checked = {str(c["id"]) for c in self._cases} if checked else set()
        if self._cases:
            self.dataChanged.emit(self.index(0, COL_CHECK), self.index(len(self._cases) - 1, COL_CHECK),
                                  [Qt.ItemDataRole.CheckStateRole])
        self.check_state_changed.emit()

    # ---- Qt 模型接口
    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._cases)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 7 if not parent.isValid() else 0

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return HEADERS[section] if 0 <= section < len(HEADERS) else ""
        return None

    def flags(self, index):
        base = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if index.isValid() and index.column() == COL_CHECK:
            base |= Qt.ItemFlag.ItemIsUserCheckable
        return base

    def _display(self, case: dict, res: Optional[CaseResult], col: int) -> str:
        status = res.status if res is not None else CaseStatus.PENDING.value
        if col == COL_CHECK:
            return ""
        if col == COL_ID:
            return str(case.get("id", ""))
        if col == COL_NAME:
            return str(case.get("name", ""))
        if col == COL_ATTR:
            req = "必测" if case.get("required", True) else "选配"
            st = "写操作" if case.get("stateful") else "只读"
            return f"{req} · {st}"
        if col == COL_STATUS:
            return f"{_STATUS_PREFIX.get(status, '')} {status}"
        if col == COL_ELAPSED:
            if res is None or status == CaseStatus.PENDING.value or status == CaseStatus.RUNNING.value:
                return "—"
            return f"{int(res.elapsed_ms)} ms"
        if col == COL_SUMMARY:
            if res is not None and status not in (CaseStatus.PENDING.value,):
                return res.message if status != CaseStatus.RUNNING.value else "执行中…"
            return str(case.get("summary", ""))
        return ""

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        case = self._cases[index.row()]
        cid = str(case["id"])
        res = self._results.get(cid)
        col = index.column()
        status = res.status if res is not None else CaseStatus.PENDING.value
        if role == Qt.ItemDataRole.DisplayRole:
            return self._display(case, res, col)
        if role == Qt.ItemDataRole.CheckStateRole and col == COL_CHECK:
            return Qt.CheckState.Checked if cid in self._checked else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.ForegroundRole and col == COL_STATUS:
            return QColor(_STATUS_COLORS[self._dark].get(status, "#6E7781"))
        if role == Qt.ItemDataRole.ToolTipRole:
            if col == COL_SUMMARY:
                if res is not None and res.message:
                    return res.message
                return str(case.get("summary", ""))
            if col == COL_STATUS and res is not None:
                return res.message or status
            if col == COL_NAME:
                return str(case.get("summary", ""))
            return self._display(case, res, col)
        if role == Qt.ItemDataRole.TextAlignmentRole and col in (COL_CHECK, COL_ID, COL_ATTR, COL_STATUS, COL_ELAPSED):
            return Qt.AlignmentFlag.AlignCenter
        if role == Qt.ItemDataRole.UserRole:
            return cid
        if role == Qt.ItemDataRole.UserRole + 1:  # 排序键
            if col == COL_CHECK:
                return 0 if cid in self._checked else 1
            if col == COL_ID:
                return int(case.get("order", 9999))
            if col == COL_ELAPSED:
                return int(res.elapsed_ms) if res is not None and status not in ("未测", "运行中") else -1
            if col == COL_STATUS:
                return _STATUS_ORDER.get(status, 99)
            return self._display(case, res, col)
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole) -> bool:
        if not index.isValid() or index.column() != COL_CHECK or role != Qt.ItemDataRole.CheckStateRole:
            return False
        case = self._cases[index.row()]
        checked = value == Qt.CheckState.Checked or value == Qt.CheckState.Checked.value
        self.set_checked(str(case["id"]), checked)
        self.check_state_changed.emit()
        return True

class CaseFilterProxy(QSortFilterProxyModel):
    """按分组 / 状态 / 属性 / 关键字过滤（不影响排序与勾选）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.search = ""
        self.status_filter = "全部状态"
        self.attr_filter = "全部属性"
        self.group_filter = ""
        self.setDynamicSortFilter(True)

    def set_filters(self, *, search=None, status=None, attr=None, group=None) -> None:
        if search is not None:
            self.search = str(search).strip().lower()
        if status is not None:
            self.status_filter = str(status)
        if attr is not None:
            self.attr_filter = str(attr)
        if group is not None:
            self.group_filter = str(group)
        self.invalidateFilter()

    def _model(self) -> Optional[CaseTableModel]:
        src = self.sourceModel()
        return src if isinstance(src, CaseTableModel) else None

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        model = self._model()
        if model is None:
            return True
        case = model.case_at(source_row)
        res = model.result_for(str(case["id"]))
        status = res.status if res is not None else CaseStatus.PENDING.value
        if self.group_filter and str(case.get("group", "")) != self.group_filter:
            return False
        if self.status_filter != "全部状态" and status != self.status_filter:
            return False
        if self.attr_filter == "必测" and not case.get("required", True):
            return False
        if self.attr_filter == "选配" and case.get("required", True):
            return False
        if self.attr_filter == "只读" and bool(case.get("stateful")):
            return False
        if self.attr_filter == "写操作" and not bool(case.get("stateful")):
            return False
        tags = [str(t) for t in (case.get("tags") or [])]
        if self.search:
            haystack = " ".join(str(x or "") for x in (
                case.get("id"), case.get("name"), case.get("legacy"), case.get("group"),
                case.get("ref"), case.get("summary"), case.get("note"), " ".join(tags),
            )).lower()
            if self.search not in haystack:
                return False
        return True

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        src = self.sourceModel()
        if src is None:
            return False
        a = src.data(left, Qt.ItemDataRole.UserRole + 1)
        b = src.data(right, Qt.ItemDataRole.UserRole + 1)
        try:
            return a < b
        except TypeError:
            return str(a) < str(b)


class NwParamsDialog(QDialog):
    """测试参数档对话框：核心参数全部可编辑、校验后返回。"""

    def __init__(self, params: Mapping[str, Any], auto_time: bool, auto_reports: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("南网本地接口测试参数")
        self.setMinimumWidth(460)
        self._edits: Dict[str, Any] = {}
        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        for key, label, kind in _PARAM_FIELDS:
            if kind == "text":
                widget = QLineEdit(str(params.get(key, "") or ""))
                widget.setPlaceholderText("留空=使用当前时间；格式 2025-03-18 20:11:04")
            elif kind == "addr":
                widget = QLineEdit(str(params.get(key, "") or ""))
                widget.setMaxLength(12)
            else:
                _, lo, hi = kind.split(":")
                widget = QSpinBox()
                widget.setRange(int(lo), int(hi))
                try:
                    widget.setValue(int(params.get(key, 0)))
                except (TypeError, ValueError):
                    widget.setValue(int(lo))
            self._edits[key] = widget
            form.addRow(label + "：", widget)
        layout.addLayout(form)
        self.auto_time_check = QCheckBox("后台自动应答模块的「请求集中器时间」")
        self.auto_time_check.setChecked(bool(auto_time))
        self.auto_reports_check = QCheckBox("后台自动确认模块的「上报信息」（AFN 05）")
        self.auto_reports_check.setChecked(bool(auto_reports))
        layout.addWidget(self.auto_time_check)
        layout.addWidget(self.auto_reports_check)
        hint = QLabel("自动应答默认关闭；开启后只在当前用例未匹配到该帧时后台回复，不替代用例自身的断言。")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.RestoreDefaults
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(self._restore_defaults)
        layout.addWidget(buttons)

    def _restore_defaults(self) -> None:
        defaults = default_params()
        for key, widget in self._edits.items():
            if isinstance(widget, QSpinBox):
                widget.setValue(int(defaults.get(key, widget.minimum())))
            else:
                widget.setText(str(defaults.get(key, "") or ""))

    def values(self) -> Tuple[Dict[str, Any], bool, bool]:
        out: Dict[str, Any] = {}
        for key, widget in self._edits.items():
            out[key] = widget.value() if isinstance(widget, QSpinBox) else widget.text().strip()
        return out, self.auto_time_check.isChecked(), self.auto_reports_check.isChecked()

    def accept(self) -> None:  # noqa: N802 - Qt 命名
        params, _, _ = self.values()
        problems = validate_params(params)
        if problems:
            QMessageBox.warning(self, "参数不合法", "\n".join(problems))
            return
        super().accept()


class NwLocalTestWidget(QWidget):
    """南网本地接口协议一致性/互换性测试页。"""

    frame_to_single_parse = Signal(str)

    def __init__(self, parent=None, *, config_path=None, report_dir=None, app_version: str = ""):
        super().__init__(parent)
        self.setObjectName("nwLocalTestRoot")
        self._config_path = Path(config_path) if config_path else data_path("nw_local_test.json")
        self._report_dir = Path(report_dir) if report_dir else data_path("Output")
        self._dark = False
        self._app_version = str(app_version or "")
        self._serial_worker = None
        self._connected = False
        self._rx_buffer = bytearray()
        self._cases: List[dict] = []
        self._catalog_error = ""
        try:
            self._cases = load_cases()
        except CatalogError as exc:
            self._catalog_error = str(exc)
        self._params = default_params()
        self._auto_reply_time = False
        self._auto_reply_reports = False
        self._results: Dict[str, CaseResult] = {}
        self._testing = False
        self._stop_requested = False
        self._run_queue: List[dict] = []
        self._run_case_ids: List[str] = []
        self._queue_index = 0
        self._current_runner: Optional[CaseRunner] = None
        self._active_case_id: Optional[str] = None
        self._run_started_ms: Optional[float] = None
        self._run_finished_ms: Optional[float] = None
        self._run_serial: Dict[str, Any] = {}
        self._seq_cursor = 1
        self._last_report_paths: Tuple[Path, Path] = (Path(), Path())
        self._selected_case_id: Optional[str] = None
        self._group_filter = ""
        self._loading_config = False
        self._dirty_config = False
        self._cleaned = False
        self._log_lines: List[str] = []
        self._log_html: List[str] = []
        self._group_tree_items: Dict[str, QTreeWidgetItem] = {}
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(25)
        self._tick_timer.timeout.connect(self._on_tick)
        self._build_ui()
        self._load_config()
        self._refresh_group_tree()
        self._apply_filters(select_first=True)
        self._update_stats()
        self._update_buttons()
        if self._catalog_error:
            self._append_log("用例库加载失败：" + self._catalog_error, "error")
        else:
            self._append_log(f"已加载用例包：{SUITE_NAME}，共 {len(self._cases)} 条；请先在主窗口顶部配置并连接共享串口。", "info")
        self.restyle_for_theme(self._dark)

    # ================================================================== UI 构建
    def _make_button(self, text: str, icon_name: str, object_name: str = "") -> QPushButton:
        btn = QPushButton(text)
        if object_name:
            btn.setObjectName(object_name)
        try:
            icon = app_icons.load_icon(icon_name)
            if icon is not None:
                btn.setIcon(icon)
        except Exception:  # noqa: BLE001 - 图标缺失不影响功能
            pass
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        return btn

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 6)
        root.setSpacing(5)

        header = QHBoxLayout()
        title = QLabel("南网协议测试")
        title.setObjectName("nwTitle")
        header.addWidget(title)
        subtitle = QLabel("本地通信模块接口 · 一致性与互换性")
        subtitle.setObjectName("nwSubtitle")
        header.addWidget(subtitle)
        header.addStretch(1)
        self.suite_label = QLabel()
        self.suite_label.setObjectName("nwMuted")
        header.addWidget(self.suite_label)
        root.addLayout(header)

        actions = QHBoxLayout()
        self.run_selected_btn = self._make_button("运行选中", "play", "runBtn")
        self.run_group_btn = self._make_button("运行本组", "play")
        self.run_all_btn = self._make_button("运行全部", "play")
        self.stop_btn = self._make_button("停止", "square", "stopBtn")
        actions.addWidget(self.run_selected_btn)
        actions.addWidget(self.run_group_btn)
        actions.addWidget(self.run_all_btn)
        actions.addWidget(self.stop_btn)
        actions.addSpacing(12)
        self.params_btn = self._make_button("测试参数…", "settings")
        self.preview_btn = self._make_button("预览请求帧", "eye")
        self.export_btn = self._make_button("导出报告…", "download")
        actions.addWidget(self.params_btn)
        actions.addWidget(self.preview_btn)
        actions.addWidget(self.export_btn)
        actions.addStretch(1)
        self.serial_status_label = QLabel("● 串口未连接")
        self.serial_status_label.setObjectName("nwConn")
        actions.addWidget(self.serial_status_label)
        root.addLayout(actions)

        progress_row = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFixedWidth(220)
        progress_row.addWidget(self.progress_bar)
        self.progress_label = QLabel("就绪")
        self.progress_label.setObjectName("nwMuted")
        progress_row.addWidget(self.progress_label, 1)
        self.stats_label = QLabel()
        self.stats_label.setObjectName("nwMuted")
        progress_row.addWidget(self.stats_label)
        root.addLayout(progress_row)

        filter_row = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索编号 / 用例 / 旧类名 / DI / 关键字…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumWidth(220)
        filter_row.addWidget(self.search_edit, 1)
        self.status_combo = QComboBox()
        self.status_combo.addItems(STATUS_FILTERS)
        filter_row.addWidget(self.status_combo)
        self.attr_combo = QComboBox()
        self.attr_combo.addItems(ATTR_FILTERS)
        filter_row.addWidget(self.attr_combo)
        self.select_all_btn = QPushButton("全选")
        self.select_none_btn = QPushButton("全不选")
        for btn in (self.select_all_btn, self.select_none_btn):
            btn.setObjectName("nwSmallBtn")
            filter_row.addWidget(btn)
        root.addLayout(filter_row)

        self._model = CaseTableModel(self._cases, self)
        self._proxy = CaseFilterProxy(self)
        self._proxy.setSourceModel(self._model)
        self._model.check_state_changed.connect(self._on_checked_changed)

        main_splitter = QSplitter(Qt.Orientation.Horizontal)
        main_splitter.setObjectName("nwMainSplitter")
        # 左侧分组树
        self.group_tree = QTreeWidget()
        self.group_tree.setObjectName("nwGroupTree")
        self.group_tree.setColumnCount(2)
        self.group_tree.setHeaderLabels(["用例分组", "进度"])
        self.group_tree.setRootIsDecorated(False)
        self.group_tree.setAlternatingRowColors(True)
        self.group_tree.setUniformRowHeights(True)
        self.group_tree.setMinimumWidth(205)
        self.group_tree.setMaximumWidth(340)
        self.group_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.group_tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.group_tree.currentItemChanged.connect(self._on_group_selected)
        main_splitter.addWidget(self.group_tree)

        # 中间结果表
        self.table = QTableView()
        self.table.setObjectName("nwCaseTable")
        self.table.setModel(self._proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.verticalHeader().setVisible(False)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(COL_ID, Qt.SortOrder.AscendingOrder)
        hdr = self.table.horizontalHeader()
        hdr.setStretchLastSection(True)
        hdr.setSectionResizeMode(COL_CHECK, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(COL_ID, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(COL_ATTR, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(COL_STATUS, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(COL_ELAPSED, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(COL_SUMMARY, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(COL_NAME, 200)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._on_table_context_menu)
        self.table.selectionModel().currentRowChanged.connect(self._on_current_changed)
        main_splitter.addWidget(self.table)

        # 右侧详情
        detail_box = QWidget()
        detail_layout = QVBoxLayout(detail_box)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(3)
        self.detail_title = QLabel("用例详情")
        self.detail_title.setObjectName("nwDetailTitle")
        self.detail_title.setWordWrap(True)
        detail_layout.addWidget(self.detail_title)
        self.detail_tabs = QTabWidget()
        self.info_view = QTextBrowser()
        self.info_view.setOpenExternalLinks(False)
        self.assert_view = QTextBrowser()
        self.assert_view.setOpenExternalLinks(False)
        self.evidence_view = QTableWidget(0, 5)
        self.evidence_view.setHorizontalHeaderLabels(["时间", "方向", "说明", "报文（HEX）", "解析摘要"])
        self.evidence_view.verticalHeader().setVisible(False)
        self.evidence_view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.evidence_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.evidence_view.setWordWrap(False)
        self.evidence_view.setAlternatingRowColors(True)
        evh = self.evidence_view.horizontalHeader()
        evh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        evh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        evh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        evh.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        evh.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        self.evidence_view.setColumnWidth(4, 180)
        self.evidence_view.cellDoubleClicked.connect(self._on_evidence_double_clicked)
        self.detail_tabs.addTab(self.info_view, "用例说明")
        self.detail_tabs.addTab(self.assert_view, "断言")
        self.detail_tabs.addTab(self.evidence_view, "证据")
        detail_layout.addWidget(self.detail_tabs, 1)
        detail_box.setMinimumWidth(310)
        main_splitter.addWidget(detail_box)
        main_splitter.setSizes([225, 570, 380])
        main_splitter.setStretchFactor(0, 0)
        main_splitter.setStretchFactor(1, 1)
        main_splitter.setStretchFactor(2, 1)

        # 底部日志
        log_box = QWidget()
        log_layout = QVBoxLayout(log_box)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_layout.setSpacing(2)
        log_head = QHBoxLayout()
        log_title = QLabel("运行日志")
        log_title.setObjectName("nwDetailTitle")
        log_head.addWidget(log_title)
        log_head.addStretch(1)
        self.clear_log_btn = QPushButton("清空日志")
        self.save_log_btn = QPushButton("保存日志…")
        for btn in (self.clear_log_btn, self.save_log_btn):
            btn.setObjectName("nwSmallBtn")
            log_head.addWidget(btn)
        log_layout.addLayout(log_head)
        self.log_view = QTextEdit()
        self.log_view.setObjectName("nwLog")
        self.log_view.setReadOnly(True)
        self.log_view.setAcceptRichText(True)
        self.log_view.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        self.log_view.setFont(mono)
        self.log_view.setMinimumHeight(90)
        log_layout.addWidget(self.log_view, 1)

        v_splitter = QSplitter(Qt.Orientation.Vertical)
        v_splitter.setObjectName("nwVSplitter")
        v_splitter.addWidget(main_splitter)
        v_splitter.addWidget(log_box)
        v_splitter.setSizes([590, 155])
        v_splitter.setStretchFactor(0, 1)
        v_splitter.setStretchFactor(1, 0)
        root.addWidget(v_splitter, 1)

        # 信号连接
        self.run_selected_btn.clicked.connect(self._run_selected)
        self.run_group_btn.clicked.connect(self._run_group)
        self.run_all_btn.clicked.connect(self._run_all)
        self.stop_btn.clicked.connect(lambda: self.stop_run("用户点击停止"))
        self.params_btn.clicked.connect(self._open_params)
        self.preview_btn.clicked.connect(self._preview_frames)
        self.export_btn.clicked.connect(self._export_report_dialog)
        self.search_edit.textChanged.connect(self._on_filter_changed)
        self.status_combo.currentIndexChanged.connect(self._on_filter_changed)
        self.attr_combo.currentIndexChanged.connect(self._on_filter_changed)
        self.select_all_btn.clicked.connect(self._select_all)
        self.select_none_btn.clicked.connect(self._select_none)
        self.clear_log_btn.clicked.connect(self._clear_log)
        self.save_log_btn.clicked.connect(self._save_log_dialog)
        self._set_suite_label()
        self.set_context_menu_enabled = True

    def _set_suite_label(self) -> None:
        if self._catalog_error:
            self.suite_label.setText("用例包：加载失败")
        else:
            self.suite_label.setText(f"用例包：{SUITE_NAME} · {len(self._cases)} 条")

    # ================================================================== 串口接线
    def set_serial_worker(self, worker) -> None:
        if worker is self._serial_worker:
            self._connected = self._is_worker_open(worker)
            self._update_connection_label()
            self._update_buttons()
            return
        self._disconnect_worker()
        self._serial_worker = worker
        if worker is not None:
            try:
                worker.raw_data_received.connect(self._on_raw_data)
            except Exception:  # noqa: BLE001
                pass
            try:
                worker.connection_changed.connect(self._on_connection_changed)
            except Exception:  # noqa: BLE001
                pass
            try:
                worker.error_occurred.connect(self._on_serial_error)
            except Exception:  # noqa: BLE001
                pass
        self._connected = self._is_worker_open(worker)
        self._update_connection_label()
        self._update_buttons()

    def _disconnect_worker(self) -> None:
        worker = self._serial_worker
        if worker is None:
            return
        for sig_name, slot in (("raw_data_received", self._on_raw_data),
                               ("connection_changed", self._on_connection_changed),
                               ("error_occurred", self._on_serial_error)):
            try:
                getattr(worker, sig_name).disconnect(slot)
            except Exception:  # noqa: BLE001 - 信号已断开/不存在
                pass

    @staticmethod
    def _is_worker_open(worker) -> bool:
        if worker is None:
            return False
        try:
            fn = getattr(worker, "is_open", None)
            if callable(fn):
                return bool(fn())
            return bool(getattr(worker, "isRunning", lambda: False)())
        except Exception:  # noqa: BLE001
            return False

    def _serial_info(self) -> Dict[str, Any]:
        worker = self._serial_worker
        info: Dict[str, Any] = {}
        if worker is None:
            return info
        for key, attr in (("port", "port_name"), ("baudrate", "baudrate"), ("bytesize", "bytesize"),
                          ("parity", "parity"), ("stopbits", "stopbits")):
            fn = getattr(worker, attr, None)
            try:
                value = fn() if callable(fn) else getattr(worker, key, None)
            except Exception:  # noqa: BLE001
                value = None
            if value not in (None, ""):
                info[key] = value
        return info

    def _update_connection_label(self) -> None:
        if self._connected:
            info = self._serial_info()
            bits = " ".join(str(x) for x in (
                info.get("port", ""),
                info.get("baudrate", ""),
                (str(info.get("bytesize", "")) + str(info.get("parity", "")) + str(info.get("stopbits", ""))) if info.get("bytesize") else "",
            ) if x not in (None, ""))
            self.serial_status_label.setText("● 串口已连接" + ("（" + bits + "）" if bits else ""))
            self.serial_status_label.setProperty("connected", True)
        else:
            self.serial_status_label.setText("● 串口未连接")
            self.serial_status_label.setProperty("connected", False)
        self._refresh_conn_style()

    def _refresh_conn_style(self) -> None:
        ok_color = "#0A7D28" if not self._dark else "#5DD37A"
        no_color = "#6E7781" if not self._dark else "#9CA3AF"
        color = ok_color if self._connected else no_color
        self.serial_status_label.setStyleSheet(f"color: {color}; font-weight: 600;")

    def _on_connection_changed(self, connected: bool) -> None:
        self._connected = bool(connected)
        self._update_connection_label()
        self._update_buttons()
        if connected:
            self._append_log("共享串口已连接。", "info")
        else:
            self._append_log("共享串口已断开。", "error")
            if self._testing:
                self.stop_run("共享串口断开")
            self._rx_buffer.clear()

    def _on_serial_error(self, message: str) -> None:
        self._append_log(f"串口错误：{message}", "error")

    def _on_raw_data(self, data) -> None:
        try:
            self._rx_buffer.extend(bytes(data or b""))
        except Exception:  # noqa: BLE001
            return
        if len(self._rx_buffer) > 32768:
            del self._rx_buffer[:-16384]
        self._drain_rx_buffer()

    def _drain_rx_buffer(self) -> None:
        while self._rx_buffer:
            buf = bytes(self._rx_buffer)
            pos = buf.find(b"\x68")
            if pos < 0:
                self._rx_buffer.clear()
                return
            if pos > 0:
                del self._rx_buffer[:pos]
                buf = bytes(self._rx_buffer)
            if len(buf) < 3:
                # 长度域（2 字节）还没收齐：必须等下一批原始字节，不能把刚到的 0x68
                # 当成噪声丢掉。串口按 10ms 轮询读取、9600 波特下帧头常与后续字节
                # 分手，丢 0x68 会导致整条应答在业务层“消失”（表现为设备不回）。
                return
            try:
                need = frame_length_for("ft12_68", buf)
            except Exception:  # noqa: BLE001
                need = 0
            if need <= 0:
                del self._rx_buffer[:1]
                continue
            if len(buf) < need:
                return
            if buf[need - 1] != 0x16:
                del self._rx_buffer[:1]
                continue
            frame = bytes(buf[:need])
            del self._rx_buffer[:need]
            self._handle_frame(frame)

    def _handle_frame(self, frame: bytes) -> None:
        now_ms = time.time() * 1000.0
        runner = self._current_runner
        if self._testing and runner is not None and not runner.finished:
            runner.on_frame(frame, now_ms)
            return
        # 空闲或未运行：只记录，不归因到用例
        self._append_log(
            f"RX {frame.hex().upper()}｜{describe_frame(frame)}（空闲接收，未计为用例证据）", "rx")

    # ================================================================== 运行控制
    def _now_ms(self) -> float:
        return time.time() * 1000.0

    def _update_buttons(self) -> None:
        runnable = bool(self._connected and not self._testing and self._cases and not self._catalog_error)
        for btn in (self.run_selected_btn, self.run_group_btn, self.run_all_btn):
            btn.setEnabled(runnable)
        self.stop_btn.setEnabled(bool(self._testing))
        self.params_btn.setEnabled(not self._testing)
        self.preview_btn.setEnabled(not self._testing and bool(self._cases) and not self._catalog_error)
        self.select_all_btn.setEnabled(not self._testing)
        self.select_none_btn.setEnabled(not self._testing)
        self.export_btn.setEnabled(bool(self._results) or bool(self._testing))

    def _checked_cases(self) -> List[dict]:
        return sorted(self._model.checked_cases(), key=lambda c: (int(c.get("order", 9999)), str(c["id"])))

    def _group_cases_for_run(self) -> List[dict]:
        group = self._group_filter
        if not group:
            return list(self._cases)
        return sorted([c for c in self._cases if c.get("group") == group],
                      key=lambda c: (int(c.get("order", 9999)), str(c["id"])))

    def _confirm_stateful(self, cases: List[dict], label: str) -> bool:
        stateful = [c for c in cases if c.get("stateful")]
        if not stateful:
            return True
        text = (
            f"本次「{label}」包含 {len(stateful)} 条会改变设备状态或主动播发的用例（初始化、写参数、任务/文件传输等）。\n\n"
            "实际模块可能因此改变运行模式、节点/任务状态或文件内容；请确认测试环境允许。是否继续？"
        )
        answer = QMessageBox.question(
            self, "包含写操作", text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _warn_dependencies(self, cases: List[dict]) -> None:
        selected_ids = {str(c["id"]) for c in cases}
        missing: Dict[str, set] = {}
        for case in cases:
            deps = [str(x) for x in (case.get("depends_on") or [])]
            lacking = [d for d in deps if d not in selected_ids]
            if lacking:
                missing[str(case["id"])] = set(lacking)
        if missing:
            self._append_log(
                "提示：" + str(len(missing)) + " 条用例的前置用例未包含在本轮（例如 "
                + next(iter(missing)) + " 依赖 " + ",".join(sorted(next(iter(missing.values())))) + "）；"
                "若设备当前状态不满足前置条件，该用例可能失败。", "assert_warn")

    def _run_selected(self) -> None:
        cases = self._checked_cases()
        if not cases:
            QMessageBox.information(self, "运行选中", "请先在结果表中勾选至少一条用例。")
            return
        self._start_run(cases, "运行选中")

    def _run_group(self) -> None:
        cases = self._group_cases_for_run()
        if not cases:
            QMessageBox.information(self, "运行本组", "当前分组没有可运行的用例。")
            return
        self._start_run(cases, "运行本组")

    def _run_all(self) -> None:
        if not self._cases:
            return
        self._start_run(list(self._cases), "运行全部")

    def _start_run(self, cases: List[dict], label: str) -> None:
        if self._testing:
            return
        if not self._is_worker_open(self._serial_worker):
            self._connected = False
            self._update_connection_label()
            self._update_buttons()
            QMessageBox.warning(self, "无法运行", "请先在主窗口顶部配置并连接共享串口。")
            return
        problems = validate_params(self._params)
        if problems:
            QMessageBox.warning(self, "参数不合法", "\n".join(problems))
            return
        cases = sorted(cases, key=lambda c: (int(c.get("order", 9999)), str(c["id"])))
        if not self._confirm_stateful(cases, label):
            return
        self._run_queue = list(cases)
        self._run_case_ids = [str(c["id"]) for c in cases]
        self._queue_index = 0
        self._run_started_ms = self._now_ms()
        self._run_finished_ms = None
        self._run_serial = self._serial_info()
        self._stop_requested = False
        self._testing = True
        self._results = {cid: self._results[cid] for cid in self._results if cid not in set(self._run_case_ids)}
        for cid in self._run_case_ids:
            self._model.clear_result(cid)
        self._refresh_group_tree()
        self._update_stats()
        self._update_buttons()
        self.progress_bar.setValue(0)
        self.progress_label.setText(f"{label}：准备中…")
        self._append_log("=" * 60, "finish")
        self._append_log(f"{label} 开始：{len(cases)} 条用例；参数档 master={self._params.get('master_addr')} slave={self._params.get('slave_addr')}", "info")
        self._warn_dependencies(cases)
        self._rx_buffer.clear()
        self._tick_timer.start()
        self._begin_next_case()

    def _begin_next_case(self) -> None:
        if not self._testing:
            return
        if self._queue_index >= len(self._run_queue):
            self._finish_run(aborted=False)
            return
        case = self._run_queue[self._queue_index]
        cid = str(case["id"])
        now_ms = self._now_ms()
        runner = CaseRunner(
            case,
            self._params,
            seq_start=self._seq_cursor,
            auto_reply_time=self._auto_reply_time,
            auto_reply_reports=self._auto_reply_reports,
            on_send=self._on_engine_send,
            on_receive=self._on_engine_receive,
            on_assert=self._on_engine_assert,
            on_log=self._on_engine_log,
            on_finish=self._on_engine_finish,
        )
        self._current_runner = runner
        self._active_case_id = cid
        self._results[cid] = runner.result
        self._model.set_result(runner.result)
        total = len(self._run_queue)
        self.progress_label.setText(f"运行中 {self._queue_index + 1}/{total}：{cid} {case.get('name', '')}")
        self._refresh_group_tree_keep_selection()
        self._update_stats()
        self._select_case_in_table(cid)
        self._show_case(case)
        runner.start(now_ms)
        if not runner.finished:
            self._model.set_result(runner.result)  # 刷新 RUNNING 状态

    def _on_engine_send(self, data: bytes, label: str) -> None:
        worker = self._serial_worker
        ok = False
        try:
            ok = bool(worker is not None and self._is_worker_open(worker) and worker.write_raw(bytes(data)))
        except Exception as exc:  # noqa: BLE001
            self._append_log(f"串口发送异常：{type(exc).__name__}: {exc}", "error")
        if not ok:
            self._append_log(f"发送失败（串口未打开或 write_raw 返回 False）：{label}", "error")
            runner = self._current_runner
            if runner is not None and not runner.finished:
                self._stop_requested = True  # 发送失败不再继续后续用例
                runner.stop(self._now_ms())

    def _on_engine_receive(self, evidence) -> None:
        if self._selected_case_id == self._active_case_id:
            self._refresh_assertions_view()
            self._refresh_evidence_view()

    def _on_engine_assert(self, assertion) -> None:
        if self._selected_case_id == self._active_case_id:
            self._refresh_assertions_view()

    def _on_engine_log(self, text: str, level: str) -> None:
        self._append_log(text, level)

    def _on_engine_finish(self, result: CaseResult) -> None:
        runner = self._current_runner
        if runner is not None:
            try:
                self._seq_cursor = runner.next_seq
            except Exception:  # noqa: BLE001
                pass
        self._current_runner = None
        self._active_case_id = None
        cid = str(result.case_id)
        self._results[cid] = result
        self._model.set_result(result)
        self._refresh_group_tree_keep_selection()
        self._update_stats()
        done = min(len([r for r in self._model.all_results().values() if r.status != CaseStatus.PENDING.value and r.case_id in set(self._run_case_ids)]), len(self._run_case_ids))
        self.progress_bar.setValue(int(round(100.0 * done / max(1, len(self._run_case_ids)))))
        if self._selected_case_id == cid:
            case = self._case_by_id(cid)
            if case is not None:
                self._show_case(case)
        if self._stop_requested:
            self._finish_run(aborted=True)
            return
        self._queue_index += 1
        self._begin_next_case()

    def _on_tick(self) -> None:
        runner = self._current_runner
        if not self._testing or runner is None or runner.finished:
            return
        runner.tick(self._now_ms())

    def stop_run(self, reason: str = "已请求停止") -> None:
        """停止当前运行（按钮、切协议、断线、关闭窗口共用入口）。"""

        if not self._testing:
            return
        self._stop_requested = True
        if reason:
            self._append_log(f"请求停止：{reason}", "assert_warn")
        runner = self._current_runner
        if runner is not None and not runner.finished:
            runner.stop(self._now_ms())  # 触发 on_finish → _finish_run(aborted=True)
        else:
            self._finish_run(aborted=True)

    def _finish_run(self, *, aborted: bool) -> None:
        if not self._testing:
            return
        self._testing = False
        self._stop_requested = False
        self._current_runner = None
        self._active_case_id = None
        self._tick_timer.stop()
        self._run_finished_ms = self._now_ms()
        self._update_buttons()
        self.progress_label.setText("已停止" if aborted else "本轮完成")
        if aborted:
            self._append_log("本轮已停止：未执行的用例保持原状态/未测。", "finish")
        else:
            self.progress_bar.setValue(100)
            self._append_log("本轮执行完成。", "finish")
        try:
            paths = self._write_report()
            self._append_log(f"报告已生成：{paths[0]}；JSON：{paths[1]}", "info")
        except Exception as exc:  # noqa: BLE001 - 报告失败不拖垮测试页
            self._append_log(f"报告写入失败：{type(exc).__name__}: {exc}（可稍后通过「导出报告…」选择可写目录）", "error")
        self._update_stats()

    # ================================================================== 报告
    def _report_results(self) -> List[CaseResult]:
        ids = self._run_case_ids or [str(c["id"]) for c in self._cases if str(c["id"]) in self._results]
        results: List[CaseResult] = []
        for cid in ids:
            res = self._results.get(cid)
            if res is None:
                case = self._case_by_id(cid)
                res = CaseResult(case_id=cid, name=str(case.get("name", "")) if case else "",
                                 status=CaseStatus.PENDING.value)
            results.append(res)
        return results

    def _report_meta(self) -> Dict[str, Any]:
        return {
            "software_version": self._app_version,
            "suite_name": SUITE_NAME,
            "suite_version": SUITE_VERSION,
            "started_at": self._run_started_ms,
            "finished_at": self._run_finished_ms,
            "serial": dict(self._run_serial),
            "params": dict(self._params),
            "auto_reply_time": self._auto_reply_time,
            "auto_reply_reports": self._auto_reply_reports,
        }

    def _write_report(self, output_dir=None) -> Tuple[Path, Path]:
        out_dir = Path(output_dir) if output_dir is not None else self._report_dir
        paths = report_mod.write_report(self._report_results(), self._report_meta(), out_dir)
        self._last_report_paths = paths
        return paths

    def _export_report_dialog(self) -> None:
        if not self._results:
            QMessageBox.information(self, "导出报告", "还没有可导出的测试结果。")
            return
        directory = QFileDialog.getExistingDirectory(self, "选择报告输出目录", str(self._report_dir))
        if not directory:
            return
        try:
            paths = self._write_report(Path(directory))
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "导出失败", f"报告写入失败：{exc}")
            return
        self._append_log(f"报告已导出：{paths[0]}", "info")
        QMessageBox.information(self, "导出报告", f"已生成：\n{paths[0]}\n{paths[1]}")

    # ================================================================== 参数 / 预览 / 循环
    def _open_params(self) -> None:
        dialog = NwParamsDialog(self._params, self._auto_reply_time, self._auto_reply_reports, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        params, auto_time, auto_reports = dialog.values()
        problems = validate_params(params)
        if problems:
            QMessageBox.warning(self, "参数不合法", "\n".join(problems))
            return
        self._params = merge_params(params)
        self._auto_reply_time = auto_time
        self._auto_reply_reports = auto_reports
        self._dirty_config = True
        self._persist_config()
        self._append_log(
            "测试参数已更新：master_addr=" + str(self._params.get("master_addr"))
            + "，slave_addr=" + str(self._params.get("slave_addr"))
            + ("，自动应答时间=开" if auto_time else "，自动应答时间=关")
            + ("，自动确认上报=开" if auto_reports else "，自动确认上报=关"), "info")

    def _preview_frames(self) -> None:
        cases = self._checked_cases() or list(self._cases)
        lines: List[str] = []
        params = merge_params(self._params)
        for case in cases:
            for step in case.get("steps") or []:
                if step.get("op") not in ("send", "reply"):
                    continue
                frame_spec = dict(step.get("frame") or {})
                auto = frame_spec.get("seq") == "auto" or ("seq" not in frame_spec and "seq_from" not in frame_spec)
                try:
                    built = build_frame(frame_spec, params, {}, auto_seq=1 if auto else None,
                                        now_ms=self._now_ms())
                    lines.append(f"[{case['id']}] {case['name']}（{step.get('op')}）")
                    lines.append("  " + built.hex)
                except Exception as exc:  # noqa: BLE001
                    if "seq_from" in frame_spec:
                        continue  # 应答帧依赖运行时序列号，预览跳过（不视为错误）
                    lines.append(f"[{case['id']}] {case['name']} 预览失败：{type(exc).__name__}: {exc}")
        if not lines:
            lines = ["没有可预览的请求帧。"]
        dialog = QDialog(self)
        dialog.setWindowTitle("请求帧预览（按当前参数档生成）")
        dialog.resize(820, 520)
        layout = QVBoxLayout(dialog)
        note = QLabel("下帧为各用例按当前参数档生成的发送帧预览（自动 SEQ 预览从 1 开始；实际运行时会继续递增）。")
        note.setWordWrap(True)
        layout.addWidget(note)
        view = QTextEdit()
        view.setReadOnly(True)
        view.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        font = QFont("Consolas")
        font.setStyleHint(QFont.StyleHint.Monospace)
        view.setFont(font)
        view.setPlainText("\n".join(lines))
        layout.addWidget(view, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        buttons.accepted.connect(dialog.accept)
        layout.addWidget(buttons)
        dialog.exec()

    def _on_checked_changed(self) -> None:
        self._dirty_config = True
        self._persist_config()

    def _select_all(self) -> None:
        self._model.set_all_checked(True)

    def _select_none(self) -> None:
        self._model.set_all_checked(False)

    # ================================================================== 筛选 / 分组
    def _on_filter_changed(self, *_args) -> None:
        if self._loading_config:
            return
        self._apply_filters(select_first=False)
        self._persist_config()

    def _apply_filters(self, *, select_first: bool) -> None:
        self._proxy.set_filters(
            search=self.search_edit.text(),
            status=self.status_combo.currentText(),
            attr=self.attr_combo.currentText(),
            group=self._group_filter,
        )
        if select_first:
            self._select_first_visible()
        elif self._proxy.rowCount() == 0:
            self._selected_case_id = None
            self.detail_title.setText("用例详情")
            self.info_view.setHtml("<p>当前筛选/分组下没有用例。</p>")
            self.assert_view.clear()
            self._fill_evidence(None)
        self._update_bulk_label()

    def _update_bulk_label(self) -> None:
        checked = len(self._model.checked_ids())
        self.stats_label.setToolTip(f"已勾选 {checked}/{len(self._cases)} 条用例")

    def _select_first_visible(self) -> None:
        if self._proxy.rowCount() > 0:
            self.table.selectRow(0)
            idx = self._proxy.index(0, 0)
            if idx.isValid():
                self._on_current_source(self._proxy.mapToSource(idx).row())
        else:
            self._selected_case_id = None
            self.detail_title.setText("用例详情")
            self.info_view.setHtml("<p>当前筛选/分组下没有用例。</p>")
            self.assert_view.clear()
            self._fill_evidence(None)

    def _on_current_changed(self, current, previous) -> None:
        if current.isValid():
            self._on_current_source(self._proxy.mapToSource(current).row())

    def _on_current_source(self, source_row: int) -> None:
        if 0 <= source_row < len(self._cases):
            case = self._cases[source_row]
            self._selected_case_id = str(case["id"])
            self._show_case(case)

    def _case_by_id(self, case_id: str) -> Optional[dict]:
        cid = str(case_id)
        for case in self._cases:
            if str(case["id"]) == cid:
                return case
        return None

    def _select_case_in_table(self, case_id: str) -> None:
        row = self._model.row_for_id(case_id)
        if row < 0:
            return
        proxy_idx = self._proxy.mapFromSource(self._model.index(row, 0))
        if proxy_idx.isValid():
            self.table.selectRow(proxy_idx.row())
            self.table.scrollTo(proxy_idx, QAbstractItemView.ScrollHint.PositionAtCenter)
            self._selected_case_id = str(case_id)

    def _refresh_group_tree(self) -> None:
        self._rebuild_group_tree(preserve=False)

    def _refresh_group_tree_keep_selection(self) -> None:
        self._rebuild_group_tree(preserve=True)

    def _rebuild_group_tree(self, *, preserve: bool) -> None:
        target_group = self._group_filter
        self.group_tree.blockSignals(True)
        self.group_tree.clear()
        entries: List[Tuple[str, str, List[dict]]] = [("", "全部用例", list(self._cases))]
        try:
            for group_name, items in group_cases(self._cases):
                entries.append((group_name, group_name, list(items)))
        except Exception:  # noqa: BLE001
            pass
        self._group_tree_items: Dict[str, QTreeWidgetItem] = {}
        select_item = None
        for key, label, items in entries:
            item = QTreeWidgetItem([label, self._group_progress_text(items)])
            item.setData(0, Qt.ItemDataRole.UserRole, key)
            item.setToolTip(0, f"点击只看「{label}」；共 {len(items)} 条")
            self._group_tree_items[key] = item
            self.group_tree.addTopLevelItem(item)
            if preserve and key == target_group:
                select_item = item
        if not preserve:
            select_item = self._group_tree_items.get(target_group, self._group_tree_items.get(""))
        elif select_item is None:
            select_item = self._group_tree_items.get(target_group, self._group_tree_items.get(""))
        if select_item is not None:
            self.group_tree.setCurrentItem(select_item)
        self.group_tree.blockSignals(False)
        self._update_group_progresses()

    def _group_progress_text(self, items: List[dict]) -> str:
        total = len(items)
        done = 0
        passed = 0
        failed = 0
        for case in items:
            res = self._results.get(str(case["id"]))
            if res is None or res.status == CaseStatus.PENDING.value:
                continue
            done += 1
            if res.status == CaseStatus.PASS.value:
                passed += 1
            elif res.status in (CaseStatus.FAIL.value, CaseStatus.ERROR.value):
                failed += 1
        if done == 0:
            return f"— / {total}"
        return f"通过 {passed} · 失败 {failed} · {done}/{total}"

    def _update_group_progresses(self) -> None:
        items_map = getattr(self, "_group_tree_items", {})
        entries = [("", list(self._cases))]
        try:
            entries.extend(group_cases(self._cases))
        except Exception:  # noqa: BLE001
            pass
        for key, items in entries:
            item = items_map.get(key)
            if item is not None:
                item.setText(1, self._group_progress_text(items))

    def _on_group_selected(self, current, previous) -> None:
        if current is None or self._loading_config:
            return
        group = str(current.data(0, Qt.ItemDataRole.UserRole) or "")
        if group == self._group_filter and previous is not None:
            return
        self._group_filter = group
        self._apply_filters(select_first=True)
        self._persist_config()

    # ================================================================== 详情渲染
    def _status_color(self, status: str) -> str:
        return _STATUS_COLORS[self._dark].get(status, "#6E7781")

    def _show_case(self, case: dict) -> None:
        cid = str(case["id"])
        self._selected_case_id = cid
        res = self._results.get(cid)
        status = res.status if res is not None else CaseStatus.PENDING.value
        self.detail_title.setText(f"{cid}  {case.get('name', '')}  （执行序 {case.get('order', '?')} · {status}）")
        self.info_view.setHtml(self._case_info_html(case))
        self._refresh_assertions_view()
        self._refresh_evidence_view()

    def _case_info_html(self, case: dict) -> str:
        color = self._status_color("未测") if not self._dark else "#9CA3AF"
        attrs = ("必测" if case.get("required", True) else "选配") + " · " + ("写操作" if case.get("stateful") else "只读")
        tags = "、".join(str(t) for t in (case.get("tags") or [])) or "—"
        depends = "、".join(str(x) for x in (case.get("depends_on") or [])) or "无"
        params = "、".join(str(x) for x in (case.get("params") or [])) or "无"
        step_lines = []
        for i, step in enumerate(case.get("steps") or [], 1):
            op = str(step.get("op", ""))
            if op in ("send", "reply"):
                frame = step.get("frame") or {}
                desc = f"{step.get('label') or op}：DI {frame.get('di', '?')}"
            elif op == "wait":
                desc = f"等待：{step.get('label') or '匹配帧'}"
            elif op == "assert":
                checks = step.get("checks") or []
                names = [c if isinstance(c, str) else str(c.get("check", "")) for c in checks]
                desc = f"断言（对象 {step.get('on', '?')}）：" + "、".join(_PLANNED_CHECKS.get(n, n) for n in names)
            elif op == "delay":
                desc = f"延时 {step.get('ms', 0)} ms"
            else:
                desc = str(step.get("text", op))
            step_lines.append(f"<li>{_esc(desc)}</li>")
        note = ""
        if case.get("note"):
            note = f"<p class='nwNote'><b>迁移说明：</b>{_esc(case.get('note'))}</p>"
        html_text = (
            "<html><body>"
            f"<p><b>编号：</b>{_esc(case.get('id'))}　<b>旧用例：</b>{_esc(case.get('legacy') or '—')}</p>"
            f"<p><b>分组：</b>{_esc(case.get('group'))}　<b>属性：</b>{_esc(attrs)}</p>"
            f"<p><b>标签：</b>{_esc(tags)}</p>"
            f"<p><b>标准依据：</b>{_esc(case.get('ref'))}</p>"
            f"<p><b>目的/说明：</b>{_esc(case.get('summary'))}</p>"
            f"<p><b>前置用例：</b>{_esc(depends)}　<b>引用参数：</b>{_esc(params)}</p>"
            + note
            + "<p><b>步骤：</b></p><ol>" + "".join(step_lines) + "</ol>"
            "<p style='color:" + color + ";font-size:11px'>提示：双击「证据」页中的报文可送入单帧解析页。</p>"
            "</body></html>"
        )
        return html_text

    def _current_case(self) -> Optional[dict]:
        if self._selected_case_id is None:
            return None
        return self._case_by_id(self._selected_case_id)

    def _refresh_assertions_view(self) -> None:
        case = self._current_case()
        if case is None:
            self.assert_view.clear()
            return
        res = self._results.get(str(case["id"]))
        if res is not None and res.assertions:
            rows = []
            for a in res.assertions:
                color = self._status_color(CaseStatus.PASS.value if a.ok is True else
                                           (CaseStatus.FAIL.value if a.ok is False else CaseStatus.INCONCLUSIVE.value))
                opt = "" if a.required else "（可选）"
                detail = f"<br><span style='color:#6E7781'>{_esc(a.detail)}</span>" if a.detail else ""
                rows.append(
                    f"<div style='margin-bottom:6px'><b style='color:{color}'>{_esc(a.label)}</b>　{_esc(a.name)}{opt}"
                    f"<br><span style='color:{self._status_color('未测')}'>期望：{_esc(a.expected)}</span>"
                    f"<br><span>实际：{_esc(a.actual)}</span>{detail}</div>"
                )
            head = f"<p><b>本次结果：</b>{_esc(res.status)}　<span style='color:{self._status_color('未测')}'>{_esc(res.message)}</span></p>"
            self.assert_view.setHtml("<html><body>" + head + "".join(rows) + "</body></html>")
            return
        # 未运行/运行中：展示将检查的断言项
        planned: List[str] = []
        for step in case.get("steps") or []:
            if step.get("op") == "assert":
                for chk in step.get("checks") or []:
                    name = chk if isinstance(chk, str) else str(chk.get("check", ""))
                    planned.append(_PLANNED_CHECKS.get(name, name))
            elif step.get("op") == "wait":
                planned.append("等待匹配帧（超时判失败）" + ("（可选）" if step.get("optional") else ""))
        if res is not None:
            head = "<p><b>运行中…</b> 断言将随收发帧逐条出现。</p>"
        else:
            head = "<p>尚未运行。本用例将检查：</p>"
        if planned:
            body = "<ul>" + "".join(f"<li>{_esc(x)}</li>" for x in planned) + "</ul>"
        else:
            body = "<p>（无预声明断言）</p>"
        self.assert_view.setHtml("<html><body>" + head + body + "</body></html>")

    def _refresh_evidence_view(self) -> None:
        case = self._current_case()
        res = self._results.get(str(case["id"])) if case is not None else None
        self._fill_evidence(res)

    def _fill_evidence(self, res: Optional[CaseResult]) -> None:
        self.evidence_view.setRowCount(0)
        if res is None or not res.evidence:
            self.evidence_view.insertRow(0)
            for col, text in enumerate(("—", "", "（尚无收发证据）", "", "")):
                item = QTableWidgetItem(text)
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                self.evidence_view.setItem(0, col, item)
            return
        for row, ev in enumerate(res.evidence):
            self.evidence_view.insertRow(row)
            values = (_fmt_clock(ev.ts), ev.direction, ev.note, ev.hex, ev.parsed_summary)
            for col, text in enumerate(values):
                item = QTableWidgetItem(str(text))
                item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
                if col == 1:
                    item.setForeground(QColor(_LOG_COLORS[self._dark].get(ev.direction.lower(), "#1F2328")))
                if col == 3:
                    item.setData(Qt.ItemDataRole.UserRole, ev.hex)
                self.evidence_view.setItem(row, col, item)
        self.evidence_view.resizeColumnsToContents()
        self.evidence_view.setColumnWidth(3, 260)
        self.evidence_view.setColumnWidth(4, 180)

    def _on_evidence_double_clicked(self, row: int, col: int) -> None:
        item = self.evidence_view.item(row, 3)
        if item is None:
            return
        hex_text = str(item.data(Qt.ItemDataRole.UserRole) or item.text() or "").strip()
        if hex_text and hex_text not in ("—", ""):
            self.frame_to_single_parse.emit(hex_text)

    # ================================================================== 统计 / 日志 / 右键
    def _update_stats(self) -> None:
        counts = {s.value: 0 for s in CaseStatus}
        for res in self._results.values():
            counts[res.status] = counts.get(res.status, 0) + 1
        pending = len(self._cases) - len(self._results)
        done = sum(1 for r in self._results.values() if r.status != CaseStatus.PENDING.value)
        text = (f"通过 {counts.get('通过', 0)} · 失败 {counts.get('失败', 0)} · 未判定 {counts.get('未判定', 0)}"
                f" · 跳过 {counts.get('跳过', 0)} · 错误 {counts.get('错误', 0)} · 未测/已停止 {pending + counts.get('已停止', 0)}")
        self.stats_label.setText(text)
        self.stats_label.setToolTip(f"已勾选 {len(self._model.checked_ids())}/{len(self._cases)} 条；已测 {done}/{len(self._cases)}")

    def _append_log(self, text: str, level: str = "info") -> None:
        stamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        plain = f"[{stamp}] {text}"
        self._log_lines.append(plain)
        if len(self._log_lines) > 4000:
            self._log_lines = self._log_lines[-3000:]
        color = _LOG_COLORS[self._dark].get(level, _LOG_COLORS[self._dark]["info"])
        html_line = f"<span style='color:{color}'>{_esc(plain)}</span>"
        self._log_html.append(html_line)
        if len(self._log_html) > 4000:
            self._log_html = self._log_html[-3000:]
        if self.log_view.document().blockCount() > 3200:
            self.log_view.clear()
            self.log_view.setHtml("<br>".join(self._log_html[-2500:]))
        else:
            self.log_view.append(html_line)
        bar = self.log_view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _clear_log(self) -> None:
        self._log_lines.clear()
        self._log_html.clear()
        self.log_view.clear()

    def _save_log_dialog(self) -> None:
        if not self._log_lines:
            QMessageBox.information(self, "保存日志", "当前没有日志可保存。")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "保存运行日志", str(self._report_dir / "nw_local_test.log"), "日志文件 (*.log *.txt)")
        if not path:
            return
        try:
            Path(path).write_text("\n".join(self._log_lines) + "\n", encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, "保存失败", f"无法写入日志：{exc}")
            return
        self._append_log(f"日志已保存：{path}", "info")

    def _on_table_context_menu(self, pos) -> None:
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
        src_idx = self._proxy.mapToSource(idx)
        case = self._model.case_at(src_idx.row())
        menu = QMenu(self)
        act_run = menu.addAction("运行此条用例")
        act_copy = menu.addAction("复制用例编号")
        act_detail = menu.addAction("在说明页查看")
        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen == act_run:
            self._start_run([case], "运行此条")
        elif chosen == act_copy:
            try:
                from PySide6.QtGui import QGuiApplication
                QGuiApplication.clipboard().setText(str(case.get("id", "")))
            except Exception:  # noqa: BLE001
                pass
        elif chosen == act_detail:
            self.detail_tabs.setCurrentWidget(self.info_view)

    # ================================================================== 配置 / 主题 / 清理
    def _config_payload(self) -> Dict[str, Any]:
        return {
            "version": 1,
            "params": {k: self._params.get(k) for k in default_params()},
            "auto_reply_time": bool(self._auto_reply_time),
            "auto_reply_reports": bool(self._auto_reply_reports),
            "checked": self._model.checked_ids(),
            "group": self._group_filter,
            "search": self.search_edit.text(),
            "status_filter": self.status_combo.currentText(),
            "attr_filter": self.attr_combo.currentText(),
        }

    def _load_config(self) -> None:
        data = read_json(self._config_path, {})
        if not isinstance(data, dict):
            data = {}
        self._loading_config = True
        try:
            params = default_params()
            stored = data.get("params")
            if isinstance(stored, dict):
                for key in params:
                    if key in stored and stored[key] not in (None, ""):
                        params[key] = stored[key]
                if validate_params(params):
                    params = default_params()
            self._params = params
            self._auto_reply_time = bool(data.get("auto_reply_time", False))
            self._auto_reply_reports = bool(data.get("auto_reply_reports", False))
            if isinstance(data.get("checked"), list):
                self._model.set_checked_ids([str(x) for x in data.get("checked")])
            group = str(data.get("group", "") or "")
            valid_groups = {str(c.get("group")) for c in self._cases}
            self._group_filter = group if group == "" or group in valid_groups else ""
            search = str(data.get("search", "") or "")
            self.search_edit.setText(search)
            status = str(data.get("status_filter", "全部状态") or "全部状态")
            if status not in STATUS_FILTERS:
                status = "全部状态"
            self.status_combo.setCurrentText(status)
            attr = str(data.get("attr_filter", "全部属性") or "全部属性")
            if attr not in ATTR_FILTERS:
                attr = "全部属性"
            self.attr_combo.setCurrentText(attr)
        finally:
            self._loading_config = False
        self._dirty_config = False
        for item in self._group_tree_items.values():
            if str(item.data(0, Qt.ItemDataRole.UserRole) or "") == self._group_filter:
                self.group_tree.blockSignals(True)
                self.group_tree.setCurrentItem(item)
                self.group_tree.blockSignals(False)
                break

    def _persist_config(self) -> None:
        if self._loading_config:
            return
        try:
            atomic_write_json(self._config_path, self._config_payload())
            self._dirty_config = False
        except Exception as exc:  # noqa: BLE001 - 配置保存失败仅提示，不打断测试
            self._append_log(f"保存配置失败：{type(exc).__name__}: {exc}", "error")

    def _save_config(self) -> None:
        self._persist_config()

    _light_qss = """
#nwLocalTestRoot { background: #FFFFFF; color: #1F2328; }
#nwTitle { font-size: 15px; font-weight: 700; color: #1F2328; }
#nwSubtitle, #nwMuted { color: #57606A; }
#nwDetailTitle { font-weight: 600; color: #1F2328; }
QPushButton { padding: 4px 10px; border: 1px solid #C9D1D9; border-radius: 5px; background: #F6F8FA; color: #1F2328; }
QPushButton:hover { background: #E9EEF3; }
QPushButton:disabled { color: #8C959F; background: #F6F8FA; }
QPushButton#runBtn { background: #0969DA; color: #FFFFFF; border-color: #0969DA; font-weight: 600; }
QPushButton#runBtn:hover { background: #0550AE; }
QPushButton#runBtn:disabled { background: #9CC4EE; border-color: #9CC4EE; color: #FFFFFF; }
QPushButton#stopBtn { color: #B42318; }
QPushButton#nwSmallBtn { padding: 2px 8px; font-size: 12px; }
QLineEdit, QComboBox, QSpinBox, QTableView, QTreeWidget, QTableWidget, QTextBrowser, QTextEdit {
    background: #FFFFFF; color: #1F2328; border: 1px solid #D0D7DE; border-radius: 4px;
    selection-background-color: #B6D7FF; selection-color: #1F2328;
}
QHeaderView::section { background: #F6F8FA; color: #57606A; padding: 4px 6px; border: none; border-right: 1px solid #D0D7DE; border-bottom: 1px solid #D0D7DE; }
QTableView { alternate-background-color: #FAFBFC; }
QTreeWidget { alternate-background-color: #FAFBFC; }
QTabWidget::pane { border: 1px solid #D0D7DE; border-radius: 4px; }
QTabBar::tab { padding: 4px 10px; color: #57606A; background: #F6F8FA; }
QTabBar::tab:selected { color: #1F2328; background: #FFFFFF; font-weight: 600; }
QComboBox::drop-down { border: none; background: #FFFFFF; }
QComboBox QAbstractItemView { background: #FFFFFF; color: #1F2328; selection-background-color: #B6D7FF; selection-color: #1F2328; }
QTableView QTableCornerButton::section { background: #F6F8FA; border: none; }
QProgressBar { border: 1px solid #D0D7DE; border-radius: 4px; text-align: center; background: #F6F8FA; color: #1F2328; height: 16px; }
QProgressBar::chunk { background: #0969DA; border-radius: 3px; }
"""
    _dark_qss = """
#nwLocalTestRoot { background: #1E1F22; color: #E6EDF3; }
#nwTitle { font-size: 15px; font-weight: 700; color: #E6EDF3; }
#nwSubtitle, #nwMuted { color: #A0A8B0; }
#nwDetailTitle { font-weight: 600; color: #E6EDF3; }
QPushButton { padding: 4px 10px; border: 1px solid #3A3F45; border-radius: 5px; background: #2A2D31; color: #E6EDF3; }
QPushButton:hover { background: #34383D; }
QPushButton:disabled { color: #6E7781; background: #26282C; }
QPushButton#runBtn { background: #2F81F7; color: #FFFFFF; border-color: #2F81F7; font-weight: 600; }
QPushButton#runBtn:hover { background: #388BFD; }
QPushButton#runBtn:disabled { background: #264F78; border-color: #264F78; color: #B8C7D9; }
QPushButton#stopBtn { color: #FF7B72; }
QPushButton#nwSmallBtn { padding: 2px 8px; font-size: 12px; }
QLineEdit, QComboBox, QSpinBox, QTableView, QTreeWidget, QTableWidget, QTextBrowser, QTextEdit {
    background: #26282C; color: #E6EDF3; border: 1px solid #3A3F45; border-radius: 4px;
    selection-background-color: #264F78; selection-color: #FFFFFF;
}
QHeaderView::section { background: #2A2D31; color: #A0A8B0; padding: 4px 6px; border: none; border-right: 1px solid #3A3F45; border-bottom: 1px solid #3A3F45; }
QTableView { alternate-background-color: #232529; }
QTreeWidget { alternate-background-color: #232529; }
QTabWidget::pane { border: 1px solid #3A3F45; border-radius: 4px; }
QTabBar::tab { padding: 4px 10px; color: #A0A8B0; background: #2A2D31; }
QTabBar::tab:selected { color: #E6EDF3; background: #3A3F45; font-weight: 600; }
QComboBox::drop-down { border: none; background: #2A2D31; }
QComboBox QAbstractItemView { background: #26282C; color: #E6EDF3; selection-background-color: #264F78; selection-color: #FFFFFF; }
QTableView QTableCornerButton::section { background: #2A2D31; border: none; }
QProgressBar { border: 1px solid #3A3F45; border-radius: 4px; text-align: center; background: #2A2D31; color: #E6EDF3; height: 16px; }
QProgressBar::chunk { background: #2F81F7; border-radius: 3px; }
"""

    def restyle_for_theme(self, dark: bool) -> None:
        self._dark = bool(dark)
        self.setStyleSheet(self._dark_qss if self._dark else self._light_qss)
        try:
            self._model.set_dark(self._dark)
        except Exception:  # noqa: BLE001
            pass
        self._refresh_conn_style()
        self._refresh_assertions_view()
        self._refresh_evidence_view()
        case = self._current_case()
        if case is not None:
            self.info_view.setHtml(self._case_info_html(case))

    def cleanup(self) -> None:
        """关闭/销毁前的收尾：停运行、停定时器、断串口信号、落盘；幂等且不关共享串口。"""

        if self._cleaned:
            return
        self._cleaned = True
        try:
            if self._testing:
                self.stop_run("页面清理")
        except Exception:  # noqa: BLE001
            pass
        try:
            self._tick_timer.stop()
        except Exception:  # noqa: BLE001
            pass
        self._disconnect_worker()
        self._serial_worker = None
        self._connected = False
        if self._dirty_config:
            try:
                self._persist_config()
            except Exception:  # noqa: BLE001
                pass
        self._rx_buffer.clear()

    # 供主窗口协议切换/隐藏页调用（不销毁页，只停运行）
    def on_protocol_hidden(self) -> None:
        if self._testing:
            self.stop_run("切换协议")
