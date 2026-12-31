# Agent 助手（agent_core）说明

本文件说明内置 AI Agent 内核 `agent_core/` 的结构、冻结契约与扩展方式。GUI 聊天组件（桌面端 / Web 端）均只依赖 `agent_core` 的公开接口。

## 1. 包结构

| 文件 | 内容 |
| --- | --- |
| `agent_core/__init__.py` | 公开导出（冻结契约） |
| `agent_core/config.py` | Agent 配置读写（`agent_config.json`）+ 模型 Profile 列表/活跃项（读取 `config.json` 的 `llm_profiles`） |
| `agent_core/agent_md.py` | `AgentMdStore` / `ensure_agent_md`：系统提示词与经验文件 `agent.md` 自动创建与加载、经验去重、分层压缩到 `experience/` 经验库、摘要触发检索 |
| `agent_core/tool_registry.py` | `AgentTool`、54 个 MCP 工具 + 记忆/技能/agent.md 经验原生工具、OpenAI schema、调用与摘要 |
| `agent_core/memory.py` | `MemoryStore` 持久记忆（`agent_memory.json`） |
| `agent_core/skills.py` | `SkillRegistry` 技能扫描（`SKILL.md`） |
| `agent_core/llm_client.py` | `LLMClient` / `LLMError`，多协议客户端（OpenAI 兼容 / Anthropic Messages / Google Gemini / Ollama 原生 / Azure OpenAI，纯 urllib，支持 tools 与流式） |
| `agent_core/system_prompt.py` | `build_system_prompt` |
| `agent_core/session.py` | `AgentSession` 工具调用循环 + `SessionStore` 会话持久化 |
| `agent_skills/nanwang-protocol/SKILL.md` | 内置协议处理技能 |

约定：

- **纯 Python 无头**：不 import PySide6 / fastmcp / openai。`import agent_core` 很快，`mcp_server` 在 `build_builtin_tools()` 内延迟导入。
- 模型 Profile 直接读 `config.json`（`app_paths.data_path("config.json")`），不 import `llm_api_manager`（后者模块级依赖 PySide6）。
- 文件写入均走 `atomic_io.atomic_write_json`（原子替换，UTF-8，`ensure_ascii=False`，`indent=2`）。

## 2. 公开契约

```python
from agent_core import (
    DEFAULT_AGENT_CONFIG, load_agent_config, save_agent_config,
    list_model_profiles, get_active_profile,
    LLMClient, LLMError,
    AgentTool, build_builtin_tools, build_tool_schemas, call_tool, summarize_tool_result,
    MemoryStore, SkillRegistry, AgentMdStore, ensure_agent_md,
    default_agent_md_path, DEFAULT_AGENT_MD_CONTENT, parse_experience_json,
    build_system_prompt,
    AgentSession, SessionStore,
)
```

### 2.1 配置

- `DEFAULT_AGENT_CONFIG` 字段：`temperature=0.3`、`max_tokens=4096`、`max_tool_result_chars=6000`、`memory_enabled=True`、`skills_enabled=True`、`auto_approve_writes=False`（旧兼容键）、`permission_mode="ask"`（`ask` / `auto` / `readonly`）、`thinking_enabled=False`、`thinking_level="medium"`（`low` / `medium` / `high`）、`system_prompt_extra=""`、`history_max_messages=40`、`request_timeout=120`、`agent_md={"enabled": True, "auto_learn": True, "path": "", "max_chars": 6000, "detail_inline_chars": 800}`。
- `permission_mode` 缺省时按旧键 `auto_approve_writes` 回落；`thinking_enabled=True` 时 `AgentSession` 把 `thinking_level` 作为 `reasoning_effort` 传给 `LLMClient`（当前 OpenAI 兼容 / Azure 请求使用该字段，其他协议忽略）。
- `load_agent_config(path=None)`：默认 `app_paths.data_path("agent_config.json")`；缺失/损坏回退默认值；部分字段合并；未知键保留。
- `save_agent_config(cfg, path=None)`：原子写。
- `list_model_profiles()`：返回副本列表，每项含 `name/provider/protocol/endpoint/api_key/model`（Azure OpenAI 另有 `api_version`）与 `active: bool`；`protocol` 缺省按 `openai` 处理。
- `get_active_profile()`：匹配 `active`，否则第一个，空则 `None`；返回带 `active: True` 的副本。

