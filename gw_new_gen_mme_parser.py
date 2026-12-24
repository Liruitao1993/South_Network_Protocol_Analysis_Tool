# -*- coding: utf-8 -*-
"""国网新一代双模协议 — 网络管理消息(MME)解析模块

依据《双模通信互联互通技术规范 第4-2部分：数据链路层通信协议》**V6 讨论修订稿（20260723）**
（表号以 V6 为准，括号内为 V5 报批稿旧表号；版本台账见 docs/协议规范版本记录.md）:
  表38(旧42) 管理消息报文头格式: MMTYPE(2B小端) + 保留(2B)
  表39(旧43) 管理消息类型
  表40(旧44) 关联请求报文(MMeAssocReq)
  表43(旧47) 关联确认报文(MMeAssocCnf)
  表47(旧52) 关联汇总指示报文(MMeAssocGatherInd) + 表49(旧54) 站点信息
  表49(旧55) 代理变更请求报文(MMeChangeProxyReq)
  表50(旧56) 代理变更请求确认报文(MMeChangeProxyCnf) + 表51(旧57) 子站点条目
  表52(旧58) 代理变更请求确认报文-位图版(MMeChangeProxyBitMapCnf)
  表53(旧59) 离线指示报文(MMeLeaveInd) + 表54(旧60) MAC列表
  表55(旧61) 心跳检测报文(MMeHeartBeatCheck)
  表56(旧62) 发现列表报文(MMeDiscoverNodeList) + 信息单元
  表71(旧78) 通信成功率上报报文(MMeSuccessRateReport) + 表72(旧79) STA条目
  表73(旧80) 网络冲突上报报文(MMeNetworkConflictReport) + 表74(旧81) 邻居网络条目
  表75(旧82) 过零NTB采集指示报文(MMeZeroCrossNTBCollectInd)
  表78(旧85) 过零NTB告知报文(MMeZeroCrossNTBReport) + 表79(旧86) 差值格式
  表80(旧87) 网络诊断报文(MMeDiagnose) + 表81(旧88) 芯片厂商ID
  表82(旧89) 无线信道冲突上报报文(MMeRFChannelConflictReport) + 表83(旧90) 条目
  表97  信道评估请求报文(MMeChannelAssessReq)  ← V6 新增/更名（旧 Bitloading训练请求）
  表98  信道评估拒绝报文(MMeChannelAssessReject) ← V6 更名
  表99  信道评估参数更新(MMeChannelAssessParamUpdate) ← V6 新增 0x0015 + 表100/表101 SAT 表
  表102/表103 分组请求报文(MMeGroupReq) + 邻居列表信息（0x0013）
  表104/表105 分组确认报文(MMeGroupCnf) + 组成员信息（0x0014）
  表84(旧91) 无线发现列表报文(MMeRF DiscoverNodeList) + 表85~88 信息单元(单跳帧用)

注: 表39 中 0x0008 标注为"保留"，但发现列表报文(表56)在文档中紧邻
    心跳检测(0x0007)定义且未单独分配类型标识符，按报文定义顺序
    (单模10376.3顺延) 0x0008 应为发现列表报文。

返回格式与 gw_new_gen_parser 一致:
  List[(字段, 原始值, 解析值, 说明, 起始字节, 结束字节, 是否子项)]
"""
from typing import List, Tuple

# ── 表39 管理消息类型（V6 讨论修订稿 20260723：0x0011/0x0012 更名，新增 0x0015 信道评估参数更新）──
MMETYPE_NAMES = {
    0x0000: "关联请求(MMeAssocReq)",
    0x0001: "关联确认(MMeAssocCnf)",
    0x0002: "关联汇总指示(MMeAssocGatherInd)",
    0x0003: "代理变更请求(MMeChangeProxyReq)",
    0x0004: "代理变更确认(MMeChangeProxyCnf)",
    0x0005: "代理变更确认-位图版(MMeChangeProxyBitMapCnf)",
    0x0006: "离线指示(MMeLeaveInd)",
    0x0007: "心跳检测(MMeHeartBeatCheck)",
    0x0008: "发现列表(MMeDiscoverNodeList)",
    0x0009: "通信成功率上报(MMeSuccessRateReport)",
    0x000A: "网络冲突上报(MMeNetworkConflictReport)",
    0x000B: "过零NTB采集指示(MMeZeroCrossNTBCollectInd)",
    0x000C: "过零NTB上报(MMeZeroCrossNTBReport)",
    0x0011: "信道评估请求(MMeChannelAssessReq)",
    0x0012: "信道评估拒绝(MMeChannelAssessReject)",
    0x0013: "分组请求报文(MMeGroupReq)",
    0x0014: "分组确认报文(MMeGroupCnf)",
    0x0015: "信道评估参数更新(MMeChannelAssessParamUpdate)",
    0x004F: "网络诊断报文(MMeDiagnose)",
    0x0080: "无线信道冲突上报(MMeRFChannelConflictReport)",
}

ROLE_NAMES = {0: "未知", 1: "STA", 2: "PCO", 4: "CCO"}
LINK_TYPES = {0: "高速载波", 1: "无线"}
ROUTE_TYPES = {0: "错误的路由", 1: "同级路由", 2: "上级路由", 3: "代理主路径路由", 4: "上上级路由"}
PHASE_NAMES = {0: "未知", 1: "A相", 2: "B相", 3: "C相"}
BAND_NAMES = {
    0: "1.953~11.96MHz", 1: "2.441~5.615MHz", 2: "0.781~2.930MHz",
    3: "保留", 4: "0.781~5.615MHz", 5: "0.781~11.96MHz",
    6: "6.08~11.96MHz", 7: "保留",
}
DEVICE_TYPES = {
    1: "抄控器", 2: "集中器本地通信单元", 3: "电表通信单元",
    4: "中继器", 5: "II型采集器", 6: "I型采集器", 7: "三相电表通信单元",
}
MAC_ADDR_TYPES = {0: "电能表地址", 1: "通信模块地址"}
MODULE_TYPES = {0: "高速载波单模模块", 1: "高速载波和无线双模模块", 2: "无线单模模块"}
VENDOR_IDS = {
    0x0000: "保留", 0x0001: "HS", 0x0002: "ES", 0x0003: "TC", 0x0004: "LH",
    0x0005: "HT", 0x0006: "RS", 0x0007: "SW", 0x0008: "SC", 0x0009: "YM",
    0x000A: "QJ", 0x000B: "HZ", 0x000C: "ZC", 0x000D: "SP", 0x000E: "PE",
    0x000F: "NR", 0x0010: "SL", 0x0011: "MT", 0x0012: "SI", 0x0013: "RS",
    0x0014: "XY",
}


def _hex(b: bytes) -> str:
    return " ".join(f"{x:02X}" for x in b)


def _tei12(lo: int, hi: int) -> int:
    """12bit TEI: 低字节 + 高字节低4位（小端nibble组合）"""
    return lo | ((hi & 0x0F) << 8)


def _raw(data: bytes, start: int, end: int) -> str:
    return _hex(data[start:end])


# ── V6 表44 关联请求的确认结果 ────────────────────────────────
ASSOC_RESULTS = {
    0x00: "关联请求成功",
    0x01: "该站点不在白名单中",
    0x02: "该站点在黑名单中",
    0x03: "加入的站点个数超过上限",
    0x04: "没有设置白名单列表",
    0x05: "代理站点个数超过上限",
    0x06: "子站点个数超过上限",
    0x08: "重复的MAC地址",
    0x09: "超过拓扑层级",
    0x0A: "站点再次关联请求入网成功",
    0x0B: "新站点试图以自己的子站点为代理入网",
    0x0C: "组网拓扑中存在环路",
    0x0D: "CCO端未知原因出错",
    0x0E: "无线代理达到上限",
}


# ── V6 表62/表70/表88/表96 邻居节点信道信息组合类型 ──────────────
# 取值 = (接收率比特数, 平均信噪比比特数, 信号强度比特数, BRU SNR比特数)
# 非位图版每条额外带 12bit TEI；位图版 TEI 由位图位置决定，不占条目比特。
_CARRIER_CH_INFO = {
    0: (8, 0, 0, 0), 1: (0, 4, 0, 0), 2: (0, 0, 8, 0), 3: (0, 0, 4, 0),
    4: (8, 4, 0, 0), 5: (6, 0, 6, 0), 6: (0, 6, 6, 0), 7: (8, 6, 6, 0),
    8: (0, 4, 4, 0), 9: (8, 0, 4, 0), 10: (0, 0, 0, 32),
}
_RF_CH_INFO = {
    0: (8, 0, 0, 0), 1: (0, 4, 0, 0), 2: (0, 0, 8, 0), 3: (0, 0, 4, 0),
    4: (8, 4, 0, 0), 5: (6, 0, 6, 0), 6: (0, 6, 6, 0), 7: (8, 6, 6, 0),
    8: (0, 4, 4, 0), 9: (8, 0, 4, 0),
}
_CARRIER_BMP_CH_INFO = {
    0: (8, 0, 0, 0), 1: (0, 4, 0, 0), 2: (0, 0, 8, 0), 3: (0, 0, 4, 0),
    4: (8, 4, 0, 0), 5: (8, 0, 8, 0), 6: (0, 6, 6, 0), 7: (8, 6, 6, 0),
    8: (8, 4, 4, 0), 9: (0, 4, 4, 0), 10: (8, 0, 4, 0), 11: (0, 0, 0, 32),
}
_RF_BMP_CH_INFO = {
    0: (8, 0, 0, 0), 1: (0, 4, 0, 0), 2: (0, 0, 8, 0), 3: (0, 0, 4, 0),
    4: (8, 4, 0, 0), 5: (8, 0, 8, 0), 6: (0, 6, 6, 0), 7: (8, 6, 6, 0),
    8: (8, 4, 4, 0), 9: (0, 4, 4, 0), 10: (8, 0, 4, 0),
}

_AVG_SNR4_CARRIER = (
    "SNR≤-10dB", "-10<SNR≤-7", "-7<SNR≤-4", "-4<SNR≤-1",
    "-1<SNR≤2", "2<SNR≤5", "5<SNR≤8", "8<SNR≤11",
    "11<SNR≤14", "14<SNR≤17", "17<SNR≤20", "20<SNR≤23",
    "23<SNR≤26", "26<SNR≤29", "29<SNR≤32", "SNR>35",
)
_AVG_SNR4_RF = (
    "SNR≤-6dB", "-6<SNR≤-4", "-4<SNR≤-2", "-2<SNR≤0",
    "0<SNR≤2", "2<SNR≤4", "4<SNR≤6", "6<SNR≤8",
    "8<SNR≤10", "10<SNR≤12", "12<SNR≤14", "14<SNR≤16",
    "16<SNR≤19", "19<SNR≤22", "22<SNR≤25", "SNR>25",
)
_RSSI4_CARRIER = (
    "RSSI≤-95", "-95<RSSI≤-86", "-86<RSSI≤-80", "-80<RSSI≤-74",
    "-74<RSSI≤-68", "-68<RSSI≤-62", "-62<RSSI≤-56", "-56<RSSI≤-48",
    "-48<RSSI≤-42", "-42<RSSI≤-36", "-36<RSSI≤-30", "-30<RSSI≤-20",
    "-20<RSSI≤-10", "-10<RSSI≤0", "0<RSSI≤10", "RSSI>10",
)
_RSSI4_RF = (
    "RSSI≤-105", "-105<RSSI≤-95", "-95<RSSI≤-86", "-86<RSSI≤-80",
    "-80<RSSI≤-74", "-74<RSSI≤-68", "-68<RSSI≤-62", "-62<RSSI≤-56",
    "-56<RSSI≤-48", "-48<RSSI≤-42", "-42<RSSI≤-36", "-36<RSSI≤-30",
    "-30<RSSI≤-20", "-20<RSSI≤-10", "-10<RSSI≤0", "RSSI>0",
)


def _decode_bru_snr32(val: int) -> str:
    """表58 代理 BRU SNR：8×4bit，0=无效，1=-10~-7dB … 15=32~35dB。"""
    parts = []
    for i in range(8):
        v = (val >> (4 * i)) & 0x0F
        if v == 0:
            parts.append(f"BRU{i}=无效")
        else:
            low = -10 + (v - 1) * 3
            parts.append(f"BRU{i}={low}~{low + 3}dB")
    return " ".join(parts)


