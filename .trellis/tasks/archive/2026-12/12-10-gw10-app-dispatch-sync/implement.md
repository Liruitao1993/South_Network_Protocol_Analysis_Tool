# 执行计划：协议10 应用层分派同步（D1~D5）

## 0. 前置

- 任务已 `task.py start`（status → in_progress）。
- 基线：先记录改动前协议10 关键输入快照，供改动后对拍（见步骤 1）。

## 1. 基线快照（改代码前执行一次）

```bash
cd /e/python/南网解析工具
PYTHONIOENCODING=utf-8 python - <<'PY'
import gw_new_gen_parser as p
par = p.GWNewGenParser()
cases = {
 "校时_明文": "11 04 00 00 00 00 00 00",              # port 0x11, msg_id 0x0004, ctrl 0
 "校时_完整保护": "11 04 20 00 00 00 00 00",          # msg_id 0x2004
 "表外ID": "11 47 03 00 00 00 00 00",                 # msg_id 0x0347
}
for k, v in cases.items():
    rows = par.parse_to_table(bytes.fromhex(v), parse_level="app")
    print("==", k, "rows=", len(rows))
    for r in rows[:6]:
        print("   ", r[0], "|", r[2])
PY
```

把输出保存到 `/tmp/gw10-baseline.txt`（改后逐条对比，允许的差异见 `design.md §6`）。

## 2. 常量（D1/D4/D5 单一来源）

`gw_new_gen_parser.py` 常量区（`_CRC24_MPDU_FUN` 附近）新增：

- `APP_MSDU_TYPES = frozenset({48, 128})`
- `IPV4_MSDU_TYPES = frozenset({49, 129})`
- `SECURITY_MODES = {0: "明文传输", 1: "数据机密性保护", 2: "数据完整性保护", 3: "数据全面保护"}`
- `MSG_ID_NO_FORMAT_DEFINED = frozenset()`（附注释：协议10 的 28 个有名字业务全部有实现）

## 3. `_looks_like_fc` 抽为函数

- 从 `parse_to_table` 内联定义提取为模块级 `def _looks_like_fc(data: bytes) -> bool`。
- `_strip_fc_prefix_if_present` 内等价判据改为调用它（保持原剥离条件不变：FCCS 校验通过 或 16 字节后为管理消息 或 `_looks_like_fc`）。

## 4. MSDU 类型判据替换（D1）

`_parse_mac_and_msdu`（:862/:866/:1249 相近处）与 `_parse_pb_by_frame_type`（:1249/:1253）：

- `is_app = (msdu_type == 128)` → `is_app = msdu_type in APP_MSDU_TYPES`
- `is_app = (msdu_type == 48)` → 同上
- 末尾 IPv4 分支：`type_name = "IP报文" if msdu_type == 49 else f"MSDU类型{msdu_type}"` → 命中 `IPV4_MSDU_TYPES` 给 `IPv4 报文（暂不展开载荷）`，否则 `MSDU类型{msdu_type}`。

## 5. `_parse_application_layer` 改造（D2/D5）

- 计算 `biz_id = msg_id & 0x0FFF`；`msg_name = self.MSG_IDS.get(biz_id, f"未知(0x{biz_id:03X})")`。
- `security_names` 内联字典 → 模块级 `SECURITY_MODES`。
- 「报文ID」行保持原始值完整 16 位、解析值业务名（**不得改**）。
- 「安全机制」行之后追加：`security != 0` 时 `("  ⚠ 安全保护", f"安全机制={security}", "数据受保护", "报文ID D[15:12]≠0：数据域受保护，按明文解析的字段可能无效", ...)`。
- 再追加 `("  业务报文ID", f"0x{biz_id:03X}", "业务功能低 12 位", "报文ID D[11:0]（剥离安全位后的分派键）", ...)`。
- `parse_command_payload(payload, biz_id, direction, port, offset)`。
- fallback 三分文案（见 `design.md §3`）。

## 6. `app` 级别收口（D3）

