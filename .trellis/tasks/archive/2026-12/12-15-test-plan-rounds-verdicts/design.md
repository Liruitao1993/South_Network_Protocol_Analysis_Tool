# Design：测试方案 —— 多轮次执行与结构化判决条件

## 1. 边界与落点

| 文件 | 动作 | 说明 |
|---|---|---|
| `verdict_engine.py` | **新增**（纯逻辑、无 Qt） | 解析结果扁平化 + 条件求值 + 条件归一化/校验/摘要；可离线单测 |
| `test_plan_widget.py` | 改 | 工具栏轮次控件、轮次状态机、轮次统计面板、`VerdictDialog`、item schema v2、日志前缀、导出接线 |
| `main_gui.py` | 改（极小） | 注入 `set_parse_dict_provider(self._test_plan_parse_dict)`；导出报告传轮次历史 |
| `report/excel_reporter.py` | 改（向后兼容） | `export()` 新增可选参数 `round_history=None`，新增第 4 个 sheet「轮次明细」；原 3 个 sheet 逻辑不变 |
| `test/test_verdict_engine.py` | **新增** | 引擎纯逻辑 + 用户相位帧 golden |
| `test/test_test_plan_rounds.py` | **新增** | offscreen：假串口驱动 轮次/重复/间隔/失败停止/轮次统计 |
| `test/test_test_plan_widget.py` | 改 | 冒烟：新控件存在、判决对话框校验、旧方案兼容 |

不改 `gui_utils.py`（`ZoomableTableWidget` 保持通用）、不改 `theme_settings.py`。

## 2. 数据模型（`test_plan.json` v2）

```json
{
  "version": 2,
  "round_count": 20,
  "round_gap_ms": 0,
  "items": [
    {
      "name": "相位识别",
      "frame_hex": "68 2F 00 … 07 16",
      "match_rule": "68 2F 00 … 07 16",
      "match_mode": "HEX",
      "timeout_ms": 2000,
      "send_enabled": true,
      "match_enabled": true,
      "response_frame": "",
      "persistent": false,
      "is_lua_script": false,
      "script": "",
      "repeat_count": 1,
      "verdict": {
        "logic": "all",
        "conditions": [
          {"enabled": true, "group": "001020108633", "field": "相序类型",
           "op": "eq", "expected": "三相表ABC(正常相序)"}
        ]
      }
    }
  ]
}
```

- 加载：`list`（旧格式）→ `items`；`dict` → 取 `items` + 顶层 `round_count/round_gap_ms`。单条字段逐个 `default` 回填（`repeat_count=1`，`verdict=None`）。
- 兼容 `templates/test_templates.py`（它已支持 `dict["items"]`）与「导入」按钮（同样接受两种形态）。
- 运行态字段（`status/test_result/pass_count/fail_count/match_count`）**不落盘**（与现状一致）。

## 3. 判决引擎（`verdict_engine.py`）

### 3.1 扁平化：任何解析器 dict/list → 行

```python
Row = namedtuple("Row", "path group group_index field value raw")
```

- 叶子判定（**必须按「键全部是元数据」判，不能按「含原始值」判**）：dict 的键集合 ⊆ `LEAF_KEYS = {原始值, 解析值, 十进制, 说明, 整数值, 值}` 且非空 → 叶子；`value` 取 `解析值` > `十进制` > `说明` > `整数值` > `原始值`（首个非空）。
  - 反例（实测南网相位帧）：`相位信息 = {"原始值": "0242", "相序类型": …, "相线特征": …}` —— 含 `原始值` 但**不是叶子**；按「含原始值即叶子」判会把 6 个可判字段整段吞掉。
- 列表项 dict 若含**分组锚点字段**（`ANCHOR_FIELDS = ("从节点地址", "节点地址", "从节点附属节点地址", "通信地址", "地址")`）→ 该组 `group` = 锚点值（优先 `解析值`），`group_index` = 1 起递增；其所有子孙行继承该组。
- 其余 dict 递归；标量直接成行；`path` 形如 `用户数据区.数据标识内容.从节点列表[0].相位信息.相序类型`。
- 同一 `field` 名可在多组重复出现 —— 这正是「多节点各不同」的来源。

用户相位帧（南网 `E8 04 03 0C`）解析结果扁平化后得到 4 组、每组 3 个可判字段：`相序类型/相线标识/模块类型`（另有 `相线特征/规约类型`）。

### 3.2 条件求值

```python
evaluate(conditions, logic, parse_result) -> VerdictResult
VerdictResult(ok: bool|None, passed: int, failed: int, lines: list[str])
```

- `ok=None` 仅用于「无解析结果」（上层据此判失败并写明无法判定）。
- 字段匹配：`row.field == field` 或 `row.path.endswith(field)`（支持写 `相位信息.相序类型`）。
- 分组匹配：空 → 不限；`#N` → `group_index == N`；文本 → 归一化（大写、去空格、去前导 0）后 `==` 或 `in`。
- 命中多行时：`存在/不存在` 与集合/包含类按「存在语义」；`不等于/不包含/不属于` 要求**全部**不满足；数值比较要求全部满足（任一越界即失败）。
- 数值/集合/正则失败给可读原因（`非数值`、`正则非法`），不抛异常。
- 条件归一化：`normalize_conditions(raw)` 丢弃空字段、非法 op 回落 `eq`、`enabled` 缺省 True；`summarize(verdict)` 生成「判决 12 条（AND）」。
- **无副作用、无全局状态**，单帧求值 O(行数 × 条件数)。

## 4. 轮次状态机（`TestPlanWidget`）

