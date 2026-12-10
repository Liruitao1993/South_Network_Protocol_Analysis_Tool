# -*- coding: utf-8 -*-
"""协议10（国网新一代）应用层分派同步测试（1.26.37）

覆盖协议11（HDC 1.0）已实现的 D1~D5 口径在协议10 的落地：
  D1 MAC 头类型判据单一来源（APP_MSDU_TYPES / IPV4_MSDU_TYPES）
  D2 按业务 ID（报文ID 低 12 位）查表与分派
  D3 app 级别收口（通用头 / 完整 MPDU / 强制回退标「推测解析」）
  D4 fallback 命名与依据三分（表外 ID 必须给出依据）
  D5 安全模式非 0 时插「⚠ 安全保护」行且不中断解析

回归价值（两条现场缺陷）：
  - `0x2004`（完整性保护的校时）旧实现显示「未知(0x2004)」且业务数据不解析；
  - 表外业务 ID 旧实现只给「未解析」，无法区分「解析器缺陷 / 规范未定义」。
"""

import _path_setup  # noqa: E402,F401

import io
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

import gw_new_gen_parser as gwp
import gw_new_gen_cmd_payloads as gwc
import main_gui

passed = 0
failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        print(f"  [OK] {name}")
        passed += 1
    else:
        print(f"  [FAIL] {name} {detail}")
        failed += 1


def section(title):
    print(f"\n== {title} ==")


def rows_by_name(table, name):
    """按字段名（去缩进后精确相等）取行。"""
    out = []
    for row in table:
        if str(row[0]).strip() == name:
            out.append(row)
    return out


def row_names(table):
    return [str(r[0]).strip() for r in table]


def app_frame(msg_id, payload=b"\x00\x00\x00\x00", port=0x11, ctrl=0x00):
    """构造应用层报文：端口号(1) + 报文ID(2 小端) + 控制字(1) + 业务数据。"""
    return bytes([port, msg_id & 0xFF, (msg_id >> 8) & 0xFF, ctrl]) + payload


parser = gwp.GWNewGenParser()


# ── [1] 常量单一来源 ────────────────────────────────────────────
section("[1] 常量单一来源（D1）")
check("APP_MSDU_TYPES = {48,128}（表10/表13 应用层）",
      gwp.APP_MSDU_TYPES == frozenset({48, 128}), repr(gwp.APP_MSDU_TYPES))
check("IPV4_MSDU_TYPES = {49,129}",
      gwp.IPV4_MSDU_TYPES == frozenset({49, 129}), repr(gwp.IPV4_MSDU_TYPES))
check("SECURITY_MODES 覆盖 0~3",
      set(gwp.SECURITY_MODES) == {0, 1, 2, 3}, repr(gwp.SECURITY_MODES))
check("安全机制 0 = 明文传输", gwp.SECURITY_MODES[0] == "明文传输")
check("MSG_ID_NO_FORMAT_DEFINED 为空集（D4 依据须成立）",
      gwp.MSG_ID_NO_FORMAT_DEFINED == frozenset(),
      repr(gwp.MSG_ID_NO_FORMAT_DEFINED))

named = set(gwp.GWNewGenParser.MSG_IDS)
implemented = set(gwc._COMMAND_PARSERS)
check("协议10 每个有名字的业务ID都有解析实现（⇒ 空集依据成立）",
      named == implemented,
      f"仅命名未实现={sorted(hex(x) for x in named - implemented)} "
      f"仅实现无命名={sorted(hex(x) for x in implemented - named)}")
check("MSG_IDS 全部 ≤ 0x0FFF（低12位查表对既有键是恒等映射）",
      all(k <= 0x0FFF for k in named),
      f"超出={sorted(hex(x) for x in named if x > 0x0FFF)}")

# ── [2] 源码守卫：不再有硬编码 MSDU 类型判据 ─────────────────────
section("[2] 源码守卫（D1）")
src = open("gw_new_gen_parser.py", encoding="utf-8").read()
for literal in ("msdu_type == 128", "msdu_type == 48", "msdu_type == 49"):
    check(f"源码不含硬编码判据 `{literal}`", literal not in src)
check("APP_MSDU_TYPES 被实际使用（≥2 处）",
      src.count("in APP_MSDU_TYPES") >= 2,
      f"count={src.count('in APP_MSDU_TYPES')}")
check("IPV4_MSDU_TYPES 被实际使用", "in IPV4_MSDU_TYPES" in src)
check("Security 名表无内联重复（不再出现 security_names 局部字典）",
      "security_names = {" not in src)

