# -*- coding: utf-8 -*-
"""由《南网21智能电能表通信协议》附录A 生成 ``dlt645_csg21_di.py``。

用法（项目根执行）::

    python tools/gen_dlt645_csg21_di.py

设计（改前必读）
----------------
1. **只认结构自证的行**：DI3~DI0 每个单元格都要能解析成「单值 / 值域 / 多值」，
   且组合数 ≤ ``MAX_COMBOS``、名称能可靠配对，才展开入库；配不上的一律写进
   ``pending_csg21.tsv`` 供人工核对，**绝不猜** —— 错键比缺键危险得多
   （1.26.35 第一版把 ``00000000`` 标成「第四象限无功」就是这么来的）。
2. **一行多条目**（文档常见）：DI 单元格多行（``3E/3F/40…``）且名称列同步多行 ⇒ 逐行配对。
3. **费率族**：DI1 列写成 ``00 01 … 3F FF``（总/费率1~63/数据块），名称列只用
   「费率1 … 费率63」省略 ⇒ 用含「费率1」的模板行替换成「费率N」，``00`` 取首行（总），
   ``FF`` 取「数据块」行。**只有名称对得上才生成**，对不上进 pending。
4. **记录类**：名称多行、首行是「(上N次)XX记录内容：」，其后各行是字段名；数据格式/
   长度与之逐行对齐；单位列行数不足时按名称推断并标 ``unit_inferred``。
5. 长度列支持 ``N``、``N×n``（变长块 → ``variable=True``，长度记 0）。
"""
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pdfplumber

ROOT = Path(__file__).resolve().parent.parent
PDF = ROOT / "协议文档" / "6.645协议" / "南网21智能电能表通信协议 (2).pdf"
OUT = ROOT / "dlt645_csg21_di.py"
PENDING = ROOT / ".trellis" / "tasks" / "11-30-dlt645-csg21-di" / "pending_csg21.tsv"

MAX_COMBOS = 400
MAX_MULTI_LINES = 128          # 费率族最大 65 行（总 + 费率1~63 + 数据块）
REASON: Dict[str, int] = {}


def _note_reason(key: str) -> None:
    REASON[key] = REASON.get(key, 0) + 1
PAGES = range(12, 68)
ELLIPSIS = ("…", "...", "、、")

UNIT_BY_NAME = (
    ("正向有功", "kWh"), ("反向有功", "kWh"), ("组合有功", "kWh"),
    ("象限无功", "kvarh"), ("无功", "kvarh"), ("有功", "kWh"),
    ("电压", "V"), ("电流", "A"), ("功率", "kW"), ("频率", "Hz"),
)
NUM_FMT = re.compile(r"^([XN]+)(?:\.([XN]+))?$", re.IGNORECASE)
RANGE_RE = re.compile(r"([0-9A-F]{1,2})\s*(?:…|\.\.\.|-{1,2})\s*([0-9A-F]{1,2})", re.IGNORECASE)


def lines(cell: str) -> List[str]:
    out: List[str] = []
    for chunk in (cell or "").replace("\r", "").split("\n"):
        part = re.sub(r"\s+", " ", chunk).strip()
        if part:
            out.append(part)
    return out


def name_fragments(cell: str) -> List[str]:
    """把名称单元格切成「每条数据项一个名称」。

    文档里两种写法：多行（每行一条），或一整行用空格把多个缩写名称拼起来
    （如「当前小时组合有功总累计精确用电量 当前小时组合有功费率1精确用电量 …」）。
    后者只在能明确看出是列表时才切（≥3 段、每段 ≥4 字、含「费率」），否则整行为一个名称。
    """
    raw_lines = lines(cell)
    if len(raw_lines) > 1:
        return raw_lines
    if not raw_lines:
        return []
    frags = [f for f in re.split(r"\s{1,}", raw_lines[0]) if len(f) >= 4]
    if len(frags) >= 3 and any("费率" in f for f in frags):
        return frags
    return raw_lines


