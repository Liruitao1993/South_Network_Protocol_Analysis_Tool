"""
主题与字体设置模块（1.10.0 新增）
=================================
- THEMES         内置主题注册表（Qt 原生风格 + QSS 自定义主题）
- ThemeManager   主题/字体应用与 config.json 读写
- ThemeSettingsDialog  主题与字体设置对话框（修改即时预览，确定保存 / 取消还原）

主题 id：
- default      默认（浅色）：Fusion + 白色样式表（1.10.0 前的原主题，作为默认）
- fusion       Fusion 经典：纯 Qt 内置 Fusion，无自定义样式表
- dark         Fusion 暗色：完整暗色样式表
- glass        毛玻璃：半透明磨砂面板样式 + Windows 亚克力背景模糊（仅 Win10/11）
- windows      Windows 原生风格
- windowsvista Windows Vista 原生风格

约定：QSS 应用在 QApplication 级（弹窗/文件对话框等顶级窗口跟随主题）。
组件内部的对象级 setStyleSheet 优先于应用级 QSS，暗色下部分组件保留自身配色。
"""

import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PySide6.QtGui import QColor, QFont, QGuiApplication, QPalette
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QComboBox, QColorDialog, QDialog, QFileDialog, QFontComboBox,
    QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QSlider, QSpinBox, QStyleFactory, QVBoxLayout, QWidget,
)

from system_integration.system_settings import SystemIntegrationSettings

# ---------------------------------------------------------------------------
# 浅色主题样式表（原 MainWindow.apply_styles 内容，迁移至应用级）
# ---------------------------------------------------------------------------
LIGHT_QSS = """
    /* ========== 全局基础 ========== */
    * {
        color: #000000;
    }
    QWidget {
        background-color: #ffffff;
        color: #000000;
    }
    QMainWindow {
        background-color: #f5f5f5;
    }

    /* ========== 对话框 / 弹窗 ========== */
    QDialog {
        background-color: #ffffff;
        color: #000000;
    }
    QMessageBox {
        background-color: #ffffff;
        color: #000000;
    }
    QMessageBox QLabel {
        color: #000000;
        background-color: transparent;
    }
    QMessageBox QPushButton {
        background-color: #2196F3;
        color: white;
        border: none;
        border-radius: 4px;
        padding: 6px 20px;
        font-weight: bold;
        min-width: 80px;
    }
    QMessageBox QPushButton:hover {
        background-color: #1976D2;
    }

    /* ========== 右键菜单 ========== */
    QMenu {
        background-color: #ffffff;
        color: #000000;
        border: 1px solid #cccccc;
        padding: 4px;
    }
    QMenu::item {
        padding: 6px 30px 6px 20px;
        background-color: #ffffff;
        color: #000000;
    }
    QMenu::item:selected {
        background-color: #e3f2fd;
        color: #000000;
    }
    QMenu::separator {
        height: 1px;
        background-color: #e0e0e0;
        margin: 4px 8px;
    }

    /* ========== 工具提示 ========== */
    QToolTip {
        background-color: #ffffff;
        color: #000000;
        border: 1px solid #cccccc;
        padding: 4px;
    }

    /* ========== 滚动条 ========== */
    QScrollBar:vertical {
        background-color: #f5f5f5;
        width: 10px;
        border: none;
    }
    QScrollBar::handle:vertical {
        background-color: #c0c0c0;
        min-height: 30px;
        border-radius: 5px;
    }
    QScrollBar::handle:vertical:hover {
        background-color: #a0a0a0;
    }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
        height: 0px;
    }
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
        background: none;
    }
    QScrollBar:horizontal {
        background-color: #f5f5f5;
        height: 10px;
        border: none;
    }
    QScrollBar::handle:horizontal {
        background-color: #c0c0c0;
        min-width: 30px;
        border-radius: 5px;
    }
    QScrollBar::handle:horizontal:hover {
        background-color: #a0a0a0;
    }
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
        width: 0px;
    }
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
        background: none;
    }

    /* ========== 分组框 ========== */
    QGroupBox {
        font-weight: bold;
        border: 1px solid #cccccc;
        border-radius: 4px;
        margin-top: 6px;
        padding-top: 6px;
        background-color: #ffffff;
        color: #000000;
    }
    QGroupBox::title {
        subcontrol-origin: margin;
        left: 8px;
        padding: 0 4px;
        color: #000000;
    }

    /* ========== 按钮 ========== */
    QPushButton {
        background-color: #2196F3;
        color: white;
        border: none;
        border-radius: 4px;
        padding: 4px 12px;
        font-weight: bold;
    }
    QPushButton:hover {
        background-color: #1976D2;
    }
    QPushButton:pressed {
        background-color: #0D47A1;
    }
    QPushButton:disabled {
        background-color: #cccccc;
        color: #888888;
    }
    QPushButton#secondary {
        background-color: #757575;
    }

    /* ========== 文本编辑框 ========== */
    QTextEdit {
        border: 1px solid #cccccc;
        border-radius: 4px;
        padding: 5px;
        background-color: #ffffff;
        font-family: Consolas, Monaco, monospace;
        color: #000000;
    }
    QPlainTextEdit {
        border: 1px solid #cccccc;
        border-radius: 4px;
        padding: 5px;
        background-color: #ffffff;
        color: #000000;
    }

    /* ========== 行编辑框 ========== */
    QLineEdit {
        border: 1px solid #cccccc;
        border-radius: 4px;
        padding: 2px 6px;
        background-color: #ffffff;
        color: #000000;
    }

    /* ========== 表格 / 字段树（样式保持一致） ========== */
    QTableWidget, QTreeWidget, QListWidget {
        border: 1px solid #cccccc;
        border-radius: 4px;
        background-color: #ffffff;
        gridline-color: #e0e0e0;
        color: #000000;
        font-size: 9pt;
        alternate-background-color: #e8e8e8;
        outline: 0;
    }
    QTableWidget::item:!alternate, QTreeWidget::item:!alternate, QListWidget::item:!alternate {
        background-color: #ffffff;
        color: #000000;
        padding: 2px 4px;
    }
    QTableWidget::item:alternate, QTreeWidget::item:alternate, QListWidget::item:alternate {
        background-color: #e8e8e8;
        color: #000000;
        padding: 2px 4px;
    }
    QTableWidget::item:selected, QTreeWidget::item:selected, QListWidget::item:selected {
        background-color: #2196F3;
        color: white;
    }
    QHeaderView::section {
        background-color: #f5f5f5;
        padding: 4px 8px;
        border: 1px solid #d0d0d0;
        font-weight: bold;
        color: #000000;
        font-size: 9pt;
    }

    /* ========== 标签 ========== */
    QLabel {
        color: #000000;
        background-color: transparent;
    }

    /* ========== 选项卡 ========== */
    QTabWidget::pane {
        border: 1px solid #cccccc;
        border-radius: 4px;
        background-color: #ffffff;
    }
    QTabBar::tab {
        padding: 3px 10px;
        margin-right: 2px;
        border: 1px solid #cccccc;
        border-bottom: none;
        border-top-left-radius: 4px;
        border-top-right-radius: 4px;
        background-color: #f5f5f5;
        color: #000000;
    }
    QTabBar::tab:selected {
        background-color: #2196F3;
        color: white;
    }
    QTabBar::tab:hover:!selected {
        background-color: #e0e0e0;
    }

    /* ========== 下拉框 ========== */
    QComboBox {
        border: 1px solid #888;
        border-radius: 2px;
        padding: 2px 18px 2px 6px;
        background-color: #ffffff;
        color: #000000;
        min-height: 18px;
    }
    QComboBox:hover {
        border: 1px solid #666;
    }
    QComboBox:focus {
        border: 1px solid #6699cc;
    }
    QComboBox::drop-down {
        border: none;
        width: 18px;
    }
    QComboBox::down-arrow {
        width: 0;
        height: 0;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-top: 5px solid #666;
    }
    QComboBox QAbstractItemView {
        border: 1px solid #888;
        background-color: #ffffff;
        selection-background-color: #80b8e8;
        selection-color: #000000;
    }
    QComboBox QListView::item {
        background-color: #ffffff;
        color: #000000;
        padding: 3px 6px;
    }
    QComboBox QListView::item:selected {
        background-color: #80b8e8;
        color: #000000;
    }
    QComboBox QListView::item:hover {
        background-color: #e3f2fd;
        color: #000000;
    }
    /* QCompleter 补全弹层：popup 是独立顶层 QListView，不匹配上面的 QComboBox 后代选择器，
       以前各页只能各自写死白底（深色主题下弹出即白）。这里统一按主题给底色。 */
    QListView {
        border: 1px solid #888;
        background-color: #ffffff;
        color: #000000;
        selection-background-color: #80b8e8;
        selection-color: #000000;
    }

    /* ========== 数值输入框 ========== */
    QSpinBox, QDoubleSpinBox {
        border: 1px solid #888;
        border-radius: 2px;
        padding: 2px 6px;
        background-color: #ffffff;
        color: #000000;
    }

    /* ========== 复选框 / 单选框 ========== */
    QCheckBox, QRadioButton {
        color: #000000;
        background-color: transparent;
    }
    QCheckBox::indicator {
        width: 16px;
        height: 16px;
        border: 1px solid black;
        background-color: white;
    }
    QCheckBox::indicator:checked {
        background-color: #2196F3;
        border: 1px solid black;
    }
    QCheckBox::indicator:indeterminate {
        background-color: #90CAF9;
        border: 1px solid black;
    }

    /* 列表 / 表格 / 树 的行内复选框（item view indicator）：
       `QCheckBox::indicator` 管不到它们；未写规则时由调色板绘制，边框与行底色同色
       （default 主题实测白底白框 ⇒ 现场「复选框看不清楚」）。见 test_theme_settings 1d 节。 */
    QAbstractItemView::indicator {
        width: 14px;
        height: 14px;
        border: 1px solid #4b5563;
        border-radius: 2px;
        background-color: #ffffff;
    }
    QAbstractItemView::indicator:checked {
        background-color: #2196F3;
        border: 1px solid #0D47A1;
    }
    QAbstractItemView::indicator:indeterminate {
        background-color: #90CAF9;
        border: 1px solid #0D47A1;
    }

    /* ========== 文件对话框 ========== */
    QFileDialog {
        background-color: #ffffff;
        color: #000000;
    }

    /* ========== 输入对话框 ========== */
    QInputDialog {
        background-color: #ffffff;
        color: #000000;
    }

    /* ========== 菜单栏 ========== */
    QMenuBar {
        background-color: #f5f5f5;
        color: #000000;
        border-bottom: 1px solid #d0d0d0;
        padding: 2px;
    }
    QMenuBar::item {
        padding: 4px 10px;
        background-color: transparent;
    }
    QMenuBar::item:selected {
        background-color: #e0e0e0;
    }
"""

