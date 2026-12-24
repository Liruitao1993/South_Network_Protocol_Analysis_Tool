# -*- coding: utf-8 -*-
"""国网新一代双模 4-2 V6 信标载荷解析（表21~表37）。

信标帧无物理块头(PBH)：FC 之后直接为信标物理块数据：
  标准信标: 固定头(16B) + 信标管理信息(变长) + BPCS(4B, CRC-32) + PBCS(3B, CRC-24)
  精简信标: 固定头(12B) + 信标管理信息(变长) + BPCS(4B, CRC-32) + PBCS(3B, CRC-24)

所有返回行均为 (field, raw, parsed, desc, start, end, is_child)。
"""
import zlib
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

_BEACON_PB_SIZES = (40, 72, 136, 264, 520)

_BEACON_TYPE_NAMES = {0: "发现信标", 1: "代理信标", 2: "中央信标"}

_BEACON_ENTRY_NAMES = {
    0x00: "站点能力条目",
    0x01: "路由参数通知条目",
    0x02: "频段变更条目",
    0x03: "保留",
    0x04: "无线信道变更条目",
    0x05: "精简信标站点信息及时隙条目",
    0x06: "万年历条目",
    0x07: "信标机制切换条目",
    0xC0: "时隙分配条目",
    0xC1: "代理角色条目",
    0xC2: "发现列表条目",
}

_ROLE_NAMES = {0: "未知", 1: "STA", 2: "PCO", 4: "CCO"}
_PHASE_NAMES = {0: "全相线", 1: "A相线", 2: "B相线", 3: "C相线"}
_BAND_NAMES = {
    0: "1.953~11.96MHz", 1: "2.441~5.615MHz", 2: "0.781~2.930MHz", 3: "保留",
    4: "0.781~5.615MHz", 5: "0.781~11.96MHz", 6: "6.08~11.962MHz", 7: "保留",
}
_NON_CCN_WFLAG = {
    0: "仅发送高速载波信标",
    1: "仅发送无线标准信标",
    2: "载波信标+该时隙结束后发送无线标准信标",
    3: "载波信标+该时隙结束后发送无线精简信标",
    4: "载波信标+CSMA时隙发送无线精简信标",
    5: "载波信标+该时隙发送无线标准信标",
    6: "载波信标+该时隙发送无线精简信标",
    7: "保留",
}
_ROUTE_TYPE_NAMES = {
    0: "错误的路由类型",
    1: "同级路由类型",
    2: "上级路由类型",
    3: "代理主路径路由类型",
    4: "上上级路由类型",
}
_DISCOVERY_UNIT_NAMES = {
    0: "保留",
    1: "站点路由信息",
    2: "邻居节点信道信息(非位图版)",
    3: "邻居节点信道信息(位图版)",
}


def _hex(data: bytes) -> str:
    return " ".join(f"{b:02X}" for b in data)


def _u16(data: bytes, off: int) -> int:
    return data[off] | (data[off + 1] << 8)


def _u32(data: bytes, off: int) -> int:
    return int.from_bytes(data[off:off + 4], "little")


def _crc24(data: bytes) -> int:
    from gw_new_gen_parser import _crc24_mpdu
    return _crc24_mpdu(data)


def _row(rows: List[Tuple], name: str, raw: str, parsed: str, desc: str,
         start: int, end: int, child: bool = True) -> None:
    rows.append((name, raw, parsed, desc, start, end, child))


def _insuff(rows: List[Tuple], label: str, raw: bytes, need: int,
            actual: int, start: int, end: int) -> None:
    _row(rows, f"❌ {label}数据不足", _hex(raw)[:80],
         f"需要{need}字节，实际{actual}字节", "", start, max(end, start))


