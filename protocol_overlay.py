# -*- coding: utf-8 -*-
"""协议自进化：声明式 overlay 规则（纯标准库，无 Qt）。

overlay 用于在不改核心解析器的前提下，补充：
- 未知字段的偏移/长度/字节序/类型/枚举/缩放（fields）
- 字典条目（dictionary：DI/OI/AFN/Fn/命令名等）
- 识别提示（detect）
- 验证样例（examples）
- 文档依据（source_docs / 字段 source）

存放位置：``app_paths.data_path("protocol_overlays")/<id>.json``。
状态：``candidate``（候选，不参与解析）/ ``active``（生效）/ ``deprecated``（停用）。
提升必须由 mcp_service 的 validate_overlay + promote_overlay 完成，本模块只负责
schema 校验、字段解码、合并与文件/历史管理。
"""

from __future__ import annotations

import copy
import math
import re
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from atomic_io import atomic_write_json, read_json

SCHEMA_VERSION = 1
STATUSES = ("candidate", "active", "deprecated")
APPLY_MODES = ("append", "replace")
DTYPES = {
    "uint", "int", "hex", "bytes", "ascii", "bcd", "bool", "bitfield",
}
_MAX_FIELDS = 512
_MAX_DICTIONARY = 4096
_MAX_BACKUPS = 10
_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")

# ── 协议 / id 辅助 ───────────────────────────────────────────

def normalize_protocol(value: Any) -> Optional[int]:
    """协议索引/名称/别名 → 0..N-1；非法返回 None。"""
    try:
        import protocol_registry
    except Exception:
        return None
    if isinstance(value, bool) or value is None or value == "":
        return None
    if isinstance(value, int):
        idx = int(value)
    else:
        text = str(value).strip()
        if text.isdigit():
            idx = int(text)
        else:
            idx = protocol_registry.name_to_index(text)
    if idx is None:
        return None
    try:
        if 0 <= idx < protocol_registry.protocol_count():
            return idx
    except Exception:
        pass
    return None


def sanitize_id(value: Any, protocol: int = 0, name: str = "") -> str:
    raw = str(value or "").strip()
    if not raw:
        base = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name or "overlay")).strip("._-")[:40] or "overlay"
        raw = f"p{int(protocol)}_{base}_{int(time.time() * 1000) % 1000000:06d}"
    raw = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw).strip("._-")
    if not raw:
        raw = f"p{int(protocol)}_overlay_{int(time.time() * 1000) % 1000000:06d}"
    return raw[:80]


def overlay_dir(base_dir: Optional[Any] = None) -> Path:
    if base_dir is not None:
        return Path(base_dir)
    import app_paths
    return Path(app_paths.data_path("protocol_overlays"))


