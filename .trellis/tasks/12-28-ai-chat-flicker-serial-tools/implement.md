# 实施计划

1. **对话区增量渲染**
   - `ChatTranscriptView` 增加 `append_rows` / `relayout`；保留 `set_rows` 兜底。
   - `AgentChatWidget` 增加行状态、指纹与工具卡片引用；改造 `_make_tool_widget` / `_render_conversation` / `_flush_stream_render` / `_BubbleTextView.set_bubble_html`。
   - `test/test_agent_gui.py` 增加「交互期间既有控件对象不重建、工具卡片原地更新」回归断言。
2. **纯逻辑串口后端**
   - 新增 `serial_service.py`：参数规范化、策略映射、分帧、端口枚举、`StandaloneSerialBackend`。
   - `mcp_service.py` 增加后端注册与 6 个串口工具函数（参数校验、结果规范化、响应解析）。
   - `mcp_server.py` 增加 6 个工具声明/文档字符串并加入 `_TOOLS` / `_DIRECT_CALLS`。
3. **Agent 写权限与提示**
   - `agent_core/tool_registry.py::_WRITE_TOOLS` 增加 3 个写工具。
   - `agent_core/system_prompt.py` 增加串口工作流与 `serial` 上下文标签。
   - `main_gui.py` 重构串口 UI 状态更新并新增 Agent 串口助手方法；构造桌面桥并注入上下文；关闭时卸载桥。
   - 新增 `serial_agent_bridge.py`。
4. **测试**
   - 新增 `test/test_agent_serial_tools.py`：假后端覆盖 list/status/open/send/read/close、超时、分帧、响应解析、写工具标记、桌面桥线程调度（可选 stub）。
   - 更新 `test/test_agent_core.py`、`test/test_mcp_server.py` 工具数量与名单。
   - 运行：`test_agent_core.py`、`test_agent_gui.py`、`test_mcp_server.py`、`test_agent_serial_tools.py`、串口既有测试、`release_check.py`。
5. **文档与收尾**
   - 更新 `CHANGELOG`、`README.md`、`docs/MCP接入说明.md`、`docs/Agent助手说明.md`、`.agents/skills/nanwang-mcp/SKILL.md`（并同步所有平台副本）、`agent_skills/nanwang-protocol/SKILL.md`。
   - 视需要更新 `release_check.py` 测试清单与版本/iss；提交前跑 `git diff --stat` 与相关测试。
6. **国网 CCO 版本命令与长帧解析（补充）**
   - `gdw_frame_generator_schema.py`：`240:62` 改名「查询CCO详细版本信息（LME扩展）」，补全中英 CCO 版本别名、优先级与文档说明。
   - `mcp_service.py`：`list_frame_commands` / `lookup_dictionary` 支持中英混排关键词、别名与优先级评分；`parse_frame` 增加 `parse_ref` / `row_offset` LRU 分页；`serial_send` 默认 `3000/300/40` 并返回 `parse_hint`。
   - `mcp_service._gen_gdw`：下行命令按 Schema 补齐默认字段，`240:62` 生成含 2B 保留的 17 字节模板帧（与 `GW_command.json` 预置一致）。
   - `serial_service.py` / `serial_agent_bridge.py`：新增 `is_frame_complete()`，按协议长度域收全完整帧即提前返回，避免 1919 字节长帧被短静默窗口截断。
   - `agent_core/tool_registry.py`：`summarize_tool_result` 保持合法 JSON，保留 `parse_ref` / `next_row_offset` 等分页字段。
   - `test_agent_core.py` / `test_agent_serial_tools.py` / `test_mcp_server.py`：新增 1919 字节完整帧、长帧收全、分页读完、合法 JSON 摘要、CCO 检索排序与 `240:62` 组帧闭环用例。
7. **运行态活动指示（补充）**
   - `agent_chat_widget.py`：新增 `_ActivitySpinner`（QPainter 绘制、由 `_activity_timer` 80ms 推进）、`_ThinkingActivityStrip`（旋转图标 + `正在思考…` + 已用时）；底部状态栏增加 `status_spinner` / `status_elapsed`。
   - 发送即追加空文本 streaming 助手占位；tool_result 后 120ms 去抖补占位；`assistant_delta` 到达原地转正文并隐藏活动条；工具卡片 header 增加旋转图标与完成/失败/拒绝状态图标。
   - `ChatTranscriptView` 增加 `remove_rows_from()` / `replace_row()`；`_render_conversation` 支持尾部截断与末尾单行替换，其余行对象保持恒等不变。
   - `test/test_agent_gui.py` 新增 `test_activity_indicator_animation`（旋转帧推进、占位气泡、工具图标切换、占位撤回/替换不重建、用时格式）。
