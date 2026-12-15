# Design — 测试方案「Python 脚本」测试项

## 1. 模块划分

| 模块 | 职责 | 说明 |
|---|---|---|
| `script_frame_bridge.py`（新） | `FrameBridge`：把 `SerialWorker.raw_data_received` 投递到线程安全队列 + `wait(timeout)` | 从 `lua_script_engine.LuaEngineBridge` 抽出，**唯一实现**；`lua_script_engine` 改为 `from script_frame_bridge import FrameBridge as LuaEngineBridge`（对外名字不变，零行为变化） |
| `python_script_engine.py`（新，纯逻辑 + Qt Signal） | `Frame`、`ScriptError/ScriptStop/ScriptVerdict`、`PythonScriptEngine`、`PY_TEMPLATES` | 不 import 任何 widget；解析通过注入回调 |
| `test_plan_widget.py`（改） | 性质下拉 / 编辑对话框 / 执行 / 结果映射 / 轮次统计 / 模板 | 复用既有 `_run_lua_script` 的形状 |

单一来源约束：
- 帧桥接只允许 `script_frame_bridge.py` 一份（Lua/Python 共用）。
- 判决→结果映射只允许 `script_result_of(verdict)` 一份（`"pass"/"fail"/"ignore"` → `"通过"/"失败"/"忽略"`）。
- 日志只走 `_append_log_line`/`_log` 既有唯一写入点（引擎日志经 `log_signal` → `_on_script_log`）。

## 2. PythonScriptEngine

```python
class PythonScriptEngine(QObject):
    log_signal = Signal(str)
    finished_signal = Signal(str, str)   # (verdict: pass|fail|ignore|error, message)

    set_serial_worker(worker)   # 建 FrameBridge（DirectConnection，与 Lua 一致）
    set_test_vars(dict)         # 与 widget 共享可变 dict
    set_parse_provider(fn)      # fn(frame_hex) -> dict|None（widget 的 _parse_dict_provider）
    set_send_log_callback(cb)   # 可选
    set_timeout(sec)            # watchdog 秒数（0=不限）；默认由 widget 传 item.timeout_ms
    request_stop(reason="")     # 置标志 + bridge 唤醒 + PyThreadState_SetAsyncExc 打断
    run(script)                 # 子线程调用；捕获内部异常 → verdict
    is_available() -> True
```

执行细节：
- `run()`：`ns = build_namespace()`，`exec(compile(script, "<test-plan-script>", "exec"), ns)`。
- 内部异常体系：
  - `ScriptStop` → 中止（verdict="fail"，message=原因）
  - `ScriptPass/ScriptFail/ScriptIgnore` → 立即结束（`pass_case` 等抛这些）
  - 其余异常 → verdict="error"（消息含 `类型: 消息` 与脚本行号 `traceback` 末帧行号）
- 返回值：`exec` 的返回值不可靠 → 用 `eval`? 不行。方案：先 `exec`；若脚本最后的顶层表达式是字符串判定，取 `ns.get("__result__")`？更简单可靠：**要求脚本用 `return` 不可行（exec 无 return）**。因此：
  - 支持 `result = "PASS"` 约定？不够直观。
  - 用 `exec` 后再读 `ns["RETURN"]`? 
  - 最佳：把脚本包进函数 `def __script__():\n<缩进脚本>\n`，`return` 生效，然后调用；`return "PASS"` 直接拿返回值。缩进失败时回落 `exec`（无 return，靠 API 判决）。**定：包函数为主，编译失败（缩进/顶层语法）再试原样 exec**。
- watchdog：`threading.Timer(timeout, self.request_stop)`，`run` 结束取消；`request_stop`：
  1. `_stop_requested = True`；`bridge.wake()`；
  2. 若脚本线程存活且非当前线程：`ctypes.pythonapi.PyThreadState_SetAsyncExc(thread_id, ScriptStop)`（异步异常，仅在字节码边界投递；用于死循环 `while True: pass`）。
- 线程安全：引擎只在脚本线程内改自身状态；日志/结果用 Qt Signal 回 GUI。

## 3. 沙箱命名空间

```python
SAFE_BUILTINS = { 白名单：abs/all/any/bool/bytes/bytearray/chr/dict/divmod/enumerate/
  filter/float/format/frozenset/hex/id/int/isinstance/issubclass/iter/len/list/map/max/
  min/next/object/ord/pow/range/repr/reversed/round/set/slice/sorted/str/sum/tuple/zip/
  Exception/ValueError/TypeError/KeyError/IndexError/AttributeError/RuntimeError/StopIteration }
```
- `print = log`（`*args` 转字符串、`end` 忽略/按行）。
- 注入模块对象：`json`、`re`、`struct`、`math`、`time`（`time` 用真模块，但 `time.sleep` 不检查停止 → 也提供 `sleep()` 走可打断实现；文档建议用 `sleep`）。
- **不注入**：`__import__`、`open`、`eval`、`exec`、`compile`、`globals`、`locals`、`vars`、`getattr`（`getattr` 可绕过？`getattr(obj,'__class__')` 能爬到 object；仍能通过类定义 `class X: pass; X.__mro__`？不给 `object`? 需要 object 做基类。现实中无法完全封堵：文档明确「防误用，不防恶意」）。
- 判定：`exec(..., {"__builtins__": SAFE_BUILTINS, **api})`（`__builtins__` 传 dict 即隔离真实 builtins）。

