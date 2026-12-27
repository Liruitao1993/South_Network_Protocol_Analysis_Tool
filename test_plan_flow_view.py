# -*- coding: utf-8 -*-
"""测试方案 · 流程图视图（步骤面板 + 画布 + 节点/连线）。

该模块原本被根目录 ``/test_*.py`` 忽略规则误伤，未随远程提交入库；
这里按 ``test_plan_widget`` 与 ``test/test_test_plan_flow_*.py`` 的契约补齐。
"""

from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsPolygonItem,
    QGraphicsScene,
    QGraphicsView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QVBoxLayout,
    QWidget,
)

import verdict_engine as vengine

MIME_STEP = "application/x-testplan-step"
CANVAS_LEFT = 40
CANVAS_TOP = 40
COL_WIDTH = 260
ROW_HEIGHT = 120
NODE_WIDTH = 220
NODE_HEIGHT = 86
GRID = 8

STEP_PALETTE_ITEMS: list[tuple[str, str, str]] = [
    ("send", "发送帧", "发送报文并等待匹配"),
    ("wait", "等待", "仅等待超时，不发送"),
    ("listen", "后台监听", "后台持续监听响应"),
    ("lua", "Lua脚本", "Lua 脚本步骤"),
    ("python", "Python脚本", "Python 脚本步骤"),
    ("condition", "条件分支", "根据条件跳转到不同步骤"),
    ("loop", "循环跳转", "固定次数或条件循环"),
]

_KIND_LABELS = {
    "send": "发送帧",
    "wait": "等待",
    "listen": "后台监听",
    "lua": "Lua脚本",
    "python": "Python脚本",
    "condition": "条件分支",
    "loop": "循环跳转",
    "step": "步骤",
}

_KIND_COLORS = {
    "send": "#2563eb",
    "wait": "#64748b",
    "listen": "#0d9488",
    "lua": "#7c3aed",
    "python": "#16a34a",
    "condition": "#d97706",
    "loop": "#dc2626",
    "step": "#475569",
}


