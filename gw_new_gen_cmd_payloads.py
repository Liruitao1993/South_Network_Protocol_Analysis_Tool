# -*- coding: utf-8 -*-
"""
国网新一代双模通信互联互通 应用层命令帧业务数据单元解析
依据《双模通信互联互通技术规范 第4-3部分：应用层通信协议》

报文ID含义依赖方向(上行/下行):
  - 同一报文ID，上行和下行可能有不同业务含义
  - 例如 0x0011: 下行=查询从节点主动注册, 上行=从节点注册结果上报
"""
from typing import List, Tuple, Optional


def _hex(data: bytes) -> str:
    return ' '.join(f'{b:02X}' for b in data)


def _uint16_le(data: bytes, offset: int) -> int:
    if offset + 2 > len(data):
        return 0
    return int.from_bytes(data[offset:offset + 2], 'little')


def _uint32_le(data: bytes, offset: int) -> int:
    if offset + 4 > len(data):
        return 0
    return int.from_bytes(data[offset:offset + 4], 'little')


def _bcd_time(data: bytes, offset: int) -> Tuple[str, str]:
    """解析 BCD 时间（秒在低位）"""
    if offset + 6 > len(data):
        return "", ""
    raw_bytes = data[offset:offset + 6]
    raw = _hex(raw_bytes)
    dt = raw_bytes[::-1]
    bcd = ''.join(f'{b:02X}' for b in dt)
    if len(bcd) == 12 and all(c in '0123456789' for c in bcd):
        parsed = f"20{bcd[0:2]}-{bcd[2:4]}-{bcd[4:6]} {bcd[6:8]}:{bcd[8:10]}:{bcd[10:12]}"
    else:
        parsed = f"非标准BCD: {raw}"
    return raw, parsed


def _bcd_time_ymd(data: bytes, offset: int) -> Tuple[str, str]:
    """解析 4-3 表45/46 冻结时刻（BCD，小端字节序：秒在低位，显示 YY-MM-DD HH:MM:SS）"""
    if offset + 6 > len(data):
        return "", ""
    raw_bytes = data[offset:offset + 6]
    raw = _hex(raw_bytes)
    bcd = ''.join(f'{b:02X}' for b in reversed(raw_bytes))
    if all(c in '0123456789' for c in bcd):
        parsed = (f"20{bcd[0:2]}-{bcd[2:4]}-{bcd[4:6]} "
                  f"{bcd[6:8]}:{bcd[8:10]}:{bcd[10:12]}")
    else:
        parsed = f"非标准BCD: {raw}"
    return raw, parsed


def _ver_hdr(payload: bytes) -> Tuple[int, int, int]:
    """解析 6bit 协议版本号 + 6bit 报文头长度（4-3 通用报文头前 1.5 字节）。

    报文头长度 = 字节0 D[7:6]（低 2 位）| 字节1 D[3:0]（高 4 位）<< 2。
    """
    b0 = payload[0]
    b1 = payload[1]
    version = b0 & 0x3F
    hdr_len = ((b1 & 0x0F) << 2) | ((b0 >> 6) & 0x03)
    return version, hdr_len, b1


def _len12(nibble_byte: int, high_byte: int) -> int:
    """解析 12bit 长度：低 4 位在前一字节高半字节，高 8 位在后一字节。"""
    return ((nibble_byte >> 4) & 0x0F) | (high_byte << 4)


def _bcd2_value(raw2: bytes, decimals: int) -> str:
    """2 字节 BCD 数值（高字节在前，如 22 05 → 220.5）→ 带小数点字符串。"""
    if len(raw2) < 2:
        return ""
    digits = f"{raw2[0]:02X}{raw2[1]:02X}"
    if not all(c in '0123456789' for c in digits):
        return f"非BCD({_hex(raw2)})"
    if decimals <= 0:
        return str(int(digits))
    return f"{int(digits[:-decimals])}.{digits[-decimals:]}"


def _bcd_byte_str(value: int) -> str:
    hi, lo = (value >> 4) & 0x0F, value & 0x0F
    if hi <= 9 and lo <= 9:
        return f"{hi}{lo}"
    return f"非BCD(0x{value:02X})"


def _mac_addr(data: bytes, offset: int) -> Tuple[str, str]:
    """解析 6 字节 MAC 地址"""
    if offset + 6 > len(data):
        return "", ""
    addr = data[offset:offset + 6]
    raw = _hex(addr)
    colon = ':'.join(f'{b:02X}' for b in addr)
    return raw, colon


def _meter_addr(data: bytes, offset: int) -> Tuple[str, str]:
    """解析 6 字节电能表表号地址（低字节在前，显示时逆序）"""
    if offset + 6 > len(data):
        return "", ""
    addr = data[offset:offset + 6]
    raw = _hex(addr)
    colon = ':'.join(f'{b:02X}' for b in reversed(addr))
    return raw, colon


# ── 通用工具：追加字段 ──
def _f(table: list, name: str, raw: str, parsed: str, desc: str, start: int, end: int):
    table.append((name, raw, parsed, desc, start, end))


def _remaining(table: list, data: bytes, offset: int, base_offset: int):
    if offset < len(data):
        rem = data[offset:]
        _f(table, "剩余数据", _hex(rem), f"{len(rem)}字节", "未解析数据",
           base_offset + offset, base_offset + len(data) - 1)


def _insufficient(table: list, data: bytes, offset: int, need: int,
                  label: str, base_offset: int) -> None:
    """统一输出截断/数据不足行，保证子解析器对短输入给出可读原因。"""
    avail = max(len(data) - offset, 0)
    raw = _hex(data[offset:]) if offset < len(data) else ""
    _f(table, f"❌ {label}数据不足", raw, f"需要{need}字节，实际{avail}字节", "",
       base_offset + offset, base_offset + max(len(data) - 1, offset))


# ── 协议常量 ──
_PROTOCOL_TYPE_MAP = {
    0x00: "透明传输",
    0x01: "DL/T 645-1997",
    0x02: "DL/T 645-2007",
    0x03: "DL/T 698.45",
}

_DEVICE_TYPE_MAP = {
    1: "抄控器",
    2: "终端本地通信单元",
    3: "单相电表通信单元",
    4: "中继器",
    5: "II型采集器",
    6: "I型采集器单元",
    7: "三相电表通信单元",
}

_PRODUCT_TYPE_MAP = {
    0: "电能表",
    1: "I型采集器",
    2: "II型采集器",
}

# 表14 即装即采事件：设备通信协议类型为专用枚举（0x01 保留，
# 与通用报文头表3/表16 的 0x01=DL/T645-1997 不同）。
_EVENT_PROTOCOL_TYPE_MAP = {
    0x00: "透明传输",
    0x02: "DL/T 645-2007",
    0x03: "DL/T 698.45",
}

_UPGRADE_STATUS_MAP = {
    0: "空闲态",
    1: "接收进行态",
    2: "接收完成态",
    3: "升级进行态",
    4: "试运行态",
}

_SITE_INFO_ELEM_MAP = {
    0x00: "厂商编号(2B ASCII)",
    0x01: "版本信息(2B BCD)",
    0x02: "Bootloader(1B BIN)",
    0x03: "CRC-32(4B)",
    0x04: "文件长度(4B)",
    0x05: "产品类型",
}


def _site_info_elem_value(elem_id: int, elem_data: bytes) -> Tuple[str, str]:
    """表23/表26/表27 信息列表元素值解析，返回 (解析值, 说明)。"""
    if elem_id == 0x00:
        if len(elem_data) == 2:
            try:
                return elem_data.decode('ascii'), "厂商编号(2字节ASCII)"
            except Exception:
                pass
        return _hex(elem_data), "厂商编号需2字节ASCII，长度/编码不符，按原始字节显示"
    if elem_id == 0x01:
        if len(elem_data) == 2:
            return (f"硬件版本={_bcd_byte_str(elem_data[0])} "
                    f"软件版本={_bcd_byte_str(elem_data[1])}"), \
                   "版本信息(2字节BCD，硬件/软件版本各1字节)"
        return _hex(elem_data), "版本信息需2字节BCD，长度不符，按原始字节显示"
    if elem_id == 0x02:
        if len(elem_data) == 1:
            return str(elem_data[0]), "Bootloader版本(1字节BIN)"
        return _hex(elem_data), "Bootloader需1字节BIN，长度不符，按原始字节显示"
    if elem_id == 0x03:
        if len(elem_data) == 4:
            return f"0x{_uint32_le(elem_data, 0):08X}", "CRC-32(4字节小端)"
        return _hex(elem_data), "CRC-32需4字节，长度不符，按原始字节显示"
    if elem_id == 0x04:
        if len(elem_data) == 4:
            return f"{_uint32_le(elem_data, 0)}字节", "文件长度(4字节小端)"
        return _hex(elem_data), "文件长度需4字节，长度不符，按原始字节显示"
    if elem_id == 0x05:
        if len(elem_data) == 1:
            return (_PRODUCT_TYPE_MAP.get(elem_data[0], f"保留({elem_data[0]})"),
                    "产品类型")
        return _hex(elem_data), "产品类型需1字节，长度不符，按原始字节显示"
    return _hex(elem_data), "规范未定义该元素ID内部格式，按原始字节显示"


# ═══════════════════════════════════════════════════════════
# 公共报文头解析（按协议文档精确实现）
# ═══════════════════════════════════════════════════════════

def _parse_header_meter_down(payload: bytes, base_offset: int) -> Tuple[int, list]:
    """抄表下行报文头(表3): 8字节
    字节0: 协议版本(6b) + 报文头长度低2位(2b)
    字节1: 报文头长度高4位(4b) + 未应答重试(1b) + 否认重试(1b) + 最大重试次数(2b)
    字节2: 规约类型(低4b) + 转发数据长度低4位(高4b)
    字节3: 转发数据长度高8位
    字节4-5: 报文序号(16b, 小端序)
    字节6: 设备超时时间(8b)
    字节7: 选项字(8b)

    转发数据长度(12bit) = payload[2]高4位(低4位) | payload[3](高8位) << 4
    """
    table = []
    if len(payload) < 8:
        return 0, table
    version, hdr_len, b1 = _ver_hdr(payload)
    retry_no_resp = (b1 >> 4) & 0x01
    retry_deny = (b1 >> 5) & 0x01
    max_retry = (b1 >> 6) & 0x03
    b2 = payload[2]
    proto_type = b2 & 0x0F
    b3 = payload[3]
    data_len = _len12(b2, b3)
    seq = _uint16_le(payload, 4)
    timeout = payload[6]
    option = payload[7]

    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "固定为8（6bit 跨字节0/1）",
       base_offset, base_offset + 1)
    _f(table, "未应答重试标志", f"{retry_no_resp}", "重试" if retry_no_resp else "不重试",
       "仅并发抄表有效", base_offset + 1, base_offset + 1)
    _f(table, "否认重试标志", f"{retry_deny}", "重试" if retry_deny else "不重试",
       "仅并发抄表有效", base_offset + 1, base_offset + 1)
    _f(table, "最大重试次数", f"{max_retry}", str(max_retry), "仅并发抄表有效",
       base_offset + 1, base_offset + 1)
    proto_name = _PROTOCOL_TYPE_MAP.get(proto_type, f"保留({proto_type})")
    _f(table, "规约类型", f"{proto_type}", proto_name, "转发数据的规约类型",
       base_offset + 2, base_offset + 2)
    _f(table, "转发数据长度", f"0x{data_len:03X}", f"{data_len}字节", "实际数据域长度(12bit)",
       base_offset + 2, base_offset + 3)
    _f(table, "报文序号", f"0x{seq:04X}", str(seq), "STA应答时使用该序号返回",
       base_offset + 4, base_offset + 5)
    _f(table, "设备超时时间", f"0x{timeout:02X}", f"{timeout * 100}ms",
       "STA单位100ms, 采集器单位200ms", base_offset + 6, base_offset + 6)
    # 选项字解析依赖报文类型，由调用者进一步解析
    _f(table, "选项字", f"0x{option:02X}", f"0x{option:02X}",
       "bit0:方向位, bit1-7:报文间间隔(并发抄表)", base_offset + 7, base_offset + 7)
    return 8, table


def _parse_header_meter_up(payload: bytes, base_offset: int) -> Tuple[int, list]:
    """抄表上行报文头(表4): 8字节
    字节0: 协议版本(6b) + 报文头长度低2位(2b)
    字节1: 报文头长度高4位(4b) + 应答状态(4b)
    字节2: 规约类型(低4b) + 转发数据长度低4位(高4b)
    字节3: 转发数据长度高8位
    字节4-5: 报文序号(16b, 小端序)
    字节6-7: 选项字(16b, 小端序)

    转发数据长度(12bit) = payload[2]高4位(低4位) | payload[3](高8位) << 4
    """
    table = []
    if len(payload) < 8:
        return 0, table
    version, hdr_len, b1 = _ver_hdr(payload)
    resp_status = (b1 >> 4) & 0x0F
    b2 = payload[2]
    proto_type = b2 & 0x0F
    b3 = payload[3]
    data_len = _len12(b2, b3)
    seq = _uint16_le(payload, 4)
    option = _uint16_le(payload, 6)

    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "固定为8（6bit 跨字节0/1）",
       base_offset, base_offset + 1)
    _f(table, "应答状态", f"{resp_status}", "固定为0(成功)" if resp_status == 0 else f"状态={resp_status}",
       "上行固定为0", base_offset + 1, base_offset + 1)
    proto_name = _PROTOCOL_TYPE_MAP.get(proto_type, f"保留({proto_type})")
    _f(table, "规约类型", f"{proto_type}", proto_name, "转发数据的规约类型",
       base_offset + 2, base_offset + 2)
    _f(table, "转发数据长度", f"0x{data_len:03X}", f"{data_len}字节", "抄表结果数据长度(12bit)",
       base_offset + 2, base_offset + 3)
    _f(table, "报文序号", f"0x{seq:04X}", str(seq), "应与下行报文一致",
       base_offset + 4, base_offset + 5)
    _f(table, "选项字", f"0x{option:04X}", f"0x{option:04X}",
       "并发抄表:bit0-15报文应答状态", base_offset + 6, base_offset + 7)
    return 8, table


# ═══════════════════════════════════════════════════════════
# 0x0001/0x0002/0x0003: 抄表报文
# ═══════════════════════════════════════════════════════════

def _parse_meter_reading_downlink(payload: bytes, base_offset: int) -> list:
    """抄表下行报文(表3)"""
    table = []
    if len(payload) < 8:
        _f(table, "❌ 数据不足", "", "", "下行抄表数据域不足8字节",
           base_offset, base_offset + max(len(payload) - 1, 0))
        return table
    offset, hdr = _parse_header_meter_down(payload, base_offset)
    table.extend(hdr)
    # 数据域
    if offset < len(payload):
        fwd_data = payload[offset:]
        declared = _len12(payload[2], payload[3])
        note = "终端下发给STA的抄表报文数据"
        if len(fwd_data) < declared:
            note += f"（声明{declared}字节，实际仅{len(fwd_data)}字节，数据截断）"
        elif len(fwd_data) > declared:
            note += f"（声明{declared}字节，实际{len(fwd_data)}字节，含额外数据）"
        _f(table, "转发数据(抄表报文)", _hex(fwd_data), f"{len(fwd_data)}字节",
           note, base_offset + offset, base_offset + len(payload) - 1)
    return table


def _parse_meter_reading_uplink(payload: bytes, base_offset: int) -> list:
    """抄表上行报文(表4)"""
    table = []
    if len(payload) < 8:
        _f(table, "❌ 数据不足", "", "", "上行抄表数据域不足8字节",
           base_offset, base_offset + max(len(payload) - 1, 0))
        return table
    offset, hdr = _parse_header_meter_up(payload, base_offset)
    table.extend(hdr)
    # 数据域
    if offset < len(payload):
        fwd_data = payload[offset:]
        declared = _len12(payload[2], payload[3])
        note = "STA应答的抄表结果数据"
        if len(fwd_data) < declared:
            note += f"（声明{declared}字节，实际仅{len(fwd_data)}字节，数据截断）"
        elif len(fwd_data) > declared:
            note += f"（声明{declared}字节，实际{len(fwd_data)}字节，含额外数据）"
        _f(table, "转发数据(抄表结果)", _hex(fwd_data), f"{len(fwd_data)}字节",
           note, base_offset + offset, base_offset + len(payload) - 1)
    return table


def _parse_terminal_meter_reading(payload: bytes, direction: int, base_offset: int) -> list:
    """0x0001 终端主动抄表"""
    if direction == 0:
        return _parse_meter_reading_downlink(payload, base_offset)
    return _parse_meter_reading_uplink(payload, base_offset)


def _parse_route_meter_reading(payload: bytes, direction: int, base_offset: int) -> list:
    """0x0002 路由主动抄表"""
    if direction == 0:
        return _parse_meter_reading_downlink(payload, base_offset)
    return _parse_meter_reading_uplink(payload, base_offset)


def _parse_parallel_meter_reading(payload: bytes, direction: int, base_offset: int) -> list:
    """0x0003 终端主动并发抄表"""
    if direction == 0:
        return _parse_meter_reading_downlink(payload, base_offset)
    return _parse_meter_reading_uplink(payload, base_offset)


