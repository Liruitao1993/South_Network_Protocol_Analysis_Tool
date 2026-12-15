# -*- coding: utf-8 -*-
"""协议0（南网）拓扑页回归：查询帧 / 应答解析 / 绘制 / 失败可见（1.26.40）。

用户报障（2026-12-14）：「选择协议0 → 拓扑信息 → 点拓扑查询和绘制，无法绘制」。

实测根因（都不在绘制本身）：
1. `_handle_south_response` 读的是不存在的 `用户数据区["数据标识"]`（解析器真实键是
   `数据标识(DI)`）⇒ DI 恒为 0 ⇒ 收到应答也整帧丢弃；
2. 拓扑数据起点没跳过「AFN(1)+SEQ(1)+DI(4)」共 6 字节 ⇒ 会把 AFN/SEQ 当「节点总数量」；
3. 组帧/发送异常在 Qt 槽里被静默吞掉（打包无控制台）⇒ 现场表现为「点了没反应」。

本文件锁住：查询用请求 DI、应答按 DI 分派、数据对齐后能解析出节点并真的画到画布、
组网计时取从节点数量、分页继续查询、串口未打开与组帧异常都会**显式提示**。

运行: python test/test_topology_south.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

import _config_sandbox  # noqa: E402

SANDBOX = Path(_config_sandbox.install())

import topology_widget as tp  # noqa: E402

PASS = 0
FAIL = 0

REQ_TOPOLOGY = (0xE8, 0x03, 0x03, 0x65)   # 查询网络拓扑信息（下行）
RESP_TOPOLOGY = (0xE8, 0x04, 0x03, 0x65)  # 返回网络拓扑信息（上行）
RESP_SLAVE_COUNT = (0xE8, 0x00, 0x03, 0x05)


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  OK  {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}  {detail}")


# ----------------------------------------------------------------------
# 组帧工具（与规范一致：68 | L(2) | C | AFN SEQ DI(4, DI0 在前) 数据 | CS | 16）
# ----------------------------------------------------------------------
def south_frame(di, data: bytes, control: int = 0xC0) -> bytes:
    """构造一帧南网报文；CS = (控制域 + 用户数据区) 逐字节累加（取低 8 位）。"""
    ud = bytes([0x03, 0x00]) + bytes([di[3], di[2], di[1], di[0]]) + bytes(data)
    length = len(ud) + 6
    head = bytes([0x68]) + length.to_bytes(2, "little") + bytes([control])
    cs = sum(head[3:] + ud) & 0xFF
    return head + ud + bytes([cs, 0x16])


def node_record(addr6: bytes, tei: int, proxy: int, level: int,
                role: int, channel: int) -> bytes:
    """19 字节节点记录：地址(6) + TEI(2) + 代理TEI(2) + 入网时间(4) + 变更(2) + 离线(2) + 信息(1)。"""
    info = (channel << 7) | ((role & 0x07) << 4) | (level & 0x0F)
    return (addr6 + tei.to_bytes(2, "little") + proxy.to_bytes(2, "little")
            + bytes(4) + bytes(2) + bytes(2) + bytes([info]))


def topology_response(total: int, start: int, records: list[bytes]) -> bytes:
    data = total.to_bytes(2, "little") + start.to_bytes(2, "little") + bytes([len(records)])
    data += b"".join(records)
    return south_frame(RESP_TOPOLOGY, data)


def _widget(app, with_serial=None):
    w = tp.TopologyWidget()
    w.protocol_mode = "south"
    w.resize(900, 600)
    w.show()
    if with_serial is not None:
        w.serial_worker = with_serial
    for _ in range(2):
        app.processEvents()
    return w


class FakeSerial:
    """最小串口替身：记录发送的 hex 串，可控 is_open。"""

    def __init__(self, opened=True):
        self.opened = opened
        self.sent = []

    def is_open(self):
        return self.opened

    def send_hex_string(self, hex_str):
        self.sent.append(hex_str)


# ----------------------------------------------------------------------
# 1. 查询帧：必须用请求 DI，且能被解析器认出来
# ----------------------------------------------------------------------
def test_query_uses_request_di(app):
    fake = FakeSerial(True)
    w = _widget(app, fake)
    w._on_query()
    app.processEvents()
    check("点查询会发送一帧", len(fake.sent) == 1, fake.sent)
    if not fake.sent:
        return
    sent = fake.sent[0]
    # 帧布局：68 L(2) C | AFN SEQ DI(4, DI0 在前) 数据 | CS 16
    # hex 下标：起始符 0-1、长度 2-5、控制域 6-7、AFN 8-9、SEQ 10-11、
    #          DI 12-19（逆序）、数据 20 起
    check("发送的是请求 DI E8 03 03 65（不是应答 DI）",
          sent[12:20] == "650303E8", sent[12:20])
    check("起始序号=0、数量=50", sent[20:26] == "000032", sent[20:26])
    r = w.parser.parse(bytes.fromhex(sent))
    check("查询帧能被解析器解析成功", r.get("解析状态") == "成功",
          r.get("错误信息"))
    check("解析出的 DI 是查询网络拓扑信息",
          (r.get("用户数据区", {}).get("数据标识(DI)") or {}).get("整数值")
          == "0xE8030365")


# ----------------------------------------------------------------------
# 2. 应答解析 + 绘制
# ----------------------------------------------------------------------
def test_response_parsed_and_drawn(app):
    w = _widget(app)
    rec1 = node_record(bytes.fromhex("010203040506"), 1, 1, 0, role=4, channel=0)  # CCO 载波
    rec2 = node_record(bytes.fromhex("111213141516"), 2, 1, 1, role=1, channel=1)  # STA 无线
    frame = topology_response(2, 0, [rec1, rec2])

    r = w.parser.parse(frame)
    check("应答帧校验通过", r.get("解析状态") == "成功", r.get("错误信息"))
    check("DI 提取正确（不再恒为 0）",
          w._south_di_key(r, w._extract_south_user_data(frame)) == (0xE8, 0x04, 0x03, 0x65),
          w._south_di_key(r, w._extract_south_user_data(frame)))

    w._handle_south_response(frame)
    for _ in range(3):
        app.processEvents()
    check("解析出 2 个节点", len(w.nodes) == 2, w.nodes.keys())
    check("真的画到画布（2 个节点图元）", len(w.view._node_items) == 2,
          len(w.view._node_items))
    check("统计栏 CCO/STA 各 1", "CCO: 1" in w.stats_label.text()
          and "STA: 1" in w.stats_label.text(), w.stats_label.text())
    n1 = w.nodes.get(1)
    check("节点1 角色=CCO/层级=0/载波",
          n1 is not None and (n1.role, n1.level, n1.channel) == ("CCO", 0, "载波"),
          (n1.role, n1.level, n1.channel) if n1 else None)
    check("节点1 地址按规范逆序显示", n1 is not None and n1.address == "060504030201",
          n1.address if n1 else None)
    n2 = w.nodes.get(2)
    check("节点2 无线/STA/层级1",
          n2 is not None and (n2.channel, n2.role, n2.level) == ("无线", "STA", 1),
          (n2.channel, n2.role, n2.level) if n2 else None)


def test_other_di_ignored(app):
    w = _widget(app)
    frame = south_frame((0xE8, 0x04, 0x03, 0x64), bytes([0x01]))  # 设备在线状态
    w._handle_south_response(frame)
    app.processEvents()
    check("非拓扑 DI 不产生节点", len(w.nodes) == 0, w.nodes)
    check("画布保持空态提示", len(w.view._node_items) == 0)


def test_slave_count_for_formation(app):
    w = _widget(app)
    w._formation_node_count = None
    w._handle_south_response(south_frame(RESP_SLAVE_COUNT, (7).to_bytes(2, "little")))
    check("从节点数量（2B 小端）写入组网计时", w._formation_node_count == 7,
          w._formation_node_count)


# ----------------------------------------------------------------------
# 3. 分页与失败可见
# ----------------------------------------------------------------------
def test_pagination_requests_next_page(app):
    fake = FakeSerial(True)
    w = _widget(app, fake)
    w._pending_query = True
    w._total_nodes = 0
    # total=3，本次 2 个 ⇒ 应自动再查 start=2
    rec1 = node_record(bytes.fromhex("010101010101"), 1, 1, 0, role=4, channel=0)
    rec2 = node_record(bytes.fromhex("020202020202"), 2, 1, 1, role=1, channel=0)
    w._handle_south_response(topology_response(3, 0, [rec1, rec2]))
    app.processEvents()
    check("分页：发出第二帧查询", len(fake.sent) == 1, fake.sent)
    if fake.sent:
        check("第二帧起始序号=2", fake.sent[0][20:24] == "0200", fake.sent[0][20:24])
    check("累计节点 2 个且仍在查询中", len(w.nodes) == 2 and w._pending_query is True,
          (len(w.nodes), w._pending_query))


def test_serial_closed_warns(app, monkeypatch):
    warns = []
    monkeypatch.setattr(tp.QMessageBox, "warning",
                        staticmethod(lambda *a, **k: warns.append(a[1:])))
    fake = FakeSerial(False)
    w = _widget(app, fake)
    w._on_query()
    app.processEvents()
    check("串口未打开：不静默，弹提示", len(warns) == 1, warns)
    check("串口未打开：不发送", fake.sent == [], fake.sent)
    check("提示文案说明原因", any("串口未打开" in str(x) for x in warns), warns)


def test_build_error_visible(app, monkeypatch):
    warns = []
    monkeypatch.setattr(tp.QMessageBox, "warning",
                        staticmethod(lambda *a, **k: warns.append(a[1:])))
    w = _widget(app, FakeSerial(True))

    def _boom(*a, **k):
        raise ValueError("不支持的DI组合: 模拟失败")

    monkeypatch.setattr(w, "_build_south_frame", _boom)
    w._on_query()
    app.processEvents()
    check("组帧异常：弹提示而不是静默", len(warns) == 1, warns)
    check("提示含异常原因", any("不支持的DI组合" in str(x) for x in warns), warns)
    check("异常后不再挂「查询中」", w._pending_query is False)
    check("日志里也留了错误行",
          "拓扑查询帧生成失败" in w.log_edit.toPlainText(),
          w.log_edit.toPlainText()[-160:])


def test_wiring_static():
    src = Path(tp.__file__).read_text(encoding="utf-8")
    check("数据起点常量存在", "SOUTH_UD_HEADER_LEN = 6" in src)
    check("应答按 数据标识(DI) 读取", '"数据标识(DI)"' in src)
    check("查询帧用请求 DI E8 03 03 65",
          "(0xE8, 0x03, 0x03, 0x65)" in src and "(0xE8, 0x04, 0x03, 0x65)" in src)
    check("_on_query 捕获组帧异常并弹窗", "查询拓扑失败" in src)


def main():
    app = QApplication.instance() or QApplication([])
    print("\n[test_query_uses_request_di]"); test_query_uses_request_di(app)
    print("\n[test_response_parsed_and_drawn]"); test_response_parsed_and_drawn(app)
    print("\n[test_other_di_ignored]"); test_other_di_ignored(app)
    print("\n[test_slave_count_for_formation]"); test_slave_count_for_formation(app)
    print("\n[test_pagination_requests_next_page]"); test_pagination_requests_next_page(app)
    print("\n[test_wiring_static]"); test_wiring_static()

    # monkeypatch 手写替代（本仓测试不依赖 pytest fixture）
    class _MP:
        def __init__(self):
            self.undo = []

        def setattr(self, obj, name, value):
            self.undo.append((obj, name, getattr(obj, name)))
            setattr(obj, name, value)

        def restore(self):
            for obj, name, old in reversed(self.undo):
                setattr(obj, name, old)

    mp = _MP()
    try:
        print("\n[test_serial_closed_warns]")
        test_serial_closed_warns(app, mp)
        mp.restore()
        print("\n[test_build_error_visible]")
        test_build_error_visible(app, mp)
    finally:
        mp.restore()

    print(f"\n{'=' * 50}\n{PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
