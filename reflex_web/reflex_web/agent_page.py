# -*- coding: utf-8 -*-
"""Reflex Web 版「AI 助手」页面（/agent）。

复用仓库根 ``agent_core`` 内核（与桌面端 agent_chat_widget.py 同一会话循环）：
- 发送：``@rx.event(background=True)`` async 生成器，``AgentSession.run`` 放到
  工作线程执行；``on_event`` 只把事件塞进线程安全队列，async 侧轮询取事件后
  经 ``agent_logic`` reducer 更新 State 并 ``yield`` 推送前端。
- 停止：置位 ``threading.Event`` 作 ``stop_event``。
- 模型 Profile：列表/切换/增删改（api_key 只显示打码值，绝不回显完整 key）。
- 设置与记忆：写回 ``agent_config.json`` / ``agent_memory.json``。
"""

from __future__ import annotations

import asyncio
import copy
from typing import Any, Dict, List

import reflex as rx

from . import agent_logic as al

# 当前会话的后台运行器（按 client token 索引；runner 对象不能放进序列化 State）
_ACTIVE_RUNNERS: Dict[str, al.BackgroundRunner] = {}


_TOOL_STATUS_META = {
    "ok": ("成功", "green"),
    "running": ("执行中…", "blue"),
    "denied": ("已拒绝", "orange"),
    "error": ("失败", "red"),
}


def _display_blocks(messages: Any) -> List[Dict[str, Any]]:
    """把 reducer 的富消息模型摊平成前端 foreach 用的扁平块列表。

    Reflex 0.9.8 无法对 ``list[dict[str, Any]]`` 里嵌套的 Any 做 foreach，
    所以工具卡片与助手文本都拆成顶层块（字段均为简单标量）。
    """
    blocks: List[Dict[str, Any]] = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        if role == "user":
            blocks.append({
                "kind": "user", "content": str(m.get("content") or ""),
                "text": "", "error": "", "cancelled": False, "pending": False,
                "show_text": False, "name": "", "status_label": "",
                "status_color": "", "args_preview": "", "summary": "",
            })
        elif role == "assistant":
            content = str(m.get("content") or "")
            current = str(m.get("current") or "")
            text = (content + "\n\n" + current) if (content and current) else (content or current)
            err = str(m.get("error") or "")
            cancelled = bool(m.get("cancelled"))
            pending = not bool(m.get("done"))
            if text or err or cancelled or pending:
                blocks.append({
                    "kind": "assistant", "content": "", "text": text,
                    "error": err, "cancelled": cancelled, "pending": pending,
                    "show_text": bool(text), "name": "", "status_label": "",
                    "status_color": "", "args_preview": "", "summary": "",
                })
            for t in m.get("tools") or []:
                if not isinstance(t, dict):
                    continue
                status = str(t.get("status") or "")
                label, color = _TOOL_STATUS_META.get(status, ("失败", "red"))
                blocks.append({
                    "kind": "tool", "content": "", "text": "", "error": "",
                    "cancelled": False, "pending": False, "show_text": False,
                    "name": str(t.get("name") or ""),
                    "status_label": label, "status_color": color,
                    "args_preview": str(t.get("args_preview") or ""),
                    "summary": str(t.get("summary") or ""),
                })
    return blocks


