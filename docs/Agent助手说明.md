# Agent 助手（agent_core）说明

本文件说明内置 AI Agent 内核 `agent_core/` 的结构、冻结契约与扩展方式。GUI 聊天组件（桌面端 / Web 端）均只依赖 `agent_core` 的公开接口。

## 1. 包结构

| 文件 | 内容 |
| --- | --- |
| `agent_core/__init__.py` | 公开导出（冻结契约） |
| `agent_core/config.py` | Agent 配置读写（`agent_config.json`）+ 模型 Profile 列表/活跃项（读取 `config.json` 的 `llm_profiles`） |
| `agent_core/tool_registry.py` | `AgentTool`、16 个 MCP 工具 + 记忆/技能原生工具、OpenAI schema、调用与摘要 |
| `agent_core/memory.py` | `MemoryStore` 持久记忆（`agent_memory.json`） |
| `agent_core/skills.py` | `SkillRegistry` 技能扫描（`SKILL.md`） |
| `agent_core/llm_client.py` | `LLMClient` / `LLMError`，OpenAI 兼容 Chat Completions（urllib，支持 tools） |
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
    MemoryStore, SkillRegistry, build_system_prompt,
    AgentSession, SessionStore,
)
```

### 2.1 配置

- `DEFAULT_AGENT_CONFIG` 字段：`temperature=0.3`、`max_tokens=4096`、`max_iterations=8`、`max_tool_result_chars=6000`、`memory_enabled=True`、`skills_enabled=True`、`auto_approve_writes=False`、`system_prompt_extra=""`、`history_max_messages=40`、`request_timeout=120`。
- `load_agent_config(path=None)`：默认 `app_paths.data_path("agent_config.json")`；缺失/损坏回退默认值；部分字段合并；未知键保留。
- `save_agent_config(cfg, path=None)`：原子写。
- `list_model_profiles()`：返回副本列表，每项含 `name/provider/endpoint/api_key/model` 与 `active: bool`。
- `get_active_profile()`：匹配 `active`，否则第一个，空则 `None`；返回带 `active: True` 的副本。

### 2.2 工具

- `AgentTool(name, description, parameters, func, writes=False, source="mcp")`。
- `build_builtin_tools(memory=None, skills=None, include_agent_tools=True)`：
  - 16 个 MCP 工具，来自 `mcp_server._TOOLS`（单一来源），名称一致；`writes=True` 仅 `save_test_case` / `delete_test_case`。
  - 传 `MemoryStore` 时追加：`memory_add(content, tags="")`、`memory_search(query, limit=10)`、`memory_list(limit=50)`、`memory_delete(id)`（`source="agent"`）。
  - 传 `SkillRegistry` 时追加：`list_skills()`、`load_skill(name)`（`source="agent"`）。
  - JSON Schema 由函数签名 + 类型注解（`typing.get_type_hints`，兼容 `from __future__ import annotations`）生成；参数说明取自 docstring `Args:`。
- `build_tool_schemas(tools)`：OpenAI `{"type":"function","function":{name,description,parameters}}`。
- `call_tool(tools, name, arguments)`：永不抛异常；未知工具 `{"ok": False, "error": "未知工具: <name>"}`；异常 `{"ok": False, "error": str(e)}`；无 `ok` 键的返回包装为 `{"ok": True, "result": ...}`；始终 JSON 可序列化。
- `summarize_tool_result(result, max_chars=6000)`：JSON 文本，超长截断并附 `…(已截断)`。

### 2.3 记忆

`MemoryStore(path=None)`，默认 `agent_memory.json`，条目 `{"id","content","tags":[...],"created"}`。

方法：`add(content, tags=None)`、`search(query, limit=10)`（子串命中 + ASCII 词命中 + 中文二元组重合，同分新的在前）、`list(limit=50)`（最新在前）、`delete(id)`、`clear()`、`count()`、`reload()`。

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

`build_system_prompt(config, skills=None, context=None) -> str`

- `skills` 兼容 `list[dict]`（`SkillRegistry.list_skills()`）或 `SkillRegistry`。
- `context` dict 注入为「当前界面上下文」（如 `{"protocol": "南网协议", "protocol_index": 0}` → 当前界面协议 / 当前协议索引）；空值忽略。
- 兼容旧参数 `tools` / `memory`（可选）。内容：基础角色 + 界面上下文 + 技能列表 + 记忆提示 + `system_prompt_extra`。

### 2.7 会话

`SessionStore(path=None)`（默认 `agent_sessions.json`）：
`create(title)`、`save_session(session_id, title, messages)`、`load_session(id)`、`list_sessions()`、`delete_session(id)`、`active()`，以及兼容别名 `save(session)` / `load(id)` / `delete(id)`。会话结构 `{"id","title","created","updated","messages":[...]}`。

`AgentSession(profile=None, config=None, llm=None, tools=None, memory=None, skills=None, confirm_write=None, on_event=None, context_provider=None, session_store=None, session_id=None)`（兼容旧关键字 `client` / `approval_callback` / `history`）：

- 默认值：`config=load_agent_config()`；`profile or get_active_profile()`；`memory=MemoryStore()`（`memory_enabled` 为真时）；`skills=SkillRegistry()`（`skills_enabled` 为真时）；`tools=build_builtin_tools(memory, skills, include_agent_tools=True)`；`llm=LLMClient(profile, timeout=config["request_timeout"], temperature=config["temperature"], max_tokens=config["max_tokens"])`。
- `profile` 与 `llm` 都为空：不崩，`run` 返回 `ok=False, error="未配置模型"`。
- `on_event` 可在构造后替换（`session.on_event = fn`），回调异常被吞掉。
- `run(user_message, history=None, stop_event=None) -> {"ok", "content", "messages", "error", "tool_calls"}`
  - 请求 = `[system: build_system_prompt(config, skills=skills.list_skills() if skills else None, context=context_provider())]` + `history` + `[user]`；`context_provider()` 异常 → `{}`；`history` 省略时沿用 `session.messages`。
  - 最多 `config["max_iterations"]` 次 LLM 调用，每次 `llm.chat(msgs, tools=schemas, stream=True, on_delta=..., stop_event=...)`；每块 emit `{"type":"assistant_delta","text"}`；本轮结束 emit `{"type":"assistant_complete","content"}`。
  - 无 `tool_calls` → emit `{"type":"final","content"}`；`messages = history + [user] + 本轮 assistant/tool 消息（以 assistant 文本结尾）`；传了 `session_store` 时 `save_session(session_id or 自动生成, title=首条用户消息前 40 字, messages)`；返回 `ok=True`。
  - 有 `tool_calls` → 逐个 emit `{"type":"tool_call","id","name","arguments"}`。写工具（`writes=True`）且提供了 `confirm_write` 且 `auto_approve_writes=False` 时先调 `confirm_write(name, args)`（异常→False）；拒绝 → emit `{"type":"tool_denied","name","arguments"}`，结果 `{"ok": False, "error": "用户拒绝了该操作"}`；否则 `call_tool`。emit `{"type":"tool_result","id","name","ok","summary","result"}`（`summary` 截断上限 `min(1500, max_tool_result_chars)`）。追加 assistant（带 `tool_calls`）与 `role="tool"` 消息（内容截断上限 `max_tool_result_chars`）；`result["tool_calls"]` 记录 `{"name","arguments","ok"}`；继续循环。
  - `stop_event` 在调用前/中/后置位 → emit `{"type":"cancelled"}`，返回 `ok=False, error="cancelled", content="", messages=history`。
  - 达到最大轮数 → emit `{"type":"error","message":"已达到最大工具调用轮数(N)"}`，返回 `ok=False, error="max_iterations"`。
  - 其他异常 → emit `{"type":"error","message": str}`，返回 `ok=False, error=str`。绝不抛异常。
- 别名：`chat` / `send` / `send_message` 均指向 `run`；另有 `reset()`、`set_profile(profile)`、`system_prompt(context=None)`、`save(title=None)`、`load(session_id)`。

## 3. 内置技能 nanwang-protocol

`agent_skills/nanwang-protocol/SKILL.md` 引导模型：识别协议 → `parse_frame` 输出 Markdown 字段表 → 组帧后回读自检 → `validate_frame` → 测试方案 `get_test_plan` / `save_test_case` / `check_test_step` / `evaluate_verdict` → 中文表格作答、不倾倒原始 JSON。

## 4. 测试

```bash
PYTHONIOENCODING=utf-8 python test/test_agent_core.py
```

覆盖：公开导出与无 Qt/fastmcp 延迟导入、配置读写、Profile 读取、记忆、技能、工具 schema 与调用（含真实 `parse_frame`/`generate_frame`/`validate_frame`/测试方案写入沙箱）、系统提示词与 context 注入、LLMClient（SSE 分片 + on_delta、tool_call 增量聚合、stop_event、400 回退非流式、list_models、test_connection、错误不泄露 key）、AgentSession（run 契约返回值、工具循环、事件序列、confirm_write 拒绝→tool_denied、auto_approve_writes、context_provider、stop_event、max_iterations、异常兜底、会话自动保存与消息往返）、SessionStore。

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
