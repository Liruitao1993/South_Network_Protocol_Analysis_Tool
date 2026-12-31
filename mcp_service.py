# -*- coding: utf-8 -*-
"""南网解析工具 - MCP 服务核心层（纯逻辑，无 Qt 依赖）。

把项目里既有的解析器 / 校验器 / 组帧器 / 帧提取 / 地址替换 / 字典查询
统一封装成 JSON 友好的函数，供 ``mcp_server.py``（MCP 协议）与命令行调用。

设计原则：
- **不重复实现协议逻辑**：全部委托给既有单一来源
  （``protocol_registry`` / ``parser_registry`` / ``batch_core`` /
  ``send_frame_lib`` / ``dlt645_frame_gen`` / ``gdw_send_frame_lib`` /
  ``dl_t698_45_frame_gen`` / ``csg_new_gen_frame_gen`` /
  ``csg_link_frame_gen`` / ``modular_iface_frame_gen`` / ``yw645_frame_gen`` /
  ``csg_uplink_frame_gen`` / ``frame_addr_fix`` / ``nested_frame_detect``）。
- 每次解析/组帧都新建解析器实例（解析器带帧级可变状态，避免跨帧污染）。
- 所有函数返回可 JSON 序列化的 dict，失败用 ``{"ok": False, "error": ...}``，
  不抛异常给调用方。
"""

from __future__ import annotations

import copy
import html
import json
import os
import re
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import protocol_registry
import protocol_docs_index
import protocol_overlay
import protocol_plugin
from parser_registry import get_parser_class

# 延迟导入较重的纯逻辑模块（batch_core / 各生成器）
# 说明：为让测试与调用方好替换，这里只在函数内部 import。

MAX_ROWS_DEFAULT = 1000
PARSE_CACHE_MAX = 64


# ══════════════════════════════════════════════════════════════════════
# 基础工具
# ══════════════════════════════════════════════════════════════════════

_PROTO_INDEX_MAX = protocol_registry.protocol_count() - 1


def resolve_protocol(protocol: Any) -> int:
    """协议索引 / 名称 / 别名 → 协议索引（0~15）。"""
    if isinstance(protocol, bool):
        raise ValueError(f"非法协议：{protocol!r}")
    if isinstance(protocol, (int,)):
        idx = int(protocol)
    else:
        text = str(protocol if protocol is not None else "").strip()
        if not text:
            raise ValueError("协议不能为空（可用协议索引 0~15 或协议名，如 '南网'、'698'、'645'）")
        # 别名优先（"645" 是协议别名而不是索引 645）；纯数字按索引解释
        idx = protocol_registry.name_to_index(text)
        if idx is None:
            raise ValueError(
                f"无法识别协议：{protocol!r}（可用协议索引 0~{_PROTO_INDEX_MAX} 或协议名/别名）"
            )
    if not (0 <= idx <= _PROTO_INDEX_MAX):
        raise ValueError(f"协议索引越界：{idx}（有效范围 0~{_PROTO_INDEX_MAX}）")
    return idx


def _proto_meta(index: int) -> Dict[str, Any]:
    spec = protocol_registry.get_protocol(index)
    return {
        "index": spec.index,
        "name": spec.short_name,
        "display_name": spec.name,
        "parser_key": spec.parser_key,
    }


def _json_safe(value: Any, depth: int = 0) -> Any:
    """把解析结果转成 JSON 可序列化对象（bytes → hex，非字符串 key → str）。"""
    if depth > 20:
        return str(value)
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex(" ").upper()
    if isinstance(value, dict):
        return {str(k): _json_safe(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_safe(v, depth + 1) for v in value]
    return str(value)


_STRICT_HEX_RE = re.compile(r"^[0-9A-Fa-f\s,;:_\-]+$")
_HEX_RUN_RE = re.compile(
    r"(?:[0-9A-Fa-f]{2}(?:[ \t,;\-_]+[0-9A-Fa-f]{2})*)+|[0-9A-Fa-f]{4,}"
)


def _strip_hex_noise(text: str) -> str:
    """去掉 0x 前缀与分隔符，返回纯大写 hex 串（不校验偶数长度）。"""
    s = re.sub(r"0[xX]", "", str(text or ""))
    return re.sub(r"[^0-9A-Fa-f]", "", s).upper()


def parse_hex_text(text: Any) -> Tuple[bytes, str]:
    """十六进制文本 / bytes → (bytes, 纯大写 hex)。

    支持：``"68 0E 00 ... 16"``、``"680E...16"``、``"0x68, 0x0E"``、
    以及日志行里夹带时间戳前缀的报文（取最长的一段连续 hex）。
    失败抛 ``ValueError``。
    """
    if isinstance(text, (bytes, bytearray)):
        data = bytes(text)
        return data, data.hex().upper()
    raw = str(text if text is not None else "").strip()
    if not raw:
        raise ValueError("报文内容为空")

    # 1) 严格：整串就是 hex + 常见分隔符（此时不再进宽松分支，长度/为空错误直接报）
    no_prefix = re.sub(r"0[xX]", "", raw)
    if _STRICT_HEX_RE.match(no_prefix):
        clean = _strip_hex_noise(no_prefix)
        if not clean:
            raise ValueError("未找到有效的十六进制报文内容")
        if len(clean) % 2 != 0:
            raise ValueError(f"十六进制字符数为奇数（{len(clean)}），无法组成完整字节")
        return bytes.fromhex(clean), clean

    # 2) 宽松：从日志/文本里挑最长的一段 hex
    candidates = []
    for m in _HEX_RUN_RE.finditer(raw):
        clean = _strip_hex_noise(m.group(0))
        if clean and len(clean) % 2 == 0:
            candidates.append((len(clean), m.start(), clean))
    if candidates:
        candidates.sort(key=lambda x: (-x[0], x[1]))
        clean = candidates[0][2]
        return bytes.fromhex(clean), clean

    clean = _strip_hex_noise(raw)
    if not clean:
        raise ValueError("未找到有效的十六进制报文内容")
    if len(clean) % 2 != 0:
        raise ValueError(f"十六进制字符数为奇数（{len(clean)}），无法组成完整字节")
    return bytes.fromhex(clean), clean


def _as_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    try:
        return int(text, 0)
    except ValueError:
        try:
            return int(text, 16)
        except ValueError as exc:
            raise ValueError(f"无法解析为整数：{value!r}") from exc


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in ("1", "true", "yes", "y", "on", "是", "开")


def _coerce_bytes(value: Any) -> bytes:
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if value is None or value == "":
        return b""
    return parse_hex_text(value)[0]


def _hex_spaced(data: bytes) -> str:
    return " ".join(f"{b:02X}" for b in data)


# ══════════════════════════════════════════════════════════════════════
# 协议能力清单
# ══════════════════════════════════════════════════════════════════════

#: 各协议解析级别（与 GUI 下拉一致；None 表示协议无「解析级别」概念）
_PARSE_LEVELS: Dict[int, Tuple[str, ...]] = {
    8: ("auto", "frame", "apdu", "data"),
    9: ("auto", "fc_pb", "fc_efc", "fc_only", "app", "mac_only", "pb_only", "mac_concat"),
    10: ("auto", "fc_only", "fc_pb", "fc_mac", "mac_only", "pb_only", "app"),
    11: ("auto", "fc_only", "fc_pb", "fc_mac", "mac_only", "pb_only", "app"),
}

#: 支持组帧的协议（frame_gen_mode 或额外实现）；与 GUI 组帧页 + Modbus 对齐
_FRAME_GEN_CAPABLE = {0: "south", 6: "dlt645", 7: "gdw", 8: "dlt698", 9: "csg",
                      12: "modular", 13: "yw645", 14: "csg_uplink", 15: "modbus"}


def list_protocols() -> Dict[str, Any]:
    """列出全部协议及能力（索引、名称、别名、解析级别、是否支持组帧/校验）。"""
    items = []
    for spec in protocol_registry.all_protocols():
        items.append({
            "index": spec.index,
            "name": spec.short_name,
            "display_name": spec.name,
            "aliases": list(spec.aliases),
            "placeholder_example": spec.placeholder,
            "can_parse": True,
            "can_validate": bool(spec.validator_class),
            "can_generate_frame": spec.index in _FRAME_GEN_CAPABLE,
            "frame_gen_mode": _FRAME_GEN_CAPABLE.get(spec.index),
            "parse_levels": list(_PARSE_LEVELS.get(spec.index, ())),
        })
    return {"ok": True, "protocol_count": len(items), "protocols": items}


# ══════════════════════════════════════════════════════════════════════
# 协议自动识别
# ══════════════════════════════════════════════════════════════════════


def _heuristic_detect(data: bytes) -> Tuple[Optional[int], str]:
    """内层识别失败后的补充启发式（HDLC / Modbus / 新一代 FC 起始特征）。"""
    if not data:
        return None, ""
    if data[0] == 0x7E:
        return 2, "HDLC/DLMS：7EH 定界"
    # Modbus RTU：CRC16 自证
    try:
        import modbus_core

        if len(data) >= 4 and modbus_core.crc16(data[:-2]) == int.from_bytes(data[-2:], "little"):
            return 15, "Modbus RTU：CRC16 校验通过"
        # Modbus TCP：MBAP 长度域自证
        if len(data) >= 9 and data[2:4] == b"\x00\x00":
            mbap_len = int.from_bytes(data[4:6], "big")
            if mbap_len == len(data) - 6:
                return 15, "Modbus TCP：MBAP 长度域自证"
    except Exception:
        pass
    # 新一代载波 FC 起始特征（bit3=1 接入指示，低 4 位为定界符类型 0~3）
    if len(data) >= 16 and (data[0] & 0x08) and (data[0] & 0x0F) in (8, 9, 10, 11):
        return 9, "新一代载波 FC 起始特征（低4位∈0x8~0xB）"
    return None, ""


def detect_protocol(text: Any, default_protocol: int = 0) -> Dict[str, Any]:
    """根据报文特征识别协议索引（不保证 100% 准确；返回 reason 说明依据）。"""
    try:
        data, clean = parse_hex_text(text)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "protocol": None, "reason": ""}

    from nested_frame_detect import detect_frame_protocol

    try:
        default_idx = resolve_protocol(default_protocol)
    except ValueError:
        default_idx = 0
    idx, reason = detect_frame_protocol(data, default_index=default_idx)
    if idx is None:
        try:
            o_idx, o_reason = protocol_overlay.detect_from_overlays(data)
        except Exception:
            o_idx, o_reason = None, ""
        if o_idx is not None:
            idx, reason = o_idx, o_reason
    if idx is None:
        h_idx, h_reason = _heuristic_detect(data)
        if h_idx is not None:
            idx, reason = h_idx, h_reason

    out: Dict[str, Any] = {
        "ok": idx is not None,
        "protocol": idx,
        "frame_hex": clean,
        "byte_length": len(data),
        "reason": reason or "无法识别协议，请显式指定 protocol",
    }
    if idx is not None:
        out["protocol_name"] = protocol_registry.get_protocol(idx).short_name
    return out


# ══════════════════════════════════════════════════════════════════════
# 解析
# ══════════════════════════════════════════════════════════════════════


def _build_parser(index: int, parse_level: Optional[str], frame_type: Any, channel: Optional[str]):
    """按协议包装出具备 parse_to_table 的解析器实例（每次新建）。"""
    spec = protocol_registry.get_protocol(index)
    base = get_parser_class(spec.parser_key)()
    return protocol_registry.build_gui_parser(
        index,
        base,
        parse_level=parse_level,
        frame_type=frame_type,
        channel=channel or "plc",
    )


def _normalize_row(row: Any) -> Dict[str, Any]:
    """解析器返回的行 → 统一 dict。

    行格式（项目约定）：(字段名, 原始值, 解析值, 说明, byte_start, byte_end[, is_child])
    """
    if not isinstance(row, (tuple, list)):
        return {"字段": str(row), "原始值": "", "解析值": "", "说明": "",
                "起始偏移": None, "结束偏移": None, "子字段": False}
    item = list(row) + [None] * max(0, 7 - len(row))

    def txt(v: Any) -> str:
        if v is None:
            return ""
        return str(v)

    start = item[4] if isinstance(item[4], int) else None
    end = item[5] if isinstance(item[5], int) else None
    return {
        "字段": txt(item[0]),
        "原始值": txt(item[1]),
        "解析值": txt(item[2]),
        "说明": txt(item[3]),
        "起始偏移": start,
        "结束偏移": end,
        "子字段": bool(item[6]) if item[6] is not None else False,
    }


def _rows_to_dicts(rows: Sequence[Any], max_rows: int = 0) -> Tuple[List[Dict[str, Any]], bool, int]:
    total = len(rows)
    limit = total if not max_rows or max_rows <= 0 else min(total, int(max_rows))
    out = [_normalize_row(r) for r in rows[:limit]]
    return out, limit < total, total


# ── 解析结果缓存（parse_ref 分页）────────────────────────────────────
# 长帧（如国网 240:62 的 1919 字节应答）逐字段行数常达数百行；工具结果有字符
# 预算，不能一次塞满。parse_frame 把完整行表缓存在内存里，返回 parse_ref，
# 后续用 parse_frame(parse_ref=..., row_offset=..., max_rows=...) 分页读完。
_PARSE_CACHE_LOCK = threading.RLock()
_PARSE_CACHE: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()


def _store_parse_cache(entry: Dict[str, Any]) -> str:
    """缓存一次完整解析结果并返回 parse_ref（FIFO/LRU 上限 PARSE_CACHE_MAX）。"""
    ref = uuid.uuid4().hex[:12]
    with _PARSE_CACHE_LOCK:
        _PARSE_CACHE[ref] = entry
        _PARSE_CACHE.move_to_end(ref)
        while len(_PARSE_CACHE) > PARSE_CACHE_MAX:
            _PARSE_CACHE.popitem(last=False)
    return ref


def _get_parse_cache(ref: str) -> Optional[Dict[str, Any]]:
    with _PARSE_CACHE_LOCK:
        entry = _PARSE_CACHE.get(str(ref or "").strip())
        if entry is not None:
            _PARSE_CACHE.move_to_end(str(ref).strip())
        return entry


def clear_parse_cache() -> None:
    """清空 parse_ref 缓存（测试/长会话内存回收用）。"""
    with _PARSE_CACHE_LOCK:
        _PARSE_CACHE.clear()


_EVO_CFG_CACHE: Dict[str, Any] = {"path": None, "mtime": None, "value": {}}


def _evolution_config() -> Dict[str, Any]:
    """读取 agent_config.json 的 evolution 段（按文件 mtime 缓存）。"""
    try:
        import app_paths
        p = Path(app_paths.data_path("agent_config.json"))
        mtime = p.stat().st_mtime if p.exists() else 0.0
        key_path = str(p)
        if _EVO_CFG_CACHE.get("path") == key_path and _EVO_CFG_CACHE.get("mtime") == mtime:
            val = _EVO_CFG_CACHE.get("value")
            return dict(val) if isinstance(val, dict) else {}
        from agent_core.config import load_agent_config
        cfg = load_agent_config()
        evo = cfg.get("evolution") if isinstance(cfg, dict) else {}
        evo = evo if isinstance(evo, dict) else {}
        _EVO_CFG_CACHE.update(path=key_path, mtime=mtime, value=dict(evo))
        return dict(evo)
    except Exception:
        return {}


def _parse_bytes(
    index: int,
    data: bytes,
    parse_level: Optional[str] = None,
    frame_type: Any = None,
    channel: Optional[str] = None,
    use_evolution: bool = True,
) -> Dict[str, Any]:
    """核心解析：返回 {status, rows(tuple), summary, frame_type, ed_unwrapped, overlays, plugins}。

    ``use_evolution=False`` 只跑核心解析器（供 overlay/plugin 验证时取基线）。
    """
    import batch_core

    # 协议 9/10/11：ED..EE 监控包装帧先解包，再解析业务帧
    ed_rows: list = []
    body = data
    business_offset = 0
    ed_info: Optional[Dict[str, Any]] = None
    if index in (9, 10, 11) and data and data[0] == 0xED:
        hints = batch_core.ed_wrapper_hints(data, protocol_index=index, wrapper=None)
        if hints:
            ed_rows = batch_core.build_ed_header_rows(
                data, protocol_index=index, wrapper=hints.get("wrapper")
            )
            ed_info = {
                "wrapper": hints.get("wrapper"),
                "channel": hints.get("channel"),
                "frame_len": hints.get("frame_len"),
                "pb_size": hints.get("pb_size"),
                "pb_count": hints.get("pb_count"),
                "has_business": bool(hints.get("has_business")),
            }
            if hints.get("has_business"):
                business_offset = int(hints.get("business_offset") or 0)
                body = data[business_offset: business_offset + int(hints["business_len"])]
                # 通道提示：plc / hrf（仅当调用方未显式指定 channel 时使用）
                if not channel and hints.get("channel"):
                    channel = hints["channel"]
            else:
                body = b""

    rows: list = []
    overlay_infos: List[Dict[str, Any]] = []
    plugin_infos: List[Dict[str, Any]] = []
    apply_evolution = bool(use_evolution and _evolution_config().get("enabled", True))
    if body:
        frame_hex = _hex_spaced(body)
        replace_rows = None
        if apply_evolution:
            try:
                replace_rows, plugin_infos = protocol_plugin.run_replace_plugins(
                    index, body, frame_hex, parse_level=parse_level
                )
            except Exception as exc:  # noqa: BLE001
                plugin_infos = [{
                    "mode": "replace", "ok": False,
                    "error": f"{type(exc).__name__}: {exc}",
                }]
                replace_rows = None
        if replace_rows is not None:
            rows = [protocol_overlay.row_tuple(r) for r in replace_rows]
        else:
            parser = _build_parser(index, parse_level, frame_type, channel)
            rows = list(parser.parse_to_table(body) or [])
            if apply_evolution:
                try:
                    rows, overlay_infos = protocol_overlay.apply_overlays(
                        index, body, rows, parse_level=parse_level
                    )
                except Exception as exc:  # noqa: BLE001
                    overlay_infos = [{"error": f"{type(exc).__name__}: {exc}"}]
                try:
                    rows, post_infos = protocol_plugin.run_post_plugins(
                        index, body, frame_hex, rows, parse_level=parse_level
                    )
                    plugin_infos = list(plugin_infos) + list(post_infos)
                except Exception as exc:  # noqa: BLE001
                    plugin_infos = list(plugin_infos) + [{
                        "mode": "post", "ok": False,
                        "error": f"{type(exc).__name__}: {exc}",
                    }]
        if ed_rows:
            shifted = []
            for row in rows:
                item = list(row)
                if len(item) >= 6 and isinstance(item[4], int) and isinstance(item[5], int):
                    item[4] += business_offset
                    item[5] += business_offset
                shifted.append(tuple(item))
            rows = list(ed_rows) + shifted
    elif ed_rows:
        rows = list(ed_rows)

    # 状态判定（与 batch_parse_worker 同口径）
    is_failed = (not rows) or any(
        str(r[0]).startswith("❌") for r in rows if isinstance(r, (tuple, list)) and r
    )
    if is_failed:
        status = "失败"
        summary = "解析无结果（未产出字段）" if not rows else "解析失败"
        for r in rows:
            if isinstance(r, (tuple, list)) and r and str(r[0]).startswith("❌"):
                summary = str(r[3]) if len(r) > 3 and r[3] else "解析失败"
                break
    else:
        status = "成功"
        try:
            summary = batch_core.get_summary_from_table_data(rows, index)
        except Exception:
            summary = ""

    try:
        type_name = batch_core.get_frame_type_name(rows, status, index)
    except Exception:
        type_name = "-"

    return {
        "status": status,
        "rows": rows,
        "summary": summary,
        "frame_type": type_name,
        "ed_wrapper": ed_info,
        "overlays": overlay_infos,
        "plugins": plugin_infos,
    }


def _page_normalized_rows(
    rows: Sequence[Any], max_rows: int, row_offset: int = 0
) -> Tuple[List[Dict[str, Any]], int, int, int, bool]:
    """按 row_offset/max_rows 切一页并转成统一 dict 行。"""
    total = len(rows)
    try:
        offset = max(0, int(row_offset or 0))
    except (TypeError, ValueError):
        offset = 0
    try:
        limit_n = int(max_rows or 0)
    except (TypeError, ValueError):
        limit_n = 0
    if limit_n <= 0:
        limit_n = total
    page = [_normalize_row(r) for r in rows[offset: offset + limit_n]]
    next_offset = offset + len(page)
    has_more = next_offset < total
    return page, offset, total, next_offset, has_more