class AgentState(rx.State):
    """AI 助手页状态。"""

    # ── 对话 ──────────────────────────────────────────────
    chat_input: str = ""
    # 前端展示用扁平块列表（由 conv_messages 经 _display_blocks 生成）
    messages: list[dict[str, Any]] = []
    # reducer 富消息模型（含工具卡片），用于跨轮累积展示
    conv_messages: list[dict[str, Any]] = []
    history: list[dict[str, Any]] = []
    is_running: bool = False
    error_msg: str = ""
    status_text: str = ""
    run_id: int = 0

    # ── 模型 Profile ─────────────────────────────────────
    profiles: list[dict[str, Any]] = []
    active_profile: str = ""
    profile_msg: str = ""

    # ── 模型管理表单（api_key 永不回显）───────────────────
    pm_editing: str = ""
    pm_name: str = ""
    pm_provider: str = "OpenAI"
    pm_protocol: str = "openai"
    pm_endpoint: str = ""
    pm_api_key: str = ""
    pm_model: str = ""
    pm_msg: str = ""
    pm_provider_options: list[str] = []

    # ── 设置 ─────────────────────────────────────────────
    cfg_temperature: str = "0.3"
    cfg_system_prompt_extra: str = ""
    cfg_memory_enabled: bool = True
    cfg_skills_enabled: bool = True
    cfg_allow_writes: bool = False
    settings_msg: str = ""

    # ── 记忆 ─────────────────────────────────────────────
    memories: list[dict[str, Any]] = []
    mem_input: str = ""
    mem_tags: str = ""
    mem_msg: str = ""

    @rx.var
    def profile_names(self) -> list[str]:
        return [str(p.get("name") or "") for p in self.profiles]

    # ── 内部辅助（下划线方法不注册为事件）─────────────────
    def _run_key(self) -> str:
        try:
            session = getattr(getattr(self, "router", None), "session", None)
            token = getattr(session, "client_token", "") if session is not None else ""
            if token:
                return str(token)
        except Exception:
            pass
        return "default"

    def _reload_profiles(self) -> None:
        data = al.load_profiles()
        self.profiles = al.masked_profiles_view(data)
        self.active_profile = al.active_profile_name(data)

    def _reload_memories(self) -> None:
        items = []
        for m in al.list_memories():
            tags = m.get("tags") or []
            tags_text = ", ".join(str(t) for t in tags) if isinstance(tags, list) else str(tags)
            items.append({
                "id": str(m.get("id") or ""),
                "content": str(m.get("content") or ""),
                "tags_text": tags_text,
                "created": str(m.get("created") or ""),
            })
        self.memories = items

    def _reset_pm_form(self, provider: str = "") -> None:
        presets = al.provider_presets()
        names = list(presets.keys())
        if not self.pm_provider_options and names:
            self.pm_provider_options = names
        chosen = provider or (names[0] if names else "自定义")
        preset = presets.get(chosen) or {}
        self.pm_editing = ""
        self.pm_name = ""
        self.pm_provider = chosen
        self.pm_protocol = str(preset.get("protocol") or "openai")
        self.pm_endpoint = str(preset.get("endpoint") or "")
        models = str(preset.get("models") or "")
        self.pm_model = models.split(",")[0].strip() if models else ""
        self.pm_api_key = ""

    # ── 表单字段 setter（Reflex 0.9.8 不自动生成 set_<field>）──
    def set_chat_input(self, value: Any):
        self.chat_input = str(value or "")

    def set_pm_name(self, value: Any):
        self.pm_name = str(value or "")

    def set_pm_endpoint(self, value: Any):
        self.pm_endpoint = str(value or "")

    def set_pm_api_key(self, value: Any):
        self.pm_api_key = str(value or "")

    def set_pm_model(self, value: Any):
        self.pm_model = str(value or "")

    def set_cfg_temperature(self, value: Any):
        self.cfg_temperature = str(value or "")

    def set_cfg_system_prompt_extra(self, value: Any):
        self.cfg_system_prompt_extra = str(value or "")

    def set_cfg_memory_enabled(self, value: Any):
        self.cfg_memory_enabled = bool(value)

    def set_cfg_skills_enabled(self, value: Any):
        self.cfg_skills_enabled = bool(value)

    def set_cfg_allow_writes(self, value: Any):
        self.cfg_allow_writes = bool(value)

    def set_mem_input(self, value: Any):
        self.mem_input = str(value or "")

    def set_mem_tags(self, value: Any):
        self.mem_tags = str(value or "")

    # ── 页面加载 ─────────────────────────────────────────
    def agent_load(self):
        """on_load：加载 Profile / 设置 / 记忆 / 预设列表。"""
        presets = al.provider_presets()
        self.pm_provider_options = list(presets.keys())
        self._reload_profiles()
        cfg = al.load_settings()
        self.cfg_temperature = str(cfg.get("temperature", 0.3))
        self.cfg_system_prompt_extra = str(cfg.get("system_prompt_extra") or "")
        self.cfg_memory_enabled = bool(cfg.get("memory_enabled", True))
        self.cfg_skills_enabled = bool(cfg.get("skills_enabled", True))
        self.cfg_allow_writes = bool(cfg.get("allow_writes", False))
        self._reload_memories()
        if not self.messages:
            self.status_text = ""

    # ── 对话事件 ─────────────────────────────────────────
    @rx.event(background=True)
    async def send_message(self):
        """发送用户消息：后台线程跑 AgentSession.run，轮询队列增量更新界面。"""
        text = (self.chat_input or "").strip()
        if not text or self.is_running:
            return

        async with self:
            base = copy.deepcopy(self.conv_messages or [])
            model = al.start_turn(
                {"messages": base, "error": "", "cancelled": False}, text
            )
            self.run_id += 1
            run_id = self.run_id
            self.is_running = True
            self.error_msg = ""
            self.status_text = "正在连接模型…"
            self.chat_input = ""
            self.conv_messages = model["messages"]
            self.messages = _display_blocks(model["messages"])
            history = copy.deepcopy(self.history or [])
        yield None

        key = self._run_key()
        try:
            profile = al.get_active_profile()
            config = al.load_agent_config()
            session = al.create_session(
                config=config, profile=profile, history=history
            )
        except Exception as exc:  # noqa: BLE001 - 构造失败回显给界面
            err = str(exc) or type(exc).__name__
            async with self:
                if self.run_id == run_id:
                    model = al.finalize_turn(
                        model, {"ok": False, "error": err}
                    )
                    self.conv_messages = model["messages"]
                    self.messages = _display_blocks(model["messages"])
                    self.error_msg = err
                    self.is_running = False
                    self.status_text = ""
            yield None
            return

        runner = al.BackgroundRunner()
        _ACTIVE_RUNNERS[key] = runner
        runner.start(session, text, history=history)

        try:
            while True:
                item = await asyncio.to_thread(runner.poll, 0.1)
                if item is None:
                    if not runner.is_alive() and runner.queue.empty():
                        model = al.finalize_turn(
                            model, {"ok": False, "error": "后台运行线程意外结束"}
                        )
                        async with self:
                            if self.run_id == run_id:
                                self.conv_messages = model["messages"]
                                self.messages = _display_blocks(model["messages"])
                                self.error_msg = model.get("error", "")
                                self.is_running = False
                                self.status_text = ""
                        yield None
                        break
                    continue

                kind, payload = item
                if kind == "event":
                    model = al.apply_event(model, payload)
                    async with self:
                        if self.run_id == run_id:
                            self.conv_messages = model["messages"]
                            self.messages = _display_blocks(model["messages"])
                            tip = al.describe_event(payload)
                            if tip:
                                self.status_text = tip
                    yield None
                elif kind == "done":
                    result = payload if isinstance(payload, dict) else {}
                    model = al.finalize_turn(model, result)
                    async with self:
                        if self.run_id == run_id:
                            self.conv_messages = model["messages"]
                            self.messages = _display_blocks(model["messages"])
                            self.error_msg = str(model.get("error") or "")
                            if result.get("ok"):
                                msgs = result.get("messages")
                                if isinstance(msgs, list):
                                    self.history = msgs
                            self.is_running = False
                            self.status_text = ""
                    yield None
                    break
        except asyncio.CancelledError:
            runner.stop()
            raise
        finally:
            if _ACTIVE_RUNNERS.get(key) is runner:
                _ACTIVE_RUNNERS.pop(key, None)

    def stop_chat(self):
        """停止按钮：置位 stop_event。"""
        runner = _ACTIVE_RUNNERS.get(self._run_key())
        if runner is not None:
            runner.stop()
            self.status_text = "正在停止…"

    def reset_chat(self):
        """新建对话：清空消息与 history，并终止仍在运行的请求。"""
        runner = _ACTIVE_RUNNERS.get(self._run_key())
        if runner is not None:
            runner.stop()
        self.run_id += 1
        self.messages = []
        self.conv_messages = []
        self.history = []
        self.chat_input = ""
        self.error_msg = ""
        self.status_text = ""
        self.is_running = False

    # ── 模型 Profile 事件 ────────────────────────────────
    def select_profile(self, value: Any):
        value = str(value or "")
        data = al.load_profiles()
        if al.set_active_profile(data, value):
            al.save_profiles(data)
            self._reload_profiles()
            self.profile_msg = f"已切换到：{value}"
        else:
            self.profile_msg = f"未找到模型配置：{value}"

    def pm_start_add(self):
        self.pm_msg = ""
        self._reset_pm_form()

    def pm_provider_changed(self, value: Any):
        value = str(value or "")
        presets = al.provider_presets()
        preset = presets.get(value) or {}
        self.pm_provider = value
        self.pm_protocol = str(preset.get("protocol") or "openai")
        if not self.pm_endpoint:
            self.pm_endpoint = str(preset.get("endpoint") or "")
        if not self.pm_model:
            models = str(preset.get("models") or "")
            self.pm_model = models.split(",")[0].strip() if models else ""

    def pm_start_edit(self, profile: dict[str, Any]):
        """编辑：只回填非敏感字段；api_key 输入框保持为空（留空=不改）。"""
        name = str(profile.get("name") or "")
        raw = al.find_profile(name) or {}
        self.pm_editing = name
        self.pm_name = name
        self.pm_provider = str(raw.get("provider") or profile.get("provider") or "自定义")
        self.pm_protocol = str(raw.get("protocol") or "openai")
        self.pm_endpoint = str(raw.get("endpoint") or "")
        self.pm_model = str(raw.get("model") or "")
        self.pm_api_key = ""
        self.pm_msg = ""

    def pm_save(self):
        form = {
            "name": self.pm_name,
            "provider": self.pm_provider,
            "protocol": self.pm_protocol,
            "endpoint": self.pm_endpoint,
            "api_key": self.pm_api_key,
            "model": self.pm_model,
        }
        data = al.load_profiles()
        try:
            al.upsert_profile(data, form, editing_name=self.pm_editing)
        except ValueError as exc:
            self.pm_msg = f"保存失败：{exc}"
            return
        al.save_profiles(data)
        saved_name = str(self.pm_name or "").strip()
        self._reload_profiles()
        self._reset_pm_form(self.pm_provider or "OpenAI")
        self.pm_msg = f"已保存配置：{saved_name}"

    def pm_delete(self, name: str):
        data = al.load_profiles()
        if al.delete_profile(data, name):
            al.save_profiles(data)
            self._reload_profiles()
            if self.pm_editing == name:
                self._reset_pm_form()
            self.pm_msg = f"已删除配置：{name}"
        else:
            self.pm_msg = f"未找到配置：{name}"

    # ── 设置事件 ─────────────────────────────────────────
    def save_settings(self):
        try:
            cfg = al.save_settings(
                {
                    "temperature": self.cfg_temperature,
                    "system_prompt_extra": self.cfg_system_prompt_extra,
                    "memory_enabled": self.cfg_memory_enabled,
                    "skills_enabled": self.cfg_skills_enabled,
                    "allow_writes": self.cfg_allow_writes,
                }
            )
        except ValueError as exc:
            self.settings_msg = f"保存失败：{exc}"
            return
        except Exception as exc:  # noqa: BLE001
            self.settings_msg = f"保存失败：{exc}"
            return
        self.cfg_temperature = str(cfg.get("temperature", 0.3))
        self.settings_msg = "设置已保存（下一轮对话生效）"

    # ── 记忆事件 ─────────────────────────────────────────
    def mem_add(self):
        content = (self.mem_input or "").strip()
        if not content:
            self.mem_msg = "记忆内容不能为空"
            return
        try:
            al.add_memory(content, self.mem_tags or "")
        except Exception as exc:  # noqa: BLE001
            self.mem_msg = f"添加失败：{exc}"
            return
        self.mem_input = ""
        self.mem_tags = ""
        self._reload_memories()
        self.mem_msg = "已添加记忆"

    def mem_delete(self, memory_id: str):
        try:
            al.delete_memory(str(memory_id))
        except Exception as exc:  # noqa: BLE001
            self.mem_msg = f"删除失败：{exc}"
            return
        self._reload_memories()
        self.mem_msg = "已删除记忆"