多协议模型配置（`llm_profiles`）：
- `protocol` 取值：`openai`（默认，兼容 DeepSeek / Groq / SiliconFlow / LM Studio 等 OpenAI 兼容服务）、`anthropic`、`gemini`、`ollama`、`azure_openai`。
- `context_window`（可选，整数 tokens）：模型上下文窗口显式覆盖；缺省由 `agent_core.llm_client.guess_context_window(model, protocol)` 按模型名估算（GPT-4o/DeepSeek 128K、Claude 200K、Gemini 1M、GPT-4.1 1M、GPT-3.5 16K、未知 128K），`format_context_window()` 负责 `128K / 1M / 1.5M` 展示。`配置 → 模型API管理` 表格的「上下文窗口」列显示该值，编辑配置可填写自定义值，Agent 上下文栏与模型下拉 tooltip 共用同一估算/覆盖结果。
- `api_version`：仅 `azure_openai` 使用，缺省 `2024-10-21`。
- `LLMClient` 按协议自动补全请求路径、鉴权头与请求/响应/流式格式；`list_models()` / `test_connection()` 同样按协议适配。

### 2.1.1 协议自进化（`evolution` 配置 + MCP 工具）

- `agent_config.json` 的 `evolution` 段（与默认值递归合并）：
  `enabled`、`docs_dirs`（默认 `协议文档`、`docs`、`国网新一代协议`、`南网新一代20260226校对`）、`auto_promote`（默认 `false`）、`min_confidence`、`allow_code_patch`、`plugin_timeout_s`。
- 运行时资产目录（`app_paths.data_path`，均已 gitignore）：
  - `protocol_overlays/*.json`：声明式字段/字典/识别规则，状态 `candidate/active/deprecated`；
  - `protocol_plugins/*.json + *.py`：本地解析脚本（独立子进程、受限导入、超时），同样有候选/验证/提升/回滚；
  - `protocol_docs_index.sqlite`：协议文档检索索引（可重建）。
- MCP 工具（`mcp_server.py`，Agent 自动可用）：`diagnose_frame`、`search_protocol_docs`、`get_doc_section`、`list_evolution_assets`、`propose_overlay`、`validate_overlay`、`promote_overlay`、`propose_parser_plugin`、`validate_parser_plugin`、`promote_parser_plugin`、`rollback_evolution_asset`。
- 工作流：解析失败 → `diagnose_frame` → 文档检索 → 生成 `candidate` → `validate_*`（样例 + `test/frames` 回归）→ `promote_*` 生效；不通过保持候选，支持回滚。
- 写入类工具（`propose_*`/`promote_*`/`rollback_evolution_asset`）在桌面 Agent 中会触发写入确认（`tool_registry._WRITE_TOOLS`）。

### 2.2 工具

