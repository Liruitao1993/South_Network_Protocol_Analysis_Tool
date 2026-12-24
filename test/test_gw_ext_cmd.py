# -*- coding: utf-8 -*-
"""测试检测扩展命令解析（1.2 检测扩展命令，复用通信测试0x0006）"""

import _path_setup  # noqa: E402

import sys
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from gw_new_gen_cmd_payloads import _parse_comm_test

passed = 0
failed = 0


def check(name, table, field, expect_in):
    global passed, failed
    for row in table:
        if field in str(row[0]):
            text = ' '.join(str(x) for x in row[:4])
            if expect_in in text:
                print(f"  [OK] {field}: {row[2]}")
                passed += 1
                return
            else:
                print(f"  [FAIL] {field}: 期望含'{expect_in}', 实际'{text}'")
                failed += 1
                return
    print(f"  [FAIL] 未找到字段: {field}")
    failed += 1


def check_true(name, cond, detail=""):
    global passed, failed
    if cond:
        print(f"  [OK] {name}")
        passed += 1
    else:
        print(f"  [FAIL] {name} {detail}")
        failed += 1


def has_row(table, field, expect_in=None):
    for row in table:
        if field in str(row[0]):
            if expect_in is None:
                return True
            text = ' '.join(str(x) for x in row[:4])
            if expect_in in text:
                return True
    return False


# 1. 普通通信测试(mode=0) 不受影响
print("Test 1: 普通通信测试")
t = _parse_comm_test(bytes.fromhex("41000203AABB"), 0, 0)
check("T1", t, "规约类型", "DL/T 645-2007")
check("T1", t, "转发数据长度", "48字节")
check("T1", t, "测试数据", "2字节")

# 2. 模式3: HPLC物理层透传, 持续30分钟(0x01E: 低4=E→b2高4位, 高8=0x01→b3)
print("Test 2: HPLC物理层透传")
t = _parse_comm_test(bytes.fromhex("0130E0010000"), 0, 0)
check("T2", t, "测试模式", "HPLC物理层透传")
check("T2", t, "持续时间", "30分钟")

# 3. 模式6: 频段切换(载波切频)→12bit 配置值 = 目标频段值=2(小端: b2高4位为低4位、b3为高8位)
#    文档「原有测试命令」第6条: 值0/1/2 → 通信频段0/1/2（**不是** Option+无线信道号，那是模式8）
print("Test 3: 频段切换")
t = _parse_comm_test(bytes.fromhex("016020000000"), 0, 0)
check("T3", t, "测试模式", "频段切换")
check("T3", t, "频段值", "通信频段2")
check("T3", t, "频段值", "0.781~2.930MHz")
# 模式6 不应出现无线信道相关字段（回归：曾与模式8 合并解析）
if any("无线信道" in str(r[0]) for r in t):
    print("  [FAIL] T3 模式6 不应出现无线信道字段")
    failed += 1
else:
    print("  [OK] T3 模式6 无无线信道字段")
    passed += 1

# 4. 模式8: 无线信道切换 Option=1 信道=36
print("Test 4: 无线信道切换")
t = _parse_comm_test(bytes.fromhex("018010240000"), 0, 0)
check("T4", t, "Option值", "Option 1")
check("T4", t, "无线信道号", "信道 36")

# 5. 模式12: PLC到RF回传, 60分钟(0x03C: 低4=C→b2高4位, 高8=3→b3), PHR_MCS=5 PSDU_MCS=3 PbSIZE=9
print("Test 5: PLC到RF物理层回传")
t = _parse_comm_test(bytes.fromhex("01C0C0035093"), 0, 0)
check("T5", t, "测试模式", "PLC到RF物理层回传")
check("T5", t, "PHR_MCS", "MCS 5")
check("T5", t, "PSDU_MCS", "MCS 3")
check("T5", t, "PbSIZE", "9")

# 6. 模式13: 安全测试SM3, 仅随机数(前5段长度0)
print("Test 6: 安全测试模式-SM3")
# 10分钟(0x00A: 低4=A→b2高4位, 高8=0→b3)
t = _parse_comm_test(bytes.fromhex("01D0A0000200" + "0000000000" + "0400DEADBEEF"), 0, 0)
check("T6", t, "测试模式", "安全测试模式")
check("T6", t, "安全测试模式", "SM3算法测试")
check("T6", t, "随机数/明文/密文", "4字节")