# ═══════════════════════════════════════════════════════════════
# 组件
# ═══════════════════════════════════════════════════════════════


def nav_link() -> rx.Component:
    """顶栏导航链接（插入 reflex_web.header()）。"""
    return rx.el.a(
        rx.hstack(rx.icon("sparkles", size=14), "AI 助手", spacing="1"),
        href="/agent",
        class_name="app-header-btn",
        data_testid="nav-agent",
        style={"text_decoration": "none", "color": "white"},
    )


def _block_view(block: dict[str, Any]) -> rx.Component:
    """渲染单个展示块：用户气泡 / 助手文本 / 工具卡片。"""
    return rx.cond(
        block["kind"] == "user",
        rx.box(
            rx.text(
                block["content"],
                size="2",
                white_space="pre-wrap",
                word_break="break-all",
            ),
            padding="10px 14px",
            border_radius="12px",
            background="var(--accent-soft)",
            border="1px solid var(--border)",
            max_width="88%",
            align_self="flex-end",
        ),
        rx.cond(
            block["kind"] == "tool",
            rx.box(
                rx.hstack(
                    rx.hstack(
                        rx.icon("wrench", size=13),
                        rx.text(
                            block["name"],
                            size="2",
                            font_weight="medium",
                            font_family="monospace",
                        ),
                        spacing="1",
                        align="center",
                    ),
                    rx.badge(
                        block["status_label"],
                        color_scheme=block["status_color"],
                        variant="soft",
                        size="1",
                    ),
                    rx.spacer(),
                    spacing="2",
                    align="center",
                    width="100%",
                ),
                rx.text(
                    "参数：",
                    block["args_preview"],
                    size="1",
                    color="var(--muted)",
                    font_family="monospace",
                    word_break="break-all",
                ),
                rx.cond(
                    block["summary"] != "",
                    rx.text(
                        block["summary"],
                        size="1",
                        color="var(--text-2)",
                        white_space="pre-wrap",
                        word_break="break-all",
                    ),
                ),
                padding="8px 10px",
                border="1px solid var(--border)",
                border_radius="8px",
                background="var(--code-bg)",
                width="100%",
                spacing="1",
            ),
            rx.vstack(
                rx.cond(
                    block["show_text"],
                    rx.text(
                        block["text"],
                        size="2",
                        white_space="pre-wrap",
                        word_break="break-all",
                    ),
                ),
                rx.cond(
                    block["error"] != "",
                    rx.text(
                        "⚠ ",
                        block["error"],
                        size="1",
                        color="var(--danger)",
                        word_break="break-all",
                    ),
                ),
                rx.cond(
                    block["cancelled"],
                    rx.text("已停止", size="1", color="var(--muted)"),
                ),
                rx.cond(
                    block["pending"],
                    rx.hstack(
                        rx.spinner(size="1"),
                        rx.text(
                            rx.cond(block["show_text"], "正在生成…", "正在思考…"),
                            size="1",
                            color="var(--muted)",
                        ),
                        spacing="2",
                        align="center",
                    ),
                ),
                spacing="2",
                align="start",
                padding="10px 14px",
                border_radius="12px",
                background="var(--card)",
                border="1px solid var(--border)",
                max_width="92%",
                width="100%",
            ),
        ),
    )


