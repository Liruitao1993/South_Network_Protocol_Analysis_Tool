# -*- coding: utf-8 -*-
"""Agent 工具注册表。

- MCP 工具从 ``mcp_server.py`` 单一来源内省（延迟导入，import agent_core 不拖 fastmcp）。
- Agent 原生工具（记忆 / 技能）在 ``build_builtin_tools`` 内按需附加。
"""

from __future__ import annotations

import inspect
import json
import re
import types
import typing
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

_WRITE_TOOLS = {
    "save_test_case", "delete_test_case",
    "propose_overlay", "promote_overlay",
    "propose_parser_plugin", "promote_parser_plugin",
    "rollback_evolution_asset",
    "serial_open", "serial_send", "serial_close",
    "gui_click", "gui_set_value", "gui_set_protocol", "gui_screenshot",
    "archive_set_config", "archive_add_meter", "archive_delete_meters",
    "archive_select_rows", "archive_set_copy_items", "archive_export",
    "archive_import", "archive_action",
}


@dataclass
class AgentTool:
    name: str
    description: str
    parameters: Dict[str, Any]
    func: Callable[..., Any]
    writes: bool = False
    source: str = "mcp"


# ═══════════════════════════════════════════════════════════
# 签名 + docstring → JSON Schema
# ═══════════════════════════════════════════════════════════

_SECTION_RE = re.compile(r"^\s*(Args|Arguments|Parameters|Returns|Raises|Yields|Note|Notes)\s*:\s*$")
_ARG_RE = re.compile(r"^\s{2,}([A-Za-z_]\w*)\s*(?:\([^)]*\))?\s*:\s*(.*)$")


def _split_docstring(doc: Optional[str]) -> tuple[str, Dict[str, str]]:
    """返回 (summary, {param: desc})。"""
    if not doc:
        return "", {}
    lines = inspect.cleandoc(doc).splitlines()
    summary_lines: List[str] = []
    args: Dict[str, str] = {}
    section: Optional[str] = None
    current_param: Optional[str] = None
    for line in lines:
        m = _SECTION_RE.match(line)
        if m:
            section = m.group(1)
            current_param = None
            continue
        if section in ("Args", "Arguments", "Parameters"):
            am = _ARG_RE.match(line)
            if am:
                current_param = am.group(1)
                args[current_param] = am.group(2).strip()
            elif current_param and line.strip() and line.startswith((" ", "\t")):
                args[current_param] = (args[current_param] + " " + line.strip()).strip()
            elif not line.strip():
                # 空行不重置，续行可能仍属于当前参数
                pass
        elif section is not None:
            # Returns/Raises 等区块内不收集 summary
            continue
        else:
            if not line.strip():
                if summary_lines:
                    # 段落结束；后续非 Args 区块（如示例）不再收集
                    section = "_after_summary"
                continue
            summary_lines.append(line.strip())
    return " ".join(summary_lines).strip(), args


def _type_to_schema(tp: Any) -> Dict[str, Any]:
    if tp is inspect.Parameter.empty or tp is Any or tp is None:
        return {"type": "string"}
    if tp is type(None):
        return {"type": "string"}
    if isinstance(tp, str):
        s = tp.strip().strip("'\"")
        low = s.lower()
        mapping = {
            "str": "string", "int": "integer", "float": "number",
            "bool": "boolean", "list": "array", "dict": "object",
            "any": "string", "none": "string", "nonetype": "string",
        }
        if low.startswith(("list[", "list ", "sequence[")):
            return {"type": "array"}
        if low.startswith(("dict[", "dict ", "mapping[")):
            return {"type": "object"}
        return {"type": mapping.get(low, "string")}
    if tp is str:
        return {"type": "string"}
    if tp is bool:
        return {"type": "boolean"}
    if tp is int:
        return {"type": "integer"}
    if tp is float:
        return {"type": "number"}
    if tp is list or tp is tuple or tp is set:
        return {"type": "array"}
    if tp is dict:
        return {"type": "object"}

    origin = typing.get_origin(tp)
    args = typing.get_args(tp)

    if origin is typing.Union or origin is types.UnionType:
        non_none = [a for a in args if a is not type(None)]
        if not non_none:
            return {"type": "string"}
        if len(non_none) == 1:
            return _type_to_schema(non_none[0])
        schemas = [_type_to_schema(a) for a in non_none]
        simple_types = []
        for s in schemas:
            t = s.get("type")
            if t and t not in simple_types:
                simple_types.append(t)
        if len(simple_types) == 1:
            return schemas[0]
        return {"anyOf": [{"type": t} for t in simple_types]}
    if origin in (list, tuple, set, frozenset):
        schema: Dict[str, Any] = {"type": "array"}
        if args:
            item = _type_to_schema(args[0])
            if item.get("type"):
                schema["items"] = {"type": item["type"]}
        return schema
    if origin is not None and (
        origin is dict
        or getattr(origin, "__name__", "") in ("dict", "Dict", "Mapping", "MutableMapping")
    ):
        return {"type": "object"}
    if origin is typing.Literal:
        return {"type": "string"}
    return {"type": "string"}