# ═══════════════════════════════════════════════════════════
# 0x0004: 校时
# ═══════════════════════════════════════════════════════════

def _parse_time_sync(payload: bytes, direction: int, base_offset: int) -> list:
    """校时报文(表9): 协议版本+头长度+保留1+保留2+12bit数据长度 + DATA"""
    table = []
    if len(payload) < 4:
        _f(table, "❌ 数据不足", "", "", "校时数据域不足", base_offset, base_offset + max(len(payload) - 1, 0))
        return table
    version, hdr_len, b1 = _ver_hdr(payload)
    b2, b3 = payload[2], payload[3]
    data_len = _len12(b2, b3)
    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "报文头(除数据域外)的长度",
       base_offset, base_offset + 1)
    _f(table, "保留1", f"0x{(b1 >> 4) & 0x0F:X}", f"{(b1 >> 4) & 0x0F}", "",
       base_offset + 1, base_offset + 1)
    _f(table, "保留2", f"0x{b2 & 0x0F:X}", f"{b2 & 0x0F}", "",
       base_offset + 2, base_offset + 2)
    _f(table, "数据长度", f"0x{data_len:03X}", f"{data_len}字节", "实际数据(DATA)域长度(12bit)",
       base_offset + 2, base_offset + 3)
    offset = 4
    # 校时数据
    if offset < len(payload):
        time_data = payload[offset:]
        note = "校时时间数据"
        if len(time_data) < data_len:
            note += f"（声明{data_len}字节，实际仅{len(time_data)}字节，数据截断）"
        elif len(time_data) > data_len:
            note += f"（声明{data_len}字节，实际{len(time_data)}字节，含额外数据）"
        time_raw, time_parsed = _bcd_time(time_data, 0) if len(time_data) >= 6 else ("", "")
        if time_parsed and not time_parsed.startswith("非标准"):
            _f(table, "校时数据", time_raw, time_parsed, f"{note}；BCD时间(秒在低位)",
               base_offset + offset, base_offset + len(payload) - 1)
        else:
            _f(table, "校时数据", _hex(time_data), f"{len(time_data)}字节", note,
               base_offset + offset, base_offset + len(payload) - 1)
    return table


# ═══════════════════════════════════════════════════════════
# 0x0005: 单相业务下发
# ═══════════════════════════════════════════════════════════

def _parse_single_phase(payload: bytes, direction: int, base_offset: int) -> list:
    """单向业务下发(表50): 头(4B, 含12bit转发数据长度) + 报文序号(2B) + 数据"""
    table = []
    if len(payload) < 4:
        _f(table, "❌ 数据不足", "", "", "数据域不足", base_offset, base_offset + max(len(payload) - 1, 0))
        return table
    version, hdr_len, b1 = _ver_hdr(payload)
    b2, b3 = payload[2], payload[3]
    proto_type = b2 & 0x0F
    data_len = _len12(b2, b3)
    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len),
       "报文头(除数据域长度外)的长度", base_offset, base_offset + 1)
    _f(table, "保留", f"0x{(b1 >> 4) & 0x0F:X}", f"{(b1 >> 4) & 0x0F}", "",
       base_offset + 1, base_offset + 1)
    _f(table, "规约类型", f"{proto_type}", _PROTOCOL_TYPE_MAP.get(proto_type, f"保留({proto_type})"),
       "转发数据的规约类型", base_offset + 2, base_offset + 2)
    _f(table, "转发数据长度", f"0x{data_len:03X}", f"{data_len}字节", "实际数据域长度(12bit)",
       base_offset + 2, base_offset + 3)
    offset = 4
    if offset + 2 <= len(payload):
        seq = _uint16_le(payload, offset)
        _f(table, "报文序号", f"0x{seq:04X}", str(seq), "STA应答时使用该序号",
           base_offset + offset, base_offset + offset + 1)
        offset += 2
    if offset < len(payload):
        data = payload[offset:]
        note = "单相业务下发数据"
        if len(data) < data_len:
            note += f"（声明{data_len}字节，实际仅{len(data)}字节，数据截断）"
        elif len(data) > data_len:
            note += f"（声明{data_len}字节，实际{len(data)}字节，含额外数据）"
        _f(table, "业务数据", _hex(data), f"{len(data)}字节", note,
           base_offset + offset, base_offset + len(payload) - 1)
    return table


# ═══════════════════════════════════════════════════════════
# 0x0006: 通信测试
# ═══════════════════════════════════════════════════════════

# ── 检测扩展命令映射（《1.2 检测扩展命令》，复用通信测试命令下行报文） ──
_EXT_TEST_MODES = {
    1: "转发应用层报文至应用层串口信道测试模式(暂未使用)",
    2: "转发应用层报文至载波信道测试模式(暂未使用)",
    3: "HPLC物理层透传测试模式",
    4: "HPLC物理层回传测试模式",
    5: "MAC层透传测试模式",
    6: "频段切换操作",
    7: "ToneMask配置操作",
    8: "无线信道切换操作",
    9: "RF物理层回传测试模式",
    10: "RF物理层透传测试模式",
    11: "RF/PLC物理层回传测试模式",
    12: "PLC到RF物理层回传测试模式",
    13: "安全测试模式",
    15: "新一代扩展测试模式",
}

#: 频段切换操作（测试模式=6）的目标频段取值（《1.2 检测扩展命令》第 6 条原文）：
#: 0/1/2 为原有载波测试频段；3 为载波频段3；4/5/6 为新一代载波 FCH 频段；其它值保留。
_BAND_MAP = {
    0: "通信频段0（1.953~11.96MHz）",
    1: "通信频段1（2.441~5.615MHz）",
    2: "通信频段2（0.781~2.930MHz）",
    3: "通信频段3（1.758~2.930MHz）",
    4: "通信频段4（0.781~5.615MHz）",
    5: "通信频段5（0.781~11.96MHz）",
    6: "通信频段6（6.08~11.962MHz）",
}

_EXT_TONEMASK_MAP = {
    0: "频段0 ToneMask配置",
    1: "频段1 ToneMask配置",
    2: "频段2 ToneMask配置",
    3: "频段3 ToneMask配置",
}

_EXT_SEC_MODES = {
    1: "SHA256算法测试", 2: "SM3算法测试",
    3: "ECC签名测试", 4: "ECC验签测试",
    5: "SM2签名测试", 6: "SM2验签测试",
    7: "AES-CBC加密测试", 8: "AES-CBC解密测试",
    9: "AES-GCM加密测试", 10: "AES-GCM解密测试",
    11: "SM4-CBC加密测试", 12: "SM4-CBC解密测试",
}

_EXT_NEWGEN_MODES = {
    1: "信道探测帧发送模式",
    2: "被动信道探测帧发送模式",
    3: "动态加载发送模式(比特加载)",
    4: "动态加载发送模式(子载波选择)",
    5: "动态加载参数配置操作",
    6: "CCO信标机制切换",
    7: "DUT发送模式切换",
    8: "指定DUT TEI(OFDMA/TDA接收)",
    9: "指定DUT TEI(OFDMA/TDA接收)",
}

_EXT_BEACON_MECHS = {
    0: "固定信标机制",
    1: "组网完成后立即切换到竞争机制",
    2: "组网完成后自主决定何时切换到竞争机制",
}

_EXT_SEND_MODES = {0: "不强制(DUT自适应选择)", 1: "强制OFDMA机制发送", 2: "强制TDA机制发送"}
_EXT_TF_POSITIONS = {0: "不携带TF", 1: "数据载荷之前", 2: "数据载荷之后"}
_EXT_PARAM_TABLE_TYPES = {1: "比特加载表", 2: "子载波选择表"}
_EXT_MODULATIONS = {0: "不使用", 1: "BPSK", 2: "QPSK", 3: "16QAM"}


def _parse_comm_test(payload: bytes, direction: int, base_offset: int) -> list:
    """通信测试(表16) + 检测扩展命令(1.2 检测扩展命令)

    字节1高4位=0: 普通通信测试(规约类型+转发数据长度8bit+测试数据)
    字节1高4位≠0: 检测扩展命令(测试模式/配置操作 + 12bit配置值 + 数据域)
    """
    table = []
    if len(payload) < 4:
        _f(table, "❌ 数据不足", "", "", "数据域不足", base_offset, base_offset + max(len(payload) - 1, 0))
        return table
    b0 = payload[0]
    version = b0 & 0x3F
    b1 = payload[1]
    # 报文头长度(6bit, 小端组合): 字节0的6-7位=低2位, 字节1的0-3位=高4位
    # (高字节在后, 低字节在前)
    hdr_len = ((b0 >> 6) & 0x03) | ((b1 & 0x0F) << 2)
    test_mode = (b1 >> 4) & 0x0F
    b2 = payload[2]
    proto_type = b2 & 0x0F
    b3 = payload[3]

    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "报文头(除数据域外)的长度",
       base_offset, base_offset + 1)

    if test_mode != 0:
        _parse_comm_test_ext(table, payload, base_offset, test_mode, proto_type, b2, b3)
        return table

    # ── 普通通信测试 ──
    # 转发数据长度(12bit) = 字节2高4位(低4位) | 字节3(高8位)<<4
    data_len = _len12(b2, b3)
    reserved_nibble = (b1 >> 4) & 0x0F
    _f(table, "保留", f"0x{reserved_nibble:X}", f"{reserved_nibble}",
       "保留(=0为普通通信测试)", base_offset + 1, base_offset + 1)
    proto_name = _PROTOCOL_TYPE_MAP.get(proto_type, f"保留({proto_type})")
    _f(table, "规约类型", f"{proto_type}", proto_name, "转发数据的规约类型",
       base_offset + 2, base_offset + 2)
    _f(table, "转发数据长度", f"0x{data_len:03X}", f"{data_len}字节", "实际数据域长度(12bit)",
       base_offset + 2, base_offset + 3)
    offset = 4
    if offset < len(payload):
        data = payload[offset:]
        note = "通信测试数据内容"
        if len(data) < data_len:
            note += f"（声明{data_len}字节，实际仅{len(data)}字节，数据截断）"
        _f(table, "测试数据", _hex(data), f"{len(data)}字节", note,
           base_offset + offset, base_offset + len(payload) - 1)
    return table


def _parse_comm_test_ext(table: list, payload: bytes, base_offset: int,
                         test_mode: int, proto_type: int, b2: int, b3: int) -> None:
    """检测扩展命令解析（表2 扩展命令）

    字节0 bits6-7 + 字节1 bits0-3: 报文头长度
    字节1 bits4-7: 测试模式/配置操作
    字节2 bits0-3: 转发数据的规约类型（模式15时为新一代测试模式）
    字节2 bits4-7 + 字节3: 12bit 模式持续时间/配置值/频段值/ToneMask/Option+信道/长度
    字节4 bits0-3: 安全测试模式（仅模式13有效；其他模式应为0）
    字节4 bits4-7: PHR_MCS（仅模式12有效；其他模式保留）
    字节5 bits0-3: PSDU_MCS（仅模式12有效；其他模式保留）
    字节5 bits4-7: PbSIZE（仅模式12有效；其他模式保留）
    数据域: 字节6起（仅模式13/15定义）
    """
    n = len(payload)
    has_b4 = n > 4
    has_b5 = n > 5
    b4 = payload[4] if has_b4 else 0
    b5 = payload[5] if has_b5 else 0
    end = base_offset + n - 1

    mode_name = _EXT_TEST_MODES.get(test_mode, f"保留({test_mode})")
    _f(table, "测试模式/配置操作", f"{test_mode}", mode_name,
       "检测扩展命令: 扩展的测试模式/配置操作", base_offset + 1, base_offset + 1)

    # 配置值(12bit, 小端nibble组合) = 字节2高4位(低4位) | 字节3(高8位)
    config_val = ((b2 >> 4) & 0x0F) | (b3 << 4)

    if test_mode == 15:
        # 字节2低4位=新一代测试模式, 12bit=数据转发长度
        ng_name = _EXT_NEWGEN_MODES.get(proto_type, f"保留({proto_type})")
        _f(table, "新一代测试模式", f"{proto_type}", ng_name,
           "转发数据规约类型字段扩展为新一代测试模式", base_offset + 2, base_offset + 2)
        _f(table, "数据转发长度", f"{config_val}", f"{config_val}字节", "数据域内容长度(12bit)",
           base_offset + 2, base_offset + 3)
    else:
        proto_name = _PROTOCOL_TYPE_MAP.get(proto_type, f"保留({proto_type})")
        _f(table, "转发数据的规约类型", f"{proto_type}", proto_name,
           "表2 字节2低4位: 转发数据的规约类型", base_offset + 2, base_offset + 2)
        if test_mode == 6:
            # 频段切换操作：12bit 配置值 = 目标频段值，不是 Option+信道号（模式8）。
            band_name = _BAND_MAP.get(config_val, f"保留({config_val})")
            _f(table, "频段值(目标频段)", f"{config_val}", f"{config_val}（{band_name}）",
               f"模式6 频段切换的目标频段（1.2 第6条）: {band_name}",
               base_offset + 2, base_offset + 3)
        elif test_mode == 8:
            # 无线信道切换: Option值(字节2高4位) + 无线信道号(字节3)
            option = (b2 >> 4) & 0x0F
            _f(table, "Option值", f"{option}", f"Option {option}", "无线Option值",
               base_offset + 2, base_offset + 2)
            _f(table, "无线信道号", f"{b3}", f"信道 {b3}", "目标无线信道号",
               base_offset + 3, base_offset + 3)
        elif test_mode == 7:
            tm_name = _EXT_TONEMASK_MAP.get(config_val, f"保留({config_val})")
            _f(table, "目标ToneMask", f"{config_val}", tm_name,
               "模式7 ToneMask配置操作: 0~3对应频段0~3的ToneMask配置，其他值保留",
               base_offset + 2, base_offset + 3)
        elif test_mode in (1, 2):
            parsed = (f"{config_val}（文档要求填0）" if config_val == 0
                      else f"{config_val}（非0，保留/异常）")
            _f(table, "模式持续时间/配置值", f"{config_val}", parsed,
               "模式1/2暂未使用，模式持续时间/配置值填0即可",
               base_offset + 2, base_offset + 3)
        elif test_mode in (3, 4, 5, 9, 10, 11, 12, 13):
            note = "测试模式持续时间(单位:分钟,最大120)"
            parsed = f"{config_val}分钟"
            if config_val > 120:
                parsed += "(超限,限定120分钟)"
            _f(table, "模式持续时间/配置值", f"{config_val}", parsed, note,
               base_offset + 2, base_offset + 3)
        else:
            _f(table, "配置值", f"{config_val}", f"0x{config_val:03X}",
               f"保留测试模式({test_mode})，配置值语义未定义",
               base_offset + 2, base_offset + 3)

    # 字节4/5: 安全测试模式 / PHR_MCS / PSDU_MCS / PbSIZE
    sec_mode = b4 & 0x0F
    rsv4h = (b4 >> 4) & 0x0F
    if test_mode == 13:
        sec_name = _EXT_SEC_MODES.get(sec_mode, f"保留({sec_mode})")
        _f(table, "安全测试模式", f"{sec_mode}", sec_name,
           "标识不同的安全测试模式", base_offset + 4, base_offset + 4)
        if has_b4:
            _f(table, "保留(PHR_MCS)", f"{rsv4h:04b}",
               f"保留({rsv4h})" if rsv4h else "保留",
               "表2: 模式13时字节4高4位为保留", base_offset + 4, base_offset + 4)
        if has_b5:
            _f(table, "保留(PSDU_MCS/PbSIZE)", f"0x{b5:02X}",
               f"保留(0x{b5:02X})" if b5 else "保留",
               "表2: 模式13时字节5为保留", base_offset + 5, base_offset + 5)
    elif test_mode == 12:
        if has_b4:
            _f(table, "安全测试模式字段", f"{sec_mode}",
               "0(应为0)" if sec_mode == 0 else "应为0",
               "表2/注意事项9: 测试模式≠13时安全测试模式字段应为0",
               base_offset + 4, base_offset + 4)
            phr_mcs = (b4 >> 4) & 0x0F
            _f(table, "PHR_MCS", f"{phr_mcs}", f"MCS {phr_mcs}",
               "RF打包PHR的MCS(仅模式12生效)", base_offset + 4, base_offset + 4)
        if has_b5:
            psdu_mcs = b5 & 0x0F
            pbsize = (b5 >> 4) & 0x0F
            _f(table, "PSDU_MCS", f"{psdu_mcs}", f"MCS {psdu_mcs}",
               "RF打包PSDU的MCS(仅模式12生效)", base_offset + 5, base_offset + 5)
            _f(table, "PbSIZE", f"{pbsize}", str(pbsize),
               "RF打包物理块大小(仅模式12生效)", base_offset + 5, base_offset + 5)
    else:
        if has_b4:
            _f(table, "安全测试模式字段", f"{sec_mode}",
               "0(应为0)" if sec_mode == 0 else "应为0",
               "表2/注意事项9: 测试模式≠13时安全测试模式字段应为0",
               base_offset + 4, base_offset + 4)
            _f(table, "保留(PHR_MCS)", f"{rsv4h:04b}",
               f"保留({rsv4h})" if rsv4h else "保留",
               "表2: 模式≠12时字节4高4位为保留", base_offset + 4, base_offset + 4)
        if has_b5:
            _f(table, "保留(PSDU_MCS/PbSIZE)", f"0x{b5:02X}",
               f"保留(0x{b5:02X})" if b5 else "保留",
               "表2: 模式≠12时字节5为保留", base_offset + 5, base_offset + 5)

    if n < 6:
        _f(table, "数据不足(扩展命令头)", _hex(payload[4:]), f"{max(n - 4, 0)}字节",
           "表2 扩展命令头至少需6字节(字节4/5缺失)",
           base_offset + 4, base_offset + max(n - 1, 4))
        return

    # 数据域(偏移6起, 仅模式13/15有数据域定义, 其余模式无数据域)
    data = payload[6:]
    data_off = base_offset + 6
    if test_mode == 13 and data:
        _parse_sec_test_data(table, data, data_off, sec_mode)
    elif test_mode == 15:
        _parse_newgen_test_data(table, data, data_off, proto_type)
    elif data:
        _f(table, "尾部数据", _hex(data), f"{len(data)}字节",
           f"模式{test_mode}无数据域定义(可能为ICV/填充/PBCS等链路层字节)", data_off, end)


