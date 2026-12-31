# -*- coding: utf-8 -*-
"""Reflex Web 版 AI 助手纯逻辑层（无 reflex / 无 Qt 依赖）。

职责：
- ``mask_key``：API key 打码（发送到前端的永远只有打码值）
- 对话消息模型 + ``on_event`` 事件 reducer（用户消息、助手文本累积、工具卡片）
- 模型 Profile 读写/切换（优先 ``llm_api_manager``，Web 打包排除 PySide6 时直接读 config.json）
- Agent 设置（``agent_core.load_agent_config/save_agent_config``）与记忆（``MemoryStore``）
- ``BackgroundRunner``：工作线程跑 ``AgentSession.run``，事件只进队列，供 async 生成器轮询

模块可被脚本 / pytest 直接导入（不需要 Reflex 运行时）。
"""

from __future__ import annotations

import copy
import json
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_core import (  # noqa: E402
    AgentSession,
    MemoryStore,
    load_agent_config,
    save_agent_config,
)
from atomic_io import atomic_write_json, read_json  # noqa: E402

# ═══════════════════════════════════════════════════════════════
# API key 打码
# ═══════════════════════════════════════════════════════════════


def mask_key(key: Any) -> str:
    """API key 打码：如 ``sk-…abcd``；空值返回空串。永不返回完整 key。"""
    s = str(key or "").strip()
    if not s:
        return ""
    if len(s) <= 4:
        return "…" + s[-1:]
    if len(s) <= 8:
        return s[:1] + "…" + s[-2:]
    if s.startswith("sk-"):
        return "sk-…" + s[-4:]
    return s[:2] + "…" + s[-4:]


# ═══════════════════════════════════════════════════════════════
# 对话模型与事件 reducer
# ═══════════════════════════════════════════════════════════════

TOOL_SUMMARY_LIMIT = 300
TOOL_DETAIL_LIMIT = 1200
TOOL_ARGS_LIMIT = 80


def truncate_text(text: Any, limit: int = TOOL_SUMMARY_LIMIT) -> str:
    """截断文本并标注总长；limit<=0 时不截断。"""
    s = str(text or "")
    if limit <= 0 or len(s) <= limit:
        return s
    return s[:limit] + f"…（已截断，共 {len(s)} 字）"


def tool_args_preview(arguments: Any, limit: int = TOOL_ARGS_LIMIT) -> str:
    """工具参数的一行摘要（JSON 紧凑形式，按长度截断）。"""
    try:
        text = json.dumps(
            arguments if arguments is not None else {},
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        )
    except Exception:
        text = str(arguments)
    if len(text) > limit:
        text = text[:limit] + "…"
    return text


def new_conversation() -> Dict[str, Any]:
    """空对话模型。``messages`` 含 user / assistant 两种角色。"""
    return {"messages": [], "error": "", "cancelled": False}


def _assistant_message() -> Dict[str, Any]:
    return {
        "role": "assistant",
        "content": "",
        "current": "",
        "tools": [],
        "done": False,
        "error": "",
        "cancelled": False,
    }


def _ensure_assistant(conv: Dict[str, Any]) -> Dict[str, Any]:
    msgs = conv.setdefault("messages", [])
    if not msgs or not isinstance(msgs[-1], dict) or msgs[-1].get("role") != "assistant":
        msgs.append(_assistant_message())
    return msgs[-1]


def _flush_current(msg: Dict[str, Any]) -> None:
    cur = str(msg.get("current") or "")
    if not cur:
        return
    prev = str(msg.get("content") or "")
    msg["content"] = (prev + "\n\n" + cur) if prev else cur
    msg["current"] = ""


def start_turn(conv: Dict[str, Any], user_text: str) -> Dict[str, Any]:
    """用户发送消息：追加用户气泡 + 助手占位消息（返回新副本）。"""
    c = copy.deepcopy(conv)
    c["error"] = ""
    c["cancelled"] = False
    c.setdefault("messages", [])
    c["messages"].append({"role": "user", "content": str(user_text or "")})
    c["messages"].append(_assistant_message())
    return c