def _valid_id(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if not text or not _ID_RE.match(text):
        return None
    return text


# ── schema 校验 / 归一化 ─────────────────────────────────────

def validate_match_spec(spec: Any, label: str = "match") -> List[str]:
    """校验 match 规则对象，返回错误列表。"""
    errors: List[str] = []
    _check_match_spec(spec, label, errors)
    return errors


def _check_match_spec(spec: Any, label: str, errors: List[str]) -> None:
    if spec is None or spec == {}:
        return
    if not isinstance(spec, dict):
        errors.append(f"{label} 必须是对象")
        return
    for key in ("prefix", "contains", "equals"):
        if key in spec and spec[key] not in (None, ""):
            try:
                _hex_bytes(spec[key])
            except ValueError as exc:
                errors.append(f"{label}.{key} 不是合法 hex：{exc}")
    if "regex" in spec and spec["regex"] not in (None, ""):
        try:
            re.compile(str(spec["regex"]))
        except re.error as exc:
            errors.append(f"{label}.regex 编译失败：{exc}")
    for key in ("min_len", "max_len", "offset"):
        if key in spec and spec[key] not in (None, ""):
            try:
                int(spec[key])
            except (TypeError, ValueError):
                errors.append(f"{label}.{key} 必须是整数")


def _hex_bytes(value: Any) -> bytes:
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    text = str(value or "")
    text = re.sub(r"0[xX]", "", text)
    clean = re.sub(r"[^0-9A-Fa-f]", "", text).upper()
    if len(clean) % 2:
        raise ValueError("十六进制字符数为奇数")
    if not clean:
        raise ValueError("为空")
    return bytes.fromhex(clean)


def validate_schema(overlay: Any) -> List[str]:
    """校验 overlay schema，返回错误列表（空列表 = 通过）。"""
    errors: List[str] = []
    if not isinstance(overlay, dict):
        return ["overlay 必须是 JSON 对象"]
    proto = normalize_protocol(overlay.get("protocol"))
    if proto is None:
        errors.append("protocol 缺失或非法（应为协议索引/名称/别名）")
    else:
        overlay["protocol"] = proto
    name = str(overlay.get("name") or "").strip()
    if not name:
        errors.append("name 不能为空")
    status = str(overlay.get("status") or "candidate")
    if status not in STATUSES:
        errors.append(f"status 必须是 {STATUSES}")
    if overlay.get("id") is not None:
        if _valid_id(overlay.get("id")) is None:
            errors.append("id 只能包含字母/数字/._-，长度 1~80")
    apply_mode = str(overlay.get("apply_mode") or "append")
    if apply_mode not in APPLY_MODES:
        errors.append(f"apply_mode 必须是 {APPLY_MODES}")
    _check_match_spec(overlay.get("match"), "match", errors)
    detect = overlay.get("detect")
    if detect is not None:
        if isinstance(detect, list):
            for i, item in enumerate(detect):
                _check_match_spec(item, f"detect[{i}]", errors)
        else:
            _check_match_spec(detect, "detect", errors)

    fields = overlay.get("fields", [])
    if not isinstance(fields, list):
        errors.append("fields 必须是数组")
        fields = []
    if len(fields) > _MAX_FIELDS:
        errors.append(f"fields 条目过多（最多 {_MAX_FIELDS}）")
    for i, f in enumerate(fields):
        label = f"fields[{i}]"
        if not isinstance(f, dict):
            errors.append(f"{label} 必须是对象")
            continue
        if not str(f.get("name") or "").strip():
            errors.append(f"{label}.name 不能为空")
        try:
            offset = int(f.get("offset"))
            length = int(f.get("length", 1))
        except (TypeError, ValueError):
            errors.append(f"{label} 的 offset/length 必须是整数")
            continue
        if offset < 0:
            errors.append(f"{label}.offset 不能为负")
        if length < 1 or length > 4096:
            errors.append(f"{label}.length 必须在 1~4096")
        dtype = str(f.get("dtype") or "hex").lower()
        if dtype not in DTYPES:
            errors.append(f"{label}.dtype 不支持：{dtype}（可用 {sorted(DTYPES)}）")
        endian = str(f.get("endian") or "big").lower()
        if endian not in ("big", "little"):
            errors.append(f"{label}.endian 必须是 big/little")
        if f.get("bit_offset") is not None or f.get("bit_length") is not None:
            try:
                bo = int(f.get("bit_offset", 0))
                bl = int(f.get("bit_length", 1))
            except (TypeError, ValueError):
                errors.append(f"{label}.bit_offset/bit_length 必须是整数")
            else:
                if bo < 0 or bl < 1 or bl > 64:
                    errors.append(f"{label} 的 bit_offset/bit_length 越界")
        if "scale" in f and f["scale"] not in (None, ""):
            try:
                float(f["scale"])
            except (TypeError, ValueError):
                errors.append(f"{label}.scale 必须是数字")
        if "enum" in f and f["enum"] is not None and not isinstance(f["enum"], dict):
            errors.append(f"{label}.enum 必须是对象")

    dictionary = overlay.get("dictionary", [])
    if not isinstance(dictionary, list):
        errors.append("dictionary 必须是数组")
        dictionary = []
    if len(dictionary) > _MAX_DICTIONARY:
        errors.append(f"dictionary 条目过多（最多 {_MAX_DICTIONARY}）")
    for i, item in enumerate(dictionary):
        label = f"dictionary[{i}]"
        if not isinstance(item, dict):
            errors.append(f"{label} 必须是对象")
            continue
        if not str(item.get("code") or "").strip():
            errors.append(f"{label}.code 不能为空")
        if not str(item.get("name") or "").strip():
            errors.append(f"{label}.name 不能为空")

    examples = overlay.get("examples", [])
    if not isinstance(examples, list):
        errors.append("examples 必须是数组")
    else:
        for i, ex in enumerate(examples):
            if not isinstance(ex, dict):
                errors.append(f"examples[{i}] 必须是对象")
                continue
            if not str(ex.get("frame_hex") or "").strip():
                errors.append(f"examples[{i}].frame_hex 不能为空")
            if ex.get("expect_rows") is not None and not isinstance(ex.get("expect_rows"), list):
                errors.append(f"examples[{i}].expect_rows 必须是数组")
    confidence = overlay.get("confidence")
    if confidence not in (None, ""):
        try:
            c = float(confidence)
            if not (0.0 <= c <= 1.0):
                errors.append("confidence 必须在 0~1")
        except (TypeError, ValueError):
            errors.append("confidence 必须是数字")
    return errors


def normalize_overlay(overlay: Dict[str, Any], *,
                      status: Optional[str] = None,
                      overlay_id: Optional[str] = None) -> Dict[str, Any]:
    out = copy.deepcopy(overlay)
    out["schema_version"] = SCHEMA_VERSION
    proto = normalize_protocol(out.get("protocol"))
    if proto is None:
        raise ValueError("protocol 缺失或非法")
    out["protocol"] = proto
    out["status"] = str(status or out.get("status") or "candidate")
    out["id"] = _valid_id(overlay_id) or _valid_id(out.get("id")) or sanitize_id(
        None, proto, out.get("name") or ""
    )
    out["name"] = str(out.get("name") or "").strip()
    out["description"] = str(out.get("description") or "").strip()
    out["apply_mode"] = str(out.get("apply_mode") or "append")
    out["fields"] = list(out.get("fields") or [])
    out["dictionary"] = list(out.get("dictionary") or [])
    out["examples"] = list(out.get("examples") or [])
    out["source_docs"] = list(out.get("source_docs") or [])
    if "confidence" in out and out["confidence"] not in (None, ""):
        out["confidence"] = float(out["confidence"])
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    out.setdefault("created_at", now)
    out["updated_at"] = now
    for f in out["fields"]:
        if not isinstance(f, dict):
            continue
        f.setdefault("dtype", "hex")
        f.setdefault("endian", "big")
        f.setdefault("length", 1)
        f.setdefault("description", "")
        f["name"] = str(f.get("name") or "").strip()
        if not f.get("source"):
            f["source"] = ""
    return out


# ── 匹配条件 ─────────────────────────────────────────────────

def match_frame(spec: Any, data: bytes) -> bool:
    """按 match 规则判断帧是否适用（空规则 = 全部适用）。"""
    if not spec or not isinstance(spec, dict):
        return True
    if not data:
        return False
    try:
        if spec.get("min_len") not in (None, ""):
            if len(data) < int(spec["min_len"]):
                return False
        if spec.get("max_len") not in (None, ""):
            if len(data) > int(spec["max_len"]):
                return False
        if spec.get("prefix") not in (None, ""):
            if not data.startswith(_hex_bytes(spec["prefix"])):
                return False
        if spec.get("contains") not in (None, ""):
            if _hex_bytes(spec["contains"]) not in data:
                return False
        if spec.get("offset") not in (None, "") and spec.get("equals") not in (None, ""):
            off = int(spec["offset"])
            if off < 0 or data[off:off + len(_hex_bytes(spec["equals"]))] != _hex_bytes(spec["equals"]):
                return False
        if spec.get("regex") not in (None, ""):
            if not re.search(str(spec["regex"]), data.hex().upper()):
                return False
    except Exception:
        return False
    return True


# ── 字段解码 ─────────────────────────────────────────────────

def _source_note(source: Any, source_docs: Sequence[Any] = ()) -> str:
    text = ""
    if isinstance(source, dict):
        doc = str(source.get("doc") or "").strip()
        heading = str(source.get("heading") or "").strip()
        line = source.get("line")
        parts = [p for p in (doc, heading, f"L{line}" if line else "") if p]
        text = " / ".join(parts)
    elif isinstance(source, str):
        text = source.strip()
    if not text and source_docs:
        text = str(source_docs[0] or "").strip()
    if not text:
        return ""
    if len(text) > 120:
        text = "…" + text[-117:]
    return f"（依据：{text}）"


def _format_number(value: Any) -> str:
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, float):
        if math.isfinite(value) and abs(value - int(value)) < 1e-12:
            return str(int(value))
        return f"{value:g}"
    return str(value)


