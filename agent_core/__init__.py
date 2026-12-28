# -*- coding: utf-8 -*-
"""Agent Core —— 无头 AI Agent 内核（纯 Python，不 import Qt / fastmcp / openai）。

公开契约（FROZEN CONTRACT）全部在此导出。
"""

from .agent_md import (
    DEFAULT_AGENT_MD_CONTENT,
    AgentMdStore,
    default_agent_md_path,
    ensure_agent_md,
    parse_experience_json,
)
from .config import (
    DEFAULT_AGENT_CONFIG,
    get_active_profile,
    list_model_profiles,
    load_agent_config,
    save_agent_config,
)
from .llm_client import LLMClient, LLMError
from .memory import MemoryStore
from .session import AgentSession, SessionStore
from .skills import SkillRegistry
from .system_prompt import build_system_prompt
from .tool_registry import (
    AgentTool,
    build_builtin_tools,
    build_tool_schemas,
    call_tool,
    summarize_tool_result,
)

__all__ = [
    "DEFAULT_AGENT_CONFIG",
    "load_agent_config",
    "save_agent_config",
    "list_model_profiles",
    "get_active_profile",
    "LLMClient",
    "LLMError",
    "AgentTool",
    "build_builtin_tools",
    "build_tool_schemas",
    "call_tool",
    "summarize_tool_result",
    "MemoryStore",
    "SkillRegistry",
    "AgentMdStore",
    "ensure_agent_md",
    "default_agent_md_path",
    "DEFAULT_AGENT_MD_CONTENT",
    "parse_experience_json",
    "build_system_prompt",
    "AgentSession",
    "SessionStore",
]
