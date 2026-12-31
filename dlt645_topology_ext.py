# -*- coding: utf-8 -*-
"""DL/T645-2007 扩展：台区拓扑关系识别（拓扑信号发送/识别结果记录）。

规范来源：
``协议文档/6.645协议/中国南方电网有限责任公司宽带双模通信模块（通感一体物联版）技术规范书.docx``
§5.5「台区拓扑关系识别方案扩展命令」→ §5.5.1「DL/T 645 扩展协议」。

本模块同时提供**解析**与**组帧编码**（纯逻辑，无 Qt），不重复实现 645 帧封装：

- 帧封装（地址域、控制码、+0x33 加扰、L、CS、68…16）由 :mod:`dlt645_frame_gen` 负责；
- 本模块只产出/消费 **DI 之后的数据域**，以及 DI 元数据合并。

覆盖 4 类数据标识（DI3 DI2 DI1 DI0 书写序）：

================  ==========================================================
DI                说明
================  ==========================================================
09080109          设置特征信号发送指令（写 14H，**无需密码/操作者代码**）
09080018          读取识别结果记录（读 11H 请求带 9B 数据；应答变长）
09080500          识别结果事件发生次数（BCD 3B）
09080501~090805FA 拓扑识别结果（上 1 次 ~ 上 250 次，BIN 变长）
09080700          特征信号发送记录事件次数（BCD 1B）
09080701~0908070A 特征信号发送记录（上 1 次 ~ 上 10 次，BCD 12B）
================  ==========================================================

关键口径（均按规范原文，不臆造）：

- ``09080109`` 写请求数据域 = DI(4B) + 29B 固定参数 + CODE_LEN 字节特征码，
  **不添加** DL/T645 标准写数据的 PA/密码/操作者代码（§5.5.1.1 注 d）。
  特征信号开始发送时间 6B 为 BIN 格式（秒分时日月年），全 FF 表示立即发送；
  特征位位宽 2B、开关频率 3B、高低电平脉宽 2B 均为小端 BIN。
  正常应答控制字 0x94（数据域仅 DI）；异常应答 0xD4 数据域 1B 错误码
  （0x01=异常/参数错误，0x02~0xB4=180s 倒计时剩余秒数，如 0x08=等待 8s）。
- ``09080018`` 读请求数据域 = DI(4B) + 本次数量(1B) + 起始序号(2B 小端)
  + 读取起始时间(6B BIN 秒分时日月年)；应答 = 总数量(2B 小端) + 本次个数 NUM(1B)
  + 起始序号(2B) + 起始时间(6B) + CODE_LEN(1B) + NUM×(31+CODE_LEN) 条记录。
- ``090805xx`` / ``090807xx`` 为只读召测；应答时间字段 BIN（05 类）或 BCD（07 类），
  字节序均为「秒分时日月年」（低前高后）。
- 记录内 S1/S2/SN 为 4 字节小端 IEEE754 float；每条识别记录占 31+CODE_LEN 字节
  （6 时间 + 1 相位 + 4×3 float + CODE_LEN 特征码 + 12 扩展信息）。
"""

from __future__ import annotations

import math
import struct
from typing import Any, Dict, List, Optional, Tuple

from dlt645_data_codec import bcd_pack, parse_hex
from dlt645_frame_gen import encode_addr

# ── DI 常量 ────────────────────────────────────────────────────────────────

DI_SEND_SIGNAL = "09080109"
DI_READ_RESULT = "09080018"
DI_EVENT_COUNT = "09080500"
DI_EVENT_FIRST = 0x01
DI_EVENT_LAST = 0xFA                 # 上 250 次
DI_SEND_RECORD_COUNT = "09080700"
DI_SEND_RECORD_FIRST = 0x01
DI_SEND_RECORD_LAST = 0x0A           # 上 10 次

#: 写该 DI 不需要密码/操作者代码（§5.5.1.1 注 d）
NO_AUTH_DI = frozenset({DI_SEND_SIGNAL})

#: 读请求（11H）在 DI 之后还要携带数据的 DI（§5.5.1.2）
REQ_WITH_PAYLOAD_DI = (DI_READ_RESULT,)

#: 记录固定部分长度：时间 6 + 相位 1 + S1/S2/SN 各 4 + 扩展信息 12 = 31
RECORD_FIXED_LEN = 31
MAX_CODE_LEN = 16
MAX_READ_NUM = 4
MAX_SIGNAL_BIT_WIDTH_MS = 1200
WAIT_SECONDS_MAX = 180

PHASE_TEXT = {
    0: "未知",
    1: "A相",
    2: "B相",
    3: "C相",
    4: "三相",
}

DEVICE_TYPE_TEXT = {
    0: "通信模块处理发送信号指令，不透传给发送设备（用于电能表等不具备识别功能的设备）",
    1: "通信模块不处理发送信号指令，透传给发送设备，由本体回复响应帧"
       "（用于同时具有发送和识别功能的设备）",
    2: "通信模块处理信号发送指令并发送信号，但不回复响应，模块同时透传该指令给设备，"
       "设备不发送信号，由设备回复响应帧（用于识别设备获取信号识别参数）",
}


def _event_di(n: int) -> str:
    return f"090805{n:02X}"


def _send_record_di(n: int) -> str:
    return f"090807{n:02X}"


def is_event_record_di(di_code: str) -> bool:
    code = str(di_code or "").upper()
    if len(code) != 8 or not code.startswith("090805"):
        return False
    try:
        n = int(code[6:8], 16)
    except ValueError:
        return False
    return DI_EVENT_FIRST <= n <= DI_EVENT_LAST


def is_event_count_di(di_code: str) -> bool:
    return str(di_code or "").upper() == DI_EVENT_COUNT


def is_send_record_di(di_code: str) -> bool:
    code = str(di_code or "").upper()
    if len(code) != 8 or not code.startswith("090807"):
        return False
    try:
        n = int(code[6:8], 16)
    except ValueError:
        return False
    return DI_SEND_RECORD_FIRST <= n <= DI_SEND_RECORD_LAST


# ── DI 元数据表（解析器 / 查询页 / 645 协议测试页共用同一来源）──────────────

