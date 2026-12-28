# -*- coding: utf-8 -*-
"""串口控制纯逻辑层（无 Qt）。

- 参数规范化 / 校验位别名（N/E/O 与 无/偶/奇）
- 按协议分帧（复用 frame_deframe 单一来源）
- StandaloneSerialBackend：独立 MCP 进程直接使用 pyserial（按需导入）

桌面端不会使用这里的 Standalone 实现，而是由 serial_agent_bridge.DesktopSerialBackend
复用主窗口的 SerialWorker；两者返回统一的 dict 契约，供 mcp_service 包装为工具。
"""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional

import frame_deframe


_PARITY_ALIASES = {
    "N": "N",
    "NONE": "N",
    "无": "N",
    "E": "E",
    "EVEN": "E",
    "偶": "E",
    "O": "O",
    "ODD": "O",
    "奇": "O",
}
_PARITY_LABELS = {"N": "无", "E": "偶", "O": "奇"}
_ALLOWED_BYTESIZE = (5, 6, 7, 8)
_ALLOWED_STOPBITS = (1.0, 1.5, 2.0)
_MAX_BUFFER_BYTES = 65536


def normalize_serial_parity(value: Any, default: str = "N") -> str:
    """校验位别名 → 单字母代码 N/E/O；非法值抛 ValueError。"""
    if value is None or str(value).strip() == "":
        return default
    key = str(value).strip().upper()
    code = _PARITY_ALIASES.get(key) or _PARITY_ALIASES.get(str(value).strip())
    if not code:
        raise ValueError(
            f"不支持的校验位：{value!r}（可用 N/E/O 或 无/偶/奇）"
        )
    return code


def parity_label(value: Any) -> str:
    """校验位代码/别名 → 中文标签（无/偶/奇）。"""
    try:
        code = normalize_serial_parity(value)
    except ValueError:
        return str(value or "")
    return _PARITY_LABELS.get(code, code)


def normalize_serial_open_args(
    port: Any,
    baudrate: Any = 9600,
    parity: Any = "N",
    bytesize: Any = 8,
    stopbits: Any = 1.0,
) -> Dict[str, Any]:
    """校验并规范化 serial_open 参数；非法值抛 ValueError。"""
    port_name = str(port or "").strip()
    if not port_name:
        raise ValueError("串口端口不能为空（可用 serial_list_ports 查看可用端口）")
    if isinstance(baudrate, bool):
        raise ValueError(f"波特率非法：{baudrate!r}")
    try:
        baud = int(baudrate)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"波特率非法：{baudrate!r}") from exc
    if baud <= 0:
        raise ValueError(f"波特率非法：{baudrate!r}")
    parity_code = normalize_serial_parity(parity)
    try:
        size = int(bytesize)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"数据位非法：{bytesize!r}（可用 5/6/7/8）") from exc
    if size not in _ALLOWED_BYTESIZE:
        raise ValueError(f"数据位非法：{bytesize!r}（可用 5/6/7/8）")
    try:
        stop = float(stopbits)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"停止位非法：{stopbits!r}（可用 1/1.5/2）") from exc
    if stop not in _ALLOWED_STOPBITS:
        raise ValueError(f"停止位非法：{stopbits!r}（可用 1/1.5/2）")
    return {
        "port": port_name,
        "baudrate": baud,
        "parity": parity_code,
        "parity_label": _PARITY_LABELS.get(parity_code, parity_code),
        "bytesize": size,
        "stopbits": stop,
    }


def strategy_for_protocol_index(index: Optional[int]) -> Optional[str]:
    """协议索引 → frame_deframe 分帧策略；未知/未指定返回 None。"""
    if index is None:
        return None
    try:
        idx = int(index)
    except (TypeError, ValueError):
        return None
    return frame_deframe.STRATEGY_BY_PROTOCOL.get(idx)


def format_hex_spaced(data: bytes) -> str:
    """bytes → 空格分隔大写十六进制。"""
    return " ".join(f"{b:02X}" for b in bytes(data or b""))


