# -*- coding: utf-8 -*-
"""国网新一代双模通信互联互通协议 解析器测试"""

import _path_setup  # noqa: E402

import sys
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
from pathlib import Path
# 项目根由 _path_setup 提供，此处不再依赖 __file__

from gw_new_gen_parser import GWNewGenParser, _crc24_mpdu

passed = 0
failed = 0

def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  [✅] {name}")
    else:
        failed += 1
        print(f"  [❌] {name} {detail}")


def test_app_after_fc():
    """应用层紧跟FC(无MAC帧头)"""

    print("Test: 应用层紧跟FC")
    parser = GWNewGenParser()
    # 业务数据: version=1, hdr_len=8, data_len=8
    # 编码: b2低4位=data_len低位=8, b3低4位=data_len高位=0 → data_len=(0<<4)|8=8
    frame = bytes([
        # FC 16字节
        0x11,0x00,0x01,0x00,0x00,0x00,0x00,0x00,
        0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,
        # 应用层(offset 16): port=0x11, msg_id=0x0001(LE:01 00), control=0x00
        0x11,0x01,0x00,0x00,
        # 业务数据: b0=0x41(ver=1,hdr_h=1) b1=0x08(hdr_l=8)
        # b2=0xF3(proto=3,data_len低=F) b3=0x03(data_len高=3) → data_len=0x3F=63
        0x41,0x08,0xF3,0x03,0x42,0x0D,0x23,0x05,
        # 转发数据(8字节)
        0x68,0xAA,0xAA,0xAA,0xAA,0xAA,0xAA,0x16,
    ])
    r = parser.parse_to_table(frame)
    check("解析结果非空", len(r) > 0)
    len_rows = [row for row in r if "转发数据长度" in row[0]]
    check("找到转发数据长度", len(len_rows) > 0)
    if len_rows:
        check("数据长度=63字节", "63" in len_rows[0][2], f"got: {len_rows[0][2]}")
    port_rows = [row for row in r if "报文端口号" in row[0]]
    check("报文端口号=抄表业务", len(port_rows) > 0 and "抄表" in port_rows[0][2])


def test_false_positive_rejection():
    """假阳性拒绝: MAC头中含类似port+msg_id的字节"""
    print("\nTest: 假阳性拒绝")
    parser = GWNewGenParser()
    # 假阳性区域: 11 01 00 01 (port=0x11, msg_id=0x0001, control=0x01≠0)
    # 真正应用层(offset 20): port=0x11, msg_id=0x0001, control=0x00
    # 业务数据: version=1, hdr_len=8, proto=3, data_len=8
    frame = bytes([
        # FC 16字节
        0x11,0x00,0x01,0x00,0x00,0x00,0x00,0x00,
        0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,
        # 假阳性区域: 11 01 00 01 (control=0x01≠0)
        0x11,0x01,0x00,0x01,
        # 真正应用层(offset 20): port=0x11, msg_id=0x0001, control=0x00
        0x11,0x01,0x00,0x00,
        # 业务数据: version=1, hdr_len=8, data_len=63
        # b2=0xF3(proto=3,data_len低=F), b3=0x03(data_len高=3) → 0x3F=63
        0x41,0x08,0xF3,0x03,0x42,0x0D,0x23,0x05,
        # 转发数据(8字节示例)
        0x68,0x11,0x22,0x33,0x44,0x55,0x66,0x16,
    ])
    r = parser.parse_to_table(frame)
    len_rows = [row for row in r if "转发数据长度" in row[0]]
    check("找到转发数据长度", len(len_rows) > 0)
    if len_rows:
        check("数据长度=63字节(非3843)", "63" in len_rows[0][2], f"got: {len_rows[0][2]}")
    port_rows = [row for row in r if "报文端口号" in row[0]]
    check("只找到1个应用层", len(port_rows) == 1, f"found {len(port_rows)}")


def test_hcs_pb_app():
    """HCS(3B)+PB(1B)+应用层(无MAC帧头)"""
    print("\nTest: HCS+PB+应用层")
    parser = GWNewGenParser()
    frame = bytes([
        # FC 16字节
        0x11,0x03,0x00,0x00,0x01,0x32,0xF3,0x03,
        0x42,0x0D,0x23,0x05,0x68,0x3D,0x00,0x43,
        # HCS(3B)+PB(1B) - 含假阳性0x11但后续验证不通过
        0xAB,0x11,0xCD,0x00,
        # 应用层(offset 20): port=0x11, msg_id=0x0001, control=0x00
        0x11,0x01,0x00,0x00,
        # 业务数据: version=1, hdr_len=8, data_len=63
        # b2=0xF3(proto=3,data_len低=F), b3=0x03(data_len高=3) → 0x3F=63
        0x41,0x08,0xF3,0x03,0x42,0x0D,0x23,0x05,
        # 转发数据(8字节示例)
        0x68,0x11,0x22,0x33,0x44,0x55,0x66,0x16,
    ])
    r = parser.parse_to_table(frame)
    len_rows = [row for row in r if "转发数据长度" in row[0]]
    check("找到转发数据长度", len(len_rows) > 0)
    if len_rows:
        check("数据长度=63字节", "63" in len_rows[0][2], f"got: {len_rows[0][2]}")
    port_rows = [row for row in r if "报文端口号" in row[0]]
    check("只找到1个应用层", len(port_rows) == 1, f"found {len(port_rows)}")


def test_mac_header_app():
    """完整MAC帧头(15B)+应用层"""
    print("\nTest: MAC帧头+应用层")
    parser = GWNewGenParser()
    frame = bytes([
        # FC 16字节
        0x11,0x00,0x01,0x00,0x00,0x00,0x00,0x00,
        0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,
        # MAC帧头(15字节) - byte1=0x11为假阳性端口但msg_id不匹配
        0x00,0x11,0x00,0x01,0x00,0x05,0x30,0x00,
        0x4B,0x00,0x00,0x22,0x00,0x00,0x22,
        # 应用层(offset 31): port=0x11, msg_id=0x0001, control=0x00
        0x11,0x01,0x00,0x00,
        # 业务数据: version=1, hdr_len=8, data_len=63
        # b2=0xF3(proto=3,data_len低=F), b3=0x03(data_len高=3) → 0x3F=63
        0x41,0x08,0xF3,0x03,0x42,0x0D,0x23,0x05,
        # 转发数据(8字节示例)
        0x68,0x11,0x22,0x33,0x44,0x55,0x66,0x16,
    ])
    r = parser.parse_to_table(frame)
    len_rows = [row for row in r if "转发数据长度" in row[0]]
    check("找到转发数据长度", len(len_rows) > 0)
    if len_rows:
        check("数据长度=63字节", "63" in len_rows[0][2], f"got: {len_rows[0][2]}")
    port_rows = [row for row in r if "报文端口号" in row[0]]
    check("只找到1个应用层", len(port_rows) == 1, f"found {len(port_rows)}")
    mac_rows = [row for row in r if "MAC帧头" in row[0]]
    check("找到MAC帧头解析", len(mac_rows) > 0)


def test_confirm_deny():
    """确认/否认报文(0x0020)"""
    print("\nTest: 确认/否认报文")
    parser = GWNewGenParser()
    frame = bytes([
        # FC 16字节
        0x11,0x00,0x01,0x00,0x00,0x00,0x00,0x00,
        0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,
        # 应用层: port=0x11, msg_id=0x0020(LE:20 00), control=0x00
        0x11,0x20,0x00,0x00,
        # 业务数据: version=1, hdr_len=4, dir=0, confirm=1, seq=0x0042
        0x41,0x04,0x42,0x00,
    ])
    r = parser.parse_to_table(frame)
    msg_rows = [row for row in r if "报文ID" in row[0]]
    check("报文ID=确认/否认", len(msg_rows) > 0 and "确认" in msg_rows[0][2])
    confirm_rows = [row for row in r if "确认位" in row[0]]
    check("找到确认位字段", len(confirm_rows) > 0)