- `AgentTool(name, description, parameters, func, writes=False, source="mcp")`。
- `build_builtin_tools(memory=None, skills=None, include_agent_tools=True, agent_md=None)`：
  - 54 个 MCP 工具，来自 `mcp_server._TOOLS`（单一来源），名称一致；`writes=True` 含 `save_test_case` / `delete_test_case`、协议自进化写工具（`propose_overlay` / `promote_overlay` / `propose_parser_plugin` / `promote_parser_plugin` / `rollback_evolution_asset`）与串口写工具（`serial_open` / `serial_send` / `serial_close`）；`serial_list_ports` / `serial_status` / `serial_read` 为只读；GUI/档案写工具（`gui_click`/`gui_set_value`/`gui_set_protocol`/`gui_screenshot`、`archive_set_config`/`archive_add_meter`/`archive_delete_meters`/`archive_select_rows`/`archive_set_copy_items`/`archive_export`/`archive_import`/`archive_action`）亦标记 writes，只读查询/列表类为只读。
  - 串口工具：桌面端由 `main_gui` 构造 `DesktopSerialBackend` 注入 `mcp_service`，复用主窗口共享 `SerialWorker`（Agent 后台线程调用经 queued signal 排回主线程，接收字节由 `raw_data_received` 的 DirectConnection 写入线程安全缓冲）；独立 MCP 进程未注入时懒创建 `StandaloneSerialBackend`（pyserial 按需导入）。`serial_send` 默认 `wait_ms=3000` / `quiet_ms=300`，按协议长度域收全完整帧即提前返回（1919 字节长帧不再被短静默窗口截断），按 `frame_deframe` 分帧并直接返回 `parsed_frames` / `parsed_raw`。
  - 长帧分页：`parse_frame` / `serial_send` / `serial_read` 返回 `parse_ref`、`row_count`、`has_more`、`next_row_offset`；当 `has_more=true` 或 `rows_truncated=true` 时，用 `parse_frame(parse_ref="…", row_offset=next_row_offset, max_rows=60)` 分页读完，不重传长 hex。
  - 版本命令检索：`list_frame_commands` / `lookup_dictionary` 支持中英自然语言关键词与别名/优先级评分；国网 CCO 详细版本 `240:62`（AFN=F0H F62，LME 扩展）排在首位，`generate_frame(7, "240:62")` 默认补齐 2B 保留字段，生成与预置命令一致的 17 字节模板帧 `68 11 00 40 00 00 00 00 00 00 F0 20 07 00 00 57 16`；基本版本 `3:1`、升级后版本 `16:104`；南网 `E800F032` 只用于协议 0，不要发到国网设备。
  - 传 `MemoryStore` 时追加：`memory_add(content, tags="")`、`memory_search(query, limit=10)`、`memory_list(limit=50)`、`memory_delete(id)`（`source="agent"`）。
  - 传 `SkillRegistry` 时追加：`list_skills()`、`load_skill(name)`（`source="agent"`）。
  - 传 `AgentMdStore` 时追加：`experience_search(query, limit=5)`、`experience_get(id)`、`experience_list(limit=20)`、`experience_add(summary, detail="", tags="", triggers="")`（`source="agent"`，非写确认工具；`AgentSession` 默认传入）。
  - JSON Schema 由函数签名 + 类型注解（`typing.get_type_hints`，兼容 `from __future__ import annotations`）生成；参数说明取自 docstring `Args:`。
- `build_tool_schemas(tools)`：OpenAI `{"type":"function","function":{name,description,parameters}}`。
- `call_tool(tools, name, arguments)`：永不抛异常；未知工具 `{"ok": False, "error": "未知工具: <name>"}`；异常 `{"ok": False, "error": str(e)}`；无 `ok` 键的返回包装为 `{"ok": True, "result": ...}`；始终 JSON 可序列化。
- `summarize_tool_result(result, max_chars=6000)`：始终返回合法 JSON。超长时缩短 `rx_hex`/`tx_hex`/`frame_hex`、按预算保留 `rows`，并保留 `ok`/`error`/`status`/`summary`/`parse_ref`/`row_count`/`row_offset`/`rows_returned`/`next_row_offset`/`has_more`；`rows` 被截断时给出 `rows_shown`/`rows_omitted` 与连续的 `next_row_offset`，便于继续 `parse_ref` 分页，不再把 JSON 字符串拦腰截断。

### 2.3 记忆

`MemoryStore(path=None)`，默认 `agent_memory.json`，条目 `{"id","content","tags":[...],"created"}`。