# ---------------------------------------------------------------------------
# 暗色主题样式表（Fusion 暗色）
# ---------------------------------------------------------------------------
DARK_QSS = """
    /* ========== 全局基础 ========== */
    * {
        color: #e0e0e0;
    }
    QWidget {
        background-color: #2b2b2b;
        color: #e0e0e0;
    }
    QMainWindow {
        background-color: #252526;
    }

    /* ========== 对话框 / 弹窗 ========== */
    QDialog {
        background-color: #2b2b2b;
        color: #e0e0e0;
    }
    QMessageBox {
        background-color: #2b2b2b;
        color: #e0e0e0;
    }
    QMessageBox QLabel {
        color: #e0e0e0;
        background-color: transparent;
    }
    QMessageBox QPushButton {
        background-color: #42a5f5;
        color: white;
        border: none;
        border-radius: 4px;
        padding: 6px 20px;
        font-weight: bold;
        min-width: 80px;
    }
    QMessageBox QPushButton:hover {
        background-color: #1e88e5;
    }

    /* ========== 右键菜单 ========== */
    QMenu {
        background-color: #2d2d2d;
        color: #e0e0e0;
        border: 1px solid #555555;
        padding: 4px;
    }
    QMenu::item {
        padding: 6px 30px 6px 20px;
        background-color: transparent;
        color: #e0e0e0;
    }
    QMenu::item:selected {
        background-color: #4a4a4a;
        color: #e0e0e0;
    }
    QMenu::separator {
        height: 1px;
        background-color: #555555;
        margin: 4px 8px;
    }

    /* ========== 工具提示 ========== */
    QToolTip {
        background-color: #3a3a3a;
        color: #e0e0e0;
        border: 1px solid #555555;
        padding: 4px;
    }

    /* ========== 滚动条 ========== */
    QScrollBar:vertical {
        background-color: #2b2b2b;
        width: 10px;
        border: none;
    }
    QScrollBar::handle:vertical {
        background-color: #666666;
        min-height: 30px;
        border-radius: 5px;
    }
    QScrollBar::handle:vertical:hover {
        background-color: #808080;
    }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
        height: 0px;
    }
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
        background: none;
    }
    QScrollBar:horizontal {
        background-color: #2b2b2b;
        height: 10px;
        border: none;
    }
    QScrollBar::handle:horizontal {
        background-color: #666666;
        min-width: 30px;
        border-radius: 5px;
    }
    QScrollBar::handle:horizontal:hover {
        background-color: #808080;
    }
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
        width: 0px;
    }
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
        background: none;
    }

    /* ========== 分组框 ========== */
    QGroupBox {
        font-weight: bold;
        border: 1px solid #555555;
        border-radius: 4px;
        margin-top: 6px;
        padding-top: 6px;
        background-color: #2b2b2b;
        color: #e0e0e0;
    }
    QGroupBox::title {
        subcontrol-origin: margin;
        left: 8px;
        padding: 0 4px;
        color: #e0e0e0;
    }

    /* ========== 按钮 ========== */
    QPushButton {
        background-color: #42a5f5;
        color: white;
        border: none;
        border-radius: 4px;
        padding: 4px 12px;
        font-weight: bold;
    }
    QPushButton:hover {
        background-color: #1e88e5;
    }
    QPushButton:pressed {
        background-color: #1565c0;
    }
    QPushButton:disabled {
        background-color: #444444;
        color: #888888;
    }
    QPushButton#secondary {
        background-color: #616161;
    }

    /* ========== 文本编辑框 ========== */
    QTextEdit {
        border: 1px solid #555555;
        border-radius: 4px;
        padding: 5px;
        background-color: #1e1e1e;
        font-family: Consolas, Monaco, monospace;
        color: #e0e0e0;
    }
    QPlainTextEdit {
        border: 1px solid #555555;
        border-radius: 4px;
        padding: 5px;
        background-color: #1e1e1e;
        color: #e0e0e0;
    }

    /* ========== 行编辑框 ========== */
    QLineEdit {
        border: 1px solid #555555;
        border-radius: 4px;
        padding: 2px 6px;
        background-color: #1e1e1e;
        color: #e0e0e0;
    }

    /* ========== 表格 / 字段树 ========== */
    QTableWidget, QTreeWidget, QListWidget {
        border: 1px solid #555555;
        border-radius: 4px;
        background-color: #2b2b2b;
        gridline-color: #444444;
        color: #e0e0e0;
        font-size: 9pt;
        alternate-background-color: #333333;
        outline: 0;
    }
    QTableWidget::item:!alternate, QTreeWidget::item:!alternate, QListWidget::item:!alternate {
        background-color: #2b2b2b;
        color: #e0e0e0;
        padding: 2px 4px;
    }
    QTableWidget::item:alternate, QTreeWidget::item:alternate, QListWidget::item:alternate {
        background-color: #333333;
        color: #e0e0e0;
        padding: 2px 4px;
    }
    QTableWidget::item:selected, QTreeWidget::item:selected, QListWidget::item:selected {
        background-color: #42a5f5;
        color: white;
    }
    QHeaderView::section {
        background-color: #3c3c3c;
        padding: 4px 8px;
        border: 1px solid #555555;
        font-weight: bold;
        color: #e0e0e0;
        font-size: 9pt;
    }

    /* ========== 标签 ========== */
    QLabel {
        color: #e0e0e0;
        background-color: transparent;
    }

    /* ========== 选项卡 ========== */
    QTabWidget::pane {
        border: 1px solid #555555;
        border-radius: 4px;
        background-color: #2b2b2b;
    }
    QTabBar::tab {
        padding: 3px 10px;
        margin-right: 2px;
        border: 1px solid #555555;
        border-bottom: none;
        border-top-left-radius: 4px;
        border-top-right-radius: 4px;
        background-color: #3c3c3c;
        color: #b0b0b0;
    }
    QTabBar::tab:selected {
        background-color: #42a5f5;
        color: white;
    }
    QTabBar::tab:hover:!selected {
        background-color: #4a4a4a;
    }

    /* ========== 下拉框 ========== */
    QComboBox {
        border: 1px solid #555555;
        border-radius: 2px;
        padding: 2px 18px 2px 6px;
        background-color: #1e1e1e;
        color: #e0e0e0;
        min-height: 18px;
    }
    QComboBox:hover {
        border: 1px solid #777777;
    }
    QComboBox:focus {
        border: 1px solid #42a5f5;
    }
    QComboBox::drop-down {
        border: none;
        width: 18px;
    }
    QComboBox::down-arrow {
        width: 0;
        height: 0;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-top: 5px solid #aaaaaa;
    }
    QComboBox QAbstractItemView {
        border: 1px solid #555555;
        background-color: #2d2d2d;
        selection-background-color: #42a5f5;
        selection-color: #ffffff;
    }
    QComboBox QListView::item {
        background-color: #2d2d2d;
        color: #e0e0e0;
        padding: 3px 6px;
    }
    QComboBox QListView::item:selected {
        background-color: #42a5f5;
        color: #ffffff;
    }
    QComboBox QListView::item:hover {
        background-color: #4a4a4a;
        color: #e0e0e0;
    }
    /* QCompleter 补全弹层（独立顶层 QListView，说明见浅色段） */
    QListView {
        border: 1px solid #555555;
        background-color: #2d2d2d;
        color: #e0e0e0;
        selection-background-color: #42a5f5;
        selection-color: #ffffff;
    }

    /* ========== 数值输入框 ========== */
    QSpinBox, QDoubleSpinBox {
        border: 1px solid #555555;
        border-radius: 2px;
        padding: 2px 6px;
        background-color: #1e1e1e;
        color: #e0e0e0;
    }

    /* ========== 复选框 / 单选框 ========== */
    QCheckBox, QRadioButton {
        color: #e0e0e0;
        background-color: transparent;
    }
    QCheckBox::indicator {
        width: 16px;
        height: 16px;
        border: 1px solid #888888;
        background-color: #2d2d2d;
    }
    QCheckBox::indicator:checked {
        background-color: #42a5f5;
        border: 1px solid #888888;
    }
    QCheckBox::indicator:indeterminate {
        background-color: #555555;
        border: 1px solid #888888;
    }

    /* 列表 / 表格 / 树 的行内复选框（item view indicator）：
       `QCheckBox::indicator` 管不到它们；未写规则时由调色板绘制，边框与行底色同色
       （default 主题实测白底白框 ⇒ 现场「复选框看不清楚」）。见 test_theme_settings 1d 节。 */
    QAbstractItemView::indicator {
        width: 14px;
        height: 14px;
        border: 1px solid #9aa0a6;
        border-radius: 2px;
        background-color: #2d2d2d;
    }
    QAbstractItemView::indicator:checked {
        background-color: #42a5f5;
        border: 1px solid #c7d2fe;
    }
    QAbstractItemView::indicator:indeterminate {
        background-color: #555555;
        border: 1px solid #c7d2fe;
    }

    /* ========== 文件对话框 ========== */
    QFileDialog {
        background-color: #2b2b2b;
        color: #e0e0e0;
    }

    /* ========== 输入对话框 ========== */
    QInputDialog {
        background-color: #2b2b2b;
        color: #e0e0e0;
    }

    /* ========== 菜单栏 ========== */
    QMenuBar {
        background-color: #252526;
        color: #e0e0e0;
        border-bottom: 1px solid #444444;
        padding: 2px;
    }
    QMenuBar::item {
        padding: 4px 10px;
        background-color: transparent;
    }
    QMenuBar::item:selected {
        background-color: #4a4a4a;
    }
"""


# ---------------------------------------------------------------------------
# 毛玻璃主题样式表（Frosted Glass）
# ---------------------------------------------------------------------------
# 主要表面用 rgba 半透明白，配合 Windows 亚克力背景模糊（ThemeManager 通过
# SetWindowCompositionAttribute 开启）呈现毛玻璃效果；非 Windows / 开启失败时
# 退化为柔和的半透明浅色面板，仍然可用。
GLASS_QSS = """
    /* ========== 全局基础 ========== */
    * {
        color: #1f2937;
    }
    /* 注意：基础 QWidget 不能用 transparent。
       WA_TranslucentBackground 下，transparent 会让 Qt 跳过背景擦除，
       半透明子控件重绘/切 tab/滚动时旧像素残留，产生“重影/拖影”。
       用极低 alpha 的白色：强制每帧背景填充（擦除旧像素），视觉几乎不增加不透度，
       同时不造成多层白底叠加致死白（alpha=6 可忽略）。
       真正的“表面”由 QMainWindow/QDialog/QGroupBox/输入控件/表格各自显式上色。 */
    QWidget {
        background-color: rgba(255, 255, 255, 6);
        color: #1f2937;
    }
    QMainWindow {
        background-color: rgba(240, 245, 255, 110);
    }
    /* 内容承载面给近不透明背景：stack 页/滚动区切换时旧内容不残留重影 */
    QStackedWidget, QScrollArea, QMdiArea {
        background-color: rgba(248, 250, 255, 200);
    }
    /* tab/stack 的每个子页面必须近不透明：
       切页时新页面只画 alpha 6 盖不住 backing store 里旧页像素 → 重影。
       直接子页面给实底，彻底擦除旧内容。 */
    QStackedWidget > QWidget {
        background-color: rgba(248, 250, 255, 245);
    }
    /* 内部容器/视口透明：Fusion 风格会给这些容器上实底色，与外层表面叠加产生白块。
       只选容器本身（单类选择器），不选后代——否则会覆盖子控件自己的按钮/输入框样式。 */
    QSplitter, QSplitterHandle {
        background-color: transparent;
    }
    QTableCornerButton::section {
        background-color: transparent;
        border: none;
    }

    /* ========== 对话框 / 弹窗 ========== */
    QDialog {
        background-color: rgba(248, 250, 255, 230);
        color: #1f2937;
    }
    QMessageBox {
        background-color: rgba(248, 250, 255, 235);
        color: #1f2937;
    }
    QMessageBox QLabel {
        color: #1f2937;
        background-color: transparent;
    }
    QMessageBox QPushButton {
        background-color: rgba(59, 130, 246, 220);
        color: white;
        border: none;
        border-radius: 6px;
        padding: 6px 20px;
        font-weight: bold;
        min-width: 80px;
    }
    QMessageBox QPushButton:hover {
        background-color: rgba(37, 99, 235, 230);
    }

    /* ========== 右键菜单 ========== */
    QMenu {
        background-color: rgba(250, 251, 255, 235);
        color: #1f2937;
        border: 1px solid rgba(180, 200, 235, 200);
        border-radius: 8px;
        padding: 4px;
    }
    QMenu::item {
        padding: 6px 30px 6px 20px;
        background-color: transparent;
        color: #1f2937;
        border-radius: 5px;
    }
    QMenu::item:selected {
        background-color: rgba(59, 130, 246, 60);
        color: #1f2937;
    }
    QMenu::separator {
        height: 1px;
        background-color: rgba(160, 180, 220, 140);
        margin: 4px 8px;
    }

    /* ========== 工具提示 ========== */
    QToolTip {
        background-color: rgba(250, 251, 255, 245);
        color: #1f2937;
        border: 1px solid rgba(160, 180, 220, 200);
        border-radius: 4px;
        padding: 4px;
    }

    /* ========== 滚动条 ========== */
    QScrollBar:vertical {
        background-color: rgba(255, 255, 255, 60);
        width: 10px;
        border: none;
        border-radius: 5px;
    }
    QScrollBar::handle:vertical {
        background-color: rgba(120, 150, 200, 150);
        min-height: 30px;
        border-radius: 5px;
    }
    QScrollBar::handle:vertical:hover {
        background-color: rgba(90, 120, 180, 190);
    }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
        height: 0px;
    }
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
        background: none;
    }
    QScrollBar:horizontal {
        background-color: rgba(255, 255, 255, 60);
        height: 10px;
        border: none;
        border-radius: 5px;
    }
    QScrollBar::handle:horizontal {
        background-color: rgba(120, 150, 200, 150);
        min-width: 30px;
        border-radius: 5px;
    }
    QScrollBar::handle:horizontal:hover {
        background-color: rgba(90, 120, 180, 190);
    }
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
        width: 0px;
    }
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
        background: none;
    }

    /* ========== 分组框 ========== */
    QGroupBox {
        font-weight: bold;
        border: 1px solid rgba(200, 215, 240, 190);
        border-radius: 8px;
        margin-top: 6px;
        padding-top: 6px;
        background-color: rgba(255, 255, 255, 120);
        color: #1f2937;
    }
    QGroupBox::title {
        subcontrol-origin: margin;
        left: 8px;
        padding: 0 4px;
        color: #2563eb;
    }

    /* ========== 按钮 ========== */
    QPushButton {
        background-color: rgba(59, 130, 246, 210);
        color: white;
        border: none;
        border-radius: 6px;
        padding: 4px 12px;
        font-weight: bold;
    }
    QPushButton:hover {
        background-color: rgba(37, 99, 235, 225);
    }
    QPushButton:pressed {
        background-color: rgba(29, 78, 216, 235);
    }
    QPushButton:disabled {
        background-color: rgba(203, 213, 225, 180);
        color: #64748b;
    }
    QPushButton#secondary {
        background-color: rgba(100, 116, 139, 200);
    }

    /* ========== 文本编辑框 ========== */
    QTextEdit {
        border: 1px solid rgba(160, 180, 220, 180);
        border-radius: 6px;
        padding: 5px;
        background-color: rgba(255, 255, 255, 190);
        font-family: Consolas, Monaco, monospace;
        color: #1f2937;
    }
    QPlainTextEdit {
        border: 1px solid rgba(160, 180, 220, 180);
        border-radius: 6px;
        padding: 5px;
        background-color: rgba(255, 255, 255, 190);
        color: #1f2937;
    }

    /* ========== 行编辑框 ========== */
    QLineEdit {
        border: 1px solid rgba(160, 180, 220, 180);
        border-radius: 6px;
        padding: 2px 6px;
        background-color: rgba(255, 255, 255, 190);
        color: #1f2937;
    }
    QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {
        border: 1px solid rgba(59, 130, 246, 200);
    }

    /* ========== 表格 / 字段树 ========== */
    QTableWidget, QTreeWidget, QListWidget {
        border: 1px solid rgba(180, 200, 235, 180);
        border-radius: 6px;
        background-color: rgba(255, 255, 255, 170);
        gridline-color: rgba(200, 214, 235, 160);
        color: #1f2937;
        font-size: 9pt;
        alternate-background-color: rgba(219, 234, 254, 215);
        outline: 0;
    }
    QTableWidget::item:!alternate, QTreeWidget::item:!alternate, QListWidget::item:!alternate {
        background-color: rgba(255, 255, 255, 200);
        color: #1f2937;
        padding: 2px 4px;
    }
    QTableWidget::item:alternate, QTreeWidget::item:alternate, QListWidget::item:alternate {
        background-color: rgba(219, 234, 254, 215);
        color: #1f2937;
        padding: 2px 4px;
    }
    QTableWidget::item:selected, QTreeWidget::item:selected, QListWidget::item:selected {
        background-color: rgba(59, 130, 246, 200);
        color: white;
    }
    QHeaderView::section {
        background-color: rgba(226, 236, 252, 190);
        padding: 4px 8px;
        border: 1px solid rgba(180, 200, 235, 160);
        font-weight: bold;
        color: #1f2937;
        font-size: 9pt;
    }

    /* ========== 标签 ========== */
    QLabel {
        color: #1f2937;
        background-color: transparent;
    }

    /* ========== 选项卡 ========== */
    QTabWidget::pane {
        border: 1px solid rgba(180, 200, 235, 180);
        border-radius: 6px;
        /* 近不透明：切 tab 时旧页内容不残留重影，同时仍透出玻璃质感 */
        background-color: rgba(248, 250, 255, 215);
    }
    QTabBar::tab {
        padding: 3px 10px;
        margin-right: 2px;
        border: 1px solid rgba(180, 200, 235, 160);
        border-bottom: none;
        border-top-left-radius: 6px;
        border-top-right-radius: 6px;
        background-color: rgba(255, 255, 255, 90);
        color: #475569;
    }
    QTabBar::tab:selected {
        background-color: rgba(59, 130, 246, 210);
        color: white;
    }
    QTabBar::tab:hover:!selected {
        background-color: rgba(219, 234, 254, 150);
    }

    /* ========== 下拉框 ========== */
    QComboBox {
        border: 1px solid rgba(160, 180, 220, 180);
        border-radius: 6px;
        padding: 2px 18px 2px 6px;
        background-color: rgba(255, 255, 255, 190);
        color: #1f2937;
        min-height: 18px;
    }
    QComboBox:hover {
        border: 1px solid rgba(120, 150, 200, 200);
    }
    QComboBox:focus {
        border: 1px solid rgba(59, 130, 246, 200);
    }
    QComboBox::drop-down {
        border: none;
        width: 18px;
    }
    QComboBox::down-arrow {
        width: 0;
        height: 0;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-top: 5px solid #64748b;
    }
    QComboBox QAbstractItemView {
        border: 1px solid rgba(160, 180, 220, 200);
        background-color: rgba(250, 251, 255, 240);
        selection-background-color: rgba(59, 130, 246, 160);
        selection-color: #1f2937;
    }
    QComboBox QListView::item {
        background-color: transparent;
        color: #1f2937;
        padding: 3px 6px;
    }
    QComboBox QListView::item:selected {
        background-color: rgba(59, 130, 246, 120);
        color: #1f2937;
    }
    QComboBox QListView::item:hover {
        background-color: rgba(219, 234, 254, 150);
        color: #1f2937;
    }
    /* QCompleter 补全弹层（独立顶层 QListView，说明见浅色段） */
    QListView {
        border: 1px solid rgba(160, 180, 220, 200);
        background-color: rgba(250, 251, 255, 240);
        color: #1f2937;
        selection-background-color: rgba(59, 130, 246, 150);
        selection-color: #1f2937;
    }

    /* ========== 数值输入框 ========== */
    QSpinBox, QDoubleSpinBox {
        border: 1px solid rgba(160, 180, 220, 180);
        border-radius: 6px;
        padding: 2px 6px;
        background-color: rgba(255, 255, 255, 190);
        color: #1f2937;
    }

    /* ========== 复选框 / 单选框 ========== */
    QCheckBox, QRadioButton {
        color: #1f2937;
        background-color: transparent;
    }
    QCheckBox::indicator {
        width: 16px;
        height: 16px;
        border: 1px solid #94a3b8;
        border-radius: 3px;
        background-color: rgba(255, 255, 255, 220);
    }
    QCheckBox::indicator:checked {
        background-color: rgba(59, 130, 246, 220);
        border: 1px solid #2563eb;
    }
    QCheckBox::indicator:indeterminate {
        background-color: rgba(147, 197, 253, 220);
        border: 1px solid #2563eb;
    }

    /* 列表 / 表格 / 树 的行内复选框（item view indicator）：
       `QCheckBox::indicator` 管不到它们；未写规则时由调色板绘制，边框与行底色同色
       （default 主题实测白底白框 ⇒ 现场「复选框看不清楚」）。见 test_theme_settings 1d 节。 */
    QAbstractItemView::indicator {
        width: 14px;
        height: 14px;
        border: 1px solid #64748b;
        border-radius: 3px;
        background-color: rgba(255, 255, 255, 220);
    }
    QAbstractItemView::indicator:checked {
        background-color: rgba(59, 130, 246, 220);
        border: 1px solid #2563eb;
    }
    QAbstractItemView::indicator:indeterminate {
        background-color: rgba(147, 197, 253, 220);
        border: 1px solid #2563eb;
    }

    /* ========== 文件对话框 ========== */
    QFileDialog {
        background-color: rgba(248, 250, 255, 230);
        color: #1f2937;
    }

    /* ========== 输入对话框 ========== */
    QInputDialog {
        background-color: rgba(248, 250, 255, 230);
        color: #1f2937;
    }

    /* ========== 菜单栏 ========== */
    QMenuBar {
        background-color: rgba(255, 255, 255, 90);
        color: #1f2937;
        border-bottom: 1px solid rgba(200, 214, 235, 160);
        padding: 2px;
    }
    QMenuBar::item {
        padding: 4px 10px;
        background-color: transparent;
        border-radius: 4px;
    }
    QMenuBar::item:selected {
        background-color: rgba(219, 234, 254, 180);
    }

    /* ========== 状态栏 ========== */
    QStatusBar {
        background-color: rgba(255, 255, 255, 90);
        color: #1f2937;
        border-top: 1px solid rgba(200, 214, 235, 160);
    }
"""