# ── [3] 命名与分派：低 12 位 ─────────────────────────────────────
section("[3] 按业务ID分派（D2）")
t_plain = parser.parse_to_table(app_frame(0x0004), parse_level="app")
t_integrity = parser.parse_to_table(app_frame(0x2004), parse_level="app")
t_full = parser.parse_to_table(app_frame(0x3004), parse_level="app")

for tag, table, mid in (("0x0004", t_plain, 0x0004),
                        ("0x2004", t_integrity, 0x2004),
                        ("0x3004", t_full, 0x3004)):
    names = [str(r[2]) for r in rows_by_name(table, "报文ID")]
    check(f"{tag} 报文ID 解析值 = 校时（按低12位查表）",
          names == ["校时"], f"实际={names}")

def biz_rows(table):
    """业务数据区（报文控制字之后的缩进行）。"""
    out, started = [], False
    for row in table:
        if str(row[0]).strip() == "报文控制字":
            started = True
            continue
        if started:
            out.append((str(row[0]).strip(), str(row[2])))
    return out

check("0x0004 与 0x2004 的业务字段逐项一致（安全位不参与业务解析）",
      biz_rows(t_plain) == biz_rows(t_integrity),
      f"plain={biz_rows(t_plain)} integrity={biz_rows(t_integrity)}")
check("0x2004 与 0x3004 的业务字段逐项一致",
      biz_rows(t_integrity) == biz_rows(t_full))
check("0x2004 业数据已被解析（不再出现『未解析』）",
      biz_rows(t_integrity) and all("未解析" not in (n + v) for n, v in biz_rows(t_integrity)),
      f"{biz_rows(t_integrity)}")

# ── [4] 表外业务ID：依据必须给出（D4）──────────────────────────
section("[4] 表外业务ID（D4）")
t_unknown = parser.parse_to_table(app_frame(0x0347), parse_level="app")
names = row_names(t_unknown)
check("出现「未识别的业务数据(0x347)」行",
      any(n == "未识别的业务数据(0x347)" for n in names), f"names={names}")
desc = " ".join(str(r[3]) for r in t_unknown)
check("说明给出依据『未在本规范报文ID表中定义』",
      "未在本规范报文ID表中定义" in desc, desc[:120])
check("不为表外ID 编造业务名（不出现『未知(0x347)』以外的假名称）",
      "未知(0x347)" in "".join(str(r[2]) for r in t_unknown))
check("表外ID 不出现『校时』等其它业务名",
      not any(str(r[2]) == "校时" for r in t_unknown))

# ── [5] 安全模式非 0：提示但不中断（D5）───────────────────────
section("[5] 安全保护提示（D5）")
check("0x2004 出现「⚠ 安全保护」行",
      "⚠ 安全保护" in row_names(t_integrity), f"names={row_names(t_integrity)}")
check("0x0004（明文）不出现安全保护行",
      "⚠ 安全保护" not in row_names(t_plain))
sec_desc = " ".join(str(r[3]) for r in rows_by_name(t_integrity, "⚠ 安全保护"))
check("安全保护行说明『按明文解析的字段可能无效』",
      "可能无效" in sec_desc, sec_desc[:120])
check("安全提示存在时仍保留完整解析（行数比明文多 1 行）",
      len(t_integrity) == len(t_plain) + 1,
      f"plain={len(t_plain)} integrity={len(t_integrity)}")
check("安全提示行不影响业务字段（业务区一致已在 [3] 断言）",
      len(biz_rows(t_integrity)) == len(biz_rows(t_plain)))

# ── [6] 「报文ID」语义保持（批量摘要依赖）──────────────────────
section("[6] 报文ID 语义 = 业务名（批量摘要依赖）")
biz_name, key_fields = main_gui._gw_app_biz_summary(t_integrity)
check("摘要业务名取到『校时』（来自报文ID 解析值，非 hex）",
      biz_name == "校时", f"biz_name={biz_name!r}")
check("关键业务字段不受新增元数据行挤占（业务报文ID/安全保护 在黑名单内）",
      all("业务报文ID" not in f and "安全保护" not in f for f in key_fields),
      f"key_fields={key_fields}")
check("『报文ID』原始值仍显示完整 16 位（安全位可追溯）",
      [str(r[1]) for r in rows_by_name(t_integrity, "报文ID")] == ["0x2004"],
      f"{[str(r[1]) for r in rows_by_name(t_integrity, '报文ID')]}")

# ── [7] app 级别收口（D3）──────────────────────────────────────
section("[7] app 级别收口（D3）")