def _resolve_hints(func: Callable[..., Any]) -> Dict[str, Any]:
    try:
        return typing.get_type_hints(func)
    except Exception:
        return {}


def _params_schema(func: Callable[..., Any]) -> Dict[str, Any]:
    sig = inspect.signature(func)
    hints = _resolve_hints(func)
    _, arg_docs = _split_docstring(inspect.getdoc(func))
    properties: Dict[str, Any] = {}
    required: List[str] = []
    for pname, param in sig.parameters.items():
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        ann = hints.get(pname, param.annotation)
        schema = _type_to_schema(ann)
        desc = arg_docs.get(pname) or pname
        schema["description"] = desc
        properties[pname] = schema
        if param.default is inspect.Parameter.empty:
            required.append(pname)
    return {"type": "object", "properties": properties, "required": required}


def _make_tool(func: Callable[..., Any], *, source: str = "mcp", writes: bool = False) -> AgentTool:
    summary, _ = _split_docstring(inspect.getdoc(func))
    name = func.__name__
    if not summary:
        summary = name
    return AgentTool(
        name=name,
        description=summary,
        parameters=_params_schema(func),
        func=func,
        writes=writes,
        source=source,
    )


# ═══════════════════════════════════════════════════════════
# MCP 工具（单一来源：mcp_server.py）
# ═══════════════════════════════════════════════════════════

def _mcp_tool_functions() -> List[Callable[..., Any]]:
    """延迟导入 mcp_server，取注册的工具函数列表。"""
    try:
        import mcp_server  # 延迟导入：避免 import agent_core 时拖入 fastmcp
    except ModuleNotFoundError:
        import sys as _sys
        from pathlib import Path as _Path

        repo = str(_Path(__file__).resolve().parent.parent)
        if repo not in _sys.path:
            _sys.path.insert(0, repo)
        import mcp_server  # type: ignore[no-redef]

    funcs: List[Callable[..., Any]] = []
    tools_attr = getattr(mcp_server, "_TOOLS", None)
    if tools_attr:
        funcs = list(tools_attr)
    elif getattr(mcp_server, "_DIRECT_CALLS", None):
        funcs = list(mcp_server._DIRECT_CALLS.values())
    seen = set()
    out = []
    for fn in funcs:
        if callable(fn) and fn.__name__ not in seen:
            seen.add(fn.__name__)
            out.append(fn)
    return out


def _build_mcp_tools() -> List[AgentTool]:
    tools = []
    for fn in _mcp_tool_functions():
        tools.append(_make_tool(fn, source="mcp", writes=fn.__name__ in _WRITE_TOOLS))
    return tools


# ═══════════════════════════════════════════════════════════
# Agent 原生工具
# ═══════════════════════════════════════════════════════════