# 7. 模式15/子6: CCO信标机制切换=1
print("Test 7: 新一代模式-信标机制切换")
# ng_mode=6(b2低4位), 数据转发长度=1(低4=1→b2高4位, 高8=0→b3)
t = _parse_comm_test(bytes.fromhex("01F01600000001"), 0, 0)
check("T7", t, "新一代测试模式", "CCO信标机制切换")
check("T7", t, "信标机制", "立即切换到竞争机制")

# 8. 模式15/子1: 信道探测帧发送(4B)
print("Test 8: 新一代模式-信道探测帧发送")
# ng_mode=1, 数据转发长度=4(低4=4→b2高4位)
t = _parse_comm_test(bytes.fromhex("01F04100000001020304"), 0, 0)
check("T8", t, "子载波组", "1")
check("T8", t, "TF符号数", "2")
check("T8", t, "训练序列频段", "4")

# 9. 模式15/子8: 指定TEI×4 (1,2,3,4)
# TEI1=b0+b1低4=1; TEI2=b1高4+b2=2→b2=0; TEI3=b3+b4低4=3; TEI4=b4高4+b5=4→b4=0x40
print("Test 9: 新一代模式-指定DUT TEI")
# ng_mode=8, 数据转发长度=6(低4=6→b2高4位)
t = _parse_comm_test(bytes.fromhex("01F068000000012000034000"), 0, 0)
check("T9", t, "TEI1", "TEI=1")
check("T9", t, "TEI2", "TEI=2")
check("T9", t, "TEI3", "TEI=3")
check("T9", t, "TEI4", "TEI=4")

# 10. 模式15/子5: 比特加载表
print("Test 10: 新一代模式-动态加载参数(比特加载表)")
# ng_mode=5, 数据转发长度=5(低4=5→b2高4位)
t = _parse_comm_test(bytes.fromhex("01F0550000000103001BE4"), 0, 0)
check("T10", t, "参数表类型", "比特加载表")
check("T10", t, "子载波段个数", "1段")
check("T10", t, "子载波段0", "16QAM")

# 11. 模式15/子2: 被动信道探测(TF位置=1, payload=3B)
print("Test 11: 新一代模式-被动信道探测")
# ng_mode=2, 数据转发长度=8(低4=8→b2高4位)
t = _parse_comm_test(bytes.fromhex("01F0820000000102030403AABBCC"), 0, 0)
check("T11", t, "TF位置", "数据载荷之前")
check("T11", t, "Payload长度", "3字节")
check("T11", t, "Payload数据", "3字节")

# 12. 模式15/子7: DUT发送模式切换(强制OFDMA, 1用户)
print("Test 12: 新一代模式-DUT发送模式切换")
# 发送模式=1 FCH=2 eFCH=3 用户数=0(1个) 用户0: TF=4 TEI=5 TMI=6 RU=7 payload=2B
# blk: 04 05 00 60 70 → TF=4, TEI=0x005, TMI=(0>>4)|(6<<4)=0x60? 重新算:
# TEI = blk[1]|((blk[2]&0xF)<<8) = 0x05|0 = 5 ✓ (blk[2]=0x00)
# TMI = (blk[2]>>4)|((blk[3]&0xF)<<4) = 0|(6<<4)=0x60=96
# 想要 TMI=6: blk[3]低4=6, blk[2]高4=0 → TMI=(0)|(6<<4)... 不对, TMI是8bit=blk[2]高4+blk[3]低4
# 文档: TMI=字节5(4-7)+字节6(0-3) → TMI = (blk[2]>>4) | ((blk[3]&0xF)<<4)
# TMI=0x06: blk[2]>>4=6, blk[3]低4=0 → blk[2]=0x60
# RU = (blk[3]>>4)|((blk[4]&0xF)<<4) = 0x07: blk[3]>>4=7, blk[4]低4=0 → blk[3]=0x70
# blk = 04 05 60 70 00, payload=AA BB
# 字节2=0x03: eFCH=3(低6bit), 用户数字段=0(高2bit)→用户数=1
# ng_mode=7, 数据转发长度=9(低4=9→b2高4位)
t = _parse_comm_test(bytes.fromhex("01F097000000" + "010203" + "0405607000" + "AABB"), 0, 0)
check("T12", t, "发送模式", "强制OFDMA")
check("T12", t, "用户数", "1个站点")
check("T12", t, "用户0 TEI", "TEI=5")
check("T12", t, "用户0 TMI", "TMI=6")
check("T12", t, "用户0 Payload", "2字节")