def _profile_row(p: dict[str, Any]) -> rx.Component:
    return rx.hstack(
        rx.vstack(
            rx.hstack(
                rx.text(p["name"], size="2", font_weight="medium"),
                rx.cond(
                    p["active"],
                    rx.badge("当前", color_scheme="green", variant="soft", size="1"),
                ),
                spacing="2",
                align="center",
            ),
            rx.text(
                p["provider"],
                " · ",
                p["model"],
                size="1",
                color="var(--muted)",
            ),
            rx.text(
                "Key: ",
                rx.cond(p["api_key_masked"] != "", p["api_key_masked"], "（未设置）"),
                size="1",
                color="var(--muted-2)",
                font_family="monospace",
            ),
            spacing="1",
            align="start",
            flex="1",
            width="100%",
        ),
        rx.hstack(
            rx.button(
                "编辑",
                size="1",
                variant="soft",
                color_scheme="gray",
                on_click=lambda: AgentState.pm_start_edit(p),
            ),
            rx.button(
                "删除",
                size="1",
                variant="soft",
                color_scheme="red",
                on_click=lambda: AgentState.pm_delete(p["name"]),
            ),
            spacing="1",
        ),
        spacing="2",
        align="center",
        width="100%",
        padding="8px 10px",
        border="1px solid var(--border)",
        border_radius="8px",
    )


