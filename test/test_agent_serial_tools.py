# -*- coding: utf-8 -*-
"""Agent/MCP 串口工具回归测试（独立脚本，不碰真实串口）。

覆盖：
  [1] serial_service：参数规范化 / 校验位别名 / 协议分帧策略 / 帧提取
  [2] mcp_service：列端口/状态/打开/发送等待解析/读取/关闭 + 错误兜底
  [3] mcp_server：6 个串口工具进入 _TOOLS / _DIRECT_CALLS
  [4] agent_core：串口工具显式注册，open/send/close 为写操作，提示词含串口流程
  [5] serial_agent_bridge：后台线程调用排回主线程，send 等待缓冲应答
  [6] MainWindow 接线：MCP 打开/发送/关闭同步顶栏状态、上下文与配置

运行: python test/test_agent_serial_tools.py
"""

import sys

import _path_setup  # noqa: E402,F401 —— 路径引导

import os  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from unittest.mock import patch  # noqa: E402

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import mcp_service as S  # noqa: E402
import serial_service  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


GW_FRAME_HEX = "68 0F 00 40 00 00 00 00 00 00 01 01 00 42 16"
GW_FRAME = bytes.fromhex(GW_FRAME_HEX.replace(" ", ""))
SERIAL_TOOLS = [
    "serial_list_ports", "serial_status", "serial_open",
    "serial_send", "serial_read", "serial_close",
]


class FakeSerialBackend:
    """内存串口后端：记录调用并返回可控应答。"""

    def __init__(self):
        self.ports = [
            {"port": "COM16", "description": "USB-SERIAL CH340"},
            {"device": "com3"},
        ]
        self.connected = False
        self.port = ""
        self.baudrate = 0
        self.parity = "N"
        self.bytesize = 8
        self.stopbits = 1.0
        self.open_calls = []
        self.sent = []
        self.read_calls = []
        self.strategies = []
        self.rx_on_send = b""
        self.frames_on_send = []
        self.rx_on_read = b""
        self.frames_on_read = []
        self.already_closed = False
        self.fail_send = None

    def _status(self):
        return {
            "ok": True,
            "connected": self.connected,
            "port": self.port,
            "baudrate": self.baudrate,
            "parity": self.parity,
            "bytesize": self.bytesize,
            "stopbits": self.stopbits,
            "pending_bytes": 0,
        }

    def list_ports(self):
        return {"ok": True, "ports": list(self.ports)}

    def status(self):
        return self._status()

    def open(self, port, baudrate=9600, parity="N", bytesize=8, stopbits=1.0):
        same = bool(
            self.connected
            and self.port.casefold() == str(port).casefold()
            and self.baudrate == baudrate
            and self.parity == parity
            and self.bytesize == bytesize
            and self.stopbits == stopbits
        )
        self.open_calls.append(
            {
                "port": port,
                "baudrate": baudrate,
                "parity": parity,
                "bytesize": bytesize,
                "stopbits": stopbits,
            }
        )
        self.connected = True
        self.port = port
        self.baudrate = baudrate
        self.parity = parity
        self.bytesize = bytesize
        self.stopbits = stopbits
        out = self._status()
        out["already_open"] = same
        return out

    def close(self):
        was_open = self.connected
        self.connected = False
        out = self._status()
        out["already_closed"] = not was_open
        return out

    def send(self, data, wait_ms=1000, quiet_ms=120, strategy=None):
        self.sent.append(bytes(data))
        self.strategies.append(strategy)
        if self.fail_send:
            return {"ok": False, "error": self.fail_send}
        if not self.connected:
            return {"ok": False, "error": "串口未打开，请先调用 serial_open"}
        return {
            "ok": True,
            "tx_hex": bytes(data),
            "rx_hex": self.rx_on_send,
            "rx_byte_length": len(self.rx_on_send),
            "frames": list(self.frames_on_send),
            "timed_out": len(self.rx_on_send) == 0,
            "elapsed_ms": 5,
            "dropped_pending_bytes": 0,
        }

    def read(self, timeout_ms=500, strategy=None):
        self.read_calls.append((timeout_ms, strategy))
        if not self.connected:
            return {"ok": False, "error": "串口未打开，请先调用 serial_open"}
        return {
            "ok": True,
            "rx_hex": self.rx_on_read,
            "rx_byte_length": len(self.rx_on_read),
            "frames": list(self.frames_on_read),
            "timed_out": len(self.rx_on_read) == 0,
            "elapsed_ms": 10,
        }