def _build_di_map() -> Dict[str, dict]:
    out: Dict[str, dict] = {
        DI_SEND_SIGNAL: {
            "name": "设置特征信号发送指令",
            "unit": "",
            "data_type": "结构：设备类型+时间6B+位宽2B+频率3B+码长1B+码N+脉宽4B+扩展12B",
            "length": 0,
            "group": "拓扑信号发送",
            "note": "写数据 14H（无需密码/操作者代码）；正常应答 94H，异常 D4H（错误码/180s 倒计时）",
        },
        DI_READ_RESULT: {
            "name": "读取识别结果记录",
            "unit": "",
            "data_type": "结构：请求9B / 应答变长（头12B + NUM×(31+CODE_LEN)）",
            "length": 0,
            "group": "拓扑识别结果",
            "note": "读数据 11H：请求带 数量1B+起始序号2B+起始时间6B（L=13）",
        },
        DI_EVENT_COUNT: {
            "name": "识别结果事件发生次数",
            "unit": "次",
            "data_type": "XXXXXX",
            "length": 3,
            "group": "拓扑识别结果",
            "note": "BCD 3 字节（低字节在前）；只读",
        },
        DI_SEND_RECORD_COUNT: {
            "name": "特征信号发送记录事件次数",
            "unit": "次",
            "data_type": "XX",
            "length": 1,
            "group": "特征电流发送记录",
            "note": "BCD 1 字节；只读",
        },
    }
    for n in range(DI_EVENT_FIRST, DI_EVENT_LAST + 1):
        out[_event_di(n)] = {
            "name": f"拓扑识别结果（上{n}次）",
            "unit": "",
            "data_type": "结构：n1B+CODE_LEN1B+n×(31+CODE_LEN)",
            "length": 0,
            "group": "拓扑识别结果",
            "note": "识别结果事件记录（n≤4，CODE_LEN≤16，每条 31+CODE_LEN 字节）；只读",
        }
    for n in range(DI_SEND_RECORD_FIRST, DI_SEND_RECORD_LAST + 1):
        out[_send_record_di(n)] = {
            "name": f"特征信号发送记录（上{n}次）",
            "unit": "",
            "data_type": "开始时间6B+完成时间6B（BCD）",
            "length": 12,
            "group": "特征电流发送记录",
            "note": "发送设备投切特征电流的开始/完成时间（BCD 秒分时日月年）；只读",
        }
    return out


TOPOLOGY_DI_MAP: Dict[str, dict] = _build_di_map()


def merge_topology_di_map(base: Optional[dict]) -> dict:
    """把拓扑识别扩展 DI 并入通用 DI 表（返回新 dict，不修改入参）。"""
    merged = dict(base or {})
    for code, info in TOPOLOGY_DI_MAP.items():
        merged[code] = {
            "name": info["name"],
            "unit": info["unit"],
            "data_type": info["data_type"],
            "length": info["length"],
        }
    return merged


def is_topology_di(di_code: str) -> bool:
    """是否命中本扩展定义的数据标识（大小写不敏感）。"""
    return str(di_code or "").upper() in TOPOLOGY_DI_MAP


def topology_di_info(di_code: str) -> Optional[Dict[str, Any]]:
    """DI → ``{name, unit, data_type, length}``（非本扩展返回 None）。"""
    entry = TOPOLOGY_DI_MAP.get(str(di_code or "").upper())
    if not entry:
        return None
    return {
        "name": entry["name"],
        "unit": entry["unit"],
        "data_type": entry["data_type"],
        "length": entry["length"],
    }


# ── 通用小工具 ─────────────────────────────────────────────────────────────

def _hex(data: bytes) -> str:
    return " ".join(f"{b:02X}" for b in data)


def _fv(fv: Dict, name: str, default: str = "") -> str:
    v = (fv or {}).get(name, None)
    if v is None or (isinstance(v, str) and not v.strip()):
        return default
    return str(v).strip()