def _decode_recv_rate(val: int, bits: int) -> str:
    """表63/表89 接收率：6bit 时 编码值=实际/2 → 实际≈编码*2%。"""
    if bits == 8:
        return f"接收率={val}%" if 0 <= val <= 100 else f"接收率={val}%(超出0~100)"
    if bits == 6:
        return f"接收率(6bit)={val}→实际≈{val * 2}%(编码=实际/2)"
    return str(val)


def _decode_avg_snr(val: int, bits: int, rf: bool) -> str:
    """表64/65/90/91 平均信噪比。"""
    if bits == 4:
        table = _AVG_SNR4_RF if rf else _AVG_SNR4_CARRIER
        return f"平均SNR={table[val & 0x0F]}dB"
    if bits == 6:
        base = 6 if rf else 10
        if val == 0:
            return f"平均SNR≤{-base}dB"
        return f"平均SNR={val - base}dB"
    return str(val)


def _decode_signal_strength(val: int, bits: int, rf: bool) -> str:
    """表66/67/68/92/93/94 信号强度。"""
    if bits == 4:
        table = _RSSI4_RF if rf else _RSSI4_CARRIER
        return f"{table[val & 0x0F]}dBm"
    base = -110 if rf else -100
    if bits == 6:
        if val == 0:
            return f"RSSI≤{base}dBm"
        if val == 63:
            return f"RSSI>{base + 124}dBm"
        low = base + (val - 1) * 2
        return f"{low}<RSSI≤{low + 2}dBm"
    if bits == 8:
        if val == 0:
            return f"RSSI≤{base}dBm"
        return f"RSSI={val + base}dBm"
    return str(val)


class _BitReader:
    """LSB-first 比特流读取器（供邻居节点信道信息位图/非位图条目使用）。"""

    def __init__(self, data: bytes, start: int, end: int):
        self.data = data
        self.start = start
        self.end = end
        self.total = max((end - start) * 8, 0)
        self.bitpos = 0

    def remaining(self) -> int:
        return self.total - self.bitpos

    def read(self, n: int):
        if n <= 0:
            return 0
        if self.bitpos + n > self.total:
            return None
        val = 0
        for k in range(n):
            bp = self.bitpos + k
            byte = self.data[self.start + bp // 8]
            if (byte >> (bp % 8)) & 1:
                val |= 1 << k
        self.bitpos += n
        return val

    def byte_span(self, bit_start: int, bit_end: int):
        """返回 [bit_start, bit_end) 覆盖的绝对字节区间（闭区间）。"""
        if bit_end <= bit_start:
            return self.start, self.start
        b0 = self.start + bit_start // 8
        b1 = self.start + (bit_end - 1) // 8
        return b0, b1


def _read_channel_fields(br: _BitReader, spec, rf: bool):
    """从比特流读取一组信道字段（TEI 由调用方读取/提供）。"""
    recv_bits, snr_bits, sig_bits, bru_bits = spec
    parts = []
    if recv_bits:
        v = br.read(recv_bits)
        parts.append(_decode_recv_rate(v, recv_bits))
    if snr_bits:
        v = br.read(snr_bits)
        parts.append(_decode_avg_snr(v, snr_bits, rf))
    if sig_bits:
        v = br.read(sig_bits)
        parts.append(_decode_signal_strength(v, sig_bits, rf))
    if bru_bits:
        v = br.read(bru_bits)
        parts.append("BRU0..7=" + _decode_bru_snr32(v))
    return " ".join(parts)


def _parse_channel_info_nonbitmap(data: bytes, start: int, end: int,
                                  result: List[Tuple], rf: bool) -> None:
    """表61/62、表87/88 邻居节点信道信息（非位图版）。"""
    combo = data[start] & 0x0F
    rsv = (data[start] >> 4) & 0x0F
    result.append(("    信道信息组合类型", f"0x{data[start]:02X}", str(combo),
                   f"V6表{'88' if rf else '62'} byte0 bits0-3；保留={rsv:04b}",
                   start, start, True))
    table = _RF_CH_INFO if rf else _CARRIER_CH_INFO
    spec = table.get(combo)
    if spec is None:
        raw = _raw(data, start + 1, end)
        result.append(("    邻居节点信道信息(保留组合类型)", raw[:120],
                       f"{max(end - start - 1, 0)}字节",
                       f"组合类型{combo}未在V6表{'88' if rf else '62'}定义，按原始数据展示",
                       start + 1, max(end - 1, start + 1), True))
        return
    entry_bits = 12 + sum(spec)
    br = _BitReader(data, start + 1, end)
    idx = 1
    while br.remaining() >= entry_bits:
        bit_start = br.bitpos
        tei = br.read(12)
        fields = _read_channel_fields(br, spec, rf)
        bit_end = br.bitpos
        b0, b1 = br.byte_span(bit_start, bit_end)
        result.append((f"    邻居节点[{idx}]", _raw(data, b0, b1 + 1),
                       f"TEI={tei} {fields}",
                       f"V6表{'88' if rf else '62'} 组合类型{combo}，条目{entry_bits}bit",
                       b0, b1, True))
        idx += 1
    if br.remaining() > 0:
        b0, b1 = br.byte_span(br.bitpos, br.total)
        result.append(("    信道信息剩余比特", _raw(data, b0, b1 + 1),
                       f"{br.remaining()}bit",
                       f"不足一个完整条目({entry_bits}bit)，按原始数据展示",
                       b0, b1, True))


def _parse_channel_info_bitmap(data: bytes, start: int, end: int,
                               result: List[Tuple], rf: bool) -> None:
    """表69/70、表95/96 邻居节点信道信息（位图版）。"""
    table = _RF_BMP_CH_INFO if rf else _CARRIER_BMP_CH_INFO
    pos = start
    block = 1
    while pos + 4 <= end:
        combo = data[pos] & 0x0F
        rsv = (data[pos] >> 4) & 0x0F
        start_tei = data[pos + 1] | ((data[pos + 2] & 0x0F) << 8)
        rsv2 = (data[pos + 2] >> 4) & 0x0F
        bmp_size = data[pos + 3]
        spec = table.get(combo)
        result.append((f"    位图块[{block}]", _raw(data, pos, pos + 4),
                       f"组合类型={combo} 起始TEI={start_tei} 位图大小={bmp_size}B",
                       f"V6表{'96' if rf else '70'} 组合类型={combo} 保留={rsv:04b}/"
                       f"{rsv2:04b}",
                       pos, pos + 3, True))
        bmp_start = pos + 4
        bmp_end = min(bmp_start + bmp_size, end)
        bitmap = data[bmp_start:bmp_end]
        if bmp_end - bmp_start < bmp_size:
            result.append((f"    位图块[{block}]位图(截断)", _raw(data, bmp_start, bmp_end)[:120],
                           f"声明{bmp_size}B，实际{bmp_end - bmp_start}B",
                           "位图数据不足", bmp_start, max(bmp_end - 1, bmp_start), True))
        teis = []
        for bi, bv in enumerate(bitmap):
            for bit in range(8):
                if (bv >> bit) & 0x01:
                    teis.append(start_tei + bi * 8 + bit)
        if bitmap:
            preview = ",".join(str(t) for t in teis[:32])
            if len(teis) > 32:
                preview += f"...(共{len(teis)}个)"
            result.append((f"    位图块[{block}]位图", _raw(data, bmp_start, bmp_end)[:120],
                           f"置位{len(teis)}个TEI: {preview}" if teis else "无置位",
                           "bit=1 表示该 TEI 站点可被发现", bmp_start,
                           max(bmp_end - 1, bmp_start), True))
        if spec is None:
            result.append((f"    位图块[{block}]信道信息(保留组合类型)",
                           _raw(data, bmp_end, end)[:120], f"组合类型={combo}",
                           f"组合类型{combo}未在V6表{'96' if rf else '70'}定义，剩余按原始数据展示",
                           bmp_end, max(end - 1, bmp_end), True))
            return
        entry_bits = sum(spec)
        data_start = bmp_end
        if entry_bits > 0 and teis:
            br = _BitReader(data, data_start, end)
            for j, tei in enumerate(teis):
                if br.remaining() < entry_bits:
                    b0, b1 = br.byte_span(br.bitpos, br.total)
                    result.append((f"    位图块[{block}]邻居节点[{j + 1}](截断)",
                                   _raw(data, b0, b1 + 1), f"TEI={tei}",
                                   f"需要{entry_bits}bit，剩余{br.remaining()}bit",
                                   b0, b1, True))
                    return
                bit_start = br.bitpos
                fields = _read_channel_fields(br, spec, rf)
                bit_end = br.bitpos
                b0, b1 = br.byte_span(bit_start, bit_end)
                result.append((f"    位图块[{block}]邻居节点[{j + 1}]",
                               _raw(data, b0, b1 + 1),
                               f"TEI={tei} {fields}",
                               f"V6表{'96' if rf else '70'} 组合类型{combo}，"
                               f"条目{entry_bits}bit（TEI来自位图）",
                               b0, b1, True))
            consumed = (br.bitpos + 7) // 8
            pos = data_start + consumed
        else:
            pos = data_start
        block += 1
        if pos <= start:
            break
    if pos < end:
        result.append(("    位图信道信息剩余数据", _raw(data, pos, end)[:120],
                       f"{end - pos}字节", "", pos, end - 1, True))


# ═════════════════════════════════════════════════════════════
#  入口：标准帧 MSDU类型=0 网络管理消息
# ═════════════════════════════════════════════════════════════
def parse_management_message(data: bytes, offset: int) -> List[Tuple]:
    """解析网络管理消息（V6 表38: MMTYPE(2B小端) + 保留(2B) + 报文内容）

    V6 表38 管理消息报文头固定 4 字节：MMTYPE(2B, 小端) + 保留(2B)，
    报文内容从 offset + 4 开始。

    Args:
        data: 包含 MSDU 的完整帧数据（MSDU 结尾即为 data 结尾）
        offset: MSDU 起始偏移
    """
    result: List[Tuple] = []
    end = len(data)
    if end < offset + 4:
        if end > offset:
            result.append(("  管理消息(数据不足)", _raw(data, offset, end),
                           f"{end - offset}字节", "V6表38 管理消息头至少需4字节",
                           offset, end, True))
        return result

    # MMTYPE 按 V6 表38/表39 小端存储（如 0x0080 对应字节 80 00）
    mmtype = data[offset] | (data[offset + 1] << 8)
    name = MMETYPE_NAMES.get(mmtype)
    if name is None:
        name = f"保留/未知(0x{mmtype:04X})"
    elif mmtype == 0x0008:
        name += " [V6表39标注保留,按定义顺序推断]"

    result.append(("  管理消息类型(MMTYPE)", _raw(data, offset, offset + 2),
                   f"0x{mmtype:04X}", name, offset, offset + 2, True))
    result.append(("  保留", _raw(data, offset + 2, offset + 4), "",
                   "V6表38 管理消息报文头保留字段(2B)", offset + 2, offset + 4, True))

    content_off = offset + 4
    parser = _MME_CONTENT_PARSERS.get(mmtype)
    if parser is not None and content_off < end:
        parser(data, content_off, result)
    elif content_off < end:
        result.append(("  报文内容", _raw(data, content_off, end),
                       f"{end - content_off}字节", "未实现解析的消息类型,原始数据",
                       content_off, end, True))
    return result


# ═════════════════════════════════════════════════════════════
#  入口：单跳帧（表3）MSDU 消息
# ═════════════════════════════════════════════════════════════
def parse_singlehop_msdu(data: bytes, offset: int, msg_type: int) -> List[Tuple]:
    """解析单跳帧 MSDU（V6 表3 消息类型字段）

    消息类型: 0=无线发现列表报文 1=载波发现列表报文
              2-127=保留 128=应用层报文 129=IPv4报文
    """
    result: List[Tuple] = []
    end = len(data)
    if end <= offset:
        return result

    if msg_type == 0:
        result.append(("  无线发现列表报文", "", "MMeRF DiscoverNodeList",
                       "单跳帧消息类型0(V6表3/表91)", offset, end, True))
        _parse_discover_list(data, offset, result, rf=True)
    elif msg_type == 1:
        result.append(("  载波发现列表报文", "", "MMeDiscoverNodeList",
                       "单跳帧消息类型1(V6表3/表62)", offset, end, True))
        _parse_discover_list(data, offset, result, rf=False)
    elif msg_type == 129:
        result.append(("  IPv4报文", _raw(data, offset, end),
                       f"{end - offset}字节", "单跳帧消息类型129", offset, end, True))
    else:
        result.append((f"  单跳消息(类型{msg_type})", _raw(data, offset, end),
                       f"{end - offset}字节",
                       "未识别/保留消息类型(V6表3: 2-127保留)", offset, end, True))
    return result


# ═════════════════════════════════════════════════════════════
#  0x0000 关联请求（V6 表40/表41/表42, 88字节）
# ═════════════════════════════════════════════════════════════
def _parse_assoc_req(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    if end < off + 6:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "", "",
                       off, end, True))
        return
    result.append(("  站点MAC地址", _raw(data, off, off + 6), "",
                   "请求站点的MAC地址", off, off + 6, True))
    # 候选代理0~4: 每个2字节(TEI 12bit + 链路类型 1bit)
    pos = off + 6
    for i in range(5):
        if pos + 2 > end:
            return
        tei = _tei12(data[pos], data[pos + 1])
        link = (data[pos + 1] >> 4) & 0x01
        link_name = LINK_TYPES.get(link, str(link))
        result.append((f"  候选代理{i} TEI", _raw(data, pos, pos + 2), str(tei),
                       f"候选代理站点{i}的TEI(12bit)", pos, pos + 2, True))
        result.append((f"  候选代理{i} 链路类型", f"D4={link}", link_name,
                       f"与候选代理{i}的通信链路类型", pos + 1, pos + 2, True))
        rsv = (data[pos + 1] >> 5) & 0x07
        result.append((f"  候选代理{i} 保留", f"D[7:5]={rsv:03b}", "",
                       "V6表40: 候选代理链路类型后的3bit保留", pos + 1, pos + 2, True))
        pos += 2
    if pos + 14 > end:
        return
    # 相线(1B, 3×2bit)
    ph = data[pos]
    phases = [PHASE_NAMES.get((ph >> s) & 0x03, "?") for s in (0, 2, 4)]
    result.append(("  相线", f"0x{ph:02X}", "/".join(phases),
                   "站点评估所属相线(按优先顺序)", pos, pos + 1, True))
    phase_rsv = (ph >> 6) & 0x03
    result.append(("  相线保留", f"D[7:6]={phase_rsv:02b}", "",
                   "V6表40: 相线字节 bit6-7 保留", pos, pos + 1, True))
    # 设备类型(1B)
    dev = data[pos + 1]
    dev_name = DEVICE_TYPES.get(dev, f"保留({dev})")
    result.append(("  设备类型", f"0x{dev:02X}", dev_name,
                   "终端设备类型", pos + 1, pos + 2, True))
    # MAC地址类型(1B)
    mt = data[pos + 2]
    result.append(("  MAC地址类型", f"0x{mt:02X}", MAC_ADDR_TYPES.get(mt, str(mt)),
                   "入网使用的MAC地址来源", pos + 2, pos + 3, True))
    # 模块类型(2bit)
    md = data[pos + 3] & 0x03
    result.append(("  模块类型", f"D[1:0]={md:02b}", MODULE_TYPES.get(md, str(md)),
                   "模块类型", pos + 3, pos + 4, True))
    md_rsv = (data[pos + 3] >> 2) & 0x3F
    result.append(("  模块类型保留", f"D[7:2]={md_rsv:06b}", "",
                   "V6表40: 模块类型字节 bit2-7 保留", pos + 3, pos + 4, True))
    pos += 4  # off+20
    # 站点关联随机数(4B)
    rand = int.from_bytes(data[pos:pos + 4], 'little')
    result.append(("  站点关联随机数", _raw(data, pos, pos + 4), f"0x{rand:08X}",
                   "初次上电获取的32bit随机值", pos, pos + 4, True))
    pos += 4  # off+24
    # 厂家自定义信息(18B)
    if pos + 18 > end:
        return
    result.append(("  厂家自定义信息", _raw(data, pos, pos + 18), "18字节",
                   "根据实际需要使用", pos, pos + 18, True))
    pos += 18  # off+42
    # 站点版本信息(10B, V6 表41/表42)
    if pos + 10 > end:
        return
    ver = data[pos:pos + 10]
    boot = ver[0]
    boot_reasons = {0: "正常启动", 1: "断电重启", 2: "看门狗复位", 3: "程序指针异常"}
    result.append(("  系统启动原因", f"0x{boot:02X}", boot_reasons.get(boot, f"保留({boot})"),
                   "站点版本信息[表45]", pos, pos + 1, True))
    result.append(("  BOOT版本号", f"0x{ver[1]:02X}", str(ver[1]), "",
                   pos + 1, pos + 2, True))
    result.append(("  软件版本号", _hex(ver[2:4]), f"{ver[3]:02X}{ver[2]:02X}",
                   "BCD码", pos + 2, pos + 4, True))
    vt0, vt1 = ver[4], ver[5]
    year = vt0 & 0x7F
    month = ((vt0 >> 7) & 0x01) | ((vt1 & 0x07) << 1)
    day = (vt1 >> 3) & 0x1F
    result.append(("  版本时间", _hex(ver[4:6]), f"{year:04d}-{month:02d}-{day:02d}",
                   f"V6表42: 年={year}(7bit) 月={month}(4bit) 日={day}(5bit)",
                   pos + 4, pos + 6, True))
    vendor = ver[6:8].decode('ascii', errors='replace')
    result.append(("  厂商代码", _hex(ver[6:8]), vendor, "ASCII码",
                   pos + 6, pos + 8, True))
    result.append(("  芯片代码", _hex(ver[8:10]), "", "芯片的代码",
                   pos + 8, pos + 10, True))
    pos += 10  # off+52
    if pos + 8 > end:
        return
    hard = int.from_bytes(data[pos:pos + 2], 'little')
    soft = int.from_bytes(data[pos + 2:pos + 4], 'little')
    result.append(("  硬复位累积次数", _raw(data, pos, pos + 2), str(hard),
                   "设备硬件复位累计次数", pos, pos + 2, True))
    result.append(("  软复位累积次数", _raw(data, pos + 2, pos + 4), str(soft),
                   "软件复位累计次数", pos + 2, pos + 4, True))
    proxy_type = data[pos + 4]
    result.append(("  代理类型", f"0x{proxy_type:02X}",
                   "站点动态选择的代理" if proxy_type == 0 else f"保留({proxy_type})",
                   "", pos + 4, pos + 5, True))
    result.append(("  保留", _raw(data, pos + 5, pos + 8), "", "",
                   pos + 5, pos + 8, True))
    pos += 8  # off+60
    if pos + 4 > end:
        return
    seq = int.from_bytes(data[pos:pos + 4], 'little')
    result.append(("  端到端序列号", _raw(data, pos, pos + 4), f"0x{seq:08X}",
                   "CCO确认关联入网时需携带", pos, pos + 4, True))
    pos += 4  # off+64
    if pos + 24 > end:
        return
    result.append(("  管理ID信息", _raw(data, pos, pos + 24), "24字节",
                   "通信芯片唯一性标识", pos, pos + 24, True))


