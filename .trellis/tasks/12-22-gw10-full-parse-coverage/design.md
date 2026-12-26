# Design — 协议10 全量解析补齐与 100% 覆盖测试

## 1. 目标与范围

依据 `docs/协议规范版本记录.md` 登记的权威版本（4-2 V6 20260723、4-3 现行版、1.2 检测扩展命令）建立「规范表项 → 代码 → 测试」闭环，补齐协议 10 的解析缺口，并把已定义行为锁定为可回归测试。

**100% 覆盖口径（用户已确认 A）**

- 覆盖 4-2 V6、4-3、1.2 中所有**线格式表项**：帧控制、可变区域、扩展帧控制、MPDU/PB/MAC、MME 报文头/类型/内容、SAT 表、应用层通用头/业务报文、检测扩展命令。
- 覆盖协议 10 解析器内已有的 HDC 1.0 兼容分支。
- 不覆盖纯流程/时序/性能/服务原语/状态转换条件等无线上字段的表（在矩阵末尾单列「不适用解析」清单并给出理由）。
- 每个文档定义的表项必须有：代码位置 + 结构化输出行（或保留/未定义说明）+ 测试断言。`coverage.py` 仅作参考报告，不作硬门禁。

## 2. 模块边界与契约

| 模块 | 职责 | 本任务改动 |
| --- | --- | --- |
| `gw_new_gen_parser.py` | FC/eFC/可变区域、PB/MAC/MSDU、解析级别、应用层入口 | 新增 eFC 表11/13、无线 VF 表17/18/19；`channel` 透传；eFC 偏移贯穿 PB/MAC 定位 |
| `gw_new_gen_mme_parser.py` | 表38/39 管理消息头与 20 个 MMTYPE 内容解析 | 补齐 0x0013 分组请求、0x0014 分组确认（表102-105）；表100/101 逐 bit 展开；修正表38 残留 docstring；审计全部 MMTYPE |
| `gw_new_gen_cmd_payloads.py` | 4-3 应用层 28 个业务报文 + 0x0006 检测扩展命令 | 按 4-3 表3-56 / 1.2 模式审计并补齐缺失字段/方向分支/截断处理 |
| `test/` | 直接 `python test/test_*.py` 运行的回归脚本 | 新增 `test_gw10_full_coverage.py`；扩展 `test_gw_new_gen.py`/`test_gw_ext_cmd.py` |
| `docs/协议规范版本记录.md` | 版本与实现状态台账 | §2.2 状态全部更新为最终状态 |

**行元组契约**

- `parse_to_table` / `gw_new_gen_mme_parser` 返回 7 元组：`(字段, 原始值, 解析值, 说明, byte_start, byte_end, is_child)`；`byte_start/byte_end` 为原输入绝对偏移。
- `gw_new_gen_cmd_payloads._f()` 返回 6 元组，由 `_parse_application_layer` 补第 7 位并加前缀缩进；改动不得破坏该约定。
- 任何新增解析必须对截断输入返回可读的「数据不足/截断」行，不得抛异常。

**当前工作区基线（必须保留）**

- `gw_new_gen_parser.py` / `gw_new_gen_mme_parser.py` / `test/test_gw_new_gen.py` 已有未提交的 V6/FC 修复（表5/7/9/10/12/14/15/16、表3、0x0011/0x0012/0x0015、`_looks_like_fc` FCCS 自证优先等）。后续实现是在此之上的增量，禁止回退。

## 3. 工作流 A：链路层 VF / eFC（`gw_new_gen_parser.py`）

### A1. `channel` 通道选择