def decode_field(data: bytes, field: Dict[str, Any],
                 source_docs: Sequence[Any] = ()) -> Dict[str, Any]:
    """解码单个字段，返回统一行 dict；失败抛 ValueError。"""
    offset = int(field.get("offset", 0))
    length = int(field.get("length", 1))
    if offset < 0 or length < 1 or offset + length > len(data):
        raise ValueError(f"字段 {field.get('name')} 范围越界（offset={offset}, length={length}, frame={len(data)}）")
    raw = bytes(data[offset:offset + length])
    raw_hex = " ".join(f"{b:02X}" for b in raw)
    dtype = str(field.get("dtype") or "hex").lower()
    endian = str(field.get("endian") or "big").lower()
    byteorder = "little" if endian == "little" else "big"

    value: Any
    note_extra = ""
    if dtype in ("uint", "int", "bitfield"):
        if dtype == "int":
            value = int.from_bytes(raw, byteorder, signed=True)
        else:
            value = int.from_bytes(raw, byteorder, signed=False)
        if field.get("bit_offset") is not None or field.get("bit_length") is not None:
            bo = int(field.get("bit_offset", 0))
            bl = int(field.get("bit_length", 1))
            value = (int(value) >> bo) & ((1 << bl) - 1)
            note_extra = f"bit[{bo}:{bo + bl - 1}]"
        if field.get("scale") not in (None, ""):
            scale = float(field["scale"])
            value = int(value) * scale if scale.is_integer() else float(value) * scale
    elif dtype in ("hex", "bytes"):
        value = raw_hex
    elif dtype == "ascii":
        value = raw.decode("ascii", errors="replace").strip("\x00").strip()
    elif dtype == "bcd":
        raw_for_bcd = raw[::-1] if field.get("reverse") else raw
        digits = []
        for b in raw_for_bcd:
            hi, lo = (b >> 4) & 0x0F, b & 0x0F
            if hi > 9 or lo > 9:
                raise ValueError(f"BCD 字节非法：0x{b:02X}")
            digits.append(str(hi))
            digits.append(str(lo))
        value = "".join(digits)
    elif dtype == "bool":
        value = bool(int.from_bytes(raw, byteorder, signed=False) != 0)
    else:
        raise ValueError(f"不支持的 dtype：{dtype}")

    enum_map = field.get("enum")
    if isinstance(enum_map, dict) and enum_map:
        candidates = [
            str(value),
            _format_number(value),
            f"0x{int(value):X}" if isinstance(value, int) else "",
            raw_hex,
            raw_hex.replace(" ", ""),
        ]
        for key in candidates:
            if key and key in enum_map:
                value = enum_map[key]
                break
            for ek, ev in enum_map.items():
                if str(ek).upper() == str(key).upper():
                    value = ev
                    break
            else:
                continue
            break

    unit = str(field.get("unit") or "").strip()
    parsed = _format_number(value) if not isinstance(value, str) else value
    if unit:
        parsed = f"{parsed} {unit}"
    desc = str(field.get("description") or "").strip()
    if note_extra:
        desc = f"{desc}（{note_extra}）" if desc else note_extra
    src_note = _source_note(field.get("source"), source_docs)
    if src_note:
        desc = f"{desc}{src_note}" if desc else src_note.strip("（）")
    return {
        "字段": str(field.get("name") or "").strip(),
        "原始值": raw_hex,
        "解析值": parsed,
        "说明": desc,
        "起始偏移": offset,
        "结束偏移": offset + length - 1,
        "子字段": False,
    }


