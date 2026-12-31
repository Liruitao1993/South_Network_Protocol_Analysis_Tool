# MCP 接入说明（让 AI Agent 调用本工具解析 / 组帧）

本工具自带一个 **MCP（Model Context Protocol）服务器** `mcp_server.py`，把现有的报文解析、组帧、校验、
帧提取、地址替换、字典查询与串口收发能力暴露成标准 MCP 工具。Claude Desktop / Cursor / Codex / Cherry Studio /
Dify / 自研 Agent 等任何 MCP 客户端都能直接接入，由 AI 完成报文解析、组帧与串口收发。

核心文件：

| 文件 | 作用 |
| --- | --- |
| `mcp_server.py` | MCP 服务器入口（stdio / SSE / Streamable HTTP） |
| `mcp_service.py` | 纯逻辑核心层（无 Qt 依赖），封装项目既有解析器 / 校验器 / 组帧器 |
| `serial_service.py` | 串口参数规范化 / 分帧策略 / 独立 MCP 进程的 pyserial 后端（无 Qt） |
| `serial_agent_bridge.py` | 桌面端串口桥：Agent 后台线程调用排回主线程，复用主窗口 `SerialWorker` |
| `scripts/install_mcp.py` | 一键把 MCP 写进 Claude Desktop / Cursor / Claude Code / Codex 配置（或任意 JSON） |
| `test/test_mcp_server.py` | 回归测试（278 项，独立脚本） |
| `mcp_config.example.json` | MCP 客户端配置示例（stdio） |
| `.agents/skills/nanwang-mcp/SKILL.md`（同步于 `.claude/skills/`、`.codex/skills/`、Alma `~/.config/alma/skills/`） | 给 AI Agent 的技能说明：安装、配置、54 个工具用法与工作流 |

---

## 1. 环境准备

- Python 3.10+（项目其它功能保持原样；MCP 这层依赖 fastmcp 2.x）
- 安装依赖：

```bash
pip install "fastmcp>=2.0"
```

> 未安装时 `mcp_server.py` 会给出明确提示。解析/组帧本身仍依赖项目原有的 `crcmod`、`lupa` 等，
> 这些在桌面版运行环境里已经装好。

自检：

```bash
python mcp_server.py --list-tools
python scripts/install_mcp.py --list-targets
python mcp_server.py --call parse_frame "{\"frame_hex\":\"68 0E 00 00 00 00 01 00 01 E8 00 05 EF 16\",\"protocol\":0}"
python test/test_mcp_server.py
```

---

## 2. 启动方式

| 方式 | 命令 | 地址 | 适用场景 |
| --- | --- | --- | --- |
| stdio（默认） | `python mcp_server.py` | — | 本机 MCP 客户端拉起子进程（推荐） |
| Streamable HTTP | `python mcp_server.py --transport http --port 8765` | `http://127.0.0.1:8765/mcp` | 局域网 / 跨语言 Agent / 多个客户端共用 |
| SSE | `python mcp_server.py --transport sse --port 8765` | `http://127.0.0.1:8765/sse` | 只支持旧版 SSE 的客户端 |

可选参数：`--host`（默认 `127.0.0.1`，HTTP/SSE 监听地址）、`--port`（默认 `8765`）、
`--no-banner`（关闭启动横幅，日志更干净）。

> HTTP/SSE 模式默认只监听本机且**没有鉴权**；如果要给局域网其它机器用，请只在可信内网开放，
> 或用反向代理加访问控制。

> **编译版 / 分发的 exe**：同一个 `协议解析工具.exe` 加 `--mcp` 参数即可作为 MCP 服务器运行
> （内置 Python、PySide6 与 fastmcp，无需另装环境），详见 §3.3。

---

## 3. 客户端配置

### 3.1 一键写入（推荐）

`scripts/install_mcp.py` 会自动取当前 Python 解释器与 `mcp_server.py` 绝对路径，**保留配置里已有的
其它 server / 键**，原子写入；stdout 输出 JSON 结果（`ok` / `action` / `config_path` / `entry`）。

```bash
python scripts/install_mcp.py --list-targets              # 查看各客户端默认配置路径
python scripts/install_mcp.py --client claude-desktop     # Claude Desktop：%APPDATA%\Claude\claude_desktop_config.json
python scripts/install_mcp.py --client cursor             # Cursor 全局：~/.cursor/mcp.json
python scripts/install_mcp.py --client cursor-project     # 当前项目：./.cursor/mcp.json
python scripts/install_mcp.py --client claude-code        # Claude Code：~/.claude.json 的 mcpServers
python scripts/install_mcp.py --client codex              # Codex：~/.codex/config.toml 的 [mcp_servers.nanwang-frame-tool]
python scripts/install_mcp.py --config D:\path\mcp.json   # 任意 mcpServers JSON 配置

python scripts/install_mcp.py --client cursor --print     # 只预览，不写盘
python scripts/install_mcp.py --client cursor --uninstall # 从配置中移除
python scripts/install_mcp.py --client cursor --python "D:\Program Files\Python313\python.exe"  # 指定解释器
python scripts/install_mcp.py --client cursor --url http://127.0.0.1:8765/mcp                    # 远程 HTTP 方式
```

服务名默认 `nanwang-frame-tool`（`--name` 可改）。写入后重启客户端 / 重载 MCP 即可。