# ① 完整 MPDU：16B 类 FC 头（bit3=1, D[2:0]=1）+ 网络管理消息(MMTYPE=0x0000 + 保留2B=0)
fc_prefix = bytes([0x09] + [0x00] * 15)
mpdu = fc_prefix + bytes([0x00, 0x00, 0x00, 0x00])
t_mpdu = parser.parse_to_table(mpdu, parse_level="app")
names = row_names(t_mpdu)
check("完整 MPDU 在 app 级别不被当应用层（走 FC/管理消息路径）",
      not any(n == "报文端口号" for n in names), f"names={names[:6]}")
check("完整 MPDU 解出管理消息类型行",
      any("MMTYPE" in n for n in names), f"names={names[:6]}")
check("完整 MPDU 不出现『推测解析』标记（FC 判据已命中）",
      "推测解析" not in " ".join(names))

# ② 既非端口号、也非 MPDU：必须标「推测解析」而不是静默硬解
garbage = bytes([0xAB, 0xCD, 0xEF, 0x12])
t_garbage = parser.parse_to_table(garbage, parse_level="app")
joined = " ".join(str(x) for r in t_garbage for x in r[:4])
check("非端口/非MPDU 输入标注『推测解析』",
      "推测解析" in joined, joined[:100])
check("推测解析仍给出内容（不返回空表）", len(t_garbage) >= 1)

# ③ 帧过短：给可读失败行
t_short = parser.parse_to_table(bytes([0x11, 0x04]), parse_level="app")
joined = " ".join(str(x) for r in t_short for x in r[:4])
check("len<4 给出 ❌ 解析失败 行", "解析失败" in joined, joined[:80])
check("len<4 失败行给出所需字节数", "4 字节" in joined or "4字节" in joined, joined[:120])

# ④ FC 守卫：data[3]==0 且像 FC 时不得走「控制字=0 即应用层」捷径
#    （构造 D[3]=0 的 FC 前缀：去掉管理消息，让它只能被 FC 判据拦下）
fc_only = bytes([0x09] + [0x00] * 15) + bytes([0x00, 0x00, 0x00, 0x40])
t_fc_guard = parser.parse_to_table(fc_only, parse_level="app")
joined = " ".join(str(x) for r in t_fc_guard for x in r[:4])
check("像 FC 的输入不被『控制字=0』误判为应用层",
      "报文端口号" not in joined, joined[:100])

# ── [8] MSDU 类型分派（D1 行为面）────────────────────────────
section("[8] MSDU 类型分派（D1 行为面）")
std_mac = bytes([0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x30, 0x08])  # 标准头：MSDU类型=0x30(48)
std_mac_app = bytes([0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x30, 0x08])
check("标准 MAC 头 MSDU 类型 48 ∈ APP_MSDU_TYPES", 0x30 in gwp.APP_MSDU_TYPES)
hop_type_app = bytes([0x01, 0x80])
check("单跳头 MSDU 类型 128 ∈ APP_MSDU_TYPES", 0x80 in gwp.APP_MSDU_TYPES)
hop_type_ip = bytes([0x01, 0x81])
check("单跳头 MSDU 类型 129 ∈ IPV4_MSDU_TYPES", 0x81 in gwp.IPV4_MSDU_TYPES)
check("标准头 49/单跳头 129 归一为 IPv4 文案（源码口径）",
      "IPv4 报文（暂不展开载荷）" in src)

# ── [9] F821 / 语法守卫 ───────────────────────────────────────
section("[9] 静态守卫")


def _compile_ok() -> bool:
    """用 py_compile 编译解析器源文件（doraise=True ⇒ 语法错会抛异常）。"""
    import py_compile
    try:
        py_compile.compile("gw_new_gen_parser.py", doraise=True)
        return True
    except py_compile.PyCompileError:
        return False


check("文件可编译（py_compile 口径）", _compile_ok())

# 已实现分支表：确认 0x0A0/0x0A4（协议11 的「格式未定义」集合）在协议10 有实现
check("0x0A0 / 0x0A4 在协议10 有解析实现（故空集依据成立）",
      0x0A0 in gwc._COMMAND_PARSERS and 0x0A4 in gwc._COMMAND_PARSERS,
      f"0x0A0={0x0A0 in gwc._COMMAND_PARSERS} 0x0A4={0x0A4 in gwc._COMMAND_PARSERS}")

print(f"\n=== 通过 {passed} / 失败 {failed} ===")
sys.stdout.flush()
sys.exit(1 if failed else 0)
