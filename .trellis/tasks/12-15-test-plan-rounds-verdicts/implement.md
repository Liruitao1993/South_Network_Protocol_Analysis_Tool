# Implement：测试方案 —— 多轮次执行与结构化判决条件

> 顺序实现、每阶段跑该阶段验证命令；阶段之间是回滚点。改 `test_plan_widget.py` 前先读 `.trellis/spec/frontend/index.md` 与 `component-guidelines.md`。

## P0 现状确认（只读）

- [ ] 读 `test_plan_widget.py`：`_on_start_test` / `_execute_next` / `_run_single_test` / `_on_test_timeout` / `_on_frame_received` / `_run_lua_script` / `_on_lua_finished` / `_auto_save` / `_auto_load` / `_on_import` / `_on_export` / `AddTestItemDialog` / `restyle_for_theme`。
- [ ] 读 `report/excel_reporter.py::export`（现有 3 个 sheet）与 `templates/test_templates.py::load_template_from_json`（dict/list 兼容）。
- [ ] 确认 `main_gui._get_current_parser()` 与 `_test_plan_parse_text()` 的分派方式（新 provider 复用）。
- 验证：`python -c "import test_plan_widget"` 无异常。

## P1 判决引擎（新增、零侵入）

- [ ] 新建 `verdict_engine.py`（纯标准库）：
  - `LEAF_KEYS`、`ANCHOR_FIELDS`、`OPS`（中文标签 ↔ key）、`normalize_conditions()`、`validate_conditions()`、`summarize()`
  - `flatten_parse_result(result) -> list[Row]`（叶子/容器判定按 design §3.1）
  - `evaluate(conditions, logic, parse_result) -> VerdictResult(ok, passed, failed, lines)`；无解析结果 `ok=None`
  - 分组匹配 `#N` / 地址文本（归一化去前导零、忽略大小写）
- [ ] 新建 `test/test_verdict_engine.py`（进 `release_check.py` CORE_TESTS）：
  - 用户相位帧 golden：`ProtocolFrameParser().parse()` → 12 条条件全过；改 1 条 → 失败 + 明细点名
  - 叶子判定反例（`相位信息` 不得被当叶子）、`#2` 分组、运算符矩阵（eq/ne/contains/regex/in/gt/exists/absent）
  - `ok=None`（空解析结果）、空条件、非法 op 归一化
- 验证：`python test/test_verdict_engine.py` → FAIL=0；`python -m py_compile verdict_engine.py`
- 回滚点 A：删 `verdict_engine.py` + 测试文件即完全回退。

## P2 数据模型 v2 + 判决接线（仍不改行为，只加字段）

- [ ] `ITEM_DEFAULTS` / `_coerce_item(entry)` 收口：`repeat_count`(1)、`verdict`(None)；`_auto_load`/`_on_import`/`add_item` 全走它。
- [ ] `_auto_save`/`_on_export` 写 v2：`{"version":2, "round_count", "round_gap_ms", "items":[…]}`；`_auto_load` 兼容 list/dict。
- [ ] 页面注入点 `set_parse_dict_provider(fn)`；`main_gui._test_plan_parse_dict()`（按当前协议 `parse`，异常返回 None）在 `TestPlanWidget` 构造处注入。
- [ ] `report/excel_reporter.py::export(..., round_history=None)` 参数留空不生成新 sheet（先只加参数）。
- 验证：`python test/test_test_plan_widget.py`、`python test/test_test_plan_parse_and_contains.py`、`python test/test_test_plan_log_window.py` 全绿；`python -c "from templates.test_templates import load_template_from_json"`。
- 回滚点 B：还原三处 diff（widget/persistence/main_gui/excel 参数）。

## P3 判决判定 + UI 对话框