def di_tokens(cell: str) -> Optional[List[str]]:
    """把一个 DI 单元格解析成候选值列表；无法自证返回 None。

    支持文档的省略写法：``00 01 … 3F FF``（总 / 费率1…费率63 / 数据块）、
    ``02…0A``、``3E 3F 40``、``01 02 05 06``。首尾同值时不再重复展开。
    """
    raw = re.sub(r"\s+", " ", (cell or "")).strip().upper()
    if not raw:
        return None
    parts = [p for p in re.split(r"[^0-9A-F.…\-]+", raw) if p]
    values: List[str] = []
    i = 0
    while i < len(parts):
        token = parts[i]
        if re.fullmatch(r"[0-9A-F]{2}", token):
            values.append(token)
            # `XX … YY`：从下一个值起展开到 YY
            if (i + 2 < len(parts) and parts[i + 1] in "…-"
                    and re.fullmatch(r"[0-9A-F]{2}", parts[i + 2])):
                lo, hi = int(token, 16) + 1, int(parts[i + 2], 16)
                if lo > hi or hi - lo > 255:
                    return None
                values.extend("{:02X}".format(v) for v in range(lo, hi + 1))
                i += 3
                continue
            i += 1
            continue
        m = RANGE_RE.fullmatch(token)
        if m:
            lo, hi = int(m.group(1), 16), int(m.group(2), 16)
            if lo > hi or hi - lo > 255:
                return None
            values.extend("{:02X}".format(v) for v in range(lo, hi + 1))
            i += 1
            continue
        return None
    return values or None


def parse_length(cell: str) -> Tuple[int, bool]:
    raw = (cell or "").replace("\n", " ").replace("×", "x")
    if re.search(r"\d+\s*x\s*n", raw, re.IGNORECASE):
        first = re.match(r"\s*(\d+)", raw)
        return (int(first.group(1)) if first else 0, True)
    m = re.match(r"\s*(\d+)", raw)
    return (int(m.group(1)), False) if m else (0, False)


def pick_unit(name: str, fmt: str) -> str:
    for key, unit in UNIT_BY_NAME:
        if key in name:
            return unit
    if fmt.upper().startswith("YYMMDD") or fmt.upper().startswith("YYYYMMDD"):
        return ""
    return ""


def classify_row(row: List[str], name_override: Optional[str] = None,
                 fmt_override: Optional[str] = None,
                 len_override: Optional[str] = None,
                 unit_override: Optional[str] = None) -> Dict[str, object]:
    name_lines = lines(row[9]) if len(row) > 9 else []
    fmt_lines = lines(row[4]) if len(row) > 4 else []
    len_lines = lines(row[5]) if len(row) > 5 else []
    unit_lines = lines(row[6]) if len(row) > 6 else []
    title = name_override if name_override is not None else (name_lines[0] if name_lines else "")
    is_record = (name_override is None and len(name_lines) >= 2
                 and (title.endswith("：") or title.endswith(":") or len(fmt_lines) >= 2))
    if is_record:
        field_names = name_lines[1:]
        fields: List[Dict[str, object]] = []
        for idx, fname in enumerate(field_names):
            fmt = fmt_lines[idx] if idx < len(fmt_lines) else ""
            length, variable = parse_length(len_lines[idx] if idx < len(len_lines) else "")
            unit = unit_lines[idx] if len(unit_lines) == len(field_names) else ""
            unit_inferred = False
            if not unit:
                unit = pick_unit(fname, fmt)
                unit_inferred = bool(unit)
            fields.append({"name": fname, "data_type": fmt, "length": length,
                           "unit": unit, "variable": variable,
                           "unit_inferred": unit_inferred})
        return {"name": title.rstrip("：: "), "unit": "", "data_type": "", "length": 0,
                "fields": fields}
    fmt = fmt_override if fmt_override is not None else (fmt_lines[0] if fmt_lines else "")
    length_cell = len_override if len_override is not None else (len_lines[0] if len_lines else "")
    length, variable = parse_length(length_cell)
    unit = unit_override if unit_override is not None else (unit_lines[0] if unit_lines else "")
    unit_inferred = False
    if not unit:
        unit = pick_unit(title, fmt)
        unit_inferred = bool(unit)
    return {"name": title, "unit": unit, "unit_inferred": unit_inferred,
            "data_type": fmt, "length": length, "variable": variable, "fields": []}


