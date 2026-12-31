# -*- coding: utf-8 -*-
"""台区拓扑关系识别扩展（通感一体物联版 §5.5.1 DL/T645）解析 / 组帧 / 协议0 回归。

规范：``协议文档/6.645协议/中国南方电网有限责任公司宽带双模通信模块（通感一体物联版）技术规范书``
§5.5 「台区拓扑关系识别方案扩展命令」→ §5.5.1 DL/T 645 扩展协议。

覆盖：
  [1] DI 元数据 / 合并 / 查询页 / 645 协议测试库
  [2] 09080109 设置特征信号发送指令：写请求（无密码/操作者）+ 94H 正常应答 + D4H 异常码
  [3] 09080018 读取识别结果记录：9 字节读请求 + 应答记录（时间/相位/S1/S2/SN/特征码）
  [4] 09080500~FA 识别结果事件 / 09080700~0A 特征信号发送记录
  [5] 组帧模板 / 读请求带参 / length_warning / 非法输入
  [6] 协议0 添加任务 / 上报任务数据承载内层 645 的解析与表格展开
  [7] 协议0 档案抄读数据项 build_645_read（09080018 带 9 字节参数）

运行：``python test/test_dlt645_topology_ext.py``
"""

import _path_setup  # noqa: E402,F401

import struct  # noqa: E402
import sys  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import archive_copy_items as ACI  # noqa: E402
import dlt645_frame_schema as S  # noqa: E402
import dlt645_test_core as TC  # noqa: E402
import dlt645_topology_ext as ext  # noqa: E402
from dlt645_di_lookup import get_dlt645_di_lookup  # noqa: E402
from dlt645_frame_gen import DLT645FrameGenerator, encode_di  # noqa: E402
from dlt645_parser import DLT645Parser  # noqa: E402
from protocol_parser import ProtocolFrameParser  # noqa: E402

PASS = 0
FAIL = 0

GEN = DLT645FrameGenerator()
PARSER = DLT645Parser()
ADDR = "000000000001"


def check(cond, msg):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {msg}")
    else:
        FAIL += 1
        print(f"  [FAIL] {msg}")


def rows_map(rows):
    out = {}
    for row in rows:
        if len(row) == 4:
            out[str(row[0]).strip()] = (str(row[1]), str(row[2]), str(row[3]))
        elif len(row) == 3:
            out[str(row[0]).strip()] = (str(row[1]), "", str(row[2]))
        else:
            out[str(row[0]).strip()] = ("", "", "")
    return out


def parse_frame(frame: bytes) -> dict:
    res = PARSER.parse(frame)
    return {"res": res, "rows": rows_map(res.get("fields") or [])}


def make_fields(di: str, direction: str = "req", func: int = 0x14) -> dict:
    fv = {"数据标识 DI": di}
    for spec in S.build_di_fields(di, direction, func):
        fv[spec["name"]] = spec.get("default", "")
    return fv


def make_frame(direction: str, func: int, di: str, fv=None, addr=ADDR) -> bytes:
    values = {"数据标识 DI": di}
    values.update(fv or {})
    return GEN.generate_frame((direction, func), values, addr)


def make_record(t_raw: bytes, phase: int, s1: float, s2: float, sn: float,
                code: bytes = b"\xaa\xe9", ext: bytes = b"\x00" * 12) -> bytes:
    return (t_raw + bytes([phase]) + struct.pack("<f", s1)
            + struct.pack("<f", s2) + struct.pack("<f", sn) + code + ext)


def build_nw_frame(control: int, user_data: bytes) -> bytes:
    length = len(user_data) + 6
    cs = (control + sum(user_data)) & 0xFF
    return (bytes([0x68]) + length.to_bytes(2, "little")
            + bytes([control]) + user_data + bytes([cs, 0x16]))


def build_nw_content(di_key, content: bytes) -> bytes:
    di3, di2, di1, di0 = di_key
    return bytes([di1, 0x00]) + bytes([di0, di1, di2, di3]) + content


print("[1] DI 元数据 / 合并 / 查询页 / 645 协议测试库")
check(len(ext.TOPOLOGY_DI_MAP) == 264, f"扩展表 264 条 DI（当前 {len(ext.TOPOLOGY_DI_MAP)}）")
check(ext.is_topology_di("09080109") and ext.is_topology_di("09080018".lower()),
      "识别 09080109 / 09080018（大小写不敏感）")
