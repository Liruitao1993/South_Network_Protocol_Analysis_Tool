# -*- coding: utf-8 -*-
"""判决引擎（纯逻辑，无 Qt）：把解析器的嵌套结果摊平成可判定行，并按条件判定。

设计要点（见 `.trellis/tasks/12-15-test-plan-rounds-verdicts/design.md`）：

1. **叶子判定按「键全部是元数据」**（`LEAF_KEYS`），不能按「含原始值」——
   南网相位帧里 ``相位信息 = {"原始值": "0242", "相序类型": …, "相线特征": …}``
   含 ``原始值`` 但不是叶子；按「含原始值即叶子」会把可判字段整段吞掉。
2. **分组由锚点字段自动识别**（`ANCHOR_FIELDS`，如「从节点地址」），
   同一分组下所有子孙行继承 (group, group_index)，条件可用 ``#N`` 或地址文本定位。
3. **拿不到解析结果时 ``ok=None``**（无法判定），上层必须按失败处理，不得冒充通过。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

#: 叶子字典允许出现的键（出现别的键说明它是容器，不是叶子）
LEAF_KEYS = frozenset({"原始值", "解析值", "十进制", "说明", "整数值", "值"})

#: 列表项里可作为「分组」锚点的字段（首个命中即用）
ANCHOR_FIELDS = ("从节点地址", "节点地址", "从节点附属节点地址", "通信地址", "地址")

#: 运算符：键 → 中文标签（对话框下拉与持久化都用中文标签，键用于求值）
OP_KEYS = ("eq", "ne", "contains", "not_contains", "regex",
           "in", "not_in", "gt", "ge", "lt", "le", "exists", "absent")
OP_LABELS = {
    "eq": "等于",
    "ne": "不等于",
    "contains": "包含",
    "not_contains": "不包含",
    "regex": "正则匹配",
    "in": "属于集合",
    "not_in": "不属于集合",
    "gt": "大于",
    "ge": "大于等于",
    "lt": "小于",
    "le": "小于等于",
    "exists": "存在",
    "absent": "不存在",
}
LABEL_TO_OP = {label: key for key, label in OP_LABELS.items()}
#: 反向补齐：持久化里可能存键名（兼容手写 JSON）
for _key, _label in tuple(OP_LABELS.items()):
    LABEL_TO_OP.setdefault(_key, _key)

LOGIC_LABELS = {"all": "AND（全部满足）", "any": "OR（任一满足）"}

_SET_SPLIT = re.compile(r"[,，、|;；\s]+")
_INDEX_SUFFIX = re.compile(r"\[\d+\]$")


# ------------------------------------------------------------------------------
# 数据结构
# ------------------------------------------------------------------------------
#: 值选择后缀：``字段.原始值`` / ``字段.解析值`` / ``字段.说明``（挑叶子里某一列来判）
VALUE_ATTRS = ("原始值", "解析值", "说明")


@dataclass(frozen=True)
class Row:
    """摊平后的一行：``path`` 是完整路径，``field`` 是叶子名。"""

    path: str
    field: str
    value: str
    raw: str
    comment: str
    parsed: str = ""
    group: str = ""
    group_index: int = 0


@dataclass
class VerdictResult:
    """``ok``: True 通过 / False 不通过 / None 无法判定（上层按失败处理）。"""

    ok: Optional[bool]
    passed: int = 0
    failed: int = 0
    lines: Optional[List[str]] = None

    def __post_init__(self) -> None:
        if self.lines is None:
            self.lines = []

    @property
    def total(self) -> int:
        return self.passed + self.failed


# ------------------------------------------------------------------------------
# 摊平
# ------------------------------------------------------------------------------
def _is_leaf(node: Dict[str, Any]) -> bool:
    if not node:
        return False
    return all(str(k) in LEAF_KEYS for k in node.keys())


def _first_text(*candidates: Any) -> str:
    for cand in candidates:
        if cand is None:
            continue
        text = str(cand).strip()
        if text:
            return text
    return ""


def _leaf_parts(node: Dict[str, Any]) -> Tuple[str, str, str, str]:
    """叶子 → (展示值, 原始值, 说明, 解析值)。

    展示值优先级：解析值 > 十进制 > 说明 > 整数值 > 原始值。
    """
    parsed = _first_text(node.get("解析值"), node.get("十进制"), node.get("整数值"))
    value = _first_text(
        node.get("解析值"), node.get("十进制"), node.get("说明"),
        node.get("整数值"), node.get("原始值"), node.get("值"),
    )
    raw = _first_text(node.get("原始值"))
    comment = _first_text(node.get("说明"))
    return value, raw, comment, parsed


def _field_of(path: str) -> str:
    seg = path.rsplit(".", 1)[-1]
    return _INDEX_SUFFIX.sub("", seg)


def _anchor_value(node: Dict[str, Any]) -> Optional[str]:
    for name in ANCHOR_FIELDS:
        if name not in node:
            continue
        val = node[name]
        if isinstance(val, dict):
            text = _first_text(val.get("解析值"), val.get("十进制"), val.get("原始值"))
        elif isinstance(val, (list, tuple)):
            text = _first_text(val[0] if val else "")
        elif isinstance(val, (str, int, float)):
            text = _first_text(val)
        else:
            text = ""
        if text:
            return text
    return None


def _join(path: str, key: Any) -> str:
    return f"{path}.{key}" if path else str(key)


def _walk(node: Any, path: str, group: str, group_index: int,
          out: List[Row], counter: List[int]) -> None:
    if isinstance(node, dict):
        if _is_leaf(node):
            value, raw, comment, parsed = _leaf_parts(node)
            out.append(Row(path=path, field=_field_of(path), value=value, raw=raw,
                           comment=comment, parsed=parsed, group=group,
                           group_index=group_index))
            return
        for key, val in node.items():
            if isinstance(val, (dict, list)):
                _walk(val, _join(path, key), group, group_index, out, counter)
            elif isinstance(val, (bytes, bytearray)):
                continue
            elif val is not None:
                text = str(val).strip()
                if text:
                    out.append(Row(path=_join(path, key), field=str(key), value=text,
                                   raw=text, comment="", group=group,
                                   group_index=group_index))
        return
    if isinstance(node, (list, tuple)):
        for idx, val in enumerate(node):
            sub_group, sub_index = group, group_index
            if isinstance(val, dict):
                anchor = _anchor_value(val)
                if anchor:
                    counter[0] += 1
                    sub_group, sub_index = anchor, counter[0]
            _walk(val, f"{path}[{idx}]", sub_group, sub_index, out, counter)


def flatten_parse_result(parse_result: Any) -> List[Row]:
    """解析器返回的嵌套 dict/list → 可判定行列表（分组由锚点字段自动识别）。"""
    rows: List[Row] = []
    _walk(parse_result, "", "", 0, rows, [0])
    return rows


# ------------------------------------------------------------------------------
# 条件归一化 / 校验 / 摘要
# ------------------------------------------------------------------------------
def op_key(op: Any) -> str:
    text = str(op or "").strip()
    return LABEL_TO_OP.get(text, text if text in OP_KEYS else "eq")


def normalize_conditions(conditions: Any) -> List[Dict[str, Any]]:
    """容错归一化：坏条目丢弃、未知运算符回落 eq、enabled 缺省 True。"""
    out: List[Dict[str, Any]] = []
    if not isinstance(conditions, (list, tuple)):
        return out
    for entry in conditions:
        if not isinstance(entry, dict):
            continue
        field = str(entry.get("field") or "").strip()
        if not field:
            continue
        out.append({
            "enabled": bool(entry.get("enabled", True)),
            "group": str(entry.get("group") or "").strip(),
            "field": field,
            "op": op_key(entry.get("op")),
            "expected": str(entry.get("expected") or "").strip(),
        })
    return out


def normalize_verdict(verdict: Any) -> Optional[Dict[str, Any]]:
    """``{"logic","conditions"}`` → 归一化后的 dict；无有效条件 ⇒ None（等于关闭判决）。"""
    if not isinstance(verdict, dict):
        return None
    conds = normalize_conditions(verdict.get("conditions"))
    if not conds:
        return None
    logic = "any" if str(verdict.get("logic") or "").strip().lower() == "any" else "all"
    return {"logic": logic, "conditions": conds}


def check_conditions(conditions: Any) -> List[str]:
    """保存前校验：返回问题列表（空 = 没问题）。"""
    problems: List[str] = []
    for idx, entry in enumerate(conditions or [], start=1):
        if not isinstance(entry, dict):
            problems.append(f"第 {idx} 条不是有效条件")
            continue
        field = str(entry.get("field") or "").strip()
        if not field:
            problems.append(f"第 {idx} 条缺少字段名")
        key = op_key(entry.get("op"))
        expected = str(entry.get("expected") or "").strip()
        if key not in ("exists", "absent") and not expected:
            problems.append(f"第 {idx} 条（{field or '?'}）缺少期望值")
        group = str(entry.get("group") or "").strip()
        if group.startswith("#"):
            try:
                num = int(group[1:])
            except ValueError:
                num = 0
            if num < 1:
                problems.append(f"第 {idx} 条分组「{group}」应写成 #N（N 从 1 起）")
        if key == "regex" and expected:
            try:
                re.compile(expected)
            except re.error as exc:
                problems.append(f"第 {idx} 条正则非法：{exc}")
    return problems


def _parse_import_line(line: str) -> Dict[str, Any]:
    """解析一行粘贴导入（见 :func:`parse_import_lines`）。"""
    if "\t" in line:
        parts = [part.strip() for part in line.split("\t")]
        count = len(parts)
        if count == 4:
            group, field, op, expected = parts
        elif count == 3:
            if parts[1] in LABEL_TO_OP:
                group, field, op, expected = "", parts[0], parts[1], parts[2]
            else:
                group, field, op, expected = parts[0], parts[1], "eq", parts[2]
        elif count == 2:
            group, field, op, expected = "", parts[0], "eq", parts[1]
        else:
            raise ValueError("Tab 分隔应为 2~4 列（分组/字段/运算符/期望值）")
        if not field:
            raise ValueError("字段名为空")
        return {"enabled": True, "group": group, "field": field,
                "op": op_key(op), "expected": expected}

    if "=" in line:
        left, expected = line.split("=", 1)
        tokens = left.split()
        if not tokens:
            raise ValueError("等号左侧为空")
        group, field, op = "", "", "eq"
        if len(tokens) == 1:
            field = tokens[0]
        elif len(tokens) == 2:
            if tokens[1] in LABEL_TO_OP:
                field, op = tokens[0], tokens[1]
            elif tokens[0] in LABEL_TO_OP:
                op, field = tokens[0], tokens[1]
            else:
                group, field = tokens[0], tokens[1]
        elif len(tokens) == 3:
            group, field, op = tokens
        else:
            raise ValueError("等号左侧最多 3 段（分组 字段 运算符）")
        if not field:
            raise ValueError("字段名为空")
        return {"enabled": True, "group": group, "field": field,
                "op": op_key(op), "expected": expected.strip()}

    raise ValueError("每行应为 `分组 字段 运算符 = 期望值`（或 Tab 分隔 4 列）")


def parse_import_lines(text: Any) -> Tuple[List[Dict[str, Any]], List[str]]:
    """批量粘贴导入判决条件 → (条件列表, 错误列表)。

    支持两种写法（``#`` 开头与空行跳过）：

    - ``分组 字段 运算符 = 期望值``，如
      ``001020108633 相序类型 等于 = 三相表ABC(正常相序)``；
      省略分组/运算符亦可（``相序类型 = 三相表ABC(正常相序)``）。
    - Tab 分隔 2~4 列：``分组<TAB>字段<TAB>运算符<TAB>期望值``。

    期望值取等号右侧**全部内容**，因此可以含逗号（如 ``A相,B相,C相``）。
    """
    conditions: List[Dict[str, Any]] = []
    errors: List[str] = []
    for lineno, raw in enumerate(str(text or "").splitlines(), start=1):
        line = raw.strip()
        # 「# 注释」跳过；但 `#2`（第 N 个节点分组）不是注释
        if not line or (line.startswith("#") and not re.match(r"^#\d", line)):
            continue
        try:
            conditions.append(_parse_import_line(line))
        except ValueError as exc:
            errors.append(f"第 {lineno} 行：{exc}")
    return conditions, errors


def summarize(verdict: Any) -> str:
    """一句话摘要（表格 tooltip / 编辑对话框标签用）。"""
    data = normalize_verdict(verdict)
    if not data:
        return "无"
    count = len(data["conditions"])
    logic = "AND" if data["logic"] == "all" else "OR"
    return f"{count} 条（{logic}）"


# ------------------------------------------------------------------------------
# 求值
# ------------------------------------------------------------------------------
def _norm(text: str) -> str:
    return str(text or "").strip().upper().replace(" ", "")


def _norm_value(text: str) -> str:
    return str(text or "").strip()


def _addr_norm(text: str) -> str:
    text = _norm(text)
    if text and set(text) <= set("0123456789ABCDEF"):
        text = text.lstrip("0") or "0"
    return text


def _group_matches(cond_group: str, row: Row) -> bool:
    if not cond_group:
        return True
    if cond_group.startswith("#"):
        try:
            want = int(cond_group[1:])
        except ValueError:
            return False
        return row.group_index == want
    want = _addr_norm(cond_group)
    got = _addr_norm(row.group)
    if not want or not got:
        return False
    return want == got or want in got or got in want


def _field_matches(cond_field: str, row: Row) -> bool:
    field = cond_field.strip()
    if not field:
        return False
    if "." in field:
        # 带点号 = 路径限定，只认路径后缀（不做「叶子名后缀」匹配，
        # 否则 `相位信息.原始值` 会命中同一节点下别的 `原始值` 行）
        return row.path == field or row.path.endswith("." + field)
    if row.field == field:
        return True
    return row.path == field or row.path.endswith("." + field) or row.path.endswith(field)


def _split_selector(cond_field: str) -> Tuple[str, str]:
    """``字段.原始值`` → ("字段", "原始值")；不是值选择后缀则原样返回 ("字段", "")。"""
    field = cond_field.strip()
    if "." not in field:
        return field, ""
    base, suffix = field.rsplit(".", 1)
    if base and suffix in VALUE_ATTRS:
        return base, suffix
    return field, ""


def _row_value(row: Row, selector: str) -> str:
    if selector == "原始值":
        return row.raw
    if selector == "说明":
        return row.comment
    if selector == "解析值":
        return row.parsed or row.value
    return row.value


def _to_number(text: str) -> Optional[float]:
    try:
        return float(str(text).strip())
    except (TypeError, ValueError):
        return None


def _split_set(text: str) -> List[str]:
    return [part for part in _SET_SPLIT.split(str(text or "")) if part]


def _eq(a: str, b: str) -> bool:
    return _norm_value(a) == _norm_value(b) or _norm(a) == _norm(b)


def _contains(a: str, b: str) -> bool:
    return _norm_value(b) in _norm_value(a) or _norm(b) in _norm(a)


def _eval_one(cond: Dict[str, Any], rows: Sequence[Row]) -> Tuple[bool, str]:
    key = cond["op"]
    group = cond["group"]
    expected = cond["expected"]
    field, selector = _split_selector(cond["field"])
    label = f"{field}.{selector}" if selector else field
    if selector:
        # 两种写法都支持：
        #   `相位信息.原始值` —— 先按「父路径 + 子叶子名」精确找行（子叶子就叫「原始值」）
        #   `相序类型.说明`    —— 找不到子叶子时，把 base 当叶子名、读它的「说明」列
        strict = [
            r for r in rows
            if (r.path == f"{field}.{selector}" or r.path.endswith(f".{field}.{selector}"))
            and _group_matches(group, r)
        ]
        matched = strict or [
            r for r in rows if _field_matches(field, r) and _group_matches(group, r)
        ]
    else:
        matched = [r for r in rows if _field_matches(field, r) and _group_matches(group, r)]
    where = f"分组 {group} · {label}" if group else label

    if key == "absent":
        if matched:
            actual = " | ".join(r.value for r in matched[:3])
            return False, f"✗ {where}：期望不存在，实际 {actual}"
        return True, f"✓ {where}：确实不存在"

    if not matched:
        if group:
            return False, f"✗ {where}：分组内找不到该字段（分组写错或应答里没有该字段）"
        return False, f"✗ {where}：应答里找不到该字段"

    values = [_row_value(r, selector) for r in matched]
    actual = " | ".join(values[:3]) + (f" …（共 {len(values)} 处）" if len(values) > 3 else "")

    if key == "exists":
        return True, f"✓ {where}：存在（{actual}）"

    if key == "eq":
        ok = any(_eq(v, expected) for v in values)
        return ok, (f"✓ {where}：等于 {expected}（实际 {actual}）" if ok
                    else f"✗ {where}：期望 {expected}，实际 {actual}")

    if key == "ne":
        bad = [v for v in values if _eq(v, expected)]
        ok = not bad
        return ok, (f"✓ {where}：都不等于 {expected}（实际 {actual}）" if ok
                    else f"✗ {where}：期望不等于 {expected}，实际 {actual}")

    if key == "contains":
        ok = any(_contains(v, expected) for v in values)
        return ok, (f"✓ {where}：包含 {expected}（实际 {actual}）" if ok
                    else f"✗ {where}：期望包含 {expected}，实际 {actual}")

    if key == "not_contains":
        bad = [v for v in values if _contains(v, expected)]
        ok = not bad
        return ok, (f"✓ {where}：都不包含 {expected}（实际 {actual}）" if ok
                    else f"✗ {where}：期望不包含 {expected}，实际 {actual}")

    if key == "regex":
        try:
            pattern = re.compile(expected)
        except re.error as exc:
            return False, f"✗ {where}：正则非法（{exc}）"
        ok = any(pattern.search(v) for v in values)
        return ok, (f"✓ {where}：匹配 /{expected}/（实际 {actual}）" if ok
                    else f"✗ {where}：不匹配 /{expected}/，实际 {actual}")

    if key in ("in", "not_in"):
        wanted = _split_set(expected)
        hit = [v for v in values if any(_eq(v, w) for w in wanted)]
        if key == "in":
            ok = bool(hit)
            return ok, (f"✓ {where}：属于 {{{', '.join(wanted)}}}（实际 {actual}）" if ok
                        else f"✗ {where}：期望属于 {{{', '.join(wanted)}}}，实际 {actual}")
        ok = not hit
        return ok, (f"✓ {where}：不属于 {{{', '.join(wanted)}}}（实际 {actual}）" if ok
                    else f"✗ {where}：期望不属于 {{{', '.join(wanted)}}}，实际 {actual}")

    if key in ("gt", "ge", "lt", "le"):
        want = _to_number(expected)
        if want is None:
            return False, f"✗ {where}：期望值「{expected}」不是数值，无法比较"
        numbers = []
        for val in values:
            num = _to_number(val)
            if num is None:
                return False, f"✗ {where}：实际值「{val}」不是数值，无法比较"
            numbers.append((num, val))
        # 与 eq/in 同一口径：命中多行时「存在一个满足」即算通过
        ok = any({"gt": num > want, "ge": num >= want,
                  "lt": num < want, "le": num <= want}[key] for num, _ in numbers)
        if not ok:
            return False, f"✗ {where}：期望{OP_LABELS[key]} {expected}，实际 {actual}"
        return True, f"✓ {where}：{OP_LABELS[key]} {expected}（实际 {actual}）"

    return False, f"✗ {where}：未知运算符 {key}"


def evaluate(conditions: Any, logic: Any, parse_result: Any) -> VerdictResult:
    """按条件判定解析结果。

    - 无有效条件 ⇒ ``ok=True``（等于没启用判决，由匹配规则决定）
    - 无解析结果 / 摊平为空 ⇒ ``ok=None``（无法判定，上层按失败处理）
    """
    conds = [c for c in normalize_conditions(conditions) if c["enabled"]]
    if not conds:
        return VerdictResult(ok=True, lines=["（未设置判决条件）"])
    if parse_result is None:
        return VerdictResult(ok=None, failed=len(conds),
                             lines=["无法判定：未取得解析结果"])
    rows = flatten_parse_result(parse_result)
    if not rows:
        return VerdictResult(ok=None, failed=len(conds),
                             lines=["无法判定：解析结果为空"])

    logic_key = "any" if str(logic or "").strip().lower() == "any" else "all"
    lines: List[str] = []
    passed = failed = 0
    for cond in conds:
        ok, line = _eval_one(cond, rows)
        lines.append(line)
        if ok:
            passed += 1
        else:
            failed += 1
    overall = (passed == len(conds)) if logic_key == "all" else (passed > 0)
    return VerdictResult(ok=overall, passed=passed, failed=failed, lines=lines)
