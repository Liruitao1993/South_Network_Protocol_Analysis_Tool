# -*- coding: utf-8 -*-
"""南网21（Q/CSG 1XXXXXX.1-2021）数据项的通用解码（纯逻辑，无 Qt）。

与 ``dlt645_csg21_di.py``（生成物，仅放数据）配套：
  * 单值数据项：按「数据格式」推出每值字节数，**按实际字节数平分点数**（曲线/冻结族常见多点）；
  * 多值/记录类：按 ``fields`` 顺序逐字段推进，剩余字节单独标「⚠ 多余字节」。

设计原则（同 AGENTS §8 陷阱 23/48）：解不出的形态给原因 + 原始 HEX，绝不编造值。
"""
import re
from typing import List, Optional, Tuple

Row = Tuple[str, str, str, str]  # (名称, 原始值, 解析值, 说明)

FMT_NUM_RE = re.compile(r"^([XN]+)(?:\.([XN]+))?$", re.IGNORECASE)
FMT_BS_RE = re.compile(r"^BS(\d{1,3})$", re.IGNORECASE)
FMT_OPER_RE = re.compile(r"^C0C1C2C3$", re.IGNORECASE)


def _as_int(value) -> int:
    """安全转 int：生成物里的 length 可能是字符串或脏值，

    解析不能被它打崩（``decode_body`` 在 ``parse()`` 主路径上，抛异常 = 整帧解析失败）。
    """
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def fmt_shape(fmt: str) -> Optional[Tuple[int, int, int]]:
    """由数据格式串推出 (位数, 小数位, 每值字节数)；不认识的格式返回 None。"""
    s = re.sub(r"\s+", "", fmt or "").upper()
    if not s:
        return None
    bs = FMT_BS_RE.match(s)
    if bs:
        bits = int(bs.group(1))
        return bits, 0, (bits + 7) // 8
    m = FMT_NUM_RE.match(s)
    if not m:
        return None
    digits = len(m.group(1)) + len(m.group(2) or "")
    decimals = len(m.group(2) or "")
    return digits, decimals, (digits + 1) // 2


def bcd_int(data: bytes) -> Optional[int]:
    """BCD 字节串 → 整数（低字节在前，与 645 数据域一致）；非法半字节返回 None。"""
    value = 0
    for b in reversed(data):
        hi, lo = b >> 4, b & 0x0F
        if hi > 9 or lo > 9:
            return None
        value = value * 100 + hi * 10 + lo
    return value


def format_number(value: int, decimals: int) -> str:
    """把整数按小数位排版（不丢前导 0，如 0.12 而不是 .12）。"""
    if decimals <= 0:
        return str(value)
    s = str(value).rjust(decimals + 1, "0")
    return f"{s[:-decimals]}.{s[-decimals:]}"


def decode_time_tag(data: bytes, fmt: str) -> Optional[str]:
    """YYMMDDhhmm(ss) 时标（线序 ss mm hh DD MM YY）；data 可含 5 或 6 字节。"""
    s = re.sub(r"\s+", "", fmt or "").upper()
    if not s.startswith("YY"):
        return None
    names = [c for c in s if c.isalpha()]
    if len(data) < 5:
        return None
    vals = data[: len(data)]
    for b in vals[:5]:
        if (b >> 4) > 9 or (b & 0x0F) > 9:
            return None
    ss = vals[0] if len(vals) >= 6 else 0
    mm = vals[1]
    hh = vals[2]
    day = vals[3]
    mon = vals[4]
    year = vals[5] if len(vals) >= 6 else 0
    with_seconds = "S" in names or len(vals) >= 6
    text = f"20{year:02X}-{mon:02X}-{day:02X} {hh:02X}:{mm:02X}"
    if with_seconds:
        text += f":{ss:02X}"
    return text


