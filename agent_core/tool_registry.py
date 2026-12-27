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
from typing import Any, Callable, Dict, List, Optional, Union

_WRITE_TOOLS = {
    "save_test_case", "delete_test_case",
    "propose_overlay", "promote_overlay",
    "propose_parser_plugin", "promote_parser_plugin",
    "rollback_evolution_asset",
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


# ═══════════════════════════════════════════════════════════
# 公共 API
# ═══════════════════════════════════════════════════════════

def build_builtin_tools(memory: Any = None, skills: Any = None,
                        include_agent_tools: bool = True) -> List[AgentTool]:
    """构建内置工具列表：MCP 工具 + 可选 Agent 原生工具。"""
    tools = _build_mcp_tools()
    if include_agent_tools:
        if memory is not None and hasattr(memory, "add") and hasattr(memory, "search"):
            tools.extend(_make_memory_tools(memory))
        if skills is not None and hasattr(skills, "list_skills") and hasattr(skills, "get"):
            tools.extend(_make_skill_tools(skills))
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


def summarize_tool_result(result: Dict[str, Any], max_chars: int = 6000) -> str:
    """把工具结果序列化为字符串供模型阅读；过长时截断并标注。"""
    text = json.dumps(result, ensure_ascii=False, default=str)
    limit = max(1, int(max_chars or 6000))
    if len(text) > limit:
        return text[:limit] + "…(已截断)"
    return text


__all__ = [
    "AgentTool",
    "build_builtin_tools",
    "build_tool_schemas",
    "call_tool",
    "summarize_tool_result",
]