# 毛玻璃可调参数：透明度（0~100）/ 背景图路径（空=无，用着色）/ 玻璃着色
GLASS_DEFAULTS: Dict = {
    "opacity": 60,       # 基准透明度（GLASS_QSS 各 alpha 即按 60% 设计）
    "bg_image": "",
    "tint": "#f0f5ff",
}


def _hex_to_rgb(tint: str) -> Tuple[int, int, int]:
    """'#rrggbb' → (r, g, b)，非法时回退默认着色"""
    t = str(tint or "").lstrip("#")
    if len(t) == 6:
        try:
            return int(t[0:2], 16), int(t[2:4], 16), int(t[4:6], 16)
        except ValueError:
            pass
    return 240, 245, 255


def build_glass_qss(opacity: int = 60, tint: str = "#f0f5ff", bg_image: str = "") -> str:
    """按用户参数生成毛玻璃 QSS。

    - opacity: 0~100，整体缩放所有 rgba 通道的 alpha（>220 的近不透明弹窗保持原值）
    - tint: 无背景图时主窗口的玻璃着色；有背景图时作为图上叠加色
    - bg_image: 背景图路径（存在且可读时用 border-image 铺满主窗口）
    """
    import re
    opacity = max(0, min(100, int(opacity)))
    factor = opacity / 60.0  # GLASS_QSS 基准 = 60%

    def _scale(m):
        r, g, b, a = (int(m.group(i)) for i in range(1, 5))
        if a > 220:  # 菜单/弹窗等近不透明表面保持可读性
            return m.group(0)
        return f"rgba({r}, {g}, {b}, {min(255, round(a * factor))})"

    qss = re.sub(r"rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", _scale, GLASS_QSS)

    # 主窗口背景：玻璃着色 or 背景图 + 低透明度着色叠加
    tr, tg, tb = _hex_to_rgb(tint)
    overlay_alpha = min(255, round(110 * factor))
    img_path = str(bg_image or "").strip()
    if img_path and Path(img_path).is_file():
        url = Path(img_path).as_posix()
        qss += f"""
    QMainWindow {{
        border-image: url({url}) 0 0 0 0 stretch stretch;
        background-color: rgba({tr}, {tg}, {tb}, {max(30, overlay_alpha // 3)});
    }}
"""
    else:
        qss += f"""
    QMainWindow {{
        background-color: rgba({tr}, {tg}, {tb}, {overlay_alpha});
    }}
"""
    return qss