def parse_frame(
    frame_hex: Any = None,
    protocol: Any = None,
    parse_level: Optional[str] = None,
    frame_type: Optional[str] = None,
    channel: Optional[str] = None,
    include_rows: bool = True,
    include_parsed: bool = False,
    max_rows: int = MAX_ROWS_DEFAULT,
    verify: bool = False,
    row_offset: int = 0,
    parse_ref: Optional[str] = None,
) -> Dict[str, Any]:
    """解析单帧报文；长结果可用 parse_ref 分页读取 rows。

    protocol 为空/``"auto"`` 时自动识别；parse_level 仅协议 8/9/10/11 有意义。
    成功解析会返回 ``parse_ref``，后续可只传 ``parse_ref`` + ``row_offset`` +
    ``max_rows`` 分页取回完整 rows，无需重传长 hex。
    """
    ref = str(parse_ref or "").strip()
    if ref:
        entry = _get_parse_cache(ref)
        if entry is None:
            return {
                "ok": False,
                "error": (
                    f"parse_ref 已失效或不存在：{ref}；"
                    "请重新 parse_frame 或 serial_send 获取新的 parse_ref"
                ),
            }
        rows_raw = entry.get("rows") or []
        out: Dict[str, Any] = {
            "ok": True,
            "parse_ref": ref,
            "from_parse_ref": True,
            "protocol": entry.get("protocol"),
            "protocol_name": entry.get("protocol_name", ""),
            "byte_length": entry.get("byte_length", 0),
            "frame_hex_omitted": True,
            "status": entry.get("status", ""),
            "frame_type": entry.get("frame_type", ""),
            "summary": entry.get("summary", ""),
            "row_count": len(rows_raw),
        }
        for key in ("detected", "ed_wrapper", "overlays", "plugins"):
            if entry.get(key):
                out[key] = entry[key]
        if include_rows:
            page, offset, total, next_offset, has_more = _page_normalized_rows(
                rows_raw, max_rows, row_offset
            )
            out["rows"] = page
            out["row_offset"] = offset
            out["rows_returned"] = len(page)
            out["has_more"] = has_more
            if has_more:
                out["rows_truncated"] = True
                out["next_row_offset"] = next_offset
            elif offset > 0:
                out["rows_truncated"] = True
        else:
            out["rows_available"] = bool(rows_raw)
            out["rows_hint"] = (
                "include_rows=True 或 parse_frame(parse_ref=..., row_offset=..., max_rows=...) 取字段表"
            )
        if include_parsed or verify:
            out["note"] = "parse_ref 分页不返回 include_parsed/verify；需要时请用原始 frame_hex 重新调用"
        return out

    if frame_hex is None or str(frame_hex).strip() == "":
        return {
            "ok": False,
            "error": "缺少 frame_hex（或传 parse_ref 分页读取已解析结果）",
        }
    try:
        data, clean = parse_hex_text(frame_hex)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    detected = None
    if protocol in (None, "", "auto", "自动", "检测"):
        det = detect_protocol(clean)
        if det.get("protocol") is None:
            return {
                "ok": False,
                "error": f"无法自动识别协议：{det.get('reason')}；请显式指定 protocol（0~{_PROTO_INDEX_MAX}）",
                "frame_hex": clean,
            }
        idx = int(det["protocol"])
        detected = {"protocol": idx, "reason": det.get("reason", "")}
    else:
        try:
            idx = resolve_protocol(protocol)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

    meta = _proto_meta(idx)
    try:
        parsed = _parse_bytes(idx, data, parse_level, frame_type, channel)
    except Exception as exc:  # noqa: BLE001 - 解析器异常需要回给调用方
        return {
            "ok": False,
            "error": f"解析异常：{type(exc).__name__}: {exc}",
            "protocol": idx,
            "protocol_name": meta["name"],
            "frame_hex": clean,
        }

    parse_ref_value = _store_parse_cache({
        "protocol": idx,
        "protocol_name": meta["name"],
        "byte_length": len(data),
        "status": parsed["status"],
        "frame_type": parsed["frame_type"],
        "summary": parsed["summary"],
        "rows": list(parsed["rows"]),
        **({"detected": detected} if detected else {}),
        **({"ed_wrapper": parsed["ed_wrapper"]} if parsed.get("ed_wrapper") else {}),
        **({"overlays": parsed["overlays"]} if parsed.get("overlays") else {}),
        **({"plugins": parsed["plugins"]} if parsed.get("plugins") else {}),
    })

    out: Dict[str, Any] = {
        "ok": True,
        "parse_ref": parse_ref_value,
        "protocol": idx,
        "protocol_name": meta["name"],
        "frame_hex": _hex_spaced(data),
        "byte_length": len(data),
        "status": parsed["status"],
        "frame_type": parsed["frame_type"],
        "summary": parsed["summary"],
    }
    if detected:
        out["detected"] = detected
    if parsed.get("ed_wrapper"):
        out["ed_wrapper"] = parsed["ed_wrapper"]
    if parsed.get("overlays"):
        out["overlays"] = parsed["overlays"]
    if parsed.get("plugins"):
        out["plugins"] = parsed["plugins"]
    if parsed.get("status") != "成功":
        out["diagnose_hint"] = (
            "解析失败：调用 diagnose_frame 查看未解析字节/校验失败项/相关文档，"
            "再决定 propose_overlay 或 propose_parser_plugin（验证通过后 promote）"
        )
    if include_rows:
        rows, offset, total, next_offset, has_more = _page_normalized_rows(
            parsed["rows"], max_rows, row_offset
        )
        out["row_count"] = total
        out["rows"] = rows
        out["row_offset"] = offset
        out["rows_returned"] = len(rows)
        out["has_more"] = has_more
        if has_more:
            out["rows_truncated"] = True
            out["next_row_offset"] = next_offset
        elif offset > 0:
            out["rows_truncated"] = True
    else:
        out["row_count"] = len(parsed["rows"])
        out["rows_available"] = bool(parsed["rows"])

    if verify:
        out["validation"] = validate_frame(clean, idx)

    if include_parsed:
        try:
            parser = _build_parser(idx, parse_level, frame_type, channel)
            fn = getattr(parser, "parse", None)
            if callable(fn):
                out["parsed"] = _json_safe(fn(data))
        except Exception as exc:  # noqa: BLE001
            out["parsed_error"] = f"{type(exc).__name__}: {exc}"
    return out


# ══════════════════════════════════════════════════════════════════════
# 帧提取 / 流式（日志）解析
# ══════════════════════════════════════════════════════════════════════


def _preprocess_log_text(text: str, index: int, parse_level: Optional[str]) -> str:
    """协议 9/10/11 的日志前缀预剥离（与批量解析同一套 batch_core 函数）。"""
    import batch_core

    try:
        if index == 9:
            level = parse_level or "auto"
            return batch_core.strip_csg_new_gen_frame_prefix(text, level).text
        if index in (10, 11):
            level = parse_level or "auto"
            return batch_core.strip_gw_new_gen_prefix(text, level, index).text
    except Exception:
        return text
    return text


def _extract_frames_raw(
    text: str, index: int, parse_level: Optional[str] = None
) -> List[Tuple[str, str, int]]:
    """调用 batch_core 提取帧 → [(hex 无空格, ed_type, line_no), ...]。"""
    import batch_core

    src = _preprocess_log_text(text, index, parse_level)
    items = batch_core.extract_frames_for_protocol(src, index) or []
    out: List[Tuple[str, str, int]] = []
    for i, item in enumerate(items):
        if isinstance(item, (tuple, list)):
            raw_hex = item[0] if len(item) > 0 else ""
            ed_type = item[1] if len(item) > 1 else ""
            line_no = item[2] if len(item) > 2 else i
        else:
            raw_hex, ed_type, line_no = item, "", i
        clean = _strip_hex_noise(str(raw_hex))
        if clean and len(clean) % 2 == 0:
            out.append((clean, str(ed_type or ""), int(line_no) if isinstance(line_no, int) else i))
    return out


def extract_frames(
    text: str,
    protocol: Any,
    parse_level: Optional[str] = None,
    limit: int = 0,
) -> Dict[str, Any]:
    """从日志/文本中提取一帧或多帧报文（按协议分帧策略）。"""
    try:
        idx = resolve_protocol(protocol)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    try:
        frames = _extract_frames_raw(str(text or ""), idx, parse_level)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"提取失败：{type(exc).__name__}: {exc}", "protocol": idx}

    total = len(frames)
    limit_n = int(limit or 0)
    if limit_n > 0:
        frames = frames[:limit_n]
    return {
        "ok": True,
        "protocol": idx,
        "protocol_name": protocol_registry.get_protocol(idx).short_name,
        "frame_count": total,
        "frames": [
            {"frame_hex": _hex_spaced(bytes.fromhex(h)), "ed_type": et, "source_line": ln}
            for h, et, ln in frames
        ],
        "truncated": limit_n > 0 and total > limit_n,
    }


def _detect_for_stream(text: str) -> Tuple[Optional[int], str]:
    """为整段日志猜协议：逐个候选协议尝试提取 + 首帧解析是否成功。"""
    candidates = [9, 11, 10, 0, 7, 6, 8, 14, 2, 15, 1, 13, 12, 3, 4, 5]
    # 先试内层识别（整段是 hex 的情况）
    try:
        data, _ = parse_hex_text(text)
        det = detect_protocol(data.hex())
        if det.get("protocol") is not None:
            return int(det["protocol"]), det.get("reason", "")
    except Exception:
        pass
    for idx in candidates:
        try:
            frames = _extract_frames_raw(text, idx, None)
        except Exception:
            continue
        if not frames:
            continue
        try:
            first = bytes.fromhex(frames[0][0])
            parsed = _parse_bytes(idx, first, None, None, None)
        except Exception:
            continue
        if parsed["status"] == "成功" and parsed["rows"]:
            return idx, f"按协议[{idx}]提取到 {len(frames)} 帧且首帧解析成功"
    return None, "未能从文本中识别协议（可显式指定 protocol）"


def parse_stream(
    text: str,
    protocol: Any = None,
    parse_level: Optional[str] = None,
    frame_type: Optional[str] = None,
    channel: Optional[str] = None,
    max_frames: int = 200,
    include_rows: bool = False,
    max_rows: int = 300,
) -> Dict[str, Any]:
    """从一段日志/文本中提取并逐帧解析（批量解析的 MCP 版本）。"""
    raw_text = str(text or "")
    if not raw_text.strip():
        return {"ok": False, "error": "输入文本为空"}

    detected = None
    if protocol in (None, "", "auto", "自动", "检测"):
        idx, why = _detect_for_stream(raw_text)
        if idx is None:
            return {"ok": False, "error": why}
        detected = {"protocol": idx, "reason": why}
    else:
        try:
            idx = resolve_protocol(protocol)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

    try:
        frames = _extract_frames_raw(raw_text, idx, parse_level)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"帧提取失败：{type(exc).__name__}: {exc}", "protocol": idx}

    if not frames:
        return {
            "ok": False,
            "error": "未提取到任何报文帧（可检查协议选型或改用 parse_frame 解析单帧）",
            "protocol": idx,
            "protocol_name": protocol_registry.get_protocol(idx).short_name,
        }

    limit_n = int(max_frames or 0)
    total_frames = len(frames)
    work = frames[:limit_n] if limit_n > 0 else frames

    results: List[Dict[str, Any]] = []
    ok_count = 0
    fail_count = 0
    for i, (h, ed_type, line_no) in enumerate(work):
        try:
            data = bytes.fromhex(h)
        except ValueError as exc:
            fail_count += 1
            results.append({"index": i, "frame_hex": h, "status": "失败",
                            "summary": f"非法 hex：{exc}"})
            continue
        try:
            parsed = _parse_bytes(idx, data, parse_level, frame_type, channel)
        except Exception as exc:  # noqa: BLE001
            fail_count += 1
            results.append({"index": i, "frame_hex": _hex_spaced(data), "status": "异常",
                            "summary": f"{type(exc).__name__}: {exc}"})
            continue
        if parsed["status"] == "成功":
            ok_count += 1
        else:
            fail_count += 1
        entry: Dict[str, Any] = {
            "index": i,
            "source_line": line_no,
            "frame_hex": _hex_spaced(data),
            "byte_length": len(data),
            "status": parsed["status"],
            "frame_type": parsed["frame_type"],
            "summary": parsed["summary"],
        }
        if ed_type:
            entry["ed_type"] = ed_type
        if parsed.get("ed_wrapper"):
            entry["ed_wrapper"] = parsed["ed_wrapper"]
        if parsed.get("overlays"):
            entry["overlays"] = parsed["overlays"]
        if parsed.get("plugins"):
            entry["plugins"] = parsed["plugins"]
        if include_rows:
            rows, truncated, total = _rows_to_dicts(parsed["rows"], max_rows)
            entry["rows"] = rows
            entry["row_count"] = total
            if truncated:
                entry["rows_truncated"] = True
        results.append(entry)

    out: Dict[str, Any] = {
        "ok": True,
        "protocol": idx,
        "protocol_name": protocol_registry.get_protocol(idx).short_name,
        "frame_count": total_frames,
        "parsed_count": len(results),
        "success_count": ok_count,
        "failed_count": fail_count,
        "frames": results,
    }
    if detected:
        out["detected"] = detected
    if limit_n > 0 and total_frames > limit_n:
        out["truncated"] = True
    return out


# ══════════════════════════════════════════════════════════════════════
# 校验
# ══════════════════════════════════════════════════════════════════════


def validate_frame(frame_hex: Any, protocol: Any) -> Dict[str, Any]:
    """用协议校验器校验帧结构/校验和，返回逐项检查结果。"""
    try:
        idx = resolve_protocol(protocol)
        data, clean = parse_hex_text(frame_hex)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    meta = _proto_meta(idx)
    try:
        validator = protocol_registry.make_validator(idx)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"校验器加载失败：{type(exc).__name__}: {exc}",
                "protocol": idx, "protocol_name": meta["name"]}
    if validator is None:
        return {"ok": False, "error": "该协议暂无校验器", "protocol": idx,
                "protocol_name": meta["name"]}

    try:
        result = validator.verify(data)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"校验异常：{type(exc).__name__}: {exc}",
                "protocol": idx, "protocol_name": meta["name"]}

    info = result.to_dict() if hasattr(result, "to_dict") else {}
    return {
        "ok": True,
        "protocol": idx,
        "protocol_name": meta["name"],
        "frame_hex": _hex_spaced(data),
        "valid": bool(getattr(result, "valid", False)),
        "summary": result.summary() if hasattr(result, "summary") else "",
        "checks": info.get("校验项", []),
        "warnings": info.get("警告", []),
        "errors": info.get("错误", []),
    }


# ══════════════════════════════════════════════════════════════════════
# 组帧 - 命令清单 / 字段 schema
# ══════════════════════════════════════════════════════════════════════


def _summarize_schema_fields(fields: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """把各协议 schema 的字段定义统一剪成精简字段（name/type/default/...）。"""
    out: List[Dict[str, Any]] = []
    for f in fields or []:
        if not isinstance(f, dict):
            continue
        meta: Dict[str, Any] = {
            "name": f.get("name", ""),
            "type": f.get("type", f.get("ftype", "")),
            "default": _json_safe(f.get("default", "")),
        }
        for src_key, dst_key in (
            ("length", "length"), ("required", "required"), ("endian", "endian"),
            ("reverse", "reverse"), ("count_type", "count_type"),
            ("count_field", "count_field"), ("length_field", "length_field"),
        ):
            if src_key in f and f[src_key] not in (None, ""):
                meta[dst_key] = _json_safe(f[src_key])
        desc = f.get("description") or f.get("desc") or f.get("hint") or ""
        if desc:
            meta["desc"] = html.unescape(str(desc))[:300]
        if "choices" in f and f["choices"]:
            try:
                meta["choices"] = [
                    {"value": _json_safe(c[0]), "label": str(c[1])} if isinstance(c, (list, tuple)) else c
                    for c in f["choices"]
                ]
            except Exception:
                meta["choices"] = _json_safe(f["choices"])
        for sub_key in ("sub_fields", "item_fields"):
            if f.get(sub_key):
                meta[sub_key] = _summarize_schema_fields(f[sub_key])
        out.append(meta)
    return out


def _plain_doc_text(doc: Any, limit: int = 800) -> str:
    """HTML 帮助文本 → 纯文本（给 Agent 阅读，去掉标签和多余空白）。"""
    text = str(doc or "")
    if not text:
        return ""
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|tr|li|h[1-6])>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    return text[:limit]


def _search_tokens(keyword: Any) -> List[str]:
    """自然语言关键词 → 检索 token（中英混排拆分，保留连写串）。"""
    text = str(keyword or "").strip().lower()
    if not text:
        return []
    tokens: List[str] = []
    compact = re.sub(r"\s+", "", text)
    if compact:
        tokens.append(compact)
    for part in re.split(r"[\s,，;；/\\|()（）\[\]【】<>=]+", text):
        part = part.strip()
        if not part:
            continue
        if re.fullmatch(r"[0-9a-fx:./]+", part) and re.search(r"[0-9:./]", part):
            pieces = [part]
        else:
            pieces = re.findall(r"[a-z]+|[0-9]+|[\u4e00-\u9fff]+", part)
        for piece in pieces:
            piece = piece.strip(":./")
            if piece and piece not in tokens:
                tokens.append(piece)
    return tokens


def _search_score(
    keyword: Any,
    *,
    id_text: str = "",
    name: str = "",
    aliases: Sequence[Any] = (),
    doc: str = "",
    priority: int = 0,
) -> int:
    """关键词匹配得分；0=不匹配，越大越相关（priority 用于同分排序）。"""
    kw = str(keyword or "").strip().lower()
    if not kw:
        return 1
    compact_kw = re.sub(r"\s+", "", kw)
    alias_text = " ".join(str(a) for a in aliases if a is not None)
    hay = {
        "id": str(id_text or "").lower(),
        "name": str(name or "").lower(),
        "aliases": alias_text.lower(),
        "doc": str(doc or "").lower(),
    }
    tokens = [t for t in _search_tokens(kw) if t != compact_kw]
    if not tokens:
        tokens = [compact_kw] if compact_kw else []
    score = 0
    for token in tokens:
        if token in hay["id"]:
            score += 30
        elif token in hay["name"]:
            score += 20
        elif token in hay["aliases"]:
            score += 16
        elif token in hay["doc"]:
            score += 4
        else:
            return 0
    if compact_kw:
        if compact_kw in hay["id"]:
            score += 60
        elif compact_kw in hay["aliases"]:
            score += 40
        elif compact_kw in hay["name"]:
            score += 50
        elif compact_kw in hay["doc"]:
            score += 8
    # priority 是业务排序权重（CCO 详细版本 > 基本版本 > 升级后版本 > 福建增补）；
    # 放大到与关键词得分同量级，避免「CCO」这类短词被低价值同名命令压过。
    return score * 10 + max(0, int(priority or 0)) * 5


def _di_key_from_command(command: Any) -> Tuple[int, int, int, int]:
    if isinstance(command, (list, tuple)) and len(command) == 4:
        vals = tuple(_as_int(x) for x in command)
        if all(0 <= v <= 0xFF for v in vals):
            return vals  # type: ignore[return-value]
        raise ValueError(f"DI 四元组每项须为 0~255：{command!r}")
    clean = _strip_hex_noise(str(command or ""))
    # 去掉前缀里的非 hex 字母说明（如 "DI E8000203" 里的 I 已被过滤，只会损失字符数）
    if len(clean) != 8:
        # 尝试直接提取 8 个 hex 字符（兼容 "DI=E8 00 02 03"）
        m = re.search(r"[0-9A-F]{8}", clean)
        if not m:
            raise ValueError(f"DI 需为 4 字节十六进制（8 个 hex 字符），如 E8000203；实得 {command!r}")
        clean = m.group(0)
    return tuple(int(clean[i:i + 2], 16) for i in range(0, 8, 2))  # type: ignore[return-value]


def _parse_pair_command(command: Any, direction_names: Optional[Dict[str, str]] = None) -> Tuple[str, str]:
    """把 "GET-Request/get_normal" / ["req","11"] / "afn:fn" 拆成 (第一段, 第二段)。"""
    if isinstance(command, (list, tuple)) and len(command) == 2:
        return str(command[0]).strip(), str(command[1]).strip()
    text = str(command or "").strip()
    m = re.match(r"^\s*([^/:,，\s]+)\s*[/:：,，\s]\s*(.+?)\s*$", text)
    if not m:
        raise ValueError(f"命令格式应为 '第一段/第二段'：{command!r}")
    return m.group(1), m.group(2)


def _parse_645_command(command: Any) -> Tuple[str, int]:
    """645 命令：('req'|'rsp'|'err', 功能码 int)。支持 'req:11' / ['req', '11'] / 'rsp:0x11'。"""
    if isinstance(command, (list, tuple)) and len(command) == 2:
        direction, func_raw = str(command[0]).strip().lower(), command[1]
    else:
        text = str(command or "").strip().lower()
        m = re.match(r"^(req|rsp|err)\s*[:/_\- ]\s*(.+)$", text)
        if not m:
            raise ValueError(f"645 命令格式应为 '方向:功能码'，如 'req:11'、'rsp:11'、'err:11'；实得 {command!r}")
        direction, func_raw = m.group(1), m.group(2)
    if direction not in ("req", "rsp", "err"):
        raise ValueError(f"645 方向须为 req/rsp/err：{command!r}")
    if isinstance(func_raw, int):
        func = func_raw
    else:
        s = str(func_raw).strip()
        try:
            func = int(s, 16) if not s.lower().startswith("0x") else int(s, 16)
        except ValueError:
            try:
                func = int(s, 0)
            except ValueError as exc:
                raise ValueError(f"645 功能码无法解析：{func_raw!r}") from exc
    return direction, func & 0x1F