# ═══════════════════════════════════════════════════════════
# 检测扩展命令 - 安全测试模式(13) 数据域（表4）
# ═══════════════════════════════════════════════════════════
_SEC_DATA_SEGS = [
    ("密钥/MAC(TAG)/哈希结果/验签结果", 1),
    ("IV/公钥x", 1),
    ("公钥y", 1),
    ("签名r", 1),
    ("签名s", 1),
    ("随机数/明文/密文", 2),
]


#: 表4 六段完整顺序（未涉及字段以长度=0占位）
_SEC_FULL_LAYOUT = (0, 1, 2, 3, 4, 5)
_SEC_RANDOM_LAYOUT = (5,)
_SEC_VERIFY_LAYOUT = (1, 2, 3, 4, 5)        # 公钥x/y + 签名r/s + 随机数
_SEC_KEY_IV_CIPHER_LAYOUT = (0, 1, 5)       # 密钥 + IV + 密文
_SEC_KEY_RANDOM_LAYOUT = (0, 5)             # 密钥 + 随机数

#: 按安全测试子模式给出的紧凑子集布局（省略未涉及字段，不带0长度占位）
_SEC_LAYOUTS_BY_MODE = {
    1: (_SEC_RANDOM_LAYOUT,),                # SHA256
    2: (_SEC_RANDOM_LAYOUT,),                # SM3
    3: (_SEC_RANDOM_LAYOUT,),                # ECC签名（输入仅随机数）
    5: (_SEC_RANDOM_LAYOUT,),                # SM2签名（输入仅随机数）
    4: (_SEC_VERIFY_LAYOUT,),                # ECC验签
    6: (_SEC_VERIFY_LAYOUT,),                # SM2验签
    7: (_SEC_KEY_RANDOM_LAYOUT, _SEC_KEY_IV_CIPHER_LAYOUT),   # AES-CBC加密
    9: (_SEC_KEY_RANDOM_LAYOUT, _SEC_KEY_IV_CIPHER_LAYOUT),   # AES-GCM加密
    11: (_SEC_KEY_RANDOM_LAYOUT, _SEC_KEY_IV_CIPHER_LAYOUT),  # SM4-CBC加密
    8: (_SEC_KEY_IV_CIPHER_LAYOUT, _SEC_KEY_RANDOM_LAYOUT),   # AES-CBC解密
    10: (_SEC_KEY_IV_CIPHER_LAYOUT, _SEC_KEY_RANDOM_LAYOUT),  # AES-GCM解密
    12: (_SEC_KEY_IV_CIPHER_LAYOUT, _SEC_KEY_RANDOM_LAYOUT),  # SM4-CBC解密
}


def _try_parse_sec_layout(data: bytes, layout: tuple) -> dict:
    """按给定段序尝试解析表4数据域，返回分段结果/失败位置。"""
    n = len(data)
    pos = 0
    segs = []
    for idx in layout:
        name, len_size = _SEC_DATA_SEGS[idx]
        if pos + len_size > n:
            return {
                "segs": segs, "exact": False, "consumed": pos,
                "fail": {"kind": "length", "idx": idx, "name": name,
                         "pos": pos, "len_size": len_size, "avail": n - pos},
            }
        if len_size == 1:
            seg_len = data[pos]
        else:
            seg_len = data[pos] | (data[pos + 1] << 8)
        val_start = pos + len_size
        if val_start + seg_len > n:
            return {
                "segs": segs, "exact": False, "consumed": pos,
                "fail": {"kind": "content", "idx": idx, "name": name,
                         "pos": pos, "len_size": len_size,
                         "seg_len": seg_len, "avail": n - val_start},
            }
        segs.append({
            "idx": idx, "name": name, "seg_start": pos,
            "seg_len": seg_len, "val_start": val_start,
            "val_end": val_start + seg_len,
        })
        pos = val_start + seg_len
    if pos < n:
        return {
            "segs": segs, "exact": False, "consumed": pos,
            "fail": {"kind": "leftover", "pos": pos, "remaining": n - pos},
        }
    return {"segs": segs, "exact": True, "consumed": pos, "fail": None}


def _emit_sec_segments(table: list, data: bytes, base_offset: int,
                       attempt: dict, layout_note: str = "") -> None:
    for seg in attempt["segs"]:
        seg_len = seg["seg_len"]
        if seg_len == 0 and seg["idx"] != 5:
            continue  # 未涉及字段不显示（随机数段即使0字节也显示）
        desc = f"长度{seg_len}"
        if layout_note:
            desc += f"; {layout_note}"
        _f(table, f"  {seg['name']}",
           _hex(data[seg["seg_start"]:seg["val_end"]]), f"{seg_len}字节", desc,
           base_offset + seg["seg_start"], base_offset + seg["val_end"] - 1)


def _parse_sec_test_data(table: list, data: bytes, base_offset: int,
                         sec_mode: int = None) -> None:
    """安全测试模式数据域（表4）

    支持两种线上形态：
      1. 表4 完整六段顺序（未涉及字段以长度=0占位）；
      2. 按安全测试子模式省略未涉及字段的紧凑子集（如 AES 解密的
         密钥+IV+密文、验签的公钥x/y+签名r/s+随机数、哈希/签名仅随机数）。

    截断输入只输出已解析段与数据不足说明，不抛异常。
    """
    n = len(data)
    if n == 0:
        return
    layouts = [(_SEC_FULL_LAYOUT, "")]
    for layout in _SEC_LAYOUTS_BY_MODE.get(sec_mode, ()):
        if all(layout != existing[0] for existing in layouts):
            layouts.append((layout, "按安全子模式紧凑布局(省略未涉及字段)"))

    attempts = []
    for order, (layout, note) in enumerate(layouts):
        attempt = _try_parse_sec_layout(data, layout)
        attempt["note"] = note
        attempt["order"] = order
        if attempt["exact"]:
            _emit_sec_segments(table, data, base_offset, attempt, note)
            return
        attempts.append(attempt)

    # 截断/多字节回退：选已消费字节最多的布局；并列时优先子模式紧凑布局
    best = max(attempts, key=lambda a: (a["consumed"], a["order"]))
    _emit_sec_segments(table, data, base_offset, best, best["note"])
    fail = best["fail"]
    if fail is None:
        return
    if fail["kind"] == "leftover":
        rem_start = fail["pos"]
        _f(table, "  剩余数据", _hex(data[rem_start:]), f"{fail['remaining']}字节",
           "表4 分段后仍有剩余字节", base_offset + rem_start, base_offset + n - 1)
    elif fail["kind"] == "content":
        row_end = base_offset + max(n - 1, fail["pos"])
        _f(table, f"  {fail['name']}(数据不足)", _hex(data[fail["pos"]:]),
           f"可用{fail['avail']}字节",
           f"表4 长度字段={fail['seg_len']}字节, 实际剩余{fail['avail']}字节",
           base_offset + fail["pos"], row_end)
    elif fail["kind"] == "length":
        row_end = base_offset + max(n - 1, fail["pos"])
        _f(table, f"  {fail['name']}(数据不足)", _hex(data[fail["pos"]:]),
           f"可用{fail['avail']}字节",
           f"表4 需要{fail['len_size']}字节长度字段, 实际剩余{fail['avail']}字节",
           base_offset + fail["pos"], row_end)
    else:
        _f(table, "  数据域(数据不足)", _hex(data), f"{n}字节",
           "表4 数据域不足或无法分段", base_offset, base_offset + n - 1)


# ═══════════════════════════════════════════════════════════
# 检测扩展命令 - 新一代扩展测试模式(15) 数据域
# ═══════════════════════════════════════════════════════════
def _parse_newgen_test_data(table: list, data: bytes, base_offset: int, ng_mode: int) -> None:
    """新一代测试模式数据域（子模式1~9；保留子模式原样显示）"""
    n = len(data)
    if n == 0:
        return
    end = base_offset + n - 1
    min_req = {1: 4, 2: 5, 5: 2, 6: 1, 7: 3, 8: 6, 9: 6}

    # ── 模式1: 信道探测帧发送模式 (4B固定) ──
    if ng_mode == 1 and n >= 4:
        _f(table, "  子载波组", f"0x{data[0]:02X}", str(data[0]),
           "动态加载子载波选择表模式数据载荷增益幅度配置值", base_offset, base_offset)
        _f(table, "  TF符号数", f"{data[1]}", str(data[1]), "当前帧TF部分的符号个数",
           base_offset + 1, base_offset + 1)
        _f(table, "  FCH符号数", f"{data[2]}", str(data[2]), "帧控制的符号长度",
           base_offset + 2, base_offset + 2)
        _f(table, "  训练序列频段", f"{data[3]}", str(data[3]),
           "TF与数据载荷可采用的通信频段", base_offset + 3, base_offset + 3)
        if n > 4:
            _f(table, "  剩余数据", _hex(data[4:]), f"{n - 4}字节", "", base_offset + 4, end)
        return

    # ── 模式2: 被动信道探测帧发送模式 ──
    if ng_mode == 2 and n >= 5:
        tf_pos = _EXT_TF_POSITIONS.get(data[0], f"保留({data[0]})")
        _f(table, "  TF位置", f"{data[0]}", tf_pos, "0=不携带TF 1=数据载荷之前 2=数据载荷之后",
           base_offset, base_offset)
        _f(table, "  TF符号数", f"{data[1]}", str(data[1]), "当前帧TF部分的符号个数",
           base_offset + 1, base_offset + 1)
        _f(table, "  FCH符号数", f"{data[2]}", str(data[2]), "帧控制的符号长度",
           base_offset + 2, base_offset + 2)
        _f(table, "  训练序列频段", f"{data[3]}", str(data[3]),
           "TF与数据载荷可采用的通信频段", base_offset + 3, base_offset + 3)
        plen = data[4]
        avail = max(0, n - 5)
        len_desc = "DUT需按指定参数回传的payload长度"
        if avail < plen:
            len_desc += f" (数据域剩余{avail}字节,不足)"
        _f(table, "  Payload长度", f"{plen}", f"{plen}字节", len_desc,
           base_offset + 4, base_offset + 4)
        pdata = data[5:5 + plen]
        if pdata:
            pnote = "DUT需按指定参数回传的payload内容"
            if len(pdata) < plen:
                pnote += f" (声明{plen}字节,实际{len(pdata)}字节,数据不足)"
            _f(table, "  Payload数据", _hex(pdata), f"{len(pdata)}字节", pnote,
               base_offset + 5, base_offset + 4 + len(pdata))
        elif plen > 0 and n > 5:
            _f(table, "  Payload数据(数据不足)", "", "0字节",
               f"声明{plen}字节,实际0字节", base_offset + 5, end)
        tail = data[5 + plen:]
        if tail:
            _f(table, "  剩余数据", _hex(tail), f"{len(tail)}字节", "",
               base_offset + 5 + plen, end)
        return

    # ── 模式3/4: 动态加载发送模式（文档未定义数据域） ──
    if ng_mode in (3, 4):
        _f(table, "  数据域", _hex(data), f"{n}字节",
           f"新一代测试模式{ng_mode}无数据域定义，原始数据", base_offset, end)
        return

    # ── 模式5: 动态加载参数配置操作 ──
    if ng_mode == 5 and n >= 2:
        tbl_type = data[0]
        tbl_len = data[1]
        type_name = _EXT_PARAM_TABLE_TYPES.get(tbl_type, f"保留({tbl_type})")
        _f(table, "  参数表类型", f"{tbl_type}", type_name, "1=比特加载表 2=子载波选择表",
           base_offset, base_offset)
        _f(table, "  参数表长度", f"{tbl_len}", f"{tbl_len}字节", "表格参数实际占用字节长度",
           base_offset + 1, base_offset + 1)
        avail_tbl = max(0, n - 2)
        if avail_tbl < tbl_len:
            _f(table, "  参数表(数据不足)", _hex(data[2:]), f"{avail_tbl}字节",
               f"参数表长度字段={tbl_len}字节, 实际仅{avail_tbl}字节",
               base_offset + 2, base_offset + max(n - 1, 2))
        tbl = data[2:2 + tbl_len]
        if tbl_type == 1:
            _parse_bitloading_table(table, tbl, base_offset + 2)
        elif tbl_type == 2:
            _parse_subcarrier_table(table, tbl, base_offset + 2)
        elif tbl:
            _f(table, "  参数表内容", _hex(tbl), f"{len(tbl)}字节", "未知参数表类型,原始显示",
               base_offset + 2, base_offset + 1 + len(tbl))
        tail = data[2 + tbl_len:]
        if tail:
            _f(table, "  剩余数据", _hex(tail), f"{len(tail)}字节", "",
               base_offset + 2 + tbl_len, end)
        return

    # ── 模式6: CCO信标机制切换 (1B) ──
    if ng_mode == 6 and n >= 1:
        mech = _EXT_BEACON_MECHS.get(data[0], f"保留({data[0]})")
        _f(table, "  信标机制", f"{data[0]}", mech,
           "0=固定 1=组网后立即切竞争 2=组网后自主决定", base_offset, base_offset)
        if n > 1:
            _f(table, "  剩余数据", _hex(data[1:]), f"{n - 1}字节", "", base_offset + 1, end)
        return

    # ── 模式7: DUT发送模式切换 ──
    if ng_mode == 7 and n >= 3:
        send_mode = _EXT_SEND_MODES.get(data[0], f"保留({data[0]})")
        _f(table, "  发送模式", f"{data[0]}", send_mode,
           "0=自适应 1=强制OFDMA 2=强制TDA", base_offset, base_offset)
        _f(table, "  FCH符号数", f"{data[1]}", str(data[1]), "回传帧控制的符号数",
           base_offset + 1, base_offset + 1)
        efch = data[2] & 0x3F
        nuser = ((data[2] >> 6) & 0x03) + 1
        _f(table, "  eFCH符号数", f"{efch}", str(efch), "eFCH符号数(6bit)",
           base_offset + 2, base_offset + 2)
        _f(table, "  用户数", f"{nuser}", f"{nuser}个站点", "取值0-3表示站点个数1到4个",
           base_offset + 2, base_offset + 2)
        # 先解析每个用户的 5 字节固定参数块，再处理剩余 payload 字节
        pos = 3
        for u in range(nuser):
            if pos + 5 > n:
                _f(table, f"  用户{u}参数(数据不足)", _hex(data[pos:]),
                   f"{max(n - pos, 0)}字节",
                   f"每用户参数需5字节, 实际剩余{max(n - pos, 0)}字节",
                   base_offset + pos, base_offset + max(n - 1, pos))
                return
            blk = data[pos:pos + 5]
            tei = blk[1] | ((blk[2] & 0x0F) << 8)
            tmi = (blk[2] >> 4) | ((blk[3] & 0x0F) << 4)
            ru = (blk[3] >> 4) | ((blk[4] & 0x0F) << 4)
            rsv = (blk[4] >> 4) & 0x0F
            _f(table, f"  用户{u} TF符号数", f"{blk[0]}", str(blk[0]),
               "OFDMA机制下每用户相同且>0;TDA可为0", base_offset + pos, base_offset + pos)
            _f(table, f"  用户{u} TEI", f"{tei}", f"TEI={tei}", "回传用户TEI(12bit)",
               base_offset + pos + 1, base_offset + pos + 3)
            _f(table, f"  用户{u} TMI", f"{tmi}", f"TMI={tmi}", "回传用户使用的TMI",
               base_offset + pos + 2, base_offset + pos + 4)
            _f(table, f"  用户{u} 频段(RU)", f"{ru}", f"RU={ru}",
               "OFDMA为RU索引,TDA为频段索引", base_offset + pos + 3, base_offset + pos + 5)
            _f(table, f"  用户{u} 保留", f"{rsv:04b}",
               f"保留({rsv})" if rsv else "保留", "byte7高4位保留",
               base_offset + pos + 4, base_offset + pos + 5)
            pos += 5
        remaining = data[pos:]
        if remaining:
            if len(remaining) % nuser == 0:
                plen = len(remaining) // nuser
                for u in range(nuser):
                    pdata = remaining[u * plen:(u + 1) * plen]
                    if pdata:
                        p_off = pos + u * plen
                        _f(table, f"  用户{u} Payload", _hex(pdata), f"{len(pdata)}字节",
                           "回传用户的payload数据(剩余字节按用户数均分)",
                           base_offset + p_off, base_offset + p_off + len(pdata) - 1)
            else:
                _f(table, "  用户Payload(原始剩余数据)", _hex(remaining),
                   f"{len(remaining)}字节",
                   "文档未定义各用户payload边界，剩余字节不能被用户数整除，"
                   "不按用户均分，原样显示",
                   base_offset + pos, end)
        return

    # ── 模式8/9: 指定DUT TEI (6B, 12bit×4) ──
    if ng_mode in (8, 9) and n >= 6:
        teis = [
            data[0] | ((data[1] & 0x0F) << 8),
            (data[1] >> 4) | (data[2] << 4),
            data[3] | ((data[4] & 0x0F) << 8),
            (data[4] >> 4) | (data[5] << 4),
        ]
        offsets = [(0, 2), (1, 3), (3, 5), (4, 6)]
        for i, tei in enumerate(teis):
            s, e = offsets[i]
            _f(table, f"  TEI{i + 1}", f"{tei}", f"TEI={tei}",
               "指定用户的站点TEI(12bit)", base_offset + s, base_offset + e)
        if n > 6:
            _f(table, "  剩余数据", _hex(data[6:]), f"{n - 6}字节", "", base_offset + 6, end)
        return

    # ── 数据不足 / 保留子模式: 原始显示 ──
    if ng_mode in min_req:
        _f(table, "  数据域(数据不足)", _hex(data), f"{n}字节",
           f"新一代测试模式{ng_mode}数据域需至少{min_req[ng_mode]}字节",
           base_offset, end)
    elif ng_mode in _EXT_NEWGEN_MODES:
        _f(table, "  数据域", _hex(data), f"{n}字节",
           f"新一代测试模式{ng_mode}数据域", base_offset, end)
    else:
        _f(table, "  数据域(保留模式)", _hex(data), f"{n}字节",
           f"新一代测试模式{ng_mode}为保留值，原始数据", base_offset, end)


