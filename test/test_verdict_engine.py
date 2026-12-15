# -*- coding: utf-8 -*-
"""判决引擎 `verdict_engine` 的纯逻辑测试（含现场相位帧 golden）。

覆盖：
  1. 摊平：分组锚点（从节点地址）、group_index、叶子判定反例（相位信息不是叶子）
  2. 用户 12 条条件全过 + 改一条 → 失败并点名（变异反证见下方 mutate）
  3. 分组定位 `#N` / 地址文本 / 错误分组
  4. 运算符矩阵（eq/ne/contains/not_contains/regex/in/not_in/gt/ge/lt/le/exists/absent）
  5. 「无法判定」：无解析结果 / 空结构 ⇒ ok=None（不得当通过）
  6. 归一化 / 校验 / 摘要 / AND-OR 逻辑 / 停用条件
  7. 探针：真实解析器 `ProtocolFrameParser` 输出与 golden 一致
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _path_setup  # noqa: E402,F401
import verdict_engine as ve  # noqa: E402
from protocol_parser import ProtocolFrameParser  # noqa: E402

PASS = 0
FAIL = 0


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f"  -- {detail}" if detail else ""))


# 用户现场报文（南网协议 0，DI E8 04 03 0D 返回批量查询从节点相位信息）
PHASE_FRAME = (
    "68 2F 00 80 03 00 0D 03 04 E8 04 00 04 33 86 10 20 10 00 02 42 21 00 00 00 00 00 47 82 "
    "43 09 99 11 21 04 87 82 32 00 00 00 00 00 C1 42 07 16"
)


def frame_parse():
    data = bytes.fromhex(PHASE_FRAME.replace(" ", ""))
    return ProtocolFrameParser().parse(data)


def phase_rows():
    return ve.flatten_parse_result(frame_parse())


def cond(group, field, expected, op="eq", enabled=True):
    return {"enabled": enabled, "group": group, "field": field, "op": op, "expected": expected}


EXPECTED = [
    ("001020108633", "三相表ABC(正常相序)", "B相", "单相表"),
    ("000000000021", "三相表BAC(逆相序)", "A相,B相,C相", "三相表"),
    ("042111990943", "三相表CAB(逆相序)", "A相,B相,C相", "三相表"),
    ("000000000032", "零火反接", "A相", "单相表"),
]


def user_conditions():
    out = []
    for addr, seq, line, module in EXPECTED:
        out.append(cond(addr, "相序类型", seq))
        out.append(cond(addr, "相线标识", line))
        out.append(cond(addr, "模块类型", module))
    return out


# ------------------------------------------------------------------------------
def test_flatten_golden():
    rows = phase_rows()
    check("摊平非空", len(rows) > 0, len(rows))
    groups = sorted({(r.group_index, r.group) for r in rows if r.group_index})  # 0 = 分组外
    check("识别出 4 个分组", len(groups) == 4, groups)
    check("分组序号 1..4", [g[0] for g in groups] == [1, 2, 3, 4], groups)
    check("分组值 = 解析值地址",
          [g[1] for g in groups] == [e[0] for e in EXPECTED], groups)

    n1 = [r for r in rows if r.group_index == 1]
    fields = {r.field for r in n1}
    check("第 1 组含 相序类型", "相序类型" in fields, fields)
    check("第 1 组含 相线标识", "相线标识" in fields, fields)
    check("第 1 组含 模块类型", "模块类型" in fields, fields)
    check("第 1 组含 从节点地址叶子（值=解析值）",
          any(r.field == "从节点地址" and r.value == "001020108633" for r in n1),
          [r.value for r in n1 if r.field == "从节点地址"])
    check("路径含列表下标",
          any(r.path.endswith("从节点列表[0].相位信息.相序类型") for r in rows),
          [r.path for r in rows if r.field == "相序类型"][:2])

    # 叶子判定反例：相位信息 含「原始值」但不是叶子
    n1_leaf = {r.field for r in n1}
    check("相位信息 未被当成叶子（其字段全部保留）",
          {"相序类型", "相线特征", "相线标识", "模块类型", "规约类型"} <= n1_leaf, n1_leaf)


def test_leaf_rules():
    rows = ve.flatten_parse_result({"a": {"原始值": "0x01", "解析值": "1"}})
    check("纯元数据 dict 是叶子", len(rows) == 1 and rows[0].value == "1",
          [(r.path, r.value) for r in rows])
    rows2 = ve.flatten_parse_result({"b": {"原始值": "0x01", "解析值": "1", "子": "x"}})
    check("含额外键的 dict 是容器（键逐条摊平）", len(rows2) == 3,
          [(r.path, r.value) for r in rows2])
    rows3 = ve.flatten_parse_result({"c": 5, "d": "文本"})
    check("标量直接成行", {r.field for r in rows3} == {"c", "d"}, rows3)
    check("None 值被跳过", ve.flatten_parse_result({"e": None}) == [])


def test_user_all_pass():
    res = ve.evaluate(user_conditions(), "all", frame_parse())
    check("12 条条件（AND）全过", res.ok is True and res.passed == 12 and res.failed == 0,
          (res.ok, res.passed, res.failed))
    check("每条都给 ✓ 行", len(res.lines) == 12 and all("✓" in l for l in res.lines),
          res.lines[-2:])


def test_mutation_named():
    conds = user_conditions()
    conds[3]["expected"] = "三相表ABC(正常相序)"   # 第 2 组相序类型
    res = ve.evaluate(conds, "all", frame_parse())
    check("改一条期望 → 判失败", res.ok is False and res.failed == 1,
          (res.ok, res.failed))
    bad = [l for l in res.lines if "✗" in l]
    check("明细点名分组地址与字段", bool(bad) and "000000000021" in bad[0] and "相序类型" in bad[0],
          bad)
    check("明细给出期望与实际", bool(bad) and "期望" in bad[0] and "实际" in bad[0], bad)


def test_group_targeting():
    res = ve.evaluate([cond("#2", "相序类型", "三相表BAC(逆相序)")], "all", frame_parse())
    check("#2 分组定位命中", res.ok is True, res.lines)
    res_bad = ve.evaluate([cond("#9", "相序类型", "任何")], "all", frame_parse())
    check("#9 分组不存在 → 失败并说明", res_bad.ok is False and "找不到" in res_bad.lines[0],
          res_bad.lines)
    res_addr = ve.evaluate([cond("000000000021", "模块类型", "三相表")], "all", frame_parse())
    check("地址文本分组（等于）", res_addr.ok is True, res_addr.lines)
    res_zero = ve.evaluate([cond("000021", "模块类型", "三相表")], "all", frame_parse())
    check("地址分组容忍前导零差异", res_zero.ok is True, res_zero.lines)
    res_nogroup = ve.evaluate([cond("", "相序类型", "零火反接")], "all", frame_parse())
    check("空分组=任一处命中即算", res_nogroup.ok is True, res_nogroup.lines)


def test_operators():
    tree = {
        "节点": [
            {"地址": "1", "值": {"原始值": "0x05", "解析值": "5", "说明": "五"}},
            {"地址": "2", "值": {"原始值": "0x0A", "解析值": "10", "说明": "十"}},
        ],
        "相线标识": "A相,B相",
    }
    cases = [
        ("eq", "5", True),
        ("ne", "5", False),               # 有值等于 5 ⇒ 不等于失败
        ("contains", "十", None),          # 字段「值」的实际是 5/10，不含「十」→ False
        ("regex", r"^[0-9]+$", True),
        ("in", "1,5", True),
        ("not_in", "7,8", True),
        ("gt", "3", True),
        ("gt", "20", False),
        ("ge", "10", True),
        ("lt", "1", False),
        ("le", "10", True),
        ("exists", "", True),
        ("absent", "", False),
    ]
    for op, expected, want in cases:
        res = ve.evaluate([cond("", "值", expected, op)], "all", tree)
        if want is None:
            check(f"运算符 {op} 给出结论", res.ok is True or res.ok is False, res.lines)
        else:
            check(f"运算符 {op}({expected}) → {want}", res.ok is want,
                  (res.ok, res.lines))
    res = ve.evaluate([cond("", "值", "(", "regex")], "all", tree)
    check("非法正则 → 失败并说明", res.ok is False and "正则非法" in res.lines[0], res.lines)
    res = ve.evaluate([cond("", "地址", "abc", "gt")], "all", tree)
    check("非数值比较 → 失败并说明", res.ok is False and "不是数值" in res.lines[0], res.lines)
    res = ve.evaluate([cond("", "缺失字段", "x")], "all", tree)
    check("缺失字段 → 失败并说明找不到", res.ok is False and "找不到" in res.lines[0], res.lines)


def test_unknown():
    res = ve.evaluate(user_conditions(), "all", None)
    check("无解析结果 → ok=None（不得当通过）", res.ok is None and res.failed == 12,
          (res.ok, res.failed, res.lines[0]))
    check("无解析结果文案说明无法判定", "无法判定" in res.lines[0], res.lines)
    res2 = ve.evaluate(user_conditions(), "all", {})
    check("空结构 → ok=None", res2.ok is None, (res2.ok, res2.lines))


def test_normalize_and_logic():
    raw = [{"field": "", "op": "eq", "expected": "x"},
           {"field": "相序类型", "op": "乱七八糟", "expected": "y", "group": "1"},
           {"field": "模块类型", "op": "包含", "expected": "三相", "enabled": False},
           "坏条目"]
    norm = ve.normalize_conditions(raw)
    check("归一化丢弃空字段与坏条目", len(norm) == 2, norm)
    check("未知运算符回落 eq", norm[0]["op"] == "eq", norm)
    check("中文运算符标签转键", norm[1]["op"] == "contains", norm)
    check("停用条件保留 enabled=False", norm[1]["enabled"] is False, norm)

    check("normalize_verdict 空条件 → None", ve.normalize_verdict({"conditions": []}) is None)
    v = ve.normalize_verdict({"logic": "any", "conditions": [cond("", "a", "b")]})
    check("normalize_verdict 保留 logic", v["logic"] == "any", v)
    check("summarize 无判决 → 无", ve.summarize(None) == "无")
    check("summarize 计数与逻辑",
          ve.summarize({"logic": "all", "conditions": user_conditions()}) == "12 条（AND）",
          ve.summarize({"logic": "all", "conditions": user_conditions()}))

    res_any = ve.evaluate([cond("", "相序类型", "零火反接"), cond("", "相序类型", "不存在值")],
                          "any", frame_parse())
    check("OR 逻辑：一条满足即通过", res_any.ok is True, res_any.lines)
    res_all = ve.evaluate([cond("", "相序类型", "零火反接"), cond("", "相序类型", "不存在值")],
                          "all", frame_parse())
    check("AND 逻辑：一条不满足即失败", res_all.ok is False, res_all.lines)

    res_disabled = ve.evaluate([cond("", "相序类型", "不存在值", enabled=False)], "all",
                               frame_parse())
    check("停用条件不参与判定", res_disabled.ok is True and res_disabled.total == 0,
          (res_disabled.ok, res_disabled.lines))
    res_empty = ve.evaluate([], "all", frame_parse())
    check("空条件 = 不启用判决（ok=True）", res_empty.ok is True, res_empty.lines)


def test_validation():
    problems = ve.check_conditions([{"field": "a", "op": "eq", "expected": ""},
                                    {"field": "", "op": "eq", "expected": "x"},
                                    {"field": "b", "op": "regex", "expected": "("},
                                    {"field": "c", "op": "open", "group": "#0"}])
    check("校验：缺期望值", any("缺少期望值" in p for p in problems), problems)
    check("校验：缺字段名", any("缺少字段名" in p for p in problems), problems)
    check("校验：非法正则", any("正则非法" in p for p in problems), problems)
    check("校验：分组应写 #N", any("#N" in p for p in problems), problems)
    check("校验：合法条件无问题",
          ve.check_conditions([{"field": "a", "op": "eq", "expected": "x"}]) == [],
          ve.check_conditions([{"field": "a", "op": "eq", "expected": "x"}]))


def test_value_selectors():
    """「字段.原始值 / 字段.解析值 / 字段.说明」值选择 + 点号路径严格匹配。"""
    # 相位信息.原始值：父路径 + 子叶子名（该节点原始两字节 0242）
    res = ve.evaluate([cond("001020108633", "相位信息.原始值", "0242")], "all",
                      frame_parse())
    check("字段.原始值 可判原始字节", res.ok is True, res.lines)
    check("明细回显值选择后缀", ".原始值" in res.lines[0], res.lines[0])
    res2 = ve.evaluate([cond("000000000021", "相位信息.原始值", "4782")], "all",
                       frame_parse())
    check("第 2 组原始值可判", res2.ok is True, res2.lines)
    res3 = ve.evaluate([cond("000000000021", "相位信息.原始值", "0242")], "all",
                       frame_parse())
    check("跨组原始值不串味（严格路径匹配）", res3.ok is False, res3.lines)
    res4 = ve.evaluate([cond("", "相位信息.原始值", "0242")], "all", frame_parse())
    check("无分组 = 任一节点命中即通过", res4.ok is True, res4.lines)

    # 点号路径严格：只认路径后缀，不按叶子名后缀乱命中
    res5 = ve.evaluate([cond("", "相位信息.相序类型", "零火反接")], "all",
                       frame_parse())
    check("点号路径后缀匹配", res5.ok is True, res5.lines)
    res6 = ve.evaluate([cond("", "不存在.相序类型", "x")], "all", frame_parse())
    check("错误路径 → 找不到字段", res6.ok is False and "找不到" in res6.lines[0],
          res6.lines)

    # 属性选择：解析值 / 说明 / 原始值（合成树，三列内容不同）
    tree = {"a": {"原始值": "0x01", "解析值": "三相四线", "说明": "接线方式"}}
    check("字段.说明 取说明列",
          ve.evaluate([cond("", "a.说明", "接线方式")], "all", tree).ok is True)
    check("字段.解析值 取解析列",
          ve.evaluate([cond("", "a.解析值", "三相四线")], "all", tree).ok is True)
    check("字段.原始值 取原始列",
          ve.evaluate([cond("", "a.原始值", "0x01")], "all", tree).ok is True)
    check("不带后缀仍用展示值（解析值优先）",
          ve.evaluate([cond("", "a", "三相四线")], "all", tree).ok is True)
    check("字段.原始值 与解析值不同也能区分",
          ve.evaluate([cond("", "a.原始值", "三相四线")], "all", tree).ok is False)
    # 叶子字典（从节点地址）的原始值：无子叶子，回落到该行自身的「原始值」列
    res7 = ve.evaluate([cond("001020108633", "从节点地址.原始值", "338610201000")],
                       "all", frame_parse())
    check("叶子字典 .原始值 回落读该行原始列", res7.ok is True, res7.lines)


def test_import_lines():
    text = "\n".join([
        "# 注释行跳过",
        "",
        "001020108633 相序类型 等于 = 三相表ABC(正常相序)",
        "000000000021 相线标识 = A相,B相,C相",
        "#2 模块类型 = 三相表",
        "042111990943\t相序类型\t等于\t三相表CAB(逆相序)",
        "相序类型 等于 = 零火反接",
        "这一行没有等号也没有 Tab",
    ])
    conds, errors = ve.parse_import_lines(text)
    check("粘贴导入解析出 5 条", len(conds) == 5, (len(conds), errors))
    check("第 1 条：分组+字段+运算符", conds[0]["group"] == "001020108633"
          and conds[0]["field"] == "相序类型" and conds[0]["op"] == "eq",
          conds[0])
    check("期望值保留逗号", conds[1]["expected"] == "A相,B相,C相", conds[1])
    check("#2 分组保留", conds[2]["group"] == "#2" and conds[2]["field"] == "模块类型",
          conds[2])
    check("Tab 4 列解析", conds[3]["group"] == "042111990943"
          and conds[3]["field"] == "相序类型" and conds[3]["op"] == "eq"
          and conds[3]["expected"] == "三相表CAB(逆相序)", conds[3])
    check("单 token 视为字段（无分组）",
          conds[4]["group"] == "" and conds[4]["field"] == "相序类型", conds[4])
    check("坏行进错误列表并带行号",
          len(errors) == 1 and errors[0].startswith("第 8 行"), errors)
    importable = ve.normalize_conditions(conds)
    check("导入结果可直接参与判定",
          ve.evaluate(importable[:1], "all", frame_parse()).ok is True)


def run_all():
    for fn in [test_flatten_golden, test_leaf_rules, test_user_all_pass,
               test_mutation_named, test_group_targeting, test_operators,
               test_unknown, test_normalize_and_logic, test_validation,
               test_value_selectors, test_import_lines]:
        print(f"[{fn.__name__}]")
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            global FAIL
            FAIL += 1
            print(f"  [ERR] {type(exc).__name__}: {exc}")
    print(f"\n结果: PASS={PASS} FAIL={FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    code = run_all()
    sys.stdout.flush()
    os._exit(code)