# 13. 用户实际载荷 81 61 20 00 00 00: hdr_len小端组合=6, 切频 目标频段值=2, 无数据域
print("Test 13: 频段切换-实际帧hdr_len小端")
t = _parse_comm_test(bytes.fromhex("816120000000"), 0, 0)
check("T13", t, "报文头长度", "6")
check("T13", t, "测试模式", "频段切换")
check("T13", t, "频段值", "通信频段2")
# 载荷恰好6字节, 不应出现"尾部数据"或"数据域"行
if any(("尾部数据" in str(r[0])) or ("数据域" in str(r[0])) for r in t):
    print("  [FAIL] T13 载荷6字节不应有尾部/数据域行")
    failed += 1
else:
    print("  [OK] T13 无尾部/数据域行")
    passed += 1

# 14. 用户完整帧(145B): FC+PBH+MSDU+ICV+填充+PBCS 经parser完整链路
print("Test 14: 完整帧链路解析(ICV/填充/PBCS)")
from gw_new_gen_parser import get_gw_new_gen_parser
_frame = bytes.fromhex(
    'C00000FF1F000000300A00FF00000100001106000081612000000094CD7089'
    + '00' * 111 + '9BFA85')
t14 = get_gw_new_gen_parser().parse_to_table(_frame)
check("T14", t14, "报文头长度", "6")
check("T14", t14, "频段值", "通信频段2")
check("T14", t14, "完整性校验(ICV)", "校验通过")
check("T14", t14, "物理块填充", "111字节")
check("T14", t14, "PBCS", "0x85FA9B")
check("T14", t14, "物理块头", "序列号=0")

# 15. 模式6: 1.2 文档频段 0-6 全量与保留值
print("Test 15: 模式6 频段3-6与保留值")
for band_val, band_text in (
    (3, "1.758~2.930MHz"),
    (4, "0.781~5.615MHz"),
    (5, "0.781~11.96MHz"),
    (6, "6.08~11.962MHz"),
):
    t = _parse_comm_test(bytes([0x01, 0x60, band_val << 4, 0x00, 0x00, 0x00]), 0, 0)
    check(f"T15 band{band_val}", t, "测试模式", "频段切换")
    check(f"T15 band{band_val}", t, "转发数据的规约类型", "透明传输")
    check(f"T15 band{band_val}", t, "频段值", f"通信频段{band_val}")
    check(f"T15 band{band_val}", t, "频段值", band_text)
    check_true(f"T15 band{band_val} 无无线信道字段",
               not any("无线信道" in str(r[0]) for r in t))
t = _parse_comm_test(bytes([0x01, 0x60, 0x70, 0x00, 0x00, 0x00]), 0, 0)
check("T15 band7 保留", t, "频段值", "保留(7)")