def _memory_row(m: dict[str, Any]) -> rx.Component:
    return rx.hstack(
        rx.vstack(
            rx.text(m["content"], size="1", white_space="pre-wrap", word_break="break-all"),
            rx.hstack(
                rx.cond(
                    m["tags_text"] != "",
                    rx.badge(m["tags_text"], size="1", variant="soft", color_scheme="gray"),
                ),
                rx.text(m["created"], size="1", color="var(--muted-2)"),
                spacing="2",
                wrap="wrap",
            ),
            spacing="1",
            align="start",
            flex="1",
            width="100%",
        ),
        rx.button(
            rx.icon("trash", size=13),
            size="1",
            variant="soft",
            color_scheme="red",
            on_click=lambda: AgentState.mem_delete(m["id"]),
        ),
        spacing="2",
        align="center",
        width="100%",
        padding="6px 8px",
        border="1px solid var(--border)",
        border_radius="8px",
    )


def _chat_panel() -> rx.Component:
    return rx.vstack(
        rx.hstack(
            rx.icon("sparkles", size=22, color="var(--accent)"),
            rx.heading("AI 助手", size="5", font_weight="bold"),
            rx.badge("agent_core", variant="soft", color_scheme="blue", size="1"),
            rx.spacer(),
            rx.button(
                rx.icon("plus", size=14),
                "新建对话",
                size="2",
                variant="soft",
                color_scheme="gray",
                on_click=AgentState.reset_chat,
                disabled=AgentState.is_running,
                data_testid="agent-new-chat",
            ),
            spacing="2",
            align="center",
            width="100%",
        ),
        rx.text(
            "复用桌面端同一 agent_core 内核：可解析/组帧/校验报文、查询协议字典、操作测试方案等。"
            "Web 端默认拒绝写操作（可在右侧设置中开启「允许写操作」）。",
            size="1",
            color="var(--muted)",
        ),
        rx.box(
            rx.cond(
                AgentState.messages.length() > 0,
                rx.vstack(
                    rx.foreach(AgentState.messages, _block_view),
                    spacing="3",
                    width="100%",
                    padding="12px",
                ),
                rx.vstack(
                    rx.icon("message_circle", size=32, color="var(--muted-2)"),
                    rx.text(
                        "还没有对话。试试点下方输入框提问，例如：解析 68 0E 00 00 00 00 01 00 01 E8 00 05 EF 16",
                        size="2",
                        color="var(--muted-2)",
                        text_align="center",
                    ),
                    spacing="2",
                    align="center",
                    justify="center",
                    padding="48px 16px",
                    width="100%",
                ),
            ),
            width="100%",
            min_height="320px",
            max_height="62vh",
            overflow_y="auto",
            border="1px solid var(--border)",
            border_radius="12px",
            background="var(--bg)",
        ),
        rx.text_area(
            placeholder="输入问题，Ctrl+Enter 回车由「发送」按钮提交…",
            value=AgentState.chat_input,
            on_change=AgentState.set_chat_input,
            min_height="84px",
            width="100%",
            data_testid="agent-input",
        ),
        rx.hstack(
            rx.button(
                rx.icon("send", size=14),
                "发送",
                on_click=AgentState.send_message,
                disabled=AgentState.is_running,
                data_testid="agent-send",
            ),
            rx.button(
                rx.icon("square", size=14),
                "停止",
                on_click=AgentState.stop_chat,
                variant="soft",
                color_scheme="red",
                disabled=~AgentState.is_running,
                data_testid="agent-stop",
            ),
            rx.text(AgentState.status_text, size="1", color="var(--muted)"),
            rx.spacer(),
            rx.cond(
                AgentState.error_msg != "",
                rx.text(
                    "⚠ ",
                    AgentState.error_msg,
                    size="1",
                    color="var(--danger)",
                ),
            ),
            spacing="2",
            align="center",
            width="100%",
        ),
        spacing="3",
        align="start",
        width="100%",
        flex="2",
        min_width="360px",
    )