def row_tuple(row: Any) -> Tuple[Any, ...]:
    """把 dict/序列统一成项目行 tuple（7 元）。"""
    if isinstance(row, dict):
        return (
            row.get("字段", row.get("name", "")),
            row.get("原始值", row.get("raw", "")),
            row.get("解析值", row.get("value", "")),
            row.get("说明", row.get("desc", row.get("description", ""))),
            row.get("起始偏移", row.get("start")),
            row.get("结束偏移", row.get("end")),
            bool(row.get("子字段", row.get("child", False))),
        )
    if isinstance(row, (tuple, list)):
        item = list(row) + [None] * max(0, 7 - len(row))
        return tuple(item[:7])
    return (str(row), "", "", "", None, None, False)


def _row_interval(row: Any) -> Optional[Tuple[int, int]]:
    item = row_tuple(row)
    if len(item) >= 6 and isinstance(item[4], int) and isinstance(item[5], int):
        a, b = int(item[4]), int(item[5])
        if a >= 0 and b >= a:
            return a, b
    return None


def merge_rows(rows: Iterable[Any], new_rows: Iterable[Any], *,
               replace: bool = False,
               allow_overlap: bool = False) -> Tuple[List[Tuple[Any, ...]], Dict[str, Any]]:
    """合并解析行：默认只追加不重叠字段；replace=True 替换重叠字段；allow_overlap 允许脚本补充同偏移字段。"""
    base: List[Tuple[Any, ...]] = []
    covered: List[Tuple[int, int]] = []
    names = set()
    for r in rows or []:
        t = row_tuple(r)
        base.append(t)
        iv = _row_interval(t)
        if iv:
            covered.append(iv)
        nm = str(t[0] or "").strip()
        if nm:
            names.add(nm)

    incoming = [row_tuple(r) for r in new_rows or []]
    incoming_iv = [(t, _row_interval(t)) for t in incoming]

    added = 0
    replaced = 0
    skipped: List[str] = []
    final = list(base)

    if replace:
        new_intervals = [iv for _, iv in incoming_iv if iv]
        if new_intervals:
            kept = []
            for t in final:
                iv = _row_interval(t)
                if iv and any(not (iv[1] < n[0] or n[1] < iv[0]) for n in new_intervals):
                    replaced += 1
                    continue
                kept.append(t)
            final = kept
        for t, iv in incoming_iv:
            final.append(t)
            if iv:
                covered.append(iv)
            if t[0]:
                names.add(str(t[0]))
            added += 1
        return final, {"rows_added": added, "rows_replaced": replaced, "rows_skipped": skipped}

    for t, iv in incoming_iv:
        name = str(t[0] or "").strip()
        if name and name in names:
            skipped.append(f"{name}（同名字段已存在）")
            continue
        if iv and not allow_overlap and any(not (iv[1] < c[0] or c[1] < iv[0]) for c in covered):
            skipped.append(f"{name or '字段'}（与已有字段偏移重叠）")
            continue
        final.append(t)
        if iv:
            covered.append(iv)
        if name:
            names.add(name)
        added += 1
    return final, {"rows_added": added, "rows_replaced": replaced, "rows_skipped": skipped}


