"""测试方案Widget

提供测试方案管理页面：
- 帧列表管理（增删改、上下移动）
- 支持从协议组帧页面添加帧
- 支持导出/导入帧列表（JSON）
- 顺序发送并匹配响应帧
- 匹配规则支持 HEX/ASCII 模式，XX 为通配符
- 支持逐行超时设置（默认 2000ms）
- 测试结果：通过 / 失败 / 超时
"""

import json
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QObject, QRect, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDesktopServices,
    QFont,
    QKeySequence,
    QShortcut,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app_paths import data_path
from collapsible_section import CollapsibleSection
from gui_utils import (
    ZoomableTableWidget,
    set_btn,
    set_btn_icon,
)

import verdict_engine as vengine
from python_script_engine import PY_TEMPLATES, PythonScriptEngine
from test_plan_flow_dialogs import FlowControlDialog
from test_plan_flow_view import StepPalette, StepFlowView

try:
    from lua_script_engine import LUA_TEMPLATES, LuaScriptEngine

    LUA_AVAILABLE = True
except ImportError:
    LUA_AVAILABLE = False
    LUA_TEMPLATES: dict = {}

# 自动持久化文件路径
TEST_PLAN_PATH = data_path("test_plan.json")

#: 匹配模式（下拉框选项，同时作为持久化值；旧方案里的 "HEX"/"ASCII" 原义保留）。
#: - ``HEX``      整帧等长逐字节比对，``XX`` 为通配符（不判断该字节）；
#: - ``HEX包含``  只要响应报文里**包含**该规则子串就算通过（``XX`` 仍可作通配，
#:                即「滑动窗口 + 通配」），规则通常比整帧短；
#: - ``ASCII``    按可见字符等长比对。
#: 用户口径（2026-12-14）：现场应答常带前后缀/长度不固定，只需「包含规则子串」即判通过。
MATCH_MODES = ["HEX", "HEX包含", "ASCII"]

#: 表格 12 列的默认列宽（列宽/行高自适应的**唯一来源**）。
#: 自适应只会在此基础上**加宽**，不会缩到比默认更窄（避免用户习惯被改坏）。
_DEFAULT_COL_WIDTHS = (40, 120, 180, 60, 50, 60, 70, 180, 60, 60, 70, 180)

_HEADER_PAD_H = 24      # QHeaderView::section padding(4px 8px) + 边框/余量
_CELL_PAD_H = 8         # 单元格左右留白
_CELL_PAD_V = 6         # 单元格上下留白（QTableWidget::item padding 4px + 余量）
_ROW_HEIGHT_FLOOR = 30  # 行高下限（不低于历史默认 30px）

#: 方案级默认：整表轮次 / 轮间间隔（ms）
ROUND_COUNT_DEFAULT = 1
ROUND_GAP_MS_DEFAULT = 0
ROUND_COUNT_RANGE = (1, 9999)
ROUND_GAP_RANGE_MS = (0, 600000)
REPEAT_COUNT_RANGE = (1, 999)

#: 流程控制节点类型（空字符串 = 普通测试步骤）
FLOW_TYPES = ("condition", "loop")
#: 每轮内控制节点跳转次数上限（防条件分支/循环配置错误导致死循环）
FLOW_MAX_TRANSITIONS = 2000
#: 循环次数 / 条件循环最大迭代次数范围
LOOP_COUNT_RANGE = (1, 999)
LOOP_MAX_RANGE = (1, 9999)
#: 分支跳转特殊目标
FLOW_TARGET_END = "__end__"

#: 轮次明细保留上限（超出丢最旧的，防长跑吃内存）
RUN_HISTORY_LIMIT = 20000
#: 轮次统计表列宽（表头文字自适应只加宽）
_ROUND_COL_WIDTHS = (60, 90, 70, 60, 60, 60, 200)

#: 测试项字段默认值（旧方案文件缺字段时按此回填）
_ITEM_DEFAULTS: dict[str, Any] = {
    "name": "未命名",
    "frame_hex": "",
    "match_rule": "",
    "match_mode": "HEX",
    "timeout_ms": 2000,
    "send_enabled": True,
    "match_enabled": True,
    "response_frame": "",
    "persistent": False,
    "is_lua_script": False,
    "script": "",
    "repeat_count": 1,
    "verdict": None,
    # 脚本类型（"" / "lua" / "python"；旧 is_lua_script 兼容回填）
    "script_kind": "",
    # 稳定步骤 ID（分支/循环目标按它绑定，拖拽重排不会错位）
    "step_id": "",
    # 流程控制节点："" 普通步骤 / "condition" 条件分支 / "loop" 循环跳转
    "flow_type": "",
    "cond_mode": "result",       # result = 上一步结果 / parse = 应答报文解析字段
    "cond_result": "pass",       # pass / fail / 通过 / 失败 / 超时 / 忽略 / 延时到
    "condition": None,           # 与 verdict 同构：{"logic","conditions"}
    "true_target": "",           # "" = 下一步 / "__end__" = 结束本轮 / 否则 step_id
    "false_target": "",
    "loop_mode": "count",        # count = 固定次数 / condition = 条件满足时继续
    "loop_count": 2,             # 固定次数循环：总共执行次数
    "loop_start": "",            # 循环跳回目标 step_id
    "loop_max": 10,              # 条件循环最大迭代次数（防死循环）
    # 流程图画布位置（None = 按当前布局自动规律排列；拖拽后写入固定坐标）
    "flow_x": None,
    "flow_y": None,
}

#: 落盘/导出保留的字段（运行态字段不写盘）
_EXPORT_KEYS = tuple(_ITEM_DEFAULTS.keys())


def _clamp_int(value: Any, low: int, high: int, default: int) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, num))


def coerce_repeat_count(value: Any) -> int:
    """条目重复次数：1~999（坏值回落 1）。"""
    return _clamp_int(value, REPEAT_COUNT_RANGE[0], REPEAT_COUNT_RANGE[1], 1)


def new_step_id() -> str:
    """生成步骤稳定 ID（分支/循环目标绑定用）。"""
    return uuid.uuid4().hex[:10]


def _coerce_optional_float(value: Any) -> float | None:
    """可选坐标值：None / 非数值 → None。"""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def coerce_item(entry: Any) -> dict:
    """旧/新方案条目 → 完整测试项（**唯一实现**：加载 / 导入 / 添加都走它）。"""
    entry = entry if isinstance(entry, dict) else {}
    item = dict(_ITEM_DEFAULTS)
    flow_type = str(entry.get("flow_type") or "")
    if flow_type not in FLOW_TYPES:
        flow_type = ""
    cond_mode = str(entry.get("cond_mode") or "result")
    if cond_mode not in ("result", "parse"):
        cond_mode = "result"
    loop_mode = str(entry.get("loop_mode") or "count")
    if loop_mode not in ("count", "condition"):
        loop_mode = "count"
    item.update(
        {
            "name": str(entry.get("name") or _ITEM_DEFAULTS["name"]),
            "frame_hex": str(entry.get("frame_hex") or ""),
            "match_rule": str(entry.get("match_rule") or entry.get("frame_hex") or ""),
            "match_mode": str(entry.get("match_mode") or "HEX"),
            "timeout_ms": _clamp_int(entry.get("timeout_ms"), 100, 600000, 2000),
            "send_enabled": bool(entry.get("send_enabled", True)),
            "match_enabled": bool(entry.get("match_enabled", True)),
            "response_frame": str(entry.get("response_frame") or ""),
            "persistent": bool(entry.get("persistent", False)),
            "script_kind": str(
                entry.get("script_kind") or ("lua" if entry.get("is_lua_script") else "")
            ),
            "is_lua_script": (
                entry.get("script_kind") or ("lua" if entry.get("is_lua_script") else "")
            ) == "lua",
            "script": str(entry.get("script") or ""),
            "repeat_count": coerce_repeat_count(entry.get("repeat_count")),
            "verdict": vengine.normalize_verdict(entry.get("verdict")),
            "step_id": str(entry.get("step_id") or new_step_id()),
            "flow_type": flow_type,
            "cond_mode": cond_mode,
            "cond_result": str(entry.get("cond_result") or "pass"),
            "condition": vengine.normalize_verdict(entry.get("condition")),
            "true_target": str(entry.get("true_target") or ""),
            "false_target": str(entry.get("false_target") or ""),
            "loop_mode": loop_mode,
            "loop_count": _clamp_int(
                entry.get("loop_count"), LOOP_COUNT_RANGE[0], LOOP_COUNT_RANGE[1], 2
            ),
            "loop_start": str(entry.get("loop_start") or ""),
            "loop_max": _clamp_int(
                entry.get("loop_max"), LOOP_MAX_RANGE[0], LOOP_MAX_RANGE[1], 10
            ),
            "flow_x": _coerce_optional_float(entry.get("flow_x")),
            "flow_y": _coerce_optional_float(entry.get("flow_y")),
            # 运行态（不落盘）
            "match_count": _clamp_int(entry.get("match_count"), 0, 10**9, 0),
            "test_result": "未测",
            "status": "待测",
        }
    )
    return item


def item_to_dict(item: dict) -> dict:
    """测试项 → 落盘/导出字典（运行态字段不写盘）。"""
    coerced = coerce_item(item)
    data = {key: coerced.get(key, _ITEM_DEFAULTS[key]) for key in _EXPORT_KEYS}
    data["repeat_count"] = coerce_repeat_count(data.get("repeat_count"))
    data["verdict"] = vengine.normalize_verdict(data.get("verdict"))
    data["condition"] = vengine.normalize_verdict(data.get("condition"))
    return data


def plan_to_payload(items: Any, round_count: Any, round_gap_ms: Any) -> dict:
    """方案 → v2 落盘结构（`templates/test_templates.py` 按 dict.items 读取）。"""
    return {
        "version": 2,
        "round_count": _clamp_int(
            round_count, ROUND_COUNT_RANGE[0], ROUND_COUNT_RANGE[1], ROUND_COUNT_DEFAULT
        ),
        "round_gap_ms": _clamp_int(
            round_gap_ms, ROUND_GAP_RANGE_MS[0], ROUND_GAP_RANGE_MS[1], ROUND_GAP_MS_DEFAULT
        ),
        "items": [item_to_dict(item) for item in items or []],
    }


def plan_from_payload(data: Any) -> tuple[list[dict], dict]:
    """v2 dict 或旧 list → (items, settings)；坏结构回落空方案。"""
    settings = {
        "round_count": ROUND_COUNT_DEFAULT,
        "round_gap_ms": ROUND_GAP_MS_DEFAULT,
    }
    if isinstance(data, list):
        return [coerce_item(entry) for entry in data if isinstance(entry, dict)], settings
    if isinstance(data, dict):
        settings = {
            "round_count": _clamp_int(
                data.get("round_count"),
                ROUND_COUNT_RANGE[0], ROUND_COUNT_RANGE[1], ROUND_COUNT_DEFAULT,
            ),
            "round_gap_ms": _clamp_int(
                data.get("round_gap_ms"),
                ROUND_GAP_RANGE_MS[0], ROUND_GAP_RANGE_MS[1], ROUND_GAP_MS_DEFAULT,
            ),
        }
        raw = data.get("items")
        items = (
            [coerce_item(entry) for entry in raw if isinstance(entry, dict)]
            if isinstance(raw, list)
            else []
        )
        return items, settings
    return [], settings


# ------------------------------------------------------------------------------
# 用例级数据模型（一个测试方案 = 多个测试用例，每个用例 = 一组有序步骤）
# ------------------------------------------------------------------------------
def new_case_id() -> str:
    """生成用例唯一 ID。"""
    return uuid.uuid4().hex[:12]


def coerce_case(entry: Any) -> dict:
    """旧/新用例 → 完整用例字典（步骤沿用 coerce_item，保证字段一致）。"""
    entry = entry if isinstance(entry, dict) else {}
    raw_steps = entry.get("steps")
    if not isinstance(raw_steps, list):
        raw_steps = entry.get("items") if isinstance(entry.get("items"), list) else []
    return {
        "id": str(entry.get("id") or new_case_id()),
        "name": str(entry.get("name") or "未命名用例"),
        "description": str(entry.get("description") or ""),
        "steps": [coerce_item(x) for x in raw_steps if isinstance(x, dict)],
        "round_count": _clamp_int(
            entry.get("round_count"), ROUND_COUNT_RANGE[0], ROUND_COUNT_RANGE[1],
            ROUND_COUNT_DEFAULT,
        ),
        "round_gap_ms": _clamp_int(
            entry.get("round_gap_ms"), ROUND_GAP_RANGE_MS[0], ROUND_GAP_RANGE_MS[1],
            ROUND_GAP_MS_DEFAULT,
        ),
        "enabled": bool(entry.get("enabled", True)),
        "updated_at": str(entry.get("updated_at") or ""),
    }


def case_to_dict(case: dict) -> dict:
    """用例 → 落盘字典。"""
    return {
        "id": str(case.get("id") or new_case_id()),
        "name": str(case.get("name") or "未命名用例"),
        "description": str(case.get("description") or ""),
        "steps": [item_to_dict(step) for step in case.get("steps", [])],
        "round_count": _clamp_int(
            case.get("round_count"), ROUND_COUNT_RANGE[0], ROUND_COUNT_RANGE[1],
            ROUND_COUNT_DEFAULT,
        ),
        "round_gap_ms": _clamp_int(
            case.get("round_gap_ms"), ROUND_GAP_RANGE_MS[0], ROUND_GAP_RANGE_MS[1],
            ROUND_GAP_MS_DEFAULT,
        ),
        "enabled": bool(case.get("enabled", True)),
        "updated_at": str(case.get("updated_at") or ""),
    }


def cases_to_payload(cases: Any, active_case_id: Any) -> dict:
    """多用例方案 → 落盘结构。

    顶层继续保留 v2 的 `version/round_count/round_gap_ms/items`（= 当前用例），
    兼容 templates/test_templates.py 与旧版读取；新增 `cases` 与 `active_case`。
    """
    case_list = [c for c in (cases or []) if isinstance(c, dict)]
    active = None
    for c in case_list:
        if str(c.get("id")) == str(active_case_id):
            active = c
            break
    if active is None and case_list:
        active = case_list[0]
    if active is None:
        active = coerce_case({"name": "默认测试用例"})
        case_list = [active]
    payload = plan_to_payload(
        active.get("steps", []),
        active.get("round_count", ROUND_COUNT_DEFAULT),
        active.get("round_gap_ms", ROUND_GAP_MS_DEFAULT),
    )
    payload["cases"] = [case_to_dict(c) for c in case_list]
    payload["active_case"] = str(active.get("id") or "")
    return payload


def cases_from_payload(data: Any) -> tuple[list[dict], str]:
    """落盘数据 → (cases, active_case_id)。

    - 新格式（含 `cases` 列表）：按用例加载；
    - 旧格式（v2 dict / 旧数组）：包装为单个「默认测试用例」。
    """
    if isinstance(data, dict) and isinstance(data.get("cases"), list) and data["cases"]:
        cases = [coerce_case(c) for c in data["cases"] if isinstance(c, dict)]
        if cases:
            active = str(data.get("active_case") or "")
            if not any(c["id"] == active for c in cases):
                active = cases[0]["id"]
            return cases, active
    items, settings = plan_from_payload(data)
    case = coerce_case({
        "name": "默认测试用例",
        "steps": items,
        "round_count": settings["round_count"],
        "round_gap_ms": settings["round_gap_ms"],
    })
    return [case], case["id"]


# ------------------------------------------------------------------------------
# 轻量 Vim 模式处理器（QPlainTextEdit Vim 键绑定）
# ------------------------------------------------------------------------------
class VimHandler(QObject):
    """轻量 Vim 模式处理器

    支持模式:
      - INSERT: 正常输入（默认）
      - NORMAL: Vim 命令模式
      - VISUAL: 可视化选择模式

    NORMAL 模式快捷键:
      h/j/k/l  左/下/上/右
      w/b      下一个单词/上一个单词
      0/$      行首/行尾
      gg/G     文首/文末
      i/a/I/A  进入插入模式
      o/O      下方/上方新建行
      dd       删除当前行
      yy       复制当前行
      p/P      粘贴到下方/上方
      u        撤销
      Ctrl+r   重做
      x        删除字符
      :w       保存（发信号）
      :q       退出（发信号）
    """

    mode_changed = Signal(str)  # 模式变化信号
    command = Signal(str)  # 命令信号（如 :w, :q）

    def __init__(self, editor: QPlainTextEdit, parent=None):
        super().__init__(parent)
        self._editor = editor
        self._mode = "INSERT"  # 默认插入模式
        self._pending = ""  # 待处理按键序列（如 dd, gg）
        self._yank_buffer = ""  # 复制缓冲区
        self._command_buffer = ""  # :命令缓冲区
        self._in_command_line = False  # 是否正在输入 : 命令
        editor.installEventFilter(self)
        self._update_cursor_style()

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str):
        if mode != self._mode:
            self._mode = mode
            self._pending = ""
            self._in_command_line = False
            self._command_buffer = ""
            self._update_cursor_style()
            self.mode_changed.emit(mode)

    def _update_cursor_style(self):
        """根据模式更新光标样式"""
        base = (
            "background-color: #1E1E1E; color: #D4D4D4; "
            "border-radius: 3px; selection-background-color: #264F78;"
        )
        if self._mode == "INSERT":
            self._editor.setCursorWidth(2)
            self._editor.setStyleSheet(
                f"QPlainTextEdit {{ {base} border: 1px solid #555; }}"
            )
        elif self._mode == "NORMAL":
            self._editor.setCursorWidth(8)
            self._editor.setStyleSheet(
                f"QPlainTextEdit {{ {base} border: 2px solid #4FC3F7; }}"
            )
        elif self._mode == "VISUAL":
            self._editor.setCursorWidth(2)
            self._editor.setStyleSheet(
                f"QPlainTextEdit {{ {base} border: 2px solid #FFB74D; }}"
            )

    def eventFilter(self, obj, event):
        """事件过滤器，拦截键盘事件"""
        from PySide6.QtCore import QEvent

        if obj != self._editor:
            return False

        if event.type() == QEvent.Type.KeyPress:
            key_event = event
            return self._handle_key_press(key_event)

        return False

    def _handle_key_press(self, event) -> bool:
        """处理按键事件，返回 True 表示已处理"""
        key = event.key()
        modifiers = event.modifiers()
        text = event.text()

        # ---- : 命令输入模式 ----
        if self._in_command_line:
            return self._handle_command_input(key, text)

        # ---- INSERT 模式 ----
        if self._mode == "INSERT":
            if key == Qt.Key.Key_Escape:
                self.set_mode("NORMAL")
                return True
            # Ctrl+[ 也退出到 NORMAL
            if (
                key == Qt.Key.Key_BracketLeft
                and modifiers & Qt.KeyboardModifier.ControlModifier
            ):
                self.set_mode("NORMAL")
                return True
            return False  # 其他按键正常输入

        # ---- VISUAL 模式 ----
        if self._mode == "VISUAL":
            return self._handle_visual_key(key, text)

        # ---- NORMAL 模式 ----
        return self._handle_normal_key(key, modifiers, text)

    def _handle_normal_key(self, key, modifiers, text: str) -> bool:
        """处理 NORMAL 模式按键"""
        cursor = self._editor.textCursor()

        # Ctrl 快捷键
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            if key == Qt.Key.Key_R:
                self._editor.redo()
                return True
            if key == Qt.Key.Key_C:
                # Ctrl+C 退出到 NORMAL（不复制）
                self.set_mode("NORMAL")
                return True
            return False

        # 待处理序列（dd, gg 等）
        if self._pending:
            pending = self._pending + text
            self._pending = ""
            if pending == "dd":
                cursor.select(QTextCursor.SelectionType.LineUnderCursor)
                self._yank_buffer = cursor.selectedText().replace("\u2029", "\n")
                cursor.removeSelectedText()
                cursor.deleteChar()  # 删除换行符
                self._editor.setTextCursor(cursor)
                return True
            elif pending == "yy":
                cursor.select(QTextCursor.SelectionType.LineUnderCursor)
                self._yank_buffer = cursor.selectedText().replace("\u2029", "\n")
                cursor.clearSelection()
                self._editor.setTextCursor(cursor)
                return True
            # 未识别的双键序列，忽略
            return True

        # 单键命令
        if text == "h":
            cursor.movePosition(QTextCursor.MoveOperation.Left)
            self._editor.setTextCursor(cursor)
            return True
        elif text == "j":
            cursor.movePosition(QTextCursor.MoveOperation.Down)
            self._editor.setTextCursor(cursor)
            return True
        elif text == "k":
            cursor.movePosition(QTextCursor.MoveOperation.Up)
            self._editor.setTextCursor(cursor)
            return True
        elif text == "l":
            cursor.movePosition(QTextCursor.MoveOperation.Right)
            self._editor.setTextCursor(cursor)
            return True
        elif text == "w":
            cursor.movePosition(QTextCursor.MoveOperation.NextWord)
            self._editor.setTextCursor(cursor)
            return True
        elif text == "b":
            cursor.movePosition(QTextCursor.MoveOperation.PreviousWord)
            self._editor.setTextCursor(cursor)
            return True
        elif text == "0":
            cursor.movePosition(QTextCursor.MoveOperation.StartOfLine)
            self._editor.setTextCursor(cursor)
            return True
        elif text == "$":
            cursor.movePosition(QTextCursor.MoveOperation.EndOfLine)
            self._editor.setTextCursor(cursor)
            return True
        elif text == "G":
            cursor.movePosition(QTextCursor.MoveOperation.End)
            self._editor.setTextCursor(cursor)
            return True
        elif text == "g":
            self._pending = "g"
            return True
        elif text == "i":
            self.set_mode("INSERT")
            return True
        elif text == "a":
            cursor.movePosition(QTextCursor.MoveOperation.Right)
            self._editor.setTextCursor(cursor)
            self.set_mode("INSERT")
            return True
        elif text == "I":
            cursor.movePosition(QTextCursor.MoveOperation.StartOfLine)
            self._editor.setTextCursor(cursor)
            self.set_mode("INSERT")
            return True
        elif text == "A":
            cursor.movePosition(QTextCursor.MoveOperation.EndOfLine)
            self._editor.setTextCursor(cursor)
            self.set_mode("INSERT")
            return True
        elif text == "o":
            cursor.movePosition(QTextCursor.MoveOperation.EndOfLine)
            cursor.insertText("\n")
            self._editor.setTextCursor(cursor)
            self.set_mode("INSERT")
            return True
        elif text == "O":
            cursor.movePosition(QTextCursor.MoveOperation.StartOfLine)
            cursor.insertText("\n")
            cursor.movePosition(QTextCursor.MoveOperation.Up)
            self._editor.setTextCursor(cursor)
            self.set_mode("INSERT")
            return True
        elif text == "d":
            self._pending = "d"
            return True
        elif text == "y":
            self._pending = "y"
            return True
        elif text == "p":
            if self._yank_buffer:
                cursor.movePosition(QTextCursor.MoveOperation.EndOfLine)
                cursor.insertText("\n" + self._yank_buffer.rstrip("\n"))
                self._editor.setTextCursor(cursor)
            return True
        elif text == "P":
            if self._yank_buffer:
                cursor.movePosition(QTextCursor.MoveOperation.StartOfLine)
                cursor.insertText(self._yank_buffer.rstrip("\n") + "\n")
                self._editor.setTextCursor(cursor)
            return True
        elif text == "x":
            cursor.deleteChar()
            self._editor.setTextCursor(cursor)
            return True
        elif text == "u":
            self._editor.undo()
            return True
        elif text == "v":
            self.set_mode("VISUAL")
            return True
        elif text == "V":
            cursor.select(QTextCursor.SelectionType.LineUnderCursor)
            self._editor.setTextCursor(cursor)
            self.set_mode("VISUAL")
            return True
        elif text == ":":
            self._in_command_line = True
            self._command_buffer = ""
            self.mode_changed.emit(":")
            return True
        elif text == "/":
            # 简单搜索：暂不实现，避免复杂化
            return True

        # 数字前缀（如 3j, 5l）
        if text.isdigit() and text != "0":
            # 暂不实现数字重复，忽略
            return True

        return True  # NORMAL 模式下吞掉所有按键

    def _handle_visual_key(self, key, text: str) -> bool:
        """处理 VISUAL 模式按键"""
        cursor = self._editor.textCursor()

        if key == Qt.Key.Key_Escape:
            cursor.clearSelection()
            self._editor.setTextCursor(cursor)
            self.set_mode("NORMAL")
            return True

        if text == "h":
            cursor.movePosition(
                QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor
            )
            self._editor.setTextCursor(cursor)
            return True
        elif text == "j":
            cursor.movePosition(
                QTextCursor.MoveOperation.Down, QTextCursor.MoveMode.KeepAnchor
            )
            self._editor.setTextCursor(cursor)
            return True
        elif text == "k":
            cursor.movePosition(
                QTextCursor.MoveOperation.Up, QTextCursor.MoveMode.KeepAnchor
            )
            self._editor.setTextCursor(cursor)
            return True
        elif text == "l":
            cursor.movePosition(
                QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor
            )
            self._editor.setTextCursor(cursor)
            return True
        elif text == "w":
            cursor.movePosition(
                QTextCursor.MoveOperation.NextWord, QTextCursor.MoveMode.KeepAnchor
            )
            self._editor.setTextCursor(cursor)
            return True
        elif text == "b":
            cursor.movePosition(
                QTextCursor.MoveOperation.PreviousWord, QTextCursor.MoveMode.KeepAnchor
            )
            self._editor.setTextCursor(cursor)
            return True
        elif text == "y":
            self._yank_buffer = cursor.selectedText().replace("\u2029", "\n")
            cursor.clearSelection()
            self._editor.setTextCursor(cursor)
            self.set_mode("NORMAL")
            return True
        elif text == "d" or text == "x":
            self._yank_buffer = cursor.selectedText().replace("\u2029", "\n")
            cursor.removeSelectedText()
            self._editor.setTextCursor(cursor)
            self.set_mode("NORMAL")
            return True
        elif text == ">":
            # 缩进
            selected = cursor.selectedText().replace("\u2029", "\n")
            indented = "  " + selected.replace("\n", "\n  ")
            cursor.insertText(indented)
            self.set_mode("NORMAL")
            return True
        elif text == "<":
            # 反缩进
            selected = cursor.selectedText().replace("\u2029", "\n")
            dedented = "\n".join(
                line[2:] if line.startswith("  ") else line
                for line in selected.split("\n")
            )
            cursor.insertText(dedented)
            self.set_mode("NORMAL")
            return True

        return True  # 吞掉其他按键

    def _handle_command_input(self, key, text: str) -> bool:
        """处理 : 命令输入"""
        if key == Qt.Key.Key_Escape:
            self._in_command_line = False
            self._command_buffer = ""
            self.mode_changed.emit(self._mode)
            return True
        elif key == Qt.Key.Key_Return or key == Qt.Key.Key_Enter:
            cmd = self._command_buffer.strip()
            self._in_command_line = False
            self._command_buffer = ""
            if cmd in ("w", "write"):
                self.command.emit("w")
            elif cmd in ("q", "quit"):
                self.command.emit("q")
            elif cmd in ("wq", "x"):
                self.command.emit("wq")
            self.mode_changed.emit(self._mode)
            return True
        elif key == Qt.Key.Key_Backspace:
            if self._command_buffer:
                self._command_buffer = self._command_buffer[:-1]
                self.mode_changed.emit(":" + self._command_buffer)
            else:
                self._in_command_line = False
                self.mode_changed.emit(self._mode)
            return True
        elif text and text.isprintable():
            self._command_buffer += text
            self.mode_changed.emit(":" + self._command_buffer)
            return True
        return True


# ------------------------------------------------------------------------------
# 响应帧动态处理引擎（时间填充 / 校验自动计算）
# ------------------------------------------------------------------------------
# 标记语法：【...】
#   时间：【"time",字节数,格式,"big|little"】  例：【"time",6,Y-M-D-h-m-s,"big"】
#   校验：【"CS",占用字节数,起始:结束】        例：【"CS",1,2:-2】
#   CRC：【"CRC16",占用字节数,起始:结束】     例：【"CRC16",2,3:-3】
# ------------------------------------------------------------------------------

# CRC16-CCITT 查表（与 plc_rf_parser.py 一致）
_CRC16_TABLE = [
    0x0000,
    0x1189,
    0x2312,
    0x329B,
    0x4624,
    0x57AD,
    0x6536,
    0x74BF,
    0x8C48,
    0x9DC1,
    0xAF5A,
    0xBED3,
    0xCA6C,
    0xDBE5,
    0xE97E,
    0xF8F7,
    0x1081,
    0x0108,
    0x3393,
    0x221A,
    0x56A5,
    0x472C,
    0x75B7,
    0x643E,
    0x9CC9,
    0x8D40,
    0xBFDB,
    0xAE52,
    0xDAED,
    0xCB64,
    0xF9FF,
    0xE876,
    0x2102,
    0x308B,
    0x0210,
    0x1399,
    0x6726,
    0x76AF,
    0x4434,
    0x55BD,
    0xAD4A,
    0xBCC3,
    0x8E58,
    0x9FD1,
    0xEB6E,
    0xFAE7,
    0xC87C,
    0xD9F5,
    0x3183,
    0x200A,
    0x1291,
    0x0318,
    0x77A7,
    0x662E,
    0x54B5,
    0x453C,
    0xBDCB,
    0xAC42,
    0x9ED9,
    0x8F50,
    0xFBEF,
    0xEA66,
    0xD8FD,
    0xC974,
    0x4204,
    0x538D,
    0x6116,
    0x709F,
    0x0420,
    0x15A9,
    0x2732,
    0x36BB,
    0xCE4C,
    0xDFC5,
    0xED5E,
    0xFCD7,
    0x8868,
    0x99E1,
    0xAB7A,
    0xBAF3,
    0x5285,
    0x430C,
    0x7197,
    0x601E,
    0x14A1,
    0x0528,
    0x37B3,
    0x263A,
    0xDECD,
    0xCF44,
    0xFDDF,
    0xEC56,
    0x98E9,
    0x8960,
    0xBBFB,
    0xAA72,
    0x6306,
    0x728F,
    0x4014,
    0x519D,
    0x2522,
    0x34AB,
    0x0630,
    0x17B9,
    0xEF4E,
    0xFEC7,
    0xCC5C,
    0xDDD5,
    0xA96A,
    0xB8E3,
    0x8A78,
    0x9BF1,
    0x7387,
    0x620E,
    0x5095,
    0x411C,
    0x35A3,
    0x242A,
    0x16B1,
    0x0738,
    0xFFCF,
    0xEE46,
    0xDCDD,
    0xCD54,
    0xB9EB,
    0xA862,
    0x9AF9,
    0x8B70,
    0x8408,
    0x9581,
    0xA71A,
    0xB693,
    0xC22C,
    0xD3A5,
    0xE13E,
    0xF0B7,
    0x0840,
    0x19C9,
    0x2B52,
    0x3ADB,
    0x4E64,
    0x5FED,
    0x6D76,
    0x7CFF,
    0x9489,
    0x8500,
    0xB79B,
    0xA612,
    0xD2AD,
    0xC324,
    0xF1BF,
    0xE036,
    0x18C1,
    0x0948,
    0x3BD3,
    0x2A5A,
    0x5EE5,
    0x4F6C,
    0x7DF7,
    0x6C7E,
    0xA50A,
    0xB483,
    0x8618,
    0x9791,
    0xE32E,
    0xF2A7,
    0xC03C,
    0xD1B5,
    0x2942,
    0x38CB,
    0x0A50,
    0x1BD9,
    0x6F66,
    0x7EEF,
    0x4C74,
    0x5DFD,
    0xB58B,
    0xA402,
    0x9699,
    0x8710,
    0xF3AF,
    0xE226,
    0xD0BD,
    0xC134,
    0x39C3,
    0x284A,
    0x1AD1,
    0x0B58,
    0x7FE7,
    0x6E6E,
    0x5CF5,
    0x4D7C,
    0xC60C,
    0xD785,
    0xE51E,
    0xF497,
    0x8028,
    0x91A1,
    0xA33A,
    0xB2B3,
    0x4A44,
    0x5BCD,
    0x6956,
    0x78DF,
    0x0C60,
    0x1DE9,
    0x2F72,
    0x3EFB,
    0xD68D,
    0xC704,
    0xF59F,
    0xE416,
    0x90A9,
    0x8120,
    0xB3BB,
    0xA232,
    0x5AC5,
    0x4B4C,
    0x79D7,
    0x685E,
    0x1CE1,
    0x0D68,
    0x3FF3,
    0x2E7A,
    0xE70E,
    0xF687,
    0xC41C,
    0xD595,
    0xA12A,
    0xB0A3,
    0x8238,
    0x93B1,
    0x6B46,
    0x7ACF,
    0x4854,
    0x59DD,
    0x2D62,
    0x3CEB,
    0x0E70,
    0x1FF9,
    0xF78F,
    0xE606,
    0xD49D,
    0xC514,
    0xB1AB,
    0xA022,
    0x92B9,
    0x8330,
    0x7BC7,
    0x6A4E,
    0x58D5,
    0x495C,
    0x3DE3,
    0x2C6A,
    0x1EF1,
    0x0F78,
]


