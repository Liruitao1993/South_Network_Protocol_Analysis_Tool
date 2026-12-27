# -*- coding: utf-8 -*-
"""测试方案 · 条件分支 / 循环跳转节点编辑对话框。

该模块原本被根目录 ``/test_*.py`` 忽略规则误伤，未随远程提交入库；
这里按 ``test_plan_widget`` 与 ``test/test_test_plan_flow_control.py`` 的契约补齐。
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import verdict_engine as vengine

FLOW_TARGET_END = "__end__"
LOOP_COUNT_RANGE = (1, 999)
LOOP_MAX_RANGE = (1, 9999)


def _target_label(step: dict, index: int) -> str:
    return f"第 {index + 1} 步「{step.get('name', '')}」"


def _fill_target_combo(combo: QComboBox, steps: list[dict], *, include_end: bool) -> None:
    combo.clear()
    combo.addItem("下一步", "")
    if include_end:
        combo.addItem("结束本轮", FLOW_TARGET_END)
    for i, step in enumerate(steps or []):
        sid = str(step.get("step_id") or "")
        if not sid:
            continue
        combo.addItem(_target_label(step, i), sid)


def _select_combo_data(combo: QComboBox, data: Any) -> None:
    idx = combo.findData(data)
    if idx < 0:
        idx = combo.findData(str(data or ""))
    if idx >= 0:
        combo.setCurrentIndex(idx)


class FlowControlDialog(QDialog):
    """条件分支 / 循环跳转节点编辑对话框（非模态使用）。"""

    def __init__(
        self,
        item: dict | None = None,
        steps: list[dict] | None = None,
        flow_type: str = "condition",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        item = dict(item or {})
        self._steps = list(steps or [])
        self._flow_type = "loop" if str(flow_type) == "loop" else "condition"
        self._result: dict | None = None

        self.setWindowTitle("编辑循环跳转节点" if self._flow_type == "loop" else "编辑条件分支节点")
        self.setMinimumWidth(520)

        root = QVBoxLayout(self)

        form = QFormLayout()
        self.name_edit = QLineEdit(str(item.get("name") or ""))
        self.name_edit.setPlaceholderText("节点名称")
        form.addRow("名称", self.name_edit)
        root.addLayout(form)

        # ---- 条件分支字段 ----
        self.cond_box = QWidget()
        cond_form = QFormLayout(self.cond_box)
        cond_form.setContentsMargins(0, 0, 0, 0)
        self.cond_mode_combo = QComboBox()
        self.cond_mode_combo.addItem("上一步结果", "result")
        self.cond_mode_combo.addItem("应答报文解析字段", "parse")
        _select_combo_data(self.cond_mode_combo, item.get("cond_mode") or "result")
        cond_form.addRow("判断依据", self.cond_mode_combo)

        self.cond_result_combo = QComboBox()
        for label, value in (
            ("通过", "pass"),
            ("失败", "fail"),
            ("超时", "timeout"),
            ("忽略", "ignore"),
            ("延时到", "delay"),
        ):
            self.cond_result_combo.addItem(label, value)
        _select_combo_data(self.cond_result_combo, item.get("cond_result") or "pass")
        cond_form.addRow("上一步结果", self.cond_result_combo)

        self.cond_stack = QStackedWidget()
        # page 0: 上一步结果（占位）
        self.cond_result_page = QWidget()
        self.cond_stack.addWidget(self.cond_result_page)
        # page 1: 应答条件编辑
        self.cond_editor_page = QWidget()
        editor_layout = QVBoxLayout(self.cond_editor_page)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        logic_row = QHBoxLayout()
        logic_row.addWidget(QLabel("组合逻辑"))
        self.logic_combo = QComboBox()
        for key, label in vengine.LOGIC_LABELS.items():
            self.logic_combo.addItem(label, key)
        logic_row.addWidget(self.logic_combo, 1)
        editor_layout.addLayout(logic_row)
        self.cond_table = QTableWidget(0, 3)
        self.cond_table.setHorizontalHeaderLabels(["字段", "运算符", "期望值"])
        self.cond_table.horizontalHeader().setStretchLastSection(True)
        self.cond_table.setMinimumHeight(120)
        editor_layout.addWidget(self.cond_table)
        btn_row = QHBoxLayout()
        self.btn_add_cond = QPushButton("添加条件")
        self.btn_del_cond = QPushButton("删除选中")
        btn_row.addWidget(self.btn_add_cond)
        btn_row.addWidget(self.btn_del_cond)
        btn_row.addStretch(1)
        editor_layout.addLayout(btn_row)
        self.cond_stack.addWidget(self.cond_editor_page)
        cond_form.addRow("条件", self.cond_stack)
        root.addWidget(self.cond_box)

        self.true_combo = QComboBox()
        self.false_combo = QComboBox()
        _fill_target_combo(self.true_combo, self._steps, include_end=True)
        _fill_target_combo(self.false_combo, self._steps, include_end=True)
        _select_combo_data(self.true_combo, item.get("true_target") or "")
        _select_combo_data(self.false_combo, item.get("false_target") or "")
        self.cond_targets_box = QWidget()
        targets_form = QFormLayout(self.cond_targets_box)
        targets_form.setContentsMargins(0, 0, 0, 0)
        targets_form.addRow("满足时跳转", self.true_combo)
        targets_form.addRow("不满足时跳转", self.false_combo)
        root.addWidget(self.cond_targets_box)

        # ---- 循环跳转字段 ----
        self.loop_box = QWidget()
        loop_form = QFormLayout(self.loop_box)
        loop_form.setContentsMargins(0, 0, 0, 0)
        self.loop_mode_combo = QComboBox()
        self.loop_mode_combo.addItem("固定次数", "count")
        self.loop_mode_combo.addItem("条件满足时继续", "condition")
        _select_combo_data(self.loop_mode_combo, item.get("loop_mode") or "count")
        loop_form.addRow("循环方式", self.loop_mode_combo)

        self.loop_count_spin = QSpinBox()
        self.loop_count_spin.setRange(*LOOP_COUNT_RANGE)
        try:
            self.loop_count_spin.setValue(int(item.get("loop_count", 2) or 2))
        except (TypeError, ValueError):
            self.loop_count_spin.setValue(2)
        loop_form.addRow("循环次数", self.loop_count_spin)

        self.loop_max_spin = QSpinBox()
        self.loop_max_spin.setRange(*LOOP_MAX_RANGE)
        try:
            self.loop_max_spin.setValue(int(item.get("loop_max", 10) or 10))
        except (TypeError, ValueError):
            self.loop_max_spin.setValue(10)
        loop_form.addRow("最大迭代次数", self.loop_max_spin)

        self.loop_start_combo = QComboBox()
        _fill_target_combo(self.loop_start_combo, self._steps, include_end=False)
        _select_combo_data(self.loop_start_combo, item.get("loop_start") or "")
        loop_form.addRow("跳回目标", self.loop_start_combo)
        root.addWidget(self.loop_box)

        # 循环条件模式复用条件编辑控件（放在循环区下方）
        self.loop_cond_box = QWidget()
        loop_cond_layout = QVBoxLayout(self.loop_cond_box)
        loop_cond_layout.setContentsMargins(0, 0, 0, 0)
        loop_cond_layout.addWidget(QLabel("循环条件（条件满足时继续）"))
        self.loop_cond_mode_combo = QComboBox()
        self.loop_cond_mode_combo.addItem("上一步结果", "result")
        self.loop_cond_mode_combo.addItem("应答报文解析字段", "parse")
        _select_combo_data(self.loop_cond_mode_combo, item.get("cond_mode") or "result")
        loop_cond_layout.addWidget(self.loop_cond_mode_combo)
        self.loop_cond_result_combo = QComboBox()
        for label, value in (
            ("通过", "pass"),
            ("失败", "fail"),
            ("超时", "timeout"),
            ("忽略", "ignore"),
            ("延时到", "delay"),
        ):
            self.loop_cond_result_combo.addItem(label, value)
        _select_combo_data(self.loop_cond_result_combo, item.get("cond_result") or "pass")
        loop_cond_layout.addWidget(self.loop_cond_result_combo)
        self.loop_cond_stack = QStackedWidget()
        self.loop_cond_result_page = QWidget()
        self.loop_cond_stack.addWidget(self.loop_cond_result_page)
        self.loop_cond_editor_page = QWidget()
        loop_editor_layout = QVBoxLayout(self.loop_cond_editor_page)
        loop_editor_layout.setContentsMargins(0, 0, 0, 0)
        loop_logic_row = QHBoxLayout()
        loop_logic_row.addWidget(QLabel("组合逻辑"))
        self.loop_logic_combo = QComboBox()
        for key, label in vengine.LOGIC_LABELS.items():
            self.loop_logic_combo.addItem(label, key)
        loop_logic_row.addWidget(self.loop_logic_combo, 1)
        loop_editor_layout.addLayout(loop_logic_row)
        self.loop_cond_table = QTableWidget(0, 3)
        self.loop_cond_table.setHorizontalHeaderLabels(["字段", "运算符", "期望值"])
        self.loop_cond_table.horizontalHeader().setStretchLastSection(True)
        self.loop_cond_table.setMinimumHeight(120)
        loop_editor_layout.addWidget(self.loop_cond_table)
        loop_btn_row = QHBoxLayout()
        self.loop_btn_add_cond = QPushButton("添加条件")
        self.loop_btn_del_cond = QPushButton("删除选中")
        loop_btn_row.addWidget(self.loop_btn_add_cond)
        loop_btn_row.addWidget(self.loop_btn_del_cond)
        loop_btn_row.addStretch(1)
        loop_editor_layout.addLayout(loop_btn_row)
        self.loop_cond_stack.addWidget(self.loop_cond_editor_page)
        loop_cond_layout.addWidget(self.loop_cond_stack)
        root.addWidget(self.loop_cond_box)

        # 条件编辑表（条件分支与条件循环各一份，加载时同步回填）
        self._load_condition_into(item.get("condition"), self.cond_table, self.logic_combo)
        self._load_condition_into(item.get("condition"), self.loop_cond_table, self.loop_logic_combo)

        # 按钮
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_ok)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self.btn_add_cond.clicked.connect(self._add_condition_row)
        self.btn_del_cond.clicked.connect(self._del_condition_row)
        self.loop_btn_add_cond.clicked.connect(self._add_loop_condition_row)
        self.loop_btn_del_cond.clicked.connect(self._del_loop_condition_row)
        self.cond_mode_combo.currentIndexChanged.connect(self._sync_cond_mode)
        self.loop_cond_mode_combo.currentIndexChanged.connect(self._sync_loop_cond_mode)
        self.loop_mode_combo.currentIndexChanged.connect(self._sync_loop_mode)
        self._sync_flow_type()
        self._sync_cond_mode()
        self._sync_loop_cond_mode()
        self._sync_loop_mode()

    # ------------------------------------------------------------------
    def _sync_flow_type(self) -> None:
        is_loop = self._flow_type == "loop"
        self.cond_box.setVisible(not is_loop)
        self.cond_targets_box.setVisible(not is_loop)
        self.loop_box.setVisible(is_loop)
        self.loop_cond_box.setVisible(is_loop)

    def _sync_cond_mode(self) -> None:
        mode = str(self.cond_mode_combo.currentData() or "result")
        self.cond_stack.setCurrentIndex(1 if mode == "parse" else 0)
        self.cond_result_combo.setEnabled(mode == "result")

    def _sync_loop_cond_mode(self) -> None:
        mode = str(self.loop_cond_mode_combo.currentData() or "result")
        self.loop_cond_stack.setCurrentIndex(1 if mode == "parse" else 0)
        self.loop_cond_result_combo.setEnabled(mode == "result")

    def _sync_loop_mode(self) -> None:
        mode = str(self.loop_mode_combo.currentData() or "count")
        self.loop_count_spin.setEnabled(mode == "count")
        self.loop_max_spin.setEnabled(mode == "condition")
        self.loop_cond_box.setEnabled(mode == "condition")

    # ------------------------------------------------------------------
    def _load_condition_into(self, condition: Any, table: QTableWidget, logic_combo: QComboBox) -> None:
        cond = vengine.normalize_verdict(condition) or {}
        logic = str(cond.get("logic") or "all")
        idx = logic_combo.findData(logic)
        if idx >= 0:
            logic_combo.setCurrentIndex(idx)
        for row in cond.get("conditions") or []:
            if not isinstance(row, dict):
                continue
            self._append_condition_row(
                table,
                str(row.get("field") or ""),
                str(row.get("op") or "eq"),
                str(row.get("expected") or ""),
            )

    def _append_condition_row(
        self, table: QTableWidget, field: str = "", op: str = "eq", expected: str = ""
    ) -> None:
        row = table.rowCount()
        table.insertRow(row)
        table.setItem(row, 0, QTableWidgetItem(field))
        combo = QComboBox()
        for key, label in vengine.OP_LABELS.items():
            combo.addItem(label, key)
        idx = combo.findData(op)
        if idx < 0:
            idx = combo.findData(vengine.LABEL_TO_OP.get(op, "eq"))
        if idx >= 0:
            combo.setCurrentIndex(idx)
        table.setCellWidget(row, 1, combo)
        table.setItem(row, 2, QTableWidgetItem(expected))

    def _add_condition_row(self) -> None:
        self._append_condition_row(self.cond_table)
        self.cond_table.setCurrentCell(self.cond_table.rowCount() - 1, 0)

    def _del_condition_row(self) -> None:
        row = self.cond_table.currentRow()
        if row >= 0:
            self.cond_table.removeRow(row)

    def _add_loop_condition_row(self) -> None:
        self._append_condition_row(self.loop_cond_table)
        self.loop_cond_table.setCurrentCell(self.loop_cond_table.rowCount() - 1, 0)

    def _del_loop_condition_row(self) -> None:
        row = self.loop_cond_table.currentRow()
        if row >= 0:
            self.loop_cond_table.removeRow(row)

    def _collect_condition(self, table: QTableWidget, logic_combo: QComboBox) -> dict | None:
        rows: list[dict] = []
        for r in range(table.rowCount()):
            field_item = table.item(r, 0)
            expected_item = table.item(r, 2)
            field = field_item.text().strip() if field_item else ""
            expected = expected_item.text().strip() if expected_item else ""
            combo = table.cellWidget(r, 1)
            op = str(combo.currentData() or "eq") if isinstance(combo, QComboBox) else "eq"
            if not field and not expected:
                continue
            rows.append({"field": field, "op": op, "expected": expected})
        if not rows:
            return None
        return {
            "logic": str(logic_combo.currentData() or "all"),
            "conditions": rows,
        }

    # ------------------------------------------------------------------
    def _on_ok(self) -> None:
        name = self.name_edit.text().strip() or (
            "循环跳转" if self._flow_type == "loop" else "条件分支"
        )
        result: dict[str, Any] = {"name": name, "flow_type": self._flow_type}
        if self._flow_type == "condition":
            mode = str(self.cond_mode_combo.currentData() or "result")
            result.update(
                {
                    "cond_mode": mode,
                    "cond_result": str(self.cond_result_combo.currentData() or "pass"),
                    "condition": (
                        self._collect_condition(self.cond_table, self.logic_combo)
                        if mode == "parse"
                        else None
                    ),
                    "true_target": str(self.true_combo.currentData() or ""),
                    "false_target": str(self.false_combo.currentData() or ""),
                }
            )
        else:
            mode = str(self.loop_mode_combo.currentData() or "count")
            cond_mode = str(self.loop_cond_mode_combo.currentData() or "result")
            result.update(
                {
                    "loop_mode": mode,
                    "loop_count": int(self.loop_count_spin.value()),
                    "loop_max": int(self.loop_max_spin.value()),
                    "loop_start": str(self.loop_start_combo.currentData() or ""),
                    "cond_mode": cond_mode,
                    "cond_result": str(self.loop_cond_result_combo.currentData() or "pass"),
                    "condition": (
                        self._collect_condition(self.loop_cond_table, self.loop_logic_combo)
                        if cond_mode == "parse"
                        else None
                    ),
                }
            )
        self._result = result
        self.accept()

    def get_result(self) -> dict | None:
        return self._result