def list_frame_commands(protocol: Any, keyword: str = "", limit: int = 100) -> Dict[str, Any]:
    """列出某协议可组帧的命令/模板（id + 名称），可用 keyword 过滤。"""
    try:
        idx = resolve_protocol(protocol)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    meta = _proto_meta(idx)
    if idx not in _FRAME_GEN_CAPABLE:
        return {
            "ok": False,
            "error": f"协议[{idx}] {meta['name']} 暂不支持组帧（支持：{sorted(_FRAME_GEN_CAPABLE)}）",
            "protocol": idx,
        }
    kw = str(keyword or "").strip().lower()

    def keep(*parts: Any) -> bool:
        if not kw:
            return True
        return any(kw in str(p).lower() for p in parts if p is not None)

    commands: List[Dict[str, Any]] = []

    if idx == 0:
        from send_frame_lib import DI_FIELD_SCHEMA

        for di_key, schema in DI_FIELD_SCHEMA.items():
            di_hex = "".join(f"{b:02X}" for b in di_key)
            name = schema.get("name", "")
            if keep(di_hex, name, schema.get("direction", "")):
                commands.append({
                    "id": di_hex,
                    "name": name,
                    "direction": schema.get("direction", ""),
                    "field_count": len(schema.get("fields", [])),
                })
    elif idx == 6:
        import dlt645_frame_schema as S

        for cmd_key, group, label in S.list_commands():
            cmd_id = f"{cmd_key[0]}:{cmd_key[1]:02X}"
            if keep(cmd_id, group, label):
                commands.append({"id": cmd_id, "name": label, "group": group})

    elif idx == 7:
        from gdw_send_frame_lib import GDWFrameGenerator

        gen = GDWFrameGenerator()
        scored: List[Tuple[int, Dict[str, Any]]] = []
        for afn, fn, name in gen.get_supported_afn_fn():
            schema = gen.get_schema(afn, fn) or {}
            aliases = list(schema.get("aliases") or [])
            priority = _as_int(schema.get("priority"), 0)
            cmd_id = f"{afn}:{fn}"
            id_text = f"{cmd_id} {afn:02X}:{fn:02X} AFN={afn:02X}H F{fn} F{fn:02X}"
            score = _search_score(
                keyword,
                id_text=id_text,
                name=name,
                aliases=aliases,
                priority=priority,
            )
            if kw and score <= 0:
                continue
            item: Dict[str, Any] = {
                "id": cmd_id,
                "name": name,
                "afn": afn,
                "fn": fn,
            }
            if aliases:
                item["aliases"] = aliases
            if priority:
                item["priority"] = priority
            scored.append((score, item))
        if kw:
            scored.sort(key=lambda pair: (-pair[0], pair[1].get("afn", 0), pair[1].get("fn", 0)))
        commands.extend(item for _score, item in scored)

    elif idx == 8:
        from dl_t698_45_frame_schema import DLT69845_FIELD_SCHEMA

        for (apdu_type, sub_type), schema in DLT69845_FIELD_SCHEMA.items():
            cmd_id = f"{apdu_type}/{sub_type}"
            name = schema.get("name", "")
            if keep(cmd_id, apdu_type, sub_type, name):
                commands.append({
                    "id": cmd_id,
                    "name": name,
                    "apdu_type": apdu_type,
                    "sub_type": sub_type,
                    "field_count": len(schema.get("fields", [])),
                })

    elif idx == 12:
        import modular_iface_frame_gen as M

        for t in M.templates():
            if keep(t["key"], t["label"]):
                commands.append({"id": t["key"], "name": t["label"]})

    elif idx == 13:
        import yw645_frame_gen as Y

        for t in Y.templates():
            if keep(t["key"], t["label"]):
                commands.append({"id": t["key"], "name": t["label"]})

    elif idx == 14:
        import csg_uplink_frame_gen as U

        for i, t in enumerate(U.templates()):
            if keep(t.get("name", ""), t.get("afn_name", ""), f"tpl:{i}"):
                commands.append({
                    "id": f"tpl:{i}",
                    "name": t.get("name", ""),
                    "afn": t.get("afn"),
                    "afn_name": t.get("afn_name", ""),
                })

    elif idx == 9:
        import csg_new_gen_frame_gen as C

        for m in C.test_modes():
            if keep(m.key, m.name, m.group):
                commands.append({
                    "id": m.key,
                    "name": m.name,
                    "group": m.group,
                    "test_id": m.test_id,
                    "ext_id": m.ext_id,
                    "fields": [
                        {"name": f.name, "label": f.label, "kind": f.kind,
                         "default": _json_safe(f.default), "help": f.help}
                        for f in m.fields
                    ],
                })
        if keep("link", "链路层组帧", "mpdu", "link_frame"):
            commands.append({
                "id": "link",
                "name": "链路层组帧（FC+PB，LinkFrameConfig → MPDU）",
                "group": "链路层",
                "fields": [
                    {"name": "frame_kind", "label": "帧种类", "kind": "choice",
                     "default": "sof", "help": "sof / beacon / sack"},
                    {"name": "msdu_payload", "label": "MSDU 载荷(hex)", "kind": "bytes",
                     "default": "", "help": "可选，应用层帧字节"},
                ],
            })

    elif idx == 15:
        modbus_funcs = [
            ("01", "读线圈 (Read Coils)"),
            ("02", "读离散输入 (Read Discrete Inputs)"),
            ("03", "读保持寄存器 (Read Holding Registers)"),
            ("04", "读输入寄存器 (Read Input Registers)"),
            ("05", "写单个线圈 (Write Single Coil)"),
            ("06", "写单个寄存器 (Write Single Register)"),
            ("0F", "写多个线圈 (Write Multiple Coils)"),
            ("10", "写多个寄存器 (Write Multiple Registers)"),
        ]
        for fid, fname in modbus_funcs:
            if keep(fid, fname):
                commands.append({"id": fid, "name": fname})

    total = len(commands)
    limit_n = int(limit or 0)
    if limit_n > 0:
        commands = commands[:limit_n]
    return {
        "ok": True,
        "protocol": idx,
        "protocol_name": meta["name"],
        "command_count": total,
        "commands": commands,
        "truncated": limit_n > 0 and total > limit_n,
    }


def get_frame_command_schema(protocol: Any, command: str) -> Dict[str, Any]:
    """查看某条组帧命令的参数（字段名 / 类型 / 默认值 / 说明）。"""
    try:
        idx = resolve_protocol(protocol)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if idx not in _FRAME_GEN_CAPABLE:
        return {"ok": False, "error": f"协议[{idx}] 暂不支持组帧"}
    try:
        if idx == 0:
            from send_frame_lib import DI_FIELD_SCHEMA

            key = _di_key_from_command(command)
            schema = DI_FIELD_SCHEMA.get(key)
            if schema is None:
                raise ValueError(f"未知 DI：{_hex_spaced(bytes(key))}（可用 list_frame_commands 查询）")
            return {
                "ok": True, "protocol": idx, "command": _hex_spaced(bytes(key)),
                "name": schema.get("name", ""), "direction": schema.get("direction", ""),
                "fields": _summarize_schema_fields(schema.get("fields", [])),
                "address_params": ["src_addr(12位hex)", "dst_addr(12位hex)", "dir_flag(0/1)", "prm(0/1)", "add_flag(0/1)"],
            }

        if idx == 6:
            import dlt645_frame_schema as S

            key = _parse_645_command(command)
            spec = S.get_command(key)
            fields = _summarize_schema_fields(spec.get("fields", []))
            di_default = next((f.get("default") for f in spec.get("fields", []) if f.get("name") == "数据标识 DI"), None)
            if di_default:
                info = S.get_di_info(str(di_default))
                if info:
                    for f in fields:
                        if f.get("name") == "数据标识 DI" and not f.get("desc"):
                            f["desc"] = f"DI {di_default}: {info.get('name', '')}（data_type={info.get('data_type', '')}）"
            return {
                "ok": True, "protocol": idx, "command": f"{key[0]}:{key[1]:02X}",
                "name": spec.get("name", ""), "hint": spec.get("hint", ""),
                "addr_default": spec.get("addr_default", ""),
                "fields": fields,
                "address_params": ["addr(表地址；默认用 addr_default)"],
            }

        if idx == 7:
            from gdw_send_frame_lib import GDWFrameGenerator

            left, right = _parse_pair_command(command)
            afn, fn = _as_int(left), _as_int(right)
            gen = GDWFrameGenerator()
            schema = gen.get_schema(afn, fn)
            if schema is None:
                raise ValueError(f"未知国网 AFN/Fn：{afn}:{fn}（可用 list_frame_commands 查询）")
            aliases = list(schema.get("aliases") or [])
            return {
                "ok": True, "protocol": idx, "command": f"{afn}:{fn}",
                "name": schema.get("name", ""), "direction": schema.get("direction", ""),
                **({"aliases": aliases} if aliases else {}),
                **({"priority": _as_int(schema.get("priority"), 0)}
                   if schema.get("priority") else {}),
                **({"doc": _plain_doc_text(schema.get("doc", ""))}
                   if schema.get("doc") else {}),
                "fields": _summarize_schema_fields(schema.get("fields", [])),
                "address_params": [
                    "src_addr", "dst_addr", "relay_addrs", "info(信息域配置字典)",
                    "info 可选项: dir,prm,通信方式,路由标识,附属节点标识,通信模块标识,冲突检测,中继级别,纠错编码标识,信道标识,预计应答字节数,通信速率,速率单位标识,报文序列号",
                    "extra_data(追加原始字节 hex，模拟上行应答)",
                ],
            }

        if idx == 8:
            from dl_t698_45_frame_schema import DLT69845_FIELD_SCHEMA

            apdu_type, sub_type = _parse_pair_command(command)
            schema = DLT69845_FIELD_SCHEMA.get((apdu_type, sub_type))
            if schema is None:
                raise ValueError(f"未知 698 APDU 命令：{apdu_type}/{sub_type}（可用 list_frame_commands 查询）")
            return {
                "ok": True, "protocol": idx, "command": f"{apdu_type}/{sub_type}",
                "name": schema.get("name", ""),
                "fields": _summarize_schema_fields(schema.get("fields", [])),
                "address_params": [
                    "sa(在线 hex 字节，含地址特征字节，如 050000000001)",
                    "sa_raw + sa_len(书写序地址字节 + 长度，自动加特征字节并逆序)",
                    "sa_broadcast(true → 0xAA)",
                    "ca(0~255)", "dir_bit", "prm_bit", "seg_bit", "sc_bit", "func_code",
                ],
            }

        if idx == 12:
            import modular_iface_frame_gen as M

            key = str(command or "").strip()
            if key in ("raw", "info", "frame"):
                return {
                    "ok": True, "protocol": idx, "command": key,
                    "name": "自由组装 INFO 帧（原始数据域）",
                    "fields": [
                        {"name": "data_hex", "type": "bytes", "required": True, "desc": "数据域 hex"},
                        {"name": "func", "type": "uint8", "default": M.CTRL_INFO, "desc": "控制码：0=ACK 1=NAK 2=INFO"},
                        {"name": "dir_bit", "type": "uint8", "default": 0},
                        {"name": "prm", "type": "uint8", "default": 1},
                        {"name": "fid", "type": "uint8", "default": 0},
                    ],
                }
            t = M._template(key)
            return {
                "ok": True, "protocol": idx, "command": key,
                "name": t["label"],
                "fields": [{"name": "fid", "type": "uint8", "default": 0, "desc": "帧标识"}],
            }

        if idx == 13:
            import yw645_frame_gen as Y

            key = str(command or "").strip()
            if key in Y.template_keys():
                t = Y._template(key)
                return {"ok": True, "protocol": idx, "command": key, "name": t["label"],
                        "template": _json_safe(Y.template_state(key)),
                        "fields": [
                            {"name": "addr", "type": "string", "desc": "12 位表号（可覆盖模板地址）"},
                        ]}
            if key in ("custom", "frame"):
                return {
                    "ok": True, "protocol": idx, "command": key, "name": "自定义组帧",
                    "fields": [
                        {"name": "addr", "type": "string", "required": True, "desc": "12 位表号"},
                        {"name": "mode", "type": "string", "required": True,
                         "desc": "模式键，见 yw645_frame_gen.MODE_OPTIONS"},
                        {"name": "items", "type": "list", "desc": "[{id:'0010', data:'01'}]"},
                        {"name": "body", "type": "bytes", "desc": "透传/写模式数据域(未混淆 hex)"},
                        {"name": "with_fl", "type": "bool"},
                        {"name": "cmd_override", "type": "int"},
                    ],
                }
            raise ValueError(f"未知依瓦645 模板：{key}（可用 list_frame_commands 查询）")

        if idx == 14:
            import csg_uplink_frame_gen as U

            tpls = U.templates()
            t = _find_uplink_template(tpls, command)
            return {
                "ok": True, "protocol": idx, "command": str(command),
                "name": t.get("name", ""), "afn": t.get("afn"), "afn_name": t.get("afn_name", ""),
                "template_bodies": _json_safe(t.get("bodies", [])),
                "fields": [
                    {"name": "bodies", "type": "list", "desc": "[{da1,da2,di,content(hex)}] 覆盖模板信息体"},
                    {"name": "info", "type": "bytes", "desc": "信息体区原始 hex（给了就不按 bodies 拼）"},
                ],
                "address_params": ["a1(终端地址 6 位 hex)", "a2(终端地址数值)", "a3", "dir_up", "prm", "con", "pseq", "fir", "fin", "tpv", "fcb", "fcv", "c"],
            }

        if idx == 9:
            import csg_new_gen_frame_gen as C

            key = str(command or "").strip()
            if key == "link":
                from csg_link_frame_gen import LinkFrameConfig
                import dataclasses

                return {
                    "ok": True, "protocol": idx, "command": "link",
                    "name": "协议9 链路层组帧（LinkFrameConfig → MPDU）",
                    "fields": [
                        {"name": f.name, "type": str(f.type), "default": _json_safe(f.default)}
                        for f in dataclasses.fields(LinkFrameConfig)
                    ],
                }
            mode = C.mode_by_key(key)
            if mode is None:
                raise ValueError(f"未知协议9 组帧模式：{key}（可用 list_frame_commands 查询）")
            return {
                "ok": True, "protocol": idx, "command": key,
                "name": mode.name, "group": mode.group,
                "template": {"test_id": mode.test_id, "ext_id": mode.ext_id},
                "fields": [
                    {"name": f.name, "label": f.label, "kind": f.kind,
                     "default": _json_safe(f.default), "help": f.help,
                     **({"choices": [{"value": _json_safe(k), "label": v} for k, v in f.choices]}
                        if f.choices else {})}
                    for f in mode.fields
                ],
                "extra_params": [
                    "layer(app/business/bdu/ed/mpdu)",
                    "msg_port", "msg_id",
                    "header(业务头字典: frame_type,direction,prm,response,extension,priority,reserved,service_id,app_version,frame_seq,ext_data)",
                    "ed(ED封装字典: wrapper,physical_channel,timestamp,pb_count,pb_len,ctrl1,ctrl2,cs_mode)",
                ],
            }

        if idx == 15:
            return {
                "ok": True, "protocol": idx, "command": str(command or "").strip(),
                "name": f"Modbus 功能码 {str(command or '').strip().upper()}",
                "fields": [
                    {"name": "mode", "type": "string", "default": "rtu", "desc": "rtu / tcp"},
                    {"name": "slave", "type": "uint8", "default": 1, "desc": "从站地址"},
                    {"name": "tx_id", "type": "uint16", "default": 1, "desc": "TCP 事务号"},
                    {"name": "address", "type": "uint16", "default": 0, "desc": "起始地址"},
                    {"name": "quantity", "type": "uint16", "default": 1, "desc": "数量（01/02/03/04）"},
                    {"name": "value", "type": "uint16", "desc": "写入值（05/06）"},
                    {"name": "values", "type": "list", "desc": "多寄存器值 / 多线圈 0-1 列表（0F/10）"},
                    {"name": "data_hex", "type": "bytes", "desc": "原始数据字节 hex（0F/10，覆盖 values）"},
                    {"name": "pdu_hex", "type": "bytes", "desc": "完整 PDU hex（自定义功能码）"},
                ],
            }
    except Exception as exc:  # noqa: BLE001 - 参数错误需要可读返回
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "protocol": idx, "command": command}

    return {"ok": False, "error": f"协议[{idx}] 暂无命令 schema"}


def _find_uplink_template(tpls: List[dict], command: Any) -> dict:
    text = str(command if command is not None else "").strip()
    if text.startswith("tpl:"):
        idx = int(text.split(":", 1)[1])
        if 0 <= idx < len(tpls):
            return tpls[idx]
        raise ValueError(f"模板序号越界：{command!r}（共 {len(tpls)} 条）")
    if text.isdigit() and 0 <= int(text) < len(tpls):
        return tpls[int(text)]
    for t in tpls:
        if t.get("name") == text:
            return t
    for t in tpls:
        if text and text in str(t.get("name", "")):
            return t
    raise ValueError(f"未知南网上行模板：{command!r}（可用 list_frame_commands 查询，或传 afn）")


# ══════════════════════════════════════════════════════════════════════
# 组帧 - 各协议实现
# ══════════════════════════════════════════════════════════════════════


def _gen_south(command: Any, params: Dict[str, Any]) -> bytes:
    from send_frame_lib import ProtocolFrameGenerator, DI_FIELD_SCHEMA

    key = _di_key_from_command(command)
    if key not in DI_FIELD_SCHEMA:
        raise ValueError(f"未知 DI：{_hex_spaced(bytes(key))}（可用 list_frame_commands(protocol=0) 查询）")
    reserved = {"src_addr", "dst_addr", "dir_flag", "prm", "add_flag", "fields", "verify"}
    fields = params.get("fields")
    if fields is None:
        fields = {k: v for k, v in params.items() if k not in reserved}
    src = parse_hex_text(params.get("src_addr", "000000000000"))[0]
    dst = parse_hex_text(params.get("dst_addr", "000000000000"))[0]
    if len(src) != 6 or len(dst) != 6:
        raise ValueError("src_addr / dst_addr 必须是 6 字节（12 个 hex 字符）")
    gen = ProtocolFrameGenerator()
    return gen.generate_frame(
        key,
        dict(fields or {}),
        src_addr=src,
        dst_addr=dst,
        dir_flag=_as_int(params.get("dir_flag", 0)),
        prm=_as_int(params.get("prm", 1)),
        add_flag=_as_int(params.get("add_flag", 0)),
    )


def _gen_645(command: Any, params: Dict[str, Any]) -> bytes:
    from dlt645_frame_gen import DLT645FrameGenerator

    key = _parse_645_command(command)
    reserved = {"addr", "address", "fields", "verify"}
    fields = params.get("fields")
    if fields is None:
        fields = {k: v for k, v in params.items() if k not in reserved}
    fields = {str(k): ("" if v is None else str(v) if not isinstance(v, str) else v)
              for k, v in dict(fields or {}).items()}
    addr = params.get("addr", params.get("address", None))
    if addr in ("", None):
        addr = None
    if addr is not None:
        addr = str(addr)
    gen = DLT645FrameGenerator()
    return gen.generate_frame(key, fields, addr=addr)


def _gen_gdw(command: Any, params: Dict[str, Any]) -> bytes:
    from gdw_send_frame_lib import GDWFrameGenerator

    left, right = _parse_pair_command(command)
    afn, fn = _as_int(left), _as_int(right)
    info_defaults: Dict[str, Any] = {
        "dir": 0, "prm": 1, "通信方式": 0, "路由标识": 0, "附属节点标识": 0,
        "通信模块标识": 0, "冲突检测": 0, "中继级别": 0, "纠错编码标识": 0,
        "信道标识": 0, "预计应答字节数": 0, "通信速率": 0, "速率单位标识": 0,
        "报文序列号": 0,
    }
    info_in = params.get("info") or params.get("info_config") or params.get("info_domain") or {}
    if isinstance(info_in, dict):
        for k, v in info_in.items():
            info_defaults[str(k)] = _as_int(v) if not isinstance(v, bool) else int(v)

    reserved = {"src_addr", "dst_addr", "relay_addrs", "info", "info_config",
                "info_domain", "extra_data", "fields", "verify"}
    fields = params.get("fields")
    if fields is None:
        fields = {k: v for k, v in params.items() if k not in reserved}
    field_values = dict(fields or {})
    gen = GDWFrameGenerator()
    schema = gen.get_schema(afn, fn) or {}
    # 下行命令的 Schema 默认值必须落进数据单元：例如 240:62 的「保留(2B)=0x0000」。
    # 上行命令的数据单元由 extra_data 提供，不能套用下行字段默认值。
    if str(schema.get("direction") or "").lower() != "up":
        for field in schema.get("fields", []):
            fname = field.get("name")
            if fname and "default" in field and fname not in field_values:
                field_values[fname] = field.get("default")

    src = re.sub(r"\s", "", str(params.get("src_addr", "000000000000")))
    dst = re.sub(r"\s", "", str(params.get("dst_addr", "000000000000")))
    relay = params.get("relay_addrs") or params.get("relays") or []
    if isinstance(relay, str):
        relay = [x for x in re.split(r"[\s,;，；]+", relay) if x]
    extra = _coerce_bytes(params.get("extra_data", b""))

    return gen.generate_frame(
        afn, fn, field_values, info_defaults,
        src_addr=src, dst_addr=dst, relay_addrs=list(relay), extra_data=extra,
    )


def _parse_698_fields(schema: Dict[str, Any], user_fields: Dict[str, Any]) -> Dict[str, Any]:
    values: Dict[str, Any] = {}
    numeric_types = {"uint8", "uint16", "uint32", "enum", "piid", "oi", "int", "uint64"}
    for f in schema.get("fields", []):
        name = f.get("name", "")
        if not name:
            continue
        if name in user_fields:
            val = user_fields[name]
        else:
            val = f.get("default", "")
        ftype = str(f.get("type", ""))
        if ftype in numeric_types:
            try:
                val = _as_int(val, 0)
            except ValueError:
                pass
        elif ftype in ("bytes", "oad_list", "oad", "omd", "octet-string"):
            if isinstance(val, str):
                val = val.strip()
        values[name] = val
    # 用户额外字段（schema 未列出的）原样追加
    for k, v in user_fields.items():
        if k not in values:
            values[k] = v
    return values