# ---------------------------------------------------------------------------
# 云母主题样式表（Mica · Windows 11）
# ---------------------------------------------------------------------------
# Windows 11 云母观感的**全不透明**静态实现：底色取 Win11 云母在典型壁纸下
# 的均值色（#f3f3f3），配色按 Fluent 浅色规范，另启用 DWM 圆角窗。刻意不用
# WA_TranslucentBackground 透出真系统底衬——透明窗口下父容器低 alpha 每帧
# 混合擦不净，本 GUI 大量控件（GroupBox 标题等）直接绘于容器表面，会产生
# 严重重影（毛玻璃靠亚克力模糊掩盖，云母平坦底色下原形毕露）。
MICA_QSS = """
    /* ========== 全局基础 ========== */
    * {
        color: #1a1a1a;
    }
    QWidget {
        background-color: #f3f3f3;
        color: #1a1a1a;
    }
    QMainWindow {
        background-color: #f3f3f3;
    }
    QStackedWidget, QScrollArea, QMdiArea {
        background-color: #f9f9f9;
    }
    QStackedWidget > QWidget {
        background-color: #f9f9f9;
    }
    QSplitter, QSplitterHandle {
        background-color: transparent;
    }
    QTableCornerButton::section {
        background-color: transparent;
        border: none;
    }

    /* ========== 对话框 / 弹窗 ========== */
    QDialog {
        background-color: #f9f9f9;
        color: #1a1a1a;
    }
    QMessageBox {
        background-color: #f9f9f9;
        color: #1a1a1a;
    }
    QMessageBox QLabel {
        color: #1a1a1a;
        background-color: transparent;
    }
    QMessageBox QPushButton {
        background-color: #0067c0;
        color: white;
        border: none;
        border-radius: 4px;
        padding: 6px 20px;
        font-weight: bold;
        min-width: 80px;
    }
    QMessageBox QPushButton:hover {
        background-color: #1975c5;
    }

    /* ========== 右键菜单 ========== */
    QMenu {
        background-color: #fbfbfb;
        color: #1a1a1a;
        border: 1px solid #e5e5e5;
        border-radius: 8px;
        padding: 4px;
    }
    QMenu::item {
        padding: 6px 30px 6px 20px;
        background-color: transparent;
        color: #1a1a1a;
        border-radius: 4px;
    }
    QMenu::item:selected {
        background-color: #ededed;
        color: #1a1a1a;
    }
    QMenu::separator {
        height: 1px;
        background-color: #e0e0e0;
        margin: 4px 8px;
    }

    /* ========== 工具提示 ========== */
    QToolTip {
        background-color: #f3f3f3;
        color: #1a1a1a;
        border: 1px solid #d8d8d8;
        border-radius: 4px;
        padding: 4px;
    }

    /* ========== 滚动条（Win11 细扁平） ========== */
    QScrollBar:vertical {
        background-color: transparent;
        width: 10px;
        border: none;
        margin: 2px 1px;
    }
    QScrollBar::handle:vertical {
        background-color: rgba(0, 0, 0, 95);
        min-height: 30px;
        border-radius: 4px;
    }
    QScrollBar::handle:vertical:hover {
        background-color: rgba(0, 0, 0, 140);
    }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
        height: 0px;
    }
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
        background: none;
    }
    QScrollBar:horizontal {
        background-color: transparent;
        height: 10px;
        border: none;
        margin: 1px 2px;
    }
    QScrollBar::handle:horizontal {
        background-color: rgba(0, 0, 0, 95);
        min-width: 30px;
        border-radius: 4px;
    }
    QScrollBar::handle:horizontal:hover {
        background-color: rgba(0, 0, 0, 140);
    }
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
        width: 0px;
    }
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
        background: none;
    }

    /* ========== 分组框 ========== */
    QGroupBox {
        font-weight: bold;
        border: 1px solid #e3e3e3;
        border-radius: 6px;
        margin-top: 6px;
        padding-top: 6px;
        background-color: #f7f7f7;
        color: #1a1a1a;
    }
    QGroupBox::title {
        subcontrol-origin: margin;
        left: 8px;
        padding: 0 4px;
        color: #005fb8;
    }

    /* ========== 按钮（统一按钮 QSS 会追加覆盖语义色） ========== */
    QPushButton {
        background-color: #0067c0;
        color: white;
        border: none;
        border-radius: 4px;
        padding: 4px 12px;
        font-weight: bold;
    }
    QPushButton:hover {
        background-color: #1975c5;
    }
    QPushButton:pressed {
        background-color: #3183cb;
        color: #f0f0f0;
    }
    QPushButton:disabled {
        background-color: #cccccc;
        color: #8a8a8a;
    }
    QPushButton#secondary {
        background-color: #d9d9d9;
        color: #1a1a1a;
    }

    /* ========== 文本编辑框 ========== */
    QTextEdit {
        border: 1px solid #d6d6d6;
        border-bottom: 2px solid #8a8a8a;
        border-radius: 4px;
        padding: 5px;
        background-color: #fdfdfd;
        font-family: Consolas, Monaco, monospace;
        color: #1a1a1a;
    }
    QPlainTextEdit {
        border: 1px solid #d6d6d6;
        border-bottom: 2px solid #8a8a8a;
        border-radius: 4px;
        padding: 5px;
        background-color: #fdfdfd;
        color: #1a1a1a;
    }

    /* ========== 行编辑框 ========== */
    QLineEdit {
        border: 1px solid #d6d6d6;
        border-bottom: 2px solid #8a8a8a;
        border-radius: 4px;
        padding: 2px 6px;
        background-color: #fdfdfd;
        color: #1a1a1a;
    }
    QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {
        border: 1px solid #d6d6d6;
        border-bottom: 2px solid #005fb8;
    }

    /* ========== 表格 / 字段树 ========== */
    QTableWidget, QTreeWidget, QListWidget {
        border: 1px solid #e0e0e0;
        border-radius: 4px;
        background-color: #fcfcfc;
        gridline-color: #ececec;
        color: #1a1a1a;
        font-size: 9pt;
        alternate-background-color: #f0f6fc;
        outline: 0;
    }
    QTableWidget::item:!alternate, QTreeWidget::item:!alternate, QListWidget::item:!alternate {
        background-color: #ffffff;
        color: #1a1a1a;
        padding: 2px 4px;
    }
    QTableWidget::item:alternate, QTreeWidget::item:alternate, QListWidget::item:alternate {
        background-color: #f0f6fc;
        color: #1a1a1a;
        padding: 2px 4px;
    }
    QTableWidget::item:selected, QTreeWidget::item:selected, QListWidget::item:selected {
        background-color: #005fb8;
        color: white;
    }
    QHeaderView::section {
        background-color: #f6f6f6;
        padding: 4px 8px;
        border: none;
        border-bottom: 1px solid #e0e0e0;
        font-weight: bold;
        color: #1a1a1a;
        font-size: 9pt;
    }

    /* ========== 标签 ========== */
    QLabel {
        color: #1a1a1a;
        background-color: transparent;
    }

    /* ========== 选项卡 ========== */
    QTabWidget::pane {
        border: 1px solid #e0e0e0;
        border-radius: 6px;
        background-color: #fafafa;
    }
    QTabBar::tab {
        padding: 4px 12px;
        margin-right: 2px;
        border: none;
        border-radius: 4px;
        background-color: transparent;
        color: #5f5f5f;
    }
    QTabBar::tab:selected {
        background-color: rgba(0, 95, 184, 26);
        color: #00427a;
        font-weight: bold;
    }
    QTabBar::tab:hover:!selected {
        background-color: #ececec;
        color: #1a1a1a;
    }

    /* ========== 下拉框 ========== */
    QComboBox {
        border: 1px solid #d6d6d6;
        border-bottom: 2px solid #8a8a8a;
        border-radius: 4px;
        padding: 2px 18px 2px 6px;
        background-color: #fdfdfd;
        color: #1a1a1a;
        min-height: 18px;
    }
    QComboBox:hover {
        background-color: #f8f8f8;
    }
    QComboBox:focus {
        border-bottom: 2px solid #005fb8;
    }
    QComboBox::drop-down {
        border: none;
        width: 18px;
    }
    QComboBox::down-arrow {
        width: 0;
        height: 0;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-top: 5px solid #5f5f5f;
    }
    QComboBox QAbstractItemView {
        border: 1px solid #e0e0e0;
        background-color: #fbfbfb;
        selection-background-color: #e8f2fb;
        selection-color: #1a1a1a;
    }
    QComboBox QListView::item {
        background-color: transparent;
        color: #1a1a1a;
        padding: 3px 6px;
        border-radius: 4px;
    }
    QComboBox QListView::item:selected {
        background-color: #e8f2fb;
        color: #1a1a1a;
    }
    QComboBox QListView::item:hover {
        background-color: #f0f0f0;
    }
    /* QCompleter 补全弹层（独立顶层 QListView，说明见浅色段） */
    QListView {
        border: 1px solid #e0e0e0;
        background-color: #fbfbfb;
        color: #1a1a1a;
        selection-background-color: #e8f2fb;
        selection-color: #1a1a1a;
    }

    /* ========== 数值输入框 ========== */
    QSpinBox, QDoubleSpinBox {
        border: 1px solid #d6d6d6;
        border-bottom: 2px solid #8a8a8a;
        border-radius: 4px;
        padding: 2px 6px;
        background-color: #fdfdfd;
        color: #1a1a1a;
    }

    /* ========== 复选框 / 单选框 ========== */
    QCheckBox, QRadioButton {
        color: #1a1a1a;
        background-color: transparent;
    }
    QCheckBox::indicator {
        width: 16px;
        height: 16px;
        border: 1px solid #8a8a8a;
        border-radius: 3px;
        background-color: #fdfdfd;
    }
    QCheckBox::indicator:checked {
        background-color: #005fb8;
        border: 1px solid #005fb8;
    }
    QCheckBox::indicator:indeterminate {
        background-color: #84beef;
        border: 1px solid #005fb8;
    }

    /* 列表 / 表格 / 树 的行内复选框（item view indicator）：
       `QCheckBox::indicator` 管不到它们；未写规则时由调色板绘制，边框与行底色同色
       （default 主题实测白底白框 ⇒ 现场「复选框看不清楚」）。见 test_theme_settings 1d 节。 */
    QAbstractItemView::indicator {
        width: 14px;
        height: 14px;
        border: 1px solid #8a8a8a;
        border-radius: 3px;
        background-color: #fdfdfd;
    }
    QAbstractItemView::indicator:checked {
        background-color: #005fb8;
        border: 1px solid #005fb8;
    }
    QAbstractItemView::indicator:indeterminate {
        background-color: #84beef;
        border: 1px solid #005fb8;
    }

    /* ========== 文件/输入对话框 ========== */
    QFileDialog {
        background-color: #f9f9f9;
        color: #1a1a1a;
    }
    QInputDialog {
        background-color: #f9f9f9;
        color: #1a1a1a;
    }

    /* ========== 菜单栏 ========== */
    QMenuBar {
        background-color: #fbfbfb;
        color: #1a1a1a;
        border-bottom: 1px solid #e6e6e6;
        padding: 2px;
    }
    QMenuBar::item {
        padding: 4px 10px;
        background-color: transparent;
        border-radius: 4px;
    }
    QMenuBar::item:selected {
        background-color: #eaeaea;
    }

    /* ========== 状态栏 ========== */
    QStatusBar {
        background-color: #fbfbfb;
        color: #1a1a1a;
        border-top: 1px solid #e6e6e6;
    }
"""




def build_mica_qss(opacity: int = 60) -> str:
    """返回云母主题 QSS（静态全不透明配色）。

    opacity 参数仅为与 build_glass_qss 的调用签名兼容而保留：云母表面全部
    实色（透明窗口会在本 GUI 产生容器表面重影），用户透明度滑杆对该主题
    走窗口级 setWindowOpacity 通道（apply 中统一处理）。
    """
    return MICA_QSS

# ---------------------------------------------------------------------------
# VISTA 原生主题补充：仅输入类控件强制浅色
# ---------------------------------------------------------------------------
# windowsvista 主题 qss 原本为 None（纯原生，跟随系统配色）。
# 系统深色模式下 QLineEdit/QTextEdit/QTableWidget 会渲染成深色背景。
# 此处只覆盖输入/表格控件的背景与文字，其余控件（按钮/菜单/标签等）
# 保持 windowsvista 原生风格不变。
VISTA_INPUT_QSS = """
    /* ===== 单行/多行输入 ===== */
    QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox {
        background-color: #ffffff;
        color: #000000;
        selection-background-color: #3399ff;
        selection-color: #ffffff;
    }
    QTextEdit, QPlainTextEdit {
        border: 1px solid #bbbbbb;
        padding: 2px;
    }
    /* ===== 下拉框（含弹出的列表） ===== */
    QComboBox {
        background-color: #ffffff;
        color: #000000;
    }
    QComboBox QAbstractItemView {
        background-color: #ffffff;
        color: #000000;
        selection-background-color: #3399ff;
        selection-color: #ffffff;
    }
    /* ===== 表格 / 列表 ===== */
    QTableWidget, QTableView, QTreeView, QTreeWidget, QListWidget {
        background-color: #ffffff;
        color: #000000;
        alternate-background-color: #f2f2f2;
        gridline-color: #d0d0d0;
        selection-background-color: #3399ff;
        selection-color: #ffffff;
    }
    QTableWidget::item, QTableView::item, QTreeWidget::item, QListView::item, QListWidget::item {
        padding: 2px 4px;
    }
    QHeaderView::section {
        background-color: #f0f0f0;
        color: #000000;
        border: 1px solid #d0d0d0;
        padding: 4px;
    }
"""


# ---------------------------------------------------------------------------
# 统一按钮风格（所有主题共用结构，颜色按调色板注入）
# ---------------------------------------------------------------------------
# 形状统一：圆角 4px、padding 4px 12px、bold、无边框；
# 颜色由 btnKind 动态属性区分（primary/success/danger/warning/accent/secondary/ghost），
# 每个语义类都带 normal/hover/pressed/disabled，换主题自动跟随。
def build_button_qss(p: Dict[str, str]) -> str:
    """生成统一按钮 QSS。

    p 为调色板，需提供各语义色的 normal/hover/pressed，以及 disabled 底色/字色、
    ghost hover 底色、文字色、边框色。
    """
    return f"""
    /* ===== 统一按钮基础形状（紧凑：文字饱满居中，不截断） ===== */
    QPushButton {{
        border: none;
        border-radius: 4px;
        padding: 3px 10px;
        font-weight: bold;
        color: {p.get('primary_text', p['text'])};
        background-color: {p['primary']};
        min-height: 22px;
        min-width: 48px;
    }}
    QPushButton:hover {{ background-color: {p['primary_h']}; }}
    QPushButton:pressed {{ background-color: {p['primary_p']}; }}
    QPushButton:disabled {{
        background-color: {p['dis_bg']};
        color: {p['dis_text']};
    }}

    /* ===== 语义色 ===== */
    QPushButton[btnKind="primary"] {{ background-color: {p['primary']}; }}
    QPushButton[btnKind="primary"]:hover {{ background-color: {p['primary_h']}; }}
    QPushButton[btnKind="primary"]:pressed {{ background-color: {p['primary_p']}; }}

    QPushButton[btnKind="success"] {{ background-color: {p['success']}; }}
    QPushButton[btnKind="success"]:hover {{ background-color: {p['success_h']}; }}
    QPushButton[btnKind="success"]:pressed {{ background-color: {p['success_p']}; }}

    QPushButton[btnKind="danger"] {{ background-color: {p['danger']}; }}
    QPushButton[btnKind="danger"]:hover {{ background-color: {p['danger_h']}; }}
    QPushButton[btnKind="danger"]:pressed {{ background-color: {p['danger_p']}; }}

    QPushButton[btnKind="warning"] {{ background-color: {p['warning']}; }}
    QPushButton[btnKind="warning"]:hover {{ background-color: {p['warning_h']}; }}
    QPushButton[btnKind="warning"]:pressed {{ background-color: {p['warning_p']}; }}

    QPushButton[btnKind="accent"] {{ background-color: {p['accent']}; }}
    QPushButton[btnKind="accent"]:hover {{ background-color: {p['accent_h']}; }}
    QPushButton[btnKind="accent"]:pressed {{ background-color: {p['accent_p']}; }}

    QPushButton[btnKind="secondary"] {{
        background-color: {p['secondary']};
        color: {p.get('secondary_text', p['text'])};
    }}
    QPushButton[btnKind="secondary"]:hover {{ background-color: {p['secondary_h']}; }}
    QPushButton[btnKind="secondary"]:pressed {{ background-color: {p['secondary_p']}; }}

    QPushButton[btnKind="ghost"] {{
        background-color: transparent;
        color: {p.get('ghost_text', p['text'])};
        border: none;
        min-width: 0;
    }}
    QPushButton[btnKind="ghost"]:hover {{ background-color: {p['ghost_h']}; }}
    QPushButton[btnKind="ghost"]:pressed {{ background-color: {p['ghost_p']}; }}

    /* ===== 尺寸 ===== */
    QPushButton[btnSize="sm"] {{ min-height: 18px; min-width: 0; padding: 1px 6px; }}
    QPushButton[btnSize="lg"] {{ min-height: 24px; padding: 3px 12px; }}

    /* 对话框主按钮：略宽以显主次，但不臃肿 */
    QMessageBox QPushButton, QInputDialog QPushButton {{
        min-width: 72px;
        padding: 4px 14px;
    }}
"""


BUTTON_PALETTE_LIGHT = {
    "text": "#ffffff",
    "primary": "#2196F3", "primary_h": "#1976D2", "primary_p": "#0D47A1",
    "success": "#4CAF50", "success_h": "#43A047", "success_p": "#2E7D32",
    "danger": "#f44336", "danger_h": "#d32f2f", "danger_p": "#b71c1c",
    "warning": "#FF9800", "warning_h": "#F57C00", "warning_p": "#E65100",
    "accent": "#9C27B0", "accent_h": "#8E24AA", "accent_p": "#6A1B9A",
    "secondary": "#6b7280", "secondary_h": "#4b5563", "secondary_p": "#374151",
    "ghost_text": "#334155",
    "ghost_h": "rgba(0,0,0,30)", "ghost_p": "rgba(0,0,0,50)",
    "dis_bg": "#cccccc", "dis_text": "#888888",
}