# ── [1] 纯逻辑：参数规范化 / 分帧 ─────────────────────────────────────
def test_serial_service():
    print("== [1] serial_service 纯逻辑 ==")
    p = serial_service.normalize_serial_open_args(
        " COM16 ", "9600", "偶", "8", "1"
    )
    check(
        "参数规范化 + 中文校验位",
        p == {
            "port": "COM16",
            "baudrate": 9600,
            "parity": "E",
            "parity_label": "偶",
            "bytesize": 8,
            "stopbits": 1.0,
        },
        str(p),
    )
    check(
        "parse_parity 支持 even/奇/无",
        serial_service.normalize_serial_parity("even") == "E"
        and serial_service.normalize_serial_parity("奇") == "O"
        and serial_service.normalize_serial_parity("无") == "N",
    )
    for kwargs in (
        {"port": ""},
        {"port": "COM1", "baudrate": 0},
        {"port": "COM1", "baudrate": "abc"},
        {"port": "COM1", "parity": "X"},
        {"port": "COM1", "bytesize": 9},
        {"port": "COM1", "stopbits": 3},
    ):
        try:
            serial_service.normalize_serial_open_args(**kwargs)
            check(f"非法参数应拒绝 {kwargs}", False)
        except ValueError:
            check(f"非法参数已拒绝 {list(kwargs)[0]}", True)

    check("协议 7 分帧策略", serial_service.strategy_for_protocol_index(7) == "ft12_68")
    frames = serial_service.extract_frames_from_bytes(
        b"\x00\xFF" + GW_FRAME + GW_FRAME, "ft12_68"
    )
    check(
        "按协议从粘包/噪声中切出两帧",
        frames == [GW_FRAME, GW_FRAME],
        str(frames),
    )
    check(
        "hex 格式化",
        serial_service.format_hex_spaced(b"\x68\x0f") == "68 0F",
    )