def _build_698_sa(params: Dict[str, Any]) -> bytes:
    if params.get("sa") not in (None, ""):
        return parse_hex_text(params["sa"])[0]
    if _as_bool(params.get("sa_broadcast", False)):
        return b"\xAA"
    raw = params.get("sa_raw")
    if raw in (None, ""):
        # 默认：特征字节 0x05（地址长度 6）+ 6 字节地址 000000000001（书写序 → 自动逆序）
        raw, addr_len = "000000000001", 6
    else:
        addr_len = _as_int(params.get("sa_len", 0), 0)
        addr_bytes_tmp = parse_hex_text(raw)[0]
        if addr_len <= 0:
            addr_len = len(addr_bytes_tmp) or 6
    addr_bytes = parse_hex_text(raw)[0]
    if len(addr_bytes) < addr_len:
        addr_bytes = addr_bytes + b"\x00" * (addr_len - len(addr_bytes))
    elif len(addr_bytes) > addr_len:
        addr_bytes = addr_bytes[:addr_len]
    addr_type = _as_int(params.get("sa_addr_type", 0)) & 0x03
    logic_addr = _as_int(params.get("sa_logic_addr", 0)) & 0x03
    feature = (addr_type << 6) | (logic_addr << 4) | ((addr_len - 1) & 0x0F)
    return bytes([feature]) + addr_bytes[::-1]


def _gen_698(command: Any, params: Dict[str, Any]) -> bytes:
    from dl_t698_45_frame_gen import DLT69845FrameGenerator
    from dl_t698_45_frame_schema import DLT69845_FIELD_SCHEMA

    apdu_type, sub_type = _parse_pair_command(command)
    schema = DLT69845_FIELD_SCHEMA.get((apdu_type, sub_type))
    if schema is None:
        raise ValueError(
            f"未知 698 APDU 命令：{apdu_type}/{sub_type}（可用 list_frame_commands(protocol=8) 查询）"
        )
    reserved = {"sa", "sa_raw", "sa_len", "sa_addr_type", "sa_logic_addr", "sa_broadcast",
                "ca", "dir_bit", "prm_bit", "seg_bit", "sc_bit", "func_code", "fields", "verify"}
    user_fields = params.get("fields")
    if user_fields is None:
        user_fields = {k: v for k, v in params.items() if k not in reserved}
    values = _parse_698_fields(schema, dict(user_fields or {}))

    sa = _build_698_sa(params)
    ca = _as_int(params.get("ca", 0)) & 0xFF
    func_code = params.get("func_code")
    if func_code in (None, ""):
        func_code = 1 if apdu_type == "LINK-Request" else 3

    gen = DLT69845FrameGenerator()
    return gen.generate_frame(
        apdu_type, sub_type, values,
        sa=sa, ca=ca,
        dir_bit=_as_int(params.get("dir_bit", 0)),
        prm_bit=_as_int(params.get("prm_bit", 1)),
        seg_bit=_as_int(params.get("seg_bit", 0)),
        sc_bit=_as_int(params.get("sc_bit", 0)),
        func_code=_as_int(func_code),
    )


def _gen_modular(command: Any, params: Dict[str, Any]) -> bytes:
    import modular_iface_frame_gen as M

    key = str(command or "").strip()
    if key.lower() in ("raw", "info", "frame", "custom"):
        data_hex = params.get("data_hex", params.get("data", ""))
        if data_hex in (None, ""):
            raise ValueError("raw 模式必须提供 data_hex（数据域十六进制）")
        return M.build_frame(
            _coerce_bytes(data_hex),
            dir_bit=_as_int(params.get("dir_bit", 0)),
            prm=_as_int(params.get("prm", 1)),
            func=_as_int(params.get("func", M.CTRL_INFO)),
            fid=_as_int(params.get("fid", 0)),
        )
    keys = M.template_keys()
    if key not in keys:
        raise ValueError(f"未知模组化模板：{key}（可选：{', '.join(keys)}）")
    return M.build_from_template(key, fid=_as_int(params.get("fid", 0)))


def _gen_yw645(command: Any, params: Dict[str, Any]) -> bytes:
    import yw645_frame_gen as Y

    key = str(command or "").strip()
    keys = Y.template_keys()
    if key not in keys and key.isdigit():
        i = int(key)
        if 0 <= i < len(keys):
            key = keys[i]
    pass_keys = ("mode", "items", "body", "with_fl", "cmd_override")
    kwargs = {k: params[k] for k in pass_keys if k in params and params[k] is not None}
    if "body" in kwargs and isinstance(kwargs["body"], str):
        kwargs["body"] = _coerce_bytes(kwargs["body"])
    addr = params.get("addr", params.get("address"))
    if key in keys:
        return Y.build_from_template(key, addr=addr, **kwargs)
    if key in ("custom", "frame", "raw", ""):
        if "mode" not in kwargs:
            raise ValueError("自定义组帧需要 params.mode（模式键）")
        if not addr:
            raise ValueError("自定义组帧需要 params.addr（12 位表号）")
        return Y.build_frame(addr=addr, **kwargs)
    raise ValueError(f"未知依瓦645 模板：{key}（可选：{', '.join(keys)} 或 'custom'）")


def _gen_count_fields(params: Dict[str, Any], reserved: Iterable[str]) -> Dict[str, Any]:
    res = set(reserved) | {"fields", "verify"}
    fields = params.get("fields")
    if isinstance(fields, dict):
        return fields
    return {k: v for k, v in params.items() if k not in res}


def _gen_csg_uplink(command: Any, params: Dict[str, Any]) -> bytes:
    import csg_uplink_frame_gen as U

    tpl = None
    if command not in (None, "", "custom", "frame"):
        try:
            tpl = _find_uplink_template(U.templates(), command)
        except ValueError:
            if not params.get("afn"):
                raise

    afn_raw = params.get("afn", tpl.get("afn") if tpl else None)
    if afn_raw is None:
        raise ValueError("需要 command（模板）或 params.afn")
    afn = _as_int(afn_raw)

    bodies_in = params.get("bodies")
    if bodies_in is None and tpl is not None and "info" not in params and "info_hex" not in params:
        bodies_in = tpl.get("bodies") or []

    bodies = None
    if bodies_in is not None and ("info" not in params and "info_hex" not in params):
        bodies = []
        for b in bodies_in:
            if not isinstance(b, dict):
                raise ValueError(f"bodies 项必须是对象：{b!r}")
            content = b.get("content", "")
            bodies.append(U.InfoBody(
                da1=_as_int(b.get("da1", 0)),
                da2=_as_int(b.get("da2", 0)),
                di=str(b.get("di", "E0000000")),
                content=_coerce_bytes(content) if content not in (None, "") else b"",
            ))

    info = b""
    if "info" in params or "info_hex" in params:
        info = _coerce_bytes(params.get("info", params.get("info_hex")))

    kwargs: Dict[str, Any] = {
        "afn": afn, "bodies": bodies, "info": info,
        "a1": str(params.get("a1", "000000")),
        "a2": _as_int(params.get("a2", 1)),
        "a3": _as_int(params.get("a3", 0)),
        "dir_up": _as_bool(params.get("dir_up", False)),
        "prm": _as_int(params.get("prm", 1)),
        "fcb": _as_int(params.get("fcb", 0)),
        "fcv": _as_int(params.get("fcv", 0)),
        "con": _as_bool(params.get("con", False)),
        "pseq": _as_int(params.get("pseq", 0)),
        "fir": _as_int(params.get("fir", 1)),
        "fin": _as_int(params.get("fin", 1)),
        "tpv": _as_int(params.get("tpv", 0)),
    }
    if params.get("c") not in (None, ""):
        kwargs["c"] = _as_int(params["c"])
    return U.build_frame(**kwargs)


def _gen_csg_link(params: Dict[str, Any]) -> bytes:
    import dataclasses

    from csg_link_frame_gen import LinkFrameConfig, build_link_frame

    valid = {f.name for f in dataclasses.fields(LinkFrameConfig)}
    cfg_kwargs: Dict[str, Any] = {}
    for k, v in params.items():
        if k not in valid:
            continue
        cfg_kwargs[k] = v
    for name in ("beacon_payload", "dest_mac", "msdu_dest_mac", "msdu_src_mac", "msdu_payload"):
        if name in cfg_kwargs:
            cfg_kwargs[name] = _coerce_bytes(cfg_kwargs[name])
    if "sack_snr_ru" in cfg_kwargs and isinstance(cfg_kwargs["sack_snr_ru"], list):
        cfg_kwargs["sack_snr_ru"] = tuple(_as_int(x) for x in cfg_kwargs["sack_snr_ru"])
    for int_key in ("delimiter_type", "std_version", "access_indicator", "snid", "fc_reserved",
                    "src_tei", "dest_tei", "link_id", "streams", "tf_symbols_cfg", "pl_band",
                    "tf_ext_band", "bitloading", "frame_len_10us", "tei_filter", "retransmit",
                    "symbol_count", "ext_cmt_index", "multi_site", "beacon_timestamp",
                    "beacon_cycle", "beacon_phase", "sack_rx_result", "sack_rx_status",
                    "sack_rx_pb_count", "sack_snr_type", "sack_snr_value", "sack_ext_type",
                    "pb_count", "pb_total", "pb_seq_start", "pb_agg_flag", "mac_header_type",
                    "mac_version", "tx_seq", "reboot_count", "hop_count", "broadcast_dir",
                    "send_type", "max_send", "msdu_seq", "vlan", "msdu_type"):
        if int_key in cfg_kwargs and cfg_kwargs[int_key] is not None:
            cfg_kwargs[int_key] = _as_int(cfg_kwargs[int_key])

    cfg = LinkFrameConfig(**cfg_kwargs)
    result = build_link_frame(cfg)
    layer = str(params.get("layer", "mpdu") or "mpdu").strip().lower()
    return result.layer_bytes(layer)


def _gen_csg_app(command: Any, params: Dict[str, Any]) -> bytes:
    import csg_new_gen_frame_gen as C

    mode = C.mode_by_key(str(command or "").strip())
    if mode is None:
        raise ValueError(
            f"未知协议9 组帧模式：{command!r}（可用 list_frame_commands(protocol=9) 查询；链路层组帧用 command='link'）"
        )
    mode_fields = {f.name: f for f in mode.fields}
    user = dict(params.get("fields") or {})
    for k, v in params.items():
        if k in mode_fields and k not in user:
            user[k] = v

    mode_params: Dict[str, Any] = {}
    for fname, fdef in mode_fields.items():
        val = user.get(fname, fdef.default)
        if fdef.kind == "bytes":
            val = _coerce_bytes(val) if val not in (None, "", b"") else b""
        elif fdef.kind == "int":
            val = _as_int(val, int(fdef.default) if isinstance(fdef.default, (int, float)) else 0)
        mode_params[fname] = val
    # 模式未声明但用户显式给的其它字段原样带入（让底层报错→提示）
    for k, v in user.items():
        if k not in mode_params:
            mode_params[k] = v

    header = None
    if isinstance(params.get("header"), dict):
        allowed_h = {
            "frame_type", "direction", "prm", "response", "extension", "priority",
            "reserved", "service_id", "app_version", "frame_seq", "ext_data",
        }
        h_kwargs = {k: v for k, v in params["header"].items() if k in allowed_h}
        for kh in ("frame_type", "direction", "prm", "response", "extension",
                   "priority", "reserved", "service_id", "app_version", "frame_seq"):
            if kh in h_kwargs:
                h_kwargs[kh] = _as_int(h_kwargs[kh])
        if "ext_data" in h_kwargs:
            h_kwargs["ext_data"] = _coerce_bytes(h_kwargs["ext_data"])
        header = C.BusinessHeader(**h_kwargs)

    ed = None
    if isinstance(params.get("ed"), dict):
        ed = dict(params["ed"])
        for ek in ("physical_channel", "timestamp", "pb_count", "pb_len", "ctrl1", "ctrl2"):
            if ek in ed and ed[ek] is not None:
                ed[ek] = _as_int(ed[ek])

    result = C.build_frame_from_mode(
        mode.key,
        mode_params,
        msg_port=_as_int(params.get("msg_port", C.MSG_PORT_MANAGE)),
        msg_id=_as_int(params.get("msg_id", C.MSG_ID_CCO_STA)),
        header=header,
        ed=ed,
    )
    layer = str(params.get("layer", "app") or "app").strip().lower()
    return bytes.fromhex(result.hex(layer).replace(" ", ""))


