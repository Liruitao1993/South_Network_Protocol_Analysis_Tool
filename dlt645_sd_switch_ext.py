# -*- coding: utf-8 -*-
"""DL/T645-2007 扩展：山东量测开关单元下挂电表地址（DI ``02810000``）。

规范来源：
- ``协议文档/6.645协议/山东量测开关载波模块开发技术要求-正泰-v20241104.docx``
  「获取量测开关单元下挂电表地址(02810000H)」；
- ``协议文档/11.HDC协议/2024年2批HDC模块即装即采增补协议要求(山东).md``
  「设备通信协议类型」：00H 透明传输 / 02H DL/T645-2007 / 03H DL/T698.45。

数据域（``DLT645Parser.parse`` 传入前已逐字节减 33H，含前 4 字节 DI）：

    读请求：DI（4B），无数据单元
    应    答：DI（4B）+ 数量 M（1B）+ M×(通信地址 6B + 通信协议类型 1B)

6 字节通信地址为 BCD 编码、低字节在前（与 645 地址域同序）；M ≤ 32。
"""

from typing import Dict, List, Optional, Tuple

#: 获取量测开关单元下挂电表地址（文档书写序）
DI_SD_SWITCH_SUB_METERS = "02810000"

#: 单台下挂电表记录：6 字节地址 + 1 字节通信协议类型
SUB_METER_RECORD_LEN = 7

#: 规范注：电表地址数量 M ≤ 32
MAX_SUB_METERS = 32

#: 通信协议类型（山东即装即采增补规范）
PROTOCOL_TYPE_TEXT: Dict[int, str] = {
    0x00: "透明传输",
    0x02: "DL/T645-2007",
    0x03: "DL/T698.45",
}

SWITCH_DI_MAP: Dict[str, dict] = {
    DI_SD_SWITCH_SUB_METERS: {
        "name": "量测开关单元下挂电表地址",
        "unit": "",
        "data_type": "M|addr6+proto|×M",
        "length": -1,
    },
}


def merge_switch_di_map(base: Optional[dict]) -> dict:
    """把量测开关扩展 DI 并入通用 DI 表（返回新 dict，不修改入参）。"""
    merged = dict(base or {})
    for code, info in SWITCH_DI_MAP.items():
        merged[code] = dict(info)
    return merged


def is_switch_di(di_code: str) -> bool:
    """是否命中量测开关扩展 DI（大小写不敏感）。"""
    return str(di_code or "").upper() in SWITCH_DI_MAP


def _hex(data: bytes) -> str:
    return " ".join(f"{b:02X}" for b in data)


def _bcd_addr_text(raw: bytes) -> Optional[str]:
    """6 字节 BCD（低字节在前）→ 12 位连续地址；含非 BCD 半字节返回 None。"""
    if len(raw) != 6:
        return None
    digits: List[str] = []
    for byte in reversed(raw):
        hi, lo = (byte >> 4) & 0x0F, byte & 0x0F
        if hi > 9 or lo > 9:
            return None
        digits.append(f"{hi}{lo}")
    return "".join(digits)


def _protocol_text(value: int) -> str:
    return PROTOCOL_TYPE_TEXT.get(value, f"保留/未知（0x{value:02X}）")


def parse_switch_di(
    di_code: str, ctrl: int, data: bytes
) -> Tuple[List[Tuple[str, str, str, str]], str]:
    """解析 ``02810000`` 的读请求与应答数据单元。

    :param di_code: 数据标识（``02810000``）
    :param ctrl: 控制码（D7 方向位、D0~D4 功能码）
    :param data: **已减 33H** 的完整数据域（前 4 字节为 DI）
    :return: ``(rows, 名称)``；非本扩展 DI 返回 ``([], "")``
    """
    code = str(di_code or "").upper()
    info = SWITCH_DI_MAP.get(code)
    if not info:
        return [], ""

    name = info["name"]
    data = bytes(data or b"")
    rows: List[Tuple[str, str, str, str]] = [
        (
            "  └ 数据块",
            "",
            name,
            "山东量测开关载波模块技术要求 V1.0：下挂电表地址列表",
        )
    ]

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
    func = ctrl & 0x1F

    if dir_bit == 0 and func == 0x14:
        rows.append((
            "  └ 写数据请求",
            _hex(body) if body else "（无）",
            f"{len(body)} 字节",
            "该数据项在规范中为只读查询，未定义写入数据内容；不按地址列表解析",
        ))
        return rows, name

    if not body:
        if dir_bit == 0:
            rows.append((
                "  └ 数据单元",
                "",
                "无（读请求）",
                "11H 读数据请求只带 DI；应答应含 1 字节数量 M + "
                "M×(6 字节通信地址 + 1 字节协议类型)；协议类型 "
                "00H 透明传输 / 02H DL/T645-2007 / 03H DL/T698.45",
            ))
        else:
            rows.append((
                "  └ 数据单元",
                "",
                "无（应答未带数据）",
                "从站应答仅含 DI，未携带数量 M 与下挂电表记录；"
                "正常应答应含 1 字节数量 M + M×(6 字节通信地址 + 1 字节协议类型)",
            ))
        return rows, name

    count = body[0]
    payload = body[1:]
    rows.append((
        "  └ 下挂电表数量",
        f"{count:02X}H",
        f"{count} 台" if count else "0 台（无下挂）",
        f"数量 M 占 1 字节；规范注：M≤{MAX_SUB_METERS}",
    ))
    if count > MAX_SUB_METERS:
        rows.append((
            "  └ ⚠ 数量超限",
            f"{count:02X}H",
            f"{count} 台",
            f"规范要求 M≤{MAX_SUB_METERS}；以下仍按声明数量尽力解析",
        ))

    expected = count * SUB_METER_RECORD_LEN
    complete = min(count, len(payload) // SUB_METER_RECORD_LEN)
    for index in range(complete):
        start = index * SUB_METER_RECORD_LEN
        record = payload[start:start + SUB_METER_RECORD_LEN]
        addr_raw = record[:6]
        proto_type = record[6]
        addr_text = _bcd_addr_text(addr_raw)
        rows.append((
            f"  └ 下挂电表{index + 1} 通信地址",
            _hex(addr_raw),
            addr_text if addr_text is not None else "（BCD 非法）",
            "6 字节 BCD，低字节在前（与 645 地址域同序）",
        ))
        rows.append((
            f"  └ 下挂电表{index + 1} 协议类型",
            f"{proto_type:02X}H",
            _protocol_text(proto_type),
            "山东即装即采增补：00H 透明传输、02H DL/T645-2007、"
            "03H DL/T698.45、04H~FFH 保留",
        ))

    if len(payload) < expected:
        short = expected - len(payload)
        rows.append((
            "  └ ⚠ 数据域不足",
            _hex(payload),
            f"{len(payload)} 字节",
            f"按数量 M={count} 应带 {expected} 字节（每台 "
            f"{SUB_METER_RECORD_LEN} 字节：地址 6 + 协议 1），尚缺 {short} 字节",
        ))
        if complete < count:
            tail = payload[complete * SUB_METER_RECORD_LEN:]
            rows.append((
                f"  └ ⚠ 下挂电表{complete + 1}（不完整）",
                _hex(tail),
                f"{len(tail)} 字节",
                "剩余字节不足 7 字节，无法完整还原通信地址与协议类型",
            ))

    extra = len(payload) - expected
    if extra > 0:
        rows.append((
            "  └ 多余字节",
            _hex(payload[expected:]),
            f"{extra} 字节",
            "超出 M×7 的尾部数据（规范未定义，原样展示）",
        ))

    return rows, name
