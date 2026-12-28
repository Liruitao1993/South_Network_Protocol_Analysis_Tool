# -*- coding: utf-8 -*-
"""会话循环（AgentSession）与会话持久化（SessionStore）。

冻结契约摘要：
    AgentSession(profile=None, config=None, llm=None, tools=None, memory=None, skills=None,
                 confirm_write=None, on_event=None, context_provider=None,
                 session_store=None, session_id=None)
    run(user_message, history=None, stop_event=None)
        -> {"ok", "content", "messages", "error", "tool_calls"}

事件 dict（on_event 回调，异常被吞掉；可在构造后替换 session.on_event）：
    {"type":"assistant_delta","text"}
    {"type":"assistant_complete","content"}
    {"type":"tool_call","id","name","arguments"}
    {"type":"tool_denied","name","arguments"}
    {"type":"tool_result","id","name","ok","summary","result"}
    {"type":"final","content"}
    {"type":"cancelled"}
    {"type":"error","message"}
"""

from __future__ import annotations

import copy
import json
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

from atomic_io import atomic_write_json, read_json

from .agent_md import (
    AgentMdStore,
    build_experience_summary_messages,
    parse_experience_json,
)
from .config import get_active_profile, load_agent_config
from .llm_client import LLMClient
from .memory import MemoryStore
from .skills import SkillRegistry
from .system_prompt import build_system_prompt
from .tool_registry import AgentTool, build_builtin_tools, build_tool_schemas, call_tool, summarize_tool_result


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _is_stopped(stop_event: Optional[threading.Event]) -> bool:
    return stop_event is not None and stop_event.is_set()


class SessionStore:
    """会话持久化：``app_paths.data_path("agent_sessions.json")``。

    结构：``{"sessions": [{"id","title","created","updated","messages":[...]}], "active": id}``。
    """

    def __init__(self, path: Optional[Union[str, Path]] = None):
        self._path = Path(str(path)).expanduser() if path else None

    @property
    def path(self) -> Path:
        if self._path is not None:
            return self._path
        import app_paths

        return Path(app_paths.data_path("agent_sessions.json"))

    def _load(self) -> Dict[str, Any]:
        raw = read_json(self.path, default=None)
        if not isinstance(raw, dict):
            raw = {}
        sessions = raw.get("sessions")
        clean: List[Dict[str, Any]] = []
        if isinstance(sessions, list):
            for s in sessions:
                if isinstance(s, dict) and s.get("id"):
                    clean.append(s)
        active = raw.get("active", "")
        return {"sessions": clean, "active": active if isinstance(active, str) else ""}

    def _save(self, data: Dict[str, Any]) -> None:
        atomic_write_json(self.path, data, indent=2, ensure_ascii=False)

    def create(self, title: str = "新对话") -> Dict[str, Any]:
        data = self._load()
        now = _now_iso()
        session = {
            "id": uuid.uuid4().hex[:12],
            "title": str(title or "新对话"),
            "created": now,
            "updated": now,
            "messages": [],
        }
        data["sessions"].append(session)
        data["active"] = session["id"]
        self._save(data)
        return copy.deepcopy(session)

    def save_session(self, session_id: Optional[str], title: str,
                     messages: List[Dict[str, Any]]) -> Dict[str, Any]:
        """按 id 新增/更新会话（id 为空则生成）；返回保存后的会话副本。"""
        data = self._load()
        sid = str(session_id or "").strip() or uuid.uuid4().hex[:12]
        existing = next((s for s in data["sessions"] if s.get("id") == sid), None)
        item = {
            "id": sid,
            "title": str(title or (existing or {}).get("title") or "新对话"),
            "created": (existing or {}).get("created") or _now_iso(),
            "updated": _now_iso(),
            "messages": copy.deepcopy(list(messages or [])),
        }
        replaced = False
        for i, s in enumerate(data["sessions"]):
            if s.get("id") == sid:
                data["sessions"][i] = item
                replaced = True
                break
        if not replaced:
            data["sessions"].append(item)
        data["active"] = sid
        self._save(data)
        return copy.deepcopy(item)

    def load_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        return self.load(session_id)

    def list_sessions(self) -> List[Dict[str, Any]]:
        """会话摘要列表（最近更新在前）。"""
        data = self._load()
        items = sorted(data["sessions"], key=lambda s: str(s.get("updated") or ""), reverse=True)
        return [
            {
                "id": s.get("id", ""),
                "title": s.get("title", ""),
                "created": s.get("created", ""),
                "updated": s.get("updated", ""),
                "message_count": len(s.get("messages") or []),
            }
            for s in items
        ]

    def load(self, session_id: str) -> Optional[Dict[str, Any]]:
        for s in self._load()["sessions"]:
            if s.get("id") == session_id:
                return copy.deepcopy(s)
        return None

    def save(self, session: Dict[str, Any]) -> Dict[str, Any]:
        """新增或更新会话（按 id）；返回保存后的副本（兼容旧接口）。"""
        if not isinstance(session, dict):
            raise TypeError("session 必须是 dict")
        item = copy.deepcopy(session)
        item.setdefault("id", uuid.uuid4().hex[:12])
        item.setdefault("title", "新对话")
        item.setdefault("created", _now_iso())
        item.setdefault("messages", [])
        return self.save_session(item["id"], item["title"], item["messages"])

    def delete(self, session_id: str) -> bool:
        data = self._load()
        before = len(data["sessions"])
        data["sessions"] = [s for s in data["sessions"] if s.get("id") != session_id]
        if len(data["sessions"]) == before:
            return False
        if data.get("active") == session_id:
            data["active"] = ""
        self._save(data)
        return True

    def delete_session(self, session_id: str) -> bool:
        return self.delete(session_id)

    def active(self) -> Optional[Dict[str, Any]]:
        data = self._load()
        for s in data["sessions"]:
            if s.get("id") == data.get("active"):
                return copy.deepcopy(s)
        return None