### 3.2 手动配置（stdio，最常用）

把下面的命令/路径换成你机器上的实际路径（Windows 路径建议用绝对路径；JSON 里反斜杠要写 `\\`）：

```json
{
  "mcpServers": {
    "nanwang-frame-tool": {
      "command": "D:\\Program Files\\Python313\\python.exe",
      "args": ["E:\\python\\南网解析工具\\mcp_server.py"],
      "env": {
        "PYTHONIOENCODING": "utf-8"
      }
    }
  }
}
```

**Claude Desktop**：写入 `%APPDATA%\Claude\claude_desktop_config.json` 的 `mcpServers` 里（内容同上），
重启 Claude Desktop。

**Cursor**：写入项目 `.cursor/mcp.json` 或全局 `%USERPROFILE%\.cursor\mcp.json`（内容同上），
在 Settings → MCP 里确认已启用。

**Codex CLI / 其它 TOML 客户端**：

```toml
[mcp_servers.nanwang-frame-tool]
command = "D:\\Program Files\\Python313\\python.exe"
args = ["E:\\python\\南网解析工具\\mcp_server.py"]
env = { PYTHONIOENCODING = "utf-8" }
```

**HTTP 方式（先启动 `--transport http`）**：

```json
{
  "mcpServers": {
    "nanwang-frame-tool": {
      "url": "http://127.0.0.1:8765/mcp"
    }
  }
}
```

也可以直接把 `command` 写 `python`（前提是 Python 在客户端的 PATH 里）。

### 3.3 编译版 / 分发版（exe）接入

安装包 / 压缩包分发出去的 exe **内置了 MCP 服务器**：同一个 `协议解析工具.exe` 加 `--mcp` 即可作为
MCP 服务器运行（不用装 Python、不用装 fastmcp、不弹 GUI 窗口、不受单实例限制）。

默认安装目录为 `C:\Program Files\南网协议解析工具\协议解析工具.exe`（以实际安装位置为准）。

**stdio（推荐）**：

```json
{
  "mcpServers": {
    "nanwang-frame-tool": {
      "command": "C:\Program Files\南网协议解析工具\协议解析工具.exe",
      "args": ["--mcp", "--no-banner"]
    }
  }
}
```

**Codex TOML**：

```toml
[mcp_servers.nanwang-frame-tool]
command = "C:\Program Files\南网协议解析工具\协议解析工具.exe"
args = ["--mcp", "--no-banner"]
```

**HTTP / SSE 方式**（窗口化 exe 无控制台，后台运行即可）：

```bat
start "" "C:\Program Files\南网协议解析工具\协议解析工具.exe" --mcp --transport http --port 8765
```

客户端填 `"url": "http://127.0.0.1:8765/mcp"`（`--transport sse` 则为 `http://127.0.0.1:8765/sse`）。

**自检**：

```bat
"C:\Program Files\南网协议解析工具\协议解析工具.exe" --mcp --list-tools > tools.json
```

（重定向 / 管道下 stdout 可用；窗口化 exe 直接双击运行 `--mcp` 不会显示控制台是正常的。）

说明：
- `--mcp` 之后的参数与 `mcp_server.py` 完全一致：`--transport stdio|sse|http`、`--host`、`--port`、
  `--list-tools`、`--call <工具> <JSON>`、`--no-banner`。
- 测试方案文件 `test_plan.json` 在 exe 所在目录（安装版即安装目录）；该目录无写权限时
  `save_test_case` 会返回可读的保存失败（可改装到用户目录的便携版）。
- 桌面端与 MCP 进程可同时运行：`--mcp` 不触发单实例检查，也不会激活已打开的桌面窗口。
- 不带 `--mcp` 双击仍是正常 GUI 程序。

---

## 4. MCP 工具一览（共 54 个）

失败一律返回 `{"ok": false, "error": "..."}`，不抛异常。