def _bcd_byte(value: int) -> Optional[int]:
    """0~99 → 单字节 BCD；越界返回 None。"""
    if not 0 <= value <= 99:
        return None
    return ((value // 10) << 4) | (value % 10)


def _bcd_byte_value(byte: int) -> Optional[int]:
    hi, lo = (byte >> 4) & 0x0F, byte & 0x0F
    if hi > 9 or lo > 9:
        return None
    return hi * 10 + lo


def _bcd_bytes_value(raw: bytes) -> Optional[int]:
    """低字节在前的 BCD 字节串 → 十进制整数；含非法 BCD 返回 None。"""
    if not raw:
        return None
    digits = []
    for byte in reversed(raw):
        v = _bcd_byte_value(byte)
        if v is None:
            return None
        digits.append(f"{v:02d}")
    try:
        return int("".join(digits) or "0")
    except ValueError:
        return None


def _encode_bcd_number(text: str, nbytes: int, label: str) -> bytes:
    """十进制次数（如 12）→ nbytes 字节 BCD 低字节在前；也接受裸 hex 定长字节。"""
    s = (text or "").strip().upper().replace(" ", "")
    if not s:
        s = "0"
    is_hex_raw = (
        s.lower().startswith("0x")
        or len(s) == nbytes * 2 and any(ch in "ABCDEF" for ch in s)
    )
    if is_hex_raw:
        if s.lower().startswith("0x"):
            s = s[2:]
        try:
            raw = bytes.fromhex(s.rjust(nbytes * 2, "0"))
        except ValueError:
            raise ValueError(f"{label}含非法十六进制字符：{text!r}")
        if len(raw) != nbytes:
            raise ValueError(f"{label}应为 {nbytes} 字节（当前 {len(raw)} 字节）")
        return raw
    if not s.isdigit():
        raise ValueError(f"{label}应为十进制数字（或 {nbytes * 2} 位定长 HEX）")
    if len(s) > nbytes * 2:
        raise ValueError(f"{label}超出 {nbytes} 字节 BCD 容量（最多 {nbytes * 2} 位）")
    return bcd_pack(s.zfill(nbytes * 2), nbytes, label)


# ── 时间字段（BIN / BCD，均为「秒分时日月年」）─────────────────────────────

def _split_datetime_text(text: str, label: str) -> Tuple[int, int, int, int, int, int]:
    """``YYYY-MM-DD hh:mm:ss`` → (year, month, day, hour, minute, second)。"""
    s = (text or "").strip().replace("/", "-").replace("：", ":").replace("T", " ")
    date_part, _, time_part = s.partition(" ")
    d = [p for p in date_part.split("-") if p != ""]
    t = [p for p in time_part.replace("-", ":").split(":") if p != ""]
    if len(d) != 3 or len(t) != 3:
        raise ValueError(f"{label}格式应为 YYYY-MM-DD hh:mm:ss（当前 {text!r}）")
    try:
        year = int(d[0])
        month, day = int(d[1]), int(d[2])
        hour, minute, second = int(t[0]), int(t[1]), int(t[2])
    except ValueError:
        raise ValueError(f"{label}含非数字字符（当前 {text!r}）")
    if not (1 <= month <= 12 and 1 <= day <= 31
            and 0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59
            and (0 <= year <= 99 or 1900 <= year <= 2155)):
        raise ValueError(f"{label}取值越界（当前 {text!r}）")
    return year, month, day, hour, minute, second


def _norm_year_byte(year: int, label: str) -> int:
    if 2000 <= year <= 2099:
        return year - 2000
    if 0 <= year <= 99:
        return year
    raise ValueError(f"{label}年份应在 2000~2099 或 0~99（当前 {year}）")


def _parse_bin_time_text(text: str, label: str, allow_immediate: bool = False) -> bytes:
    """时间文本/裸 hex → 6 字节 BIN（秒分时日月年）；支持立即发送（全 FF）。"""
    s = (text or "").strip()
    if allow_immediate and (not s or "立即" in s or s.upper().replace(" ", "") == "FF" * 6):
        return b"\xff" * 6
    if "-" in s or ":" in s or " " in s:
        year, month, day, hour, minute, second = _split_datetime_text(s, label)
        yy = _norm_year_byte(year, label)
        return bytes([second, minute, hour, day, month, yy])
    clean = s.replace(" ", "").replace("0x", "").replace("0X", "")
    if len(clean) != 12:
        raise ValueError(
            f"{label}应为 YYYY-MM-DD hh:mm:ss、12 位 HEX（6 字节秒分时日月年）"
            + ("、留空或 FF 表示立即发送" if allow_immediate else "")
            + f"（当前 {text!r}）")
    try:
        return bytes.fromhex(clean)
    except ValueError:
        raise ValueError(f"{label}含非法十六进制字符：{text!r}")


def _parse_bcd_time_text(text: str, label: str) -> bytes:
    """时间文本/裸 hex → 6 字节 BCD（秒分时日月年）；每字节一个 BCD 值。"""
    s = (text or "").strip()
    if "-" in s or ":" in s or " " in s:
        year, month, day, hour, minute, second = _split_datetime_text(s, label)
        yy = _norm_year_byte(year, label)
        values = (second, minute, hour, day, month, yy)
        out = bytearray()
        for v in values:
            b = _bcd_byte(v)
            if b is None:
                raise ValueError(f"{label}数值无法编码为 BCD（当前 {text!r}）")
            out.append(b)
        return bytes(out)
    clean = s.replace(" ", "").replace("0x", "").replace("0X", "")
    if len(clean) != 12:
        raise ValueError(
            f"{label}应为 YYYY-MM-DD hh:mm:ss 或 12 位 HEX（6 字节 BCD 秒分时日月年）"
            f"（当前 {text!r}）")
    try:
        return bytes.fromhex(clean)
    except ValueError:
        raise ValueError(f"{label}含非法十六进制字符：{text!r}")


def _decode_bin_time(raw: bytes) -> Optional[str]:
    if len(raw) != 6 or raw == b"\xff" * 6:
        return None
    second, minute, hour, day, month, year = raw
    if (minute > 59 or hour > 23 or not 1 <= day <= 31
            or not 1 <= month <= 12 or year > 255):
        return None
    return f"{2000 + year:04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}:{second:02d}"


def _decode_bcd_time(raw: bytes) -> Optional[str]:
    if len(raw) != 6:
        return None
    vals = [_bcd_byte_value(b) for b in raw]
    if any(v is None for v in vals):
        return None
    second, minute, hour, day, month, year = vals
    if (minute > 59 or hour > 23 or not 1 <= day <= 31
            or not 1 <= month <= 12 or year > 99):
        return None
    return f"{2000 + year:04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}:{second:02d}"


def _float_text(raw: bytes) -> Tuple[str, bool]:
    """4 字节小端 IEEE754 float → (显示文本, 是否有限值)。"""
    if len(raw) != 4:
        return "（数据不足）", False
    value = struct.unpack("<f", raw)[0]
    if math.isnan(value):
        return "NaN（非数值）", False
    if math.isinf(value):
        return ("+Inf" if value > 0 else "-Inf"), False
    text = f"{value:.6g}"
    return text, True


# ── 组帧字段模板 ───────────────────────────────────────────────────────────

def _fld(name: str, default: str = "", hint: str = "") -> Dict[str, Any]:
    return {"name": name, "type": "hex", "default": default, "hint": hint}


def _fields_send_signal() -> List[Dict]:
    return [
        _fld("设备类型", "0",
             "0=通信模块处理且不透传；1=透传给发送设备由本体回复；2=模块发送信号并透传、"
             "由设备回复响应"),
        _fld("特征信号开始发送时间", "FF FF FF FF FF FF",
             "秒分时日月年 6 字节 BIN；留空或 FF FF FF FF FF FF = 立即发送；"
             "也可填 YYYY-MM-DD hh:mm:ss"),
        _fld("特征位位宽(ms)", "600",
             "2 字节小端 BIN，单位 ms；默认 600，大于 1200 为无效值（按 600ms 处理）"),
        _fld("特征信号开关频率(0.01Hz)", "83333",
             "3 字节小端 BIN，单位 0.01Hz；默认 83333 = 833.33Hz；"
             "也可直接填 Hz（如 833.33Hz）"),
        _fld("特征码信息长度", "2",
             "CODE_LEN（≤16），默认 2；留空按特征码字节数自动"),
        _fld("特征码信息", "AAE9",
             "按发送顺序填 HEX（≤16 字节），默认 AAE9"),
        _fld("信号高电平脉宽(us)", "400",
             "2 字节小端 BIN，默认 400us（开关频率与占空比计算得出）"),
        _fld("信号低电平脉宽(us)", "800",
             "2 字节小端 BIN，默认 800us（占空比不能超过 1/2，默认 1/3）"),
        _fld("扩展信息", "",
             "12 字节预留，默认全 0；可填 ≤12 字节 HEX，不足右补 0"),
    ]


def _fields_read_result_req() -> List[Dict]:
    return [
        _fld("本次读取数量", "4", "本次读取的数量（≤4）"),
        _fld("起始序号", "1", "本次读取的起始序号（2 字节小端）"),
        _fld("读取起始时间", "2000-01-01 00:00:00",
             "秒分时日月年 6 字节 BIN；可填 YYYY-MM-DD hh:mm:ss 或 12 位 HEX"),
    ]


def _fields_read_result_rsp() -> List[Dict]:
    return [
        _fld("识别信号总数量", "0", "从读取起始时间开始统计的识别信号总数量（2 字节小端）"),
        _fld("本次回复识别信号个数", "1", "NUM（≤4）"),
        _fld("起始序号", "1", "需与读取指令一致（2 字节小端）"),
        _fld("读取起始时间", "2000-01-01 00:00:00",
             "秒分时日月年 6 字节 BIN"),
        _fld("识别信号特征码长度", "2", "CODE_LEN（≤16），与特征码信息长度相等"),
        _fld("识别结果历史记录（裸hex）", "",
             "每条 31+CODE_LEN 字节：时间6+相位1+S1/S2/SN各4+特征码N+扩展12；"
             "留空按 NUM×(31+CODE_LEN) 补 00"),
    ]


def _fields_event_record_rsp() -> List[Dict]:
    return [
        _fld("上N次识别到的信号数量", "1", "n（≤4）"),
        _fld("识别信号特征码长度", "2", "CODE_LEN（≤16）"),
        _fld("识别结果记录（裸hex）", "",
             "每条 31+CODE_LEN 字节（时间6+相位1+强度S1/S2/噪声各4+特征码N+扩展12）；"
             "留空按 n×(31+CODE_LEN) 补 00"),
    ]


def _fields_send_record_rsp() -> List[Dict]:
    return [
        _fld("发送信号开始时间", "2000-01-01 00:00:00",
             "6 字节 BCD 秒分时日月年；可填 YYYY-MM-DD hh:mm:ss 或 12 位 HEX"),
        _fld("发送信号完成时间", "2000-01-01 00:00:00",
             "6 字节 BCD 秒分时日月年；可填 YYYY-MM-DD hh:mm:ss 或 12 位 HEX"),
    ]


def build_topology_fields(di_code: str, direction: Optional[str] = None,
                          func: Optional[int] = None) -> Optional[List[Dict]]:
    """拓扑扩展 DI → 字段模板；非本扩展返回 None。

    direction/func 用于区分同一 DI 的请求/应答字段（例如 09080018 读请求与读应答
    字段不同）。未指定方向时默认按「请求/写参数」模板返回。
    """
    code = str(di_code or "").upper()
    if code not in TOPOLOGY_DI_MAP:
        return None
    is_req = (direction == "req")

    if code == DI_SEND_SIGNAL:
        if direction == "rsp" or (func == 0x14 and direction == "rsp"):
            return []
        return _fields_send_signal()

    if code == DI_READ_RESULT:
        if direction == "rsp":
            return _fields_read_result_rsp()
        return _fields_read_result_req()

    if code == DI_EVENT_COUNT:
        if is_req and func in (0x11, 0x12, None):
            return []
        return [_fld("识别结果事件发生次数（BCD）", "0",
                     "3 字节 BCD（低字节在前），如 12 填 12")]

    if is_event_record_di(code):
        if is_req and func in (0x11, 0x12, None):
            return []
        return _fields_event_record_rsp()

    if code == DI_SEND_RECORD_COUNT:
        if is_req and func in (0x11, 0x12, None):
            return []
        return [_fld("特征信号发送记录事件次数（BCD）", "0",
                     "1 字节 BCD，如 3 填 3")]

    if is_send_record_di(code):
        if is_req and func in (0x11, 0x12, None):
            return []
        return _fields_send_record_rsp()

    return []


# ── 组帧编码（DI 之后的数据域）──────────────────────────────────────────────

def _dec_int(text: str, label: str, lo: int, hi: int) -> int:
    s = (text or "").strip()
    if not s:
        raise ValueError(f"请填写{label}")
    if s.lower().startswith("0x"):
        try:
            v = int(s, 16)
        except ValueError:
            raise ValueError(f"{label}含非法十六进制字符：{text!r}")
    else:
        try:
            v = int(s, 10)
        except ValueError:
            raise ValueError(f"{label}应为十进制整数（当前 {text!r}）")
    if not lo <= v <= hi:
        raise ValueError(f"{label}应在 {lo}~{hi}（当前 {v}）")
    return v


def _encode_send_signal(fv: Dict) -> bytes:
    dev = _dec_int(_fv(fv, "设备类型", "0"), "设备类型", 0, 2)
    start_time = _parse_bin_time_text(
        _fv(fv, "特征信号开始发送时间", "FF FF FF FF FF FF"),
        "特征信号开始发送时间", allow_immediate=True)

    width_text = _fv(fv, "特征位位宽(ms)", "600")
    width = _dec_int(width_text, "特征位位宽(ms)", 0, 0xFFFF)

    freq_text = _fv(fv, "特征信号开关频率(0.01Hz)", "83333").strip()
    if freq_text.lower().endswith("hz"):
        try:
            hz = float(freq_text[:-2].strip())
        except ValueError:
            raise ValueError(f"特征信号开关频率格式非法：{freq_text!r}")
        freq = int(round(hz * 100))
    else:
        freq = _dec_int(freq_text, "特征信号开关频率(0.01Hz)", 0, 0xFFFFFF)

    code_text = _fv(fv, "特征码信息", "AAE9")
    code = parse_hex(code_text, None, "特征码信息")
    if len(code) > MAX_CODE_LEN:
        raise ValueError(f"特征码信息最多 {MAX_CODE_LEN} 字节（当前 {len(code)} 字节）")

    len_text = _fv(fv, "特征码信息长度", "")
    if len_text:
        code_len = _dec_int(len_text, "特征码信息长度", 0, MAX_CODE_LEN)
        if code_len != len(code):
            raise ValueError(
                f"特征码信息长度={code_len} 与特征码信息字节数 {len(code)} 不一致；"
                f"请清空长度让其自动取值，或补齐/删掉特征码")
    else:
        code_len = len(code)

    high = _dec_int(_fv(fv, "信号高电平脉宽(us)", "400"),
                    "信号高电平脉宽(us)", 0, 0xFFFF)
    low = _dec_int(_fv(fv, "信号低电平脉宽(us)", "800"),
                   "信号低电平脉宽(us)", 0, 0xFFFF)

    ext_text = _fv(fv, "扩展信息", "")
    ext = parse_hex(ext_text, None, "扩展信息") if ext_text else b""
    if len(ext) > 12:
        raise ValueError(f"扩展信息最多 12 字节（当前 {len(ext)} 字节）")
    ext = ext + b"\x00" * (12 - len(ext))

    return (bytes([dev]) + start_time
            + width.to_bytes(2, "little")
            + freq.to_bytes(3, "little")
            + bytes([code_len]) + code
            + high.to_bytes(2, "little")
            + low.to_bytes(2, "little")
            + ext)


def _encode_read_result_req(fv: Dict) -> bytes:
    count = _dec_int(_fv(fv, "本次读取数量", "4"), "本次读取数量", 1, MAX_READ_NUM)
    start_seq = _dec_int(_fv(fv, "起始序号", "1"), "起始序号", 0, 0xFFFF)
    start_time = _parse_bin_time_text(
        _fv(fv, "读取起始时间", "2000-01-01 00:00:00"), "读取起始时间")
    return bytes([count]) + start_seq.to_bytes(2, "little") + start_time


def _encode_read_result_rsp(fv: Dict) -> bytes:
    total = _dec_int(_fv(fv, "识别信号总数量", "0"), "识别信号总数量", 0, 0xFFFF)
    num = _dec_int(_fv(fv, "本次回复识别信号个数", "1"), "本次回复识别信号个数",
                   0, 0xFFFF)
    if num > MAX_READ_NUM:
        raise ValueError(f"本次回复识别信号个数最多 {MAX_READ_NUM}（当前 {num}）")
    start_seq = _dec_int(_fv(fv, "起始序号", "1"), "起始序号", 0, 0xFFFF)
    start_time = _parse_bin_time_text(
        _fv(fv, "读取起始时间", "2000-01-01 00:00:00"), "读取起始时间")
    code_len = _dec_int(_fv(fv, "识别信号特征码长度", "2"),
                        "识别信号特征码长度", 0, MAX_CODE_LEN)
    record_size = RECORD_FIXED_LEN + code_len
    raw_text = _fv(fv, "识别结果历史记录（裸hex）", "")
    if raw_text:
        records = parse_hex(raw_text, None, "识别结果历史记录")
        if len(records) > num * record_size:
            raise ValueError(
                f"识别结果历史记录 {len(records)} 字节超出 NUM×{record_size}"
                f"={num * record_size} 字节")
        records = records + b"\x00" * (num * record_size - len(records))
    else:
        records = b"\x00" * (num * record_size)
    return (total.to_bytes(2, "little") + bytes([num])
            + start_seq.to_bytes(2, "little") + start_time
            + bytes([code_len]) + records)


def _encode_event_record_rsp(fv: Dict) -> bytes:
    n = _dec_int(_fv(fv, "上N次识别到的信号数量", "1"),
                 "上N次识别到的信号数量", 1, MAX_READ_NUM)
    code_len = _dec_int(_fv(fv, "识别信号特征码长度", "2"),
                        "识别信号特征码长度", 0, MAX_CODE_LEN)
    record_size = RECORD_FIXED_LEN + code_len
    raw_text = _fv(fv, "识别结果记录（裸hex）", "")
    if raw_text:
        records = parse_hex(raw_text, None, "识别结果记录")
        if len(records) > n * record_size:
            raise ValueError(
                f"识别结果记录 {len(records)} 字节超出 n×{record_size}"
                f"={n * record_size} 字节")
        records = records + b"\x00" * (n * record_size - len(records))
    else:
        records = b"\x00" * (n * record_size)
    return bytes([n, code_len]) + records


def _encode_send_record_rsp(fv: Dict) -> bytes:
    start = _parse_bcd_time_text(
        _fv(fv, "发送信号开始时间", "2000-01-01 00:00:00"), "发送信号开始时间")
    end = _parse_bcd_time_text(
        _fv(fv, "发送信号完成时间", "2000-01-01 00:00:00"), "发送信号完成时间")
    return start + end


def build_topology_payload(di_code: str, fv: Dict,
                           direction: Optional[str] = None,
                           func: Optional[int] = None) -> Optional[bytes]:
    """本扩展 DI → **DI 之后**的数据域字节；非本扩展返回 None。"""
    code = str(di_code or "").upper()
    if code not in TOPOLOGY_DI_MAP:
        return None
    is_req = (direction == "req")

    if code == DI_SEND_SIGNAL:
        if direction == "rsp":
            return b""
        return _encode_send_signal(fv or {})

    if code == DI_READ_RESULT:
        if direction == "rsp":
            return _encode_read_result_rsp(fv or {})
        return _encode_read_result_req(fv or {})

    if code == DI_EVENT_COUNT:
        if is_req:
            return b""
        return _encode_bcd_number(_fv(fv, "识别结果事件发生次数（BCD）", "0"),
                                  3, "识别结果事件发生次数")

    if is_event_record_di(code):
        if is_req:
            return b""
        return _encode_event_record_rsp(fv or {})

    if code == DI_SEND_RECORD_COUNT:
        if is_req:
            return b""
        return _encode_bcd_number(_fv(fv, "特征信号发送记录事件次数（BCD）", "0"),
                                  1, "特征信号发送记录事件次数")

    if is_send_record_di(code):
        if is_req:
            return b""
        return _encode_send_record_rsp(fv or {})

    return b""


def topology_request_extra(di_code: str, fv: Dict) -> Optional[bytes]:
    """读请求（11H）在 DI 之后还要带的数据。

    - ``09080018``：返回 9 字节请求参数（数量 1 + 起始序号 2 + 起始时间 6）
    - 其余拓扑 DI：返回 ``b""``（只带 DI）
    - 非本扩展：返回 ``None``（交回标准逻辑）
    """
    code = str(di_code or "").upper()
    if code not in TOPOLOGY_DI_MAP:
        return None
    if code in REQ_WITH_PAYLOAD_DI:
        return build_topology_payload(code, fv or {}, "req", 0x11) or b""
    return b""


def topology_req_has_payload(di_code: str) -> bool:
    return str(di_code or "").upper() in REQ_WITH_PAYLOAD_DI


def topology_write_no_auth(di_code: str) -> bool:
    """写该 DI 是否**不**使用标准 PA/密码/操作者代码前缀。"""
    return str(di_code or "").upper() in NO_AUTH_DI


# ── 解析（入参 data = 已减 33H、含 4 字节 DI 的完整数据域）─────────────────

def _rows_phase(rows: List[Tuple[str, str, str, str]], phase: int) -> None:
    text = PHASE_TEXT.get(phase, f"保留/未知（{phase}）")
    rows.append((
        "  └ 所属相位",
        f"{phase:02X}H",
        text,
        "0=未知、1=A相、2=B相、3=C相、4=三相",
    ))


def _append_record_rows(rows: List[Tuple[str, str, str, str]],
                        label: str, record: bytes, code_len: int) -> None:
    """追加一条识别结果记录（31+CODE_LEN 字节）。"""
    t_raw = record[0:6]
    phase = record[6]
    s1_raw = record[7:11]
    s2_raw = record[11:15]
    sn_raw = record[15:19]
    code_raw = record[19:19 + code_len]
    ext_raw = record[19 + code_len:31 + code_len]

    t_text = _decode_bin_time(t_raw)
    rows.append((
        f"  └ {label}识别到信号时间",
        _hex(t_raw),
        t_text if t_text else f"非法时间({_hex(t_raw)})",
        "6 字节 BIN，秒分时日月年（低前高后）",
    ))
    _rows_phase(rows, phase)
    for fname, raw, hint in (
        ("信号强度S1", s1_raw, "4 字节小端 IEEE754 float，特征电流频点1幅值"),
        ("信号强度S2", s2_raw, "4 字节小端 IEEE754 float，特征电流频点2幅值"),
        ("背景噪声SN", sn_raw, "4 字节小端 IEEE754 float，线路信噪比"),
    ):
        val, ok = _float_text(raw)
        rows.append((
            f"  └ {label}{fname}",
            _hex(raw),
            val if ok else f"⚠ {val}",
            hint,
        ))
    rows.append((
        f"  └ {label}识别信号信息",
        _hex(code_raw),
        "（无）" if not code_raw else "已按顺序给出",
        f"CODE_LEN={code_len} 字节，按识别顺序传输",
    ))
    ext_zero = (not ext_raw) or all(b == 0 for b in ext_raw)
    rows.append((
        f"  └ {label}扩展信息",
        _hex(ext_raw),
        "全 0（预留）" if ext_zero else "非 0（预留扩展）",
        "12 字节预留，默认 0",
    ))


def _parse_send_signal(body: bytes, rows: List[Tuple[str, str, str, str]],
                       direction: str, func: int) -> None:
    if direction == "rsp":
        if not body:
            rows.append((
                "  └ 写数据应答",
                "0x94",
                "正常回复：执行成功",
                "控制字 0x94，数据长度为 0（§5.5.1.1 注：执行成功后回复确认帧）",
            ))
        else:
            rows.append((
                "  └ 应答数据",
                _hex(body),
                f"{len(body)} 字节",
                "规范：正常应答 94H 数据长度为 0；异常应答 D4H 长度 1（错误码）",
            ))
        return
    if func != 0x14:
        rows.append((
            "  └ 数据内容(原始)",
            _hex(body) if body else "（无）",
            f"{len(body)} 字节" if body else "无数据",
            "非写数据请求（14H）；未按发送控制指令解析",
        ))
        return
    if not body:
        rows.append((
            "  └ 写请求参数",
            "",
            "（无数据）",
            "写数据 14H 应含 设备类型/发送时间/位宽/频率/特征码/脉宽/扩展信息",
        ))
        return

    # 字段布局：设备类型1 + 时间6 + 位宽2 + 频率3 + 码长1 + 码N + 高2 + 低2 + 扩展12
    if len(body) < 1 + 6 + 2 + 3 + 1:
        rows.append((
            "  └ ⚠ 数据域不足",
            _hex(body),
            f"{len(body)} 字节",
            "至少应含 设备类型1+时间6+位宽2+频率3+码长1=13 字节",
        ))
        return
    dev = body[0]
    start_raw = body[1:7]
    width = int.from_bytes(body[7:9], "little")
    freq = int.from_bytes(body[9:12], "little")
    code_len = body[12]
    after_len = body[13:]

    desc = DEVICE_TYPE_TEXT.get(dev, f"保留/未知（{dev}）")
    rows.append((
        "  └ 设备类型",
        f"{dev:02X}H",
        f"{dev}：{desc}",
        "0=模块处理不透传 / 1=透传由本体回复 / 2=模块发送并透传、设备回复响应",
    ))
    immediate = start_raw == b"\xff" * 6
    start_text = _decode_bin_time(start_raw)
    rows.append((
        "  └ 特征信号开始发送时间",
        _hex(start_raw),
        "立即发送（FF FF FF FF FF FF）" if immediate
        else (start_text if start_text else f"非法时间({_hex(start_raw)})"),
        "6 字节 BIN，秒分时日月年（低前高后）；全 FF = 立即发送信号模式",
    ))
    width_note = "默认 600ms"
    if width > MAX_SIGNAL_BIT_WIDTH_MS:
        width_note = f"⚠ 大于 {MAX_SIGNAL_BIT_WIDTH_MS}ms 为无效值，按 600ms 处理"
    rows.append((
        "  └ 特征位位宽",
        _hex(body[7:9]),
        f"{width} ms" + ("" if width <= MAX_SIGNAL_BIT_WIDTH_MS else "（按 600ms 处理）"),
        f"2 字节小端 BIN；{width_note}",
    ))
    rows.append((
        "  └ 特征信号开关频率",
        _hex(body[9:12]),
        f"{freq / 100:.2f} Hz",
        "3 字节小端 BIN，单位 0.01Hz；默认 833.33Hz",
    ))
    rows.append((
        "  └ 特征码信息长度",
        f"{code_len:02X}H",
        f"{code_len}" + ("" if code_len <= MAX_CODE_LEN else "（⚠ 超过 16）"),
        f"CODE_LEN，默认 2，规范要求 ≤{MAX_CODE_LEN}",
    ))

    code = after_len[:code_len]
    rest = after_len[code_len:]
    rows.append((
        "  └ 特征码信息",
        _hex(code),
        "（空）" if not code else f"{len(code)} 字节，按传输顺序",
        "按传输的特征码信息顺序依次发送，默认 AAE9",
    ))
    if len(code) < code_len:
        rows.append((
            "  └ ⚠ 特征码不足",
            _hex(code),
            f"{len(code)} 字节",
            f"声明 CODE_LEN={code_len}，实际仅 {len(code)} 字节",
        ))
    if len(rest) < 2 + 2 + 12:
        rows.append((
            "  └ ⚠ 数据域不足",
            _hex(rest),
            f"{len(rest)} 字节",
            "特征码之后应含 高电平脉宽2 + 低电平脉宽2 + 扩展信息12",
        ))
    if len(rest) >= 2:
        high = int.from_bytes(rest[0:2], "little")
        rows.append((
            "  └ 信号高电平脉宽",
            _hex(rest[0:2]),
            f"{high} us",
            "2 字节小端 BIN，默认 400us（开关频率与占空比计算得出）",
        ))
    if len(rest) >= 4:
        low = int.from_bytes(rest[2:4], "little")
        rows.append((
            "  └ 信号低电平脉宽",
            _hex(rest[2:4]),
            f"{low} us",
            "2 字节小端 BIN，默认 800us；占空比不能超过 1/2，默认 1/3",
        ))
    if len(rest) >= 4 + 12:
        ext = rest[4:16]
        ext_zero = all(b == 0 for b in ext)
        rows.append((
            "  └ 扩展信息",
            _hex(ext),
            "全 0（预留）" if ext_zero else "非 0（预留扩展）",
            "12 字节预留，默认 0",
        ))
    expected_body = 13 + code_len + 2 + 2 + 12
    if len(body) > expected_body:
        rows.append((
            "  └ 多余字节",
            _hex(body[expected_body:]),
            f"{len(body) - expected_body} 字节",
            f"规范数据长度 29+CODE_LEN={29 + code_len}（DI 之后），超出部分原样展示",
        ))
    elif len(body) < expected_body:
        rows.append((
            "  └ ⚠ 数据长度不符",
            f"{len(body)} 字节",
            f"期望 {expected_body} 字节（29+CODE_LEN）",
            f"CODE_LEN={code_len}，数据域声明长度应为 29+CODE_LEN",
        ))


def _parse_read_result_req(body: bytes, rows: List[Tuple[str, str, str, str]]) -> None:
    rows.append((
        "  └ 数据单元",
        _hex(body) if body else "（无）",
        f"{len(body)} 字节",
        "读数据 11H 请求：1 字节数量 + 2 字节起始序号（小端）+ 6 字节起始时间（BIN）",
    ))
    if not body:
        return
    if len(body) < 1:
        return
    count = body[0]
    rows.append((
        "  └ 本次读取数量",
        f"{count:02X}H",
        f"{count}" + ("" if 1 <= count <= MAX_READ_NUM else "（⚠ 规范 ≤4）"),
        "1 字节 BIN；本次读取的数量（≤4 个）",
    ))
    if len(body) < 3:
        rows.append((
            "  └ ⚠ 数据域不足",
            _hex(body[1:]),
            f"{len(body) - 1} 字节",
            "缺少 2 字节起始序号",
        ))
    else:
        seq = int.from_bytes(body[1:3], "little")
        rows.append((
            "  └ 本次读取起始序号",
            _hex(body[1:3]),
            f"{seq}",
            "2 字节小端 BIN",
        ))
    if len(body) < 9:
        rows.append((
            "  └ ⚠ 数据域不足",
            _hex(body[3:] if len(body) > 3 else b""),
            f"{max(0, len(body) - 3)} 字节",
            "读取起始时间应占 6 字节（秒分时日月年 BIN）",
        ))
    else:
        t_raw = body[3:9]
        t_text = _decode_bin_time(t_raw)
        rows.append((
            "  └ 读取起始时间",
            _hex(t_raw),
            t_text if t_text else f"非法时间({_hex(t_raw)})",
            "6 字节 BIN，秒分时日月年（低前高后）",
        ))
    if len(body) > 9:
        rows.append((
            "  └ 多余字节",
            _hex(body[9:]),
            f"{len(body) - 9} 字节",
            "规范读请求数据域固定 9 字节（DI 之后）",
        ))


def _parse_read_result_rsp(body: bytes, rows: List[Tuple[str, str, str, str]]) -> None:
    if not body:
        rows.append((
            "  └ 数据单元",
            "（无）",
            "应答未带数据",
            "正常应答应含 总数量2 + NUM1 + 起始序号2 + 起始时间6 + CODE_LEN1 + 记录",
        ))
        return
    if len(body) < 12:
        rows.append((
            "  └ ⚠ 数据域不足",
            _hex(body),
            f"{len(body)} 字节",
            "应答头至少 12 字节：总数量2 + NUM1 + 起始序号2 + 起始时间6 + CODE_LEN1",
        ))
        # 仍尽量解析已有字段
        if len(body) >= 2:
            total = int.from_bytes(body[0:2], "little")
            rows.append((
                "  └ 识别信号总数量",
                _hex(body[0:2]),
                f"{total}",
                "2 字节小端 BIN",
            ))
        if len(body) >= 3:
            rows.append((
                "  └ 本次回复识别信号个数",
                f"{body[2]:02X}H",
                f"{body[2]}" + ("" if body[2] <= MAX_READ_NUM else "（⚠ 规范 ≤4）"),
                "1 字节 BIN，NUM≤4",
            ))
        return
    total = int.from_bytes(body[0:2], "little")
    num = body[2]
    start_seq = int.from_bytes(body[3:5], "little")
    start_time = body[5:11]
    code_len = body[11]
    rows.append((
        "  └ 从读取起始时间开始统计的识别信号总数量",
        _hex(body[0:2]),
        f"{total}",
        "2 字节小端 BIN",
    ))
    rows.append((
        "  └ 本次回复识别信号个数 NUM",
        f"{num:02X}H",
        f"{num}" + ("" if num <= MAX_READ_NUM else "（⚠ 规范 ≤4）"),
        "1 字节 BIN，NUM≤4",
    ))
    rows.append((
        "  └ 起始序号",
        _hex(body[3:5]),
        f"{start_seq}",
        "2 字节小端 BIN，需与读取指令中一致",
    ))
    t_text = _decode_bin_time(start_time)
    rows.append((
        "  └ 读取起始时间",
        _hex(start_time),
        t_text if t_text else f"非法时间({_hex(start_time)})",
        "6 字节 BIN，秒分时日月年",
    ))
    rows.append((
        "  └ 识别信号特征码长度",
        f"{code_len:02X}H",
        f"{code_len}" + ("" if code_len <= MAX_CODE_LEN else "（⚠ 超过 16）"),
        f"CODE_LEN≤{MAX_CODE_LEN}，与设置的特征码信息长度相等",
    ))

    record_size = RECORD_FIXED_LEN + code_len
    payload = body[12:]
    complete = min(num, len(payload) // record_size)
    for i in range(complete):
        start = i * record_size
        _append_record_rows(rows, f"识别记录{i + 1}：",
                            payload[start:start + record_size], code_len)
    expected = num * record_size
    if len(payload) < expected:
        rows.append((
            "  └ ⚠ 记录数据不足",
            _hex(payload[complete * record_size:]),
            f"{len(payload)} 字节",
            f"按 NUM={num}、CODE_LEN={code_len} 应带 {expected} 字节"
            f"（每条 {record_size} 字节），尚缺 {expected - len(payload)} 字节",
        ))
    elif len(payload) > expected:
        rows.append((
            "  └ 多余字节",
            _hex(payload[expected:]),
            f"{len(payload) - expected} 字节",
            "超出 NUM×(31+CODE_LEN) 的尾部数据（规范未定义，原样展示）",
        ))


def _parse_event_count(body: bytes, rows: List[Tuple[str, str, str, str]],
                       is_request: bool) -> None:
    if is_request and not body:
        rows.append((
            "  └ 数据单元",
            "",
            "无（读请求）",
            "读数据请求只带 DI；应答应含 3 字节 BCD 次数",
        ))
        return
    if len(body) < 3:
        rows.append((
            "  └ ⚠ 数据域不足",
            _hex(body) if body else "（无）",
            f"{len(body)} 字节",
            "识别结果事件发生次数应占 3 字节 BCD",
        ))
        return
    raw = body[0:3]
    value = _bcd_bytes_value(raw)
    rows.append((
        "  └ 识别结果事件发生次数",
        _hex(raw),
        f"{value}" + (" 次" if value is not None else "") if value is not None
        else f"（BCD 非法）{_hex(raw)}",
        "BCD 3 字节，低字节在前（如 12 → 12 00 00）",
    ))
    if len(body) > 3:
        rows.append((
            "  └ 多余字节",
            _hex(body[3:]),
            f"{len(body) - 3} 字节",
            "规范该 DI 数据域固定 3 字节",
        ))


def _parse_event_record(code: str, body: bytes,
                        rows: List[Tuple[str, str, str, str]],
                        is_request: bool) -> None:
    if is_request and not body:
        rows.append((
            "  └ 数据单元",
            "",
            "无（读请求）",
            "读数据请求只带 DI；应答应含 信号数量n + CODE_LEN + n×记录",
        ))
        return
    if not body:
        rows.append((
            "  └ 数据单元",
            "（无）",
            "应答未带数据",
            "正常应答应含 信号数量n + CODE_LEN + n×(31+CODE_LEN) 记录",
        ))
        return
    if len(body) < 2:
        rows.append((
            "  └ ⚠ 数据域不足",
            _hex(body),
            f"{len(body)} 字节",
            "至少应含 1 字节信号数量 n + 1 字节 CODE_LEN",
        ))
        return
    n = body[0]
    code_len = body[1]
    rows.append((
        "  └ 上N次识别到的信号数量 n",
        f"{n:02X}H",
        f"{n}" + ("" if 1 <= n <= MAX_READ_NUM else "（⚠ 规范 1≤n≤4）"),
        "1 字节 BIN；n≤4",
    ))
    rows.append((
        "  └ 识别信号特征码长度",
        f"{code_len:02X}H",
        f"{code_len}" + ("" if code_len <= MAX_CODE_LEN else "（⚠ 超过 16）"),
        f"CODE_LEN≤{MAX_CODE_LEN}，与设置的特征码信息长度相等",
    ))
    record_size = RECORD_FIXED_LEN + code_len
    payload = body[2:]
    complete = min(n, len(payload) // record_size)
    for i in range(complete):
        start = i * record_size
        _append_record_rows(rows, f"信号{i + 1}：",
                            payload[start:start + record_size], code_len)
    expected = n * record_size
    if len(payload) < expected:
        rows.append((
            "  └ ⚠ 记录数据不足",
            _hex(payload[complete * record_size:]),
            f"{len(payload)} 字节",
            f"按 n={n}、CODE_LEN={code_len} 应带 {expected} 字节"
            f"（每条 {record_size} 字节），尚缺 {expected - len(payload)} 字节",
        ))
    elif len(payload) > expected:
        rows.append((
            "  └ 多余字节",
            _hex(payload[expected:]),
            f"{len(payload) - expected} 字节",
            "超出 n×(31+CODE_LEN) 的尾部数据（规范未定义，原样展示）",
        ))


def _parse_send_record_count(body: bytes, rows: List[Tuple[str, str, str, str]],
                             is_request: bool) -> None:
    if is_request and not body:
        rows.append((
            "  └ 数据单元",
            "",
            "无（读请求）",
            "读数据请求只带 DI；应答应含 1 字节 BCD 次数",
        ))
        return
    if len(body) < 1:
        rows.append((
            "  └ ⚠ 数据域不足",
            "（无）",
            "0 字节",
            "特征信号发送记录事件次数应占 1 字节 BCD",
        ))
        return
    raw = body[0:1]
    value = _bcd_bytes_value(raw)
    rows.append((
        "  └ 特征信号发送记录事件次数",
        _hex(raw),
        f"{value}" + (" 次" if value is not None else "") if value is not None
        else f"（BCD 非法）{_hex(raw)}",
        "BCD 1 字节；规范上 N 次记录 N≤10",
    ))
    if len(body) > 1:
        rows.append((
            "  └ 多余字节",
            _hex(body[1:]),
            f"{len(body) - 1} 字节",
            "规范该 DI 数据域固定 1 字节",
        ))


def _parse_send_record(body: bytes, rows: List[Tuple[str, str, str, str]],
                       is_request: bool) -> None:
    if is_request and not body:
        rows.append((
            "  └ 数据单元",
            "",
            "无（读请求）",
            "读数据请求只带 DI；应答应含 开始时间6B + 完成时间6B（BCD）",
        ))
        return
    if len(body) < 12:
        rows.append((
            "  └ ⚠ 数据域不足",
            _hex(body) if body else "（无）",
            f"{len(body)} 字节",
            "特征信号发送记录应占 12 字节（开始时间6 + 完成时间6，BCD）",
        ))
        return
    start_raw = body[0:6]
    end_raw = body[6:12]
    start_text = _decode_bcd_time(start_raw)
    end_text = _decode_bcd_time(end_raw)
    rows.append((
        "  └ 发送设备发送信号开始时间",
        _hex(start_raw),
        start_text if start_text else f"（BCD 非法/越界）{_hex(start_raw)}",
        "6 字节 BCD，秒分时日月年（低前高后）",
    ))
    rows.append((
        "  └ 发送设备发送信号完成时间",
        _hex(end_raw),
        end_text if end_text else f"（BCD 非法/越界）{_hex(end_raw)}",
        "6 字节 BCD，秒分时日月年（低前高后）",
    ))
    if len(body) > 12:
        rows.append((
            "  └ 多余字节",
            _hex(body[12:]),
            f"{len(body) - 12} 字节",
            "规范该 DI 数据域固定 12 字节",
        ))


def parse_topology_di(di_code: str, ctrl: int, data: bytes
                      ) -> Tuple[List[Tuple[str, str, str, str]], str]:
    """解析拓扑扩展 DI 的请求/应答数据域。

    :param di_code: 数据标识（书写序 8 位，如 ``09080109``）
    :param ctrl: 控制码（D7 方向位、D6 异常位、D4~D0 功能码）
    :param data: **已减 33H** 的完整数据域（前 4 字节为 DI）
    :return: ``(rows, 名称)``；非本扩展返回 ``([], "")``
    """
    code = str(di_code or "").upper()
    info = TOPOLOGY_DI_MAP.get(code)
    if not info:
        return [], ""
    name = info["name"]
    data = bytes(data or b"")
    rows: List[Tuple[str, str, str, str]] = [(
        "  └ 数据块",
        "",
        name,
        "南网宽带双模（通感一体物联版）技术规范书 §5.5.1 DL/T 645 扩展协议",
    )]
    if len(data) < 4:
        rows.append((
            "  └ ⚠ 数据域不足",
            _hex(data),
            f"{len(data)} 字节",
            "数据域至少应含 4 字节数据标识 DI",
        ))
        return rows, name

    body = data[4:]
    dir_bit = (ctrl >> 7) & 1
    is_err = bool(ctrl & 0x40)
    func = ctrl & 0x1F
    direction = "rsp" if dir_bit else "req"

    if is_err:
        rows.append((
            "  └ 异常应答",
            _hex(body),
            f"{len(body)} 字节",
            "D6=1 异常应答",
        ))
        return rows, name

    if code == DI_SEND_SIGNAL:
        _parse_send_signal(body, rows, direction, func)
    elif code == DI_READ_RESULT:
        if direction == "req":
            _parse_read_result_req(body, rows)
        else:
            _parse_read_result_rsp(body, rows)
    elif code == DI_EVENT_COUNT:
        _parse_event_count(body, rows, direction == "req")
    elif is_event_record_di(code):
        _parse_event_record(code, body, rows, direction == "req")
    elif code == DI_SEND_RECORD_COUNT:
        _parse_send_record_count(body, rows, direction == "req")
    elif is_send_record_di(code):
        _parse_send_record(body, rows, direction == "req")
    return rows, name


def di_summary() -> str:
    """DI 表规模摘要（测试/自检用）。"""
    return f"拓扑识别扩展 DI 共 {len(TOPOLOGY_DI_MAP)} 条"


__all__ = [
    "DI_EVENT_COUNT",
    "DI_EVENT_FIRST",
    "DI_EVENT_LAST",
    "DI_READ_RESULT",
    "DI_SEND_RECORD_COUNT",
    "DI_SEND_RECORD_FIRST",
    "DI_SEND_RECORD_LAST",
    "DI_SEND_SIGNAL",
    "MAX_CODE_LEN",
    "MAX_READ_NUM",
    "NO_AUTH_DI",
    "PHASE_TEXT",
    "REQ_WITH_PAYLOAD_DI",
    "TOPOLOGY_DI_MAP",
    "build_topology_fields",
    "build_topology_payload",
    "di_summary",
    "is_event_count_di",
    "is_event_record_di",
    "is_send_record_di",
    "is_topology_di",
    "merge_topology_di_map",
    "parse_topology_di",
    "topology_di_info",
    "topology_req_has_payload",
    "topology_request_extra",
    "topology_write_no_auth",
]
