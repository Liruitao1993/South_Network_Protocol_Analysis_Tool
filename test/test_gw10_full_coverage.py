# -*- coding: utf-8 -*-
"""协议10（国网新一代双模）文档定义全量覆盖测试。

覆盖口径（用户确认 A）：以 4-2 V6、4-3、1.2 检测扩展命令的全部线格式表
为对象，形成「规范表 → 代码 → 测试」三方对照；不把 coverage.py 行/分支
覆盖率作为硬门禁。

测试分组：
  1. 矩阵与注册表一致性
  2. FC / eFC / HRF 可变区域
  3. 信标载荷（表20~表37）
  4. MME 20 个类型与 SAT / 分组报文
  5. 应用层 28 个业务 ID + 方向/端口/安全机制
  6. 1.2 检测扩展命令（模式1~15、模式15子模式1~9、模式13安全模式）
  7. 解析级别与入口判据（含 HDC 1.0 兼容分支）
"""

import _path_setup  # noqa: E402,F401

import io
import sys
import zlib
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

import gw_new_gen_parser as gwp  # noqa: E402
import gw_new_gen_mme_parser as gwm  # noqa: E402
import gw_new_gen_cmd_payloads as gwc  # noqa: E402
import gw_new_gen_beacon_parser as gwb  # noqa: E402

passed = 0
failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failed += 1
        print(f"  [FAIL] {name} {detail}")


def section(title):
    print(f"\n=== {title} ===")


def has_field(table, name_sub, value_sub=None):
    for row in table:
        if name_sub in str(row[0]):
            if value_sub is None:
                return True
            text = " ".join(str(x) for x in row[:4])
            if value_sub in text:
                return True
    return False


def field_values(table, name):
    return [str(row[2]) for row in table if str(row[0]).strip() == name]


def table_text(table):
    return " | ".join(" ".join(str(x) for x in row[:4]) for row in table)