| 工具 | 用途 | 关键参数 |
| --- | --- | --- |
| `list_protocols` | 列出 16 个协议（索引、别名、解析级别、是否支持组帧/校验） | — |
| `detect_protocol` | 自动识别协议索引（带识别依据 `reason`） | `text`、`default_protocol`（0=南网，7=国网） |
| `parse_frame` | 解析单帧，返回状态 / 摘要 / 帧类型 / 逐字段表；长帧可用 `parse_ref` 分页 | `frame_hex`（传 `parse_ref` 时可空）、`protocol`、`parse_level`、`frame_type`、`channel`、`include_rows`、`include_parsed`、`max_rows`、`verify`、`row_offset`、`parse_ref` |
| `parse_stream` | 日志/多帧文本：提取 + 逐帧解析（批量） | `text`、`protocol`（可留空自动猜）、`max_frames`、`include_rows`、`max_rows` |
| `extract_frames` | 只提帧不解析 | `text`、`protocol`、`parse_level`、`limit` |
| `validate_frame` | 逐项校验（起始符 / 长度 / 校验和 / CRC…） | `frame_hex`、`protocol` |
| `list_frame_commands` | 列出某协议可组帧的命令/模板（关键词支持自然语言与别名，按相关度/优先级排序） | `protocol`、`keyword`、`limit` |
| `get_frame_command_schema` | 看某条命令的字段名 / 类型 / 默认值 / 说明 | `protocol`、`command` |
| `generate_frame` | 组帧并自动回读自检 | `protocol`、`command`、`params` |
| `replace_frame_address` | 改报文地址并重算校验（协议 0/6/7/8/13/14） | `frame_hex`、`protocol`、`addresses` |
| `lookup_dictionary` | 查字典（645 DI / 698 OI / 南网 DI / 国网 AFN·Fn / 南网上行 DI；支持别名/自然语言关键词） | `protocol`、`keyword`、`limit` |
| `get_test_plan` | 读桌面端「测试方案」页的方案（test_plan.json）：用例列表 + 选中用例步骤 | `case_id`（可空）、`include_steps` |
| `save_test_case` | 新建/更新测试用例并原子写回（保留其它用例） | `name`、`steps`、`case_id`、`append`、`active`、`round_count`、`round_gap_ms` 等 |
| `delete_test_case` | 删除一个测试用例（至少保留一个） | `case_id`（id 或唯一名称） |
| `evaluate_verdict` | 按判决条件离线判定一帧响应（复用 `verdict_engine`） | `frame_hex`、`protocol`、`conditions`、`logic` |
| `check_test_step` | 按方案步骤离线核对响应帧：匹配规则（HEX/HEX包含/ASCII，XX 通配）+ 判决条件 | `response_hex`、`step`（序号/step_id/名称/内联对象）、`protocol`、`case_id` |
| `serial_list_ports` | 列出系统可用串口（端口名 + 描述） | — |
| `serial_status` | 读当前串口连接状态 / 端口 / 波特率 / 校验位 / 数据位 / 停止位 / 待读字节数 | — |
| `serial_open` | 打开或切换串口（同参数重复打开幂等） | `port`、`baudrate`、`parity`(N/E/O 或 无/偶/奇)、`bytesize`、`stopbits` |
| `serial_send` | 向已打开串口发送 hex 报文并等待完整应答帧（默认 3000ms，收全即返回），按协议分帧并直接解析响应 | `frame_hex`、`protocol`、`wait_ms`(默认 3000)、`quiet_ms`(默认 300)、`parse_response`、`include_rows`、`max_rows`(默认 40) |
| `serial_read` | 读取串口已到达 / 等待到达的数据，按协议分帧并可直接解析 | `timeout_ms`、`protocol`、`parse_response`、`include_rows`、`max_rows` |
| `serial_close` | 关闭串口（未打开时幂等成功） | — |
| `gui_get_state` | 桌面主窗口状态（当前标签页/协议/串口/弹窗） | — |
| `gui_list_tabs` | 列出可见标签页 | — |
| `gui_select_tab` | 切换标签页（索引/标题，如 `档案管理`） | `tab` |
| `gui_list_widgets` | 控件树快照，返回带 `ref` 的控件（DevTools 风格） | `tab`、`scope`(tab/window/dialog/dialogs)、`include_hidden`、`filter`、`limit` |
| `gui_inspect_widget` | 查看单个控件详情 | `ref` |
| `gui_click` | 点击按钮/复选框/单选框（异步排期，不卡弹窗） | `target`(ref / objectName / `text:文字`)、`wait_ms` |
| `gui_set_value` | 改输入框/文本框/下拉框/复选框/数字框 | `target`、`value` |
| `gui_set_protocol` | 切换主窗口协议 | `protocol` |
| `gui_screenshot` | 截取主窗口 PNG（默认工作区 agent_screenshots/） | `path` |
| `archive_get_state` | 读档案管理页状态（配置/表格行/运行态/统计） | `include_rows`、`log_tail`、`max_rows` |
| `archive_get_log` | 读档案页操作日志尾部 | `limit` |
| `archive_set_config` | 改协议模式/南网与国网帧参数/抄读次数/超时 | `protocol_mode`、`src_addr`、`dst_addr`、`dir`、`prm`、`add`、`gdw_*`、`copy_count`、`timeout_ms` |
| `archive_add_meter` | 向档案表格加电表（不弹窗） | `meter_id`、`protocol`、`phase`、`status`、`comm_type`、`meter_type` 等 |
| `archive_delete_meters` | 删除表格行（不弹确认） | `indices`、`addresses`、`all_rows` |
| `archive_select_rows` | 勾选/取消勾选表格行 | `indices`、`addresses`、`checked`、`all_rows`、`clear_first` |
| `archive_get_copy_items` | 读抄读数据项（645/698/模块项及勾选） | — |
| `archive_set_copy_items` | 改抄读数据项/勾选集合 | `enabled`、`items`、`replace` |
| `archive_export` | 导出档案 JSON（不弹文件框） | `path` |
| `archive_import` | 导入档案 JSON（覆盖当前表格） | `path` |
| `archive_action` | 执行档案页按钮动作 | `action`: add_nodes/delete_nodes/init_archive/query_node_count/query_node_info/query_version/query_version_detail/copy_test/concurrent_copy/add_task/init_task/start_task/pause_task/stop_copy/clear_records/clear_table |
| `archive_wait_idle` | 等抄读/版本查询/节点查询结束 | `timeout_ms`、`poll_ms` |
| `diagnose_frame` | 解析失败/未知字段诊断：状态、校验失败项、未解析字节区间、文档与现有资产 | `frame_hex`、`protocol`、`parse_level`、`include_rows`、`max_rows` |
| `search_protocol_docs` | 检索本地协议文档（Markdown/txt） | `query`、`protocol`、`limit`、`rebuild`、`strict_protocol` |
| `get_doc_section` | 读取协议文档指定章节 | `doc_path`、`heading`、`max_chars` |
| `list_evolution_assets` | 列出候选/生效 overlay 与本地解析脚本 | `kind`(all/overlay/plugin)、`protocol`、`status` |
| `propose_overlay` | 生成候选字段/字典/识别规则（不生效） | `protocol`、`name`、`fields`、`dictionary`、`examples`、`match`、`apply_mode` |
| `validate_overlay` | 验证 overlay：schema + 样例 + 回归语料（不激活） | `overlay_id` 或 `overlay`、`include_regression` |
| `promote_overlay` | 验证通过后提升 overlay 为 active | `overlay_id` |
| `propose_parser_plugin` | 生成候选本地解析脚本（不生效） | `protocol`、`name`、`code`、`mode`(post/replace)、`match`、`examples`、`timeout_s` |
| `validate_parser_plugin` | 验证脚本：AST 安全 + 元数据 + 样例 + 回归 | `plugin_id`、`include_regression` |
| `promote_parser_plugin` | 验证通过后提升脚本为 active | `plugin_id` |
| `rollback_evolution_asset` | 回滚 overlay/插件到上一历史版本 | `kind`(overlay/plugin)、`asset_id` |