def _gen_modbus(command: Any, params: Dict[str, Any]) -> bytes:
    """Modbus RTU/TCP 组帧（01/02/03/04/05/06/0F/10 或 pdu_hex 自定义）。"""
    import modbus_core

    func_raw = command
    if func_raw in (None, ""):
        func_raw = params.get("function") or params.get("func")
    if isinstance(func_raw, str):
        func_str = func_raw.strip().lower()
        try:
            func = int(func_str, 16) if not func_str.startswith("0x") else int(func_str, 16)
        except ValueError:
            func = int(func_str, 0)
    else:
        func = int(func_raw or 0)
    func &= 0xFF

    mode = str(params.get("mode", "rtu")).strip().lower()
    slave = _as_int(params.get("slave", params.get("unit_id", 1))) & 0xFF
    tx_id = _as_int(params.get("tx_id", 1)) & 0xFFFF
    address = _as_int(params.get("address", params.get("start", 0))) & 0xFFFF

    if params.get("pdu_hex"):
        pdu = _coerce_bytes(params["pdu_hex"])
        if not pdu:
            raise ValueError("pdu_hex 为空")
        if pdu[0] != func:
            func = pdu[0]
    elif func in (0x01, 0x02, 0x03, 0x04):
        quantity = _as_int(params.get("quantity", params.get("count", 1))) & 0xFFFF
        pdu = bytes([func]) + address.to_bytes(2, "big") + quantity.to_bytes(2, "big")
    elif func == 0x05:
        if "value" not in params and "coil" not in params:
            raise ValueError("功能码 05 需要 params.value（0/1 或 0xFF00）")
        raw_val = params.get("value", params.get("coil"))
        if isinstance(raw_val, bool) or str(raw_val).strip().lower() in ("true", "false", "on", "off"):
            v = 0xFF00 if _as_bool(raw_val) else 0x0000
        else:
            n = _as_int(raw_val)
            v = 0xFF00 if n not in (0xFF00, 0x0000) and n else n
        pdu = bytes([func]) + address.to_bytes(2, "big") + (v & 0xFFFF).to_bytes(2, "big")
    elif func == 0x06:
        if "value" not in params:
            raise ValueError("功能码 06 需要 params.value（16 位寄存器值）")
        v = _as_int(params["value"]) & 0xFFFF
        pdu = bytes([func]) + address.to_bytes(2, "big") + v.to_bytes(2, "big")
    elif func == 0x0F:
        if params.get("data_hex"):
            data = _coerce_bytes(params["data_hex"])
        else:
            values = params.get("values") or []
            if not isinstance(values, (list, tuple)):
                raise ValueError("功能码 0F 需要 params.values 列表")
            byte_count = (len(values) + 7) // 8
            buf = bytearray(byte_count)
            for i, v in enumerate(values):
                if _as_bool(v):
                    buf[i // 8] |= 1 << (i % 8)
            data = bytes(buf)
        if not data:
            raise ValueError("功能码 0F 需要 params.values 或 data_hex")
        quantity = _as_int(params.get("quantity", len(params.get("values") or []) or 0))
        if not quantity and params.get("data_hex"):
            quantity = len(_coerce_bytes(params["data_hex"])) * 8
        pdu = bytes([func]) + address.to_bytes(2, "big") + quantity.to_bytes(2, "big") + bytes([len(data)]) + data
    elif func == 0x10:
        if params.get("data_hex"):
            data = _coerce_bytes(params["data_hex"])
        else:
            values = params.get("values") or []
            if not isinstance(values, (list, tuple)) or not values:
                raise ValueError("功能码 10 需要 params.values 列表或 data_hex")
            data = b"".join((_as_int(v) & 0xFFFF).to_bytes(2, "big") for v in values)
        if len(data) % 2 != 0:
            raise ValueError(f"功能码 10 的数据字节数必须为偶数：{len(data)}")
        quantity = _as_int(params.get("quantity", len(data) // 2))
        pdu = bytes([func]) + address.to_bytes(2, "big") + quantity.to_bytes(2, "big") + bytes([len(data)]) + data
    else:
        raise ValueError(f"未支持/未提供参数的 Modbus 功能码：0x{func:02X}（自定义请用 params.pdu_hex）")

    if mode in ("tcp", "rtu_tcp", "tcp/ip"):
        mbap = (
            tx_id.to_bytes(2, "big")
            + (0).to_bytes(2, "big")
            + (1 + len(pdu)).to_bytes(2, "big")
            + bytes([slave])
        )
        return mbap + pdu
    crc = modbus_core.crc16(bytes([slave]) + pdu)
    return bytes([slave]) + pdu + crc.to_bytes(2, "little")


def generate_frame(
    protocol: Any,
    command: str,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """按协议与命令组帧。

    ``params`` 为该协议组帧参数（字段值见 get_frame_command_schema）。
    生成后默认再解析一遍做自检（``params.verify=False`` 可关闭）。
    """
    try:
        idx = resolve_protocol(protocol)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    meta = _proto_meta(idx)
    if idx not in _FRAME_GEN_CAPABLE:
        return {"ok": False,
                "error": f"协议[{idx}] {meta['name']} 暂不支持组帧（支持：{sorted(_FRAME_GEN_CAPABLE)}）",
                "protocol": idx}
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return {"ok": False, "error": "params 必须是对象（字典）", "protocol": idx}
    params = dict(params)

    cmd_text = "" if command is None else str(command).strip()
    try:
        if idx == 0:
            frame = _gen_south(command, params)
        elif idx == 6:
            frame = _gen_645(command, params)
            cmd_text = "%s:%02X" % _parse_645_command(command)
        elif idx == 7:
            frame = _gen_gdw(command, params)
        elif idx == 8:
            frame = _gen_698(command, params)
        elif idx == 12:
            frame = _gen_modular(command, params)
        elif idx == 13:
            frame = _gen_yw645(command, params)
        elif idx == 14:
            frame = _gen_csg_uplink(command, params)
        elif idx == 9:
            if cmd_text.lower() == "link":
                # command='link' 时允许把配置直接平铺在 params，或放在 params.link_cfg
                link_params = params.get("link_cfg") if isinstance(params.get("link_cfg"), dict) else params
                frame = _gen_csg_link(link_params)
            else:
                frame = _gen_csg_app(command, params)
        elif idx == 15:
            frame = _gen_modbus(command, params)
        else:  # pragma: no cover - 已由 _FRAME_GEN_CAPABLE 拦截
            raise ValueError(f"协议[{idx}] 暂不支持组帧")
    except Exception as exc:  # noqa: BLE001 - 组帧错误需回给调用方
        return {
            "ok": False,
            "error": f"组帧失败：{type(exc).__name__}: {exc}",
            "protocol": idx,
            "protocol_name": meta["name"],
            "command": cmd_text,
        }

    hex_str = _hex_spaced(frame)
    out: Dict[str, Any] = {
        "ok": True,
        "protocol": idx,
        "protocol_name": meta["name"],
        "command": cmd_text or ("" if command is None else str(command)),
        "frame_hex": hex_str,
        "frame_bytes": len(frame),
    }
    if _as_bool(params.get("verify", True)):
        try:
            check = parse_frame(hex_str, idx, include_rows=False)
            out["verification"] = {
                "status": check.get("status"),
                "frame_type": check.get("frame_type"),
                "summary": check.get("summary"),
                "row_count": check.get("row_count"),
            }
        except Exception as exc:  # noqa: BLE001
            out["verification"] = {"error": f"{type(exc).__name__}: {exc}"}
    return out


# ══════════════════════════════════════════════════════════════════════
# 地址替换（复用 frame_addr_fix）
# ══════════════════════════════════════════════════════════════════════


def replace_frame_address(frame_hex: Any, protocol: Any, addresses: Dict[str, Any]) -> Dict[str, Any]:
    """替换报文中的地址并重算校验和（支持协议 0/6/7/8/13/14）。"""
    try:
        idx = resolve_protocol(protocol)
        data, clean = parse_hex_text(frame_hex)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    import frame_addr_fix

    if not frame_addr_fix.is_supported(idx):
        fields = [
            {"key": f.key, "label": f.label, "hint": f.hint}
            for f in frame_addr_fix.fields_for(idx)
        ]
        return {
            "ok": False,
            "error": f"协议[{idx}] 暂不支持地址替换（支持：{sorted(frame_addr_fix.SUPPORTED_PROTOCOLS)}）",
            "supported_fields": fields,
        }

    values = {str(k): str(v) for k, v in dict(addresses or {}).items() if v is not None}
    result = frame_addr_fix.apply(data, idx, values)
    if not result.ok:
        return {"ok": False, "error": result.error or "地址替换失败",
                "protocol": idx, "fields": [
                    {"key": f.key, "label": f.label, "hint": f.hint}
                    for f in frame_addr_fix.fields_for(idx)
                ]}
    new_hex = _hex_spaced(result.frame)
    out = {
        "ok": True,
        "protocol": idx,
        "protocol_name": _proto_meta(idx)["name"],
        "frame_hex": new_hex,
        "source_hex": _hex_spaced(data),
        "changed": new_hex != _hex_spaced(data),
        "notes": list(result.notes),
    }
    try:
        out["validation"] = validate_frame(new_hex, idx).get("valid")
    except Exception:
        pass
    return out


# ══════════════════════════════════════════════════════════════════════
# 字典查询（DI / OI / AFN…）
# ══════════════════════════════════════════════════════════════════════


@lru_cache(maxsize=1)
def _dlt645_lookup():
    from dlt645_di_lookup import DLT645DILookup

    return DLT645DILookup()


def _overlay_dict_item(idx: int, item: Dict[str, Any]) -> Dict[str, Any]:
    code = str(item.get("code") or "").strip()
    name = str(item.get("name") or "")
    desc = str(item.get("desc") or "")
    base = {
        "name": name,
        "description": desc,
        "source": item.get("source") or "",
        "overlay_id": item.get("overlay_id") or "",
    }
    if idx == 6:
        base.update({
            "di": code, "unit": str(item.get("unit") or ""), "data_type": "",
            "desc": desc, "is_custom": True, "kind": "DLT645 DI（overlay）",
        })
    elif idx == 8:
        oi = code.upper() if code.upper().startswith("0X") else f"0x{code}"
        base.update({"oi": oi, "kind": "698 OI（overlay）"})
    elif idx == 0:
        base.update({
            "di": code, "direction": "", "field_count": 0,
            "kind": "南网 DI（overlay）",
        })
    elif idx == 7:
        base["kind"] = "国网 AFN·Fn（overlay）"
        parts = re.split(r"[:：]", code)
        if len(parts) == 2:
            try:
                afn = int(parts[0], 0)
                fn = int(parts[1], 0)
                base.update({"id": f"{afn}:{fn}", "afn": afn, "fn": fn, "code": code})
            except ValueError:
                base["code"] = code
        else:
            base["code"] = code
    elif idx == 14:
        base.update({"di": code, "appx": "", "kind": "南网上行 DI（overlay）"})
    else:
        base.update({"code": code, "kind": "overlay"})
    return base


def _dict_dedupe_key(item: Dict[str, Any]) -> str:
    for key in ("oi", "di", "id", "code"):
        if item.get(key) not in (None, ""):
            return f"{key}:{str(item.get(key)).strip().lower()}"
    return f"name:{str(item.get('name') or '').strip().lower()}"


def lookup_dictionary(protocol: Any, keyword: str, limit: int = 50) -> Dict[str, Any]:
    """按协议查询字典（645 DI / 698 OI / 南网 DI / 国网 AFN·Fn / 南网上行 DI）。

    同时合并 active overlay 中的 dictionary 条目（``kind`` 带「overlay」字样）。
    """
    try:
        idx = resolve_protocol(protocol)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    kw = str(keyword or "").strip()
    limit_n = max(1, int(limit or 50))
    items: List[Dict[str, Any]] = []
    supported = True

    if idx == 6:
        lookup = _dlt645_lookup()
        for di_code, name, unit, data_type, desc, is_custom in lookup.search(kw)[:limit_n]:
            items.append({
                "di": di_code, "name": name, "unit": unit,
                "data_type": data_type, "desc": desc, "is_custom": bool(is_custom),
                "kind": "DLT645 DI",
            })
        total = len(lookup.search(kw))
    elif idx == 8:
        from dl_t698_45_oi_lookup import OILookup

        oi_map = getattr(OILookup, "OI_NAME_MAP", {}) or {}
        kw_u = kw.upper()
        hex_digits = re.sub(r"[^0-9A-F]", "", kw_u)
        for oi, name in oi_map.items():
            oi_hex = f"{oi:04X}"
            if kw_u and not (
                kw_u in name.upper() or kw_u in oi_hex or (hex_digits and oi_hex.startswith(hex_digits))
            ):
                continue
            items.append({"oi": f"0x{oi:04X}", "name": name, "kind": "698 OI"})
            if len(items) >= limit_n:
                break
        total = len(items)
    elif idx == 0:
        from send_frame_lib import DI_FIELD_SCHEMA

        kw_u = kw.upper()
        for di_key, schema in DI_FIELD_SCHEMA.items():
            di_hex = "".join(f"{b:02X}" for b in di_key)
            name = schema.get("name", "")
            if kw_u and not (kw_u in di_hex or kw_u in name.upper()):
                continue
            items.append({
                "di": di_hex, "name": name, "direction": schema.get("direction", ""),
                "field_count": len(schema.get("fields", [])), "kind": "南网 DI",
            })
            if len(items) >= limit_n:
                break
        total = len(items)
    elif idx == 7:
        from gdw_send_frame_lib import GDWFrameGenerator

        gen = GDWFrameGenerator()
        scored: List[Tuple[int, Dict[str, Any]]] = []
        for afn, fn, name in gen.get_supported_afn_fn():
            schema = gen.get_schema(afn, fn) or {}
            aliases = list(schema.get("aliases") or [])
            priority = _as_int(schema.get("priority"), 0)
            cmd_id = f"{afn}:{fn}"
            id_text = f"{cmd_id} {afn:02X}:{fn:02X} AFN={afn:02X}H F{fn} F{fn:02X}"
            score = _search_score(
                kw,
                id_text=id_text,
                name=name,
                aliases=aliases,
                priority=priority,
            )
            if kw and score <= 0:
                continue
            item: Dict[str, Any] = {
                "id": cmd_id, "afn": afn, "fn": fn, "name": name,
                "kind": "国网 AFN·Fn",
            }
            if aliases:
                item["aliases"] = aliases
            if priority:
                item["priority"] = priority
            scored.append((score, item))
        if kw:
            scored.sort(key=lambda pair: (-pair[0], pair[1].get("afn", 0), pair[1].get("fn", 0)))
        total = len(scored)
        items = [item for _score, item in scored[:limit_n]]
    elif idx == 14:
        import csg_uplink_di as DI

        for e in DI.search_di(kw, limit=limit_n):
            items.append({
                "di": e.get("di"), "name": e.get("name", ""),
                "appx": e.get("appx", ""), "kind": "南网上行 DI",
            })
        total = len(items)
    else:
        supported = False
        total = 0

    # active overlay 字典合并（同 code 去重；核心字典优先保留）
    overlay_total = 0
    try:
        overlay_raw = protocol_overlay.apply_dictionary_overlay(idx, kw, limit=limit_n)
    except Exception:
        overlay_raw = []
    seen = {_dict_dedupe_key(it) for it in items}
    for raw in overlay_raw:
        overlay_total += 1
        item = _overlay_dict_item(idx, raw)
        key = _dict_dedupe_key(item)
        if key in seen:
            continue
        if len(items) < limit_n:
            seen.add(key)
            items.append(item)
    total += overlay_total

    if not items and not supported:
        return {
            "ok": False,
            "error": f"协议[{idx}] 暂无字典查询（可用：0/6/7/8/14；或其 list_frame_commands 查命令）",
            "protocol": idx,
        }

    return {
        "ok": True,
        "protocol": idx,
        "protocol_name": _proto_meta(idx)["name"],
        "keyword": kw,
        "count": total,
        "items": items,
        "overlay_count": overlay_total,
        "truncated": total > len(items),
    }


# ══════════════════════════════════════════════════════════════════════
# 协议自进化：诊断 / 文档检索 / overlay / 本地解析脚本插件
# ══════════════════════════════════════════════════════════════════════

def _coerce_json_arg(value: Any, name: str) -> Any:
    """MCP 客户端可能把数组/对象作为 JSON 字符串传入；统一解析。"""
    if value is None:
        return None
    if isinstance(value, (dict, list, bool, int, float)):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return json.loads(text)
        except ValueError as exc:
            raise ValueError(f"{name} 不是合法 JSON：{exc}") from exc
    return value


def _optional_protocol(value: Any) -> Optional[int]:
    if value in (None, "", "auto", "自动", "检测"):
        return None
    return resolve_protocol(value)


def _rows_status(rows_dicts: Sequence[Dict[str, Any]]) -> str:
    if not rows_dicts:
        return "失败"
    if any(str(r.get("字段") or "").startswith("❌") for r in rows_dicts):
        return "失败"
    return "成功"


def _match_expect_rows(actual_rows: Sequence[Dict[str, Any]],
                       expect_rows: Any) -> List[str]:
    errors: List[str] = []
    if not expect_rows:
        return errors
    if not isinstance(expect_rows, list):
        return ["expect_rows 必须是数组"]
    for i, exp in enumerate(expect_rows):
        if not isinstance(exp, dict):
            errors.append(f"expect_rows[{i}] 必须是对象")
            continue
        field = str(exp.get("字段", exp.get("field", "")) or "").strip()
        if not field:
            errors.append(f"expect_rows[{i}] 缺少「字段」")
            continue
        candidates = [r for r in actual_rows if str(r.get("字段") or "").strip() == field]
        if not candidates:
            errors.append(f"expect_rows[{i}] 未找到字段「{field}」")
            continue
        matched = False
        for row in candidates:
            ok = True
            for key, alt in (("解析值", "value"), ("原始值", "raw"), ("说明", "desc")):
                if key in exp:
                    if str(exp[key]) != str(row.get(key, "")):
                        ok = False
                        break
                elif alt in exp:
                    if str(exp[alt]) != str(row.get(key, "")):
                        ok = False
                        break
            if ok:
                for key, alt in (("起始偏移", "start"), ("结束偏移", "end")):
                    val = exp.get(key, exp.get(alt))
                    if val is not None:
                        try:
                            if int(val) != row.get(key):
                                ok = False
                                break
                        except (TypeError, ValueError):
                            ok = False
                            break
            if ok:
                matched = True
                break
        if not matched:
            errors.append(
                f"expect_rows[{i}] 字段「{field}」不匹配：期望 {exp}，实际 {candidates[:2]}"
            )
    return errors


def _corpus_frames(index: int, limit: int = 100) -> List[Tuple[str, bytes, str]]:
    """读取 test/frames/<parser_key>/*.hex 作为回归语料。"""
    try:
        spec = protocol_registry.get_protocol(index)
        root = Path(__file__).resolve().parent / "test" / "frames" / spec.parser_key
    except Exception:
        return []
    if not root.is_dir():
        return []
    out: List[Tuple[str, bytes, str]] = []
    for path in sorted(root.glob("*.hex")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            data, clean = parse_hex_text(text)
        except Exception:
            continue
        out.append((path.name, data, clean))
        if len(out) >= limit:
            break
    return out


def _uncovered_ranges(data: bytes, rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    intervals: List[Tuple[int, int]] = []
    for row in rows:
        s, e = row.get("起始偏移"), row.get("结束偏移")
        if isinstance(s, int) and isinstance(e, int) and 0 <= s <= e < len(data):
            intervals.append((s, e))
    intervals.sort()
    merged: List[Tuple[int, int]] = []
    for s, e in intervals:
        if merged and s <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    gaps: List[Tuple[int, int]] = []
    cur = 0
    for s, e in merged:
        if s > cur:
            gaps.append((cur, s - 1))
        cur = max(cur, e + 1)
    if cur < len(data):
        gaps.append((cur, len(data) - 1))
    out = []
    for s, e in gaps:
        chunk = data[s:e + 1]
        out.append({
            "start": s,
            "end": e,
            "length": len(chunk),
            "hex": _hex_spaced(chunk[:64]) + (" …" if len(chunk) > 64 else ""),
        })
    return out


def diagnose_frame(frame_hex: Any, protocol: Any = None,
                   parse_level: Optional[str] = None,
                   include_rows: bool = True,
                   max_rows: int = 200) -> Dict[str, Any]:
    """诊断一帧报文：解析结果、校验失败项、未解析字节区间、相关文档与现有 overlay/plugin。

    解析失败或出现未知字段时先调用本工具，再决定是补 overlay、写本地解析脚本，还是
    核对协议/解析级别。只读，不修改任何配置。
    """
    try:
        data, clean = parse_hex_text(frame_hex)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    detected = None
    idx = _optional_protocol(protocol)
    if idx is None:
        det = detect_protocol(clean)
        if det.get("protocol") is None:
            return {
                "ok": False,
                "error": f"无法自动识别协议：{det.get('reason')}；请显式指定 protocol",
                "frame_hex": clean,
                "byte_length": len(data),
                "suggestions": [
                    "先调用 list_protocols 查看协议索引，或显式传 protocol 重试",
                    "若确属新协议，需要先补 protocol_registry/解析器代码（当前 0~15）",
                ],
            }
        idx = int(det["protocol"])
        detected = {"protocol": idx, "reason": det.get("reason", "")}
    try:
        parsed = _parse_bytes(idx, data, parse_level, None, None)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error": f"解析异常：{type(exc).__name__}: {exc}",
            "protocol": idx,
            "frame_hex": clean,
        }
    validation = validate_frame(clean, idx)
    rows_all, _, _ = _rows_to_dicts(parsed["rows"], 0)
    status = parsed["status"]
    uncovered = _uncovered_ranges(data, rows_all)
    failed_checks = [
        c for c in (validation.get("checks") or [])
        if str(c.get("状态") or "").lower() in ("fail", "失败")
    ]
    warn_checks = [
        c for c in (validation.get("checks") or [])
        if str(c.get("状态") or "").lower() in ("warn", "警告")
    ]
    meta = _proto_meta(idx)
    proto_name = meta["name"]
    doc_query = f"{proto_name} 帧格式 字段"
    doc_hits: List[Dict[str, Any]] = []
    if status != "成功" or uncovered or failed_checks:
        try:
            doc_hits = protocol_docs_index.search_protocol_docs(
                doc_query, protocol=idx, limit=3
            ).get("hits", [])
        except Exception:
            doc_hits = []
    try:
        overlays = protocol_overlay.list_overlays(protocol=idx, include_payload=False)
    except Exception:
        overlays = []
    try:
        plugins = protocol_plugin.list_plugins(protocol=idx)
    except Exception:
        plugins = []
    active_overlays = [x for x in overlays if x.get("status") == "active"]
    active_plugins = [x for x in plugins if x.get("status") == "active"]
    suggestions: List[str] = []
    if status == "成功" and not uncovered:
        suggestions.append("解析成功；如个别字段说明为空，可检查 rows 中是否仍有未知字段")
    if failed_checks:
        suggestions.append("校验存在失败项：先核对协议、帧完整性、长度域/校验和算法，不要直接生成规则")
    if uncovered:
        suggestions.append(
            f"存在 {len(uncovered)} 段未解析字节（共 {sum(x['length'] for x in uncovered)} 字节）；"
            "先用 search_protocol_docs 查字段定义，再 propose_overlay 或 propose_parser_plugin"
        )
    if status != "成功" and not uncovered:
        suggestions.append("核心解析器未产出字段：可考虑用 mode=replace 的本地解析脚本，或确认协议/解析级别")
    if not active_overlays and not active_plugins:
        suggestions.append(
            "该协议暂无 active overlay/plugin；候选生成后必须 validate 通过再 promote"
        )
    out: Dict[str, Any] = {
        "ok": True,
        "protocol": idx,
        "protocol_name": proto_name,
        "frame_hex": clean,
        "byte_length": len(data),
        "status": status,
        "summary": parsed["summary"],
        "frame_type": parsed["frame_type"],
        "row_count": len(parsed["rows"]),
        "validation": validation,
        "failed_checks": failed_checks,
        "warn_checks": warn_checks,
        "uncovered": uncovered,
        "doc_query": doc_query,
        "doc_hits": doc_hits,
        "overlays": overlays,
        "plugins": plugins,
        "suggestions": suggestions,
    }
    if detected:
        out["detected"] = detected
    if parsed.get("ed_wrapper"):
        out["ed_wrapper"] = parsed["ed_wrapper"]
    if parsed.get("overlays"):
        out["overlays_applied"] = parsed["overlays"]
    if parsed.get("plugins"):
        out["plugins_applied"] = parsed["plugins"]
    if include_rows:
        rows, truncated, total = _rows_to_dicts(parsed["rows"], max_rows)
        out["rows"] = rows
        out["rows_truncated"] = bool(truncated)
        out["row_count"] = total
    return out


def search_protocol_docs(query: str, protocol: Any = None,
                         limit: int = 5, rebuild: bool = False,
                         strict_protocol: bool = False) -> Dict[str, Any]:
    """检索本地协议文档（Markdown/txt），返回章节、行号、分数与原文片段。"""
    idx = _optional_protocol(protocol)
    try:
        res = protocol_docs_index.search_protocol_docs(
            query, protocol=idx, limit=limit, rebuild=rebuild,
            strict_protocol=strict_protocol,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"检索协议文档失败：{type(exc).__name__}: {exc}"}
    if res.get("ok") and idx is not None:
        res["protocol_name"] = _proto_meta(idx)["name"]
    return res


def get_doc_section(doc_path: str, heading: Optional[str] = None,
                    max_chars: int = 8000) -> Dict[str, Any]:
    """读取协议文档的指定章节（不传 heading 返回整篇，最多 max_chars 字符）。"""
    try:
        return protocol_docs_index.get_doc_section(doc_path, heading=heading, max_chars=max_chars)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"读取文档章节失败：{type(exc).__name__}: {exc}"}


def list_evolution_assets(kind: str = "all", protocol: Any = None,
                          status: Optional[str] = None) -> Dict[str, Any]:
    """列出协议自进化资产（overlay 规则与本地解析脚本插件）。"""
    k = str(kind or "all").strip().lower()
    if k not in ("all", "overlay", "plugin"):
        return {"ok": False, "error": "kind 必须是 all / overlay / plugin"}
    idx = _optional_protocol(protocol)
    overlays: List[Dict[str, Any]] = []
    plugins: List[Dict[str, Any]] = []
    if k in ("all", "overlay"):
        try:
            overlays = protocol_overlay.list_overlays(protocol=idx, status=status)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"读取 overlay 列表失败：{exc}"}
    if k in ("all", "plugin"):
        try:
            plugins = protocol_plugin.list_plugins(protocol=idx, status=status)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"读取插件列表失败：{exc}"}
    return {
        "ok": True,
        "kind": k,
        "protocol": idx,
        "overlay_count": len(overlays),
        "plugin_count": len(plugins),
        "overlays": overlays,
        "plugins": plugins,
    }


def propose_overlay(protocol: Any, name: str, fields: Any = None,
                    dictionary: Any = None, examples: Any = None,
                    match: Any = None, apply_mode: str = "append",
                    detect: Any = None, description: str = "",
                    source_docs: Any = None, confidence: Any = None,
                    id: Optional[str] = None) -> Dict[str, Any]:
    """生成候选 overlay 规则（candidate，不立即生效；需 validate_overlay 验证后 promote）。"""
    idx = _optional_protocol(protocol)
    if idx is None:
        return {"ok": False, "error": "protocol 缺失或非法"}
    try:
        fields_v = _coerce_json_arg(fields, "fields") or []
        dictionary_v = _coerce_json_arg(dictionary, "dictionary") or []
        examples_v = _coerce_json_arg(examples, "examples") or []
        match_v = _coerce_json_arg(match, "match") or {}
        detect_v = _coerce_json_arg(detect, "detect")
        source_docs_v = _coerce_json_arg(source_docs, "source_docs") or []
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    payload = {
        "protocol": idx,
        "name": name,
        "description": description,
        "fields": fields_v,
        "dictionary": dictionary_v,
        "examples": examples_v,
        "match": match_v,
        "apply_mode": apply_mode,
        "source_docs": source_docs_v,
        "confidence": confidence,
    }
    if detect_v is not None:
        payload["detect"] = detect_v
    try:
        saved = protocol_overlay.save_overlay(payload, status="candidate", overlay_id=id)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"保存候选 overlay 失败：{type(exc).__name__}: {exc}"}
    out = {
        "ok": True,
        "id": saved.get("id"),
        "protocol": saved.get("protocol"),
        "status": "candidate",
        "field_count": len(saved.get("fields") or []),
        "dictionary_count": len(saved.get("dictionary") or []),
        "example_count": len(saved.get("examples") or []),
        "message": "候选 overlay 已保存（未生效）；请调用 validate_overlay 验证，再 promote_overlay 提升",
    }
    evo = _evolution_config()
    if evo.get("auto_promote"):
        conf = saved.get("confidence")
        min_conf = evo.get("min_confidence", 0.8)
        if conf is None:
            out["auto_promote_error"] = "未提供 confidence，未自动提升"
        else:
            try:
                conf_ok = float(conf) >= float(min_conf)
            except (TypeError, ValueError):
                conf_ok = False
            if not conf_ok:
                out["auto_promote_error"] = f"confidence 低于 min_confidence（{min_conf}），未自动提升"
            else:
                promo = promote_overlay(saved["id"])
                if promo.get("ok"):
                    out["auto_promoted"] = True
                    out["status"] = "active"
                    out["message"] = "已自动验证并提升为 active"
                else:
                    out["auto_promote_error"] = promo.get("error") or "自动提升失败"
                    out["auto_promote_validation"] = promo.get("validation")
    return out


def _validate_overlay_payload(payload: Dict[str, Any],
                              include_regression: bool = True) -> Dict[str, Any]:
    candidate = copy.deepcopy(payload)
    schema_errors = protocol_overlay.validate_schema(candidate)
    checks: List[Dict[str, Any]] = []
    errors: List[str] = []
    examples_out: List[Dict[str, Any]] = []
    regression: Dict[str, Any] = {"checked": 0, "errors": []}
    if schema_errors:
        return {
            "valid": False,
            "protocol": candidate.get("protocol"),
            "errors": schema_errors,
            "checks": [{"name": "schema", "ok": False, "errors": schema_errors[:10]}],
            "examples": [],
            "regression": regression,
        }
    idx = int(candidate["protocol"])
    checks.append({"name": "schema", "ok": True})
    examples = candidate.get("examples") or []
    fields = candidate.get("fields") or []
    detect = candidate.get("detect")
    if (fields or detect) and not examples:
        msg = "字段/识别规则必须提供至少一个 examples（含 frame_hex 与 expect_rows）才能验证"
        errors.append(msg)
        checks.append({"name": "examples", "ok": False, "detail": msg})
    for i, ex in enumerate(examples):
        ex_out: Dict[str, Any] = {"index": i, "ok": False}
        try:
            data, clean = parse_hex_text(ex.get("frame_hex"))
        except ValueError as exc:
            ex_out["errors"] = [f"frame_hex 非法：{exc}"]
            examples_out.append(ex_out)
            errors.extend(ex_out["errors"])
            continue
        core = _parse_bytes(idx, data, None, None, None, use_evolution=False)
        merged, info = protocol_overlay.apply_overlay_payload(idx, data, core["rows"], candidate)
        ex_errors: List[str] = []
        if not info.get("matched"):
            ex_errors.append("该样例帧未命中 overlay.match 条件")
        ex_errors.extend(info.get("errors") or [])
        rows_dicts = _rows_to_dicts(merged, 0)[0]
        ex_errors.extend(_match_expect_rows(rows_dicts, ex.get("expect_rows") or []))
        status = _rows_status(rows_dicts)
        expect_status = ex.get("expect_status")
        if expect_status:
            if str(expect_status) != status:
                ex_errors.append(f"状态不符：期望 {expect_status}，实际 {status}")
        elif status != "成功":
            ex_errors.append(f"样例解析状态为「{status}」，未通过")
        ex_out.update({
            "frame_hex": clean,
            "status": status,
            "row_count": len(rows_dicts),
            "rows_added": info.get("rows_added", 0),
            "rows_replaced": info.get("rows_replaced", 0),
            "rows_skipped": info.get("rows_skipped", []),
            "errors": ex_errors,
            "ok": not ex_errors,
        })
        examples_out.append(ex_out)
        errors.extend(ex_errors)
    if include_regression:
        reg_errors: List[str] = []
        frames = _corpus_frames(idx, limit=50)
        for name, data, clean in frames:
            try:
                core = _parse_bytes(idx, data, None, None, None, use_evolution=False)
                merged, info = protocol_overlay.apply_overlay_payload(idx, data, core["rows"], candidate)
                if info.get("matched") and info.get("errors"):
                    reg_errors.append(f"{name}: " + "；".join(info["errors"][:3]))
            except Exception as exc:  # noqa: BLE001
                reg_errors.append(f"{name}: {type(exc).__name__}: {exc}")
        regression = {"checked": len(frames), "errors": reg_errors}
        checks.append({
            "name": "regression", "ok": not reg_errors,
            "checked": len(frames), "errors": reg_errors[:10],
        })
        errors.extend(reg_errors[:10])
    valid = not errors and all(c.get("ok") for c in checks)
    return {
        "valid": valid,
        "protocol": idx,
        "errors": errors[:30],
        "checks": checks,
        "examples": examples_out,
        "regression": regression,
    }


def validate_overlay(overlay_id: Optional[str] = None,
                     overlay: Any = None,
                     include_regression: bool = True) -> Dict[str, Any]:
    """验证候选 overlay：schema、样例 expect_rows、回归语料（不激活）。"""
    payload: Optional[Dict[str, Any]] = None
    if overlay is not None:
        try:
            raw = _coerce_json_arg(overlay, "overlay")
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        if not isinstance(raw, dict):
            return {"ok": False, "error": "overlay 必须是对象"}
        payload = raw
    elif overlay_id:
        payload = protocol_overlay.get_overlay(overlay_id)
        if payload is None:
            return {"ok": False, "error": f"overlay 不存在：{overlay_id}"}
    else:
        return {"ok": False, "error": "必须提供 overlay_id 或 overlay"}
    res = _validate_overlay_payload(payload, include_regression=include_regression)
    res["ok"] = True
    res["overlay_id"] = payload.get("id") or overlay_id or ""
    res["name"] = payload.get("name", "")
    return res


def promote_overlay(overlay_id: str) -> Dict[str, Any]:
    """验证并提升 overlay 为 active（验证不通过则拒绝）。"""
    current = protocol_overlay.get_overlay(overlay_id)
    if current is None:
        return {"ok": False, "error": f"overlay 不存在：{overlay_id}"}
    validation = _validate_overlay_payload(current, include_regression=True)
    if not validation.get("valid"):
        return {
            "ok": False,
            "error": "overlay 验证未通过，不能提升为 active",
            "validation": validation,
        }
    try:
        saved = protocol_overlay.set_overlay_status(overlay_id, "active")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"提升失败：{type(exc).__name__}: {exc}"}
    return {
        "ok": True,
        "id": saved.get("id"),
        "status": saved.get("status"),
        "validation": validation,
        "message": "overlay 已生效；后续 parse_frame 会自动应用",
    }


