# -*- coding: utf-8 -*-
"""南网本地接口测试 —— 帧生成与结构头提取（纯逻辑，无 Qt）。

发送帧的组装全部复用主项目的 ProtocolFrameGenerator（字段 schema 单源）；
本模块只补三件事：
  1. 把用例 JSON 的 {param} 解析成组帧字段/地址/序列号；
  2. 生成集中器时间应答的 BCD 时间载荷（schema 只覆盖下行请求形态）；
  3. 用文档化的固定偏移提取帧头（AFN/SEQ/DI/DIR/PRM），供匹配与断言使用；
     完整语义解析仍交给主项目 ProtocolFrameParser。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Mapping, Optional

from .catalog import CatalogError, resolve_value


@dataclass
class BuiltFrame:
    data: bytes
    seq: int
    di: str

    @property
    def hex(self) -> str:
        return self.data.hex().upper()


@dataclass
class Header:
    ctrl: int
    add: int
    dir: int
    prm: int
    afn: int
    seq: int
    di: str
    di_int: int
    length: int
    len_ok: bool
    cs_ok: bool
    end_ok: bool
    complete: bool

    def summary(self) -> str:
        return (
            f"AFN={self.afn:02X} SEQ={self.seq:02X} DI={self.di} "
            f"DIR={self.dir} PRM={self.prm} ADD={self.add}"
        )


_GENERATOR = None


def _generator():
    global _GENERATOR
    if _GENERATOR is None:
        from send_frame_lib import ProtocolFrameGenerator
        _GENERATOR = ProtocolFrameGenerator()
    return _GENERATOR


def di_to_key(di: str):
    """E8020101 / E8 02 01 01 -> (0xE8, 0x02, 0x01, 0x01)（ProtocolFrameGenerator 的键）。"""

    text = str(di).replace(" ", "").upper()
    if len(text) != 8:
        raise CatalogError(f"DI 必须是 8 位十六进制：{di!r}")
    try:
        value = int(text, 16)
    except ValueError as exc:
        raise CatalogError(f"DI 不是十六进制：{di!r}") from exc
    return ((value >> 24) & 0xFF, (value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF)


def _normalize_di(value: Any) -> str:
    text = str(value).replace(" ", "").upper()
    if len(text) == 8 and all(ch in "0123456789ABCDEF" for ch in text):
        return text
    raise CatalogError(f"非法 DI：{value!r}")


def _addr_bytes(value: Any) -> bytes:
    text = str(value).replace(" ", "")
    if len(text) != 12:
        raise CatalogError(f"地址必须是 12 位十六进制：{value!r}")
    try:
        return bytes.fromhex(text)
    except ValueError as exc:
        raise CatalogError(f"地址不是十六进制：{value!r}") from exc


def _bcd(value: int) -> int:
    value = int(value) % 100
    return ((value // 10) << 4) | (value % 10)


def build_time_payload(params: Mapping[str, Any], now_ms: Optional[float] = None) -> bytes:
    """生成集中器时间应答载荷：秒/分/时/日/月/年（各 1 字节 BCD，共 6 字节）。"""

    fixed = str(params.get("test_time", "") or "").strip()
    if fixed:
        try:
            dt = datetime.strptime(fixed, "%Y-%m-%d %H:%M:%S")
        except ValueError as exc:
            raise CatalogError(f"test_time 格式非法：{fixed!r}") from exc
    elif now_ms is not None:
        dt = datetime.fromtimestamp(float(now_ms) / 1000.0)
    else:
        dt = datetime.now()
    return bytes([
        _bcd(dt.second), _bcd(dt.minute), _bcd(dt.hour),
        _bcd(dt.day), _bcd(dt.month), _bcd(dt.year),
    ])


def build_frame(frame_spec: Mapping[str, Any], params: Mapping[str, Any],
                saved: Optional[Mapping[str, Any]] = None,
                auto_seq: Optional[int] = None,
                now_ms: Optional[float] = None) -> BuiltFrame:
    """按用例 frame 规格生成完整帧。

    frame 规格键：
      di (8 hex), fields (schema 字段值), payload_hex (显式载荷 HEX 覆盖),
      time_payload (True=生成集中器时间应答载荷), dir/prm/add_flag,
      src_addr/dst_addr (正常顺序的 12 hex 地址), seq ("auto" 或整数),
      seq_from (引用已保存帧的序列号，用于应答)。
    """

    spec = resolve_value(dict(frame_spec), params)
    saved = saved or {}
    di = _normalize_di(spec.get("di"))
    key = di_to_key(di)
    gen = _generator()

    if spec.get("payload_hex") is not None:
        try:
            data = bytes.fromhex(str(spec["payload_hex"]).replace(" ", ""))
        except ValueError as exc:
            raise CatalogError("payload_hex 不是合法十六进制") from exc
    elif spec.get("time_payload"):
        data = build_time_payload(params, now_ms)
    else:
        fields = spec.get("fields") or {}
        if not isinstance(fields, dict):
            raise CatalogError("frame.fields 必须是对象")
        data = gen.generate_data(key, fields)

    if "seq_from" in spec:
        ref = str(spec["seq_from"])
        if ref not in saved:
            raise CatalogError(f"seq_from 引用了尚未保存的帧：{ref!r}")
        seq = int(saved[ref].seq)
    elif "seq" in spec:
        raw_seq = spec["seq"]
        if raw_seq == "auto":
            if auto_seq is None:
                raise CatalogError("seq=auto 需要引擎提供自动序列号")
            seq = int(auto_seq)
        else:
            seq = int(raw_seq)
    else:
        seq = int(auto_seq) if auto_seq is not None else 0

    add_flag = int(spec.get("add_flag", 0))
    src = _addr_bytes(spec.get("src_addr") or params.get("master_addr") or "000000000000")
    dst = _addr_bytes(spec.get("dst_addr") or params.get("slave_addr") or "000000000000")
    dir_flag = int(spec.get("dir", 0))
    prm = int(spec.get("prm", 1))

    frame = gen._build_frame(
        key[0], key[1], key[2], key[3],
        src_addr=src, dst_addr=dst, data=data,
        dir_flag=dir_flag, prm=prm, add_flag=add_flag, seq=seq,
    )
    return BuiltFrame(data=frame, seq=seq, di=di)


def build_confirm_reply(seq: int, wait_time: int = 0) -> bytes:
    """集中器侧对模块上报/请求的确认应答：C=0x40、AFN=00、DI=E8 01 00 01、2 字节等待时间。"""

    gen = _generator()
    return gen._build_frame(
        0xE8, 0x01, 0x00, 0x01,
        data=int(wait_time).to_bytes(2, "big"),
        dir_flag=0, prm=1, add_flag=0, seq=int(seq),
    )


def extract_header(frame: bytes) -> Optional[Header]:
    """提取结构头；帧头不足/不是 68 帧返回 None。不依赖语义解析器，坏帧也能被识别。"""

    data = bytes(frame or b"")
    if len(data) < 4 or data[0] != 0x68:
        return None
    ctrl = data[3]
    add = (ctrl >> 5) & 1
    # ADD=1 时地址域为「源地址 6 字节 + 目的地址 6 字节」共 12 字节
    base = 4 + 12 * add
    if len(data) < base + 6:
        return None
    afn = data[base]
    seq = data[base + 1]
    di_int = int.from_bytes(data[base + 2:base + 6], "little")
    di = f"{di_int:08X}"
    length = int.from_bytes(data[1:3], "little")
    cs_ok = len(data) >= 2 and (sum(data[3:-2]) & 0xFF) == data[-2]
    end_ok = len(data) >= 1 and data[-1] == 0x16
    len_ok = len(data) == length
    return Header(
        ctrl=ctrl, add=add, dir=(ctrl >> 7) & 1, prm=(ctrl >> 6) & 1,
        afn=afn, seq=seq, di=di, di_int=di_int, length=length,
        len_ok=len_ok, cs_ok=cs_ok, end_ok=end_ok,
        complete=bool(len_ok and cs_ok and end_ok),
    )


def hex_spaced(data: bytes) -> str:
    return " ".join(f"{b:02X}" for b in bytes(data or b""))


def describe_frame(frame: bytes) -> str:
    """日志/证据里的一行摘要（结构头，不展开业务字段）。"""

    header = extract_header(frame)
    if header is None:
        return f"非南网帧/帧头不完整（{len(bytes(frame or b''))} 字节）"
    flags = ""
    if not header.complete:
        flags = " [不完整]" if not header.len_ok else ""
        if not header.cs_ok:
            flags += " [校验和错误]"
        if not header.end_ok:
            flags += " [结束符错误]"
    return header.summary() + flags