def _make_memory_tools(memory: Any) -> List[AgentTool]:
    def memory_add(content: str, tags: str = "") -> Dict[str, Any]:
        """保存一条长期记忆，供后续对话检索复用。

        Args:
            content: 要记住的内容（中文/英文均可）。
            tags: 可选标签，逗号或空格分隔。
        """
        item = memory.add(content, tags)
        return {"ok": True, "item": item}

    def memory_search(query: str, limit: int = 10) -> Dict[str, Any]:
        """按关键词/中文片段搜索长期记忆，返回最相关的条目。

        Args:
            query: 搜索关键词或短语。
            limit: 最多返回条数（默认 10）。
        """
        items = memory.search(query, limit=limit)
        return {"ok": True, "count": len(items), "items": items}

    def memory_list(limit: int = 50) -> Dict[str, Any]:
        """列出最近的长期记忆（最新在前）。

        Args:
            limit: 最多返回条数（默认 50）。
        """
        items = memory.list(limit=limit)
        return {"ok": True, "count": len(items), "items": items}

    def memory_delete(id: str) -> Dict[str, Any]:
        """按 id 删除一条长期记忆。

        Args:
            id: 记忆条目 id（来自 memory_list / memory_search）。
        """
        deleted = memory.delete(id)
        return {"ok": True, "deleted": deleted, "id": id}

    return [_make_tool(fn, source="agent") for fn in
            (memory_add, memory_search, memory_list, memory_delete)]


def _make_skill_tools(skills: Any) -> List[AgentTool]:
    def list_skills() -> Dict[str, Any]:
        """列出可用技能（名称与简介）。"""
        items = skills.list_skills()
        return {"ok": True, "count": len(items), "skills": items}

    def load_skill(name: str) -> Dict[str, Any]:
        """读取指定技能的完整说明（SKILL.md 正文）。

        Args:
            name: 技能名称（来自 list_skills）。
        """
        skill = skills.get(name)
        if skill is None:
            return {"ok": False, "error": f"未知技能: {name}"}
        return {"ok": True, "skill": skill}

    return [_make_tool(fn, source="agent") for fn in (list_skills, load_skill)]


def _make_experience_tools(agent_md: Any) -> List[AgentTool]:
    def experience_search(query: str, limit: int = 5) -> Dict[str, Any]:
        """检索 agent.md 经验摘要与经验库详情，返回最相关的经验条目。

        Args:
            query: 搜索关键词、问题或触发词（支持中文）。
            limit: 最多返回条数（默认 5）。
        """
        items = agent_md.search(query, limit=limit)
        return {"ok": True, "count": len(items), "items": items}

    def experience_get(id: str) -> Dict[str, Any]:
        """按 id 读取一条经验的完整内容（含经验库详情）。

        Args:
            id: 经验条目 id（来自 agent.md 摘要或 experience_search）。
        """
        item = agent_md.get_experience(id)
        if item is None:
            return {"ok": False, "error": f"未找到经验: {id}"}
        return {"ok": True, "item": item}

    def experience_list(limit: int = 20) -> Dict[str, Any]:
        """列出最近的 agent.md 经验摘要（最新在前）。

        Args:
            limit: 最多返回条数（默认 20）。
        """
        items = agent_md.list_experiences(limit=limit)
        status = agent_md.status() if hasattr(agent_md, "status") else {}
        return {"ok": True, "count": len(items), "items": items, "status": status}

    def experience_add(summary: str, detail: str = "", tags: str = "", triggers: str = "") -> Dict[str, Any]:
        """新增或更新一条长期经验并写入 agent.md（过大时自动分层移入经验库）。

        Args:
            summary: 一句话经验摘要（必填，需概括规则/结论）。
            detail: 详细说明、步骤或反例（可选）。
            tags: 标签，逗号或空格分隔（可选）。
            triggers: 触发关键词，逗号或空格分隔（可选，用于今后自动匹配）。
        """
        res = agent_md.record_experience(
            summary=summary,
            detail=detail,
            tags=tags,
            triggers=triggers,
            source="tool",
        )
        return {"ok": True, **res}

    return [_make_tool(fn, source="agent") for fn in
            (experience_search, experience_get, experience_list, experience_add)]


# ═══════════════════════════════════════════════════════════
# 公共 API
# ═══════════════════════════════════════════════════════════