# ── [2] mcp_service 串口工具 ──────────────────────────────────────────
def test_mcp_serial_functions():
    print("== [2] mcp_service 串口工具 ==")
    fake = FakeSerialBackend()
    S.set_serial_backend(fake)
    try:
        ports = S.serial_list_ports()
        check(
            "列端口规范化并排序",
            ports.get("ok") is True
            and ports.get("count") == 2
            and [p["port"] for p in ports["ports"]] == ["COM16", "com3"],
            str(ports),
        )

        st = S.serial_status()
        check(
            "初始状态未连接",
            st.get("ok") is True and st.get("connected") is False
            and st.get("parity") == "N",
            str(st),
        )

        opened = S.serial_open("COM16", 9600, "偶")
        check(
            "serial_open 规范化校验位并打开",
            opened.get("ok") is True
            and opened.get("connected") is True
            and opened.get("port") == "COM16"
            and opened.get("parity") == "E"
            and opened.get("parity_label") == "偶"
            and fake.open_calls[-1]["parity"] == "E",
            str(opened),
        )
        again = S.serial_open("COM16", 9600, "E")
        check(
            "相同参数打开幂等",
            again.get("ok") is True and again.get("already_open") is True,
            str(again),
        )

        before = len(fake.open_calls)
        bad = S.serial_open("COM16", 9600, "X")
        check(
            "非法参数不触达后端",
            bad.get("ok") is False and "校验位" in bad.get("error", "")
            and len(fake.open_calls) == before,
            str(bad),
        )

        fake.rx_on_send = GW_FRAME
        fake.frames_on_send = [GW_FRAME]
        sent = S.serial_send(
            GW_FRAME_HEX,
            protocol=7,
            wait_ms=200,
            quiet_ms=20,
            include_rows=False,
        )
        parsed = (sent.get("parsed_frames") or [{}])[0]
        check(
            "serial_send 发送 + 分帧 + 解析",
            sent.get("ok") is True
            and fake.sent[-1] == GW_FRAME
            and fake.strategies[-1] == "ft12_68"
            and sent.get("tx_hex") == GW_FRAME_HEX
            and sent.get("rx_hex") == GW_FRAME_HEX
            and sent.get("frames") == [GW_FRAME_HEX]
            and sent.get("frame_count") == 1
            and sent.get("timed_out") is False
            and sent.get("protocol") == 7
            and parsed.get("status") == "成功",
            str(sent)[:500],
        )

        fake.rx_on_send = b""
        fake.frames_on_send = []
        timeout = S.serial_send(GW_FRAME_HEX, protocol=7, wait_ms=0)
        check(
            "无应答返回 timed_out + hint",
            timeout.get("ok") is True
            and timeout.get("timed_out") is True
            and "serial_read" in timeout.get("hint", ""),
            str(timeout),
        )

        fake.fail_send = "模拟写失败"
        failed = S.serial_send("AA", protocol=None)
        check(
            "发送失败错误透传",
            failed.get("ok") is False and "模拟写失败" in failed.get("error", ""),
            str(failed),
        )
        fake.fail_send = None

        for args in (
            ("", {}),
            ("zz", {}),
            ("AA", {"wait_ms": -1}),
            ("AA", {"quiet_ms": 5001}),
            ("AA", {"protocol": "不存在协议"}),
        ):
            bad_send = S.serial_send(args[0], **args[1])
            check(f"serial_send 参数兜底 {args}", bad_send.get("ok") is False, str(bad_send))

        fake.rx_on_read = GW_FRAME
        fake.frames_on_read = [GW_FRAME]
        read = S.serial_read(timeout_ms=100, protocol=7)
        check(
            "serial_read 读取并分帧",
            read.get("ok") is True
            and fake.read_calls[-1] == (100, "ft12_68")
            and read.get("frame_count") == 1
            and read.get("frames") == [GW_FRAME_HEX]
            and read.get("protocol") == 7
            and "parse_frame" in read.get("parse_hint", ""),
            str(read),
        )
        check(
            "serial_read 超时范围校验",
            S.serial_read(timeout_ms=-1).get("ok") is False
            and S.serial_read(timeout_ms=30001).get("ok") is False,
        )

        closed = S.serial_close()
        check(
            "serial_close 成功",
            closed.get("ok") is True
            and closed.get("connected") is False
            and closed.get("already_closed") is False,
            str(closed),
        )
        closed2 = S.serial_close()
        check(
            "serial_close 幂等",
            closed2.get("ok") is True and closed2.get("already_closed") is True,
            str(closed2),
        )
        not_open = S.serial_send("AA")
        check(
            "未打开时发送可读报错",
            not_open.get("ok") is False and "未打开" in not_open.get("error", ""),
            str(not_open),
        )
    finally:
        S.reset_serial_backend(fake)