def _calc_crc16(data: bytes) -> int:
    """CRC16-CCITT (0xFFFF初始, 0xFFFF最终异或)"""
    fcs = 0xFFFF
    for byte in data:
        fcs = ((fcs >> 8) ^ _CRC16_TABLE[(fcs ^ byte) & 0xFF]) & 0xFFFF
    return fcs ^ 0xFFFF


def _split_bracket_params(content: str) -> list[str]:
    """按逗号分割标记参数，支持引号包裹"""
    parts: list[str] = []
    current = ""
    in_quote = False
    quote_char = None
    for ch in content:
        if ch in ('"', "'"):
            if not in_quote:
                in_quote = True
                quote_char = ch
            elif quote_char == ch:
                in_quote = False
                quote_char = None
            else:
                current += ch
        elif ch == "," and not in_quote:
            parts.append(current.strip())
            current = ""
        else:
            current += ch
    if current.strip():
        parts.append(current.strip())
    return parts


def _parse_byte_range(range_str: str, total: int) -> tuple[int, int]:
    """解析字节范围（1-based索引，支持负数倒数）"""
    if ":" in range_str:
        start_str, end_str = range_str.split(":", 1)
        start = int(start_str) - 1 if start_str else 0
        end = int(end_str) if end_str else total
        if end < 0:
            end = total + end
    else:
        start = int(range_str) - 1
        end = total
    return max(0, start), min(total, end)


def _fill_time(params: list[str]) -> str:
    """填充系统时间（BCD码）"""
    byte_count = int(params[1])
    fmt = params[2].strip("\"'")
    endian = params[3].strip("\"'").lower() if len(params) > 3 else "big"

    now = datetime.now()
    mapping = {
        "Y": now.year % 100,
        "M": now.month,
        "D": now.day,
        "h": now.hour,
        "m": now.minute,
        "s": now.second,
    }

    parts = fmt.split("-")
    bcd_bytes = []
    for p in parts:
        val = mapping.get(p, 0)
        # 十进制直接映射为 BCD 字节：26 -> 0x26
        bcd_bytes.append(int(f"{val:02d}", 16))

    if endian == "little":
        bcd_bytes = bcd_bytes[::-1]

    result = "".join(f"{b:02X}" for b in bcd_bytes)
    # 如果生成的长度超过需求，截断；不足则补 00
    if len(result) // 2 > byte_count:
        result = result[: byte_count * 2]
    return result


def _calc_checksum(
    frame_hex: str, match_start: int, match_end: int, params: list[str]
) -> str:
    """计算校验并返回 HEX 字符串"""
    algo = params[0].strip("\"'")
    size = int(params[1])
    range_str = params[2].strip("\"'")

    # 将帧中所有 【】 标记（包括当前正在计算的）临时替换为等长占位符，
    # 保证总字节数正确，便于范围计算。
    placeholder_pattern = re.compile(r"【([^】]+)】")

    def _ph_repl(m: Any) -> str:
        p = _split_bracket_params(m.group(1))
        a = p[0].strip("\"'")
        if a in ("CS", "CRC16") or a == "time":
            s = int(p[1]) if len(p) > 1 else 0
        else:
            s = 0
        return "00" * s

    clean_hex = placeholder_pattern.sub(_ph_repl, frame_hex)
    clean_hex = clean_hex.replace(" ", "")

    try:
        data = bytes.fromhex(clean_hex)
    except ValueError:
        return "00" * size

    total = len(data)
    start, end = _parse_byte_range(range_str, total)
    calc_bytes = data[start:end]

    if algo == "CS":
        val = sum(calc_bytes) & 0xFF
        return f"{val:0{size * 2}X}"
    elif algo == "CRC16":
        val = _calc_crc16(calc_bytes)
        return f"{val:0{size * 2}X}"
    return "00" * size


def process_response_frame(frame_hex: str) -> str:
    """处理响应帧中的动态标记，返回可发送的纯 HEX 字符串（无空格）"""
    if not frame_hex:
        return ""

    # 1) 先替换所有时间标记
    time_pattern = re.compile(r"【([^】]+)】")

    def _repl_time(m: Any) -> str:
        content = m.group(1)
        params = _split_bracket_params(content)
        if params and params[0].strip("\"'") == "time":
            return _fill_time(params)
        return m.group(0)

    result = time_pattern.sub(_repl_time, frame_hex)

    # 2) 再替换所有校验标记（逐个，支持多标记互相独立）
    for _ in range(20):  # 安全上限
        m = time_pattern.search(result)
        if not m:
            break
        content = m.group(1)
        params = _split_bracket_params(content)
        algo = params[0].strip("\"'") if params else ""
        if algo in ("CS", "CRC16"):
            replacement = _calc_checksum(result, m.start(), m.end(), params)
            result = result[: m.start()] + replacement + result[m.end() :]
        else:
            # 未知标记直接移除
            result = result[: m.start()] + result[m.end() :]

    return result.replace(" ", "")