check(ext.is_topology_di("09080501") and ext.is_topology_di("090805FA"),
      "识别 09080501~FA 事件记录")
check(ext.is_event_count_di("09080500") and ext.is_send_record_di("0908070A"),
      "事件次数 / 发送记录边界识别")
check(not ext.is_event_record_di("09080500") and not ext.is_send_record_di("0908070B"),
      "不误认事件次数与越界记录")
check(ext.TOPOLOGY_DI_MAP["09080109"]["name"] == "设置特征信号发送指令",
      "09080109 名称")
check(ext.TOPOLOGY_DI_MAP["090805FA"]["name"] == "拓扑识别结果（上250次）",
      "090805FA 名称=上250次")
check(ext.TOPOLOGY_DI_MAP["0908070A"]["name"] == "特征信号发送记录（上10次）",
      "0908070A 名称=上10次")

base = {"00010000": {"name": "保底"}}
merged = ext.merge_topology_di_map(base)
check("00010000" in merged and "09080109" in merged, "合并保留基础 DI 并加入扩展 DI")
check("09080109" not in base, "合并不修改入参")

parser_map = DLT645Parser._load_di_map()
check("解析器 DI 表含 09080109/09080018/090805FA/0908070A",
      all(k in parser_map for k in ("09080109", "09080018", "090805FA", "0908070A")))
lookup = get_dlt645_di_lookup()
check((lookup.get_di_info("09080109") or {}).get("name") == "设置特征信号发送指令",
      "查询页 get_di_info 命中 09080109")
check(any(item[0] == "09080018" for item in lookup.search("识别结果记录")),
      "查询页搜索「识别结果记录」命中 09080018")
check(any(item[0] == "09080501" for item in lookup.search("拓扑识别")),
      "查询页搜索「拓扑识别」命中 090805xx")
check(any(item[0] == "09080701" for item in lookup.search("特征信号发送记录")),
      "查询页搜索「特征信号发送记录」命中 090807xx")

cats = TC.catalog()
top = next((c for c in cats if c.name == "拓扑识别（扩展）"), None)
check(top is not None and top.item_count == 264, "645 协议测试页分类含拓扑扩展 264 条")
item = TC.find_di("09080018")
check(item is not None and item.name == "读取识别结果记录", "测试页 find_di 命中 09080018")
check(TC.di_info("09080501").get("name") == "拓扑识别结果（上1次）", "测试页 di_info 命中")
check(any(i["name"] == "本次读取数量" for i in TC.read_request_fields("09080018")),
      "09080018 测试页显示读请求参数")
check(not TC.read_request_fields("09080500"),
      "09080500 读请求只带 DI（无参数）")
check(any(i["name"] == "特征码信息" for i in TC.write_fields("09080109")),
      "09080109 测试页写字段含特征码信息")

print("[2] 09080109 设置特征信号发送指令")
fv = make_fields("09080109", "req", 0x14)
fv["特征信号开始发送时间"] = "2026-12-30 13:45:00"
frame = make_frame("req", 0x14, "09080109", fv)
check(frame[8] == 0x14, "控制码 14H")
check(frame[9] == 4 + 29 + 2, f"数据长度 L=4+29+CODE_LEN=35（当前 {frame[9]}）")
logical = bytes((b - 0x33) & 0xFF for b in frame[10:-2])
check(logical[:4] == encode_di("09080109"), "DI 线上字节序正确")
check(logical[4] == 0, "设备类型默认 0")
check(logical[5:11] == bytes([0, 45, 13, 30, 12, 26]),
      "开始发送时间 BIN 秒分时日月年")
check(logical[11:13] == b"\x58\x02", "特征位位宽 600ms 小端")
check(logical[13:16] == b"\x85\x45\x01", "开关频率 833.33Hz=83333 小端")
check(logical[16] == 2 and logical[17:19] == b"\xaa\xe9", "CODE_LEN=2 / 特征码 AAE9")
check(logical[19:21] == b"\x90\x01" and logical[21:23] == b"\x20\x03",
      "高 400us / 低 800us 小端")
check(logical[23:35] == b"\x00" * 12, "扩展信息 12 字节全 0")
check(logical[4:23] != b"", "写数据域不含 PA/密码/操作者代码前缀（L=35 自证）")

parsed = parse_frame(frame)
res, rows = parsed["res"], parsed["rows"]
check(res["valid"] is True and res["di_code"] == "09080109", "写请求解析有效")
check(res["di_desc"] == "设置特征信号发送指令", "DI 名称正确")
check(rows["└ 设备类型"][1].startswith("0："), "设备类型解析")
check(rows["└ 特征信号开始发送时间"][1] == "2026-12-30 13:45:00",
      "开始发送时间解析")