def decode_one(data: bytes, fmt: str, unit: str = "") -> Optional[str]:
    """解码单个值；不支持/非法返回 None（调用方回退原始 HEX）。"""
    if not data:
        return None
    s = re.sub(r"\s+", "", fmt or "").upper()
    if FMT_OPER_RE.match(s):
        digits = bcd_int(data)
        if digits is None:
            return data.hex().upper()
        return f"{digits:08d}（操作者代码）"
    if s.startswith("YY"):
        tag = decode_time_tag(data, s)
        return tag
    if s.startswith("BS"):
        shape = fmt_shape(s)
        bits = shape[0] if shape else 0
        text = "".join(f"{b:08b}" for b in data[: (bits + 7) // 8])
        return f"二进制({bits}位)：{text}"
    shape = fmt_shape(s)
    if shape is None:
        return None
    _, decimals, _ = shape
    value = bcd_int(data)
    if value is None:
        return None
    return format_number(value, decimals) + (f" {unit}" if unit else "")


def decode_body(body: bytes, item: Optional[dict]) -> List[Row]:
    """按南网21 条目解码上行数据体；无法解码返回空列表（调用方走既有路径）。"""
    if not body or not isinstance(item, dict):
        return []
    fields = item.get("fields") or []
    if fields:
        return _decode_record(body, fields)
    return _decode_single(body, item)


def _decode_single(body: bytes, item: dict) -> List[Row]:
    fmt = item.get("data_type") or ""
    unit = item.get("unit") or ""
    shape = fmt_shape(fmt)
    if shape is None:
        return []
    per = shape[2]
    if per <= 0 or len(body) % per:
        return [("⚠ 数据长度与格式不符", body.hex().upper(), "",
                f"格式 {fmt} 每值 {per} 字节，实际 {len(body)} 字节")]
    points = len(body) // per
    rows: List[Row] = []
    for idx in range(points):
        chunk = body[idx * per:(idx + 1) * per]
        text = decode_one(chunk, fmt, unit)
        label = "数据值" if points == 1 else f"数据值 {idx + 1}/{points}"
        note = f"{item.get('name','')}；格式 {fmt}" + (f"；单位 {unit}" if unit else "")
        if text is None:
            rows.append((label, chunk.hex().upper(), chunk.hex().upper(),
                         note + "；按格式解码失败，显示原始 hex"))
        else:
            rows.append((label, chunk.hex().upper(), text, note))
    if points > 1:
        rows.insert(0, ("解析点数", str(points), str(points),
                        f"按「{fmt}」每值 {per} 字节推算（{len(body)} 字节）"))
    return rows


def _decode_record(body: bytes, fields: List[dict]) -> List[Row]:
    # 文档把「总 + 费率1..N」也写成多行名称，但同一数据项下每值长度相同、
    # 实际字节数按需要（常见只回总或前几个费率）⇒ 长度对不上时按「同格式重复」切。
    lengths = [_as_int(f.get("length")) for f in fields]
    total = sum(lengths)
    if lengths and len(set(lengths)) == 1 and lengths[0] > 0 and len(body) != total:
        per = lengths[0]
        if len(body) % per:
            return [("⚠ 数据长度与字段表不符", body.hex().upper(), "",
                    "字段合计 {} 字节、每值 {} 字节，实际 {} 字节".format(total, per, len(body)))]
        points = len(body) // per
        rows: List[Row] = [("解析点数", str(points), str(points),
                            "按「同格式重复」每值 {} 字节推算（字段表定义 {} 个名称，实际 {} 点）".format(
                                per, len(fields), points))]
        for idx in range(points):
            spec = fields[idx % len(fields)]
            chunk = body[idx * per:(idx + 1) * per]
            text = decode_one(chunk, spec.get("data_type") or "", spec.get("unit") or "")
            label = "{} {}/{}".format(spec.get("name") or "数据值", idx + 1, points) if points > 1 else (spec.get("name") or "数据值")
            rows.append((label, chunk.hex().upper(), text if text else chunk.hex().upper(),
                         "格式 {}；{} 字节".format(spec.get("data_type") or "未定", per)))
        return rows
    rows = []
    offset = 0
    for spec in fields:
        n = _as_int(spec.get("length"))
        chunk = body[offset: offset + n] if n > 0 else b""
        if n > 0 and len(chunk) < n:
            rows.append((f"⚠ {spec.get('name') or '字段'}（长度不足）", chunk.hex().upper(), "",
                         f"声明 {n} 字节，剩余 {len(chunk)} 字节"))
            offset = len(body)
            break
        text = decode_one(chunk, spec.get("data_type") or "", spec.get("unit") or "")
        note = f"格式 {spec.get('data_type') or '未定'}；{n} 字节"
        if spec.get("unit"):
            note += f"；单位 {spec['unit']}"
        rows.append((spec.get("name") or "（未命名字段）", chunk.hex().upper(),
                     text if text else chunk.hex().upper(), note))
        offset += n
    if offset < len(body):
        rest = body[offset:]
        rows.append(("⚠ 多余字节", rest.hex().upper(), "",
                     f"字段声明合计 {offset} 字节，实际 {len(body)} 字节"))
    return rows