def _validate_plugin(plugin_id: str, include_regression: bool = True) -> Dict[str, Any]:
    meta = protocol_plugin.get_plugin(plugin_id)
    if meta is None:
        return {"ok": False, "error": f"插件不存在：{plugin_id}"}
    code = protocol_plugin.get_plugin_code(plugin_id)
    if code is None:
        return {"ok": False, "error": f"插件脚本不存在：{plugin_id}"}
    errors: List[str] = []
    checks: List[Dict[str, Any]] = []
    safety = protocol_plugin.check_script_safety(code)
    if safety:
        errors.extend(safety)
        checks.append({"name": "script_safety", "ok": False, "errors": safety[:10]})
    else:
        checks.append({"name": "script_safety", "ok": True})
    meta_errors = protocol_plugin.validate_meta(copy.deepcopy(meta))
    if meta_errors:
        errors.extend(meta_errors)
        checks.append({"name": "meta_schema", "ok": False, "errors": meta_errors[:10]})
    else:
        checks.append({"name": "meta_schema", "ok": True})
    if errors:
        return {
            "ok": True, "valid": False, "plugin_id": plugin_id,
            "protocol": meta.get("protocol"), "errors": errors[:30],
            "checks": checks, "examples": [], "regression": {"checked": 0, "errors": []},
        }
    idx = int(meta["protocol"])
    examples = meta.get("examples") or []
    examples_out: List[Dict[str, Any]] = []
    if not examples:
        errors.append("插件必须提供至少一个 examples（含 frame_hex 与 expect_rows）才能验证")
        checks.append({"name": "examples", "ok": False, "detail": errors[-1]})
    for i, ex in enumerate(examples):
        ex_out: Dict[str, Any] = {"index": i, "ok": False}
        try:
            data, clean = parse_hex_text(ex.get("frame_hex"))
        except ValueError as exc:
            ex_errors = [f"frame_hex 非法：{exc}"]
            ex_out["errors"] = ex_errors
            examples_out.append(ex_out)
            errors.extend(ex_errors)
            continue
        core = _parse_bytes(idx, data, None, None, None, use_evolution=False)
        res = protocol_plugin.execute_plugin(
            meta, clean, idx, parse_level=None, core_rows=core["rows"]
        )
        ex_errors = []
        if not res.get("ok"):
            ex_errors.append(str(res.get("error") or "插件执行失败"))
        else:
            if str(meta.get("mode") or "post") == "post":
                merged, _stats = protocol_overlay.merge_rows(
                    core["rows"], res.get("rows") or [], replace=False, allow_overlap=True
                )
                rows_dicts = _rows_to_dicts(merged, 0)[0]
            else:
                rows_dicts = _rows_to_dicts(res.get("rows") or [], 0)[0]
            ex_errors.extend(_match_expect_rows(rows_dicts, ex.get("expect_rows") or []))
            status = _rows_status(rows_dicts)
            expect_status = ex.get("expect_status")
            if expect_status:
                if str(expect_status) != status:
                    ex_errors.append(f"状态不符：期望 {expect_status}，实际 {status}")
            elif status != "成功":
                ex_errors.append(f"样例解析状态为「{status}」，未通过")
        ex_out.update({
            "frame_hex": clean,
            "ok": not ex_errors,
            "errors": ex_errors,
        })
        examples_out.append(ex_out)
        errors.extend(ex_errors)
    regression: Dict[str, Any] = {"checked": 0, "errors": []}
    if include_regression:
        reg_errors: List[str] = []
        frames = _corpus_frames(idx, limit=30)
        for name, data, clean in frames:
            if not protocol_overlay.match_frame(meta.get("match"), data):
                continue
            try:
                core = _parse_bytes(idx, data, None, None, None, use_evolution=False)
                res = protocol_plugin.execute_plugin(
                    meta, clean, idx, parse_level=None, core_rows=core["rows"]
                )
                if not res.get("ok"):
                    reg_errors.append(f"{name}: {res.get('error')}")
            except Exception as exc:  # noqa: BLE001
                reg_errors.append(f"{name}: {type(exc).__name__}: {exc}")
        regression = {"checked": len(frames), "errors": reg_errors}
        checks.append({
            "name": "regression", "ok": not reg_errors,
            "checked": len(frames), "errors": reg_errors[:10],
        })
        errors.extend(reg_errors[:10])
    valid = not errors and all(c.get("ok") for c in checks)
    return {
        "ok": True,
        "valid": valid,
        "plugin_id": plugin_id,
        "protocol": idx,
        "errors": errors[:30],
        "checks": checks,
        "examples": examples_out,
        "regression": regression,
    }


def validate_parser_plugin(plugin_id: str,
                           include_regression: bool = True) -> Dict[str, Any]:
    """验证候选本地解析脚本：安全、元数据、样例、回归语料（不激活）。"""
    try:
        return _validate_plugin(plugin_id, include_regression=include_regression)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"验证插件失败：{type(exc).__name__}: {exc}"}


def promote_parser_plugin(plugin_id: str) -> Dict[str, Any]:
    """验证并提升本地解析脚本为 active（验证不通过则拒绝）。"""
    meta = protocol_plugin.get_plugin(plugin_id)
    if meta is None:
        return {"ok": False, "error": f"插件不存在：{plugin_id}"}
    validation = _validate_plugin(plugin_id, include_regression=True)
    if not validation.get("valid"):
        return {
            "ok": False,
            "error": "插件验证未通过，不能提升为 active",
            "validation": validation,
        }
    try:
        saved = protocol_plugin.set_plugin_status(plugin_id, "active")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"提升失败：{type(exc).__name__}: {exc}"}
    return {
        "ok": True,
        "id": saved.get("id"),
        "status": saved.get("status"),
        "validation": validation,
        "message": "本地解析脚本已生效；后续 parse_frame 会自动调用（按 mode/match）",
    }


def propose_parser_plugin(protocol: Any, name: str, code: str,
                          mode: str = "post", match: Any = None,
                          examples: Any = None, description: str = "",
                          source_docs: Any = None, timeout_s: float = 5.0,
                          id: Optional[str] = None) -> Dict[str, Any]:
    """生成候选本地解析脚本（candidate；需 validate_parser_plugin 验证后 promote）。"""
    idx = _optional_protocol(protocol)
    if idx is None:
        return {"ok": False, "error": "protocol 缺失或非法"}
    try:
        match_v = _coerce_json_arg(match, "match") or {}
        examples_v = _coerce_json_arg(examples, "examples") or []
        source_docs_v = _coerce_json_arg(source_docs, "source_docs") or []
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    meta = {
        "protocol": idx,
        "name": name,
        "description": description,
        "mode": mode,
        "match": match_v,
        "examples": examples_v,
        "source_docs": source_docs_v,
        "timeout_s": timeout_s,
    }
    if id:
        meta["id"] = id
    try:
        saved = protocol_plugin.propose_plugin(meta, code)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"保存候选插件失败：{type(exc).__name__}: {exc}"}
    out = {
        "ok": True,
        "id": saved.get("id"),
        "protocol": saved.get("protocol"),
        "status": "candidate",
        "mode": saved.get("mode"),
        "script_file": saved.get("script_file"),
        "sha256": saved.get("sha256"),
        "message": "候选本地解析脚本已保存（未生效）；请调用 validate_parser_plugin 验证，再 promote_parser_plugin 提升",
    }
    evo = _evolution_config()
    if evo.get("auto_promote"):
        promo = promote_parser_plugin(saved["id"])
        if promo.get("ok"):
            out["auto_promoted"] = True
            out["status"] = "active"
            out["message"] = "已自动验证并提升为 active"
        else:
            out["auto_promote_error"] = promo.get("error") or "自动提升失败"
            out["auto_promote_validation"] = promo.get("validation")
    return out


def rollback_evolution_asset(kind: str, asset_id: str) -> Dict[str, Any]:
    """回滚 overlay 或本地解析脚本到上一历史版本。"""
    k = str(kind or "").strip().lower()
    if k in ("overlay", "overlays"):
        try:
            restored = protocol_overlay.rollback_overlay(asset_id)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"回滚 overlay 失败：{type(exc).__name__}: {exc}"}
        return {
            "ok": True, "kind": "overlay", "id": restored.get("id"),
            "status": restored.get("status"),
            "message": "overlay 已回滚到上一历史版本",
        }
    if k in ("plugin", "plugins", "parser_plugin"):
        try:
            restored = protocol_plugin.rollback_plugin(asset_id)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"回滚插件失败：{type(exc).__name__}: {exc}"}
        return {
            "ok": True, "kind": "plugin", "id": restored.get("id"),
            "status": restored.get("status"),
            "message": "本地解析脚本已回滚到上一历史版本",
        }
    return {"ok": False, "error": "kind 必须是 overlay 或 plugin"}


# ══════════════════════════════════════════════════════════════════════
# 测试方案（桌面端「测试方案」页的离线读写与判定）
# ══════════════════════════════════════════════════════════════════════
#
# 数据模型 / 匹配规则 / 判决引擎全部复用既有实现，不另写一份：
#   - 测试项/用例数据模型：``test_plan_widget`` 的模块级纯函数
#     （coerce_item / item_to_dict / coerce_case / cases_to_payload / cases_from_payload）
#     与静态方法 ``TestPlanWidget._match_frame``；
#   - 判决：``verdict_engine``（normalize_verdict / check_conditions / evaluate / summarize）；
#   - 方案文件位置：``app_paths.data_path("test_plan.json")``（开发模式=项目根，
#     frozen=exe 所在目录），可用 ``plan_path`` 覆盖（测试/自定义文件）。
#
# 说明：``test_plan_widget`` 顶层 import PySide6，这里只在调用测试方案相关函数时
# 才导入（mcp_server 启动仍不依赖 Qt）。真正串口发送/等待应答仍在桌面端页面运行。

_PLAN_FILE_NAME = "test_plan.json"
_PLAN_GUI_NOTE = (
    "若桌面端「测试方案」页正在打开，请重新加载方案/重启桌面端以读取本次修改"
    "（桌面端内存中的旧方案在自动保存时可能覆盖文件）"
)


def _plan_module():
    """懒加载测试方案数据模型模块（test_plan_widget）。"""
    import test_plan_widget as tp
    return tp


def _plan_file(plan_path: Optional[str] = None) -> Path:
    if plan_path:
        return Path(str(plan_path)).expanduser().resolve()
    from app_paths import data_path
    return Path(data_path(_PLAN_FILE_NAME))


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def _read_plan(plan_path: Optional[str] = None):
    """读方案文件 → (tp, path, cases, active_id, file_exists)。畸形 JSON 抛 ValueError。"""
    tp = _plan_module()
    path = _plan_file(plan_path)
    if not path.exists():
        case = tp.coerce_case({"name": "默认测试用例"})
        return tp, path, [case], case["id"], False
    try:
        raw_text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ValueError(f"读取方案文件失败（{path}）：{exc}") from exc
    if not raw_text.strip():
        case = tp.coerce_case({"name": "默认测试用例"})
        return tp, path, [case], case["id"], True
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"方案文件不是合法 JSON（{path}）：{exc}") from exc
    if not isinstance(data, (list, dict)):
        raise ValueError(f"方案文件结构非法（{path}）：顶层应为对象或数组")
    cases, active = tp.cases_from_payload(data)
    if not cases:
        case = tp.coerce_case({"name": "默认测试用例"})
        cases, active = [case], case["id"]
    return tp, path, cases, active, True


def _case_overview(case: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": case.get("id", ""),
        "name": case.get("name", ""),
        "description": case.get("description", ""),
        "enabled": bool(case.get("enabled", True)),
        "round_count": case.get("round_count", 1),
        "round_gap_ms": case.get("round_gap_ms", 0),
        "updated_at": case.get("updated_at", ""),
        "step_count": len(case.get("steps", []) or []),
    }


def _step_brief(index: int, step: Dict[str, Any]) -> Dict[str, Any]:
    verdict = step.get("verdict")
    import verdict_engine as ve

    return {
        "index": index,
        "step_id": step.get("step_id", ""),
        "name": step.get("name", ""),
        "frame_hex": step.get("frame_hex", ""),
        "match_rule": step.get("match_rule", ""),
        "match_mode": step.get("match_mode", "HEX"),
        "timeout_ms": step.get("timeout_ms", 2000),
        "send_enabled": bool(step.get("send_enabled", True)),
        "match_enabled": bool(step.get("match_enabled", True)),
        "repeat_count": step.get("repeat_count", 1),
        "has_verdict": bool(ve.normalize_verdict(verdict)),
        "verdict_summary": ve.summarize(verdict),
        "flow_type": step.get("flow_type", ""),
    }


def _find_case(cases: List[Dict[str, Any]], ref: str) -> Optional[Dict[str, Any]]:
    """按 id 或唯一名称找用例（ref 为 'active' 由调用方处理）。"""
    text = str(ref or "").strip()
    if not text:
        return None
    for c in cases:
        if c.get("id") == text:
            return c
    named = [c for c in cases if c.get("name") == text]
    if len(named) == 1:
        return named[0]
    return None


def get_test_plan(
    case_id: Optional[str] = None,
    include_steps: bool = True,
    plan_path: Optional[str] = None,
) -> Dict[str, Any]:
    """读取测试方案（桌面端「测试方案」页的 test_plan.json）。

    Args:
        case_id: 用例 id 或唯一名称；留空 = 当前活动用例；传 "active" 同上。
        include_steps: 是否返回选中用例的完整步骤（默认 True）。
        plan_path: 自定义方案文件路径（默认 app_paths.data_path("test_plan.json")）。
    """
    try:
        tp, path, cases, active, exists = _read_plan(plan_path)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    ref = str(case_id).strip() if case_id is not None else ""
    selected: Optional[Dict[str, Any]] = None
    if ref and ref.lower() != "active":
        selected = _find_case(cases, ref)
        if selected is None:
            return {
                "ok": False,
                "error": f"未找到测试用例：{case_id!r}（可用 id 或唯一名称；共 {len(cases)} 个用例）",
                "plan_path": str(path),
                "cases": [_case_overview(c) for c in cases],
            }
    else:
        selected = next((c for c in cases if c.get("id") == active), cases[0])

    case_out: Dict[str, Any] = _case_overview(selected)
    if include_steps:
        case_out["steps"] = [tp.item_to_dict(s) for s in selected.get("steps", [])]
    out: Dict[str, Any] = {
        "ok": True,
        "plan_path": str(path),
        "file_exists": exists,
        "version": 2,
        "active_case": active,
        "case_count": len(cases),
        "cases": [_case_overview(c) for c in cases],
        "case": case_out,
    }
    if exists and not include_steps:
        out["note"] = "include_steps=false，仅返回概要；需要步骤详情请再调用 get_test_plan(case_id=...)"
    return out