def _parse_bitloading_table(table: list, tbl: bytes, base_offset: int) -> None:
    """比特加载表: 子载波段个数(5bit)+保留(3bit), 每段1B=4组×2bit调制方式"""
    if not tbl:
        return
    head = tbl[0]
    seg_cnt = (head & 0x1F) + 1
    rsv = (head >> 5) & 0x07
    _f(table, "    子载波段个数", f"{seg_cnt}", f"{seg_cnt}段", "(N+1)个连续子载波段,最多32段",
       base_offset, base_offset + 1)
    _f(table, "    保留", f"{rsv:03b}", f"保留({rsv})" if rsv else "保留",
       "表头bit5-7保留", base_offset, base_offset + 1)
    avail = len(tbl) - 1
    if avail < seg_cnt:
        _f(table, "    比特加载表(数据不足)", _hex(tbl[1:]), f"{max(avail, 0)}段",
           f"表头声明{seg_cnt}段, 实际仅{max(avail, 0)}段",
           base_offset + 1, base_offset + max(len(tbl) - 1, 1))
    for seg in range(min(seg_cnt, max(avail, 0))):
        pos = 1 + seg
        b = tbl[pos]
        mods = [_EXT_MODULATIONS[(b >> s) & 0x03] for s in (0, 2, 4, 6)]
        _f(table, f"    子载波段{seg}", f"0x{b:02X}", " | ".join(mods),
           "每2bit对应一个子载波组: 0=不使用 1=BPSK 2=QPSK 3=16QAM",
           base_offset + pos, base_offset + pos + 1)
    if avail > seg_cnt:
        rem_start = 1 + seg_cnt
        _f(table, "    表内剩余数据", _hex(tbl[rem_start:]), f"{avail - seg_cnt}字节",
           "超出表头声明段数的数据", base_offset + rem_start,
           base_offset + len(tbl) - 1)


def _parse_subcarrier_table(table: list, tbl: bytes, base_offset: int) -> None:
    """子载波选择表: 子载波段个数(4bit)+保留(4bit), 每段1B=8bit各对应1个子载波组"""
    if not tbl:
        return
    head = tbl[0]
    seg_cnt = (head & 0x0F) + 1
    rsv = (head >> 4) & 0x0F
    _f(table, "    子载波段个数", f"{seg_cnt}", f"{seg_cnt}段", "(N+1)个连续子载波段,最多16段",
       base_offset, base_offset + 1)
    _f(table, "    保留", f"{rsv:04b}", f"保留({rsv})" if rsv else "保留",
       "表头bit4-7保留", base_offset, base_offset + 1)
    avail = len(tbl) - 1
    if avail < seg_cnt:
        _f(table, "    子载波选择表(数据不足)", _hex(tbl[1:]), f"{max(avail, 0)}段",
           f"表头声明{seg_cnt}段, 实际仅{max(avail, 0)}段",
           base_offset + 1, base_offset + max(len(tbl) - 1, 1))
    for seg in range(min(seg_cnt, max(avail, 0))):
        pos = 1 + seg
        b = tbl[pos]
        used = [str(seg * 8 + i) for i in range(8) if (b >> i) & 0x01]
        _f(table, f"    子载波段{seg}", f"0x{b:02X} ({b:08b})",
           f"使用子载波组: {','.join(used)}" if used else "全部不使用",
           "每bit对应1个子载波组: 0=不使用 1=使用",
           base_offset + pos, base_offset + pos + 1)
    if avail > seg_cnt:
        rem_start = 1 + seg_cnt
        _f(table, "    表内剩余数据", _hex(tbl[rem_start:]), f"{avail - seg_cnt}字节",
           "超出表头声明段数的数据", base_offset + rem_start,
           base_offset + len(tbl) - 1)


# ═══════════════════════════════════════════════════════════
# 0x0008: 事件上报
# ═══════════════════════════════════════════════════════════

_FUNC_CODE_DOWN = {1: "CCO应答确认", 2: "CCO下发允许事件主动上报",
                   3: "CCO下发禁止事件主动上报", 4: "CCO应答事件缓存区满"}
_FUNC_CODE_UP = {1: "STA主动上报(电表触发)", 2: "STA主动上报(模块触发)",
                 3: "STA主动上报(采集器触发)"}


def _parse_event_report(payload: bytes, direction: int, base_offset: int) -> list:
    """事件上报(表10): 协议版本+头长度+方向位+启动位+功能码+数据长度+序号+表地址+数据"""
    table = []
    if len(payload) < 12:
        _f(table, "❌ 数据不足", "", "", "事件数据域不足12字节",
           base_offset, base_offset + max(len(payload) - 1, 0))
        return table
    version, hdr_len, b1 = _ver_hdr(payload)
    dir_bit = (b1 >> 4) & 0x01
    start_bit = (b1 >> 5) & 0x01
    b2 = payload[2]
    b3 = payload[3]
    # 功能码(6bit) = 字节1 bits6-7(低2位) | 字节2 bits0-3(高4位)<<2
    func_code_full = ((b1 >> 6) & 0x03) | ((b2 & 0x0F) << 2)
    # 转发数据长度(12bit) = 字节2 bits4-7(低4位) | 字节3(高8位)<<4
    data_len = _len12(b2, b3)
    seq = _uint16_le(payload, 4)

    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "报文头(除数据域外)的长度",
       base_offset, base_offset + 1)
    _f(table, "方向位", f"{dir_bit}", "上行" if dir_bit else "下行", "",
       base_offset + 1, base_offset + 1)
    _f(table, "启动位", f"{start_bit}", "来自启动站" if start_bit else "来自从动站", "",
       base_offset + 1, base_offset + 1)
    # 功能码解析
    if dir_bit:
        func_name = _FUNC_CODE_UP.get(func_code_full, f"保留({func_code_full})")
    else:
        func_name = _FUNC_CODE_DOWN.get(func_code_full, f"保留({func_code_full})")
    _f(table, "功能码", f"{func_code_full}", func_name,
       "事件报文功能码(字节1 bits6-7 低2位 + 字节2 bits0-3 高4位)",
       base_offset + 1, base_offset + 2)
    _f(table, "转发数据长度", f"0x{data_len:03X}", f"{data_len}字节", "数据域长度(12bit)",
       base_offset + 2, base_offset + 3)
    _f(table, "报文序号", f"0x{seq:04X}", str(seq), "STA分配,递增",
       base_offset + 4, base_offset + 5)
    # 电能表地址(6字节)
    addr_raw, addr = _meter_addr(payload, 6)
    _f(table, "电能表地址", addr_raw, addr, "发生事件的电能表地址",
       base_offset + 6, base_offset + 11)
    offset = 12
    # 事件数据解析
    if offset < len(payload):
        evt_data = payload[offset:]
        if len(evt_data) < data_len:
            _f(table, "⚠ 事件数据截断", _hex(evt_data)[:60],
               f"声明{data_len}字节, 实际{len(evt_data)}字节",
               "数据域长度不足", base_offset + offset, base_offset + len(payload) - 1)
        evt_type = evt_data[0] if evt_data else 0
        _parse_event_data(table, evt_data, evt_type, base_offset + offset)
    return table


_DEVICE_DESC_PREFIXES = (
    ("DDZY", "13/20版单相电能表"),
    ("DTZY", "13/20版三相电能表"),
    ("DTSU", "导轨式电能表"),
    ("DJS", "直流表"),
    ("LKT", "量测开关"),
    ("DFDL", "分布式电源接入单元"),
    ("EVBC", "充电桩计费控制单元"),
    ("EVCC", "充电桩充电控制模块"),
)


def _device_desc_type(desc: str) -> str:
    """表15 设备描述符 → 设备类型（按规范前缀判定，不做模糊猜测）。"""
    upper = desc.strip().upper()
    for prefix, name in _DEVICE_DESC_PREFIXES:
        if upper.startswith(prefix):
            return name
    return "未匹配表15设备类型"


def _parse_event_data(table: list, evt_data: bytes, evt_type: int, base_offset: int):
    """解析事件数据域"""
    if not evt_data:
        return
    if evt_type in (1, 2):
        # 停复电事件-位图方式(表12)
        type_name = "停电事件(位图)" if evt_type == 1 else "上电事件(位图)"
        _f(table, "STA上报事件类型", f"0x{evt_type:02X}", type_name, "", base_offset, base_offset)
        if len(evt_data) >= 3:
            tei = _uint16_le(evt_data, 1)
            _f(table, "起始TEI", f"0x{tei:04X}", str(tei), "发生事件站点起始TEI",
               base_offset + 1, base_offset + 2)
            bitmap = evt_data[3:]
            if bitmap:
                hit_teis = []
                for byte_idx, byte_val in enumerate(bitmap):
                    for bit in range(8):
                        if (byte_val >> bit) & 0x01:
                            hit_teis.append(tei + byte_idx * 8 + bit)
                preview = ",".join(str(t) for t in hit_teis[:32])
                if len(hit_teis) > 32:
                    preview += f"...(共{len(hit_teis)}个)"
                parsed = (f"{len(bitmap)}字节, 置位{len(hit_teis)}个TEI: {preview}"
                          if hit_teis else f"{len(bitmap)}字节, 无置位")
                _f(table, "节点位图", _hex(bitmap)[:60], parsed,
                   "第1个bit对应起始TEI，后续依次类推；1=发生事件",
                   base_offset + 3, base_offset + len(evt_data) - 1)
    elif evt_type in (3, 4):
        # 停复电事件-地址方式(表13)
        type_name = "停电事件(地址)" if evt_type == 3 else "上电事件(地址)"
        _f(table, "STA上报事件类型", f"0x{evt_type:02X}", type_name, "", base_offset, base_offset)
        if len(evt_data) >= 3:
            count = _uint16_le(evt_data, 1)
            _f(table, "电表个数", f"0x{count:04X}", str(count), "发生事件电表个数",
               base_offset + 1, base_offset + 2)
            off = 3
            for i in range(count):
                if off + 7 > len(evt_data):
                    _f(table, f"  电表{i+1} 数据不足", _hex(evt_data[off:]),
                       f"需要7字节，实际{len(evt_data) - off}字节",
                       "电表地址+带电状态不完整", base_offset + off, base_offset + len(evt_data) - 1)
                    off = len(evt_data)
                    break
                addr_raw, addr = _meter_addr(evt_data, off)
                status = evt_data[off + 6]
                status_str = "未停电" if status else "停电"
                _f(table, f"  电表{i+1}", f"{addr_raw} [{status_str}]", addr,
                   f"带电状态:{status_str}", base_offset + off, base_offset + off + 6)
                off += 7
            if off < len(evt_data):
                _remaining(table, evt_data, off, base_offset)
    elif evt_type == 0x33:
        # 即装即采事件(表14)
        _f(table, "STA上报事件类型", f"0x{evt_type:02X}", "即装即采(设备信息)", "",
           base_offset, base_offset)
        off = 1
        if off + 6 > len(evt_data):
            _f(table, "❌ 数据不足", _hex(evt_data[off:]), "需要6字节",
               "设备地址不完整", base_offset + off, base_offset + len(evt_data) - 1)
            return
        if off + 6 <= len(evt_data):
            addr_raw, addr = _mac_addr(evt_data, off)
            _f(table, "设备地址", addr_raw, addr, "STA模块通信地址",
               base_offset + off, base_offset + off + 5)
            off += 6
        if off < len(evt_data):
            proto = evt_data[off]
            proto_name = _EVENT_PROTOCOL_TYPE_MAP.get(proto, f"保留(0x{proto:02X})")
            _f(table, "设备通信协议类型", f"0x{proto:02X}", proto_name,
               "表14: 00透明传输 02=645-2007 03=698.45 其他保留",
               base_offset + off, base_offset + off)
            off += 1
        if off < len(evt_data):
            desc_len = evt_data[off]
            _f(table, "设备描述符长度", f"{desc_len}", str(desc_len), "",
               base_offset + off, base_offset + off)
            off += 1
            if off + desc_len <= len(evt_data):
                desc = evt_data[off:off + desc_len]
                try:
                    desc_str = desc.decode('ascii')
                except Exception:
                    desc_str = _hex(desc)
                _f(table, "设备描述符", _hex(desc)[:40], desc_str,
                   f"ASCII格式; 设备类型: {_device_desc_type(desc_str)}",
                   base_offset + off, base_offset + off + desc_len - 1)
                off += desc_len
            else:
                _f(table, "❌ 数据不足", _hex(evt_data[off:]), f"需要{desc_len}字节",
                   "设备描述符不完整", base_offset + off, base_offset + len(evt_data) - 1)
                return
        if off < len(evt_data):
            dev_count = evt_data[off]
            count_note = "不超过32" if dev_count <= 32 else "超出规范上限32（仍按实际数据解析）"
            _f(table, "下挂设备数量", f"{dev_count}", str(dev_count), count_note,
               base_offset + off, base_offset + off)
            off += 1
            for i in range(dev_count):
                dev_start = off
                if off >= len(evt_data):
                    _f(table, f"  下挂设备{i+1} 数据不足", "", "", "设备信息缺失",
                       base_offset + off, base_offset + len(evt_data) - 1)
                    break
                addr_len = evt_data[off]
                _f(table, f"  下挂设备{i+1}通信地址长度", f"{addr_len}", str(addr_len), "",
                   base_offset + off, base_offset + off)
                off += 1
                if off + addr_len > len(evt_data):
                    _f(table, f"  下挂设备{i+1} 数据不足", _hex(evt_data[off:]),
                       f"需要{addr_len}字节", "通信地址不完整",
                       base_offset + off, base_offset + len(evt_data) - 1)
                    off = len(evt_data)
                    break
                dev_addr = evt_data[off:off + addr_len]
                _f(table, f"  下挂设备{i+1}通信地址", _hex(dev_addr),
                   dev_addr.hex(), f"长度{addr_len}字节",
                   base_offset + off, base_offset + off + addr_len - 1)
                off += addr_len
                if off >= len(evt_data):
                    _f(table, f"  下挂设备{i+1} 数据不足", "", "", "缺少设备描述符长度",
                       base_offset + off, base_offset + len(evt_data) - 1)
                    break
                dev_desc_len = evt_data[off]
                _f(table, f"  下挂设备{i+1}设备描述符长度", f"{dev_desc_len}", str(dev_desc_len), "",
                   base_offset + off, base_offset + off)
                off += 1
                if off + dev_desc_len > len(evt_data):
                    _f(table, f"  下挂设备{i+1} 数据不足", _hex(evt_data[off:]),
                       f"需要{dev_desc_len}字节", "设备描述符不完整",
                       base_offset + off, base_offset + len(evt_data) - 1)
                    off = len(evt_data)
                    break
                dev_desc = evt_data[off:off + dev_desc_len]
                try:
                    dev_desc_str = dev_desc.decode('ascii')
                except Exception:
                    dev_desc_str = _hex(dev_desc)
                _f(table, f"  下挂设备{i+1}设备描述符", _hex(dev_desc)[:40], dev_desc_str,
                   f"ASCII格式; 设备类型: {_device_desc_type(dev_desc_str)}",
                   base_offset + off, base_offset + off + dev_desc_len - 1)
                off += dev_desc_len
                if off >= len(evt_data):
                    _f(table, f"  下挂设备{i+1} 数据不足", "", "", "缺少通信协议类型",
                       base_offset + off, base_offset + len(evt_data) - 1)
                    break
                dev_proto = evt_data[off]
                proto_name = _EVENT_PROTOCOL_TYPE_MAP.get(
                    dev_proto, f"保留(0x{dev_proto:02X})")
                _f(table, f"  下挂设备{i+1}通信协议类型", f"0x{dev_proto:02X}", proto_name,
                   "表14: 00透明传输 02=645-2007 03=698.45 其他保留",
                   base_offset + off, base_offset + off)
                off += 1
            if off < len(evt_data):
                _remaining(table, evt_data, off, base_offset)
    else:
        # 电能表事件或其他
        _f(table, "事件数据", _hex(evt_data), f"{len(evt_data)}字节",
           f"事件类型=0x{evt_type:02X}", base_offset, base_offset + len(evt_data) - 1)