### 4.1 `parse_frame` 返回结构

```json
{
  "ok": true,
  "protocol": 0,
  "protocol_name": "南网协议",
  "frame_hex": "68 0E 00 00 00 00 01 00 01 E8 00 05 EF 16",
  "byte_length": 14,
  "status": "成功",
  "frame_type": "确认",
  "summary": "确认 | 等待:1280秒 | SEQ:0",
  "parse_ref": "pr_1a2b3c4d5e6f",
  "row_count": 15,
  "rows": [
    {
      "字段": "起始字符",
      "原始值": "0x68",
      "解析值": "",
      "说明": "帧起始标志",
      "起始偏移": 0,
      "结束偏移": 0,
      "子字段": false
    }
  ]
}
```

- `status`：`成功` / `失败`；失败时 `summary` 给出原因。
- 成功解析总是返回 `parse_ref`、`row_count`、`row_offset`、`rows_returned`、`has_more`（`rows` 为当前页；`include_rows=false` 时返回 `rows_available`，仍可用 `parse_ref` 后续取表）。`has_more=true` 时带 `next_row_offset` / `rows_truncated`，下一页调用 `parse_frame(parse_ref="…", row_offset=next_row_offset, max_rows=60)`，无需重传长 `frame_hex`。
- `rows` 行键与项目约定一致：`字段`、`原始值`、`解析值`、`说明`、`起始偏移`、`结束偏移`（闭区间，字节偏移）、`子字段`。
- `protocol` 可传索引（0~15）或协议名/别名（`南网`、`645`、`698`、`国网`、`modbus`…）；留空或 `auto` 时自动识别。
- 协议 9/10/11 的 `ED..EE` 监控包装帧会自动解包（`ed_wrapper` 字段给出包装格式、通道、PB 信息），
  解析表里是「ED 头行 + 业务帧行」。
- `parse_level` 可选值：
  - 698（8）：`auto` / `frame` / `apdu` / `data`
  - 新一代载波（9）：`auto` / `fc_pb` / `fc_efc` / `fc_only` / `app` / `mac_only` / `pb_only` / `mac_concat`
  - 国网新一代（10）/ HDC 1.0（11）：`auto` / `fc_only` / `fc_pb` / `fc_mac` / `mac_only` / `pb_only` / `app`

### 4.2 `validate_frame` 返回结构

```json
{
  "ok": true,
  "valid": true,
  "summary": "[通过], 通过6项",
  "checks": [
    {"名称": "帧长度", "状态": "pass", "期望": ">=12字节", "实际": "14字节", "说明": "..."}
  ],
  "warnings": [],
  "errors": []
}
```

### 4.3 协议自进化（诊断 → 查文档 → 候选 → 验证 → 提升）

解析失败或遇到未知字段时，标准流程：

1. `diagnose_frame(frame_hex, protocol=...)`：返回 `status`、`failed_checks`、`uncovered`（未解析字节区间）、`doc_hits`、现有 overlay/plugin。
2. `search_protocol_docs(query, protocol=..., strict_protocol=True)` → `get_doc_section(doc_path, heading=...)`：按本地协议文档定位字段定义（带路径/章节/行号）。
3. 声明式补充：`propose_overlay(protocol, name, fields=[...], examples=[...], match=..., source_docs=[...])`，写 `candidate`（不生效）。
4. 脚本补充：`propose_parser_plugin(protocol, name, code, mode="post"|"replace", match=..., examples=[...])`，写 `candidate` 脚本。
5. 验证：`validate_overlay(id)` / `validate_parser_plugin(id)`（必须 `valid=true`；字段/脚本要求至少一个 `examples`，并跑 `test/frames` 回归）。
6. 提升：`promote_overlay(id)` / `promote_parser_plugin(id)`（验证不通过会拒绝），之后重新 `parse_frame` 复验。
7. 回滚：`rollback_evolution_asset(kind="overlay"|"plugin", asset_id=...)`。

overlay 字段示例：