check(rows["└ 特征位位宽"][1] == "600 ms", "位宽解析")
check(rows["└ 特征信号开关频率"][1] == "833.33 Hz", "开关频率解析")
check(rows["└ 特征码信息长度"][1] == "2", "码长解析")
check(rows["└ 特征码信息"][0] == "AA E9", "特征码原始值")
check(rows["└ 信号高电平脉宽"][1] == "400 us", "高电平脉宽解析")
check(rows["└ 信号低电平脉宽"][1] == "800 us", "低电平脉宽解析")
check(rows["└ 扩展信息"][1] == "全 0（预留）", "扩展信息解析")

fv_imm = make_fields("09080109", "req", 0x14)
frame_imm = make_frame("req", 0x14, "09080109", fv_imm)
parsed_imm = parse_frame(frame_imm)
check(parsed_imm["rows"]["└ 特征信号开始发送时间"][1].startswith("立即发送"),
      "默认全 FF = 立即发送模式")
fv_imm["特征信号开始发送时间"] = "立即"
logical_imm = bytes((b - 0x33) & 0xFF
                    for b in make_frame("req", 0x14, "09080109", fv_imm)[10:-2])
check(logical_imm[5:11] == b"\xff" * 6, "填「立即」编码为全 FF")

# 宽位宽 >1200 告警
fv_w = make_fields("09080109", "req", 0x14)
fv_w["特征位位宽(ms)"] = "1500"
rows_w = parse_frame(make_frame("req", 0x14, "09080109", fv_w))["rows"]
check("按 600ms 处理" in rows_w["└ 特征位位宽"][1], "位宽 >1200ms 标注按 600ms 处理")
# 频率可直接填 Hz
fv_hz = make_fields("09080109", "req", 0x14)
fv_hz["特征信号开关频率(0.01Hz)"] = "833.33Hz"
logical_hz = bytes((b - 0x33) & 0xFF
                   for b in make_frame("req", 0x14, "09080109", fv_hz)[10:-2])
check(logical_hz[13:16] == b"\x85\x45\x01", "频率支持 833.33Hz 文本")

# 94H 正常应答（数据域仅 DI）
rsp94 = make_frame("rsp", 0x14, "09080109")
p94 = parse_frame(rsp94)
check(rsp94[8] == 0x94 and rsp94[9] == 4, "94H 正常应答 L=4（数据域仅 DI）")
check(p94["res"]["valid"] and p94["res"]["di_code"] == "09080109",
      "94H 应答 DI 识别")
check("正常回复" in p94["rows"]["└ 写数据应答"][1], "94H 解析为正常回复")

# D4H 异常应答：数据域 1 字节错误码 0x08 = 需等待 8s
err_body = (bytes([0x68]) + bytes.fromhex("010000000000")
            + bytes([0x68, 0xD4, 0x01, (0x08 + 0x33) & 0xFF]))
err_frame = err_body + bytes([sum(err_body) & 0xFF, 0x16])
perr = parse_frame(err_frame)
check("拓扑特征信号发送异常码" in "".join(perr["rows"]),
      "D4H 输出拓扑异常码解析行")
check(perr["rows"]["└ 拓扑特征信号发送异常码"][1] == "需等待 8 秒（180s 倒计时剩余值）",
      "错误码 0x08 解析为需等待 8s")

print("[3] 09080018 读取识别结果记录")
req_fv = make_fields("09080018", "req", 0x11)
req_field_names = [f["name"] for f in S.build_di_fields("09080018", "req", 0x11)]
check(req_field_names == ["本次读取数量", "起始序号", "读取起始时间"],
      f"读请求模板 3 字段（当前 {req_field_names}）")
req_fv["本次读取数量"] = "4"
req_fv["起始序号"] = "2"
req_fv["读取起始时间"] = "2026-12-30 13:45:00"
req_frame = make_frame("req", 0x11, "09080018", req_fv)
check(req_frame[8] == 0x11 and req_frame[9] == 13,
      "读请求 11H L=13（4 DI + 9 参数）")
