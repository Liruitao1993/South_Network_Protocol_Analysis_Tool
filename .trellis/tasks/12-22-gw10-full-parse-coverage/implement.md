# Implement — 协议10 全量解析补齐与 100% 覆盖测试

> 执行顺序按阶段串行：三个工作流都会改 `test/test_gw_new_gen.py` 与 `docs/协议规范版本记录.md`，不并行实施以免冲突。每个阶段结束必须跑对应回归与检查点。

## 0. 基线锁定与矩阵种子

- [x] 记录基线：`python test/test_gw_new_gen.py`（当前 122 通过 / 0 失败）与协议 10 其余测试结果。
- [x] 确认工作区已有未提交的 V6/FC 改动保留不动（`gw_new_gen_parser.py`、`gw_new_gen_mme_parser.py`、`test/test_gw_new_gen.py`、`docs/协议规范版本记录.md`）。
- [x] 创建 `research/doc-code-test-matrix.md`：从 4-2 V6、4-3、1.2 提取全部线格式表（4-2 表1-105；4-3 表1-56；1.2 模式1-15/子模式1-9），按「表号/字段 → 代码位置 → 状态 → 测试」填表；末尾单列「不适用解析」表并写理由。
  - 证据锚点：`research/v6-wire-tables.md`。
  - 状态先用 `已实现 / 需补齐 / 保留-未定义 / 不适用解析` 四类，禁止含糊。
- [x] 将发现的所有缺口按工作流 A/B/C 归类并回填到矩阵。

**验证**：`python test/test_gw_new_gen.py` 通过；矩阵中每个 4-2/4-3/1.2 线格式表至少有一行。

**检查点/回滚**：本阶段只新增 `research/` 文件；若矩阵范围太大，可按表号分段提交，但不得删减 4-2/4-3/1.2 的线格式表。

## 1. 工作流 A — 链路层 eFC / 无线可变区域（`gw_new_gen_parser.py`）

- [x] A1 `channel` 透传：`parse_to_table(..., channel="plc")` → `_parse_fc(..., channel)` → `_parse_fc_vf`；`plc`/`auto` 保持载波，`hrf` 选无线表17/18/19；OFDMA/TDA 仍按载波表10/12。
- [x] A2 eFC 表11/13：
  - [x] 在 FC 解析后、PB/MSDU 前插入 eFC 解析（仅 `auto/fc_pb/fc_mac` 且 dt=1、ftype=2/3、len>16）。
  - [x] 按站点数标启用/未启用；表11（OFDMA）与表13（TDA）逐字段输出，偏移为原输入绝对偏移。
  - [x] CRC-24 校验行（eFC[0:13] vs eFC[13:16] 小端）；截断 16<N<32 输出「eFC 数据不足」。
  - [x] PB/MSDU 起点由 16 改为 32；`_parse_msdu_from_frame` 接收 offset，不再硬编码 16；`_strip_fc_prefix_if_present` 同步剥离 eFC。
  - [x] `fc_only` 仍只解析 16 字节 FC（回归既有 `test_sof_fc_not_misread_as_mme`）。
- [x] A3 无线 VF 表17/18/19：
  - [x] `channel=="hrf"` 时 dt=0 走表17、dt=1/ftype=0 走表18、dt=2 走表19；非 HRF 不串表。
  - [x] 表18 注意保留位跨 byte10 bits2-7 + byte11 bit0；广播 bit1、重传 bit2、加密 bit3、MCS bits4-7；PB 块个数=值+1。
  - [x] PB 大小映射集中常量；MCS 名称若 4-1 md 无表则只输出编号+引用。
- [x] 测试：在 `test/test_gw_new_gen.py` 增加 eFC/无线 VF 用例；在 `test/test_gw10_full_coverage.py` 增加矩阵/截断/偏移/通道用例。

**验证**：`python test/test_gw_new_gen.py`、`python test/test_gw_parse_levels.py`、`python test/test_gw_batch_parse.py`、`python test/test_gw_monitor_summary.py` 全过。

**风险/回滚**：eFC 偏移会影响所有 OFDMA/TDA 帧的 PB 定位；若回归失败，仅回退本阶段对 `gw_new_gen_parser.py` 的增量，保留原 V6/FC 修复。

## 2. 工作流 B — MME 全量（`gw_new_gen_mme_parser.py`）

- [x] B1 修正 `parse_management_message` docstring（表38：MMTYPE 2B + 保留 2B，offset+4）；统一旧表号注释；确认 20 个 MMTYPE 均映射到 `_MME_CONTENT_PARSERS`。
- [x] B2 新增 0x0013 分组请求（表102/103）：8B 保留 + 邻居数 + N×3B 条目（TEI 12b/类型1b/保留3b/载波质量4b/无线质量4b），截断处理。
- [x] B3 新增 0x0014 分组确认（表104/105）：组代理TEI 24b + 保留 40b + 组员数 + N×2B（TEI 12b + 保留 4b），截断处理。
- [x] B4 表100/101 逐 bit 展开：表100 每段8bit列出使用子载波组；表101 每段4×2bit输出调制名；段数=N+1；截断/最大段数测试；与 `gw_new_gen_cmd_payloads` 调制映射一致性断言。
- [x] 审计全部 20 个 MMTYPE 内容解析器：每个至少 1 条正向测试 + 截断不抛异常；保留/未知 MMTYPE 原样输出。
- [x] 测试：扩展 `test/test_gw_new_gen.py`（MME V6 段）与 `test/test_gw10_full_coverage.py`。