def _model_panel() -> rx.Component:
    return rx.card(
        rx.vstack(
            rx.heading("模型", size="3", font_weight="bold"),
            rx.hstack(
                rx.text("当前 Profile", size="2"),
                rx.select(
                    AgentState.profile_names,
                    value=AgentState.active_profile,
                    on_change=AgentState.select_profile,
                    placeholder="暂无模型配置",
                    width="100%",
                    data_testid="agent-profile-select",
                ),
                spacing="2",
                align="center",
                width="100%",
            ),
            rx.cond(
                AgentState.profile_msg != "",
                rx.text(AgentState.profile_msg, size="1", color="var(--muted)"),
            ),
            rx.divider(),
            rx.hstack(
                rx.heading("模型管理", size="3", font_weight="bold"),
                rx.spacer(),
                rx.button(
                    rx.icon("plus", size=13),
                    "新增",
                    size="1",
                    variant="soft",
                    on_click=AgentState.pm_start_add,
                ),
                width="100%",
                align="center",
            ),
            rx.text(
                rx.cond(AgentState.pm_editing != "", "正在编辑：", "新建配置"),
                AgentState.pm_editing,
                size="1",
                color="var(--muted)",
            ),
            rx.input(
                placeholder="配置名称",
                value=AgentState.pm_name,
                on_change=AgentState.set_pm_name,
                width="100%",
                size="2",
            ),
            rx.hstack(
                rx.text("供应商", size="1", color="var(--muted)"),
                rx.select(
                    AgentState.pm_provider_options,
                    value=AgentState.pm_provider,
                    on_change=AgentState.pm_provider_changed,
                    width="100%",
                    size="2",
                ),
                spacing="2",
                align="center",
                width="100%",
            ),
            rx.input(
                placeholder="Endpoint（如 https://api.deepseek.com/v1）",
                value=AgentState.pm_endpoint,
                on_change=AgentState.set_pm_endpoint,
                width="100%",
                size="2",
            ),
            rx.input(
                placeholder=rx.cond(
                    AgentState.pm_editing != "",
                    "API Key（留空保持不变）",
                    "API Key",
                ),
                type="password",
                value=AgentState.pm_api_key,
                on_change=AgentState.set_pm_api_key,
                width="100%",
                size="2",
            ),
            rx.input(
                placeholder="模型名（如 deepseek-chat）",
                value=AgentState.pm_model,
                on_change=AgentState.set_pm_model,
                width="100%",
                size="2",
            ),
            rx.hstack(
                rx.button(
                    "保存配置",
                    size="1",
                    on_click=AgentState.pm_save,
                ),
                rx.cond(
                    AgentState.pm_msg != "",
                    rx.text(AgentState.pm_msg, size="1", color="var(--muted)"),
                ),
                spacing="2",
                align="center",
            ),
            rx.divider(),
            rx.cond(
                AgentState.profiles.length() > 0,
                rx.vstack(
                    rx.foreach(AgentState.profiles, _profile_row),
                    spacing="2",
                    width="100%",
                ),
                rx.text("暂无模型配置，点击「新增」添加。", size="1", color="var(--muted-2)"),
            ),
            spacing="2",
            align="start",
            width="100%",
        ),
        width="100%",
    )