def _reasoning_effort_from_config(cfg: Optional[Dict[str, Any]]) -> Optional[str]:
    """把 thinking_enabled / thinking_level 映射为 LLMClient 的 reasoning_effort。"""
    if not isinstance(cfg, dict) or not bool(cfg.get("thinking_enabled", False)):
        return None
    level = str(cfg.get("thinking_level") or "medium").strip().lower()
    return level if level in ("low", "medium", "high") else "medium"


def _permission_mode_from_config(cfg: Optional[Dict[str, Any]]) -> str:
    """权限模式：ask（写操作询问）/ auto（自动允许）/ readonly（只读）。"""
    if not isinstance(cfg, dict):
        return "ask"
    mode = str(cfg.get("permission_mode") or "").strip().lower()
    if mode in ("ask", "auto", "readonly"):
        return mode
    return "auto" if bool(cfg.get("auto_approve_writes", False)) else "ask"


class AgentSession:
    """多轮对话 + function calling 循环。"""

    def __init__(self,
                 profile: Optional[Dict[str, Any]] = None,
                 config: Optional[Dict[str, Any]] = None,
                 llm: Optional[Any] = None,
                 tools: Optional[List[AgentTool]] = None,
                 memory: Optional[MemoryStore] = None,
                 skills: Optional[SkillRegistry] = None,
                 confirm_write: Optional[Callable[[str, Dict[str, Any]], bool]] = None,
                 on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
                 context_provider: Optional[Callable[[], Any]] = None,
                 session_store: Optional[SessionStore] = None,
                 session_id: Optional[str] = None,
                 *,
                 client: Optional[Any] = None,
                 approval_callback: Optional[Callable[[str, Dict[str, Any]], bool]] = None,
                 history: Optional[List[Dict[str, Any]]] = None,
                 agent_md: Optional[Any] = None):
        self.config: Dict[str, Any] = config if isinstance(config, dict) else load_agent_config()
        self.profile = profile or get_active_profile()
        if memory is not None:
            self.memory = memory
        elif self.config.get("memory_enabled", True):
            self.memory = MemoryStore()
        else:
            self.memory = None
        if skills is not None:
            self.skills = skills
        elif self.config.get("skills_enabled", True):
            self.skills = SkillRegistry()
        else:
            self.skills = None
        md_cfg = self.config.get("agent_md")
        if not isinstance(md_cfg, dict):
            md_cfg = {}
        md_disabled = bool(md_cfg.get("enabled", True) is False)
        if agent_md is False or (agent_md is None and md_disabled):
            self.agent_md = None
        elif agent_md is not None:
            self.agent_md = agent_md
        else:
            self.agent_md = AgentMdStore.from_config(self.config)
        if self.agent_md is not None and hasattr(self.agent_md, "ensure"):
            try:
                self.agent_md.ensure()
            except Exception:
                pass
        self.tools: List[AgentTool] = (
            list(tools) if tools is not None
            else build_builtin_tools(
                memory=self.memory,
                skills=self.skills,
                include_agent_tools=True,
                agent_md=self.agent_md,
            )
        )
        self.llm = llm if llm is not None else client
        if self.llm is None and self.profile:
            self.llm = LLMClient(
                self.profile,
                timeout=float(self.config.get("request_timeout", 120) or 120),
                temperature=self.config.get("temperature", 0.3),
                max_tokens=self.config.get("max_tokens", 4096),
                reasoning_effort=_reasoning_effort_from_config(self.config),
            )
        self.confirm_write = confirm_write if confirm_write is not None else approval_callback
        self.on_event = on_event
        self.context_provider = context_provider
        self.session_store = session_store
        self.session_id: str = str(session_id or "")
        self.messages: List[Dict[str, Any]] = copy.deepcopy(list(history or []))
        self.last_usage: Optional[Dict[str, Any]] = None
        self.last_experience_update: Optional[Dict[str, Any]] = None

    # 兼容别名
    @property
    def client(self):
        return self.llm

    @client.setter
    def client(self, value):
        self.llm = value

    # ── 事件 ─────────────────────────────────────────────
    def _emit(self, event: Dict[str, Any]) -> None:
        cb = self.on_event
        if cb is None:
            return
        try:
            cb(event)
        except Exception:
            pass

    # ── 辅助 ─────────────────────────────────────────────
    def _context(self) -> Dict[str, Any]:
        if self.context_provider is None:
            return {}
        try:
            ctx = self.context_provider()
        except Exception:
            return {}
        return ctx if isinstance(ctx, dict) else {}

    def system_prompt(self, context: Optional[Dict[str, Any]] = None,
                      user_message: Optional[str] = None) -> str:
        skills_arg = self.skills.list_skills() if self.skills is not None else None
        ctx = self._context() if context is None else context
        md_arg = self.agent_md if self.agent_md is not None else False
        return build_system_prompt(
            self.config,
            skills=skills_arg,
            context=ctx,
            agent_md=md_arg,
            user_message=user_message,
        )

    # ── 对话结束自动总结经验（agent.md + 经验库）─────────────
    @staticmethod
    def _enrich_tool_records(tool_records: List[Dict[str, Any]],
                             conv: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """补充工具消息中的错误/摘要，供经验总结参考。"""
        tool_contents: List[str] = []
        for msg in conv or []:
            if isinstance(msg, dict) and msg.get("role") == "tool":
                tool_contents.append(str(msg.get("content") or ""))
        enriched: List[Dict[str, Any]] = []
        for idx, rec in enumerate(tool_records or []):
            if not isinstance(rec, dict):
                continue
            item = copy.deepcopy(rec)
            if idx < len(tool_contents):
                try:
                    payload = json.loads(tool_contents[idx])
                    if isinstance(payload, dict):
                        if payload.get("error") and not item.get("error"):
                            item["error"] = payload.get("error")
                        summary_text = payload.get("summary") or payload.get("status") or payload.get("message")
                        if summary_text and not item.get("summary"):
                            item["summary"] = summary_text
                except Exception:
                    item.setdefault("summary", tool_contents[idx][:200])
            enriched.append(item)
        return enriched

    def update_experience_from_turn(
        self,
        user_message: str,
        final_answer: str,
        tool_records: Optional[List[Dict[str, Any]]] = None,
        conv: Optional[List[Dict[str, Any]]] = None,
        stop_event: Optional[threading.Event] = None,
    ) -> Optional[Dict[str, Any]]:
        """总结本轮对话并更新 agent.md（永不抛异常）。"""
        if self.agent_md is None or not hasattr(self.agent_md, "record_experience"):
            return None
        if self.llm is None or _is_stopped(stop_event):
            return None
        md_cfg = self.config.get("agent_md")
        if isinstance(md_cfg, dict):
            if md_cfg.get("enabled", True) is False or md_cfg.get("auto_learn", True) is False:
                return None
        if not str(user_message or "").strip() and not str(final_answer or "").strip():
            return None
        try:
            existing = [
                str(e.get("summary") or "")
                for e in self.agent_md.list_experiences(limit=30)
                if isinstance(e, dict) and e.get("summary")
            ]
        except Exception:
            existing = []
        enriched = self._enrich_tool_records(list(tool_records or []), list(conv or []))
        messages = build_experience_summary_messages(
            user_message=user_message,
            assistant_reply=final_answer,
            tool_records=enriched,
            existing_summaries=existing,
        )
        try:
            response = self.llm.chat(
                messages,
                tools=None,
                stream=False,
                on_delta=None,
                stop_event=stop_event,
            )
        except Exception:
            return None
        if not isinstance(response, dict) or response.get("cancelled"):
            return None
        items = parse_experience_json(str(response.get("content") or ""))
        if not items:
            result = {"items": [], "updated": [], "compacted": False}
            self.last_experience_update = result
            return result
        try:
            recorded = self.agent_md.record_many(items, source="auto")
        except Exception:
            return None
        result = {
            "items": recorded,
            "updated": [
                str((r.get("item") or {}).get("summary") or "")
                for r in recorded
                if isinstance(r, dict)
            ],
            "compacted": any(bool(r.get("compacted")) for r in recorded if isinstance(r, dict)),
        }
        self.last_experience_update = result
        return result

    @staticmethod
    def _fail(error: str, base_history: List[Dict[str, Any]],
              tool_calls: List[Dict[str, Any]]) -> Dict[str, Any]:
        return {
            "ok": False,
            "content": "",
            "messages": copy.deepcopy(base_history),
            "error": error,
            "tool_calls": list(tool_calls),
        }

    @staticmethod
    def _norm_args(args: Any) -> Dict[str, Any]:
        if isinstance(args, dict):
            return args
        if args is None:
            return {}
        return {"_raw": str(args)}

    def _save_if_needed(self, new_messages: List[Dict[str, Any]]) -> None:
        if self.session_store is None:
            return
        title = "新对话"
        for m in new_messages:
            if m.get("role") == "user":
                t = str(m.get("content") or "").strip()
                if t:
                    title = t[:40]
                    break
        sid = self.session_id or uuid.uuid4().hex[:12]
        try:
            saved = self.session_store.save_session(sid, title, new_messages)
            self.session_id = saved.get("id", sid)
        except Exception:
            self.session_id = sid

    # ── 主循环 ───────────────────────────────────────────
    def run(self, user_message: str,
            history: Optional[List[Dict[str, Any]]] = None,
            stop_event: Optional[threading.Event] = None) -> Dict[str, Any]:
        """执行一轮用户消息（含工具调用循环）。永不抛异常。"""
        cfg = self.config
        # 工具调用不设轮数上限；只由「模型给出最终答复 / 用户 stop_event / 异常」结束
        max_result_chars = int(cfg.get("max_tool_result_chars", 6000) or 6000)
        permission_mode = _permission_mode_from_config(cfg)

        base_history: List[Dict[str, Any]] = copy.deepcopy(
            list(history) if history is not None else list(self.messages)
        )
        tool_records: List[Dict[str, Any]] = []

        def _cancel() -> Dict[str, Any]:
            self._emit({"type": "cancelled"})
            return self._fail("cancelled", base_history, tool_records)

        if _is_stopped(stop_event):
            return _cancel()

        if self.llm is None:
            err = "未配置模型"
            self._emit({"type": "error", "message": err})
            return self._fail(err, base_history, tool_records)

        text_user = str(user_message or "")
        conv: List[Dict[str, Any]] = list(base_history) + [{"role": "user", "content": text_user}]
        try:
            sys_prompt = self.system_prompt(user_message=text_user)
        except Exception:
            sys_prompt = build_system_prompt(cfg, skills=None, context={}, agent_md=False)
        schemas = build_tool_schemas(self.tools) if self.tools else None
        by_name = {t.name: t for t in self.tools}

        def _on_delta(piece: str) -> None:
            if piece:
                self._emit({"type": "assistant_delta", "text": piece})

        # 可中断的无限循环：每轮前/中/后都检查 stop_event，用户随时可停止
        while True:
            if _is_stopped(stop_event):
                return _cancel()
            msgs = [{"role": "system", "content": sys_prompt}] + copy.deepcopy(conv)
            try:
                response = self.llm.chat(msgs, tools=schemas, stream=True,
                                         on_delta=_on_delta, stop_event=stop_event)
            except Exception as exc:  # noqa: BLE001
                err = str(exc) or type(exc).__name__
                self._emit({"type": "error", "message": err})
                return self._fail(err, base_history, tool_records)

            if not isinstance(response, dict):
                err = "LLM 返回格式异常"
                self._emit({"type": "error", "message": err})
                return self._fail(err, base_history, tool_records)

            if response.get("cancelled") or _is_stopped(stop_event):
                return _cancel()

            text = str(response.get("content") or "")
            raw_tool_calls = response.get("tool_calls") or []
            usage = response.get("usage")
            if isinstance(usage, dict):
                self.last_usage = copy.deepcopy(usage)
                self._emit({"type": "usage", "usage": usage})
            self._emit({"type": "assistant_complete", "content": text})

            if not raw_tool_calls:
                self._emit({"type": "final", "content": text})
                new_messages = conv + [{"role": "assistant", "content": text}]
                self._save_if_needed(new_messages)
                self.messages = new_messages
                self.update_experience_from_turn(
                    user_message=text_user,
                    final_answer=text,
                    tool_records=tool_records,
                    conv=conv,
                    stop_event=stop_event,
                )
                return {
                    "ok": True,
                    "content": text,
                    "messages": copy.deepcopy(new_messages),
                    "error": None,
                    "tool_calls": list(tool_records),
                }

            norm_calls: List[Dict[str, Any]] = []
            for i, tc in enumerate(raw_tool_calls):
                if not isinstance(tc, dict):
                    continue
                tid = str(tc.get("id") or f"call_{i}")
                name = str(tc.get("name") or "")
                args = self._norm_args(tc.get("arguments"))
                norm_calls.append({"id": tid, "name": name, "arguments": args})
            if not norm_calls:
                # 工具调用结构异常：按纯文本结束处理
                self._emit({"type": "final", "content": text})
                new_messages = conv + [{"role": "assistant", "content": text}]
                self._save_if_needed(new_messages)
                self.messages = new_messages
                self.update_experience_from_turn(
                    user_message=text_user,
                    final_answer=text,
                    tool_records=tool_records,
                    conv=conv,
                    stop_event=stop_event,
                )
                return {
                    "ok": True,
                    "content": text,
                    "messages": copy.deepcopy(new_messages),
                    "error": None,
                    "tool_calls": list(tool_records),
                }

            conv.append({
                "role": "assistant",
                "content": text or "",
                "tool_calls": [
                    {
                        "id": c["id"],
                        "type": "function",
                        "function": {
                            "name": c["name"],
                            "arguments": json.dumps(c["arguments"], ensure_ascii=False),
                        },
                    }
                    for c in norm_calls
                ],
            })

            for call in norm_calls:
                if _is_stopped(stop_event):
                    return _cancel()
                tid, name, args = call["id"], call["name"], call["arguments"]
                self._emit({"type": "tool_call", "id": tid, "name": name, "arguments": args})

                tool_obj = by_name.get(name)
                denied = False
                deny_reason = ""
                deny_error = "用户拒绝了该操作"
                if tool_obj is not None and tool_obj.writes and permission_mode != "auto":
                    if permission_mode == "readonly":
                        denied = True
                        deny_reason = "readonly"
                        deny_error = "只读模式禁止写操作"
                    elif self.confirm_write is not None:
                        try:
                            approved = bool(self.confirm_write(name, args))
                        except Exception:
                            approved = False
                        if not approved:
                            denied = True
                if denied:
                    ev = {"type": "tool_denied", "name": name, "arguments": args}
                    if deny_reason:
                        ev["reason"] = deny_reason
                    self._emit(ev)
                    result: Dict[str, Any] = {"ok": False, "error": deny_error}
                else:
                    result = call_tool(self.tools, name, args)
                    if not isinstance(result, dict):
                        result = {"ok": True, "result": result}

                short_summary = summarize_tool_result(result, min(1500, max_result_chars))
                self._emit({
                    "type": "tool_result",
                    "id": tid,
                    "name": name,
                    "ok": result.get("ok") is True,
                    "summary": short_summary,
                    "result": result,
                })
                tool_records.append({
                    "name": name,
                    "arguments": args,
                    "ok": result.get("ok") is True,
                })
                conv.append({
                    "role": "tool",
                    "tool_call_id": tid,
                    "name": name,
                    "content": summarize_tool_result(result, max_result_chars),
                })

            if _is_stopped(stop_event):
                return _cancel()

    # 别名
    chat = run
    send = run
    send_message = run

    # ── 兼容辅助 ─────────────────────────────────────────
    def reset(self) -> None:
        self.messages = []

    def set_profile(self, profile: Optional[Dict[str, Any]]) -> None:
        self.profile = profile
        self.llm = None
        if profile:
            self.llm = LLMClient(
                profile,
                timeout=float(self.config.get("request_timeout", 120) or 120),
                temperature=self.config.get("temperature", 0.3),
                max_tokens=self.config.get("max_tokens", 4096),
                reasoning_effort=_reasoning_effort_from_config(self.config),
            )

    def save(self, title: Optional[str] = None) -> str:
        if self.session_store is None:
            return self.session_id
        sid = self.session_id or uuid.uuid4().hex[:12]
        t = title or "新对话"
        saved = self.session_store.save_session(sid, t, self.messages)
        self.session_id = saved.get("id", sid)
        return self.session_id

    def load(self, session_id: str) -> bool:
        if self.session_store is None:
            return False
        data = self.session_store.load_session(session_id)
        if not data:
            return False
        self.session_id = str(data.get("id") or session_id)
        self.messages = copy.deepcopy(data.get("messages") or [])
        return True


__all__ = ["AgentSession", "SessionStore"]