def _combo_names(names: List[str], multi_tokens: List[str], combos: int) -> Optional[List[str]]:
    """为「一次展开出多个 DI」的行配名称；对不上返回 None（宁缺勿猜）。"""
    if not names:
        return None
    if combos == 1:
        return [names[0]]
    if len(names) == 1:
        return [names[0]] * combos
    template = next((n for n in names if "费率1" in n), None)
    has_ellipsis = any((n.strip() in ELLIPSIS) or n.rstrip().endswith("…") for n in names)
    if template is not None and (has_ellipsis or len(names) != combos):
        chunk = next((n for n in names if "数据块" in n), template.replace("费率1", "数据块"))
        out: List[str] = []
        for token in multi_tokens:
            tok = token.upper()
            if tok == "00":
                out.append(names[0])
            elif tok == "FF":
                out.append(chunk)
            else:
                fee_text = tok
                try:
                    fee = int(fee_text, 16)
                except ValueError:
                    return None
                out.append(template.replace("费率1", "费率{}".format(fee)))
        return out if len(out) == combos else None
    if len(names) == combos:
        return names
    # 数值序号模板（谐波次数 / 第N次 等）：首/末名称夹住省略号，按 DI 十六进制值命名
    numeric = _numeric_template_names(names, multi_tokens)
    if numeric is not None and len(numeric) == combos:
        return numeric
    return None


#: 「（上1次）/（上1日）」里的序号位置（改名时保留原括号风格）
_UP_INDEX_RE = re.compile(r"([（(])上\s*1\s*次([)）])")
#: 「第1类…」「1次…」这类序号模板（首/末名称共有前后缀，仅数字不同）
_INDEX_NAME_RE = re.compile(r"^(.*?)(\d+)(\D*)$")


#: 「本日」= 上0日（文档里统计表以「本日」作为第 0 个点）
_TODAY_RE = re.compile(r"([（(])本日([)）])")


def _rename_index(name: str, n: int) -> Optional[str]:
    """把名称里的「上1次/上1日」改成「上N次/上N日」；含「本日」也视为第 0 天。

    不含序号返回 None（不猜）。
    """
    new, cnt = _UP_INDEX_RE.subn(
        lambda m: "{0}上{1}次{2}".format(m.group(1), n, m.group(2)), name, count=1
    )
    if cnt:
        return new
    new, cnt = _TODAY_RE.subn(
        lambda m: "{0}上{1}日{2}".format(m.group(1), n, m.group(2)), name, count=1
    )
    return new if cnt else None


def _numeric_template_names(
    names: List[str], tokens: List[str]
) -> Optional[List[str]]:
    """省略号行：由首/末名称与首/末 DI 数值推出「序号模板」并逐值命名。

    典型形态（p23~p26 谐波群）：`01 … 29 FF`，名称
    `A相电压1次谐波群含有率 … A相电压41次谐波群含有率 A相电压谐波群含有率数据块`。
    只有同时满足三条才生成（否则返回 None，宁缺勿猜）：

    1. 首/末名称的非数字前后缀完全一致；
    2. 首/末名称的序号 == ``int(首个DI, 16)`` / ``int(末个DI, 16)``
       （文档序号就是 DI 的十六进制值，如 0x3C=60、0x29=41）；
    3. 数值区间与 DI 个数逐一对应（线性、无跳号）。
    """
    real = [n.strip() for n in names if n.strip() and n.strip() not in ELLIPSIS]
    if len(real) < 2:
        return None
    exec_tokens = [t for t in tokens if t.upper() != "FF"]
    if len(exec_tokens) < 2:
        return None
    # 末名称取「非数据块」的最后一个（数据块名称无序号）
    exec_names = [n for n in real if "数据块" not in n]
    if len(exec_names) < 2:
        return None
    first, last = exec_names[0], exec_names[-1]
    # 文档笔误（如「（上92日）B相上电压合格率」多一个「上」）：只在「相上电压/相上电流」
    # 这一处归一，其余一字不改
    first = first.replace("相上电压", "相电压").replace("相上电流", "相电流")
    last = last.replace("相上电压", "相电压").replace("相上电流", "相电流")
    # 「本日」是第 0 天（统计表首位）：先归一成「上0日」再套数字模板；
    # 最终为 0 号 token 输出时仍用文档原词「本日」。
    first_today = False
    if "本日" in first and int(exec_tokens[0], 16) == 0:
        first_norm = _TODAY_RE.sub(
            lambda m: "{0}上0日{1}".format(m.group(1), m.group(2)), first, count=1
        )
        if first_norm != first:
            first = first_norm
            first_today = True
    m1, m2 = _INDEX_NAME_RE.match(first), _INDEX_NAME_RE.match(last)
    if not m1 or not m2:
        return None
    if m1.group(1) != m2.group(1) or m1.group(3) != m2.group(3):
        return None
    try:
        n1, n2 = int(m1.group(2)), int(m2.group(2))
        t1, t2 = int(exec_tokens[0], 16), int(exec_tokens[-1], 16)
    except ValueError:
        return None
    if n1 != t1 or n2 != t2 or len(exec_tokens) != n2 - n1 + 1:
        return None
    template = m1.group(1) + "{n}" + m1.group(3)
    block = next((n for n in real if "数据块" in n), None)
    out: List[str] = []
    for token in tokens:
        tok = token.upper()
        if tok == "FF":
            if block is None:
                return None
            out.append(block)
        elif tok == "00" and first_today:
            out.append(exec_names[0])
        else:
            out.append(template.replace("{n}", str(int(tok, 16))))
    return out if len(out) == len(tokens) else None