def _settings_panel() -> rx.Component:
    return rx.card(
        rx.vstack(
            rx.heading("设置", size="3", font_weight="bold"),
            rx.hstack(
                rx.text("Temperature", size="2", width="110px"),
                rx.input(
                    type="number",
                    step="0.1",
                    min="0",
                    max="2",
                    value=AgentState.cfg_temperature,
                    on_change=AgentState.set_cfg_temperature,
                    width="100px",
                    size="2",
                ),
                spacing="2",
                align="center",
            ),
            rx.vstack(
                rx.text("附加系统提示词", size="2"),
                rx.text_area(
                    placeholder="追加到系统提示词的额外指令（可选）",
                    value=AgentState.cfg_system_prompt_extra,
                    on_change=AgentState.set_cfg_system_prompt_extra,
                    min_height="70px",
                    width="100%",
                    size="2",
                ),
                spacing="1",
                align="start",
                width="100%",
            ),
            rx.checkbox(
                "启用记忆（memory）",
                checked=AgentState.cfg_memory_enabled,
                on_change=AgentState.set_cfg_memory_enabled,
                size="2",
            ),
            rx.checkbox(
                "启用技能（skills）",
                checked=AgentState.cfg_skills_enabled,
                on_change=AgentState.set_cfg_skills_enabled,
                size="2",
            ),
            rx.checkbox(
                "允许写操作（自动批准保存/串口/自进化等写工具）",
                checked=AgentState.cfg_allow_writes,
                on_change=AgentState.set_cfg_allow_writes,
                size="2",
            ),
            rx.hstack(
                rx.button("保存设置", size="1", on_click=AgentState.save_settings),
                rx.cond(
                    AgentState.settings_msg != "",
                    rx.text(AgentState.settings_msg, size="1", color="var(--muted)"),
                ),
                spacing="2",
                align="center",
            ),
            spacing="2",
            align="start",
            width="100%",
        ),
        width="100%",
    )