preq = parse_frame(req_frame)
check(preq["res"]["valid"] and preq["res"]["di_code"] == "09080018", "读请求解析有效")
check(preq["rows"]["└ 本次读取数量"][1] == "4", "读取数量解析")
check(preq["rows"]["└ 本次读取起始序号"][1] == "2", "起始序号解析")
check(preq["rows"]["└ 读取起始时间"][1] == "2026-12-30 13:45:00", "读取起始时间解析")

rec_time = bytes([0, 45, 13, 30, 12, 26])
rec = make_record(rec_time, 1, 1.5, 2.5, 0.125)
rsp_fv = make_fields("09080018", "rsp", 0x11)
rsp_fv.update({
    "识别信号总数量": "5",
    "本次回复识别信号个数": "1",
    "起始序号": "2",
    "读取起始时间": "2026-12-30 13:40:00",
    "识别信号特征码长度": "2",
    "识别结果历史记录（裸hex）": rec.hex().upper(),
})
rsp_frame = make_frame("rsp", 0x11, "09080018", rsp_fv)
prsp = parse_frame(rsp_frame)
check(prsp["res"]["valid"] and prsp["res"]["di_code"] == "09080018", "应答解析有效")
r = prsp["rows"]
check(r["└ 从读取起始时间开始统计的识别信号总数量"][1] == "5", "总数量解析")
check(r["└ 本次回复识别信号个数 NUM"][1] == "1", "NUM 解析")
check(r["└ 起始序号"][1] == "2", "应答起始序号解析")
check(r["└ 读取起始时间"][1] == "2026-12-30 13:40:00", "应答起始时间解析")
check(r["└ 识别记录1：识别到信号时间"][1] == "2026-12-30 13:45:00", "记录时间解析")
check(r["└ 所属相位"][1] == "A相", "相位解析")
check(r["└ 识别记录1：信号强度S1"][1] == "1.5", "S1 float 解析")
check(r["└ 识别记录1：信号强度S2"][1] == "2.5", "S2 float 解析")
check(r["└ 识别记录1：背景噪声SN"][1] == "0.125", "背景噪声解析")
check(r["└ 识别记录1：识别信号信息"][0] == "AA E9", "特征码解析")

# 边界：截断 / NUM>4 / CODE_LEN>16 / 多余字节
short_payload = bytes.fromhex("09080018")[::-1] + bytes([1, 0, 1, 0, 0])
short_scr = bytes((b + 0x33) & 0xFF for b in short_payload)
short_head = (bytes([0x68]) + bytes.fromhex("010000000000")
              + bytes([0x68, 0x91, len(short_scr)]))
short_frame = short_head + short_scr
short_frame += bytes([sum(short_frame) & 0xFF, 0x16])
pshort = parse_frame(short_frame)
check(any("⚠ 数据域不足" in k for k in pshort["rows"]),
      "应答头不足 12B 告警")
bad_num_fv = dict(rsp_fv)
bad_num_fv["本次回复识别信号个数"] = "5"
try:
    make_frame("rsp", 0x11, "09080018", bad_num_fv)
    check(False, "NUM>4 应拒绝组帧")
except ValueError as e:
    check("最多 4" in str(e), "NUM>4 组帧报错")

# 手工造一个 CODE_LEN=0x11 的应答
body_resp = bytes.fromhex("09080018")[::-1] + bytes([1, 0, 1, 0, 0]) \
    + bytes([0, 45, 13, 30, 12, 26]) + bytes([0x11]) + b"\x00" * 4
scr = bytes((b + 0x33) & 0xFF for b in body_resp)
head = bytes([0x68]) + bytes.fromhex("010000000000") + bytes([0x68, 0x91, len(scr)])
manual = head + scr
manual += bytes([sum(manual) & 0xFF, 0x16])
pbadcl = parse_frame(manual)
check("超过 16" in pbadcl["rows"].get("└ 识别信号特征码长度", ("", "", ""))[1],
      "CODE_LEN>16 告警")
# 多余字节：手工在数据域尾追加 2 字节并重算 L/CS
payload_extra = bytes.fromhex("09080018")[::-1] + bytes.fromhex(
    "0500" "01" "0200" "000000010100" "02" + rec.hex())
payload_extra += b"\x01\x02"
scr2 = bytes((b + 0x33) & 0xFF for b in payload_extra)
head2 = bytes([0x68]) + bytes.fromhex("010000000000") + bytes([0x68, 0x91, len(scr2)])
m2 = head2 + scr2
m2 += bytes([sum(m2) & 0xFF, 0x16])
check(any("多余字节" in k for k in parse_frame(m2)["rows"]),
      "尾部多余字节告警")