def auto_columns_for_count(count: int) -> int:
    """按步骤数自动选择列数：3→1、6→2、12→3（每列约 4 步，最多 4 列）。"""
    try:
        n = int(count)
    except (TypeError, ValueError):
        n = 0
    if n <= 0:
        return 1
    return max(1, min(4, (n + 3) // 4))


def step_kind(item: Any) -> str:
    """步骤类型归类：condition / loop / listen / lua / python / send / wait。"""
    if not isinstance(item, dict):
        return "step"
    flow_type = str(item.get("flow_type") or "")
    if flow_type in ("condition", "loop"):
        return flow_type
    if item.get("persistent"):
        return "listen"
    if item.get("is_lua_script"):
        return "lua"
    if str(item.get("script_kind") or "") == "python":
        return "python"
    send_enabled = bool(item.get("send_enabled", True))
    match_enabled = bool(item.get("match_enabled", True))
    if send_enabled and match_enabled:
        return "send"
    if not send_enabled and not match_enabled:
        return "wait"
    return "send" if send_enabled else "wait"


def _target_label(target: Any, steps: list[dict] | None) -> str:
    target = str(target or "")
    if target == "__end__":
        return "结束本轮"
    if not target:
        return "下一步"
    for i, step in enumerate(steps or []):
        if str(step.get("step_id") or "") == target:
            return f"第 {i + 1} 步「{step.get('name', '')}」"
    return "（目标步骤缺失）"


def node_summary(item: dict, steps: list[dict] | None = None) -> tuple[str, str, str]:
    """返回 (类型标签, 摘要, 跳转说明)。"""
    item = item if isinstance(item, dict) else {}
    kind = step_kind(item)
    label = _KIND_LABELS.get(kind, "步骤")
    sub = ""
    foot = ""
    if kind == "condition":
        if str(item.get("cond_mode") or "result") == "parse":
            sub = "应答条件：" + vengine.summarize(item.get("condition"))
        else:
            sub = "上一步结果=" + str(item.get("cond_result") or "pass")
        foot = (
            f"满足→{_target_label(item.get('true_target'), steps)}"
            f" | 不满足→{_target_label(item.get('false_target'), steps)}"
        )
    elif kind == "loop":
        mode = str(item.get("loop_mode") or "count")
        if mode == "count":
            sub = f"固定 {int(item.get('loop_count', 2) or 2)} 次"
        else:
            cond = "上一步结果=" + str(item.get("cond_result") or "pass")
            if str(item.get("cond_mode") or "result") == "parse":
                cond = "应答条件：" + vengine.summarize(item.get("condition"))
            sub = f"条件满足继续（{cond}，上限 {int(item.get('loop_max', 10) or 10)} 次）"
        foot = f"跳回 {_target_label(item.get('loop_start'), steps)}"
    elif kind == "send":
        sub = str(item.get("frame_hex") or "")
    elif kind == "wait":
        sub = f"超时 {int(item.get('timeout_ms', 2000) or 2000)} ms"
    elif kind == "listen":
        sub = "持续监听"
    elif kind in ("lua", "python"):
        sub = "脚本"
    return label, sub, foot


class FlowNodeItem(QGraphicsItem):
    """流程图画布上的单个节点。"""

    def __init__(self, item: dict, step_index: int, dark: bool = False, parent=None):
        super().__init__(parent)
        self._item = item
        self.step_index = int(step_index)
        self._dark = bool(dark)
        self._steps: list[dict] = []
        self._width = NODE_WIDTH
        self._height = NODE_HEIGHT
        self.setFlags(
            QGraphicsItem.GraphicsItemFlag.ItemIsMovable
            | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)
        self.setZValue(1)

    def boundingRect(self) -> QRectF:
        return QRectF(-2, -2, self._width + 4, self._height + 4)

    def badge_rect(self) -> QRectF:
        return QRectF(self._width - 32, 6, 26, 20)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        kind = step_kind(self._item)
        accent = QColor(_KIND_COLORS.get(kind, "#475569"))
        bg = QColor("#1f2937" if self._dark else "#ffffff")
        fg = QColor("#f8fafc" if self._dark else "#0f172a")
        muted = QColor("#94a3b8" if self._dark else "#475569")
        border = accent
        border_w = 2.0 if self.isSelected() else 1.2

        rect = QRectF(0, 0, self._width, self._height)
        path = QPainterPath()
        path.addRoundedRect(rect, 8, 8)
        painter.setBrush(QBrush(bg))
        painter.setPen(QPen(border, border_w))
        painter.drawPath(path)

        # 左侧色条
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(accent))
        painter.drawRoundedRect(QRectF(0, 0, 5, self._height), 2, 2)

        label, sub, foot = node_summary(self._item, self._steps)
        title = str(self._item.get("name") or label)
        fm = QFontMetrics(painter.font())
        text_w = self._width - 20
        title_font = QFont(painter.font())
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QPen(fg))
        painter.drawText(
            QRectF(12, 6, text_w - 30, 20),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            fm.elidedText(title, Qt.TextElideMode.ElideRight, int(text_w - 30)),
        )
        small = QFont(painter.font())
        small.setBold(False)
        small.setPointSize(max(7, small.pointSize() - 1))
        painter.setFont(small)
        fm2 = QFontMetrics(small)
        painter.setPen(QPen(muted))
        painter.drawText(
            QRectF(12, 28, text_w, 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            fm2.elidedText(f"{label} · {sub}", Qt.TextElideMode.ElideRight, int(text_w)),
        )
        if foot:
            painter.drawText(
                QRectF(12, 48, text_w, 18),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                fm2.elidedText(foot, Qt.TextElideMode.ElideRight, int(text_w)),
            )

        # 右上角 ▶ 单步运行徽标
        badge = self.badge_rect()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(accent))
        painter.drawRoundedRect(badge, 4, 4)
        painter.setPen(QPen(QColor("#ffffff")))
        badge_font = QFont(small)
        badge_font.setBold(True)
        painter.setFont(badge_font)
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, "▶")

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.badge_rect().contains(event.pos()):
            scene = self.scene()
            if scene is not None and hasattr(scene, "run_requested"):
                scene.run_requested.emit(self.step_index)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            scene = self.scene()
            if scene is not None and hasattr(scene, "edit_requested"):
                scene.edit_requested.emit(self.step_index)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:
        scene = self.scene()
        if scene is None:
            return
        menu = QMenu()
        act_edit = menu.addAction("编辑步骤")
        act_run = menu.addAction("▶ 运行此步骤")
        act_insert = menu.addAction("在此步骤后插入步骤")
        act_delete = menu.addAction("删除步骤")
        menu.addSeparator()
        act_up = menu.addAction("上移")
        act_down = menu.addAction("下移")
        chosen = menu.exec(event.screenPos())
        if chosen is act_edit:
            scene.edit_requested.emit(self.step_index)
        elif chosen is act_run:
            scene.run_requested.emit(self.step_index)
        elif chosen is act_insert:
            scene.insert_step_requested.emit(self.step_index)
        elif chosen is act_delete:
            scene.delete_requested.emit(self.step_index)
        elif chosen is act_up:
            scene.move_step(self.step_index, -1)
        elif chosen is act_down:
            scene.move_step(self.step_index, 1)

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            scene = self.scene()
            if scene is not None and hasattr(scene, "update_edges"):
                scene.update_edges()
        return super().itemChange(change, value)

    def set_theme(self, dark: bool) -> None:
        self._dark = bool(dark)
        self.update()