def build_builtin_tools(memory: Any = None, skills: Any = None,
                        include_agent_tools: bool = True,
                        agent_md: Any = None) -> List[AgentTool]:
    """构建内置工具列表：MCP 工具 + 可选 Agent 原生工具（记忆 / 技能 / agent.md 经验）。"""
    tools = _build_mcp_tools()
    if include_agent_tools:
        if memory is not None and hasattr(memory, "add") and hasattr(memory, "search"):
            tools.extend(_make_memory_tools(memory))
        if skills is not None and hasattr(skills, "list_skills") and hasattr(skills, "get"):
            tools.extend(_make_skill_tools(skills))
        if (agent_md is not None
                and hasattr(agent_md, "search")
                and hasattr(agent_md, "get_experience")
                and hasattr(agent_md, "record_experience")):
            tools.extend(_make_experience_tools(agent_md))
    return tools


def build_tool_schemas(tools: List[AgentTool]) -> List[Dict[str, Any]]:
    """转换为 OpenAI function-calling 工具定义列表。"""
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            },
        }
        for t in tools
    ]


def _jsonable(obj: Any) -> Any:
    return json.loads(json.dumps(obj, ensure_ascii=False, default=str))


def call_tool(tools: List[AgentTool], name: str, arguments: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """调用工具，永不抛异常；始终返回 JSON 可序列化的 dict。"""
    by_name = {t.name: t for t in tools}
    tool = by_name.get(name)
    if tool is None:
        return {"ok": False, "error": f"未知工具: {name}"}
    if arguments is None:
        args: Dict[str, Any] = {}
    elif isinstance(arguments, dict):
        args = arguments
    else:
        return {"ok": False, "error": f"参数必须是 JSON 对象: {type(arguments).__name__}"}
    try:
        result = tool.func(**args)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc) or type(exc).__name__}
    if isinstance(result, dict) and "ok" in result:
        wrapped: Dict[str, Any] = result
    else:
        wrapped = {"ok": True, "result": result}
    try:
        return _jsonable(wrapped)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"结果无法序列化: {exc}"}


_HEX_PREVIEW_KEYS = (
    "rx_hex", "tx_hex", "frame_hex", "request_hex", "response_hex", "raw_hex",
)

_TOP_META_KEYS = (
    "ok", "error", "status", "summary", "frame_type", "protocol", "protocol_name",
    "command", "byte_length", "rx_byte_length", "timed_out", "elapsed_ms",
    "frame_count", "row_count", "row_offset", "rows_returned", "next_row_offset",
    "has_more", "rows_truncated", "parse_ref", "parse_hint", "hint", "message",
    "dropped_pending_bytes", "wait_ms", "quiet_ms", "detected", "verification",
    "validation", "ed_wrapper",
)

_PARSE_ITEM_KEYS = (
    "ok", "index", "frame_index", "protocol", "protocol_name", "byte_length",
    "frame_bytes", "status", "frame_type", "summary", "parse_ref", "row_count",
    "row_offset", "rows_returned", "has_more", "next_row_offset", "rows_truncated",
    "frame_hex_omitted", "from_parse_ref", "rows_available", "rows_hint",
    "parse_hint", "error", "detected", "verification", "validation", "ed_wrapper",
    "timed_out", "elapsed_ms", "message", "hint",
)


def _compact_json_len(obj: Any) -> int:
    try:
        return len(json.dumps(obj, ensure_ascii=False, default=str, separators=(",", ":")))
    except Exception:
        return len(str(obj))


def _shorten_text(value: Any, keep: int = 160) -> Tuple[str, bool, int]:
    text = str(value)
    if len(text) <= keep:
        return text, False, len(text)
    return text[:keep].rstrip() + "…", True, len(text)


def _compact_value(value: Any, keep: int = 160) -> Any:
    if isinstance(value, str):
        return _shorten_text(value, keep)[0]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, dict):
        if _compact_json_len(value) <= 320:
            return value
        return {"_truncated": True, "keys": [str(k) for k in list(value.keys())[:12]]}
    if isinstance(value, (list, tuple, set)):
        seq = list(value)
        if _compact_json_len(seq) <= 320:
            return seq
        return {"_truncated": True, "type": "list", "count": len(seq)}
    return _shorten_text(value, keep)[0]


def _compact_row(row: Any) -> Any:
    if not isinstance(row, dict):
        return _compact_value(row, 120)
    out: Dict[str, Any] = {}
    for key, value in row.items():
        if isinstance(value, str) and len(value) > 120:
            out[key] = _shorten_text(value, 120)[0]
            out[f"{key}_truncated"] = True
        else:
            out[key] = _compact_value(value, 120)
    return out


