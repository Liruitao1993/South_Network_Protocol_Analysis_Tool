# -*- coding: utf-8 -*-
"""档案管理「查询从节点信息」南网（协议0 / E8 03 03 06 → E8 04 03 06）回归。

跑法：``python test/test_south_archive_node_info.py``（offscreen Qt）。

现场问题：协议0 点「查询从节点信息」后，**应答读回来了但表格一行都不显示**。
根因（两处都在 `archive_widget._handle_south_response`）：
1. 读 `result["用户数据区"]["数据标识"]`，而解析器的键是 **`数据标识(DI)`**
   ⇒ DI 恒为 (0,0,0,0)，应答整帧落空；
2. 即便读对键，`DI3/DI2` 是字典（`{"值": "0xE8"}`）而非 int ⇒ 元组永远对不上；
   另：原始 payload 是 `AFN+SEQ+DI(4)` 之后的部分，旧代码却从第 0 字节起按 2B 总数解析。

本测试锁住改后口径：
- A1 真实帧自证：解析器给出的 DI 原始值 / 总数 / 本次数量 / 节点地址；
- A2 点查询 → 发 `E8 03 03 06`（起始 0 / 数量 20）→ 应答 2 条显示出来；
- A3 按响应总数翻页（南网起始从 0：0/20 → 2/1）→ 取全 3 条收尾；
- A4 设备主动上报（非本按钮触发）也直接刷新表格；
- A5 「查询从节点数量」应答（E8 00/04 03 05）显示数量；
- A6 未知 DI 只打通用日志，不抛异常。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import _config_sandbox

    SANDBOX = _config_sandbox.install()
except Exception:                                   # pragma: no cover
    SANDBOX = None

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import archive_widget as A  # noqa: E402
import protocol_parser as PP  # noqa: E402

FAILED = []
CHECKS = [0]

DI_QUERY = (0xE8, 0x03, 0x03, 0x06)
DI_REPLY = (0xE8, 0x04, 0x03, 0x06)


def section(title):
    print(f"\n-- {title} " + "-" * max(0, 62 - len(title)))


def check(name, got, want):
    CHECKS[0] += 1
    if got == want:
        print(f"  [OK] {name}")
        return True
    FAILED.append(f"{name}\n    got  = {got!r}\n    want = {want!r}")
    print(f"  [NG] {name}  -> {got!r}")
    return False


def check_true(name, cond, detail=""):
    CHECKS[0] += 1
    if cond:
        print(f"  [OK] {name}")
        return True
    FAILED.append(f"{name}\n    detail = {detail!r}")
    print(f"  [NG] {name}  detail={detail!r}")
    return False


class FakeSerial(QObject):
    """假串口线程：只记录发出的 hex（archive_widget 会连三个信号）。"""

    frame_received = Signal(bytes)
    log_message = Signal(str)
    connection_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.sent = []

    def send_hex_string(self, hex_str):
        self.sent.append(str(hex_str))


def make_widget():
    app = QApplication.instance() or QApplication([])
    w = A.ArchiveWidget()
    fake = FakeSerial()
    w.set_serial_worker(fake)
    w.set_protocol_mode("south")
    app.processEvents()
    return app, w, fake


def south_frame(di, payload, afn=0x04, seq=0x01, ctrl=0x4B):
    """手搓南网帧：68 + L(2B,=整帧长) + C + [AFN,SEQ,DI(4,线上低字节在前)] + data + CS + 16。"""
    user = bytes([afn, seq]) + bytes([di[3], di[2], di[1], di[0]]) + bytes(payload)
    body = bytes([ctrl]) + user
    length = len(body) + 5
    head = bytes([0x68, length & 0xFF, (length >> 8) & 0xFF])
    return head + body + bytes([sum(body) & 0xFF, 0x16])


def reply_payload(addresses, total=None, count=None):
    """E8 04 03 06 数据域：总数量(2B LE) + 本次数量(1B) + n×地址(6B, 线上低字节在前)。"""
    if total is None:
        total = len(addresses)
    if count is None:
        count = len(addresses)
    data = int(total).to_bytes(2, "little") + bytes([int(count) & 0xFF])
    for addr in addresses:
        data += bytes.fromhex(str(addr).zfill(12))[::-1]
    return data


def sent_requests(fake):
    """已发帧 → [(起始序号, 数量), ...]（用解析器读回，不手数偏移）。"""
    parser = PP.ProtocolFrameParser()
    out = []
    for hex_str in fake.sent:
        result = parser.parse(bytes.fromhex(hex_str.replace(" ", "")))
        content = result.get("用户数据区", {}).get("数据标识内容") or {}
        start = A.ArchiveWidget._south_int(content.get("从节点起始序号"))
        count = A.ArchiveWidget._south_int(content.get("从节点数量"))
        out.append((start, count))
    return out


# ══════════════════════════════════════════════════════════════════════
def test_parser_golden():
    section("A1 真实帧自证（解析器 = 单一来源）")
    addr1, addr2 = "000000000101", "000000000202"
    frame = south_frame(DI_REPLY, reply_payload([addr1, addr2], total=3, count=2))
    result = PP.ProtocolFrameParser().parse(frame)
    check("校验和通过", result["校验和"]["校验结果"], "通过")
    di = result["用户数据区"]["数据标识(DI)"]
    check("DI 原始值（线上低字节在前）", di["原始值"], "060304E8")
    content = result["用户数据区"]["数据标识内容"]
    check("从节点总数量", content["从节点总数量"]["十进制"], 3)
    check("本次应答的从节点数量", content["本次应答的从节点数量"]["十进制"], 2)
    nodes = content["从节点列表"]
    check("节点条数", len(nodes), 2)
    check("节点1地址（解析值=书写序）", nodes[0]["从节点地址"]["解析值"], addr1)
    check("_south_di_key 从解析器输出反推", A.ArchiveWidget._south_di_key(di), DI_REPLY)
    check("空 DI → 全 0", A.ArchiveWidget._south_di_key({}), (0, 0, 0, 0))


def test_query_display_and_paging():
    section("A2/A3 点查询 → 显示 → 按总数翻页取全")
    app, w, fake = make_widget()
    addr1, addr2, addr3 = "000000000101", "000000000202", "000000000303"
    try:
        w._on_query_node_info()
        app.processEvents()
        check("第 1 页请求：南网起始从 0、数量 20", sent_requests(fake), [(0, 20)])
        check("清表后 0 行", w.table.rowCount(), 0)

        w._on_frame_received(south_frame(DI_REPLY, reply_payload([addr1, addr2],
                                                                  total=3, count=2)))
        app.processEvents()
        check("应答 2 条显示出来", w.table.rowCount(), 2)
        check("第 1 行地址", w.table.item(0, 2).text(), addr1)
        check("第 2 行地址", w.table.item(1, 2).text(), addr2)
        check("状态栏进度", w.status_label.text(), "从节点信息 2/3")
        check("自动发起第 2 页：起始 2、数量 1", sent_requests(fake)[-1], (2, 1))

        w._on_frame_received(south_frame(DI_REPLY, reply_payload([addr3],
                                                                  total=3, count=1)))
        app.processEvents()
        check("取全后 3 行", w.table.rowCount(), 3)
        check("第 3 行地址", w.table.item(2, 2).text(), addr3)
        check("收尾状态栏", w.status_label.text(), "从节点信息 3/3")
        check_true("收尾日志写「已取全 3」",
                   any("已取全 3" in line for line in
                       w.serial_log.toPlainText().splitlines()),
                   w.serial_log.toPlainText()[-200:])
        check("_node_data 同步 3 条", len(w._node_data), 3)
    finally:
        w.close()
        w.deleteLater()
        app.processEvents()


def test_unsolicited_report():
    section("A4 非本按钮触发的上报：直接刷新表格")
    app, w, _fake = make_widget()
    addrs = ["000000000101", "000000000202"]
    try:
        w._on_frame_received(south_frame(DI_REPLY, reply_payload(addrs)))
        app.processEvents()
        check("直接铺 2 行", w.table.rowCount(), 2)
        check("第 1 行地址", w.table.item(0, 2).text(), addrs[0])
        check_true("日志标明非翻页查询",
                   any("非翻页查询" in line for line in
                       w.serial_log.toPlainText().splitlines()))
    finally:
        w.close()
        w.deleteLater()
        app.processEvents()


def test_node_count_reply():
    section("A5 查询从节点数量应答")
    app, w, _fake = make_widget()
    try:
        w._on_frame_received(south_frame((0xE8, 0x00, 0x03, 0x05), b"\x0A\x00"))
        app.processEvents()
        check("状态栏显示数量", w.status_label.text(), "从节点总数量: 10")
        check_true("日志有数量",
                   any("从节点总数量: 10" in line for line in
                       w.serial_log.toPlainText().splitlines()))
    finally:
        w.close()
        w.deleteLater()
        app.processEvents()


def test_unknown_di_no_crash():
    section("A6 未知 DI：只打通用日志")
    app, w, _fake = make_widget()
    try:
        before = w.table.rowCount()
        w._on_frame_received(south_frame((0xE8, 0x04, 0x03, 0x04), b"\x00\x00"))
        app.processEvents()
        check("未知 DI 不新增表格行", w.table.rowCount(), before)
        check_true("通用日志含 DI",
                   any("收到上行帧 DI=E8 04 03 04" in line for line in
                       w.serial_log.toPlainText().splitlines()),
                   w.serial_log.toPlainText()[-200:])
    finally:
        w.close()
        w.deleteLater()
        app.processEvents()


def run_all():
    test_parser_golden()
    test_query_display_and_paging()
    test_unsolicited_report()
    test_node_count_reply()
    test_unknown_di_no_crash()
    print(f"\n结果: PASS={CHECKS[0] - len(FAILED)} FAIL={len(FAILED)}")
    if FAILED:
        print("\n失败项:")
        for f in FAILED:
            print(" -", f)
        return 1
    return 0


if __name__ == "__main__":
    CODE = run_all()
    sys.stdout.flush()
    os._exit(CODE)
