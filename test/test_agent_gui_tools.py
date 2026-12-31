# -*- coding: utf-8 -*-
"""Agent GUI 自动化 + 档案管理页语义工具回归。

覆盖：
- [1] MCP / Agent 工具注册（21 个 gui_* / archive_* 工具、写操作标记）
- [2] DesktopGuiBackend：标签页/控件树/ref 点击/改值/协议/截图/未知后端
- [3] archive_agent：状态、增删行、勾选、配置、抄读数据项、导入导出、动作
- [4] 与真实 ArchiveWidget 联调：添加任务自动初始化/启动 + 等待空闲 + 日志
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _path_setup  # noqa: E402,F401
import _config_sandbox  # noqa: E402,F401

_config_sandbox.install()

from typing import List  # noqa: E402

from PySide6.QtWidgets import QApplication, QComboBox, QTabWidget, QVBoxLayout, QWidget  # noqa: E402
from PySide6.QtCore import Signal, QObject  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

import archive_agent as AG  # noqa: E402
import archive_copy_items as C  # noqa: E402
import archive_widget as A  # noqa: E402
import gui_agent_bridge as GB  # noqa: E402
import mcp_server  # noqa: E402
import mcp_service as S  # noqa: E402

PASS = 0
FAIL = 0
APP = None

NEW_TOOLS = [
    "gui_get_state", "gui_list_tabs", "gui_select_tab", "gui_list_widgets",
    "gui_inspect_widget", "gui_click", "gui_set_value", "gui_set_protocol",
    "gui_screenshot",
    "archive_get_state", "archive_get_log", "archive_set_config",
    "archive_add_meter", "archive_delete_meters", "archive_select_rows",
    "archive_get_copy_items", "archive_set_copy_items",
    "archive_export", "archive_import", "archive_action", "archive_wait_idle",
]
WRITE_TOOLS = [
    "gui_click", "gui_set_value", "gui_set_protocol", "gui_screenshot",
    "archive_set_config", "archive_add_meter", "archive_delete_meters",
    "archive_select_rows", "archive_set_copy_items",
    "archive_export", "archive_import", "archive_action",
]
READ_ONLY_TOOLS = [
    "gui_get_state", "gui_list_tabs", "gui_list_widgets", "gui_inspect_widget",
    "archive_get_state", "archive_get_log", "archive_get_copy_items",
    "archive_wait_idle",
]


def check(name: str, got, want) -> None:
    global PASS, FAIL
    if got == want:
        PASS += 1
        print(f"  [OK] {name}")
    else:
        FAIL += 1
        print(f"  [NG] {name}: got={got!r} want={want!r}")


def check_true(name: str, cond, detail="") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [OK] {name}")
    else:
        FAIL += 1
        print(f"  [NG] {name}: {detail}")


class FakeSerial(QObject):
    frame_received = Signal(bytes)
    raw_data_received = Signal(bytes)
    connection_changed = Signal(bool)
    error_occurred = Signal(str)
    log_message = Signal(str)

    def __init__(self):
        super().__init__()
        self.sent: List[str] = []

    def is_open(self) -> bool:
        return True

    def is_connected(self) -> bool:
        return True

    def send_hex_string(self, text: str) -> bool:
        self.sent.append(str(text).replace(" ", "").upper())
        return True

    def send_frame(self, frame: bytes) -> bool:
        self.sent.append(bytes(frame).hex().upper())
        return True


class FakeWindow(QWidget):
    """最小主窗口替身：真实 ArchiveWidget + 标签页 + 协议下拉。"""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("GUI 工具测试窗口")
        lay = QVBoxLayout(self)
        self.tab_widget = QTabWidget()
        self.blank_tab = QWidget()
        self.blank_tab.setObjectName("blank_tab")
        self.archive_tab = A.ArchiveWidget()
        self.fake_serial = FakeSerial()
        self.archive_tab.set_serial_worker(self.fake_serial)
        self.archive_tab.set_protocol_mode("south")
        self.tab_widget.addTab(self.blank_tab, "单帧解析")
        self.tab_widget.addTab(self.archive_tab, "档案管理")
        lay.addWidget(self.tab_widget)
        self.protocol_combo = QComboBox()
        self.protocol_combo.addItems(["[0] 南网协议", "[7] 国网协议"])
        self.current_protocol = 0
        self.serial_worker = self.fake_serial

    def _ensure_archive_tab(self):
        return self.archive_tab

    def _agent_serial_status(self):
        return {"ok": True, "connected": True, "port": "COM16",
                "baudrate": 9600, "parity_label": "偶"}


def make_env():
    global APP
    APP = QApplication.instance() or QApplication([])
    win = FakeWindow()
    win.show()
    APP.processEvents()
    bridge = GB.DesktopGuiBackend(win)
    S.set_gui_backend(bridge)
    return win, bridge


def cleanup_env(win, bridge):
    S.reset_gui_backend(bridge)
    bridge.shutdown()
    win.close()
    win.deleteLater()
    APP.processEvents()


# ── [1] 注册 / 写标记 ──────────────────────────────────────────────────
def test_registration():
    print("== [1] MCP / Agent 工具注册 ==")
    direct = set(mcp_server._DIRECT_CALLS.keys())
    tool_names = [getattr(fn, "__name__", "") for fn in mcp_server._TOOLS]
    check_true("_DIRECT_CALLS 含 21 个新工具", all(n in direct for n in NEW_TOOLS),
               str(sorted(direct)))
    check_true("_TOOLS 含 21 个新工具", all(n in tool_names for n in NEW_TOOLS),
               str(tool_names))
    check("MCP 工具总数 54", len(mcp_server._TOOLS), 54)
    import agent_core.tool_registry as TR
    tools = {t.name: t for t in TR.build_builtin_tools(include_agent_tools=False)}
    check_true("Agent 内省到新工具", all(n in tools for n in NEW_TOOLS), str(sorted(tools)))
    check_true("写操作工具标记 writes",
               all(tools[n].writes for n in WRITE_TOOLS),
               str([n for n in WRITE_TOOLS if not tools[n].writes]))
    check_true("只读工具不标记 writes",
               not any(tools[n].writes for n in READ_ONLY_TOOLS),
               str([n for n in READ_ONLY_TOOLS if tools[n].writes]))
    schema = TR.build_tool_schemas([tools["archive_add_meter"], tools["gui_list_widgets"]])
    props = schema[0]["function"]["parameters"]["properties"]
    check_true("archive_add_meter schema 含 meter_id/protocol",
               "meter_id" in props and "protocol" in props, str(props.keys()))
    props2 = schema[1]["function"]["parameters"]["properties"]
    check_true("gui_list_widgets schema 含 scope/filter",
               "scope" in props2 and "filter" in props2, str(props2.keys()))


# ── [2] 通用 GUI ───────────────────────────────────────────────────────
def test_generic_gui():
    print("== [2] 通用 GUI 自动化（标签页/控件/点击/改值/协议/截图）==")
    win, bridge = make_env()
    try:
        S.gui_set_backend = S.set_gui_backend
        state = S.gui_get_state()
        check("gui_get_state ok", state.get("ok"), True)
        check("gui_get_state 当前标签页", state.get("current_tab", {}).get("text"), "单帧解析")
        check_true("gui_get_state 含串口状态",
                   state.get("serial", {}).get("connected") is True, str(state.get("serial")))

        tabs = S.gui_list_tabs()
        check("gui_list_tabs 可见页数", tabs.get("count"), 2)
        check_true("标签页含档案管理",
                   any(t["text"] == "档案管理" for t in tabs.get("tabs", [])), str(tabs))
        sel = S.gui_select_tab("档案管理")
        check("gui_select_tab 选中档案管理", sel.get("selected", {}).get("text"), "档案管理")
        check("当前标签页索引", win.tab_widget.currentIndex(), 1)

        ws = S.gui_list_widgets(filter="添加任务")
        entries = [e for e in ws.get("widgets", []) if e.get("objectName") == "archive_add_task_btn"]
        check_true("gui_list_widgets 过滤命中添加任务按钮",
                   ws.get("count", 0) >= 1 and len(entries) == 1, str(ws)[:300])
        entry = entries[0] if entries else (ws.get("widgets") or [{}])[0]
        check("按钮文本", entry.get("text"), "添加任务")
        check("按钮 objectName", entry.get("objectName"), "archive_add_task_btn")
        ref = entry.get("ref", "")
        check_true("控件 ref 非空", ref.startswith("w"), ref)
        insp = S.gui_inspect_widget(ref)
        check_true("gui_inspect_widget clickable", insp.get("widget", {}).get("clickable") is True,
                   str(insp))
        set_res = S.gui_set_value("archive_copy_count", "5")
        check_true("gui_set_value 按 objectName 改输入框",
                   set_res.get("ok") and win.archive_tab.copy_count_input.text() == "5",
                   str(set_res))
        set_res2 = S.gui_set_value("archive_src_addr", "010203040506")
        check_true("gui_set_value 改地址框",
                   set_res2.get("ok") and win.archive_tab.src_addr.text() == "010203040506",
                   str(set_res2))

        # 点击查询从节点数量（无弹窗）→ 下一拍执行
        clk = S.gui_click("text:查询从节点数量")
        check_true("gui_click 已排期", clk.get("ok") and clk.get("scheduled") is True, str(clk))
        QTest.qWait(60)
        APP.processEvents()
        sends = win.fake_serial.sent
        check_true("gui_click 触发档案页发帧（E8 00 03 05）",
                   any("050300E8" in x for x in sends), str(sends[-3:]))

        proto = S.gui_set_protocol(1)
        check_true("gui_set_protocol 切换协议",
                   proto.get("ok") and win.protocol_combo.currentIndex() == 1, str(proto))

        shot_path = os.path.join(os.getcwd(), "test", "_tmp_gui_shot.png")
        try:
            shot = S.gui_screenshot(shot_path)
            check_true("gui_screenshot 生成 PNG",
                       shot.get("ok") and os.path.exists(shot_path), str(shot))
        finally:
            if os.path.exists(shot_path):
                os.remove(shot_path)

        # 独立 MCP 无 GUI 后端
        S.reset_gui_backend(bridge)
        # bridge.shutdown 会关闭桥；这里重新 set 回来说明不可用提示
        un = S.gui_get_state()
        check_true("无 GUI 后端返回明确错误",
                   un.get("ok") is False and "GUI 未连接" in str(un.get("error")), str(un))
    finally:
        try:
            S.reset_gui_backend()
        except Exception:
            pass
        try:
            bridge.stop()
        except Exception:
            pass
        cleanup_env(win, bridge)


# ── [3] 档案语义操作 ───────────────────────────────────────────────────
def test_archive_tools():
    print("== [3] 档案管理语义工具 ==")
    win, bridge = make_env()
    w = win.archive_tab
    try:
        S.archive_action("clear_table")
        r = S.archive_add_meter("010203040506")
        check("archive_add_meter ok", r.get("ok"), True)
        check("archive_add_meter 行数", r.get("node_count"), 1)
        r2 = S.archive_add_meter("102030405060", protocol="DL/T698.45", phase="A相")
        check("第二块表（698）", r2.get("node_count"), 2)
        bad = S.archive_add_meter("XYZ")
        check_true("非法电表号报错", bad.get("ok") is False and "meter_id" in bad.get("error", ""),
                   str(bad))

        cfg = S.archive_set_config(
            protocol_mode="south", src_addr="000000000001",
            dst_addr="000000000002", dir=0, prm=1, add=0,
            copy_count=2, timeout_ms=4500,
        )
        check_true("archive_set_config 应用成功",
                   cfg.get("ok") and w.src_addr.text() == "000000000001"
                   and w.copy_count_input.text() == "2"
                   and w.copy_timeout_input.text() == "4500",
                   str(cfg))
        cfg_bad = S.archive_set_config(src_addr="GGGG")
        check_true("非法地址给出 warning",
                   cfg_bad.get("ok") and any("src_addr" in x for x in cfg_bad.get("warnings", [])),
                   str(cfg_bad))

        sel = S.archive_select_rows(addresses=["010203040506"])
        check("勾选第 1 行", sel.get("checked_rows"), [0])
        sel2 = S.archive_select_rows(indices=[0, 1], checked=True, clear_first=True)
        check("勾选两行", sel2.get("checked_rows"), [0, 1])

        items_before = S.archive_get_copy_items()
        check_true("读取抄读数据项", items_before.get("ok") and items_before.get("count", 0) > 0,
                   str(items_before)[:200])
        set_items = S.archive_set_copy_items(enabled=["645_total_active"])
        check_true("设置勾读项 645_total_active",
                   set_items.get("ok") and len(set_items.get("enabled", [])) == 1
                   and set_items.get("enabled")[0]["key"] == "645_total_active",
                   str(set_items)[:300])
        restore_items = S.archive_set_copy_items(
            enabled=[it["key"] for it in items_before.get("enabled", [])] or ["645_total_active"])
        check_true("恢复原勾读项", restore_items.get("ok"), str(restore_items)[:200])

        path = os.path.join(os.getcwd(), "test", "_tmp_gui_agent_archive.json")
        try:
            exp = S.archive_export(path)
            check_true("archive_export 生成文件",
                       exp.get("ok") and os.path.exists(path) and exp.get("count") == 2,
                       str(exp))
            S.archive_action("clear_table")
            check("清空表格后为 0", S.archive_get_state(include_rows=False).get("node_count"), 0)
            imp = S.archive_import(path)
            check_true("archive_import 恢复 2 行",
                       imp.get("ok") and imp.get("count") == 2, str(imp))
            rows = S.archive_get_state().get("rows", [])
            check("导入第一行地址", rows[0].get("meter_id") if rows else None, "010203040506")
        finally:
            if os.path.exists(path):
                os.remove(path)

        # 添加任务（南网）：自动初始化 → 400ms 后添加任务 + 启动任务
        S.archive_set_copy_items(enabled=["645_total_active"])
        S.archive_select_rows(all_rows=True, checked=True)
        before = len(win.fake_serial.sent)
        act = S.archive_action("add_task")
        check_true("archive_action add_task 启动", act.get("ok") and act.get("busy") is True,
                   str(act))
        QTest.qWait(520)
        APP.processEvents()
        new_frames = win.fake_serial.sent[before:]
        check_true("添加任务前初始化任务帧（E8 02 01 03）",
                   any("030102E8" in x for x in new_frames), str(new_frames[:3]))
        adds = [x for x in new_frames if "010202E8" in x]
        check("发出 2 个添加任务帧（2 块表 × 2 轮队列先发首帧）", len(adds), 1)
        check_true("首个添加任务后自动启动任务（E8 02 02 08）",
                   any("080202E8" in x for x in new_frames), str(new_frames[-3:]))
        check_true("运行态 busy=True",
                   S.archive_get_state(include_rows=False).get("busy") is True)
        stop = S.archive_action("stop_copy")
        check_true("stop_copy 停止任务", stop.get("ok") and stop.get("busy") is False,
                   str(stop))
        check_true("停止后下发删除任务（E8 02 02 02）",
                   any("020202E8" in x for x in win.fake_serial.sent), str(win.fake_serial.sent[-3:]))
        idle = S.archive_wait_idle(timeout_ms=1000, poll_ms=50)
        check_true("archive_wait_idle 立即空闲",
                   idle.get("ok") and idle.get("idle") is True and idle.get("timed_out") is False,
                   str(idle)[:200])

        log = S.archive_get_log(limit=20)
        check_true("archive_get_log 返回日志",
                   log.get("ok") and any("Agent" in x or "添加任务" in x for x in log.get("lines", [])),
                   str(log)[:300])

        # 错误分支
        err = S.archive_action("unknown_xyz")
        check_true("未知动作报错", err.get("ok") is False, str(err))
        err2 = S.archive_action("add_task") if w.protocol_mode == "gdw" else S.archive_action("copy_test")
        check_true("模式不匹配动作报错", err2.get("ok") is False, str(err2))

        # 删除行
        S.archive_action("clear_table")
        d1 = S.archive_delete_meters(all_rows=True)
        check("删除全部行", d1.get("node_count"), 0)
    finally:
        cleanup_env(win, bridge)


def test_main_window_wiring():
    print("== [4] MainWindow 真实接线 ==")
    from unittest.mock import patch
    import _config_sandbox

    app = QApplication.instance() or QApplication([])
    with _config_sandbox.sandbox():
        with patch("serial_worker.SerialWorker.list_ports", return_value=["COM16"]):
            import main_gui

            win = main_gui.MainWindow()
        try:
            bridge = getattr(win, "_agent_gui_bridge", None)
            check_true("主窗口已安装桌面 GUI 桥",
                       bridge is not None and S.get_gui_backend() is bridge
                       and bridge.parent() is win,
                       str((bridge, S.get_gui_backend())))
            sel = S.gui_select_tab("档案管理")
            check_true("gui_select_tab 懒加载并切到档案管理",
                       sel.get("ok") and win.tab_widget.currentIndex() == win._archive_tab_index
                       and hasattr(win, "archive_tab"),
                       str(sel))
            st = S.archive_get_state(include_rows=False)
            check_true("archive_get_state 走真实主窗口",
                       st.get("ok") and st.get("protocol_mode") == "south", str(st)[:300])
            S.archive_action("clear_table")
            win.archive_tab.serial_worker = FakeSerial()
            win.archive_tab._log("agent wiring test")
            added = S.archive_add_meter("AABBCCDDEEFF")
            check_true("archive_add_meter 写入真实档案表",
                       added.get("ok") and S.archive_get_state().get("node_count") == 1,
                       str(added))
            deleted = S.archive_delete_meters(all_rows=True)
            check("清理测试行", deleted.get("node_count"), 0)
        finally:
            win._tray_exit = True
            win.close()
            app.processEvents()
        check_true("关闭主窗口后卸载 GUI 桥",
                   getattr(win, "_agent_gui_bridge", None) is None
                   and S.get_gui_backend() is None)


def run_all() -> int:
    print("[agent gui/archive tools] 桌面 GUI 自动化 + 档案管理页语义工具")
    test_registration()
    test_generic_gui()
    test_archive_tools()
    test_main_window_wiring()
    print(f"结果: PASS={PASS} FAIL={FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    code = run_all()
    sys.stdout.flush()
    os._exit(code)