def test_time_sync():
    """校时报文(0x0004)"""
    print("\nTest: 校时报文")
    parser = GWNewGenParser()
    frame = bytes([
        # FC 16字节
        0x11,0x00,0x01,0x00,0x00,0x00,0x00,0x00,
        0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,
        # 应用层: port=0x11, msg_id=0x0004(LE:04 00), control=0x00
        0x11,0x04,0x00,0x00,
        # 业务数据(表9): version=1, hdr_len=8, 保留1=0, 保留2=0, data_len=6
        0x01,0x02,0x60,0x00,
        # BCD时间: 2026-01-27 06:12:30
        0x30,0x12,0x06,0x27,0x01,0x26,
    ])
    r = parser.parse_to_table(frame)
    time_rows = [row for row in r if "校时数据" in row[0]]
    check("找到校时数据", len(time_rows) > 0)
    if time_rows:
        check("BCD时间含2026", "2026" in time_rows[0][2], f"got: {time_rows[0][2]}")


def test_msg_id_lookup():
    """报文ID/端口号查找"""
    print("\nTest: 报文ID查找")
    parser = GWNewGenParser()
    for msg_id, name in parser.MSG_IDS.items():
        assert name, f"报文ID 0x{msg_id:04X} 没有名称"
    check(f"报文ID: {len(parser.MSG_IDS)}个全部有描述", True)
    for port, name in parser.PORT_NAMES.items():
        assert name, f"端口号 0x{port:02X} 没有名称"
    check(f"端口号: {len(parser.PORT_NAMES)}个全部有描述", True)


def test_short_frame():
    """过短帧"""
    print("\nTest: 过短帧")
    parser = GWNewGenParser()
    result = parser.parse_to_table(bytes([0x10]))
    check("过短帧不崩溃", len(result) > 0)


def _fc_with_version(nibble):
    """构造 FC(16B), 字节12 D[7:4]=标准版本号 nibble"""
    return bytes([
        0x11, 0x00, 0x01, 0x00, 0x34, 0x02, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, (nibble << 4), 0x00, 0x00, 0x00,
    ])


def test_version_detection_row():
    """根据FC字节12标准版本号自动判定 HDC 1.0 / HDC 2.0"""
    print("\nTest: FC版本号自动判定")
    parser = GWNewGenParser()
    # nibble=0 -> HDC 1.0
    r0 = parser.parse_to_table(_fc_with_version(0) + bytes(8))
    v0 = [row for row in r0 if row[0] == "协议版本判定"]
    check("HDC1.0: 找到协议版本判定行", len(v0) > 0)
    if v0:
        check("HDC1.0: 版本名=HDC 1.0", v0[0][2] == "HDC 1.0", f"got: {v0[0][2]}")
    # nibble=1 -> HDC 2.0
    r1 = parser.parse_to_table(_fc_with_version(1) + bytes(8))
    v1 = [row for row in r1 if row[0] == "协议版本判定"]
    check("HDC2.0: 找到协议版本判定行", len(v1) > 0)
    if v1:
        check("HDC2.0: 版本名=HDC 2.0", v1[0][2] == "HDC 2.0", f"got: {v1[0][2]}")


def test_std_mac_header_versioning():
    """标准MAC帧头: HDC1.0下3处新增字段标为保留"""
    print("\nTest: 标准MAC帧头版本化")
    parser = GWNewGenParser()
    mac = bytes([
        0x00, 0x00, 0x00, 0x00,
        0x25,                    # byte4: 发送次数限值=5, D5=1
        0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00,
        0x00,                    # byte12
        0x05,                    # byte13 组网序列号
        0x00,                    # byte14 保留
        0x11,                    # byte15 链路标识符/保留
    ])
    # HDC 2.0
    r2 = parser._parse_mac_std_header(mac, 0, std_version=1)
    names2 = [row[0].strip() for row in r2]
    check("HDC2.0: 含聚合MAC帧标志", "聚合MAC帧标志" in names2)
    check("HDC2.0: 含链路标识符", "链路标识符" in names2)
    check("HDC2.0: 含发送帧序号", "发送帧序号" in names2)
    # HDC 1.0
    r1 = parser._parse_mac_std_header(mac, 0, std_version=0)
    names1 = [row[0].strip() for row in r1]
    check("HDC1.0: D5标为保留", "保留(D5)" in names1)
    check("HDC1.0: 链路标识位标为保留", "保留(链路标识位)" in names1)
    check("HDC1.0: 帧序号位标为保留", "保留(帧序号位)" in names1)
    check("HDC1.0: 无链路标识符字段", "链路标识符" not in names1)


def test_singlehop_header_versioning():
    """单跳MAC帧头: 消息类型表与D7按版本区分"""
    print("\nTest: 单跳MAC帧头版本化")
    parser = GWNewGenParser()
    sh = bytes([0x01, 0x00, 0x08, 0x80])  # version=1, msg_type=0, agg=1
    # HDC 2.0
    r2 = parser._parse_mac_singlehop_header(sh, 0, std_version=1)
    names2 = [row[0].strip() for row in r2]
    msg2 = [row for row in r2 if row[0].strip() == "消息类型"]
    check("HDC2.0: 消息类型0=无线发现列表", msg2 and "无线发现列表" in msg2[0][1])
    check("HDC2.0: D7=聚合MAC帧标志", "聚合MAC帧标志" in names2)
    # HDC 1.0
    r1 = parser._parse_mac_singlehop_header(sh, 0, std_version=0)
    names1 = [row[0].strip() for row in r1]
    msg1 = [row for row in r1 if row[0].strip() == "消息类型"]
    check("HDC1.0: 消息类型0=发现列表消息", msg1 and "发现列表消息" in msg1[0][1])
    check("HDC1.0: D7标为保留", "保留(D7)" in names1)


def test_direct_mgmt_after_fc():
    """FC后直接网络管理消息: 无线信道冲突上报(MMTYPE=0x0080小端)

    帧结构: FC(16B) + 管理消息头(MMTYPE 2B + 保留 2B) + 内容
    MMTYPE 按 V6 表38/表39 小端存储(0x0080 -> 字节 80 00)
    """
    print("\nTest: FC后直接管理消息(无线信道冲突上报)")
    parser = GWNewGenParser()
    frame = bytes.fromhex(
        "C1 20 00 01 00 01 B2 B7 00 0F 80 FF 00 00 01 00 "
        "80 00 00 00 00 01 00 90 98 01 02 29 05 03 03 "
        "E0 C4 28 55 00 04 65 ED".replace(" ", ""))
    table = parser.parse_to_table(frame)
    # MMTYPE 小端 = 0x0080 无线信道冲突上报
    mm = find_row(table, "管理消息类型(MMTYPE)")
    check("MMTYPE=0x0080", mm and mm[2] == "0x0080")
    check("冲突上报名称", mm and "无线信道冲突上报" in mm[3])
    # 邻居网络个数=2
    cnt = find_row(table, "邻居网络个数")
    check("邻居网络个数=2", cnt and cnt[2] == "2")
    # V6 表83 交错布局: 邻居0=(29,05) 邻居1=(03,03)
    n0 = find_row(table, "邻居网络[0]")
    check("邻居网络[0]信道号+option", n0 and n0[2] == "信道号=41 option=0x05")
    n1 = find_row(table, "邻居网络[1]")
    check("邻居网络[1]信道号+option", n1 and n1[2] == "信道号=3 option=0x03")
    # 纯PB输入(剥离FC后): mac_only/pb_only 应正确识别管理消息
    # 用户勾选仅PB时输入的是无FC的纯数据
    pure_pb = frame[16:]
    for lvl in ("mac_only", "pb_only"):
        t2 = parser.parse_to_table(pure_pb, parse_level=lvl)
        mm2 = find_row(t2, "管理消息类型(MMTYPE)")
        check(f"纯PB输入 {lvl}级别 MMTYPE=0x0080", mm2 and mm2[2] == "0x0080")
    # app 级别: 完整帧或纯管理消息均可
    t3 = parser.parse_to_table(frame, parse_level="app")
    mm3 = find_row(t3, "管理消息类型(MMTYPE)")
    check("app级别 MMTYPE=0x0080", mm3 and mm3[2] == "0x0080")