def no_throw(fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
        return True, ""
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


# ── 通用构造工具 ────────────────────────────────────────────────

def hdr_bytes(hdr_len, extra_high_nibble=0, base_ver=1):
    """按 4-3 业务头的 6bit 报文头长度编码生成 (byte0, byte1)。"""
    b0 = (base_ver & 0x3F) | ((hdr_len & 0x03) << 6)
    b1 = ((hdr_len >> 2) & 0x0F) | ((extra_high_nibble & 0x0F) << 4)
    return b0, b1


def app_frame(msg_id, payload=b"", port=0x11, ctrl=0x00):
    return bytes([port, msg_id & 0xFF, (msg_id >> 8) & 0xFF, ctrl]) + payload


def make_fc(dt, vf9, version=1, nid=0x0001, valid_fccs=True):
    """构造 16B FC；vf9 为字节4..12（byte12 只取低4位）。"""
    b = bytearray(16)
    b[0] = (dt & 0x07) | (0 << 3)
    b[1] = nid & 0xFF
    b[2] = (nid >> 8) & 0xFF
    b[3] = 0
    assert len(vf9) == 9
    b[4:13] = vf9
    b[12] = ((version & 0x0F) << 4) | (vf9[8] & 0x0F)
    fccs = gwp._crc24_mpdu(bytes(b[:13]))
    if not valid_fccs:
        fccs ^= 0xFFFFFF
    b[13:16] = fccs.to_bytes(3, "little")
    return bytes(b)


def make_std_mac(msdu_type, msdu_len, src=0x111, dst=0x222,
                 send_type=0, agg=0, frame_seq=0x123, link=0x22,
                 mac_addr_flag=0, fixed=16, net_seq=7):
    m = bytearray(fixed)
    m[0] = (src & 0x0F) << 4
    m[1] = (src >> 4) & 0xFF
    m[2] = dst & 0xFF
    m[3] = ((dst >> 4) & 0x0F) | ((send_type & 0x0F) << 4)
    m[4] = (agg & 0x01) << 5
    m[5] = 0x01
    m[6] = 0x00
    m[7] = msdu_type
    m[8] = msdu_len & 0xFF
    m[9] = (msdu_len >> 8) & 0x07
    m[10] = 3 | (2 << 4)
    m[11] = ((mac_addr_flag & 0x01) << 3) | ((frame_seq & 0x0F) << 4)
    m[12] = (frame_seq >> 4) & 0xFF
    m[13] = net_seq
    if fixed == 16:
        m[14] = 0
        m[15] = link
    else:
        m[14] = link
    extra = (b"\xAA" * 6 + b"\xBB" * 6) if mac_addr_flag else b""
    return bytes(m) + extra


def time_sync_payload():
    b0, b1 = hdr_bytes(8)
    return bytes([b0, b1, 0x60, 0x00]) + bytes([0x30, 0x12, 0x06, 0x27, 0x01, 0x26])


def make_full_frame(version=1, channel="plc"):
    vf = bytearray(9)
    vf[0] = 0x11
    vf[1] = 0x01 | (0x2 << 4)
    vf[2] = 0x22
    # dt=1 ftype=0 -> 表7；channel=hrf 时 b7=0 走表18
    fc = make_fc(1, bytes(vf), version=version)
    payload = app_frame(0x0004, time_sync_payload())
    if channel == "hrf":
        # 表18：源TEI/目的TEI 同表7 布局；b7 保留=0；b8..b12 按 HRF 填
        hrf_vf = bytearray(9)
        hrf_vf[0] = 0x11
        hrf_vf[1] = 0x01 | (0x2 << 4)
        hrf_vf[2] = 0x22
        hrf_vf[3] = 0x00
        hrf_vf[4] = 0x10
        hrf_vf[5] = 0x00
        hrf_vf[6] = 0x00
        hrf_vf[7] = 0x00
        hrf_vf[8] = 0x00
        fc = make_fc(1, bytes(hrf_vf), version=version)
    mac = make_std_mac(48, len(payload), src=0x111, dst=0x222)
    pbh = bytes([0x80])
    icv = (zlib.crc32(payload) & 0xFFFFFFFF).to_bytes(4, "little")
    body = pbh + mac + payload + icv
    pbcs = gwp._crc24_mpdu(body).to_bytes(3, "little")
    return fc + body + pbcs


# ══════════════════════════════════════════════════════════════
# 1. 矩阵与注册表一致性
# ══════════════════════════════════════════════════════════════

def test_matrix_and_registries():
    section("1. 矩阵与注册表一致性")

    matrix_path = Path(
        ".trellis/tasks/12-22-gw10-full-parse-coverage/research/doc-code-test-matrix.md")
    check("矩阵文件存在", matrix_path.exists(), str(matrix_path))
    text = matrix_path.read_text(encoding="utf-8") if matrix_path.exists() else ""
    check("矩阵无『需补齐』遗留", "需补齐" not in text)

    idx42 = text.find("## 4-2 V6")
    idx43 = text.find("## 4-3 应用层")
    idx12 = text.find("## 1.2 检测扩展命令")
    check("矩阵三段章节均存在", idx42 >= 0 and idx43 > idx42 and idx12 > idx43,
          f"idx42={idx42} idx43={idx43} idx12={idx12}")
    sec42 = text[idx42:idx43] if idx42 >= 0 and idx43 > idx42 else ""
    sec43 = text[idx43:idx12] if idx43 >= 0 and idx12 > idx43 else ""
    sec12 = text[idx12:] if idx12 >= 0 else ""

    missing42 = [n for n in range(1, 151) if f"| 表{n} |" not in sec42]
    check("4-2 矩阵覆盖表1~表150", not missing42, f"缺失={missing42}")
    missing43 = [n for n in range(1, 57) if f"| 表{n} |" not in sec43]
    check("4-3 矩阵覆盖表1~表56", not missing43, f"缺失={missing43}")
    missing12 = [n for n in range(2, 6) if f"| 表{n} |" not in sec12]
    check("1.2 矩阵覆盖表2~表5", not missing12, f"缺失={missing12}")

    expected_ids = {
        0x0001, 0x0002, 0x0003, 0x0004, 0x0005, 0x0006, 0x0008,
        0x0011, 0x0012, 0x0013, 0x0020, 0x0030, 0x0031, 0x0032,
        0x0033, 0x0034, 0x0035, 0x0036, 0x0040, 0x0041, 0x00A0,
        0x00A1, 0x00A2, 0x00A3, 0x00A4, 0x00E2, 0x00E3, 0x00E5,
    }
    check("MSG_IDS 恰为 28 个业务 ID",
          set(gwp.GWNewGenParser.MSG_IDS) == expected_ids,
          f"diff={set(gwp.GWNewGenParser.MSG_IDS) ^ expected_ids}")
    check("_COMMAND_PARSERS 与 MSG_IDS 一一对应",
          set(gwc._COMMAND_PARSERS) == set(gwp.GWNewGenParser.MSG_IDS),
          f"diff={set(gwc._COMMAND_PARSERS) ^ set(gwp.GWNewGenParser.MSG_IDS)}")
    check("28 个分派项均可调用",
          all(callable(fn) for fn in gwc._COMMAND_PARSERS.values()))

    expected_mme = {
        0x0000, 0x0001, 0x0002, 0x0003, 0x0004, 0x0005, 0x0006, 0x0007,
        0x0008, 0x0009, 0x000A, 0x000B, 0x000C, 0x0011, 0x0012, 0x0013,
        0x0014, 0x0015, 0x004F, 0x0080,
    }
    check("MMETYPE_NAMES 恰为 20 个类型",
          set(gwm.MMETYPE_NAMES) == expected_mme,
          f"diff={set(gwm.MMETYPE_NAMES) ^ expected_mme}")
    check("_MME_CONTENT_PARSERS 与 MMETYPE_NAMES 一一对应",
          set(gwm._MME_CONTENT_PARSERS) == set(gwm.MMETYPE_NAMES),
          f"diff={set(gwm._MME_CONTENT_PARSERS) ^ set(gwm.MMETYPE_NAMES)}")
    check("20 个 MME 内容解析器均可调用",
          all(callable(fn) for fn in gwm._MME_CONTENT_PARSERS.values()))

    check("端口恰为 0x11/0x12/0x1A",
          set(gwp.GWNewGenParser.PORT_NAMES) == {0x11, 0x12, 0x1A})
    check("安全机制覆盖 0~3", set(gwp.SECURITY_MODES) == {0, 1, 2, 3})
    check("MSG_ID_NO_FORMAT_DEFINED 为空集",
          gwp.MSG_ID_NO_FORMAT_DEFINED == frozenset())
    check("APP_MSDU_TYPES={48,128}", gwp.APP_MSDU_TYPES == frozenset({48, 128}))
    check("IPV4_MSDU_TYPES={49,129}", gwp.IPV4_MSDU_TYPES == frozenset({49, 129}))

    check("检测扩展模式 = 1~13 + 15",
          set(gwc._EXT_TEST_MODES) == set(range(1, 14)) | {15},
          repr(sorted(gwc._EXT_TEST_MODES)))
    check("模式15 子模式 = 1~9", set(gwc._EXT_NEWGEN_MODES) == set(range(1, 10)))
    check("安全测试模式 = 1~12", set(gwc._EXT_SEC_MODES) == set(range(1, 13)))
    check("信标条目名覆盖表23 全部定义类型",
          set(gwb._BEACON_ENTRY_NAMES) >= {0x00, 0x01, 0x02, 0x04, 0x05,
                                           0x06, 0x07, 0xC0, 0xC1, 0xC2})


# ══════════════════════════════════════════════════════════════
# 2. FC / eFC / HRF 可变区域
# ══════════════════════════════════════════════════════════════

def test_fc_efc_hrf():
    section("2. FC / eFC / HRF 可变区域")
    parser = gwp.GWNewGenParser()

    # 表5 信标帧
    vf = bytearray(9)
    vf[0:4] = (0x11223344).to_bytes(4, "little")
    vf[4] = 0x45
    vf[5] = 0x03 | (7 << 4)
    vf[6] = 0xAB
    vf[7] = 0x01 | (2 << 1) | (1 << 3)
    vf[8] = 0x00
    fc = make_fc(0, bytes(vf))
    r = parser.parse_to_table(fc, parse_level="fc_only")
    check("表5 信标时间戳", has_field(r, "信标时间戳", "0x11223344"))
    check("表5 源TEI", has_field(r, "源TEI", "837"))
    check("表5 载荷传输模式(TMI)", has_field(r, "载荷传输模式", "7"))
    check("表5 载荷符号数", has_field(r, "载荷符号数", "427"))
    check("表5 相线", has_field(r, "相线", "B相线"))
    check("表5 FC符号数=长FC", has_field(r, "FC符号数", "长FC"))

    # 表7 数据帧
    vf = bytearray(9)
    vf[0] = 0x23
    vf[1] = 0x01 | (0x6 << 4)
    vf[2] = 0x45
    vf[3] = 0x00 | (1 << 3) | (3 << 5)       # ftype=0, TF位置=1, TF符号数=3
    vf[4] = 0x34
    vf[5] = 0x02 | (2 << 4)                  # FL高4=2, FC符号数=2(短FC)
    vf[6] = 0x80 | (1 << 2) | 2              # enc=1, param=1(PB136), mode=2
    vf[7] = 1 | (1 << 2) | (1 << 3) | (4 << 4) | (1 << 7)
    vf[8] = 5
    r = parser.parse_to_table(make_fc(1, bytes(vf)), parse_level="fc_only")
    check("表7 源TEI", has_field(r, "源TEI", "291"))
    check("表7 目的TEI", has_field(r, "目的TEI", "1110"))
    check("表7 帧类型=数据帧", has_field(r, "帧类型", "数据帧"))
    check("表7 TF符号位置", has_field(r, "TF符号位置", "数据载荷之前"))
    check("表7 TF符号数=8", has_field(r, "TF符号数", "8"))
    check("表7 帧长(FL)", has_field(r, "帧长(FL)", "564"))
    check("表7 FC符号数=短FC", has_field(r, "FC符号数", "短FC"))
    check("表7 动态比特加载", has_field(r, "载荷子载波加载模式标识", "动态比特加载模式"))
    check("表7 表8 PB136 映射", has_field(r, "载荷调制参数", "PB136"))
    check("表7 加密标志", has_field(r, "加密标志位", "加密"))
    check("表7 PB个数=2", has_field(r, "PB物理块个数", "2个"))
    check("表7 广播标志", has_field(r, "广播标志位", "广播报文"))
    check("表7 重传标志", has_field(r, "重传标志位", "重传报文"))
    check("表7 频段标识", has_field(r, "TF与载荷频段标识", "0.781~5.615MHz"))
    check("表7 子载波配置表ID(1bit)", has_field(r, "子载波配置表ID标识", "1"))
    check("表7 载荷增益", has_field(r, "载荷增益", "1.3125"))

    # 表9 信道评估帧
    vf = bytearray(9)
    vf[0] = 0x23
    vf[1] = 0x01 | (0x6 << 4)
    vf[2] = 0x45
    vf[3] = 1 | (2 << 3) | (4 << 5)
    vf[4] = 0x11
    vf[5] = 0x02 | (1 << 4) | (1 << 6)
    vf[6] = 0x01 | (9 << 1)
    r = parser.parse_to_table(make_fc(1, bytes(vf)), parse_level="fc_only")
    check("表9 信道评估帧命名", has_field(r, "帧类型", "信道评估帧"))
    check("表9 子载波分组=8个", has_field(r, "子载波分组", "8个子载波一组"))
    check("表9 TF符号数=10", has_field(r, "TF符号数", "10"))
    check("表9 训练序列频段", has_field(r, "训练序列频段标识", "0.781~11.96MHz"))
    check("表9 训练序列符号数=(值+1)*2", has_field(r, "信道评估训练序列符号数", "20"))

    # 表10 OFDMA FC VF
    vf = bytearray(9)
    vf[3] = 2 | (2 << 3) | (2 << 5)          # ftype2, station=2(3站), tf=2(6)
    vf[4] = 0x30
    vf[5] = 1 << 6
    vf[6] = 0x05 | (1 << 7)
    vf[7] = 2 | (9 << 3)
    vf[8] = 7
    r = parser.parse_to_table(make_fc(1, bytes(vf)), parse_level="fc_only")
    check("表10 OFDMA下行帧", has_field(r, "帧类型", "OFDMA下行帧"))
    check("表10 站点数=3个站点", has_field(r, "站点数", "3个站点"))
    check("表10 TF符号数=6", has_field(r, "TF符号数", "6"))
    check("表10 帧长=48", has_field(r, "帧长", "48"))
    check("表10 载荷符号数=21", has_field(r, "载荷符号数", "21"))
    check("表10 扩展帧控制符号数=8", has_field(r, "扩展帧控制符号数", "8个符号"))
    check("表10 站点0 TMI=9", has_field(r, "站点0载荷传输模式", "9"))
    check("表10 站点0 RU=7", has_field(r, "站点0 RU", "7"))

    # 表12 TDA FC VF
    vf = bytearray(9)
    vf[3] = 3 | (1 << 3) | (4 << 5)          # ftype3, station=1(2站), tf=4(10)
    vf[4] = 0x20
    vf[5] = 0x02
    vf[6] = 0x03 | (1 << 7)
    vf[7] = 4 | (5 << 3)
    vf[8] = 2 | (1 << 3)                      # band=2, tf_flag=1(不携带TF)
    r = parser.parse_to_table(make_fc(1, bytes(vf)), parse_level="fc_only")
    check("表12 TDA下行帧", has_field(r, "帧类型", "TDA下行帧"))
    check("表12 站点数=2个站点", has_field(r, "站点数", "2个站点"))
    check("表12 站点0载荷符号数=12", has_field(r, "站点0载荷符号数", "12"))
    check("表12 扩展帧控制符号数=16", has_field(r, "扩展帧控制符号数", "16个符号"))
    check("表12 站点0 TF标识=不携带", has_field(r, "站点0 TF标识", "不携带TF"))
    check("表12 站点0 频段=2", has_field(r, "站点0 TF和载荷频段标识", "0.781~2.930MHz"))

    # 表14/表15 选择确认帧
    vf = bytearray(9)
    vf[0] = (1 << 1) | (1 << 2) | (5 << 4)   # snr_fb=0, sat_bad=1, 2PB, state=0101
    vf[1] = 0x23
    vf[2] = 0x01 | (0x6 << 4)
    vf[3] = 0x45
    vf[4] = 0x01
    vf[5] = 0x77
    vf[6] = 0x88
    vf[7] = 0x00
    vf[8] = 0x00
    r = parser.parse_to_table(make_fc(2, bytes(vf)), parse_level="fc_only")
    check("表14 BRUSNR反馈标志=不反馈", has_field(r, "BRUSNR反馈标志", "不反馈BRUSNR"))
    check("表14 SAT ID不正确", has_field(r, "SAT ID正确标志", "SAT ID不正确"))
    check("表14 接收物理块个数=2", has_field(r, "接收物理块个数", "2个"))
    check("表14 源TEI=291", has_field(r, "源TEI", "291"))
    check("表14 目的TEI=1110", has_field(r, "目的TEI", "1110"))
    check("表14 剩余站点数=1", has_field(r, "剩余站点数", "1"))
    check("表14 信道质量=119", has_field(r, "信道质量", "119"))
    check("表14 站点负载=136", has_field(r, "站点负载", "136"))
    check("表14 扩展帧类型=选择确认帧", has_field(r, "扩展帧类型", "选择确认帧"))

    vf = bytearray(9)
    vf[0] = 0x01
    vf[1] = 0x23
    vf[2] = 0x03 | (0x6 << 4)
    vf[3] = 0x45
    vf[4] = 0x21
    vf[5] = 0x43
    vf[6] = 0x65
    vf[7] = 0x87
    vf[8] = 0x00
    r = parser.parse_to_table(make_fc(2, bytes(vf)), parse_level="fc_only")
    check("表15 反馈BRUSNR", has_field(r, "BRUSNR反馈标志", "反馈BRUSNR"))
    check("表15 BRU0=1", has_field(r, "BRU0-7 SNR", "BRU0=1"))
    check("表15 BRU7=8", has_field(r, "BRU0-7 SNR", "BRU7=8"))

    # 表16 网间协调
    vf = bytearray(9)
    vf[0:2] = (258).to_bytes(2, "little")
    vf[2:4] = (772).to_bytes(2, "little")
    vf[4:6] = (1286).to_bytes(2, "little")
    vf[6] = 0
    vf[7] = 36
    vf[8] = 2 | (1 << 2)
    r = parser.parse_to_table(make_fc(3, bytes(vf)), parse_level="fc_only")
    check("表16 持续时间=258", has_field(r, "持续时间", "258"))
    check("表16 带宽开始偏移=772", has_field(r, "带宽开始偏移", "772"))
    check("表16 邻居网络号=1286", has_field(r, "接收到的邻居网络号", "1286"))
    check("表16 无线信道编号=36", has_field(r, "本网络无线信道编号", "36"))
    check("表16 Option模式=2", has_field(r, "本网络无线信道Option模式", "2"))

    # 表17 HRF 信标
    vf = bytearray(9)
    vf[0:4] = (0x55667788).to_bytes(4, "little")
    vf[4] = 0x23
    vf[5] = 0x01 | (5 << 4)
    vf[6] = 0x02 | (3 << 4)
    vf[7] = 0xAA
    vf[8] = 0x05
    r = parser.parse_to_table(make_fc(0, bytes(vf)), parse_level="fc_only", channel="hrf")
    check("表17 HRF通道标记", has_field(r, "通道", "HRF 无线"))
    check("表17 MCS=5", has_field(r, "MCS", "16QAM 1/2"))
    check("表17 PB大小=72", has_field(r, "数据载荷PB大小", "72字节"))
    check("表17 非HRF不串表（默认PLC无MCS）",
          not has_field(parser.parse_to_table(make_fc(0, bytes(vf)), parse_level="fc_only"),
                        "MCS"))

    # 表18 HRF SOF
    vf = bytearray(9)
    vf[0] = 0x23
    vf[1] = 0x01 | (0x6 << 4)
    vf[2] = 0x45
    vf[3] = 0x00
    vf[4] = 0x10
    vf[5] = 0x00 | (3 << 4)
    vf[6] = 2 | (0x04 << 2)
    vf[7] = 0x01 | (1 << 1) | (1 << 2) | (1 << 3) | (4 << 4)
    vf[8] = 0x03
    r = parser.parse_to_table(make_fc(1, bytes(vf)), parse_level="fc_only", channel="hrf")
    check("表18 无线SOF PB块个数=3", has_field(r, "PB块个数", "3个"))
    check("表18 无线SOF PB大小=136", has_field(r, "数据载荷PB大小", "136字节"))
    check("表18 跨字节保留(byte10高6+byte11 bit0)",
          has_field(r, "保留", "byte10 bit2-7 + byte11 bit0"))
    check("表18 广播标志", has_field(r, "广播标志位", "广播报文"))
    check("表18 重传标志", has_field(r, "重传标志位", "重传报文"))
    check("表18 加密标志", has_field(r, "加密标志位", "加密"))
    check("表18 MCS=4", has_field(r, "MCS", "QPSK 4/5"))

    # 表19 HRF SACK
    vf = bytearray(9)
    vf[0] = 0x01 | (2 << 2) | (0xF << 4)
    vf[1] = 0x23
    vf[2] = 0x03 | (0x6 << 4)
    vf[3] = 0x45
    vf[4] = 0x00
    vf[5] = 0x66
    vf[6] = 0x77
    vf[7] = 0x00
    vf[8] = 0x00
    r = parser.parse_to_table(make_fc(2, bytes(vf)), parse_level="fc_only", channel="hrf")
    check("表19 无线SACK 接收PB个数=3", has_field(r, "接收物理块个数", "3个"))
    check("表19 无线SACK 接收状态", has_field(r, "接收状态", "PB0:成功"))
    check("表19 无线SACK 信道质量=102", has_field(r, "信道质量", "102"))

    # ── 表11/表13 eFC ──
    def make_efc(ftype, station_cnt):
        e = bytearray(16)
        if ftype == 2:
            # 站点1: tei=0x111 ru=5 tmi=9; 站点2: 0x222 ru=6 tmi=10;
            # 站点3: 0x333 ru=7 tmi=11
            e[0], e[1], e[2] = 0x11, 0x01 | (5 << 4), 9
            e[3], e[4], e[5] = 0x22, 0x02 | (6 << 4), 10
            e[6], e[7], e[8] = 0x33, 0x03 | (7 << 4), 11
        else:
            # 站点1: tei=0x111 sym=0x1AB band=5 tmi=7
            e[0], e[1], e[2], e[3] = 0x11, 0x01 | (0xB << 4), 0x1A | (5 << 5), 7
            # 站点2: tei=0x222 sym=0x055 band=2 tmi=4
            e[4], e[5], e[6], e[7] = 0x22, 0x02 | (5 << 4), 0x05 | (2 << 5), 4
        crc = gwp._crc24_mpdu(bytes(e[:13]))
        e[13:16] = crc.to_bytes(3, "little")
        return bytes(e)

    def sof_efc_frame(ftype, station_cnt, efc):
        vf = bytearray(9)
        vf[0] = 0x23
        vf[1] = 0x01 | (0x6 << 4)
        vf[2] = 0x45
        vf[3] = ftype | (station_cnt << 3) | (2 << 5)
        # PBH=0xC0（序列号0、帧起始/结束=1），避免 0x80 后接 0x00 被当成
        # 直接网络管理消息 MMTYPE=0x0080。
        return make_fc(1, bytes(vf)) + efc + bytes([0xC0]) + b"\x00" * 8

    efc_ofdma = make_efc(2, 2)
    r = parser.parse_to_table(sof_efc_frame(2, 2, efc_ofdma))
    check("表11 eFC总览", has_field(r, "扩展帧控制(eFC)", "V6表11"))
    check("表11 站点1 TEI=0x111", has_field(r, "站点1 目的TEI", "273"))
    check("表11 站点1 RU=5", has_field(r, "站点1 RU", "5"))
    check("表11 站点1 TMI=9", has_field(r, "站点1 载荷传输模式(TMI)", "9"))
    check("表11 站点2 TEI=0x222", has_field(r, "站点2 目的TEI", "546"))
    check("表11 站点3 TEI=0x333", has_field(r, "站点3 目的TEI", "819"))
    check("表11 eFC CRC-24 通过", has_field(r, "eFC校验(CRC-24)", "校验通过"))
    check("表11 eFC 后PB偏移=32", has_field(r, "物理块头(PBH)", "序列号=0"))

    # 站点数=1 → 站点2/3 未启用
    r = parser.parse_to_table(sof_efc_frame(2, 1, make_efc(2, 1)))
    check("表11 站点数=1 时站点2未启用",
          has_field(r, "站点2 目的TEI", "未启用"))

    efc_tda = make_efc(3, 2)
    r = parser.parse_to_table(sof_efc_frame(3, 2, efc_tda))
    check("表13 eFC总览", has_field(r, "扩展帧控制(eFC)", "V6表13"))
    check("表13 站点1 TEI=0x111", has_field(r, "站点1 目的TEI", "273"))
    check("表13 站点1 载荷符号数=427", has_field(r, "站点1 载荷符号数", "427"))
    check("表13 站点1 频段=5", has_field(r, "站点1 TF与载荷频段标识", "0.781~11.96MHz"))
    check("表13 站点1 TMI=7", has_field(r, "站点1 载荷传输模式(TMI)", "7"))
    check("表13 站点2 载荷符号数=85", has_field(r, "站点2 载荷符号数", "85"))
    check("表13 站点3 未启用", has_field(r, "站点3 目的TEI", "未启用"))
    check("表13 eFC CRC-24 通过", has_field(r, "eFC校验(CRC-24)", "校验通过"))

    # eFC CRC 失败（FC FCCS 仍有效，进入 eFC 分支并报校验失败）
    bad_efc = bytearray(efc_ofdma)
    bad_efc[15] ^= 0xFF
    r = parser.parse_to_table(sof_efc_frame(2, 2, bytes(bad_efc)))
    check("eFC CRC-24 失败提示", has_field(r, "eFC校验(CRC-24)", "校验失败"))

    # eFC 截断 16<n<32
    fc_efc = make_fc(1, bytes([0x23, 0x61, 0x45, 2 | (2 << 3) | (2 << 5)] + [0] * 5))
    trunc = fc_efc + efc_ofdma[:8]
    r = parser.parse_to_table(trunc)
    check("eFC 截断提示", has_field(r, "扩展帧控制(eFC)", "数据不足"))
    check("eFC 截断给出实际字节数", has_field(r, "扩展帧控制(eFC)", "实际8字节"))
    trunc_bad_fc = make_fc(
        1, bytes([0x23, 0x61, 0x45, 2 | (2 << 3) | (2 << 5)] + [0] * 5),
        valid_fccs=False) + efc_ofdma[:8]
    r = parser.parse_to_table(trunc_bad_fc)
    check("eFC 截断（FCCS无效）仍提示数据不足",
          has_field(r, "扩展帧控制(eFC)", "数据不足"))

    # fc_only 不读 eFC
    r = parser.parse_to_table(fc_efc, parse_level="fc_only")
    check("fc_only 不解析 eFC", not has_field(r, "扩展帧控制(eFC)"))


# ══════════════════════════════════════════════════════════════
# 3. 信标载荷（表20~表37）
# ══════════════════════════════════════════════════════════════

def be_entry(hdr, content):
    if hdr >= 0xC0:
        total = 1 + 2 + len(content)
        return bytes([hdr]) + total.to_bytes(2, "little") + content
    total = 1 + 1 + len(content)
    return bytes([hdr, total]) + content


def make_beacon(compact, entries):
    fixed = bytearray(12 if compact else 16)
    fixed[0] = 0x00 | 0x08 | (0x10 if compact else 0x00) | 0x40
    fixed[1] = 7
    fixed[2:8] = bytes([0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0xFF])
    fixed[8:12] = (0x01020304).to_bytes(4, "little")
    if not compact:
        fixed[12] = 0x24
        fixed[13] = 0x03
        fixed[14] = 0x00
        fixed[15] = 0x05
    body = bytes(fixed) + bytes([len(entries)]) + b"".join(entries)
    body += (zlib.crc32(body) & 0xFFFFFFFF).to_bytes(4, "little")
    body += gwp._crc24_mpdu(body).to_bytes(3, "little")
    return body


def test_beacon_tables():
    section("3. 信标载荷（表20~表37）")

    site_cap = bytes([0x34, 0x72, 0x56, 90]) + bytes(range(1, 7)) + bytes(
        [0x21, 88, 0x4D, 0x21, 0x43, 0x65, 0x87])
    route_param = bytes([100, 0, 50, 0, 10, 2, 5, 1])
    band_change = bytes([4]) + (1000).to_bytes(4, "little")
    wchg = bytes([0x06, 36]) + (2000).to_bytes(4, "little")
    cal = (0).to_bytes(4, "little") + (12345).to_bytes(4, "little")
    mech = bytes([1]) + (0x01020304).to_bytes(4, "little")
    slot_fixed = bytearray(17)
    slot_fixed[0] = 1
    slot_fixed[1] = 4 | (1 << 4) | (1 << 6)
    slot_fixed[3] = 2
    slot_fixed[4] = 10
    slot_fixed[5] = 5
    slot_fixed[6] = 0x11
    slot_fixed[7:11] = (1000).to_bytes(4, "little")
    slot_fixed[11:15] = (2000).to_bytes(4, "little")
    slot_fixed[15] = 12
    slot_fixed[16] = 0
    slot_content = (bytes(slot_fixed)
                    + bytes([0x67, 0x75])
                    + (20).to_bytes(2, "little") + bytes([0x01])
                    + (30).to_bytes(2, "little") + bytes([0x02]))
    pval = 0x111 | (0x222 << 12) | (0x333 << 24) | (0xA << 36)
    proxy_role = bytes([3]) + pval.to_bytes(5, "little")
    unit_route = bytes([0x01, 0x04, 0x11, 0x11, 0x22, 0x22])
    unit_ch = bytes([0x02, 0x03, 0x01, 0x01, 0x00])
    unit_bmp = bytes([0x83, 0x06, 0x00, 0x01, 0x01, 0x00, 0x01, 0x01, 0x00])
    disc = unit_route + unit_ch + unit_bmp

    entries = [
        be_entry(0x00, site_cap),
        be_entry(0x01, route_param),
        be_entry(0x02, band_change),
        be_entry(0x04, wchg),
        be_entry(0x06, cal),
        be_entry(0x07, mech),
        be_entry(0xC0, slot_content),
        be_entry(0xC1, proxy_role),
        be_entry(0xC2, disc),
    ]
    beacon = make_beacon(False, entries)
    r = gwb.parse_beacon_payload(beacon, 0, "plc")
    check("表21 标准信标", has_field(r, "信标载荷", "标准信标"))
    check("表21 信标类型=发现信标", has_field(r, "信标类型", "发现信标"))
    check("表21 组网完成", has_field(r, "组网标志位", "组网完成"))
    check("表21 开始关联", has_field(r, "开始关联标志位", "允许关联"))
    check("表21 组网序列号=7", has_field(r, "组网序列号", "7"))
    check("表21 CCO MAC", has_field(r, "CCO MAC地址", "AA:BB:CC:DD:EE:FF"))
    check("表21 信标周期计数", has_field(r, "信标周期计数", "16909060"))
    check("表21 无线信道编号=36", has_field(r, "本网络无线信道编号", "36"))
    check("表21 统计序号=5", has_field(r, "统计序号", "5"))
    check("表22 信标条目数=9", has_field(r, "信标条目数", "9"))
    check("表23 条目头(1B/2B长度均解析)",
          has_field(r, "条目1: 站点能力条目") and has_field(r, "条目7: 时隙分配条目"))
    check("表24 站点能力 TEI=564", has_field(r, "TEI", "564"))
    check("表24 代理站点TEI=1383", has_field(r, "代理站点TEI", "1383"))
    check("表24 角色=STA", has_field(r, "角色", "STA"))
    check("表24 相线=A相线", has_field(r, "相线", "A相线"))
    check("表24 链路上RF跳数=3", has_field(r, "链路上RF跳数", "3"))
    check("表24 BRU0 解析", has_field(r, "代理BRU SNR信息", "BRU0=1"))
    check("表25 路由周期=100秒", has_field(r, "路由周期", "100秒"))
    check("表25 无线接收率老化周期", has_field(r, "无线接收率老化周期个数", "1"))
    check("表26 目标频段", has_field(r, "目标频段", "0.781~5.615MHz"))
    check("表26 频段切换剩余时间=1000ms", has_field(r, "频段切换剩余时间", "1000ms"))
    check("表31 无线Option模式=2", has_field(r, "目标无线Option模式", "2"))
    check("表31 目标信道=36", has_field(r, "目标信道", "36"))
    check("表32 万年历时钟", has_field(r, "万年历时钟", "2000-01-01 00:00:00"))
    check("表32 万年历NTB=12345", has_field(r, "万年历时钟对应NTB", "12345"))
    check("表33 竞争信标机制", has_field(r, "目标时隙机制", "竞争信标机制"))
    check("表33 切换NTB", has_field(r, "切换NTB时刻", "16909060"))
    check("表27 固定字段 非中央信标时隙总数", has_field(r, "非中央信标时隙总数", "1"))
    check("表27 中央信标时隙总数=4", has_field(r, "中央信标时隙总数", "4"))
    check("表27 CSMA相线个数=1", has_field(r, "CSMA时隙支持的相线个数", "1"))
    check("表27 绑定CSMA相线个数=1", has_field(r, "绑定CSMA时隙相线个数", "1"))
    check("表27 CSMA分片长度=50ms", has_field(r, "CSMA时隙分片长度", "50ms"))
    check("表27 信标周期=2000ms", has_field(r, "信标周期长度", "2000ms"))
    check("表27 RF信标时隙=12ms", has_field(r, "RF信标时隙长度", "12ms"))
    check("表28 非中央信标信息", has_field(r, "非中央信标信息[1]", "TEI=1383"))
    check("表29 CSMA时隙信息", has_field(r, "CSMA时隙信息[1]", "长度=20ms"))
    check("表30 绑定CSMA时隙信息", has_field(r, "绑定CSMA时隙信息[1]", "长度=30ms"))
    check("表34 代理总数=3", has_field(r, "网络内代理站点总数量", "3"))
    check("表34 代理TEI 1", has_field(r, "代理节点1TEI", "273"))
    check("表34 代理TEI 3", has_field(r, "代理节点3TEI", "819"))
    check("表34 奇数代理末尾4bit保留", has_field(r, "保留", "D[3:0]=1010"))
    check("表35 类型1 站点路由信息", has_field(r, "信息单元1类型", "站点路由信息"))
    check("表35 路由条目TEI", has_field(r, "下一跳站点TEI[1]", "273"))
    check("表35 类型2 非位图信道", has_field(r, "信息单元2类型", "邻居节点信道信息(非位图版)"))
    check("表35 非位图信道SNR(载波)", has_field(r, "邻居节点[1]", "SNR≤-10dB"))
    check("表35 类型3 位图信道(2B长度)", has_field(r, "信息单元3类型", "邻居节点信道信息(位图版)"))
    check("表35 位图块起始TEI=1", has_field(r, "位图块[1]", "起始TEI=1"))
    check("表35 位图块信道信息", has_field(r, "位图块[1]邻居节点[1]", "SNR≤-10dB"))
    check("表21/表36 BPCS 校验通过", has_field(r, "BPCS", "校验正确"))
    check("表21/表36 PBCS 校验通过", has_field(r, "PBCS", "校验正确"))

    # 表36/表37 精简信标
    compact_content = (bytes([0x34, 0x72, 0x56, 0x21]) + bytes(range(1, 7))
                       + bytes([0x03]) + (1000).to_bytes(4, "little")
                       + (50).to_bytes(2, "little"))
    compact = make_beacon(True, [be_entry(0x05, compact_content)])
    r = gwb.parse_beacon_payload(compact, 0, "plc")
    check("表36 精简信标", has_field(r, "信标载荷", "精简信标"))
    check("表36 精简信标无 无线信道编号 行", not has_field(r, "本网络无线信道编号"))
    check("表37 精简站点条目 TEI=564", has_field(r, "TEI", "564"))
    check("表37 精简站点条目 角色=STA", has_field(r, "角色", "STA"))
    check("表37 精简 CSMA时隙开始时间=1000", has_field(r, "CSMA时隙开始时间", "1000"))
    check("表37 精简 CSMA时隙长度=50ms", has_field(r, "CSMA时隙长度", "50ms"))
    check("表36 精简 BPCS 通过", has_field(r, "BPCS", "校验正确"))

    # 表35 零长度 TLV + HRF 通道选择 PLC/HRF 表
    zero_tlv = bytes([0x02, 0x00, 0x01, 0x02, 0x34, 0x12])
    rows = []
    gwb._parse_discovery_list(rows, zero_tlv, 0, "plc")
    check("表35 零长度条目继续循环", has_field(rows, "下一跳站点TEI[1]", "564"))
    check("表35 零长度条目内容 0字节", has_field(rows, "信息单元1内容", "0字节"))

    hrf_disc = bytes([0x02, 0x03, 0x01, 0x01, 0x00])
    rows_plc = []
    gwb._parse_discovery_list(rows_plc, hrf_disc, 0, "plc")
    rows_hrf = []
    gwb._parse_discovery_list(rows_hrf, hrf_disc, 0, "hrf")
    check("表35 PLC 组合类型1 -> SNR≤-10dB",
          has_field(rows_plc, "邻居节点[1]", "SNR≤-10dB"))
    check("表35 HRF 组合类型1 -> SNR≤-6dB",
          has_field(rows_hrf, "邻居节点[1]", "SNR≤-6dB"))

    # 保留/未知条目
    rows = []
    gwb.parse_beacon_management_info(
        bytes([2]) + be_entry(0x03, b"\xAB\xCD") + be_entry(0x99, b"\x01\x02"),
        0, 12, 0, rows, "plc")
    check("表23 保留条目 0x03 标注", has_field(rows, "条目1: 保留"))
    check("表23 未知条目 0x99 内容原始显示", has_field(rows, "内容(原始)", "2字节"))

    # BPCS 错误（PBCS 重算保持尾部识别）
    bad_bpcs = bytearray(make_beacon(False, [be_entry(0x00, site_cap)]))
    bad_bpcs[-7] ^= 0xFF
    bad_bpcs[-3:] = gwp._crc24_mpdu(bytes(bad_bpcs[:-3])).to_bytes(3, "little")
    r = gwb.parse_beacon_payload(bytes(bad_bpcs), 0, "plc")
    check("BPCS 错误提示", has_field(r, "BPCS", "校验错误"))

    # PBCS 错误：总长固定 40（PB 规格）强制进入尾部解析
    pb40 = bytearray(40)
    pb40[0] = 0x48
    pb40[1] = 7
    pb40[2:8] = bytes(range(6))
    pb40[16] = 0  # count=0
    pb40[29:33] = (zlib.crc32(bytes(pb40[:29])) & 0xFFFFFFFF).to_bytes(4, "little")
    pb40[37:40] = b"\xDE\xAD\xBE"
    r = gwb.parse_beacon_payload(bytes(pb40), 0, "plc")
    check("PBCS 错误提示", has_field(r, "PBCS", "校验错误"))

    # 截断/非法尺寸
    r = gwb.parse_beacon_payload(b"\x00\x00\x00", 0, "plc")
    check("信标载荷 <4B 报过短", has_field(r, "信标载荷过短"))
    r = gwb.parse_beacon_payload(b"\x10" + b"\x00" * 9, 0, "plc")
    check("精简信标固定头不足 12B", has_field(r, "信标固定头数据不足"))

    rows = []
    short_beacon_mgmt = bytes([2]) + be_entry(0x00, site_cap)
    gwb.parse_beacon_management_info(
        short_beacon_mgmt, 0, len(short_beacon_mgmt), 0, rows, "plc")
    check("信标条目数超出数据报数据不足", has_field(rows, "条目2数据不足"))
    rows = []
    ok, err = no_throw(gwb.parse_beacon_management_info,
                       bytes([1]) + be_entry(0x00, site_cap),
                       0, 999, 0, rows, "plc")
    check("信标管理信息 end 越界不抛异常", ok and has_field(rows, "站点能力条目"), err)

    rows = []
    gwb.parse_beacon_management_info(bytes([1]) + be_entry(0x00, b"\x00" * 5),
                                     0, 8, 0, rows, "plc")
    check("站点能力条目不足 17B", has_field(rows, "站点能力条目数据不足"))

    rows = []
    gwb.parse_beacon_management_info(bytes([1]) + be_entry(0xC0, slot_fixed[:10]),
                                     0, 16, 0, rows, "plc")
    check("时隙分配条目不足 17B", has_field(rows, "时隙分配条目数据不足"))

    rows = []
    gwb.parse_beacon_management_info(bytes([1]) + be_entry(0xC1, bytes([3, 0x11, 0x22])),
                                     0, 8, 0, rows, "plc")
    check("代理角色TEI列表截断", has_field(rows, "代理角色条目TEI列表数据不足"))

    rows = []
    trunc_slot_beacon = bytes([1]) + be_entry(0xC0, slot_content)
    gwb.parse_beacon_management_info(trunc_slot_beacon, 0, 4 + 17 + 1, 0, rows, "plc")
    check("非中央信标信息截断", has_field(rows, "非中央信标信息[1]数据不足"))

    rows = []
    gwb._parse_discovery_list(rows, bytes([0x82, 0x01]), 0, "plc")
    check("表35 2字节长度字段截断", has_field(rows, "信息单元1长度数据不足"))
    rows = []
    gwb._parse_discovery_list(rows, bytes([0x01, 0x05, 0x11, 0x22]), 0, "plc")
    check("表35 内容长度超出剩余数据", has_field(rows, "信息单元1内容数据不足"))

    # 通过完整 FC + 信标链路解析（表20 无 PBH）
    fc_beacon = make_fc(0, bytes(9))
    r = gwp.GWNewGenParser().parse_to_table(fc_beacon + beacon)
    check("FC后直接信标载荷（无PBH）", has_field(r, "信标载荷", "标准信标"))
    check("信标链路不出现PBH", not has_field(r, "物理块头(PBH)"))
    fc_hrf = make_fc(0, bytes(9))
    r = gwp.GWNewGenParser().parse_to_table(fc_hrf + beacon, channel="hrf")
    check("信标 HRF 通道按表17解析", has_field(r, "MCS"))


# ══════════════════════════════════════════════════════════════
# 4. MME 20 个类型与 SAT / 分组报文
# ══════════════════════════════════════════════════════════════

def mme_frame(mmtype, content):
    return mmtype.to_bytes(2, "little") + b"\x00\x00" + content


def test_mme_all_types():
    section("4. MME 20 个类型与 SAT / 分组报文")

    def assoc_req():
        c = bytearray(88)
        c[0:6] = bytes(range(1, 7))
        c[6], c[7] = 0x34, 0x02
        c[16] = 0x29
        c[17], c[18], c[19] = 3, 0, 1
        c[20:24] = (0x11223344).to_bytes(4, "little")
        c[24:42] = b"\x11" * 18
        ver = bytearray(10)
        ver[0] = 1
        ver[1] = 0x10
        ver[2:4] = bytes([0x20, 0x01])
        ver[4] = 26
        ver[5] = (12 >> 1) | ((23 & 0x1F) << 3)
        ver[6:8] = b"AB"
        c[42:52] = ver
        c[52:54] = (2).to_bytes(2, "little")
        c[54:56] = (1).to_bytes(2, "little")
        c[56] = 0
        c[60:64] = (0x01020304).to_bytes(4, "little")
        c[64:88] = b"\x22" * 24
        return bytes(c), "管理ID信息"

    def assoc_cnf():
        c = bytearray(50)
        c[0:6] = bytes(range(1, 7))
        c[6:12] = bytes(range(11, 17))
        c[12] = 0
        c[13] = 2
        c[14], c[15] = 0x34, 0x02 | (0 << 4) | (4 << 5)
        c[16], c[17] = 0x45, 0x03
        c[18], c[19] = 3, 1
        c[20:24] = (0x11223344).to_bytes(4, "little")
        c[24:28] = (500).to_bytes(4, "little")
        c[28:32] = (0x10000001).to_bytes(4, "little")
        c[32:36] = (0x10000002).to_bytes(4, "little")
        c[40:42] = (1).to_bytes(2, "little")
        c[42:44] = (0).to_bytes(2, "little")
        c[44:46] = (2).to_bytes(2, "little")
        c[48], c[49] = 0x56, 0x04
        return bytes(c), "与声明一致"

    def assoc_gather():
        c = bytearray(24)
        c[0], c[1] = 0, 1
        c[2:8] = bytes(range(1, 7))
        c[8], c[9] = 0x34, 0x02 | (4 << 4)
        c[11] = 1
        c[16:22] = bytes(range(11, 17))
        c[22], c[23] = 0x56, 0x04
        return bytes(c), "站点1 TEI"

    def change_proxy_req():
        c = bytearray(24)
        c[0], c[1] = 0x23, 0x01
        c[2], c[3] = 0x34, 0x02 | (1 << 4)
        c[12], c[13] = 0x45, 0x03
        c[15] = 1
        c[16:20] = (5).to_bytes(4, "little")
        c[20] = 0x09
        return bytes(c), "周期代理变更"

    def change_proxy_cnf():
        c = bytearray(22)
        c[1], c[2] = 2, 1
        c[4], c[5] = 0x23, 0x01
        c[6], c[7] = 0x34, 0x02
        c[8:12] = (1).to_bytes(4, "little")
        c[12:16] = (2).to_bytes(4, "little")
        c[16:18] = (1).to_bytes(2, "little")
        c[20], c[21] = 0x56, 0x04
        return bytes(c), "子站点TEI[0]"

    def change_proxy_bmp():
        c = bytearray(21)
        c[2:4] = (1).to_bytes(2, "little")
        c[4], c[5] = 0x23, 0x01
        c[6], c[7] = 0x34, 0x02
        c[8:12] = (1).to_bytes(4, "little")
        c[12:16] = (2).to_bytes(4, "little")
        c[20] = 0x05
        return bytes(c), "0,2"

    def leave_ind():
        c = bytearray(22)
        c[0:2] = (0).to_bytes(2, "little")
        c[2:4] = (1).to_bytes(2, "little")
        c[4:6] = (10).to_bytes(2, "little")
        c[16:22] = bytes(range(1, 7))
        return bytes(c), "离线站点MAC[0]"

    def heartbeat():
        c = bytearray(9)
        c[0:2] = (0x111).to_bytes(2, "little")
        c[2:4] = (0x222).to_bytes(2, "little")
        c[4:6] = (5).to_bytes(2, "little")
        c[6:8] = (1).to_bytes(2, "little")
        c[8] = 0x03
        return bytes(c), "发现站点TEI列表"

    def discover_list():
        c = bytearray(32)
        c[0:6] = bytes(range(1, 7))
        c[6] = 1
        c[7] = 0x00
        c[8] = 23
        body = c[9:32]
        body[0], body[1] = 0x34, 0x02
        body[1] = 0x02 | (5 << 4)
        body[2] = 0x03
        body[3] = 0x21
        body[4:10] = bytes(range(11, 17))
        body[10] = 0x09
        body[11] = 0x55
        body[12] = 0x66
        body[13] = 0x77
        body[14:16] = (100).to_bytes(2, "little")
        body[16] = 88
        body[17] = 10
        body[18] = 2
        body[19:23] = bytes([0x21, 0x43, 0x65, 0x87])
        return bytes(c), "代理BRU SNR信息"

    def success_rate():
        c = bytearray(8)
        c[0:2] = (0x123).to_bytes(2, "little")
        c[2:4] = (1).to_bytes(2, "little")
        c[4], c[5] = 0x34, 0x02
        c[6], c[7] = 90, 80
        return bytes(c), "上行通信成功率"

    def network_conflict():
        c = bytearray(10)
        c[0:6] = bytes(range(1, 7))
        c[6] = 1
        c[7] = 2
        c[8:10] = (0x1234).to_bytes(2, "little")
        return bytes(c), "0x1234"

    def zc_collect():
        c = bytearray(8)
        c[0:2] = (0x123).to_bytes(2, "little")
        c[2] = 1
        c[3] = 1
        c[4] = 4
        return bytes(c), "指定全网站点采集"

    def zc_report():
        c = bytearray(14)
        c[0:2] = (0x123).to_bytes(2, "little")
        c[2] = 2
        c[3], c[4], c[5] = 1, 0, 1
        c[6:10] = (0x11223344).to_bytes(4, "little")
        c[10:12] = (0x234).to_bytes(2, "little")
        c[12:14] = (0x678).to_bytes(2, "little")
        return bytes(c), "1656"

    def diagnose():
        return bytes([0x01, 0x00, 0xAA]), "HS"

    def rf_conflict():
        c = bytearray(9)
        c[0:6] = bytes(range(1, 7))
        c[6] = 1
        c[7] = 36
        c[8] = 2
        return bytes(c), "信道号=36"

    def assess_req():
        c = bytearray(4)
        c[0] = 0x23
        c[1] = 0x01 | (0x6 << 4)
        c[2] = 0x45
        c[3] = 2 | (5 << 2)
        return bytes(c), "8个子载波一组"

    def assess_reject():
        c = bytearray(4)
        c[0] = 0x23
        c[1] = 0x01 | (0x6 << 4)
        c[2] = 0x45
        c[3] = 2
        return bytes(c), "评估节点已满"

    def assess_param_select():
        # sat_len=3, snr_valid=0; SAT 子载波选择表: 2段
        c = bytearray([0x06, 0x01, 0x00, 0x01, 0x03, 0x80])
        return bytes(c), "使用子载波组: 0,1"

    def assess_param_bitload():
        # snr_valid=1, sat_len=2; BRU SNR 4B; SAT 比特加载表: 1段
        c = bytearray([0x05, 0x21, 0x43, 0x65, 0x87, 0x02, 0x30, 0x00, 0xE4])
        return bytes(c), "不使用 | BPSK | QPSK | 16QAM"

    def group_req():
        c = bytearray(15)
        c[8] = 2
        c[9], c[10], c[11] = 0x23, 0x01, 0x97
        c[12], c[13], c[14] = 0x56, 0x04 | (1 << 4), 0x32
        return bytes(c), "候选组代理"

    def group_cnf():
        c = bytearray(11)
        c[0:3] = (0x123456).to_bytes(3, "little")
        c[8] = 1
        c[9], c[10] = 0x34, 0x02
        return bytes(c), "组员[0]"

    cases = {
        0x0000: assoc_req(),
        0x0001: assoc_cnf(),
        0x0002: assoc_gather(),
        0x0003: change_proxy_req(),
        0x0004: change_proxy_cnf(),
        0x0005: change_proxy_bmp(),
        0x0006: leave_ind(),
        0x0007: heartbeat(),
        0x0008: discover_list(),
        0x0009: success_rate(),
        0x000A: network_conflict(),
        0x000B: zc_collect(),
        0x000C: zc_report(),
        0x0011: assess_req(),
        0x0012: assess_reject(),
        0x0013: group_req(),
        0x0014: group_cnf(),
        0x0015: assess_param_select(),
        0x004F: diagnose(),
        0x0080: rf_conflict(),
    }
    check("MME 正向样例覆盖 20 个类型", set(cases) == set(gwm.MMETYPE_NAMES))

    for mmtype in sorted(cases):
        content, expect = cases[mmtype]
        rows = gwm.parse_management_message(mme_frame(mmtype, content), 0)
        txt = table_text(rows)
        check(f"MME 0x{mmtype:04X} 正向解析含『{expect}』",
              expect in txt and "未实现解析的消息类型" not in txt,
              f"txt={txt[:160]}")

    # 0x0008 附加口径
    rows = gwm.parse_management_message(mme_frame(0x0008, cases[0x0008][0]), 0)
    check("MME 0x0008 带表39保留推断提示",
          "V6表39标注保留" in table_text(rows))
    rows = gwm.parse_management_message(
        mme_frame(0x0008, b"\x00" * 6 + b"\x01" + b"\x00\x00\x00\x00"), 0)
    check("MME 0x0008 内容不符表56时原样显示",
          "内容与V6表56发现列表格式不符" in table_text(rows))

    # 未知 MMTYPE
    rows = gwm.parse_management_message(
        mme_frame(0x7777, b"\xAA\xBB"), 0)
    txt = table_text(rows)
    check("未知 MMTYPE 原样输出", "保留/未知(0x7777)" in txt and "未实现解析" in txt)

    # 0x0015 比特加载表分支
    rows = gwm.parse_management_message(
        mme_frame(0x0015, cases[0x0015][0]), 0)
    check("表99 BRU SNR有效", has_field(rows, "BRU SNR有效标志", "有效"))
    check("表100 子载波选择表", has_field(rows, "SAT子载波选择表", "子载波段个数=2"))
    rows = gwm.parse_management_message(
        mme_frame(0x0015, assess_param_bitload()[0]), 0)
    check("表100/101 分支模式切换", has_field(rows, "SAT模式标识", "比特加载表")
          and has_field(rows, "子载波段0", "不使用 | BPSK | QPSK | 16QAM"))

    # SAT 表边界：最大段数 16/32 与截断
    rows = []
    gwm._parse_sat_select_table(
        bytes([0x0F]) + bytes([1 << (i % 8) for i in range(16)]), 0, rows)
    check("表100 最大16段", has_field(rows, "子载波段15"))
    rows = []
    gwm._parse_sat_select_table(bytes([0x0F, 0x01]), 0, rows)
    check("表100 段数不足提示", has_field(rows, "SAT子载波选择表(数据不足)"))
    rows = []
    gwm._parse_sat_bitload_table(
        bytes([0x1F]) + bytes([0xE4] * 32), 0, rows)
    check("表101 最大32段", has_field(rows, "子载波段31"))
    rows = []
    gwm._parse_sat_bitload_table(bytes([0x1F, 0xE4]), 0, rows)
    check("表101 段数不足提示", has_field(rows, "SAT比特加载表(数据不足)"))

    # 网络冲突 width=0 防护
    c = bytearray(8)
    c[6] = 1
    c[7] = 0
    ok, err = no_throw(gwm.parse_management_message, mme_frame(0x000A, bytes(c)), 0)
    check("表73 width=0 不死循环", ok, err)
    rows = gwm.parse_management_message(mme_frame(0x000A, bytes(c)), 0)
    check("表73 width=0 给出无效宽度提示", has_field(rows, "邻居网络条目(无效宽度)"))

    # 全部 MME 截断/短输入不抛异常
    trunc_ok = True
    for mmtype in sorted(gwm.MMETYPE_NAMES):
        for n in (1, 2, 3, 5, 8, 13, 20):
            ok, err = no_throw(
                gwm.parse_management_message,
                mme_frame(mmtype, b"\x00" * n), 0)
            if not ok:
                trunc_ok = False
                print(f"    exception 0x{mmtype:04X} n={n}: {err}")
                break
    check("20 个 MMTYPE 短输入/截断均不抛异常", trunc_ok)
    check("管理消息头不足4字节可读提示",
          has_field(gwm.parse_management_message(b"\x01\x00", 0), "管理消息(数据不足)"))


# ══════════════════════════════════════════════════════════════
# 5. 应用层 28 个业务 ID
# ══════════════════════════════════════════════════════════════

def build_app_cases():
    """返回 {biz_id: (payload, direction, expected_substrings)}。"""
    cases = {}

    # 0x0001/0x0002/0x0003 抄表：下行/上行由选项字 byte7 bit0 区分
    meter_down = bytes([0x01, 0x02, 0x32, 0x00, 0x01, 0x00, 0x05, 0x00]) + b"\xAA\xBB\xCC"
    meter_up = bytes([0x01, 0x02, 0x32, 0x00, 0x01, 0x00, 0x00, 0x01]) + b"\x11\x22\x33"
    for mid in (0x0001, 0x0002, 0x0003):
        cases[mid] = (meter_down, 0, ("转发数据(抄表报文)", "转发数据长度", "3字节"))

    b0, b1 = hdr_bytes(8)
    cases[0x0004] = (bytes([b0, b1, 0x60, 0x00]) + bytes([0x30, 0x12, 0x06, 0x27, 0x01, 0x26]),
                     0, ("校时数据", "2026-01-27 06:12:30"))

    b0, b1 = hdr_bytes(6)
    cases[0x0005] = (bytes([b0, b1, 0x32, 0x00, 0x01, 0x00]) + b"\xAA\xBB\xCC",
                     0, ("规约类型", "DL/T 645-2007", "业务数据"))

    b0, b1 = hdr_bytes(8)
    cases[0x0006] = (bytes([b0, b1, 0x22, 0x00]) + b"\xAA\xBB",
                     0, ("测试数据", "2字节"))

    def event_payload(dir_bit, func_low2, func_high4, evt, data_len):
        b0, b1 = hdr_bytes(12, extra_high_nibble=(dir_bit | (1 << 1) | (func_low2 << 2)))
        b2 = ((data_len & 0x0F) << 4) | (func_high4 & 0x0F)
        b3 = (data_len >> 4) & 0xFF
        return bytes([b0, b1, b2, b3, 0x01, 0x00]) + bytes(range(1, 7)) + evt

    evt_bitmap = bytes([0x01, 0x01, 0x00, 0x01])
    cases[0x0008] = (event_payload(0, 1, 0, evt_bitmap, 4),
                     0, ("功能码", "CCO应答确认", "停电事件(位图)", "节点位图"))

    mem_addr = bytes(range(1, 7))
    addr_evt = bytes([0x03, 0x01, 0x00]) + mem_addr + bytes([0x00])
    cases_extra_event_addr = (event_payload(1, 1, 0, addr_evt, len(addr_evt)),
                              1, ("STA主动上报(电表触发)", "电表1", "停电"))
    imm_evt = (bytes([0x33]) + bytes(range(1, 7)) + bytes([0x02, 4]) + b"DDZY"
               + bytes([1, 6]) + bytes(range(1, 7)) + bytes([4]) + b"DDZY" + bytes([0x03]))
    cases_extra_event_imm = (event_payload(1, 1, 0, imm_evt, len(imm_evt)),
                             1, ("即装即采(设备信息)", "设备描述符", "下挂设备1"))

    b0, b1 = hdr_bytes(20, extra_high_nibble=0x01)
    qdown = (bytes([b0, b1, 0, 0, 1, 0, 0, 0]) + bytes(range(1, 7)) + bytes(range(11, 17)))
    cases[0x0011] = (qdown, 0, ("强制应答标志", "强制应答", "源MAC地址", "目的MAC地址"))
    b0, b1 = hdr_bytes(36, extra_high_nibble=0x01)
    qup = (bytes([b0, b1, 1, 2]) + bytes(range(1, 7)) + bytes(range(11, 17))
           + bytes([1, 0, 0, 0]) + bytes(4) + bytes(range(21, 27)) + bytes(range(31, 37)))
    cases_extra_q_up = (qup, 1, ("状态字段", "STA正在搜表", "电能表数量", "II型采集器"))

    b0, b1 = hdr_bytes(8, extra_high_nibble=0x02)
    cases[0x0012] = (bytes([b0, b1, 0, 0, 1, 0, 0, 0]), 0,
                     ("从节点注册参数", "报文序号"))
    b0, b1 = hdr_bytes(8)
    cases[0x0013] = (bytes([b0, b1, 0, 0, 1, 0, 0, 0]), 0,
                     ("保留1", "报文序号"))
    b0, b1 = hdr_bytes(4, extra_high_nibble=0x02)
    cases[0x0020] = (bytes([b0, b1, 0x42, 0x00]), 0,
                     ("方向位", "确认位", "确认", "报文序号"))

    b0, b1 = hdr_bytes(20)
    start_down = (bytes([b0, b1, 0, 0])
                  + (0x11223344).to_bytes(4, "little")
                  + (30).to_bytes(2, "little")
                  + (200).to_bytes(2, "little")
                  + (1024).to_bytes(4, "little")
                  + (0xAABBCCDD).to_bytes(4, "little"))
    cases[0x0030] = (start_down, 0,
                     ("升级ID", "升级时间窗", "30分钟", "升级块大小", "200字节",
                      "升级文件大小", "1024字节", "文件CRC校验"))
    b0, b1 = hdr_bytes(8)
    start_up = bytes([b0, b1, 0, 0]) + (0x11223344).to_bytes(4, "little")
    cases_extra_start_up = (start_up, 1, ("开始升级结果码", "成功", "升级ID"))

    b0, b1 = hdr_bytes(8)
    cases[0x0031] = (bytes([b0, b1, 0, 0]) + (9).to_bytes(4, "little"), 0,
                     ("升级ID", "9"))
    b0, b1 = hdr_bytes(12)
    ft = (bytes([b0, b1]) + (4).to_bytes(2, "little") + (9).to_bytes(4, "little")
          + (1).to_bytes(4, "little") + b"\xAA\xBB\xCC\xDD")
    cases[0x0032] = (ft, 0, ("数据块大小", "4字节", "数据块编号", "数据块"))
    cases[0x0033] = (ft, 0, ("数据块大小", "数据块编号", "数据块"))

    b0, b1 = hdr_bytes(12)
    qstat_down = (bytes([b0, b1]) + (0xFFFF).to_bytes(2, "little")
                  + (0).to_bytes(4, "little") + (9).to_bytes(4, "little"))
    cases[0x0034] = (qstat_down, 0, ("连续查询块数", "查询所有块状态"))
    b0, b1 = hdr_bytes(12, extra_high_nibble=0x02)
    qstat_up = (bytes([b0, b1]) + (5).to_bytes(2, "little")
                + (0).to_bytes(4, "little") + (9).to_bytes(4, "little") + b"\x01\x02")
    cases_extra_qstat_up = (qstat_up, 1, ("升级状态", "接收完成态", "位图", "2字节"))

    b0, b1 = hdr_bytes(12)
    cases[0x0035] = (bytes([b0, b1]) + (15).to_bytes(2, "little")
                     + (9).to_bytes(4, "little") + (600).to_bytes(4, "little"),
                     0, ("等待复位时间", "15秒", "试运行时间", "600秒"))

    b0, b1 = hdr_bytes(4)
    site_down = bytes([b0, b1, 0, 2, 0x00, 0x01])
    cases[0x0036] = (site_down, 0, ("信息列表元素个数", "2", "厂商编号", "版本信息"))
    b0, b1 = hdr_bytes(8)
    site_up = (bytes([b0, b1, 0, 2]) + (9).to_bytes(4, "little")
               + bytes([0x00, 2]) + b"AB" + bytes([0x04, 4])
               + (1024).to_bytes(4, "little"))
    cases_extra_site_up = (site_up, 1, ("升级ID", "AB", "1024字节"))

    cases[0x0040] = (bytes([0x00, 3, 0]) + b"\x01\x02\x03", 0,
                     ("协议类型", "Q/GDW10376.2-2019", "报文长度", "报文内容"))
    cases[0x0041] = (bytes([0, 1]) + (115200).to_bytes(4, "little") + bytes(4)
                     + (3).to_bytes(2, "little") + b"\x01\x02\x03", 0,
                     ("启动标志", "需要转发到串口", "串口波特率", "115200bps", "报文内容"))

    cases[0x00A0] = (b"\x01\x02\x03", 0, ("鉴权安全数据", "未定义"))
    cases[0x00A4] = (b"\xCA\xFE", 0, ("配电信息数据", "未定义"))

    b0, b1 = hdr_bytes(12)
    dt_start = (bytes([b0, b1, 0x01, 0x00]) + bytes(range(1, 7))
                + bytes([0x01, 0x01]) + (1000).to_bytes(4, "little")
                + bytes([15, 3, 1, 0]))
    cases[0x00A1] = (dt_start, 0, ("台区特征采集启动", "起始NTB", "采集周期", "采集数量"))
    dt_tell = (bytes([b0, b1, 0x01, 0x00]) + bytes(range(1, 7))
               + bytes([0x03, 0x03])
               + bytes([0x02, 0x31, 0, 1])
               + (2000).to_bytes(4, "little")
               + bytes([0, 0, 0, 1])
               + b"\xE8\x03"  # 工频周期特征 2B
               + (3000).to_bytes(4, "little")
               + bytes([0, 0, 0, 1])
               + b"\xD0\x07")
    cases_extra_dt_tell = (dt_tell, 0,
                           ("台区特征信息序列1-", "起始采集NTB2", "台区特征信息序列2-"))
    dt_res = (bytes([b0, b1, 0x01, 0x00]) + bytes(range(1, 7))
              + bytes([0x03, 0x05])
              + (0x1234).to_bytes(2, "little") + bytes([1, 1])
              + bytes(range(1, 7)))
    cases_extra_dt_res = (dt_res, 0, ("台区识别结果", "是本台区", "正确隶属CCO地址"))

    b0, b1 = hdr_bytes(4, extra_high_nibble=0x02)  # dir=0, id_type=1
    cases[0x00A2] = (bytes([b0, b1, 0x01, 0x00]), 0, ("ID类型", "芯片ID"))
    b0, b1 = hdr_bytes(4, extra_high_nibble=0x03)  # dir=1, id_type=1
    chip = (b"\x01\x02\x9C" + b"\x01\xC1\xFB" + bytes([0x03])
            + b"\x10\x20" + b"\x30\x40" + b"\x11\x22\x33\x44\x55" + bytes(8))
    id_up = bytes([b0, b1, 0x01, 0x00, 24]) + chip + bytes([0x03])
    cases_extra_id_up = (id_up, 1,
                         ("芯片ID固定标识1", "✓ 01 02 9C", "芯片ID固定标识2",
                          "双模通信单元", "设备序列号", "1122334455"))

    b0, b1 = hdr_bytes(8, extra_high_nibble=0x02)
    cases[0x00A3] = (bytes([b0, b1, 0x00, 0x05]) + (0x11223344).to_bytes(4, "little")
                     + b"\xAA\xBB", 0,
                     ("转发数据长度", "2字节", "NTB", "0x11223344", "数据(DATA)"))

    b0, b1 = hdr_bytes(16)
    cfg_down = (bytes([b0, b1]) + (0x01020304).to_bytes(4, "little")
                + bytes(range(1, 7)) + bytes([3, 0x17, 15, 1])
                + (0x00010000).to_bytes(4, "little") + bytes([4]))
    cases[0x00E2] = (cfg_down, 0,
                     ("任务号", "任务3", "启动/删除标志", "启动", "协议类型",
                      "DL/T 698.45", "表类型", "三相表", "采集周期", "15分钟",
                      "数据项1标识"))
    b0, b1 = hdr_bytes(15)
    cfg_up = (bytes([b0, b1]) + (0x01020304).to_bytes(4, "little")
              + bytes(range(1, 7)) + bytes([3, 0x01, 15]))
    cases_extra_cfg_up = (cfg_up, 1, ("任务号", "启动", "结果", "设置成功", "采集周期"))

    b0, b1 = hdr_bytes(20)
    read_down = (bytes([b0, b1]) + (0x01020304).to_bytes(4, "little")
                 + bytes([0x0A]) + bytes(range(1, 7)) + bytes([3])
                 + bytes([0x30, 0x12, 0x06, 0x27, 0x01, 0x26]))
    cases[0x00E3] = (read_down, 0,
                     ("任务号", "协议类型", "DL/T 645", "电表类型", "三相表",
                      "冻结时刻(BCD)", "2026-01-27 06:12:30"))
    b0, b1 = hdr_bytes(23, extra_high_nibble=0x01)
    read_up = (bytes([b0, b1]) + (0x01020304).to_bytes(4, "little")
               + bytes([0x03]) + bytes(range(1, 7)) + bytes([3])
               + bytes([0x30, 0x12, 0x06, 0x27, 0x01, 0x26])
               + bytes([2]) + (3).to_bytes(2, "little") + b"\xA1\xA2\xA3")
    cases_extra_read_up = (read_up, 1,
                           ("响应结果", "响应成功", "报文条数", "数据长度", "3字节",
                            "数据内容"))

    agg = (bytes([0x01, 0x01, 0x00, 0x01]) + bytes(range(1, 7))
           + (3).to_bytes(2, "little") + b"\x11\x22\x33")
    cases[0x00E5] = (agg, 0,
                     ("聚合帧数量", "聚合帧1目的地址", "聚合帧1长度", "3字节",
                      "聚合帧1数据"))

    return cases


def test_app_28_ids():
    section("5. 应用层 28 个业务 ID")
    cases = build_app_cases()
    check("业务样例覆盖全部 28 个 ID",
          set(cases) == set(gwp.GWNewGenParser.MSG_IDS),
          f"缺={set(gwp.GWNewGenParser.MSG_IDS) - set(cases)}")

    parser = gwp.GWNewGenParser()
    for biz_id in sorted(cases):
        payload, direction, expects = cases[biz_id]
        rows = gwc.parse_command_payload(payload, biz_id, direction, 0x11, 0)
        txt = table_text(rows)
        check(f"业务 0x{biz_id:04X} 正向字段解析", bool(rows) and
              all(e in txt for e in expects), f"txt={txt[:150]}")

        # 经 parse_to_table(app) 全链路
        app_tbl = parser.parse_to_table(app_frame(biz_id, payload), parse_level="app")
        check(f"业务 0x{biz_id:04X} app级分派到正确业务名",
              has_field(app_tbl, "报文ID", gwp.GWNewGenParser.MSG_IDS[biz_id]))

        # 前缀截断不抛异常
        ok = True
        for n in range(len(payload)):
            good, err = no_throw(gwc.parse_command_payload, payload[:n], biz_id,
                                 direction, 0x11, 0)
            if not good:
                ok = False
                print(f"    0x{biz_id:04X} n={n}: {err}")
                break
        check(f"业务 0x{biz_id:04X} 前缀截断不抛异常", ok)

    # 上下行差异
    extras = {
        "0x0001 上行": (bytes([0x01, 0x02, 0x32, 0x00, 0x01, 0x00, 0x00, 0x01])
                       + b"\x11\x22\x33", 0x0001, 1, ("转发数据(抄表结果)",)),
    }
    # 直接构造的额外上下行样例
    extra_cases = [
        ("0x0001 上行", bytes([0x01, 0x02, 0x32, 0x00, 0x01, 0x00, 0x00, 0x01])
         + b"\x11\x22\x33", 0x0001, 1, ("转发数据(抄表结果)",)),
    ]
    # 复用 build_app_cases 内定义的附加样例
    meter_up = bytes([0x01, 0x02, 0x32, 0x00, 0x01, 0x00, 0x00, 0x01]) + b"\x11\x22\x33"
    extra_cases.append(("0x0002 上行", meter_up, 0x0002, 1, ("转发数据(抄表结果)",)))
    extra_cases.append(("0x0003 上行", meter_up, 0x0003, 1, ("转发数据(抄表结果)",)))

    # 从 build_app_cases 内部复刻：事件地址方式/即装即采、查询注册上行、开始升级上行、
    # 查询升级状态上行、查询站点信息上行、台区告知/结果、ID上行、分钟配置上行、分钟读取上行
    def event_payload(dir_bit, func_low2, func_high4, evt, data_len):
        b0, b1 = hdr_bytes(12, extra_high_nibble=(dir_bit | (1 << 1) | (func_low2 << 2)))
        b2 = ((data_len & 0x0F) << 4) | (func_high4 & 0x0F)
        b3 = (data_len >> 4) & 0xFF
        return bytes([b0, b1, b2, b3, 0x01, 0x00]) + bytes(range(1, 7)) + evt

    mem_addr = bytes(range(1, 7))
    addr_evt = bytes([0x03, 0x01, 0x00]) + mem_addr + bytes([0x00])
    extra_cases.append(("0x0008 上行地址方式",
                        event_payload(1, 1, 0, addr_evt, len(addr_evt)),
                        0x0008, 1, ("STA主动上报(电表触发)", "电表1", "停电")))
    imm_evt = (bytes([0x33]) + bytes(range(1, 7)) + bytes([0x02, 4]) + b"DDZY"
               + bytes([1, 6]) + bytes(range(1, 7)) + bytes([4]) + b"DDZY" + bytes([3]))
    extra_cases.append(("0x0008 上行即装即采",
                        event_payload(1, 1, 0, imm_evt, len(imm_evt)),
                        0x0008, 1, ("即装即采(设备信息)", "设备描述符", "下挂设备1")))

    b0, b1 = hdr_bytes(36, extra_high_nibble=0x01)
    qup = (bytes([b0, b1, 1, 2]) + bytes(range(1, 7)) + bytes(range(11, 17))
           + bytes([1, 0, 0, 0]) + bytes(4) + bytes(range(21, 27))
           + bytes(range(31, 37)))
    extra_cases.append(("0x0011 上行", qup, 0x0011, 1,
                        ("状态字段", "STA正在搜表", "电能表数量", "II型采集器")))
    b0, b1 = hdr_bytes(4, extra_high_nibble=0x13)  # dir=1, confirm=1
    extra_cases.append(("0x0020 上行", bytes([b0, b1, 0x42, 0x00]), 0x0020, 1,
                        ("方向位", "上行", "确认位", "确认")))
    b0, b1 = hdr_bytes(8)
    extra_cases.append(("0x0030 上行",
                        bytes([b0, b1, 0, 0]) + (9).to_bytes(4, "little"),
                        0x0030, 1, ("开始升级结果码", "成功", "升级ID")))
    b0, b1 = hdr_bytes(12, extra_high_nibble=0x02)
    extra_cases.append(("0x0034 上行",
                        bytes([b0, b1]) + (5).to_bytes(2, "little")
                        + (0).to_bytes(4, "little") + (9).to_bytes(4, "little")
                        + b"\x01\x02", 0x0034, 1,
                        ("升级状态", "接收完成态", "位图", "2字节")))
    b0, b1 = hdr_bytes(8)
    site_up = (bytes([b0, b1, 0, 2]) + (9).to_bytes(4, "little")
               + bytes([0x00, 2]) + b"AB" + bytes([0x04, 4])
               + (1024).to_bytes(4, "little"))
    extra_cases.append(("0x0036 上行", site_up, 0x0036, 1,
                        ("升级ID", "AB", "1024字节")))

    b0, b1 = hdr_bytes(12)
    extra_cases.append(("0x00A1 采集启动",
                        bytes([b0, b1, 0x01, 0x00]) + bytes(range(1, 7))
                        + bytes([0x01, 0x01]) + (1000).to_bytes(4, "little")
                        + bytes([15, 3, 1, 0]), 0x00A1, 0,
                        ("起始NTB", "采集周期", "采集数量")))
    dt_tell = (bytes([b0, b1, 0x01, 0x00]) + bytes(range(1, 7))
               + bytes([0x03, 0x03]) + bytes([0x02, 0x31, 0, 1])
               + (2000).to_bytes(4, "little") + bytes([0, 0, 0, 1]) + b"\xE8\x03"
               + (3000).to_bytes(4, "little") + bytes([0, 0, 0, 1]) + b"\xD0\x07")
    extra_cases.append(("0x00A1 特征告知", dt_tell, 0x00A1, 0,
                        ("台区特征信息序列1-", "起始采集NTB2", "台区特征信息序列2-")))
    dt_res = (bytes([b0, b1, 0x01, 0x00]) + bytes(range(1, 7))
              + bytes([0x03, 0x05]) + (0x1234).to_bytes(2, "little")
              + bytes([1, 1]) + bytes(range(1, 7)))
    extra_cases.append(("0x00A1 判别结果", dt_res, 0x00A1, 0,
                        ("台区识别结果", "是本台区", "正确隶属CCO地址")))

    b0, b1 = hdr_bytes(4, extra_high_nibble=0x03)
    chip = (b"\x01\x02\x9C" + b"\x01\xC1\xFB" + bytes([0x03])
            + b"\x10\x20" + b"\x30\x40" + b"\x11\x22\x33\x44\x55" + bytes(8))
    extra_cases.append(("0x00A2 上行芯片ID",
                        bytes([b0, b1, 0x01, 0x00, 24]) + chip + bytes([0x03]),
                        0x00A2, 1, ("芯片ID固定标识1", "✓ 01 02 9C", "双模通信单元")))
    b0, b1 = hdr_bytes(4, extra_high_nibble=0x05)  # dir=1, id_type=2
    extra_cases.append(("0x00A2 上行模块ID",
                        bytes([b0, b1, 0x01, 0x00, 11]) + b"\xAA" * 11 + bytes([0x02]),
                        0x00A2, 1, ("模块ID", "11字节")))

    b0, b1 = hdr_bytes(15)
    extra_cases.append(("0x00E2 上行",
                        bytes([b0, b1]) + (1).to_bytes(4, "little")
                        + bytes(range(1, 7)) + bytes([3, 0x01, 15]),
                        0x00E2, 1, ("结果", "设置成功", "采集周期")))
    b0, b1 = hdr_bytes(23, extra_high_nibble=0x01)
    extra_cases.append(("0x00E3 上行",
                        bytes([b0, b1]) + (1).to_bytes(4, "little")
                        + bytes([0x03]) + bytes(range(1, 7)) + bytes([3])
                        + bytes([0x30, 0x12, 0x06, 0x27, 0x01, 0x26])
                        + bytes([2]) + (3).to_bytes(2, "little") + b"\xA1\xA2\xA3",
                        0x00E3, 1,
                        ("响应结果", "响应成功", "报文条数", "数据长度", "数据内容")))

    for name, payload, biz_id, direction, expects in extra_cases:
        rows = gwc.parse_command_payload(payload, biz_id, direction, 0x11, 0)
        txt = table_text(rows)
        check(f"方向/分支样例 {name}",
              all(e in txt for e in expects), f"txt={txt[:160]}")

    # 方向位推断
    check("方向: 抄表 byte7 bit0", gwc.detect_app_direction(meter_up, 0x0001) == 1
          and gwc.detect_app_direction(bytes([0x01, 0x02, 0x32, 0x00, 1, 0, 5, 0]), 0x0001) == 0)
    check("方向: 事件 表10", gwc.detect_app_direction(
        event_payload(1, 1, 0, evt_bitmap := bytes([0x01, 1, 0, 1]), 4), 0x0008) == 1)
    check("方向: 确认/否认 表17",
          gwc.detect_app_direction(bytes([0x01, 0x11, 0, 0]), 0x0020) == 1)
    check("方向: 台区 表29",
          gwc.detect_app_direction(bytes([0x01, 0x13, 0, 0]), 0x00A1) == 1)
    check("方向: 查询ID 表38/39",
          gwc.detect_app_direction(bytes([0x01, 0x13, 0, 0]), 0x00A2) == 1)
    check("方向: 分钟读取 表45/46",
          gwc.detect_app_direction(bytes([0x01, 0x15, 0, 0]), 0x00E3) == 1)
    check("方向: 查询注册 hdr_len=20/36",
          gwc.detect_app_direction(qup, 0x0011) == 1
          and gwc.detect_app_direction(bytes([0x01, 0x05] + [0] * 18), 0x0011) == 0)
    check("方向: 开始升级 hdr_len=20/8",
          gwc.detect_app_direction(bytes([0x01, 0x05] + [0] * 18), 0x0030) == 0
          and gwc.detect_app_direction(bytes([0x01, 0x02] + [0] * 6), 0x0030) == 1)
    check("方向: 查询升级状态 len=12/14",
          gwc.detect_app_direction(bytes(12), 0x0034) == 0
          and gwc.detect_app_direction(bytes(14), 0x0034) == 1)
    check("方向: 查询站点信息 hdr_len=4/8",
          gwc.detect_app_direction(site_up, 0x0036) == 1
          and gwc.detect_app_direction(bytes([0x01, 0x01, 0, 0]), 0x0036) == 0)
    check("方向: 分钟配置 hdr_len=16/15",
          gwc.detect_app_direction(bytes([0x01, 0x04] + [0] * 14), 0x00E2) == 0
          and gwc.detect_app_direction(bytes([0xC1, 0x03] + [0] * 13), 0x00E2) == 1)

    # 端口 0x11/0x12/0x1A
    for port, name in ((0x11, "抄表业务"), (0x12, "升级业务"), (0x1A, "鉴权安全")):
        tbl = parser.parse_to_table(app_frame(0x0004, time_sync_payload(), port=port),
                                    parse_level="app")
        check(f"端口 0x{port:02X} -> {name}", has_field(tbl, "报文端口号", name))
    tbl = parser.parse_to_table(app_frame(0x0004, time_sync_payload(), port=0x99),
                                parse_level="app")
    check("未知端口 0x99 仍按业务ID解析", has_field(tbl, "报文端口号", "0x99")
          and has_field(tbl, "校时数据"))

    # 安全机制 0~3
    sec_names = ["明文传输", "数据机密性保护", "数据完整性保护", "数据全面保护"]
    for sec in range(4):
        tbl = parser.parse_to_table(
            app_frame((sec << 12) | 0x0004, time_sync_payload()), parse_level="app")
        check(f"安全机制 {sec} -> {sec_names[sec]}",
              has_field(tbl, "安全机制", sec_names[sec]))
        check(f"安全机制 {sec} 保护提示",
              has_field(tbl, "⚠ 安全保护") == (sec != 0))
        check(f"安全机制 {sec} 仍解析业务数据", has_field(tbl, "校时数据"))

    # 表外业务 ID
    tbl = parser.parse_to_table(app_frame(0x0347, b"\x00\x00\x00\x00"), parse_level="app")
    check("表外业务ID给出依据", has_field(tbl, "未识别的业务数据(0x347)")
          and "未在本规范报文ID表中定义" in table_text(tbl))

    # 短输入稳定性（全 28 ID）
    safe = True
    for biz_id in sorted(gwc._COMMAND_PARSERS):
        for n in (0, 1, 2, 3, 4, 5, 7, 8, 11, 12):
            raw = bytes(range(n))
            for direction in (0, 1):
                ok, err = no_throw(gwc.parse_command_payload, raw, biz_id,
                                   direction, 0x11, 0)
                if not ok:
                    safe = False
                    print(f"    0x{biz_id:04X} n={n} dir={direction}: {err}")
                    break
            if not safe:
                break
        if not safe:
            break
    check("28 个业务 ID 任意短输入均不抛异常", safe)


# ══════════════════════════════════════════════════════════════
# 6. 1.2 检测扩展命令
# ══════════════════════════════════════════════════════════════

def ext_payload(mode, cfg=0, proto=0, b4=0, b5=0, data=b""):
    b0 = 0x01 | ((6 & 0x03) << 6)
    b1 = (mode << 4) | ((6 >> 2) & 0x0F)
    b2 = (proto & 0x0F) | ((cfg & 0x0F) << 4)
    b3 = (cfg >> 4) & 0xFF
    return bytes([b0, b1, b2, b3, b4, b5]) + data


def full_sec_data():
    return bytes([1, 0xAA, 1, 0xBB, 1, 0xCC, 1, 0xDD, 1, 0xEE,
                  2, 0x00, 0xFF, 0xFF])


def test_ext_modes():
    section("6. 1.2 检测扩展命令")
    parse = gwc._parse_comm_test

    for mode in (1, 2):
        r = parse(ext_payload(mode, cfg=0), 0, 0)
        check(f"模式{mode} 配置值0提示", has_field(r, "模式持续时间/配置值", "文档要求填0"))
        r = parse(ext_payload(mode, cfg=5), 0, 0)
        check(f"模式{mode} 非0保留", has_field(r, "模式持续时间/配置值", "非0，保留/异常"))

    for mode in (3, 4, 5, 9, 10, 11, 12, 13):
        r = parse(ext_payload(mode, cfg=30, b4=0, b5=0), 0, 0)
        check(f"模式{mode} 持续时间 30分钟", has_field(r, "模式持续时间/配置值", "30分钟"))
    r = parse(ext_payload(3, cfg=121), 0, 0)
    check("持续时间>120 超限提示", has_field(r, "模式持续时间/配置值", "超限"))

    # 模式6 频段 0~6 与保留
    for val, band in ((0, "1.953~11.96MHz"), (1, "2.441~5.615MHz"),
                      (2, "0.781~2.930MHz"), (3, "1.758~2.930MHz"),
                      (4, "0.781~5.615MHz"), (5, "0.781~11.96MHz"),
                      (6, "6.08~11.962MHz")):
        r = parse(ext_payload(6, cfg=val), 0, 0)
        check(f"模式6 频段{val}", has_field(r, "频段值", band))
    r = parse(ext_payload(6, cfg=7), 0, 0)
    check("模式6 保留频段值", has_field(r, "频段值", "保留(7)") and
          not has_field(r, "无线信道号"))

    # 模式7 ToneMask
    for val in range(4):
        r = parse(ext_payload(7, cfg=val), 0, 0)
        check(f"模式7 ToneMask{val}", has_field(r, "目标ToneMask", f"频段{val} ToneMask配置"))
    r = parse(ext_payload(7, cfg=9), 0, 0)
    check("模式7 保留值", has_field(r, "目标ToneMask", "保留(9)"))

    # 模式8 无线信道
    r = parse(ext_payload(8, cfg=1 | (36 << 4)), 0, 0)
    check("模式8 Option+信道", has_field(r, "Option值", "Option 1")
          and has_field(r, "无线信道号", "信道 36"))

    # 模式12 MCS
    r = parse(ext_payload(12, cfg=60, b4=0x50, b5=0x93), 0, 0)
    check("模式12 PHR_MCS=5", has_field(r, "PHR_MCS", "MCS 5"))
    check("模式12 PSDU_MCS=3", has_field(r, "PSDU_MCS", "MCS 3"))
    check("模式12 PbSIZE=9", has_field(r, "PbSIZE", "9"))

    # 模式13 安全测试：1~12 全模式 + 表4 六段
    for sec_mode in range(1, 13):
        r = parse(ext_payload(13, cfg=10, b4=sec_mode,
                              data=full_sec_data()), 0, 0)
        check(f"模式13 安全模式{sec_mode}",
              has_field(r, "安全测试模式", gwc._EXT_SEC_MODES[sec_mode])
              and has_field(r, "密钥/MAC(TAG)/哈希结果/验签结果", "1字节")
              and has_field(r, "随机数/明文/密文", "2字节"))

    # 紧凑子集布局
    r = parse(ext_payload(13, cfg=10, b4=2, data=bytes([4, 0, 0xDE, 0xAD, 0xBE, 0xEF])),
              0, 0)
    check("模式13 仅随机数", has_field(r, "随机数/明文/密文", "4字节")
          and not has_field(r, "数据不足"))
    r = parse(ext_payload(13, cfg=10, b4=8,
                          data=bytes([1, 0xAA, 1, 0xBB, 2, 0, 0xCC, 0xDD])), 0, 0)
    check("模式13 密钥+IV+密文", has_field(r, "密钥/MAC(TAG)/哈希结果/验签结果", "1字节")
          and has_field(r, "IV/公钥x", "1字节")
          and has_field(r, "随机数/明文/密文", "2字节"))

    # 模式14 保留
    r = parse(ext_payload(14, cfg=0x123), 0, 0)
    check("模式14 保留", has_field(r, "测试模式/配置操作", "保留(14)")
          and has_field(r, "配置值", "保留测试模式(14)"))

    # 模式15 数据域
    def ng(sub, data):
        return parse(ext_payload(15, cfg=len(data), proto=sub, data=data), 0, 0)

    r = ng(1, bytes([5, 2, 3, 4]))
    check("模式15/1 信道探测帧", has_field(r, "子载波组", "5")
          and has_field(r, "TF符号数", "2") and has_field(r, "FCH符号数", "3")
          and has_field(r, "训练序列频段", "4"))
    r = ng(2, bytes([1, 2, 3, 4, 3]) + b"\xAA\xBB\xCC")
    check("模式15/2 被动信道探测", has_field(r, "TF位置", "数据载荷之前")
          and has_field(r, "Payload长度", "3字节") and has_field(r, "Payload数据", "3字节"))
    for sub in (3, 4):
        r = ng(sub, b"\x01\x02")
        check(f"模式15/{sub} 无数据域定义", has_field(r, "数据域", "无数据域定义"))

    r = ng(5, bytes([1, 2, 0x00, 0xE4]))
    check("模式15/5 比特加载表", has_field(r, "参数表类型", "比特加载表")
          and has_field(r, "子载波段个数", "1段")
          and has_field(r, "子载波段0", "不使用 | BPSK | QPSK | 16QAM"))
    r = ng(5, bytes([2, 2, 0x00, 0x05]))
    check("模式15/5 子载波选择表", has_field(r, "参数表类型", "子载波选择表")
          and has_field(r, "子载波段0", "使用子载波组: 0,2"))
    r = ng(5, bytes([9, 2, 0xAA, 0xBB]))
    check("模式15/5 未知表类型原样显示", has_field(r, "参数表内容", "2字节"))

    r = ng(6, bytes([1]))
    check("模式15/6 信标机制切换",
          has_field(r, "信标机制", "组网完成后立即切换到竞争机制"))

    ublk = bytes([2, 0x23, 0x51, 0x32, 0x04])
    r = ng(7, bytes([1, 4, 0x45]) + ublk + ublk + b"\xAA\xBB\xCC\xDD")
    check("模式15/7 发送模式", has_field(r, "发送模式", "强制OFDMA机制发送"))
    check("模式15/7 用户0 TEI", has_field(r, "用户0 TEI", "TEI=291"))
    check("模式15/7 用户0 TMI", has_field(r, "用户0 TMI", "TMI=37"))
    check("模式15/7 用户0 RU", has_field(r, "用户0 频段(RU)", "RU=67"))
    check("模式15/7 用户0 Payload", has_field(r, "用户0 Payload", "2字节"))
    check("模式15/7 用户1 Payload", has_field(r, "用户1 Payload", "2字节"))

    r = ng(7, bytes([0, 4, 0x45]) + ublk + ublk + b"\xAA\xBB\xCC")
    check("模式15/7 payload 不可整除原样显示",
          has_field(r, "用户Payload(原始剩余数据)", "3字节"))
    r = ng(7, bytes([0, 4, 0x45, 1, 2, 3]))
    check("模式15/7 用户参数截断提示", has_field(r, "用户0参数(数据不足)"))
    r = ng(7, bytes([0, 4, 0x05]) + ublk)  # 1 用户，无剩余 payload
    check("模式15/7 单用户无payload", has_field(r, "用户0 TF符号数", "2"))

    teis = bytes([0x11, 0x21, 0x22, 0x33, 0x43, 0x44])
    for sub in (8, 9):
        r = ng(sub, teis)
        check(f"模式15/{sub} 指定4个TEI",
              has_field(r, "TEI1", "273") and has_field(r, "TEI2", "546")
              and has_field(r, "TEI3", "819") and has_field(r, "TEI4", "1092"))
    r = ng(0, b"\x01")
    check("模式15 保留子模式0", has_field(r, "数据域(保留模式)"))
    r = ng(10, b"\x01")
    check("模式15 保留子模式10", has_field(r, "数据域(保留模式)"))

    # 模式5 与 MME 表100/101 映射对齐
    rows_ext = []
    gwc._parse_bitloading_table(rows_ext, bytes([0x00, 0xE4]), 0)
    rows_mme = []
    gwm._parse_sat_bitload_table(bytes([0x00, 0xE4]), 0, rows_mme)
    v_ext = [row[2] for row in rows_ext if "子载波段0" in str(row[0])]
    v_mme = [row[2] for row in rows_mme if "子载波段0" in str(row[0])]
    check("模式5 比特加载表与表101 对齐", v_ext == v_mme == ["不使用 | BPSK | QPSK | 16QAM"],
          f"ext={v_ext} mme={v_mme}")
    rows_ext = []
    gwc._parse_subcarrier_table(rows_ext, bytes([0x00, 0x05]), 0)
    rows_mme = []
    gwm._parse_sat_select_table(bytes([0x00, 0x05]), 0, rows_mme)
    v_ext = [row[2] for row in rows_ext if "子载波段0" in str(row[0])]
    v_mme = [row[2] for row in rows_mme if "子载波段0" in str(row[0])]
    check("模式5 子载波选择表与表100 对齐", v_ext == v_mme == ["使用子载波组: 0,2"],
          f"ext={v_ext} mme={v_mme}")

    # 短输入/截断全模式不抛异常
    safe = True
    for mode in list(range(1, 16)):
        full = ext_payload(mode, cfg=30, proto=1, b4=1, b5=0x12,
                           data=bytes([1, 2, 3, 4, 5, 6]))
        for n in range(0, min(len(full), 9)):
            ok, err = no_throw(parse, full[:n], 0, 0)
            if not ok:
                safe = False
                print(f"    mode={mode} n={n}: {err}")
                break
        if not safe:
            break
    check("模式1~15 截断输入均不抛异常", safe)

    safe = True
    for sub in range(0, 11):
        for data in (b"", b"\x01", b"\x01\x02", b"\x01\x02\x03"):
            ok, err = no_throw(parse, ext_payload(15, cfg=len(data), proto=sub, data=data),
                               0, 0)
            if not ok:
                safe = False
                print(f"    ng_sub={sub} data={data!r}: {err}")
                break
        if not safe:
            break
    check("模式15 子模式0~10 短数据均不抛异常", safe)
    check("扩展命令头不足6字节可读提示",
          has_field(parse(ext_payload(3, cfg=30)[:5], 0, 0), "数据不足(扩展命令头)"))


# ══════════════════════════════════════════════════════════════
# 7. 解析级别与入口判据
# ══════════════════════════════════════════════════════════════

def test_parse_levels_and_entries():
    section("7. 解析级别与入口判据")
    parser = gwp.GWNewGenParser()

    full = make_full_frame(version=1)
    fc_only = full[:16]
    mac_only_data = full[17:17 + 16 + 14 + 4]
    pb_only_data = full[16:]
    app_data = full[33:33 + 14]

    # auto
    r = parser.parse_to_table(full)
    check("auto: FC", has_field(r, "帧控制(FC)"))
    check("auto: PBH", has_field(r, "物理块头(PBH)", "序列号=0"))
    check("auto: 标准MAC头", has_field(r, "MAC帧头(标准)"))
    check("auto: 应用层校时", has_field(r, "报文ID", "校时") and has_field(r, "校时数据"))
    check("auto: ICV", has_field(r, "完整性校验(ICV)", "校验通过"))
    check("auto: PBCS 行", has_field(r, "PBCS(CRC-24)"))

    # fc_only / fc_pb / fc_mac
    r = parser.parse_to_table(full, parse_level="fc_only")
    check("fc_only: 只解析FC", has_field(r, "帧控制(FC)") and not has_field(r, "MAC帧头"))
    r = parser.parse_to_table(full, parse_level="fc_pb")
    check("fc_pb: 含MAC与业务", has_field(r, "MAC帧头(标准)") and has_field(r, "校时数据"))
    r = parser.parse_to_table(full, parse_level="fc_mac")
    check("fc_mac: 含MAC头不含业务", has_field(r, "物理块头(PBH)")
          and has_field(r, "MAC帧头(标准)") and not has_field(r, "校时数据"))

    # mac_only
    r = parser.parse_to_table(mac_only_data, parse_level="mac_only")
    check("mac_only: 不剥PBH、含MAC与业务",
          has_field(r, "解析模式", "仅MAC帧")
          and has_field(r, "MAC帧头(标准)") and has_field(r, "校时数据"))
    check("mac_only: 源码不自动剥PBH（显式从0起）",
          not has_field(r, "物理块头(PBH)"))

    # pb_only 各类帧类型
    r = parser.parse_to_table(pb_only_data, parse_level="pb_only", frame_type=1)
    check("pb_only(SOF): PBH+MAC+业务", has_field(r, "物理块(PB)", "SOF帧")
          and has_field(r, "物理块头(PBH)") and has_field(r, "校时数据"))

    beacon = make_beacon(False, [be_entry(0x00, bytes(17))])
    r = parser.parse_to_table(beacon, parse_level="pb_only", frame_type=0)
    check("pb_only(信标): 无PBH解析信标载荷",
          has_field(r, "信标载荷") and not has_field(r, "物理块头(PBH)"))

    ack = bytes([0x00, 0x34, 0x02, 0x01, 0x02])
    r = parser.parse_to_table(ack, parse_level="pb_only", frame_type=2)
    check("pb_only(ACK): 确认类型/TEI/序列号列表",
          has_field(r, "确认类型") and has_field(r, "确认TEI", "564")
          and has_field(r, "序列号列表", "2字节"))

    net = bytes([0x01, 0x34, 0x12, 0xAA, 0xBB])
    r = parser.parse_to_table(net, parse_level="pb_only", frame_type=3)
    check("pb_only(NET): 网间类型/标识/协调数据",
          has_field(r, "网间类型") and has_field(r, "网间标识", "0x1234")
          and has_field(r, "协调数据", "2字节"))

    r = parser.parse_to_table(ack, parse_level="pb_only", frame_type=9)
    check("pb_only 未知帧类型提示", has_field(r, "物理块(PB)", "未知(9)")
          and has_field(r, "未知帧类型"))

    # app
    r = parser.parse_to_table(app_data, parse_level="app")
    check("app: 应用层直解", has_field(r, "报文ID", "校时") and has_field(r, "校时数据"))
    check("app: 不出现FC", not has_field(r, "帧控制(FC)"))
    r = parser.parse_to_table(full, parse_level="app")
    check("app: 完整MPDU自动剥FC并解析业务",
          not has_field(r, "推测解析") and has_field(r, "校时数据"))

    # HRF 通道
    full_hrf = make_full_frame(version=1, channel="hrf")
    r = parser.parse_to_table(full_hrf, channel="hrf")
    check("channel=hrf: 表18 MCS", has_field(r, "MCS") and has_field(r, "校时数据"))
    r = parser.parse_to_table(full_hrf)
    check("channel=plc(默认): 不按HRF表18解析", not has_field(r, "MCS"))

    # _looks_like_fc
    check("_looks_like_fc: 合法FCCS", gwp._looks_like_fc(fc_only))
    check("_looks_like_fc: 16B结构特征",
          gwp._looks_like_fc(make_fc(1, bytes(9), valid_fccs=False)))
    check("_looks_like_fc: 更长且FCCS错误 -> False",
          not gwp._looks_like_fc(make_fc(1, bytes(9), valid_fccs=False) + b"\x00" * 8))

    # 裸 MME 与 FC/MMTYPE 撞车
    hb_content = bytes([0x11, 0x01, 0x22, 0x02, 5, 0, 1, 0, 0x03])
    bare_mme = mme_frame(0x0007, hb_content)
    r = parser.parse_to_table(bare_mme)
    check("裸MME: 识别为管理消息", has_field(r, "管理消息类型(MMTYPE)", "0x0007")
          and not has_field(r, "帧控制(FC)"))

    fc_collision = make_fc(1, bytes(9), nid=0, valid_fccs=False)
    # 保证首4字节为 01 00 00 00（与 MMTYPE 0x0001 撞车）
    check("FC撞车样例首4字节=01 00 00 00", fc_collision[:4] == b"\x01\x00\x00\x00")
    r = parser.parse_to_table(fc_collision)
    check("FC撞车: 不被吞成MME", has_field(r, "帧控制(FC)")
          and not has_field(r, "MMTYPE"))
    r = parser.parse_to_table(fc_collision, parse_level="fc_only")
    check("fc_only 契约: 不先嗅探MME", has_field(r, "帧控制(FC)")
          and not has_field(r, "MMTYPE"))

    # 完整 app 解析误判守卫：data[3]==0 且像 FC 时不走应用层
    fake_fc_app = make_fc(1, bytes(9)) + b"\x00\x00\x00\x40"
    r = parser.parse_to_table(fake_fc_app, parse_level="app")
    check("app 级别: 像FC的输入不被误当应用层",
          not has_field(r, "报文端口号"), table_text(r)[:120])

    # HDC 1.0 / 2.0 标准MAC头
    def fc_mac_frame(version, agg, frame_seq, link):
        fc = make_fc(1, bytes([0x11, 0x01 | (2 << 4), 0x22] + [0] * 6),
                     version=version)
        mac = make_std_mac(48, 0, src=0x111, dst=0x222, agg=agg,
                           frame_seq=frame_seq, link=link)
        return fc + b"\x80" + mac

    r = parser.parse_to_table(fc_mac_frame(0, 1, 0x123, 0x22), parse_level="fc_mac")
    check("HDC1.0: 协议版本判定", has_field(r, "协议版本判定", "HDC 1.0"))
    check("HDC1.0: 保留(D5)", has_field(r, "保留(D5)"))
    check("HDC1.0: 保留(帧序号位)", has_field(r, "保留(帧序号位)"))
    check("HDC1.0: 保留(链路标识位)", has_field(r, "保留(链路标识位)"))
    check("HDC1.0: 不显示HDC2.0语义",
          not has_field(r, "聚合MAC帧标志") and not has_field(r, "发送帧序号")
          and not has_field(r, "链路标识符"))

    r = parser.parse_to_table(fc_mac_frame(1, 1, 0x123, 0x22), parse_level="fc_mac")
    check("HDC2.0: 协议版本判定", has_field(r, "协议版本判定", "HDC 2.0"))
    check("HDC2.0: 聚合帧标志", has_field(r, "聚合MAC帧标志", "聚合帧"))
    check("HDC2.0: 发送帧序号", has_field(r, "发送帧序号", "291"))
    check("HDC2.0: 链路标识符", has_field(r, "链路标识符", "普通数据"))

    # HDC 1.0 / 2.0 单跳MAC头
    hop1 = bytes([0x01, 0x01, 0x00, 0x00])
    r = parser.parse_to_table(hop1, parse_level="mac_only", std_version=0)
    check("HDC1.0 单跳: 消息类型1=保留", has_field(r, "消息类型", "保留(1)"))
    check("HDC1.0 单跳: byte3 D7保留", has_field(r, "保留(D7)"))
    r = parser.parse_to_table(hop1, parse_level="mac_only", std_version=1)
    check("HDC2.0 单跳: 消息类型1=载波发现列表",
          has_field(r, "消息类型", "载波发现列表报文"))
    check("HDC2.0 单跳: 聚合标志", has_field(r, "聚合MAC帧标志", "非聚合帧"))
    for mtype, expect in ((0, "无线发现列表报文"), (1, "载波发现列表报文"),
                          (2, "保留(2)"), (127, "保留(127)"),
                          (128, "应用层报文"), (129, "IPV4报文")):
        r = parser.parse_to_table(bytes([0x01, mtype, 0x00, 0x00]),
                                  parse_level="mac_only")
        check(f"表3 单跳消息类型 {mtype} -> {expect}", has_field(r, "消息类型", expect))

    # 标准MAC 15/16字节固定头判别 + MAC地址标志12B
    msdu = app_frame(0x0004, time_sync_payload())
    icv = (zlib.crc32(msdu) & 0xFFFFFFFF).to_bytes(4, "little")
    m15 = make_std_mac(48, len(msdu), fixed=15) + msdu + icv
    m16 = make_std_mac(48, len(msdu), fixed=16) + msdu + icv
    check("_detect_std_fixed_len: 15字节设备", parser._detect_std_fixed_len(m15, 0) == 15)
    check("_detect_std_fixed_len: 16字节文档值", parser._detect_std_fixed_len(m16, 0) == 16)
    m_addr = make_std_mac(48, len(msdu), mac_addr_flag=1, fixed=16)
    check("MAC地址标志=1 -> 头长 16+12=28",
          parser._get_mac_header_length(m_addr + msdu, 0) == 28)

    # 表3 单跳 MSDU 分派
    disc_plc = bytes(range(1, 7)) + bytes([1]) + bytes([0x00, 23]) + bytes(23)
    disc_plc = bytearray(disc_plc)
    disc_plc[9] = 0x34  # 站点属性 TEI 低字节
    r = gwm.parse_singlehop_msdu(bytes(disc_plc), 0, 1)
    check("表3/表56 单跳消息1=载波发现列表", has_field(r, "载波发现列表报文")
          and has_field(r, "站点属性") == False and has_field(r, "代理BRU SNR信息"))
    r = gwm.parse_singlehop_msdu(bytes(disc_plc), 0, 0)
    check("表3/表84 单跳消息0=无线发现列表", has_field(r, "无线发现列表报文"))
    r = gwm.parse_singlehop_msdu(bytes([0xAA, 0xBB]), 0, 129)
    check("表3 单跳消息129=IPv4 原始载荷", has_field(r, "IPv4报文", "2字节"))
    r = gwm.parse_singlehop_msdu(bytes([0xAA, 0xBB]), 0, 5)
    check("表3 单跳消息2~127保留", has_field(r, "单跳消息(类型5)"))

    # 短帧/截断不抛异常
    safe = True
    for n in range(0, len(full)):
        for level in ("auto", "fc_only", "fc_pb", "fc_mac", "mac_only", "pb_only", "app"):
            kwargs = {"frame_type": 1} if level == "pb_only" else {}
            ok, err = no_throw(parser.parse_to_table, full[:n], parse_level=level,
                               **kwargs)
            if not ok:
                safe = False
                print(f"    level={level} n={n}: {err}")
                break
        if not safe:
            break
    check("完整帧逐前缀 × 7 种解析级别均不抛异常", safe)

    r = parser.parse_to_table(b"")
    check("空输入返回失败行", has_field(r, "解析失败", "帧数据过短"))
    r = parser.parse_to_table(bytes([0x11, 0x04]), parse_level="app")
    check("app <4B 给可读失败", has_field(r, "解析失败", "4 字节"))

    # 非app且非MPDU的 app 输入仍标注推测解析
    r = parser.parse_to_table(bytes([0xAB, 0xCD, 0xEF, 0x12]), parse_level="app")
    check("app 兜底标注推测解析", has_field(r, "解析模式", "推测解析"))


def main():
    test_matrix_and_registries()
    test_fc_efc_hrf()
    test_beacon_tables()
    test_mme_all_types()
    test_app_28_ids()
    test_ext_modes()
    test_parse_levels_and_entries()
    print(f"\n=== 通过 {passed} / 失败 {failed} ===")
    sys.stdout.flush()
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