def _find_tool_card(
    msg: Dict[str, Any],
    call_id: Any,
    name: Any,
    only_running: bool = False,
) -> Optional[Dict[str, Any]]:
    tools = msg.setdefault("tools", [])
    cid = str(call_id or "")
    if cid:
        for card in reversed(tools):
            if str(card.get("id") or "") == cid:
                if only_running and card.get("status") != "running":
                    continue
                return card
    nm = str(name or "")
    for card in reversed(tools):
        if nm and str(card.get("name") or "") == nm:
            if only_running and card.get("status") != "running":
                continue
            return card
    return None


def _new_tool_card(
    call_id: Any,
    name: Any,
    arguments: Any,
) -> Dict[str, Any]:
    return {
        "id": str(call_id or ""),
        "name": str(name or ""),
        "arguments": arguments if isinstance(arguments, dict) else {},
        "args_preview": tool_args_preview(arguments),
        "status": "running",
        "ok": None,
        "summary": "",
        "detail": "",
        "error": "",
    }


def apply_event(conv: Dict[str, Any], event: Any) -> Dict[str, Any]:
    """把一条 ``AgentSession`` on_event 事件应用到对话模型（返回新副本）。

    支持：assistant_delta / assistant_complete / tool_call / tool_result /
    tool_denied / final / error / cancelled；其他事件（usage 等）忽略。
    """
    c = copy.deepcopy(conv)
    if not isinstance(event, dict):
        return c
    etype = str(event.get("type") or "")

    if etype == "assistant_delta":
        msg = _ensure_assistant(c)
        msg["current"] = str(msg.get("current") or "") + str(event.get("text") or "")
    elif etype == "assistant_complete":
        msg = _ensure_assistant(c)
        # 模型本轮完整文本为权威值（覆盖 delta 拼接结果）
        msg["current"] = str(event.get("content") or "")
    elif etype == "tool_call":
        msg = _ensure_assistant(c)
        _flush_current(msg)
        card = _new_tool_card(event.get("id"), event.get("name"), event.get("arguments"))
        msg.setdefault("tools", []).append(card)
    elif etype == "tool_result":
        msg = _ensure_assistant(c)
        card = _find_tool_card(msg, event.get("id"), event.get("name"))
        if card is None:
            card = _new_tool_card(event.get("id"), event.get("name"), {})
            msg.setdefault("tools", []).append(card)
        ok = bool(event.get("ok"))
        card["ok"] = ok
        card["status"] = "ok" if ok else "error"
        summary = str(event.get("summary") or "")
        card["summary"] = truncate_text(summary, TOOL_SUMMARY_LIMIT)
        card["detail"] = truncate_text(summary, TOOL_DETAIL_LIMIT)
        result = event.get("result")
        if isinstance(result, dict) and result.get("error"):
            card["error"] = truncate_text(result.get("error"), TOOL_SUMMARY_LIMIT)
    elif etype == "tool_denied":
        msg = _ensure_assistant(c)
        card = _find_tool_card(msg, event.get("id"), event.get("name"), only_running=True)
        if card is None:
            card = _new_tool_card(event.get("id"), event.get("name"), event.get("arguments"))
            msg.setdefault("tools", []).append(card)
        card["ok"] = False
        card["status"] = "denied"
        if str(event.get("reason") or "") == "readonly":
            card["summary"] = "只读模式禁止写操作"
        else:
            card["summary"] = "用户拒绝了该写操作"
    elif etype == "final":
        msg = _ensure_assistant(c)
        content = str(event.get("content") or "")
        _flush_current(msg)
        if content and not msg.get("content"):
            msg["content"] = content
        msg["current"] = ""
        msg["done"] = True
    elif etype == "cancelled":
        msg = _ensure_assistant(c)
        _flush_current(msg)
        msg["cancelled"] = True
        msg["done"] = True
        c["cancelled"] = True
    elif etype == "error":
        msg = _ensure_assistant(c)
        _flush_current(msg)
        err = str(event.get("message") or "未知错误")
        msg["error"] = err
        msg["done"] = True
        c["error"] = err
        if not msg.get("content"):
            msg["content"] = f"⚠ 错误：{err}"

    return c