def test_fc_vf_v6_layout():
    """SOF 数据帧可变区域按 V6 讨论修订稿表7 位布局解析（帧类型/载荷子载波加载模式标识等）"""
    print("\nTest: FC可变区域 V6表7布局")
    parser = GWNewGenParser()
    fc = bytearray(16)
    fc[7] = 0x00 | (1 << 3) | (2 << 5)          # 帧类型=0 数据帧, TF位置=1, TF符号数=2(6个)
    fc[8] = 0x34
    fc[9] = 0x02 | (1 << 4)                     # 帧长=0x234, FC符号数=1(长FC)
    fc[10] = 2 | (1 << 2) | (1 << 7)            # 加载模式=2 动态比特, 参数=1(PB136), 加密=1
    fc[11] = 1 | (1 << 2) | (1 << 3) | (4 << 4) | (1 << 7)  # PB=1(2个)/广播/重传/频段4/SATID=1
    fc[12] = 5 | (1 << 4)                       # 载荷增益=5, 标准版本号=1
    rows = parser._parse_fc_vf(bytes(fc), 1, 0)
    check("帧类型=数据帧", find_row(rows, "帧类型")[2] == "数据帧")
    check("FC符号数=长FC", find_row(rows, "FC符号数")[2] == "长FC")
    check("载荷子载波加载模式标识=动态比特加载模式",
          find_row(rows, "载荷子载波加载模式标识")[2] == "动态比特加载模式")
    check("载荷调制参数=1(PB136)", find_row(rows, "载荷调制参数")[2] == "1 (PB136)")
    check("加密标志位=加密", find_row(rows, "加密标志位")[2] == "加密")
    check("PB物理块个数=2", find_row(rows, "PB物理块个数")[2] == "2个")
    check("广播标志位=广播报文", find_row(rows, "广播标志位")[2] == "广播报文")
    check("重传标志位=重传报文", find_row(rows, "重传标志位")[2] == "重传报文")
    check("TF与载荷频段标识=4", find_row(rows, "TF与载荷频段标识")[2] == "0.781~5.615MHz")
    check("子载波配置表ID标识=1", find_row(rows, "子载波配置表ID标识")[2] == "1")
    check("载荷增益=1.3125", find_row(rows, "载荷增益")[2] == "1.3125")
    # 帧类型=1 → 信道评估帧（旧名信道探测帧已改名）
    fc[7] = 1 | (1 << 3) | (2 << 5)
    rows2 = parser._parse_fc_vf(bytes(fc), 1, 0)
    check("帧类型=信道评估帧", find_row(rows2, "帧类型")[2] == "信道评估帧")
    check("信道评估 TF符号数=6", find_row(rows2, "TF符号数")[2] == "6")
    # 静态加载模式：载荷调制参数按 TMI 展示
    fc[7] = 0x00 | (1 << 3) | (2 << 5)
    fc[10] = 0 | (3 << 2)
    rows3 = parser._parse_fc_vf(bytes(fc), 1, 0)
    check("静态加载模式", find_row(rows3, "载荷子载波加载模式标识")[2] == "静态加载模式")
    check("静态加载 TMI=3", find_row(rows3, "载荷调制参数")[2] == "3")


def test_fc_vf_v6_other_frames():
    """V6 表10/表12/表14/表15/表16：OFDMA/TDA/SACK/网间协调帧可变区域"""
    print("\nTest: FC可变区域 V6 其它帧类型")
    parser = GWNewGenParser()
    # OFDMA下行帧 (dt=1, ftype=2)
    fc = bytearray(16)
    fc[7] = 2 | (1 << 3) | (1 << 5)                 # 站点数=1(2站), TF符号数=1(4)
    fc[8] = 0x10
    fc[9] = 0x01 | (1 << 4) | (3 << 6)              # 帧长=0x110, FC长, 载荷符号数低2位=3
    fc[10] = 0x05 | (1 << 7)                        # 载荷符号数=3+5*4=23, 加密
    fc[11] = 4 | (7 << 3)                           # eFC符号数=4, 站点0 TMI=7
    fc[12] = 5                                      # 站点0 RU=5
    rows = parser._parse_fc_vf(bytes(fc), 1, 0)
    check("OFDMA 帧类型", find_row(rows, "帧类型")[2] == "OFDMA下行帧")
    check("OFDMA 站点数=2个站点", find_row(rows, "站点数")[2] == "2个站点")
    check("OFDMA FC符号数=长FC", find_row(rows, "FC符号数")[2] == "长FC")
    check("OFDMA 载荷符号数=23", find_row(rows, "载荷符号数")[2] == "23")
    check("OFDMA 加密", find_row(rows, "加密标志位")[2] == "加密")
    check("OFDMA eFC符号数=16个符号", find_row(rows, "扩展帧控制符号数")[2] == "16个符号")
    check("OFDMA 站点0 TMI=7", find_row(rows, "站点0载荷传输模式")[2] == "7")
    check("OFDMA 站点0 RU=5", find_row(rows, "站点0 RU")[2] == "5")
    # TDA下行帧 (dt=1, ftype=3)
    fc = bytearray(16)
    fc[7] = 3 | (2 << 3) | (2 << 5)
    fc[8] = 0x20
    fc[9] = 0x02 | (2 << 4) | (1 << 6)
    fc[10] = 2 | (1 << 7)
    fc[11] = 1 | (3 << 3)
    fc[12] = 4 | (1 << 3)
    rows = parser._parse_fc_vf(bytes(fc), 1, 0)
    check("TDA 帧类型", find_row(rows, "帧类型")[2] == "TDA下行帧")
    check("TDA 站点数=3个站点", find_row(rows, "站点数")[2] == "3个站点")
    check("TDA 帧控制符号数=短FC", find_row(rows, "帧控制符号数")[2] == "短FC")
    check("TDA 站点0载荷符号数=9", find_row(rows, "站点0载荷符号数")[2] == "9")
    check("TDA 站点0 TF与载荷频段=4",
          find_row(rows, "站点0 TF和载荷频段标识")[2] == "0.781~5.615MHz")
    check("TDA 站点0 TF标识=不携带TF", find_row(rows, "站点0 TF标识")[2] == "不携带TF")
    # SACK 不反馈 SNR (表14)
    fc = bytearray(16)
    fc[4] = 0 | (0 << 1) | (1 << 2) | (0b0011 << 4)
    fc[5] = 0x34; fc[6] = 0x12 | (1 << 4); fc[7] = 0x02
    fc[8] = 2; fc[9] = 20; fc[10] = 3
    rows = parser._parse_fc_vf(bytes(fc), 2, 0)
    check("SACK 不反馈BRUSNR", find_row(rows, "BRUSNR反馈标志")[2] == "不反馈BRUSNR")
    check("SACK SAT ID正确", find_row(rows, "SAT ID正确标志")[2] == "SAT ID正确或无需SAT ID")
    check("SACK 接收物理块个数=2", find_row(rows, "接收物理块个数")[2] == "2个")
    check("SACK 接收状态PB0/PB1成功", "PB0:成功" in find_row(rows, "接收状态")[2] and "PB1:成功" in find_row(rows, "接收状态")[2])
    check("SACK 剩余站点数=2", find_row(rows, "剩余站点数")[2] == "2")
    check("SACK 信道质量=20", find_row(rows, "信道质量")[2] == "20")
    check("SACK 扩展帧类型=选择确认帧", find_row(rows, "扩展帧类型")[2] == "选择确认帧")
    # SACK 反馈 SNR (表15)
    fc[4] = 0x01
    fc[8] = 0x21; fc[9] = 0x43; fc[10] = 0x65; fc[11] = 0x87
    rows = parser._parse_fc_vf(bytes(fc), 2, 0)
    check("SACK 反馈BRUSNR", find_row(rows, "BRUSNR反馈标志")[2] == "反馈BRUSNR")
    check("SACK BRU0-7 SNR", "BRU0=1" in find_row(rows, "BRU0-7 SNR")[2] and "BRU7=8" in find_row(rows, "BRU0-7 SNR")[2])
    # 网间协调帧 (表16)
    fc = bytearray(16)
    fc[4] = 0x34; fc[5] = 0x12; fc[6] = 0x78; fc[7] = 0x56
    fc[8] = 0xBC; fc[9] = 0x9A; fc[11] = 7; fc[12] = 3
    rows = parser._parse_fc_vf(bytes(fc), 3, 0)
    check("网间协调 持续时间=4660", find_row(rows, "持续时间")[2] == "4660")
    check("网间协调 邻居网络号=39612", find_row(rows, "接收到的邻居网络号")[2] == "39612")
    check("网间协调 无线信道编号=7", find_row(rows, "本网络无线信道编号")[2] == "7")
    check("网间协调 Option=3", find_row(rows, "本网络无线信道Option模式")[2] == "3")