**验证**：`python test/test_gw_new_gen.py`、`python test/test_gw10_full_coverage.py`、`python test/test_gw_pb_mme_summary.py` 全过。

**风险/回滚**：表38 只改注释不改行为；分组报文长度大，注意循环边界与数据不足分支。

## 3. 工作流 C — 应用层 + 检测扩展命令（`gw_new_gen_cmd_payloads.py`）

- [x] C1 按矩阵逐报文 ID 审计 4-3 表3-56：
  - [x] 28 个 ID 均有正向字段断言；上下行结构不同者分别测试（抄表0x0001-0003、注册0x0011-0013、确认/否认0x0020、升级0x0030-0x0036、查询站点信息0x0036、台区0x00A1、精准校时0x00A3、分钟采集0x00E2/0x00E3、多用户聚合0x00E5、抄控器0x0040/0x0041 等）。
  - [x] 端口 0x11/0x12/0x1A、安全高 4 位、未知 ID/端口、较短数据均覆盖。
  - [x] 补齐矩阵中标记为「需补齐」的字段/枚举/分支；文档未定义项保持原始 hex + 说明，不伪造。
- [x] C2 1.2 检测扩展命令审计：模式 1-15、模式15 子模式 1-9、保留模式、短数据；模式5 的比特加载/子载波表与 B4 对齐。
- [x] 测试：扩展 `test/test_gw_ext_cmd.py` 与 `test/test_gw10_full_coverage.py`。

**验证**：`python test/test_gw10_app_dispatch.py`、`python test/test_gw_ext_cmd.py`、`python test/test_gw_app_summary_detail.py`、`python test/test_gw10_full_coverage.py` 全过。

**风险/回滚**：28 个解析器共享 `_f`/头解析 helper；逐 ID 改并逐 ID 验证，避免一次大改难以定位。

## 4. 覆盖测试汇总与门禁

- [x] 完成 `test/test_gw10_full_coverage.py` 的 7 类覆盖（矩阵守卫、FC/eFC、无线 VF、MME、应用层、检测扩展命令、解析级别/入口）。
- [x] 将 `test/test_gw_ext_cmd.py` 与 `test/test_gw10_full_coverage.py` 加入 `release_check.py:CORE_TESTS`（检查既有 gw 测试是否有遗漏，一并登记）。
- [x] 更新 `research/doc-code-test-matrix.md`：所有「需补齐」改为「已实现」并填测试函数名；保留项注明「保留/未定义」。
- [x] 更新 `docs/协议规范版本记录.md` §2.2 状态为最终状态（表11/13/17/18/19/100-105 等）。
- [x] 更新 `main_gui.py:CHANGELOG`（如需 bump 版本，按仓库发版流程执行；本任务不强制 bump，若用户未要求发版则只在 CHANGELOG 记录协议10修复）。

**验证**：协议 10 全部测试脚本 + `python test/test_gw10_full_coverage.py` + `python release_check.py` 全绿（PASS/FAIL/WARN 与仓库基线一致，无新增 FAIL/WARN）。

## 5. 最终检查与交付

- [x] 重新跑全部验证命令，并把关键结果写入任务 `progress.md`（若创建）。
- [x] 复查 `git diff`：确认没有回退既有未提交的 V6/FC 改动；确认修改范围限于协议10相关文件与测试/台账。
- [x] 逐条核对 `prd.md` 验收标准 AC1-AC6 与矩阵/测试对应关系。
- [x] 按 Trellis Phase 3 完成 spec 更新；代码提交待用户确认。

## 验证命令清单

```powershell
python test/test_gw_new_gen.py
python test/test_gw10_full_coverage.py
python test/test_gw10_app_dispatch.py
python test/test_gw_ext_cmd.py
python test/test_gw_parse_levels.py
python test/test_gw_batch_parse.py
python test/test_gw_monitor_summary.py
python test/test_gw_app_summary_detail.py
python test/test_gw_pb_mme_summary.py
python release_check.py
```

可选参考（不作门禁）：

```powershell
coverage run --branch test/test_gw10_full_coverage.py
coverage report -m gw_new_gen_parser.py gw_new_gen_mme_parser.py gw_new_gen_cmd_payloads.py
```

## 执行结果（2026-12-23）

- 阶段 0~5 全部完成；`research/doc-code-test-matrix.md` 已覆盖 4-2 表1~150、4-3 表1~56、1.2 表2~5（含「不适用解析」清单），无「需补齐」遗留。
- `python test/test_gw_new_gen.py` → 287 通过 / 0 失败
- `python test/test_gw10_full_coverage.py` → 489 通过 / 0 失败
- `python test/test_gw10_app_dispatch.py` → 45 通过 / 0 失败
- `python test/test_gw_ext_cmd.py` → 205 通过 / 0 失败
- `python test/test_gw_parse_levels.py` → 全部通过
- `python test/test_gw_batch_parse.py` → 全部通过
- `python test/test_gw_monitor_summary.py` → 18 通过 / 0 失败
- `python test/test_gw_app_summary_detail.py` → PASS=44 / FAIL=0
- `python test/test_gw_pb_mme_summary.py` → 13 通过 / 0 失败
- `python release_check.py` → PASS=159 / FAIL=0 / WARN=0（`BUILD_DATE` 已更新至 2026-12-23）。
- 关键修正：4-3 表45/46 冻结时刻按小端 BCD（秒在低位）解析；`mac_only` 下 4 字节单跳头与 MMTYPE=0x0001 撞车时优先按单跳 MAC 头；eFC 截断（16<n<32）无论 FCCS 是否通过都报「数据不足」。