def apply_events(conv: Dict[str, Any], events: List[Any]) -> Dict[str, Any]:
    """顺序应用多条事件。"""
    out = conv
    for ev in events:
        out = apply_event(out, ev)
    return out


def finalize_turn(conv: Dict[str, Any], result: Any) -> Dict[str, Any]:
    """把 ``run`` 返回结果收尾进模型：失败且未发过 error/cancelled 事件时补错误、结束态。"""
    c = copy.deepcopy(conv)
    if isinstance(result, dict) and not result.get("ok"):
        err = str(result.get("error") or "")
        if err and err != "cancelled" and not c.get("error") and not c.get("cancelled"):
            c = apply_event(c, {"type": "error", "message": err})
    msgs = c.get("messages") or []
    if msgs and isinstance(msgs[-1], dict) and msgs[-1].get("role") == "assistant":
        msg = msgs[-1]
        _flush_current(msg)
        msg["done"] = True
    return c


def describe_event(event: Any) -> str:
    """把事件转为输入框下方的简短状态文案。"""
    if not isinstance(event, dict):
        return ""
    etype = str(event.get("type") or "")
    if etype == "tool_call":
        return f"正在调用工具：{event.get('name') or ''}"
    if etype == "tool_result":
        return f"工具完成：{event.get('name') or ''}"
    if etype == "tool_denied":
        return f"工具被拒绝：{event.get('name') or ''}"
    if etype == "assistant_delta":
        return "正在生成回复…"
    if etype == "cancelled":
        return "已停止"
    if etype == "error":
        return "发生错误"
    return ""


# ═══════════════════════════════════════════════════════════════
# 模型 Profile 读写（复用桌面 config.json 的 llm_profiles 段）
# ═══════════════════════════════════════════════════════════════


def _config_file() -> Path:
    import app_paths

    return Path(app_paths.data_path("config.json"))


def _read_profiles_file(path: Any) -> Dict[str, Any]:
    raw = read_json(Path(str(path)).expanduser(), default=None)
    if not isinstance(raw, dict):
        return {"profiles": [], "active": ""}
    data = raw.get("llm_profiles")
    if not isinstance(data, dict):
        data = {"profiles": [], "active": ""}
    profiles = data.get("profiles")
    if not isinstance(profiles, list):
        profiles = []
    active = data.get("active", "")
    if not isinstance(active, str):
        active = ""
    # 旧 llm 段只读迁移（与 llm_api_manager / agent_core 同口径）
    clean = [copy.deepcopy(p) for p in profiles if isinstance(p, dict)]
    if not clean:
        old_llm = raw.get("llm")
        if isinstance(old_llm, dict):
            ep = str(old_llm.get("endpoint", "") or "")
            key = str(old_llm.get("api_key", "") or "")
            model = str(old_llm.get("model", "") or "")
            if ep and key:
                clean = [
                    {
                        "name": "默认配置",
                        "provider": "自定义",
                        "protocol": "openai",
                        "endpoint": ep,
                        "api_key": key,
                        "model": model,
                    }
                ]
                active = "默认配置"
    return {"profiles": clean, "active": active}


def load_profiles(path: Any = None) -> Dict[str, Any]:
    """加载 Profile 数据 ``{"profiles": [...], "active": name}``。

    path 为空时优先调用 ``llm_api_manager.load_profiles``（桌面端单一来源）；
    Web 打包环境排除 PySide6 导入失败时，按同一 config.json 结构直接读取。
    """
    if path is None:
        try:
            import llm_api_manager

            return llm_api_manager.load_profiles()
        except Exception:
            path = _config_file()
    return _read_profiles_file(path)