# ═══════════════════════════════════════════════════════════
# 0x0011: 查询从节点主动注册
# ═══════════════════════════════════════════════════════════

def _parse_query_node_registration(payload: bytes, direction: int, base_offset: int) -> list:
    """查询从节点主动注册: 下行(表6)头20字节, 上行(表7)头36字节"""
    table = []
    if len(payload) < 2:
        _insufficient(table, payload, 0, 2, "查询从节点注册头", base_offset)
        return table
    version, hdr_len, b1 = _ver_hdr(payload)
    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len),
       "下行固定20字节" if direction == 0 else "上行固定36字节",
       base_offset, base_offset + 1)

    offset = 2
    if direction == 0:  # 下行(表6)
        force_resp = (b1 >> 4) & 0x01
        reg_param = (b1 >> 5) & 0x07
        _f(table, "强制应答标志", f"{force_resp}", "强制应答" if force_resp else "搜表完成应答",
           "表6 byte1 bit4", base_offset + 1, base_offset + 1)
        _f(table, "从节点注册参数", f"{reg_param}", str(reg_param), "固定为0",
           base_offset + 1, base_offset + 1)
        if offset + 2 > len(payload):
            _insufficient(table, payload, offset, 2, "保留", base_offset)
            return table
        _f(table, "保留", _hex(payload[offset:offset + 2]), "2字节", "",
           base_offset + offset, base_offset + offset + 1)
        offset += 2
        if offset + 4 > len(payload):
            _insufficient(table, payload, offset, 4, "报文序号", base_offset)
            return table
        seq = _uint32_le(payload, offset)
        _f(table, "报文序号", f"0x{seq:08X}", str(seq), "序号递增,重发不变",
           base_offset + offset, base_offset + offset + 3)
        offset += 4
        if offset + 6 > len(payload):
            _insufficient(table, payload, offset, 6, "源MAC地址", base_offset)
            return table
        raw, addr = _mac_addr(payload, offset)
        _f(table, "源MAC地址", raw, addr, "CCO的MAC地址",
           base_offset + offset, base_offset + offset + 5)
        offset += 6
        if offset + 6 > len(payload):
            _insufficient(table, payload, offset, 6, "目的MAC地址", base_offset)
            return table
        raw, addr = _mac_addr(payload, offset)
        _f(table, "目的MAC地址", raw, addr, "待查询站点MAC",
           base_offset + offset, base_offset + offset + 5)
        offset += 6
    else:  # 上行(表7)
        searching = (b1 >> 4) & 0x01
        reg_param = (b1 >> 5) & 0x07
        _f(table, "状态字段", f"{searching}", "STA正在搜表" if searching else "STA搜表完成",
           "表7 byte1 bit4", base_offset + 1, base_offset + 1)
        _f(table, "从节点注册参数", f"{reg_param}", str(reg_param), "固定为0",
           base_offset + 1, base_offset + 1)
        if offset >= len(payload):
            _insufficient(table, payload, offset, 1, "电能表数量", base_offset)
            return table
        cnt = payload[offset]
        _f(table, "电能表数量", f"0x{cnt:02X}", str(cnt), "STA搜到的电表数量",
           base_offset + offset, base_offset + offset)
        offset += 1
        if offset >= len(payload):
            _insufficient(table, payload, offset, 1, "产品类型", base_offset)
            return table
        pt = payload[offset]
        _f(table, "产品类型", f"0x{pt:02X}",
           _PRODUCT_TYPE_MAP.get(pt, f"保留({pt})"), "",
           base_offset + offset, base_offset + offset)
        offset += 1
        for label, size, parser in (
            ("设备地址", 6, _meter_addr),
            ("设备ID", 6, _mac_addr),
        ):
            if offset + size > len(payload):
                _insufficient(table, payload, offset, size, label, base_offset)
                return table
            raw, addr = parser(payload, offset)
            desc = "电能表/采集器地址" if label == "设备地址" else "STA本身唯一地址"
            _f(table, label, raw, addr, desc,
               base_offset + offset, base_offset + offset + size - 1)
            offset += size
        if offset + 4 > len(payload):
            _insufficient(table, payload, offset, 4, "报文序号", base_offset)
            return table
        seq = _uint32_le(payload, offset)
        _f(table, "报文序号", f"0x{seq:08X}", str(seq), "应与下行一致",
           base_offset + offset, base_offset + offset + 3)
        offset += 4
        if offset + 4 > len(payload):
            _insufficient(table, payload, offset, 4, "保留", base_offset)
            return table
        _f(table, "保留", _hex(payload[offset:offset + 4]), "4字节", "",
           base_offset + offset, base_offset + offset + 3)
        offset += 4
        for label, desc in (("源MAC地址", "发送站点MAC"), ("目的MAC地址", "CCO的MAC地址")):
            if offset + 6 > len(payload):
                _insufficient(table, payload, offset, 6, label, base_offset)
                return table
            raw, addr = _mac_addr(payload, offset)
            _f(table, label, raw, addr, desc,
               base_offset + offset, base_offset + offset + 5)
            offset += 6
        # 表7 报文头到 byte35 结束；规范未定义后续“电能表列表”，不猜测字段。
    _remaining(table, payload, offset, base_offset)
    return table


# ═══════════════════════════════════════════════════════════
# 0x0012: 启动从节点主动注册
# ═══════════════════════════════════════════════════════════

def _parse_start_node_registration(payload: bytes, direction: int, base_offset: int) -> list:
    """启动从节点注册(表5): 协议版本+头长度+强制应答+注册参数+保留(2B)+序号(4B)"""
    table = []
    if len(payload) < 8:
        _insufficient(table, payload, 0, 8, "启动从节点注册", base_offset)
        return table
    version, hdr_len, b1 = _ver_hdr(payload)
    force_resp = (b1 >> 4) & 0x01
    reg_param = (b1 >> 5) & 0x07
    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "固定为8", base_offset, base_offset + 1)
    _f(table, "强制应答标志", f"{force_resp}", "非强制应答" if force_resp == 0 else "强制应答",
       "表5 byte1 bit4，固定为0", base_offset + 1, base_offset + 1)
    _f(table, "从节点注册参数", f"{reg_param}", str(reg_param),
       "固定为1（表5 byte1 bit5-7）", base_offset + 1, base_offset + 1)
    _f(table, "保留", _hex(payload[2:4]), "2字节", "", base_offset + 2, base_offset + 3)
    seq = _uint32_le(payload, 4)
    _f(table, "报文序号", f"0x{seq:08X}", str(seq), "序号递增,重发不变",
       base_offset + 4, base_offset + 7)
    _remaining(table, payload, 8, base_offset)
    return table


# ═══════════════════════════════════════════════════════════
# 0x0013: 停止从节点主动注册
# ═══════════════════════════════════════════════════════════

def _parse_stop_node_registration(payload: bytes, direction: int, base_offset: int) -> list:
    """停止从节点注册(表8): 协议版本+头长度+保留(4b)+保留(2B)+序号(4B)"""
    table = []
    if len(payload) < 8:
        _insufficient(table, payload, 0, 8, "停止从节点注册", base_offset)
        return table
    version, hdr_len, b1 = _ver_hdr(payload)
    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "固定为8", base_offset, base_offset + 1)
    _f(table, "保留1", f"0x{(b1 >> 4) & 0x0F:X}", f"{(b1 >> 4) & 0x0F}", "4bit",
       base_offset + 1, base_offset + 1)
    _f(table, "保留2", _hex(payload[2:4]), "2字节", "", base_offset + 2, base_offset + 3)
    seq = _uint32_le(payload, 4)
    _f(table, "报文序号", f"0x{seq:08X}", str(seq), "序号递增,重发不变",
       base_offset + 4, base_offset + 7)
    _remaining(table, payload, 8, base_offset)
    return table


# ═══════════════════════════════════════════════════════════
# 0x0020: 确认/否认
# ═══════════════════════════════════════════════════════════

def _parse_confirm_deny(payload: bytes, direction: int, base_offset: int) -> list:
    """确认/否认(表17): 协议版本+头长度+方向位+确认位+保留(2b)+报文序号(16b)"""
    table = []
    if len(payload) < 4:
        _insufficient(table, payload, 0, 4, "确认/否认", base_offset)
        return table
    version, hdr_len, b1 = _ver_hdr(payload)
    dir_bit = (b1 >> 4) & 0x01
    confirm_bit = (b1 >> 5) & 0x01
    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "", base_offset, base_offset + 1)
    _f(table, "方向位", f"{dir_bit}", "上行" if dir_bit else "下行", "",
       base_offset + 1, base_offset + 1)
    _f(table, "确认位", f"{confirm_bit}", "确认" if confirm_bit else "否认", "",
       base_offset + 1, base_offset + 1)
    _f(table, "保留", f"{(b1 >> 6) & 0x03:02b}", "", "2bit",
       base_offset + 1, base_offset + 1)
    seq = _uint16_le(payload, 2)
    _f(table, "报文序号", f"0x{seq:04X}", str(seq), "用于判断确认/否认是否过期",
       base_offset + 2, base_offset + 3)
    _remaining(table, payload, 4, base_offset)
    return table


# ═══════════════════════════════════════════════════════════
# 0x0030~0x0036: 升级报文
# ═══════════════════════════════════════════════════════════

def _parse_start_upgrade(payload: bytes, direction: int, base_offset: int) -> list:
    """开始升级: 下行(表18), 上行(表24)"""
    table = []
    if len(payload) < 2:
        _insufficient(table, payload, 0, 2, "开始升级", base_offset)
        return table
    version, hdr_len, b1 = _ver_hdr(payload)
    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "", base_offset, base_offset + 1)
    _f(table, "保留", f"0x{(b1 >> 4) & 0x0F:X}", f"{(b1 >> 4) & 0x0F}", "byte1 bit4-7",
       base_offset + 1, base_offset + 1)
    offset = 2
    if direction == 0:  # 下行
        if offset + 2 > len(payload):
            _insufficient(table, payload, offset, 2, "保留", base_offset)
            return table
        _f(table, "保留", _hex(payload[offset:offset + 2]), "2字节", "byte2-3",
           base_offset + offset, base_offset + offset + 1)
        offset += 2
        if offset + 4 > len(payload):
            _insufficient(table, payload, offset, 4, "升级ID", base_offset)
            return table
        uid = _uint32_le(payload, offset)
        _f(table, "升级ID", f"0x{uid:08X}", str(uid), "区分每次升级,不为0",
           base_offset + offset, base_offset + offset + 3)
        offset += 4
        if offset + 2 > len(payload):
            _insufficient(table, payload, offset, 2, "升级时间窗", base_offset)
            return table
        tw = _uint16_le(payload, offset)
        _f(table, "升级时间窗", f"0x{tw:04X}", f"{tw}分钟", "升级最长时间",
           base_offset + offset, base_offset + offset + 1)
        offset += 2
        if offset + 2 > len(payload):
            _insufficient(table, payload, offset, 2, "升级块大小", base_offset)
            return table
        bs = _uint16_le(payload, offset)
        bs_note = "允许:100/200/300/400" if bs in (100, 200, 300, 400) else "规范外取值"
        _f(table, "升级块大小", f"0x{bs:04X}", f"{bs}字节", bs_note,
           base_offset + offset, base_offset + offset + 1)
        offset += 2
        if offset + 4 > len(payload):
            _insufficient(table, payload, offset, 4, "升级文件大小", base_offset)
            return table
        fs = _uint32_le(payload, offset)
        _f(table, "升级文件大小", f"0x{fs:08X}", f"{fs}字节", "升级文件字节数",
           base_offset + offset, base_offset + offset + 3)
        offset += 4
        if offset + 4 > len(payload):
            _insufficient(table, payload, offset, 4, "文件CRC校验", base_offset)
            return table
        crc = _uint32_le(payload, offset)
        _f(table, "文件CRC校验", f"0x{crc:08X}", f"0x{crc:08X}", "CRC-32校验",
           base_offset + offset, base_offset + offset + 3)
        offset += 4
    else:  # 上行(表24)
        if offset >= len(payload):
            _insufficient(table, payload, offset, 1, "保留", base_offset)
            return table
        _f(table, "保留", f"0x{payload[offset]:02X}", "", "byte2",
           base_offset + offset, base_offset + offset)
        offset += 1
        if offset >= len(payload):
            _insufficient(table, payload, offset, 1, "开始升级结果码", base_offset)
            return table
        code = payload[offset]
        _f(table, "开始升级结果码", f"0x{code:02X}", "成功" if code == 0 else f"失败({code})",
           "0=成功,其他=失败", base_offset + offset, base_offset + offset)
        offset += 1
        if offset + 4 > len(payload):
            _insufficient(table, payload, offset, 4, "升级ID", base_offset)
            return table
        uid = _uint32_le(payload, offset)
        _f(table, "升级ID", f"0x{uid:08X}", str(uid), "STA当前升级流程ID",
           base_offset + offset, base_offset + offset + 3)
        offset += 4
    _remaining(table, payload, offset, base_offset)
    return table


def _parse_stop_upgrade(payload: bytes, direction: int, base_offset: int) -> list:
    """停止升级(表19)"""
    table = []
    if len(payload) < 8:
        _insufficient(table, payload, 0, 8, "停止升级", base_offset)
        return table
    version, hdr_len, b1 = _ver_hdr(payload)
    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "", base_offset, base_offset + 1)
    _f(table, "保留", f"0x{(b1 >> 4) & 0x0F:X}", f"{(b1 >> 4) & 0x0F}", "byte1 bit4-7",
       base_offset + 1, base_offset + 1)
    _f(table, "保留", _hex(payload[2:4]), "2字节", "byte2-3", base_offset + 2, base_offset + 3)
    uid = _uint32_le(payload, 4)
    _f(table, "升级ID", f"0x{uid:08X}", str(uid), "使用0终止本次升级",
       base_offset + 4, base_offset + 7)
    offset = 8
    _remaining(table, payload, offset, base_offset)
    return table


def _parse_file_transfer(payload: bytes, direction: int, base_offset: int) -> list:
    """传输文件数据(表20)"""
    table = []
    if len(payload) < 4:
        _insufficient(table, payload, 0, 12, "传输文件数据", base_offset)
        return table
    version, hdr_len, b1 = _ver_hdr(payload)
    block_size = _uint16_le(payload, 2)
    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "", base_offset, base_offset + 1)
    _f(table, "保留", f"0x{(b1 >> 4) & 0x0F:X}", f"{(b1 >> 4) & 0x0F}", "byte1 bit4-7",
       base_offset + 1, base_offset + 1)
    _f(table, "数据块大小", f"0x{block_size:04X}", f"{block_size}字节", "数据块包含的字节数",
       base_offset + 2, base_offset + 3)
    offset = 4
    if offset + 4 > len(payload):
        _insufficient(table, payload, offset, 4, "升级ID", base_offset)
        return table
    uid = _uint32_le(payload, offset)
    _f(table, "升级ID", f"0x{uid:08X}", str(uid), "", base_offset + offset, base_offset + offset + 3)
    offset += 4
    if offset + 4 > len(payload):
        _insufficient(table, payload, offset, 4, "数据块编号", base_offset)
        return table
    blk_seq = _uint32_le(payload, offset)
    _f(table, "数据块编号", f"0x{blk_seq:08X}", str(blk_seq), "每帧1块,编号递增",
       base_offset + offset, base_offset + offset + 3)
    offset += 4
    if offset < len(payload):
        file_data = payload[offset:]
        note = "升级文件数据"
        if block_size and len(file_data) < block_size:
            note += f"（声明块大小{block_size}字节，实际{len(file_data)}字节，截断）"
        elif block_size and len(file_data) > block_size:
            note += f"（超出声明块大小{block_size}字节）"
        _f(table, "数据块", _hex(file_data), f"{len(file_data)}字节", note,
           base_offset + offset, base_offset + len(payload) - 1)
    return table