# 16. 测试模式 1-15（含保留14）基础字段
print("Test 16: 测试模式 1-15 全量基础字段")
mode_expect = {
    1: "转发应用层报文至应用层串口信道",
    2: "转发应用层报文至载波信道",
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
    14: "保留(14)",
    15: "新一代扩展测试模式",
}
for mode, name in mode_expect.items():
    if mode == 1:
        payload = bytes([0x01, 0x10, 0x00, 0x00, 0x00, 0x00])
    elif mode == 2:
        payload = bytes([0x01, 0x20, 0x00, 0x00, 0x00, 0x00])
    elif mode in (3, 4, 5, 9, 10, 11, 13):
        # 配置值=30分钟
        payload = bytes([0x01, mode << 4, 0xE0, 0x01,
                         0x02 if mode == 13 else 0x00, 0x00])
    elif mode == 6:
        payload = bytes([0x01, 0x60, 0x20, 0x00, 0x00, 0x00])   # 频段2
    elif mode == 7:
        payload = bytes([0x01, 0x70, 0x20, 0x00, 0x00, 0x00])   # ToneMask 2
    elif mode == 8:
        payload = bytes([0x01, 0x80, 0x10, 0x24, 0x00, 0x00])   # Option1 信道36
    elif mode == 12:
        payload = bytes([0x01, 0xC0, 0xE0, 0x01, 0x50, 0x93])   # 30min, MCS5/3, PbSIZE9
    elif mode == 14:
        payload = bytes([0x01, 0xE0, 0x00, 0x00, 0x00, 0x00])
    else:  # 15: 子模式1 + 4B数据
        payload = bytes([0x01, 0xF0, 0x41, 0x00, 0x00, 0x00, 1, 2, 3, 4])
    t = _parse_comm_test(payload, 0, 0)
    check(f"T16 mode{mode}", t, "测试模式", name)
    if mode != 15:
        check(f"T16 mode{mode}", t, "转发数据的规约类型", "")
    if mode in (3, 4, 5, 9, 10, 11, 12, 13):
        check(f"T16 mode{mode}", t, "模式持续时间", "30分钟")
    if mode == 1:
        check("T16 mode1", t, "模式持续时间", "文档要求填0")
    if mode == 7:
        check("T16 mode7", t, "目标ToneMask", "频段2 ToneMask配置")
    if mode == 8:
        check("T16 mode8", t, "Option值", "Option 1")
        check("T16 mode8", t, "无线信道号", "信道 36")
    if mode == 12:
        check("T16 mode12", t, "PHR_MCS", "MCS 5")
        check("T16 mode12", t, "PSDU_MCS", "MCS 3")
        check("T16 mode12", t, "PbSIZE", "9")
    if mode != 13:
        check(f"T16 mode{mode}", t, "安全测试模式字段", "0(应为0)")
    if mode == 14:
        check("T16 mode14", t, "配置值", "0x000")
    if mode == 15:
        check("T16 mode15", t, "新一代测试模式", "信道探测帧发送模式")

# 17. 保留枚举值均显式输出“保留”
print("Test 17: 保留值显式标记")
t = _parse_comm_test(bytes([0x01, 0x70, 0x40, 0x00, 0x00, 0x00]), 0, 0)
check("T17 ToneMask4", t, "目标ToneMask", "保留(4)")
t = _parse_comm_test(bytes([0x01, 0xD0, 0x00, 0x00, 0x0D, 0x00]), 0, 0)
check("T17 安全模式13", t, "安全测试模式", "保留(13)")
t = _parse_comm_test(bytes([0x01, 0xD0, 0x00, 0x00, 0x00, 0x00]), 0, 0)
check("T17 安全模式0", t, "安全测试模式", "保留(0)")
t = _parse_comm_test(bytes([0x01, 0xF0, 0x16, 0x00, 0x00, 0x00, 0x03]), 0, 0)
check("T17 信标机制3", t, "信标机制", "保留(3)")
t = _parse_comm_test(bytes([0x01, 0xF0, 0x52, 0x00, 0x00, 0x00, 3, 2, 3, 4, 5]), 0, 0)
check("T17 TF位置3", t, "TF位置", "保留(3)")
t = _parse_comm_test(bytes([0x01, 0xF0, 0x87, 0x00, 0x00, 0x00, 3, 2, 3, 4, 5, 6, 7, 8]), 0, 0)
check("T17 发送模式3", t, "发送模式", "保留(3)")
t = _parse_comm_test(bytes([0x01, 0xF0, 0x55, 0x00, 0x00, 0x00, 3, 2, 0xAA, 0xBB]), 0, 0)
check("T17 参数表类型3", t, "参数表类型", "保留(3)")
t = _parse_comm_test(bytes([0x01, 0xF0, 0x0A, 0x00, 0x00, 0x00, 0xAA]), 0, 0)
check("T17 新一代模式10保留", t, "新一代测试模式", "保留(10)")