- [ ] `_judge_verdict(item, received_hex) -> (ok|None, lines)`：provider 取解析 dict → `verdict_engine.evaluate`；异常/None → `ok=None` + 「无法判定：未取得解析结果」。
- [ ] `_on_frame_received` 匹配命中后调用它：`ok is True` → 通过；`ok is False/None` → 失败（日志明细 + `item["response_frame"]` 记录 + 结果文案「失败（判决不符）」）；无 verdict → 原逻辑。
- [ ] `VerdictDialog`（5 列表格 + AND/OR + 增删/上移下移/启用 + 「粘贴导入」+ 校验），`AddTestItemDialog` 加「重复次数」与「判决条件…」+ 摘要标签；表格右键菜单「判决条件…」。
- [ ] 主题：`restyle_for_theme` 里刷新表格勾选样式；对话框用全局 QSS。
- 验证：`python test/test_test_plan_widget.py`（含新增：对话框开关/校验/持久化往返）；`python test/test_verdict_engine.py`；手测日志格式（offscreen 通过 `test_test_plan_rounds.py` 的判决段）。
- 回滚点 C：还原 widget 判决段 + 删 `VerdictDialog`。

## P4 轮次状态机 + 台账

- [ ] 工具栏 `spin_rounds`(1..9999) / `spin_round_gap`(0..600000) / `lbl_round_status`；设置随 v2 落盘并在加载时回填。
- [ ] 状态机：`_begin_round` / `_execute_next` / `_run_attempt`（原 `_run_single_test`）/ `_after_attempt(result)` / `_end_round` / `_enter_round_gap` / `_finish_test`；**所有推进点统一走 `_after_attempt`**（`_on_frame_received` 2 处、`_on_test_timeout`、Lua 2 处、`_on_lua_finished`）。
- [ ] 日志前缀 `[轮 r/N][项 i/M][重复 k/K]`；每轮汇总行；`_run_history`（上限 20000）与 `_round_stats`。
- [ ] 轮次统计：`CollapsibleSection("轮次统计", expanded=False, key="test_plan_rounds")` + 7 列 `QTableWidget`（最大高 160）+ 清空按钮；`restyle_for_theme` 刷新。
- [ ] Excel：`_create_rounds_sheet`（「轮次明细」，`round_history` 非空才生成）；`_on_export_report` 传 `round_history=self._run_history`。
- [ ] `test/test_test_plan_rounds.py`（offscreen，假 SerialWorker）：2 轮 × 重复 3 = 6 次发送；轮间间隔 500ms 生效；失败时停止只 1 轮；判决失败 → 失败；轮次统计 2 行；停止/清理幂等。
- 验证：`python test/test_test_plan_rounds.py` → FAIL=0；`python test/test_test_plan_widget.py`；`python test/test_test_plan_parse_and_contains.py`；`python test/test_test_plan_log_window.py`
- 回滚点 D：还原轮次段（工具栏三控件 + 状态机 + 统计面板 + 报告 sheet）。

## P5 收口

- [ ] `release_check.py` 登记两个新测试（CORE_TESTS：`test_verdict_engine.py`；GUI_TESTS：`test_test_plan_rounds.py`）。
- [ ] `python -m py_compile verdict_engine.py test_plan_widget.py main_gui.py report/excel_reporter.py test/test_verdict_engine.py test/test_test_plan_rounds.py`
- [ ] `PYTHONIOENCODING=utf-8 python release_check.py --with-gui`（目标 PASS=n / FAIL=0 / WARN=0；已知本机 Qt offscreen 退出期噪声按 AGENTS 陷阱 62 判假红）
- [ ] 变异反证（≥3 条，改坏→变红→逐字节还原）：① 叶子判定改回「含原始值即叶子」→ 相位 golden 变红；② 判决上下文 `ok=None` 当通过 → 变红；③ 重复次数固定 1 → 「6 次发送」变红；④ 轮间间隔忽略 → 间隔断言变红。
- [ ] 文档：`main_gui.py:CHANGELOG` 头部新增条目（版本 bump 前先读当前 APP_VERSION，勿凭记忆）+ `BUILD_DATE`；AGENTS.md §8 增补陷阱（判决引擎叶子判定 / 轮次推进收口 / v2 落盘兼容）。
- [ ] 只提交本任务文件（`verdict_engine.py`、`test_plan_widget.py` 的自有 hunk、`main_gui.py` 两处接线、`report/excel_reporter.py`、两个新测试、任务档案），不 `git add -A`（并发会话会改同文件）。