```json
{
  "protocol": 0,
  "name": "示例字段",
  "match": {"prefix": "68 0E"},
  "apply_mode": "replace",
  "fields": [
    {"name": "示例字段", "offset": 12, "length": 2, "dtype": "uint", "endian": "big",
     "description": "来自协议文档", "source": {"doc": "协议文档/...", "heading": "字段定义", "line": 12}}
  ],
  "examples": [
    {"frame_hex": "68 0E 00 00 00 00 01 00 01 E8 00 05 EF 16",
     "expect_rows": [{"字段": "示例字段", "解析值": "61206"}]}
  ]
}
```

本地解析脚本契约（独立子进程 `python -I`，AST 限制导入，默认 5s 超时）：

```python
def parse(frame_hex, protocol=0, parse_level=None, context=None):
    # context["core_rows"] 可看核心解析器已有行（post 模式）
    return {
        "rows": [
            {"字段": "演示字段", "原始值": "00", "解析值": "0",
             "说明": "来自本地脚本", "起始偏移": 12, "结束偏移": 13}
        ],
        "status": "成功",
        "summary": "演示",
        "frame_type": "-",
    }
```

- `mode="post"`：核心解析后追加脚本行（允许与核心行同偏移，但同名字段会跳过）；
- `mode="replace"`：核心解析器覆盖不到时，脚本接管整帧；
- 脚本只允许纯计算/编解码标准库（`struct`、`binascii`、`json`、`re`、`math`、`datetime`、`crcmod` 等），禁止 `os`/`subprocess`/`socket`/`urllib`/`open`/`eval`/`exec` 等；
- 资产存放于 `app_paths.data_path("protocol_overlays")` / `protocol_plugins`，历史备份可回滚；`protocol_docs_index.sqlite` 为文档索引缓存。

### 4.4 串口控制（Agent 直接操作 COM 口）

适用于「打开 COM16 9600 E 校验读国网 CCO 版本」这类真实设备操作：

1. `serial_list_ports()` / `serial_status()` 确认端口与当前连接状态；
2. `serial_open(port="COM16", baudrate=9600, parity="E")`（`parity` 可写 `N/E/O` 或 `无/偶/奇`；可加 `bytesize`、`stopbits`）；
3. 国网 CCO 详细版本命令速查：`protocol=7`、`command="240:62"`（AFN=F0H F62、LME 扩展），可直接 `generate_frame(7, "240:62")`，默认补齐 2B 保留字段并生成 17 字节模板帧 `68 11 00 40 00 00 00 00 00 00 F0 20 07 00 00 57 16`；`list_frame_commands(7, keyword="CCO 版本")` / `lookup_dictionary(7, "CCO 详细版本")` 也会把 `240:62` 排在首位（支持中英关键词，如 `CCO version`）。国网基本版本用 `3:1`，升级后回读用 `16:104`；南网 `E800F032` 只用于协议 0，不要发到国网设备。
4. 按 §5 组好请求帧后，`serial_send(frame_hex="68 ... 16", protocol=7)`：
   - 默认 `wait_ms=3000`、`quiet_ms=300`、`max_rows=40`；按协议长度域判断，收到完整帧立即返回，不靠短静默窗口截断长帧（1919 字节 CCO 详情应答在 9600 波特率下约 2 秒）；
   - 按 `protocol` 分帧（复用 `frame_deframe`），默认 `parse_response=true`，响应帧交给 `parse_frame` 返回 `parsed_frames`（每帧含 `parse_ref`）；`include_rows=true` 默认最多返回 40 行；
   - 发送成功但设备没回：`ok=true`、`timed_out=true`，用 `hint` 提示核对端口/波特率/校验/接线；
5. 长帧 / 长结果分页：若 `parsed_frames[*].has_more=true` 或 `rows_truncated=true`，按 `parse_hint` 用 `parse_frame(parse_ref="…", row_offset=next_row_offset, max_rows=60)` 继续分页读完，不要拿截断的 `rx_hex` 拼帧或猜字段；
6. 设备主动上报或迟到应答：`serial_read(timeout_ms=500, protocol=7)`（同样默认 `parse_response=true`、`include_rows=true`、`max_rows=40`，返回 `parsed_frames` / `parsed_raw` 与 `parse_hint`）；
7. 完成后 `serial_close()`。

- 桌面端内置 Agent：复用主窗口共享的 `SerialWorker`，打开/关闭会同步顶栏按钮、下拉框、状态标签与连接指示；关闭窗口时自动卸载桌面串口桥。
- 独立 MCP 进程（含 `python mcp_server.py --call`）：使用 `pyserial` 在进程内自行打开端口。若桌面端已占用同一个 COM 口，独立进程会打开失败；请先关闭桌面串口，或直接用桌面内置 AI 助手。
- 国网与南网链路层同形，`serial_send` / `serial_read` 处理国网设备时务必显式传 `protocol=7`，避免自动识别按南网 0 解析。
- `serial_open` / `serial_send` / `serial_close` 属于写操作：桌面 Agent 在「询问」模式下会请求确认，「只读」模式拒绝；`serial_list_ports` / `serial_status` / `serial_read` 为只读。
- 没有 `pyserial`、端口不存在/被占用、发送失败都会返回 `{ok:false,error:"可读中文原因"}`，不抛异常。

### 4.1 桌面 GUI 自动化与档案管理页（Desktop GUI DevTools）