def _di_single(cell: str) -> Optional[str]:
    toks = di_tokens(cell)
    return toks[0] if toks and len(toks) == 1 else None


def expand_same_row(
    cells: List[str], base_by_field: Dict[Tuple[str, str], Dict[str, Tuple[str, Dict[str, object]]]]
) -> Optional[List[Tuple[str, Dict[str, object]]]]:
    """「(同上)」行：按同前缀的基准条目复制名称/字段，只换「上N次」序号。

    覆盖两类文档写法：

    - ``03 | 11 | ZZ | 02 … 64``：ZZ = 基准行里列出的全部 DI1（逐事件字段），
      每个 DI1 各展开 上2..上100次；
    - ``03 | 30 | 01 | 02 … 0A``：DI1 固定，基线条目是记录（含 fields），
      展开的每条记录沿用同一字段结构，仅标题换成 上N次。
    """
    name_cell = cells[9] if len(cells) > 9 else ""
    if "同上" not in name_cell:
        return None
    d3, d2 = _di_single(cells[0]), _di_single(cells[1])
    if not d3 or not d2:
        return None
    group = base_by_field.get((d3, d2))
    if not group:
        return None
    d0_tokens = di_tokens(cells[3])
    if not d0_tokens:
        return None
    di1_cell = (cells[2] or "").strip().upper()
    if di1_cell == "ZZ":
        # ZZ = 基准行里所有「上N次」字段；DI1=00 这类总次数/累计时间没有「上N次」，
        # 不在 ZZ 的语义内，跳过而不是让整行失败
        di1_tokens = [
            k for k, (bn, _bi) in group.items() if _rename_index(bn, 2) is not None
        ]
    else:
        di1_tokens = di_tokens(cells[2]) or []
    if not di1_tokens:
        return None
    out: List[Tuple[str, Dict[str, object]]] = []
    for di1 in di1_tokens:
        base = group.get(di1)
        if base is None:
            return None
        bname, binfo = base
        for tok in d0_tokens:
            try:
                n = int(tok, 16)
            except ValueError:
                return None
            new_name = _rename_index(bname, n)
            if new_name is None:
                return None
            info = dict(binfo)
            info["name"] = new_name
            out.append((d3 + d2 + di1 + tok, info))
    return out or None


def detect_gap_row(cells: List[str]) -> Optional[Dict[str, str]]:
    """识别「中间省略行」：DI0 只有省略号、名称为空（如 ``05 | 00 | 11 | …``）。

    DI3/DI2/DI1 必须各为单值，否则视为普通无法解析行（不猜前缀）。
    """
    if len(cells) > 9 and lines(cells[9]):
        return None
    d3, d2, d1 = _di_single(cells[0]), _di_single(cells[1]), _di_single(cells[2])
    if not d3 or not d2 or not d1:
        return None
    if not re.fullmatch(r"[.…\s]+", (cells[3] or "").strip()):
        return None
    return {"prefix": d3 + d2 + d1, "d3": d3, "d2": d2, "d1": d1}