def test_mme_v6_types():
    """V6 表39/表97/表98/表99：信道评估请求/拒绝/参数更新 MME 类型与报文"""
    print("\nTest: MME V6 信道评估类消息")
    from gw_new_gen_mme_parser import (parse_management_message,
                                       MMETYPE_NAMES, parse_singlehop_msdu)
    check("0x0011=信道评估请求", "MMeChannelAssessReq" in MMETYPE_NAMES.get(0x0011, ""))
    check("0x0012=信道评估拒绝", "MMeChannelAssessReject" in MMETYPE_NAMES.get(0x0012, ""))
    check("0x0015=信道评估参数更新",
          "MMeChannelAssessParamUpdate" in MMETYPE_NAMES.get(0x0015, ""))
    # 0x0011 信道评估请求: 源TEI=0x123 目的TEI=0x456 byte3: grp=1 band=5
    d = bytes([0x11, 0x00, 0, 0]) + bytes([0x23, 0x61, 0x45, 1 | (5 << 2)])
    rows = parse_management_message(d, 0)
    check("0x0011 源TEI=0x123", find_row(rows, "源TEI")[1] == "0x123")
    check("0x0011 目的TEI=0x456", find_row(rows, "目的TEI")[1] == "0x456")
    check("0x0011 子载波分组=6个一组", find_row(rows, "子载波分组大小")[2] == "6个子载波一组")
    check("0x0011 训练序列频段=5", find_row(rows, "训练序列频段标识")[2] == "0.781~11.96MHz")
    # 0x0012 信道评估拒绝
    d = bytes([0x12, 0x00, 0, 0]) + bytes([0x23, 0x61, 0x45, 0x02])
    rows = parse_management_message(d, 0)
    check("0x0012 拒绝原因=评估节点已满", find_row(rows, "拒绝原因")[2] == "评估节点已满")
    # 0x0015 信道评估参数更新: SNR有效 + SAT长度0 + SAT ID/模式/组大小 + 载荷调制参数 + 增益
    d = bytes([0x15, 0x00, 0, 0]) + bytes([
        0x01, 0x21, 0x43, 0x65, 0x87,
        0x01 | (0 << 1) | (1 << 2), 0x03 | (4 << 4)])
    rows = parse_management_message(d, 0)
    check("0x0015 SNR有效", find_row(rows, "BRU SNR有效标志")[2] == "有效")
    check("0x0015 BRU0-7", "BRU0=1" in find_row(rows, "BRU SNR信息表")[2])
    check("0x0015 SAT ID=1", find_row(rows, "SAT ID")[2] == "1")
    check("0x0015 SAT模式=子载波选择表",
          find_row(rows, "SAT模式标识")[2].startswith("子载波选择表"))
    check("0x0015 单子载波组大小=6个一组", find_row(rows, "单子载波组大小")[2] == "6个子载波一组")
    check("0x0015 载荷调制参数=6", find_row(rows, "载荷调制参数")[2] == "6")
    check("0x0015 载荷增益=1.2500", find_row(rows, "载荷增益")[2] == "1.2500")
    # 单跳帧 表3: 消息类型1 = 载波发现列表（V6 改位）
    rows = parse_singlehop_msdu(bytes([0x01, 0x02, 0x03, 0x04]), 0, 1)
    check("单跳类型1=载波发现列表报文", "载波发现列表" in rows[0][0])


def test_sof_fc_not_misread_as_mme():
    """独立 SOF FC（16B，首字节 0x01）不能被误判为 MMTYPE=0x0001 管理消息

    现场帧: 01 00 00 00 6F F0 06 20 00 00 6C 21 10 CF F8 09
    表4 解码: DT=1(SOF帧)、网络类型=0、NID=0、源TEI=111、目的TEI=111、
            帧类型=数据帧、标准版本=1(HDC2.0)、FCCS=0x09F8CF(CRC-24 自证通过)。
    """
    print("\nTest: 独立SOF FC不被误判为MMTYPE")
    parser = GWNewGenParser()
    fc = bytes.fromhex("010000006FF0062000006C2110CFF809")
    for lvl in ("fc_only", "fc_pb", "auto"):
        rows = parser.parse_to_table(fc, parse_level=lvl)
        check(f"{lvl}: 无管理消息类型(MMTYPE)行",
              find_row(rows, "管理消息类型(MMTYPE)") is None)
        dt_row = find_row(rows, "定界符类型")
        check(f"{lvl}: 定界符=SOF帧", dt_row is not None and "SOF" in dt_row[2])
        src = find_row(rows, "源TEI")
        check(f"{lvl}: 源TEI=111", src is not None and src[2] == "111")
        dst = find_row(rows, "目的TEI")
        check(f"{lvl}: 目的TEI=111", dst is not None and dst[2] == "111")
        ft = find_row(rows, "帧类型")
        check(f"{lvl}: 帧类型=数据帧", ft is not None and ft[2] == "数据帧")
        fccs = find_row(rows, "FCCS校验序列")
        check(f"{lvl}: FCCS=0x09F8CF", fccs is not None and fccs[2] == "0x09F8CF")
    from gw_new_gen_parser import _looks_like_fc
    check("_looks_like_fc 识别该SOF FC", _looks_like_fc(fc))
    # 反例：以 MMTYPE=0x0001(01 00 00 00) 开头的裸管理消息(>16B) 仍按 MME 解析
    bare_mme = bytes([0x01, 0x00, 0x00, 0x00]) + bytes([0xAA]) * 20
    rows = parser.parse_to_table(bare_mme, parse_level="auto")
    mm = find_row(rows, "管理消息类型(MMTYPE)")
    check("裸MME(0x0001,24B)仍按MME解析", mm is not None and mm[2] == "0x0001")


def _crc24_le(data: bytes) -> bytes:
    c = _crc24_mpdu(data)
    return bytes((c & 0xFF, (c >> 8) & 0xFF, (c >> 16) & 0xFF))


def _mk_fc(dt=1, ftype=0, station_cnt=0, version=1) -> bytes:
    fc = bytearray(16)
    fc[0] = dt & 0x07
    fc[1] = 0x01
    if dt == 1:
        fc[7] = (ftype & 0x07) | ((station_cnt & 0x03) << 3)
    fc[12] = (version & 0x0F) << 4
    fc[13:16] = _crc24_le(bytes(fc[:13]))
    return bytes(fc)


def _mk_efc_ofdma() -> bytes:
    efc = bytearray(16)
    # 站点1: TEI=0x123 RU=5 TMI=17 保留=3
    efc[0] = 0x23
    efc[1] = 0x01 | (5 << 4)
    efc[2] = 17 | (3 << 5)
    # 站点2: TEI=0x456 RU=9 TMI=10 保留=2
    efc[3] = 0x56
    efc[4] = 0x04 | (9 << 4)
    efc[5] = 10 | (2 << 5)
    # 站点3: TEI=0x789 RU=15 TMI=31 保留=1
    efc[6] = 0x89
    efc[7] = 0x07 | (15 << 4)
    efc[8] = 31 | (1 << 5)
    efc[9:13] = b"\xAA\xBB\xCC\xDD"
    efc[13:16] = _crc24_le(bytes(efc[:13]))
    return bytes(efc)