def save_profiles(data: Dict[str, Any], path: Any = None) -> None:
    """保存 Profile 数据；顺序与 ``load_profiles`` 对应。"""
    payload = {
        "profiles": copy.deepcopy(list((data or {}).get("profiles") or [])),
        "active": str((data or {}).get("active") or ""),
    }
    if path is None:
        try:
            import llm_api_manager

            llm_api_manager.save_profiles(payload)
            return
        except Exception:
            path = _config_file()
    p = Path(str(path)).expanduser()
    raw = read_json(p, default=None)
    cfg = raw if isinstance(raw, dict) else {}
    cfg["llm_profiles"] = payload
    atomic_write_json(p, cfg, indent=2, ensure_ascii=False)


def get_active_profile(path: Any = None) -> Optional[Dict[str, Any]]:
    """当前活跃 Profile；无 active 时回落第一个；无配置返回 None。"""
    data = load_profiles(path)
    profiles = [p for p in data.get("profiles", []) if isinstance(p, dict)]
    if not profiles:
        return None
    active = data.get("active", "")
    for p in profiles:
        if active and p.get("name") == active:
            item = copy.deepcopy(p)
            item["active"] = True
            return item
    item = copy.deepcopy(profiles[0])
    item["active"] = True
    return item


# 仅在 Web 打包（PySide6 被排除）时使用的内置预设兜底；开发态直接用
# llm_api_manager.PROVIDER_PRESETS（单一来源）。
_FALLBACK_PRESETS: Dict[str, Dict[str, str]] = {
    "OpenAI": {
        "protocol": "openai",
        "endpoint": "https://api.openai.com/v1",
        "models": "gpt-4o,gpt-4o-mini,gpt-3.5-turbo",
    },
    "Anthropic Claude": {
        "protocol": "anthropic",
        "endpoint": "https://api.anthropic.com",
        "models": "claude-sonnet-4-20250514,claude-opus-4-20250514,claude-3-5-haiku-20241022",
    },
    "Azure OpenAI": {
        "protocol": "azure_openai",
        "endpoint": "",
        "api_version": "2024-10-21",
        "models": "gpt-4o,gpt-4o-mini,gpt-4-turbo",
    },
    "DeepSeek": {
        "protocol": "openai",
        "endpoint": "https://api.deepseek.com/v1",
        "models": "deepseek-chat,deepseek-coder",
    },
    "Google Gemini": {
        "protocol": "gemini",
        "endpoint": "https://generativelanguage.googleapis.com/v1beta",
        "models": "gemini-2.0-flash,gemini-1.5-pro,gemini-1.5-flash",
    },
    "Ollama (本地)": {
        "protocol": "ollama",
        "endpoint": "http://localhost:11434",
        "models": "llama3,qwen2,codellama,mistral",
    },
    "LM Studio (本地)": {
        "protocol": "openai",
        "endpoint": "http://localhost:1234/v1",
        "models": "",
    },
    "自定义": {"protocol": "openai", "endpoint": "", "models": ""},
}


def provider_presets() -> Dict[str, Dict[str, str]]:
    """供应商预设：开发态从 ``llm_api_manager.PROVIDER_PRESETS`` 读取。"""
    try:
        import llm_api_manager

        presets = getattr(llm_api_manager, "PROVIDER_PRESETS", None)
        if isinstance(presets, dict) and presets:
            return copy.deepcopy(presets)
    except Exception:
        pass
    return copy.deepcopy(_FALLBACK_PRESETS)


def active_profile_name(data: Optional[Dict[str, Any]] = None) -> str:
    """active 名称；若为空但已有 profile，返回第一个名字（与 get_active_profile 一致）。"""
    d = data if isinstance(data, dict) else load_profiles()
    profiles = [p for p in d.get("profiles", []) if isinstance(p, dict)]
    active = str(d.get("active") or "")
    names = [str(p.get("name") or "") for p in profiles]
    if active and active in names:
        return active
    return names[0] if names else ""