# 18. 模式15 子模式 1-9 全覆盖
print("Test 18: 模式15 子模式 1-9")
ng_frames = [
    (1, bytes([0x01, 0xF0, 0x41, 0x00, 0x00, 0x00, 1, 2, 3, 4]),
     "信道探测帧发送模式"),
    (2, bytes([0x01, 0xF0, 0x82, 0x00, 0x00, 0x00, 1, 2, 3, 4, 3, 0xAA, 0xBB, 0xCC]),
     "被动信道探测帧发送模式"),
    (3, bytes([0x01, 0xF0, 0x03, 0x00, 0x00, 0x00, 0xAA]),
     "动态加载发送模式(比特加载)"),
    (4, bytes([0x01, 0xF0, 0x04, 0x00, 0x00, 0x00, 0xBB]),
     "动态加载发送模式(子载波选择)"),
    (5, bytes([0x01, 0xF0, 0x55, 0x00, 0x00, 0x00, 2, 3, 0x21, 0x81, 0x05]),
     "动态加载参数配置操作"),
    (6, bytes([0x01, 0xF0, 0x16, 0x00, 0x00, 0x00, 0x00]),
     "CCO信标机制切换"),
    (7, bytes([0x01, 0xF0, 0x17, 0x00, 0x00, 0x00,
               1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17]),
     "DUT发送模式切换"),
    (8, bytes([0x01, 0xF0, 0x68, 0x00, 0x00, 0x00, 1, 0x20, 0x00, 3, 0x40, 0x00]),
     "指定DUT TEI"),
    (9, bytes([0x01, 0xF0, 0x69, 0x00, 0x00, 0x00, 1, 0x20, 0x00, 3, 0x40, 0x00]),
     "指定DUT TEI"),
]
for submode, payload, expect_name in ng_frames:
    t = _parse_comm_test(payload, 0, 0)
    check(f"T18 submode{submode}", t, "新一代测试模式", expect_name)

# 子模式5：子载波选择表 + 比特加载表（含保留位/截断/绝对偏移）
t = _parse_comm_test(
    bytes([0x01, 0xF0, 0x55, 0x00, 0x00, 0x00, 2, 3, 0x21, 0x81, 0x05]), 0, 0)
check("T18 子模式5", t, "参数表类型", "子载波选择表")
check("T18 子模式5", t, "子载波段个数", "2段")
check_true("T18 子模式5 表头保留=2", has_row(t, "保留", "保留(2)"))
check("T18 子模式5", t, "子载波段0", "0,7")
check("T18 子模式5", t, "子载波段1", "8,10")
# 子模式5 比特加载表（T10 已覆盖），再验保留位和映射
t = _parse_comm_test(
    bytes([0x01, 0xF0, 0x55, 0x00, 0x00, 0x00, 1, 3, 0x21, 0x1B, 0xE4]), 0, 0)
check("T18 子模式5", t, "参数表类型", "比特加载表")
check_true("T18 子模式5 表头保留=1", has_row(t, "保留", "保留(1)"))
check("T18 子模式5", t, "子载波段0", "16QAM")
# 子模式5 截断：参数表长度>实际，且表头段数>实际段数
t = _parse_comm_test(
    bytes([0x01, 0xF0, 0x55, 0x00, 0x00, 0x00, 1, 4, 0x03, 0x1B]), 0, 0)
check("T18 子模式5 截断", t, "参数表(数据不足)", "4字节, 实际仅2字节")
check("T18 子模式5 截断", t, "比特加载表(数据不足)", "声明4段, 实际仅1段")
# 子模式5 两张表的段绝对偏移必须 end=start+1
from gw_new_gen_cmd_payloads import _parse_bitloading_table, _parse_subcarrier_table
_rows_b = []
_parse_bitloading_table(_rows_b, bytes([0x00, 0x1B]), 20)
_seg_b = next(r for r in _rows_b if "子载波段0" in str(r[0]))
check_true("T18 表101段偏移=21..22", _seg_b[4] == 21 and _seg_b[5] == 22, str(_seg_b))
_rows_s = []
_parse_subcarrier_table(_rows_s, bytes([0x00, 0x81]), 30)
_seg_s = next(r for r in _rows_s if "子载波段0" in str(r[0]))
check_true("T18 表100段偏移=31..32", _seg_s[4] == 31 and _seg_s[5] == 32, str(_seg_s))

# 子模式6: 信标机制 0/1/2
for mech_val, mech_text in ((0, "固定信标机制"),
                            (1, "组网完成后立即切换到竞争机制"),
                            (2, "组网完成后自主决定何时切换到竞争机制")):
    t = _parse_comm_test(bytes([0x01, 0xF0, 0x16, 0x00, 0x00, 0x00, mech_val]), 0, 0)
    check(f"T18 信标机制{mech_val}", t, "信标机制", mech_text)