def extract_frames_from_bytes(
    data: bytes, strategy: Optional[str] = None
) -> List[bytes]:
    """从一段连续字节中按策略切出完整帧；纯逻辑、不抛异常。"""
    buf = bytes(data or b"")
    if not buf:
        return []
    frames: List[bytes] = []
    try:
        if strategy in ("ft12_68", "dlt645", "dlt698_45"):
            i = 0
            while i < len(buf):
                pos = buf.find(b"\x68", i)
                if pos < 0:
                    break
                sub = buf[pos:]
                need = frame_deframe.frame_length_for(strategy, sub)
                if need <= 0:
                    i = pos + 1
                    continue
                if len(sub) < need:
                    break
                if sub[need - 1] != 0x16:
                    i = pos + 1
                    continue
                frames.append(sub[:need])
                i = pos + need
        elif strategy == "hdlc_7e":
            i = 0
            while i < len(buf):
                pos = buf.find(b"\x7e", i)
                if pos < 0:
                    break
                sub = buf[pos:]
                need = frame_deframe.hdlc_frame_len(sub)
                if need <= 0:
                    i = pos + 1
                    continue
                frames.append(sub[:need])
                i = pos + need
        elif strategy == "dlms_wrapper":
            i = 0
            while i < len(buf):
                pos = buf.find(b"\x00\x01", i)
                if pos < 0:
                    break
                sub = buf[pos:]
                need = frame_deframe.frame_length_for("dlms_wrapper", sub)
                if need <= 0:
                    i = pos + 1
                    continue
                if len(sub) < need:
                    break
                frames.append(sub[:need])
                i = pos + need
        else:
            # 未指定协议：按 68 家族启发式（645 / 南网·国网 / 698.45）自证切帧。
            i = 0
            while i < len(buf):
                pos = buf.find(b"\x68", i)
                if pos < 0:
                    break
                sub = buf[pos:]
                need = frame_deframe.declared_frame_len(sub)
                if need <= 0:
                    i = pos + 1
                    continue
                if len(sub) < need:
                    break
                if sub[need - 1] != 0x16:
                    i = pos + 1
                    continue
                frames.append(sub[:need])
                i = pos + need
    except Exception:
        return frames
    return frames


def is_frame_complete(buf: bytes, strategy: Optional[str] = None) -> bool:
    """缓冲里是否已收齐至少一帧完整帧（按协议长度域/定界符自证，纯逻辑）。

    用于串口发送后的等待循环：长帧（如国网 240:62 的 1919 字节应答）按
    长度域判断「已收全」后立即返回，不必等满 wait_ms，也不靠短静默窗口截断。
    未指定策略时对 68 家族走 ``declared_frame_len`` 启发式，对 7EH / 0001
    开头分别按 HDLC / DLMS Wrapper 判定。
    """
    data = bytes(buf or b"")
    if not data:
        return False
    try:
        strat = strategy
        if strat is None:
            if data.startswith(b"\x7e"):
                strat = "hdlc_7e"
            elif data.startswith(b"\x00\x01"):
                strat = "dlms_wrapper"
        if strat in ("ft12_68", "dlt645", "dlt698_45"):
            pos = data.find(b"\x68")
            if pos < 0:
                return False
            sub = data[pos:]
            need = frame_deframe.frame_length_for(strat, sub)
            return bool(need) and len(sub) >= need and sub[need - 1] == 0x16
        if strat == "hdlc_7e":
            pos = data.find(b"\x7e")
            if pos < 0:
                return False
            return frame_deframe.hdlc_frame_len(data[pos:]) > 0
        if strat == "dlms_wrapper":
            pos = data.find(b"\x00\x01")
            if pos < 0:
                return False
            sub = data[pos:]
            need = frame_deframe.frame_length_for("dlms_wrapper", sub)
            return bool(need) and len(sub) >= need
        # 未指定协议：按 68 家族自证（645 / 南网·国网 / 698.45）
        pos = data.find(b"\x68")
        if pos < 0:
            return False
        sub = data[pos:]
        need = frame_deframe.declared_frame_len(sub)
        return bool(need) and len(sub) >= need and sub[need - 1] == 0x16
    except Exception:
        return False