# ═════════════════════════════════════════════════════════════
#  0x0001 关联确认（V6 表43/表44/表45/表46）
# ═════════════════════════════════════════════════════════════
def _parse_assoc_cnf(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    if end < off + 20:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "", "",
                       off, end, True))
        return
    result.append(("  站点MAC地址", _raw(data, off, off + 6), "",
                   "关联确认报文的目的终端设备MAC", off, off + 6, True))
    result.append(("  CCO MAC地址", _raw(data, off + 6, off + 12), "",
                   "本网络的CCO MAC地址", off + 6, off + 12, True))
    res = data[off + 12]
    result.append(("  结果", f"0x{res:02X}",
                   ASSOC_RESULTS.get(res, f"保留(0x{res:02X})"),
                   "关联确认结果（V6表44）",
                   off + 12, off + 13, True))
    level = data[off + 13]
    result.append(("  站点层级", f"0x{level:02X}", str(level),
                   "站点入网后所处拓扑层级", off + 13, off + 14, True))
    tei = _tei12(data[off + 14], data[off + 15])
    link = (data[off + 15] >> 4) & 0x01
    band = (data[off + 15] >> 5) & 0x07
    result.append(("  站点TEI", _raw(data, off + 14, off + 16), str(tei),
                   "CCO分配的设备标识TEI(12bit)", off + 14, off + 16, True))
    result.append(("  链路类型", f"D4={link}", LINK_TYPES.get(link, str(link)),
                   "0=高速载波链路 1=无线链路", off + 15, off + 16, True))
    result.append(("  载波频段", f"D[7:5]={band:03b}", BAND_NAMES.get(band, str(band)),
                   "网络采用的载波频段", off + 15, off + 16, True))
    ptei = _tei12(data[off + 16], data[off + 17])
    result.append(("  代理TEI", _raw(data, off + 16, off + 18), str(ptei),
                   "CCO选定的代理站点TEI(12bit)", off + 16, off + 18, True))
    ptei_rsv = (data[off + 17] >> 4) & 0x0F
    result.append(("  代理TEI保留", f"D[7:4]={ptei_rsv:04b}", "",
                   "V6表43: 代理TEI高4位保留", off + 17, off + 18, True))
    total = data[off + 18]
    sub = data[off + 19]
    result.append(("  总分包数", f"0x{total:02X}", str(total),
                   "关联回复消息分包总个数", off + 18, off + 19, True))
    result.append(("  分包序号", f"0x{sub:02X}", str(sub),
                   "分包索引值,首个分包为1", off + 19, off + 20, True))
    pos = off + 20
    if pos + 20 > end:
        return
    rand = int.from_bytes(data[pos:pos + 4], 'little')
    result.append(("  站点关联随机数", _raw(data, pos, pos + 4), f"0x{rand:08X}",
                   "请求入网站点在关联请求中携带的随机数", pos, pos + 4, True))
    reassoc = int.from_bytes(data[pos + 4:pos + 8], 'little')
    result.append(("  重新关联时间", _raw(data, pos + 4, pos + 8), f"{reassoc}毫秒",
                   "STA可重新发起关联请求的时间间隔", pos + 4, pos + 8, True))
    seq = int.from_bytes(data[pos + 8:pos + 12], 'little')
    result.append(("  端到端序列号", _raw(data, pos + 8, pos + 12), f"0x{seq:08X}",
                   "端到端管理报文序列号", pos + 8, pos + 12, True))
    path = int.from_bytes(data[pos + 12:pos + 16], 'little')
    result.append(("  路径序号", _raw(data, pos + 12, pos + 16), f"0x{path:08X}",
                   "路径通知序列号,递增", pos + 12, pos + 16, True))
    result.append(("  保留", _raw(data, pos + 16, pos + 20), "", "",
                   pos + 16, pos + 20, True))
    pos += 20  # off+40
    if pos == end:
        return
    if pos + 8 > end:
        result.append(("  路由表信息(数据不足)", _raw(data, pos, end),
                       f"需要8字节表头，实际{end - pos}字节",
                       "V6表45 路由表信息头不足", pos, end, True))
        return
    disc_cnt = int.from_bytes(data[pos:pos + 2], 'little')
    proxy_cnt = int.from_bytes(data[pos + 2:pos + 4], 'little')
    route_size = int.from_bytes(data[pos + 4:pos + 6], 'little')
    result.append(("  直连发现站点数", _raw(data, pos, pos + 2), str(disc_cnt),
                   "V6表45: 以本次入网站点为代理的发现站点个数",
                   pos, pos + 2, True))
    result.append(("  直连代理站点数", _raw(data, pos + 2, pos + 4), str(proxy_cnt),
                   "V6表45: 以本次入网站点为代理的代理站点个数",
                   pos + 2, pos + 4, True))
    result.append(("  路由表大小", _raw(data, pos + 4, pos + 6), f"{route_size}字节",
                   "V6表45: 路由信息表大小（单位：字节）",
                   pos + 4, pos + 6, True))
    result.append(("  保留", _raw(data, pos + 6, pos + 8), "",
                   "V6表45: 保留位", pos + 6, pos + 8, True))
    rpos = pos + 8
    # 表45 原文仅写“路由信息表大小”，未明确是否含 8 字节表头。
    # 为避免因语义歧义截断合法条目，按声明计数解析到 MSDU 末尾，
    # 解析完成后用实际长度核对 route_size（两种口径均可识别）。
    route_end = end
    # 表46 直连发现站点[N]：TEI(12bit) + 链路类型(1bit) + 保留(3bit)，每条2字节
    for i in range(disc_cnt):
        if rpos + 2 > route_end:
            result.append((f"  直连发现站点[{i}](数据不足)",
                           _raw(data, rpos, route_end),
                           f"需要2字节，实际{max(route_end - rpos, 0)}字节",
                           "V6表46 数据不足", rpos, max(route_end - 1, rpos), True))
            rpos = route_end
            break
        tei = _tei12(data[rpos], data[rpos + 1])
        link = (data[rpos + 1] >> 4) & 0x01
        rsv = (data[rpos + 1] >> 5) & 0x07
        result.append((f"  直连发现站点[{i}]",
                       _raw(data, rpos, rpos + 2),
                       f"TEI={tei} 链路={LINK_TYPES.get(link, link)} 保留={rsv:03b}",
                       "V6表46: 直连STA站点（2字节）",
                       rpos, rpos + 1, True))
        rpos += 2
    # 表46 直连代理站点[S]：TEI(2B) + 子站点数(2B) + M×子站点TEI(2B)
    for i in range(proxy_cnt):
        if rpos + 4 > route_end:
            result.append((f"  直连代理站点[{i}](数据不足)",
                           _raw(data, rpos, route_end),
                           f"需要4字节表头，实际{max(route_end - rpos, 0)}字节",
                           "V6表46 数据不足", rpos, max(route_end - 1, rpos), True))
            rpos = route_end
            break
        ptei = _tei12(data[rpos], data[rpos + 1])
        plink = (data[rpos + 1] >> 4) & 0x01
        prsv = (data[rpos + 1] >> 5) & 0x07
        sub_cnt = int.from_bytes(data[rpos + 2:rpos + 4], 'little')
        result.append((f"  直连代理站点[{i}]",
                       _raw(data, rpos, rpos + 4),
                       f"TEI={ptei} 链路={LINK_TYPES.get(plink, plink)} "
                       f"保留={prsv:03b} 子站点数={sub_cnt}",
                       "V6表46: 直连代理PCO（4字节表头）",
                       rpos, rpos + 3, True))
        rpos += 4
        for j in range(sub_cnt):
            if rpos + 2 > route_end:
                result.append((f"  代理[{i}]子站点[{j}](数据不足)",
                               _raw(data, rpos, route_end),
                               f"需要2字节，实际{max(route_end - rpos, 0)}字节",
                               "V6表46 数据不足", rpos, max(route_end - 1, rpos), True))
                rpos = route_end
                break
            stei = _tei12(data[rpos], data[rpos + 1])
            srsv = (data[rpos + 1] >> 4) & 0x0F
            result.append((f"  代理[{i}]子站点[{j}]",
                           _raw(data, rpos, rpos + 2),
                           f"TEI={stei} 保留={srsv:04b}",
                           "V6表46: 代理下子站点TEI(12bit)+保留(4bit)",
                           rpos, rpos + 1, True))
            rpos += 2
            if rpos >= route_end:
                break
        if rpos >= route_end:
            break
    if rpos < route_end:
        result.append(("  路由子站点表剩余数据", _raw(data, rpos, route_end),
                       f"{route_end - rpos}字节",
                       "表45声明数量解析完成后的剩余数据", rpos, route_end - 1, True))
    if route_size > 0:
        consumed_total = rpos - pos
        consumed_sub = rpos - (pos + 8)
        if route_size == consumed_total:
            size_note = f"本包路由表信息总长{consumed_total}字节（含8字节表头），与声明一致"
        elif route_size == consumed_sub:
            size_note = f"本包路由子站点表{consumed_sub}字节（不含8字节表头），与声明一致"
        else:
            size_note = (f"声明{route_size}字节；本包实际路由表信息{consumed_total}字节"
                         f"（含8字节表头）、路由子站点表{consumed_sub}字节，不一致")
        result.append(("  路由表大小核对", f"声明={route_size} 实际={consumed_sub}",
                       size_note, "V6表45 路由信息表大小语义核对",
                       pos + 4, pos + 5, True))
    if route_end < end:
        result.append(("  路由表外剩余数据", _raw(data, route_end, end),
                       f"{end - route_end}字节",
                       f"超出表45 路由表大小({route_size}字节)的数据",
                       route_end, end - 1, True))