def _memory_panel() -> rx.Component:
    return rx.card(
        rx.vstack(
            rx.heading("记忆", size="3", font_weight="bold"),
            rx.input(
                placeholder="添加记忆内容",
                value=AgentState.mem_input,
                on_change=AgentState.set_mem_input,
                width="100%",
                size="2",
            ),
            rx.hstack(
                rx.input(
                    placeholder="标签（逗号分隔，可选）",
                    value=AgentState.mem_tags,
                    on_change=AgentState.set_mem_tags,
                    width="100%",
                    size="2",
                ),
                rx.button("添加", size="1", on_click=AgentState.mem_add),
                spacing="2",
                width="100%",
            ),
            rx.cond(
                AgentState.mem_msg != "",
                rx.text(AgentState.mem_msg, size="1", color="var(--muted)"),
            ),
            rx.divider(),
            rx.cond(
                AgentState.memories.length() > 0,
                rx.vstack(
                    rx.foreach(AgentState.memories, _memory_row),
                    spacing="1",
                    width="100%",
                ),
                rx.text("暂无记忆。", size="1", color="var(--muted-2)"),
            ),
            spacing="2",
            align="start",
            width="100%",
        ),
        width="100%",
    )


def agent_page(
    header_component: rx.Component | None = None,
    theme_component: rx.Component | None = None,
) -> rx.Component:
    """AI 助手完整页面（/agent）。"""
    children: List[rx.Component] = []
    if theme_component is not None:
        children.append(theme_component)
    if header_component is not None:
        children.append(header_component)
    children.append(
        rx.box(
            rx.hstack(
                _chat_panel(),
                rx.vstack(
                    _model_panel(),
                    _settings_panel(),
                    _memory_panel(),
                    spacing="3",
                    width="100%",
                    flex="1",
                    min_width="300px",
                ),
                spacing="4",
                align="start",
                width="100%",
                wrap="wrap",
            ),
            class_name="app-container",
            max_width="1280px",
            width="100%",
        )
    )
    return rx.box(
        *children,
        background="var(--bg)",
        min_height="100vh",
        width="100%",
    )


__all__ = ["AgentState", "agent_page", "nav_link"]