- `parse_to_table(frame_bytes, parse_level="auto", channel="plc", frame_type=None, std_version=1, **kwargs)`。
- 协议 10 帧内没有载波/无线标志位（4-2 5.2.2.2/5.2.2.3 是按物理信道分的），因此：
  - `channel="hrf"` → 按无线可变区域解析：dt=0 用表17；dt=1 且帧类型=0 用表18；dt=2 用表19。
  - `channel="plc"` 或 `"auto"` → 维持载波表5/7/14/15/16（`auto` 在协议10不做结构判别，与桌面默认「PLC 载波」一致）。
  - 载波专属的 OFDMA/TDA（dt=1，帧类型2/3）不受 `hrf` 影响，仍按表10/12 解析，并在说明中标注「载波专属」。
- 将 `channel` 从 `parse_to_table` 依次传给 `_parse_fc` → `_parse_fc_vf`。仓库已有 `GWGenGuiParser` 透传 `channel`，不改 GUI 接口。

### A2. 扩展帧控制 eFC（表11/13）

- **触发条件**：`parse_level` ∈ `auto/fc_pb/fc_mac`，`dt==1`（SOF），FC 表7 的帧类型 ∈ `{2: OFDMA, 3: TDA}`，且 `len(data) > 16`。`fc_only` 保持「仅 16 字节 FC」契约，不解析 eFC（避免改变既有调用）。
- **位置**：eFC 固定 16 字节，位于 `offset+16 .. offset+32`；PB/MSDU 起点改为 `offset+32`。
- **布局**：见 `research/v6-wire-tables.md` §2/§3（表11/表13 已逐字节列出）。
- **站点数与启用态**：从 FC VF 的站点数字段（1/2/3 → 2/3/4 站点）计算启用站点；站点0 在 FC，站点1 恒启用，站点2/3 按站点数启用。eFC 固定解析全部 3 个槽位，未启用槽位在说明里标「未启用」；字段偏移不变。
- **CRC**：对 eFC[0:13] 用模块级 `_crc24_mpdu` 计算 CRC-24，与 eFC[13:16] 小端值比较，输出「校验通过/校验失败(计算值0xXXXXXX)」行（与 FCCS 行风格一致）。
- **截断**：`16 < len < 32` 时输出「eFC 数据不足（需16字节，实际N字节）」，不继续解析 PB/MSDU；不抛异常。
- **偏移贯穿**：
  - `_parse_fc` 返回 FC 行 + 可选 eFC 行；`parse_to_table` 计算 `frame_off = 32 if eFC else 16`。
  - `_parse_msdu_from_frame(data, offset, std_version)` 的 `offset` 即 PB 起点，不再硬编码 16；内部 `fc_end = offset`。
  - `fc_src/fc_dst` 定位仍从 `data[4:7]` 读取 FC 字段，不受偏移影响。
  - `_strip_fc_prefix_if_present` 在剥离 FC 时，若识别为 OFDMA/TDA 且剩余 ≥32 字节，同时剥离 eFC（返回偏移 32），保证 `app`/`mac_only`/`pb_only` 的坐标一致。

### A3. 无线可变区域（表17/18/19）

- 在 `_parse_fc_vf` 开头按 `dt`/`frame_type` 与 `channel` 分派；无线分支布局见 `research/v6-wire-tables.md` §4/§5/§6。
- 复用 `_FC_BANDS` 的频段名称；PB 大小映射 `{0:16,1:40,2:72,3:136,4:264,5:520}` 集中为类常量（`_PB_SIZES`），载波/无线共用；TMI/频段说明沿用既有文案口径。
- 无线 MCS 0-6 的有效名暂按 V6 引用 4-1 表47（若 4-1 md 有名称表则复用，否则输出 `MCS n (见4-1表47)`，不伪造）。
- 输出增加「通道」说明行（仅 HRF 时），让用户知道当前按无线表解析；载波模式下输出与现状逐字节一致（除 eFC 外），避免回归。

## 4. 工作流 B：MME 全量（`gw_new_gen_mme_parser.py`）

### B1. 表38 管理消息头