# ═════════════════════════════════════════════════════════════
#  0x0002 关联汇总指示（V6 表47 + 表48站点信息）
# ═════════════════════════════════════════════════════════════
def _parse_assoc_gather(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    if end < off + 16:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "", "",
                       off, end, True))
        return
    res = data[off]
    result.append(("  结果", f"0x{res:02X}",
                   "允许加入网络" if res == 0 else f"保留(0x{res:02X})",
                   "V6表47: 固定值为0", off, off + 1, True))
    level = data[off + 1]
    result.append(("  站点层级", f"0x{level:02X}", str(level),
                   "所有新入网站点所处的网络层级", off + 1, off + 2, True))
    result.append(("  CCO MAC地址", _raw(data, off + 2, off + 8), "",
                   "本网络中CCO的设备MAC地址", off + 2, off + 8, True))
    ptei = _tei12(data[off + 8], data[off + 9])
    band = (data[off + 9] >> 4) & 0x07
    result.append(("  代理TEI", _raw(data, off + 8, off + 10), str(ptei),
                   "所通知新入网站点的代理站点TEI(12bit)", off + 8, off + 10, True))
    result.append(("  载波频段", f"D[6:4]={band:03b}", BAND_NAMES.get(band, str(band)),
                   "网络采用的载波频段", off + 9, off + 10, True))
    band_rsv = (data[off + 9] >> 7) & 0x01
    result.append(("  载波频段保留", f"D7={band_rsv}", "",
                   "V6表47: byte9 bit7 保留", off + 9, off + 10, True))
    result.append(("  保留", f"0x{data[off + 10]:02X}", "", "", off + 10, off + 11, True))
    count = data[off + 11]
    result.append(("  汇总站点数", f"0x{count:02X}", str(count),
                   "V6表47: 新入网站点个数（按长/短帧头最大支持58/59）",
                   off + 11, off + 12, True))
    result.append(("  保留", _raw(data, off + 12, off + 16), "", "",
                   off + 12, off + 16, True))
    # 站点信息: V6 表48, 每站点8字节(MAC 6B + TEI 12bit + 保留4bit)
    pos = off + 16
    for i in range(count):
        if pos + 8 > end:
            result.append(("  站点信息(截断)", _raw(data, pos, end), "",
                           f"声明{count}个站点,仅解析到{i}个", pos, end, True))
            return
        mac = _raw(data, pos, pos + 6)
        tei = _tei12(data[pos + 6], data[pos + 7])
        result.append((f"  站点{i + 1} MAC地址", mac, "", "站点MAC地址",
                       pos, pos + 6, True))
        result.append((f"  站点{i + 1} TEI", _raw(data, pos + 6, pos + 8), str(tei),
                       "分配给站点的TEI(12bit)", pos + 6, pos + 8, True))
        rsv = (data[pos + 7] >> 4) & 0x0F
        result.append((f"  站点{i + 1} 保留", f"D[7:4]={rsv:04b}", "",
                       "V6表48: TEI高4位保留", pos + 7, pos + 8, True))
        pos += 8
    if pos < end:
        result.append(("  剩余数据", _raw(data, pos, end), f"{end - pos}字节",
                       "", pos, end, True))


# ═════════════════════════════════════════════════════════════
#  0x0003 代理变更请求（V6 表49, 24字节）
# ═════════════════════════════════════════════════════════════
def _parse_change_proxy_req(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    if end < off + 24:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "", "",
                       off, end, True))
        return
    tei = _tei12(data[off], data[off + 1])
    result.append(("  站点TEI", _raw(data, off, off + 2), str(tei),
                   "申请代理变更站点的设备标识(12bit)", off, off + 2, True))
    result.append(("  站点TEI保留", f"D[7:4]={(data[off + 1] >> 4) & 0x0F:04b}",
                   "", "V6表49: byte1 bit4-7 保留", off + 1, off + 2, True))
    pos = off + 2
    for i in range(5):
        t = _tei12(data[pos], data[pos + 1])
        link = (data[pos + 1] >> 4) & 0x01
        rsv = (data[pos + 1] >> 5) & 0x07
        result.append((f"  新代理TEI{i}", _raw(data, pos, pos + 2), str(t),
                       f"第{i + 1}个候选代理站点TEI(12bit)", pos, pos + 2, True))
        result.append((f"  新代理{i} 链路类型", f"D4={link}",
                       LINK_TYPES.get(link, str(link)), "", pos + 1, pos + 2, True))
        result.append((f"  新代理{i} 保留", f"D[7:5]={rsv:03b}", "",
                       "V6表49: 链路类型后的3bit保留", pos + 1, pos + 2, True))
        pos += 2
    old = _tei12(data[pos], data[pos + 1])
    result.append(("  旧代理TEI", _raw(data, pos, pos + 2), str(old),
                   "原代理站点TEI(12bit)", pos, pos + 2, True))
    result.append(("  旧代理TEI保留", f"D[7:4]={(data[pos + 1] >> 4) & 0x0F:04b}",
                   "", "V6表49: 旧代理TEI高4位保留", pos + 1, pos + 2, True))
    ptype = data[pos + 2]
    result.append(("  代理类型", f"0x{ptype:02X}",
                   "站点动态选择的代理" if ptype == 0 else f"保留({ptype})",
                   "", pos + 2, pos + 3, True))
    reason = data[pos + 3]
    reason_names = {0: "未知", 1: "周期代理变更"}
    result.append(("  原因", f"0x{reason:02X}", reason_names.get(reason, f"保留({reason})"),
                   "站点发起代理变更原因", pos + 3, pos + 4, True))
    seq = int.from_bytes(data[pos + 4:pos + 8], 'little')
    result.append(("  端到端序列号", _raw(data, pos + 4, pos + 8), f"0x{seq:08X}",
                   "请求站点维护的端到端报文序列号", pos + 4, pos + 8, True))
    ph = data[pos + 8]
    phases = [PHASE_NAMES.get((ph >> s) & 0x03, "?") for s in (0, 2, 4)]
    result.append(("  站点相线", f"0x{ph:02X}", "/".join(phases),
                   "发起代理变更请求站点的相线信息", pos + 8, pos + 9, True))
    result.append(("  站点相线保留", f"D[7:6]={(ph >> 6) & 0x03:02b}", "",
                   "V6表49: 站点相线字节 bit6-7 保留", pos + 8, pos + 9, True))
    result.append(("  保留", _raw(data, pos + 9, pos + 12), "", "",
                   pos + 9, pos + 12, True))