# ── 文件 / 历史管理 ──────────────────────────────────────────

def _backup_dir(base_dir: Path) -> Path:
    return base_dir / "backups"


def _backup_current(path: Path, asset_id: str, base_dir: Path) -> None:
    if not path.is_file():
        return
    bdir = _backup_dir(base_dir)
    bdir.mkdir(parents=True, exist_ok=True)
    stamp = f"{time.strftime('%Y%m%d_%H%M%S')}_{int(time.time() * 1000) % 1000:03d}"
    dest = bdir / f"{asset_id}.{stamp}.json"
    try:
        dest.write_bytes(path.read_bytes())
    except OSError:
        return
    files = sorted(bdir.glob(f"{asset_id}.*.json"))
    for old in files[:-_MAX_BACKUPS]:
        try:
            old.unlink()
        except OSError:
            pass


def _load_file(path: Path) -> Optional[Dict[str, Any]]:
    data = read_json(path, default=None)
    return data if isinstance(data, dict) else None


def list_overlays(protocol: Optional[int] = None, status: Optional[str] = None,
                  base_dir: Optional[Any] = None,
                  include_payload: bool = False) -> List[Dict[str, Any]]:
    base = overlay_dir(base_dir)
    if not base.is_dir():
        return []
    proto = normalize_protocol(protocol) if protocol is not None else None
    out: List[Dict[str, Any]] = []
    for path in sorted(base.glob("*.json"), key=lambda p: p.name.lower()):
        data = _load_file(path)
        if not data:
            continue
        p = normalize_protocol(data.get("protocol"))
        if p is None:
            continue
        if proto is not None and p != proto:
            continue
        st = str(data.get("status") or "candidate")
        if status is not None and st != status:
            continue
        item = {
            "id": str(data.get("id") or path.stem),
            "protocol": p,
            "name": str(data.get("name") or ""),
            "status": st,
            "description": str(data.get("description") or ""),
            "apply_mode": str(data.get("apply_mode") or "append"),
            "field_count": len(data.get("fields") or []),
            "dictionary_count": len(data.get("dictionary") or []),
            "example_count": len(data.get("examples") or []),
            "confidence": data.get("confidence"),
            "source_docs": data.get("source_docs") or [],
            "created_at": data.get("created_at", ""),
            "updated_at": data.get("updated_at", ""),
            "path": str(path),
        }
        if include_payload:
            item["overlay"] = data
        out.append(item)
    return out