def _mk_efc_tda() -> bytes:
    efc = bytearray(16)
    # 站点1: TEI=0x123, 符号数=0x155, 频段=4, TMI=11, 保留=5
    efc[0] = 0x23
    efc[1] = 0x01 | (0x5 << 4)
    efc[2] = 0x15 | (4 << 5)
    efc[3] = 11 | (5 << 5)
    # 站点2: TEI=0x456, 符号数=0x101, 频段=2, TMI=2, 保留=3
    efc[4] = 0x56
    efc[5] = 0x04 | (0x1 << 4)
    efc[6] = 0x10 | (2 << 5)
    efc[7] = 2 | (3 << 5)
    # 站点3: TEI=0x789, 符号数=0x0FF, 频段=5, TMI=4, 保留=1
    efc[8] = 0x89
    efc[9] = 0x07 | (0xF << 4)
    efc[10] = 0x0F | (5 << 5)
    efc[11] = 4 | (1 << 5)
    efc[12] = 0xCC
    efc[13:16] = _crc24_le(bytes(efc[:13]))
    return bytes(efc)


def test_efc_tables_11_13():
    """V6 表11/表13：OFDMA/TDA 16字节 eFC 逐字段 + CRC + 站点启用态"""
    print("\nTest: eFC 表11/表13")
    parser = GWNewGenParser()
    # OFDMA: 站点数=1(2站点) → 站点2/3 未启用
    frame = _mk_fc(1, 2, station_cnt=1) + _mk_efc_ofdma()
    r = parser.parse_to_table(frame, parse_level="fc_pb")
    s1_tei = find_row(r, "站点1 目的TEI")
    check("表11 站点1 TEI=0x123", s1_tei is not None and s1_tei[2] == "291")
    check("表11 站点1 RU=5", find_row(r, "站点1 RU")[2] == "5")
    check("表11 站点1 TMI=17", find_row(r, "站点1 载荷传输模式(TMI)")[2] == "17")
    check("表11 站点1 保留=3", find_row(r, "站点1 保留")[1] == "011")
    check("表11 站点2 未启用", "未启用" in find_row(r, "站点2 目的TEI")[3])
    check("表11 站点3 未启用", "未启用" in find_row(r, "站点3 目的TEI")[3])
    check("表11 保留字节9-12=AA BB CC DD",
          "AA BB CC DD" in find_row_at(r, "保留", 25)[1])
    crc = find_row(r, "eFC校验(CRC-24)")
    check("表11 CRC通过", crc is not None and "校验通过" in crc[2])
    # 故障 CRC
    bad = bytearray(frame)
    bad[29] ^= 0xFF
    rb = parser.parse_to_table(bytes(bad), parse_level="fc_pb")
    crc_b = find_row(rb, "eFC校验(CRC-24)")
    check("表11 CRC失败提示", crc_b is not None and "校验失败" in crc_b[2])
    # TDA 全部站点启用
    frame_t = _mk_fc(1, 3, station_cnt=3) + _mk_efc_tda()
    rt = parser.parse_to_table(frame_t, parse_level="fc_pb")
    check("表13 站点1 TEI=0x123", find_row(rt, "站点1 目的TEI")[2] == "291")
    check("表13 站点1 符号数=341", find_row(rt, "站点1 载荷符号数")[2] == "341")
    check("表13 站点1 频段=4", find_row(rt, "站点1 TF与载荷频段标识")[2] == "0.781~5.615MHz")
    check("表13 站点1 TMI=11", find_row(rt, "站点1 载荷传输模式(TMI)")[2] == "11")
    check("表13 站点1 保留=5", find_row(rt, "站点1 保留")[1] == "101")
    check("表13 站点2 符号数=257", find_row(rt, "站点2 载荷符号数")[2] == "257")
    check("表13 站点3 符号数=255", find_row(rt, "站点3 载荷符号数")[2] == "255")
    check("表13 站点3 无未启用标记", "未启用" not in find_row(rt, "站点3 目的TEI")[3])
    check("表13 无截断", find_insufficient(rt) is None)


def test_efc_offsets_and_truncation():
    """eFC 偏移贯穿(app/fc_pb/fc_mac)、fc_only 不解析、截断 17/20/31 字节"""
    print("\nTest: eFC 偏移与截断")
    parser = GWNewGenParser()
    fc_buf = bytearray(_mk_fc(1, 2, station_cnt=1))
    # FC 源/目的TEI 与 MAC 帧头强匹配，避免 PBH/MAC 定位歧义
    fc_buf[4] = 0x23
    fc_buf[5] = 0x61
    fc_buf[6] = 0x45
    fc_buf[13:16] = _crc24_le(bytes(fc_buf[:13]))
    fc = bytes(fc_buf)
    efc = _mk_efc_ofdma()
    mac_buf = bytearray(16)
    mac_buf[0] = 0x30                  # 版本=0；源TEI低4位=3
    mac_buf[1] = 0x12                  # 源TEI=0x123
    mac_buf[2] = 0x56                  # 目的TEI低8位
    mac_buf[3] = 0x04                  # 目的TEI高4位=4 → 0x456
    mac = bytes(mac_buf)
    app = bytes([0x11, 0x01, 0x00, 0x00, 0x41, 0x08, 0xF3, 0x03,
                 0x42, 0x0D, 0x23, 0x05, 0x68, 0x11, 0x22, 0x33,
                 0x44, 0x55, 0x66, 0x16])
    full = fc + efc + b"\xC0" + mac + app
    for lvl in ("auto", "fc_pb", "fc_mac"):
        rows = parser.parse_to_table(full, parse_level=lvl)
        pbh = find_row(rows, "物理块头(PBH)")
        check(f"{lvl}: PBH 偏移=32", pbh is not None and pbh[4] == 32,
              f"got={pbh[4] if pbh else None}")
        macrow = find_row(rows, "MAC帧头(标准)")
        check(f"{lvl}: MAC 偏移=33", macrow is not None and macrow[4] == 33,
              f"got={macrow[4] if macrow else None}")
        if lvl != "fc_mac":
            approw = find_row(rows, "应用层报文")
            check(f"{lvl}: 应用层偏移=49", approw is not None and approw[4] == 49,
                  f"got={approw[4] if approw else None}")
    rows_only = parser.parse_to_table(fc + efc, parse_level="fc_only")
    check("fc_only 不解析 eFC", find_row(rows_only, "扩展帧控制(eFC)") is None)
    stripped, off = parser._strip_fc_prefix_if_present(full, [])
    check("strip 完整 FC+eFC 返回偏移32", off == 32 and len(stripped) == len(full) - 32)
    for n in (17, 20, 31):
        rows = parser.parse_to_table(full[:n], parse_level="auto")
        ins = find_insufficient(rows)
        check(f"auto {n}B 输出 eFC 数据不足", ins is not None and "数据不足" in ins[2],
              f"got={rows[-1][:3] if rows else None}")
        check(f"auto {n}B 不进入 MAC", find_row(rows, "MAC帧头(标准)") is None)
        rows_app = parser.parse_to_table(full[:n], parse_level="app")
        ins2 = find_insufficient(rows_app)
        check(f"app {n}B 输出 eFC 数据不足", ins2 is not None,
              f"names={[r[0] for r in rows_app[:5]]}")
        check(f"app {n}B 不误判应用层", find_row(rows_app, "报文端口号") is None)
        rows_fc = parser.parse_to_table(full[:n], parse_level="fc_only")
        check(f"fc_only {n}B 不崩溃", len(rows_fc) > 0)
    # 16B 纯 FC 在 app 级别不被当 PB/应用层
    rows16 = parser.parse_to_table(fc, parse_level="app")
    check("app 16B 纯 FC 输出 FC 行", find_row(rows16, "帧控制(FC)") is not None)
    check("app 16B 纯 FC 不输出报文端口号", find_row(rows16, "报文端口号") is None)