方法：`add(content, tags=None)`、`search(query, limit=10)`（子串命中 + ASCII 词命中 + 中文二元组重合，同分新的在前）、`list(limit=50)`（最新在前）、`delete(id)`、`clear()`、`count()`、`reload()`。

### 2.3.1 系统提示词与经验记忆（`agent.md` + 经验库）

`AgentMdStore(path=None, experience_dir=None, *, max_chars=6000, detail_inline_chars=800, prompt_detail_max_chars=1800)`：

- **路径**：默认 `<app_paths.data_path>/agent/agent.md`，经验库目录为同目录 `experience/`（`index.json` + `<id>.md`）。放在独立 `agent/` 子目录，避免在 Windows（大小写不敏感）上与仓库根开发文档 `AGENTS.md` 冲突；`.gitignore` 已忽略。
- **启动加载 / 自动创建**：`ensure()` 在文件缺失或为空时自动写入 `DEFAULT_AGENT_MD_CONTENT`（含核心工作规范 + 经验区标记）；已有文件保留用户手写内容（可无标记，自动追加受管经验区）。
- **经验条目**：`record_experience(summary, detail="", tags=None, triggers=None, source="auto", dedupe=True)` 写入 `agent.md` 并维护 `experience/index.json`；按规范化摘要 + 数字差异检测去重，重复条目的详情/标签/触发词自动合并。
- **分层压缩（agent.md 摘要 + 经验库详情）**：
  - 常规少量经验直接内联在 `agent.md`，上下文占用小；
  - 当 `len(agent.md) > max_chars` 或单条 `len(detail) > detail_inline_chars` 时，`compact()` 自动将详情移入 `experience/<id>.md`，`agent.md` 仅保留摘要、标签、触发词与检索指针（若摘要仍超限，仅展示最新条目并附归档条数提示）；
  - `experience/` 是独立经验库，支持按摘要/触发词 `search(query)`、`get_experience(id)`、`match_external(message)` 读取完整详情。
- **摘要触发检索**：`load_for_prompt(message=None)` 返回 `agent.md` 全文（超长时兜底截断提示）+ 按当前用户问题匹配 `agent.md` 摘要/标签/触发词后从经验库加载的 `## 相关经验详情（由 agent.md 摘要触发，来自经验库）`（总详情预算 `prompt_detail_max_chars`）。Agent 也可主动调用 `experience_search` / `experience_get`。
- **自动总结**：`build_experience_summary_messages()` + `parse_experience_json()` 构造轻量总结请求并解析 JSON；`AgentSession.update_experience_from_turn()` 在每轮成功对话结束时调用，总结器异常/取消绝不影响主回复。
- `ensure_agent_md(path=None, config=None)` 供工具 / Agent 启动时一键加载并自动创建。`default_agent_md_path()` 返回默认路径。

### 2.4 技能

`SkillRegistry(dirs=None)` 默认目录优先级：

1. `<repo>/agent_skills`
2. `<repo>/.agents/skills`
3. `app_paths.data_path("skills")`
4. `Path.home()/".config/alma/skills"`

技能 = 含 `SKILL.md` 的子目录；可选 `---` frontmatter（`name:` / `description:`），缺省用目录名与首行非标题文本。`list_skills()` 返回 `[{"name","description","path"}]`（同名首个目录优先，按名字排序）；`get(name)` 返回含 `body`（去掉 frontmatter 的正文）的 dict 或 `None`；`reload()` 清缓存。

### 2.5 LLMClient

```python
LLMClient(profile: dict, timeout: float = 120.0, temperature: float | None = None, max_tokens: int | None = None)
# 兼容：LLMClient(endpoint=..., api_key=..., model=...) / LLMClient("https://.../v1")
```