> 仅在桌面端可用：内置 AI 助手标签页，或桌面 exe `--mcp` 启动的桌面进程。独立 `python mcp_server.py` 没有 Qt 界面，调用这些工具会返回 `{ok:false,error:"GUI 未连接…"}`。

**通用 GUI（任意标签页）**

1. `gui_get_state()` 看当前标签页/协议/串口/可见弹窗；`gui_list_tabs()` / `gui_select_tab("档案管理")` 切页；
2. `gui_list_widgets(filter="关键词")` 取控件列表（每项带 `ref`、objectName、文本、值、是否可用/可见），
   弹窗用 `gui_list_widgets(scope="dialogs")`；`gui_inspect_widget(ref)` 看详情；
3. `gui_click(ref)`（或 objectName / `"text:按钮文字"`）点击按钮，`gui_set_value(ref, value)` 改输入/下拉/勾选；
4. `gui_set_protocol(0/7/"南网"/"国网")` 切主协议，`gui_screenshot(path)` 截图。

**档案管理页语义工具（推荐，不弹模态框）**

1. `archive_action("clear_table")` → `archive_add_meter("010203040506")` 建表，或 `archive_import(path)`；`archive_select_rows(all_rows=True)` 勾选；
2. `archive_set_config(copy_count=3, timeout_ms=5000)` 改配置；`archive_set_copy_items(enabled=["645_total_active"])` 选抄读项；
3. `archive_action("add_task")`（南网：自动清旧任务→添加读帧→自动启动）或 `init_task/start_task/pause_task`、`query_node_count/query_node_info/query_version(_detail)`、`copy_test`/`concurrent_copy`（国网）；
4. `archive_wait_idle(timeout_ms=60000)` 等结束，再 `archive_get_state()` 看 `rows[].result/content` 与 `copy_stats`，`archive_get_log()` 看收发日志；
5. 随时 `archive_action("stop_copy")` 停止，`archive_export(path)` 导出。


---

## 5. 组帧（`generate_frame`）速查

流程：`list_frame_commands(protocol)` → `get_frame_command_schema(protocol, command)` →
`generate_frame(protocol, command, params)`。

`list_frame_commands` / `lookup_dictionary` 的 `keyword` 支持中英自然语言与别名（如「国网 CCO 详细版本」「CCO 版本」「CCO version」）并按相关度 + 优先级排序；国网 CCO 详细版本可直接用 `command="240:62"`，默认生成 17 字节模板帧。

`params` 通用约定：

- `params.fields`：`{字段名: 值}`，字段名取自 `get_frame_command_schema`；也可把字段直接写在 `params` 顶层。
- `params.verify`：默认 `true`，生成后会再解析一遍自检，结果在 `verification`（`status` / `frame_type` / `summary`）。
- 返回：`frame_hex`（空格分隔大写 hex）、`frame_bytes`、`command`、`verification`。

各协议 `command` 格式与常用参数：

| 协议 | command 格式 | 示例 | 常用 params |
| --- | --- | --- | --- |
| 0 南网 | DI 4 字节 hex | `"E8000203"`、`"E8 02 04 74"` | `fields`、`src_addr`/`dst_addr`（12 位 hex）、`dir_flag`、`prm`、`add_flag`（0=不带地址域，1=带） |
| 6 DLT645 | `方向:功能码hex` | `"req:11"`、`"rsp:11"`、`"err:11"` | `fields`（如 `{"数据标识 DI":"00010000"}`）、`addr` |
| 7 国网 | `afn:fn`（支持 0x） | `"1:1"`、`"3:1"` | `fields`、`src_addr`、`dst_addr`、`relay_addrs`、`info`（信息域配置覆盖）、`extra_data` |
| 8 698.45 | `APDU类型/子类型` | `"GET-Request/get_normal"`、`"LINK-Request/link_request"` | `fields`、`sa`（在线 hex，含地址特征字节）/`sa_raw`+`sa_len`/`sa_broadcast`、`ca`、`dir_bit`、`prm_bit`、`seg_bit`、`sc_bit`、`func_code` |
| 9 新一代载波 | 测试模式键 / `"link"` | `"loopback"`、`"ext_bitloading_table"`、`"link"` | 模式字段、`msg_port`、`msg_id`、`header`、`ed`、`layer`（app/business/ed/mpdu）；`link` 时按 `LinkFrameConfig` 字段组 MPDU（`msdu_payload` 等） |
| 12 模组化接口 | 模板键 / `"raw"` | `"get_module_info"`、`"raw"` | 模板：`fid`；raw：`data_hex`、`func`、`dir_bit`、`prm`、`fid` |
| 13 依瓦645 | 模板键 / `"custom"` | `"read_dev_type"`、`"custom"` | 模板可传 `addr`；custom 需 `addr` + `mode`（可加 `items` / `body` / `cmd_override`） |
| 14 南网上行 | `"tpl:<序号>"` 或模板名 | `"tpl:0"`、`"读当前数据·正向有功总电能（AFN=0C）"` | `a1`、`a2`、`a3`、`dir_up`、`con`、`pseq`、`bodies`（覆盖模板信息体）、`info`（原始信息体 hex）、`afn` |
| 15 Modbus | 功能码 hex | `"03"`、`"10"`、`"05"` | `mode`（rtu/tcp）、`slave`、`address`、`quantity`、`value`、`values`、`data_hex`、`pdu_hex`（自定义 PDU） |