# ── [3][4] MCP 注册 + Agent 权限/提示词 ───────────────────────────────
def test_mcp_and_agent_registration():
    print("== [3] MCP 注册 + [4] Agent 权限/提示词 ==")
    import agent_core as AC
    import mcp_server

    check(
        "mcp_server._DIRECT_CALLS 含 6 个串口工具",
        all(name in mcp_server._DIRECT_CALLS for name in SERIAL_TOOLS),
        str(sorted(mcp_server._DIRECT_CALLS)),
    )
    tool_names = [getattr(fn, "__name__", "") for fn in mcp_server._TOOLS]
    check(
        "mcp_server._TOOLS 含 6 个串口工具",
        all(name in tool_names for name in SERIAL_TOOLS),
        str(tool_names),
    )
    tools = {
        t.name: t
        for t in AC.build_builtin_tools(include_agent_tools=False)
    }
    check(
        "Agent 内省到串口工具",
        all(name in tools for name in SERIAL_TOOLS),
        str(sorted(tools)),
    )
    check(
        "open/send/close 标记为写操作",
        all(tools[name].writes for name in ("serial_open", "serial_send", "serial_close"))
        and not any(
            tools[name].writes
            for name in ("serial_list_ports", "serial_status", "serial_read")
        ),
    )
    prompt = AC.build_system_prompt(
        {},
        context={"serial": {"connected": True, "port": "COM16", "baudrate": 9600}},
    )
    check(
        "系统提示词含串口工具流程与状态上下文",
        "serial_open" in prompt
        and "serial_send" in prompt
        and "serial_close" in prompt
        and "当前串口状态" in prompt
        and "COM16" in prompt,
    )
    check(
        "系统提示词含 240:62 与 parse_ref 分页指引",
        "240:62" in prompt and "parse_ref" in prompt and "240:62" in prompt,
    )


# ── [7] 长帧自动收全 + parse_ref 分页 ─────────────────────────────────
def _make_gw_long_frame(total_len=1919):
    return (
        b"\x68"
        + int(total_len).to_bytes(2, "little")
        + b"\x00" * (total_len - 5)
        + b"\x00\x16"
    )


class _SimSerial:
    """最小串口替身：按块吐出长帧，用于验证收全即返回。"""

    def __init__(self, chunks, delay=0.0):
        self.chunks = list(chunks)
        self.delay = delay
        self.is_open = True
        self.in_waiting = 0
        self.tx = b""

    def reset_input_buffer(self):
        pass

    def write(self, data):
        self.tx = bytes(data)

    def flush(self):
        pass

    def read(self, n):
        if self.chunks:
            time.sleep(self.delay)
            return self.chunks.pop(0)
        return b""