def test_hrf_vf_tables_17_18_19():
    """V6 表17/18/19：channel='hrf' 才按无线可变区域解析"""
    print("\nTest: HRF 无线可变区域 表17/18/19")
    parser = GWNewGenParser()
    fc = bytearray(16)
    # 表17 无线信标: dt=0, timestamp=0x11223344, src=0x123, MCS=5, PB size=2(72B)
    fc[4:8] = bytes([0x44, 0x33, 0x22, 0x11])
    fc[8] = 0x23
    fc[9] = 0x01 | (5 << 4)
    fc[10] = 2
    rows = parser.parse_to_table(bytes(fc) + bytes(8), parse_level="fc_only", channel="hrf")
    check("表17 通道=HRF", find_row(rows, "通道") is not None)
    check("表17 信标时间戳", find_row(rows, "信标时间戳")[2] == "0x11223344 (287454020)")
    check("表17 源TEI=291", find_row(rows, "源TEI")[2] == "291")
    check("表17 MCS=5 16QAM", "16QAM" in find_row(rows, "MCS")[2])
    check("表17 PB大小=2 (72字节)", find_row(rows, "数据载荷PB大小")[2] == "2 (72字节)")
    # channel=plc 不应串入无线表：同一字节按载波表5解析
    rows_plc = parser.parse_to_table(bytes(fc) + bytes(8), parse_level="fc_only", channel="plc")
    check("plc 不出现 HRF 通道行", find_row(rows_plc, "HRF 无线") is None)
    check("plc 按载波表5解析载荷传输模式", find_row(rows_plc, "载荷传输模式") is not None)

    # 表18 无线 SOF: src=0x123, dst=0x456, 帧长=0x234, PB=5(520), 块数=3, 广播/重传/加密, MCS=6
    fc = bytearray(16)
    fc[0] = 0x01                  # dt=1
    fc[4] = 0x23; fc[5] = 0x61; fc[6] = 0x45; fc[7] = 0x00  # src/dst, ftype=0
    fc[8] = 0x34; fc[9] = 0x02 | (5 << 4)
    fc[10] = 2                    # 3个PB
    fc[11] = (1 << 1) | (1 << 2) | (1 << 3) | (6 << 4)  # 广播+重传+加密+MCS6
    rows = parser.parse_to_table(bytes(fc) + bytes(8), parse_level="fc_only", channel="hrf")
    check("表18 帧长=564", find_row(rows, "帧长")[2] == "564")
    check("表18 PB大小=520", find_row(rows, "数据载荷PB大小")[2] == "5 (520字节)")
    check("表18 PB块个数=3", find_row(rows, "PB块个数")[2] == "3个")
    check("表18 广播标志", find_row(rows, "广播标志位")[2] == "广播报文")
    check("表18 重传标志", find_row(rows, "重传标志位")[2] == "重传报文")
    check("表18 加密标志", find_row(rows, "加密标志位")[2] == "加密")
    check("表18 MCS=6", "16QAM 4/5" in find_row(rows, "MCS")[2])

    # 表19 无线选择确认: dt=2
    fc = bytearray(16)
    fc[0] = 0x02
    fc[4] = (1 << 2) | (0b0101 << 4)   # 接收PB=2, 状态 bit0/bit2成功
    fc[5] = 0x23; fc[6] = 0x61; fc[7] = 0x45
    fc[9] = 33; fc[10] = 7
    rows = parser.parse_to_table(bytes(fc) + bytes(8), parse_level="fc_only", channel="hrf")
    check("表19 接收物理块个数=2", find_row(rows, "接收物理块个数")[2] == "2个")
    check("表19 信道质量=33", find_row(rows, "信道质量")[2] == "33")
    check("表19 站点负载=7", find_row(rows, "站点负载")[2] == "7")
    check("表19 源TEI=291", find_row(rows, "源TEI")[2] == "291")
    check("表19 目的TEI=1110", find_row(rows, "目的TEI")[2] == "1110")


def test_mme_group_req_cnf_tables_102_105():
    """V6 表102/103/104/105：0x0013 分组请求、0x0014 分组确认（多条目 + 截断）"""
    print("\nTest: MME 分组请求/确认（表102-105）")
    from gw_new_gen_mme_parser import parse_management_message

    # 0x0013 分组请求：8B保留 + 邻居数=3 + 3×3B 邻居条目
    req_entries = bytes([
        0x23, 0x01 | (0 << 4) | (3 << 5), 5 | (9 << 4),    # TEI=0x123 组成员 保留3 载波5 无线9
        0x56, 0x04 | (1 << 4) | (2 << 5), 12 | (3 << 4),   # TEI=0x456 候选组代理 保留2 载波12 无线3
        0x89, 0x07 | (0 << 4) | (0 << 5), 0 | (15 << 4),   # TEI=0x789 组成员 保留0 载波0 无线15
    ])
    req_mme = bytes([0x13, 0x00, 0x00, 0x00]) + bytes(range(8)) + bytes([3]) + req_entries
    rows = parse_management_message(req_mme, 0)
    mm = find_row(rows, "管理消息类型(MMTYPE)")
    check("0x0013 MMTYPE=分组请求", mm is not None and mm[2] == "0x0013" and "分组请求" in mm[3])
    nrow = find_row(rows, "邻居个数")
    check("0x0013 邻居个数=3", nrow is not None and nrow[2] == "3")
    check("0x0013 注明邻居个数包含自己",
          nrow is not None and "包含自己" in " ".join(str(x) for x in nrow))
    n0 = find_row(rows, "邻居[0]")
    check("0x0013 邻居0 字段", n0 is not None
          and "TEI=291 类型=组成员 载波质量=5 无线质量=9" in n0[2]
          and "保留=011" in n0[3], f"got={n0}")
    n1 = find_row(rows, "邻居[1]")
    check("0x0013 邻居1 字段", n1 is not None
          and "TEI=1110 类型=候选组代理 载波质量=12 无线质量=3" in n1[2]
          and "保留=010" in n1[3], f"got={n1}")
    n2 = find_row(rows, "邻居[2]")
    check("0x0013 邻居2 字段", n2 is not None and "TEI=1929" in n2[2] and "无线质量=15" in n2[2])
    # 0x0014 分组确认：组代理TEI(3B小端) + 保留(5B) + 组员数=2 + 2×2B
    cnf_entries = bytes([
        0x23, 0x01 | (5 << 4),   # TEI=0x123 保留5
        0xBC, 0x0A | (3 << 4),   # TEI=0xABC 保留3
    ])
    cnf_mme = (bytes([0x14, 0x00, 0x00, 0x00])
               + bytes([0x56, 0x34, 0x12])
               + bytes([0xAA, 0xBB, 0xCC, 0xDD, 0xEE])
               + bytes([2]) + cnf_entries)
    rows = parse_management_message(cnf_mme, 0)
    mm = find_row(rows, "管理消息类型(MMTYPE)")
    check("0x0014 MMTYPE=分组确认", mm is not None and mm[2] == "0x0014" and "分组确认" in mm[3])
    proxy = find_row(rows, "组代理TEI")
    check("0x0014 组代理TEI=0x123456", proxy is not None
          and proxy[2] == str(0x123456), f"got={proxy}")
    cnt = find_row(rows, "组员个数")
    check("0x0014 组员个数=2", cnt is not None and cnt[2] == "2")
    m0 = find_row(rows, "组员[0]")
    check("0x0014 组员0 字段", m0 is not None and m0[2] == "TEI=291"
          and "保留=0101" in m0[3], f"got={m0}")
    m1 = find_row(rows, "组员[1]")
    check("0x0014 组员1 字段", m1 is not None and m1[2] == f"TEI={0xABC}"
          and "保留=0011" in m1[3], f"got={m1}")
    # 经 GWNewGenParser 入口分派（app 级别）到 0x0013/0x0014 内容解析器
    parser = GWNewGenParser()
    p_req = parser.parse_to_table(req_mme, parse_level="app")
    p_cnf = parser.parse_to_table(cnf_mme, parse_level="app")
    check("0x0013 经GWNewGenParser分派",
          find_row(p_req, "管理消息类型(MMTYPE)")[2] == "0x0013"
          and find_row(p_req, "邻居[2]") is not None)
    check("0x0014 经GWNewGenParser分派",
          find_row(p_cnf, "管理消息类型(MMTYPE)")[2] == "0x0014"
          and find_row(p_cnf, "组员[1]") is not None)
    # 尾部剩余数据
    rows_tail = parse_management_message(req_mme + bytes([0xAA, 0xBB]), 0)
    tail = find_row(rows_tail, "剩余数据")
    check("0x0013 尾部剩余数据", tail is not None and tail[1] == "AA BB")
    rows_tail2 = parse_management_message(cnf_mme + bytes([0xCC]), 0)
    tail2 = find_row(rows_tail2, "剩余数据")
    check("0x0014 尾部剩余数据", tail2 is not None and tail2[1] == "CC")
    # 头部截断（不足9字节）与条目中途截断（不抛异常、给出数据不足）
    req_hdr = parse_management_message(req_mme[:4 + 8], 0)
    check("0x0013 头部截断提示", find_insufficient(req_hdr) is not None)
    req_mid = parse_management_message(req_mme[:4 + 9 + 4], 0)
    mid_row = find_row(req_mid, "邻居[1](数据不足)")
    check("0x0013 条目中途截断提示", mid_row is not None and "3字节" in mid_row[3])
    cnf_hdr = parse_management_message(cnf_mme[:4 + 8], 0)
    check("0x0014 头部截断提示", find_insufficient(cnf_hdr) is not None)
    cnf_mid = parse_management_message(cnf_mme[:4 + 9 + 3], 0)
    mid_row2 = find_row(cnf_mid, "组员[1](数据不足)")
    check("0x0014 条目中途截断提示", mid_row2 is not None and "2字节" in mid_row2[3])
    # 所有截断长度均不抛异常
    ok = True
    for raw in (req_mme, cnf_mme):
        for cut in range(0, len(raw)):
            try:
                parse_management_message(raw[:cut], 0)
            except Exception as exc:  # noqa: BLE001
                ok = False
                print(f"    截断异常 cut={cut}: {exc!r}")
                break
    check("0x0013/0x0014 全截断不抛异常", ok)