class FlowScene(QGraphicsScene):
    """流程图场景：节点、连线、布局与坐标提交。"""

    run_requested = Signal(int)
    edit_requested = Signal(int)
    delete_requested = Signal(int)
    insert_step_requested = Signal(int)
    layout_changed = Signal(dict)
    order_changed = Signal(list)

    def __init__(self, dark: bool = False, parent=None):
        super().__init__(parent)
        self.nodes: list[FlowNodeItem] = []
        self._edges: list[QGraphicsItem] = []
        self._steps: list[dict] = []
        self._layout_columns = 0
        self._dark = bool(dark)
        self.setBackgroundBrush(QBrush(QColor("#111827" if dark else "#f8fafc")))

    def set_steps(self, items: list[dict], selected: int = -1) -> None:
        for node in self.nodes:
            self.removeItem(node)
        for edge in self._edges:
            self.removeItem(edge)
        self.nodes = []
        self._edges = []
        self._steps = list(items or [])
        n = len(self._steps)
        cols = self._layout_columns or auto_columns_for_count(n)
        rows = max(1, (n + cols - 1) // cols) if n else 1
        for i, item in enumerate(self._steps):
            node = FlowNodeItem(item, i, self._dark)
            node._steps = self._steps
            fx = item.get("flow_x")
            fy = item.get("flow_y")
            if fx is not None and fy is not None:
                try:
                    x, y = float(fx), float(fy)
                except (TypeError, ValueError):
                    x, y = self._auto_pos(i, rows)
            else:
                x, y = self._auto_pos(i, rows)
            node.setPos(x, y)
            self.addItem(node)
            self.nodes.append(node)
        if 0 <= selected < len(self.nodes):
            self.nodes[selected].setSelected(True)
        self.update_edges()
        self.update_scene_rect()

    def _auto_pos(self, index: int, rows: int) -> tuple[float, float]:
        col = index // rows
        row = index % rows
        return (
            float(CANVAS_LEFT + col * COL_WIDTH),
            float(CANVAS_TOP + row * ROW_HEIGHT),
        )

    def _node_by_step_id(self, step_id: str) -> FlowNodeItem | None:
        for node in self.nodes:
            if str(node._item.get("step_id") or "") == step_id:
                return node
        return None

    def _add_edge(self, path: QPainterPath, color: str, dashed: bool = False) -> None:
        item = QGraphicsPathItem(path)
        pen = QPen(QColor(color), 1.6)
        if dashed:
            pen.setStyle(Qt.PenStyle.DashLine)
        item.setPen(pen)
        item.setZValue(0)
        self.addItem(item)
        self._edges.append(item)
        # 箭头
        if path.elementCount() >= 2:
            p1 = path.pointAtPercent(0.92)
            p2 = path.pointAtPercent(1.0)
            angle = math.atan2(p2.y() - p1.y(), p2.x() - p1.x())
            size = 7.0
            arrow = QPolygonF(
                [
                    p2,
                    QPointF(
                        p2.x() - size * math.cos(angle - 0.4),
                        p2.y() - size * math.sin(angle - 0.4),
                    ),
                    QPointF(
                        p2.x() - size * math.cos(angle + 0.4),
                        p2.y() - size * math.sin(angle + 0.4),
                    ),
                ]
            )
            poly = QGraphicsPolygonItem(arrow)
            poly.setPen(Qt.PenStyle.NoPen)
            poly.setBrush(QBrush(QColor(color)))
            poly.setZValue(0)
            self.addItem(poly)
            self._edges.append(poly)

    def update_edges(self) -> None:
        for edge in self._edges:
            self.removeItem(edge)
        self._edges = []
        n = len(self.nodes)
        if n == 0:
            return
        for i, node in enumerate(self.nodes):
            item = node._item
            kind = step_kind(item)
            src = node.pos()
            src_right = QPointF(src.x() + NODE_WIDTH, src.y() + NODE_HEIGHT / 2)
            if kind == "condition":
                for target_key, color, label in (
                    ("true_target", "#16a34a", "满足"),
                    ("false_target", "#dc2626", "不满足"),
                ):
                    target = str(item.get(target_key) or "")
                    if target == "__end__":
                        end = QPointF(src.x() + NODE_WIDTH + 70, src.y() + NODE_HEIGHT / 2)
                        path = QPainterPath(src_right)
                        path.lineTo(end)
                        self._add_edge(path, color)
                        continue
                    if not target:
                        if i + 1 < n:
                            dst = self.nodes[i + 1].pos()
                            path = QPainterPath(src_right)
                            path.lineTo(QPointF(dst.x(), dst.y() + NODE_HEIGHT / 2))
                            self._add_edge(path, color)
                        continue
                    dst_node = self._node_by_step_id(target)
                    if dst_node is not None:
                        dst = dst_node.pos()
                        path = QPainterPath(src_right)
                        path.lineTo(QPointF(dst.x(), dst.y() + NODE_HEIGHT / 2))
                        self._add_edge(path, color)
            elif kind == "loop":
                target = str(item.get("loop_start") or "")
                dst_node = self._node_by_step_id(target) if target else None
                if dst_node is not None:
                    dst = dst_node.pos()
                    p1 = QPointF(src.x(), src.y() + NODE_HEIGHT / 2)
                    p2 = QPointF(dst.x(), dst.y() + NODE_HEIGHT / 2)
                    path = QPainterPath(p1)
                    mid_x = min(p1.x(), p2.x()) - 40
                    path.cubicTo(
                        QPointF(mid_x, p1.y()),
                        QPointF(mid_x, p2.y()),
                        p2,
                    )
                    self._add_edge(path, "#dc2626", dashed=True)
            else:
                if i + 1 < n:
                    dst = self.nodes[i + 1].pos()
                    path = QPainterPath(src_right)
                    path.lineTo(QPointF(dst.x(), dst.y() + NODE_HEIGHT / 2))
                    self._add_edge(path, "#64748b")

    def commit_positions(self) -> None:
        layout: dict[str, list[float]] = {}
        for node in self.nodes:
            x = round(node.pos().x() / GRID) * GRID
            y = round(node.pos().y() / GRID) * GRID
            node.setPos(x, y)
            sid = str(node._item.get("step_id") or "")
            if sid:
                layout[sid] = [float(x), float(y)]
        self.layout_changed.emit(layout)
        self.update_edges()
        self.update_scene_rect()

    def apply_auto_layout(self, columns: int | None = None) -> None:
        n = len(self.nodes)
        if n == 0:
            return
        cols = self._layout_columns if columns is None else int(columns or 0)
        if cols <= 0:
            cols = auto_columns_for_count(n)
        rows = max(1, (n + cols - 1) // cols)
        layout: dict[str, list[float]] = {}
        for i, node in enumerate(self.nodes):
            x, y = self._auto_pos(i, rows)
            node.setPos(x, y)
            sid = str(node._item.get("step_id") or "")
            if sid:
                layout[sid] = [float(x), float(y)]
        self.layout_changed.emit(layout)
        self.update_edges()
        self.update_scene_rect()

    def set_layout_columns(self, cols: int) -> None:
        try:
            self._layout_columns = int(cols or 0)
        except (TypeError, ValueError):
            self._layout_columns = 0
        self.apply_auto_layout()

    def layout_columns(self) -> int:
        return self._layout_columns

    def selected_step_index(self) -> int:
        for node in self.nodes:
            if node.isSelected():
                return node.step_index
        return -1

    def select_step(self, index: int) -> None:
        self.clearSelection()
        if 0 <= index < len(self.nodes):
            self.nodes[index].setSelected(True)

    def move_step(self, index: int, delta: int) -> None:
        n = len(self.nodes)
        target = index + delta
        if not (0 <= index < n and 0 <= target < n):
            return
        order = list(range(n))
        order[index], order[target] = order[target], order[index]
        self.order_changed.emit(order)

    def set_theme(self, dark: bool) -> None:
        self._dark = bool(dark)
        self.setBackgroundBrush(QBrush(QColor("#111827" if dark else "#f8fafc")))
        for node in self.nodes:
            node.set_theme(dark)

    def update_scene_rect(self) -> None:
        if not self.nodes:
            self.setSceneRect(0, 0, 800, 600)
            return
        rect = QRectF()
        for node in self.nodes:
            rect = rect.united(node.sceneBoundingRect())
        rect = rect.adjusted(-CANVAS_LEFT, -CANVAS_TOP, CANVAS_LEFT, CANVAS_TOP)
        self.setSceneRect(rect)


class StepFlowView(QGraphicsView):
    """流程图画布视图。"""

    order_changed = Signal(list)
    edit_requested = Signal(int)
    delete_requested = Signal(int)
    add_requested = Signal(str)
    run_requested = Signal(int)
    layout_changed = Signal(dict)
    insert_requested = Signal(str, int)
    insert_step_requested = Signal(int)

    def __init__(self, dark: bool = False, parent=None):
        super().__init__(parent)
        self.flow_scene = FlowScene(dark=dark, parent=self)
        self.setScene(self.flow_scene)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setAcceptDrops(True)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.flow_scene.order_changed.connect(self.order_changed)
        self.flow_scene.edit_requested.connect(self.edit_requested)
        self.flow_scene.delete_requested.connect(self.delete_requested)
        self.flow_scene.run_requested.connect(self.run_requested)
        self.flow_scene.layout_changed.connect(self.layout_changed)
        self.flow_scene.insert_step_requested.connect(self.insert_step_requested)

    def set_steps(self, items: list[dict], selected: int = -1) -> None:
        self.flow_scene.set_steps(items, selected)

    def set_layout_columns(self, cols: int) -> None:
        self.flow_scene.set_layout_columns(cols)

    def layout_columns(self) -> int:
        return self.flow_scene.layout_columns()

    def apply_auto_layout(self) -> None:
        self.flow_scene.apply_auto_layout()

    def selected_step_index(self) -> int:
        return self.flow_scene.selected_step_index()

    def select_step(self, index: int) -> None:
        self.flow_scene.select_step(index)
        if 0 <= index < len(self.flow_scene.nodes):
            self.ensureVisible(self.flow_scene.nodes[index], 60, 60)

    def set_theme(self, dark: bool) -> None:
        self.flow_scene.set_theme(dark)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasFormat(MIME_STEP):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasFormat(MIME_STEP):
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        if not event.mimeData().hasFormat(MIME_STEP):
            super().dropEvent(event)
            return
        kind = bytes(event.mimeData().data(MIME_STEP)).decode("utf-8", errors="ignore")
        pos = self.mapToScene(event.position().toPoint())
        item = self.flow_scene.itemAt(pos, self.transform())
        if isinstance(item, FlowNodeItem):
            self.insert_requested.emit(kind, item.step_index + 1)
        else:
            self.add_requested.emit(kind)
        event.acceptProposedAction()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_F5:
            idx = self.selected_step_index()
            if idx >= 0:
                self.run_requested.emit(idx)
                event.accept()
                return
        super().keyPressEvent(event)


class _PaletteList(QListWidget):
    def mimeData(self, items):
        md = super().mimeData(items)
        if items:
            kind = str(items[0].data(Qt.ItemDataRole.UserRole) or "")
            md.setData(MIME_STEP, QByteArray(kind.encode("utf-8")))
        return md


class StepPalette(QWidget):
    """左侧步骤类型面板：双击或拖拽到画布添加步骤。"""

    add_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(QLabel("步骤类型"))
        self.list = _PaletteList()
        self.list.setDragEnabled(True)
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.list.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.list.setSpacing(2)
        for kind, label, tip in STEP_PALETTE_ITEMS:
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, kind)
            item.setToolTip(tip)
            self.list.addItem(item)
        self.list.itemDoubleClicked.connect(self._on_double_clicked)
        layout.addWidget(self.list, 1)

    def _on_double_clicked(self, item: QListWidgetItem) -> None:
        kind = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if kind:
            self.add_requested.emit(kind)