- `_chat_url()`：`endpoint.rstrip("/")`，已以 `/chat/completions` 结尾则不重复拼接；`list_models` 用 `{base}/models`。
- `chat(messages, tools=None, stream=True, on_delta=None, stop_event=None) -> {"content": str, "tool_calls": [{"id","name","arguments": dict}], "finish_reason": str}`
  - `stream=True` 走 SSE：`delta.content` → `on_delta(text)`；`delta.tool_calls` 按 `index` 聚合 `id/name/arguments`，拼接后 `json.loads`（坏 JSON → `{"_raw": 串}`）；不发 `stream_options`；`tools` 为空不传 `tools` 字段。
  - 流式被拒（HTTP 400 等/不支持/空流）→ 自动回退非流式一次。
  - `stop_event`（`threading.Event`）置位 → 提前中断，返回带 `"cancelled": True` 的已收内容，不抛错。
  - 失败抛 `LLMError`（错误信息不含 API key）。
- `list_models() -> list[str]`：`GET {base}/models`（Bearer），返回排序去重后的模型 id；失败抛 `LLMError`。
- `test_connection() -> tuple[bool, str]`：轻量非流式请求，不抛异常。

### 2.6 系统提示词

`build_system_prompt(config, skills=None, context=None, tools=None, memory=None, agent_md=None, user_message=None) -> str`

- `skills` 兼容 `list[dict]`（`SkillRegistry.list_skills()`）或 `SkillRegistry`。
- `context` dict 注入为「当前界面上下文」（如 `{"protocol": "南网协议", "protocol_index": 0, "serial": {...}}` → 当前界面协议 / 当前协议索引 / 当前串口状态）；空值忽略。
- `agent_md` 支持 `AgentMdStore`、纯文本 `str`、`False`（禁用）或 `None`（按配置自动加载/创建默认 `agent/agent.md`）；传入 `user_message` 时会按摘要触发经验库详情并注入「相关经验详情」。内容顺序：基础角色 + `## 系统提示词与经验（agent.md）` + 界面上下文 + 工具 + 技能列表 + 记忆提示 + `system_prompt_extra`。
- 兼容旧参数 `tools` / `memory`（可选）。

### 2.7 会话

`SessionStore(path=None)`（默认 `agent_sessions.json`）：
`create(title)`、`save_session(session_id, title, messages)`、`load_session(id)`、`list_sessions()`、`delete_session(id)`、`active()`，以及兼容别名 `save(session)` / `load(id)` / `delete(id)`。会话结构 `{"id","title","created","updated","messages":[...]}`。

`AgentSession(profile=None, config=None, llm=None, tools=None, memory=None, skills=None, confirm_write=None, on_event=None, context_provider=None, session_store=None, session_id=None)`（兼容旧关键字 `client` / `approval_callback` / `history` / `agent_md`；`agent_md=False` 可禁用）：