BUTTON_PALETTE_DARK = {
    "text": "#ffffff",
    "primary": "#42a5f5", "primary_h": "#1e88e5", "primary_p": "#1565c0",
    "success": "#66bb6a", "success_h": "#4caf50", "success_p": "#388e3c",
    "danger": "#ef5350", "danger_h": "#e53935", "danger_p": "#c62828",
    "warning": "#ffa726", "warning_h": "#fb8c00", "warning_p": "#ef6c00",
    "accent": "#ab47bc", "accent_h": "#9c27b0", "accent_p": "#7b1fa2",
    "secondary": "#4b5563", "secondary_h": "#374151", "secondary_p": "#1f2937",
    "ghost_text": "#d1d5db",
    "ghost_h": "rgba(255,255,255,30)", "ghost_p": "rgba(255,255,255,50)",
    "dis_bg": "#444444", "dis_text": "#888888",
}

BUTTON_PALETTE_GLASS = {
    "text": "#ffffff",
    "primary": "rgba(59,130,246,215)", "primary_h": "rgba(37,99,235,230)", "primary_p": "rgba(29,78,216,240)",
    "success": "rgba(76,175,80,215)", "success_h": "rgba(67,160,71,230)", "success_p": "rgba(46,125,50,240)",
    "danger": "rgba(239,68,68,220)", "danger_h": "rgba(220,38,38,235)", "danger_p": "rgba(185,28,28,240)",
    "warning": "rgba(245,158,11,220)", "warning_h": "rgba(217,119,6,235)", "warning_p": "rgba(180,83,9,240)",
    "accent": "rgba(147,51,234,215)", "accent_h": "rgba(126,34,206,230)", "accent_p": "rgba(107,33,168,240)",
    "secondary": "rgba(100,116,139,220)", "secondary_h": "rgba(75,85,99,235)", "secondary_p": "rgba(55,65,81,240)",
    "ghost_text": "#334155",
    "ghost_h": "rgba(0,0,0,25)", "ghost_p": "rgba(0,0,0,45)",
    "dis_bg": "rgba(203,213,225,180)", "dis_text": "#64748b",
}

BUTTON_PALETTE_MICA = {
    "text": "#ffffff",
    "primary": "#005fb8", "primary_h": "#1a72c2", "primary_p": "#3385cc",
    "success": "#0f7b0f", "success_h": "#1c8a1c", "success_p": "#339933",
    "danger": "#c42b1c", "danger_h": "#d13c2d", "danger_p": "#dd4d3e",
    "warning": "#9d5d00", "warning_h": "#ab6b10", "warning_p": "#b97a22",
    "accent": "#742774", "accent_h": "#833683", "accent_p": "#924592",
    "secondary": "#6d6d6d", "secondary_h": "#5c5c5c", "secondary_p": "#4a4a4a",
    "ghost_text": "#334155",
    "ghost_h": "rgba(0,0,0,20)", "ghost_p": "rgba(0,0,0,40)",
    "dis_bg": "#cccccc", "dis_text": "#8a8a8a",
}

#: 按钮颜色可自定义的键（主/次各 4：背景 / 悬停 / 按下 / 文字）
BUTTON_COLOR_KEYS = (
    "primary", "primary_h", "primary_p", "primary_text",
    "secondary", "secondary_h", "secondary_p", "secondary_text",
)

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_RGBA_COLOR_RE = re.compile(
    r"rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*(\d+)\s*)?\)"
)


def _button_palette_for_theme(theme_id: str) -> Dict[str, str]:
    """主题 id → 内置按钮调色板副本（未知 id 按浅色）。"""
    if theme_id == "dark":
        return dict(BUTTON_PALETTE_DARK)
    if theme_id == "glass":
        return dict(BUTTON_PALETTE_GLASS)
    if theme_id == "mica":
        return dict(BUTTON_PALETTE_MICA)
    return dict(BUTTON_PALETTE_LIGHT)


def default_button_colors(theme_id: str) -> Dict[str, str]:
    """该主题的默认按钮颜色（8 个键；「恢复默认」与设置页初值用）。"""
    p = _button_palette_for_theme(theme_id)
    text = p.get("text", "#ffffff")
    return {
        "primary": p["primary"],
        "primary_h": p["primary_h"],
        "primary_p": p["primary_p"],
        "primary_text": text,
        "secondary": p["secondary"],
        "secondary_h": p["secondary_h"],
        "secondary_p": p["secondary_p"],
        "secondary_text": text,
    }


def sanitize_button_colors(colors: Optional[Dict]) -> Dict[str, str]:
    """过滤自定义按钮颜色：只留 8 个已知键 + 合法 `#RRGGBB`（坏值/旧值静默丢弃）。"""
    out: Dict[str, str] = {}
    if not isinstance(colors, dict):
        return out
    for key in BUTTON_COLOR_KEYS:
        value = colors.get(key)
        if isinstance(value, str) and _HEX_COLOR_RE.match(value.strip()):
            out[key] = value.strip()
    return out


def normalize_button_colors_map(raw: Optional[Dict]) -> Dict[str, Dict[str, str]]:
    """配置里的 `ui.button_colors`（主题 id → 颜色）→ 清洗后的映射。"""
    out: Dict[str, Dict[str, str]] = {}
    if not isinstance(raw, dict):
        return out
    for theme_id, colors in raw.items():
        key = str(theme_id or "").strip()
        if not key:
            continue
        clean = sanitize_button_colors(colors)
        if clean:
            out[key] = clean
    return out


def resolved_button_colors(
    theme_id: str, overrides: Optional[Dict[str, str]] = None
) -> Dict[str, str]:
    """默认颜色 + 自定义覆盖 → 实际生效的 8 色。"""
    colors = default_button_colors(theme_id)
    colors.update(sanitize_button_colors(overrides or {}))
    return colors


def color_to_qcolor(value: str) -> "QColor":
    """配置色值 → QColor（支持 `#RRGGBB` 与玻璃调色板的 `rgba(...)`）。"""
    m = _RGBA_COLOR_RE.match(str(value or "").strip())
    if m:
        return QColor(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    color = QColor(str(value or "").strip())
    return color if color.isValid() else QColor("#2196F3")


def button_qss_for_theme(theme_id: str, overrides: Optional[Dict[str, str]] = None) -> str:
    """按主题 id 返回统一按钮 QSS（overrides = 主/次按钮自定义色，仅合法键生效）。"""
    p = _button_palette_for_theme(theme_id)
    custom = sanitize_button_colors(overrides or {})
    if custom:
        p["primary_text"] = custom.get("primary_text", p.get("text", "#ffffff"))
        p["secondary_text"] = custom.get("secondary_text", p.get("text", "#ffffff"))
        for key in BUTTON_COLOR_KEYS:
            if key in custom and key not in ("primary_text", "secondary_text"):
                p[key] = custom[key]
    return build_button_qss(p)


# ---------------------------------------------------------------------------
# 标签页（QTabBar）颜色自定义
# ---------------------------------------------------------------------------
#: 标签页可自定义的 6 个键：选中/未选中/悬停 各「文字 + 背景」
TAB_COLOR_KEYS = (
    "tab_selected_text", "tab_selected_bg",
    "tab_text", "tab_bg",
    "tab_hover_text", "tab_hover_bg",
)

_TAB_DEFAULTS_LIGHT = {
    "tab_text": "#000000", "tab_bg": "#f5f5f5",
    "tab_selected_text": "#ffffff", "tab_selected_bg": "#2196F3",
    "tab_hover_text": "#000000", "tab_hover_bg": "#e0e0e0",
}
_TAB_DEFAULTS_DARK = {
    "tab_text": "#b0b0b0", "tab_bg": "#3c3c3c",
    "tab_selected_text": "#ffffff", "tab_selected_bg": "#42a5f5",
    "tab_hover_text": "#b0b0b0", "tab_hover_bg": "#4a4a4a",
}
_TAB_DEFAULTS_GLASS = {
    "tab_text": "#475569", "tab_bg": "#eef2fb",
    "tab_selected_text": "#ffffff", "tab_selected_bg": "#3b82f6",
    "tab_hover_text": "#334155", "tab_hover_bg": "#dbeafe",
}
_TAB_DEFAULTS_MICA = {
    "tab_text": "#5f5f5f", "tab_bg": "#f3f3f3",
    "tab_selected_text": "#00427a", "tab_selected_bg": "#dceafa",
    "tab_hover_text": "#1a1a1a", "tab_hover_bg": "#ececec",
}


def default_tab_colors(theme_id: str) -> Dict[str, str]:
    """该主题的默认标签页颜色（6 个键；原生风格主题按浅色 QSS 口径）。"""
    if theme_id == "dark":
        return dict(_TAB_DEFAULTS_DARK)
    if theme_id == "glass":
        return dict(_TAB_DEFAULTS_GLASS)
    if theme_id == "mica":
        return dict(_TAB_DEFAULTS_MICA)
    return dict(_TAB_DEFAULTS_LIGHT)


def sanitize_tab_colors(colors: Optional[Dict]) -> Dict[str, str]:
    """过滤自定义标签页颜色：只留 6 个已知键 + 合法 `#RRGGBB`。"""
    out: Dict[str, str] = {}
    if not isinstance(colors, dict):
        return out
    for key in TAB_COLOR_KEYS:
        value = colors.get(key)
        if isinstance(value, str) and _HEX_COLOR_RE.match(value.strip()):
            out[key] = value.strip()
    return out


def normalize_tab_colors_map(raw: Optional[Dict]) -> Dict[str, Dict[str, str]]:
    """配置里的 `ui.tab_colors`（主题 id → 颜色）→ 清洗后的映射。"""
    out: Dict[str, Dict[str, str]] = {}
    if not isinstance(raw, dict):
        return out
    for theme_id, colors in raw.items():
        key = str(theme_id or "").strip()
        if not key:
            continue
        clean = sanitize_tab_colors(colors)
        if clean:
            out[key] = clean
    return out


def resolved_tab_colors(
    theme_id: str, overrides: Optional[Dict[str, str]] = None
) -> Dict[str, str]:
    """默认标签页颜色 + 自定义覆盖 → 实际生效的 6 色。"""
    colors = default_tab_colors(theme_id)
    colors.update(sanitize_tab_colors(overrides or {}))
    return colors


def tab_qss_for_theme(theme_id: str, overrides: Optional[Dict[str, str]] = None) -> str:
    """标签页颜色覆盖 QSS（追加在主题 QSS 之后；未自定义时返回也安全）。

    **无自定义时返回空串**：既有主题的 QTabBar 样式逐字不变（回归硬约束）。
    """
    custom = sanitize_tab_colors(overrides or {})
    if not custom:
        return ""
    c = resolved_tab_colors(theme_id, custom)
    return (
        "/* ===== 标签页颜色（用户自定义） ===== */\n"
        "QTabBar::tab {\n"
        f"    color: {c['tab_text']};\n"
        f"    background-color: {c['tab_bg']};\n"
        "}\n"
        "QTabBar::tab:selected {\n"
        f"    color: {c['tab_selected_text']};\n"
        f"    background-color: {c['tab_selected_bg']};\n"
        "}\n"
        "QTabBar::tab:hover:!selected {\n"
        f"    color: {c['tab_hover_text']};\n"
        f"    background-color: {c['tab_hover_bg']};\n"
        "}\n"
    )

# ---------------------------------------------------------------------------
# 主题注册表
# ---------------------------------------------------------------------------
# style: QStyleFactory 可创建的风格名；qss: 附加样式表（None = 纯原生风格）
THEMES: List[Dict] = [
    {
        "id": "default",
        "name": "默认（浅色）",
        "style": "Fusion",
        "qss": LIGHT_QSS,
        "desc": "当前默认主题：Fusion 浅色 + 白色样式表，与应用级弹窗样式统一",
    },
    {
        "id": "fusion",
        "name": "Fusion 经典",
        "style": "Fusion",
        "qss": None,
        "desc": "Qt 内置 Fusion 跨平台风格（不附加自定义样式表）",
    },
    {
        "id": "dark",
        "name": "Fusion 暗色",
        "style": "Fusion",
        "qss": DARK_QSS,
        "desc": "经典暗色主题：深色背景 + 高对比文字，适合夜间使用",
    },
    {
        "id": "glass",
        "name": "毛玻璃（Frosted Glass）",
        "style": "Fusion",
        "qss": GLASS_QSS,
        "desc": "半透明磨砂面板 + Windows 亚克力背景模糊（仅 Win10/11，其他环境退化为浅色半透明）",
        "win_blur": True,
    },
    {
        "id": "mica",
        "name": "云母（Mica · Win11）",
        "style": "Fusion",
        "qss": MICA_QSS,
        "desc": "Windows 11 云母观感：壁纸取色均值底色（#f3f3f3）+ Fluent 浅色配色 + DWM 圆角窗；全不透明静态实现（透明底衬会在本工具产生表面重影，已弃用），要透出壁纸请用毛玻璃主题",
        "mica": True,
    },
    {
        "id": "windows",
        "name": "Windows 原生",
        "style": "windows",
        "qss": None,
        "desc": "Windows 原生控件风格（无自定义样式表）",
    },
    {
        "id": "windowsvista",
        "name": "Windows Vista",
        "style": "windowsvista",
        "qss": VISTA_INPUT_QSS,
        "desc": "Windows Vista 原生控件风格（输入/表格控件强制浅色，避免深色系统下黑底）",
    },
]

THEME_IDS: List[str] = [t["id"] for t in THEMES]


def get_theme(theme_id: Optional[str]) -> Dict:
    """按 id 获取主题定义，未知 id 回退默认主题"""
    for t in THEMES:
        if t["id"] == theme_id:
            return t
    return THEMES[0]


def is_dark(theme_id: Optional[str]) -> bool:
    """是否为暗色主题（用于动态控件配色适配）"""
    return theme_id == "dark"


# ---------------------------------------------------------------------------
# 外观模式（浅色 / 深色 / 跟随系统）——与「主题」正交
# ---------------------------------------------------------------------------
#: 外观模式；与主题 id 分开存（config.json `ui.appearance`）
APPEARANCE_MODES = ("light", "dark", "system")
APPEARANCE_LABELS: Dict[str, str] = {"light": "浅色", "dark": "深色", "system": "跟随系统"}
#: 调色板型主题：没有暗色 QSS，但保留原生风格、换 QPalette 就能深色（经典 / 原生）
PALETTE_DARK_THEMES = ("fusion", "windows", "windowsvista")


def detect_system_dark() -> bool:
    """系统当前是否深色（Qt 6.5+ 优先 styleHints，失败退回 Windows 注册表）。"""
    try:
        hints = QGuiApplication.styleHints()
        scheme = hints.colorScheme()
        if scheme != Qt.ColorScheme.Unknown:
            return scheme == Qt.ColorScheme.Dark
    except Exception:  # noqa: BLE001 - 老 Qt / 非 Windows
        pass
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            return int(winreg.QueryValueEx(key, "AppsUseLightTheme")[0]) == 0
    except Exception:  # noqa: BLE001
        return False


def resolve_appearance(theme_id: Optional[str], mode: str = "light",
                       system_dark: bool = False) -> Tuple[str, bool]:
    """把「主题 + 外观模式 + 系统深浅」解析成 ``(实际主题 id, 是否深色)``。

    规则：
    - 主题本身是「Fusion 暗色」⇒ 永远深色（主题是显式选择，优先于模式）；
    - 模式 dark、或模式 system 且系统深色：
        * 调色板型主题（fusion / windows / windowsvista）→ **保留主题**，只换深色 QPalette；
        * 其它（default / glass / mica）→ 用 `dark` 主题的 QSS（它们没有暗色版本）；
    - 模式 light 且主题是 dark ⇒ 回退 `default`。
    """
    mode = mode if mode in APPEARANCE_MODES else "light"
    theme_id = theme_id or "default"
    if theme_id == "dark":
        return "dark", True
    dark = mode == "dark" or (mode == "system" and bool(system_dark))
    if not dark:
        return theme_id, False
    if theme_id in PALETTE_DARK_THEMES:
        return theme_id, True
    return "dark", True


def build_dark_palette() -> QPalette:
    """Fusion/原生风格下的深色 QPalette（QSS 主题不走这里）。"""
    p = QPalette()
    window = QColor("#202225")
    base = QColor("#1b1d20")
    alt = QColor("#24262a")
    text = QColor("#e6e8ea")
    disabled = QColor("#7c8288")
    p.setColor(QPalette.ColorRole.Window, window)
    p.setColor(QPalette.ColorRole.WindowText, text)
    p.setColor(QPalette.ColorRole.Base, base)
    p.setColor(QPalette.ColorRole.AlternateBase, alt)
    p.setColor(QPalette.ColorRole.ToolTipBase, window)
    p.setColor(QPalette.ColorRole.ToolTipText, text)
    p.setColor(QPalette.ColorRole.Text, text)
    p.setColor(QPalette.ColorRole.Button, QColor("#2b2e33"))
    p.setColor(QPalette.ColorRole.ButtonText, text)
    p.setColor(QPalette.ColorRole.BrightText, QColor("#ff6b6b"))
    p.setColor(QPalette.ColorRole.Link, QColor("#5aa9e6"))
    p.setColor(QPalette.ColorRole.Highlight, QColor("#2f6ea5"))
    p.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    p.setColor(QPalette.ColorRole.PlaceholderText, disabled)
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text,
                 QPalette.ColorRole.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, disabled)
    return p