# ═════════════════════════════════════════════════════════════
#  0x0004 代理变更确认（V6 表50 + 表51子站点条目）
# ═════════════════════════════════════════════════════════════
def _parse_change_proxy_cnf(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    if end < off + 20:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "", "",
                       off, end, True))
        return
    res = data[off]
    result.append(("  结果", f"0x{res:02X}", "变更成功" if res == 0 else f"保留({res})",
                   "代理变更结果", off, off + 1, True))
    result.append(("  总分包数", f"0x{data[off + 1]:02X}", str(data[off + 1]),
                   "", off + 1, off + 2, True))
    result.append(("  分包序号", f"0x{data[off + 2]:02X}", str(data[off + 2]),
                   "分包索引,首个为1", off + 2, off + 3, True))
    result.append(("  保留", f"0x{data[off + 3]:02X}", "", "", off + 3, off + 4, True))
    tei = _tei12(data[off + 4], data[off + 5])
    link = (data[off + 5] >> 4) & 0x01
    result.append(("  站点TEI", _raw(data, off + 4, off + 6), str(tei),
                   "申请代理变更的站点TEI(12bit)", off + 4, off + 6, True))
    result.append(("  链路类型", f"D4={link}", LINK_TYPES.get(link, str(link)),
                   "", off + 5, off + 6, True))
    result.append(("  站点TEI保留", f"D[7:5]={(data[off + 5] >> 5) & 0x07:03b}",
                   "", "V6表50: byte5 bit5-7 保留", off + 5, off + 6, True))
    ptei = _tei12(data[off + 6], data[off + 7])
    result.append(("  代理TEI", _raw(data, off + 6, off + 8), str(ptei),
                   "新代理站点TEI(12bit)", off + 6, off + 8, True))
    result.append(("  代理TEI保留", f"D[7:4]={(data[off + 7] >> 4) & 0x0F:04b}",
                   "", "V6表50: 代理TEI高4位保留", off + 7, off + 8, True))
    seq = int.from_bytes(data[off + 8:off + 12], 'little')
    result.append(("  端到端序列号", _raw(data, off + 8, off + 12), f"0x{seq:08X}",
                   "", off + 8, off + 12, True))
    path = int.from_bytes(data[off + 12:off + 16], 'little')
    result.append(("  路径序号", _raw(data, off + 12, off + 16), f"0x{path:08X}",
                   "路径通知序列号,递增", off + 12, off + 16, True))
    count = int.from_bytes(data[off + 16:off + 18], 'little')
    result.append(("  子站点数", _raw(data, off + 16, off + 18), str(count),
                   "申请代理变更站点的所有子站点数目", off + 16, off + 18, True))
    result.append(("  保留", _raw(data, off + 18, off + 20), "", "",
                   off + 18, off + 20, True))
    # 子站点条目: V6 表51, 每条2字节（TEI 12bit + 保留4bit）
    pos = off + 20
    for i in range(count):
        if pos + 2 > end:
            result.append(("  子站点条目(截断)", _raw(data, pos, end), "",
                           f"声明{count}个,仅解析到{i}个", pos, end, True))
            return
        t = _tei12(data[pos], data[pos + 1])
        rsv = (data[pos + 1] >> 4) & 0x0F
        result.append((f"  子站点TEI[{i}]", _raw(data, pos, pos + 2), str(t),
                       f"V6表51: TEI(12bit), 保留={rsv:04b}", pos, pos + 2, True))
        pos += 2
    if pos < end:
        result.append(("  剩余数据", _raw(data, pos, end), f"{end - pos}字节",
                       "", pos, end, True))


# ═════════════════════════════════════════════════════════════
#  0x0005 代理变更确认-位图版（V6 表52）
# ═════════════════════════════════════════════════════════════
def _parse_change_proxy_bitmap_cnf(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    if end < off + 20:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "", "",
                       off, end, True))
        return
    res = data[off]
    result.append(("  结果", f"0x{res:02X}", "变更成功" if res == 0 else f"保留({res})",
                   "代理变更结果", off, off + 1, True))
    result.append(("  保留", f"0x{data[off + 1]:02X}", "", "", off + 1, off + 2, True))
    bmp_size = int.from_bytes(data[off + 2:off + 4], 'little')
    result.append(("  位图大小", _raw(data, off + 2, off + 4), f"{bmp_size}字节",
                   "子站点位图字段大小", off + 2, off + 4, True))
    tei = _tei12(data[off + 4], data[off + 5])
    link = (data[off + 5] >> 4) & 0x01
    result.append(("  站点TEI", _raw(data, off + 4, off + 6), str(tei),
                   "申请代理变更的站点TEI(12bit)", off + 4, off + 6, True))
    result.append(("  链路类型", f"D4={link}", LINK_TYPES.get(link, str(link)),
                   "", off + 5, off + 6, True))
    result.append(("  站点TEI保留", f"D[7:5]={(data[off + 5] >> 5) & 0x07:03b}",
                   "", "V6表52: byte5 bit5-7 保留", off + 5, off + 6, True))
    ptei = _tei12(data[off + 6], data[off + 7])
    result.append(("  代理TEI", _raw(data, off + 6, off + 8), str(ptei),
                   "新代理站点TEI(12bit)", off + 6, off + 8, True))
    result.append(("  代理TEI保留", f"D[7:4]={(data[off + 7] >> 4) & 0x0F:04b}",
                   "", "V6表52: 代理TEI高4位保留", off + 7, off + 8, True))
    seq = int.from_bytes(data[off + 8:off + 12], 'little')
    result.append(("  端到端序列号", _raw(data, off + 8, off + 12), f"0x{seq:08X}",
                   "", off + 8, off + 12, True))
    path = int.from_bytes(data[off + 12:off + 16], 'little')
    result.append(("  路径序号", _raw(data, off + 12, off + 16), f"0x{path:08X}",
                   "路径通知序列号", off + 12, off + 16, True))
    result.append(("  保留", _raw(data, off + 16, off + 20), "", "",
                   off + 16, off + 20, True))
    pos = off + 20
    if pos < end:
        bmp_end = min(pos + bmp_size, end)
        result.append(("  子站点位图", _raw(data, pos, bmp_end), f"{bmp_end - pos}字节",
                       "位图表示子站点TEI,bit=1对应TEI有效", pos, bmp_end, True))
        teis = []
        for bi, bv in enumerate(data[pos:bmp_end]):
            for bit in range(8):
                if (bv >> bit) & 0x01:
                    teis.append(bi * 8 + bit)
        preview = ",".join(str(t) for t in teis[:64])
        if len(teis) > 64:
            preview += f"...(共{len(teis)}个)"
        result.append(("  子站点位图TEI列表", f"置位{len(teis)}个",
                       preview if teis else "无置位",
                       "V6表52: byte0 bit1→TEI=1, byte1 bit0→TEI=8",
                       pos, max(bmp_end - 1, pos), True))
        if bmp_end < end:
            result.append(("  剩余数据", _raw(data, bmp_end, end),
                           f"{end - bmp_end}字节", "", bmp_end, end, True))


# ═════════════════════════════════════════════════════════════
#  0x0006 离线指示（V6 表53 + 表54 MAC列表）
# ═════════════════════════════════════════════════════════════
def _parse_leave_ind(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    if end < off + 16:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "", "",
                       off, end, True))
        return
    reason = int.from_bytes(data[off:off + 2], 'little')
    reason_names = {0: "CCO通知站点立即离线", 1: "网络拓扑层级超过上限", 2: "站点不在最新白名单中"}
    result.append(("  原因", _raw(data, off, off + 2),
                   reason_names.get(reason, f"保留({reason})"),
                   "CCO告知站点需要离线的原因", off, off + 2, True))
    count = int.from_bytes(data[off + 2:off + 4], 'little')
    result.append(("  站点总数", _raw(data, off + 2, off + 4), str(count),
                   "需要离线的站点个数", off + 2, off + 4, True))
    delay = int.from_bytes(data[off + 4:off + 6], 'little')
    result.append(("  延迟时间", _raw(data, off + 4, off + 6), f"{delay}秒",
                   "延迟时间到期后离线", off + 4, off + 6, True))
    result.append(("  保留", _raw(data, off + 6, off + 16), "10字节", "",
                   off + 6, off + 16, True))
    # 站点MAC列表: 表60, 每站点6字节
    pos = off + 16
    for i in range(count):
        if pos + 6 > end:
            result.append(("  站点MAC列表(截断)", _raw(data, pos, end), "",
                           f"声明{count}个,仅解析到{i}个", pos, end, True))
            return
        result.append((f"  离线站点MAC[{i}]", _raw(data, pos, pos + 6), "",
                       "", pos, pos + 6, True))
        pos += 6
    if pos < end:
        result.append(("  剩余数据", _raw(data, pos, end), f"{end - pos}字节",
                       "", pos, end, True))


# ═════════════════════════════════════════════════════════════
#  0x0007 心跳检测（V6 表55）
# ═════════════════════════════════════════════════════════════
def _parse_heartbeat(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    if end < off + 8:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "", "",
                       off, end, True))
        return
    otei = _tei12(data[off], data[off + 1])
    result.append(("  原始源TEI", _raw(data, off, off + 2), str(otei),
                   "初始产生心跳检测报文的站点TEI,转发不变更(12bit)", off, off + 2, True))
    mtei = _tei12(data[off + 2], data[off + 3])
    result.append(("  发现站点数最大的站点TEI", _raw(data, off + 2, off + 4), str(mtei),
                   "沿途转发站点中发现周围站点数量最多的站点TEI(12bit)",
                   off + 2, off + 4, True))
    max_cnt = int.from_bytes(data[off + 4:off + 6], 'little')
    result.append(("  最大的发现站点数", _raw(data, off + 4, off + 6), str(max_cnt),
                   "沿途站点中最大的发现站点数量", off + 4, off + 6, True))
    bmp_size = int.from_bytes(data[off + 6:off + 8], 'little')
    result.append(("  位图大小", _raw(data, off + 6, off + 8), f"{bmp_size}字节",
                   "发现站点位图字段大小", off + 6, off + 8, True))
    pos = off + 8
    if pos < end:
        bmp_end = min(pos + bmp_size, end)
        result.append(("  发现站点位图", _raw(data, pos, bmp_end), f"{bmp_end - pos}字节",
                       "位图表示可发现站点TEI,bit=1对应TEI有效", pos, bmp_end, True))
        teis = []
        for bi, bv in enumerate(data[pos:bmp_end]):
            for bit in range(8):
                if (bv >> bit) & 0x01:
                    teis.append(bi * 8 + bit)
        preview = ",".join(str(t) for t in teis[:64])
        if len(teis) > 64:
            preview += f"...(共{len(teis)}个)"
        result.append(("  发现站点TEI列表", f"置位{len(teis)}个",
                       preview if teis else "无置位",
                       "V6表55: byte0 bit1→TEI=1, byte1 bit0→TEI=8",
                       pos, max(bmp_end - 1, pos), True))
        if bmp_end < end:
            result.append(("  剩余数据", _raw(data, bmp_end, end),
                           f"{end - bmp_end}字节", "", bmp_end, end, True))


# ═════════════════════════════════════════════════════════════
#  0x0008 发现列表（V6 表56 + 表57/61/69）/ 单跳载波发现列表
#  无线发现列表（V6 表84 + 表85/87/95, rf=True）
# ═════════════════════════════════════════════════════════════
def _parse_discover_list(data: bytes, off: int, result: List[Tuple], rf: bool = False) -> None:
    """发现列表报文内容解析（不含 MMTYPE 头）

    V6 表56/表84: 站点MAC(6B) + 统计序号(1B) + 信息单元TLV×N
    rf=True 时使用表85 无线站点属性(14B)，否则表57 站点属性(23B)
    """
    end = len(data)
    if end < off + 7:
        result.append(("    报文内容(数据不足)", _raw(data, off, end), "", "",
                       off, end, True))
        return
    result.append(("    站点MAC地址", _raw(data, off, off + 6), "",
                   "发送发现列表报文节点的MAC地址", off, off + 6, True))
    seq = data[off + 6]
    result.append(("    统计序号", f"0x{seq:02X}", str(seq),
                   "每次发送递增1,255后环回为0", off + 6, off + 7, True))
    _parse_info_units(data, off + 7, end, result, rf)


def _looks_like_discover_list(data: bytes, off: int) -> bool:
    """表62格式合理性检查: 站点MAC非全0/全F 且首个信息单元类型∈{0,1,2,3}"""
    end = len(data)
    if end < off + 8:
        return False
    mac = data[off:off + 6]
    if all(x == 0x00 for x in mac) or all(x == 0xFF for x in mac):
        return False
    unit_type = data[off + 7] & 0x7F
    return unit_type in (0, 1, 2, 3)