def masked_profiles_view(data: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """前端展示用 Profile 列表：api_key 只含打码值，不含完整 key。"""
    d = data if isinstance(data, dict) else load_profiles()
    active = active_profile_name(d)
    out: List[Dict[str, Any]] = []
    for p in d.get("profiles", []):
        if not isinstance(p, dict):
            continue
        name = str(p.get("name") or "")
        key = str(p.get("api_key") or "")
        out.append(
            {
                "name": name,
                "provider": str(p.get("provider") or ""),
                "protocol": str(p.get("protocol") or "openai"),
                "endpoint": str(p.get("endpoint") or ""),
                "model": str(p.get("model") or ""),
                "api_key_masked": mask_key(key),
                "has_key": bool(key),
                "active": bool(name and name == active),
            }
        )
    return out


def find_profile(name: str, data: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """按名字找原始 Profile 副本（供后端编辑/删除用，不要放进前端 State）。"""
    d = data if isinstance(data, dict) else load_profiles()
    for p in d.get("profiles", []):
        if isinstance(p, dict) and str(p.get("name") or "") == str(name or ""):
            return copy.deepcopy(p)
    return None


def set_active_profile(data: Any, name: str) -> bool:
    """在 data 上设置 active（原地修改，返回是否成功找到该 profile）。"""
    if not isinstance(data, dict):
        return False
    target = str(name or "")
    names = [
        str(p.get("name") or "")
        for p in data.get("profiles", [])
        if isinstance(p, dict)
    ]
    if not target or target not in names:
        return False
    data["active"] = target
    return True


def build_profile(
    form: Dict[str, Any],
    existing: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """由表单构造 Profile。编辑时 api_key 留空/为打码值则保留原 key。"""
    presets = provider_presets()
    name = str((form or {}).get("name") or "").strip()
    if not name:
        raise ValueError("配置名称不能为空")
    provider = str((form or {}).get("provider") or "").strip() or "自定义"
    preset = presets.get(provider) or presets.get("自定义") or {}
    protocol = str((form or {}).get("protocol") or "").strip()
    if not protocol:
        protocol = str(preset.get("protocol") or "openai")
    endpoint = str((form or {}).get("endpoint") or "").strip()
    model = str((form or {}).get("model") or "").strip()
    api_key_in = str((form or {}).get("api_key") or "").strip()
    existing = existing if isinstance(existing, dict) else {}

    prof: Dict[str, Any] = copy.deepcopy(existing)
    prof["name"] = name
    prof["provider"] = provider
    prof["protocol"] = protocol
    prof["endpoint"] = endpoint
    prof["model"] = model
    if protocol == "azure_openai":
        prof["api_version"] = str(
            (form or {}).get("api_version")
            or existing.get("api_version")
            or preset.get("api_version")
            or "2024-10-21"
        )
    else:
        prof.pop("api_version", None)
    if api_key_in and api_key_in != mask_key(existing.get("api_key")):
        prof["api_key"] = api_key_in
    else:
        prof["api_key"] = str(existing.get("api_key") or "")
    return prof


def upsert_profile(
    data: Dict[str, Any],
    form: Dict[str, Any],
    editing_name: str = "",
) -> Dict[str, Any]:
    """新增或编辑 Profile（原地修改 data 并返回）。重名/空名称抛 ValueError。"""
    if not isinstance(data, dict):
        raise ValueError("配置数据无效")
    profiles = data.setdefault("profiles", [])
    if not isinstance(profiles, list):
        profiles = []
        data["profiles"] = profiles
    editing = str(editing_name or "").strip()
    idx: Optional[int] = None
    if editing:
        idx = next(
            (
                i
                for i, p in enumerate(profiles)
                if isinstance(p, dict) and str(p.get("name") or "") == editing
            ),
            None,
        )
    existing = copy.deepcopy(profiles[idx]) if idx is not None else None
    prof = build_profile(form, existing)
    new_name = prof["name"]
    for i, p in enumerate(profiles):
        if i == idx or not isinstance(p, dict):
            continue
        if str(p.get("name") or "") == new_name:
            raise ValueError(f"配置名称已存在：{new_name}")
    if idx is None:
        profiles.append(prof)
    else:
        profiles[idx] = prof
    if editing and data.get("active") == editing:
        data["active"] = new_name
    if not data.get("active") or data.get("active") not in [
        str(p.get("name") or "") for p in profiles if isinstance(p, dict)
    ]:
        data["active"] = new_name
    return data


def delete_profile(data: Dict[str, Any], name: str) -> bool:
    """删除指定 Profile；若删除 active 则 active 回落到第一个或空。原地修改。"""
    if not isinstance(data, dict):
        return False
    profiles = data.get("profiles")
    if not isinstance(profiles, list):
        return False
    target = str(name or "")
    kept = [
        p
        for p in profiles
        if not (isinstance(p, dict) and str(p.get("name") or "") == target)
    ]
    if len(kept) == len(profiles):
        return False
    data["profiles"] = kept
    if str(data.get("active") or "") == target:
        first = next(
            (str(p.get("name") or "") for p in kept if isinstance(p, dict)), ""
        )
        data["active"] = first
    return True


# ═══════════════════════════════════════════════════════════════
# Agent 设置与记忆
# ═══════════════════════════════════════════════════════════════


def load_settings(path: Any = None) -> Dict[str, Any]:
    """读取 Web 端可编辑的 Agent 设置。"""
    cfg = load_agent_config(path)
    mode = str(cfg.get("permission_mode") or "").strip().lower()
    allow_writes = mode == "auto" or (
        mode not in ("ask", "auto", "readonly")
        and bool(cfg.get("auto_approve_writes", False))
    )
    try:
        temperature = float(cfg.get("temperature", 0.3))
    except (TypeError, ValueError):
        temperature = 0.3
    return {
        "temperature": temperature,
        "system_prompt_extra": str(cfg.get("system_prompt_extra") or ""),
        "memory_enabled": bool(cfg.get("memory_enabled", True)),
        "skills_enabled": bool(cfg.get("skills_enabled", True)),
        "allow_writes": allow_writes,
    }


def save_settings(updates: Dict[str, Any], path: Any = None) -> Dict[str, Any]:
    """保存指定设置键（保留未知键与嵌套配置）；返回保存后的规范化设置。"""
    cfg = load_agent_config(path)
    updates = updates if isinstance(updates, dict) else {}
    if "temperature" in updates:
        try:
            temp = float(updates["temperature"])
        except (TypeError, ValueError):
            raise ValueError("temperature 必须是数字")
        if temp < 0.0 or temp > 2.0:
            raise ValueError("temperature 需在 0.0 ~ 2.0 之间")
        cfg["temperature"] = temp
    if "system_prompt_extra" in updates:
        cfg["system_prompt_extra"] = str(updates.get("system_prompt_extra") or "")
    if "memory_enabled" in updates:
        cfg["memory_enabled"] = bool(updates.get("memory_enabled"))
    if "skills_enabled" in updates:
        cfg["skills_enabled"] = bool(updates.get("skills_enabled"))
    if "allow_writes" in updates:
        allow = bool(updates.get("allow_writes"))
        cfg["permission_mode"] = "auto" if allow else "ask"
        cfg["auto_approve_writes"] = allow
    save_agent_config(cfg, path)
    return load_settings(path)


def list_memories(path: Any = None, limit: int = 200) -> List[Dict[str, Any]]:
    """列出记忆条目（最新在前）。"""
    try:
        return MemoryStore(path).list(limit=limit)
    except Exception:
        return []


def add_memory(content: str, tags: Any = "", path: Any = None) -> Dict[str, Any]:
    """添加记忆；空内容抛 ValueError。"""
    return MemoryStore(path).add(content, tags)


def delete_memory(memory_id: str, path: Any = None) -> bool:
    """删除记忆条目。"""
    return bool(MemoryStore(path).delete(memory_id))


# ═══════════════════════════════════════════════════════════════
# 后台运行辅助（session.run 在工作线程，事件经队列回 async 生成器）
# ═══════════════════════════════════════════════════════════════


class BackgroundRunner:
    """在工作线程执行 ``AgentSession.run``；``on_event`` 只把事件放入线程安全队列。"""

    def __init__(self) -> None:
        self.queue: "queue.Queue[tuple[str, Any]]" = queue.Queue()
        self.stop_event = threading.Event()
        self.result: Optional[Dict[str, Any]] = None
        self._thread: Optional[threading.Thread] = None

    def start(
        self,
        session: Any,
        user_message: str,
        history: Optional[List[Dict[str, Any]]] = None,
    ) -> threading.Thread:
        """启动后台线程；可多次替换 session（每次当前 runner 只跑一轮）。"""

        def _on_event(event: Any) -> None:
            try:
                self.queue.put(("event", event))
            except Exception:
                pass

        try:
            session.on_event = _on_event
        except Exception:
            pass

        def _worker() -> None:
            try:
                res = session.run(
                    user_message,
                    history=history,
                    stop_event=self.stop_event,
                )
            except Exception as exc:  # 契约上 run 不抛；兜底防线程静默死亡
                res = {
                    "ok": False,
                    "content": "",
                    "messages": copy.deepcopy(list(history or [])),
                    "error": str(exc),
                    "tool_calls": [],
                }
            if not isinstance(res, dict):
                res = {
                    "ok": False,
                    "content": "",
                    "messages": copy.deepcopy(list(history or [])),
                    "error": "会话返回格式异常",
                    "tool_calls": [],
                }
            self.result = res
            self.queue.put(("done", res))

        t = threading.Thread(target=_worker, name="agent-web-runner", daemon=True)
        self._thread = t
        t.start()
        return t

    def poll(self, timeout: float = 0.05) -> Optional[tuple[str, Any]]:
        """取一条队列消息：``("event", event)`` / ``("done", result)``；超时返回 None。"""
        try:
            return self.queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def is_alive(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive())

    def stop(self) -> None:
        """置位 stop_event（线程安全），请求停止当前运行。"""
        self.stop_event.set()

    def join(self, timeout: Optional[float] = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def collect(self, timeout: float = 30.0) -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """阻塞收集全部事件与最终结果（供测试 / 同步调用方使用）。"""
        events: List[Dict[str, Any]] = []
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("等待 AgentSession 运行结果超时")
            item = self.poll(min(0.05, remaining))
            if item is None:
                if not self.is_alive() and self.queue.empty():
                    break
                continue
            kind, payload = item
            if kind == "event":
                if isinstance(payload, dict):
                    events.append(payload)
                continue
            if kind == "done":
                return events, payload
        raise RuntimeError("后台运行线程结束但未返回结果")


def create_session(
    config: Optional[Dict[str, Any]] = None,
    profile: Optional[Dict[str, Any]] = None,
    history: Optional[List[Dict[str, Any]]] = None,
    confirm_write: Any = None,
    on_event: Any = None,
) -> AgentSession:
    """按当前配置构造 Web 端 AgentSession（工具由 agent_core 自动提供）。"""
    return AgentSession(
        profile=profile,
        config=config,
        history=history,
        on_event=on_event,
        confirm_write=confirm_write if confirm_write is not None else (lambda _n, _a: False),
        context_provider=lambda: {"page": "AI 助手（Web 版）", "mode": "web"},
    )


__all__ = [
    "mask_key",
    "load_agent_config",
    "save_agent_config",
    "truncate_text",
    "tool_args_preview",
    "new_conversation",
    "start_turn",
    "apply_event",
    "apply_events",
    "finalize_turn",
    "describe_event",
    "load_profiles",
    "save_profiles",
    "get_active_profile",
    "provider_presets",
    "active_profile_name",
    "masked_profiles_view",
    "find_profile",
    "set_active_profile",
    "build_profile",
    "upsert_profile",
    "delete_profile",
    "load_settings",
    "save_settings",
    "list_memories",
    "add_memory",
    "delete_memory",
    "BackgroundRunner",
    "create_session",
]