def test_mme_all_types_positive_and_truncation():
    """全部 20 个 MMTYPE：至少一条正向解析路径 + 短/空输入不抛异常"""
    print("\nTest: 全部 MMTYPE 正向路径与截断容错")
    from gw_new_gen_mme_parser import (parse_management_message, MMETYPE_NAMES,
                                       _MME_CONTENT_PARSERS)
    check("MMETYPE_NAMES 共20项", len(MMETYPE_NAMES) == 20)
    check("20个MMTYPE均有内容解析器",
          set(MMETYPE_NAMES) == set(_MME_CONTENT_PARSERS)
          and len(_MME_CONTENT_PARSERS) == 20)

    def _mme(mmtype, content):
        return bytes([mmtype & 0xFF, (mmtype >> 8) & 0xFF, 0x00, 0x00]) + content

    # 每个 MMTYPE 正向内容 + (期望字段名, 期望解析值片段)
    c_assoc_req = bytes([0x01, 0x02, 0x03, 0x04, 0x05, 0x06]) + bytes(82)
    c_assoc_cnf = bytes(40)
    c_gather = bytearray(24)
    c_gather[11] = 1
    c_gather[16:22] = bytes([0x21, 0x22, 0x23, 0x24, 0x25, 0x26])
    c_gather[22:24] = bytes([0x23, 0x01])
    c_proxy_req = bytearray(24)
    c_proxy_req[0:2] = bytes([0x23, 0x01])
    c_proxy_req[15] = 1
    c_proxy_cnf = bytearray(22)
    c_proxy_cnf[16] = 1
    c_proxy_cnf[20:22] = bytes([0x23, 0x01])
    c_proxy_bmp = bytearray(22)
    c_proxy_bmp[2] = 2
    c_proxy_bmp[20:22] = bytes([0x01, 0x00])
    c_leave = bytearray(22)
    c_leave[0] = 0
    c_leave[2] = 1
    c_leave[16:22] = bytes([0x11, 0x12, 0x13, 0x14, 0x15, 0x16])
    c_heartbeat = bytearray(10)
    c_heartbeat[6] = 2
    c_discover = bytes([0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x01, 0x00, 23]) + bytes(23)
    c_success = bytearray(8)
    c_success[2] = 1
    c_success[4:8] = bytes([0x23, 0x01, 90, 80])
    c_conflict = bytes([0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 1, 3, 0x11, 0x22, 0x33])
    c_zc_collect = bytes([0x23, 0x01, 1, 0, 2, 0, 0, 0])
    c_zc_report = bytearray(12)
    c_zc_report[0:2] = bytes([0x23, 0x01])
    c_zc_report[2] = 1
    c_zc_report[3] = 1
    c_zc_report[6:10] = bytes([0x78, 0x56, 0x34, 0x12])
    c_zc_report[10:12] = bytes([0x23, 0x01])
    c_ca_req = bytes([0x23, 0x61, 0x45, 1 | (5 << 2)])
    c_ca_reject = bytes([0x23, 0x61, 0x45, 0x02])
    c_group_req = bytes(range(8)) + bytes([1, 0x23, 0x61, 0x95])
    c_group_cnf = (bytes([0x56, 0x34, 0x12, 0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 1])
                   + bytes([0x23, 0x51]))
    c_ca_param = bytes([0x00, 0x00, 0x00])
    c_diagnose = bytes([0x01, 0x00, 0xAA])
    c_rf_conflict = bytes([0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 1, 0x29, 0x05])

    cases = {
        0x0000: (c_assoc_req, "站点MAC地址", "01 02 03 04 05 06"),
        0x0001: (c_assoc_cnf, "总分包数", "0"),
        0x0002: (c_gather, "站点1 TEI", "291"),
        0x0003: (c_proxy_req, "原因", "周期代理变更"),
        0x0004: (c_proxy_cnf, "子站点TEI[0]", "291"),
        0x0005: (c_proxy_bmp, "子站点位图", "2字节"),
        0x0006: (c_leave, "离线站点MAC[0]", "11 12 13 14 15 16"),
        0x0007: (c_heartbeat, "发现站点位图", "2字节"),
        0x0008: (c_discover, "信息单元1类型", "站点属性信息"),
        0x0009: (c_success, "子站点[0] 下行通信成功率", "90%"),
        0x000A: (c_conflict, "邻居网络[0]", "0x332211"),
        0x000B: (c_zc_collect, "采集周期", "二分之一电力线周期"),
        0x000C: (c_zc_report, "相线1过零NTB差值", "291"),
        0x0011: (c_ca_req, "训练序列频段标识", "0.781~11.96MHz"),
        0x0012: (c_ca_reject, "拒绝原因", "评估节点已满"),
        0x0013: (c_group_req, "邻居[0]", "TEI=291 类型=组成员 载波质量=5 无线质量=9"),
        0x0014: (c_group_cnf, "组员[0]", "TEI=291"),
        0x0015: (c_ca_param, "SAT模式标识", "子载波选择表"),
        0x004F: (c_diagnose, "芯片厂商ID", "HS"),
        0x0080: (c_rf_conflict, "邻居网络[0]", "信道号=41 option=0x05"),
    }
    check("正向用例覆盖全部20个MMTYPE", set(cases) == set(MMETYPE_NAMES))

    for mmtype in sorted(MMETYPE_NAMES):
        content, field_name, expect = cases[mmtype]
        mme = _mme(mmtype, content)
        rows = parse_management_message(mme, 0)
        row = find_row(rows, field_name)
        ok = row is not None and expect in " ".join(str(x) for x in row[:4])
        check(f"0x{mmtype:04X} 正向解析({field_name})", ok,
              f"got={row[:4] if row else None}")
        check(f"0x{mmtype:04X} 正向解析无数据不足", find_insufficient(rows) is None,
              f"got={find_insufficient(rows)}")
        # 0..min(len-1, 30) 全截断 + 空输入均不抛异常
        exc = None
        for cut in range(0, min(len(mme), 31)):
            try:
                parse_management_message(mme[:cut], 0)
            except Exception as e:  # noqa: BLE001
                exc = (cut, e)
                break
        check(f"0x{mmtype:04X} 截断/空输入不抛异常", exc is None, f"got={exc}")

    # 未知/保留 MMTYPE 原样输出
    unknown = _mme(0x00FF, bytes([0xAA, 0xBB]))
    rows = parse_management_message(unknown, 0)
    mm = find_row(rows, "管理消息类型(MMTYPE)")
    raw = find_row(rows, "报文内容")
    check("未知MMTYPE标为保留/未知", mm is not None and "保留/未知" in mm[3]
          and mm[2] == "0x00FF")
    check("未知MMTYPE内容原样输出", raw is not None and raw[1] == "AA BB")
    # 空/超短输入不抛异常
    ok = True
    for raw_bytes in (b"", b"\x13", b"\x13\x00", b"\x13\x00\x00"):
        try:
            parse_management_message(raw_bytes, 0)
        except Exception:  # noqa: BLE001
            ok = False
    check("空/超短MME输入不抛异常", ok)