- 新增 `_parse_app_only(self, data: bytes, std_version: int) -> List[Tuple]`，`parse_to_table` 的 `app` 分支改为 `return self._parse_app_only(data, std_version)`。
- 实现五段（见 `design.md §4`），其中「强制回退」插入一行 `("解析模式", "", "应用层报文（⚠ 推测解析）", "输入未命中端口/MPDU 判据，按应用层从偏移 0 强制解析，字段可能错位", None, None, False)` 后再解析。

## 7. 回归测试 `test/test_gw10_app_dispatch.py`

文件头：`import _path_setup  # noqa: E402,F401`（必须是这条完整 noqa）。

覆盖（每条打印 check 并可失败计数）：

1. **常量单一来源**：值域 `{48,128}`/`{49,129}`；`SECURITY_MODES` 覆盖 0~3；`MSG_ID_NO_FORMAT_DEFINED` 为空集；源码守卫：`gw_new_gen_parser.py` 内不得出现 `msdu_type == 128` / `== 48` / `== 49` 字面判据。
2. **命名与分派**：`0x0004` 与 `0x2004` / `0x3004` 名称均为「校时」；解析字段逐字段一致（除安全提示行）；`0x0347` → `未识别的业务数据` + 依据文案且不出现假字段。
3. **安全提示**：`0x2004` 出现 `⚠ 安全保护` 且**后续解析仍存在**（行数 > 无提示时的行数，字段未被吞）。
4. **报文ID 语义保持**：`rows` 中「报文ID」行的解析值 == 业务名（非 hex）。
5. **`app` 级别**：完整 MPDU 输入（用 `test/frames` 或构造 16B FC + PB）不被当应用层（出现 FC 字段行）；乱码 4 字节出现 `推测解析`；`len<4` 出现失败行。
6. **摘要不退化**：`main_gui._get_gw_new_gen_summary`（Host 静态调用）对构造的协议10 应用层表仍能取到业务名与 2 个关键字段。
7. **变异反证**（改代码后再跑，确认变红后还原）：
   - 分派改回完整 `msg_id` → 第 6/2 条红；
   - 去掉 `and not _looks_like_fc` → 第 5 条红；
   - 移除安全提示行 → 第 3 条红；
   - `APP_MSDU_TYPES` 只留 48（去掉 128） → 第 1 条红。

## 8. 验证命令

```bash
cd /e/python/南网解析工具
PYTHONIOENCODING=utf-8 python test/test_gw10_app_dispatch.py        # 新增
PYTHONIOENCODING=utf-8 python test/test_gw_new_gen.py               # 44 项
PYTHONIOENCODING=utf-8 python test/test_gw_ext_cmd.py               # 48 项
PYTHONIOENCODING=utf-8 python test/test_gw_app_summary_detail.py    # 42 项
PYTHONIOENCODING=utf-8 python test/test_gw_parse_levels.py
PYTHONIOENCODING=utf-8 python test/test_gw_monitor_summary.py
PYTHONIOENCODING=utf-8 python test/test_frame_corpus.py             # 语料库回归
PYTHONIOENCODING=utf-8 python test/test_parser_fuzz.py              # 12 解析器 fuzz
```

> 若从 cmd 侧批量跑（`bg_run`），必须套一层 pwsh（AGENTS 陷阱 62：`cmd.exe → python` 会让 GUI 测试 fastfail）。

## 9. 文档收尾

- `release_check.py:CORE_TESTS` 增加 `test/test_gw10_app_dispatch.py`。
- `main_gui.py:CHANGELOG` 顶部追加 1.26.37 条目（缺陷 2 条 + 归一 3 条 + 测试项数）。
- `AGENTS.md`：§5.8 解析器说明补「协议10 应用层按低 12 位分派 + 安全提示」；§8 陷阱 47 增加「协议10 同口径」段落，并记「两处 MSDU 分派重复未合并」。
- `README.md` 若涉及协议10 功能描述则同步。

## 10. 提交

- 单 commit，message 形如 `fix(1.26.37): 协议10 应用层按业务ID分派 + 安全模式提示 + MSDU类型单一来源`。