def test_long_frame_and_parse_ref():
    print("== [7] 长帧自动收全 + parse_ref 分页 ==")
    frame = _make_gw_long_frame(1919)
    check(
        "1919 字节完整帧判定为已收全",
        serial_service.is_frame_complete(frame, "ft12_68") is True,
    )
    check(
        "少 1 字节 / 半帧判定为未收全",
        serial_service.is_frame_complete(frame[:-1], "ft12_68") is False
        and serial_service.is_frame_complete(frame[:900], "ft12_68") is False,
    )
    check(
        "空缓冲/杂散字节不误判",
        not serial_service.is_frame_complete(b"", "ft12_68")
        and not serial_service.is_frame_complete(b"\x68\x7f", "ft12_68"),
    )
    check(
        "未指定协议按 68 启发式识别长帧",
        serial_service.is_frame_complete(frame, None) is True,
    )
    check(
        "HDLC 7E 完整帧识别",
        serial_service.is_frame_complete(
            b"\x7e\xa0\x07\x01\x01\x93\x12\x34\x7e", "hdlc_7e"
        ) is True
        and serial_service.is_frame_complete(b"\x7e\xa0\x07\x01", "hdlc_7e") is False,
    )

    # StandaloneSerialBackend：分块到达的长帧收全后立即返回，不等满 wait_ms/quiet_ms
    backend = serial_service.StandaloneSerialBackend()
    chunks = [frame[i:i + 400] for i in range(0, len(frame), 400)]
    sim = _SimSerial(chunks, delay=0.005)
    backend._ser = sim
    backend._config = {
        "port": "COM16", "baudrate": 9600, "parity": "N", "bytesize": 8, "stopbits": 1.0,
    }

    def _take_chunk():
        if sim.chunks:
            time.sleep(sim.delay)
            return sim.chunks.pop(0)
        return b""

    backend._read_available_locked = _take_chunk
    res = backend.send(
        GW_FRAME, wait_ms=2000, quiet_ms=1000, strategy="ft12_68"
    )
    check(
        "长帧收全即返回且切出完整 1919 字节帧",
        res.get("ok") is True
        and res.get("rx_byte_length") == 1919
        and len(res.get("frames") or []) == 1
        and len(res["frames"][0].split()) == 1919
        and res.get("elapsed_ms", 9999) < 600,
        f"len={res.get('rx_byte_length')} elapsed={res.get('elapsed_ms')} frames={len(res.get('frames') or [])}",
    )

    # MCP 服务层：serial_send / serial_read 自动解析并带 parse_ref
    fake = FakeSerialBackend()
    S.set_serial_backend(fake)
    try:
        S.serial_open("COM16", 9600, "N")
        fake.rx_on_send = GW_FRAME
        fake.frames_on_send = [GW_FRAME]
        sent = S.serial_send(
            GW_FRAME_HEX, protocol=7, include_rows=True, max_rows=5
        )
        parsed = (sent.get("parsed_frames") or [{}])[0]
        ref = parsed.get("parse_ref")
        total = parsed.get("row_count", 0)
        check(
            "serial_send 解析结果带 parse_ref + 分页字段 + parse_hint",
            sent.get("ok") is True and bool(ref) and total > 5
            and len(parsed.get("rows") or []) == 5
            and parsed.get("has_more") is True
            and parsed.get("next_row_offset") == 5
            and parsed.get("rows_truncated") is True
            and "parse_ref" in sent.get("parse_hint", ""),
            str(sent)[:500],
        )
        page2 = S.parse_frame(
            parse_ref=ref,
            row_offset=parsed.get("next_row_offset"),
            max_rows=100,
        )
        merged = list(parsed.get("rows") or []) + list(page2.get("rows") or [])
        check(
            "parse_ref 分页读完全部 rows",
            page2.get("ok") is True
            and page2.get("row_count") == total
            and page2.get("has_more") is False
            and len(merged) == total,
            str(page2)[:300],
        )
        check(
            "parse_ref 分页不重复返回超长 frame_hex",
            page2.get("frame_hex_omitted") is True and "frame_hex" not in page2,
            str(page2)[:200],
        )
        bad_ref = S.parse_frame(parse_ref="no-such-ref")
        check(
            "无效 parse_ref 返回可读错误",
            bad_ref.get("ok") is False and "parse_ref" in bad_ref.get("error", ""),
            str(bad_ref),
        )
        no_input = S.parse_frame(protocol=7)
        check(
            "缺 frame_hex 且无 parse_ref 可读报错",
            no_input.get("ok") is False and "frame_hex" in no_input.get("error", ""),
            str(no_input),
        )

        fake.rx_on_read = GW_FRAME
        fake.frames_on_read = [GW_FRAME]
        read = S.serial_read(timeout_ms=50, protocol=7, max_rows=5)
        read_parsed = (read.get("parsed_frames") or [{}])[0]
        check(
            "serial_read 自动解析并带 parse_ref",
            read.get("ok") is True
            and bool(read_parsed.get("parse_ref"))
            and read_parsed.get("status") == "成功",
            str(read)[:300],
        )

        import inspect
        import mcp_server
        sig = inspect.signature(mcp_server.serial_send)
        check(
            "serial_send 默认 wait_ms>=3000 / quiet_ms>=300 / max_rows<=40",
            sig.parameters["wait_ms"].default >= 3000
            and sig.parameters["quiet_ms"].default >= 300
            and sig.parameters["max_rows"].default <= 40,
            str(sig),
        )
    finally:
        S.reset_serial_backend(fake)


# ── [5] 桌面桥：跨线程调度 + 原始字节缓冲 ──────────────────────────────
class _FakeWorker(QObject):
    raw_data_received = Signal(bytes)


