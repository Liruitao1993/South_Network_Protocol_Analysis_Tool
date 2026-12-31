# -*- coding: utf-8 -*-
"""协议0（南网）档案管理页按协议切换抄读按钮与抄读方式。

用户口径：协议0（南网）用「添加任务（E8 02 02 01）→ 初始化任务（E8 02 01 03）→
启动任务（E8 02 02 08）→ 暂停任务（E8 02 02 09）」的流程抄表，不应出现国网专属的
「点抄测试 / 并发抄表」；协议7（国网）保持点抄测试 / 并发抄表，任务操作组隐藏。

锁住的口径：
- S1 协议0：点抄测试/并发抄表隐藏；任务操作组可见；添加任务按钮存在；提示文案为南网流程。
- S2 协议7：点抄测试/并发抄表可见；任务操作组/添加任务按钮隐藏；提示文案为国网流程。
- S3 南网「添加任务」：发出的帧含 DI E8 02 02 01，内层 645 为勾选数据项的读数据帧；
  上报任务数据（E8 05 05 01）回确认、判成功、写结果/内容列并收尾。
- S4 南网「初始化任务 / 启动任务 / 暂停任务」发送对应 DI 帧。
- S5 超时推进队列；切协议时运行中的抄读安全停止；隐藏按钮的槽函数在错误协议下不发帧。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _path_setup  # noqa: E402,F401
import _config_sandbox  # noqa: E402,F401

_config_sandbox.install()

from typing import List, Tuple  # noqa: E402

from PySide6.QtWidgets import QApplication  # noqa: E402
from PySide6.QtCore import Signal, QObject, Qt  # noqa: E402

import archive_widget as A  # noqa: E402
import archive_copy_items as C  # noqa: E402

PASS = 0
FAIL = 0
APP = None

ADDR_A = "001020108633"
ADDR_B = "000000000021"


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
    """最小串口替身：只记录发出的 hex。"""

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


def _silence_dialogs() -> None:
    A.QMessageBox.warning = staticmethod(lambda *a, **k: None)
    A.QMessageBox.information = staticmethod(lambda *a, **k: None)


def items_with(*keys):
    """按 key 取内置项并只勾选这些。"""
    out = []
    for raw in C.BUILTIN_ITEMS:
        it = C.normalize_item(dict(raw))
        it["enabled"] = "1" if it["key"] in keys else "0"
        out.append(it)
    return out


def make_widget(mode: str = "south"):
    global APP
    APP = QApplication.instance() or QApplication([])
    _silence_dialogs()
    w = A.ArchiveWidget()
    fake = FakeSerial()
    w.set_serial_worker(fake)
    w.set_protocol_mode(mode)
    w._copy_items = items_with("645_total_active")
    APP.processEvents()
    return w, fake


def add_nodes(w, addrs: List[str], proto: str = "DL/T645-2007") -> None:
    w._clear_table()          # 档案文件跨用例共享，先清表隔离
    for addr in addrs:
        w._add_meter_to_table({"meter_id": addr, "module_id": "", "comm_type": "电力载波",
                               "protocol": proto, "phase": "-", "meter_type": "电能表",
                               "status": "在线"}, save=False)
    w._save_archive()
    APP.processEvents()


def check_rows(w, rows=None) -> None:
    if rows is None:
        rows = range(w.table.rowCount())
    for row in rows:
        item = w.table.item(row, 0)
        if item is not None:
            item.setCheckState(Qt.CheckState.Checked)


def cell(w, row, col):
    item = w.table.item(row, col)
    return item.text() if item else ""


def build_south_uplink(w, di_order, content: bytes, addr: str) -> bytes:
    src = bytes.fromhex(addr.zfill(12))
    dst = bytes.fromhex(addr.zfill(12))
    return w.generator._build_frame(
        di_order[0], di_order[1], di_order[2], di_order[3],
        src_addr=src, dst_addr=dst, data=content, dir_flag=1, prm=0, add_flag=1)


def build_645_read_reply(addr: str, di_order: Tuple[int, int, int, int],
                         payload: bytes, ctrl: int = 0x91) -> bytes:
    """645 读数据应答帧（数据域整体 +0x33）：DI + 数据值。"""
    di_wire = bytes([di_order[3], di_order[2], di_order[1], di_order[0]])
    raw = bytes(di_wire) + bytes(payload)
    scrambled = bytes((b + 0x33) & 0xFF for b in raw)
    addr_bytes = bytes.fromhex(addr.zfill(12))[::-1]
    body = bytes([ctrl, len(scrambled) & 0xFF]) + scrambled
    frame = bytes([0x68]) + addr_bytes + bytes([0x68]) + body
    return frame + bytes([sum(frame) & 0xFF, 0x16])


def report_task_data(w, task_id: int, inner: bytes, addr: str) -> None:
    content = bytes([task_id & 0xFF, (task_id >> 8) & 0xFF,
                     len(inner) & 0xFF]) + inner
    w._on_frame_received(build_south_uplink(w, (0xE8, 0x05, 0x05, 0x01), content, addr))
    APP.processEvents()


def add_task_frames(sent: List[str]) -> List[str]:
    return [x for x in sent if "010202E8" in x]


def start_copy(w) -> None:
    """点击添加任务并直接跳过「初始化任务」后的 400ms 等待（测试里不等真定时器）。"""
    w._on_add_task()
    APP.processEvents()
    w._begin_south_copy_after_init()
    APP.processEvents()


# ══════════════════════════════════════════════════════════════════════
def test_visibility_south_vs_gdw():
    w, fake = make_widget("south")
    APP.processEvents()
    check("协议0：点抄测试隐藏", w.copy_test_btn.isHidden(), True)
    check("协议0：并发抄表隐藏", w.concurrent_copy_btn.isHidden(), True)
    check("协议0：点抄测试不可见", w.copy_test_btn.isVisibleTo(w), False)
    check("协议0：并发抄表不可见", w.concurrent_copy_btn.isVisibleTo(w), False)
    check("协议0：任务操作组可见", w.task_group.isHidden(), False)
    check("协议0：任务操作组 isVisibleTo", w.task_group.isVisibleTo(w), True)
    check_true("协议0：添加任务按钮存在且可见",
               hasattr(w, "add_task_btn") and not w.add_task_btn.isHidden()
               and w.add_task_btn.isVisibleTo(w), getattr(w, "add_task_btn", None))
    check("协议0：抄读数据项按钮仍可见", w.copy_items_btn.isVisibleTo(w), True)
    check("协议0：抄读配置组可见（轮次/超时/成功率）",
          w.copy_config_group.isVisibleTo(w), True)
    hint = w.protocol_hint_label.text()
    check_true("协议0：提示文案为南网流程",
               "添加任务" in hint and "初始化任务" in hint and "启动任务" in hint, hint)

    w.set_protocol_mode("gdw")
    APP.processEvents()
    check("协议7：点抄测试可见", not w.copy_test_btn.isHidden()
          and w.copy_test_btn.isVisibleTo(w), True)
    check("协议7：并发抄表可见", not w.concurrent_copy_btn.isHidden()
          and w.concurrent_copy_btn.isVisibleTo(w), True)
    check("协议7：任务操作组隐藏", w.task_group.isHidden(), True)
    check("协议7：添加任务按钮不可见", w.add_task_btn.isVisibleTo(w), False)
    hint = w.protocol_hint_label.text()
    check_true("协议7：提示文案为国网流程",
               "点抄测试" in hint and "并发抄表" in hint, hint)

    # 切回南网恢复
    w.set_protocol_mode("south")
    APP.processEvents()
    check("切回协议0：点抄测试隐藏", w.copy_test_btn.isHidden(), True)
    check("切回协议0：添加任务可见", w.add_task_btn.isVisibleTo(w), True)
    w.close()
    w.deleteLater()
    APP.processEvents()


def test_south_add_task_and_report():
    w, fake = make_widget("south")
    add_nodes(w, [ADDR_A])
    w.copy_count_input.setText("1")
    check_rows(w)
    w._on_add_task()
    APP.processEvents()
    check_true("添加任务前先发初始化任务（清空模块旧任务）",
               any("030102E8" in x for x in fake.sent), fake.sent)
    w._begin_south_copy_after_init()
    APP.processEvents()

    adds = add_task_frames(fake.sent)
    sent = adds[-1] if adds else ""
    check_true("添加任务发出帧", sent != "", fake.sent)
    check_true("首个添加任务后自动下发启动任务",
               any("080202E8" in x for x in fake.sent), fake.sent)
    check_true("帧含 DI E8 02 02 01（线上 DI0 在前）", "010202E8" in sent, sent[:80])
    inner = C.build_645_read(ADDR_A, "00010000")
    check_true("内层 645 读正向有功总电能（DI=00010000）",
               inner.hex().upper() in sent, f"inner={inner.hex().upper()} frame={sent[:160]}")
    check_true("地址域=从节点地址（低字节在前）",
               bytes.fromhex(ADDR_A)[::-1].hex().upper()[:8] in sent, sent[:80])
    check("运行中 _is_copy_testing", w._is_copy_testing, True)
    check("停止按钮可用", w.stop_copy_btn.isEnabled(), True)

    task_ids = list(w._south_copy_tasks.keys())
    check("已分配抄读任务ID", len(task_ids), 1)
    task_id = task_ids[0]
    check_true("任务ID 在 0x1000~0xEFFF", 0x1000 <= task_id <= 0xEFFF, task_id)

    # 上报任务数据：任务ID + 长度 + 内层 645 应答（正向有功总电能 4 字节）
    inner_reply = build_645_read_reply(ADDR_A, (0x00, 0x01, 0x00, 0x00),
                                       bytes([0x12, 0x34, 0x56, 0x78]))
    report_task_data(w, task_id, inner_reply, ADDR_A)

    check_true("上报后回了确认帧（E8 01 00 01）",
               any("010001E8" in x for x in fake.sent), fake.sent[-2:])
    check("单表单轮完成：_is_copy_testing 收尾为 False", w._is_copy_testing, False)
    check("完成后停止按钮 disabled", w.stop_copy_btn.isEnabled(), False)
    stats = w._copy_test_stats.get(ADDR_A, {})
    check("统计 sent=1 success=1", (stats.get("sent"), stats.get("success")), (1, 1))
    check("抄读结果列", cell(w, 0, 8), "抄读1次 成功1次 (100%)")
    check_true("抄读内容列已解析", cell(w, 0, 11) != "", cell(w, 0, 11))
    check("任务队列已清空", w._south_copy_tasks, {})
    w.close()
    w.deleteLater()
    APP.processEvents()


def test_south_task_buttons_frames():
    w, fake = make_widget("south")
    add_nodes(w, [ADDR_A])
    w._on_init_task()
    w._on_start_task()
    w._on_pause_task()
    APP.processEvents()
    check_true("初始化任务含 DI E8 02 01 03（线上 03 01 02 E8）",
               len(fake.sent) >= 1 and "030102E8" in fake.sent[-3], fake.sent[-3:])
    check_true("启动任务含 DI E8 02 02 08（线上 08 02 02 E8）",
               len(fake.sent) >= 2 and "080202E8" in fake.sent[-2], fake.sent[-3:])
    check_true("暂停任务含 DI E8 02 02 09（线上 09 02 02 E8）",
               len(fake.sent) >= 3 and "090202E8" in fake.sent[-1], fake.sent[-3:])

    # 错误协议下槽函数不发帧
    w.set_protocol_mode("gdw")
    APP.processEvents()
    before = len(fake.sent)
    w._on_add_task()
    w._on_init_task()
    w._on_start_task()
    w._on_pause_task()
    APP.processEvents()
    check("协议7 下调用南网任务槽不发帧", len(fake.sent), before)

    # 协议0 下调用国网点抄/并发槽不发帧
    w.set_protocol_mode("south")
    add_nodes(w, [ADDR_A])
    check_rows(w)
    before = len(fake.sent)
    w._on_copy_test()
    w._on_concurrent_copy()
    APP.processEvents()
    check("协议0 下调用国网点抄/并发槽不发帧", len(fake.sent), before)
    w.close()
    w.deleteLater()
    APP.processEvents()


def test_south_timeout_and_stop_on_switch():
    w, fake = make_widget("south")
    add_nodes(w, [ADDR_A])
    w.copy_count_input.setText("2")
    check_rows(w)
    start_copy(w)
    check("2 轮发送第 1 个添加任务帧", len(add_task_frames(fake.sent)), 1)
    w._on_copy_test_timeout()
    APP.processEvents()
    check("首轮超时后推进到第 2 轮（发出第 2 个添加任务帧）",
          len(add_task_frames(fake.sent)), 2)
    check_true("超时任务下发删除任务（E8 02 02 02，不留在模块占队列）",
               any("020202E8" in x for x in fake.sent), fake.sent[-3:])
    check("第 2 轮统计 sent=2", w._copy_test_stats[ADDR_A]["sent"], 2)

    # 切协议：运行中的抄读安全停止，旧协议任务不再发帧
    w.set_protocol_mode("gdw")
    APP.processEvents()
    check("切到协议7 后 _is_copy_testing=False", w._is_copy_testing, False)
    check("切协议后停止按钮 disabled", w.stop_copy_btn.isEnabled(), False)
    check("切协议后南网抄读任务表清空", w._south_copy_tasks, {})
    check_true("切协议后无行停留在「抄读中...」",
               all(cell(w, r, 8) != "抄读中..." for r in range(w.table.rowCount())),
               [cell(w, r, 8) for r in range(w.table.rowCount())])
    check("切到协议7 后队列空", w._copy_test_queue, [])
    check("切到协议7 后点抄可见", w.copy_test_btn.isVisibleTo(w), True)
    w.close()
    w.deleteLater()
    APP.processEvents()


def test_south_denial_advances():
    w, fake = make_widget("south")
    add_nodes(w, [ADDR_A])
    w.copy_count_input.setText("2")
    check_rows(w)
    start_copy(w)
    check("开始只发 1 个添加任务帧", len(add_task_frames(fake.sent)), 1)
    denial = build_south_uplink(w, (0xE8, 0x01, 0x00, 0x02), bytes([11]), ADDR_A)
    w._on_frame_received(denial)
    APP.processEvents()
    check("否认后按失败推进到下一轮（发出第 2 个添加任务帧）",
          len(add_task_frames(fake.sent)), 2)
    check_true("日志点名否认原因", "从节点不应答" in w.serial_log.toPlainText(),
               w.serial_log.toPlainText()[-200:])
    w.close()
    w.deleteLater()
    APP.processEvents()


def test_layout_hint_does_not_squeeze_buttons():
    w, _fake = make_widget("south")
    w.resize(1890, 760)
    w.show()
    APP.processEvents()
    btns = [
        w.add_node_btn, w.del_node_btn, w.init_archive_btn,
        w.export_archive_btn, w.import_archive_btn,
        w.query_count_btn, w.query_info_btn, w.query_version_btn,
        w.query_version_detail_btn, w.copy_items_btn, w.stop_copy_btn,
        w.clear_records_btn, w.add_task_btn, w.init_task_btn,
        w.start_task_btn, w.pause_task_btn,
    ]
    squeezed = [(b.text(), b.width(), b.sizeHint().width())
                for b in btns if b.width() < b.sizeHint().width()]
    check_true("提示文案单独一行：按钮不再被挤截断", not squeezed, squeezed)
    check("提示文案允许换行", w.protocol_hint_label.wordWrap(), True)
    check_true("页面最小宽度可在 1920 屏完整显示（不再被提示文案撑宽）",
               w.minimumSizeHint().width() < 1900, w.minimumSizeHint().width())
    hint = w.protocol_hint_label.text()
    check_true("南网提示顺序为 初始化任务 → 添加任务 → 启动任务",
               hint.find("初始化任务") < hint.find("添加任务") < hint.find("启动任务"), hint)
    w.close()
    w.deleteLater()
    APP.processEvents()


def test_south_late_report_and_stale_ack():
    w, fake = make_widget("south")
    add_nodes(w, [ADDR_A])
    w.copy_count_input.setText("1")
    w.copy_timeout_input.setText("3000")
    check_rows(w)
    start_copy(w)
    task_id = next(iter(w._south_copy_tasks))
    check("本地安全超时晚于模块超时（3s + 1.5s）",
          w._copy_test_timer.interval(), 4500)

    inner_reply = build_645_read_reply(ADDR_A, (0x00, 0x01, 0x00, 0x00),
                                       bytes([0x12, 0x34, 0x56, 0x78]))
    # 历史遗留/已超时任务的上报：必须回确认，且不能打断当前任务
    before = len(fake.sent)
    report_task_data(w, task_id + 100, inner_reply, ADDR_A)
    check_true("未知/已超时任务上报也回确认（E8 01 00 01）",
               any("010001E8" in x for x in fake.sent[before:]), fake.sent[before:])
    check("未知任务上报不打断当前抄读", w._is_copy_testing, True)
    check_true("日志说明已回确认",
               "已回确认" in w.serial_log.toPlainText(),
               w.serial_log.toPlainText()[-200:])

    # 超时边界后才到的当前任务上报，仍能判成功并收尾
    report_task_data(w, task_id, inner_reply, ADDR_A)
    stats = w._copy_test_stats.get(ADDR_A, {})
    check("边界迟到上报判成功", (stats.get("sent"), stats.get("success")), (1, 1))
    check("迟到上报后完成收尾", w._is_copy_testing, False)
    w.close()
    w.deleteLater()
    APP.processEvents()


def test_south_init_task_stops_running():
    w, fake = make_widget("south")
    add_nodes(w, [ADDR_A])
    w.copy_count_input.setText("2")
    check_rows(w)
    w._on_add_task()
    APP.processEvents()
    check("初始化前运行中", w._is_copy_testing, True)
    w._on_init_task()
    APP.processEvents()
    w._begin_south_copy_after_init()
    APP.processEvents()
    check("初始化任务后停止本地抄读", w._is_copy_testing, False)
    check_true("初始化任务帧已发出", "030102E8" in fake.sent[-1], fake.sent[-1])
    check("初始化后不再补发添加任务", len(add_task_frames(fake.sent)), 0)
    w.close()
    w.deleteLater()
    APP.processEvents()


def test_south_multi_round_reports_succeed():
    w, fake = make_widget("south")
    add_nodes(w, [ADDR_A])
    w.copy_count_input.setText("2")
    w.copy_timeout_input.setText("3000")
    check_rows(w)
    start_copy(w)
    inner_reply = build_645_read_reply(ADDR_A, (0x00, 0x01, 0x00, 0x00),
                                       bytes([0x12, 0x34, 0x56, 0x78]))
    ids = []
    for _ in range(2):
        tid = w._south_copy_current_id
        ids.append(tid)
        report_task_data(w, tid, inner_reply, ADDR_A)
    check("多轮：每轮分配不同任务ID", ids[0] != ids[1], True)
    stats = w._copy_test_stats.get(ADDR_A, {})
    check("多轮：2 轮上报均判成功", (stats.get("sent"), stats.get("success")), (2, 2))
    check("多轮：结果列", cell(w, 0, 8), "抄读2次 成功2次 (100%)")
    check("多轮：结束后收尾", w._is_copy_testing, False)
    w.close()
    w.deleteLater()
    APP.processEvents()


def run_all() -> int:
    print("[south archive task copy] 协议0 档案管理按协议切换抄读按钮与添加任务抄读")
    test_visibility_south_vs_gdw()
    test_south_add_task_and_report()
    test_south_task_buttons_frames()
    test_south_timeout_and_stop_on_switch()
    test_south_denial_advances()
    test_layout_hint_does_not_squeeze_buttons()
    test_south_late_report_and_stale_ack()
    test_south_init_task_stops_running()
    test_south_multi_round_reports_succeed()
    print(f"结果: PASS={PASS} FAIL={FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    code = run_all()
    sys.stdout.flush()
    os._exit(code)
