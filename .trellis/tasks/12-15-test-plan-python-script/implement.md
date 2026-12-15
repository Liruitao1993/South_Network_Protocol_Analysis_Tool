# Implement — Python 脚本测试项

## 阶段 P0：任务与门禁基线

- [ ] `python ./.trellis/scripts/task.py start 12-15-test-plan-python-script`
- [ ] 记基线：`python test/test_test_plan_rounds.py`（71）、`test_verdict_engine.py`（81）、`test_test_plan_widget.py`（50）全绿

## P1：帧桥接单源 + Lua 零回归

- [ ] 新建 `script_frame_bridge.py`：`FrameBridge(wake(), on_raw_data_received(data), wait(timeout_ms)->bytes|None, flush())`
- [ ] `lua_script_engine.py`：删 `LuaEngineBridge` 类体，改 `from script_frame_bridge import FrameBridge as LuaEngineBridge`
- [ ] 验证：`python -m py_compile lua_script_engine.py script_frame_bridge.py`；Lua 相关测试（`test_lua_script`，若有）与 `test_test_plan_widget.py` 绿

## P2：引擎 `python_script_engine.py`

- [ ] `Frame`（`hex/data/text/__str__`）、`ScriptError/ScriptStop/ScriptPass/ScriptFail/ScriptIgnore`
- [ ] `build_namespace(engine)`：SAFE_BUILTINS 白名单、`print=log`、注入 json/re/struct/math/time、API 绑定
- [ ] API：send / wait_for_frame / wait(=sleep) / log / parse / last_frame / pass_case / fail_case / ignore_case / stop / check / get_var / set_var
- [ ] `run()`：包函数执行（失败回落 exec）；捕获 4 类内部异常；异常 → verdict=error + 行号；`finished_signal(str,str)`
- [ ] `request_stop()`：标志 + bridge.wake + `PyThreadState_SetAsyncExc`；watchdog `threading.Timer`
- [ ] `PY_TEMPLATES` 3 条（空 / 发送-等待-解析-判决 / 相位识别四节点）
- [ ] `test/test_python_script_engine.py`（假 worker）：≥25 断言，含沙箱/判决/watchdog/异常行号
- [ ] 验证：`python test/test_python_script_engine.py`

## P3：Widget 接线

- [ ] 常量/coerce：`script_kind`（`coerce_item` / `item_to_dict` / `_derive_nature`）
- [ ] 性质下拉加「Python脚本」；`_apply_script_mode(kind)`；帮助文案与模板按 kind
- [ ] `_run_single_test` 分派 python；`_run_python_script` / `_on_python_finished` / `_on_script_timeout`
- [ ] `script_result_of(verdict)` 单源映射；结果「忽略」；`_after_attempt` 失败集合改 `("失败","超时")`
- [ ] `_end_round` 计「忽略」；`_finish_test` 成功率分母排除忽略
- [ ] `_refresh_table_row`「忽略」配色
- [ ] `test/test_test_plan_python_script.py`（offscreen 假串口）：PASS/FAIL/IGNORE、2 轮×重复3、超时打断、日志前缀、Lua 不回归
- [ ] 验证：`python test/test_test_plan_python_script.py` + `test/test_test_plan_rounds.py`

## P4：收口

- [ ] `AGENTS.md` 新增陷阱（Python 脚本契约：沙箱边界/判决三态/唯一写入点/打断机制）
- [ ] `release_check.py` 登记两个新测试（CORE / GUI）
- [ ] 变异反证（每条必须变红后逐字节还原）：IGNORE→通过映射 / 忽略算失败 / watchdog 不打断 / 沙箱注入 `__import__` / parse 不 JSON 化 / Lua 重复次数被误改
- [ ] 提交自洽校验：`ovnfs new --rev <sha>` → 干净 checkout 跑 `test_python_script_engine.py`、`test_test_plan_python_script.py`、`test_test_plan_rounds.py`
- [ ] `python release_check.py --with-gui`（已知 2 项 HEAD 既有失败：csg_pb_highlight_gui / csg_pbcs_fill_gui）
- [ ] 归档任务；CHANGELOG/APP_VERSION 与并发会话整合（不抢他人 hunk）

## 回滚点

- P1 后：只多一个模块 + import 别名，可直接还原。
- P2 后：引擎与测试独立可用，未改 widget。
- P3 后：widget 改动集中在 `test_plan_widget.py`，`git show HEAD:` 对照逐块回退。