- V6 表38：MMTYPE(2B) + 保留(2B)，`content_off = offset + 4`。代码逻辑已正确；修正 `parse_management_message` 的 docstring 中「保留 1 字节 / offset+3」残留，并统一注释里的表号（旧表42/43 → V6 表38/39）。
- 解析 MMTYPE 行时保留 `0x0008` 的「V6表39标注保留，按定义顺序推断」提示。
- 审计 `MMETYPE_NAMES` 与 `_MME_CONTENT_PARSERS`：补齐后必须 20 个 MMTYPE 全部有内容解析器；保留/未知类型与截断输入返回原始数据行。

### B2. 0x0013 分组请求（表102/103）

- 至少 9 字节：字节0-7 保留（原始 hex），字节8 邻居个数 N；随后每条 3 字节：
  - TEI：bytes0-1 low4，12bit
  - 类型：byte1 bit4（0=组成员，1=候选组代理）
  - 保留：byte1 bits5-7
  - 载波信道质量：byte2 bits0-3
  - 无线信道质量：byte2 bits4-7
- 按 N 循环，数据不足时输出「邻居[i] 数据不足」并停止；循环结束后剩余字节输出「剩余数据」。

### B3. 0x0014 分组确认（表104/105）

- 至少 9 字节：组代理TEI(bytes0-2，24bit 小端)、保留(bytes3-7，40bit 原始 hex)、组员个数(byte8，N)；随后每条 2 字节：
  - TEI：bytes0-1 low4，12bit；保留 byte1 bits4-7。
- 按 N 循环，截断处理同上。

### B4. 表100/101 SAT 逐 bit 展开

- 在 0x0015 的 `_parse_sat_select_table` / `_parse_sat_bitload_table` 中，除保留现有表头/段数行外，逐段输出字段行：
  - 表100：每段 1 字节 8 bit → 列出使用中的子载波组编号（段基址 * 8 + bit 序号）。
  - 表101：每段 1 字节 4 组 × 2bit → 输出 4 个调制名（0 不使用/1 BPSK/2 QPSK/3 16QAM）。
- 段数 = 头字段 + 1（4bit 最大16 / 5bit 最大32）；若实际表字节不足，输出已解析段 + 截断提示。
- 与 `gw_new_gen_cmd_payloads._parse_subcarrier_table/_parse_bitloading_table` 的调制映射保持一致（测试里做一致性断言）。

## 5. 工作流 C：4-3 应用层 + 1.2 检测扩展命令（`gw_new_gen_cmd_payloads.py`）

### C1. 文档-代码-测试矩阵

在 `research/doc-code-test-matrix.md` 生成并维护：

- 4-2 V6：表1-105 中所有线格式表（逐字段/逐枚举）；
- 4-3：表1-56（逐报文 ID × 方向 × 表号）；
- 1.2：测试模式 1-15、模式15 子模式 1-9、各模式数据域。

每行记录：`表号 | 字段/枚举 | 代码位置 | 状态（已实现/需补齐/保留-未定义/不适用解析） | 测试函数/断言`。

### C2. 应用层补齐规则

- 28 个业务 ID 已有分派（`_COMMAND_PARSERS`），逐表核对字段完整性：缺字段补 `_f` 行，方向不同的表（下行/上行）必须分别覆盖，端口 0x11/0x12/0x1A 与安全高 4 位（0x1000/0x2000/0x3000 组合）不得改变分派。
- 保留/未定义枚举：输出 `保留(n)` 或 `0xXX` 原始值，不猜测含义。
- 截断输入：每个解析器对 0~3 字节及中途截断不抛异常，输出「❌ 数据不足」或截断说明。
- 1.2 扩展命令复用 0x0006：逐模式核对字段（模式6 频段切换 0/1/2/4/5/6、模式7 ToneMask、模式8 Option+信道、模式12 PHR_MCS/PSDU_MCS/PbSIZE、模式13 安全测试、模式15 子模式1-9），模式5 的比特加载/子载波表与表101/100 对齐。

## 6. 测试与覆盖策略