# 子模式7: 多用户 payload 可整除 → 均分；不可整除 → 原样剩余数据
u0 = bytes([4, 5, 0x60, 0x70, 0x00])
u1 = bytes([8, 9, 0xA0, 0xB0, 0x00])
data7 = bytes([1, 2, (1 << 6) | 3]) + u0 + u1 + bytes([0xAA, 0xBB, 0xCC, 0xDD])
payload7 = bytes([0x01, 0xF0, ((len(data7) & 0xF) << 4) | 7, len(data7) >> 4, 0, 0]) + data7
t = _parse_comm_test(payload7, 0, 0)
check("T18 子模式7 两用户", t, "用户数", "2个站点")
check("T18 子模式7 两用户", t, "用户0 TEI", "TEI=5")
check("T18 子模式7 两用户", t, "用户1 TEI", "TEI=9")
check("T18 子模式7 两用户", t, "用户1 TMI", "TMI=10")
check("T18 子模式7 两用户", t, "用户1 频段", "RU=11")
check("T18 子模式7 两用户", t, "用户0 保留", "保留")
check("T18 子模式7 用户0 Payload", t, "用户0 Payload", "AA BB")
check("T18 子模式7 用户1 Payload", t, "用户1 Payload", "CC DD")
data7b = bytes([1, 2, (1 << 6) | 3]) + u0 + u1 + bytes([0xAA, 0xBB, 0xCC])
payload7b = bytes([0x01, 0xF0, ((len(data7b) & 0xF) << 4) | 7, len(data7b) >> 4, 0, 0]) + data7b
t = _parse_comm_test(payload7b, 0, 0)
check("T18 子模式7 不可整除", t, "用户Payload(原始剩余数据)", "AA BB CC")
check("T18 子模式7 不可整除", t, "用户Payload(原始剩余数据)", "未定义")
check_true("T18 子模式7 不可整除不伪造均分",
           not has_row(t, "用户0 Payload") and not has_row(t, "用户1 Payload"))

# 子模式8/9: 4×12bit TEI
for submode in (8, 9):
    t = _parse_comm_test(
        bytes([0x01, 0xF0, (6 << 4) | submode, 0x00, 0x00, 0x00,
               1, 0x20, 0x00, 3, 0x40, 0x00]), 0, 0)
    check(f"T18 子模式{submode}", t, "TEI1", "TEI=1")
    check(f"T18 子模式{submode}", t, "TEI2", "TEI=2")
    check(f"T18 子模式{submode}", t, "TEI3", "TEI=3")
    check(f"T18 子模式{submode}", t, "TEI4", "TEI=4")

# 19. 模式13 安全测试：变长段子集（AES解密 key+IV+cipher、验签公钥x/y+r/s+随机数、仅随机数）
print("Test 19: 模式13 安全测试变长段")
# AES-CBC解密(子模式8): 密钥2B + IV2B + 密文4B（紧凑子集）
sec_data = bytes([0x02, 0xAA, 0xBB, 0x02, 0xCC, 0xDD, 0x04, 0x00, 0x01, 0x02, 0x03, 0x04])
payload = bytes([0x01, 0xD0, 0xE0, 0x01, 0x08, 0x00]) + sec_data
t = _parse_comm_test(payload, 0, 0)
check("T19 AES解密", t, "安全测试模式", "AES-CBC解密测试")
check("T19 AES解密", t, "密钥/MAC(TAG)", "2字节")
check("T19 AES解密", t, "IV/公钥x", "2字节")
check("T19 AES解密", t, "随机数/明文/密文", "4字节")
check("T19 AES解密", t, "随机数/明文/密文", "04 00 01 02 03 04")
check("T19 AES解密", t, "密钥/MAC(TAG)", "紧凑布局")
# ECC验签(子模式4): 公钥x2B + 公钥y2B + r1B + s1B + 随机数3B（紧凑子集）
sec_verify = bytes([0x02, 0xAA, 0xBB, 0x02, 0xCC, 0xDD, 0x01, 0x11,
                    0x01, 0x22, 0x03, 0x00, 0xDE, 0xAD, 0xBE])