def _parse_bru_snr(raw4: bytes) -> str:
    vals = []
    for i in range(8):
        v = (raw4[i // 2] >> (4 * (i % 2))) & 0x0F
        if v == 0:
            vals.append(f"BRU{i}=无效")
        else:
            low = -10 + (v - 1) * 3
            vals.append(f"BRU{i}={v}({low}~{low + 3}dB)")
    return " ".join(vals)


def _parse_site_capability(rows: List[Tuple], c: bytes, bo: int) -> None:
    """表24 站点能力条目（17字节）。"""
    ln = len(c)
    if ln < 17:
        _insuff(rows, "站点能力条目", c, 17, ln, bo, bo + max(ln - 1, 0))
        return
    tei = c[0] | ((c[1] & 0x0F) << 8)
    ptei = ((c[1] >> 4) & 0x0F) | (c[2] << 4)
    role = c[10] & 0x0F
    level = (c[10] >> 4) & 0x0F
    b12 = c[12]
    phase = b12 & 0x03
    rf_hops = (b12 >> 2) & 0x0F
    rsv = (b12 >> 6) & 0x03
    mac = c[4:10]
    bru = c[13:17]
    _row(rows, "      TEI", f"{c[0]:02X} {c[1]:02X}", str(tei),
         "站点TEI(12bit)", bo, bo + 1)
    _row(rows, "      代理站点TEI", f"{c[1]:02X} {c[2]:02X}", str(ptei),
         "发送信标站点的代理站点TEI(12bit)", bo + 1, bo + 2)
    _row(rows, "      路径最低通信成功率", f"0x{c[3]:02X}", str(c[3]),
         "站点到CCO整个路径的最低通信成功率", bo + 3, bo + 3)
    _row(rows, "      发送信标站点MAC地址", _hex(mac),
         ":".join(f"{x:02X}" for x in mac), "信标发送站点MAC地址", bo + 4, bo + 9)
    _row(rows, "      角色", f"0x{role:X}", _ROLE_NAMES.get(role, f"保留({role})"),
         "D[3:0] 0未知/1STA/2PCO/4CCO", bo + 10, bo + 10)
    _row(rows, "      层级数", str(level), str(level), "D[7:4]", bo + 10, bo + 10)
    _row(rows, "      代理站点通信成功率", f"0x{c[11]:02X}", str(c[11]),
         "与代理站点上下行报文的成功率", bo + 11, bo + 11)
    _row(rows, "      相线", str(phase), _PHASE_NAMES.get(phase, f"保留({phase})"),
         "D[1:0] 0全相线/1A/2B/3C", bo + 12, bo + 12)
    _row(rows, "      链路上RF跳数", str(rf_hops), str(rf_hops),
         "D[5:2] 站点到CCO路径上使用的RF跳数", bo + 12, bo + 12)
    _row(rows, "      保留", f"0x{rsv:02X}", f"D[7:6]={rsv:02b}", "", bo + 12, bo + 12)
    _row(rows, "      代理BRU SNR信息", _hex(bru), _parse_bru_snr(bru),
         "表58: BRU0~BRU7，0无效，1=-10~-7dB…15=32~35dB", bo + 13, bo + 16)


def _parse_route_param(rows: List[Tuple], c: bytes, bo: int) -> None:
    """表25 路由参数通知条目（8字节）。"""
    ln = len(c)
    if ln < 8:
        _insuff(rows, "路由参数通知条目", c, 8, ln, bo, bo + max(ln - 1, 0))
        return
    _row(rows, "      路由周期", _hex(c[0:2]), f"{_u16(c, 0)}秒",
         "路由评估的时间周期(16bit小端)", bo, bo + 1)
    _row(rows, "      路由评估剩余时间", _hex(c[2:4]), f"{_u16(c, 2)}秒",
         "距离下次路由评估的剩余时间(16bit小端)", bo + 2, bo + 3)
    _row(rows, "      发现列表周期", f"0x{c[4]:02X}", f"{c[4]}秒",
         "发送发现列表报文的间隔周期", bo + 4, bo + 4)
    _row(rows, "      接收率老化周期个数", f"0x{c[5]:02X}", str(c[5]),
         "单位：发现列表周期", bo + 5, bo + 5)
    _row(rows, "      无线发现列表周期", f"0x{c[6]:02X}", f"{c[6]}秒",
         "无线发现列表周期长度", bo + 6, bo + 6)
    _row(rows, "      无线接收率老化周期个数", f"0x{c[7]:02X}", str(c[7]),
         "单位：无线发现列表周期", bo + 7, bo + 7)


def _parse_band_change(rows: List[Tuple], c: bytes, bo: int) -> None:
    """表26 频段变更条目（5字节）。"""
    ln = len(c)
    if ln < 5:
        _insuff(rows, "频段变更条目", c, 5, ln, bo, bo + max(ln - 1, 0))
        return
    band = c[0]
    _row(rows, "      目标频段", f"0x{band:02X}",
         _BAND_NAMES.get(band, f"保留({band})"), "目标通信频段", bo, bo)
    _row(rows, "      频段切换剩余时间", _hex(c[1:5]), f"{_u32(c, 1)}ms",
         "32bit 距实施频段切换剩余时间", bo + 1, bo + 4)


def _parse_wireless_channel_change(rows: List[Tuple], c: bytes, bo: int) -> None:
    """表31 无线信道变更条目（6字节）。"""
    ln = len(c)
    if ln < 6:
        _insuff(rows, "无线信道变更条目", c, 6, ln, bo, bo + max(ln - 1, 0))
        return
    opt = c[0] & 0x03
    rsv = (c[0] >> 2) & 0x3F
    _row(rows, "      目标无线Option模式", f"{opt}", str(opt), "D[1:0]", bo, bo)
    _row(rows, "      保留", f"0x{rsv:02X}", f"D[7:2]={rsv:06b}", "", bo, bo)
    _row(rows, "      目标信道", f"0x{c[1]:02X}", str(c[1]), "目标信道号", bo + 1, bo + 1)
    _row(rows, "      信道切换剩余时间", _hex(c[2:6]), f"{_u32(c, 2)}ms",
         "32bit 距实施信道切换剩余时间", bo + 2, bo + 5)


def _parse_compact_entry(rows: List[Tuple], c: bytes, bo: int) -> None:
    """表37 精简信标站点能力及时隙条目（17字节）。"""
    ln = len(c)
    if ln < 17:
        _insuff(rows, "精简信标站点能力及时隙条目", c, 17, ln, bo, bo + max(ln - 1, 0))
        return
    tei = c[0] | ((c[1] & 0x0F) << 8)
    ptei = ((c[1] >> 4) & 0x0F) | (c[2] << 4)
    role = c[3] & 0x0F
    level = (c[3] >> 4) & 0x0F
    mac = c[4:10]
    b10 = c[10]
    rf_hops = b10 & 0x0F
    rsv = (b10 >> 4) & 0x0F
    _row(rows, "      TEI", f"{c[0]:02X} {c[1]:02X}", str(tei), "站点TEI(12bit)", bo, bo + 1)
    _row(rows, "      代理站点TEI", f"{c[1]:02X} {c[2]:02X}", str(ptei),
         "代理站点TEI(12bit)", bo + 1, bo + 2)
    _row(rows, "      角色", f"0x{role:X}", _ROLE_NAMES.get(role, f"保留({role})"),
         "D[3:0]", bo + 3, bo + 3)
    _row(rows, "      层级数", str(level), str(level), "D[7:4]", bo + 3, bo + 3)
    _row(rows, "      发送信标站点MAC地址", _hex(mac),
         ":".join(f"{x:02X}" for x in mac), "信标发送站点MAC地址", bo + 4, bo + 9)
    _row(rows, "      链路上RF跳数", str(rf_hops), str(rf_hops), "D[3:0]", bo + 10, bo + 10)
    _row(rows, "      保留", f"0x{rsv:02X}", f"D[7:4]={rsv:04b}", "", bo + 10, bo + 10)
    _row(rows, "      CSMA时隙开始时间", _hex(c[11:15]), f"{_u32(c, 11)}",
         "CSMA时隙开始时刻NTB值(小端)", bo + 11, bo + 14)
    _row(rows, "      CSMA时隙长度", _hex(c[15:17]), f"{_u16(c, 15)}ms",
         "单位：1毫秒", bo + 15, bo + 16)


def _parse_calendar(rows: List[Tuple], c: bytes, bo: int) -> None:
    """表32 万年历条目（8字节）。"""
    ln = len(c)
    if ln < 8:
        _insuff(rows, "万年历条目", c, 8, ln, bo, bo + max(ln - 1, 0))
        return
    clock = _u32(c, 0)
    try:
        dt_str = (datetime(2000, 1, 1) + timedelta(seconds=clock)).strftime(
            "%Y-%m-%d %H:%M:%S")
    except (OverflowError, ValueError):
        dt_str = "超出可表示范围"
    _row(rows, "      万年历时钟", _hex(c[0:4]), f"{clock}秒 ({dt_str})",
         "以2000-01-01 00:00:00为起始时间的秒数(小端)", bo, bo + 3)
    _row(rows, "      万年历时钟对应NTB", _hex(c[4:8]), str(_u32(c, 4)),
         "万年历时钟值对应的NTB(小端)", bo + 4, bo + 7)


def _parse_beacon_mech_switch(rows: List[Tuple], c: bytes, bo: int) -> None:
    """表33 信标机制切换条目（5字节）。"""
    ln = len(c)
    if ln < 5:
        _insuff(rows, "信标机制切换条目", c, 5, ln, bo, bo + max(ln - 1, 0))
        return
    mech = c[0]
    mech_name = {0: "固定信标机制", 1: "竞争信标机制"}.get(mech, f"保留({mech})")
    _row(rows, "      目标时隙机制", f"0x{mech:02X}", mech_name, "", bo, bo)
    _row(rows, "      切换NTB时刻", _hex(c[1:5]), str(_u32(c, 1)),
         "预定进行切换的NTB时刻(小端)", bo + 1, bo + 4)


def _parse_slot_allocation(rows: List[Tuple], c: bytes, bo: int) -> None:
    """表27 时隙分配条目（固定17字节 + 变长时隙信息）。"""
    ln = len(c)
    if ln < 17:
        _insuff(rows, "时隙分配条目", c, 17, ln, bo, bo + max(ln - 1, 0))
        return
    non_ccn_slots = c[0]
    b1 = c[1]
    cco_slots = b1 & 0x0F
    csma_phases = (b1 >> 4) & 0x03
    bound_phases = (b1 >> 6) & 0x03
    proxy_slots = c[3]
    beacon_slot_len = c[4]
    csma_slice_len = c[5]
    bound_lid = c[6]
    start_ntb = _u32(c, 7)
    period_ms = _u32(c, 11)
    rf_len = c[15] | ((c[16] & 0x03) << 8)
    rf_rsv = (c[16] >> 2) & 0x3F
    _row(rows, "      非中央信标时隙总数", f"0x{non_ccn_slots:02X}", str(non_ccn_slots),
         "代理站点和发现站点发送信标的时隙总数", bo, bo)
    _row(rows, "      中央信标时隙总数", str(cco_slots), str(cco_slots), "D[3:0]", bo + 1, bo + 1)
    _row(rows, "      CSMA时隙支持的相线个数", str(csma_phases), str(csma_phases),
         "D[5:4] 取值范围1-3", bo + 1, bo + 1)
    _row(rows, "      绑定CSMA时隙相线个数", str(bound_phases), str(bound_phases),
         "D[7:6] 取值范围0-3", bo + 1, bo + 1)
    _row(rows, "      保留", f"0x{c[2]:02X}", str(c[2]), "", bo + 2, bo + 2)
    _row(rows, "      代理信标时隙总数", f"0x{proxy_slots:02X}", str(proxy_slots), "", bo + 3, bo + 3)
    _row(rows, "      信标时隙长度", f"0x{beacon_slot_len:02X}", f"{beacon_slot_len}ms",
         "每个信标时隙占用的时隙长度(单位1ms)", bo + 4, bo + 4)
    _row(rows, "      CSMA时隙分片长度", f"0x{csma_slice_len:02X}",
         f"{csma_slice_len * 10}ms", "单位10ms", bo + 5, bo + 5)
    _row(rows, "      绑定CSMA时隙链路标识符", f"0x{bound_lid:02X}", str(bound_lid),
         "绑定CSMA时隙支持的业务报文LID", bo + 6, bo + 6)
    _row(rows, "      信标周期起始网络基准时", _hex(c[7:11]), str(start_ntb),
         "信标周期开始时刻NTB(小端)", bo + 7, bo + 10)
    _row(rows, "      信标周期长度", _hex(c[11:15]), f"{period_ms}ms",
         "信标周期时间长度(单位1ms,小端)", bo + 11, bo + 14)
    _row(rows, "      RF信标时隙长度", _hex(c[15:17]), f"{rf_len}ms",
         "D[9:0] RF链路上信标时隙长度(单位1ms)", bo + 15, bo + 16)
    _row(rows, "      保留", f"0x{rf_rsv:02X}", f"byte16 D[7:2]={rf_rsv:06b}", "", bo + 16, bo + 16)

    pos = 17
    # 1) 非中央信标信息（表28，每条2字节）
    for i in range(non_ccn_slots):
        if pos + 2 > ln:
            _insuff(rows, f"非中央信标信息[{i + 1}]", c[pos:], 2, ln - pos,
                    bo + pos, bo + max(ln - 1, pos))
            pos = ln
            break
        b0, b1v = c[pos], c[pos + 1]
        tei = b0 | ((b1v & 0x0F) << 8)
        bt = (b1v >> 4) & 0x01
        wf = (b1v >> 5) & 0x07
        _row(rows, f"      非中央信标信息[{i + 1}]", f"{b0:02X} {b1v:02X}",
             f"TEI={tei} 类型={_BEACON_TYPE_NAMES.get(bt, bt)}",
             f"无线信标标志={wf}({_NON_CCN_WFLAG.get(wf, f'保留({wf})')})",
             bo + pos, bo + pos + 1)
        pos += 2
    # 2) CSMA时隙信息（表29，每条3字节）
    for i in range(csma_phases):
        if pos + 3 > ln:
            _insuff(rows, f"CSMA时隙信息[{i + 1}]", c[pos:], 3, ln - pos,
                    bo + pos, bo + max(ln - 1, pos))
            pos = ln
            break
        slot_len = _u16(c, pos)
        phase = c[pos + 2] & 0x03
        rsv = (c[pos + 2] >> 2) & 0x3F
        _row(rows, f"      CSMA时隙信息[{i + 1}]", _hex(c[pos:pos + 3]),
             f"长度={slot_len}ms 相线={_PHASE_NAMES.get(phase, f'保留({phase})')}",
             f"D[17:2] 保留={rsv:06b}", bo + pos, bo + pos + 2)
        pos += 3
    # 3) 绑定CSMA时隙信息（表30，每条3字节）
    for i in range(bound_phases):
        if pos + 3 > ln:
            _insuff(rows, f"绑定CSMA时隙信息[{i + 1}]", c[pos:], 3, ln - pos,
                    bo + pos, bo + max(ln - 1, pos))
            pos = ln
            break
        slot_len = _u16(c, pos)
        phase = c[pos + 2] & 0x03
        rsv = (c[pos + 2] >> 2) & 0x3F
        _row(rows, f"      绑定CSMA时隙信息[{i + 1}]", _hex(c[pos:pos + 3]),
             f"长度={slot_len}ms 相线={_PHASE_NAMES.get(phase, f'保留({phase})')}",
             f"D[17:2] 保留={rsv:06b}", bo + pos, bo + pos + 2)
        pos += 3
    if pos < ln:
        _row(rows, "      剩余数据", _hex(c[pos:])[:80], f"{ln - pos}字节",
             "超出声明时隙数量的数据", bo + pos, bo + ln - 1)


def _parse_proxy_role(rows: List[Tuple], c: bytes, bo: int) -> None:
    """表34 代理角色条目（总数1B + N×12bit TEI，奇数个时有4bit保留）。"""
    ln = len(c)
    if ln < 1:
        _insuff(rows, "代理角色条目", c, 1, ln, bo, bo)
        return
    total = c[0]
    _row(rows, "      网络内代理站点总数量", f"0x{total:02X}", str(total), "", bo, bo)
    need = (12 * total + 7) // 8
    if ln < 1 + need:
        _insuff(rows, "代理角色条目TEI列表", c[1:], need, ln - 1, bo + 1, bo + max(ln - 1, 0))
        return
    val = int.from_bytes(c[1:1 + need], "little")
    for i in range(total):
        tei = (val >> (12 * i)) & 0x0FFF
        s = bo + 1 + (12 * i) // 8
        e = bo + 1 + (12 * (i + 1) - 1) // 8
        _row(rows, f"      代理节点{i + 1}TEI", f"0x{tei:03X}", str(tei),
             "代理站点TEI(12bit)", s, e)
    if total % 2 == 1:
        rsv = (val >> (12 * total)) & 0x0F
        pos = bo + 1 + (12 * total) // 8
        _row(rows, "      保留", f"0x{rsv:X}", f"D[3:0]={rsv:04b}",
             "代理站点个数为奇数时的4bit保留", pos, pos)


def _parse_discovery_list(rows: List[Tuple], c: bytes, bo: int, channel: str) -> None:
    """表35 发现列表条目（信息单元 TLV；内容引用表59/61/69 或 87/95）。"""
    ln = len(c)
    pos = 0
    idx = 1
    rf = (channel or "plc").lower() == "hrf"
    while pos < ln:
        if pos + 2 > ln:
            _insuff(rows, f"信息单元{idx}头", c[pos:], 2, ln - pos,
                    bo + pos, bo + ln - 1)
            break
        unit_start = pos
        b = c[pos]
        utype = b & 0x7F
        ltype = (b >> 7) & 0x01
        pos += 1
        if ltype == 0:
            ulen = c[pos]
            pos += 1
        else:
            if pos + 2 > ln:
                _insuff(rows, f"信息单元{idx}长度", c[pos:], 2, ln - pos,
                        bo + pos, bo + ln - 1)
                break
            ulen = _u16(c, pos)
            pos += 2
        _row(rows, f"      信息单元{idx}类型", f"0x{b:02X}",
             _DISCOVERY_UNIT_NAMES.get(utype, f"保留({utype})"),
             f"长度位宽={'2字节' if ltype else '1字节'}",
             bo + unit_start, bo + unit_start)
        c_end = min(pos + ulen, ln)
        actual = c_end - pos
        if actual < ulen:
            _insuff(rows, f"信息单元{idx}内容", c[pos:], ulen, actual,
                    bo + pos, bo + ln - 1)
        body = c[pos:c_end]
        if utype == 1:  # 站点路由信息（表59：TEI 12bit + 路由类型 4bit，每条2B）
            rpos = 0
            r_i = 1
            while rpos + 2 <= len(body):
                tei = body[rpos] | ((body[rpos + 1] & 0x0F) << 8)
                rtype = (body[rpos + 1] >> 4) & 0x0F
                _row(rows, f"        下一跳站点TEI[{r_i}]", _hex(body[rpos:rpos + 2]),
                     str(tei),
                     f"路由类型={rtype}({_ROUTE_TYPE_NAMES.get(rtype, f'保留({rtype})')})",
                     bo + pos + rpos, bo + pos + rpos + 1)
                rpos += 2
                r_i += 1
            if rpos < len(body):
                _row(rows, "        路由信息剩余", _hex(body[rpos:])[:80],
                     f"{len(body) - rpos}字节", "", bo + pos + rpos, bo + pos + len(body) - 1)
        elif utype in (2, 3):
            if body:
                from gw_new_gen_mme_parser import (
                    _parse_channel_info_bitmap,
                    _parse_channel_info_nonbitmap,
                )
                temp: List[Tuple] = []
                if utype == 2:
                    _parse_channel_info_nonbitmap(c, pos, c_end, temp, rf)
                else:
                    _parse_channel_info_bitmap(c, pos, c_end, temp, rf)
                for name, raw, parsed, desc, start, end, child in temp:
                    rows.append(("    " + name, raw, parsed, desc,
                                 bo + start, bo + max(end, start), child))
            else:
                ref = "表61/表69" if not rf else "表87/表95"
                _row(rows, f"        信息单元{idx}内容", "", "0字节",
                     f"邻居节点信道信息为空（详见{ref}）", bo + pos, bo + pos)
        elif body:
            _row(rows, f"        信息单元{idx}内容", _hex(body)[:80],
                 f"{len(body)}字节", "原始数据", bo + pos, bo + pos + len(body) - 1)
        pos = c_end
        idx += 1
    if pos < ln:
        _row(rows, "      发现列表剩余数据", _hex(c[pos:])[:80], f"{ln - pos}字节",
             "", bo + pos, bo + ln - 1)


def _parse_entry_content(hdr: int, content: bytes, bo: int,
                         rows: List[Tuple], channel: str) -> None:
    if hdr == 0x00:
        _parse_site_capability(rows, content, bo)
    elif hdr == 0x01:
        _parse_route_param(rows, content, bo)
    elif hdr == 0x02:
        _parse_band_change(rows, content, bo)
    elif hdr == 0x04:
        _parse_wireless_channel_change(rows, content, bo)
    elif hdr == 0x05:
        _parse_compact_entry(rows, content, bo)
    elif hdr == 0x06:
        _parse_calendar(rows, content, bo)
    elif hdr == 0x07:
        _parse_beacon_mech_switch(rows, content, bo)
    elif hdr == 0xC0:
        _parse_slot_allocation(rows, content, bo)
    elif hdr == 0xC1:
        _parse_proxy_role(rows, content, bo)
    elif hdr == 0xC2:
        _parse_discovery_list(rows, content, bo, channel)
    elif content:
        _row(rows, "      内容(原始)", _hex(content)[:80], f"{len(content)}字节",
             f"条目类型0x{hdr:02X}保留/未定义，原始数据", bo, bo + len(content) - 1)
    else:
        _row(rows, "      内容", "", "0字节", f"条目类型0x{hdr:02X}", bo, bo)


def parse_beacon_management_info(buf: bytes, start: int, end: int,
                                 base_offset: int, rows: List[Tuple],
                                 channel: str = "plc") -> None:
    """表22 信标管理信息：条目数(1B) + 条目[头(1B)+长度(1/2B)+内容]。"""
    if start >= len(buf) or end <= start:
        _row(rows, "  信标管理信息", "", "0字节",
             "信标管理信息为空或偏移越界",
             base_offset + start, base_offset + max(start, end - 1), False)
        return
    end = min(end, len(buf))
    count = buf[start]
    _row(rows, "  信标管理信息", "", f"{count}个条目",
         "表22 信标条目数组", base_offset + start, max(base_offset + end - 1, base_offset + start),
         False)
    _row(rows, "    信标条目数", f"0x{count:02X}", str(count),
         "V6表22: 0/2为保留；按声明条目数解析", base_offset + start, base_offset + start, True)
    pos = start + 1
    for i in range(count):
        if pos >= end:
            _row(rows, f"    ❌ 条目{i + 1}数据不足", "", "缺少条目头",
                 "", base_offset + pos, base_offset + max(end - 1, pos), True)
            break
        hdr = buf[pos]
        hdr_pos = pos
        pos += 1
        name = _BEACON_ENTRY_NAMES.get(hdr, f"保留(0x{hdr:02X})")
        if hdr >= 0xC0:
            if pos + 2 > end:
                _insuff(rows, f"条目{i + 1}长度", buf[hdr_pos:end], 2,
                        max(end - pos, 0), base_offset + hdr_pos,
                        base_offset + max(end - 1, hdr_pos))
                break
            total_len = _u16(buf, pos)
            len_size = 2
            pos += 2
        else:
            if pos + 1 > end:
                _insuff(rows, f"条目{i + 1}长度", buf[hdr_pos:end], 1,
                        max(end - pos, 0), base_offset + hdr_pos,
                        base_offset + max(end - 1, hdr_pos))
                break
            total_len = buf[pos]
            len_size = 1
            pos += 1
        content_len = total_len - 1 - len_size
        if content_len < 0:
            content_len = 0
        content_start = pos
        content_end = min(pos + content_len, end)
        actual_len = content_end - content_start
        truncated = (pos + content_len > end)
        note = f"条目类型0x{hdr:02X}，总长{total_len}B"
        if truncated:
            note += f"；声明内容{content_len}B，实际仅{actual_len}B，数据截断"
        _row(rows, f"    条目{i + 1}: {name}",
             _hex(buf[hdr_pos:content_end])[:80], f"内容{actual_len}B", note,
             base_offset + hdr_pos, base_offset + max(content_end - 1, hdr_pos), False)
        _parse_entry_content(hdr, buf[content_start:content_end],
                             base_offset + content_start, rows, channel)
        pos = content_end
        if truncated:
            break
    if pos < end:
        _row(rows, "    未解析剩余数据", _hex(buf[pos:end])[:80], f"{end - pos}字节",
             "超出声明条目数/长度的剩余数据（可能为填充或扩展条目）",
             base_offset + pos, base_offset + end - 1, True)


def parse_beacon_payload(data: bytes, offset: int = 0,
                         channel: str = "plc") -> List[Tuple]:
    """解析 4-2 V6 信标物理块数据（表21~表37，无 PBH）。"""
    rows: List[Tuple] = []
    buf = data[offset:]
    n = len(buf)
    if n < 4:
        rows.append(("❌ 信标载荷过短", _hex(buf), f"{n}字节",
                     "信标载荷长度不足", offset, offset + max(n - 1, 0), False))
        return rows

    b0 = buf[0]
    btype = b0 & 0x07
    net_flag = (b0 >> 3) & 0x01
    compact = (b0 >> 4) & 0x01
    rsv5 = (b0 >> 5) & 0x01
    start_assoc = (b0 >> 6) & 0x01
    rsv7 = (b0 >> 7) & 0x01
    fixed_len = 12 if compact else 16

    has_tail = False
    if n >= fixed_len + 7:
        if n in _BEACON_PB_SIZES or _crc24(buf[:-3]) == int.from_bytes(buf[-3:], "little"):
            has_tail = True

    _row(rows, "信标载荷", "", "精简信标" if compact else "标准信标",
         f"信标类型={btype}，固定头{fixed_len}字节（信标帧无PBH）",
         offset, offset + n - 1, False)
    _row(rows, "  信标类型", f"0x{btype:01X}",
         _BEACON_TYPE_NAMES.get(btype, f"保留({btype})"), "D[2:0]", offset, offset)
    _row(rows, "  组网标志位", str(net_flag),
         "组网完成" if net_flag else "组网未完成", "D[3]", offset, offset)
    _row(rows, "  精简信标标志", str(compact),
         "精简信标" if compact else "标准信标", "D[4]", offset, offset)
    _row(rows, "  保留(D5)", str(rsv5), f"D[5]={rsv5}", "", offset, offset)
    _row(rows, "  开始关联标志位", str(start_assoc),
         "允许关联" if start_assoc else "不允许关联", "D[6]", offset, offset)
    _row(rows, "  保留(D7)", str(rsv7), f"D[7]={rsv7}", "", offset, offset)

    if n >= 2:
        _row(rows, "  组网序列号", f"0x{buf[1]:02X}", str(buf[1]),
             "CCO每次重新组网后+1", offset + 1, offset + 1)
    if n >= 8:
        mac = buf[2:8]
        _row(rows, "  CCO MAC地址", _hex(mac),
             ":".join(f"{x:02X}" for x in mac), "本网络CCO的MAC地址",
             offset + 2, offset + 7)
    if n >= 12:
        _row(rows, "  信标周期计数", _hex(buf[8:12]), str(_u32(buf, 8)),
             "CCO维护的信标周期递增计数(小端)", offset + 8, offset + 11)
    if not compact:
        if n >= 13:
            _row(rows, "  本网络无线信道编号", f"0x{buf[12]:02X}", str(buf[12]),
                 "由CCO决定", offset + 12, offset + 12)
        if n >= 14:
            b13 = buf[13]
            opt = b13 & 0x03
            mech = (b13 >> 2) & 0x01
            disc_en = (b13 >> 3) & 0x01
            rsv = (b13 >> 4) & 0x0F
            _row(rows, "  本网络无线Option模式", str(opt), str(opt),
                 "D[1:0] 由CCO决定", offset + 13, offset + 13)
            _row(rows, "  信标机制状态", str(mech),
                 "竞争信标机制" if mech else "固定信标机制", "D[2]",
                 offset + 13, offset + 13)
            _row(rows, "  发现信标发送使能标志", str(disc_en),
                 "使能发现信标发送" if disc_en else "未使能发现信标发送", "D[3]",
                 offset + 13, offset + 13)
            _row(rows, "  保留", f"0x{rsv:02X}", f"D[7:4]={rsv:04b}", "",
                 offset + 13, offset + 13)
        if n >= 15:
            _row(rows, "  保留(14)", f"0x{buf[14]:02X}", str(buf[14]), "",
                 offset + 14, offset + 14)
        if n >= 16:
            _row(rows, "  统计序号", f"0x{buf[15]:02X}", str(buf[15]),
                 "和发现列表报文序号统一计数，0不参与统计",
                 offset + 15, offset + 15)

    if n < fixed_len:
        _insuff(rows, "信标固定头", buf, fixed_len, n,
                offset, offset + max(n - 1, 0))
        return rows

    content_end = n - 7 if has_tail else n
    if fixed_len < content_end:
        parse_beacon_management_info(buf, fixed_len, content_end, offset, rows, channel)
    elif fixed_len == content_end:
        _row(rows, "  信标管理信息", "", "0字节", "无条目",
             offset + fixed_len, offset + fixed_len, True)

    if has_tail:
        payload_end = n - 3
        bpcs_off = payload_end - 4
        bpcs = int.from_bytes(buf[bpcs_off:payload_end], "little")
        calc32 = zlib.crc32(buf[:bpcs_off]) & 0xFFFFFFFF
        _row(rows, "  数据载荷校验序列(BPCS)", _hex(buf[bpcs_off:payload_end]),
             f"0x{bpcs:08X}",
             "✓ 校验正确" if calc32 == bpcs else f"✗ 校验错误(计算=0x{calc32:08X})",
             offset + bpcs_off, offset + payload_end - 1)
        pbcs = int.from_bytes(buf[payload_end:], "little")
        calc24 = _crc24(buf[:payload_end])
        _row(rows, "  物理块校验序列(PBCS)", _hex(buf[payload_end:]),
             f"0x{pbcs:06X}",
             "✓ 校验正确" if calc24 == pbcs else f"✗ 校验错误(计算=0x{calc24:06X})",
             offset + payload_end, offset + n - 1)
    return rows