def _parse_file_transfer_broadcast(payload: bytes, direction: int, base_offset: int) -> list:
    """传输文件数据(单播转本地广播) - 同0x0032"""
    return _parse_file_transfer(payload, direction, base_offset)


def _parse_query_upgrade_status(payload: bytes, direction: int, base_offset: int) -> list:
    """查询站点升级状态: 下行(表21), 上行(表25)"""
    table = []
    if len(payload) < 4:
        _insufficient(table, payload, 0, 12, "查询升级状态", base_offset)
        return table
    version, hdr_len, b1 = _ver_hdr(payload)
    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "", base_offset, base_offset + 1)
    if direction == 0:  # 下行(表21)
        _f(table, "保留", f"0x{(b1 >> 4) & 0x0F:X}", f"{(b1 >> 4) & 0x0F}", "byte1 bit4-7",
           base_offset + 1, base_offset + 1)
        if len(payload) < 12:
            _insufficient(table, payload, 2, 10, "查询升级状态下行", base_offset)
            return table
        block_cnt = _uint16_le(payload, 2)
        desc = "查询所有块状态" if block_cnt == 0xFFFF else f"{block_cnt}个块"
        _f(table, "连续查询块数", f"0x{block_cnt:04X}", desc, "0xFFFF=查询所有",
           base_offset + 2, base_offset + 3)
        start_blk = _uint32_le(payload, 4)
        _f(table, "起始块号", f"0x{start_blk:08X}", str(start_blk), "",
           base_offset + 4, base_offset + 7)
        uid = _uint32_le(payload, 8)
        _f(table, "升级ID", f"0x{uid:08X}", str(uid), "",
           base_offset + 8, base_offset + 11)
        offset = 12
    else:  # 上行(表25)
        status = (b1 >> 4) & 0x0F
        status_name = _UPGRADE_STATUS_MAP.get(status, f"保留({status})")
        _f(table, "升级状态", f"{status}", status_name, "", base_offset + 1, base_offset + 1)
        if len(payload) < 12:
            _insufficient(table, payload, 2, 10, "查询升级状态上行", base_offset)
            return table
        valid_blocks = _uint16_le(payload, 2)
        _f(table, "有效块数", f"0x{valid_blocks:04X}", str(valid_blocks), "位图中有效块数",
           base_offset + 2, base_offset + 3)
        start_blk = _uint32_le(payload, 4)
        _f(table, "起始块号", f"0x{start_blk:08X}", str(start_blk), "",
           base_offset + 4, base_offset + 7)
        uid = _uint32_le(payload, 8)
        _f(table, "升级ID", f"0x{uid:08X}", str(uid), "空闲态回复0",
           base_offset + 8, base_offset + 11)
        offset = 12
        if offset < len(payload):
            bitmap = payload[offset:]
            _f(table, "位图", _hex(bitmap)[:60], f"{len(bitmap)}字节",
               "0=未收到, 1=已收到", base_offset + offset, base_offset + len(payload) - 1)
            offset = len(payload)
    _remaining(table, payload, offset, base_offset)
    return table


def _parse_execute_upgrade(payload: bytes, direction: int, base_offset: int) -> list:
    """执行升级(表22): 等待复位时间(16b)+升级ID(32b)+试运行时间(32b)"""
    table = []
    if len(payload) < 4:
        _insufficient(table, payload, 0, 12, "执行升级", base_offset)
        return table
    version, hdr_len, b1 = _ver_hdr(payload)
    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "", base_offset, base_offset + 1)
    _f(table, "保留", f"0x{(b1 >> 4) & 0x0F:X}", f"{(b1 >> 4) & 0x0F}", "byte1 bit4-7",
       base_offset + 1, base_offset + 1)
    if len(payload) < 12:
        _insufficient(table, payload, 2, 10, "执行升级", base_offset)
        return table
    wait_reset = _uint16_le(payload, 2)
    _f(table, "等待复位时间", f"0x{wait_reset:04X}", f"{wait_reset}秒",
       "站点收到后等待该时间重启", base_offset + 2, base_offset + 3)
    uid = _uint32_le(payload, 4)
    _f(table, "升级ID", f"0x{uid:08X}", str(uid), "",
       base_offset + 4, base_offset + 7)
    trial = _uint32_le(payload, 8)
    _f(table, "试运行时间", f"0x{trial:08X}", f"{trial}秒", "0=不需要试运行",
       base_offset + 8, base_offset + 11)
    offset = 12
    _remaining(table, payload, offset, base_offset)
    return table


def _parse_query_site_info(payload: bytes, direction: int, base_offset: int) -> list:
    """查询站点信息: 下行(表23), 上行(表26)"""
    table = []
    if len(payload) < 4:
        _insufficient(table, payload, 0, 4, "查询站点信息", base_offset)
        return table
    version, hdr_len, b1 = _ver_hdr(payload)
    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "", base_offset, base_offset + 1)

    if direction == 0:  # 下行(表23)
        # 表23: 保留=byte1 bit4-7(低4位) + byte2(高8位)，共12bit
        reserved = ((b1 >> 4) & 0x0F) | (payload[2] << 4)
        elem_count = payload[3]
        _f(table, "保留", f"0x{reserved:03X}", f"{(b1 >> 4) & 0x0F} {payload[2]:02X}",
           "byte1 bit4-7 + byte2，共12bit", base_offset + 1, base_offset + 2)
        _f(table, "信息列表元素个数", f"{elem_count}", str(elem_count), "",
           base_offset + 3, base_offset + 3)
        offset = 4
        for i in range(elem_count):
            if offset >= len(payload):
                _insufficient(table, payload, offset, 1, f"信息元素{i+1}", base_offset)
                return table
            elem_id = payload[offset]
            elem_name = _SITE_INFO_ELEM_MAP.get(elem_id, f"保留(0x{elem_id:02X})")
            _f(table, f"  元素{i+1} ID", f"0x{elem_id:02X}", elem_name, "",
               base_offset + offset, base_offset + offset)
            offset += 1
    else:  # 上行(表26)
        _f(table, "保留", f"0x{(b1 >> 4) & 0x0F:X}", f"{(b1 >> 4) & 0x0F}", "byte1 bit4-7",
           base_offset + 1, base_offset + 1)
        _f(table, "保留", f"0x{payload[2]:02X}", "", "byte2", base_offset + 2, base_offset + 2)
        elem_count = payload[3]
        _f(table, "信息数据列表元素个数", f"{elem_count}", str(elem_count), "",
           base_offset + 3, base_offset + 3)
        if len(payload) < 8:
            _insufficient(table, payload, 4, 4, "升级ID", base_offset)
            return table
        uid = _uint32_le(payload, 4)
        _f(table, "升级ID", f"0x{uid:08X}", str(uid), "",
           base_offset + 4, base_offset + 7)
        offset = 8
        for i in range(elem_count):
            if offset + 2 > len(payload):
                _insufficient(table, payload, offset, 2, f"元素{i+1}头", base_offset)
                return table
            elem_id = payload[offset]
            elem_len = payload[offset + 1]
            elem_name = _SITE_INFO_ELEM_MAP.get(elem_id, f"保留(0x{elem_id:02X})")
            if offset + 2 + elem_len > len(payload):
                _insufficient(table, payload, offset + 2, elem_len, f"元素{i+1}数据", base_offset)
                return table
            elem_data = payload[offset + 2:offset + 2 + elem_len]
            val_str, val_desc = _site_info_elem_value(elem_id, elem_data)
            parsed = f"{elem_name}: {val_str}"
            offset += 2
            _f(table, f"  元素{i+1}", f"ID=0x{elem_id:02X} 长度={elem_len}",
               parsed, f"信息列表元素（表27）; {val_desc}",
               base_offset + offset - 2, base_offset + offset + elem_len - 1)
            offset += elem_len
    _remaining(table, payload, offset, base_offset)
    return table


# ═══════════════════════════════════════════════════════════
# 0x0040: 抄控器CCO (表40)
# ═══════════════════════════════════════════════════════════

def _parse_meter_controller_cco(payload: bytes, direction: int, base_offset: int) -> list:
    """抄控器-CCO报文(表40): 协议类型(8b) + 报文长度(16b) + 报文内容"""
    table = []
    if len(payload) < 3:
        _f(table, "❌ 数据不足", "", "", "抄控器CCO数据域不足3字节",
           base_offset, base_offset + max(len(payload) - 1, 0))
        return table
    offset = 0
    proto_type = payload[offset]
    proto_name = "Q/GDW10376.2-2019" if proto_type == 0 else f"备用({proto_type})"
    _f(table, "协议类型", f"0x{proto_type:02X}", proto_name, "", base_offset, base_offset)
    offset += 1
    msg_len = _uint16_le(payload, offset)
    _f(table, "报文长度", f"0x{msg_len:04X}", f"{msg_len}字节", "交互报文内容长度",
       base_offset + offset, base_offset + offset + 1)
    offset += 2
    if offset < len(payload):
        content = payload[offset:]
        note = "参考Q/GDW10376.2-2019协议"
        if len(content) < msg_len:
            note += f"（声明{msg_len}字节，实际仅{len(content)}字节，数据截断）"
        elif len(content) > msg_len:
            note += f"（声明{msg_len}字节，实际{len(content)}字节，含额外数据）"
        _f(table, "报文内容", _hex(content)[:80], f"{len(content)}字节",
           note, base_offset + offset, base_offset + len(payload) - 1)
    elif msg_len > 0:
        _f(table, "❌ 报文内容缺失", "", f"声明{msg_len}字节，实际0字节",
           "报文长度非0但无内容", base_offset + offset, base_offset + offset)
    return table


# ═══════════════════════════════════════════════════════════
# 0x0041: 抄控器数据透传串口转发 (表41)
# ═══════════════════════════════════════════════════════════

def _parse_meter_controller_serial(payload: bytes, direction: int, base_offset: int) -> list:
    """抄控器数据透传串口转发(表41):
    协议类型(8b) + 启动标志(1b)+保留(7b) + 串口波特率(32b) + 保留(32b) + 报文长度(16b) + 报文内容
    """
    table = []
    if len(payload) < 12:
        _insufficient(table, payload, 0, 12, "抄控器串口转发", base_offset)
        return table
    offset = 0
    proto_type = payload[offset]
    proto_name = "透明传输" if proto_type == 0 else f"备用({proto_type})"
    _f(table, "协议类型", f"0x{proto_type:02X}", proto_name, "", base_offset, base_offset)
    offset += 1
    b1 = payload[offset]
    start_flag = b1 & 0x01
    reserved1 = (b1 >> 1) & 0x7F
    _f(table, "启动标志", f"{start_flag}", "需要转发到串口" if start_flag else "无需转发到串口",
       "", base_offset + offset, base_offset + offset)
    _f(table, "保留", f"0x{reserved1:02X}", f"bits1-7={reserved1:07b}", "",
       base_offset + offset, base_offset + offset)
    offset += 1
    baud = _uint32_le(payload, offset)
    baud_desc = "默认波特率" if baud == 0 else f"{baud}bps"
    _f(table, "串口波特率", f"0x{baud:08X}", baud_desc, "非0按此波特率设置",
       base_offset + offset, base_offset + offset + 3)
    offset += 4
    _f(table, "保留", _hex(payload[offset:offset+4]), "", "",
       base_offset + offset, base_offset + offset + 3)
    offset += 4
    msg_len = _uint16_le(payload, offset)
    _f(table, "报文长度", f"0x{msg_len:04X}", f"{msg_len}字节", "交互报文内容长度",
       base_offset + offset, base_offset + offset + 1)
    offset += 2
    if offset < len(payload):
        content = payload[offset:]
        note = "转发到终端/电表串口的数据"
        if len(content) < msg_len:
            note += f"（声明{msg_len}字节，实际仅{len(content)}字节，数据截断）"
        elif len(content) > msg_len:
            note += f"（声明{msg_len}字节，实际{len(content)}字节，含额外数据）"
        _f(table, "报文内容", _hex(content)[:80], f"{len(content)}字节",
           note, base_offset + offset, base_offset + len(payload) - 1)
    return table


# ═══════════════════════════════════════════════════════════
# 0x00A0: 鉴权安全
# ═══════════════════════════════════════════════════════════

def _parse_auth_security(payload: bytes, direction: int, base_offset: int) -> list:
    """鉴权安全报文(端口号0x1A)"""
    table = []
    _f(table, "鉴权安全数据", _hex(payload)[:80], f"{len(payload)}字节",
       "4-3 规范未定义该报文业务数据字段格式，按原始字节显示",
       base_offset, base_offset + max(len(payload) - 1, 0))
    return table


# ═══════════════════════════════════════════════════════════
# 0x00A1: 台区户变关系识别 (表29-36)
# ═══════════════════════════════════════════════════════════

_FEATURE_TYPE_MAP = {
    0x01: "工频电压特征",
    0x02: "工频频率特征",
    0x03: "工频周期特征",
}

_COLLECT_TYPE_MAP = {
    0x01: "台区特征采集启动",
    0x02: "台区特征信息收集",
    0x03: "台区特征信息告知",
    0x04: "台区判别结果查询",
    0x05: "台区判别结果信息",
}


_FEATURE_SYMBOL = {0x01: "V", 0x02: "F", 0x03: "T"}


def _parse_feature_sequence(table: list, payload: bytes, offset: int,
                            feature_type: int, prefix: str,
                            base_offset: int) -> Tuple[int, bool]:
    """解析表33/34/35 台区特征信息序列：保留(1B) + 三出线报告数量(3B) + 2B×N。

    返回 (下一偏移, 是否截断)。
    """
    if offset + 4 > len(payload):
        _insufficient(table, payload, offset, 4, f"{prefix}头", base_offset)
        return len(payload), True
    reserved = payload[offset]
    counts = [payload[offset + 1], payload[offset + 2], payload[offset + 3]]
    _f(table, f"{prefix}保留", f"0x{reserved:02X}", str(reserved), "",
       base_offset + offset, base_offset + offset)
    line_names = ("第一出线报告数量", "第二出线报告数量", "第三出线报告数量")
    for idx, count in enumerate(counts):
        _f(table, f"{prefix}{line_names[idx]}", f"0x{count:02X}", str(count), "",
           base_offset + offset + 1 + idx, base_offset + offset + 1 + idx)
    cur = offset + 4
    symbol = _FEATURE_SYMBOL.get(feature_type, "X")
    for line_idx, count in enumerate(counts):
        if count == 0:
            continue
        need = count * 2
        if cur + need > len(payload):
            avail = max(len(payload) - cur, 0)
            _f(table, f"❌ {prefix}第{line_idx + 1}出线数据不足",
               _hex(payload[cur:])[:60],
               f"声明{count}个(需{need}字节)，实际仅{avail}字节", "",
               base_offset + cur, base_offset + max(len(payload) - 1, cur))
            return len(payload), True
        for i in range(count):
            raw2 = payload[cur:cur + 2]
            if feature_type == 0x01:
                parsed = f"{_bcd2_value(raw2, 1)} V"
                desc = "工频电压值（BCD XXX.X）"
            elif feature_type == 0x02:
                parsed = f"{_bcd2_value(raw2, 2)} Hz"
                desc = "工频频率值（BCD XX.XX）"
            elif feature_type == 0x03:
                signed = int.from_bytes(raw2, 'little', signed=True)
                parsed = f"{signed}（偏差 {signed / 3125:.3f} ms）"
                desc = "工频周期相对20ms偏差（有符号HEX，单位1/3125000s）"
            else:
                parsed = f"0x{int.from_bytes(raw2, 'little'):04X}"
                desc = "未知特征类型原始值"
            _f(table, f"{prefix}第{line_idx + 1}出线{symbol}{i + 1}",
               _hex(raw2), parsed, desc, base_offset + cur, base_offset + cur + 1)
            cur += 2
    return cur, False


