# -*- coding: utf-8 -*-
"""协议0（南网）档案管理 —— 从节点版本 / 详细版本查询走「添加任务」机制。

用户口径：南网与国网都用**信息条目**实现版本读取、数据内容做法一致；南网下端到从节点
的载体是 `E8 02 02 01 添加任务`（地址域=从节点，报文内容=与国网 13H F1 相同的内层 645 帧），
结果由 `E8 05 05 01 上报任务数据` 回来（内层 645 应答），集中器回 `E8 01 00 01` 确认。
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
from PySide6.QtCore import Signal, QObject  # noqa: E402

import archive_widget as A  # noqa: E402
import archive_copy_items as C  # noqa: E402
from dlt645_sim import lme_query as LQ  # noqa: E402
from protocol_parser import ProtocolFrameParser  # noqa: E402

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


class FakeSignal:
    def __init__(self):
        self._cbs: List = []

    def connect(self, cb, *args, **kwargs):
        self._cbs.append(cb)

    def emit(self, *args):
        for cb in list(self._cbs):
            cb(*args)


class FakeSerial(QObject):
    """最小串口替身：只实现 ArchiveWidget 用到的信号与方法。"""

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
    """模态警告在 offscreen 下会阻塞（变异反证时尤其明显）—— 测试里只记录不弹。"""
    A.QMessageBox.warning = staticmethod(lambda *a, **k: None)
    A.QMessageBox.information = staticmethod(lambda *a, **k: None)


def make_widget(mode: str = "south"):
    global APP
    APP = QApplication.instance() or QApplication([])
    _silence_dialogs()
    w = A.ArchiveWidget()
    fake = FakeSerial()
    w.set_serial_worker(fake)
    w.set_protocol_mode(mode)
    APP.processEvents()
    return w, fake


def add_nodes(w, addrs: List[str]) -> None:
    for addr in addrs:
        w._add_meter_to_table({"meter_id": addr, "module_id": "", "comm_type": "电力载波",
                               "protocol": "-", "phase": "-", "meter_type": "电能表",
                               "status": "在线"}, save=False)
    w._save_archive()
    APP.processEvents()


def check_rows(w) -> None:
    from PySide6.QtCore import Qt
    for row in range(w.table.rowCount()):
        item = w.table.item(row, 0)
        if item is not None:
            item.setCheckState(Qt.CheckState.Checked)


def send_version_query(w, mode: str) -> str:
    """点按钮 → 返回第一帧发送的 HEX。"""
    check_rows(w)
    if mode == "simple":
        w._on_query_node_version()
    else:
        w._on_query_node_version_detail()
    APP.processEvents()
    return w.serial_worker.sent[-1] if w.serial_worker.sent else ""


def find_task_id(w, addr: str) -> int:
    return w._south_task_ids.get(addr, 0)


def build_645_reply(addr: str, di_order: Tuple[int, int, int, int], payload: bytes) -> bytes:
    """645 应答帧（数据域整体 +0x33）：68 地址6(低字节在前) 68 91 L data CS 16。"""
    di_wire = bytes([di_order[3], di_order[2], di_order[1], di_order[0]])
    data = bytes(di_wire) + bytes(payload)
    scrambled = bytes((b + 0x33) & 0xFF for b in data)
    addr_bytes = bytes.fromhex(addr.zfill(12))[::-1]
    body = bytes([0x91, len(scrambled) & 0xFF]) + scrambled
    frame = bytes([0x68]) + addr_bytes + bytes([0x68]) + body
    return frame + bytes([sum(frame) & 0xFF, 0x16])


def build_south_uplink(w, di_order, content: bytes, addr: str) -> bytes:
    """南网上行帧（地址域=从节点，DIR=1 从动站）。"""
    src = bytes.fromhex(addr.zfill(12))
    dst = bytes.fromhex(addr.zfill(12))
    return w.generator._build_frame(
        di_order[0], di_order[1], di_order[2], di_order[3],
        src_addr=src, dst_addr=dst, data=content, dir_flag=1, prm=0, add_flag=1)


def test_simple_task_and_report():
    w, fake = make_widget()
    add_nodes(w, [ADDR_A, ADDR_B])
    sent = send_version_query(w, "simple")
    check_true("点「查询从节点版本」发出添加任务帧", sent != "", sent)
    check_true("帧含 DI E8 02 02 01（线上 DI0 在前）", "010202E8" in sent, sent[:60])
    check_true("地址域=从节点地址（低字节在前）", bytes.fromhex(ADDR_A)[::-1].hex().upper()[:8] in sent, sent[:80])
    inner = LQ.build_single_sta_query(ADDR_A)
    check_true("报文内容=内层 LME 4.2 查询帧", inner.hex().upper() in sent, inner.hex().upper())
    parsed = ProtocolFrameParser().parse(bytes.fromhex(sent))
    ud = parsed.get("用户数据区", {})
    check_true("解析器能回读该帧（DI 命中）", bool(ud.get("数据标识(DI)")), list(ud)[:5])
    task_a = find_task_id(w, ADDR_A)
    check_true("已分配任务ID（0x1000 起）", 0x1000 <= task_a <= 0xEFFF, task_a)

    # 上报任务数据：任务ID + 长度 + 内层 4.2 应答（厂商/芯片/日期/版本）
    payload42 = bytes([0x48, 0x4C, 0x43, 0x48, 0x26, 0x12, 0x15, 0x00, 0x01])
    inner_reply = build_645_reply(ADDR_A, (0x04, 0xFF, 0xAA, 0xF9), payload42)
    content = bytes([task_a & 0xFF, (task_a >> 8) & 0xFF, len(inner_reply) & 0xFF]) + inner_reply
    report = build_south_uplink(w, (0xE8, 0x05, 0x05, 0x01), content, ADDR_A)
    w._on_frame_received(report)
    APP.processEvents()
    col6 = w.table.item(0, 6).text() if w.table.item(0, 6) else ""
    check_true("「版本信息」列写出厂商/版本", "厂商:" in col6 and "版本:" in col6, col6)
    check_true("上报后回了确认帧（E8 01 00 01）",
              any("010001E8" in x for x in fake.sent), fake.sent[-2:])
    check_true("队列推进到下一节点（自动发第 2 帧）",
              len(fake.sent) >= 3 and find_task_id(w, ADDR_B) > 0, fake.sent[-1][:40])
    w.close()
    w.deleteLater()
    APP.processEvents()


def test_detail_task_and_report():
    w, fake = make_widget()
    add_nodes(w, [ADDR_A])
    sent = send_version_query(w, "detail")
    inner = C.build_module_version_frame(ADDR_A)
    check_true("详细版本内层报文=FF00DD01（与国网 13H F1 同一份，数据域已 +0x33）",
              inner.hex().upper() in sent and "34103332" in sent,
              sent[:70])
    task_id = find_task_id(w, ADDR_A)
    # 内层 4.6 应答：DI + 条目信息(0) + M(1) + 1 条 TLV（class0/id1/ASCII/2 字节）
    header = bytes([0x01, 0x12])  # raw = id1|class0<<6|coding1<<9|len2<<11 = 0x1201
    payload46 = bytes([0x00, 0x01]) + header + b"LH"
    inner_reply = build_645_reply(ADDR_A, (0xFF, 0x00, 0xDD, 0x01), payload46)
    content = bytes([task_id & 0xFF, (task_id >> 8) & 0xFF, len(inner_reply) & 0xFF]) + inner_reply
    w._on_frame_received(build_south_uplink(w, (0xE8, 0x05, 0x05, 0x01), content, ADDR_A))
    APP.processEvents()
    item = w.table.item(0, 7)
    col7 = item.text() if item else ""
    check_true("「详细版本」列写出信息条目内容", bool(col7) and ("厂商" in col7 or "版本" in col7), col7)
    check_true("详细版本支持 tooltip 逐条明细",
              bool(item and item.toolTip()), item.toolTip()[:60] if item else "")
    w.close()
    w.deleteLater()
    APP.processEvents()


def test_denial_retries():
    w, fake = make_widget()
    add_nodes(w, [ADDR_A])
    send_version_query(w, "simple")
    sent_count = len(fake.sent)
    denial = build_south_uplink(w, (0xE8, 0x01, 0x00, 0x02), bytes([11]), ADDR_A)
    w._on_frame_received(denial)
    APP.processEvents()
    check_true("否认（从节点不应答）后重发同一节点",
              len(fake.sent) > sent_count, len(fake.sent))
    logs = w.serial_log.toPlainText()
    check_true("日志点名否认原因", "否认" in logs and "从节点不应答" in logs,
               f"len={len(logs)} {logs[-300:]!r}")
    w.close()
    w.deleteLater()
    APP.processEvents()


def run_all() -> int:
    print("[south version] 协议0 从节点版本/详细版本（添加任务机制）")
    test_simple_task_and_report()
    test_detail_task_and_report()
    test_denial_retries()
    print(f"结果: PASS={PASS} FAIL={FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    code = run_all()
    sys.stdout.flush()
    os._exit(code)