class _FakeWindow(QObject):
    def __init__(self, main_thread):
        super().__init__()
        self.main_thread = main_thread
        self.serial_worker = _FakeWorker()
        self.connected = False
        self.port = ""
        self.baudrate = 0
        self.parity = "N"
        self.called_threads = []

    def _note_thread(self):
        self.called_threads.append(threading.current_thread())

    def _agent_serial_status(self):
        self._note_thread()
        return {
            "ok": True,
            "connected": self.connected,
            "port": self.port,
            "baudrate": self.baudrate,
            "parity": self.parity,
            "bytesize": 8,
            "stopbits": 1.0,
        }

    def _agent_serial_open(
        self, port, baudrate=9600, parity="N", bytesize=8, stopbits=1.0
    ):
        self._note_thread()
        self.connected = True
        self.port = port
        self.baudrate = baudrate
        self.parity = parity
        out = self._agent_serial_status()
        out["already_open"] = False
        return out

    def _agent_serial_send_prepare(self, data):
        self._note_thread()
        self.serial_worker.raw_data_received.emit(GW_FRAME)
        return {"ok": True, "sent_bytes": len(bytes(data))}

    def _agent_serial_close(self):
        self._note_thread()
        self.connected = False
        out = self._agent_serial_status()
        out["already_closed"] = False
        return out


def test_desktop_bridge():
    print("== [5] DesktopSerialBackend 跨线程调度 ==")
    from serial_agent_bridge import DesktopSerialBackend

    app = QApplication.instance() or QApplication([])
    main_thread = threading.current_thread()
    window = _FakeWindow(main_thread)
    bridge = DesktopSerialBackend(window)
    results = {}

    def worker():
        results["open"] = bridge.open("COM16", 9600, "E")
        results["send"] = bridge.send(
            GW_FRAME, wait_ms=400, quiet_ms=10, strategy="ft12_68"
        )
        results["status"] = bridge.status()
        results["close"] = bridge.close()
        results["read_closed"] = bridge.read(timeout_ms=0)

    th = threading.Thread(target=worker, daemon=True)
    th.start()
    deadline = time.time() + 5.0
    while th.is_alive() and time.time() < deadline:
        app.processEvents()
        time.sleep(0.005)
    th.join(1.0)
    app.processEvents()

    check("后台线程操作完成", not th.is_alive(), str(results))
    check(
        "全部窗口方法在主线程执行",
        window.called_threads
        and all(t is main_thread for t in window.called_threads),
        str(window.called_threads),
    )
    check(
        "桥打开结果同步",
        results.get("open", {}).get("ok") is True
        and results["open"].get("connected") is True
        and results["open"].get("parity") == "E",
        str(results.get("open")),
    )
    send = results.get("send", {})
    check(
        "桥发送收到 DirectConnection 原始字节并可分帧",
        send.get("ok") is True
        and send.get("rx_hex") == GW_FRAME_HEX
        and send.get("frames") == [GW_FRAME_HEX]
        and send.get("timed_out") is False,
        str(send),
    )
    check(
        "状态含待读缓冲字段且关闭后拒绝读取",
        results.get("status", {}).get("connected") is True
        and "pending_bytes" in results.get("status", {})
        and results.get("close", {}).get("connected") is False
        and results.get("read_closed", {}).get("ok") is False,
        str(results),
    )
    bridge.shutdown()


class _FakeSerial:
    """够 SerialWorker.close_port / send_frame 用的最小串口对象。"""

    def __init__(self):
        self.is_open = True
        self.written = []

    def write(self, data):
        payload = bytes(data)
        self.written.append(payload)
        return len(payload)

    def close(self):
        self.is_open = False