def _parse_district_transformer(payload: bytes, direction: int, base_offset: int) -> list:
    """台区户变关系识别(表29): 12字节报文头 + DATA"""
    table = []
    if len(payload) < 12:
        _insufficient(table, payload, 0, 12, "台区户变关系识别", base_offset)
        return table
    offset = 0
    b0 = payload[0]
    version = b0 & 0x3F
    b1 = payload[1]
    # 报文头长度(6bit): 字节1[bit3-0] 是高 4 位、字节0[bit7-6] 是低 2 位，
    # 值即报文头的字节数（口径同本文件 _parse_comm_test）
    hdr_len = ((b1 & 0x0F) << 2) | ((b0 >> 6) & 0x03)
    dir_bit = (b1 >> 4) & 0x01
    start_bit = (b1 >> 5) & 0x01
    phase = (b1 >> 6) & 0x03
    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "", base_offset, base_offset + 1)
    _f(table, "方向位", f"{dir_bit}", "上行(STA→CCO)" if dir_bit else "下行(CCO→STA)",
       "", base_offset + 1, base_offset + 1)
    _f(table, "启动位", f"{start_bit}", "来自启动站" if start_bit else "来自从动站",
       "", base_offset + 1, base_offset + 1)
    phase_names = {0: "默认相位", 1: "第一出线", 2: "第二出线", 3: "第三出线"}
    _f(table, "采集相位", f"{phase}", phase_names.get(phase, str(phase)),
       "", base_offset + 1, base_offset + 1)
    seq = _uint16_le(payload, 2)
    _f(table, "报文序号", f"0x{seq:04X}", str(seq), "", base_offset + 2, base_offset + 3)
    mac_raw, mac_str = _mac_addr(payload, 4)
    _f(table, "MAC地址", mac_raw, mac_str, "大端序", base_offset + 4, base_offset + 9)
    feature_type = payload[10]
    _f(table, "特征类型", f"0x{feature_type:02X}",
       _FEATURE_TYPE_MAP.get(feature_type, f"保留(0x{feature_type:02X})"),
       "", base_offset + 10, base_offset + 10)
    collect_type = payload[11]
    _f(table, "采集类型", f"0x{collect_type:02X}",
       _COLLECT_TYPE_MAP.get(collect_type, f"保留(0x{collect_type:02X})"),
       "", base_offset + 11, base_offset + 11)
    offset = 12
    # 根据采集类型解析DATA
    if collect_type == 0x01:  # 台区特征采集启动(表31)
        if len(payload) < offset + 8:
            _insufficient(table, payload, offset, 8, "台区特征采集启动", base_offset)
            offset = len(payload)
        else:
            ntb = _uint32_le(payload, offset)
            _f(table, "起始NTB", f"0x{ntb:08X}", str(ntb), "全网开始采集时刻",
               base_offset + offset, base_offset + offset + 3)
            period = payload[offset + 4]
            _f(table, "采集周期", f"0x{period:02X}", f"{period}秒", "", base_offset + offset + 4, base_offset + offset + 4)
            count = payload[offset + 5]
            _f(table, "采集数量", f"0x{count:02X}", str(count), "连续采集特征信息数量",
               base_offset + offset + 5, base_offset + offset + 5)
            seq_no = payload[offset + 6]
            _f(table, "采集序列号", f"0x{seq_no:02X}", str(seq_no), "第几次启动采集",
               base_offset + offset + 6, base_offset + offset + 6)
            reserved = payload[offset + 7]
            _f(table, "保留", f"0x{reserved:02X}", str(reserved), "",
               base_offset + offset + 7, base_offset + offset + 7)
            offset += 8
    elif collect_type == 0x03:  # 台区特征信息告知(表32)
        if len(payload) < offset + 8:
            _insufficient(table, payload, offset, 8, "台区特征信息告知", base_offset)
            offset = len(payload)
        else:
            b0, b1 = payload[offset], payload[offset + 1]
            tei = b0 | ((b1 & 0x0F) << 8)
            collect_method = (b1 >> 4) & 0x03
            reserved = (b1 >> 6) & 0x03
            _f(table, "TEI", f"0x{tei:03X}", str(tei), "", base_offset + offset, base_offset + offset + 1)
            method_map = {0: "保留", 1: "下降沿采集", 2: "上升沿采集", 3: "双沿采集"}
            _f(table, "采集方式", f"{collect_method}", method_map.get(collect_method, str(collect_method)),
               "仅工频周期特征有效", base_offset + offset + 1, base_offset + offset + 1)
            _f(table, "保留", f"0x{reserved:02X}", str(reserved), "bits14-15",
               base_offset + offset + 1, base_offset + offset + 1)
            collect_seq = payload[offset + 2]
            _f(table, "采集序列号", f"0x{collect_seq:02X}", str(collect_seq), "第几次采集活动",
               base_offset + offset + 2, base_offset + offset + 2)
            total_count = payload[offset + 3]
            _f(table, "告知总数量", f"0x{total_count:02X}", str(total_count), "特征信息序列数据个数",
               base_offset + offset + 3, base_offset + offset + 3)
            ntb1 = _uint32_le(payload, offset + 4)
            _f(table, "起始采集NTB1", f"0x{ntb1:08X}", str(ntb1), "第一个特征数据采集时刻",
               base_offset + offset + 4, base_offset + offset + 7)
            offset += 8
            offset, _ = _parse_feature_sequence(
                table, payload, offset, feature_type, "台区特征信息序列1-", base_offset)
            # 双沿采集(仅工频周期)追加 NTB2 + 序列2
            if feature_type == 0x03 and collect_method == 3 and offset < len(payload):
                if len(payload) < offset + 4:
                    _insufficient(table, payload, offset, 4, "起始采集NTB2", base_offset)
                    offset = len(payload)
                else:
                    ntb2 = _uint32_le(payload, offset)
                    _f(table, "起始采集NTB2", f"0x{ntb2:08X}", str(ntb2),
                       "上升沿数据采集起始时刻", base_offset + offset, base_offset + offset + 3)
                    offset += 4
                    offset, _ = _parse_feature_sequence(
                        table, payload, offset, feature_type, "台区特征信息序列2-", base_offset)
    elif collect_type == 0x05:  # 台区判别结果信息(表36)
        if len(payload) < offset + 10:
            _insufficient(table, payload, offset, 10, "台区判别结果信息", base_offset)
            offset = len(payload)
        else:
            tei = _uint16_le(payload, offset)
            _f(table, "TEI", f"0x{tei:04X}", str(tei), "STA的TEI标识",
               base_offset + offset, base_offset + offset + 1)
            end_flag = payload[offset + 2]
            _f(table, "结束标志", f"0x{end_flag:02X}",
               "识别过程结束" if end_flag == 1 else ("识别进行中" if end_flag == 0 else f"保留({end_flag})"),
               "", base_offset + offset + 2, base_offset + offset + 2)
            result = payload[offset + 3]
            result_map = {0: "识别结果未知", 1: "是本台区", 2: "不是本台区"}
            _f(table, "台区识别结果", f"0x{result:02X}", result_map.get(result, f"保留({result})"),
               "", base_offset + offset + 3, base_offset + offset + 3)
            cco_raw, cco_str = _mac_addr(payload, offset + 4)
            _f(table, "正确隶属CCO地址", cco_raw, cco_str, "非本台区时填充",
               base_offset + offset + 4, base_offset + offset + 9)
            offset += 10
    elif collect_type in (0x02, 0x04):
        if offset < len(payload):
            _remaining(table, payload, offset, base_offset)
            offset = len(payload)
    _remaining(table, payload, offset, base_offset)
    return table


# ═══════════════════════════════════════════════════════════
# 0x00A2: 查询ID信息 (表38/39)
# ═══════════════════════════════════════════════════════════

_ID_TYPE_MAP = {
    0: "模块ID（兼容历史扩展协议）",
    1: "芯片ID",
    2: "模块ID",
}

_CHIP_DEVICE_TYPE_MAP = {
    1: "窄带载波通信单元",
    2: "高速载波通信单元",
    3: "双模通信单元",
}


def _parse_chip_id(table: list, chip: bytes, base_offset: int) -> None:
    """附录A 芯片ID信息（24字节）逐字段展开。"""
    if len(chip) < 24:
        _insufficient(table, chip, 0, 24, "芯片ID", base_offset)
        return
    _f(table, "芯片ID固定标识1", _hex(chip[0:3]),
       "✓ 01 02 9C" if chip[0:3] == b"\x01\x02\x9C" else "✗ 非规范值",
       "附录A：固定值 0x01 0x02 0x9C", base_offset, base_offset + 2)
    _f(table, "芯片ID固定标识2", _hex(chip[3:6]),
       "✓ 01 C1 FB（中国电力科学研究院）" if chip[3:6] == b"\x01\xC1\xFB"
       else "✗ 非规范值",
       "附录A：固定值 0x01C1FB", base_offset + 3, base_offset + 5)
    dev = chip[6]
    _f(table, "芯片ID设备类型", f"0x{dev:02X}",
       _CHIP_DEVICE_TYPE_MAP.get(dev, f"保留({dev})"),
       "附录A：1窄带载波通信单元/2高速载波通信单元/3双模通信单元",
       base_offset + 6, base_offset + 6)
    _f(table, "芯片厂商代码", _hex(chip[7:9]), f"0x{chip[7]:02X}{chip[8]:02X}",
       "附录A：厂商代码（十六进制）", base_offset + 7, base_offset + 8)
    _f(table, "芯片型号", _hex(chip[9:11]), f"0x{chip[9]:02X}{chip[10]:02X}",
       "附录A：芯片型号（十六进制）", base_offset + 9, base_offset + 10)
    _f(table, "设备序列号", _hex(chip[11:16]), chip[11:16].hex().upper(),
       "附录A：设备序列号（十六进制）", base_offset + 11, base_offset + 15)
    _f(table, "芯片ID校验码", _hex(chip[16:24]), chip[16:24].hex().upper(),
       "附录A：校验码（私有算法）", base_offset + 16, base_offset + 23)


def _parse_query_id_info(payload: bytes, direction: int, base_offset: int) -> list:
    """查询ID信息 下行(表38)/上行(表39)"""
    table = []
    if len(payload) < 4:
        _insufficient(table, payload, 0, 4, "查询ID信息", base_offset)
        return table
    version, hdr_len, b1 = _ver_hdr(payload)
    dir_bit = (b1 >> 4) & 0x01
    id_type = (b1 >> 5) & 0x07
    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "帧头长度", f"{hdr_len}", str(hdr_len), "", base_offset, base_offset + 1)
    _f(table, "方向位", f"{dir_bit}", "上行(STA→CCO)" if dir_bit else "下行(CCO→STA)",
       "", base_offset + 1, base_offset + 1)
    _f(table, "ID类型", f"{id_type}", _ID_TYPE_MAP.get(id_type, f"保留({id_type})"),
       "", base_offset + 1, base_offset + 1)
    seq = _uint16_le(payload, 2)
    _f(table, "报文序号", f"0x{seq:04X}", str(seq), "", base_offset + 2, base_offset + 3)
    offset = 4
    # 上行报文有额外字段
    if dir_bit == 1:
        if len(payload) < 5:
            _insufficient(table, payload, 4, 1, "ID长度", base_offset)
            return table
        id_len = payload[offset]
        _f(table, "ID长度N", f"0x{id_len:02X}", f"{id_len}字节",
           "芯片ID长度为24，模块ID长度为11", base_offset + offset, base_offset + offset)
        offset += 1
        if offset + id_len > len(payload):
            _insufficient(table, payload, offset, id_len, "ID信息", base_offset)
            return table
        id_data = payload[offset:offset + id_len]
        _f(table, "ID信息", _hex(id_data)[:80], f"{id_len}字节",
           "芯片/模块ID原始字节", base_offset + offset,
           base_offset + offset + id_len - 1)
        if id_type == 1:
            if id_len != 24:
                _f(table, "⚠ 芯片ID长度异常", f"{id_len}字节", "规范要求24字节",
                   "ID类型为芯片ID但长度不是24", base_offset + 4, base_offset + 4)
            if id_len == 24:
                _parse_chip_id(table, id_data, base_offset + offset)
            else:
                _f(table, "芯片ID解析跳过", _hex(id_data)[:80],
                   f"{id_len}字节", "长度非24字节，不按芯片ID结构展开",
                   base_offset + offset, base_offset + offset + id_len - 1)
        else:
            _f(table, "ID信息说明", f"{id_len}字节",
               "模块ID（规范未定义内部字段格式，按原始HEX显示）", "",
               base_offset + offset, base_offset + offset + id_len - 1)
            if id_type in (0, 2) and id_len != 11:
                _f(table, "⚠ 模块ID长度异常", f"{id_len}字节",
                   "规范要求11字节", "ID类型为模块ID但长度不是11",
                   base_offset + 4, base_offset + 4)
        offset += id_len
        if offset < len(payload):
            dev_type = payload[offset]
            _f(table, "设备类型", f"0x{dev_type:02X}",
               _DEVICE_TYPE_MAP.get(dev_type, f"保留({dev_type})"),
               "", base_offset + offset, base_offset + offset)
            offset += 1
        else:
            _f(table, "❌ 设备类型缺失", "", "应位于ID信息之后",
               "上行报文缺少设备类型字段", base_offset + offset, base_offset + offset)
    _remaining(table, payload, offset, base_offset)
    return table


# ═══════════════════════════════════════════════════════════
# 0x00A3: 精准校时 (表37)
# ═══════════════════════════════════════════════════════════

def _parse_precise_time_sync(payload: bytes, direction: int, base_offset: int) -> list:
    """精准校时下行(表37): 协议版本+头长度+转发数据长度(12b)+报文序号(8b)+NTB(32b)+DATA"""
    table = []
    if len(payload) < 8:
        _insufficient(table, payload, 0, 8, "精准校时", base_offset)
        return table
    version, hdr_len, b1 = _ver_hdr(payload)
    # 转发数据长度(12bit): 字节1 高4位为低4位, 字节2 为高8位
    data_len = _len12(b1, payload[2])
    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len),
       "报文头(除数据域长度外)的长度", base_offset, base_offset + 1)
    _f(table, "转发数据长度", f"0x{data_len:03X}", f"{data_len}字节", "数据(DATA)长度(12bit)",
       base_offset + 1, base_offset + 2)
    seq_no = payload[3]
    _f(table, "报文序号", f"0x{seq_no:02X}", str(seq_no), "CCO分配,依次递增,重发不增加",
       base_offset + 3, base_offset + 3)
    ntb = _uint32_le(payload, 4)
    _f(table, "NTB", f"0x{ntb:08X}", str(ntb), "CCO当前的NTB",
       base_offset + 4, base_offset + 7)
    offset = 8
    if offset < len(payload):
        data = payload[offset:]
        note = "终端下发的校时报文"
        if len(data) < data_len:
            note += f"（声明{data_len}字节，实际仅{len(data)}字节，数据截断）"
        _f(table, "数据(DATA)", _hex(data)[:80], f"{len(data)}字节", note,
           base_offset + offset, base_offset + len(payload) - 1)
    elif data_len > 0:
        _f(table, "❌ 数据(DATA)缺失", "", f"声明{data_len}字节，实际0字节",
           "转发数据长度非0但无DATA", base_offset + 8, base_offset + 8)
    return table


# ═══════════════════════════════════════════════════════════
# 0x00A4: 配电信息上报
# ═══════════════════════════════════════════════════════════

def _parse_power_distribution_report(payload: bytes, direction: int, base_offset: int) -> list:
    """配电信息上报"""
    table = []
    _f(table, "配电信息数据", _hex(payload)[:80], f"{len(payload)}字节",
       "4-3 规范未定义该报文业务数据字段格式，按原始字节显示",
       base_offset, base_offset + max(len(payload) - 1, 0))
    return table


# ── 分钟采集协议常量 ──
_MINUTE_PROTOCOL_MAP = {
    2: "DL/T 645",
    3: "DL/T 698.45",
}

_METER_TYPE_MAP = {
    0: "单相表",
    1: "三相表",
    2: "其他表计",
}

_MINUTE_READ_RESULT_MAP = {
    0: "响应成功",
    1: "任务不存在",
    2: "无冻结数据",
    3: "其他原因",
}


def _minute_task_desc(task_id: int) -> str:
    if task_id <= 0x0F:
        return f"任务{task_id}"
    if task_id == 0xFF:
        return "全部任务"
    return f"保留({task_id})"