- 默认值：`config=load_agent_config()`；`profile or get_active_profile()`；`memory=MemoryStore()`（`memory_enabled` 为真时）；`skills=SkillRegistry()`（`skills_enabled` 为真时）；`agent_md=AgentMdStore.from_config(config)` 并在构造时 `ensure()`（`agent_md.enabled` 为真时；传 `agent_md=False` 或关闭配置则跳过）；`tools=build_builtin_tools(memory, skills, include_agent_tools=True, agent_md=self.agent_md)`；`llm=LLMClient(profile, timeout=config["request_timeout"], temperature=config["temperature"], max_tokens=config["max_tokens"], reasoning_effort=...)`（`thinking_enabled` 为真时传 `thinking_level`）。
- `profile` 与 `llm` 都为空：不崩，`run` 返回 `ok=False, error="未配置模型"`。
- `on_event` 可在构造后替换（`session.on_event = fn`），回调异常被吞掉。
- `run(user_message, history=None, stop_event=None) -> {"ok", "content", "messages", "error", "tool_calls"}`
  - 请求 = `[system: build_system_prompt(config, skills=skills.list_skills() if skills else None, context=context_provider(), agent_md=self.agent_md, user_message=user_message)]` + `history` + `[user]`；`context_provider()` 异常 → `{}`；`history` 省略时沿用 `session.messages`。
  - **对话结束自动总结经验**：成功返回最终答复后调用 `update_experience_from_turn(user_message, final_answer, tool_records, conv, stop_event)`（`agent_md.enabled` 且 `agent_md.auto_learn` 且未取消时），以非流式调用 `self.llm.chat(...)` 让模型输出 JSON 经验（含 `summary/detail/tags/triggers`），`record_many` 去重更新 `agent.md`（超限自动分层移入经验库）；结果记录在 `session.last_experience_update`；总结失败/异常被捕获，不影响主回复与返回契约。
  - 工具调用循环**不设轮数上限**：持续调用 `llm.chat(msgs, tools=schemas, stream=True, on_delta=..., stop_event=...)`，直到模型返回无 `tool_calls` 的最终答复、发生错误，或用户通过 `stop_event` 停止；每轮前/中/后都会检查 `stop_event`。每块 emit `{"type":"assistant_delta","text"}`；本轮结束 emit `{"type":"assistant_complete","content"}`。
  - 无 `tool_calls` → emit `{"type":"final","content"}`；`messages = history + [user] + 本轮 assistant/tool 消息（以 assistant 文本结尾）`；传了 `session_store` 时 `save_session(session_id or 自动生成, title=首条用户消息前 40 字, messages)`；返回 `ok=True`。
  - 有 `tool_calls` → 逐个 emit `{"type":"tool_call","id","name","arguments"}`。写工具（`writes=True`）按 `permission_mode` 处理：`auto` 直接执行；`readonly` 不执行并 emit `{"type":"tool_denied","name","arguments","reason":"readonly"}`，结果 `{"ok": False, "error": "只读模式禁止写操作"}`；`ask`（默认）在提供了 `confirm_write` 时先确认（异常→False），拒绝 → emit `{"type":"tool_denied","name","arguments"}`，结果 `{"ok": False, "error": "用户拒绝了该操作"}`。允许后 `call_tool`。emit `{"type":"tool_result","id","name","ok","summary","result"}`（`summary` 截断上限 `min(1500, max_tool_result_chars)`）。追加 assistant（带 `tool_calls`）与 `role="tool"` 消息（内容截断上限 `max_tool_result_chars`）；`result["tool_calls"]` 记录 `{"name","arguments","ok"}`；继续循环。
  - `stop_event` 在调用前/中/后置位 → emit `{"type":"cancelled"}`，返回 `ok=False, error="cancelled", content="", messages=history`。
  - 其他异常 → emit `{"type":"error","message": str}`，返回 `ok=False, error=str`。绝不抛异常。
- 别名：`chat` / `send` / `send_message` 均指向 `run`；另有 `reset()`、`set_profile(profile)`、`system_prompt(context=None)`、`save(title=None)`、`load(session_id)`。
- 响应带 `usage` dict 时 emit `{"type":"usage","usage":...}` 并记录 `session.last_usage`；`run` 返回键保持不变。

### 2.8 桌面端聊天界面（`agent_chat_widget.py`）