> 协议 9 的 `link` 组帧示例：先 `generate_frame(9, "loopback")` 拿到应用层帧，再把它的 hex
> 作为 `msdu_payload` 传给 `generate_frame(9, "link", {"msdu_payload": "..."})`，得到完整 MPDU。
>
> 协议 8 的 SA 说明：`sa` 参数是**在线字节序**（含地址特征字节）；更方便的写法是 `sa_raw`（书写序地址）
> + `sa_len`（默认 6），会自动生成特征字节并逆序；广播可用 `sa_broadcast: true`（1 字节 0xAA）。

---

## 6. AI 调用示例（MCP tools/call）

解析一帧（不确定协议时）：

```json
{"name": "parse_frame", "arguments": {"frame_hex": "68 33 00 00 00 00 00 68 11 04 33 33 34 33 E5 16"}}
```

解析一段日志里的全部报文：

```json
{"name": "parse_stream", "arguments": {"text": "<整段日志>", "protocol": 9, "include_rows": false}}
```

组一帧 DLT645 读正向有功总电能：

```json
{
  "name": "generate_frame",
  "arguments": {
    "protocol": 6,
    "command": "req:11",
    "params": {"fields": {"数据标识 DI": "00010000"}, "addr": "000000000033"}
  }
}
```

组一帧 698 读 OI=0x4300 属性 2：

```json
{
  "name": "generate_frame",
  "arguments": {
    "protocol": 8,
    "command": "GET-Request/get_normal",
    "params": {"fields": {"OI": "4300", "属性标识": 2, "索引": 0}, "sa_raw": "000000000001", "sa_len": 6}
  }
}
```

改表地址（645）：

```json
{"name": "replace_frame_address", "arguments": {"frame_hex": "68 33 00 00 00 00 00 68 11 04 33 33 34 33 E5 16", "protocol": 6, "addresses": {"addr": "000000000099"}}}
```


---

## 6.1 测试方案（桌面端「测试方案」页）

桌面端「测试方案」页会把方案自动保存到 `test_plan.json`（开发模式=项目根，安装版=exe 目录）。
MCP 暴露了方案的**读写**与**离线判定**；单次设备收发可用 §4.4 的串口工具，但方案里的多轮循环 / 轮次统计仍由桌面端页面运行：

| 工具 | 说明 |
| --- | --- |
| `get_test_plan(case_id?, include_steps?)` | 读方案：`cases`（id/name/description/enabled/round_count/round_gap_ms/step_count）+ 选中用例的完整 `steps` |
| `save_test_case(name?, steps?, case_id?, description?, round_count?, round_gap_ms?, enabled?, active?, append?)` | 新建/更新用例：不给 `case_id` = 新建；给 id/唯一名称/`"active"` = 更新；`append=true` 追加步骤；`active=true` 切活动用例；原子写回并保留其它用例 |
| `delete_test_case(case_id)` | 删除用例（至少保留一个；删活动用例会自动切换） |
| `evaluate_verdict(frame_hex, protocol, conditions, logic="all")` | 直接按判决条件判一帧响应 |
| `check_test_step(response_hex, step, protocol?, case_id?)` | 用某个步骤核对响应帧：「匹配规则 + 判决条件」→ `passed`（true=通过 / false=不通过 / null=无法判定或忽略） |

**步骤对象字段**（与页面一致，缺省按页面默认值补齐）：

- `name`、`frame_hex`（要发送的帧）、`match_rule`（匹配规则，`XX` 可作通配）、
  `match_mode`（`HEX` / `HEX包含` / `ASCII`）、`timeout_ms`（默认 2000）、
  `send_enabled`、`match_enabled`、`response_frame`（自动应答帧）、`repeat_count`、
  `verdict`（判决条件：`{"logic":"all|any","conditions":[{"group":"地址或#序号","field":"字段名","op":"eq","expected":"值","enabled":true}]}`）。
- 更新已有用例时：步骤里带 `step_id` 可保留原稳定 ID（分支/循环目标依赖它）；不带会分配新 ID。
  推荐流程：`get_test_plan` 读现有步骤 → 修改后整组传回 `save_test_case(case_id=...)`。
- `verdict` 可用运算符：`eq` / `ne` / `contains` / `not_contains` / `regex` / `in` / `not_in` /
  `gt` / `ge` / `lt` / `le` / `exists` / `absent`（也支持中文标签：等于/包含/…）。
  条件问题会在 `save_test_case` 的 `warnings` 里给出（不阻断保存）。

**离线判定的协议范围**：判决基于各协议解析器的结构化 `parse()` 结果。目前 0 南网、6 DLT645、
8 698.45、15 Modbus 支持；7 国网、9 新一代、10/11、12/13/14 等解析器不提供 `parse()`（与桌面端
「测试方案」页同一限制），此时判决返回 `passed=null` / `"无法判定"`，不会冒充通过。
`check_test_step` 不做脚本（python/lua）执行，含脚本的步骤会返回 `script_warning`。

**示例**：