def save_test_case(
    name: Optional[str] = None,
    steps: Optional[List[Dict[str, Any]]] = None,
    case_id: Optional[str] = None,
    description: Optional[str] = None,
    round_count: Optional[int] = None,
    round_gap_ms: Optional[int] = None,
    enabled: Optional[bool] = None,
    active: bool = False,
    append: bool = False,
    plan_path: Optional[str] = None,
) -> Dict[str, Any]:
    """新建或更新一个测试用例并写回方案文件（原子写；保留其它用例）。

    - 不给 case_id：新建用例（给了 name 用 name，否则「未命名用例」）；
    - case_id 为已有用例 id/唯一名称，或 "active"（当前活动用例）：更新该用例；
    - steps 为步骤对象列表（字段同测试方案页：name/frame_hex/match_rule/match_mode/
      timeout_ms/send_enabled/match_enabled/response_frame/repeat_count/verdict/...），
      缺省字段按页面默认值补齐（timeout_ms=2000、match_mode="HEX" 等）；
      steps 不传 = 保留原步骤；append=true 且已有用例 = 追加而不是替换；
      更新已有用例时，步骤带 step_id 可保留原稳定 ID（分支/循环目标依赖它），
      不带 step_id 会被分配新 ID；
    - active=true：把该用例设为活动用例；
    - verdict 条件格式：{"logic":"all|any","conditions":[{"group":"","field":"...",
      "op":"eq|ne|contains|not_contains|regex|in|not_in|gt|ge|lt|le|exists|absent",
      "expected":"...","enabled":true}]}（op 也可写中文标签：等于/包含/…）。
    """
    try:
        tp, path, cases, active_id, file_existed = _read_plan(plan_path)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    if steps is not None:
        if not isinstance(steps, list):
            return {"ok": False, "error": "steps 必须是步骤对象数组（list）"}
        for i, s in enumerate(steps):
            if not isinstance(s, dict):
                return {"ok": False, "error": f"steps[{i}] 必须是对象（dict），实得 {type(s).__name__}"}

    ref = str(case_id).strip() if case_id is not None else ""
    created = False
    target: Optional[Dict[str, Any]] = None
    if not ref:
        created = True
        target = tp.coerce_case({"name": name or "未命名用例"})
    elif ref.lower() == "active":
        target = next((c for c in cases if c.get("id") == active_id), cases[0])
    else:
        target = _find_case(cases, ref)
        if target is None:
            return {
                "ok": False,
                "error": f"未找到测试用例：{case_id!r}（不传 case_id = 新建用例；传 id/唯一名称/'active' = 更新）",
                "cases": [_case_overview(c) for c in cases],
            }

    updated = tp.coerce_case(target)
    if name is not None and str(name).strip():
        updated["name"] = str(name).strip()
    if description is not None:
        updated["description"] = str(description)
    if round_count is not None:
        try:
            updated["round_count"] = _as_int(round_count)
        except ValueError as exc:
            return {"ok": False, "error": f"round_count 非法：{exc}"}
    if round_gap_ms is not None:
        try:
            updated["round_gap_ms"] = _as_int(round_gap_ms)
        except ValueError as exc:
            return {"ok": False, "error": f"round_gap_ms 非法：{exc}"}
    if enabled is not None:
        updated["enabled"] = _as_bool(enabled)

    if steps is not None:
        new_items = [tp.coerce_item(s) for s in steps]
        if append and not created:
            updated["steps"] = list(updated.get("steps", []) or []) + new_items
        else:
            updated["steps"] = new_items
    else:
        updated["steps"] = list(updated.get("steps", []) or [])

    updated["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    # 统一再过一次 coerce_case：按页面同口径夹取 round_count/round_gap_ms 等
    updated = tp.coerce_case(updated)

    if created:
        if not file_existed:
            # 文件尚不存在：新建的第一个用例就是全部内容（不保留隐式默认用例）
            cases = []
        cases.append(updated)
    else:
        for i, c in enumerate(cases):
            if c.get("id") == updated.get("id"):
                cases[i] = updated
                break

    save_active = active_id
    if active or created and len(cases) == 1:
        save_active = updated["id"]
    if not any(c.get("id") == save_active for c in cases):
        save_active = cases[0]["id"]

    payload = tp.cases_to_payload(cases, save_active)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    try:
        _atomic_write_text(path, text)
    except OSError as exc:
        return {"ok": False, "error": f"保存方案文件失败（{path}）：{exc}"}

    import verdict_engine as ve

    warnings: List[str] = []
    for i, st in enumerate(updated.get("steps", []), 1):
        verdict = ve.normalize_verdict(st.get("verdict"))
        if verdict:
            for msg in ve.check_conditions(verdict.get("conditions")):
                warnings.append(f"步骤 {i}「{st.get('name', '')}」判决条件：{msg}")

    return {
        "ok": True,
        "action": "created" if created else "updated",
        "plan_path": str(path),
        "case_id": updated["id"],
        "name": updated["name"],
        "active_case": save_active,
        "case_count": len(cases),
        "step_count": len(updated.get("steps", [])),
        "steps": [_step_brief(i, s) for i, s in enumerate(updated.get("steps", []), 1)],
        "warnings": warnings,
        "note": _PLAN_GUI_NOTE,
    }


def delete_test_case(case_id: str, plan_path: Optional[str] = None) -> Dict[str, Any]:
    """删除一个测试用例（按 id 或唯一名称；至少保留一个用例）。写回方案文件（原子写）。"""
    try:
        tp, path, cases, active_id, _exists = _read_plan(plan_path)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    ref = str(case_id or "").strip()
    if not ref:
        return {"ok": False, "error": "case_id 不能为空"}
    target = _find_case(cases, ref)
    if target is None:
        return {"ok": False,
                "error": f"未找到测试用例：{case_id!r}",
                "cases": [_case_overview(c) for c in cases]}
    if len(cases) <= 1:
        return {"ok": False, "error": "至少保留一个测试用例，不能删除最后一个用例"}

    remaining = [c for c in cases if c.get("id") != target.get("id")]
    new_active = active_id if any(c.get("id") == active_id for c in remaining) else remaining[0]["id"]
    payload = tp.cases_to_payload(remaining, new_active)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    try:
        _atomic_write_text(path, text)
    except OSError as exc:
        return {"ok": False, "error": f"保存方案文件失败（{path}）：{exc}"}

    return {
        "ok": True,
        "deleted": target.get("id"),
        "deleted_name": target.get("name", ""),
        "plan_path": str(path),
        "active_case": new_active,
        "case_count": len(remaining),
        "cases": [_case_overview(c) for c in remaining],
        "note": _PLAN_GUI_NOTE,
    }


def _verdict_parse_result(index: int, data: bytes) -> Tuple[Optional[Any], Optional[str]]:
    """按协议取得判决用的结构化 parse() 结果（与页面 ``_test_plan_parse_dict`` 同口径）。

    包装器（645/698/Modbus/9/10/11 等）可能不暴露 parse，这里沿 ``.parser`` 解包到
    真实解析器再找 ``parse``；完全没有 parse 的解析器（如国网 10376 / 新一代）返回
    (None, 原因) —— 上层按「无法判定」处理，绝不冒充通过。
    """
    spec = protocol_registry.get_protocol(index)
    base = get_parser_class(spec.parser_key)()
    parser = protocol_registry.build_gui_parser(index, base)
    target = parser
    seen = 0
    while not callable(getattr(target, "parse", None)) and hasattr(target, "parser") and seen < 6:
        inner = getattr(target, "parser")
        if inner is None or inner is target:
            break
        target = inner
        seen += 1
    fn = getattr(target, "parse", None)
    if not callable(fn):
        return None, f"协议[{index}] {spec.short_name} 的解析器不提供结构化 parse() 结果，无法做判决"
    try:
        return fn(data), None
    except Exception as exc:  # noqa: BLE001
        return None, f"解析异常：{type(exc).__name__}: {exc}"


_VERDICT_RESULT_TEXT = {True: "通过", False: "不通过", None: "无法判定"}


def evaluate_verdict(
    frame_hex: Any,
    protocol: Any,
    conditions: List[Dict[str, Any]],
    logic: str = "all",
) -> Dict[str, Any]:
    """按判决条件离线判定一帧响应报文（复用 verdict_engine 与各协议 parse() 结果）。

    conditions 示例：[{"group": "001020108633", "field": "相序类型",
    "op": "eq", "expected": "三相表ABC(正常相序)"}]；op 支持
    eq/ne/contains/not_contains/regex/in/not_in/gt/ge/lt/le/exists/absent。
    """
    try:
        idx = resolve_protocol(protocol)
        data, clean = parse_hex_text(frame_hex)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if not isinstance(conditions, list) or not conditions:
        return {"ok": False, "error": "conditions 必须是非空数组（每条含 field/op/expected，可选 group/enabled）"}

    import verdict_engine as ve

    meta = _proto_meta(idx)
    logic_key = "any" if str(logic or "").strip().lower() in ("any", "or", "或") else "all"
    problems = ve.check_conditions(conditions)
    parse_result, parse_error = _verdict_parse_result(idx, data)
    out: Dict[str, Any] = {
        "ok": True,
        "protocol": idx,
        "protocol_name": meta["name"],
        "frame_hex": _hex_spaced(data),
        "logic": logic_key,
        "condition_problems": problems,
    }
    if parse_result is None:
        out.update({
            "passed": None,
            "result": _VERDICT_RESULT_TEXT[None],
            "passed_count": 0,
            "failed_count": len(conditions),
            "lines": [f"无法判定：{parse_error}"],
            "parse_error": parse_error,
        })
        return out

    res = ve.evaluate(conditions, logic_key, parse_result)
    out.update({
        "passed": res.ok,
        "result": _VERDICT_RESULT_TEXT[res.ok],
        "passed_count": res.passed,
        "failed_count": res.failed,
        "lines": list(res.lines or []),
    })
    return out


def check_test_step(
    response_hex: Any,
    step: Any,
    protocol: Any = None,
    case_id: Optional[str] = None,
    plan_path: Optional[str] = None,
) -> Dict[str, Any]:
    """用测试方案里的一个步骤离线核对响应帧：匹配规则 + 判决条件。

    Args:
        response_hex: 收到的响应报文（十六进制，可带空格）。
        step: 步骤序号（从 1 开始）、步骤 step_id、步骤名称，或直接传内联步骤对象
            （字段同方案步骤，最少 {"match_rule": "...", "match_mode": "HEX包含"} 或
            {"verdict": {"logic":"all","conditions":[...]}}）。
        protocol: 判决字段解析所用协议索引/名称；省略时按响应帧自动识别（仅判决时用）。
        case_id: 步骤来自方案文件时选哪个用例（默认活动用例）。
    """
    try:
        data, clean = parse_hex_text(response_hex)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    tp = _plan_module()
    import verdict_engine as ve

    measured_hex = data.hex().upper()
    step_st: Optional[Dict[str, Any]] = None
    case_ctx: Optional[Dict[str, Any]] = None
    step_index: Optional[int] = None
    plan_file: Optional[str] = None

    if isinstance(step, dict):
        step_st = tp.coerce_item(step)
    elif isinstance(step, bool) or not isinstance(step, (int, str)):
        return {"ok": False, "error": "step 需为步骤序号（>=1）、step_id/步骤名，或内联步骤对象"}
    else:
        try:
            _tp, path, cases, active_id, _exists = _read_plan(plan_path)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        plan_file = str(path)
        ref = str(case_id).strip() if case_id is not None else ""
        if ref and ref.lower() != "active":
            case_obj = _find_case(cases, ref)
            if case_obj is None:
                return {"ok": False, "error": f"未找到测试用例：{case_id!r}",
                        "cases": [_case_overview(c) for c in cases]}
        else:
            case_obj = next((c for c in cases if c.get("id") == active_id), cases[0])

        steps = case_obj.get("steps", []) or []
        if isinstance(step, int):
            n = int(step)
            if not (1 <= n <= len(steps)):
                return {"ok": False,
                        "error": f"步骤序号越界：{n}（用例「{case_obj.get('name', '')}」共 {len(steps)} 步，序号从 1 开始）"}
            step_index = n
            step_st = steps[n - 1]
        else:
            text = str(step).strip()
            # 先按 step_id / 唯一名称找（step_id 可能是纯数字，优先于序号解释）；找不到再按序号
            hit = next((i for i, s in enumerate(steps) if s.get("step_id") == text), None)
            if hit is None:
                named = [i for i, s in enumerate(steps) if s.get("name") == text]
                if len(named) == 1:
                    hit = named[0]
                elif len(named) > 1:
                    return {"ok": False,
                            "error": f"步骤名「{text}」不唯一（{len(named)} 个），请改用 step_id 或序号 1~{len(steps)}",
                            "matches": [{"index": i + 1, "step_id": steps[i].get("step_id")} for i in named]}
            if hit is None and text.isdigit():
                n = int(text)
                if not (1 <= n <= len(steps)):
                    return {"ok": False,
                            "error": f"步骤序号越界：{n}（用例「{case_obj.get('name', '')}」共 {len(steps)} 步，序号从 1 开始）"}
                step_index = n
                step_st = steps[n - 1]
            elif hit is not None:
                step_index = hit + 1
                step_st = steps[hit]
            else:
                return {"ok": False,
                        "error": f"未找到步骤：{step!r}（可用序号 1~{len(steps)}、step_id 或步骤名）",
                        "steps": [{"index": i + 1, "step_id": s.get("step_id"), "name": s.get("name")}
                                  for i, s in enumerate(steps[:50])]}
        case_ctx = {"id": case_obj.get("id"), "name": case_obj.get("name", ""), "step_count": len(steps)}

    assert step_st is not None  # noqa: S101 - 上面的分支已覆盖所有可能
    rule = str(step_st.get("match_rule", "") or "")
    mode = str(step_st.get("match_mode", "HEX") or "HEX")
    match_enabled = bool(step_st.get("match_enabled", True))
    send_enabled = bool(step_st.get("send_enabled", True))
    match_ok: Optional[bool] = None
    if match_enabled:
        match_ok = bool(tp.TestPlanWidget._match_frame(rule, measured_hex, mode))

    verdict = ve.normalize_verdict(step_st.get("verdict"))
    vout: Dict[str, Any] = {
        "configured": verdict is not None,
        "ok": None,
        "summary": ve.summarize(verdict),
        "lines": [],
        "condition_problems": [],
    }
    used_proto: Optional[Dict[str, Any]] = None
    if verdict is not None:
        vout["condition_problems"] = ve.check_conditions(verdict.get("conditions"))
        idx: Optional[int] = None
        if protocol not in (None, "", "auto", "自动"):
            try:
                idx = resolve_protocol(protocol)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
        else:
            det = detect_protocol(measured_hex)
            if det.get("protocol") is not None:
                idx = int(det["protocol"])
                used_proto = {"protocol": idx, "source": "auto", "reason": det.get("reason", "")}
            else:
                vout["parse_error"] = f"未指定 protocol 且无法自动识别：{det.get('reason', '')}"
        if idx is not None:
            if used_proto is None:
                used_proto = {"protocol": idx, "source": "arg"}
            used_proto["protocol_name"] = _proto_meta(idx)["name"]
            parse_result, perr = _verdict_parse_result(idx, data)
            if parse_result is None:
                vout["parse_error"] = perr
            else:
                res = ve.evaluate(verdict.get("conditions"), verdict.get("logic"), parse_result)
                vout["ok"] = res.ok
                vout["lines"] = list(res.lines or [])
                vout["passed_count"] = res.passed
                vout["failed_count"] = res.failed
        if vout["ok"] is None and not vout.get("parse_error"):
            vout["parse_error"] = "无法判定：未取得解析结果"

    ignored = (not match_enabled) and (not send_enabled)
    reason = ""
    if ignored:
        passed: Optional[bool] = None
        result = "忽略"
        reason = "纯等待模式（未启用匹配且不发送）：该帧会被页面忽略，步骤按超时结束"
    elif match_enabled and not match_ok:
        passed = False
        result = _VERDICT_RESULT_TEXT[False]
        reason = "响应帧不满足匹配规则（match_rule / match_mode）"
    elif verdict is None:
        passed = True
        result = _VERDICT_RESULT_TEXT[True]
    else:
        passed = vout["ok"]
        result = _VERDICT_RESULT_TEXT[passed]
        if passed is False:
            reason = "判决条件不通过"
        elif passed is None:
            reason = str(vout.get("parse_error") or "无法判定")

    out: Dict[str, Any] = {
        "ok": True,
        "passed": passed,
        "result": result,
        "reason": reason,
        "frame_hex": _hex_spaced(data),
        "match": {
            "enabled": match_enabled,
            "ok": match_ok,
            "mode": mode,
            "rule": rule,
        },
        "verdict": vout,
        "step": {
            "index": step_index,
            "step_id": step_st.get("step_id", ""),
            "name": step_st.get("name", ""),
            "send_enabled": send_enabled,
            "match_enabled": match_enabled,
            "timeout_ms": step_st.get("timeout_ms", 2000),
            "repeat_count": step_st.get("repeat_count", 1),
        },
    }
    if case_ctx is not None:
        out["case"] = case_ctx
    if plan_file:
        out["plan_path"] = plan_file
    if used_proto:
        out["protocol"] = used_proto
    script_kind = step_st.get("script_kind", "")
    if script_kind:
        out["script_warning"] = (
            f"该步骤配置了自定义脚本（{script_kind}）；本工具只做「匹配规则 + 判决条件」离线核对，不执行脚本"
        )
    return out


# ══════════════════════════════════════════════════════════════════════
# 串口控制（桌面端由主窗口注入 SerialWorker 适配器；独立 MCP 用 pyserial）
# ══════════════════════════════════════════════════════════════════════

_SERIAL_BACKEND: Any = None
_SERIAL_BACKEND_LOCK = threading.RLock()


def set_serial_backend(backend: Any) -> None:
    """安装当前进程使用的串口后端（桌面端传 DesktopSerialBackend）。"""
    global _SERIAL_BACKEND
    with _SERIAL_BACKEND_LOCK:
        _SERIAL_BACKEND = backend


def reset_serial_backend(backend: Any = None) -> None:
    """卸载串口后端；传 backend 时仅当当前后端就是它才卸载。"""
    global _SERIAL_BACKEND
    with _SERIAL_BACKEND_LOCK:
        if backend is None or _SERIAL_BACKEND is backend:
            _SERIAL_BACKEND = None


def get_serial_backend() -> Any:
    """获取当前串口后端；未注入时懒创建独立 pyserial 后端。"""
    global _SERIAL_BACKEND
    with _SERIAL_BACKEND_LOCK:
        if _SERIAL_BACKEND is None:
            from serial_service import StandaloneSerialBackend

            _SERIAL_BACKEND = StandaloneSerialBackend()
        return _SERIAL_BACKEND


def _serial_error_text(raw: Any, fallback: str) -> str:
    if isinstance(raw, dict):
        text = str(raw.get("error") or "").strip()
        if text:
            return text
    return fallback


def _serial_hex_value(value: Any) -> str:
    """bytes / 任何 hex 文本 → 空格分隔大写 hex（保留原始字节顺序）。"""
    from serial_service import format_hex_spaced

    if isinstance(value, (bytes, bytearray)):
        return format_hex_spaced(bytes(value))
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        data, _clean = parse_hex_text(text)
        return format_hex_spaced(data)
    except Exception:
        return text.upper()


def _normalize_serial_status(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        return {"ok": False, "error": "串口后端返回格式异常"}
    if raw.get("ok") is False:
        return {"ok": False, "error": _serial_error_text(raw, "串口操作失败")}
    from serial_service import normalize_serial_parity, parity_label

    connected = bool(raw.get("connected") or raw.get("is_open"))
    port = str(raw.get("port") or "").strip()
    try:
        baud = int(raw.get("baudrate") or 0)
    except (TypeError, ValueError):
        baud = 0
    try:
        parity = normalize_serial_parity(raw.get("parity") or "N")
    except ValueError:
        parity = "N"
    try:
        bytesize = int(raw.get("bytesize") or 8)
    except (TypeError, ValueError):
        bytesize = 8
    try:
        stopbits = float(raw.get("stopbits") or 1.0)
    except (TypeError, ValueError):
        stopbits = 1.0
    try:
        pending = int(raw.get("pending_bytes") or 0)
    except (TypeError, ValueError):
        pending = 0
    out: Dict[str, Any] = {
        "ok": True,
        "connected": connected,
        "port": port,
        "baudrate": baud,
        "parity": parity,
        "parity_label": parity_label(parity),
        "bytesize": bytesize,
        "stopbits": stopbits,
        "pending_bytes": pending,
    }
    if raw.get("already_open") is not None:
        out["already_open"] = bool(raw.get("already_open"))
    if raw.get("already_closed") is not None:
        out["already_closed"] = bool(raw.get("already_closed"))
    if raw.get("message"):
        out["message"] = str(raw.get("message"))
    return out


def _serial_resolve_protocol(protocol: Any):
    from serial_service import strategy_for_protocol_index

    if protocol is None or str(protocol).strip().lower() in (
        "",
        "auto",
        "自动",
        "检测",
    ):
        return None, None
    idx = resolve_protocol(protocol)
    return idx, strategy_for_protocol_index(idx)


def _serial_parse_frames(
    frames: List[str],
    protocol_idx: Optional[int],
    include_rows: bool,
    max_rows: int,
) -> List[Dict[str, Any]]:
    parsed: List[Dict[str, Any]] = []
    for i, frame_hex in enumerate(frames[:8]):
        item = parse_frame(
            frame_hex,
            protocol=protocol_idx,
            include_rows=include_rows,
            max_rows=max_rows,
        )
        item["frame_index"] = i
        parsed.append(item)
    return parsed


def _serial_pagination_hint(parsed_items: Sequence[Any]) -> str:
    """从解析结果里生成下一条可执行的 parse_ref 分页提示。"""
    for item in parsed_items or []:
        if not isinstance(item, dict):
            continue
        if item.get("has_more") or item.get("rows_truncated"):
            shown = item.get("rows_returned")
            if shown is None:
                shown = len(item.get("rows") or [])
            return (
                f"该帧共 {item.get('row_count', '?')} 行，本次返回 {shown} 行；"
                f"用 parse_frame(parse_ref=\"{item.get('parse_ref', '')}\", "
                f"row_offset={item.get('next_row_offset', 0)}, max_rows=60) 继续分页读完，"
                "不要用被截断的 rx_hex 拼帧或猜字段。"
            )
    return ""


def serial_list_ports() -> Dict[str, Any]:
    """列出系统可用串口（独立 MCP 用 pyserial，桌面端共用主窗口串口列表）。"""
    try:
        backend = get_serial_backend()
        raw = backend.list_ports()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"枚举串口失败：{exc}"}
    if not isinstance(raw, dict):
        return {"ok": False, "error": "串口后端返回格式异常"}
    if raw.get("ok") is False:
        return {"ok": False, "error": _serial_error_text(raw, "枚举串口失败")}
    ports: List[Dict[str, str]] = []
    for item in raw.get("ports") or []:
        if isinstance(item, dict):
            port = str(item.get("port") or item.get("device") or "").strip()
            desc = str(item.get("description") or "").strip()
        else:
            port = str(item or "").strip()
            desc = ""
        if port:
            ports.append({"port": port, "description": desc})
    ports.sort(key=lambda x: x["port"].lower())
    return {"ok": True, "count": len(ports), "ports": ports}


def serial_status() -> Dict[str, Any]:
    """读取当前串口连接状态（端口/波特率/校验位/待读字节数）。"""
    try:
        backend = get_serial_backend()
        raw = backend.status()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"读取串口状态失败：{exc}"}
    return _normalize_serial_status(raw)