```
start → _begin_round(0)
  └ _execute_next(): 跳过 persistent；越界 → _end_round()
        └ _run_attempt(item)  (发送/等待，Lua 走原线程路径)
              ├ 收到帧 & 匹配 & (无判决 | 判决通过) → 通过
              ├ 收到帧 & 匹配 & 判决不通过 → 失败（判决不符）
              └ 超时 → 超时 / 失败 / 延时到
        └ _after_attempt(result):
              append _run_history（轮/项/重复/结果/期望-实际/耗时）
              if result 失败类 and chk_stop_on_fail → _finish_test()
              elif _attempt_index+1 < _attempt_total → 下一次重复（无间隔）
              else → item 本轮结束（本轮结果 = 全部通过 ? 通过 : 失败）→ 索引+1 → _execute_next()
  └ _end_round(): 写汇总日志 + 轮次统计表一行；_round_index+1
        ├ < round_count → round_gap_ms>0 ? 单发 QTimer 等待 : _begin_round(next)
        └ 否则 _finish_test()
```

- 新增状态：`_round_index/_round_total/_attempt_index/_attempt_total/_round_gap_timer/_round_history/_round_stats/_round_started_at`。
- **关键收口**：现有代码在 `_on_frame_received`(2 处)、`_on_test_timeout`、`_run_lua_script`(2 处)、`_on_lua_finished` 各自 `_current_test_index += 1; self._execute_next()` —— 全部改调 `_after_attempt(result)` 一处，避免轮次推进漂移。
- 失败时停止走 `_end_round(aborted=True)` + `_finish_test()`：中止轮也在统计表留一行。
- 收到的帧记 `item["last_rx_hex"]`（运行态、不落盘）；`response_frame` 仍只表示「自动响应帧」，不被覆盖。
- `_round_history` 上限 20000 条（超出丢最旧并记一条 warn），单条 = `{round, item_index, item_name, attempt, attempts, result, elapsed_ms, verdict_lines, tx_hex, rx_hex}`。
- 停止/收尾：`_stop_test` 停 wait 定时器 + 轮间定时器；`_finish_test` 汇总每轮与总计（总通过/失败/成功率、首个失败轮/项）。

## 5. 判决接线（诚实性）

- 页面新注入点：`set_parse_dict_provider(fn)`；`fn(frame_hex: str) -> dict|None`。
  `main_gui._test_plan_parse_dict` 用 `self._get_current_parser().parse(bytes.fromhex(...))`（与单帧页同一分派），异常返回 `None`。
- 判定顺序：匹配规则命中 → 有判决条件 且 provider 可用 → `evaluate`；`ok is None` 或 `ok is False` → `失败`（明细入日志与历史），**不通过**。
- 无判决条件 → 直接通过（现状不变）。
- 判决通过后仍走原有「响应帧自动发送」逻辑（`response_frame`）。

## 6. UI

- 工具栏（开始/停止按钮附近）：`轮次` QSpinBox(1..9999) + `轮间间隔(ms)` QSpinBox(0..600000, 步进 500) + 只读标签 `lbl_round_status`（`第 r/N 轮 · 项 i/M · 重复 k/K`，空闲时 `轮次: N × 每项按各自重复次数`）。
- 「编辑测试项」对话框：`重复次数` QSpinBox(1..999) + 「判决条件…」按钮 + 摘要标签（`判决: 无` / `判决: 5 条（AND）`）。对话框内嵌 `VerdictDialog` 的编辑入口（打开模态子窗）。
- `VerdictDialog`：逻辑下拉（AND/OR）+ 条件表（5 列：启用勾选 / 分组 / 字段 / 运算符 / 期望值）+ 增加/删除/上移下移 + 「粘贴导入」多行文本 + 校验提示；空条件保存 = 关闭判决（`verdict=None`）。
- 轮次统计：`CollapsibleSection("轮次统计", expanded=False, key="test_plan_rounds")`，7 列（轮次/开始/耗时(s)/通过/失败/超时/首个失败项），最大高度 160，带「清空」。折叠状态随主题刷新（`restyle_for_theme` 里重刷勾选样式）。
- 表格：**不加新列**（避免二次加宽）；判决/重复信息在编辑对话框与日志/统计中呈现。

## 7. 报告

`ExcelReporter.export(..., round_history: list[dict]|None = None)`：新增 sheet「轮次明细」= 表头（轮次/项名/重复/结果/耗时 ms/期望-实际）+ 数据行；`round_history` 为空时不生成该 sheet（旧调用零变化）。

## 8. 兼容 / 回滚

- 旧方案：`_auto_load` 仍接受数组；无 `verdict` / `repeat_count` → 1 轮 1 次、仅匹配规则 ⇒ 与今日逐字相同。
- 回滚：删除 `verdict_engine.py` 并还原 `test_plan_widget.py` / `main_gui.py` / `excel_reporter.py` 三处 diff 即回到原状态（无迁移、无落盘结构破坏：v2 文件仍可被旧版忽略 `settings` 键读取？—— 旧版只接受数组，故回滚前需另存旧格式；在 implement.md 中写明「回滚点」）。

## 9. 风险与对策

| 风险 | 对策 |
|---|---|
| 推进逻辑分散（6 处 `+=1`）导致轮/重复计数漂移 | 统一 `_after_attempt()`，并补「2 轮 × 3 重复 = 6 帧」计数断言 |
| 判决把「无解析结果」当通过 | `ok=None` 显式判失败 + 日志「无法判定」，测试覆盖 |
| QComboBox/复选表格挤爆表格高度 | 轮次统计用可折叠 + 上限 160；主表列宽走既有 `_fit_table_layout` |
| v2 落盘破坏旧读取方 | 只在 `test_plan.json` 写 v2，`templates` 与导入均兼容数组/对象；补断言 |
| 主题切换后判决对话框/统计表白底 | 复用全局 QSS + `_apply_table_check_style`，`restyle_for_theme` 里刷新 |