- **主流 Agent 风格圆角气泡 / 紧凑对话 UI**：对话区为 `ChatTranscriptView`（`QScrollArea` + 每条消息独立 `QFrame`），不再依赖 QTextDocument 不支持 `border-radius` 的富文本表格：用户与 AI 消息统一左侧对齐，用户气泡（`QFrame#agentUserBubble`，蓝色系 `#eff6ff` 浅色 / `#172554` 深色，14px 圆角）+ 圆形文字头像（「我」），AI 气泡（`QFrame#agentAssistantBubble`，14px 圆角，内部 `_BubbleTextView` 透明承载 Markdown/表格/链接）+ 圆形文字头像（「AI」）；用户气泡按内容自然宽度收缩（`_ShrinkBubble`，上限 72%），AI 气泡按文档理想宽度收缩（上限 86%），长文本自动换行、右侧不留大片空白；思考占位态隐藏气泡仅显示灰色小字与旋转指示；工具调用改为小字号 + 全宽细分隔线（`QFrame#agentToolCard`），整行点击展开参数与结果；错误卡片（`QFrame#agentErrorCard`）与信息提示胶囊（`QLabel#agentInfoPill`）保留；头像由 QPainter 绘制透明圆底位图（`_avatar_pixmap`），QSS 随浅/深主题切换。
- **流式渲染、增量更新与平滑滚动**：`assistant_delta` 合并到 33ms 单发定时器（约 30fps）统一刷新；对话区按条目身份与轻量指纹做增量同步——已有助手气泡原地 `setHtml`、工具卡片原地更新状态/摘要/展开内容、新条目尾部追加，只有主题切换 / 清空 / 条目身份不匹配才完整重建，避免交互时整屏闪烁。`setHtml` 期间关闭 updates 防止局部闪空；自定义滚动定时器用缓出曲线逐帧靠近底部，内容递增时页面顺滑上移；用户上滚后暂停自动跟随，回到底部后恢复。助手气泡高度由 `_BubbleTextView._sync_geometry()` 按文档高度 **加 12px 底边余量** 设定（只加 2px 时末行被视口裁掉约 4px，真实长消息用户截图实测）；文字色显式绑定主题 `palette["text"]`，不依赖系统调色板（避免系统深色下正文变白不可见）。
- **运行态活动指示**：发送后对话区立即出现助手占位气泡，内含旋转弧图标、`正在思考…` 与已用时；首个 `assistant_delta` 到达后原地切换为正文并隐藏活动条，工具执行期间重新出现思考占位。工具卡片执行中显示旋转图标，完成/失败/拒绝分别切换为勾/叉/禁用图标；底部状态栏同步显示旋转图标、阶段文案与用时（`0.0s` / `1m05s`）。动效由单个 80ms `_activity_timer` 驱动 `_ActivitySpinner` / `_ThinkingActivityStrip` 推进，空闲不占 CPU；占位行撤回与末尾行替换走 `remove_rows_from()` / `replace_row()`，不触发整段重建。
- **工具调用折叠**：工具卡片默认折叠，仅显示 `▸ 🔧 工具名 状态` 与一行摘要预览；点击整张圆角卡片（`_ClickableFrame.clicked` → `_toggle_tool_entry`）展开参数与完整结果（`▾`），再次点击收起，展开/收起保留当前滚动位置；滚轮事件交还外层滚动区。
- **输入框内嵌上下文与工具条**：输入框全宽位于圆角容器最上方（文本从最左开始，无左侧图标占用）；模型下拉 + 模型管理图标、上下文 token 估算 / 窗口 / 进度 / 当前协议与报文摘要，以及附件（回形针）、思考（大脑图标开关）、等级下拉、权限盾牌下拉、停止/发送图标全部位于输入框容器底部工具条；输入框聚焦时容器高亮；**运行状态与快捷键提示显示在输入框下方**。
- **图标化**：附件/发送/停止/思考/日志/上下文/头部管理按钮与权限下拉项均使用 Lucide 图标。
- **思考与权限**：上下文栏与设置对话框都有「思考」图标开关 + 低/中/高等级（`reasoning_effort`）与权限模式（询问/自动/只读，带盾牌图标）；偏好写入 `agent_config.json`。
- **持久化交互日志**：`agent_chat_log.jsonl`（`app_paths.data_path`，JSONL 追加）记录 `command/user/assistant/tool_call/tool_denied/tool_result/error/info/cancelled/clear` 等事件，含 ISO 时间戳与 run 编号；头部日志图标打开文件，上下文详情显示路径。
- **斜杠命令**：输入 `/` 弹出候选（↑/↓、Enter 执行或补全、Tab 补全、Esc 收起）。`/help`、`/context`、`/model [名称|序号]`、`/think [on|off|low|medium|high]`、`/permission [ask|auto|readonly]`、`/file <路径>`、`/skill [list|<名称> [问题]]`、`/experience [list|search <词>|show <id>|add <摘要>]`（别名 `/exp`）、`/tool [list|<名称> [JSON]|--schema]`、`/new`、`/stop`。
- **agent.md 集成**：`AgentChatWidget` 与 `MainWindow` 启动时调用 `ensure_agent_md` 自动创建/加载 `agent/agent.md`；`/context` 详情新增「Agent 经验文件（agent.md）」段（路径、字符数/阈值、内联/经验库条目数）；AI 助手设置对话框新增「启用 agent.md 系统提示词与经验记录」与「对话结束后自动总结经验并更新 agent.md」开关。
- **附件**：选择文件、拖入输入框或 `/file`；仅文本/日志（UTF-8/GBK，单文件约 256KB 上限，二进制拒绝），发送时注入为「【附件：名称】」块，发送后清空。
- **直接工具调用**：`/tool <名称> {JSON}` 在后台线程执行单个工具，复用权限模式与写操作确认；结果以工具卡片展示。