def _parse_discover_list_mme(data: bytes, off: int, result: List[Tuple]) -> None:
    """0x0008 MME 入口：发现列表报文（V6 表56）

    V6 表39 标注 0x0008 为保留，发现列表标识符为推断值；
    若内容不符合表56格式(可能为厂商自定义/双模扩展消息)，降级为原始显示。
    """
    if not _looks_like_discover_list(data, off):
        result.append(("  报文内容", _raw(data, off, len(data)),
                       f"{len(data) - off}字节",
                       "内容与V6表56发现列表格式不符,可能为厂商自定义/双模扩展消息,原始显示",
                       off, len(data), True))
        return
    result.append(("  发现列表报文内容", "", "MMeDiscoverNodeList",
                   "V6表56", off, len(data), True))
    _parse_discover_list(data, off, result, rf=False)


def _parse_info_units(data: bytes, pos: int, end: int, result: List[Tuple], rf: bool) -> None:
    """信息单元 TLV 循环解析（V6 表56/84 共用）

    单元头: 类型(7bit) + 长度类型(1bit) + 长度(1/2B) + 内容
    类型: 0=站点属性信息 1=站点路由信息 2=邻居节点信道信息非位图版 3=位图版
    载波内容引用表57/59/61/69；无线内容引用表85/86/87/95。
    """
    unit_names = {0: "站点属性信息", 1: "站点路由信息",
                  2: "邻居节点信道信息(非位图版)", 3: "邻居节点信道信息(位图版)"}
    idx = 1
    while pos + 2 <= end:
        b = data[pos]
        utype = b & 0x7F
        ltype = (b >> 7) & 0x01
        uname = unit_names.get(utype, f"保留({utype})")
        if ltype == 0:
            ulen = data[pos + 1]
            hdr = 2
        else:
            if pos + 3 > end:
                result.append((f"    信息单元{idx}长度(截断)", _raw(data, pos, end),
                               f"需要2字节，实际{end - pos}字节",
                               "V6表56/84: 长度类型=1 需2字节长度",
                               pos, max(end - 1, pos), True))
                return
            ulen = data[pos + 1] | (data[pos + 2] << 8)
            hdr = 3
        result.append((f"    信息单元{idx}类型", f"0x{b:02X}", f"{utype} ({uname})",
                       f"长度位宽={'2字节' if ltype else '1字节'}", pos, pos + 1, True))
        result.append((f"    信息单元{idx}长度", _raw(data, pos + 1, pos + hdr),
                       f"{ulen}字节", "信息单元内容长度(不含类型/长度字段)",
                       pos + 1, pos + hdr, True))
        c_start = pos + hdr
        c_end = min(c_start + ulen, end)
        if utype == 0:
            if rf:
                _parse_rf_station_attr(data, c_start, c_end, result)
            else:
                _parse_station_attr(data, c_start, c_end, result)
        elif utype == 1:
            _parse_route_info(data, c_start, c_end, result)
        elif utype == 2 and c_start < c_end:
            _parse_channel_info_nonbitmap(data, c_start, c_end, result, rf)
        elif utype == 3 and c_start < c_end:
            _parse_channel_info_bitmap(data, c_start, c_end, result, rf)
        elif c_start < c_end:
            result.append((f"    信息单元{idx}内容", _raw(data, c_start, c_end),
                           f"{c_end - c_start}字节", "保留类型,原始数据",
                           c_start, c_end, True))
        if c_end <= pos:  # 防止死循环
            break
        pos = c_end
        idx += 1
    if pos < end:
        result.append(("    剩余数据", _raw(data, pos, end), f"{end - pos}字节",
                       "", pos, end, True))


def _parse_station_attr(data: bytes, off: int, end: int, result: List[Tuple]) -> None:
    """站点属性信息（V6 表57, 23字节；BRU SNR 表58）"""
    if end < off + 23:
        result.append(("      站点属性(数据不足23字节)", _raw(data, off, end), "",
                       "", off, end, True))
        return
    tei = _tei12(data[off], data[off + 1])
    ptei = (data[off + 1] >> 4) | (data[off + 2] << 4)
    role = data[off + 3] & 0x0F
    level = (data[off + 3] >> 4) & 0x0F
    result.append(("      TEI", _raw(data, off, off + 2), str(tei),
                   "发送发现列表报文站点的TEI(12bit)", off, off + 2, True))
    result.append(("      代理TEI", _raw(data, off + 1, off + 3), str(ptei),
                   "该站点的代理站点TEI(12bit)", off + 1, off + 3, True))
    result.append(("      角色", f"D[3:0]={role:04b}", ROLE_NAMES.get(role, f"保留({role})"),
                   "", off + 3, off + 4, True))
    result.append(("      层级", f"D[7:4]={level:04b}", str(level),
                   "网络层级", off + 3, off + 4, True))
    result.append(("      CCO MAC地址", _raw(data, off + 4, off + 10), "",
                   "本网络CCO的MAC地址", off + 4, off + 10, True))
    ph = data[off + 10] & 0x3F
    result.append(("      相线", f"0x{data[off + 10]:02X}", f"0x{ph:02X}",
                   "站点评估所属相线(按优先顺序)", off + 10, off + 11, True))
    ph_rsv = (data[off + 10] >> 6) & 0x03
    result.append(("      相线保留", f"D[7:6]={ph_rsv:02b}", "",
                   "V6表57: byte10 bit6-7 保留", off + 10, off + 11, True))
    result.append(("      代理站点信道质量", f"0x{data[off + 11]:02X}", str(data[off + 11]),
                   "原始信噪比数据", off + 11, off + 12, True))
    result.append(("      代理站点通信成功率", f"0x{data[off + 12]:02X}",
                   f"{data[off + 12]}%", "与代理站点上下行通信成功率(百分比)",
                   off + 12, off + 13, True))
    result.append(("      代理站点下行通信成功率", f"0x{data[off + 13]:02X}",
                   f"{data[off + 13]}%", "接收代理站点下行报文成功率",
                   off + 13, off + 14, True))
    remain = int.from_bytes(data[off + 14:off + 16], 'little')
    result.append(("      路由周期到期剩余时间", _raw(data, off + 14, off + 16),
                   f"{remain}秒", "距当前路由周期到期剩余时间", off + 14, off + 16, True))
    result.append(("      最小通信成功率", f"0x{data[off + 16]:02X}",
                   f"{data[off + 16]}%", "到CCO路径中最弱连接的通信成功率",
                   off + 16, off + 17, True))
    result.append(("      发现列表周期", f"0x{data[off + 17]:02X}",
                   f"{data[off + 17]}秒", "发送发现列表报文间隔周期",
                   off + 17, off + 18, True))
    result.append(("      接收率老化周期个数", f"0x{data[off + 18]:02X}",
                   str(data[off + 18]), "", off + 18, off + 19, True))
    # 代理BRU SNR信息(4B, 表64): 8个BRU各4bit, 0=-10dB步进3dB
    bru = data[off + 19:off + 23]
    bru_val = int.from_bytes(bru, 'little')
    result.append(("      代理BRU SNR信息", _hex(bru), _decode_bru_snr32(bru_val),
                   "V6表58: BRU0~BRU7，0无效，1=-10~-7dB…15=32~35dB",
                   off + 19, off + 23, True))


def _parse_rf_station_attr(data: bytes, off: int, end: int, result: List[Tuple]) -> None:
    """无线站点属性信息（V6 表85, 14字节）"""
    if end < off + 14:
        result.append(("      站点属性(数据不足14字节)", _raw(data, off, end), "",
                       "", off, end, True))
        return
    result.append(("      CCO MAC地址", _raw(data, off, off + 6), "",
                   "", off, off + 6, True))
    ptei = _tei12(data[off + 6], data[off + 7])
    role = (data[off + 7] >> 4) & 0x0F
    result.append(("      代理TEI", _raw(data, off + 6, off + 8), str(ptei),
                   "发送无线发现列表站点的代理站点TEI(12bit)", off + 6, off + 8, True))
    result.append(("      角色", f"D[7:4]={role:04b}", ROLE_NAMES.get(role, f"保留({role})"),
                   "", off + 7, off + 8, True))
    level = data[off + 8] & 0x0F
    rf_hops = (data[off + 8] >> 4) & 0x0F
    result.append(("      层级", f"D[3:0]={level:04b}", str(level),
                   "网络层级", off + 8, off + 9, True))
    result.append(("      链路RF跳数", f"D[7:4]={rf_hops:04b}", str(rf_hops),
                   "站点所在路径上无线的跳数", off + 8, off + 9, True))
    result.append(("      代理上行接收率", f"0x{data[off + 9]:02X}", f"{data[off + 9]}%",
                   "接收代理站点上行报文成功率", off + 9, off + 10, True))
    result.append(("      代理下行接收率", f"0x{data[off + 10]:02X}", f"{data[off + 10]}%",
                   "接收代理站点下行报文成功率", off + 10, off + 11, True))
    result.append(("      链路最小接收率", f"0x{data[off + 11]:02X}", f"{data[off + 11]}%",
                   "到CCO路径中最弱连接的通信成功率", off + 11, off + 12, True))
    result.append(("      无线发现列表周期", f"0x{data[off + 12]:02X}",
                   f"{data[off + 12]}秒", "无线发现列表周期长度", off + 12, off + 13, True))
    result.append(("      无线接收率老化周期个数", f"0x{data[off + 13]:02X}",
                   str(data[off + 13]), "单位:无线发现列表周期", off + 13, off + 14, True))


def _parse_route_info(data: bytes, off: int, end: int, result: List[Tuple]) -> None:
    """站点路由信息（V6 表59/表86, 每条目2字节）"""
    pos = off
    idx = 1
    while pos + 2 <= end:
        tei = _tei12(data[pos], data[pos + 1])
        rtype = (data[pos + 1] >> 4) & 0x0F
        rname = ROUTE_TYPES.get(rtype, f"保留({rtype})")
        result.append((f"      下一跳站点TEI[{idx}]", _raw(data, pos, pos + 2), str(tei),
                       f"路由类型: {rname}", pos, pos + 2, True))
        pos += 2
        idx += 1
    if pos < end:
        result.append(("      路由信息(剩余)", _raw(data, pos, end), "", "", pos, end, True))


# ═════════════════════════════════════════════════════════════
#  0x0009 通信成功率上报（V6 表71 + 表72）
# ═════════════════════════════════════════════════════════════
def _parse_success_rate(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    if end < off + 4:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "", "",
                       off, end, True))
        return
    tei = _tei12(data[off], data[off + 1])
    result.append(("  TEI", _raw(data, off, off + 2), str(tei),
                   "代理站点自身的设备标识TEI(12bit)", off, off + 2, True))
    count = int.from_bytes(data[off + 2:off + 4], 'little')
    result.append(("  站点总数", _raw(data, off + 2, off + 4), str(count),
                   "代理站点的子站点个数/STA表项数目", off + 2, off + 4, True))
    # STA条目: V6 表72, 每条4字节
    pos = off + 4
    for i in range(count):
        if pos + 4 > end:
            result.append(("  通信成功率信息(截断)", _raw(data, pos, end), "",
                           f"声明{count}个,仅解析到{i}个", pos, end, True))
            return
        t = _tei12(data[pos], data[pos + 1])
        rsv = (data[pos + 1] >> 4) & 0x0F
        down = data[pos + 2]
        up = data[pos + 3]
        result.append((f"  子站点[{i}] TEI", _raw(data, pos, pos + 2), str(t),
                       f"V6表72: TEI(12bit), 保留={rsv:04b}", pos, pos + 2, True))
        result.append((f"  子站点[{i}] 下行通信成功率", f"0x{down:02X}",
                       f"{down}%", "代理站点到子站点的下行通信成功率",
                       pos + 2, pos + 2, True))
        result.append((f"  子站点[{i}] 上行通信成功率", f"0x{up:02X}",
                       f"{up}%", "子站点到代理站点的上行通信成功率",
                       pos + 3, pos + 3, True))
        pos += 4
    if pos < end:
        result.append(("  剩余数据", _raw(data, pos, end), f"{end - pos}字节",
                       "", pos, end, True))