def expand_gap_middle(
    gap: Dict[str, str],
    start_d0: str,
    start_name: str,
    start_info: Dict[str, object],
    end_row_cells: List[str],
) -> Optional[List[Tuple[str, Dict[str, object]]]]:
    """把「起点行 … 终点行」之间缺失的 DI 按序号模板补齐（不含两端）。"""
    ed3, ed2, ed1 = _di_single(end_row_cells[0]), _di_single(end_row_cells[1]), _di_single(end_row_cells[2])
    if (ed3, ed2, ed1) != (gap["d3"], gap["d2"], gap["d1"]):
        return None
    end_d0 = _di_single(end_row_cells[3])
    if not end_d0:
        return None
    try:
        lo, hi = int(start_d0, 16), int(end_d0, 16)
    except ValueError:
        return None
    if hi <= lo + 1:
        return None
    # 终点行的名称必须与「起点名称换序号到 hi」一致，否则不猜
    end_name = lines(end_row_cells[9])[0] if len(end_row_cells) > 9 and lines(end_row_cells[9]) else ""
    expected_end = _rename_index(start_name, hi)
    if expected_end is None or end_name.rstrip("：: ") != expected_end.rstrip("：: "):
        return None
    out: List[Tuple[str, Dict[str, object]]] = []
    for n in range(lo + 1, hi):
        new_name = _rename_index(start_name, n)
        if new_name is None:
            return None
        info = dict(start_info)
        info["name"] = new_name
        out.append((gap["prefix"] + "{:02X}".format(n), info))
    return out or None