def serial_open(
    port: str,
    baudrate: int = 9600,
    parity: str = "N",
    bytesize: int = 8,
    stopbits: float = 1.0,
) -> Dict[str, Any]:
    """按指定参数打开串口；已按相同参数打开时幂等返回 already_open=true。"""
    from serial_service import normalize_serial_open_args

    try:
        params = normalize_serial_open_args(
            port, baudrate=baudrate, parity=parity, bytesize=bytesize, stopbits=stopbits
        )
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    try:
        backend = get_serial_backend()
        raw = backend.open(
            params["port"],
            baudrate=params["baudrate"],
            parity=params["parity"],
            bytesize=params["bytesize"],
            stopbits=params["stopbits"],
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"打开串口失败：{exc}"}
    out = _normalize_serial_status(raw)
    if out.get("ok"):
        out["connected"] = bool(out.get("connected", True))
        if not out.get("message"):
            out["message"] = (
                f"已打开 {params['port']} @ {params['baudrate']} "
                f"{params['parity_label']}校验"
            )
    return out


def serial_close() -> Dict[str, Any]:
    """关闭当前串口（未打开时幂等成功）。"""
    try:
        backend = get_serial_backend()
        raw = backend.close()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"关闭串口失败：{exc}"}
    out = _normalize_serial_status(raw)
    if out.get("ok"):
        out["connected"] = False
    return out


def serial_read(
    timeout_ms: int = 500,
    protocol: Any = None,
    parse_response: bool = True,
    include_rows: bool = True,
    max_rows: int = 40,
) -> Dict[str, Any]:
    """读取串口当前/等待到达的数据（不发送），按协议可选分帧。"""
    try:
        timeout = int(timeout_ms)
        rows_limit = int(max_rows)
    except (TypeError, ValueError):
        return {"ok": False, "error": f"timeout_ms / max_rows 必须为整数：{timeout_ms!r}/{max_rows!r}"}
    if timeout < 0 or timeout > 30000:
        return {"ok": False, "error": "timeout_ms 有效范围 0~30000"}
    if rows_limit <= 0:
        rows_limit = 40
    try:
        proto_idx, strategy = _serial_resolve_protocol(protocol)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    try:
        backend = get_serial_backend()
        raw = backend.read(timeout_ms=timeout, strategy=strategy)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"读取串口失败：{exc}"}
    if not isinstance(raw, dict):
        return {"ok": False, "error": "串口后端返回格式异常"}
    if raw.get("ok") is False:
        return {"ok": False, "error": _serial_error_text(raw, "读取串口失败")}
    rx_hex = _serial_hex_value(raw.get("rx_hex", b""))
    raw_frames = raw.get("frames") or []
    frames = [_serial_hex_value(f) for f in raw_frames if _serial_hex_value(f)]
    try:
        rx_len = int(raw.get("rx_byte_length"))
    except (TypeError, ValueError):
        rx_len = len(parse_hex_text(rx_hex)[0]) if rx_hex else 0
    out: Dict[str, Any] = {
        "ok": True,
        "rx_hex": rx_hex,
        "rx_byte_length": rx_len,
        "frames": frames,
        "frame_count": len(frames),
        "timed_out": bool(raw.get("timed_out")) or rx_len == 0,
        "elapsed_ms": int(raw.get("elapsed_ms") or 0),
    }
    if proto_idx is not None:
        out["protocol"] = proto_idx
    parsed_list: List[Dict[str, Any]] = []
    if parse_response and frames:
        parsed_list = _serial_parse_frames(
            frames, proto_idx, bool(include_rows), rows_limit
        )
        out["parsed_frames"] = parsed_list
    elif parse_response and rx_hex:
        item = parse_frame(
            rx_hex,
            protocol=proto_idx,
            include_rows=bool(include_rows),
            max_rows=rows_limit,
        )
        parsed_list = [item]
        out["parsed_raw"] = item
    page_hint = _serial_pagination_hint(parsed_list)
    if page_hint:
        out["parse_hint"] = page_hint
    elif frames:
        out["parse_hint"] = (
            "已自动解析；如需重新解析可调用 parse_frame(frame_hex=frames[i], protocol=...)"
        )
    elif rx_hex:
        out["parse_hint"] = "未切出完整帧；可把 rx_hex 交给 parse_frame / parse_stream 尝试解析"
    return out


def serial_send(
    frame_hex: Any,
    protocol: Any = None,
    wait_ms: int = 3000,
    quiet_ms: int = 300,
    parse_response: bool = True,
    include_rows: bool = True,
    max_rows: int = 40,
) -> Dict[str, Any]:
    """向已打开的串口发送报文并等待应答；可选直接解析响应帧。"""
    try:
        data, _clean = parse_hex_text(frame_hex)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if not data:
        return {"ok": False, "error": "发送内容为空"}
    if len(data) > 8192:
        return {"ok": False, "error": "发送报文过长（上限 8192 字节）"}
    try:
        wait = int(wait_ms)
        quiet = int(quiet_ms)
        rows_limit = int(max_rows)
    except (TypeError, ValueError):
        return {"ok": False, "error": "wait_ms / quiet_ms / max_rows 必须为整数"}
    if wait < 0 or wait > 30000:
        return {"ok": False, "error": "wait_ms 有效范围 0~30000"}
    if quiet < 0 or quiet > 5000:
        return {"ok": False, "error": "quiet_ms 有效范围 0~5000"}
    if rows_limit <= 0:
        rows_limit = 40
    try:
        proto_idx, strategy = _serial_resolve_protocol(protocol)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    try:
        backend = get_serial_backend()
        raw = backend.send(
            data,
            wait_ms=wait,
            quiet_ms=quiet,
            strategy=strategy,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"串口发送失败：{exc}"}
    if not isinstance(raw, dict):
        return {"ok": False, "error": "串口后端返回格式异常"}
    if raw.get("ok") is False:
        return {"ok": False, "error": _serial_error_text(raw, "串口发送失败")}
    tx_hex = _serial_hex_value(raw.get("tx_hex") or data)
    rx_hex = _serial_hex_value(raw.get("rx_hex", b""))
    raw_frames = raw.get("frames") or []
    frames = [_serial_hex_value(f) for f in raw_frames if _serial_hex_value(f)]
    try:
        rx_len = int(raw.get("rx_byte_length"))
    except (TypeError, ValueError):
        rx_len = len(parse_hex_text(rx_hex)[0]) if rx_hex else 0
    out: Dict[str, Any] = {
        "ok": True,
        "tx_hex": tx_hex,
        "rx_hex": rx_hex,
        "rx_byte_length": rx_len,
        "frames": frames,
        "frame_count": len(frames),
        "timed_out": bool(raw.get("timed_out")) or rx_len == 0,
        "elapsed_ms": int(raw.get("elapsed_ms") or 0),
    }
    if proto_idx is not None:
        out["protocol"] = proto_idx
    for key in ("dropped_pending_bytes", "wait_ms", "quiet_ms"):
        if raw.get(key) is not None:
            out[key] = raw.get(key)
    out["wait_ms"] = wait
    out["quiet_ms"] = quiet
    parsed_list: List[Dict[str, Any]] = []
    if parse_response:
        if frames:
            parsed_list = _serial_parse_frames(
                frames, proto_idx, bool(include_rows), rows_limit
            )
            out["parsed_frames"] = parsed_list
        elif rx_hex:
            item = parse_frame(
                rx_hex,
                protocol=proto_idx,
                include_rows=bool(include_rows),
                max_rows=rows_limit,
            )
            parsed_list = [item]
            out["parsed_raw"] = item
        page_hint = _serial_pagination_hint(parsed_list)
        if page_hint:
            out["parse_hint"] = page_hint
        elif parsed_list and not include_rows:
            ref = next(
                (p.get("parse_ref") for p in parsed_list if isinstance(p, dict) and p.get("parse_ref")),
                "",
            )
            if ref:
                out["parse_hint"] = (
                    f"已解析但未返回 rows；可用 parse_frame(parse_ref=\"{ref}\", max_rows=60) 取逐字段表。"
                )
    if not rx_hex:
        out["hint"] = (
            "已发送但未收到应答；可确认端口/波特率/校验位、设备供电与接线，"
            "或增大 wait_ms 后重试 serial_read"
        )
    return out


# ══════════════════════════════════════════════════════════════════════
# 桌面 GUI 自动化 + 档案管理语义工具（桌面端由主窗口注入 DesktopGuiBackend）
# ══════════════════════════════════════════════════════════════════════

_GUI_BACKEND: Any = None
_GUI_BACKEND_LOCK = threading.RLock()


def set_gui_backend(backend: Any) -> None:
    """安装桌面 GUI/档案桥（主窗口启动时传 DesktopGuiBackend）。"""
    global _GUI_BACKEND
    with _GUI_BACKEND_LOCK:
        _GUI_BACKEND = backend


def reset_gui_backend(backend: Any = None) -> None:
    """卸载 GUI 桥；传 backend 时仅当当前就是它才卸载。"""
    global _GUI_BACKEND
    with _GUI_BACKEND_LOCK:
        if backend is None or _GUI_BACKEND is backend:
            _GUI_BACKEND = None


def get_gui_backend() -> Any:
    """获取当前 GUI 桥；独立 MCP 进程没有 Qt 界面时为 None。"""
    with _GUI_BACKEND_LOCK:
        return _GUI_BACKEND


def _gui_unavailable() -> Dict[str, Any]:
    return {
        "ok": False,
        "error": (
            "GUI 未连接：gui_* / archive_* 工具需要在桌面端运行的主程序里使用"
            "（Agent 助手标签页或桌面端 --mcp）；独立 MCP 进程没有 Qt 界面。"
            "可改用 serial_* + generate_frame 等纯协议工具。"
        ),
    }


def _gui_call(op: str, **kwargs: Any) -> Dict[str, Any]:
    backend = get_gui_backend()
    if backend is None:
        return _gui_unavailable()
    try:
        result = backend.call(op, **kwargs)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"GUI 操作失败（{op}）：{type(exc).__name__}: {exc}"}
    if not isinstance(result, dict):
        return {"ok": False, "error": f"GUI 桥返回格式异常（{op}）"}
    return result


# ── 通用 GUI 自动化（DevTools 风格）────────────────────────────────────

def gui_get_state() -> Dict[str, Any]:
    """读取桌面主窗口整体状态（当前标签页、协议、串口、可见对话框）。"""
    return _gui_call("gui.get_state")


def gui_list_tabs() -> Dict[str, Any]:
    """列出主窗口的可见标签页（索引、标题、当前是否选中）。"""
    return _gui_call("gui.list_tabs")


def gui_select_tab(tab: Any) -> Dict[str, Any]:
    """切换主窗口标签页；tab 可传索引、标题（如「档案管理」/archive）或包含片段。"""
    return _gui_call("gui.select_tab", tab=tab)


def gui_list_widgets(
    tab: Any = None,
    scope: str = "tab",
    include_hidden: bool = False,
    filter: str = "",
    limit: int = 200,
) -> Dict[str, Any]:
    """列出控件树（每个控件带 ref，可用于 click/set_value/inspect）。

    Args:
        tab: 标签页索引/标题；scope='tab' 时生效，留空=当前标签页。
        scope: tab（默认）/ window / dialog（当前弹窗）/ dialogs（全部可见弹窗）。
        include_hidden: 是否包含隐藏控件（默认 False）。
        filter: 只返回文本/对象名/类名/提示包含该关键字的控件。
        limit: 最多返回控件数（默认 200）。
    """
    return _gui_call(
        "gui.list_widgets", tab=tab, scope=scope,
        include_hidden=include_hidden, filter=filter, limit=limit,
    )


def gui_inspect_widget(ref: str) -> Dict[str, Any]:
    """查看单个控件详情（文本/值/提示/几何/是否可点击或可编辑）。"""
    return _gui_call("gui.inspect_widget", ref=ref)


def gui_click(target: str, wait_ms: int = 0) -> Dict[str, Any]:
    """点击控件（按钮/复选框/单选框）。

    Args:
        target: gui_list_widgets 返回的 ref；或 objectName；或 "text:按钮文字"。
        wait_ms: 点击后额外等待毫秒并附带最新窗口状态（0=立即返回）。
    """
    res = _gui_call("gui.click", target=target)
    try:
        wait = int(wait_ms or 0)
    except (TypeError, ValueError):
        wait = 0
    if wait > 0 and res.get("ok"):
        time.sleep(min(wait, 5000) / 1000.0)
        res["state"] = _gui_call("gui.get_state")
    return res


def gui_set_value(target: str, value: Any) -> Dict[str, Any]:
    """修改控件值（输入框/文本框/下拉框/复选框/数字框）。

    Args:
        target: ref、objectName 或 "text:控件文字"。
        value: 新值；下拉框可传选项文本或索引，复选框传 true/false。
    """
    return _gui_call("gui.set_value", target=target, value=value)


def gui_set_protocol(protocol: Any) -> Dict[str, Any]:
    """切换主窗口当前协议（索引/协议名/别名，如 0 / '南网' / '国网' / 7）。"""
    return _gui_call("gui.set_protocol", protocol=protocol)


def gui_screenshot(path: Optional[str] = None) -> Dict[str, Any]:
    """截取主窗口图片保存为 PNG（默认保存到工作区 agent_screenshots/）。"""
    return _gui_call("gui.screenshot", path=path)


# ── 档案管理页语义工具 ────────────────────────────────────────────────

def archive_get_state(
    include_rows: bool = True,
    log_tail: int = 0,
    max_rows: int = 500,
) -> Dict[str, Any]:
    """读取档案管理页状态：协议模式/配置/运行态/表格行/统计/日志尾部。"""
    return _gui_call(
        "archive.get_state", include_rows=include_rows,
        log_tail=log_tail, max_rows=max_rows,
    )


def archive_get_log(limit: int = 100) -> Dict[str, Any]:
    """读取档案管理页操作日志尾部（发送/接收/应答/超时等）。"""
    return _gui_call("archive.get_log", limit=limit)


def archive_set_config(
    protocol_mode: Optional[str] = None,
    src_addr: Optional[str] = None,
    dst_addr: Optional[str] = None,
    dir: Any = None,
    prm: Any = None,
    add: Any = None,
    gdw_src_addr: Optional[str] = None,
    gdw_dst_addr: Optional[str] = None,
    gdw_dir: Any = None,
    gdw_prm: Any = None,
    gdw_comm_module: Any = None,
    gdw_relay_level: Any = None,
    gdw_seq: Any = None,
    copy_count: Optional[int] = None,
    timeout_ms: Optional[int] = None,
) -> Dict[str, Any]:
    """修改档案页配置（协议模式、南网/国网帧参数、抄读次数与超时）。"""
    kwargs: Dict[str, Any] = {}
    for key, val in (
        ("protocol_mode", protocol_mode), ("src_addr", src_addr),
        ("dst_addr", dst_addr), ("dir", dir), ("prm", prm), ("add", add),
        ("gdw_src_addr", gdw_src_addr), ("gdw_dst_addr", gdw_dst_addr),
        ("gdw_dir", gdw_dir), ("gdw_prm", gdw_prm),
        ("gdw_comm_module", gdw_comm_module),
        ("gdw_relay_level", gdw_relay_level), ("gdw_seq", gdw_seq),
        ("copy_count", copy_count), ("timeout_ms", timeout_ms),
    ):
        if val is not None:
            kwargs[key] = val
    return _gui_call("archive.set_config", **kwargs)


def archive_add_meter(
    meter_id: str,
    protocol: str = "DL/T645-2007",
    phase: str = "-",
    status: str = "在线",
    comm_type: str = "电力载波",
    module_id: str = "",
    meter_type: str = "电能表",
    remark: str = "",
    extra: str = "",
) -> Dict[str, Any]:
    """向档案表格添加一块电表（等价「添加电表」对话框，不弹窗）。"""
    return _gui_call(
        "archive.add_meter", meter_id=meter_id, protocol=protocol,
        phase=phase, status=status, comm_type=comm_type,
        module_id=module_id, meter_type=meter_type,
        remark=remark, extra=extra,
    )


def archive_delete_meters(
    indices: Any = None,
    addresses: Any = None,
    all_rows: bool = False,
) -> Dict[str, Any]:
    """从档案表格删除电表行（0 基行号 indices 或 addresses 或 all_rows=True）。"""
    return _gui_call(
        "archive.delete_meters", indices=indices,
        addresses=addresses, all_rows=all_rows,
    )


def archive_select_rows(
    indices: Any = None,
    addresses: Any = None,
    checked: bool = True,
    all_rows: bool = False,
    clear_first: bool = False,
) -> Dict[str, Any]:
    """勾选/取消勾选表格行（后续查询/抄读/批量动作按勾选行执行）。"""
    return _gui_call(
        "archive.select_rows", indices=indices, addresses=addresses,
        checked=checked, all_rows=all_rows, clear_first=clear_first,
    )


def archive_get_copy_items() -> Dict[str, Any]:
    """读取「抄读数据项」配置（645 DI / 698 OAD / STA 模块项及勾选状态）。"""
    return _gui_call("archive.get_copy_items")


def archive_set_copy_items(
    enabled: Optional[List[str]] = None,
    items: Optional[List[Dict[str, Any]]] = None,
    replace: bool = False,
) -> Dict[str, Any]:
    """修改抄读数据项配置。

    Args:
        enabled: 勾选集合（key/name/di/oad 任一匹配）；空数组=全部取消，不传=保持。
        items: 新增/覆盖项列表（name/di/oad/proto/kind/enabled…）。
        replace: True 时用 items 整体替换现有列表。
    """
    return _gui_call(
        "archive.set_copy_items", enabled=enabled,
        items=items, replace=replace,
    )


def archive_export(path: str) -> Dict[str, Any]:
    """导出档案到指定 JSON 文件（不弹文件选择框）。"""
    return _gui_call("archive.export_archive", path=path)


def archive_import(path: str) -> Dict[str, Any]:
    """从指定 JSON 文件导入档案（覆盖当前表格，不弹确认框）。"""
    return _gui_call("archive.import_archive", path=path)


def archive_action(action: str) -> Dict[str, Any]:
    """执行档案页按钮动作（不弹模态框）。

    动作：add_nodes / delete_nodes / init_archive / query_node_count /
    query_node_info / query_version / query_version_detail / copy_test /
    concurrent_copy / add_task / init_task / start_task / pause_task /
    stop_copy / clear_records / clear_table
    """
    return _gui_call("archive.action", action=action)


def archive_wait_idle(timeout_ms: int = 30000, poll_ms: int = 200) -> Dict[str, Any]:
    """等待档案页抄读/版本查询/节点信息查询全部结束（轮询状态，最多 timeout_ms）。"""
    try:
        timeout = max(0, int(timeout_ms))
        poll = max(50, int(poll_ms))
    except (TypeError, ValueError):
        return {"ok": False, "error": "timeout_ms / poll_ms 必须为整数"}
    deadline = time.monotonic() + timeout / 1000.0
    started = time.monotonic()
    last: Dict[str, Any] = {}
    while True:
        state = _gui_call("archive.get_state", include_rows=False, log_tail=0)
        if not state.get("ok"):
            return state
        last = state
        if not state.get("busy"):
            return {
                "ok": True, "idle": True, "timed_out": False,
                "waited_ms": int((time.monotonic() - started) * 1000),
                "state": state,
            }
        if time.monotonic() >= deadline:
            return {
                "ok": True, "idle": False, "timed_out": True,
                "waited_ms": int((time.monotonic() - started) * 1000),
                "state": last,
            }
        time.sleep(poll / 1000.0)


__all__ = [
    "resolve_protocol",
    "parse_hex_text",
    "clear_parse_cache",
    "list_protocols",
    "detect_protocol",
    "parse_frame",
    "parse_stream",
    "extract_frames",
    "validate_frame",
    "list_frame_commands",
    "get_frame_command_schema",
    "generate_frame",
    "replace_frame_address",
    "lookup_dictionary",
    "get_test_plan",
    "save_test_case",
    "delete_test_case",
    "evaluate_verdict",
    "check_test_step",
    "set_serial_backend",
    "reset_serial_backend",
    "get_serial_backend",
    "serial_list_ports",
    "serial_status",
    "serial_open",
    "serial_send",
    "serial_read",
    "serial_close",
    "set_gui_backend",
    "reset_gui_backend",
    "get_gui_backend",
    "gui_get_state",
    "gui_list_tabs",
    "gui_select_tab",
    "gui_list_widgets",
    "gui_inspect_widget",
    "gui_click",
    "gui_set_value",
    "gui_set_protocol",
    "gui_screenshot",
    "archive_get_state",
    "archive_get_log",
    "archive_set_config",
    "archive_add_meter",
    "archive_delete_meters",
    "archive_select_rows",
    "archive_get_copy_items",
    "archive_set_copy_items",
    "archive_export",
    "archive_import",
    "archive_action",
    "archive_wait_idle",
]
