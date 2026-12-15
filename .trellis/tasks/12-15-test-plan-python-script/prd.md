# PRD — 测试方案「Python 脚本」测试项

## 背景与目标

测试方案页已有「Lua 脚本」项（`lua_script_engine.py`），但 Lua 对熟悉 Python 的维护者门槛高、也拿不到解析器结构化结果。
本任务新增 **Python 脚本** 测试项：脚本内可直接发送、阻塞等帧、调用解析器拿 JSON、判定 PASS/FAIL/IGNORE、延时，
用于写任意测试流程（例：相位识别四节点逐项判定）。

定位：**工具自用脚本**，沙箱只做「防误用」（禁 `import`/`open`），不承诺抗恶意代码（那需要子进程，本任务不做）。

## API 契约（脚本内可见）

`Frame` 对象：`frame.hex`（大写空格分隔）、`frame.data`（bytes）、`frame.text`、`str(frame) == hex`。

| API | 语义 |
|---|---|
| `send(frame) -> bool` | 接受 `"68 … 16"`、`bytes`、`Frame`；串口未开/非法 hex 抛 `ScriptError`（或返回 False？定：抛错，便于脚本 fail_case） |
| `wait_for_frame(timeout_ms=2000) -> Frame \| None` | 阻塞等下一帧原始数据；超时返回 None；停止标志置位时抛 `ScriptStop` |
| `wait(ms)` / `sleep(ms)` | 延时（毫秒），期间可被停止打断 |
| `log(msg)` / `print(...)` | 写测试日志（唯一写入点，自动保存同源） |
| `parse(frame) -> dict` | 调当前协议解析器，返回 JSON 安全 dict（bytes→hex 串）；解析失败/无 provider 抛 `ScriptError` |
| `last_frame() -> Frame \| None` | 最近收到的帧 |
| `pass_case(reason="")` / `fail_case(reason)` / `ignore_case(reason="")` | 立即判定并结束脚本（抛内部异常） |
| `stop(reason="")` | 主动中止（按失败处理） |
| `check(cond, reason)` | `cond` 为假 ⇒ `fail_case(reason)` |
| `get_var(name)` / `set_var(name, value)` | 跨项/跨轮共享测试变量（与 Lua 同一份） |
| 可用模块 | `json`、`re`、`struct`、`math`、`time`（无 `import` 能力，模块以对象注入） |

脚本收尾也可 `return "PASS" / "FAIL" / "IGNORE"`（大小写不敏感）；**既没调用判决 API 也没返回值 ⇒ 失败**（不冒充通过）。

## 功能需求

- **FR-1 测试项类型**：性质下拉新增「Python脚本」；编辑对话框的脚本编辑区（含 Vim 模式）、模板、帮助文案按脚本类型切换；旧方案文件（只有 `is_lua_script`）行为不变。
- **FR-2 执行**：脚本在**子线程**执行（与 Lua 一致）；`item.timeout_ms` 作为脚本最长执行时间（默认 60000），到点 `request_stop()` 并**真正打断**阻塞等待与死循环（`PyThreadState_SetAsyncExc`），日志说明。
- **FR-3 判决结果**：PASS→「通过」、FAIL→「失败」、IGNORE→「忽略」；**忽略不计失败、不停止整表**（按「失败时停止」关闭处理），继续下一项；轮次统计与日志单独计「忽略」。
- **FR-4 解析**：`parse()` 复用主窗口注入的 `_test_plan_parse_dict`（当前协议），结果 JSON 安全（`json.dumps` 可用）；解析不可用必须抛错给脚本，脚本可捕获后 `fail_case`。
- **FR-5 轮次**：Python 脚本项吃「整表 N 轮」与自身「重复次数」（每次重复=整段脚本重跑）；Lua 项保持每轮 1 次（不回归）。
- **FR-6 日志**：脚本 API 的 send/wait/timeout/判决都写日志；失败时给脚本行号与异常类型；停止/超时也写。
- **FR-7 模板**：内置 3 个 Python 模板（空脚本 / 发送-等待-解析-判决 / 相位识别四节点判定）。
- **FR-8 沙箱**：无 `import`/`open`/`os`/`sys`/`subprocess`；`__builtins__` 只含安全白名单；`print` 重定向到日志；`eval/exec/compile` 不注入。

## 非目标

- 不做子进程沙箱、不做网络/文件 IO、不做异步回调式收发（阻塞式为主）。
- 不改 Lua 引擎的对外行为（只把它内部的帧桥接抽成共享模块）。

## 验收标准

1. 相位帧脚本：send → wait → `parse()` → 判 4 节点相位/相线/模块类型 → PASS，日志逐条；改错一条 → FAIL 且日志点名。
2. FAIL 停止该项并继续下一项（未勾「失败时停止」）；IGNORE 记「忽略」且下一项照跑。
3. 整表 2 轮 × 重复 3：脚本执行 6 次，轮次统计 2 行，日志带 `[轮 r/N][项 i/M][重复 k/K]`。
4. `item.timeout_ms` 到点：阻塞 `wait_for_frame` 被打断，结果「失败（脚本超时）」，进程不挂。
5. 沙箱：`import os` 抛 `NameError`/`ScriptError`；`open()` 抛 `NameError`；`print` 出现在测试日志。
6. `parse()` 结果可 `json.dumps`；无 provider 时抛可读错误。
7. Lua 项、普通帧项、旧方案文件行为逐字不变（既有 4 套测试全绿）。