def expand_row(cells: List[str]) -> Optional[List[Tuple[str, Dict[str, object]]]]:
    """把一个表行展开成 [(DI, 条目)]；无法自证返回 None。"""
    cell_lines = [lines(cells[i]) for i in range(4)]
    counts = [len(cl) or 1 for cl in cell_lines]
    multi = max(counts)
    names = name_fragments(cells[9]) if len(cells) > 9 else []
    fmt_lines_all = lines(cells[4])
    len_lines_all = lines(cells[5])
    unit_lines_all = lines(cells[6])

    # 多行分支只用于「一格里真的写了多条条目」（如 `3E/3F/40` 三行三名称，无省略号）。
    # 名称里带 `…` 的行是**省略写法**（`总 | 费率1 | … | 费率63 | 数据块` 实为 65 个 DI），
    # 必须交给下面的组合展开路径 —— 否则 `…` 会被当成非法行，整族丢弃（p15 费率族即此）。
    has_ellipsis_name = any((n.strip() in ELLIPSIS) or re.fullmatch(r"[.…]+", n.strip() or "")
                            for n in names)
    if (multi > 1 and not has_ellipsis_name and len(names) == multi
            and all(c in (1, multi) for c in counts) and multi <= MAX_MULTI_LINES):
        col_tokens_multi: List[List[str]] = []
        for col in range(4):
            cl = cell_lines[col]
            if len(cl) <= 1:
                toks_one = di_tokens(cl[0]) if cl else None
                if not toks_one or len(toks_one) != 1:
                    REASON["多行单值列无法解析"] = REASON.get("多行单值列无法解析", 0) + 1
                    return None
                col_tokens_multi.append([toks_one[0]] * multi)
            else:
                seq: List[str] = []
                for line in cl:
                    toks_line = di_tokens(line)
                    if not toks_line or len(toks_line) != 1:
                        REASON["多行行内非单值"] = REASON.get("多行行内非单值", 0) + 1
                        return None
                    seq.append(toks_line[0])
                if len(seq) != multi:
                    REASON["多行行数不齐"] = REASON.get("多行行数不齐", 0) + 1
                    return None
                col_tokens_multi.append(seq)
        out_multi: List[Tuple[str, Dict[str, object]]] = []
        for idx in range(multi):
            tokens: List[str] = []
            for col in range(4):
                cl = cell_lines[col]
                line = cl[idx] if len(cl) == multi else (cl[0] if cl else "")
                toks = di_tokens(line)
                if not toks or len(toks) != 1:
                    return None
                tokens.append(toks[0])
            fmt = fmt_lines_all[idx] if len(fmt_lines_all) == multi else (fmt_lines_all[0] if fmt_lines_all else "")
            length_cell = len_lines_all[idx] if len(len_lines_all) == multi else (len_lines_all[0] if len(len_lines_all) else "")
            unit = unit_lines_all[idx] if len(unit_lines_all) == multi else (unit_lines_all[0] if unit_lines_all else "")
            info = classify_row(cells, name_override=names[idx], fmt_override=fmt,
                                len_override=length_cell, unit_override=unit)
            out_multi.append(("".join(tokens), info))
        return out_multi

    toks = [di_tokens(cells[i]) for i in range(4)]
    if any(t is None for t in toks):
        REASON["DI无法解析"] = REASON.get("DI无法解析", 0) + 1
        return None
    flat = [t or [] for t in toks]
    combos = 1
    for t in flat:
        combos *= len(t)
    if combos == 0:
        REASON["DI为空"] = REASON.get("DI为空", 0) + 1
        return None
    if combos > MAX_COMBOS:
        REASON["组合过多"] = REASON.get("组合过多", 0) + 1
        return None
    if combos > MAX_MULTI_LINES:
        reason_key = "组合过多>{}".format(MAX_MULTI_LINES)
        REASON[reason_key] = REASON.get(reason_key, 0) + 1
        return None
    multi_col = max(range(4), key=lambda i: len(flat[i]))
    multi_tokens = list(dict.fromkeys(flat[multi_col]))
    need_combos = combos
    if len(multi_tokens) != len(flat[multi_col]):
        # 值域写法把区间展开时可能重复（如 ``01 … 3F`` 已经含 01），按去重后的数量重算
        need_combos = len(multi_tokens) * combos // len(flat[multi_col])
    name_map = _combo_names(names, multi_tokens if len(multi_tokens) > 1 else ["00"] * need_combos, need_combos)
    if name_map is None:
        REASON["名称配不上"] = REASON.get("名称配不上", 0) + 1
        return None
    if combos == 1:
        return [(flat[0][0] + flat[1][0] + flat[2][0] + flat[3][0], classify_row(cells))]
    out: List[Tuple[str, Dict[str, object]]] = []
    idx = 0
    for a in flat[0]:
        for b in flat[1]:
            for c in flat[2]:
                for d in flat[3]:
                    fmt = fmt_lines_all[idx] if len(fmt_lines_all) == combos else (fmt_lines_all[0] if fmt_lines_all else "")
                    length_cell = len_lines_all[idx] if len(len_lines_all) == combos else (len_lines_all[0] if len(len_lines_all) else "")
                    unit = unit_lines_all[idx] if len(unit_lines_all) == combos else (unit_lines_all[0] if unit_lines_all else "")
                    info = classify_row(cells, name_override=name_map[idx], fmt_override=fmt,
                                        len_override=length_cell, unit_override=unit)
                    out.append(("{}{}{}{}".format(a, b, c, d), info))
                    idx += 1
    return out