# ---------------------------------------------------------------------------
# Windows 亚克力背景模糊（毛玻璃主题专用）
# ---------------------------------------------------------------------------
def _set_windows_acrylic(win_id: int, enabled: bool, tint: str = "#f0f5ff") -> bool:
    """对单个窗口启用/关闭 Windows 亚克力模糊（SetWindowCompositionAttribute）。

    仅 Win10 1809+ / Win11 有效；失败返回 False（调用方应退化为普通半透明样式）。
    tint 为玻璃着色（#rrggbb），用作亚克力渐变着色。
    """
    import ctypes
    import sys
    if sys.platform != "win32" or not win_id:
        return False
    try:
        class ACCENT_POLICY(ctypes.Structure):
            _fields_ = [
                ("AccentState", ctypes.c_uint),
                ("AccentFlags", ctypes.c_uint),
                ("GradientColor", ctypes.c_uint),
                ("AnimationId", ctypes.c_uint),
            ]

        class WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
            _fields_ = [
                ("Attribute", ctypes.c_uint),
                ("Data", ctypes.POINTER(ACCENT_POLICY)),
                ("SizeOfData", ctypes.c_size_t),
            ]

        policy = ACCENT_POLICY()
        if enabled:
            tr, tg, tb = _hex_to_rgb(tint)
            policy.AccentState = 4      # ACCENT_ENABLE_ACRYLICBLURBEHIND
            policy.AccentFlags = 2
            # ABGR：约 70% 不透明的玻璃着色
            policy.GradientColor = (0xB3 << 24) | (tb << 16) | (tg << 8) | tr
        data = WINDOWCOMPOSITIONATTRIBDATA()
        data.Attribute = 19             # WCA_ACCENT_POLICY
        data.Data = ctypes.pointer(policy)
        data.SizeOfData = ctypes.sizeof(policy)
        ret = ctypes.windll.user32.SetWindowCompositionAttribute(
            ctypes.c_void_p(int(win_id)), ctypes.byref(data))
        return bool(ret)
    except Exception:
        return False


def _apply_glass_blur(app: QApplication, enabled: bool, tint: str = "#f0f5ff") -> None:
    """毛玻璃主题开关：对所有顶级窗口启用/关闭亚克力模糊与透明背景。

    关闭时必须显式把 AccentState 设回 0（禁用）并关闭 WA_TranslucentBackground，
    否则切到非玻璃主题会残留透明合成，导致重影。
    """
    from PySide6.QtCore import Qt
    for w in app.topLevelWidgets():
        try:
            if not w.isWindow() or not w.winId():
                continue
            _set_windows_acrylic(int(w.winId()), enabled, tint)
            # 切换时强制关闭再按需要开启，避免属性残留
            w.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
            if enabled:
                ok = _set_windows_acrylic(int(w.winId()), True, tint)
                w.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, ok)
            # 非透明主题下，强制不透明底色并重绘，擦除残留像素
            if not enabled:
                w.setAutoFillBackground(True)
                w.update()
                w.repaint()
        except RuntimeError:
            pass
        except Exception:
            pass


def _apply_mica_corners(app: QApplication, enabled: bool) -> None:
    """云母主题窗口圆角：Win11 启用 DWMWCP_ROUND，切走恢复默认。

    刻意不启用系统 Mica 底衬（DWMWA_SYSTEMBACKDROP_TYPE）——那要求
    WA_TranslucentBackground 透明窗口，而透明窗口下父容器低 alpha 混合
    擦不净旧像素，GroupBox 标题等直接绘于容器表面的样式会大量重影。
    云母观感由 MICA_QSS 静态不透明配色达成；圆角不影响不透明合成，安全。

    enabled=False 时只复位圆角，绝不触碰透明属性——毛玻璃主题自己管理
    透明合成（apply 中本函数在其后执行，误关会把玻璃效果打掉）。
    """
    import ctypes
    import sys
    from PySide6.QtCore import Qt
    for w in app.topLevelWidgets():
        try:
            if not w.isWindow() or not w.winId():
                continue
            if sys.platform == "win32":
                try:
                    pref = ctypes.c_int(3 if enabled else 0)  # ROUND / DEFAULT
                    ctypes.windll.dwmapi.DwmSetWindowAttribute(
                        ctypes.c_void_p(int(w.winId())),
                        29,  # DWMWA_WINDOW_CORNER_PREFERENCE
                        ctypes.byref(pref), ctypes.sizeof(pref))
                except Exception:
                    pass
            if enabled and w.testAttribute(
                    Qt.WidgetAttribute.WA_TranslucentBackground):
                # 防御：旧版云母实验残留的透明合成 → 关闭并强制重绘擦净
                w.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
                w.setAutoFillBackground(True)
                w.update()
                w.repaint()
        except RuntimeError:
            pass
        except Exception:
            pass


def _apply_window_opacity(app: QApplication, opacity_0_100: int) -> None:
    """设置所有顶级窗口不透明度（0~100），用于非毛玻璃主题的全局透明度。

    100 = 完全不透明；低于 100 用 setWindowOpacity 做窗口级透明合成，
    不开启 WA_TranslucentBackground（那种透明会因不擦背景而重影）。
    """
    try:
        op = max(10, min(100, int(opacity_0_100))) / 100.0
    except (TypeError, ValueError):
        op = 1.0
    for w in app.topLevelWidgets():
        try:
            if w.isWindow():
                w.setWindowOpacity(op)
        except RuntimeError:
            pass
        except Exception:
            pass


