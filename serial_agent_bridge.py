# -*- coding: utf-8 -*-
"""桌面端串口工具桥：把 Agent/MCP 串口工具调用接到主窗口共享的 SerialWorker。

AgentSession 在后台 QThread 中运行，而 Qt 控件只能在主线程操作。本桥：
- 用 queued signal 把 open/status/close/写串口等动作排回主线程执行；
- 用 DirectConnection 在 SerialWorker 读线程收集原始接收字节到线程安全缓冲；
- 发送后的等待在 Agent 工作线程中完成，避免阻塞主线程事件循环。
"""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, Optional

from PySide6.QtCore import QObject, Signal, Qt

import serial_service


class DesktopSerialBackend(QObject):
    """主窗口 SerialWorker 的线程安全适配器。"""

    _request = Signal(object)

    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self._owner_thread = threading.current_thread()
        self._closed = False
        self._pending_lock = threading.Lock()
        self._pending_raw = bytearray()
        self._request.connect(self._handle_request, Qt.ConnectionType.QueuedConnection)
        worker = getattr(window, "serial_worker", None)
        if worker is not None:
            worker.raw_data_received.connect(
                self._on_raw_data, Qt.ConnectionType.DirectConnection
            )

    # ── 接收缓冲 ────────────────────────────────────────────
    def _on_raw_data(self, data: Any) -> None:
        try:
            raw = bytes(data)
        except Exception:
            return
        if not raw:
            return
        with self._pending_lock:
            self._pending_raw.extend(raw)
            if len(self._pending_raw) > 65536:
                del self._pending_raw[:-65536]

    def _clear_pending(self) -> int:
        with self._pending_lock:
            count = len(self._pending_raw)
            self._pending_raw.clear()
            return count

    def _pending_len(self) -> int:
        with self._pending_lock:
            return len(self._pending_raw)

    def _take_pending(self) -> bytes:
        with self._pending_lock:
            data = bytes(self._pending_raw)
            self._pending_raw.clear()
            return data

    # ── 主线程调度 ──────────────────────────────────────────
    def _invoke(self, op: str, timeout_s: float = 5.0, **kwargs) -> Dict[str, Any]:
        if self._closed:
            return {"ok": False, "error": "桌面串口桥已关闭"}
        if threading.current_thread() is self._owner_thread:
            return self._dispatch(op, kwargs)
        req: Dict[str, Any] = {
            "op": op,
            "kwargs": kwargs,
            "event": threading.Event(),
            "result": None,
        }
        self._request.emit(req)
        if not req["event"].wait(timeout_s):
            return {"ok": False, "error": f"等待主线程执行串口操作超时（{op}）"}
        result = req.get("result")
        if not isinstance(result, dict):
            return {"ok": False, "error": "串口桥返回格式异常"}
        return result

    def _handle_request(self, req: Any) -> None:
        if not isinstance(req, dict):
            return
        try:
            result = self._dispatch(
                str(req.get("op") or ""), dict(req.get("kwargs") or {})
            )
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        req["result"] = result
        event = req.get("event")
        if event is not None:
            event.set()

    def _dispatch(self, op: str, kwargs: Dict[str, Any]) -> Dict[str, Any]:
        if self._closed:
            return {"ok": False, "error": "桌面串口桥已关闭"}
        window = self._window
        if op == "status":
            result = window._agent_serial_status()
            if isinstance(result, dict):
                result.setdefault("pending_bytes", self._pending_len())
            return result
        if op == "open":
            return window._agent_serial_open(**kwargs)
        if op == "send_write":
            return window._agent_serial_send_prepare(kwargs.get("data", b""))
        if op == "close":
            return window._agent_serial_close()
        return {"ok": False, "error": f"未知串口操作：{op}"}

    # ── 后端契约 ────────────────────────────────────────────
    def list_ports(self) -> Dict[str, Any]:
        return serial_service.list_serial_ports()

    def status(self) -> Dict[str, Any]:
        result = self._invoke("status", timeout_s=3.0)
        if isinstance(result, dict) and result.get("ok", True):
            result["pending_bytes"] = self._pending_len()
        return result

    def open(
        self,
        port: str,
        baudrate: int = 9600,
        parity: str = "N",
        bytesize: int = 8,
        stopbits: float = 1.0,
    ) -> Dict[str, Any]:
        return self._invoke(
            "open",
            timeout_s=8.0,
            port=port,
            baudrate=baudrate,
            parity=parity,
            bytesize=bytesize,
            stopbits=stopbits,
        )

    def send(
        self,
        data: bytes,
        wait_ms: int = 3000,
        quiet_ms: int = 300,
        strategy: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload = bytes(data or b"")
        if not payload:
            return {"ok": False, "error": "发送内容为空"}
        status = self._invoke("status", timeout_s=3.0)
        if not status.get("ok"):
            return status
        if not status.get("connected"):
            return {"ok": False, "error": "串口未打开，请先调用 serial_open"}
        dropped = self._clear_pending()
        write_res = self._invoke("send_write", timeout_s=5.0, data=payload)
        if not write_res.get("ok"):
            write_res["dropped_pending_bytes"] = dropped
            return write_res
        wait = max(0, min(int(wait_ms), 30000))
        quiet = max(0, min(int(quiet_ms), 5000))
        start = time.monotonic()
        deadline = start + wait / 1000.0
        quiet_s = quiet / 1000.0
        chunks = bytearray()
        last_rx_ts: Optional[float] = None
        while True:
            got = self._take_pending()
            if got:
                chunks.extend(got)
                last_rx_ts = time.monotonic()
                if serial_service.is_frame_complete(bytes(chunks), strategy):
                    break
            now = time.monotonic()
            if (
                chunks
                and last_rx_ts is not None
                and (now - last_rx_ts) >= quiet_s
            ):
                break
            if now >= deadline:
                break
            time.sleep(min(0.01, max(0.001, deadline - now)))
        rx = bytes(chunks)
        frames = serial_service.extract_frames_from_bytes(rx, strategy)
        return {
            "ok": True,
            "tx_hex": serial_service.format_hex_spaced(payload),
            "rx_hex": serial_service.format_hex_spaced(rx),
            "rx_byte_length": len(rx),
            "frames": [serial_service.format_hex_spaced(f) for f in frames],
            "timed_out": len(rx) == 0,
            "elapsed_ms": int((time.monotonic() - start) * 1000),
            "dropped_pending_bytes": dropped,
        }

    def read(self, timeout_ms: int = 500, strategy: Optional[str] = None) -> Dict[str, Any]:
        status = self._invoke("status", timeout_s=3.0)
        if not status.get("ok"):
            return status
        if not status.get("connected"):
            return {"ok": False, "error": "串口未打开，请先调用 serial_open"}
        timeout = max(0, min(int(timeout_ms), 30000))
        start = time.monotonic()
        deadline = start + timeout / 1000.0
        quiet_s = 0.05 if timeout >= 80 else 0.0
        chunks = bytearray()
        last_rx_ts: Optional[float] = None
        while True:
            got = self._take_pending()
            if got:
                chunks.extend(got)
                last_rx_ts = time.monotonic()
            now = time.monotonic()
            if (
                chunks
                and last_rx_ts is not None
                and (now - last_rx_ts) >= quiet_s
            ):
                break
            if now >= deadline:
                break
            time.sleep(min(0.01, max(0.001, deadline - now)))
        rx = bytes(chunks)
        frames = serial_service.extract_frames_from_bytes(rx, strategy)
        return {
            "ok": True,
            "rx_hex": serial_service.format_hex_spaced(rx),
            "rx_byte_length": len(rx),
            "frames": [serial_service.format_hex_spaced(f) for f in frames],
            "timed_out": len(rx) == 0,
            "elapsed_ms": int((time.monotonic() - start) * 1000),
        }

    def close(self) -> Dict[str, Any]:
        return self._invoke("close", timeout_s=5.0)

    def shutdown(self) -> None:
        self._closed = True
        worker = getattr(self._window, "serial_worker", None)
        if worker is not None:
            try:
                worker.raw_data_received.disconnect(self._on_raw_data)
            except Exception:
                pass
        self._clear_pending()


__all__ = ["DesktopSerialBackend"]