def _new_rows_slot(src: Dict[str, Any], dst: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """把 src 的 rows / 分页状态装进 dst，返回行槽状态；无 rows 键返回 None。"""
    if "rows" not in src or not isinstance(src.get("rows"), list):
        return None
    rows = list(src.get("rows") or [])
    try:
        offset = max(0, int(src.get("row_offset") or 0))
    except (TypeError, ValueError):
        offset = 0
    try:
        total = int(src.get("row_count") if src.get("row_count") is not None else offset + len(rows))
    except (TypeError, ValueError):
        total = offset + len(rows)
    total = max(total, offset + len(rows))
    orig_has_more = bool(src.get("has_more"))
    if not orig_has_more:
        orig_has_more = (
            offset + len(rows) < total
            or src.get("next_row_offset") is not None
        )
    dst["row_count"] = total
    dst["rows"] = []
    dst["row_offset"] = offset
    dst["rows_returned"] = 0
    dst["rows_shown"] = 0
    dst["rows_omitted"] = total - offset
    dst["has_more"] = True
    dst["next_row_offset"] = offset
    dst["rows_truncated"] = True
    return {
        "rows": rows,
        "offset": offset,
        "total": total,
        "orig_has_more": orig_has_more,
        "orig_next": src.get("next_row_offset"),
        "orig_rows_truncated": bool(src.get("rows_truncated")),
    }


def _finalize_rows_slot(dst: Dict[str, Any], state: Dict[str, Any], shown: int) -> None:
    rows = state["rows"]
    n_rows = len(rows)
    offset = state["offset"]
    total = state["total"]
    dst["rows_shown"] = shown
    dst["rows_returned"] = shown
    if shown < n_rows:
        next_off = offset + shown
        dst["has_more"] = True
        dst["rows_truncated"] = True
        dst["next_row_offset"] = next_off
        dst["rows_omitted"] = max(0, total - next_off)
        return
    if state["orig_has_more"] or offset + n_rows < total:
        dst["has_more"] = True
        dst["rows_truncated"] = True
        try:
            nxt = int(state["orig_next"])
        except (TypeError, ValueError):
            nxt = offset + n_rows
        dst["next_row_offset"] = nxt
        dst["rows_omitted"] = max(0, total - nxt)
    else:
        dst["has_more"] = False
        dst.pop("next_row_offset", None)
        if offset > 0 or state["orig_rows_truncated"]:
            dst["rows_truncated"] = True
        else:
            dst.pop("rows_truncated", None)
        dst["rows_omitted"] = 0


def _extract_parse_ref(payload: Dict[str, Any]) -> str:
    ref = payload.get("parse_ref")
    if ref:
        return str(ref)
    pf = payload.get("parsed_frames")
    if isinstance(pf, list):
        for item in pf:
            if isinstance(item, dict) and item.get("parse_ref"):
                return str(item["parse_ref"])
    pr = payload.get("parsed_raw")
    if isinstance(pr, dict) and pr.get("parse_ref"):
        return str(pr["parse_ref"])
    return ""


def summarize_tool_result(result: Dict[str, Any], max_chars: int = 6000) -> str:
    """把工具结果序列化为字符串供模型阅读。

    超长时**不再直接切 JSON 字符串**，而是输出合法的结构化摘要：
    - 缩短超长 hex / 嵌套结构，保留 ok / error / status / parse_ref /
      row_count / next_row_offset / has_more 等关键元信息；
    - 在字符预算内尽量多保留 rows；未返回的行可用
      ``parse_frame(parse_ref=..., row_offset=next_row_offset)`` 继续分页。
    """
    payload = result if isinstance(result, dict) else {"ok": True, "result": result}
    full_text = json.dumps(payload, ensure_ascii=False, default=str)
    limit = max(1, int(max_chars or 6000))
    if len(full_text) <= limit:
        return full_text

    out: Dict[str, Any] = {
        "_truncated": True,
        "_original_chars": len(full_text),
    }
    handled = set()

    # 1) 顶层优先元信息（短字段优先保留）
    for key in _TOP_META_KEYS:
        if key not in payload or key in handled:
            continue
        handled.add(key)
        value = payload[key]
        if key in ("detected", "verification", "validation", "ed_wrapper"):
            out[key] = _compact_value(value, 120)
        elif isinstance(value, str) and len(value) > 240:
            out[key] = _shorten_text(value, 240)[0]
            out[f"{key}_truncated"] = True
            out[f"{key}_chars"] = len(value)
        else:
            out[key] = _compact_value(value, 240)

    # 2) 顶层长 hex / frames（保留开头预览，供识别帧头）
    for key in _HEX_PREVIEW_KEYS:
        if key not in payload or key in handled:
            continue
        handled.add(key)
        value = payload[key]
        if isinstance(value, str):
            preview, was, size = _shorten_text(value, 140)
            out[key] = preview
            if was:
                out[f"{key}_truncated"] = True
                out[f"{key}_chars"] = size
        else:
            out[key] = _compact_value(value, 140)
    if "frames" in payload and "frames" not in handled and isinstance(payload["frames"], list):
        handled.add("frames")
        frames = payload["frames"]
        previews = [
            _shorten_text(item, 120)[0] if isinstance(item, str) else _compact_value(item, 120)
            for item in frames[:2]
        ]
        out["frames"] = previews
        if len(frames) > 2 or any(len(str(x)) > 120 for x in frames):
            out["frames_truncated"] = True
        out["frames_total"] = len(frames)

    # 3) rows / parsed_frames / parsed_raw（记录分页槽位）
    slots: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    top_slot = _new_rows_slot(payload, out)
    if top_slot is not None:
        handled.add("rows")
        slots.append((out, top_slot))

    children: List[Dict[str, Any]] = []
    if "parsed_frames" in payload and "parsed_frames" not in handled:
        handled.add("parsed_frames")
        if isinstance(payload["parsed_frames"], list):
            for idx, item in enumerate(payload["parsed_frames"]):
                if not isinstance(item, dict):
                    children.append(_compact_value(item, 120))
                    continue
                child: Dict[str, Any] = {}
                for key in _PARSE_ITEM_KEYS:
                    if key in item and key != "rows":
                        child[key] = _compact_value(item[key], 160)
                if isinstance(item.get("frame_hex"), str):
                    preview, was, _size = _shorten_text(item["frame_hex"], 120)
                    child["frame_hex"] = preview
                    if was:
                        child["frame_hex_truncated"] = True
                child.setdefault("index", item.get("frame_index", idx))
                slot = _new_rows_slot(item, child)
                if slot is not None:
                    slots.append((child, slot))
                children.append(child)
            if len(children) > 2:
                out["parsed_frames_truncated"] = True
                out["parsed_frames_total"] = len(children)
                children = children[:2]
                keep_ids = {id(c) for c in children if isinstance(c, dict)}
                slots = [(dst, st) for dst, st in slots if dst is out or id(dst) in keep_ids]
            out["parsed_frames"] = children
        else:
            out["parsed_frames"] = _compact_value(payload["parsed_frames"], 160)

    if "parsed_raw" in payload and "parsed_raw" not in handled:
        handled.add("parsed_raw")
        item = payload["parsed_raw"]
        if isinstance(item, dict):
            child = {}
            for key in _PARSE_ITEM_KEYS:
                if key in item and key != "rows":
                    child[key] = _compact_value(item[key], 160)
            if isinstance(item.get("frame_hex"), str):
                preview, was, _size = _shorten_text(item["frame_hex"], 120)
                child["frame_hex"] = preview
                if was:
                    child["frame_hex_truncated"] = True
            slot = _new_rows_slot(item, child)
            if slot is not None:
                slots.append((child, slot))
            out["parsed_raw"] = child
        else:
            out["parsed_raw"] = _compact_value(item, 160)

    if "parsed" in payload and "parsed" not in handled:
        handled.add("parsed")
        value = payload["parsed"]
        if _compact_json_len(value) <= 400:
            out["parsed"] = value
        elif isinstance(value, dict):
            out["parsed"] = {"_truncated": True, "keys": [str(k) for k in list(value.keys())[:15]]}
        else:
            out["parsed"] = {"_truncated": True, "type": type(value).__name__}

    # 4) 其余字段
    for key, value in payload.items():
        if key in handled:
            continue
        if isinstance(value, str):
            preview, was, size = _shorten_text(value, 160)
            out[key] = preview
            if was:
                out[f"{key}_truncated"] = True
                out[f"{key}_chars"] = size
        else:
            out[key] = _compact_value(value, 160)

    slot_map = {id(dst): state for dst, state in slots}

    # 5) 预算内尽量填 rows
    reserve = 32
    for dst, state in slots:
        bucket: List[Any] = []
        dst["rows"] = bucket
        filled = 0
        for row in state["rows"]:
            bucket.append(_compact_row(row))
            if _compact_json_len(out) > limit - reserve:
                bucket.pop()
                break
            filled += 1
        _finalize_rows_slot(dst, state, filled)

    # 6) 仍超限：按优先级移除可选内容
    removable = [
        "parsed", "detected", "validation", "verification", "ed_wrapper",
        "overlays", "plugins", "tx_hex", "frames", "rx_hex",
        "frames_truncated", "frames_total", "tx_hex_truncated", "tx_hex_chars",
    ]
    for key in removable:
        if _compact_json_len(out) <= limit:
            break
        out.pop(key, None)

    essentials = {
        "ok", "error", "_truncated", "_original_chars", "parse_ref", "status",
        "summary", "protocol", "protocol_name", "frame_type", "row_count",
        "rows_shown", "rows_returned", "next_row_offset", "has_more",
        "rows_truncated", "parse_hint", "parsed_frames", "parsed_raw", "rows",
        "rx_byte_length", "timed_out",
    }
    for key in list(out.keys()):
        if _compact_json_len(out) <= limit:
            break
        if key not in essentials:
            out.pop(key, None)

    if _compact_json_len(out) > limit:
        for child in list(out.get("parsed_frames") or []) + ([out.get("parsed_raw")] if isinstance(out.get("parsed_raw"), dict) else []):
            if not isinstance(child, dict):
                continue
            for key in ("frame_hex", "frame_hex_truncated", "detected", "verification",
                        "parse_hint", "rows_hint", "ed_wrapper", "summary"):
                child.pop(key, None)
                if _compact_json_len(out) <= limit:
                    break
            if _compact_json_len(out) <= limit:
                break

    if _compact_json_len(out) > limit:
        owners = [out] + [c for c in (out.get("parsed_frames") or []) if isinstance(c, dict)]
        if isinstance(out.get("parsed_raw"), dict):
            owners.append(out["parsed_raw"])
        for owner in owners:
            state = slot_map.get(id(owner))
            if state is None:
                continue
            bucket = owner.get("rows")
            if not isinstance(bucket, list):
                continue
            while bucket and _compact_json_len(out) > limit:
                bucket.pop()
            _finalize_rows_slot(owner, state, len(bucket))
            if _compact_json_len(out) <= limit:
                break

    # 7) 极小预算兜底：返回最小合法 JSON
    if _compact_json_len(out) > limit:
        minimal: Dict[str, Any] = {"ok": payload.get("ok"), "_truncated": True}
        ref = _extract_parse_ref(payload)
        if ref:
            candidate = dict(minimal)
            candidate["parse_ref"] = ref
            if _compact_json_len(candidate) <= limit:
                minimal = candidate
        for key in ("error", "row_count", "has_more", "next_row_offset"):
            if key in payload and payload[key] is not None:
                candidate = dict(minimal)
                candidate[key] = _compact_value(payload[key], 80)
                if _compact_json_len(candidate) <= limit:
                    minimal = candidate
        out = minimal

    try:
        return json.dumps(out, ensure_ascii=False, default=str, separators=(",", ":"))
    except Exception:
        return json.dumps(
            {"ok": False, "_truncated": True, "error": "结果无法序列化"},
            ensure_ascii=False,
            separators=(",", ":"),
        )


__all__ = [
    "AgentTool",
    "build_builtin_tools",
    "build_tool_schemas",
    "call_tool",
    "summarize_tool_result",
]