def _parse_minute_collect_config(payload: bytes, direction: int, base_offset: int) -> list:
    """0x00E2 分钟采集任务配置 (表42/43 下行, 表44 上行)"""
    table = []
    plen = len(payload)
    if direction == 0:
        # ── 表42 下行：报文头长度固定 16 字节（0..15，含表43头）──
        if plen < 16:
            _insufficient(table, payload, 0, 16, "分钟采集任务配置下行", base_offset)
            return table
        version, hdr_len, b1 = _ver_hdr(payload)
        reserved = (b1 >> 4) & 0x0F
        seq = _uint32_le(payload, 2)
        _f(table, "协议版本号", f"{version}", str(version), "固定为1",
           base_offset, base_offset)
        _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "固定为16",
           base_offset, base_offset + 1)
        _f(table, "保留1", f"0x{reserved:02X}", f"bits4-7={reserved:04b}", "",
           base_offset + 1, base_offset + 1)
        _f(table, "报文序号", f"0x{seq:08X}", str(seq), "32bit",
           base_offset + 2, base_offset + 5)
        raw_mac, mac_str = _mac_addr(payload, 6)
        _f(table, "目的MAC地址", raw_mac, mac_str, "模块MAC",
           base_offset + 6, base_offset + 11)
        task_id = payload[12]
        _f(table, "任务号", f"0x{task_id:02X}", _minute_task_desc(task_id),
           "0~15有效，0xFF代表全部任务，其他保留",
           base_offset + 12, base_offset + 12)
        flags = payload[13]
        add_del = flags & 0x01
        proto_type = (flags >> 1) & 0x07
        table_type = (flags >> 4) & 0x03
        flag_reserved = (flags >> 6) & 0x03
        _f(table, "启动/删除标志", f"{add_del}", "启动" if add_del else "删除",
           "0删除 1启用", base_offset + 13, base_offset + 13)
        _f(table, "协议类型", f"{proto_type}",
           _MINUTE_PROTOCOL_MAP.get(proto_type, f"保留({proto_type})"),
           "2=645协议 3=698协议 其他保留", base_offset + 13, base_offset + 13)
        _f(table, "表类型", f"{table_type}",
           _METER_TYPE_MAP.get(table_type, f"保留({table_type})"),
           "0单相表 1三相表 2其他表计", base_offset + 13, base_offset + 13)
        _f(table, "保留2", f"0x{flag_reserved:02X}", f"bits6-7={flag_reserved:02b}", "",
           base_offset + 13, base_offset + 13)
        period = payload[14]
        _f(table, "采集周期", f"0x{period:02X}", f"{period}分钟", "",
           base_offset + 14, base_offset + 14)
        item_count = payload[15]
        item_note = "最大16个；删除任务时为0"
        if item_count > 16:
            item_note += "（超出规范上限16，仍按实际数据解析）"
        _f(table, "数据项个数n", f"0x{item_count:02X}", str(item_count),
           item_note, base_offset + 15, base_offset + 15)
        offset = 16
        for i in range(item_count):
            if offset + 5 > plen:
                _insufficient(table, payload, offset, 5, f"数据项{i + 1}", base_offset)
                offset = plen
                break
            item_id = _uint32_le(payload, offset)
            reply_len = payload[offset + 4]
            _f(table, f"数据项{i + 1}标识", f"0x{item_id:08X}", f"0x{item_id:08X}", "",
               base_offset + offset, base_offset + offset + 3)
            _f(table, f"数据项{i + 1}回复长度", f"0x{reply_len:02X}", f"{reply_len}字节",
               "数据有效长度", base_offset + offset + 4, base_offset + offset + 4)
            offset += 5
        _remaining(table, payload, offset, base_offset)
        return table

    # ── 表44 上行：报文头长度固定 15 字节（0..14）──
    if plen < 15:
        _insufficient(table, payload, 0, 15, "分钟采集任务配置上行", base_offset)
        return table
    version, hdr_len, b1 = _ver_hdr(payload)
    reserved = (b1 >> 4) & 0x0F
    seq = _uint32_le(payload, 2)
    _f(table, "协议版本号", f"{version}", str(version), "固定为1",
       base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "固定为15",
       base_offset, base_offset + 1)
    _f(table, "保留1", f"0x{reserved:02X}", f"bits4-7={reserved:04b}", "",
       base_offset + 1, base_offset + 1)
    _f(table, "报文序号", f"0x{seq:08X}", str(seq), "与下行报文序号保持一致",
       base_offset + 2, base_offset + 5)
    raw_mac, mac_str = _mac_addr(payload, 6)
    _f(table, "源MAC地址", raw_mac, mac_str, "模块MAC",
       base_offset + 6, base_offset + 11)
    task_id = payload[12]
    _f(table, "任务号", f"0x{task_id:02X}", _minute_task_desc(task_id),
       "0~15有效，0xFF代表全部任务，其他保留",
       base_offset + 12, base_offset + 12)
    flags = payload[13]
    add_del = flags & 0x01
    result = (flags >> 1) & 0x01
    flag_reserved = (flags >> 2) & 0x3F
    _f(table, "启动/删除标志", f"{add_del}", "启动" if add_del else "删除",
       "0删除 1启用", base_offset + 13, base_offset + 13)
    _f(table, "结果", f"{result}", "设置成功" if result == 0 else "设置失败",
       "0成功 1失败", base_offset + 13, base_offset + 13)
    _f(table, "保留2", f"0x{flag_reserved:02X}", f"bits2-7={flag_reserved:06b}", "",
       base_offset + 13, base_offset + 13)
    period = payload[14]
    _f(table, "采集周期", f"0x{period:02X}", f"{period}分钟", "",
       base_offset + 14, base_offset + 14)
    _remaining(table, payload, 15, base_offset)
    return table


def _parse_minute_collect_read(payload: bytes, direction: int, base_offset: int) -> list:
    """0x00E3 分钟采集任务数据读取 (表45 下行, 表46 上行)"""
    table = []
    plen = len(payload)
    if direction == 0:
        # ── 表45 下行：固定 20 字节 ──
        if plen < 20:
            _insufficient(table, payload, 0, 20, "分钟采集任务数据读取下行", base_offset)
            return table
        version, hdr_len, b1 = _ver_hdr(payload)
        dir_bit = (b1 >> 4) & 0x01
        reserved = (b1 >> 5) & 0x07
        seq = _uint32_le(payload, 2)
        ctrl = payload[6]
        proto_type = ctrl & 0x07
        meter_type = (ctrl >> 3) & 0x03
        ctrl_reserved = (ctrl >> 5) & 0x07
        _f(table, "协议版本号", f"{version}", str(version), "固定为1",
           base_offset, base_offset)
        _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "固定为20",
           base_offset, base_offset + 1)
        _f(table, "方向位", f"{dir_bit}", "上行" if dir_bit else "下行", "",
           base_offset + 1, base_offset + 1)
        _f(table, "保留1", f"0x{reserved:02X}", f"bits5-7={reserved:03b}", "",
           base_offset + 1, base_offset + 1)
        _f(table, "报文序号", f"0x{seq:08X}", str(seq), "32bit",
           base_offset + 2, base_offset + 5)
        _f(table, "协议类型", f"{proto_type}",
           _MINUTE_PROTOCOL_MAP.get(proto_type, f"保留({proto_type})"),
           "2=645协议 3=698协议 其他保留", base_offset + 6, base_offset + 6)
        _f(table, "电表类型", f"{meter_type}",
           _METER_TYPE_MAP.get(meter_type, f"保留({meter_type})"),
           "0单相 1三相 2其他表计", base_offset + 6, base_offset + 6)
        _f(table, "保留2", f"0x{ctrl_reserved:02X}", f"bits5-7={ctrl_reserved:03b}", "",
           base_offset + 6, base_offset + 6)
        raw_mac, mac_str = _mac_addr(payload, 7)
        _f(table, "目的MAC地址", raw_mac, mac_str, "", base_offset + 7, base_offset + 12)
        task_id = payload[13]
        _f(table, "任务号", f"0x{task_id:02X}", _minute_task_desc(task_id),
           "0~15有效，0xFF代表全部任务，其他保留",
           base_offset + 13, base_offset + 13)
        raw_time, time_str = _bcd_time_ymd(payload, 14)
        _f(table, "冻结时刻(BCD)", raw_time, time_str, "格式 YY-MM-DD-HH-MM-SS",
           base_offset + 14, base_offset + 19)
        _remaining(table, payload, 20, base_offset)
        return table

    # ── 表46 上行：固定头到数据长度共 23 字节 ──
    if plen < 23:
        _insufficient(table, payload, 0, 23, "分钟采集任务数据读取上行", base_offset)
        return table
    version, hdr_len, b1 = _ver_hdr(payload)
    dir_bit = (b1 >> 4) & 0x01
    reserved = (b1 >> 5) & 0x07
    seq = _uint32_le(payload, 2)
    ctrl = payload[6]
    proto_type = ctrl & 0x07
    meter_type = (ctrl >> 3) & 0x03
    ack_result = (ctrl >> 5) & 0x07
    _f(table, "协议版本号", f"{version}", str(version), "固定为1",
       base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "固定为23",
       base_offset, base_offset + 1)
    _f(table, "方向位", f"{dir_bit}", "上行" if dir_bit else "下行", "",
       base_offset + 1, base_offset + 1)
    _f(table, "保留1", f"0x{reserved:02X}", f"bits5-7={reserved:03b}", "",
       base_offset + 1, base_offset + 1)
    _f(table, "报文序号", f"0x{seq:08X}", str(seq), "与下行报文序号保持一致",
       base_offset + 2, base_offset + 5)
    _f(table, "协议类型", f"{proto_type}",
       _MINUTE_PROTOCOL_MAP.get(proto_type, f"保留({proto_type})"),
       "2=645协议 3=698协议 其他保留", base_offset + 6, base_offset + 6)
    _f(table, "电表类型", f"{meter_type}",
       _METER_TYPE_MAP.get(meter_type, f"保留({meter_type})"),
       "0单相 1三相 2其他表计", base_offset + 6, base_offset + 6)
    _f(table, "响应结果", f"{ack_result}",
       _MINUTE_READ_RESULT_MAP.get(ack_result, f"保留({ack_result})"),
       "0成功 1任务不存在 2无冻结数据 3其他原因", base_offset + 6, base_offset + 6)
    raw_mac, mac_str = _mac_addr(payload, 7)
    _f(table, "源MAC地址", raw_mac, mac_str, "", base_offset + 7, base_offset + 12)
    task_id = payload[13]
    _f(table, "任务号", f"0x{task_id:02X}", _minute_task_desc(task_id),
       "0~15有效，0xFF代表全部任务，其他保留", base_offset + 13, base_offset + 13)
    raw_time, time_str = _bcd_time_ymd(payload, 14)
    _f(table, "冻结时刻(BCD)", raw_time, time_str, "格式 YY-MM-DD-HH-MM-SS",
       base_offset + 14, base_offset + 19)
    msg_count = payload[20]
    _f(table, "报文条数", f"0x{msg_count:02X}", str(msg_count),
       "645协议下多DI回复多条报文时的报文个数，顺序与配置DI一致",
       base_offset + 20, base_offset + 20)
    data_len = _uint16_le(payload, 21)
    _f(table, "数据长度", f"0x{data_len:04X}", f"{data_len}字节", "16bit",
       base_offset + 21, base_offset + 22)
    data_content = payload[23:]
    note = "采集数据内容"
    if len(data_content) < data_len:
        note += f"（声明{data_len}字节，实际仅{len(data_content)}字节，数据截断）"
    elif len(data_content) > data_len:
        note += f"（声明{data_len}字节，实际{len(data_content)}字节，含{len(data_content) - data_len}字节额外数据）"
    _f(table, "数据内容", _hex(data_content)[:80], f"{len(data_content)}字节", note,
       base_offset + 23, base_offset + max(plen - 1, 23))
    return table


def _parse_multi_user_agg_frame(payload: bytes, direction: int, base_offset: int) -> list:
    """0x00E5 多用户应用聚合帧 (协议文档 表51/52)"""
    table = []
    plen = len(payload)
    if plen < 4:
        _insufficient(table, payload, 0, 4, "多用户应用聚合帧", base_offset)
        return table
    version, hdr_len, b1 = _ver_hdr(payload)
    reserved1 = (b1 >> 4) & 0x0F
    reserved2 = payload[2]
    agg_count = payload[3]
    _f(table, "协议版本号", f"{version}", str(version), "固定为1", base_offset, base_offset)
    _f(table, "报文头长度", f"{hdr_len}", str(hdr_len), "固定为4", base_offset, base_offset + 1)
    _f(table, "保留1", f"0x{reserved1:02X}", f"bits4-7={reserved1:04b}", "",
       base_offset + 1, base_offset + 1)
    _f(table, "保留2", f"0x{reserved2:02X}", str(reserved2), "",
       base_offset + 2, base_offset + 2)
    _f(table, "聚合帧数量", f"0x{agg_count:02X}", str(agg_count),
       "聚合帧包含的应用层报文数量", base_offset + 3, base_offset + 3)
    offset = 4
    for i in range(agg_count):
        if offset + 8 > plen:
            _insufficient(table, payload, offset, 8, f"聚合帧{i + 1}地址与长度", base_offset)
            offset = plen
            break
        raw_mac, mac_str = _mac_addr(payload, offset)
        _f(table, f"聚合帧{i + 1}目的地址", raw_mac, mac_str,
           "应用层报文目的地址", base_offset + offset, base_offset + offset + 5)
        offset += 6
        frame_len = _uint16_le(payload, offset)
        _f(table, f"聚合帧{i + 1}长度", f"0x{frame_len:04X}", f"{frame_len}字节",
           "应用层报文长度", base_offset + offset, base_offset + offset + 1)
        offset += 2
        if offset + frame_len <= plen:
            frame_data = payload[offset:offset + frame_len]
            _f(table, f"聚合帧{i + 1}数据", _hex(frame_data)[:80], f"{frame_len}字节",
               "应用层报文" if frame_len else "空应用层报文",
               base_offset + offset, base_offset + offset + max(frame_len - 1, 0))
            offset += frame_len
        else:
            frame_data = payload[offset:]
            _f(table, f"聚合帧{i + 1}数据", _hex(frame_data)[:80],
               f"{len(frame_data)}字节(截断)",
               f"声明{frame_len}字节，实际仅{len(frame_data)}字节，数据截断",
               base_offset + offset, base_offset + max(plen - 1, offset))
            offset = plen
            break
    _remaining(table, payload, offset, base_offset)
    return table


# ═══════════════════════════════════════════════════════════
# 公共入口：按 msg_id 分派到各子解析器
# ═══════════════════════════════════════════════════════════
_COMMAND_PARSERS = {
    0x0001: _parse_terminal_meter_reading,
    0x0002: _parse_route_meter_reading,
    0x0003: _parse_parallel_meter_reading,
    0x0004: _parse_time_sync,
    0x0005: _parse_single_phase,
    0x0006: _parse_comm_test,
    0x0008: _parse_event_report,
    0x0011: _parse_query_node_registration,
    0x0012: _parse_start_node_registration,
    0x0013: _parse_stop_node_registration,
    0x0020: _parse_confirm_deny,
    0x0030: _parse_start_upgrade,
    0x0031: _parse_stop_upgrade,
    0x0032: _parse_file_transfer,
    0x0033: _parse_file_transfer_broadcast,
    0x0034: _parse_query_upgrade_status,
    0x0035: _parse_execute_upgrade,
    0x0036: _parse_query_site_info,
    0x0040: _parse_meter_controller_cco,
    0x0041: _parse_meter_controller_serial,
    0x00A0: _parse_auth_security,
    0x00A1: _parse_district_transformer,
    0x00A2: _parse_query_id_info,
    0x00A3: _parse_precise_time_sync,
    0x00A4: _parse_power_distribution_report,
    0x00E2: _parse_minute_collect_config,
    0x00E3: _parse_minute_collect_read,
    0x00E5: _parse_multi_user_agg_frame,
}

# 4-3 业务头中带方向位的报文: biz_id -> (业务数据字节下标, 比特位)
_DIRECTION_BIT_FIELDS = {
    0x0008: (1, 4),   # 表10 事件报文
    0x0020: (1, 4),   # 表17 确认/否认
    0x00A1: (1, 4),   # 表29 台区户变关系识别
    0x00A2: (1, 4),   # 表38/39 查询ID信息
    0x00E3: (1, 4),   # 表45/46 分钟采集任务数据读取
}


def detect_app_direction(payload: bytes, biz_id: int) -> int:
    """按 4-3 规范推断报文方向（0=下行，1=上行）。

    优先使用业务头内规范定义的方向位；没有方向位的报文按上下行结构差异
    （固定长度 / 报文头长度）保守推断，无法判定时回退下行。
    """
    if biz_id in (0x0001, 0x0002, 0x0003):
        # 表3/表4：选项字在业务数据 byte7，bit0=方向位（下行/上行同位置）
        if len(payload) >= 8:
            return payload[7] & 0x01
        return 0
    field = _DIRECTION_BIT_FIELDS.get(biz_id)
    if field is not None:
        idx, bit = field
        if len(payload) > idx:
            return (payload[idx] >> bit) & 0x01
        return 0
    if biz_id == 0x0011:
        # 表6 下行固定20B / 表7 上行固定36B（无显式方向位，优先看头长度字段）
        if len(payload) >= 2:
            _ver, hdr_len, _b1 = _ver_hdr(payload)
            if hdr_len == 36:
                return 1
            if hdr_len == 20:
                return 0
        return 1 if len(payload) >= 36 else 0
    if biz_id == 0x0030:
        # 表18 下行20B / 表24 上行8B
        if len(payload) >= 2:
            _ver, hdr_len, _b1 = _ver_hdr(payload)
            if hdr_len == 8:
                return 1
            if hdr_len == 20:
                return 0
        return 1 if len(payload) == 8 else 0
    if biz_id == 0x0034:
        # 表21 下行12B / 表25 上行12B+位图
        return 1 if len(payload) > 12 else 0
    if biz_id == 0x0036:
        # 表23 下行头4B / 表26 上行头8B(含升级ID)
        if len(payload) >= 2:
            _ver, hdr_len, _b1 = _ver_hdr(payload)
            if hdr_len >= 8:
                return 1
            if 1 <= hdr_len <= 6:
                return 0
        return 1 if len(payload) >= 9 else 0
    if biz_id == 0x00E2:
        # 表42 报文头长度固定16 / 表44 固定15
        if len(payload) >= 2:
            _ver, hdr_len, _b1 = _ver_hdr(payload)
            if hdr_len == 15:
                return 1
        return 0
    return 0


def parse_command_payload(
    payload: bytes,
    msg_id: int,
    direction: int,
    port: int,
    base_offset: int,
) -> list:
    """按功能码(msg_id)分派到对应子解析器，返回表格行列表"""
    parser = _COMMAND_PARSERS.get(msg_id)
    if parser:
        return parser(payload, direction, base_offset)
    return []