def get_overlay(overlay_id: str, base_dir: Optional[Any] = None) -> Optional[Dict[str, Any]]:
    aid = _valid_id(overlay_id)
    if aid is None:
        return None
    base = overlay_dir(base_dir)
    path = base / f"{aid}.json"
    if not path.is_file():
        return None
    return _load_file(path)


def save_overlay(overlay: Dict[str, Any], *, status: Optional[str] = None,
                 overlay_id: Optional[str] = None,
                 base_dir: Optional[Any] = None) -> Dict[str, Any]:
    normalized = normalize_overlay(overlay, status=status, overlay_id=overlay_id)
    errors = validate_schema(normalized)
    if errors:
        raise ValueError("overlay 校验失败：" + "；".join(errors[:10]))
    base = overlay_dir(base_dir)
    base.mkdir(parents=True, exist_ok=True)
    aid = normalized["id"]
    path = base / f"{aid}.json"
    _backup_current(path, aid, base)
    atomic_write_json(path, normalized, indent=2, ensure_ascii=False)
    return normalized


def set_overlay_status(overlay_id: str, status: str,
                       base_dir: Optional[Any] = None) -> Dict[str, Any]:
    if status not in STATUSES:
        raise ValueError(f"status 必须是 {STATUSES}")
    current = get_overlay(overlay_id, base_dir=base_dir)
    if current is None:
        raise ValueError(f"overlay 不存在：{overlay_id}")
    return save_overlay(current, status=status, overlay_id=overlay_id, base_dir=base_dir)


def _history_files(asset_id: str, base: Path) -> List[Path]:
    bdir = _backup_dir(base)
    if not bdir.is_dir():
        return []
    return sorted(bdir.glob(f"{asset_id}.*.json"), key=lambda p: p.name)


def rollback_overlay(overlay_id: str, base_dir: Optional[Any] = None) -> Dict[str, Any]:
    aid = _valid_id(overlay_id)
    if aid is None:
        raise ValueError("非法 overlay id")
    base = overlay_dir(base_dir)
    history = _history_files(aid, base)
    if not history:
        raise ValueError(f"overlay 没有可回滚的历史版本：{aid}")
    latest = history[-1]
    restored = _load_file(latest)
    if not restored:
        raise ValueError(f"历史版本损坏：{latest.name}")
    current_path = base / f"{aid}.json"
    _backup_current(current_path, aid, base)
    norm = normalize_overlay(restored, overlay_id=aid)
    errors = validate_schema(norm)
    if errors:
        raise ValueError("历史版本 schema 校验失败：" + "；".join(errors[:10]))
    atomic_write_json(current_path, norm, indent=2, ensure_ascii=False)
    return norm


# ── 运行时应用 ───────────────────────────────────────────────

def apply_overlay_payload(protocol_index: int, data: bytes, rows: Iterable[Any],
                          overlay: Dict[str, Any]) -> Tuple[List[Tuple[Any, ...]], Dict[str, Any]]:
    """应用单个 overlay payload（不检查 status，供验证候选使用）。"""
    base_rows = [row_tuple(r) for r in rows or []]
    ov = overlay if isinstance(overlay, dict) else {}
    info: Dict[str, Any] = {
        "id": ov.get("id") or "",
        "name": ov.get("name", ""),
        "apply_mode": ov.get("apply_mode", "append"),
        "matched": bool(match_frame(ov.get("match"), data)),
        "rows_added": 0,
        "rows_replaced": 0,
        "rows_skipped": [],
        "errors": [],
    }
    if not info["matched"]:
        return base_rows, info
    new_rows: List[Tuple[Any, ...]] = []
    for field in ov.get("fields") or []:
        try:
            new_rows.append(row_tuple(decode_field(data, field, ov.get("source_docs") or [])))
        except Exception as exc:  # noqa: BLE001
            info["errors"].append(f"{field.get('name')}: {exc}")
    if not new_rows:
        return base_rows, info
    merged, stats = merge_rows(
        base_rows, new_rows, replace=(str(ov.get("apply_mode") or "append") == "replace")
    )
    info.update(stats)
    return merged, info