payload = bytes([0x01, 0xD0, 0xE0, 0x01, 0x04, 0x00]) + sec_verify
t = _parse_comm_test(payload, 0, 0)
check("T19 ECC验签", t, "安全测试模式", "ECC验签测试")
check("T19 ECC验签", t, "IV/公钥x", "02 AA BB")
check("T19 ECC验签", t, "公钥y", "02 CC DD")
check("T19 ECC验签", t, "签名r", "01 11")
check("T19 ECC验签", t, "签名s", "01 22")
check("T19 ECC验签", t, "随机数/明文/密文", "3字节")
check("T19 ECC验签", t, "随机数/明文/密文", "03 00 DE AD BE")
# 仅随机数（省略前5段0长度占位）: 子模式2 SM3
payload = bytes([0x01, 0xD0, 0xE0, 0x01, 0x02, 0x00, 0x04, 0x00, 0xDE, 0xAD, 0xBE, 0xEF])
t = _parse_comm_test(payload, 0, 0)
check("T19 仅随机数(紧凑)", t, "随机数/明文/密文", "4字节")
check("T19 仅随机数(紧凑)", t, "随机数/明文/密文", "04 00 DE AD BE EF")
# 截断：密文长度4但实际0字节
trunc_sec = bytes([0x01, 0xD0, 0xE0, 0x01, 0x08, 0x00,
                   0x02, 0xAA, 0xBB, 0x02, 0xCC, 0xDD, 0x04, 0x00])
t = _parse_comm_test(trunc_sec, 0, 0)
check_true("T19 安全段截断提示",
           any("数据不足" in str(r[0]) and "长度字段=4" in str(r[3]) for r in t),
           f"rows={[r[:4] for r in t]}")
# 模式13 全截断不抛异常
full_sec = bytes([0x01, 0xD0, 0xE0, 0x01, 0x08, 0x00]) + sec_data
ok = True
for cut in range(0, len(full_sec)):
    try:
        _parse_comm_test(full_sec[:cut], 0, 0)
    except Exception:  # noqa: BLE001
        ok = False
        break
check_true("T19 模式13 全截断不抛异常", ok)

# 20. 全模式/全子模式截断输入不抛异常
print("Test 20: 截断输入容错")
ok = True
detail = ""
for mode in range(1, 16):
    base = bytes([0x01, mode << 4, 0x41, 0x00, 0x00, 0x00, 0x01, 0x02, 0x03, 0x04])
    for cut in range(0, len(base)):
        try:
            _parse_comm_test(base[:cut], 0, 0)
        except Exception as exc:  # noqa: BLE001
            ok = False
            detail = f"mode={mode} cut={cut}: {exc!r}"
            break
    if not ok:
        break
check_true("T20 模式1-15 全截断不抛异常", ok, detail)
ok = True
detail = ""
ng_bases = [
    bytes([0x01, 0xF0, 0x41, 0x00, 0x00, 0x00, 1, 2, 3, 4]),
    bytes([0x01, 0xF0, 0x82, 0x00, 0x00, 0x00, 1, 2, 3, 4, 3, 0xAA, 0xBB, 0xCC]),
    bytes([0x01, 0xF0, 0x55, 0x00, 0x00, 0x00, 1, 3, 0x21, 0x1B, 0xE4]),
    bytes([0x01, 0xF0, 0x16, 0x00, 0x00, 0x00, 0x01]),
    bytes([0x01, 0xF0, 0x17, 0x01, 0x00, 0x00] + [1] * 17),
    bytes([0x01, 0xF0, 0x68, 0x00, 0x00, 0x00, 1, 0x20, 0x00, 3, 0x40, 0x00]),
]
for base in ng_bases:
    for cut in range(0, len(base)):
        try:
            _parse_comm_test(base[:cut], 0, 0)
        except Exception as exc:  # noqa: BLE001
            ok = False
            detail = f"cut={cut}: {exc!r}"
            break
    if not ok:
        break
check_true("T20 模式15 子模式全截断不抛异常", ok, detail)
# 头部不足4字节 + 4/5字节截断应输出数据不足而非异常
for short in (b"", bytes([1]), bytes([1, 0x30]), bytes([1, 0x30, 0x00]),
              bytes([1, 0x30, 0x00, 0x00]), bytes([1, 0x30, 0x00, 0x00, 0x00])):
    t = _parse_comm_test(short, 0, 0)
    check_true(f"T20 短输入{len(short)}B 数据不足",
               has_row(t, "数据不足"))

print(f"\n═══ 结果: {passed} 通过, {failed} 失败 ═══")
sys.exit(1 if failed else 0)