# ---------------------------------------------------------------------------
# ThemeManager
# ---------------------------------------------------------------------------
class ThemeManager:
    """主题与字体应用、配置读写"""

    DEFAULT_THEME_ID = "default"
    DEFAULT_FONT_FAMILY = "Microsoft YaHei"
    DEFAULT_FONT_SIZE = 10
    # 外观模式常量（类方法门面，供 main_gui 统一从 ThemeManager 取）
    APPEARANCE_MODES = APPEARANCE_MODES
    APPEARANCE_LABELS = APPEARANCE_LABELS

    @staticmethod
    def detect_system_dark() -> bool:
        """系统当前是否深色（模块函数的类方法门面，供 main_gui 统一从 ThemeManager 调用）。"""
        return detect_system_dark()

    @staticmethod
    def resolve_appearance(theme_id: Optional[str], mode: str = "light",
                           system_dark: bool = False) -> Tuple[str, bool]:
        """主题 + 外观模式 → (实际主题 id, 是否深色)。"""
        return resolve_appearance(theme_id, mode, system_dark)

    @staticmethod
    def _refresh_table_fonts(app: "QApplication") -> None:
        """主题应用后重置所有 ZoomableTableWidget 的缩放基准与行高。"""
        from gui_utils import ZoomableTableWidget
        for w in app.allWidgets():
            if isinstance(w, ZoomableTableWidget):
                try:
                    w.refresh_qss_font()
                except RuntimeError:
                    pass

    @staticmethod
    def apply(app: QApplication,
              theme_id: Optional[str] = None,
              font_family: Optional[str] = None,
              font_size: Optional[int] = None,
              glass: Optional[Dict] = None,
              mode: str = "light",
              system_dark: Optional[bool] = None,
              button_colors: Optional[Dict[str, Dict[str, str]]] = None,
              tab_colors: Optional[Dict[str, Dict[str, str]]] = None) -> None:
        """将主题与字体应用到 QApplication（全局生效）

        button_colors: `{主题id: {8 个按钮颜色键}}`；按**所选主题**取色（深色渲染
        时也读同一份），未配置的主题用内置调色板。
        tab_colors: `{主题id: {6 个标签页颜色键}}`；同样按所选主题取，未配置则
        **不加任何 QTabBar 规则**（既有主题样式逐字不变）。
        glass: 毛玻璃参数 {"opacity": 0~100, "bg_image": 路径, "tint": "#rrggbb"}。
        - 毛玻璃主题：opacity 缩放 QSS 半透明 alpha，并启用亚克力模糊 + WA_TranslucentBackground。
        - 其它主题：opacity 作为窗口不透明度（setWindowOpacity），窗口本身保持不透明合成，
          避免切换自毛玻璃后残留 WA_TranslucentBackground 导致重影。
        """
        theme_id = theme_id or ThemeManager.DEFAULT_THEME_ID
        font_family = font_family or ThemeManager.DEFAULT_FONT_FAMILY
        font_size = font_size or ThemeManager.DEFAULT_FONT_SIZE
        if system_dark is None:
            system_dark = detect_system_dark()
        # 外观模式与主题正交：解析出「实际用哪个主题 + 是否深色」
        effective_id, dark = resolve_appearance(theme_id, mode, bool(system_dark))
        theme = get_theme(effective_id)

        style = QStyleFactory.create(theme["style"])
        if style:
            app.setStyle(style)
        qss = theme["qss"] or ""
        # 调色板型主题（经典 / 原生）没有自己的暗色 QSS：深色时叠加 DARK_QSS，
        # 否则只有 Qt 原生绘制的部分变深、页面里自绘的白色底仍是亮的（实测割裂）。
        if dark and effective_id in PALETTE_DARK_THEMES:
            qss = DARK_QSS
        g = {**GLASS_DEFAULTS, **(glass or {})}
        is_glass = bool(theme.get("win_blur"))
        is_mica = bool(theme.get("mica"))
        if is_glass:
            try:
                qss = build_glass_qss(g["opacity"], g["tint"], g["bg_image"])
            except Exception:
                qss = theme["qss"] or ""
        elif is_mica:
            try:
                qss = build_mica_qss(g["opacity"])
            except Exception:
                qss = theme["qss"] or ""
        # 统一按钮风格追加在末尾：同特异性下后出现的规则胜出，
        # 覆盖各主题旧的 QPushButton 块，保证圆角/形状/语义色在所有主题一致。
        # 自定义按钮颜色按**所选主题**取（深色模式渲染换调色板，但用户配置的是主题本身）。
        custom_colors = (button_colors or {}).get(str(theme_id))
        qss = qss + "\n" + button_qss_for_theme(
            "dark" if dark else effective_id, custom_colors
        )
        # 标签页颜色覆盖（仅在用户自定义过该主题时追加）
        tab_qss = tab_qss_for_theme(
            "dark" if dark else effective_id, (tab_colors or {}).get(str(theme_id))
        )
        if tab_qss:
            qss = qss + "\n" + tab_qss
        app.setStyleSheet(qss)
        app.setFont(QFont(font_family, font_size))
        # 调色板：调色板型主题在深色模式下换 QPalette（经典/原生也能深色）；
        # 其它情况恢复该风格的出厂调色板，避免从深色切回浅色时残留黑底。
        try:
            base_palette = style.standardPalette() if style else app.style().standardPalette()
            if dark and effective_id in PALETTE_DARK_THEMES:
                app.setPalette(build_dark_palette())
            else:
                app.setPalette(base_palette)
        except Exception:  # noqa: BLE001 - 调色板失败不应影响启动
            pass
        # 图标前景色：QSS 主题显式下发（标签页等图标经 QIconEngine.pixmap
        # 通道渲染，拿不到 QSS polish 后的控件 palette）；原生样式主题
        # （fusion/windows 无 QSS）传 None，跟随系统与组件 palette，
        # 系统深色模式下 Fusion 前景自动为浅色。
        try:
            import app_icons

            if dark:
                app_icons.set_theme_color("#e0e0e0")
            elif theme.get("win_blur") or (theme.get("qss") or "").strip():
                app_icons.set_theme_color("#1f2937")
            else:
                app_icons.set_theme_color(None)
        except Exception:
            pass
        # 透明度/底衬全局生效：
        # - 毛玻璃：opacity 缩放 QSS alpha + 亚克力模糊，窗口透明合成。
        # - 云母：静态不透明配色（透明底衬会在本 GUI 产生容器表面重影），
        #   仅启用 DWM 圆角并防御性关闭可能残留的透明属性；opacity 与其他
        #   普通主题一样走 setWindowOpacity 窗口级通道。
        # - 其它主题：setWindowOpacity 做 OS 级整窗透明（不依赖 WA_TranslucentBackground，
        #   不产生"不擦背景"的重影）；切离玻璃时 _apply_glass_blur 会关闭亚克力与透明属性。
        try:
            _apply_glass_blur(app, is_glass, g["tint"])
            _apply_mica_corners(app, is_mica)
            # 深色模式下窗口必须不透明：原主题若是毛玻璃，opacity 是给"浅色半透明"
            # 用的，切深色后仍按它设整窗透明会出现"整页发灰发透"的观感。
            _apply_window_opacity(app, 100 if (is_glass or dark) else g["opacity"])
        except Exception:
            pass
        # QSS font-size 不反映到 widget.font()，表格缩放基准需按新样式重置
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, lambda: ThemeManager._refresh_table_fonts(app))

    @staticmethod
    def load_from_config(app_config: Dict) -> Tuple[str, str, int]:
        """从应用配置 dict 读取 (theme_id, font_family, font_size)，带默认值"""
        ui = app_config.get("ui", {}) if isinstance(app_config, dict) else {}
        return (
            ui.get("theme", ThemeManager.DEFAULT_THEME_ID),
            ui.get("font_family", ThemeManager.DEFAULT_FONT_FAMILY),
            int(ui.get("font_size", ThemeManager.DEFAULT_FONT_SIZE) or ThemeManager.DEFAULT_FONT_SIZE),
        )

    @staticmethod
    def load_mode(app_config: Dict) -> str:
        """读取外观模式（浅色/深色/跟随系统）；旧配置缺键时按主题推断。"""
        ui = app_config.get("ui", {}) if isinstance(app_config, dict) else {}
        mode = str(ui.get("appearance", "")).lower()
        if mode in APPEARANCE_MODES:
            return mode
        return "dark" if str(ui.get("theme", "")) == "dark" else "light"

    @staticmethod
    def load_glass_config(app_config: Dict) -> Dict:
        """从应用配置 dict 读取毛玻璃参数，带默认值"""
        ui = app_config.get("ui", {}) if isinstance(app_config, dict) else {}
        g = dict(GLASS_DEFAULTS)
        if isinstance(ui.get("glass"), dict):
            for k in GLASS_DEFAULTS:
                if k in ui["glass"]:
                    g[k] = ui["glass"][k]
        return g

    @staticmethod
    def load_button_colors(app_config: Dict) -> Dict[str, Dict[str, str]]:
        """读取 `ui.button_colors`（主题 id → 按钮颜色），坏值静默丢弃。"""
        ui = app_config.get("ui", {}) if isinstance(app_config, dict) else {}
        return normalize_button_colors_map(ui.get("button_colors"))

    @staticmethod
    def load_tab_colors(app_config: Dict) -> Dict[str, Dict[str, str]]:
        """读取 `ui.tab_colors`（主题 id → 标签页颜色），坏值静默丢弃。"""
        ui = app_config.get("ui", {}) if isinstance(app_config, dict) else {}
        return normalize_tab_colors_map(ui.get("tab_colors"))

    @staticmethod
    def to_config(theme_id: str, font_family: str, font_size: int,
                  glass: Optional[Dict] = None, mode: Optional[str] = None,
                  button_colors: Optional[Dict[str, Dict[str, str]]] = None,
                  tab_colors: Optional[Dict[str, Dict[str, str]]] = None) -> Dict:
        """构造 config.json 的 ui 段（glass / 按钮颜色 / 标签页颜色非空时附带）。"""
        cfg = {
            "theme": theme_id,
            "font_family": font_family,
            "font_size": font_size,
        }
        if mode in APPEARANCE_MODES:
            cfg["appearance"] = mode
        if glass is not None:
            cfg["glass"] = {k: glass.get(k, GLASS_DEFAULTS[k]) for k in GLASS_DEFAULTS}
        clean_colors = normalize_button_colors_map(button_colors)
        if clean_colors:
            cfg["button_colors"] = clean_colors
        clean_tabs = normalize_tab_colors_map(tab_colors)
        if clean_tabs:
            cfg["tab_colors"] = clean_tabs
        return cfg

    @staticmethod
    def apply_from_file(app: QApplication, config_path: Optional[Path] = None) -> None:
        """从 config.json 读取 ui 段并应用（应用启动时调用）"""
        if config_path is None:
            from app_paths import data_path
            config_path = data_path("config.json")
        app_config: Dict = {}
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                app_config = json.load(f)
        except Exception:
            app_config = {}
        ThemeManager.apply(app, *ThemeManager.load_from_config(app_config),
                           glass=ThemeManager.load_glass_config(app_config),
                           mode=ThemeManager.load_mode(app_config),
                           button_colors=ThemeManager.load_button_colors(app_config),
                           tab_colors=ThemeManager.load_tab_colors(app_config))