## 3. 内置技能 nanwang-protocol

`agent_skills/nanwang-protocol/SKILL.md` 引导模型：识别协议 → `parse_frame` 输出 Markdown 字段表 → 组帧后回读自检 → `validate_frame` → 需要时 `serial_list_ports` / `serial_open` / `serial_send` / `serial_read` / `serial_close` 操作真实串口 → 测试方案 `get_test_plan` / `save_test_case` / `check_test_step` / `evaluate_verdict` → 中文表格作答、不倾倒原始 JSON；技能还给出国网 CCO 版本命令速查（`240:62` 等）与长帧 `parse_ref` 分页流程。

## 4. 测试

```bash
PYTHONIOENCODING=utf-8 python test/test_agent_core.py
PYTHONIOENCODING=utf-8 python test/test_agent_serial_tools.py
```

覆盖：公开导出与无 Qt/fastmcp 延迟导入、配置读写、Profile 读取、记忆、技能、`AgentMdStore`（自动创建/去重/分层压缩/摘要触发经验库/索引恢复/JSON 解析）、工具 schema 与调用（含真实 `parse_frame`/`generate_frame`/`validate_frame`/测试方案写入沙箱与 4 个经验工具）、系统提示词与 context/agent.md 注入、LLMClient（SSE 分片 + on_delta、tool_call 增量聚合、stop_event、400 回退非流式、list_models、test_connection、错误不泄露 key）、AgentSession（run 契约返回值、无限工具循环、旧 max_iterations 配置被忽略、事件序列、confirm_write 拒绝→tool_denied、auto_approve_writes、context_provider、stop_event、异常兜底、会话自动保存与消息往返、对话结束自动总结经验/去重/触发检索/失败容错/禁用开关）、SessionStore。`test_agent_serial_tools.py` 另覆盖串口参数规范化/分帧、假后端下 list/status/open/send/read/close、超时与解析响应、1919 字节完整帧判定、长帧收全即返回、`serial_send`/`serial_read` 自动解析、`parse_ref` 分页、Agent 写权限标记、桌面串口桥跨线程调度，以及真实 `MainWindow` 的顶栏/上下文/配置同步；`test_agent_core.py` 另验证工具结果超长摘要始终为合法 JSON 并保留分页字段。

## 5. 扩展自定义技能

在 `<repo>/agent_skills/<目录>/SKILL.md` 新建文件，头部可写：

```markdown
---
name: my-skill
description: 一句话说明何时使用
---

正文……
```

`SkillRegistry` 自动发现，模型可通过 `list_skills` / `load_skill` 读取。