# ═════════════════════════════════════════════════════════════
#  0x000A 网络冲突上报（V6 表73 + 表74）
# ═════════════════════════════════════════════════════════════
def _parse_network_conflict(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    if end < off + 8:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "", "",
                       off, end, True))
        return
    result.append(("  CCO MAC地址", _raw(data, off, off + 6), "",
                   "与本网络冲突的邻居网络CCO MAC", off, off + 6, True))
    count = data[off + 6]
    result.append(("  邻居网络个数", f"0x{count:02X}", str(count),
                   "周边可见邻居网络个数", off + 6, off + 7, True))
    width = data[off + 7]
    result.append(("  网络号字节宽度", f"0x{width:02X}", str(width),
                   "单位:字节,本协议默认为2（V6表73）", off + 7, off + 8, True))
    pos = off + 8
    if count > 0 and width == 0:
        result.append(("  邻居网络条目(无效宽度)", _raw(data, pos, end), "",
                       "网络号字节宽度=0,无法按条目解析", pos, end, True))
        return
    for i in range(count):
        if pos + width > end:
            result.append(("  邻居网络条目(截断)", _raw(data, pos, end), "",
                           "", pos, end, True))
            return
        nid = int.from_bytes(data[pos:pos + width], 'little')
        result.append((f"  邻居网络[{i}]", _raw(data, pos, pos + width), f"0x{nid:X}",
                       "", pos, pos + width, True))
        pos += width
    if pos < end:
        result.append(("  剩余数据", _raw(data, pos, end), f"{end - pos}字节",
                       "", pos, end, True))


# ═════════════════════════════════════════════════════════════
#  0x000B 过零NTB采集指示（V6 表75, 8字节）
# ═════════════════════════════════════════════════════════════
def _parse_zc_collect(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    if end < off + 8:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "", "",
                       off, end, True))
        return
    tei = _tei12(data[off], data[off + 1])
    result.append(("  TEI", _raw(data, off, off + 2), str(tei),
                   "需进行过零NTB采集的站点TEI(12bit,单站点采集时有效)", off, off + 2, True))
    site = data[off + 2]
    site_names = {0: "指定单站点采集", 1: "指定全网站点采集"}
    result.append(("  采集站点", f"0x{site:02X}", site_names.get(site, f"保留({site})"),
                   "", off + 2, off + 3, True))
    period = data[off + 3]
    period_names = {0: "二分之一电力线周期", 1: "一个电力线周期"}
    result.append(("  采集周期", f"0x{period:02X}", period_names.get(period, f"保留({period})"),
                   "电力线周期20毫秒", off + 3, off + 4, True))
    cnt = data[off + 4]
    result.append(("  采集数量", f"0x{cnt:02X}", str(cnt),
                   "连续采集过零点NTB的数量", off + 4, off + 5, True))
    result.append(("  保留", _raw(data, off + 5, off + 8), "", "", off + 5, off + 8, True))


# ═════════════════════════════════════════════════════════════
#  0x000C 过零NTB上报（V6 表78 + 表79差值）
# ═════════════════════════════════════════════════════════════
def _read_packed_12bit(buf: bytes, index: int) -> int:
    """读取第 index 个 12bit 差值（LSB-first 紧凑比特流, V6 表79）"""
    bitpos = index * 12
    val = 0
    for k in range(12):
        bp = bitpos + k
        if (bp // 8) >= len(buf):
            break
        if (buf[bp // 8] >> (bp % 8)) & 1:
            val |= 1 << k
    return val


def _parse_zc_report(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    if end < off + 10:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "", "",
                       off, end, True))
        return
    tei = _tei12(data[off], data[off + 1])
    result.append(("  TEI", _raw(data, off, off + 2), str(tei),
                   "告知过零NTB信息的站点TEI(12bit)", off, off + 2, True))
    total = data[off + 2]
    result.append(("  告知总数量", f"0x{total:02X}", str(total),
                   "站点告知的过零NTB数量", off + 2, off + 3, True))
    counts = [data[off + 3], data[off + 4], data[off + 5]]
    for i, c in enumerate(counts):
        result.append((f"  相线{i + 1}差值告知数量", f"0x{c:02X}", str(c),
                       "", off + 3 + i, off + 4 + i, True))
    ntb = int.from_bytes(data[off + 6:off + 10], 'little')
    result.append(("  基准NTB", _raw(data, off + 6, off + 10), f"0x{ntb:08X}",
                   "第一个过零点NTB值(原始32bit右移8bit后的高24bit)",
                   off + 6, off + 10, True))
    # 各相线差值: V6 表79, 每差值12bit紧凑打包
    pos = off + 10
    for i, c in enumerate(counts):
        blen = (c * 12 + 7) // 8
        if pos + blen > end:
            if pos < end:
                result.append((f"  相线{i + 1}过零NTB差值(截断)", _raw(data, pos, end),
                               "", f"声明{c}个差值", pos, end, True))
            return
        buf = data[pos:pos + blen]
        diffs = [_read_packed_12bit(buf, j) for j in range(c)]
        result.append((f"  相线{i + 1}过零NTB差值", _hex(buf),
                       " ".join(str(d) for d in diffs),
                       f"{c}个差值(12bit/个)", pos, pos + blen, True))
        pos += blen
    if pos < end:
        result.append(("  剩余数据", _raw(data, pos, end), f"{end - pos}字节",
                       "", pos, end, True))


# ═════════════════════════════════════════════════════════════
#  0x004F 网络诊断报文（V6 表80 + 表81）
# ═════════════════════════════════════════════════════════════
def _parse_diagnose(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    if end < off + 2:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "", "",
                       off, end, True))
        return
    vid = data[off] | (data[off + 1] << 8)
    vname = VENDOR_IDS.get(vid, f"待扩展(0x{vid:04X})")
    result.append(("  芯片厂商ID", _raw(data, off, off + 2), f"0x{vid:04X} ({vname})",
                   "各厂商非标准自定义报文", off, off + 2, True))
    if off + 2 < end:
        result.append(("  厂家自定义", _raw(data, off + 2, end), f"{end - off - 2}字节",
                       "厂商自定义内容,格式不做统一要求", off + 2, end, True))


# ═════════════════════════════════════════════════════════════
#  0x0080 无线信道冲突上报（V6 表82 + 表83）
# ═════════════════════════════════════════════════════════════
def _parse_rf_channel_conflict(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    # V6 表82: CCO MAC(6B) + 邻居网络个数(1B) = 7 字节
    if end < off + 7:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "",
                       f"需至少7字节(CCO MAC 6B+个数 1B), 实际{end - off}字节",
                       off, end, True))
        return
    result.append(("  CCO MAC地址", _raw(data, off, off + 6), "",
                   "与本网络发生冲突的邻居网络CCO MAC", off, off + 6, True))
    # V6 表82: CCO MAC(6B) + 邻居网络个数(1B) + 条目(表83)
    count = data[off + 6]
    result.append(("  邻居网络个数", f"0x{count:02X}", str(count),
                   "周边可见邻居网络个数", off + 6, off + 7, True))
    # V6 表83 邻居网络条目: 交错布局（每条=无线信道号1B + 无线Option模式1B）
    pos = off + 7
    for i in range(count):
        if pos + 2 > end:
            result.append((f"  邻居网络[{i}](数据不足)", _raw(data, pos, end), "",
                           "V6表83 每条需2字节(信道号+Option)", pos, end, True))
            return
        channel = data[pos]
        opt = data[pos + 1]
        result.append((f"  邻居网络[{i}]",
                       f"信道号=0x{channel:02X} option=0x{opt:02X}",
                       f"信道号={channel} option=0x{opt:02X}",
                       "V6表83: 无线信道号+Option模式交错排列",
                       pos, pos + 2, True))
        pos += 2
    if pos < end:
        result.append(("  剩余数据", _raw(data, pos, end), f"{end - pos}字节",
                       "", pos, end, True))


# ═════════════════════════════════════════════════════════════
#  0x0011 信道评估请求（V6 表97，4字节）
#    byte0 0-7 源TEI低8位 / byte1 0-3 源TEI高4位
#    byte1 4-7 目的TEI低4位 / byte2 0-7 目的TEI高8位
#    byte3 0-1 子载波分组大小  2-4 训练序列频段标识  5-7 保留
# ═════════════════════════════════════════════════════════════
_SUBGROUP_NAMES = {0: "4个子载波一组", 1: "6个子载波一组",
                   2: "8个子载波一组", 3: "12个子载波一组"}


def _parse_channel_assess_req(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    if end < off + 4:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "",
                       f"表97 信道评估请求需4字节, 实际{end - off}字节",
                       off, end, True))
        return
    b0, b1, b2, b3 = data[off:off + 4]
    src = b0 | ((b1 & 0x0F) << 8)
    dst = ((b1 >> 4) & 0x0F) | (b2 << 4)
    result.append(("  源TEI", f"0x{src:03X}", str(src), "报文发送节点TEI(12bit)",
                   off, off + 2, True))
    result.append(("  目的TEI", f"0x{dst:03X}", str(dst), "报文目的节点TEI(12bit)",
                   off + 1, off + 3, True))
    grp = b3 & 0x03
    result.append(("  子载波分组大小", f"{grp}", _SUBGROUP_NAMES[grp],
                   "V6表97: byte3 bit0-1(0:4 1:6 2:8 3:12)", off + 3, off + 4, True))
    band = (b3 >> 2) & 0x07
    result.append(("  训练序列频段标识", f"{band}", BAND_NAMES.get(band, str(band)),
                   "V6表97: byte3 bit2-4(3bit)", off + 3, off + 4, True))
    rsv = (b3 >> 5) & 0x07
    result.append(("  保留", f"{rsv:03b}", "", "V6表97: byte3 bit5-7", off + 3, off + 4, True))


# ═════════════════════════════════════════════════════════════
#  0x0012 信道评估拒绝（V6 表98，4字节）
# ═════════════════════════════════════════════════════════════
_ASSESS_REJECT_REASONS = {0x0: "未定义", 0x1: "节点正在评估", 0x2: "评估节点已满"}


def _parse_channel_assess_reject(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    if end < off + 4:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "",
                       f"表98 信道评估拒绝需4字节, 实际{end - off}字节",
                       off, end, True))
        return
    b0, b1, b2, b3 = data[off:off + 4]
    src = b0 | ((b1 & 0x0F) << 8)
    dst = ((b1 >> 4) & 0x0F) | (b2 << 4)
    result.append(("  源TEI", f"0x{src:03X}", str(src), "报文发送节点TEI(12bit)",
                   off, off + 2, True))
    result.append(("  目的TEI", f"0x{dst:03X}", str(dst), "报文目的节点TEI(12bit)",
                   off + 1, off + 3, True))
    result.append(("  拒绝原因", f"0x{b3:02X}",
                   _ASSESS_REJECT_REASONS.get(b3, f"保留(0x{b3:02X})"),
                   "V6表98: 0未定义 1节点正在评估 2评估节点已满", off + 3, off + 4, True))


# ═════════════════════════════════════════════════════════════
#  0x0015 信道评估参数更新（V6 表99 + 表100/表101）
#    byte0 bit0 BRU SNR有效标志 / bit1-7 SAT配置长度
#    BRU SNR信息表: 有效标志=1 时 4 字节(8×4bit BRU0-7 SNR)
#    其后: bit0 SAT ID / bit1 SAT模式(0子载波选择表 1比特加载表)
#          bit2-3 单子载波组大小 / bit4-6 保留 / bit7+下一字节0-3 载荷调制参数(5bit)
#          下一字节 bit4-7 载荷增益
#    其后: SAT 表(按 SAT模式): 表100 子载波选择表 / 表101 比特加载表
# ═════════════════════════════════════════════════════════════
_BITLOAD_MOD = {0: "不使用", 1: "BPSK", 2: "QPSK", 3: "16QAM"}


