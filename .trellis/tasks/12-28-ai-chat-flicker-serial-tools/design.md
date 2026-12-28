# 技术设计

## 1. 对话区防闪烁

### 现状根因

`AgentChatWidget._render_conversation()` 在每个 `tool_call` / `tool_result` / `assistant_complete` / `final` 等事件都把 `self._entries` 全量转换为新控件，`ChatTranscriptView.set_rows()` 先 `setParent(None)+deleteLater()` 删除所有子行，再重建全部行并 `adjustSize()`；外层还反复 `setUpdatesEnabled(False/True)` 关闭再开启整个滚动区绘制。一次工具往返触发多次全量重建，用户看到整块对话区闪烁。

### 方案：按条目身份与指纹做增量同步

`ChatTranscriptView` 新增：

- `append_rows(rows, row_width_specs)`：只向布局尾部（stretch 之前）插入新行，仅对新行应用宽度并做一次布局更新，不清空既有行。
- `relayout()`：更新现有控件高度变化后的容器布局，不销毁控件。
- `set_rows()` 保留为完整重建入口（主题切换/清空/不匹配兜底）。

`AgentChatWidget` 维护渲染状态：

- `_row_entries`：已渲染的 entry 对象引用列表。
- `_row_fingerprints`：每条 entry 的轻量指纹（text/streaming/status/summary/collapsed 等）。
- `_row_widgets` / `_row_width_specs`：行控件与宽度规格（按条目索引）。
- `_tool_cards`：工具卡片索引 → 固定子控件引用（chevron / status / preview / args / summary）。
- `_rendered_dark` / `_empty_state_shown`：完整重建判据。

`_render_conversation()` 流程：

1. `_entries` 为空：仅在未显示空态或主题变化时重建空态。
2. 若主题变化、空态残留、条目缩短、既有索引对象身份变化或定位控件缺失 → 走完整重建。
3. 否则遍历既有条目，指纹未变跳过；助手条目只 `set_bubble_html()` 原地刷新；工具条目只更新固定标签/显隐，绝不重建行。
4. 新增条目在尾部批量构建并通过 `append_rows()` 追加，同步更新 `_row_entries` / 指纹 / 工具卡片表。
5. 只有实际发生追加或高度变化时才 `relayout()`；滚动沿用现有 `_begin_scroll_animation` 缓出曲线与 `_auto_scroll_enabled` 判定。

`_flush_stream_render()` 仍走 33ms 合并定时器，仅刷新最后一个助手视图，并在刷新后同步该 entry 的指纹，避免随后 `_render_conversation()` 重复刷新。

`_BubbleTextView.set_bubble_html()` 在 `setHtml()` 期间短暂关闭自身更新，避免 QTextBrowser 文档替换造成局部瞬态空白。

### 兼容性

- `chat_browser.toPlainText()` 仍由 `_entries` 提供，语义不变。
- `_assistant_views` 索引映射保留，测试与流式刷新接口不变。
- `_toggle_tool_entry(idx)` 仍调用 `_render_conversation(auto_scroll=False)`，由增量路径原地展开/收起并保持滚动位置。

## 2. 串口控制工具

### 分层

```
mcp_server.py（工具声明/docstring，供 MCP 与 agent_core 单一来源内省）
  └─ mcp_service.py（校验参数、规范化结果、调用当前串口后端、解析响应）
       ├─ serial_service.py（纯逻辑、无 Qt）：参数规范化、分帧、StandaloneSerialBackend（pyserial 按需导入）
       └─ serial_agent_bridge.py（桌面 Qt 桥）：DesktopSerialBackend -> MainWindow 串口助手方法 -> SerialWorker
```

- `mcp_service` 保存模块级后端：`set_serial_backend(backend)` / `reset_serial_backend(backend=None)` / `get_serial_backend()`；默认懒创建 `StandaloneSerialBackend`。
- 独立 MCP 进程（含 `python mcp_server.py --call`）使用 `StandaloneSerialBackend`，直接读写 pyserial；不导入 PySide6。
- 桌面主窗口构造时创建 `DesktopSerialBackend(self)` 并安装到 `mcp_service`；关闭时卸载。`AgentSession` 位于后台 QThread，桥通过 `Signal(object)` + `threading.Event` 把 open/status/close/写串口动作排队回主线程执行，避免跨线程操作 Qt 控件；发送后的应答等待在 Agent 工作线程中轮询主线程串口线程收集的原始字节，不阻塞 GUI 事件循环。
- `DesktopSerialBackend` 以 `Qt.DirectConnection` 监听 `SerialWorker.raw_data_received`，在串口读线程把收到的字节放入有界线程安全缓冲（64 KB）；发送前清空旧缓冲，等待「收到数据后静默 `quiet_ms`」或总超时。关闭/读取也用同一缓冲。

### 工具契约

| 工具 | 写操作 | 作用 |
| --- | --- | --- |
| `serial_list_ports` | 否 | 列出系统串口（port/description） |
| `serial_status` | 否 | 当前连接状态、端口、波特率、校验位、数据位、停止位、待读字节数 |
| `serial_open` | 是 | 配置并打开/切换串口；同配置重复打开幂等返回 `already_open=true` |
| `serial_send` | 是 | 按 hex 发送报文，等待应答，返回 tx/rx/frames/耗时/超时；可选按协议解析响应 |
| `serial_read` | 否 | 读取已到达/等待到达的串口数据并按协议分帧 |
| `serial_close` | 是 | 关闭串口（未打开也幂等成功） |

`serial_send` 参数：`frame_hex`、`protocol`、`wait_ms=1000`、`quiet_ms=120`、`parse_response=True`、`include_rows=True`、`max_rows=200`。

返回统一为 JSON 可序列化 dict；失败返回 `{ok:false,error}`。发送成功但无应答返回 `ok=true,timed_out=true`，便于 Agent 区分「发送失败」与「设备未回应」。

分帧直接复用纯逻辑 `frame_deframe`（`STRATEGY_BY_PROTOCOL` / `frame_length_for` / `declared_frame_len`），不复制协议长度判据。解析响应直接调用 `mcp_service.parse_frame()`，保证与既有解析口径一致。

### 桌面端状态同步

`MainWindow` 抽取：

- `_set_serial_ui_state(connected)`：统一更新打开/关闭按钮、下拉框可编辑性、状态标签、状态栏指示。
- `_agent_serial_status()` / `_agent_serial_open()` / `_agent_serial_send_prepare()` / `_agent_serial_close()`：供桌面串口桥调用，复用 `SerialWorker` 并持久化配置。
- `_on_serial_open_clicked()` 改为调用上述助手方法，按钮与 Agent 行为完全一致。

`AgentChatWidget` 的 `get_context` 在 `main_gui` 中改为返回协议 + `serial` 状态；系统提示词增加 `serial` 上下文标签与串口工作流说明。

### 权限

`agent_core/tool_registry.py::_WRITE_TOOLS` 增加 `serial_open`、`serial_send`、`serial_close`。`AgentSession` 既有权限逻辑即可实现 `ask` 确认、`auto` 自动、`readonly` 拒绝。