def test_main_window_wiring():
    print("== [6] MainWindow 真实接线（假底层串口）==")
    import _config_sandbox

    app = QApplication.instance() or QApplication([])
    with _config_sandbox.sandbox() as cfg_dir:
        with patch("serial_worker.SerialWorker.list_ports", return_value=["COM16"]):
            import main_gui

            win = main_gui.MainWindow()
        try:
            bridge = getattr(win, "_agent_serial_bridge", None)
            check(
                "主窗口已安装桌面串口后端",
                bridge is not None
                and S.get_serial_backend() is bridge
                and bridge.parent() is win,
                str((bridge, S.get_serial_backend())),
            )
            worker = win.serial_worker
            fake_serial = _FakeSerial()

            def fake_open_port():
                worker._ser = fake_serial
                worker.connection_changed.emit(True)
                return True

            def fake_send_frame(data):
                worker._ser.write(data)
                worker.raw_data_received.emit(GW_FRAME)
                return True

            worker.open_port = fake_open_port
            worker.send_frame = fake_send_frame

            opened = S.serial_open("COM16", 9600, "E")
            app.processEvents()
            check(
                "MCP serial_open 复用主窗口串口并同步顶栏",
                opened.get("ok") is True
                and opened.get("connected") is True
                and win.serial_open_btn.text() == "关闭串口"
                and win.serial_status_label.text() == "已连接"
                and not win.serial_port_combo.isEnabled()
                and win.serial_port_combo.currentText() == "COM16"
                and win.serial_baud_combo.currentText() == "9600"
                and win.serial_parity_combo.currentText() == "偶",
                str(opened),
            )
            ctx = win._agent_chat_context()
            check(
                "AI 上下文注入当前串口状态",
                isinstance(ctx.get("serial"), dict)
                and ctx["serial"].get("connected") is True
                and ctx["serial"].get("port") == "COM16"
                and ctx["serial"].get("parity") == "E",
                str(ctx),
            )

            sent = S.serial_send(GW_FRAME_HEX, protocol=7, wait_ms=300, quiet_ms=5)
            check(
                "MCP serial_send 经主窗口记录原始接收并解析应答",
                sent.get("ok") is True
                and fake_serial.written[-1] == GW_FRAME
                and sent.get("rx_hex") == GW_FRAME_HEX
                and sent.get("frames") == [GW_FRAME_HEX]
                and (sent.get("parsed_frames") or [{}])[0].get("status") == "成功",
                str(sent)[:500],
            )
            cfg_file = cfg_dir / "config.json"
            cfg_text = cfg_file.read_text(encoding="utf-8") if cfg_file.exists() else ""
            check(
                "打开串口后串口配置落盘",
                '"COM16"' in cfg_text and '"9600"' in cfg_text and '"偶"' in cfg_text,
                cfg_text[:300],
            )

            closed = S.serial_close()
            app.processEvents()
            check(
                "MCP serial_close 同步顶栏恢复未连接",
                closed.get("ok") is True
                and closed.get("connected") is False
                and win.serial_open_btn.text() == "打开串口"
                and win.serial_status_label.text() == "未连接"
                and win.serial_port_combo.isEnabled(),
                str(closed),
            )

            worker.open_port = lambda: False
            failed_open = S.serial_open("COM99", 115200, "N")
            app.processEvents()
            check(
                "Agent 打开失败时顶栏回滚为未连接",
                failed_open.get("ok") is False
                and win.serial_open_btn.text() == "打开串口"
                and win.serial_status_label.text() == "未连接"
                and win.serial_port_combo.isEnabled()
                and win.serial_baud_combo.isEnabled()
                and win.serial_parity_combo.isEnabled(),
                str((failed_open, win.serial_open_btn.text())),
            )
        finally:
            win._tray_exit = True
            win.close()
            S.reset_serial_backend()
        check(
            "关闭主窗口后卸载桌面串口后端",
            getattr(win, "_agent_serial_bridge", None) is None
            and S._SERIAL_BACKEND is None,
        )


def main():
    test_serial_service()
    test_mcp_serial_functions()
    test_mcp_and_agent_registration()
    test_long_frame_and_parse_ref()
    test_desktop_bridge()
    test_main_window_wiring()
    print(f"\nPASS={PASS} FAIL={FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
