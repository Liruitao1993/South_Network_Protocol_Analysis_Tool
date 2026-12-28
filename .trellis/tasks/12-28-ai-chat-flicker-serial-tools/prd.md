# AI 助手对话区防闪烁 + 串口控制工具

## Goal

修复 AI 助手对话区交互时的整屏闪烁；把串口控制能力暴露给内置 Agent 与 MCP 客户端，使 Agent 能列端口、开/关串口、发送报文、等待/读取应答并直接解析响应，完成「打开 COM16 9600 E 校验读取国网 CCO 详细版本」这类真实串口操作。

## Requirements

1. **对话区防闪烁**
   - 工具调用/结果、流式文本更新、状态切换等交互不得销毁并重建整个对话区控件树，也不得在每次刷新时关闭/开启整个滚动区绘制。
   - 增量更新已有助手气泡与工具卡片；仅在主题切换、清空会话、条目身份不匹配等场景执行完整重建。
   - 保留现有平滑滚动、用户上滚不强制回底、工具卡片折叠/展开、宽度自适应与 `chat_browser.toPlainText()` 兼容行为。
2. **串口控制工具（MCP + 内置 Agent 共用）**
   - 新增工具：`serial_list_ports`、`serial_status`、`serial_open`、`serial_send`、`serial_read`、`serial_close`。
   - 支持端口、波特率、校验位（N/E/O 与 无/偶/奇）、数据位、停止位；发送支持等待应答、静默间隔、按协议分帧与直接返回解析结果。
   - 桌面端工具必须复用主窗口的 `SerialWorker`（与顶栏串口状态、其他页面共用同一端口），并同步更新顶栏按钮/下拉框/状态标签/状态栏；独立 MCP 进程使用 pyserial 自行打开端口。
   - `serial_open` / `serial_send` / `serial_close` 标记为写操作：权限模式 `ask` 先确认，`auto` 自动执行，`readonly` 拒绝；`serial_list_ports` / `serial_status` / `serial_read` 为只读。
   - 无 pyserial 或端口打开/发送失败时返回 `{ok: false, error: "可读中文原因"}`，不抛异常。
3. **提示词与文档**
   - 系统提示词、内置协议技能、MCP 说明、技能文件（含各平台副本）同步串口工作流与工具总数。
   - 当前上下文注入桌面端串口状态，避免 Agent 猜测端口/波特率/校验。
4. **国网 CCO 版本命令与长帧解析**
   - `list_frame_commands` / `lookup_dictionary` 支持自然语言关键词与别名/优先级评分，国网 CCO 详细版本 `240:62` 应一次命中并排在首位。
   - 串口发送按协议长度域自动收全完整帧，默认等待 `3000ms` / 静默 `300ms` / 每帧最多 `40` 行，长帧收全即返回。
   - `parse_frame` / `serial_send` / `serial_read` 支持 `parse_ref` 分页读完长帧字段表；Agent 工具结果超长摘要必须仍是合法 JSON，并保留分页元信息。
5. **运行态活动状态（图标变化 + 用时）**
   - 发送请求后立即展示带旋转图标的思考占位气泡与底部状态栏旋转图标，并显示已用时；不得等到首个 delta 才让界面「看起来不动」。
   - 工具执行期间工具卡片显示旋转图标，完成后切换为成功/失败/拒绝图标；工具结果后重新进入思考占位。
   - 占位行撤回、末尾行替换不得触发整段对话重建。
   - 动画统一由单个 80ms 定时器推进，空闲停止，不常驻 CPU。

## Acceptance Criteria

- [x] 连续执行 `tool_call` / `tool_result` / 多段 `assistant_delta` 刷新期间，已有用户/助手/工具卡片控件对象保持不变，对话区容器不被整表清空重建。
- [x] 工具卡片状态（执行中→成功/失败）和摘要原地更新，折叠/展开不重建整个对话。
- [x] 流式刷新仍只更新最后一个助手气泡，自动滚动到最底部且用户上滚后不被拉回。
- [x] Agent 工具清单包含 6 个串口工具，总数同步为 33 个 MCP 工具（含 6 个 Agent 原生工具共 39 个）；写工具标记与权限确认/拒绝/只读行为正确。
- [x] `serial_open`/`serial_send`/`serial_read`/`serial_close` 通过可注入的假后端完成单测：端口列表、配置规范化、发送等待、超时、分帧、解析响应、错误兜底。
- [x] 桌面端真实接线后，Agent 打开/关闭/发送串口时主窗口顶栏状态与 `SerialWorker` 同步；关闭主窗口时卸载桌面串口后端。
- [x] `list_frame_commands(7, keyword=...)` / `lookup_dictionary(7, ...)` 对「CCO 版本 / CCO 详细版本 / CCO version」首选 `240:62`；`generate_frame(7, "240:62")` 生成含 2B 保留的 17 字节模板帧 `68 11 00 40 00 00 00 00 00 00 F0 20 07 00 00 57 16` 且回读自检通过。
- [x] 串口长帧按协议长度域自动收全（1919 字节完整帧判定、半帧不误判、长帧收全即返回）；`serial_send` 默认 `wait_ms=3000` / `quiet_ms=300` / `max_rows=40`。
- [x] 长结果支持 `parse_ref` 分页：`parse_frame` / `serial_send` / `serial_read` 返回 `parse_ref` 与分页提示，分页合并行数等于 `row_count`，无需重传长 hex。
- [x] Agent 工具结果超长摘要始终为合法 JSON，并保留 `parse_ref` / `row_count` / `next_row_offset` / `has_more` 等分页字段。
- [x] 运行态显示旋转图标与已用时：发送即出现思考占位气泡、首个 delta 到达后同一气泡原地转正文、工具卡片旋转图标随执行/完成切换、完成后定时器停止且无占位残留；占位撤回/替换不重建其他行。
- [x] `test_agent_gui.py`、`test_agent_core.py`、`test_mcp_server.py`、新串口工具测试与 `release_check.py` 通过；文档/技能副本一致（`release_check.py` 除 1–2 项已知 Qt offscreen 退出期随机 fastfail 外全过：断言均为「全部通过」、单跑 rc=0、`HEAD` 基线同样可复现，与本次改动无关）。

## Notes

- 不引入新的第三方依赖；串口使用既有 pyserial。
- `mcp_service.py` / `mcp_server.py` 继续保持 Qt-free（pyserial 仅按需导入）。