# ------------------------------------------------------------------------------
# Lua 语法高亮器
# ------------------------------------------------------------------------------
class LuaSyntaxHighlighter(QSyntaxHighlighter):
    """Lua 语法高亮器

    支持：关键字、内置函数、字符串、注释（单行/多行）、数字、运算符
    """

    # Lua 关键字
    LUA_KEYWORDS = (
        "and",
        "break",
        "do",
        "else",
        "elseif",
        "end",
        "false",
        "for",
        "function",
        "goto",
        "if",
        "in",
        "local",
        "nil",
        "not",
        "or",
        "repeat",
        "return",
        "then",
        "true",
        "until",
        "while",
    )

    # Lua 内置函数
    LUA_BUILTINS = (
        "print",
        "type",
        "tostring",
        "tonumber",
        "error",
        "pcall",
        "xpcall",
        "select",
        "unpack",
        "rawget",
        "rawset",
        "rawequal",
        "rawlen",
        "setmetatable",
        "getmetatable",
        "require",
        "dofile",
        "loadfile",
        "load",
        "next",
        "pairs",
        "ipairs",
        "assert",
        "collectgarbage",
        "coroutine",
        "string",
        "table",
        "math",
        "io",
        "os",
        "debug",
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rules: list[tuple[re.Pattern, QTextCharFormat]] = []
        self._build_rules()

    # ---- 格式工厂 ----
    @staticmethod
    def _fmt(color: str, bold: bool = False, italic: bool = False) -> QTextCharFormat:
        f = QTextCharFormat()
        f.setForeground(QBrush(QColor(color)))
        if bold:
            f.setFontWeight(QFont.Weight.Bold)
        if italic:
            f.setFontItalic(True)
        return f

    def _build_rules(self):
        kw_fmt = self._fmt("#569CD6", bold=True)  # 关键字：蓝
        bi_fmt = self._fmt("#4EC9B0")  # 内置函数：青绿
        num_fmt = self._fmt("#B5CEA8")  # 数字：浅绿
        str_fmt = self._fmt("#CE9178")  # 字符串：橙棕
        op_fmt = self._fmt("#D4D4D4")  # 运算符：浅灰

        # 关键字（全词匹配）
        kw_pat = r"\b(" + "|".join(self.LUA_KEYWORDS) + r")\b"
        self._rules.append((re.compile(kw_pat), kw_fmt))

        # 内置函数
        bi_pat = r"\b(" + "|".join(self.LUA_BUILTINS) + r")\s*(?=\()"
        self._rules.append((re.compile(bi_pat), bi_fmt))

        # 数字：十六进制 / 浮点 / 整数
        self._rules.append((re.compile(r"\b0[xX][0-9a-fA-F]+\b"), num_fmt))
        self._rules.append((re.compile(r"\b\d+\.?\d*(?:[eE][+-]?\d+)?\b"), num_fmt))

        # 双引号字符串（含转义）
        self._rules.append((re.compile(r'"(?:\\.|[^"\\])*"'), str_fmt))
        # 单引号字符串（含转义）
        self._rules.append((re.compile(r"'(?:\\.|[^'\\])*'"), str_fmt))

        # 运算符
        self._rules.append((re.compile(r"[+\-*/%^#=<>~:;,.\(\)\{\}\[\]]"), op_fmt))

    # ---- 多行注释状态 ----
    # userState: 0 = 正常, 1 = 在多行注释内
    def highlightBlock(self, text: str):
        comment_fmt = self._fmt("#6A9955", italic=True)  # 注释：绿色斜体

        # 处理多行注释延续
        if self.previousBlockState() == 1:
            end_idx = text.find("]]")
            if end_idx == -1:
                self.setFormat(0, len(text), comment_fmt)
                self.setCurrentBlockState(1)
                return
            else:
                self.setFormat(0, end_idx + 2, comment_fmt)
                start = end_idx + 2
                self.setCurrentBlockState(0)
        else:
            start = 0

        # 单行规则
        remaining = text[start:]
        for pat, fmt in self._rules:
            for m in pat.finditer(remaining):
                self.setFormat(start + m.start(), m.end() - m.start(), fmt)

        # 单行注释 --（需在其他规则之后处理，避免被覆盖）
        single_comment_fmt = self._fmt("#6A9955", italic=True)
        idx = self._find_single_comment(text, start)
        if idx != -1:
            self.setFormat(idx, len(text) - idx, single_comment_fmt)

        # 多行注释开始 --[[ 或 --[=..=[
        ml_start = self._find_multiline_comment_start(text, start)
        if ml_start != -1:
            # 检查同一行是否有结束 ]]
            content_start = text.find("[[", ml_start)
            if content_start == -1:
                # --[==[ 形式，找 [[ 之前的位置
                content_start = ml_start + 2
            else:
                content_start += 2
            end_idx = text.find("]]", content_start)
            if end_idx == -1:
                self.setFormat(ml_start, len(text) - ml_start, single_comment_fmt)
                self.setCurrentBlockState(1)
            else:
                self.setFormat(ml_start, end_idx + 2 - ml_start, single_comment_fmt)

    @staticmethod
    def _find_single_comment(text: str, start_from: int = 0) -> int:
        """查找单行注释 -- 的位置（排除字符串内的）"""
        idx = start_from
        in_str = None
        while idx < len(text):
            ch = text[idx]
            if in_str:
                if ch == "\\":
                    idx += 2
                    continue
                if ch == in_str:
                    in_str = None
            else:
                if ch in ('"', "'"):
                    in_str = ch
                elif ch == "-" and idx + 1 < len(text) and text[idx + 1] == "-":
                    return idx
            idx += 1
        return -1

    @staticmethod
    def _find_multiline_comment_start(text: str, start_from: int = 0) -> int:
        """查找多行注释 --[[ 或 --[==[ 的开始位置"""
        idx = start_from
        in_str = None
        while idx < len(text) - 1:
            ch = text[idx]
            if in_str:
                if ch == "\\":
                    idx += 2
                    continue
                if ch == in_str:
                    in_str = None
            else:
                if ch in ('"', "'"):
                    in_str = ch
                elif ch == "-" and text[idx + 1] == "-":
                    # 检查后面是否跟 [=[ 或 [[
                    rest = text[idx + 2 :]
                    if rest.startswith("[[") or re.match(r"=+\[", rest):
                        return idx
            idx += 1
        return -1


# Python 语法高亮器（测试方案「Python 脚本」编辑器用）
# ------------------------------------------------------------------------------
class PythonSyntaxHighlighter(QSyntaxHighlighter):
    """Python 语法高亮器（深色底配色与 Lua 高亮器一致）。

    支持：关键字、内建/脚本 API、字符串（含三引号跨行）、注释、数字、装饰器。
    """

    PY_KEYWORDS = (
        "and", "as", "assert", "async", "await", "break", "class", "continue",
        "def", "del", "elif", "else", "except", "finally", "for", "from", "global",
        "if", "import", "in", "is", "lambda", "nonlocal", "not", "or", "pass",
        "raise", "return", "try", "while", "with", "yield", "True", "False", "None",
    )

    PY_BUILTINS = (
        "abs", "all", "any", "bool", "bytearray", "bytes", "chr", "dict", "divmod",
        "enumerate", "filter", "float", "format", "frozenset", "hex", "id", "int",
        "isinstance", "issubclass", "iter", "len", "list", "map", "max", "min",
        "next", "ord", "pow", "print", "range", "repr", "reversed", "round", "set",
        "slice", "sorted", "str", "sum", "tuple", "type", "zip",
        "send", "wait_for_frame", "wait", "sleep", "log", "parse", "parse_rows",
        "last_frame", "pass_case", "fail_case", "ignore_case", "stop", "check",
        "get_var", "set_var", "Frame", "ScriptError",
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rules: list[tuple[re.Pattern, QTextCharFormat]] = []
        self._build_rules()

    @staticmethod
    def _fmt(color: str, bold: bool = False, italic: bool = False) -> QTextCharFormat:
        fmt = QTextCharFormat()
        fmt.setForeground(QBrush(QColor(color)))
        if bold:
            fmt.setFontWeight(QFont.Weight.Bold)
        if italic:
            fmt.setFontItalic(True)
        return fmt

    def _build_rules(self):
        kw_fmt = self._fmt("#569CD6", bold=True)
        bi_fmt = self._fmt("#4EC9B0")
        num_fmt = self._fmt("#B5CEA8")
        str_fmt = self._fmt("#CE9178")
        op_fmt = self._fmt("#D4D4D4")
        self._rules.append(
            (re.compile(r"\b(" + "|".join(self.PY_KEYWORDS) + r")\b"), kw_fmt)
        )
        self._rules.append(
            (re.compile(r"\b(" + "|".join(self.PY_BUILTINS) + r")\s*(?=\()"), bi_fmt)
        )
        self._rules.append((re.compile(r"\b0[xX][0-9a-fA-F]+\b"), num_fmt))
        self._rules.append((re.compile(r"\b\d+\.?\d*(?:[eE][+-]?\d+)?\b"), num_fmt))
        self._rules.append((re.compile(r'"(?:\\.|[^"\\])*"'), str_fmt))
        self._rules.append((re.compile(r"'(?:\\.|[^'\\])*'"), str_fmt))
        self._rules.append((re.compile(r"@[A-Za-z_][A-Za-z0-9_]*"), bi_fmt))
        self._rules.append((re.compile(r"\bself\b"), kw_fmt))
        self._rules.append(
            (re.compile(r"[+\-*/%<>=!&|^~:;,.\(\)\{\}\[\]]"), op_fmt)
        )

    @staticmethod
    def _find_comment(text: str) -> int:
        """``#`` 注释位置（跳过字符串内）。"""
        idx = 0
        in_str = None
        while idx < len(text):
            ch = text[idx]
            if in_str:
                if ch == "\\":
                    idx += 2
                    continue
                if ch == in_str:
                    in_str = None
            else:
                if ch in ('"', "'"):
                    in_str = ch
                elif ch == "#":
                    return idx
            idx += 1
        return -1

    def highlightBlock(self, text: str):
        comment_fmt = self._fmt("#6A9955", italic=True)
        string_fmt = self._fmt("#CE9178")
        start = 0
        # 三引号跨行承接（state 1="""  2=''')
        state = self.previousBlockState()
        if state in (1, 2):
            token = '"""' if state == 1 else "'''"
            end = text.find(token)
            if end == -1:
                self.setFormat(0, len(text), string_fmt)
                self.setCurrentBlockState(state)
                return
            self.setFormat(0, end + 3, string_fmt)
            start = end + 3
            self.setCurrentBlockState(0)

        remaining = text[start:]
        for pat, fmt in self._rules:
            for match in pat.finditer(remaining):
                self.setFormat(start + match.start(), match.end() - match.start(), fmt)

        # 三引号开始（本行未闭合 → 下一行继续）
        for token, new_state in (('"""', 1), ("'''", 2)):
            idx = text.find(token, start)
            if idx == -1:
                continue
            end = text.find(token, idx + 3)
            if end == -1:
                self.setFormat(idx, len(text) - idx, string_fmt)
                self.setCurrentBlockState(new_state)
                return
            self.setFormat(idx, end + 3 - idx, string_fmt)

        comment_idx = self._find_comment(text)
        if comment_idx != -1:
            self.setFormat(comment_idx, len(text) - comment_idx, comment_fmt)


# ------------------------------------------------------------------------------
# Lua 代码编辑器（语法高亮 + 列线 + 行号 + 自动缩进 + 括号匹配）
# ------------------------------------------------------------------------------
class LuaCodeEditor(QPlainTextEdit):
    """功能完善的 Lua 代码编辑器

    功能：
      - Lua 语法高亮（关键字/内置函数/字符串/注释/数字）
      - 垂直列线：在指定列位置绘制辅助线（默认 40/80/120 列）
      - 行号栏：左侧显示行号，当前行高亮
      - 自动缩进：回车保持缩进，Tab 插入 4 空格
      - 括号匹配：输入 )] } 时短暂高亮对应左括号
      - 暗色主题：VS Code Dark+ 风格配色
    """

    # 列线位置（字符列号）
    COLUMN_GUIDES = (40, 80, 120)
    # 列线颜色
    _GUIDE_COLOR = QColor(60, 60, 60, 80)
    _GUIDE_80_COLOR = QColor(80, 60, 60, 120)
    _LINE_NUM_COLOR = QColor(100, 100, 100)
    _CURRENT_LINE_COLOR = QColor(40, 40, 40, 100)
    # 括号匹配高亮颜色
    _BRACKET_MATCH_COLOR = QColor(80, 120, 80, 160)
    # 括号不匹配颜色
    _BRACKET_ERROR_COLOR = QColor(180, 60, 60, 180)
    # 配对括号映射
    _BRACKET_PAIRS = {"(": ")", "[": "]", "{": "}"}
    _BRACKET_OPEN = {")": "(", "]": "[", "}": "{"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self._setup_editor_style()
        self._line_num_area = _LineNumberArea(self)
        self._char_width = 0
        self._update_char_width()
        # 语法高亮器
        self._highlighter = LuaSyntaxHighlighter(self.document())
        # 信号连接
        self.blockCountChanged.connect(self._update_line_num_area_width)
        self.updateRequest.connect(self._update_line_num_area)
        self.cursorPositionChanged.connect(self._highlight_current_line)
        self._update_line_num_area_width()
        # 括号匹配用的额外 selection
        self._bracket_selections: list = []

    def set_highlighter(self, highlighter):
        """切换语法高亮（Lua / Python 脚本共用同一个编辑器）。"""
        if self._highlighter is not None and self._highlighter is not highlighter:
            self._highlighter.setDocument(None)
        self._highlighter = highlighter

    # ---- 编辑器基础样式 ----
    def _setup_editor_style(self):
        """设置暗色主题和等宽字体"""
        font = QFont("Consolas", 10)
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setFixedPitch(True)
        self.setFont(font)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        # 暗色主题样式表
        self.setStyleSheet(
            "QPlainTextEdit {"
            "  background-color: #1E1E1E;"
            "  color: #D4D4D4;"
            "  selection-background-color: #264F78;"
            "  selection-color: #FFFFFF;"
            "  border: 1px solid #3C3C3C;"
            "}"
        )

    def setFont(self, font):
        super().setFont(font)
        self._update_char_width()
        self._update_line_num_area_width()
        # 同步 Tab 宽度
        if self._char_width:
            self.setTabStopDistance(self._char_width * 4)

    def _update_char_width(self):
        """计算等宽字体单字符宽度"""
        fm = self.fontMetrics()
        self._char_width = fm.horizontalAdvance("M")

    # ---- 当前行高亮 ----
    def _highlight_current_line(self):
        """光标移动时刷新以更新当前行高亮"""
        self.viewport().update()

    # ---- 行号区域 ----
    def line_num_area_width(self) -> int:
        digits = max(1, len(str(self.blockCount())))
        return 8 + self._char_width * (digits + 1)

    def _update_line_num_area_width(self):
        self.setViewportMargins(self.line_num_area_width(), 0, 0, 0)

    def _update_line_num_area(self, rect: "QRect", dy: int):
        if dy:
            self._line_num_area.scroll(0, dy)
        else:
            self._line_num_area.update(
                0, rect.y(), self._line_num_area.width(), rect.height()
            )
        if rect.contains(self.viewport().rect()):
            self._update_line_num_area_width()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        cr = self.contentsRect()
        self._line_num_area.setGeometry(
            cr.left(), cr.top(), self.line_num_area_width(), cr.height()
        )

    def line_num_area_paint(self, event):
        """绘制行号区域"""
        from PySide6.QtGui import QPainter, QPen

        painter = QPainter(self._line_num_area)
        painter.fillRect(event.rect(), QColor(30, 30, 30))

        block = self.firstVisibleBlock()
        block_number = block.blockNumber()
        top = int(
            self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
        )
        bottom = top + int(self.blockBoundingRect(block).height())
        current_block = self.textCursor().blockNumber()

        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                number = str(block_number + 1)
                if block_number == current_block:
                    painter.setPen(QPen(QColor(200, 200, 200)))
                else:
                    painter.setPen(QPen(self._LINE_NUM_COLOR))
                painter.drawText(
                    0,
                    top,
                    self._line_num_area.width() - 4,
                    self.fontMetrics().height(),
                    Qt.AlignmentFlag.AlignRight,
                    number,
                )
            block = block.next()
            top = bottom
            bottom = top + int(self.blockBoundingRect(block).height())
            block_number += 1
        painter.end()

    # ---- 列线 + 当前行高亮 + 括号匹配绘制 ----
    def paintEvent(self, event):
        """重写绘制事件：先画列线和高亮行，再画文本"""
        from PySide6.QtGui import QPainter, QPen

        painter = QPainter(self.viewport())
        offset = self.contentOffset()

        # 当前行高亮
        cursor_block = self.textCursor().blockNumber()
        block = self.firstVisibleBlock()
        top = int(self.blockBoundingGeometry(block).translated(offset).top())
        viewport_h = self.viewport().height()

        while block.isValid() and top < viewport_h:
            if block.blockNumber() == cursor_block:
                bh = int(self.blockBoundingRect(block).height())
                painter.fillRect(
                    0, top, self.viewport().width(), bh, self._CURRENT_LINE_COLOR
                )
                break
            block = block.next()
            top += int(self.blockBoundingRect(block).height())

        # 列线
        line_num_w = self.line_num_area_width()
        vp_height = self.viewport().height()
        for col in self.COLUMN_GUIDES:
            x = line_num_w + col * self._char_width + offset.x()
            if x < self.viewport().width():
                color = self._GUIDE_80_COLOR if col == 80 else self._GUIDE_COLOR
                painter.setPen(QPen(color, 1, Qt.PenStyle.DotLine))
                painter.drawLine(x, 0, x, vp_height)
        painter.end()

        # 绘制文本和光标
        super().paintEvent(event)

    # ---- 按键处理：自动缩进 / Tab / 括号自动补全 ----
    def keyPressEvent(self, event):
        key = event.key()
        modifiers = event.modifiers()
        text = event.text()

        # Enter：自动缩进（保持上一行缩进）
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            cursor = self.textCursor()
            block_text = cursor.block().text()
            # 提取当前行的前导空白
            indent = ""
            for ch in block_text:
                if ch in (" ", "\t"):
                    indent += ch
                else:
                    break
            # 如果上一行以 then/do/function/else/elseif/for/if/repeat/while 结尾，增加一级缩进
            stripped = block_text.rstrip()
            indent_increase_keywords = (
                "then",
                "do",
                "else",
                "elseif",
                "function",
                "for",
                "if",
                "repeat",
                "while",
                "{",
            )
            last_word = stripped.split()[-1] if stripped.split() else ""
            if last_word in indent_increase_keywords or stripped.endswith("{"):
                indent += "    "
            cursor.insertText("\n" + indent)
            self.setTextCursor(cursor)
            return

        # Tab：插入 4 空格
        if key == Qt.Key.Key_Tab and modifiers == Qt.KeyboardModifier.NoModifier:
            cursor = self.textCursor()
            if cursor.hasSelection():
                # 选中文本时 Tab = 增加缩进
                self._indent_selection(indent=True)
            else:
                cursor.insertText("    ")
            return

        # Shift+Tab：减少缩进
        if key == Qt.Key.Key_Backtab:
            self._indent_selection(indent=False)
            return

        # 括号自动补全：输入 ( [ { 时自动插入配对
        if text in self._BRACKET_PAIRS and modifiers == Qt.KeyboardModifier.NoModifier:
            cursor = self.textCursor()
            close_ch = self._BRACKET_PAIRS[text]
            cursor.insertText(text + close_ch)
            cursor.movePosition(QTextCursor.MoveOperation.Left)
            self.setTextCursor(cursor)
            # 触发括号匹配高亮
            QTimer.singleShot(0, self._update_bracket_match)
            return

        # 输入 ) ] } 时检查匹配
        if text in self._BRACKET_OPEN:
            super().keyPressEvent(event)
            QTimer.singleShot(0, self._update_bracket_match)
            return

        super().keyPressEvent(event)
        # 任何按键后都检查括号匹配
        QTimer.singleShot(0, self._update_bracket_match)

    def _indent_selection(self, indent: bool = True):
        """对选中行增加或减少缩进"""
        cursor = self.textCursor()
        start = cursor.selectionStart()
        end = cursor.selectionEnd()
        cursor.setPosition(start)
        cursor.beginEditBlock()
        block = cursor.block()
        while block.isValid() and block.position() <= end:
            cursor.setPosition(block.position())
            text = block.text()
            if indent:
                cursor.insertText("    ")
            else:
                # 移除最多 4 个前导空格
                spaces = 0
                for ch in text:
                    if ch == " " and spaces < 4:
                        spaces += 1
                    elif ch == "\t":
                        spaces += 4
                    else:
                        break
                if spaces > 0:
                    cursor.movePosition(
                        QTextCursor.MoveOperation.Right,
                        QTextCursor.MoveMode.KeepAnchor,
                        min(spaces, len(text)),
                    )
                    cursor.removeSelectedText()
            block = block.next()
        cursor.endEditBlock()

    # ---- 括号匹配高亮 ----
    def _update_bracket_match(self):
        """查找并高亮当前光标处的配对括号。

        陷阱（PySide6 值类型）：``extraSelections()`` 返回的是 **ExtraSelection 拷贝**，
        在拷贝上挂自定义属性（旧写法 ``sel._is_bracket``）不会保留 —— 每次刷新都会把上一批
        当成「非括号高亮」留着，越积越多且测试拿不到标记。正确做法是把构造出来的选择存进
        Python 列表（``self._bracket_selections``）持有 shiboken 生命周期，再交给控件。
        """
        selections: list = []
        cursor = self.textCursor()
        pos = cursor.position()
        doc = self.document()
        if pos > 0:
            probe = QTextCursor(doc)
            probe.setPosition(pos - 1)
            probe.movePosition(
                QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor
            )
            ch = probe.selectedText()
            if ch in self._BRACKET_OPEN or ch in self._BRACKET_PAIRS:
                match_pos = self._find_matching_bracket(doc, pos - 1, ch)
                if match_pos is not None:
                    selections.append(
                        self._bracket_selection(doc, match_pos, self._BRACKET_MATCH_COLOR)
                    )
                    # 也高亮当前括号
                    selections.append(
                        self._bracket_selection(doc, pos - 1, self._BRACKET_MATCH_COLOR)
                    )
                else:
                    # 括号不匹配，标红
                    selections.append(
                        self._bracket_selection(doc, pos - 1, self._BRACKET_ERROR_COLOR)
                    )
        self._bracket_selections = selections   # 先持有引用，再交给控件
        self.setExtraSelections(selections)

    def _bracket_selection(self, doc, pos: int, color: "QColor"):
        """构造「单字符」高亮选择（值类型；调用方必须持有引用）。"""
        sel = QTextEdit.ExtraSelection()
        cur = QTextCursor(doc)
        cur.setPosition(pos)
        cur.movePosition(
            QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor
        )
        fmt = QTextCharFormat()
        fmt.setBackground(color)
        sel.cursor = cur
        sel.format = fmt
        return sel

    def _find_matching_bracket(self, doc, pos: int, ch: str) -> int | None:
        """在文档中查找 pos 处括号的配对位置（越过嵌套层）。

        旧实现把「起点括号自己」也算进 depth（闭括号从 0 开始先减到 -1），``f()``
        这种相邻配对永远返回 None（高亮只剩一个）；并按方向分别处理「同类括号加深、
        对侧括号出层」，从 pos 的**下一格**开始扫描。
        """
        text = doc.toPlainText()
        if ch in self._BRACKET_PAIRS:                 # 开括号 → 向右找闭括号
            mate = self._BRACKET_PAIRS[ch]
            i = pos + 1
            step = 1
            end = len(text)
        else:                                          # 闭括号 → 向左找开括号
            mate = self._BRACKET_OPEN[ch]
            i = pos - 1
            step = -1
            end = -1
        depth = 0
        while i != end:
            c = text[i]
            if c == ch:                                # 同类括号 → 更深一层
                depth += 1
            elif c == mate:                            # 对侧括号
                if depth == 0:
                    return i
                depth -= 1
            i += step
        return None


class _LineNumberArea(QWidget):
    """行号区域控件"""

    def __init__(self, editor: LuaCodeEditor):
        super().__init__(editor)
        self._editor = editor

    def sizeHint(self):
        from PySide6.QtCore import QSize

        return QSize(self._editor.line_num_area_width(), 0)

    def paintEvent(self, event):
        self._editor.line_num_area_paint(event)


# ------------------------------------------------------------------------------
# 非模态对话框打开工具（测试项编辑 / 判决条件：打开后主窗口仍可交互与复制）
# ------------------------------------------------------------------------------
def _show_modeless_dialog(owner, attr: str, dlg: "QDialog", on_accepted) -> None:
    """以**非模态**方式打开对话框，让主窗口保持可交互（方便跨窗口复制粘贴）。

    - ``owner`` 上以 ``attr`` 保存当前实例：同一时刻只保留一个，重复打开只置前；
    - 依赖 Qt 的「拥有窗口」关系（parent=owner）：父窗口置前时它仍浮在父窗口之上，
      但不阻塞父窗口（**不加 Tool 窗标**——offscreen 下 Tool 对话框会让退出期原生崩溃）；
    - 关闭时（accept/reject）：仅 Accepted 调 ``on_accepted(dlg)``，随后销毁实例。
    """
    existing = getattr(owner, attr, None)
    if existing is not None:
        try:
            if existing.isVisible():
                # 调用方若已构造新实例（旧写法），这里必须丢掉：否则它成为
                # 「从未 show 的子 QDialog」，offscreen 退出期会 0xC0000005。
                try:
                    dlg.deleteLater()
                except RuntimeError:
                    pass
                return
        except RuntimeError:
            pass
        setattr(owner, attr, None)
        try:
            existing.deleteLater()
        except RuntimeError:
            pass
    dlg.setModal(False)
    setattr(owner, attr, dlg)

    def _finished(result, _attr=attr, _dlg=dlg, _cb=on_accepted):
        try:
            if getattr(owner, _attr, None) is _dlg:
                setattr(owner, _attr, None)
        except RuntimeError:
            pass
        try:
            if result == QDialog.DialogCode.Accepted:
                _cb(_dlg)
        finally:
            try:
                _dlg.deleteLater()
            except RuntimeError:
                pass

    dlg.finished.connect(_finished)
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()


class VerdictDialog(QDialog):
    """判决条件编辑对话框：分组 + 字段 + 运算符 + 期望值，多条 AND / OR。

    判决输入是**解析器的结构化结果**（主窗口注入），不是屏幕文字：
    - 分组留空 = 任一处命中即可；``#2`` = 第 2 个节点；地址文本 = 按节点地址定位。
    - 空条件保存 = 关闭判决（`verdict=None`，只看匹配规则）。
    """

    def __init__(self, verdict: dict | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("判决条件")
        self.setMinimumWidth(760)
        self._result: dict | None = vengine.normalize_verdict(verdict)
        self._build_ui()
        self._load_verdict(self._result)

    # ---- UI ----
    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(6)

        top = QHBoxLayout()
        top.addWidget(QLabel("条件组合:"))
        self.logic_combo = QComboBox()
        self.logic_combo.addItems(
            [vengine.LOGIC_LABELS["all"], vengine.LOGIC_LABELS["any"]]
        )
        self.logic_combo.setToolTip(
            "AND：全部条件都满足才算通过\nOR：任一条件满足就算通过"
        )
        top.addWidget(self.logic_combo)
        hint = QLabel(
            "分组可留空（任一处命中）、写 #2（第 2 个节点）或节点地址；"
            "期望值可含逗号（如 A相,B相,C相）；"
            "字段可写 `相位信息.原始值` / `相序类型.说明` 判原始字节或说明列"
        )
        hint.setStyleSheet("color: #888888; font-size: 11px;")
        top.addWidget(hint)
        top.addStretch()
        layout.addLayout(top)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            ["启用", "分组（地址 / #N，可空）", "字段名", "运算符", "期望值"]
        )
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for col, width in enumerate((52, 170, 150, 110, 240)):
            self.table.setColumnWidth(col, width)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setToolTip(
            "字段名取解析结果的字段（如 相序类型 / 相线标识 / 模块类型 / 规约类型）\n"
            "要判原始字节/说明文本时写 `字段.原始值`、`字段.说明`（或 `父字段.子字段` 精确路径）"
        )
        layout.addWidget(self.table, 1)

        tools = QHBoxLayout()
        for text, slot in (
            ("添加条件", self._on_add_row),
            ("删除选中", self._on_del_row),
            ("上移", self._on_move_up),
            ("下移", self._on_move_down),
            ("粘贴导入…", self._on_paste),
            ("清空", self._on_clear),
        ):
            btn = QPushButton(text)
            btn.clicked.connect(slot)
            tools.addWidget(btn)
        tools.addStretch()
        layout.addLayout(tools)

        footer = QHBoxLayout()
        footer.addStretch()
        ok_btn = QPushButton("确定")
        set_btn(ok_btn, "success")
        ok_btn.clicked.connect(self._on_ok)
        footer.addWidget(ok_btn)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)
        layout.addLayout(footer)

    def _add_row(self, cond: dict | None = None):
        cond = cond or {"enabled": True, "group": "", "field": "", "op": "eq",
                        "expected": ""}
        row = self.table.rowCount()
        self.table.insertRow(row)
        chk = QTableWidgetItem("")
        chk.setFlags(
            Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
        )
        chk.setCheckState(
            Qt.CheckState.Checked if cond.get("enabled", True) else Qt.CheckState.Unchecked
        )
        self.table.setItem(row, 0, chk)
        self.table.setItem(row, 1, QTableWidgetItem(str(cond.get("group") or "")))
        self.table.setItem(row, 2, QTableWidgetItem(str(cond.get("field") or "")))
        combo = QComboBox()
        combo.addItems([vengine.OP_LABELS[key] for key in vengine.OP_KEYS])
        key = vengine.op_key(cond.get("op"))
        combo.setCurrentText(vengine.OP_LABELS.get(key, vengine.OP_LABELS["eq"]))
        self.table.setCellWidget(row, 3, combo)
        self.table.setItem(row, 4, QTableWidgetItem(str(cond.get("expected") or "")))

    def _load_verdict(self, verdict: dict | None):
        self.table.setRowCount(0)
        if verdict:
            self.logic_combo.setCurrentText(
                vengine.LOGIC_LABELS["any" if verdict.get("logic") == "any" else "all"]
            )
            for cond in verdict.get("conditions") or []:
                self._add_row(cond)

    # ---- 行操作 ----
    def _selected_rows(self) -> list[int]:
        return sorted({idx.row() for idx in self.table.selectedIndexes()}, reverse=True)

    def _on_add_row(self):
        self._add_row()
        self.table.selectRow(self.table.rowCount() - 1)

    def _on_del_row(self):
        rows = self._selected_rows()
        if not rows:
            QMessageBox.information(self, "提示", "请先选中要删除的条件")
            return
        for row in rows:
            self.table.removeRow(row)

    def _move_row(self, delta: int):
        rows = self._selected_rows()
        if len(rows) != 1:
            QMessageBox.information(self, "提示", "请先选中一条条件")
            return
        row = rows[0]
        target = row + delta
        if target < 0 or target >= self.table.rowCount():
            return
        cond = self._row_cond(row)
        self.table.removeRow(row)
        self.table.insertRow(target)
        self._fill_row(target, cond)
        self.table.selectRow(target)

    def _on_move_up(self):
        self._move_row(-1)

    def _on_move_down(self):
        self._move_row(1)

    def _on_clear(self):
        self.table.setRowCount(0)

    def _on_paste(self):
        text, ok = QInputDialog.getMultiLineText(
            self,
            "粘贴导入判决条件",
            "每行：分组 字段 运算符 = 期望值\n"
            "例：001020108633 相序类型 等于 = 三相表ABC(正常相序)\n"
            "（也可省略分组/运算符：相序类型 = 三相表ABC(正常相序)）",
            "",
        )
        if not ok or not str(text or "").strip():
            return
        conditions, errors = vengine.parse_import_lines(text)
        for cond in conditions:
            self._add_row(cond)
        if errors:
            QMessageBox.warning(
                self, "部分行未导入", "\n".join(errors[:8])
                + (f"\n…共 {len(errors)} 行有问题" if len(errors) > 8 else "")
            )

    # ---- 取值 ----
    def _row_cond(self, row: int) -> dict:
        chk = self.table.item(row, 0)
        group_item = self.table.item(row, 1)
        field_item = self.table.item(row, 2)
        combo = self.table.cellWidget(row, 3)
        expected_item = self.table.item(row, 4)
        return {
            "enabled": bool(chk and chk.checkState() == Qt.CheckState.Checked),
            "group": group_item.text().strip() if group_item else "",
            "field": field_item.text().strip() if field_item else "",
            "op": vengine.op_key(combo.currentText() if combo is not None else "eq"),
            "expected": expected_item.text().strip() if expected_item else "",
        }

    def _collect(self) -> list[dict]:
        return [self._row_cond(row) for row in range(self.table.rowCount())]

    def _fill_row(self, row: int, cond: dict):
        """把 cond 写进已存在的第 row 行（_move_row 用）。"""
        chk = QTableWidgetItem("")
        chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
        chk.setCheckState(
            Qt.CheckState.Checked if cond.get("enabled", True) else Qt.CheckState.Unchecked
        )
        self.table.setItem(row, 0, chk)
        self.table.setItem(row, 1, QTableWidgetItem(str(cond.get("group") or "")))
        self.table.setItem(row, 2, QTableWidgetItem(str(cond.get("field") or "")))
        combo = QComboBox()
        combo.addItems([vengine.OP_LABELS[key] for key in vengine.OP_KEYS])
        combo.setCurrentText(
            vengine.OP_LABELS.get(vengine.op_key(cond.get("op")), vengine.OP_LABELS["eq"])
        )
        self.table.setCellWidget(row, 3, combo)
        self.table.setItem(row, 4, QTableWidgetItem(str(cond.get("expected") or "")))

    def _on_ok(self):
        conditions = self._collect()
        problems = vengine.check_conditions(conditions)
        if problems:
            QMessageBox.warning(
                self, "条件有误", "\n".join(problems[:8])
                + (f"\n…共 {len(problems)} 处" if len(problems) > 8 else "")
            )
            return
        logic = "any" if self.logic_combo.currentIndex() == 1 else "all"
        self._result = vengine.normalize_verdict(
            {"logic": logic, "conditions": conditions}
        )
        self.accept()

    def get_verdict(self) -> dict | None:
        return self._result


class AddTestItemDialog(QDialog):
    """添加/编辑测试项对话框"""

    def __init__(self, item: dict[str, Any] = None, parent=None):
        super().__init__(parent)
        self._edit_mode = item is not None
        self.setWindowTitle("编辑测试项" if self._edit_mode else "添加测试项")
        self.setMinimumWidth(480)
        self._result: dict[str, Any] | None = None
        # 判决条件（None = 只看匹配规则）；重复次数在 _init_ui 里建控件
        self._verdict = vengine.normalize_verdict((item or {}).get("verdict"))
        self._init_ui(item or {})
        self._apply_nature()

    @staticmethod
    def _derive_nature(item: dict[str, Any]) -> str:
        """从 item 字段推导性质"""
        kind = item.get("script_kind") or ("lua" if item.get("is_lua_script") else "")
        if kind == "lua":
            return "Lua脚本"
        if kind == "python":
            return "Python脚本"
        if item.get("is_lua_script", False):
            return "Lua脚本"
        if item.get("persistent", False):
            return "后台监听"
        if not item.get("send_enabled", True) and not item.get("match_enabled", True):
            return "纯等待"
        return "发送帧"

    def _update_verdict_label(self):
        """刷新「判决: N 条（AND）/ 无」摘要。"""
        label = getattr(self, "lbl_verdict", None)
        if label is None:
            return
        label.setText(f"判决: {vengine.summarize(self._verdict)}")

    def _on_edit_verdict(self):
        """打开判决条件对话框（非模态：可同时从主窗口复制字段名/期望值）。"""
        existing = getattr(self, "_verdict_dialog", None)
        if existing is not None:
            try:
                if existing.isVisible():
                    existing.raise_()
                    existing.activateWindow()
                    return
            except RuntimeError:
                setattr(self, "_verdict_dialog", None)
        dlg = VerdictDialog(self._verdict, parent=self)
        _show_modeless_dialog(self, "_verdict_dialog", dlg, self._on_verdict_applied)

    def _on_verdict_applied(self, dlg: "VerdictDialog"):
        self._verdict = dlg.get_verdict()
        self._update_verdict_label()

    def _apply_nature(self):
        """根据性质下拉同步各控件状态"""
        nature = self.nature_combo.currentText()
        if nature == "发送帧":
            self._set_nature_state(send=True, match=True, persistent=False)
            self._apply_script_mode("")
        elif nature == "后台监听":
            self._set_nature_state(send=False, match=True, persistent=True)
            self._apply_script_mode("")
        elif nature == "纯等待":
            self._set_nature_state(send=False, match=False, persistent=False)
            self._apply_script_mode("")
        elif nature == "Lua脚本":
            self._set_nature_state(send=False, match=False, persistent=False)
            self._apply_script_mode("lua")
        elif nature == "Python脚本":
            self._set_nature_state(send=False, match=False, persistent=False)
            self._apply_script_mode("python")

    def _set_nature_state(self, send: bool, match: bool, persistent: bool):
        """同步控件状态，屏蔽信号避免循环触发"""
        self.send_enabled.blockSignals(True)
        self.send_enabled.setChecked(send)
        self.send_enabled.setEnabled(True)
        self.send_enabled.blockSignals(False)
        self.match_enabled.blockSignals(True)
        self.match_enabled.setChecked(match)
        self.match_enabled.setEnabled(True)
        self.match_enabled.blockSignals(False)
        self.timeout_spin.setEnabled(True)
        if not send:
            self.timeout_spin.setValue(600000)

    def _init_ui(self, data: dict[str, Any]):
        nature = self._derive_nature(data)
        # Lua 脚本内容（编辑模式）
        self._lua_script = data.get("script", "")
        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        # ---- 性质 ----
        row = QHBoxLayout()
        row.addWidget(QLabel("性质:"))
        self.nature_combo = QComboBox()
        self.nature_combo.addItems(["发送帧", "后台监听", "纯等待", "Lua脚本", "Python脚本"])
        self.nature_combo.setCurrentText(nature)
        self.nature_combo.currentTextChanged.connect(self._apply_nature)
        nature_help = QLabel(
            "发送帧→发后匹配  后台→全时监听  纯等待→忽略帧  脚本→脚本控制"
        )
        nature_help.setStyleSheet("color: #888; font-size: 11px;")
        row.addWidget(self.nature_combo)
        row.addWidget(nature_help)
        row.addStretch()
        layout.addLayout(row)

        # Lua 脚本编辑器（仅 Lua 模式下显示）
        script_header = QHBoxLayout()
        self.script_label = QLabel("Lua 脚本:")
        self.script_label.setVisible(False)
        script_header.addWidget(self.script_label)
        self.template_combo = QComboBox()
        self.template_combo.setToolTip("插入内置脚本模板（空编辑器=覆盖，否则插入到光标处）")
        self.template_combo.currentIndexChanged.connect(self._on_insert_template)
        self.template_combo.setVisible(False)
        script_header.addWidget(self.template_combo)
        script_header.addStretch()
        # Vim 模式指示器
        self.vim_mode_label = QLabel("-- INSERT --")
        self.vim_mode_label.setStyleSheet(
            "QLabel { color: #1E1E1E; background-color: #4FC3F7; padding: 1px 8px; "
            "border-radius: 2px; font-size: 11px; font-weight: bold; font-family: Consolas; }"
        )
        self.vim_mode_label.setVisible(False)
        script_header.addWidget(self.vim_mode_label)
        # Vim 帮助提示
        vim_help = QLabel(
            "<span style='color:#888;font-size:10px'>ESC=普通模式 | hjkl=移动 | i=插入 | :w=保存 | :q=关闭</span>"
        )
        vim_help.setVisible(False)
        self._vim_help_label = vim_help
        script_header.addWidget(vim_help)
        layout.addLayout(script_header)

        self.script_input = LuaCodeEditor()
        self.script_input.setPlaceholderText("-- Lua 脚本代码\nlog('hello')")
        self._filling_templates = False
        script_font = QFont("Consolas", 10)
        self.script_input.setFont(script_font)
        self.script_input.setMinimumHeight(160)
        self.script_input.setMaximumHeight(400)
        self.script_input.setStyleSheet(
            "QPlainTextEdit { background-color: #1E1E1E; color: #D4D4D4; "
            "border: 1px solid #555; border-radius: 3px; selection-background-color: #264F78; }"
        )
        self.script_input.setVisible(False)
        layout.addWidget(self.script_input)

        # 初始化 Vim 处理器
        self._vim_handler = VimHandler(self.script_input)
        self._vim_handler.mode_changed.connect(self._on_vim_mode_changed)

        layout.addWidget(QLabel("名称:"))
        self.name_input = QLineEdit(data.get("name", ""))
        self.name_input.setPlaceholderText("如：查询厂商代码")
        layout.addWidget(self.name_input)

        layout.addWidget(QLabel("帧内容 (十六进制，支持空格):"))
        self.frame_input = QLineEdit(data.get("frame_hex", ""))
        self.frame_input.setPlaceholderText("68 0E 00 00 00 00 ...")
        layout.addWidget(self.frame_input)

        layout.addWidget(QLabel("匹配规则 (HEX/ASCII，XX 为通配符；HEX包含 模式只看子串):"))
        self.match_input = QLineEdit(data.get("match_rule", data.get("frame_hex", "")))
        self.match_input.setPlaceholderText("默认与帧内容相同，可修改为 XX 通配...")
        layout.addWidget(self.match_input)

        row = QHBoxLayout()
        row.addWidget(QLabel("匹配模式:"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(MATCH_MODES)
        self.mode_combo.setToolTip(
            "HEX：整帧等长比对（XX 通配）；\n"
            "HEX包含：响应报文**包含**该规则子串即通过（XX 仍可作通配，规则可比整帧短）；\n"
            "ASCII：按可见字符等长比对"
        )
        self.mode_combo.setCurrentText(data.get("match_mode", "HEX"))
        row.addWidget(self.mode_combo)
        row.addWidget(QLabel("超时 (ms):"))
        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(100, 600000)
        self.timeout_spin.setValue(data.get("timeout_ms", 2000))
        self.timeout_spin.setSingleStep(1000)
        row.addWidget(self.timeout_spin)
        row.addStretch()
        layout.addLayout(row)

        # ---- 重复次数 + 判决条件（帧类测试项；Lua 模式隐藏）----
        self.repeat_verdict_row = QWidget()
        rv_row = QHBoxLayout(self.repeat_verdict_row)
        rv_row.setContentsMargins(0, 0, 0, 0)
        rv_row.addWidget(QLabel("重复次数:"))
        self.repeat_spin = QSpinBox()
        self.repeat_spin.setRange(REPEAT_COUNT_RANGE[0], REPEAT_COUNT_RANGE[1])
        self.repeat_spin.setValue(coerce_repeat_count(data.get("repeat_count")))
        self.repeat_spin.setToolTip(
            "每轮内该条连续执行次数：全部通过才算该条本轮通过；\n"
            "任一次失败即该项本轮失败（日志点名第几次）"
        )
        rv_row.addWidget(self.repeat_spin)
        rv_row.addSpacing(12)
        self.btn_verdict = QPushButton("判决条件…")
        self.btn_verdict.setToolTip(
            "按解析结果的字段判定应答是否正确（如相位识别：\n"
            "分组=从节点地址，字段=相序类型/相线标识/模块类型）"
        )
        set_btn_icon(self.btn_verdict, "edit")
        self.btn_verdict.clicked.connect(self._on_edit_verdict)
        rv_row.addWidget(self.btn_verdict)
        self.lbl_verdict = QLabel("")
        self.lbl_verdict.setStyleSheet("color: #666666; font-size: 11px;")
        rv_row.addWidget(self.lbl_verdict)
        rv_row.addStretch()
        layout.addWidget(self.repeat_verdict_row)
        self._update_verdict_label()

        self.send_enabled = QCheckBox("发送帧")
        self.send_enabled.setChecked(data.get("send_enabled", True))
        self.send_enabled.toggled.connect(self._on_manual_toggle)
        layout.addWidget(self.send_enabled)

        self.match_enabled = QCheckBox("启用匹配")
        self.match_enabled.setChecked(data.get("match_enabled", True))
        self.match_enabled.toggled.connect(self._on_manual_toggle)
        layout.addWidget(self.match_enabled)

        layout.addWidget(QLabel("响应帧 (匹配成功后自动发送，留空则不响应):"))
        self.response_input = QLineEdit(data.get("response_frame", ""))
        self.response_input.setPlaceholderText("68 0E 00 00 00 00 ...")
        layout.addWidget(self.response_input)

        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        ok_btn = QPushButton("确定")
        set_btn(ok_btn, "success")
        ok_btn.clicked.connect(self._on_ok)
        btn_layout.addWidget(ok_btn)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(cancel_btn)
        layout.addLayout(btn_layout)

        # 初始化 Lua 模式
        if nature == "Lua脚本":
            self.script_input.setPlainText(self._lua_script or "")
            self._apply_lua_mode(True)

    def _apply_lua_mode(self, is_lua: bool):
        """兼容入口（旧代码只认 Lua）：等价于 ``_apply_script_mode("lua"/"")``。"""
        self._apply_script_mode("lua" if is_lua else "")

    def _apply_script_mode(self, kind: str):
        """切换脚本模式（``""`` / ``"lua"`` / ``"python"``）：显隐、占位、高亮、模板。"""
        is_lua = kind in ("lua", "python")
        self.script_label.setText(
            "Lua 脚本:" if kind == "lua" else ("Python 脚本:" if kind == "python" else "脚本:")
        )
        self.script_label.setVisible(is_lua)
        self.script_input.setVisible(is_lua)
        self.vim_mode_label.setVisible(is_lua)
        self._vim_help_label.setVisible(is_lua)
        if kind == "python":
            self.script_input.setPlaceholderText("# Python 脚本\nlog('hello')")
            self.script_input.set_highlighter(
                PythonSyntaxHighlighter(self.script_input.document())
            )
            self._fill_templates(PY_TEMPLATES)
        elif kind == "lua":
            self.script_input.setPlaceholderText("-- Lua 脚本代码\nlog('hello')")
            self.script_input.set_highlighter(
                LuaSyntaxHighlighter(self.script_input.document())
            )
            self._fill_templates(LUA_TEMPLATES if LUA_AVAILABLE else {})
        else:
            self._fill_templates({})
        # 隐藏/显示帧相关字段
        self.frame_input.setVisible(not is_lua)
        self.frame_input.parent()  # label 也需要隐藏
        for widget in self.findChildren(QLabel):
            if (
                "帧内容" in widget.text()
                or "匹配规则" in widget.text()
                or "匹配模式" in widget.text()
            ):
                widget.setVisible(not is_lua)
            if "响应帧" in widget.text():
                widget.setVisible(not is_lua)
        self.match_input.setVisible(not is_lua)
        self.mode_combo.setVisible(not is_lua)
        self.send_enabled.setVisible(not is_lua)
        self.match_enabled.setVisible(not is_lua)
        self.response_input.setVisible(not is_lua)
        self.repeat_verdict_row.setVisible(not is_lua)
        # 脚本模式下禁用超时微调（脚本改用「脚本最长执行时间」）
        self.timeout_spin.setVisible(not is_lua)
        for widget in self.findChildren(QLabel):
            if "超时" in widget.text():
                widget.setVisible(not is_lua)

    def _fill_templates(self, templates: dict):
        """脚本头部的「插入模板」下拉（按脚本类型填充）。"""
        combo = getattr(self, "template_combo", None)
        if combo is None:
            return
        self._filling_templates = True
        try:
            combo.clear()
            if not templates:
                combo.setVisible(False)
                return
            combo.addItem("插入模板…", "")
            for name in templates:
                combo.addItem(name, name)
            combo.setCurrentIndex(0)
            combo.setVisible(True)
        finally:
            self._filling_templates = False

    def _on_insert_template(self, index: int):
        if getattr(self, "_filling_templates", False) or index <= 0:
            return
        name = self.template_combo.itemData(index)
        kind = "python" if self.nature_combo.currentText() == "Python脚本" else "lua"
        templates = PY_TEMPLATES if kind == "python" else (LUA_TEMPLATES if LUA_AVAILABLE else {})
        text = (templates or {}).get(str(name) or "")
        if not text:
            return
        if self.script_input.toPlainText().strip():
            self.script_input.insertPlainText(text)
        else:
            self.script_input.setPlainText(text)

    def _on_vim_mode_changed(self, mode_text: str):
        """更新 Vim 模式指示器"""
        if mode_text == "INSERT":
            self.vim_mode_label.setText("-- INSERT --")
            self.vim_mode_label.setStyleSheet(
                "QLabel { color: #1E1E1E; background-color: #4FC3F7; padding: 1px 8px; "
                "border-radius: 2px; font-size: 11px; font-weight: bold; font-family: Consolas; }"
            )
        elif mode_text == "NORMAL":
            self.vim_mode_label.setText("-- NORMAL --")
            self.vim_mode_label.setStyleSheet(
                "QLabel { color: #FFFFFF; background-color: #616161; padding: 1px 8px; "
                "border-radius: 2px; font-size: 11px; font-weight: bold; font-family: Consolas; }"
            )
        elif mode_text == "VISUAL":
            self.vim_mode_label.setText("-- VISUAL --")
            self.vim_mode_label.setStyleSheet(
                "QLabel { color: #1E1E1E; background-color: #FFB74D; padding: 1px 8px; "
                "border-radius: 2px; font-size: 11px; font-weight: bold; font-family: Consolas; }"
            )
        elif mode_text.startswith(":"):
            self.vim_mode_label.setText(mode_text)
            self.vim_mode_label.setStyleSheet(
                "QLabel { color: #FFFFFF; background-color: #333333; padding: 1px 8px; "
                "border-radius: 2px; font-size: 11px; font-weight: bold; font-family: Consolas; }"
            )

    def _on_manual_toggle(self):
        """用户手动切换发送/匹配复选框时，同步性质下拉为「自定义」"""
        send = self.send_enabled.isChecked()
        match = self.match_enabled.isChecked()
        if send and match:
            current = self.nature_combo.currentText()
            if current not in ("发送帧", "自定义"):
                self.nature_combo.blockSignals(True)
                self.nature_combo.setCurrentText("发送帧")
                self.nature_combo.blockSignals(False)
        elif not send and not match:
            current = self.nature_combo.currentText()
            if current not in ("纯等待", "自定义"):
                self.nature_combo.blockSignals(True)
                self.nature_combo.setCurrentText("纯等待")
                self.nature_combo.blockSignals(False)

    def _on_ok(self):
        name = self.name_input.text().strip()
        frame = self.frame_input.text().strip()
        nature = self.nature_combo.currentText()
        send_enabled = self.send_enabled.isChecked()
        match_enabled = self.match_enabled.isChecked()
        script_kind = (
            "python" if nature == "Python脚本" else ("lua" if nature == "Lua脚本" else "")
        )
        is_lua = script_kind == "lua"
        if not name:
            QMessageBox.warning(self, "输入错误", "名称不能为空")
            return
        if is_lua:
            script = self.script_input.toPlainText().strip()
            if not script:
                QMessageBox.warning(self, "输入错误", "Lua 脚本不能为空")
                return
            if not LUA_AVAILABLE:
                QMessageBox.warning(
                    self, "依赖缺失", "lupa 库未安装，请运行: pip install lupa"
                )
                return
        elif script_kind == "python":
            script = self.script_input.toPlainText().strip()
            if not script:
                QMessageBox.warning(self, "输入错误", "Python 脚本不能为空")
                return
        else:
            script = ""
            if send_enabled and not frame:
                QMessageBox.warning(self, "输入错误", "发送帧模式下帧内容不能为空")
                return
        self._result = {
            "name": name,
            "frame_hex": frame if not is_lua else "",
            "match_rule": self.match_input.text().strip(),
            "match_mode": self.mode_combo.currentText(),
            "timeout_ms": self.timeout_spin.value(),
            "send_enabled": send_enabled if not is_lua else False,
            "match_enabled": match_enabled if not is_lua else False,
            "response_frame": self.response_input.text().strip(),
            "persistent": nature == "后台监听",
            "is_lua_script": is_lua,
            "script_kind": script_kind,
            "script": script,
            "repeat_count": coerce_repeat_count(self.repeat_spin.value()),
            "verdict": self._verdict,
        }
        self.accept()

    def get_result(self) -> dict[str, Any] | None:
        return self._result


class LogParseDialog(QDialog):
    """「解析日志」对话框：输入日志/报文 → 按当前协议输出**纯文字**解析。

    用户口径（2026-12-14）：测试方案页要能按当前协议把收到的日志报文解析成
    纯文字（便于贴进记录/报告）。输入既可以是带时间戳的日志行，也可以是单帧 hex。
    """

    def __init__(self, text: str, render_fn, parent=None):
        super().__init__(parent)
        self._render_fn = render_fn
        self.setWindowTitle("解析日志 / 收发报文（纯文字）")
        self.resize(920, 620)

        layout = QVBoxLayout(self)
        layout.setSpacing(6)
        layout.setContentsMargins(10, 10, 10, 10)

        layout.addWidget(QLabel("输入（发送/接收的日志行或 HEX 报文，按当前协议解析）："))
        self.input_edit = QPlainTextEdit()
        self.input_edit.setPlainText(str(text or ""))
        self.input_edit.setFixedHeight(110)
        self.input_edit.setPlaceholderText(
            "粘贴日志行或 68 … 16 的十六进制报文；带时间戳/前缀的日志行会先剥离前缀"
        )
        self.input_edit.setFont(QFont("Consolas", 9))
        layout.addWidget(self.input_edit)

        btn_row = QHBoxLayout()
        self.btn_run = QPushButton("解析")
        set_btn(self.btn_run, "primary")
        self.btn_run.clicked.connect(self._run)
        btn_row.addWidget(self.btn_run)

        self.btn_copy = QPushButton("复制结果")
        self.btn_copy.clicked.connect(self._copy)
        btn_row.addWidget(self.btn_copy)

        btn_row.addStretch()
        self.btn_close = QPushButton("关闭")
        self.btn_close.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_close)
        layout.addLayout(btn_row)

        self.result_edit = QPlainTextEdit()
        self.result_edit.setReadOnly(True)
        self.result_edit.setFont(QFont("Consolas", 9))
        layout.addWidget(self.result_edit, 1)

        if self.input_edit.toPlainText().strip():
            self._run()

    def _run(self):
        text = self.input_edit.toPlainText()
        if not text.strip():
            self.result_edit.setPlainText("（请输入日志或报文）")
            return
        if self._render_fn is None:
            self.result_edit.setPlainText(
                "（未注入解析器：该页面未接主窗口的协议解析能力）"
            )
            return
        try:
            self.result_edit.setPlainText(self._render_fn(text) or "")
        except Exception as exc:  # noqa: BLE001 —— 解析失败要给可读原因，不能崩页面
            self.result_edit.setPlainText(f"解析失败：{exc}")

    def _copy(self):
        from PySide6.QtWidgets import QApplication

        QApplication.clipboard().setText(self.result_edit.toPlainText())


# ----------------------------------------------------------------------
# 日志窗口：自动滚动 / 搜索（用户口径 2026-12-15：日志窗口要能搜索、能选滚动与否）
# ----------------------------------------------------------------------
LOG_SEARCH_MAX_HITS = 2000          # 命中上限（防御超长日志把 UI 拖死）


def log_search_hits(text: str, needle: str, case_sensitive: bool = False) -> list:
    """返回 ``needle`` 在 ``text`` 中所有**不重叠**命中的 ``(start, end)``。

    空 needle / 空文本 ⇒ 空列表；命中数上限 :data:`LOG_SEARCH_MAX_HITS`。
    纯函数（无 Qt），便于单测。
    """
    hits: list = []
    if not text or not needle:
        return hits
    hay = text if case_sensitive else text.lower()
    pat = needle if case_sensitive else needle.lower()
    start = 0
    while len(hits) < LOG_SEARCH_MAX_HITS:
        i = hay.find(pat, start)
        if i < 0:
            break
        hits.append((i, i + len(pat)))
        start = i + len(pat)
    return hits


def clamp_search_index(index: int, total: int) -> int:
    """把命中下标夹到 ``[0, total-1]``（越界/负数按环回）；``total<=0`` 返回 0。"""
    if total <= 0:
        return 0
    return int(index) % int(total)


def load_log_ui_state(path=None) -> dict:
    """读日志窗口 UI 偏好（``{"autoscroll": bool, "search_case": bool}``）。

    文件缺失 / 坏 JSON / 非对象 / 字段类型不对 ⇒ 回落空字典（调用方用默认值），不抛异常。
    """
    p = Path(path) if path else Path(data_path("test_plan_log_ui.json"))
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict = {}
    if isinstance(data.get("autoscroll"), bool):
        out["autoscroll"] = data["autoscroll"]
    if isinstance(data.get("search_case"), bool):
        out["search_case"] = data["search_case"]
    return out


def save_log_ui_state(state: dict, path=None) -> None:
    """原子写日志窗口 UI 偏好（失败静默：偏好丢了不影响测试流程）。"""
    p = Path(path) if path else Path(data_path("test_plan_log_ui.json"))
    payload = {
        "autoscroll": bool((state or {}).get("autoscroll", True)),
        "search_case": bool((state or {}).get("search_case", False)),
    }
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        from atomic_io import atomic_write_json

        atomic_write_json(p, payload)
    except Exception:  # noqa: BLE001 —— 偏好写失败不影响测试
        pass


class FloatingLogWindow(QWidget):
    """「测试日志」浮动窗口（顶层 QWidget，**无父**，可拖到主窗口之外）。

    用户口径（2026-12-14）：测试日志窗口可以浮动拖动到主窗口（左/右/下），也能拖到
    主窗口外，方便一边看设备/台体一边核对测试流程。

    实现要点：
    - `log_edit` **本体**搬进本窗口（不是复制文本）—— 浮动前后是同一个控件、同一条
      滚动位置与内容，测试日志的写入方（`_append_log_line`）无需感知是否浮动；
    - 关闭本窗口 = 停靠回页面（发 `dock_requested`，由页面把 `log_edit` 搬回布局），
      不销毁日志内容；
    - 真正销毁时先让页面把 `log_edit` 搬走，再 `deleteLater()`，避免子控件随窗口被删。
    """

    dock_requested = Signal()

    def __init__(self, log_widget: QWidget):
        super().__init__(None)  # 无父：独立顶层窗口，可移出主窗口
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.setWindowTitle("测试日志 — 测试方案（可拖出主窗口）")
        self.resize(860, 460)

        self._log_widget = log_widget
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        row = QHBoxLayout()
        hint = QLabel("可拖动到主窗口外任意位置（左 / 右 / 下）；关闭本窗口即停靠回页面")
        hint.setStyleSheet("color: #666666; font-size: 12px;")
        row.addWidget(hint)
        row.addStretch()
        self.btn_dock = QPushButton("停靠回页面")
        self.btn_dock.setToolTip("把测试日志放回「测试方案」页（内容不丢）")
        self.btn_dock.clicked.connect(self.dock_requested.emit)
        row.addWidget(self.btn_dock)
        layout.addLayout(row)

        layout.addWidget(log_widget, 1)

    def closeEvent(self, event):  # noqa: N802 —— Qt 命名
        """关闭即停靠（先让页面搬走 log_edit，再隐藏本窗口）。"""
        self.dock_requested.emit()
        event.accept()


class _TestPlanTable(ZoomableTableWidget):
    """测试方案表格：行高下限保护（容纳单元格控件），且不被主题刷新压小。

    主题切换时 ``ThemeManager._refresh_table_fonts()`` 会对所有
    ``ZoomableTableWidget`` 调 :meth:`refresh_qss_font`，那里把默认行高设为
    ``fm.height() + 6``（约 20~24px）——比单元格里的 ``QComboBox``/
    ``QPushButton`` 实际高度更小，控件就会压到相邻行。

    这里在「主题刷新 / Ctrl+滚轮缩放」之后把行高抬回实测下限
    （``_fit_table_row_heights`` 写入），避免重新压回 ``fm.height()+6``；
    ``gui_utils.zoomable`` 本身不改。
    """

    def __init__(self, *args, **kwargs):
        self._min_row_height = _ROW_HEIGHT_FLOOR
        super().__init__(*args, **kwargs)

    def set_min_row_height(self, px: int, reset: bool = False) -> None:
        """设置行高下限；``reset=True`` 时直接把默认行高设为该值。"""
        self._min_row_height = max(6, int(px))
        vh = self.verticalHeader()
        if reset or vh.defaultSectionSize() < self._min_row_height:
            vh.setDefaultSectionSize(self._min_row_height)

    def refresh_qss_font(self):
        super().refresh_qss_font()
        self.set_min_row_height(getattr(self, "_min_row_height", _ROW_HEIGHT_FLOOR))

    def _apply_zoom(self, factor: float):
        super()._apply_zoom(factor)
        self.set_min_row_height(getattr(self, "_min_row_height", _ROW_HEIGHT_FLOOR))


class TestPlanWidget(QWidget):
    """测试方案页面Widget"""

    # 当帧被添加到测试方案时发出（供外部日志或联动）
    item_added = Signal(str, str)  # name, frame_hex

    def __init__(self, parent=None, file_path: Path | None = None,
                 log_ui_path: Path | None = None):
        super().__init__(parent)
        self._file_path = file_path or TEST_PLAN_PATH
        # 日志窗口 UI 偏好（自动滚动 / 搜索区分大小写）；测试可注入临时路径
        self._log_ui_path = Path(log_ui_path) if log_ui_path else Path(
            data_path("test_plan_log_ui.json"))
        self._cases: list[dict] = [coerce_case({"name": "默认测试用例"})]
        self._current_case_id = self._cases[0]["id"]
        self._items: list[dict[str, Any]] = self._cases[0]["steps"]
        self._flow_dark = False
        # 多用例批量执行队列（勾选的用例依次跑完各自轮次）
        self._run_queue: list[str] = []
        self._run_queue_index: int = -1
        self._serial_worker = None
        self._current_test_index: int = -1
        self._testing: bool = False
        self._stop_requested: bool = False
        self._wait_timer: QTimer = None
        self._waiting_for_response: bool = False
        self._any_frame_received: bool = False
        self._test_start_time: datetime | None = None  # 测试开始时间
        self._test_end_time: datetime | None = None  # 测试结束时间
        self._test_vars: dict[str, Any] = {}  # Lua 脚本共享变量
        self._lua_engine = None  # 当前运行的 Lua 引擎
        self._dark = False        # 当前是否深色主题（restyle_for_theme 的唯一写入点）
        # 日志/报文解析回调（主窗口注入；None = 未注入，只提示不报错）
        self._parse_provider = None
        # 最近一次收到的报文（hex，无空格）——「解析日志」在选中行无响应帧时用它
        self._last_received_hex = ""
        # 判决条件：主窗口注入「报文 hex → 解析器结构化结果」回调（None = 未注入）
        self._parse_dict_provider = None
        # Python 脚本引擎（当前正在跑的实例；停止/收尾要 request_stop）
        self._python_engine = None
        # 轮次执行状态（整表 N 轮 + 条目重复次数 + 轮间间隔）
        self._round_count = ROUND_COUNT_DEFAULT
        self._round_gap_ms = ROUND_GAP_MS_DEFAULT
        self._round_total = ROUND_COUNT_DEFAULT
        self._round_index = 0
        self._attempt_index = 0
        self._attempt_total = 1
        self._round_started_at: datetime | None = None
        self._round_gap_timer: QTimer | None = None
        # 流程图控制状态（每轮重置）：循环次数、跳转计数、上一步测试结果
        self._flow_loop_state: dict[str, dict] = {}
        self._flow_transitions: int = 0
        self._last_step_result: str = "未测"
        self._run_history: list[dict] = []
        self._round_stats: list[dict] = []
        self._attempt_started_at: datetime | None = None
        # 最近一次发出的报文（hex，无空格）——同上，接收帧与发送帧都没有时用它
        self._last_sent_hex = ""
        # 测试日志：自动保存（LogFileWriter）与浮动窗口
        self._log_writer = None          # serial_tool_widget.LogFileWriter（惰性 import）
        self._log_auto_save = True       # 用户口径：默认开启，方便事后核查
        self._log_last_path = ""
        self._log_layout = None          # 「测试日志」组内布局（浮动/停靠时搬控件用）
        self._float_log = None           # FloatingLogWindow 实例（None = 已停靠）
        # 日志窗口：自动滚动 + 搜索状态（用户口径 2026-12-15）
        self._log_autoscroll = True
        self._log_search_hits: list = []
        self._log_search_index = 0
        self._log_search_selections: list = []   # QTextEdit.ExtraSelection（值类型，须持引用）
        self.setup_ui()

    # ------------------------------------------------------------------
    # UI 构建
    # ------------------------------------------------------------------
    def setup_ui(self):
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        self.stack = QStackedWidget()
        root_layout.addWidget(self.stack)

        # ---- 用例列表页（只显示用例，不显示步骤）----
        self.case_list_page = self._build_case_list_page()
        self.stack.addWidget(self.case_list_page)

        # ---- 用例编辑页（步骤表格 / 流程图）----
        self.editor_page = QWidget()
        main_layout = QVBoxLayout(self.editor_page)
        main_layout.setSpacing(6)
        main_layout.setContentsMargins(6, 6, 6, 6)

        editor_bar = QHBoxLayout()
        editor_bar.setSpacing(8)
        self.btn_back_cases = QPushButton("← 返回用例列表")
        self.btn_back_cases.setToolTip("返回测试用例列表（用例步骤会自动保存）")
        set_btn_icon(self.btn_back_cases, "open_file")
        self.btn_back_cases.clicked.connect(self._back_to_case_list)
        editor_bar.addWidget(self.btn_back_cases)

        self.lbl_case_title = QLabel("")
        title_font = QFont()
        title_font.setPointSize(11)
        title_font.setBold(True)
        self.lbl_case_title.setFont(title_font)
        editor_bar.addWidget(self.lbl_case_title)
        editor_bar.addStretch()

        self.btn_view_table = QPushButton("表格视图")
        self.btn_view_table.setCheckable(True)
        self.btn_view_table.setChecked(True)
        self.btn_view_table.setToolTip("以表格方式编辑步骤")
        self.btn_view_table.clicked.connect(lambda: self._switch_view("table"))
        editor_bar.addWidget(self.btn_view_table)

        self.btn_view_flow = QPushButton("流程图视图")
        self.btn_view_flow.setCheckable(True)
        self.btn_view_flow.setToolTip(
            "以流程图方式编辑步骤：\n"
            "· 从左侧面板拖入步骤类型到画布即可添加\n"
            "· 点击节点右上角 ▶ 按钮直接单步运行该步骤\n"
            "· 上下拖动节点调整执行顺序\n"
            "· 双击节点编辑，右键/Delete 删除，F5 单步运行"
        )
        self.btn_view_flow.clicked.connect(lambda: self._switch_view("flow"))
        editor_bar.addWidget(self.btn_view_flow)
        main_layout.addLayout(editor_bar)

        # ---- 顶部按钮工具栏 ----
        toolbar = QHBoxLayout()
        toolbar.setSpacing(6)

        self.btn_add = QPushButton("添加")
        self.btn_add.setToolTip("手动添加测试项")
        set_btn_icon(self.btn_add, "add")
        self.btn_add.clicked.connect(self._on_add_item)
        toolbar.addWidget(self.btn_add)

        self.btn_insert_item = QPushButton("插入步骤")
        self.btn_insert_item.setToolTip(
            "在选中步骤之后插入新步骤（未选中则追加到末尾）；\n"
            "流程图里也可把左侧步骤类型拖到某个节点上，插入到该节点之后"
        )
        set_btn_icon(self.btn_insert_item, "add")
        self.btn_insert_item.clicked.connect(self._on_insert_item)
        toolbar.addWidget(self.btn_insert_item)

        self.btn_del = QPushButton("删除")
        self.btn_del.setToolTip("删除选中的测试项")
        set_btn_icon(self.btn_del, "delete")
        self.btn_del.clicked.connect(self._on_delete_item)
        toolbar.addWidget(self.btn_del)

        self.btn_up = QPushButton("上移")
        self.btn_up.setToolTip("将选中项上移")
        set_btn_icon(self.btn_up, "up")
        self.btn_up.clicked.connect(self._on_move_up)
        toolbar.addWidget(self.btn_up)

        self.btn_down = QPushButton("下移")
        self.btn_down.setToolTip("将选中项下移")
        set_btn_icon(self.btn_down, "down")
        self.btn_down.clicked.connect(self._on_move_down)
        toolbar.addWidget(self.btn_down)

        toolbar.addSpacing(8)

        self.btn_edit_item = QPushButton("编辑选中")
        self.btn_edit_item.setToolTip("编辑当前选中行的测试项/流程节点")
        set_btn_icon(self.btn_edit_item, "edit")
        self.btn_edit_item.clicked.connect(self._on_edit_item)
        toolbar.addWidget(self.btn_edit_item)

        # 「解析日志」：按当前协议把日志/响应报文解析成纯文字（用户口径 2026-12-14）
        self.btn_parse_log = QPushButton("解析日志")
        self.btn_parse_log.setToolTip(
            "按当前协议把发送/接收报文解析成纯文字：\n"
            "· 选中行有「响应帧」则解析它（没有则用该行的发送帧）；\n"
            "· 都没有时解析最近一次收到/发出的报文。\n"
            "支持带时间戳/前缀的日志行（先剥离前缀再提取帧）；\n"
            "外层结果里出现完整内嵌 645/698 报文时会继续展开"
        )
        set_btn_icon(self.btn_parse_log, "search")
        self.btn_parse_log.clicked.connect(self._on_parse_log)
        toolbar.addWidget(self.btn_parse_log)

        toolbar.addStretch()
        toolbar_hint = QLabel("步骤编辑：添加/删除/排序/双击编辑；启动测试等运行控制请返回用例列表")
        toolbar_hint.setStyleSheet("color: #888888; font-size: 11px;")
        toolbar.addWidget(toolbar_hint)
        main_layout.addLayout(toolbar)

        # ---- 提示说明 ----
        hint_label = QLabel(
            "提示：匹配规则中的 <b>XX</b> 表示通配符（不判断该字节），可直接双击编辑规则修改需要匹配的报文内容；"
            "匹配模式选 <b>HEX包含</b> 时只要求响应报文<b>包含</b>该规则子串即判通过（长度可不等）"
        )
        hint_label.setStyleSheet("color: #666666; font-size: 12px; padding: 2px 4px;")
        main_layout.addWidget(hint_label)

        # ---- 测试项表格 ----
        self.table = _TestPlanTable()
        self.table.setColumnCount(12)
        self.table.setHorizontalHeaderLabels(
            [
                "序号",
                "名称",
                "帧内容",
                "操作",
                "发送",
                "状态",
                "启用匹配",
                "匹配规则",
                "匹配模式",
                "测试结果",
                "超时(ms)",
                "响应帧",
            ]
        )
        # 表格复选框样式（颜色随主题；见 _apply_table_check_style）
        self._apply_table_check_style()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        # 默认列宽（唯一来源 _DEFAULT_COL_WIDTHS；建完表后按表头/控件再适配）
        for col, width in enumerate(_DEFAULT_COL_WIDTHS):
            self.table.setColumnWidth(col, width)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(
            QTableWidget.DoubleClicked | QTableWidget.EditKeyPressed
        )
        table_font = QFont()
        table_font.setPointSize(8)
        self.table.setFont(table_font)
        self.table.verticalHeader().setDefaultSectionSize(_ROW_HEIGHT_FLOOR)
        self.table.itemChanged.connect(self._on_table_item_changed)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._on_table_context_menu)
        # 空表时也先把列宽按表头文字适配（新行进表后再按控件校正）
        self._fit_table_layout()

        # ---- 表格视图 / 流程图视图（共用同一份 _items 数据）----
        self.flow_palette = StepPalette()
        self.flow_palette.add_requested.connect(self._on_flow_add)
        self.flow_view = StepFlowView(dark=self._flow_dark)
        self.flow_view.order_changed.connect(self._on_flow_reorder)
        self.flow_view.edit_requested.connect(self._on_flow_edit)
        self.flow_view.delete_requested.connect(self._on_flow_delete)
        self.flow_view.add_requested.connect(self._on_flow_add)
        self.flow_view.run_requested.connect(self._on_flow_run)
        self.flow_view.layout_changed.connect(self._on_flow_layout_changed)
        self.flow_view.insert_requested.connect(self._on_flow_insert)
        self.flow_view.insert_step_requested.connect(self._on_flow_insert_after)

        flow_page = QWidget()
        flow_layout = QHBoxLayout(flow_page)
        flow_layout.setContentsMargins(0, 0, 0, 0)
        flow_layout.setSpacing(6)
        flow_side = QVBoxLayout()
        flow_side.setSpacing(4)
        flow_hint = QLabel(
            "步骤类型\n拖到空白=追加末尾\n拖到节点=插入其后\n\n"
            "节点右上角 ▶ \n点击直接单步运行"
        )
        flow_hint.setStyleSheet("color: #666666; font-size: 11px;")
        flow_side.addWidget(flow_hint)
        self.btn_run_flow_step = QPushButton("▶ 运行选中步骤")
        self.btn_run_flow_step.setToolTip(
            "单步运行当前选中的流程节点（F5）：\n"
            "· 普通步骤：发送/等待并判定该步结果，不影响后续步骤\n"
            "· 条件/循环节点：单独求值一次并显示判定结果与跳转目标"
        )
        set_btn(self.btn_run_flow_step, "success")
        self.btn_run_flow_step.clicked.connect(self._on_flow_run_selected)
        flow_side.addWidget(self.btn_run_flow_step)

        layout_row = QHBoxLayout()
        layout_row.setSpacing(4)
        layout_row.addWidget(QLabel("布局:"))
        self.flow_layout_combo = QComboBox()
        for _label, _cols in (("自动", 0), ("1 列", 1), ("2 列", 2), ("3 列", 3), ("4 列", 4)):
            self.flow_layout_combo.addItem(_label, _cols)
        self.flow_layout_combo.setToolTip(
            "默认规律排列（自动：步骤少单列、中等两列、多步骤三列）；\n"
            "选中固定列数会立即均匀重排；拖拽节点后可自由摆放"
        )
        self.flow_layout_combo.currentIndexChanged.connect(
            self._on_flow_layout_mode_changed
        )
        layout_row.addWidget(self.flow_layout_combo, 1)
        flow_side.addLayout(layout_row)

        self.btn_flow_tidy = QPushButton("整齐排列")
        self.btn_flow_tidy.setToolTip("按当前列数设置重新均匀排列全部节点（之后仍可自由拖动）")
        self.btn_flow_tidy.clicked.connect(self._on_flow_tidy)
        flow_side.addWidget(self.btn_flow_tidy)

        flow_side.addWidget(self.flow_palette, 1)
        flow_layout.addLayout(flow_side)
        flow_layout.addWidget(self.flow_view, 1)

        self.view_stack = QStackedWidget()
        self.view_stack.addWidget(self.table)
        self.view_stack.addWidget(flow_page)
        main_layout.addWidget(self.view_stack, 1)

        # ---- 轮次统计（默认折叠：长跑时逐轮留证，用于定位「第几轮开始坏」）----
        self.round_section = CollapsibleSection(
            "轮次统计", expanded=False, key="test_plan_rounds"
        )
        round_body = QWidget()
        round_layout = QVBoxLayout(round_body)
        round_layout.setContentsMargins(0, 0, 0, 0)
        self.round_table = QTableWidget(0, 7)
        self.round_table.setHorizontalHeaderLabels(
            ["轮次", "开始", "耗时(s)", "通过", "失败", "超时", "首个失败项"]
        )
        round_header = self.round_table.horizontalHeader()
        round_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for col, width in enumerate(_ROUND_COL_WIDTHS):
            self.round_table.setColumnWidth(col, width)
        self.round_table.verticalHeader().setVisible(False)
        self.round_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.round_table.setAlternatingRowColors(True)
        self.round_table.setMaximumHeight(160)
        round_layout.addWidget(self.round_table)
        round_tools = QHBoxLayout()
        round_tools.addStretch()
        self.btn_clear_rounds = QPushButton("清空统计")
        self.btn_clear_rounds.setToolTip("清空轮次统计表（不影响测试结果与日志）")
        set_btn_icon(self.btn_clear_rounds, "clear")
        self.btn_clear_rounds.clicked.connect(self._on_clear_round_stats)
        round_tools.addWidget(self.btn_clear_rounds)
        round_layout.addLayout(round_tools)
        self.round_section.content_layout().addWidget(round_body)
        main_layout.addWidget(self.round_section, 0)

        # ---- 日志输出区 ----
        log_group = QGroupBox("测试日志")
        self.log_group = log_group
        log_layout = QVBoxLayout(log_group)
        log_layout.setContentsMargins(4, 4, 4, 4)
        self._log_layout = log_layout          # 浮动/停靠时把 log_panel 搬来搬去

        # 整个日志面板（工具条 + 搜索条 + 文本框）一起浮动/停靠 ——
        # 只搬 log_edit 会让「搜索/自动滚动」留在页面里，浮动后不可用。
        self.log_panel = QWidget(log_group)
        panel = QVBoxLayout(self.log_panel)
        panel.setContentsMargins(0, 0, 0, 0)
        panel.setSpacing(4)

        # 日志工具条：浮动 / 自动保存 / 自动滚动 / 新建 / 目录 / 状态
        log_tools = QHBoxLayout()
        log_tools.setSpacing(6)

        self.btn_float_log = QPushButton("浮动")
        self.btn_float_log.setToolTip(
            "把测试日志弹出为**独立窗口**：可拖动到主窗口左/右/下方，也能拖到主窗口外；\n"
            "关闭该窗口即停靠回页面（内容与滚动位置都不丢）"
        )
        set_btn_icon(self.btn_float_log, "float")
        self.btn_float_log.clicked.connect(self._on_toggle_float_log)
        log_tools.addWidget(self.btn_float_log)

        self.chk_log_autosave = QCheckBox("自动保存")
        self.chk_log_autosave.setChecked(True)
        self.chk_log_autosave.setToolTip(
            "把「测试日志」逐行写入日志文件（与界面完全一致），默认开启，方便事后核查流程与结果；\n"
            "文件位置：数据目录 Output/test_plan_<时间戳>.log"
        )
        self.chk_log_autosave.toggled.connect(self._on_log_autosave_toggled)
        log_tools.addWidget(self.chk_log_autosave)

        self.chk_log_autoscroll = QCheckBox("自动滚动")
        self.chk_log_autoscroll.setChecked(True)
        self.chk_log_autoscroll.setToolTip(
            "勾选：新日志到达时自动滚到最新一行（默认）；\n"
            "取消：保持当前查看位置，方便回看/对照早期日志（搜索定位仍会滚动到命中处）"
        )
        self.chk_log_autoscroll.toggled.connect(self._on_log_autoscroll_toggled)
        log_tools.addWidget(self.chk_log_autoscroll)

        self.btn_new_log = QPushButton("新建日志")
        self.btn_new_log.setToolTip(
            "一键新建日志文件（按当前时间命名，如 test_plan_20261214_162530.log）：\n"
            "先给当前文件写尾（结束时间/行数）再立刻切到新文件，旧文件保留；\n"
            "未开「自动保存」时点它会自动开启"
        )
        set_btn_icon(self.btn_new_log, "add")
        self.btn_new_log.clicked.connect(self._on_new_log_file)
        log_tools.addWidget(self.btn_new_log)

        self.btn_open_log_dir = QPushButton("打开日志目录")
        self.btn_open_log_dir.setToolTip("在资源管理器中打开自动保存的日志目录")
        set_btn_icon(self.btn_open_log_dir, "folder")
        self.btn_open_log_dir.clicked.connect(self._on_open_log_dir)
        log_tools.addWidget(self.btn_open_log_dir)

        self.lbl_log_state = QLabel("")
        self.lbl_log_state.setStyleSheet("color: #2E7D32; font-size: 11px;")
        log_tools.addWidget(self.lbl_log_state)
        log_tools.addStretch()
        panel.addLayout(log_tools)

        # ---- 日志搜索条（Ctrl+F 聚焦；Enter 下一处 / Shift+Enter 上一处；Esc 清空） ----
        search_row = QHBoxLayout()
        search_row.setSpacing(6)
        self.edit_log_search = QLineEdit()
        self.edit_log_search.setPlaceholderText(
            "搜索日志（Ctrl+F 聚焦；F3 下一处 / Shift+F3 上一处；Esc 清空）")
        self.edit_log_search.setToolTip(
            "Ctrl+F 聚焦搜索框\n"
            "F3 / Enter / Ctrl+G / Alt+↓：下一处\n"
            "Shift+F3 / Shift+Enter / Ctrl+Shift+G / Alt+↑：上一处\n"
            "搜索框内 ↑ / ↓：上一处 / 下一处\n"
            "Esc：清空并清除高亮（全部命中黄色高亮，当前命中橙色）")
        self.edit_log_search.setClearButtonEnabled(True)
        self.edit_log_search.setMaximumWidth(360)
        self.edit_log_search.textChanged.connect(self._on_log_search_changed)
        self.edit_log_search.installEventFilter(self)
        search_row.addWidget(self.edit_log_search)

        self.btn_log_find_prev = QPushButton("上一处")
        self.btn_log_find_prev.setToolTip(
            "跳到上一处命中（Shift+F3 / Shift+Enter / Ctrl+Shift+G / Alt+↑）")
        self.btn_log_find_prev.clicked.connect(self._on_log_search_prev)
        search_row.addWidget(self.btn_log_find_prev)

        self.btn_log_find_next = QPushButton("下一处")
        self.btn_log_find_next.setToolTip(
            "跳到下一处命中（F3 / Enter / Ctrl+G / Alt+↓）")
        self.btn_log_find_next.clicked.connect(self._on_log_search_next)
        search_row.addWidget(self.btn_log_find_next)

        self.chk_log_search_case = QCheckBox("区分大小写")
        self.chk_log_search_case.setToolTip("默认不区分大小写；勾选后按原文精确匹配")
        self.chk_log_search_case.toggled.connect(self._on_log_search_case_toggled)
        search_row.addWidget(self.chk_log_search_case)

        self.lbl_log_search_count = QLabel("")
        self.lbl_log_search_count.setToolTip("当前命中 / 总命中（最多统计 2000 处）")
        search_row.addWidget(self.lbl_log_search_count)
        search_row.addStretch()
        panel.addLayout(search_row)

        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setMaximumBlockCount(500)
        self.log_edit.setToolTip(
            "日志（只读）。Ctrl+F 搜索；F3 下一处 / Shift+F3 上一处"
            "（全部命中黄色高亮，当前命中橙色）")
        self.log_edit.installEventFilter(self)
        self.log_edit.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.log_edit.customContextMenuRequested.connect(self._on_log_context_menu)
        log_font = QFont("Consolas", 9)
        self.log_edit.setFont(log_font)
        panel.addWidget(self.log_edit, 1)
        log_layout.addWidget(self.log_panel, 1)
        # 日志面板放在最外层底部：用例列表页（运行测试）与步骤编辑页都可见
        log_group.setMinimumHeight(150)
        root_layout.addWidget(log_group, 0)
        root_layout.setStretchFactor(self.stack, 1)
        root_layout.setStretchFactor(log_group, 0)
        main_layout.setStretchFactor(self.view_stack, 1)
        for _host in (self.log_panel, self.log_edit):
            _sc = QShortcut(QKeySequence.StandardKey.Find, _host)
            _sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            _sc.activated.connect(self._focus_log_search)
        # 命中上下切换快捷键（挂在 log_panel：焦点在面板内任意控件都生效，浮动时随面板一起生效）
        for _seq, _slot in (
            (QKeySequence(Qt.Key.Key_F3), self._on_log_search_next),
            (QKeySequence("Shift+F3"), self._on_log_search_prev),
        ):
            _sc = QShortcut(_seq, self.log_panel)
            _sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            _sc.activated.connect(_slot)

        # ---- 超时定时器 ----
        self._wait_timer = QTimer(self)
        self._wait_timer.setSingleShot(True)
        self._wait_timer.timeout.connect(self._on_test_timeout)

        # 日志窗口偏好（自动滚动 / 区分大小写）
        self._load_log_ui_state()

        self.stack.addWidget(self.editor_page)
        self.stack.setCurrentWidget(self.case_list_page)

        # 自动加载上次方案（含多用例）
        self._auto_load()
        self._refresh_case_list()
        self._update_case_title()
        self._unify_page_button_heights()

    # ------------------------------------------------------------------
    # 用例列表页 / 用例切换
    # ------------------------------------------------------------------
    _PAGE_BUTTON_ATTRS = (
        "btn_new_case", "btn_open_case", "btn_rename_case", "btn_dup_case",
        "btn_del_case", "btn_import_case", "btn_export_case",
        "btn_start", "btn_stop", "btn_case_all", "btn_case_none",
        "btn_clear_bg", "btn_clear_results", "btn_export_report",
        "btn_run_flow_step", "btn_flow_tidy",
    )

    def _unify_page_button_heights(self) -> None:
        """统一样例页/运行控制条/流程侧栏按钮高度，避免混用 sm 造成高低不齐。"""
        buttons = [
            getattr(self, name) for name in self._PAGE_BUTTON_ATTRS
            if getattr(self, name, None) is not None
        ]
        if not buttons:
            return
        font_h = max(b.fontMetrics().height() for b in buttons)
        target = max(28, int(font_h) + 12)
        for btn in buttons:
            btn.setMinimumHeight(target)
            btn.setMaximumHeight(target)
        for name in ("lbl_bg_status", "lbl_round_status"):
            lbl = getattr(self, name, None)
            if lbl is not None:
                lbl.setMinimumHeight(target)
                lbl.setMaximumHeight(target)

    def _build_case_list_page(self) -> QWidget:
        """构建测试用例列表页：只列用例，不直接列步骤。"""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        title = QLabel("测试用例列表")
        title_font = QFont()
        title_font.setPointSize(12)
        title_font.setBold(True)
        title.setFont(title_font)
        bar.addWidget(title)
        self.lbl_case_summary = QLabel("共 0 个用例")
        self.lbl_case_summary.setStyleSheet("color: #666666; font-size: 11px;")
        bar.addWidget(self.lbl_case_summary)
        bar.addStretch()

        self.btn_new_case = QPushButton("新建用例")
        self.btn_new_case.setToolTip("新建一个测试用例并进入步骤编辑")
        set_btn(self.btn_new_case, "primary")
        set_btn_icon(self.btn_new_case, "add")
        self.btn_new_case.clicked.connect(self._on_new_case)
        bar.addWidget(self.btn_new_case)

        self.btn_open_case = QPushButton("打开编辑")
        self.btn_open_case.setToolTip("打开选中的测试用例（也可双击用例行）")
        set_btn_icon(self.btn_open_case, "edit")
        self.btn_open_case.clicked.connect(self._on_open_selected_case)
        bar.addWidget(self.btn_open_case)

        self.btn_rename_case = QPushButton("重命名")
        self.btn_rename_case.setToolTip("修改选中的测试用例名称")
        self.btn_rename_case.clicked.connect(self._on_rename_case)
        bar.addWidget(self.btn_rename_case)

        self.btn_dup_case = QPushButton("复制用例")
        self.btn_dup_case.setToolTip("复制选中的测试用例（含全部步骤）")
        self.btn_dup_case.clicked.connect(self._on_duplicate_case)
        bar.addWidget(self.btn_dup_case)

        self.btn_del_case = QPushButton("删除用例")
        self.btn_del_case.setToolTip("删除选中的测试用例")
        set_btn(self.btn_del_case, "danger")
        set_btn_icon(self.btn_del_case, "delete")
        self.btn_del_case.clicked.connect(self._on_delete_case)
        bar.addWidget(self.btn_del_case)

        bar.addSpacing(8)
        self.btn_import_case = QPushButton("导入方案")
        self.btn_import_case.setToolTip("从 JSON 导入：新格式可包含多个用例，旧格式作为新用例追加")
        set_btn_icon(self.btn_import_case, "open_file")
        self.btn_import_case.clicked.connect(self._on_import)
        bar.addWidget(self.btn_import_case)

        self.btn_export_case = QPushButton("导出方案")
        self.btn_export_case.setToolTip("导出选中的测试用例到 JSON")
        set_btn_icon(self.btn_export_case, "export")
        self.btn_export_case.clicked.connect(self._on_export)
        bar.addWidget(self.btn_export_case)
        layout.addLayout(bar)
        # 兼容旧属性名（导出/导入当前用例）
        self.btn_export = self.btn_export_case
        self.btn_import = self.btn_import_case

        # ---- 运行控制条（从步骤编辑页迁移到用例页）----
        run_bar = QHBoxLayout()
        run_bar.setSpacing(6)
        run_bar.addWidget(QLabel("执行控制:"))
        self.btn_start = QPushButton("启动测试")
        set_btn(self.btn_start, "success")
        set_btn_icon(self.btn_start, "play")
        self.btn_start.setToolTip("按列表顺序依次执行「执行」列勾选的用例（各自使用自身测试次数）")
        self.btn_start.clicked.connect(self._on_start_test)
        run_bar.addWidget(self.btn_start)

        self.btn_stop = QPushButton("停止测试")
        set_btn(self.btn_stop, "danger")
        set_btn_icon(self.btn_stop, "stop")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self._on_stop_test)
        run_bar.addWidget(self.btn_stop)

        self.chk_stop_on_fail = QCheckBox("失败时停止")
        self.chk_stop_on_fail.setChecked(True)
        self._apply_stop_on_fail_style()
        run_bar.addWidget(self.chk_stop_on_fail)

        self.chk_parse_traffic = QCheckBox("收发时解析")
        self.chk_parse_traffic.setToolTip(
            "勾选后每次发送和接收报文都在「测试日志」里输出纯文字解析"
            "（含内嵌 645/698 报文，最多 20 帧）"
        )
        self.chk_parse_traffic.setChecked(False)
        self._apply_parse_traffic_style()
        run_bar.addWidget(self.chk_parse_traffic)

        run_bar.addSpacing(8)
        self.btn_case_all = QPushButton("全选")
        self.btn_case_all.setToolTip("勾选全部用例的「执行」列")
        self.btn_case_all.clicked.connect(lambda: self._set_all_cases_enabled(True))
        run_bar.addWidget(self.btn_case_all)
        self.btn_case_none = QPushButton("全不选")
        self.btn_case_none.setToolTip("取消勾选全部用例的「执行」列")
        self.btn_case_none.clicked.connect(lambda: self._set_all_cases_enabled(False))
        run_bar.addWidget(self.btn_case_none)

        run_bar.addStretch()
        self.btn_clear_bg = QPushButton("清空后台")
        self.btn_clear_bg.setToolTip("清除所有后台监听项的匹配计数和状态")
        self.btn_clear_bg.clicked.connect(self._on_clear_background)
        set_btn(self.btn_clear_bg, "warning")
        set_btn_icon(self.btn_clear_bg, "clear")
        run_bar.addWidget(self.btn_clear_bg)

        self.lbl_bg_status = QLabel("后台: 0 项 | 匹配: 0 次")
        self.lbl_bg_status.setStyleSheet(
            "QLabel { background-color: #E8F5E9; border: 1px solid #A5D6A7; border-radius: 3px; "
            "padding: 4px 10px; font-weight: bold; color: #2E7D32; font-size: 12px; }"
        )
        run_bar.addWidget(self.lbl_bg_status)

        self.btn_clear_results = QPushButton("清空结果")
        self.btn_clear_results.setToolTip("清空所有测试结果和状态")
        set_btn_icon(self.btn_clear_results, "clear")
        self.btn_clear_results.clicked.connect(self._on_clear_results)
        run_bar.addWidget(self.btn_clear_results)

        self.btn_export_report = QPushButton("导出报告")
        self.btn_export_report.setToolTip("导出 Excel 测试报告")
        self.btn_export_report.clicked.connect(self._on_export_report)
        set_btn(self.btn_export_report, "primary")
        set_btn_icon(self.btn_export_report, "export")
        run_bar.addWidget(self.btn_export_report)
        layout.addLayout(run_bar)

        round_bar = QHBoxLayout()
        round_bar.setSpacing(6)
        round_bar.addWidget(QLabel("测试次数:"))
        self.spin_rounds = QSpinBox()
        self.spin_rounds.setRange(ROUND_COUNT_RANGE[0], ROUND_COUNT_RANGE[1])
        self.spin_rounds.setValue(self._round_count)
        self.spin_rounds.setToolTip(
            "当前用例连续执行次数：每轮按步骤顺序跑全部测试项（后台监听项每轮跳过）；"
            "切换用例时自动显示该用例自己的测试次数"
        )
        self.spin_rounds.valueChanged.connect(self._on_round_settings_changed)
        round_bar.addWidget(self.spin_rounds)

        round_bar.addWidget(QLabel("轮间间隔(ms):"))
        self.spin_round_gap = QSpinBox()
        self.spin_round_gap.setRange(ROUND_GAP_RANGE_MS[0], ROUND_GAP_RANGE_MS[1])
        self.spin_round_gap.setSingleStep(500)
        self.spin_round_gap.setValue(self._round_gap_ms)
        self.spin_round_gap.setToolTip(
            "一轮结束到下一轮开始之间等待的毫秒数（0 = 不等待，立刻开下一轮）"
        )
        self.spin_round_gap.valueChanged.connect(self._on_round_settings_changed)
        round_bar.addWidget(self.spin_round_gap)

        self.lbl_round_status = QLabel(f"轮次: {self._round_count}")
        self.lbl_round_status.setStyleSheet(
            "QLabel { background-color: #E3F2FD; border: 1px solid #90CAF9; border-radius: 3px; "
            "padding: 4px 8px; color: #1565C0; font-size: 11px; }"
        )
        round_bar.addWidget(self.lbl_round_status)
        round_bar.addStretch()
        layout.addLayout(round_bar)

        hint = QLabel(
            "勾选「执行」列的用例后点<b>启动测试</b>（按列表顺序依次执行所选用例）；"
            "单击用例行可编辑其测试次数，双击用例进入步骤编辑："
            "支持<b>表格视图</b>与<b>流程图视图</b>（拖拽步骤、拖拽排序、双击编辑、右键/F5 单步运行）。"
        )
        hint.setStyleSheet("color: #666666; font-size: 12px; padding: 2px 4px;")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.case_table = QTableWidget(0, 6)
        self.case_table.setHorizontalHeaderLabels(
            ["执行", "序号", "用例名称", "步骤数", "测试次数", "最近修改"]
        )
        self.case_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.case_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.case_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.case_table.setAlternatingRowColors(True)
        self.case_table.verticalHeader().setVisible(False)
        header = self.case_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        for col, width in enumerate((50, 50, 280, 70, 80, 160)):
            self.case_table.setColumnWidth(col, width)
        self.case_table.itemChanged.connect(self._on_case_table_item_changed)
        self.case_table.itemSelectionChanged.connect(self._on_case_selection_changed)
        self.case_table.doubleClicked.connect(self._on_case_double_clicked)
        layout.addWidget(self.case_table, 1)
        return page

    def _active_case(self) -> dict:
        """返回当前用例；若 id 失效则回落到第一个用例。"""
        for case in self._cases:
            if str(case.get("id")) == str(self._current_case_id):
                return case
        if not self._cases:
            self._cases = [coerce_case({"name": "默认测试用例"})]
        case = self._cases[0]
        self._current_case_id = case["id"]
        self._items = case["steps"]
        return case

    def _sync_active_case_meta(self) -> None:
        """把工具栏轮次设置写回当前用例。"""
        case = self._active_case()
        case["round_count"] = _clamp_int(
            self._round_count, ROUND_COUNT_RANGE[0], ROUND_COUNT_RANGE[1],
            ROUND_COUNT_DEFAULT,
        )
        case["round_gap_ms"] = _clamp_int(
            self._round_gap_ms, ROUND_GAP_RANGE_MS[0], ROUND_GAP_RANGE_MS[1],
            ROUND_GAP_MS_DEFAULT,
        )

    def _update_case_title(self) -> None:
        lbl = getattr(self, "lbl_case_title", None)
        if lbl is None:
            return
        case = self._active_case()
        lbl.setText(f"用例：{case.get('name', '未命名用例')}  ·  {len(self._items)} 步")

    def _refresh_case_list(self) -> None:
        """刷新用例列表页表格与统计。"""
        table = getattr(self, "case_table", None)
        if table is None:
            return
        table.blockSignals(True)
        table.setRowCount(len(self._cases))
        active_row = -1
        for row, case in enumerate(self._cases):
            is_active = str(case.get("id")) == str(self._current_case_id)
            if is_active:
                active_row = row
            # 0 执行勾选
            chk_item = QTableWidgetItem()
            chk_item.setFlags(
                chk_item.flags() | Qt.ItemFlag.ItemIsUserCheckable
            )
            chk_item.setCheckState(
                Qt.CheckState.Checked if case.get("enabled", True)
                else Qt.CheckState.Unchecked
            )
            chk_item.setToolTip("勾选后点「启动测试」将执行该用例")
            table.setItem(row, 0, chk_item)
            # 1 序号
            no_item = QTableWidgetItem(str(row + 1))
            no_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            table.setItem(row, 1, no_item)
            # 2 名称
            name = str(case.get("name") or "未命名用例")
            if is_active:
                name = "▶ " + name
            name_item = QTableWidgetItem(name)
            desc = str(case.get("description") or "").strip()
            name_item.setToolTip(desc or name)
            table.setItem(row, 2, name_item)
            # 3 步骤数
            steps_item = QTableWidgetItem(str(len(case.get("steps", []))))
            steps_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            table.setItem(row, 3, steps_item)
            # 4 测试次数
            round_item = QTableWidgetItem(str(case.get("round_count", 1)))
            round_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            round_item.setToolTip("在用例页「测试次数」控件中修改当前用例的执行次数")
            table.setItem(row, 4, round_item)
            # 5 最近修改
            table.setItem(row, 5, QTableWidgetItem(str(case.get("updated_at") or "")))
        table.blockSignals(False)
        if 0 <= active_row < table.rowCount():
            table.blockSignals(True)
            table.selectRow(active_row)
            table.blockSignals(False)
        lbl = getattr(self, "lbl_case_summary", None)
        if lbl is not None:
            total_steps = sum(len(c.get("steps", [])) for c in self._cases)
            checked = sum(1 for c in self._cases if c.get("enabled", True))
            lbl.setText(
                f"共 {len(self._cases)} 个用例 · 已勾选 {checked} 个 · {total_steps} 个步骤"
            )

    def _on_case_table_item_changed(self, item: QTableWidgetItem) -> None:
        """用例「执行」勾选变化 → 写回用例 enabled 并落盘。"""
        if item is None or item.column() != 0:
            return
        row = item.row()
        if not (0 <= row < len(self._cases)):
            return
        self._cases[row]["enabled"] = (
            item.checkState() == Qt.CheckState.Checked
        )
        lbl = getattr(self, "lbl_case_summary", None)
        if lbl is not None:
            total_steps = sum(len(c.get("steps", [])) for c in self._cases)
            checked = sum(1 for c in self._cases if c.get("enabled", True))
            lbl.setText(
                f"共 {len(self._cases)} 个用例 · 已勾选 {checked} 个 · {total_steps} 个步骤"
            )
        self._auto_save()

    def _on_case_selection_changed(self) -> None:
        """单击用例行即切换当前用例（用于编辑测试次数/勾选批量执行）。"""
        if self._testing:
            return
        row = self._selected_case_row()
        if not (0 <= row < len(self._cases)):
            return
        case = self._cases[row]
        if str(case.get("id")) == str(self._current_case_id):
            return
        self._sync_active_case_meta()
        self._current_case_id = case["id"]
        self._apply_active_case_to_editor()
        self._refresh_case_list()

    def _on_case_double_clicked(self, index) -> None:
        if index is None or index.column() == 0:
            return
        self._open_case(index.row())

    def _set_all_cases_enabled(self, enabled: bool) -> None:
        for case in self._cases:
            case["enabled"] = bool(enabled)
        self._refresh_case_list()
        self._auto_save()

    def _checked_case_ids(self) -> list[str]:
        """返回用例列表里勾选「执行」的用例 ID（按列表顺序）。"""
        table = getattr(self, "case_table", None)
        ids: list[str] = []
        if table is None:
            case = self._active_case()
            return [str(case.get("id"))]
        for row in range(min(table.rowCount(), len(self._cases))):
            item = table.item(row, 0)
            checked = (
                item.checkState() == Qt.CheckState.Checked
                if item is not None else self._cases[row].get("enabled", True)
            )
            if checked:
                ids.append(str(self._cases[row].get("id")))
        return ids

    def _activate_case_by_id(self, case_id: Any) -> dict | None:
        """切换到指定用例并刷新编辑区（不切页面）。"""
        for case in self._cases:
            if str(case.get("id")) == str(case_id):
                self._current_case_id = case["id"]
                self._apply_active_case_to_editor()
                self._refresh_case_list()
                return case
        return None

    def _selected_case_row(self) -> int:
        table = getattr(self, "case_table", None)
        if table is None:
            return -1
        rows = sorted({idx.row() for idx in table.selectedIndexes()})
        if rows:
            return rows[0]
        return table.currentRow()

    def _apply_active_case_to_editor(self) -> None:
        """把当前用例加载到编辑区（表格 + 流程图 + 轮次控件）。"""
        case = self._active_case()
        self._items = case["steps"]
        self._round_count = _clamp_int(
            case.get("round_count"), ROUND_COUNT_RANGE[0], ROUND_COUNT_RANGE[1],
            ROUND_COUNT_DEFAULT,
        )
        self._round_gap_ms = _clamp_int(
            case.get("round_gap_ms"), ROUND_GAP_RANGE_MS[0], ROUND_GAP_RANGE_MS[1],
            ROUND_GAP_MS_DEFAULT,
        )
        self._apply_round_settings()
        self._refresh_table()
        self._update_case_title()
        self._update_bg_status()

    def _open_case(self, row: int) -> None:
        if not (0 <= row < len(self._cases)):
            return
        if self._testing:
            QMessageBox.information(self, "提示", "测试正在进行中，请先停止测试再切换用例")
            return
        self._sync_active_case_meta()
        self._current_case_id = self._cases[row]["id"]
        self._apply_active_case_to_editor()
        self._refresh_case_list()
        self.stack.setCurrentWidget(self.editor_page)
        self._auto_save()

    def _on_open_selected_case(self) -> None:
        row = self._selected_case_row()
        if row < 0:
            QMessageBox.information(self, "提示", "请先选中要打开的用例")
            return
        self._open_case(row)

    def _back_to_case_list(self) -> None:
        if self._testing:
            QMessageBox.information(self, "提示", "测试正在进行中，请先停止测试再返回用例列表")
            return
        self._sync_active_case_meta()
        self._auto_save()
        self._refresh_case_list()
        self.stack.setCurrentWidget(self.case_list_page)

    def _on_new_case(self) -> None:
        if self._testing:
            QMessageBox.information(self, "提示", "测试正在进行中，请先停止测试再新建用例")
            return
        self._sync_active_case_meta()
        existing = {str(c.get("name") or "") for c in self._cases}
        n = len(self._cases) + 1
        name = f"测试用例 {n}"
        while name in existing:
            n += 1
            name = f"测试用例 {n}"
        case = coerce_case({"name": name, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
        self._cases.append(case)
        self._open_case(len(self._cases) - 1)
        self._log(f"[新建用例] {name}")

    def _on_rename_case(self) -> None:
        row = self._selected_case_row()
        if not (0 <= row < len(self._cases)):
            QMessageBox.information(self, "提示", "请先选中要重命名的用例")
            return
        old_name = str(self._cases[row].get("name") or "未命名用例")
        name, ok = QInputDialog.getText(self, "重命名测试用例", "用例名称:", text=old_name)
        if not ok:
            return
        name = name.strip()
        if not name:
            QMessageBox.information(self, "提示", "用例名称不能为空")
            return
        self._cases[row]["name"] = name
        self._cases[row]["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self._refresh_case_list()
        self._update_case_title()
        self._auto_save()

    def _on_duplicate_case(self) -> None:
        row = self._selected_case_row()
        if not (0 <= row < len(self._cases)):
            QMessageBox.information(self, "提示", "请先选中要复制的用例")
            return
        src = self._cases[row]
        base_name = str(src.get("name") or "未命名用例") + " 副本"
        names = {str(c.get("name") or "") for c in self._cases}
        name = base_name
        n = 2
        while name in names:
            name = f"{base_name} {n}"
            n += 1
        copy_case = coerce_case({
            "name": name,
            "description": src.get("description", ""),
            "steps": [item_to_dict(step) for step in src.get("steps", [])],
            "round_count": src.get("round_count", 1),
            "round_gap_ms": src.get("round_gap_ms", 0),
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })
        self._cases.insert(row + 1, copy_case)
        self._refresh_case_list()
        self._auto_save()

    def _on_delete_case(self) -> None:
        if self._testing:
            QMessageBox.information(self, "提示", "测试正在进行中，请先停止测试再删除用例")
            return
        row = self._selected_case_row()
        if not (0 <= row < len(self._cases)):
            QMessageBox.information(self, "提示", "请先选中要删除的用例")
            return
        name = str(self._cases[row].get("name") or "未命名用例")
        reply = QMessageBox.question(
            self, "删除用例", f"确定删除测试用例「{name}」及其全部步骤？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        removed = self._cases.pop(row)
        if not self._cases:
            fresh = coerce_case({"name": "默认测试用例"})
            self._cases.append(fresh)
            self._current_case_id = fresh["id"]
        elif str(removed.get("id")) == str(self._current_case_id):
            new_row = min(row, len(self._cases) - 1)
            self._current_case_id = self._cases[new_row]["id"]
        self._items = self._active_case()["steps"]
        self._round_count = self._active_case()["round_count"]
        self._round_gap_ms = self._active_case()["round_gap_ms"]
        self._apply_round_settings()
        self._refresh_table()
        self._update_case_title()
        self._refresh_case_list()
        self._auto_save()
        self._log(f"[删除用例] {name}")
        if self.stack.currentWidget() is self.editor_page and row == 0 and not self._cases:
            self.stack.setCurrentWidget(self.case_list_page)

    # ------------------------------------------------------------------
    # 表格 / 流程图视图切换与流程图事件
    # ------------------------------------------------------------------
    def _switch_view(self, which: str) -> None:
        is_flow = which == "flow"
        btn_table = getattr(self, "btn_view_table", None)
        btn_flow = getattr(self, "btn_view_flow", None)
        if btn_table is not None:
            btn_table.blockSignals(True)
            btn_table.setChecked(not is_flow)
            btn_table.blockSignals(False)
        if btn_flow is not None:
            btn_flow.blockSignals(True)
            btn_flow.setChecked(is_flow)
            btn_flow.blockSignals(False)
        stack = getattr(self, "view_stack", None)
        if stack is not None:
            stack.setCurrentIndex(1 if is_flow else 0)
        if is_flow:
            self._refresh_flow_view()

    def _refresh_flow_view(self) -> None:
        flow = getattr(self, "flow_view", None)
        if flow is None:
            return
        try:
            selected = self.table.currentRow()
        except RuntimeError:
            selected = -1
        flow.set_steps(self._items, selected)

    def _on_flow_reorder(self, order: list) -> None:
        """流程图拖拽节点后应用新顺序（保持 _items 列表对象不变）。"""
        try:
            order = [int(i) for i in order]
        except (TypeError, ValueError):
            self._refresh_flow_view()
            return
        if sorted(order) != list(range(len(self._items))):
            self._refresh_flow_view()
            return
        old_selected = self.table.currentRow()
        new_selected = -1
        if 0 <= old_selected < len(order):
            new_selected = order.index(old_selected)
        reordered = [self._items[i] for i in order]
        self._items[:] = reordered
        self._refresh_table()
        if 0 <= new_selected < self.table.rowCount():
            self.table.selectRow(new_selected)
            self._refresh_flow_view()
        self._auto_save()
        self._log("[流程图] 已调整步骤顺序")
        self._update_case_title()

    def _on_flow_edit(self, index: int) -> None:
        if not (0 <= index < len(self._items)):
            return
        self.table.selectRow(index)
        if self._items[index].get("flow_type") in FLOW_TYPES:
            self._open_flow_control_dialog(index)
            return
        self._open_item_dialog(self._items[index], row=index)

    # ------------------------------------------------------------------
    # 条件分支 / 循环跳转节点编辑
    # ------------------------------------------------------------------
    def _flow_target_label(self, target_id: Any) -> str:
        target = str(target_id or "")
        if target == FLOW_TARGET_END:
            return "结束本轮"
        if not target:
            return "下一步"
        for i, it in enumerate(self._items):
            if str(it.get("step_id") or "") == target:
                return f"第 {i + 1} 步「{it.get('name', '')}」"
        return "（目标步骤缺失）"

    def _flow_summary_text(self, item: dict) -> str:
        if item.get("flow_type") == "condition":
            cond = "上一步结果=" + str(item.get("cond_result") or "pass")
            if str(item.get("cond_mode") or "result") == "parse":
                cond = "应答条件：" + vengine.summarize(item.get("condition"))
            return (
                f"[条件分支] {cond} | 满足→{self._flow_target_label(item.get('true_target'))}"
                f" | 不满足→{self._flow_target_label(item.get('false_target'))}"
            )
        mode = str(item.get("loop_mode") or "count")
        if mode == "count":
            what = f"固定 {int(item.get('loop_count', 2) or 2)} 次"
        else:
            cond = "上一步结果=" + str(item.get("cond_result") or "pass")
            if str(item.get("cond_mode") or "result") == "parse":
                cond = "应答条件：" + vengine.summarize(item.get("condition"))
            what = f"条件满足继续（{cond}，上限 {int(item.get('loop_max', 10) or 10)} 次）"
        return f"[循环跳转] {what} | 跳回 {self._flow_target_label(item.get('loop_start'))}"

    def _open_flow_control_dialog(self, row: int | None = None,
                                  flow_type: str | None = None,
                                  insert_at: int | None = None) -> None:
        """打开条件分支/循环跳转节点编辑对话框（非模态）。"""
        existing = getattr(self, "_flow_dialog", None)
        if existing is not None:
            try:
                if existing.isVisible():
                    existing.raise_()
                    existing.activateWindow()
                    return
            except RuntimeError:
                setattr(self, "_flow_dialog", None)
        base: dict[str, Any] = {}
        if row is not None and 0 <= row < len(self._items):
            base = self._items[row]
            ft = str(base.get("flow_type") or flow_type or "condition")
        else:
            ft = str(flow_type or "condition")
            base = {"flow_type": ft}
        dlg = FlowControlDialog(
            item=base, steps=self._items, flow_type=ft, parent=self
        )
        _show_modeless_dialog(
            self,
            "_flow_dialog",
            dlg,
            lambda d, _row=row, _at=insert_at: self._apply_flow_dialog_result(d, _row, _at),
        )

    def _apply_flow_dialog_result(self, dlg: "FlowControlDialog", row: int | None,
                                  insert_at: int | None = None) -> None:
        result = dlg.get_result()
        if not result:
            return
        if row is None:
            item = coerce_item(result)
            if insert_at is not None:
                idx = max(0, min(int(insert_at), len(self._items)))
                self._items.insert(idx, item)
                self._log(
                    f"[插入流程节点] 第 {idx + 1} 行 {item['name']}: "
                    f"{self._flow_summary_text(item)}"
                )
            else:
                self._items.append(item)
                self._log(f"[添加流程节点] {item['name']}: {self._flow_summary_text(item)}")
        else:
            if not (0 <= row < len(self._items)):
                self._log("[流程节点] 目标行已不存在，放弃应用")
                return
            self._items[row].update(result)
            self._log(
                f"[编辑流程节点] 第 {row + 1} 行 {result.get('name', '')}: "
                f"{self._flow_summary_text(self._items[row])}"
            )
        self._refresh_table()
        self._update_case_title()
        self._auto_save()
        self._update_bg_status()

    def _on_flow_delete(self, index: int) -> None:
        if not (0 <= index < len(self._items)):
            return
        name = self._items[index].get("name", "未命名")
        del self._items[index]
        self._refresh_table()
        self._auto_save()
        self._update_bg_status()
        self._log(f"[流程图] 删除步骤: {name}")
        self._update_case_title()

    @staticmethod
    def _step_preset_for_kind(kind: str) -> dict:
        presets = {
            "send": {"name": "发送帧步骤", "send_enabled": True, "match_enabled": True},
            "wait": {
                "name": "等待步骤", "send_enabled": False, "match_enabled": False,
                "timeout_ms": 2000,
            },
            "listen": {
                "name": "后台监听步骤", "persistent": True,
                "send_enabled": False, "match_enabled": True,
            },
            "lua": {
                "name": "Lua脚本步骤", "script_kind": "lua",
                "is_lua_script": True, "script": "",
            },
            "python": {
                "name": "Python脚本步骤", "script_kind": "python", "script": "",
            },
        }
        return dict(presets.get(str(kind), {"name": "新步骤"}))

    def _on_flow_add(self, kind: str, insert_at: int | None = None) -> None:
        """从步骤面板拖入空白/双击：默认追加到最后一个步骤。"""
        kind = str(kind)
        if kind in FLOW_TYPES:
            self._open_flow_control_dialog(None, flow_type=kind, insert_at=insert_at)
            return
        preset = self._step_preset_for_kind(kind)
        self._open_item_dialog(preset, row=None, insert_at=insert_at)

    def _on_flow_insert(self, kind: str, insert_at: int) -> None:
        """把步骤类型拖到某个节点上：插入到该节点之后。"""
        idx = max(0, min(int(insert_at), len(self._items)))
        where = f"在 {self._step_label_of(idx - 1)} 之后" if idx > 0 else "在开头"
        self._log(f"[插入] {where}插入 {kind}")
        self._on_flow_add(kind, insert_at=idx)

    def _on_flow_insert_after(self, index: int) -> None:
        """流程节点右键：在此步骤之后插入普通测试项。"""
        insert_at = max(0, min(int(index) + 1, len(self._items)))
        self._open_item_dialog(None, insert_at=insert_at)

    def _on_flow_layout_changed(self, layout: dict) -> None:
        """画面拖拽/整齐排列后，把每个步骤的显示坐标写回并落盘。"""
        if not isinstance(layout, dict):
            return
        by_id = {str(it.get("step_id") or ""): it for it in self._items}
        changed = False
        for sid, pos in layout.items():
            item = by_id.get(str(sid))
            if item is None or not isinstance(pos, (list, tuple)) or len(pos) < 2:
                continue
            try:
                item["flow_x"] = float(pos[0])
                item["flow_y"] = float(pos[1])
                changed = True
            except (TypeError, ValueError):
                continue
        if changed:
            self._auto_save()

    def _on_flow_layout_mode_changed(self, *_args) -> None:
        combo = getattr(self, "flow_layout_combo", None)
        if combo is None:
            return
        try:
            cols = int(combo.currentData() or 0)
        except (TypeError, ValueError):
            cols = 0
        self.flow_view.set_layout_columns(cols)
        self._log(f"[流程图] 布局切换为：{'自动' if cols == 0 else f'{cols} 列'}")

    def _on_flow_tidy(self) -> None:
        self.flow_view.apply_auto_layout()
        cols = self.flow_view.layout_columns()
        self._log(f"[流程图] 已按{'自动' if cols == 0 else f' {cols} 列'}整齐排列")

    # ------------------------------------------------------------------
    # 流程图单步运行
    # ------------------------------------------------------------------
    def _on_flow_run_selected(self) -> None:
        idx = self.flow_view.selected_step_index()
        if idx < 0:
            try:
                row = self.table.currentRow()
            except RuntimeError:
                row = -1
            idx = row if 0 <= row < len(self._items) else -1
        if idx < 0:
            QMessageBox.information(self, "提示", "请先在流程图中选中要运行的步骤")
            return
        self._on_flow_run(idx)

    def _on_flow_run(self, index: int) -> None:
        """流程图节点单步运行：普通步骤发帧/匹配；控制节点仅求值并显示判定。"""
        if not (0 <= index < len(self._items)):
            return
        if self._testing:
            QMessageBox.warning(self, "警告", "当前正在顺序测试中，请先停止测试")
            return
        item = self._items[index]
        self.table.selectRow(index)
        self.flow_view.select_step(index)
        if item.get("flow_type") in FLOW_TYPES:
            self._run_single_flow_control(index, item)
        else:
            self._on_send_single(index)

    def _run_single_flow_control(self, row: int, item: dict) -> None:
        """单步运行条件/循环节点：只做一次判定并写日志，不真正跳转/循环。"""
        tag = f"[项 {row + 1}/{max(1, len(self._items))}]"
        item["status"] = "测试中"
        item["test_result"] = "未测"
        self._refresh_table_row(row)
        flow_type = item.get("flow_type")
        if flow_type == "condition":
            ok, detail = self._eval_flow_condition(item)
            target_id = item.get("true_target") if ok else item.get("false_target")
            target_idx = self._resolve_flow_target(target_id, row)
            self._log(
                f"{tag} [单步][条件分支] {item.get('name', '')}: {detail}；"
                f"{'满足' if ok else '不满足'} → {self._step_label_of(target_idx)}"
                "（单步仅判定，不跳转）"
            )
        else:
            mode = str(item.get("loop_mode") or "count")
            target_idx = self._resolve_flow_target(item.get("loop_start"), row)
            if mode == "count":
                limit = _clamp_int(
                    item.get("loop_count"), LOOP_COUNT_RANGE[0], LOOP_COUNT_RANGE[1], 2
                )
                self._log(
                    f"{tag} [单步][循环] {item.get('name', '')}: 固定次数 {limit} 次，"
                    f"整轮运行时将跳回 {self._step_label_of(target_idx)} 并共执行 {limit} 次"
                    "（单步仅判定，不跳转）"
                )
            else:
                limit = _clamp_int(
                    item.get("loop_max"), LOOP_MAX_RANGE[0], LOOP_MAX_RANGE[1], 10
                )
                ok, cdetail = self._eval_flow_condition(item)
                action = (
                    f"将跳回 {self._step_label_of(target_idx)}"
                    if ok else "将退出循环，继续下一步"
                )
                self._log(
                    f"{tag} [单步][循环] {item.get('name', '')}: {cdetail}；"
                    f"上限 {limit} 次，{action}（单步仅判定，不跳转）"
                )
        item["status"] = "已测试"
        item["test_result"] = "通过"
        self._refresh_table_row(row)
        self._update_round_status()

    # ------------------------------------------------------------------
    # 公共接口
    # ------------------------------------------------------------------
    def set_serial_worker(self, worker):
        """设置串口工作线程"""
        self._serial_worker = worker
        if worker:
            worker.frame_received.connect(self._on_frame_received)
            worker.log_message.connect(self._on_serial_log)

    def set_parse_dict_provider(self, fn):
        """注入「报文 hex → 解析器结构化结果」回调（判决条件用）。

        ``fn(frame_hex: str) -> dict | None``：主窗口按**当前协议**调解析器
        （与单帧页/批量同一套分派，见 ``main_gui._test_plan_parse_dict``）。

        未注入 / 解析失败 / 解析结果不是 dict ⇒ 判决判「无法判定」= 失败，
        绝不冒充通过。
        """
        self._parse_dict_provider = fn

    def set_parse_provider(self, fn):
        """注入「日志报文 → 纯文字解析」回调（由主窗口提供，widget 不 import 解析器）。

        ``fn(text: str) -> str``：主窗口内部按当前协议剥离日志前缀、提取帧、
        逐帧调解析器并渲成四列纯文字（见 ``main_gui._test_plan_parse_text``）。
        未注入时「解析日志」按钮提示不可用，不影响其余功能。
        """
        self._parse_provider = fn

    def add_item(self, name: str, frame_hex: str):
        """从外部添加测试项（如协议组帧页面）"""
        item = coerce_item(
            {"name": name or "未命名", "frame_hex": frame_hex, "match_rule": frame_hex}
        )
        self._items.append(item)
        self._refresh_table()
        self._update_case_title()
        self._refresh_case_list()
        self._log(f"[添加] {item['name']}: {self._fmt_hex(item['frame_hex'])}")
        self.item_added.emit(item["name"], item["frame_hex"])
        self._auto_save()
        self._update_bg_status()

    def clear(self):
        """清空所有测试项"""
        self._stop_test()
        self._items.clear()
        self._refresh_table()
        self._update_case_title()
        self._refresh_case_list()
        self.log_edit.clear()

    # ------------------------------------------------------------------
    # 表格刷新与控件绑定
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # 表格列宽/行高自适应（表头文字与单元格控件都不许被裁）
    # ------------------------------------------------------------------
    def _fit_table_columns(self):
        """每列至少容纳「默认列宽 / 表头文字 / 单元格控件 sizeHint」。"""
        header = self.table.horizontalHeader()
        header.ensurePolished()
        fm = header.fontMetrics()
        for col in range(self.table.columnCount()):
            h_item = self.table.horizontalHeaderItem(col)
            text = h_item.text() if h_item is not None else ""
            default = (
                _DEFAULT_COL_WIDTHS[col]
                if col < len(_DEFAULT_COL_WIDTHS)
                else _DEFAULT_COL_WIDTHS[-1]
            )
            need = max(default, fm.horizontalAdvance(text) + _HEADER_PAD_H)
            for row in range(self.table.rowCount()):
                w = self.table.cellWidget(row, col)
                if w is not None:
                    w.ensurePolished()
                    need = max(need, max(0, w.sizeHint().width()) + _CELL_PAD_H)
            self.table.setColumnWidth(col, need)

    def _fit_table_row_heights(self):
        """统一行高下限：容纳所有单元格控件的实际高度（不低于 30px）。"""
        self.table.ensurePolished()
        need = max(
            _ROW_HEIGHT_FLOOR, self.table.fontMetrics().height() + _CELL_PAD_V + 4
        )
        for row in range(self.table.rowCount()):
            for col in range(self.table.columnCount()):
                w = self.table.cellWidget(row, col)
                if w is not None:
                    w.ensurePolished()
                    need = max(
                        need,
                        max(0, w.sizeHint().height()) + _CELL_PAD_V,
                        max(0, w.minimumSizeHint().height()) + _CELL_PAD_V,
                    )
        self.table.set_min_row_height(need, reset=True)

    def _fit_table_layout(self):
        """列宽 + 行高一起适配（_refresh_table 与主题切换后调用）。"""
        self._fit_table_columns()
        self._fit_table_row_heights()

    def _refresh_table(self):
        self.table.blockSignals(True)
        self.table.setRowCount(len(self._items))
        for row, item in enumerate(self._items):
            is_lua = item.get("is_lua_script", False)
            persistent = item.get("persistent", False)
            flow_type = str(item.get("flow_type") or "")
            is_flow = flow_type in FLOW_TYPES
            # 序号（不可编辑）
            no_item = QTableWidgetItem(str(row + 1))
            no_item.setFlags(no_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 0, no_item)
            # 名称
            name_item = QTableWidgetItem(item["name"])
            if is_flow:
                hints = [self._flow_summary_text(item)]
            else:
                hints = [f"重复 {coerce_repeat_count(item.get('repeat_count'))} 次"]
                if item.get("verdict"):
                    hints.append(f"判决 {vengine.summarize(item['verdict'])}")
            name_item.setToolTip(" · ".join(hints))
            self.table.setItem(row, 1, name_item)
            # 帧内容 / 流程说明
            if is_flow:
                frame_text = self._flow_summary_text(item)
            elif is_lua:
                script_preview = item.get("script", "")[:60].replace("\n", " ")
                frame_text = f"[Lua] {script_preview}..."
            else:
                frame_text = self._fmt_hex(item["frame_hex"])
            self.table.setItem(row, 2, QTableWidgetItem(frame_text))
            # 操作按钮
            if is_flow:
                send_btn = QPushButton("条件" if flow_type == "condition" else "循环")
                set_btn(send_btn, "accent", "sm")
            elif is_lua:
                send_btn = QPushButton("Lua")
                set_btn(send_btn, "accent", "sm")
            elif persistent:
                send_btn = QPushButton("后台")
                set_btn(send_btn, "success", "sm")
            else:
                send_btn = QPushButton(
                    "发送" if item.get("send_enabled", True) else "等待"
                )
                set_btn(send_btn, "primary", "sm")
            send_btn.clicked.connect(
                lambda checked=False, r=row: self._on_send_single(r)
            )
            self.table.setCellWidget(row, 3, send_btn)
            # 发送（使用复选框项）
            send_chk = QTableWidgetItem()
            if persistent or is_lua or is_flow:
                send_chk.setFlags(send_chk.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                send_chk.setCheckState(Qt.CheckState.Unchecked)
            else:
                send_chk.setFlags(send_chk.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                send_chk.setCheckState(
                    Qt.CheckState.Checked
                    if item.get("send_enabled", True)
                    else Qt.CheckState.Unchecked
                )
            self.table.setItem(row, 4, send_chk)
            # 状态（不可编辑）
            if persistent:
                mc = item.get("match_count", 0)
                status_text = f"监听中({mc})" if mc else "监听中"
            else:
                status_text = item.get("status", "待测")
            status_item = QTableWidgetItem(status_text)
            status_item.setFlags(status_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self._set_status_style(status_item, status_text)
            self.table.setItem(row, 5, status_item)
            # 启用匹配（使用复选框项）
            chk_item = QTableWidgetItem()
            if persistent or is_flow:
                chk_item.setFlags(chk_item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                chk_item.setCheckState(Qt.CheckState.Checked)
            else:
                chk_item.setFlags(chk_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                chk_item.setCheckState(
                    Qt.CheckState.Checked
                    if item.get("match_enabled", True)
                    else Qt.CheckState.Unchecked
                )
            self.table.setItem(row, 6, chk_item)
            # 匹配规则（可编辑，显示带空格的 hex）
            if is_flow:
                rule_item = QTableWidgetItem(
                    "分支" if flow_type == "condition" else "循环"
                )
                rule_item.setFlags(rule_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(row, 7, rule_item)
                self.table.removeCellWidget(row, 8)
                self.table.setItem(row, 8, QTableWidgetItem("—"))
                self.table.item(row, 8).setFlags(
                    self.table.item(row, 8).flags() & ~Qt.ItemFlag.ItemIsEditable
                )
            else:
                rule_item = QTableWidgetItem(self._fmt_hex(item.get("match_rule", "")))
                rule_item.setFlags(rule_item.flags() | Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(row, 7, rule_item)
                # 匹配模式
                mode_combo = QComboBox()
                mode_combo.addItems(MATCH_MODES)
                mode_combo.setCurrentText(item.get("match_mode", "HEX"))
                mode_combo.setToolTip(
                    "HEX：整帧等长比对（XX 通配）\n"
                    "HEX包含：响应报文包含该规则子串即通过（XX 仍可通配）\n"
                    "ASCII：按可见字符等长比对"
                )
                mode_combo.currentTextChanged.connect(
                    lambda text, r=row: self._on_match_mode_changed(r, text)
                )
                self.table.setCellWidget(row, 8, mode_combo)
            # 测试结果（不可编辑，只设置文字颜色）
            if persistent:
                mc = item.get("match_count", 0)
                result_text = f"匹配: {mc}" if mc > 0 else "监听中"
            else:
                result_text = item.get("test_result", "未测")
            result_item = QTableWidgetItem(result_text)
            result_item.setFlags(result_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self._set_result_style(result_item, result_text)
            self.table.setItem(row, 9, result_item)
            # 超时(ms)：纯文本直接填写，避免 SpinBox 上下箭头遮挡数字
            timeout_item = QTableWidgetItem(
                "—" if is_flow else str(item.get("timeout_ms", 2000))
            )
            if persistent or is_flow:
                timeout_item.setFlags(
                    timeout_item.flags() & ~Qt.ItemFlag.ItemIsEditable
                )
            else:
                timeout_item.setFlags(timeout_item.flags() | Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 10, timeout_item)
            # 响应帧（保留原始内容，方便查看标记）
            resp_item = QTableWidgetItem(
                self._flow_summary_text(item) if is_flow
                else item.get("response_frame", "")
            )
            if is_flow:
                resp_item.setFlags(resp_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            else:
                resp_item.setFlags(resp_item.flags() | Qt.ItemFlag.ItemIsEditable)
            resp_item.setToolTip(resp_item.text())
            self.table.setItem(row, 11, resp_item)
        self.table.blockSignals(False)
        self._fit_table_layout()
        self._refresh_flow_view()

    def _set_status_style(self, item: QTableWidgetItem, status: str):
        if status == "测试中":
            item.setForeground(QColor("#FF9800"))
        elif status == "待测":
            item.setForeground(QColor("#666666"))
        elif status == "已测试":
            item.setForeground(QColor("#1565C0"))
        elif "监听中" in status:
            item.setForeground(QColor("#2E7D32"))
        else:
            item.setForeground(QColor("#000000"))

    def _set_result_style(self, item: QTableWidgetItem, result: str):
        """设置测试结果文字颜色"""
        color_map = {
            "通过": "#008800",  # 绿色
            "失败": "#CC0000",  # 红色
            "超时": "#FF6600",  # 橙色
            "忽略": "#8E24AA",  # 紫色（脚本 ignore_case：不计失败、继续下一项）
            "延时到": "#4CAF50",  # 绿色
            "未测": "#999999",  # 灰色
            "监听中": "#2E7D32",
        }
        if "匹配:" in result:
            item.setForeground(QColor("#2E7D32"))
        else:
            item.setForeground(QColor(color_map.get(result, "#000000")))

    # ------------------------------------------------------------------
    # 表格控件事件
    # ------------------------------------------------------------------
    def _on_table_item_changed(self, item: QTableWidgetItem):
        row = item.row()
        col = item.column()
        if row < 0 or row >= len(self._items):
            return
        if self._items[row].get("flow_type") in FLOW_TYPES:
            if col == 1:
                self._items[row]["name"] = item.text()
                self._refresh_flow_view()
                self._auto_save()
            return
        if col == 1:
            self._items[row]["name"] = item.text()
        elif col == 2:
            self._items[row]["frame_hex"] = item.text().replace(" ", "")
        elif col == 4:
            self._items[row]["send_enabled"] = (
                item.checkState() == Qt.CheckState.Checked
            )
            # 刷新操作按钮文字
            self._refresh_table()
        elif col == 6:
            self._items[row]["match_enabled"] = (
                item.checkState() == Qt.CheckState.Checked
            )
        elif col == 7:
            self._items[row]["match_rule"] = item.text().replace(" ", "")
        elif col == 10:
            # 超时(ms)：必须为 100–600000 的整数，非法输入还原旧值
            try:
                val = int(item.text().strip())
            except ValueError:
                val = None
            if val is not None and 100 <= val <= 600000:
                self._items[row]["timeout_ms"] = val
            else:
                self.table.blockSignals(True)
                item.setText(str(self._items[row].get("timeout_ms", 2000)))
                self.table.blockSignals(False)
                return
        elif col == 11:
            self._items[row]["response_frame"] = item.text().replace(" ", "")
        self._refresh_flow_view()
        self._auto_save()

    def _on_match_mode_changed(self, row: int, text: str):
        if 0 <= row < len(self._items):
            self._items[row]["match_mode"] = text
            self._auto_save()

    # ------------------------------------------------------------------
    # 导出/导入
    # ------------------------------------------------------------------
    # 工具栏按钮
    # ------------------------------------------------------------------
    def _open_item_dialog(self, item: dict | None = None, row=None,
                          insert_at: int | None = None):
        """打开测试项编辑对话框（非模态；已有实例可见时只置前，不重复构造）。"""
        existing = getattr(self, "_item_dialog", None)
        if existing is not None:
            try:
                if existing.isVisible():
                    existing.raise_()
                    existing.activateWindow()
                    return
            except RuntimeError:
                setattr(self, "_item_dialog", None)
        dlg = AddTestItemDialog(item=item, parent=self)
        _show_modeless_dialog(
            self,
            "_item_dialog",
            dlg,
            lambda d, _row=row, _at=insert_at: self._apply_item_dialog_result(d, _row, _at),
        )

    def _open_verdict_dialog(self, verdict, on_accepted):
        """打开判决条件对话框（非模态；已有实例可见时只置前）。"""
        existing = getattr(self, "_verdict_dialog", None)
        if existing is not None:
            try:
                if existing.isVisible():
                    existing.raise_()
                    existing.activateWindow()
                    return
            except RuntimeError:
                setattr(self, "_verdict_dialog", None)
        dlg = VerdictDialog(verdict, parent=self)
        _show_modeless_dialog(self, "_verdict_dialog", dlg, on_accepted)

    def _on_add_item(self):
        """新增测试项（**非模态**：对话框开着也能操作主窗口/复制文本）。"""
        self._open_item_dialog()

    def _on_insert_item(self):
        """在选中步骤之后插入新步骤（未选中则追加到末尾）。"""
        row = self.table.currentRow()
        insert_at = row + 1 if 0 <= row < len(self._items) else None
        self._open_item_dialog(insert_at=insert_at)

    def _on_edit_item(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self._items):
            QMessageBox.information(self, "提示", "请先选中要编辑的行")
            return
        self._open_item_dialog(self._items[row], row=row)

    def _apply_item_dialog_result(self, dlg: "AddTestItemDialog", row,
                                   insert_at: int | None = None):
        """测试项编辑对话框「确定」后应用（row=None 为新增/插入；行已不在则放弃）。"""
        result = dlg.get_result()
        if not result:
            return
        if row is None:
            item = coerce_item(result)
            item["test_result"] = "未测"
            item["status"] = "待测"
            if insert_at is not None:
                idx = max(0, min(int(insert_at), len(self._items)))
                self._items.insert(idx, item)
                self._log(f"[插入] 第 {idx + 1} 行: {item['name']}")
            else:
                self._items.append(item)
                if item.get("script_kind") == "lua" or item.get("is_lua_script"):
                    self._log(f"[添加] {item['name']}: [Lua脚本]")
                elif item.get("script_kind") == "python":
                    self._log(f"[添加] {item['name']}: [Python脚本]")
                else:
                    self._log(f"[添加] {item['name']}: {self._fmt_hex(item['frame_hex'])}")
        else:
            if not (0 <= row < len(self._items)):
                self._log("[编辑] 目标行已不存在，放弃应用")
                return
            self._items[row].update(result)
            self._log(f"[编辑] 第 {row + 1} 行: {result['name']}")
        self._refresh_table()
        self._update_case_title()
        self._auto_save()
        self._update_bg_status()

    def _apply_round_settings(self):
        """把方案级设置（整表轮次 / 轮间间隔）同步到工具栏控件（无控件时只存属性）。"""
        for name, value in (
            ("spin_rounds", self._round_count),
            ("spin_round_gap", self._round_gap_ms),
        ):
            widget = getattr(self, name, None)
            if widget is None:
                continue
            widget.blockSignals(True)
            widget.setValue(int(value))
            widget.blockSignals(False)

    def _on_round_settings_changed(self, *_args):
        """工具栏轮次/轮间间隔变化：同步属性（空闲时更新轮次显示）+ 落盘。"""
        spin = getattr(self, "spin_rounds", None)
        if spin is not None:
            self._round_count = _clamp_int(
                spin.value(), ROUND_COUNT_RANGE[0], ROUND_COUNT_RANGE[1], ROUND_COUNT_DEFAULT
            )
        spin_gap = getattr(self, "spin_round_gap", None)
        if spin_gap is not None:
            self._round_gap_ms = _clamp_int(
                spin_gap.value(), ROUND_GAP_RANGE_MS[0], ROUND_GAP_RANGE_MS[1],
                ROUND_GAP_MS_DEFAULT,
            )
        if not self._testing:
            self._round_total = max(1, int(self._round_count))
            self._update_round_status()
        self._sync_active_case_meta()
        self._auto_save()
        self._refresh_case_list()

    # ------------------------------------------------------------------
    # 轮次统计表
    # ------------------------------------------------------------------
    def _clear_round_table(self):
        table = getattr(self, "round_table", None)
        if table is None:
            return
        table.setRowCount(0)

    def _append_round_row(self, entry: dict):
        """轮次统计表追加一行（轮次/开始/耗时/通过/失败/超时/首个失败项）。"""
        table = getattr(self, "round_table", None)
        if table is None:
            return
        row = table.rowCount()
        table.insertRow(row)
        values = [
            entry.get("round"),
            entry.get("started"),
            entry.get("elapsed_s"),
            entry.get("passed"),
            entry.get("failed"),
            entry.get("timeout"),
            entry.get("first_fail", ""),
        ]
        for col, value in enumerate(values):
            item = QTableWidgetItem(str(value if value is not None else ""))
            if col in (0, 2, 3, 4, 5):
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if col == 6 and value:
                item.setForeground(QColor("#C62828"))
            table.setItem(row, col, item)
        table.scrollToBottom()

    def _on_clear_round_stats(self):
        """清空轮次统计（不动测试结果与日志）。"""
        self._round_stats = []
        self._clear_round_table()

    # ------------------------------------------------------------------
    # 表格右键菜单
    # ------------------------------------------------------------------
    def _on_table_context_menu(self, pos):
        index = self.table.indexAt(pos)
        if not index.isValid():
            return
        row = index.row()
        menu = QMenu(self)
        is_flow = (
            0 <= row < len(self._items)
            and self._items[row].get("flow_type") in FLOW_TYPES
        )
        act_run = None
        if is_flow:
            act_run = menu.addAction("▶ 运行此步骤")
            act_edit = menu.addAction("编辑流程节点…")
            act_verdict = None
        else:
            act_run = menu.addAction("▶ 单步运行此步骤")
            act_verdict = menu.addAction("判决条件…")
            act_edit = menu.addAction("编辑测试项…")
        act_insert_before = menu.addAction("在此步骤之前插入测试项…")
        act_insert_after = menu.addAction("在此步骤之后插入测试项…")
        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen is act_insert_before:
            self._open_item_dialog(None, insert_at=row)
        elif chosen is act_insert_after:
            self._open_item_dialog(None, insert_at=row + 1)
        elif act_run is not None and chosen is act_run:
            self.table.selectRow(row)
            self._on_flow_run(row)
        elif act_verdict is not None and chosen is act_verdict:
            self._on_edit_verdict_row(row)
        elif chosen is act_edit:
            self.table.selectRow(row)
            if is_flow:
                self._open_flow_control_dialog(row)
            else:
                self._on_edit_item()

    def _on_edit_verdict_row(self, row: int):
        """为指定行编辑判决条件（右键菜单入口；非模态，可边看主窗口边填）。"""
        if not (0 <= row < len(self._items)):
            return
        self._open_verdict_dialog(
            self._items[row].get("verdict"),
            lambda d, _row=row: self._apply_verdict_row_result(d, _row),
        )

    def _apply_verdict_row_result(self, dlg: "VerdictDialog", row: int):
        if not (0 <= row < len(self._items)):
            self._log("[判决] 目标行已不存在，放弃应用")
            return
        self._items[row]["verdict"] = dlg.get_verdict()
        self._log(
            f"[判决] 第 {row + 1} 行 {self._items[row].get('name', '')}: "
            f"{vengine.summarize(self._items[row]['verdict'])}"
        )
        self._refresh_table()
        self._auto_save()

    def _on_clear_background(self):
        """清空所有后台监听项的匹配计数和状态"""
        count = 0
        for p in self._items:
            if p.get("persistent"):
                p["match_count"] = 0
                count += 1
        if count:
            self._log(f"[清空后台] 已清除 {count} 个后台项的匹配计数")
            self._refresh_table()
            self._auto_save()
            self._update_bg_status()
        else:
            QMessageBox.information(self, "提示", "当前没有后台监听项")

    def _on_delete_item(self):
        rows = sorted(
            {index.row() for index in self.table.selectedIndexes()}, reverse=True
        )
        if not rows:
            QMessageBox.information(self, "提示", "请先选中要删除的行")
            return
        for row in rows:
            if 0 <= row < len(self._items):
                name = self._items[row]["name"]
                del self._items[row]
                self._log(f"[删除] 第 {row + 1} 行: {name}")
        self._refresh_table()
        self._auto_save()
        self._update_bg_status()
        self._update_case_title()

    def _on_move_up(self):
        row = self.table.currentRow()
        if row > 0:
            self._items[row], self._items[row - 1] = (
                self._items[row - 1],
                self._items[row],
            )
            self._refresh_table()
            self.table.selectRow(row - 1)
            self._refresh_flow_view()
            self._auto_save()

    def _on_move_down(self):
        row = self.table.currentRow()
        if 0 <= row < len(self._items) - 1:
            self._items[row], self._items[row + 1] = (
                self._items[row + 1],
                self._items[row],
            )
            self._refresh_table()
            self.table.selectRow(row + 1)
            self._refresh_flow_view()
            self._auto_save()

    def _on_clear_results(self):
        for item in self._items:
            item["test_result"] = "未测"
            item["status"] = "待测"
        self._refresh_table()
        self.log_edit.clear()
        self._log("[清空] 所有测试结果已重置")
        self._update_bg_status()

    # ------------------------------------------------------------------
    # 导出/导入
    # ------------------------------------------------------------------
    def _on_export(self):
        if not self._items:
            QMessageBox.information(self, "提示", "当前没有测试项可导出")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出测试方案", "test_plan.json", "JSON 文件 (*.json)"
        )
        if not path:
            return
        try:
            case = self._active_case()
            self._sync_active_case_meta()
            payload = plan_to_payload(self._items, self._round_count, self._round_gap_ms)
            payload["name"] = str(case.get("name") or "测试用例")
            payload["description"] = str(case.get("description") or "")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            self._log(f"[导出] 已保存 {len(payload['items'])} 项到 {path}")
        except Exception as e:
            QMessageBox.critical(self, "导出失败", str(e))

    def _on_import(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "导入测试方案", "", "JSON 文件 (*.json)"
        )
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, (list, dict)):
                QMessageBox.warning(
                    self, "导入失败", "文件格式错误：应为 JSON 数组或含 items/cases 的对象"
                )
                return
            imported_cases, _active = cases_from_payload(data)
            if not imported_cases:
                QMessageBox.warning(self, "导入失败", "文件中没有可导入的测试用例")
                return
            # 导入为新用例追加（ID 重新分配，避免覆盖已有用例）
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            first_new_index = len(self._cases)
            for idx, src in enumerate(imported_cases):
                case = coerce_case({
                    "name": src.get("name") or Path(path).stem,
                    "description": src.get("description", ""),
                    "steps": [item_to_dict(s) for s in src.get("steps", [])],
                    "round_count": src.get("round_count", 1),
                    "round_gap_ms": src.get("round_gap_ms", 0),
                    "updated_at": stamp,
                })
                self._cases.append(case)
            self._log(f"[导入] 已从 {path} 导入 {len(imported_cases)} 个用例")
            if self.stack.currentWidget() is self.case_list_page:
                self._refresh_case_list()
                self._auto_save()
            else:
                self._open_case(first_new_index)
        except Exception as e:
            QMessageBox.critical(self, "导入失败", str(e))

    def _on_export_report(self):
        """导出 Excel 测试报告"""
        if not self._items:
            QMessageBox.warning(self, "警告", "测试方案为空，无法导出报告")
            return

        file_path, _ = QFileDialog.getSaveFileName(
            self, "导出测试报告", "测试报告.xlsx", "Excel文件 (*.xlsx)"
        )
        if not file_path:
            return

        try:
            from report.excel_reporter import ExcelReporter

            reporter = ExcelReporter()

            # 获取测试日志
            log_text = self.log_edit.toPlainText() if hasattr(self, "log_edit") else ""

            # 计算测试时间
            start_time = getattr(self, "_test_start_time", None)
            end_time = getattr(self, "_test_end_time", None)

            reporter.export(
                file_path=file_path,
                test_items=self._items,
                test_log=log_text,
                test_start_time=start_time,
                round_history=self._run_history,
                test_end_time=end_time,
            )
            self._log(f"[导出报告] 已导出到 {file_path}")
            QMessageBox.information(self, "成功", f"测试报告已导出到:\n{file_path}")
        except ImportError:
            QMessageBox.critical(
                self, "错误", "需要安装 openpyxl 库：pip install openpyxl"
            )
        except Exception as e:
            QMessageBox.critical(self, "导出失败", str(e))

    # ------------------------------------------------------------------
    # 单帧发送
    # ------------------------------------------------------------------
    def _on_send_single(self, row: int):
        if self._testing:
            QMessageBox.warning(self, "警告", "当前正在顺序测试中，请先停止测试")
            return
        if 0 <= row < len(self._items) and self._items[row].get("flow_type"):
            self._open_flow_control_dialog(row)
            return
        if not self._serial_worker:
            QMessageBox.warning(self, "错误", "串口未初始化")
            return
        if not self._serial_worker.is_open():
            QMessageBox.warning(self, "错误", "串口未打开，请先打开串口")
            return
        if row < 0 or row >= len(self._items):
            return
        self._current_test_index = row
        self._stop_requested = False
        item = self._items[row]
        self._run_single_test(row, item, sequential=False)

    # ------------------------------------------------------------------
    # 顺序测试控制
    # ------------------------------------------------------------------
    def _prepare_active_case_for_run(self) -> None:
        """启动/切换到某个用例时：重置该用例后台监听计数并输出运行日志。"""
        # 重置后台监听计数，强制启用匹配
        for p in self._items:
            if p.get("persistent"):
                p["match_count"] = 0
                p["match_enabled"] = True
        self._flow_loop_state = {}
        self._flow_transitions = 0
        self._last_step_result = "未测"
        self._last_received_hex = ""
        case = self._active_case()
        queue_n = len(self._run_queue) if self._run_queue else 1
        idx = (self._run_queue_index + 1) if self._run_queue_index >= 0 else 1
        self._log("=" * 40)
        self._log(
            f"[测试开始] 整表 {self._round_total} 轮"
            + (f"，轮间间隔 {self._round_gap_ms}ms" if self._round_gap_ms else "")
            + "，顺序执行测试项..."
        )
        if queue_n > 1:
            self._log(
                f"[用例 {idx}/{queue_n}] {case.get('name', '未命名用例')}"
                f" · 测试次数 {self._round_total} 轮"
            )
        self._update_bg_status()
        bg_items = [
            f"#{i + 1} {p['name']}"
            for i, p in enumerate(self._items)
            if p.get("persistent")
        ]
        if bg_items:
            self._log(f"[后台监听] 已激活: {', '.join(bg_items)}")
        bg_no_match = [
            f"#{i + 1} {p['name']}"
            for i, p in enumerate(self._items)
            if p.get("persistent") and not p.get("match_enabled", True)
        ]
        if bg_no_match:
            self._log(f"[后台监听] 警告: 已强制启用匹配: {', '.join(bg_no_match)}")

    def _advance_run_queue(self) -> None:
        """当前用例全部轮次跑完后：切到下一个勾选用例，否则收尾。"""
        if self._stop_requested or not self._testing:
            return
        if self._run_queue and self._run_queue_index + 1 < len(self._run_queue):
            self._run_queue_index += 1
            next_id = self._run_queue[self._run_queue_index]
            case = self._activate_case_by_id(next_id)
            if case is None:
                self._advance_run_queue()
                return
            self._round_total = max(1, int(self._round_count))
            self._prepare_active_case_for_run()
            self._begin_round(0)
            return
        self._finish_test()

    def _on_start_test(self):
        if not self._serial_worker:
            QMessageBox.warning(self, "错误", "串口未初始化")
            return
        if not self._serial_worker.is_open():
            QMessageBox.warning(self, "错误", "串口未打开，请先打开串口")
            return
        # 读取用例页运行控制设置（控件缺失时沿用属性值，便于 headless 测试）
        spin = getattr(self, "spin_rounds", None)
        if spin is not None:
            self._round_count = _clamp_int(
                spin.value(), ROUND_COUNT_RANGE[0], ROUND_COUNT_RANGE[1], ROUND_COUNT_DEFAULT
            )
        spin_gap = getattr(self, "spin_round_gap", None)
        if spin_gap is not None:
            self._round_gap_ms = _clamp_int(
                spin_gap.value(), ROUND_GAP_RANGE_MS[0], ROUND_GAP_RANGE_MS[1],
                ROUND_GAP_MS_DEFAULT,
            )
        self._sync_active_case_meta()
        # 收集用例列表里勾选「执行」的用例（按列表顺序）
        table = getattr(self, "case_table", None)
        checked_ids = self._checked_case_ids()
        if table is not None and not checked_ids:
            QMessageBox.information(self, "提示", "请先勾选「执行」列中要运行的用例")
            return
        if not checked_ids:
            case = self._active_case()
            checked_ids = [str(case.get("id"))]
        run_cases: list[tuple[str, dict]] = []
        for cid in checked_ids:
            for case in self._cases:
                if str(case.get("id")) == cid:
                    if case.get("steps"):
                        run_cases.append((cid, case))
                    break
        if not run_cases:
            QMessageBox.information(self, "提示", "勾选的用例没有测试步骤")
            return
        self._run_queue = [cid for cid, _c in run_cases]
        self._run_queue_index = 0
        self._activate_case_by_id(self._run_queue[0])
        self._round_total = max(1, int(self._round_count))
        self._testing = True
        self._stop_requested = False
        self._test_start_time = datetime.now()  # 记录测试开始时间
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self._current_test_index = 0
        self._attempt_index = 0
        self._attempt_total = 1
        self._run_history = []
        self._round_stats = []
        self._clear_round_table()
        self._test_vars = {}
        if len(self._run_queue) > 1:
            names = "、".join(
                str(c.get("name") or "未命名用例") for _cid, c in run_cases
            )
            self._log(f"[测试开始] 将依次执行 {len(self._run_queue)} 个勾选用例：{names}")
        self._prepare_active_case_for_run()
        self._begin_round(0)

    def _on_stop_test(self):
        self._stop_requested = True
        if self._wait_timer and self._wait_timer.isActive():
            self._wait_timer.stop()
        if self._round_gap_timer is not None and self._round_gap_timer.isActive():
            self._round_gap_timer.stop()
        if getattr(self, "_python_engine", None) is not None:
            self._python_engine.request_stop("用户停止")
        # 停止正在运行的 Lua 引擎
        if self._lua_engine:
            self._lua_engine.request_stop()
            self._log("[Lua停止] 已请求停止脚本执行")
        self._testing = False
        self._waiting_for_response = False
        self._any_frame_received = False
        self._run_queue = []
        self._run_queue_index = -1
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        if 0 <= self._current_test_index < len(self._items):
            self._items[self._current_test_index]["status"] = "待测"
            self._refresh_table_row(self._current_test_index)
        # 停用后台监听项状态刷新
        for p in self._items:
            if p.get("persistent"):
                p["status"] = "待测"
        self._refresh_table()
        self._log("[测试停止] 用户手动停止")
        self._update_round_status()
        self._update_bg_status()

    # ------------------------------------------------------------------
    # 轮次执行（整表 N 轮 + 条目重复次数 + 轮间间隔）
    # ------------------------------------------------------------------
    def _begin_round(self, index: int):
        """开始第 ``index``（0 基）轮：清本轮结果、记开始时间、跑第一条。"""
        if self._stop_requested or not self._testing:
            return
        self._round_index = max(0, int(index))
        self._current_test_index = 0
        self._attempt_index = 0
        self._attempt_total = 1
        self._round_started_at = datetime.now()
        self._flow_loop_state = {}
        self._flow_transitions = 0
        self._last_step_result = "未测"
        for item in self._items:
            item["test_result"] = "未测"
            item["status"] = "待测"
        self._refresh_table()
        self._log("=" * 40)
        self._log(f"[轮 {self._round_index + 1}/{self._round_total}] 开始")
        self._update_round_status()
        self._execute_next()

    def _attempt_tag(self, row: int) -> str:
        """日志前缀 ``[轮 r/N][项 i/M][重复 k/K]``（非测试中时只给项号）。"""
        tag = f"[项 {row + 1}/{max(1, len(self._items))}]"
        if self._testing:
            tag = f"[轮 {self._round_index + 1}/{self._round_total}]" + tag
            if self._attempt_total > 1:
                tag += f"[重复 {self._attempt_index + 1}/{self._attempt_total}]"
        return tag

    def _update_round_status(self):
        """更新工具栏「第 r/N 轮 · 项 i/M · 重复 k/K」标签。"""
        label = getattr(self, "lbl_round_status", None)
        if label is None:
            return
        if self._testing:
            text = (
                f"第 {self._round_index + 1}/{self._round_total} 轮"
                f" · 项 {self._current_test_index + 1}/{max(1, len(self._items))}"
            )
            if self._attempt_total > 1:
                text += f" · 重复 {self._attempt_index + 1}/{self._attempt_total}"
        else:
            text = f"轮次: {self._round_total}"
        label.setText(text)

    def _execute_next(self):
        if self._stop_requested or not self._testing:
            return
        while self._current_test_index < len(self._items):
            item = self._items[self._current_test_index]
            if item.get("persistent", False):
                self._current_test_index += 1
                continue
            break
        if self._current_test_index >= len(self._items):
            self._end_round()
            return
        item = self._items[self._current_test_index]
        if item.get("flow_type") in FLOW_TYPES:
            self._run_flow_control(self._current_test_index, item)
            return
        self._attempt_index = 0
        # 重复次数：帧类与 Python 脚本按 repeat_count；Lua 项每轮一次（不回归）
        kind = item.get("script_kind") or ("lua" if item.get("is_lua_script") else "")
        self._attempt_total = (
            1 if kind == "lua" else coerce_repeat_count(item.get("repeat_count"))
        )
        self._attempt_started_at = datetime.now()
        self._update_round_status()
        self._run_single_test(self._current_test_index, item, sequential=True)

    def _after_attempt(self, result: str, detail_lines=None):
        """一次「发送→等待→判定」结束后的**唯一推进点**（轮/项/重复都走这里）。

        单条测试（非顺序测试）也走这里记结果——只是不推进轮次。
        """
        row = self._current_test_index
        item = self._items[row] if 0 <= row < len(self._items) else None
        started = self._attempt_started_at or datetime.now()
        elapsed_ms = max(0, int((datetime.now() - started).total_seconds() * 1000))
        if item is not None:
            item["status"] = "已测试"
            item["test_result"] = result
            self._refresh_table_row(row)
        self._last_step_result = result
        self._run_history.append(
            {
                "round": self._round_index + 1,
                "item_index": row + 1,
                "item_name": item["name"] if item else "",
                "attempt": self._attempt_index + 1,
                "attempts": self._attempt_total,
                "result": result,
                "elapsed_ms": elapsed_ms,
                "verdict_lines": list(detail_lines or []),
                "tx_hex": getattr(self, "_last_sent_hex", ""),
                "rx_hex": item.get("last_rx_hex", "") if item else "",
            }
        )
        if len(self._run_history) > RUN_HISTORY_LIMIT:
            del self._run_history[: len(self._run_history) - RUN_HISTORY_LIMIT]
        if not self._testing or self._stop_requested:
            return
        # 失败集合：脚本 ignore_case 的「忽略」不算失败（继续下一项/下一轮）
        failed = result in ("失败", "超时")
        if failed and self.chk_stop_on_fail.isChecked():
            self._log("[测试停止] 失败时停止已启用")
            # 本轮已中止：也记一行轮次统计（首个失败项就是它），再收尾
            self._end_round(aborted=True)
            self._finish_test()
            return
        if failed:
            if self._attempt_total > 1:
                self._log(
                    f"{self._attempt_tag(row)} 该项本轮失败，跳过剩余 "
                    f"{self._attempt_total - self._attempt_index - 1} 次重复"
                )
            self._current_test_index += 1
            self._attempt_index = 0
            self._execute_next()
            return
        if self._attempt_index + 1 < self._attempt_total:
            self._attempt_index += 1
            self._attempt_started_at = datetime.now()
            self._update_round_status()
            self._run_single_test(row, item, sequential=True)
            return
        self._current_test_index += 1
        self._attempt_index = 0
        self._execute_next()

    # ------------------------------------------------------------------
    # 流程控制节点执行（条件分支 / 循环跳转）
    # ------------------------------------------------------------------
    @staticmethod
    def _cond_result_matches(expected: Any, actual: str) -> bool:
        key = str(expected or "pass")
        if key == "pass":
            return actual in ("通过", "延时到")
        if key == "fail":
            return actual in ("失败", "超时")
        return actual == key

    def _eval_flow_condition(self, item: dict) -> tuple[bool, str]:
        """求值控制节点的条件 → (是否满足, 中文说明)；无法判定按“不满足”处理并写明原因。"""
        mode = str(item.get("cond_mode") or "result")
        if mode == "result":
            expected = item.get("cond_result", "pass")
            actual = str(self._last_step_result or "未测")
            ok = self._cond_result_matches(expected, actual)
            expected_text = {
                "pass": "通过/延时到", "fail": "失败/超时",
            }.get(str(expected), str(expected))
            return ok, (
                f"上一步结果={actual}，期望={expected_text} → "
                f"{'满足' if ok else '不满足'}"
            )
        verdict = vengine.normalize_verdict(item.get("condition"))
        if not verdict:
            return False, "应答字段条件未设置 → 按不满足处理"
        frame_hex = str(getattr(self, "_last_received_hex", "") or "")
        if not frame_hex:
            return False, "尚无应答报文可解析 → 按不满足处理"
        if self._parse_dict_provider is None:
            return False, "未注入解析器，无法判定 → 按不满足处理"
        try:
            parse_result = self._parse_dict_provider(frame_hex)
        except Exception as exc:  # noqa: BLE001
            return False, f"解析异常（{type(exc).__name__}: {exc}）→ 按不满足处理"
        res = vengine.evaluate(verdict["conditions"], verdict["logic"], parse_result)
        summary = vengine.summarize(verdict)
        detail = "；".join(res.lines or [])
        ok = res.ok is True
        return ok, (
            f"应答条件[{summary}] → {'满足' if ok else '不满足'}"
            + (f"（{detail}）" if detail else "")
        )

    def _resolve_flow_target(self, target_id: Any, current_row: int) -> int:
        """解析跳转目标 → 步骤索引（len(_items) 表示结束本轮）。"""
        target = str(target_id or "")
        if target == FLOW_TARGET_END:
            return len(self._items)
        if not target:
            return current_row + 1
        for i, it in enumerate(self._items):
            if str(it.get("step_id") or "") == target:
                return i
        self._log(f"[流程] 目标步骤已不存在（{target}），按继续下一步处理")
        return current_row + 1

    def _step_label_of(self, index: int) -> str:
        if 0 <= index < len(self._items):
            return f"第 {index + 1} 步「{self._items[index].get('name', '')}」"
        return "结束本轮"

    def _run_flow_control(self, row: int, item: dict) -> None:
        """执行条件分支 / 循环跳转节点（同步完成，不占用超时）。"""
        if self._stop_requested or not self._testing:
            return
        self._flow_transitions += 1
        if self._flow_transitions > FLOW_MAX_TRANSITIONS:
            item["status"] = "已测试"
            item["test_result"] = "失败"
            self._refresh_table_row(row)
            self._log(
                f"[流程] 控制节点跳转次数超过上限 {FLOW_MAX_TRANSITIONS}，"
                "疑似分支/循环配置成死循环，已中止本轮"
            )
            self._end_round(aborted=True)
            self._finish_test()
            return
        item["status"] = "测试中"
        self._refresh_table_row(row)
        tag = self._attempt_tag(row)
        flow_type = item.get("flow_type")
        next_row = row + 1
        jump_row = next_row
        jump_desc = "继续下一步"

        if flow_type == "condition":
            ok, detail = self._eval_flow_condition(item)
            target_id = item.get("true_target") if ok else item.get("false_target")
            jump_row = self._resolve_flow_target(target_id, row)
            jump_desc = (
                f"条件{'满足' if ok else '不满足'} → {self._step_label_of(jump_row)}"
            )
            self._log(f"{tag} [条件分支] {item.get('name', '')}: {detail}；{jump_desc}")
        else:
            key = str(item.get("step_id") or f"idx{row}")
            state = self._flow_loop_state.setdefault(key, {"iters": 0})
            mode = str(item.get("loop_mode") or "count")
            if mode == "count":
                limit = _clamp_int(
                    item.get("loop_count"), LOOP_COUNT_RANGE[0], LOOP_COUNT_RANGE[1], 2
                )
                state["iters"] += 1
                iters = state["iters"]
                should_jump = iters < limit
                detail = f"固定次数 {iters}/{limit}"
                exit_text = f"已完成 {iters}/{limit} 次 → 继续下一步"
            else:
                limit = _clamp_int(
                    item.get("loop_max"), LOOP_MAX_RANGE[0], LOOP_MAX_RANGE[1], 10
                )
                state["iters"] += 1
                iters = state["iters"]
                ok, cdetail = self._eval_flow_condition(item)
                should_jump = ok and iters < limit
                detail = f"条件循环 第 {iters}/{limit} 次：{cdetail}"
                if ok and iters >= limit:
                    exit_text = f"已达最大循环次数 {limit} → 继续下一步"
                elif ok:
                    exit_text = f"条件满足，第 {iters}/{limit} 次 → 跳回"
                else:
                    exit_text = f"条件不满足，第 {iters}/{limit} 次 → 退出循环"
            if should_jump:
                jump_row = self._resolve_flow_target(item.get("loop_start"), row)
                jump_desc = f"跳回 {self._step_label_of(jump_row)}"
                self._log(f"{tag} [循环] {item.get('name', '')}: {detail}；{jump_desc}")
            else:
                self._flow_loop_state.pop(key, None)
                jump_row = row + 1
                jump_desc = exit_text if mode == "condition" else f"{detail} → 继续下一步"
                self._log(f"{tag} [循环] {item.get('name', '')}: {jump_desc}")

        item["status"] = "已测试"
        item["test_result"] = "通过"
        self._refresh_table_row(row)
        self._attempt_index = 0
        self._current_test_index = jump_row
        self._update_round_status()
        self._execute_next()

    def _end_round(self, aborted: bool = False):
        """一轮跑完（或失败时停止而中止）：记统计、写日志、按需进入下一轮。"""
        round_no = self._round_index + 1
        started = self._round_started_at or datetime.now()
        elapsed = max(0.0, (datetime.now() - started).total_seconds())
        active = [
            (idx, it) for idx, it in enumerate(self._items)
            if not it.get("persistent") and not it.get("flow_type")
        ]
        counts = {"通过": 0, "失败": 0, "超时": 0, "延时到": 0, "未测": 0, "忽略": 0}
        first_fail = ""
        for idx, it in active:
            res = it.get("test_result", "未测")
            counts[res] = counts.get(res, 0) + 1
            if not first_fail and res not in ("通过", "延时到", "未测", "忽略"):
                first_fail = f"#{idx + 1} {it.get('name', '')}"
        entry = {
            "round": round_no,
            "started": started.strftime("%H:%M:%S"),
            "elapsed_s": round(elapsed, 1),
            "passed": counts["通过"] + counts["延时到"],
            "failed": counts["失败"] + counts["超时"],
            "timeout": counts["超时"],
            "first_fail": first_fail,
        }
        self._round_stats.append(entry)
        self._append_round_row(entry)
        self._log(
            f"[轮 {round_no}/{self._round_total} 完成] 通过 {entry['passed']}"
            f" · 失败 {counts['失败']} · 超时 {counts['超时']}"
            f" · 延时到 {counts['延时到']} · 忽略 {counts['忽略']}"
            f" · 耗时 {elapsed:.1f}s"
            + (f" · 首个失败项 {first_fail}" if first_fail else "")
        )
        self._update_round_status()
        if aborted:
            return
        if self._round_index + 1 < self._round_total:
            if self._round_gap_ms > 0:
                self._log(
                    f"[轮间间隔] 等待 {self._round_gap_ms}ms 后开始第 {round_no + 1} 轮"
                )
                self._ensure_round_gap_timer().start(int(self._round_gap_ms))
            else:
                self._begin_round(self._round_index + 1)
            return
        self._advance_run_queue()

    def _ensure_round_gap_timer(self) -> QTimer:
        if self._round_gap_timer is None:
            self._round_gap_timer = QTimer(self)
            self._round_gap_timer.setSingleShot(True)
            self._round_gap_timer.timeout.connect(self._on_round_gap_timeout)
        return self._round_gap_timer

    def _on_round_gap_timeout(self):
        if self._stop_requested or not self._testing:
            return
        self._begin_round(self._round_index + 1)

    def _finish_test(self):
        self._testing = False
        self._run_queue = []
        self._run_queue_index = -1
        self._test_end_time = datetime.now()  # 记录测试结束时间
        if self._round_gap_timer is not None and self._round_gap_timer.isActive():
            self._round_gap_timer.stop()
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        # 输出后台监听统计
        for p in self._items:
            if p.get("persistent") and p.get("match_count", 0) > 0:
                self._log(f"[后台统计] {p['name']}: 匹配 {p['match_count']} 次")
        total = len(self._run_history)
        ignored = sum(1 for h in self._run_history if h["result"] == "忽略")
        ok = sum(1 for h in self._run_history if h["result"] in ("通过", "延时到"))
        judged = total - ignored          # 忽略不参与成功率分母（脚本 ignore_case）
        rate = (ok / judged * 100.0) if judged else 0.0
        self._log(
            f"[测试完成] 共 {len(self._round_stats)} 轮 · 执行 {total} 次"
            f" · 通过 {ok} · 忽略 {ignored} · 成功率 {rate:.1f}%"
        )
        self._log("=" * 40)
        self._update_round_status()
        self._update_bg_status()

    def _run_single_test(
        self, row: int, item: dict[str, Any], sequential: bool = False
    ):
        item["status"] = "测试中"
        item["test_result"] = "未测"
        item["last_rx_hex"] = ""
        self._refresh_table_row(row)
        self._update_round_status()
        tag = self._attempt_tag(row)

        # 脚本项：在子线程中执行（Lua / Python 分开的引擎，同一套结果映射）
        script_kind = item.get("script_kind") or (
            "lua" if item.get("is_lua_script") else ""
        )
        if script_kind == "lua":
            self._run_lua_script(row, item)
            return
        if script_kind == "python":
            self._run_python_script(row, item)
            return

        send_enabled = item.get("send_enabled", True)
        frame = item["frame_hex"].replace(" ", "")
        timeout = item.get("timeout_ms", 2000)
        if send_enabled:
            self._log(
                f"{tag} 发送 -> {item['name']}: {self._fmt_hex(frame)} (超时 {timeout}ms)"
            )
        else:
            self._log(f"{tag} 等待 -> {item['name']} (仅监听，超时 {timeout}ms)")
        self._waiting_for_response = True
        self._any_frame_received = False
        if send_enabled:
            self._send_hex(frame)
        self._wait_timer.start(timeout)

    def _on_test_timeout(self):
        if not self._waiting_for_response:
            return
        self._waiting_for_response = False
        row = self._current_test_index
        result = "超时"
        if 0 <= row < len(self._items):
            item = self._items[row]
            tag = self._attempt_tag(row)
            is_pure_wait = not item.get("send_enabled", True) and not item.get(
                "match_enabled", True
            )
            if is_pure_wait:
                result = "延时到"
                self._log(
                    f"{tag} 结果 -> 延时到 (纯等待 {item.get('timeout_ms', 2000)}ms)"
                )
            elif self._any_frame_received:
                result = "失败"
                self._log(f"{tag} 结果 -> 失败 (超时时间内收到帧但规则均不匹配)")
            else:
                self._log(
                    f"{tag} 结果 -> 超时 (>{item.get('timeout_ms', 2000)}ms 无响应)"
                )
        self._any_frame_received = False
        self._after_attempt(result)

    def _run_lua_script(self, row: int, item: dict[str, Any]):
        """在子线程中执行 Lua 脚本"""
        if not LUA_AVAILABLE:
            self._log(f"{self._attempt_tag(row)} Lua错误 -> lupa 库未安装，请运行: pip install lupa")
            self._after_attempt("失败")
            return
        script = item.get("script", "")
        if not script:
            self._log(f"{self._attempt_tag(row)} Lua错误 -> 脚本内容为空")
            self._after_attempt("失败")
            return
        self._log(f"{self._attempt_tag(row)} Lua -> 执行脚本: {item['name']}")
        self._lua_engine = LuaScriptEngine()
        self._lua_engine.set_serial_worker(self._serial_worker)
        self._lua_engine.set_test_vars(self._test_vars)
        # 日志信号连接到测试日志
        self._lua_engine.log_signal.connect(self._on_lua_log)
        # 完成信号
        self._lua_engine.finished_signal.connect(
            lambda ok, result: self._on_lua_finished(row, ok, result)
        )
        # 设置脚本最大执行时间超时（使用 item 的 timeout_ms）
        timeout = item.get("timeout_ms", 60000)
        self._wait_timer.start(timeout)
        self._wait_timer.timeout.connect(self._on_lua_timeout)
        # 在子线程中运行
        t = threading.Thread(target=self._lua_engine.run, args=(script,), daemon=True)
        t.start()

    def _on_lua_log(self, msg: str):
        """将 Lua 引擎日志输出到测试日志（走唯一写入点，自动保存同源落盘）"""
        self._append_log_line(msg)

    def _on_lua_timeout(self):
        """Lua 脚本超时"""
        if self._lua_engine:
            self._lua_engine.request_stop()
            self._log("[Lua超时] 脚本执行超过最大时间，已请求停止")

    # ------------------------------------------------------------------
    # Python 脚本
    # ------------------------------------------------------------------
    @staticmethod
    def script_result_of(verdict: str) -> str:
        """脚本引擎判决 → 测试结果串（**唯一映射实现**）。"""
        return {
            "pass": "通过",
            "ignore": "忽略",
            "fail": "失败",
            "error": "失败",
        }.get(str(verdict or "").strip().lower(), "失败")

    def _run_python_script(self, row: int, item: dict[str, Any]):
        """在子线程中执行 Python 脚本（沙箱内 exec，阻塞收发）。"""
        script = item.get("script", "")
        if not str(script or "").strip():
            self._log(f"{self._attempt_tag(row)} Python错误 -> 脚本内容为空")
            self._after_attempt("失败")
            return
        engine = PythonScriptEngine()
        engine.set_serial_worker(self._serial_worker)
        engine.set_test_vars(self._test_vars)
        engine.set_parse_provider(self._parse_dict_provider)
        engine.set_timeout(max(1, int(item.get("timeout_ms", 60000))) / 1000.0)
        engine.log_signal.connect(self._on_script_log)
        engine.finished_signal.connect(
            lambda verdict, message: self._on_python_finished(row, verdict, message)
        )
        self._python_engine = engine
        self._log(f"{self._attempt_tag(row)} Python -> 执行脚本: {item['name']}")
        threading.Thread(target=engine.run, args=(script,), daemon=True).start()

    def _on_script_log(self, msg: str):
        """脚本引擎日志 → 测试日志（走页面唯一写入点；无该通道时直接写面板）。"""
        append = getattr(self, "_append_log_line", None)
        if append is not None:
            append(msg)
        else:
            self._log(msg)      # 提交快照里没有 _append_log_line 时走页面既有日志入口

    def _on_python_finished(self, row: int, verdict: str, message: str):
        """Python 脚本结束：判决 → 测试结果（忽略不算失败，继续下一项）。"""
        result = self.script_result_of(verdict)
        self._log(f"{self._attempt_tag(row)} Python -> {result}: {message}")
        engine = self._python_engine
        if engine is not None:
            self._test_vars = engine._test_vars
        self._python_engine = None
        if 0 <= row < len(self._items):
            self._items[row]["last_verdict"] = f"{verdict}: {message}"
        self._after_attempt(result, [message] if message else None)

    def _on_lua_finished(self, row: int, success: bool, result: str):
        """Lua 脚本执行完成回调"""
        # 停止超时计时器
        if self._wait_timer and self._wait_timer.isActive():
            self._wait_timer.stop()
            try:
                self._wait_timer.timeout.disconnect(self._on_lua_timeout)
            except RuntimeError:
                pass
        if 0 <= row < len(self._items):
            if success:
                self._log(f"{self._attempt_tag(row)} Lua -> 完成: {result}")
            else:
                self._log(f"{self._attempt_tag(row)} Lua -> 失败: {result}")
        # 同步 Lua 测试变量
        if self._lua_engine:
            self._test_vars = self._lua_engine._test_vars
        self._lua_engine = None
        self._after_attempt("通过" if success else "失败")

    def _on_serial_log(self, msg: str):
        """将串口收发日志同步到测试日志，方便调试等待场景"""
        if "[接收]" in msg or "[发送]" in msg or "[接收(容错)]" in msg:
            self._log(msg)

    # ------------------------------------------------------------------
    # 日志报文解析（纯文字；用户口径 2026-12-14）
    # ------------------------------------------------------------------
    def _parse_text(self, raw_text: str) -> str:
        """调主窗口注入的解析回调；未注入/异常都返回可读文案（不抛）。"""
        if self._parse_provider is None:
            return "（未注入解析器：该页未接主窗口的协议解析能力）"
        try:
            return self._parse_provider(raw_text) or ""
        except Exception as exc:  # noqa: BLE001 —— 解析失败不能崩页面
            return f"解析失败：{exc}"

    def _maybe_parse_tx(self, frame_hex: str) -> None:
        """勾选「收发时解析」时，发出报文后在测试日志里输出纯文字解析。"""
        if not self.chk_parse_traffic.isChecked():
            return
        self._append_parse_log("解析 ->", self._parse_text(frame_hex))

    def _maybe_parse_rx(self, frame_hex: str) -> None:
        """勾选「收发时解析」时，收到报文后在测试日志里输出纯文字解析。"""
        if not self.chk_parse_traffic.isChecked():
            return
        self._append_parse_log("解析 <-", self._parse_text(frame_hex))

    def _send_hex(self, frame_hex: str) -> None:
        """发送报文（唯一出口）：记最近发送帧 + 真实下发 + 可选纯文字解析。

        发送解析必须发生在**真实发送之后**，日志里 `[n] 发送 ->` 与 `解析 ->`
        才对应得上；``frame_hex`` 不是合法 HEX 时由串口层负责报错，这里不拦。
        """
        frame_hex = str(frame_hex or "").replace(" ", "").upper()
        self._last_sent_hex = frame_hex
        if self._serial_worker is not None:
            self._serial_worker.send_hex_string(frame_hex)
        self._maybe_parse_tx(frame_hex)

    def _on_parse_log(self):
        """「解析日志」：选中行响应帧 → 选中行发送帧 → 最近收到 → 最近发出。

        用户口径（2026-12-14 追加）：发送与接收报文都要能解析，因此种子按
        「哪个方向最近有报文」依次回落，而不是只认接收帧。
        """
        seed = ""
        row = self.table.currentRow()
        if 0 <= row < len(self._items):
            item = self._items[row]
            seed = (item.get("response_frame") or "").strip()
            if not seed:
                seed = str(item.get("frame_hex") or "").strip()
        if not seed:
            seed = self._fmt_hex(getattr(self, "_last_received_hex", ""))
        if not seed:
            seed = self._fmt_hex(getattr(self, "_last_sent_hex", ""))
        LogParseDialog(seed, self._parse_text, self).exec()

    def _append_parse_log(self, title: str, text: str):
        """把多行解析结果整体追加到测试日志（每行一个 block，受 500 行上限保护）。"""
        if not text:
            return
        ts = datetime.now().strftime("%H:%M:%S")
        self._append_log_line(f"[{ts}] {title}")
        for line in text.splitlines():
            self._append_log_line(f"    {line}")

    # ------------------------------------------------------------------
    # 测试日志：自动保存（落盘）+ 浮动窗口
    # ------------------------------------------------------------------
    def _log_dir(self) -> Path:
        """日志目录：``<数据目录>/Output``（与串口工具/蓝牙工具同一约定）。"""
        return Path(self._file_path).parent / "Output"

    def _update_log_state(self, text: str, tooltip: str = ""):
        """右下角日志状态文案（保存中 / 已保存 / 失败原因）。"""
        lbl = getattr(self, "lbl_log_state", None)
        if lbl is None:
            return
        lbl.setText(text)
        lbl.setToolTip(tooltip or text)

    def _ensure_log_writer(self):
        """惰性打开日志文件（首次写日志时创建，避免空会话留下空文件）。

        复用串口/蓝牙工具的 `LogFileWriter`（**单一实现**：逐行 flush、写失败不抛、
        同名不覆盖）；文件头记录方案文件与开始时间，便于事后对上是哪一版方案。
        """
        writer = self._log_writer
        if writer is not None and writer.is_open:
            return writer
        try:
            from serial_tool_widget import LogFileWriter, format_log_time
        except Exception as exc:  # noqa: BLE001 —— 缺依赖不能把测试流程带崩
            self._update_log_state(f"自动保存不可用：{exc}")
            return None

        writer = LogFileWriter(timestamp=True)
        header = [
            "# 测试方案日志（自动保存，与界面「测试日志」逐行一致）",
            f"# 方案文件: {self._file_path}",
            f"# 开始时间: {format_log_time()}",
        ]
        name = f"test_plan_{datetime.now():%Y%m%d_%H%M%S}.log"
        if not writer.open(self._log_dir(), header=header, name=name):
            reason = writer.error or "未知错误"
            self._update_log_state(f"自动保存失败：{reason}", reason)
            return None
        self._log_writer = writer
        self._log_last_path = writer.path
        self._update_log_state(f"自动保存中：{Path(writer.path).name}", writer.path)
        return writer

    def _close_log_writer(self, reason: str = ""):
        """写文件尾（结束时间 / 行数）并关闭；幂等。"""
        writer = self._log_writer
        self._log_writer = None
        if writer is None:
            return
        try:
            from serial_tool_widget import format_log_time

            tail = f"# 结束时间: {format_log_time()}"
            if reason:
                tail += f"  {reason}"
            writer.write_raw(tail)
            writer.write_raw(f"# 共 {writer.line_count} 行")
        except Exception:  # noqa: BLE001 —— 收尾失败不影响退出
            pass
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass
        if writer.path:
            self._update_log_state(f"已保存：{Path(writer.path).name}", writer.path)

    def _append_log_line(self, text: str):
        """**日志唯一写入点**：界面一行 == 文件一行（面板看到什么，文件里就有什么）。

        `LogFileWriter` 写失败（磁盘满 / 无权限 / 文件被删）时不抛：关掉自动保存并
        在状态标签说明原因，测试流程继续（与串口工具同口径）。
        """
        self.log_edit.appendPlainText(text)
        if getattr(self, "_log_autoscroll", True):
            self._scroll_log_to_end()
        if getattr(self, "edit_log_search", None) is not None and self.edit_log_search.text():
            self._refresh_log_search()      # 新日志可能带来新命中：重算并保持当前命中
        if not self._log_auto_save and self._log_writer is None:
            return
        writer = self._log_writer if self._log_writer is not None else self._ensure_log_writer()
        if writer is None:
            return
        if writer.write_line(text):
            return
        reason = writer.error or "未知错误"
        self._log_writer = None
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass
        self._log_auto_save = False
        self.chk_log_autosave.blockSignals(True)
        self.chk_log_autosave.setChecked(False)
        self.chk_log_autosave.blockSignals(False)
        self._update_log_state(f"自动保存已停止：{reason}", reason)

    def _on_log_autosave_toggled(self, checked: bool):
        self._log_auto_save = bool(checked)
        if checked:
            self._ensure_log_writer()
        else:
            self._close_log_writer("手动关闭自动保存")

    def _on_new_log_file(self):
        """一键新建日志文件（按时间命名，如 ``test_plan_20261214_162530.log``）。

        用户口径（2026-12-14）：测试中途要分段留存（换测试项/换台体/复测）时，
        点一下就能起一个新文件，旧文件保留。

        做法：
        1. 先给当前文件写尾（结束时间 / 行数）并关闭 —— 不留半截文件；
        2. 未开「自动保存」时点它**视为开启**（否则新文件建了也没人写）；
        3. 立刻建新文件（`LogFileWriter.open` 用 `unique_log_path` 同名不覆盖，
           同一秒连点两次也不会互相覆盖），并把「已新建」写进新文件。
        """
        self._close_log_writer("手动新建日志")
        if not self._log_auto_save:
            self._log_auto_save = True
            self.chk_log_autosave.blockSignals(True)
            self.chk_log_autosave.setChecked(True)
            self.chk_log_autosave.blockSignals(False)
        writer = self._ensure_log_writer()
        if writer is None:
            QMessageBox.warning(
                self,
                "无法新建日志",
                f"无法创建日志文件，请检查目录权限：\n{self._log_dir()}",
            )
            return
        ts = datetime.now().strftime("%H:%M:%S")
        self._append_log_line(f"[{ts}] 已新建日志文件：{Path(writer.path).name}")

    def _on_open_log_dir(self):
        """打开日志目录（不存在则先建，避免「打开失败」的困惑）。"""
        log_dir = self._log_dir()
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_dir))):
            QMessageBox.warning(self, "提示", f"无法打开日志目录：\n{log_dir}")

    # ------------------------------------------------------------------
    # 日志窗口：自动滚动 / 搜索（用户口径 2026-12-15）
    # ------------------------------------------------------------------
    def _on_log_autoscroll_toggled(self, checked: bool):
        """自动滚动开关：关掉后新日志不再抢走视图（仍写入文件）。"""
        self._log_autoscroll = bool(checked)
        self._save_log_ui_state()
        if self._log_autoscroll:
            self._scroll_log_to_end()

    def _scroll_log_to_end(self):
        bar = getattr(self, "log_edit", None)
        if bar is None:
            return
        sb = bar.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _focus_log_search(self):
        edit = getattr(self, "edit_log_search", None)
        if edit is None:
            return
        edit.setFocus(Qt.FocusReason.ShortcutFocusReason)
        edit.selectAll()

    def eventFilter(self, obj, event):  # noqa: N802 —— Qt 命名
        """搜索框 / 日志文本框按键：命中上下切换。

        - F3 / Shift+F3：下一处 / 上一处（两个控件都支持）
        - Ctrl+G / Ctrl+Shift+G：下一处 / 上一处
        - Alt+↓ / Alt+↑：下一处 / 上一处（不抢日志本身的 ↑/↓ 滚动）
        - 搜索框内：Enter / Shift+Enter、↑ / ↓ 也是上一处 / 下一处；Esc 清空
        """
        search_edit = getattr(self, "edit_log_search", None)
        log_edit = getattr(self, "log_edit", None)
        if event.type() == QEvent.Type.KeyPress and obj in (search_edit, log_edit):
            key = event.key()
            mods = event.modifiers()
            shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
            ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
            alt = bool(mods & Qt.KeyboardModifier.AltModifier)
            if key == Qt.Key.Key_F3:
                (self._on_log_search_prev if shift else self._on_log_search_next)()
                return True
            if ctrl and key == Qt.Key.Key_G:
                (self._on_log_search_prev if shift else self._on_log_search_next)()
                return True
            if alt and key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                (self._on_log_search_prev if key == Qt.Key.Key_Up else self._on_log_search_next)()
                return True
            if obj is search_edit:
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    (self._on_log_search_prev if shift else self._on_log_search_next)()
                    return True
                if not ctrl and not alt and key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                    (self._on_log_search_prev if key == Qt.Key.Key_Up else self._on_log_search_next)()
                    return True
                if key == Qt.Key.Key_Escape:
                    self.edit_log_search.clear()
                    return True
        return super().eventFilter(obj, event)

    def _on_log_search_case_toggled(self, _checked: bool):
        self._save_log_ui_state()
        self._refresh_log_search(reset=True)

    def _on_log_search_changed(self):
        self._refresh_log_search(reset=True)

    def _refresh_log_search(self, reset: bool = False):
        """按当前搜索框重算命中：刷新高亮、计数与当前命中位置。"""
        edit = getattr(self, "edit_log_search", None)
        if edit is None:
            return
        needle = edit.text()
        case = bool(getattr(self, "chk_log_search_case", None) and self.chk_log_search_case.isChecked())
        hits = log_search_hits(self.log_edit.toPlainText(), needle, case)
        self._log_search_hits = hits
        if reset or self._log_search_index >= len(hits):
            self._log_search_index = 0
        self._apply_log_search_highlights()
        if hits:
            self._goto_log_hit(self._log_search_index, scroll=False)
        else:
            self._update_log_search_label()

    def _update_log_search_label(self):
        lbl = getattr(self, "lbl_log_search_count", None)
        if lbl is None:
            return
        needle = self.edit_log_search.text() if hasattr(self, "edit_log_search") else ""
        n = len(self._log_search_hits)
        if not needle:
            lbl.setText("")
        elif not n:
            lbl.setText("无匹配")
        else:
            suffix = "（已截断）" if n >= LOG_SEARCH_MAX_HITS else ""
            lbl.setText(f"{self._log_search_index + 1}/{n}{suffix}")

    def _apply_log_search_highlights(self):
        """把全部命中画成高亮（当前命中用橙色），并保住 ExtraSelection 的 shiboken 生命周期。"""
        widget = getattr(self, "log_edit", None)
        if widget is None:
            return
        doc = widget.document()
        base = QColor(255, 235, 59, 80)
        current = QColor(255, 152, 0, 140)
        sels = []
        for i, (start, end) in enumerate(self._log_search_hits):
            sel = QTextEdit.ExtraSelection()
            cur = QTextCursor(doc)
            cur.setPosition(int(start))
            cur.setPosition(int(end), QTextCursor.MoveMode.KeepAnchor)
            fmt = QTextCharFormat()
            fmt.setBackground(current if i == self._log_search_index else base)
            sel.cursor = cur
            sel.format = fmt
            sels.append(sel)
        self._log_search_selections = sels          # 必须先持引用再 setExtraSelections
        widget.setExtraSelections(sels)

    def _goto_log_hit(self, index: int, scroll: bool = True):
        hits = self._log_search_hits
        if not hits:
            return
        index = clamp_search_index(index, len(hits))
        self._log_search_index = index
        self._apply_log_search_highlights()
        start, end = hits[index]
        cur = QTextCursor(self.log_edit.document())
        cur.setPosition(int(start))
        cur.setPosition(int(end), QTextCursor.MoveMode.KeepAnchor)
        self.log_edit.setTextCursor(cur)
        if scroll:
            self.log_edit.ensureCursorVisible()
        self._update_log_search_label()

    def _on_log_search_next(self):
        if not self._log_search_hits:
            self._refresh_log_search(reset=True)
            return
        self._goto_log_hit(self._log_search_index + 1)

    def _on_log_search_prev(self):
        if not self._log_search_hits:
            self._refresh_log_search(reset=True)
            return
        self._goto_log_hit(self._log_search_index - 1)

    def _load_log_ui_state(self):
        state = load_log_ui_state(getattr(self, "_log_ui_path", None))
        self._log_autoscroll = bool(state.get("autoscroll", True))
        case = bool(state.get("search_case", False))
        for holder, value in (
            (getattr(self, "chk_log_autoscroll", None), self._log_autoscroll),
            (getattr(self, "chk_log_search_case", None), case),
        ):
            if holder is None:
                continue
            holder.blockSignals(True)
            holder.setChecked(value)
            holder.blockSignals(False)

    def _save_log_ui_state(self):
        save_log_ui_state(
            {
                "autoscroll": bool(getattr(self, "_log_autoscroll", True)),
                "search_case": bool(
                    getattr(self, "chk_log_search_case", None)
                    and self.chk_log_search_case.isChecked()
                ),
            },
            getattr(self, "_log_ui_path", None),
        )

    def _on_toggle_float_log(self):
        """浮动 / 停靠：把 `log_edit` 本体在页面布局与顶层窗口之间搬动。"""
        if self._float_log is not None:
            self._float_log.close()      # closeEvent → dock_requested → _dock_log_back
            return
        win = FloatingLogWindow(self.log_panel)
        win.dock_requested.connect(self._dock_log_back)
        self._float_log = win
        self.btn_float_log.setText("停靠")
        set_btn_icon(self.btn_float_log, "dock")
        win.show()
        win.raise_()
        win.activateWindow()

    def _dock_log_back(self):
        """把日志控件搬回页面（幂等；由浮动窗口关闭/按钮触发）。"""
        win = self._float_log
        self._float_log = None
        if win is not None:
            # 先搬回页面布局（自动 reparent），再销毁窗口 —— 反过来会把面板一起删掉
            if self._log_layout is not None:
                self._log_layout.addWidget(self.log_panel, 1)
            try:
                win.hide()
                win.deleteLater()
            except RuntimeError:
                pass
        self.btn_float_log.setText("浮动")
        set_btn_icon(self.btn_float_log, "float")

    def shutdown(self):
        """主窗口关闭时收尾：浮动窗口停靠 + 非模态对话框关闭 + 日志文件落尾关闭（幂等）。"""
        for attr in ("_item_dialog", "_verdict_dialog", "_flow_dialog"):
            dlg = getattr(self, attr, None)
            if dlg is not None:
                try:
                    dlg.close()
                    dlg.deleteLater()
                except RuntimeError:
                    pass
                setattr(self, attr, None)
        try:
            if self._float_log is not None:
                self._dock_log_back()
        except Exception:  # noqa: BLE001
            pass
        try:
            self._close_log_writer("程序退出")
        except Exception:  # noqa: BLE001
            pass

    def _check_persistent_items(self, received_hex: str):
        """检查所有后台监听项，匹配则自动响应"""
        check_count = 0
        match_count = 0
        for pi_idx, pi in enumerate(self._items):
            if not pi.get("persistent", False):
                continue
            if not pi.get("match_enabled", True):
                self._log(f"[后台 {pi_idx + 1}] 跳过 -> {pi['name']}: 未启用匹配")
                continue
            rule = pi.get("match_rule", "")
            if not rule:
                self._log(f"[后台 {pi_idx + 1}] 跳过 -> {pi['name']}: 匹配规则为空")
                continue
            check_count += 1
            mode = pi.get("match_mode", "HEX")
            if self._match_frame(rule, received_hex, mode):
                match_count += 1
                self._log(
                    f"[后台 {pi_idx + 1}] 匹配 -> {pi['name']}: {self._fmt_hex(received_hex)}"
                )
                resp_raw = pi.get("response_frame", "")
                resp_frame = process_response_frame(resp_raw)
                if resp_frame and self._serial_worker and self._serial_worker.is_open():
                    self._log(
                        f"[后台 {pi_idx + 1}] 响应 -> {self._fmt_hex(resp_frame)}"
                    )
                    self._send_hex(resp_frame)
                else:
                    self._log(f"[后台 {pi_idx + 1}] 未响应 -> 响应帧为空或串口未打开")
                pi["match_count"] = pi.get("match_count", 0) + 1
                self._refresh_table_row(pi_idx)
                self._update_bg_status()
            else:
                self._log(
                    f"[后台 {pi_idx + 1}] 不匹配 -> {pi['name']} | 规则:{self._fmt_hex(rule)} ≠ 收到:{self._fmt_hex(received_hex)}"
                )
        if check_count > 0 and match_count == 0:
            self._log(f"[后台] 已检查 {check_count} 个后台项，均不匹配")

    def _judge_verdict(self, item: dict, received_hex: str):
        """按 item 的判决条件判定收到的帧 → ``(ok|None, 明细行)``。

        - 未设条件 ⇒ ``(True, [])``（只看匹配规则，行为与改动前一致）
        - 无解析器 / 解析异常 / 解析结果为空 ⇒ ``(None, ["无法判定：…"])``
          —— 上层按**失败**处理，绝不冒充通过
        """
        verdict = vengine.normalize_verdict(item.get("verdict"))
        if not verdict:
            return True, []
        if self._parse_dict_provider is None:
            return None, ["无法判定：未注入解析器（主窗口未提供判决解析回调）"]
        try:
            parse_result = self._parse_dict_provider(received_hex)
        except Exception as exc:  # noqa: BLE001 —— 判决失败必须外显
            return None, [f"无法判定：解析异常（{type(exc).__name__}: {exc}）"]
        res = vengine.evaluate(verdict["conditions"], verdict["logic"], parse_result)
        return res.ok, list(res.lines or [])

    def _log_verdict(self, row: int, ok, lines) -> None:
        """把判决逐条明细写进日志（通过也写，便于事后核查依据）。"""
        if not lines:
            return
        tag = self._attempt_tag(row)
        for line in lines:
            self._log(f"{tag} 判决 {line}")
        summary = ""
        if 0 <= row < len(self._items):
            summary = vengine.summarize(self._items[row].get("verdict"))
        text = "通过" if ok is True else ("不通过" if ok is False else "无法判定")
        self._log(f"{tag} 判决结果 -> {text}（{summary or '无'}）")

    def _send_auto_response(self, row: int, item: dict) -> None:
        """匹配/判决通过后发送该项配置的「响应帧」（原有行为）。"""
        resp_frame = process_response_frame(item.get("response_frame", ""))
        if not resp_frame:
            return
        self._log(f"{self._attempt_tag(row)} 响应 -> {self._fmt_hex(resp_frame)}")
        if self._serial_worker is not None:
            self._serial_worker.send_hex_string(resp_frame)

    def _on_frame_received(self, frame: bytes):
        received_hex = frame.hex().upper()
        # 记住最近一帧：「解析日志」在选中行没有响应帧时用它
        self._last_received_hex = received_hex
        # 可选：收到即输出纯文字解析（勾「收发时解析」才刷日志，默认关）
        self._maybe_parse_rx(received_hex)

        # ---- 当前步骤匹配 ----
        if self._waiting_for_response:
            row = self._current_test_index
            if 0 <= row < len(self._items):
                item = self._items[row]
                self._any_frame_received = True
                self._log(f"{self._attempt_tag(row)} 接收 <- {self._fmt_hex(received_hex)}")

                if not item.get("match_enabled", True):
                    # 未启用匹配
                    if item.get("send_enabled", True):
                        # 发送帧模式：收到任意响应即进入判决（无判决条件 = 直接通过）
                        self._waiting_for_response = False
                        if self._wait_timer and self._wait_timer.isActive():
                            self._wait_timer.stop()
                        item["last_rx_hex"] = received_hex
                        ok, lines = self._judge_verdict(item, received_hex)
                        self._log_verdict(row, ok, lines)
                        if ok is True:
                            self._log(
                                f"{self._attempt_tag(row)} 结果 -> 通过 (未启用匹配)"
                            )
                            self._send_auto_response(row, item)
                            self._after_attempt("通过", lines)
                        else:
                            reason = "判决不符" if ok is False else "无法判定"
                            self._log(
                                f"{self._attempt_tag(row)} 结果 -> 失败"
                                f" ({reason}；未启用匹配)"
                            )
                            self._after_attempt("失败", lines)
                        return
                    else:
                        # 纯等待模式：忽略帧，仅靠超时结束
                        self._log(f"[{row + 1}] 忽略 -> 纯等待模式，不匹配帧")
                        if self._testing:
                            self._check_persistent_items(received_hex)
                        return

                mode = item.get("match_mode", "HEX")
                rule = item.get("match_rule", "")
                if self._match_frame(rule, received_hex, mode):
                    # 匹配成功：停等 → 判决 → 推进（判决不符立即判失败，不再等后续帧）
                    self._waiting_for_response = False
                    if self._wait_timer and self._wait_timer.isActive():
                        self._wait_timer.stop()
                    item["last_rx_hex"] = received_hex
                    ok, lines = self._judge_verdict(item, received_hex)
                    self._log_verdict(row, ok, lines)
                    if ok is True:
                        self._log(f"{self._attempt_tag(row)} 结果 -> 通过")
                        self._send_auto_response(row, item)
                        self._after_attempt("通过", lines)
                    else:
                        reason = "判决不符" if ok is False else "无法判定"
                        self._log(f"{self._attempt_tag(row)} 结果 -> 失败 ({reason})")
                        self._after_attempt("失败", lines)
                    return
                else:
                    # 匹配失败 → 转到后台任务检查
                    self._log(f"[{row + 1}] 不匹配 -> 转到后台检查...")
                    if self._testing:
                        self._check_persistent_items(received_hex)
                    return

        # 无等待步骤时，检查后台任务
        if self._testing:
            self._check_persistent_items(received_hex)

    # ------------------------------------------------------------------
    # 匹配引擎
    # ------------------------------------------------------------------
    @staticmethod
    def _match_frame(rule: str, actual: str, mode: str) -> bool:
        """匹配响应帧

        Args:
            rule: 匹配规则，XX 为通配符
            actual: 实际接收到的帧（HEX 字符串无空格）
            mode: ``HEX`` / ``HEX包含`` / ``ASCII``（见 `MATCH_MODES`）

        语义：
        - ``HEX`` / ``ASCII``：**整帧等长**比对，``XX``（两个字符）不判断；
        - ``HEX包含`` / ``ASCII包含``：只要 ``actual`` 中**任意起始位置**的片段
          与规则匹配即通过（``XX`` 仍作通配，故按滑动窗口逐位比对）；
          规则为空 → 不通过（空规则不能"什么都匹配"，否则每帧都算通过）。

        用户口径（2026-12-14）：现场应答常带前后缀，长度也不固定，只要求
        「响应报文里包含了规则子串」就判通过。
        """
        mode_text = str(mode or "HEX")
        contains = "包含" in mode_text
        is_ascii = "ASCII" in mode_text.upper()

        if is_ascii:
            expected = rule
            actual_clean = actual
        else:
            expected = rule.replace(" ", "").upper()
            actual_clean = actual.replace(" ", "").upper()

        if not expected:
            return False

        def _matches_at(start: int) -> bool:
            """expected 是否与 actual_clean[start:] 起等长匹配（XX 通配）。"""
            i = 0
            n = len(expected)
            while i < n:
                if i + 1 < n and expected[i] == "X" and expected[i + 1] == "X":
                    i += 2
                    continue
                if start + i >= len(actual_clean) or expected[i] != actual_clean[start + i]:
                    return False
                i += 1
            return True

        if contains:
            if len(expected) > len(actual_clean):
                return False
            # 无通配符时直接子串查找（更快，也避免逐位移窗）
            if "XX" not in expected:
                return expected in actual_clean
            return any(
                _matches_at(start)
                for start in range(len(actual_clean) - len(expected) + 1)
            )

        if len(expected) != len(actual_clean):
            return False
        return _matches_at(0)

    # ------------------------------------------------------------------
    # 辅助方法
    # ------------------------------------------------------------------
    def _refresh_table_row(self, row: int):
        if row < 0 or row >= len(self._items):
            return
        item = self._items[row]
        if item.get("flow_type") in FLOW_TYPES:
            self.table.blockSignals(True)
            self.table.item(row, 0).setText(str(row + 1))
            self.table.item(row, 1).setText(item["name"])
            status_item = self.table.item(row, 5)
            status_text = item.get("status", "待测")
            status_item.setText(status_text)
            self._set_status_style(status_item, status_text)
            result_item = self.table.item(row, 9)
            result_text = item.get("test_result", "未测")
            result_item.setText(result_text)
            self._set_result_style(result_item, result_text)
            summary = self._flow_summary_text(item)
            if self.table.item(row, 2) is not None:
                self.table.item(row, 2).setText(summary)
            if self.table.item(row, 11) is not None:
                self.table.item(row, 11).setText(summary)
            self.table.blockSignals(False)
            return
        self.table.blockSignals(True)
        # 序号
        self.table.item(row, 0).setText(str(row + 1))
        # 名称
        self.table.item(row, 1).setText(item["name"])
        # 帧内容
        self.table.item(row, 2).setText(self._fmt_hex(item["frame_hex"]))
        # 发送
        send_chk = self.table.item(row, 4)
        send_chk.setCheckState(
            Qt.CheckState.Checked
            if item.get("send_enabled", True)
            else Qt.CheckState.Unchecked
        )
        persistent = item.get("persistent", False)
        # 状态
        status_item = self.table.item(row, 5)
        if persistent:
            mc = item.get("match_count", 0)
            status_text = f"监听中({mc})" if mc else "监听中"
        else:
            status_text = item.get("status", "待测")
        status_item.setText(status_text)
        self._set_status_style(status_item, status_text)
        # 启用匹配
        chk_item = self.table.item(row, 6)
        chk_item.setCheckState(
            Qt.CheckState.Checked
            if item.get("match_enabled", True)
            else Qt.CheckState.Unchecked
        )
        # 匹配规则（带空格的 hex）
        self.table.item(row, 7).setText(self._fmt_hex(item.get("match_rule", "")))
        # 测试结果（带颜色）
        result_item = self.table.item(row, 9)
        if persistent:
            mc = item.get("match_count", 0)
            result_text = f"匹配: {mc}" if mc > 0 else "监听中"
        else:
            result_text = item.get("test_result", "未测")
        result_item.setText(result_text)
        self._set_result_style(result_item, result_text)
        # 响应帧（保留原始内容，方便查看标记）
        self.table.item(row, 11).setText(item.get("response_frame", ""))
        self.table.blockSignals(False)

    def _log(self, msg: str):
        ts = datetime.now().strftime("%H:%M:%S")
        self._append_log_line(f"[{ts}] {msg}")

    # ── 主题（勾选框/徽章的浅色硬编码必须跟着主题走）─────────────────
    def _toolbar_check_qss(self) -> str:
        """工具栏胶囊勾选框样式（「失败时停止」「收发时解析」共用同一套配色）。"""
        if self._dark:
            box = ("background-color: #1B3A5C; border: 1px solid #3F6E9E; "
                   "color: #90CAF9;")
            chk, border = "#1565C0", "#3F6E9E"
            unchecked = "#1E1E1E"
        else:
            box = ("background-color: #E3F2FD; border: 1px solid #90CAF9; "
                   "color: #1565C0;")
            chk, border = "#1565C0", "#90CAF9"
            unchecked = "#FFFFFF"
        return (
            f"QCheckBox {{ spacing: 6px; padding: 4px 10px; {box}"
            " border-radius: 4px; font-weight: bold; }"
            "QCheckBox::indicator { width: 16px; height: 16px; }"
            f"QCheckBox::indicator:checked {{ background-color: {chk};"
            f" border: 2px solid {chk}; }}"
            f"QCheckBox::indicator:unchecked {{ background-color: {unchecked};"
            f" border: 2px solid {border}; }}"
        )

    def _apply_stop_on_fail_style(self) -> None:
        """「失败时停止」勾选框的胶囊样式（深色下用深底浅字）。"""
        self.chk_stop_on_fail.setStyleSheet(self._toolbar_check_qss())

    def _apply_parse_traffic_style(self) -> None:
        """「收发时解析」勾选框：与「失败时停止」同一套胶囊样式（深/浅都跟主题）。"""
        chk = getattr(self, "chk_parse_traffic", None)
        if chk is not None:
            chk.setStyleSheet(self._toolbar_check_qss())

    def _apply_table_check_style(self) -> None:
        """表格内勾选框（启用/后台）样式：未勾选底色不能是白块。"""
        border = "#5B6B7C" if self._dark else "#B0BEC5"
        unchecked = "#1E1E1E" if self._dark else "#FFFFFF"
        self.table.setStyleSheet(
            "QTableWidget::item { padding: 4px; }"
            "QCheckBox::indicator { width: 16px; height: 16px; }"
            "QCheckBox::indicator:checked { background-color: #1565C0;"
            " border: 2px solid #1565C0; }"
            f"QCheckBox::indicator:unchecked {{ background-color: {unchecked};"
            f" border: 2px solid {border}; }}"
        )

    def restyle_for_theme(self, dark: bool) -> None:
        """切深浅主题：勾选框胶囊/表格勾选框/后台状态徽章（其余交给 QSS）。"""
        self._dark = bool(dark)
        self._flow_dark = bool(dark)
        try:
            self._apply_stop_on_fail_style()
            self._apply_parse_traffic_style()
            self._apply_table_check_style()
            self._update_bg_status()
            self._fit_table_layout()
            flow = getattr(self, "flow_view", None)
            if flow is not None:
                flow.set_theme(self._flow_dark)
            self._unify_page_button_heights()
        except RuntimeError:
            pass

    def _update_bg_status(self):
        """更新后台状态标签"""
        bg_items = [p for p in self._items if p.get("persistent")]
        total_matches = sum(p.get("match_count", 0) for p in bg_items)
        count = len(bg_items)
        if count:
            self.lbl_bg_status.setText(f"后台: {count} 项 | 匹配: {total_matches} 次")
            self.lbl_bg_status.setStyleSheet(
                "QLabel { background-color: #E8F5E9; border: 1px solid #A5D6A7; border-radius: 3px; "
                "padding: 4px 10px; font-weight: bold; color: #2E7D32; font-size: 12px; }"
            )
        else:
            self.lbl_bg_status.setText("后台: 0 项 | 匹配: 0 次")
            if self._dark:
                bg, bd, fg = "#2A2A2A", "#4A4A4A", "#B0BEC5"
            else:
                bg, bd, fg = "#F5F5F5", "#BDBDBD", "#757575"
            self.lbl_bg_status.setStyleSheet(
                f"QLabel {{ background-color: {bg}; border: 1px solid {bd};"
                f" border-radius: 3px; padding: 4px 10px; font-weight: bold;"
                f" color: {fg}; font-size: 12px; }}"
            )

    def _on_log_context_menu(self, pos):
        """日志区域右键菜单"""
        menu = QMenu(self)
        clear_action = menu.addAction("清空日志")
        copy_action = menu.addAction("复制")
        select_all_action = menu.addAction("全选")
        action = menu.exec(self.log_edit.mapToGlobal(pos))
        if action == clear_action:
            self.log_edit.clear()
        elif action == copy_action:
            self.log_edit.copy()
        elif action == select_all_action:
            self.log_edit.selectAll()

    @staticmethod
    def _fmt_hex(hex_str: str) -> str:
        s = hex_str.replace(" ", "").upper()
        return " ".join(s[i : i + 2] for i in range(0, len(s), 2))

    def _stop_test(self):
        self._stop_requested = True
        if self._wait_timer and self._wait_timer.isActive():
            self._wait_timer.stop()
        if self._round_gap_timer is not None and self._round_gap_timer.isActive():
            self._round_gap_timer.stop()
        if getattr(self, "_python_engine", None) is not None:
            self._python_engine.request_stop("页面收尾")
        self._testing = False
        self._waiting_for_response = False

    # ------------------------------------------------------------------
    # 自动持久化
    # ------------------------------------------------------------------
    def set_file_path(self, file_path: Path | None = None):
        """动态更新配置文件路径并重新加载（重置为默认用例后加载新文件）"""
        self._file_path = file_path or TEST_PLAN_PATH
        self._cases = [coerce_case({"name": "默认测试用例"})]
        self._current_case_id = self._cases[0]["id"]
        self._items = self._cases[0]["steps"]
        self._round_count = ROUND_COUNT_DEFAULT
        self._round_gap_ms = ROUND_GAP_MS_DEFAULT
        self._apply_round_settings()
        self._refresh_case_list()
        self._refresh_table()
        self._update_case_title()
        self._auto_load()

    def _auto_save(self):
        """自动保存全部用例到配置指定的文件（顶层保持 v2 兼容字段）"""
        try:
            self._sync_active_case_meta()
            case = self._active_case()
            case["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            payload = cases_to_payload(self._cases, self._current_case_id)
            with open(self._file_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[测试方案自动保存失败] {e}")

    def _auto_load(self):
        """自动加载配置指定路径的方案（兼容旧 v2/数组，自动包装为默认用例）"""
        if not self._file_path.exists():
            self._refresh_case_list()
            self._update_case_title()
            return
        try:
            with open(self._file_path, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, (list, dict)):
                return
            cases, active_id = cases_from_payload(data)
            if not cases:
                return
            self._cases = cases
            self._current_case_id = active_id
            case = self._active_case()
            self._items = case["steps"]
            self._round_count = case["round_count"]
            self._round_gap_ms = case["round_gap_ms"]
            self._apply_round_settings()
            self._refresh_table()
            self._refresh_case_list()
            self._update_case_title()
            self._log(
                f"[自动加载] 已从 {self._file_path.name} 加载 {len(self._cases)} 个用例"
                f"（当前：{case.get('name', '未命名用例')}，{len(self._items)} 项）"
                + (
                    f"（整表 {self._round_count} 轮 / 轮间 {self._round_gap_ms}ms）"
                    if self._round_count > 1 or self._round_gap_ms
                    else ""
                )
            )
            self._update_bg_status()
        except Exception as e:
            print(f"[测试方案自动加载失败] {e}")