```json
// 读方案概要
{"name": "get_test_plan", "arguments": {"include_steps": false}}

// 新建一个用例（645 读正向有功 + 判决条件）
{"name": "save_test_case", "arguments": {
  "name": "645 抄读用例", "active": true,
  "steps": [{
    "name": "读正向有功",
    "frame_hex": "68 33 00 00 00 00 00 68 11 04 33 33 34 33 E5 16",
    "match_rule": "6833", "match_mode": "HEX包含",
    "verdict": {"logic": "all", "conditions": [
      {"field": "valid", "op": "eq", "expected": "True"},
      {"field": "di_code", "op": "eq", "expected": "02010100"}
    ]}
  }]
}}

// 用步骤 1 核对响应帧（645 实帧）
{"name": "check_test_step", "arguments": {
  "response_hex": "68 00 00 00 00 00 00 68 11 04 33 34 34 35 B5 16",
  "step": 1, "protocol": 6
}}

// 或用内联步骤 + 判决条件核对（不依赖方案文件）
{"name": "evaluate_verdict", "arguments": {
  "frame_hex": "68 00 00 00 00 00 00 68 11 04 33 34 34 35 B5 16",
  "protocol": 6,
  "conditions": [{"field": "valid", "op": "eq", "expected": "True"},
                 {"field": "di_code", "op": "eq", "expected": "02010100"}]
}}
```

> ⚠ 桌面端「测试方案」页若正打开，它内存里持有旧方案、自动保存时可能覆盖 MCP 的修改；
> 通过 MCP 改完方案后请重新加载/重启桌面端。MCP 写文件是原子写（`.tmp` + `os.replace`），
> 损坏的 JSON 会直接报错且不会覆盖原文件。

---

## 7. 常见问题

- **为什么 2/3/4/5/10/11 等协议没有组帧？**
  项目本身只对 0/6/7/8/9/12/13/14 提供组帧（另有本次新增的 15 Modbus 简单组帧）；
  其余协议只支持解析 / 校验 / 提取。`list_frame_commands` 会明确返回不支持。
- **日志多帧怎么选协议？**
  `parse_stream` / `extract_frames` 的 `protocol` 留空会尝试自动猜测；不放心就显式给索引。
  单帧 `parse_frame` 留空也会自动识别（南网/国网同形时默认南网，可传 `default_protocol: 7`）。
- **生成后如何确认帧合法？**
  `generate_frame` 默认会回读自检（`verification.status` 应为 `成功`）；需要逐项校验可再调 `validate_frame`。
- **和桌面版解析结果一致吗？**
  完全一致：`mcp_service` 直接调用桌面版同一套 `protocol_registry` / `parser_registry` / `batch_core` /
  各协议组帧器，没有第二份协议实现。
- **stdout 有横幅会不会影响协议？**
  不会：FastMCP 的横幅与日志写的是 stderr，stdout 只走 MCP 协议帧；想更干净可加 `--no-banner`。
- **客户端里看不到这 54 个工具？**
  用 `python scripts/install_mcp.py --client <你的客户端> --print` 核对 `command`/`args` 是否为真实存在的
  python 与 `mcp_server.py` 绝对路径；确认已 `pip install "fastmcp>=2.0"`，再重启客户端。
- **发给用户的编译版 exe 怎么接 MCP？**
  不用给用户装 Python：让用户在 MCP 客户端里把 `command` 指向 `协议解析工具.exe`，
  `args` 写 `["--mcp"]`（可选 `--no-banner`）；也支持 `--mcp --transport http --port 8765`
  后填 `url`。详见 §3.3，客户端配置模板可直接从本文复制。
- **能操作桌面端「测试方案」页吗？**
  能：`get_test_plan` 读方案/步骤，`save_test_case` / `delete_test_case` 增删改用例（原子写回
  `test_plan.json`），`check_test_step` / `evaluate_verdict` 用匹配规则 + 判决条件离线核对响应帧。
  单次串口收发用 §4.4 的 `serial_*` 工具；方案的多轮循环 / 轮次统计仍需在桌面端页面运行；见 §6.1。
- **Agent 能自己控制串口读设备吗？**
  能：`serial_list_ports` → `serial_status` → `serial_open` → `serial_send` / `serial_read` → `serial_close`。
  桌面端复用主窗口串口并同步顶栏，独立 MCP 进程用 pyserial 自行打开；写操作在询问模式下会确认。
  `serial_send` 默认等待完整帧（`wait_ms=3000`、`quiet_ms=300`），长帧响应自动返回 `parse_ref`，用 `parse_frame(parse_ref=..., row_offset=next_row_offset)` 分页读完。见 §4.4。
- **Agent 拿到解析结果后怎么回复用户？**
  SKILL.md 的「4. 回复展示规范」要求：除非用户明确要原始 JSON，否则把解析结果转成 Markdown 展示——
  单帧解析用「字段 / 原始值 / 解析值 / 说明」表格，校验用「校验项 / 结果 / 期望 / 实际 / 说明」表格，
  组帧给 text 代码块，多帧日志先给总览表，测试方案判决用 ✅/❌ 明细列表；失败/无法判定不得写成通过。
- **Agent 怎么知道这个工具怎么装、怎么用？**
  看仓库内置技能 `SKILL.md`（`.agents/skills/nanwang-mcp/SKILL.md`，同步到 `.claude/skills/`、
  `.codex/skills/` 与 Alma 的 `~/.config/alma/skills/nanwang-mcp/SKILL.md`），里面就是安装步骤 + 工具速查 + 工作流。