# ---------------------------------------------------------------------------
# ThemeSettingsDialog
# ---------------------------------------------------------------------------
class ThemeSettingsDialog(QDialog):
    """主题与字体设置对话框

    - 主题下拉：7 套内置主题，切换即预览（应用级样式立即生效）
    - 字体：字体族（系统字体列表）+ 字号（8~24pt），切换即预览
    - 确定：MainWindow 保存配置；取消：还原进入对话框前的主题与字体
    """

    #: 主/次按钮各 4 个色键的界面顺序与标签
    _COLOR_GROUPS = (
        ("primary", "主按钮",
         (("primary", "背景"), ("primary_h", "悬停"),
          ("primary_p", "按下"), ("primary_text", "文字"))),
        ("secondary", "次按钮",
         (("secondary", "背景"), ("secondary_h", "悬停"),
          ("secondary_p", "按下"), ("secondary_text", "文字"))),
    )

    #: 标签页 3 种状态 × 文字/背景
    _TAB_COLOR_ROWS = (
        ("选中", (("tab_selected_text", "文字"), ("tab_selected_bg", "背景"))),
        ("未选中", (("tab_text", "文字"), ("tab_bg", "背景"))),
        ("悬停", (("tab_hover_text", "文字"), ("tab_hover_bg", "背景"))),
    )

    def __init__(self, theme_id: str, font_family: str, font_size: int,
                 glass: Optional[Dict] = None, parent=None, mode: str = "light",
                 button_colors: Optional[Dict[str, Dict[str, str]]] = None,
                 tab_colors: Optional[Dict[str, Dict[str, str]]] = None):
        super().__init__(parent)
        self.setWindowTitle("主题与字体设置")
        self.setMinimumWidth(500)
        self._app = QApplication.instance()
        self._orig = (theme_id, font_family, font_size)
        # 外观模式（浅色/深色/跟随系统）由主界面右上角图标切换，这里只跟随、不修改
        self._mode = mode if mode in APPEARANCE_MODES else "light"
        self._orig_glass = {**GLASS_DEFAULTS, **(glass or {})}
        self._glass_tint = str(self._orig_glass.get("tint", GLASS_DEFAULTS["tint"]))
        # 按钮颜色：{主题id: {8 个键}}；按主题分别保存（未改的主题用内置默认）
        self._orig_button_colors = normalize_button_colors_map(button_colors)
        self._button_colors = {
            k: dict(v) for k, v in self._orig_button_colors.items()
        }
        self._color_buttons: Dict[Tuple[str, str], QPushButton] = {}
        # 标签页颜色：{主题id: {6 个键}}（与按钮颜色一样按主题分别保存）
        self._orig_tab_colors = normalize_tab_colors_map(tab_colors)
        self._tab_colors = {
            k: dict(v) for k, v in self._orig_tab_colors.items()
        }
        self._tab_color_buttons: Dict[str, QPushButton] = {}

        # 内容放进滚动区、确定/取消固定在底部：分组变多后小屏也不会被裁
        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(6, 6, 6, 6)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget(scroll)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        scroll.setWidget(content)
        outer_layout.addWidget(scroll, 1)
        self.resize(560, 640)

        # ---- 主题 ----
        theme_title = QLabel("主题")
        theme_title.setStyleSheet("font-weight: bold;")
        layout.addWidget(theme_title)

        self.theme_combo = QComboBox()
        self.theme_combo.setMinimumHeight(30)
        for t in THEMES:
            self.theme_combo.addItem(t["name"], t["id"])
        self.theme_combo.setCurrentIndex(
            next((i for i, t in enumerate(THEMES) if t["id"] == theme_id), 0)
        )
        self.theme_combo.currentIndexChanged.connect(self._on_theme_index_changed)
        layout.addWidget(self.theme_combo)

        self.theme_desc = QLabel()
        self.theme_desc.setWordWrap(True)
        layout.addWidget(self.theme_desc)

        appearance_hint = QLabel(
            "外观（浅色 / 深色 / 跟随系统）：由主界面右上角「太阳 / 月亮」图标切换。\n"
            "经典 / Windows 原生主题在深色下改用深色调色板；其它主题若无暗色版，深色时使用「Fusion 暗色」渲染。"
        )
        appearance_hint.setWordWrap(True)
        appearance_hint.setStyleSheet("color: #6b7280;")
        layout.addWidget(appearance_hint)

        # ---- 透明度与玻璃/云母选项 ----
        # 透明度全局生效：毛玻璃/云母主题缩放 QSS 半透明 alpha（云母另启用 DWM
        # 系统底衬）；其它主题通过 setWindowOpacity 实现窗口透明。玻璃颜色/背景图仅玻璃主题显示。
        self.glass_group = QGroupBox("透明度与毛玻璃/云母")
        g_layout = QVBoxLayout(self.glass_group)
        g_layout.setSpacing(6)

        op_row = QHBoxLayout()
        op_row.addWidget(QLabel("透明度"))
        self.glass_opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.glass_opacity_slider.setRange(0, 100)
        self.glass_opacity_slider.setMinimumHeight(22)
        self.glass_opacity_slider.setSingleStep(1)
        self.glass_opacity_slider.setPageStep(10)
        try:
            self.glass_opacity_slider.setValue(int(self._orig_glass.get("opacity", 60)))
        except (TypeError, ValueError):
            self.glass_opacity_slider.setValue(60)
        self.glass_opacity_slider.valueChanged.connect(self._on_glass_opacity_changed)
        op_row.addWidget(self.glass_opacity_slider, 1)
        self.glass_opacity_lbl = QLabel()
        self.glass_opacity_lbl.setMinimumWidth(42)
        op_row.addWidget(self.glass_opacity_lbl)
        g_layout.addLayout(op_row)

        self.tint_row = QHBoxLayout()
        self.tint_row.addWidget(QLabel("玻璃颜色"))
        self.glass_tint_btn = QPushButton("选择颜色…")
        self.glass_tint_btn.clicked.connect(self._pick_glass_tint)
        self.tint_row.addWidget(self.glass_tint_btn)
        self.tint_row.addStretch()
        g_layout.addLayout(self.tint_row)

        self.bg_row = QHBoxLayout()
        self.bg_row.addWidget(QLabel("背景图"))
        self.glass_bg_edit = QLineEdit(str(self._orig_glass.get("bg_image", "") or ""))
        self.glass_bg_edit.setPlaceholderText("留空则使用玻璃颜色")
        self.glass_bg_edit.textChanged.connect(self._apply_preview)
        self.bg_row.addWidget(self.glass_bg_edit, 1)
        bg_browse = QPushButton("浏览…")
        bg_browse.clicked.connect(self._pick_glass_bg)
        self.bg_row.addWidget(bg_browse)
        bg_clear = QPushButton("清除")
        bg_clear.clicked.connect(lambda: self.glass_bg_edit.setText(""))
        self.bg_row.addWidget(bg_clear)
        g_layout.addLayout(self.bg_row)

        self._sync_glass_widgets()
        layout.addWidget(self.glass_group)

        # 透明度拖动防抖：拖动期间延迟合并预览，避免逐像素全量重建 QSS 卡顿
        from PySide6.QtCore import QTimer
        self._opacity_preview_timer = QTimer(self)
        self._opacity_preview_timer.setSingleShot(True)
        self._opacity_preview_timer.setInterval(60)
        self._opacity_preview_timer.timeout.connect(self._apply_preview)

        # ---- 字体 ----
        font_title = QLabel("字体")
        font_title.setStyleSheet("font-weight: bold;")
        layout.addWidget(font_title)

        font_row = QHBoxLayout()
        self.font_combo = QFontComboBox()
        self.font_combo.setCurrentFont(QFont(font_family))
        self.font_combo.currentFontChanged.connect(self._apply_preview)
        font_row.addWidget(self.font_combo, 1)

        self.size_spin = QSpinBox()
        self.size_spin.setRange(8, 24)
        self.size_spin.setValue(font_size)
        self.size_spin.setSuffix(" pt")
        self.size_spin.valueChanged.connect(self._apply_preview)
        font_row.addWidget(self.size_spin)
        layout.addLayout(font_row)

        hint = QLabel("提示：修改立即生效，可在当前窗口实时预览。解析表格为紧凑排版，字号保持固定。")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        # ---- 按钮颜色（主/次按钮各 4 色，按主题分别保存）----
        self.button_color_group = QGroupBox("按钮颜色（按主题分别保存）")
        bc_layout = QVBoxLayout(self.button_color_group)
        bc_layout.setSpacing(6)
        bc_hint = QLabel(
            "主按钮 = 普通按钮；次按钮 = 次要按钮（btnKind=\"secondary\"）。"
            "点色块选择颜色，修改立即预览；切换主题会显示该主题自己的颜色。"
        )
        bc_hint.setWordWrap(True)
        bc_hint.setStyleSheet("color: #6b7280;")
        bc_layout.addWidget(bc_hint)
        for _group_key, group_label, items in self._COLOR_GROUPS:
            row = QHBoxLayout()
            row.setSpacing(6)
            row.addWidget(QLabel(group_label))
            for color_key, color_label in items:
                btn = QPushButton(color_label)
                btn.setFixedSize(64, 26)
                btn.setToolTip("点击选择「{}」颜色".format(color_label))
                btn.clicked.connect(
                    lambda _checked=False, k=color_key: self._pick_button_color(k)
                )
                self._color_buttons[color_key] = btn
                row.addWidget(btn)
            row.addStretch()
            bc_layout.addLayout(row)
        reset_color_row = QHBoxLayout()
        self.reset_theme_colors_btn = QPushButton("恢复本主题默认颜色")
        self.reset_theme_colors_btn.clicked.connect(self._reset_theme_button_colors)
        reset_color_row.addWidget(self.reset_theme_colors_btn)
        reset_color_row.addStretch()
        bc_layout.addLayout(reset_color_row)
        layout.addWidget(self.button_color_group)
        self._refresh_button_color_buttons()

        # ---- 标签页颜色（选中 / 未选中 / 悬停 × 文字 / 背景）----
        self.tab_color_group = QGroupBox("标签页颜色（按主题分别保存）")
        tc_layout = QVBoxLayout(self.tab_color_group)
        tc_layout.setSpacing(6)
        tc_hint = QLabel(
            "作用于顶部功能标签页（QTabBar）。修改立即预览；切换主题会显示该主题自己的颜色。"
        )
        tc_hint.setWordWrap(True)
        tc_hint.setStyleSheet("color: #6b7280;")
        tc_layout.addWidget(tc_hint)
        for state_label, items in self._TAB_COLOR_ROWS:
            row = QHBoxLayout()
            row.setSpacing(6)
            lbl = QLabel(state_label)
            lbl.setMinimumWidth(48)
            row.addWidget(lbl)
            for color_key, color_label in items:
                btn = QPushButton(color_label)
                btn.setFixedSize(64, 26)
                btn.setToolTip("点击选择「{}·{}」颜色".format(state_label, color_label))
                btn.clicked.connect(
                    lambda _checked=False, k=color_key: self._pick_tab_color(k)
                )
                self._tab_color_buttons[color_key] = btn
                row.addWidget(btn)
            row.addStretch()
            tc_layout.addLayout(row)
        reset_tab_row = QHBoxLayout()
        self.reset_theme_tabs_btn = QPushButton("恢复本主题默认颜色")
        self.reset_theme_tabs_btn.clicked.connect(self._reset_theme_tab_colors)
        reset_tab_row.addWidget(self.reset_theme_tabs_btn)
        reset_tab_row.addStretch()
        tc_layout.addLayout(reset_tab_row)
        layout.addWidget(self.tab_color_group)
        self._refresh_tab_color_buttons()

        # ---- 系统集成（开机自启 / 托盘 / 热键 / 右键菜单）----
        self.system_panel = SystemIntegrationSettings(self)
        layout.addWidget(self.system_panel)

        # ---- 按钮 ----
        btn_row = QHBoxLayout()
        self.reset_btn = QPushButton("恢复默认")
        self.reset_btn.clicked.connect(self._reset_defaults)
        btn_row.addWidget(self.reset_btn)
        btn_row.addStretch()

        ok_btn = QPushButton("确定")
        ok_btn.clicked.connect(self.accept)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(ok_btn)
        btn_row.addWidget(cancel_btn)
        outer_layout.addLayout(btn_row)

        self._update_desc()

    # ---- 内部 ----
    def _update_desc(self) -> None:
        theme = get_theme(self.theme_combo.currentData())
        self.theme_desc.setText(f"说明：{theme['desc']}")

    def _is_glass_selected(self) -> bool:
        return bool(get_theme(self.theme_combo.currentData()).get("win_blur"))

    def _sync_glass_widgets(self) -> None:
        """透明度全局可用；玻璃颜色/背景图仅毛玻璃主题显示。"""
        is_glass = self._is_glass_selected()
        self.glass_opacity_lbl.setText(f"{self.glass_opacity_slider.value()}%")
        self.glass_tint_btn.setStyleSheet(
            f"background-color: {self._glass_tint}; color: #1f2937;")
        # 玻璃专属行显隐
        glass_only = [self.tint_row, self.bg_row]
        for row in glass_only:
            for i in range(row.count()):
                w = row.itemAt(i).widget()
                if w is not None:
                    w.setVisible(is_glass)

    def _on_theme_index_changed(self, *_):
        self._sync_glass_widgets()
        self._refresh_button_color_buttons()
        self._refresh_tab_color_buttons()
        self._apply_preview()

    # ---- 按钮颜色 ----
    def _current_theme_id(self) -> str:
        return str(self.theme_combo.currentData())

    def _theme_button_colors(self, theme_id: str) -> Dict[str, str]:
        """该主题实际生效的 8 色（默认 + 用户覆盖）。"""
        return resolved_button_colors(theme_id, self._button_colors.get(theme_id))

    def _refresh_button_color_buttons(self) -> None:
        """刷新 8 个色块（背景=实际颜色，文字色按底色明暗取黑/白）。"""
        colors = self._theme_button_colors(self._current_theme_id())
        labels = {
            key: label
            for _g, _gl, items in self._COLOR_GROUPS
            for key, label in items
        }
        for key, btn in self._color_buttons.items():
            value = colors.get(key, "#2196F3")
            q = color_to_qcolor(value)
            fg = "#ffffff" if q.lightness() < 140 else "#1f2937"
            btn.setText(labels.get(key, ""))
            btn.setStyleSheet(
                "QPushButton {"
                " background-color: %s; color: %s;"
                " border: 1px solid rgba(0, 0, 0, 70);"
                " border-radius: 4px; padding: 0px; font-size: 9pt;"
                "}" % (value, fg)
            )
            btn.setToolTip("{}：{}（点击修改）".format(labels.get(key, key), value))

    def _pick_button_color(self, key: str) -> None:
        theme_id = self._current_theme_id()
        current = self._theme_button_colors(theme_id).get(key, "#2196F3")
        color = QColorDialog.getColor(
            color_to_qcolor(current), self, "选择按钮颜色"
        )
        if not color.isValid():
            return
        self._button_colors.setdefault(theme_id, {})[key] = color.name()
        self._refresh_button_color_buttons()
        self._apply_preview()

    def _reset_theme_button_colors(self) -> None:
        """只清当前主题的自定义颜色（其它主题保留）。"""
        if self._button_colors.pop(self._current_theme_id(), None) is not None:
            self._refresh_button_color_buttons()
            self._apply_preview()

    # ---- 标签页颜色 ----
    def _theme_tab_colors(self, theme_id: str) -> Dict[str, str]:
        return resolved_tab_colors(theme_id, self._tab_colors.get(theme_id))

    def _refresh_tab_color_buttons(self) -> None:
        colors = self._theme_tab_colors(self._current_theme_id())
        labels = {key: label for _s, items in self._TAB_COLOR_ROWS for key, label in items}
        for key, btn in self._tab_color_buttons.items():
            value = colors.get(key, "#f5f5f5")
            q = color_to_qcolor(value)
            fg = "#ffffff" if q.lightness() < 140 else "#1f2937"
            btn.setText(labels.get(key, ""))
            btn.setStyleSheet(
                "QPushButton {"
                " background-color: %s; color: %s;"
                " border: 1px solid rgba(0, 0, 0, 70);"
                " border-radius: 4px; padding: 0px; font-size: 9pt;"
                "}" % (value, fg)
            )
            btn.setToolTip("{}：{}（点击修改）".format(labels.get(key, key), value))

    def _pick_tab_color(self, key: str) -> None:
        theme_id = self._current_theme_id()
        current = self._theme_tab_colors(theme_id).get(key, "#f5f5f5")
        color = QColorDialog.getColor(
            color_to_qcolor(current), self, "选择标签页颜色"
        )
        if not color.isValid():
            return
        self._tab_colors.setdefault(theme_id, {})[key] = color.name()
        self._refresh_tab_color_buttons()
        self._apply_preview()

    def _reset_theme_tab_colors(self) -> None:
        """只清当前主题的自定义标签页颜色（其它主题保留）。"""
        if self._tab_colors.pop(self._current_theme_id(), None) is not None:
            self._refresh_tab_color_buttons()
            self._apply_preview()

    def _on_glass_opacity_changed(self, *_):
        """透明度变化（键盘/点击/松手）：立即刷新标签并应用预览。
        拖动过程中 valueChanged 也会触发，此时交给防抖定时器，避免逐像素重建 QSS。"""
        self.glass_opacity_lbl.setText(f"{self.glass_opacity_slider.value()}%")
        if self.glass_opacity_slider.isSliderDown():
            self._opacity_preview_timer.start()
        else:
            self._apply_preview()

    def _pick_glass_tint(self):
        color = QColorDialog.getColor(QColor(self._glass_tint), self, "选择玻璃颜色")
        if color.isValid():
            self._glass_tint = color.name()
            self._sync_glass_widgets()
            self._apply_preview()

    def _pick_glass_bg(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择背景图", "", "图片文件 (*.png *.jpg *.jpeg *.bmp *.webp)")
        if path:
            self.glass_bg_edit.setText(path)

    def _apply_preview(self, *_) -> None:
        """将当前选择应用到全局（即时预览）"""
        self._update_desc()
        ThemeManager.apply(
            self._app,
            self.theme_combo.currentData(),
            self.font_combo.currentFont().family(),
            self.size_spin.value(),
            glass=self.get_glass_settings(),
            mode=self._mode,
            button_colors=self._button_colors,
            tab_colors=self._tab_colors,
        )

    def _reset_defaults(self) -> None:
        """恢复默认主题、字体与全部按钮颜色"""
        self.theme_combo.setCurrentIndex(
            next((i for i, t in enumerate(THEMES) if t["id"] == ThemeManager.DEFAULT_THEME_ID), 0)
        )
        self.font_combo.setCurrentFont(QFont(ThemeManager.DEFAULT_FONT_FAMILY))
        self.size_spin.setValue(ThemeManager.DEFAULT_FONT_SIZE)
        self._button_colors.clear()
        self._tab_colors.clear()
        self._refresh_button_color_buttons()
        self._refresh_tab_color_buttons()
        self._apply_preview()

    # ---- 对外接口 ----
    def get_settings(self) -> Tuple[str, str, int]:
        """返回 (theme_id, font_family, font_size)"""
        return (
            self.theme_combo.currentData(),
            self.font_combo.currentFont().family(),
            self.size_spin.value(),
        )

    def get_glass_settings(self) -> Dict:
        """返回毛玻璃参数 {"opacity", "bg_image", "tint"}"""
        return {
            "opacity": int(self.glass_opacity_slider.value()),
            "bg_image": self.glass_bg_edit.text().strip(),
            "tint": self._glass_tint,
        }

    def get_button_colors(self) -> Dict[str, Dict[str, str]]:
        """返回按钮颜色配置 {主题id: {8 个键}}（只含用户改过的主题）。"""
        return {k: dict(v) for k, v in self._button_colors.items()}

    def get_tab_colors(self) -> Dict[str, Dict[str, str]]:
        """返回标签页颜色配置 {主题id: {6 个键}}（只含用户改过的主题）。"""
        return {k: dict(v) for k, v in self._tab_colors.items()}

    def get_system_settings(self) -> dict:
        """返回系统集成设置（对话框接受时调用，不主动保存）"""
        return self.system_panel.get_settings()

    def reject(self) -> None:
        """取消：还原进入对话框前的主题、字体、毛玻璃与按钮颜色"""
        ThemeManager.apply(self._app, *self._orig, glass=self._orig_glass,
                           mode=self._mode,
                           button_colors=self._orig_button_colors,
                           tab_colors=self._orig_tab_colors)
        super().reject()