print("[4] 090805xx 识别结果事件 / 090807xx 发送记录")
fc = make_frame("rsp", 0x11, "09080500",
                {"数据标识 DI": "09080500", "识别结果事件发生次数（BCD）": "12"})
pc = parse_frame(fc)
check(pc["res"]["valid"] and pc["res"]["di_desc"] == "识别结果事件发生次数", "09080500 名称")
check(pc["rows"]["└ 识别结果事件发生次数"][1] == "12 次", "BCD 3B 次数解析")

rec2 = make_record(rec_time, 2, 1.0, 2.0, 3.0)
fe = make_frame("rsp", 0x11, "09080501", {
    "数据标识 DI": "09080501",
    "上N次识别到的信号数量": "1",
    "识别信号特征码长度": "2",
    "识别结果记录（裸hex）": rec2.hex().upper(),
})
pe = parse_frame(fe)
check(pe["res"]["valid"] and pe["res"]["di_desc"] == "拓扑识别结果（上1次）",
      "09080501 名称（上1次）")
re = pe["rows"]
check(re["└ 信号1：识别到信号时间"][1] == "2026-12-30 13:45:00", "事件记录时间")
check(re["└ 所属相位"][1] == "B相", "事件记录相位 B相")
check(re["└ 信号1：信号强度S1"][1] == "1", "事件记录 S1")
check(re["└ 信号1：识别信号信息"][0] == "AA E9", "事件记录特征码")

fs = make_frame("rsp", 0x11, "09080700",
                {"数据标识 DI": "09080700", "特征信号发送记录事件次数（BCD）": "3"})
ps = parse_frame(fs)
check(ps["res"]["valid"] and ps["res"]["di_desc"] == "特征信号发送记录事件次数",
      "09080700 名称")
check(ps["rows"]["└ 特征信号发送记录事件次数"][1] == "3 次", "发送记录次数解析")
fr = make_frame("rsp", 0x11, "09080701", {
    "数据标识 DI": "09080701",
    "发送信号开始时间": "2026-12-30 13:45:00",
    "发送信号完成时间": "2026-12-30 13:45:05",
})
pr = parse_frame(fr)
check(pr["res"]["valid"] and pr["res"]["di_desc"] == "特征信号发送记录（上1次）",
      "09080701 名称（上1次）")
check(pr["rows"]["└ 发送设备发送信号开始时间"][1] == "2026-12-30 13:45:00",
      "发送开始时间 BCD 解析")
check(pr["rows"]["└ 发送设备发送信号完成时间"][1] == "2026-12-30 13:45:05",
      "发送完成时间 BCD 解析")

# 读请求只带 DI，不伪造数据单元
fread = make_frame("req", 0x11, "09080501")
pread = parse_frame(fread)
check(fread[9] == 4 and pread["res"]["valid"], "09080501 读请求仅 DI")
check("无（读请求）" in pread["rows"]["└ 数据单元"][1], "只读类的读请求说明")

print("[5] 组帧模板 / length_warning / 非法输入")
check(S.get_di_info("09080109")["name"] == "设置特征信号发送指令", "get_di_info 命中拓扑")
check(S.length_warning(("req", 0x14), {"数据标识 DI": "09080109",
                                       **{f["name"]: f.get("default", "")
                                          for f in S.build_di_fields("09080109", "req", 0x14)}}) == "",
      "09080109 length_warning 不误报")
fv_sr = make_fields("09080701", "rsp", 0x11)
check(S.length_warning(("rsp", 0x11), fv_sr) == "", "09080701 应答 12B 不误报")

bad_cases = [
    ({"数据标识 DI": "09080109", **make_fields("09080109"), "设备类型": "3"}, "设备类型"),
    ({"数据标识 DI": "09080109", **make_fields("09080109"),
      "特征码信息长度": "3"}, "不一致"),
    ({"数据标识 DI": "09080109", **make_fields("09080109"),
      "特征码信息": "AA" * 17}, "最多 16"),
    ({"数据标识 DI": "09080018", **make_fields("09080018", "req", 0x11),
      "本次读取数量": "5"}, "1~4"),
]
for bad_fv, expect in bad_cases:
    try:
        GEN.generate_frame(("req", 0x14 if bad_fv["数据标识 DI"] == "09080109" else 0x11),
                           bad_fv, ADDR)
        check(False, f"非法输入应报错：{expect}")
    except ValueError as e:
        check(expect in str(e), f"非法输入报错含「{expect}」：{e}")