def apply_overlays(protocol_index: int, data: bytes, rows: Iterable[Any],
                   parse_level: Optional[str] = None,
                   base_dir: Optional[Any] = None) -> Tuple[List[Tuple[Any, ...]], List[Dict[str, Any]]]:
    """把 active overlay 应用到已有解析行；返回 (new_rows, applied_info)。"""
    base_rows = [row_tuple(r) for r in rows or []]
    infos: List[Dict[str, Any]] = []
    overlays = list_overlays(protocol=protocol_index, status="active", base_dir=base_dir, include_payload=True)
    for item in overlays:
        ov = item.get("overlay") or {}
        merged, info = apply_overlay_payload(protocol_index, data, base_rows, ov)
        if not info.get("matched"):
            continue
        base_rows = merged
        if info.get("rows_added") or info.get("errors"):
            infos.append(info)
    return base_rows, infos


def apply_dictionary_overlay(protocol_index: int, keyword: str = "",
                             limit: int = 50,
                             base_dir: Optional[Any] = None) -> List[Dict[str, Any]]:
    """从 active overlay 的 dictionary 中按关键字匹配条目。"""
    kw = str(keyword or "").strip().lower()
    limit_n = max(1, int(limit or 50))
    out: List[Dict[str, Any]] = []
    overlays = list_overlays(protocol=protocol_index, status="active", base_dir=base_dir, include_payload=True)
    for item in overlays:
        ov = item.get("overlay") or {}
        for entry in ov.get("dictionary") or []:
            if not isinstance(entry, dict):
                continue
            code = str(entry.get("code") or "").strip()
            name = str(entry.get("name") or "").strip()
            desc = str(entry.get("description") or "").strip()
            if kw and kw not in code.lower() and kw not in name.lower() and kw not in desc.lower():
                continue
            out.append({
                "code": code,
                "name": name,
                "kind": str(entry.get("kind") or "overlay"),
                "unit": str(entry.get("unit") or ""),
                "desc": desc,
                "source": entry.get("source") or "",
                "overlay_id": ov.get("id") or item.get("id"),
            })
            if len(out) >= limit_n:
                return out
    return out


def detect_from_overlays(data: bytes, base_dir: Optional[Any] = None) -> Tuple[Optional[int], str]:
    """按 active overlay 的 detect 规则识别协议；无命中返回 (None, '')。"""
    if not data:
        return None, ""
    base = overlay_dir(base_dir)
    if not base.is_dir():
        return None, ""
    for path in sorted(base.glob("*.json"), key=lambda p: p.name.lower()):
        ov = _load_file(path)
        if not ov or str(ov.get("status") or "") != "active":
            continue
        proto = normalize_protocol(ov.get("protocol"))
        if proto is None:
            continue
        detect = ov.get("detect")
        specs = detect if isinstance(detect, list) else ([detect] if detect else [])
        for spec in specs:
            if match_frame(spec, data):
                return proto, f"overlay {ov.get('id') or path.stem} 识别提示命中"
    return None, ""


__all__ = [
    "SCHEMA_VERSION",
    "STATUSES",
    "APPLY_MODES",
    "DTYPES",
    "normalize_protocol",
    "sanitize_id",
    "overlay_dir",
    "validate_schema",
    "validate_match_spec",
    "normalize_overlay",
    "match_frame",
    "decode_field",
    "row_tuple",
    "merge_rows",
    "list_overlays",
    "get_overlay",
    "save_overlay",
    "set_overlay_status",
    "rollback_overlay",
    "apply_overlay_payload",
    "apply_overlays",
    "apply_dictionary_overlay",
    "detect_from_overlays",
]