## 4. 解析

`parse(frame)`：
1. 取 `frame.hex`（去空格）；
2. `parse_provider(hex)` → dict|None；
3. 递归 `_json_safe`：`bytes→hex 串`、`dict/list/tuple` 递归、其他原样；返回 dict。
4. provider 缺失 / None / 非 dict ⇒ 抛 `ScriptError("无法解析：未注入解析器/解析失败")`。

## 5. Widget 集成

### 数据模型
- 新字段 `script_kind: "" | "lua" | "python"`；`is_lua_script` 保留（`script_kind=="lua"` 时 True，旧文件兼容）。
- `coerce_item`：`script_kind = entry.get("script_kind") or ("lua" if entry.get("is_lua_script") else "")`。
- `item_to_dict` 追加 `script_kind`（导出/落盘）。
- `_derive_nature`：`script_kind=="lua"→"Lua脚本"`、`"python"→"Python脚本"`。

### 编辑对话框
- 性质下拉加「Python脚本」；`_apply_nature` 统一按 `script_kind` 调 `_apply_script_mode(kind)`（Lua 老方法保留为薄包装）。
- 脚本区高度/字体/Vim 模式复用；帮助文案与模板按钮按 kind 切换（`PY_TEMPLATES` / `LUA_TEMPLATES`）。
- `_on_ok`：写 `script_kind`、`script`、`is_lua_script=(kind=="lua")`。

### 执行
- `_run_single_test` 分派：`script_kind=="lua"` → `_run_lua_script`；`=="python"` → `_run_python_script`。
- `_run_python_script(row, item)`：建引擎、注入 worker/test_vars/parse_provider/log 回调；连接 `log_signal`→`_on_script_log`、`finished_signal`→`_on_python_finished(row, verdict, msg)`；`self._wait_timer.start(item.timeout_ms)` 触发 `_on_script_timeout`（request_stop），脚本跑在 `threading.Thread(daemon=True)`。
- `_on_python_finished`：停 timer、断开 timeout 槽、同步 vars、`_after_attempt(result)`，并把 verdict/msg 写日志与 `item["last_verdict"]`。
- `_execute_next`：`_attempt_total = 1 if script_kind=="lua" else repeat_count`（Python 吃重复）。

### 结果与轮次
- 新增结果串「忽略」。`_after_attempt`：`failed = result in ("失败","超时")`（忽略不算失败）；日志与历史照记。
- `_end_round` counts 增加 `忽略`；汇总日志 `通过 x · 失败 y · 超时 z · 忽略 w`；统计表列不变，「通过」列不含忽略。
- `_finish_test` 成功率分母排除忽略：`(通过+延时到) / max(1, 总执行 - 忽略)`，日志写明。
- `_refresh_table_row` 给「忽略」一个中性配色（灰/橙）。

## 6. 风险与取舍

| 风险 | 处置 |
|---|---|
| `exec` 沙箱可被 `__subclasses__` 绕过 | 文档明写「防误用不防恶意」；不选子进程是用户决定 |
| `PyThreadState_SetAsyncExc` 只在字节码边界投递，C 阻塞（`time.sleep`/`serial.read`）期间不生效 | 阻塞 API 全部可被 `bridge.wake()` 唤醒；`sleep` 用 `Event.wait` 分段；watchdog 仅用于死循环 |
| 子线程里直接 emit 日志/结果 | 只 emit Qt Signal（跨线程安全），不碰 widget |
| `exec` 包函数导致脚本缩进敏感 | 编译失败回落原样 `exec`，并在日志说明「顶层 return 不可用」 |
| 旧方案/旧 Lua 行为漂移 | `is_lua_script` 兼容保留；Lua 路径代码不动，仅桥接类改 import 别名 |

## 7. 测试策略

- `test/test_python_script_engine.py`（纯逻辑，假 worker）：命名空间白名单（无 import/open）、send 校验、wait 超时/收到、parse JSON 安全、判决四态、return 判决、异常行号、watchdog 打断死循环、vars 共享、日志回调。
- `test/test_test_plan_python_script.py`（offscreen，假串口）：PASS/FAIL/IGNORE 映射与后续项继续、2 轮 × 重复 3 = 6 次执行、超时打断、日志前缀、旧 Lua 项不回归、编辑对话框性质/模板切换。
- 回归：`test_test_plan_rounds.py`(71)、`test_test_plan_widget.py`(50)、`test_verdict_engine.py`(81)、`test_test_plan_parse_and_contains.py`、`test_test_plan_log_window.py` + `release_check --with-gui`。
- 变异反证：判决映射写错（IGNORE→通过）、忽略当失败、watchdog 不打断、沙箱注入 `__import__`、parse 不 JSON 化。