def render(rows_ok: Dict[str, Dict[str, object]]) -> str:
    lines_out = [
        "# -*- coding: utf-8 -*-",
        '"""南网21智能电能表通信协议（Q/CSG 1XXXXXX.1-2021）数据标识表。',
        "",
        "⚠ 生成物，勿手改：由 ``tools/gen_dlt645_csg21_di.py`` 用 pdfplumber 按单元格",
        "   抽取「附录A 数据编码」表生成。条目形态与 ``dlt645_di.json`` 的 ``di_map`` 一致",
        "   （name/unit/data_type/length）；多值/记录类另有 ``fields``（按文档列序逐字段）。",
        "",
        "来源：``协议文档/6.645协议/南网21智能电能表通信协议 (2).pdf``",
        '"""',
        "",
        "CSG21_DI = {",
    ]
    for di in sorted(rows_ok):
        item = rows_ok[di]
        length_val = item.get("length")
        length_int = length_val if isinstance(length_val, int) else 0
        parts = [
            '"name": {!r}'.format(item["name"]),
            '"unit": {!r}'.format(item["unit"]),
            '"data_type": {!r}'.format(item.get("data_type") or ""),
            '"length": {}'.format(length_int),
        ]
        if item.get("variable"):
            parts.append('"variable": True')
        if item.get("unit_inferred"):
            parts.append('"unit_inferred": True')
        fields = item.get("fields") or []
        if fields:
            parts.append('"fields": {!r}'.format(fields))
        parts.append('"page": {}'.format(item["page"]))
        lines_out.append('    {!r}: {{{}}},'.format(di, ", ".join(parts)))
    lines_out += [
        "}",
        "",
        "",
        "def csg21_lookup(di: str):",
        '    """按 DI（书写序 4 字节大写）取条目；未收录返回 None（大小写不敏感）。"""',
        "    if not di:",
        "        return None",
        "    return CSG21_DI.get(str(di).strip().upper())",
        "",
        "",
        "def merge_csg21_di_map(base: dict):",
        '    """把南网21 条目并入既有 DI 表；**已有键一律不覆盖**，返回 (新表, 冲突键列表)。"""',
        "    merged = dict(base or {})",
        "    conflicts = []",
        "    for di, item in CSG21_DI.items():",
        "        if di in merged:",
        "            conflicts.append(di)",
        "            continue",
        "        merged[di] = dict(item)",
        "    return merged, conflicts",
        "",
    ]
    return "\n".join(lines_out)


def _borrow_record_fields(
    expanded: List[Tuple[str, Dict[str, object]]],
    cells: List[str],
    base_by_field: Dict[Tuple[str, str], Dict[str, Tuple[str, Dict[str, object]]]],
) -> List[Tuple[str, Dict[str, object]]]:
    """续行（同上/同A相）缺格式列时，借用同前缀基准记录的 fields。

    只在「本行没有任何数据格式/长度，且展开结果也没有字段」时生效；优先借
    DI0=00（本日）或 01（上1次）的基准记录（文档里这类续行声明「同上」）。
    """
    if not expanded:
        return expanded
    if any(info.get("fields") or info.get("data_type") for _di, info in expanded):
        return expanded
    d3, d2 = _di_single(cells[0]), _di_single(cells[1])
    if not d3 or not d2:
        return expanded
    group = base_by_field.get((d3, d2)) or {}
    donor = None
    for key in ("00", "01"):
        cand = group.get(key)
        if cand is not None and cand[1].get("fields"):
            donor = cand[1]
            break
    if donor is None:
        donor = next((bi for _bn, bi in group.values() if bi.get("fields")), None)
    if donor is None:
        return expanded
    out: List[Tuple[str, Dict[str, object]]] = []
    for di, info in expanded:
        if not info.get("fields") and not info.get("data_type"):
            info = dict(info)
            info["fields"] = [dict(f) for f in (donor.get("fields") or [])]
            info["data_type"] = ""
            info["length"] = 0
        out.append((di, info))
    return out