print("[6] 协议0 添加任务 / 上报任务数据内层 645 展开")
nw = ProtocolFrameParser()
inner_write = frame  # 上面的 09080109 写请求
content_add = (bytes([0x34, 0x12, 0x80, 0x1E, 0x00, len(inner_write)])
               + inner_write)
frame_add = build_nw_frame(0x00, build_nw_content((0xE8, 0x02, 0x02, 0x01), content_add))
res_add = nw.parse(frame_add)
check(res_add.get("解析状态") == "成功", "添加任务帧解析成功")
cd_add = res_add["用户数据区"]["数据标识内容"]
rows_inner = cd_add.get("内层645解析") or []
check(len(rows_inner) > 5, "添加任务 报文内容 展开内层 645")
check(any("设置特征信号发送指令" in str(r.get("解析值", "")) for r in rows_inner),
      "内层 645 DI 名称 = 设置特征信号发送指令")
check(any("特征位位宽" in str(r.get("条目名称", "")) for r in rows_inner),
      "内层 645 含拓扑字段解析")
table_add = nw.parse_to_table(frame_add)
check(any(str(row[0]).strip() == "内层645解析" for row in table_add),
      "添加任务表格含内层645解析分组")
check(any("特征信号开始发送时间" in str(row[0]) for row in table_add),
      "添加任务表格含拓扑字段行")

# 上报任务数据：内层 94H 应答
inner_rsp = rsp94
content_rep = bytes([0x34, 0x12, len(inner_rsp)]) + inner_rsp
frame_rep = build_nw_frame(0x00, build_nw_content((0xE8, 0x05, 0x05, 0x01), content_rep))
res_rep = nw.parse(frame_rep)
cd_rep = res_rep["用户数据区"]["数据标识内容"]
rows_rep = cd_rep.get("内层645解析") or []
check(any("正常回复" in str(r.get("解析值", "")) for r in rows_rep),
      "上报任务数据内层 94H 应答展开正常回复")

# 上报电能表数据 E8 05 05 06
content_meter = bytes([len(inner_rsp) & 0xFF, 0x00]) + inner_rsp
frame_meter = build_nw_frame(0x00, build_nw_content((0xE8, 0x05, 0x05, 0x06), content_meter))
res_meter = nw.parse(frame_meter)
cd_meter = res_meter["用户数据区"]["数据标识内容"]
check(bool(cd_meter.get("内层645解析")), "上报电能表数据展开内层 645")

# 转发标识=1 + 业务代码 00H 透传前缀也能识别
content_fwd = bytes([0x34, 0x12, 0x80, 0x1E, 0x00, len(inner_write) + 1, 0x00]) + inner_write
frame_fwd = build_nw_frame(0x00, build_nw_content((0xE8, 0x02, 0x02, 0x01), content_fwd))
res_fwd = nw.parse(frame_fwd)
cd_fwd = res_fwd["用户数据区"]["数据标识内容"]
check(bool(cd_fwd.get("内层645解析")), "转发标识=1 业务代码 00H 后仍识别内层 645")

# 非 645 内容不误报
content_698 = bytes([0x34, 0x12, 0x80, 0x1E, 0x00, 0x08, 0x68, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x16])
frame_698 = build_nw_frame(0x00, build_nw_content((0xE8, 0x02, 0x02, 0x01), content_698))
res_698 = nw.parse(frame_698)
check("内层645解析" not in res_698["用户数据区"]["数据标识内容"],
      "非 645 内容不生成内层645解析")

print("[7] 协议0 档案抄读 build_645_read")
fr_read = ACI.build_645_read(ADDR, "09080018")
pr_read = parse_frame(fr_read)
check(pr_read["res"]["valid"] and pr_read["res"]["di_code"] == "09080018",
      "build_645_read(09080018) 生成合法读请求")
check(fr_read[9] == 13, f"build_645_read(09080018) L=13（当前 {fr_read[9]}）")
check(pr_read["rows"]["└ 读取起始时间"][1] == "2000-01-01 00:00:00",
      "默认读取起始时间=2000-01-01 00:00:00")
fr_std = ACI.build_645_read(ADDR, "00010000")
check(fr_std[9] == 4 and fr_std[-1] == 0x16, "标准 DI 读帧仍为 L=4 不变")

print("=" * 60)
print(f"结果：{PASS} 通过，{FAIL} 失败")
sys.exit(0 if FAIL == 0 else 1)