def test_mme_sat_tables_100_101():
    """V6 表100/101：SAT 逐 bit 展开、最大段数、截断与调制映射一致性"""
    print("\nTest: MME SAT 表100/101 逐 bit 展开")
    from gw_new_gen_mme_parser import parse_management_message, _BITLOAD_MOD
    from gw_new_gen_cmd_payloads import _EXT_MODULATIONS

    check("表100/101 调制映射与检测扩展命令一致",
          _BITLOAD_MOD == _EXT_MODULATIONS
          and _BITLOAD_MOD == {0: "不使用", 1: "BPSK", 2: "QPSK", 3: "16QAM"})

    def _sat_mme(mode, table, snr_valid=0):
        b0 = ((len(table) & 0x7F) << 1) | (snr_valid & 1)
        c0 = (mode & 1) << 1
        content = bytes([b0, c0, 0x00])
        if snr_valid:
            content += bytes([0x21, 0x43, 0x65, 0x87])
        content += table
        return bytes([0x15, 0x00, 0x00, 0x00]) + content

    # 表100 子载波选择表：2段，段0 bits0/7 → 组0/7；段1 bits0/2 → 组8/10
    tbl100 = bytes([0x01, 0x81, 0x05])
    rows = parse_management_message(_sat_mme(0, tbl100), 0)
    segs = find_row(rows, "子载波段个数")
    check("表100 段数=2", segs is not None and segs[2] == "2段")
    s0 = find_row_at(rows, "子载波段0", 8)
    check("表100 段0已使用组0,7 + 绝对偏移8..9",
          s0 is not None and "使用子载波组: 0,7" in s0[2]
          and s0[4] == 8 and s0[5] == 9, f"got={s0}")
    s1 = find_row_at(rows, "子载波段1", 9)
    check("表100 段1已使用组8,10 + 绝对偏移9..10",
          s1 is not None and "使用子载波组: 8,10" in s1[2]
          and s1[4] == 9 and s1[5] == 10, f"got={s1}")
    # 全0段输出“全部不使用”
    rows_zero = parse_management_message(_sat_mme(0, bytes([0x00, 0x00])), 0)
    z0 = find_row(rows_zero, "子载波段0")
    check("表100 全0段=全部不使用", z0 is not None and z0[2] == "全部不使用")

    # 表101 比特加载表：2段，段0 0xE4 → 不使用/BPSK/QPSK/16QAM
    tbl101 = bytes([0x21, 0xE4, 0xFF])   # 头: 段数N=1(2段), 保留=1
    rows = parse_management_message(_sat_mme(1, tbl101), 0)
    head = find_row(rows, "SAT比特加载表")
    check("表101 头保留位=0x1", head is not None and "保留=0x1" in head[2])
    b0row = find_row_at(rows, "子载波段0", 8)
    check("表101 段0调制映射",
          b0row is not None and b0row[2] == "不使用 | BPSK | QPSK | 16QAM"
          and b0row[4] == 8 and b0row[5] == 9, f"got={b0row}")
    b1row = find_row_at(rows, "子载波段1", 9)
    check("表101 段1全16QAM",
          b1row is not None and b1row[2] == "16QAM | 16QAM | 16QAM | 16QAM")

    # 表100 最大段数 16（4bit N=15）
    max100 = bytearray([0x0F]) + bytearray(16)
    max100[-1] = 0x80   # 第16段(seg=15)最高bit → 组 15*8+7=127
    rows = parse_management_message(_sat_mme(0, bytes(max100)), 0)
    last100 = find_row(rows, "子载波段15")
    check("表100 最大16段", find_row(rows, "子载波段个数")[2] == "16段"
          and last100 is not None and "127" in last100[2], f"got={last100}")
    # 表101 最大段数 32（5bit N=31）
    max101 = bytearray([0x1F]) + bytearray(32)
    max101[-1] = 0xFF
    rows = parse_management_message(_sat_mme(1, bytes(max101)), 0)
    last101 = find_row(rows, "子载波段31")
    check("表101 最大32段", find_row(rows, "子载波段个数")[2] == "32段"
          and last101 is not None and "16QAM | 16QAM | 16QAM | 16QAM" in last101[2],
          f"got={last101}")

    # 表100 截断：声明5段但仅2段数据
    trunc = parse_management_message(_sat_mme(0, bytes([0x04, 0x01, 0x02])), 0)
    check("表100 截断提示", find_insufficient(trunc) is not None)
    check("表100 截断仅展开已存在段",
          find_row(trunc, "子载波段1") is not None
          and find_row(trunc, "子载波段2") is None)
    # 表101 截断：声明4段但仅1段数据
    trunc2 = parse_management_message(_sat_mme(1, bytes([0x03, 0x1B])), 0)
    check("表101 截断提示", find_insufficient(trunc2) is not None)
    check("表101 截断仅展开已存在段",
          find_row(trunc2, "子载波段0") is not None
          and find_row(trunc2, "子载波段1") is None)
    # 0x0015 全截断不抛异常
    full = _sat_mme(1, tbl101, snr_valid=1)
    ok = True
    for cut in range(0, len(full)):
        try:
            parse_management_message(full[:cut], 0)
        except Exception:  # noqa: BLE001
            ok = False
            break
    check("0x0015 SAT报文全截断不抛异常", ok)


def find_row(table, name_contains):
    for row in table:
        if name_contains in row[0]:
            return row
    return None


def find_row_at(table, name_contains, byte_start):
    for row in table:
        if name_contains in row[0] and row[4] == byte_start:
            return row
    return None


def find_insufficient(table):
    for row in table:
        if any("数据不足" in str(cell) for cell in (row[0], row[2], row[3])):
            return row
    return None


if __name__ == "__main__":
    test_app_after_fc()
    test_false_positive_rejection()
    test_hcs_pb_app()
    test_mac_header_app()
    test_confirm_deny()
    test_time_sync()
    test_msg_id_lookup()
    test_short_frame()
    test_version_detection_row()
    test_std_mac_header_versioning()
    test_singlehop_header_versioning()
    test_direct_mgmt_after_fc()
    test_fc_vf_v6_layout()
    test_fc_vf_v6_other_frames()
    test_mme_v6_types()
    test_sof_fc_not_misread_as_mme()
    test_efc_tables_11_13()
    test_efc_offsets_and_truncation()
    test_hrf_vf_tables_17_18_19()
    test_mme_group_req_cnf_tables_102_105()
    test_mme_all_types_positive_and_truncation()
    test_mme_sat_tables_100_101()
    print(f"\n═══ 结果: {passed} 通过, {failed} 失败 ═══")
    if failed > 0:
        sys.exit(1)