def main() -> int:
    rows_ok: Dict[str, Dict[str, object]] = {}
    pending: List[Tuple[int, str]] = []
    # 同前缀基准条目（DI0=01 时的名称/字段）：「(同上)」行按它复制（DI1 可为 ZZ）
    base_by_field: Dict[Tuple[str, str], Dict[str, Tuple[str, Dict[str, object]]]] = {}
    last_single: Optional[Dict[str, object]] = None   # 上一行唯一展开的条目（供省略行取起点）
    gap: Optional[Dict[str, str]] = None              # 已见「中间省略行」的待补前缀
    last_prefix: Optional[str] = None                 # 上一个显式 DI3/DI2/DI1（跨页续行继承）
    with pdfplumber.open(str(PDF)) as pdf:
        for pno in PAGES:
            if pno > len(pdf.pages):
                break
            for table in pdf.pages[pno - 1].extract_tables():
                for row in table:
                    if len(row) < 10:
                        continue
                    cells = [(c or "").strip() for c in row]
                    if cells[0].upper() in ("DI3", "数据标识") or not any(cells[:4]):
                        continue
                    note = " | ".join(re.sub(r"\s+", " ", c).strip() for c in cells[:4])
                    note += " | " + re.sub(r"\s+", " ", cells[9])[:70]
                    if not re.search(r"[0-9A-F]{2}", cells[0] + cells[1] + cells[2] + cells[3]):
                        continue
                    # 跨页续行：DI3/DI2/DI1 三列全空而 DI0 有值 ⇒ 继承上一显式前缀
                    # （文档只在表首/换族时写前三列，续行留空）
                    if (not cells[0].strip() and not cells[1].strip()
                            and not cells[2].strip() and cells[3].strip()
                            and last_prefix is not None):
                        cells = list(cells)
                        cells[0] = last_prefix[0:2]
                        cells[1] = last_prefix[2:4]
                        cells[2] = last_prefix[4:6]
                    elif (len(cells) > 9 and lines(cells[9])
                            and not cells[0].strip() and cells[1].strip()
                            and not cells[2].strip() and not cells[3].strip()):
                        # 只给 DI2 的续行（p14 C相电能：`(空) | 3E…44 | (空) | (空)`）：
                        # 其余三列按文档口径为 00（当前/总/无费率）
                        cells = list(cells)
                        cells[0], cells[2], cells[3] = "00", "00", "00"
                    else:
                        _d3, _d2, _d1 = _di_single(cells[0]), _di_single(cells[1]), _di_single(cells[2])
                        if _d3 and _d2 and _d1:
                            last_prefix = _d3 + _d2 + _d1
                    name_cell = cells[9] if len(cells) > 9 else ""
                    if "同上" in name_cell:
                        # 「(同上)」行优先复制基准条目的字段结构（记录类不能丢 fields），
                        # 基准缺失时才退回按名称的序号模板
                        expanded = expand_same_row(cells, base_by_field) or expand_row(cells)
                    else:
                        expanded = expand_row(cells)
                    if expanded is not None and gap is not None and last_single is not None:
                        # 省略行之后的终点行：把「起点 … 终点」之间缺失的 DI 按序号模板补齐
                        mid = expand_gap_middle(
                            gap,
                            str(last_single["d0"]),
                            str(last_single["name"]),
                            last_single["info"],  # type: ignore[arg-type]
                            cells,
                        )
                        if mid:
                            expanded = mid + expanded
                    if expanded is None:
                        g = detect_gap_row(cells)
                        if g is not None and last_single is not None \
                                and last_single.get("prefix") == g["prefix"]:
                            gap = g
                            continue
                        pending.append((pno, note))
                        continue
                    gap = None
                    # 「同上/同A相」续行常常只给名称、不给数据格式/长度列 ⇒ 字段结构
                    # 借用同前缀基准记录（否则这批 DI 只有名字、解析不出内容）
                    if (not lines(cells[4]) and not lines(cells[5])) or "同" in name_cell:
                        expanded = _borrow_record_fields(expanded, cells, base_by_field)
                    for di, info in expanded:
                        if di in rows_ok:
                            pending.append((pno, "重复 {}: {}".format(di, note)))
                            continue
                        item = dict(info)
                        item["page"] = pno
                        rows_ok[di] = item
                        # 基准登记：DI0=00/01 的行供「(同上)」展开（DI1 作为事件字段键）；
                        # 后者覆盖前者（01 才是记录本体，00 常是「总次数」计数项）
                        if di[6:8] in ("00", "01"):
                            base_by_field.setdefault((di[0:2], di[2:4]), {})[
                                di[4:6]
                            ] = (str(info.get("name") or ""), info)
                    if len(expanded) == 1:
                        di, info = expanded[0]
                        last_single = {
                            "prefix": di[:6],
                            "d0": di[6:8],
                            "name": str(info.get("name") or ""),
                            "info": info,
                        }
    OUT.write_text(render(rows_ok), encoding="utf-8")
    PENDING.parent.mkdir(parents=True, exist_ok=True)
    PENDING.write_text("\n".join("p{}\t{}".format(p, t) for p, t in pending), encoding="utf-8")
    print("写入 {}: 条目 {}；待核对 {} → {}".format(OUT.name, len(rows_ok), len(pending), PENDING.name))
    print("拒绝原因分布:", dict(sorted(REASON.items(), key=lambda kv: -kv[1])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
