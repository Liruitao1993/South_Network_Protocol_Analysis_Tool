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
                if lo > hi or hi - lo > 64:
                    return None
                values.extend("{:02X}".format(v) for v in range(lo, hi + 1))
                i += 3
                continue
            i += 1
            continue
        m = RANGE_RE.fullmatch(token)
        if m:
            lo, hi = int(m.group(1), 16), int(m.group(2), 16)
            if lo > hi or hi - lo > 64:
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
    return None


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


def main() -> int:
    rows_ok: Dict[str, Dict[str, object]] = {}
    pending: List[Tuple[int, str]] = []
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
                    expanded = expand_row(cells)
                    if expanded is None:
                        pending.append((pno, note))
                        continue
                    for di, info in expanded:
                        if di in rows_ok:
                            pending.append((pno, "重复 {}: {}".format(di, note)))
                            continue
                        item = dict(info)
                        item["page"] = pno
                        rows_ok[di] = item
    OUT.write_text(render(rows_ok), encoding="utf-8")
    PENDING.parent.mkdir(parents=True, exist_ok=True)
    PENDING.write_text("\n".join("p{}\t{}".format(p, t) for p, t in pending), encoding="utf-8")
    print("写入 {}: 条目 {}；待核对 {} → {}".format(OUT.name, len(rows_ok), len(pending), PENDING.name))
    print("拒绝原因分布:", dict(sorted(REASON.items(), key=lambda kv: -kv[1])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