def _import_serial():
    """按需导入 pyserial；缺失时给可读错误。"""
    try:
        import serial  # type: ignore
        import serial.tools.list_ports  # noqa: F401  # 确保工具子模块已加载
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("缺少 pyserial（串口控制依赖），请先执行：pip install pyserial") from exc
    return serial


def list_serial_ports() -> Dict[str, Any]:
    """枚举系统串口，返回 {ok, count, ports:[{port, description}]}。"""
    try:
        serial = _import_serial()
        ports = []
        for item in serial.tools.list_ports.comports():
            port_name = str(getattr(item, "device", "") or "").strip()
            if not port_name:
                continue
            ports.append(
                {
                    "port": port_name,
                    "description": str(getattr(item, "description", "") or "").strip(),
                }
            )
        ports.sort(key=lambda x: x["port"].lower())
        return {"ok": True, "count": len(ports), "ports": ports}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"枚举串口失败：{exc}"}


class StandaloneSerialBackend:
    """独立 MCP 进程使用的 pyserial 后端（同步阻塞、线程安全）。"""

    def __init__(self):
        self._lock = threading.RLock()
        self._ser: Any = None
        self._config: Dict[str, Any] = {
            "port": "",
            "baudrate": 0,
            "parity": "N",
            "bytesize": 8,
            "stopbits": 1.0,
        }

    def list_ports(self) -> Dict[str, Any]:
        return list_serial_ports()

    def _is_open_locked(self) -> bool:
        return bool(self._ser is not None and getattr(self._ser, "is_open", False))

    def _close_locked(self) -> None:
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
        self._ser = None

    def status(self) -> Dict[str, Any]:
        with self._lock:
            connected = self._is_open_locked()
            pending = 0
            if connected:
                try:
                    pending = int(getattr(self._ser, "in_waiting", 0) or 0)
                except Exception:
                    pending = 0
            out = {"ok": True, "connected": connected, "pending_bytes": pending}
            out.update(self._config)
            out["parity_label"] = parity_label(self._config.get("parity", "N"))
            return out

    def open(
        self,
        port: str,
        baudrate: int = 9600,
        parity: str = "N",
        bytesize: int = 8,
        stopbits: float = 1.0,
    ) -> Dict[str, Any]:
        try:
            params = normalize_serial_open_args(
                port, baudrate, parity, bytesize, stopbits
            )
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        with self._lock:
            try:
                serial = _import_serial()
            except RuntimeError as exc:
                return {"ok": False, "error": str(exc)}
            if self._is_open_locked():
                same = (
                    str(self._config.get("port", "")).casefold()
                    == params["port"].casefold()
                    and int(self._config.get("baudrate") or 0) == params["baudrate"]
                    and normalize_serial_parity(self._config.get("parity")) == params["parity"]
                    and int(self._config.get("bytesize") or 8) == params["bytesize"]
                    and float(self._config.get("stopbits") or 1.0) == params["stopbits"]
                )
                if same:
                    out = self.status()
                    out.update({"already_open": True, "message": "串口已按相同参数打开"})
                    return out
                self._close_locked()
            try:
                self._ser = serial.Serial(
                    port=params["port"],
                    baudrate=params["baudrate"],
                    bytesize=params["bytesize"],
                    parity=params["parity"],
                    stopbits=params["stopbits"],
                    timeout=0.02,
                )
            except Exception as exc:  # noqa: BLE001
                self._ser = None
                return {"ok": False, "error": f"打开串口失败：{exc}"}
            self._config = {
                "port": params["port"],
                "baudrate": params["baudrate"],
                "parity": params["parity"],
                "bytesize": params["bytesize"],
                "stopbits": params["stopbits"],
            }
            out = self.status()
            out.update(
                {
                    "already_open": False,
                    "message": (
                        f"已打开 {params['port']} @ {params['baudrate']} "
                        f"{params['parity_label']}校验"
                    ),
                }
            )
            return out

    def close(self) -> Dict[str, Any]:
        with self._lock:
            was_open = self._is_open_locked()
            self._close_locked()
            return {
                "ok": True,
                "connected": False,
                "already_closed": not was_open,
                "message": "串口已关闭" if was_open else "串口本就未打开",
            }

    def _read_available_locked(self) -> bytes:
        try:
            waiting = int(getattr(self._ser, "in_waiting", 0) or 0)
        except Exception:
            waiting = 0
        if waiting <= 0:
            return b""
        try:
            return bytes(self._ser.read(min(waiting, _MAX_BUFFER_BYTES)) or b"")
        except Exception:
            return b""

    def _collect_locked(
        self,
        deadline: float,
        quiet_s: float,
        strategy: Optional[str] = None,
        break_on_complete: bool = False,
    ) -> bytes:
        buf = bytearray()
        last_rx: Optional[float] = None

        def _complete() -> bool:
            return bool(break_on_complete and is_frame_complete(bytes(buf), strategy))

        while True:
            chunk = self._read_available_locked()
            if chunk:
                buf.extend(chunk)
                last_rx = time.monotonic()
                if _complete():
                    break
                continue
            now = time.monotonic()
            if buf and last_rx is not None and (now - last_rx) >= quiet_s:
                break
            if now >= deadline:
                break
            try:
                one = self._ser.read(1)
            except Exception:
                break
            if one:
                buf.extend(one)
                last_rx = time.monotonic()
                if _complete():
                    break
        return bytes(buf)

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
        wait = max(0, min(int(wait_ms), 30000))
        quiet = max(0, min(int(quiet_ms), 5000))
        with self._lock:
            if not self._is_open_locked():
                return {"ok": False, "error": "串口未打开，请先调用 serial_open"}
            dropped = 0
            try:
                dropped = int(getattr(self._ser, "in_waiting", 0) or 0)
                if dropped:
                    self._ser.reset_input_buffer()
            except Exception:
                pass
            try:
                self._ser.write(payload)
                self._ser.flush()
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": f"发送失败：{exc}"}
            start = time.monotonic()
            deadline = start + wait / 1000.0
            rx = self._collect_locked(
                deadline, quiet / 1000.0, strategy=strategy, break_on_complete=True
            )
            frames = extract_frames_from_bytes(rx, strategy)
            return {
                "ok": True,
                "tx_hex": format_hex_spaced(payload),
                "rx_hex": format_hex_spaced(rx),
                "rx_byte_length": len(rx),
                "frames": [format_hex_spaced(f) for f in frames],
                "timed_out": len(rx) == 0,
                "elapsed_ms": int((time.monotonic() - start) * 1000),
                "dropped_pending_bytes": dropped,
            }

    def read(self, timeout_ms: int = 500, strategy: Optional[str] = None) -> Dict[str, Any]:
        timeout = max(0, min(int(timeout_ms), 30000))
        with self._lock:
            if not self._is_open_locked():
                return {"ok": False, "error": "串口未打开，请先调用 serial_open"}
            start = time.monotonic()
            deadline = start + timeout / 1000.0
            quiet_s = 0.05 if timeout >= 80 else 0.0
            rx = self._collect_locked(deadline, quiet_s)
            frames = extract_frames_from_bytes(rx, strategy)
            return {
                "ok": True,
                "rx_hex": format_hex_spaced(rx),
                "rx_byte_length": len(rx),
                "frames": [format_hex_spaced(f) for f in frames],
                "timed_out": len(rx) == 0,
                "elapsed_ms": int((time.monotonic() - start) * 1000),
            }


__all__ = [
    "StandaloneSerialBackend",
    "extract_frames_from_bytes",
    "format_hex_spaced",
    "is_frame_complete",
    "list_serial_ports",
    "normalize_serial_open_args",
    "normalize_serial_parity",
    "parity_label",
    "strategy_for_protocol_index",
]