def _parse_sat_select_table(tbl: bytes, base: int, result: List[Tuple]) -> None:
    """表100 子载波选择表: 1字节头(4bit个数+4bit保留) + (N+1)字节子载波段

    每段 1 字节的 8 个 bit 分别对应 8 个子载波组（1=使用/0=不使用），
    组编号 = 段号 × 8 + bit 号（最多 16 段 / 128 组）。
    """
    if not tbl:
        return
    head = tbl[0]
    cnt = head & 0x0F
    rsv = (head >> 4) & 0x0F
    seg_cnt = cnt + 1
    result.append(("  SAT子载波选择表", _hex(tbl[:min(len(tbl), 18)]),
                   f"子载波段个数={seg_cnt} 保留=0x{rsv:X}",
                   "V6表100: 头4bit个数(N+1段)+4bit保留, 每段1字节按bit表示子载波组",
                   base, base + len(tbl), True))
    result.append(("    子载波段个数", f"{seg_cnt}", f"{seg_cnt}段",
                   f"(N+1)个连续子载波段,最多16段; 保留=0x{rsv:X}",
                   base, base + 1, True))
    avail = len(tbl) - 1
    if avail < seg_cnt:
        result.append(("    SAT子载波选择表(数据不足)", _raw(tbl, 1, len(tbl)), "",
                       f"表头声明{seg_cnt}段, 实际仅{max(avail, 0)}段",
                       base + 1, base + len(tbl), True))
    for seg in range(min(seg_cnt, max(avail, 0))):
        b = tbl[1 + seg]
        used = [str(seg * 8 + i) for i in range(8) if (b >> i) & 0x01]
        result.append((
            f"    子载波段{seg}", f"0x{b:02X} ({b:08b})",
            f"使用子载波组: {','.join(used)}" if used else "全部不使用",
            "每bit对应1个子载波组: 0=不使用 1=使用",
            base + 1 + seg, base + 2 + seg, True,
        ))


def _parse_sat_bitload_table(tbl: bytes, base: int, result: List[Tuple]) -> None:
    """表101 比特加载表: 1字节头(5bit个数+3bit保留) + (N+1)字节子载波段(每2bit调制)

    每段 1 字节 = 4 组 × 2bit：0=不使用 1=BPSK 2=QPSK 3=16QAM（最多 32 段）。
    """
    if not tbl:
        return
    head = tbl[0]
    cnt = head & 0x1F
    rsv = (head >> 5) & 0x07
    seg_cnt = cnt + 1
    result.append(("  SAT比特加载表", _hex(tbl[:min(len(tbl), 18)]),
                   f"子载波段个数={seg_cnt} 保留=0x{rsv:X}",
                   "V6表101: 头5bit个数(N+1段)+3bit保留, 每段每2bit=0不使用/1BPSK/2QPSK/3 16QAM",
                   base, base + len(tbl), True))
    result.append(("    子载波段个数", f"{seg_cnt}", f"{seg_cnt}段",
                   f"(N+1)个连续子载波段,最多32段; 保留=0x{rsv:X}",
                   base, base + 1, True))
    avail = len(tbl) - 1
    if avail < seg_cnt:
        result.append(("    SAT比特加载表(数据不足)", _raw(tbl, 1, len(tbl)), "",
                       f"表头声明{seg_cnt}段, 实际仅{max(avail, 0)}段",
                       base + 1, base + len(tbl), True))
    for seg in range(min(seg_cnt, max(avail, 0))):
        b = tbl[1 + seg]
        mods = [_BITLOAD_MOD[(b >> s) & 0x03] for s in (0, 2, 4, 6)]
        result.append((
            f"    子载波段{seg}", f"0x{b:02X}", " | ".join(mods),
            "每2bit对应一个子载波组: 0=不使用 1=BPSK 2=QPSK 3=16QAM",
            base + 1 + seg, base + 2 + seg, True,
        ))


def _parse_channel_assess_param_update(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    if end < off + 2:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "",
                       f"表99 信道评估参数更新至少需2字节, 实际{end - off}字节",
                       off, end, True))
        return
    b0 = data[off]
    snr_valid = b0 & 0x01
    sat_len = (b0 >> 1) & 0x7F
    result.append(("  BRU SNR有效标志", f"{snr_valid}", "有效" if snr_valid else "无效",
                   "V6表99: byte0 bit0", off, off + 1, True))
    result.append(("  SAT配置长度", f"{sat_len}", str(sat_len),
                   "V6表99: byte0 bit1-7(SAT配置信息长度, 0=不含SAT配置)", off, off + 1, True))
    pos = off + 1
    if snr_valid:
        if pos + 4 <= end:
            snrs = [(data[pos + (i // 2)] >> (4 * (i % 2))) & 0x0F for i in range(8)]
            result.append(("  BRU SNR信息表", _raw(data, pos, pos + 4),
                           " ".join(f"BRU{i}={v}" for i, v in enumerate(snrs)),
                           "V6表99/表58: 8×4bit BRU0-7 SNR(0无效 1:-10~-7dB … 15:32~35dB)",
                           pos, pos + 4, True))
        pos += 4
    if pos + 2 > end:
        result.append(("  报文内容(截断)", _raw(data, pos, end), "",
                       "缺少 SAT ID/载荷增益 字段", pos, end, True))
        return
    c0, c1 = data[pos], data[pos + 1]
    sat_id = c0 & 0x01
    sat_mode = (c0 >> 1) & 0x01
    grp = (c0 >> 2) & 0x03
    mod_param = ((c0 >> 7) & 0x01) | ((c1 & 0x0F) << 1)
    gain = (c1 >> 4) & 0x0F
    result.append(("  SAT ID", f"{sat_id}", str(sat_id), "V6表99: 当前配置表ID(1bit)",
                   pos, pos + 1, True))
    result.append(("  SAT模式标识", f"{sat_mode}",
                   "比特加载表" if sat_mode else "子载波选择表(动态功率加载)",
                   "V6表99: 0子载波选择表 1比特加载表", pos, pos + 1, True))
    result.append(("  单子载波组大小", f"{grp}", _SUBGROUP_NAMES[grp],
                   "V6表99: 每组子载波个数", pos, pos + 1, True))
    rsv = (c0 >> 4) & 0x07
    result.append(("  保留", f"{rsv:03b}", "", "V6表99: byte1 bit4-6", pos, pos + 1, True))
    result.append(("  载荷调制参数", f"{mod_param}", str(mod_param),
                   "V6表99: 5bit(byte1 bit7+byte2 bit0-3); 子载波选择表=TMI, 比特加载表=0x0",
                   pos, pos + 2, True))
    result.append(("  载荷增益", f"{gain}",
                   f"{1.0 + gain * 0.0625:.4f}" if gain <= 7 else "保留",
                   "V6表99: 4bit(byte2 bit4-7) 推荐载荷增益", pos + 1, pos + 2, True))
    pos += 2
    # SAT 表（存在时按 SAT配置长度 截取）
    if sat_len > 0 and pos < end:
        tbl_end = min(end, pos + sat_len)
        tbl = data[pos:tbl_end]
        if sat_mode:
            _parse_sat_bitload_table(tbl, pos, result)
        else:
            _parse_sat_select_table(tbl, pos, result)
        pos = tbl_end
    if pos < end:
        result.append(("  剩余数据", _raw(data, pos, end), f"{end - pos}字节",
                       "", pos, end, True))


# ═════════════════════════════════════════════════════════════
#  0x0013 分组请求（V6 表102 + 表103）
#    保留(8B) + 邻居个数(1B) + 邻居列表信息(N×3B)
#    每条: TEI(12bit) + 类型(1bit: 0组成员/1候选组代理) + 保留(3bit)
#          + 载波信道质量(4bit) + 无线信道质量(4bit)
# ═════════════════════════════════════════════════════════════
def _parse_group_req(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    if end < off + 9:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "",
                       f"V6表102 分组请求至少需9字节(保留8B+邻居个数1B), 实际{end - off}字节",
                       off, end, True))
        return
    result.append(("  保留", _raw(data, off, off + 8), "8字节",
                   "V6表102 byte0-7 保留(64bit)", off, off + 8, True))
    n = data[off + 8]
    result.append(("  邻居个数", f"0x{n:02X}", str(n),
                   "V6表102 byte8: 周边可选为一组的邻居个数(包含自己)",
                   off + 8, off + 9, True))
    pos = off + 9
    for i in range(n):
        if pos + 3 > end:
            result.append((f"  邻居[{i}](数据不足)", _raw(data, pos, end), "",
                           f"V6表103 每条3字节, 实际剩余{end - pos}字节",
                           pos, end, True))
            return
        b0, b1, b2 = data[pos:pos + 3]
        tei = b0 | ((b1 & 0x0F) << 8)
        ntype = (b1 >> 4) & 0x01
        rsv = (b1 >> 5) & 0x07
        carrier_q = b2 & 0x0F
        rf_q = (b2 >> 4) & 0x0F
        type_name = "候选组代理" if ntype else "组成员"
        result.append((
            f"  邻居[{i}]", _raw(data, pos, pos + 3),
            f"TEI={tei} 类型={type_name} 载波质量={carrier_q} 无线质量={rf_q}",
            f"V6表103: 类型{'候选组代理' if ntype else '组成员'}, 保留={rsv:03b}",
            pos, pos + 3, True,
        ))
        pos += 3
    if pos < end:
        result.append(("  剩余数据", _raw(data, pos, end), f"{end - pos}字节",
                       "", pos, end, True))


# ═════════════════════════════════════════════════════════════
#  0x0014 分组确认（V6 表104 + 表105）
#    组代理TEI(3B=24bit小端) + 保留(5B=40bit) + 组员个数(1B) + 组员信息(N×2B)
#    每条: TEI(12bit) + 保留(4bit)
# ═════════════════════════════════════════════════════════════
def _parse_group_cnf(data: bytes, off: int, result: List[Tuple]) -> None:
    end = len(data)
    if end < off + 9:
        result.append(("  报文内容(数据不足)", _raw(data, off, end), "",
                       f"V6表104 分组确认至少需9字节(组代理TEI 3B+保留5B+组员个数1B), "
                       f"实际{end - off}字节", off, end, True))
        return
    proxy_tei = data[off] | (data[off + 1] << 8) | (data[off + 2] << 16)
    result.append(("  组代理TEI", _raw(data, off, off + 3), str(proxy_tei),
                   "V6表104 byte0-2: CCO选定的组代理TEI(24bit小端)",
                   off, off + 3, True))
    result.append(("  保留", _raw(data, off + 3, off + 8), "5字节",
                   "V6表104 byte3-7 保留(40bit)", off + 3, off + 8, True))
    n = data[off + 8]
    result.append(("  组员个数", f"0x{n:02X}", str(n),
                   "V6表104 byte8: CCO为该站点选定组成员的个数",
                   off + 8, off + 9, True))
    pos = off + 9
    for i in range(n):
        if pos + 2 > end:
            result.append((f"  组员[{i}](数据不足)", _raw(data, pos, end), "",
                           f"V6表105 每条2字节, 实际剩余{end - pos}字节",
                           pos, end, True))
            return
        b0, b1 = data[pos:pos + 2]
        tei = b0 | ((b1 & 0x0F) << 8)
        rsv = (b1 >> 4) & 0x0F
        result.append((
            f"  组员[{i}]", _raw(data, pos, pos + 2), f"TEI={tei}",
            f"V6表105: 组员TEI(12bit), 保留={rsv:04b}", pos, pos + 2, True,
        ))
        pos += 2
    if pos < end:
        result.append(("  剩余数据", _raw(data, pos, end), f"{end - pos}字节",
                       "", pos, end, True))


# ── MMTYPE → 报文内容解析器 映射 ─────────────────────────────
_MME_CONTENT_PARSERS = {
    0x0000: _parse_assoc_req,
    0x0001: _parse_assoc_cnf,
    0x0002: _parse_assoc_gather,
    0x0003: _parse_change_proxy_req,
    0x0004: _parse_change_proxy_cnf,
    0x0005: _parse_change_proxy_bitmap_cnf,
    0x0006: _parse_leave_ind,
    0x0007: _parse_heartbeat,
    0x0008: _parse_discover_list_mme,
    0x0009: _parse_success_rate,
    0x000A: _parse_network_conflict,
    0x000B: _parse_zc_collect,
    0x000C: _parse_zc_report,
    0x0011: _parse_channel_assess_req,
    0x0012: _parse_channel_assess_reject,
    0x0013: _parse_group_req,
    0x0014: _parse_group_cnf,
    0x0015: _parse_channel_assess_param_update,
    0x004F: _parse_diagnose,
    0x0080: _parse_rf_channel_conflict,
}