- 新增 `test/test_gw10_full_coverage.py`（独立脚本，非 pytest，沿用项目 `check()` + 汇总风格）：
  1. **矩阵守卫**：`MSG_IDS` / `_COMMAND_PARSERS` / `MMETYPE_NAMES` / `_MME_CONTENT_PARSERS` 与文档预期表完全一致；`COVERAGE_MATRIX` 中无「需补齐」遗留。
  2. **FC/eFC**：表11/13 的 3 个站点槽、启用/未启用、CRC 通过/失败、16/20/31/32 字节截断、`fc_only` 不解析 eFC、`auto/fc_pb/fc_mac` 偏移正确。
  3. **无线 VF**：表17/18/19 在 `channel="hrf"` 下的逐字段断言；`channel="plc"`/默认时不串表；表18 保留位跨 byte10-11 的位编号（bit2-7+0）与 PB 块个数、MCS 边界值。
  4. **MME**：20 个 MMTYPE 各至少 1 条正向帧 + 截断 0..N-1 字节不抛异常；0x0008 提示；未知 MMTYPE 原样；表102/103、104/105 多条目与截断；表100/101 逐 bit 展开、最大段数、截断。
  5. **应用层**：28 个报文 ID 正向；方向变体（抄表/注册/升级/查询/台区/分钟采集/多用户聚合等）；安全高 4 位；未知 ID/端口；短数据。
  6. **检测扩展命令**：模式 1-15、模式15 子模式 1-9、保留模式、短数据、模式5 两张表。
  7. **解析级别/入口**：`auto/fc_only/fc_pb/fc_mac/mac_only/pb_only/app` × 代表帧；`_looks_like_fc`、裸 MME 嗅探、`_parse_app_only` 误判回归。
- 现有测试全部保留并通过：`test_gw_new_gen.py`（≥122）、`test_gw10_app_dispatch.py`、`test_gw_ext_cmd.py`、`test_gw_parse_levels.py`、`test_gw_batch_parse.py`、`test_gw_monitor_summary.py`、`test_gw_app_summary_detail.py`、`test_gw_pb_mme_summary.py`。
- 将 `test/test_gw_ext_cmd.py` 与新增 `test/test_gw10_full_coverage.py` 注册进 `release_check.py:CORE_TESTS`（若发现本任务相关脚本遗漏，一并补登记）。
- 验证命令（PowerShell，项目根）：
  - `python test/test_gw_new_gen.py`
  - `python test/test_gw10_full_coverage.py`
  - 上述协议10 其余脚本逐个运行
  - `python release_check.py`
  - 可选参考：`coverage run --branch test/test_gw10_full_coverage.py`（不设门禁）

## 7. 兼容性与回滚

- 默认 `channel="plc"`，载波路径行为除新增 eFC 外不变；`fc_only` 行为不变；协议 11 不改。
- eFC 仅在 FC 帧类型 2/3 且非 `fc_only` 时启用，非 OFDMA/TDA 帧不会走 16 字节偏移。
- 现有未提交改动是基线，不得 `git checkout`/覆盖；每个工作流完成后单独验证，出问题按文件回退本次增量（保留原 V6/FC 修复）。
- MME 表38 修正为「只改注释不改行为」，避免影响既有 4 字节头测试。
- 无线 VF 仅由显式 `channel="hrf"` 触发；旧调用（默认 plc）零回归。

## 8. 开放风险

- 4-1 表47 的 MCS 名称未在本任务权威文档内逐项列出：若 4-1 md 无名称表，MCS 仅输出编号 + 引用说明，不伪造名称。
- 4-3 部分报文存在上下行同 ID 但结构不同，需在矩阵中显式标出并分别测试。
- 真实帧语料有限：新增用例以「构造帧 + 文档表号锚点」为主；真实帧（TMI 日志/既有夹具）做冒烟回归，避免依赖 16MB 大日志导致测试过慢。
