# 协议10 同步协议11 应用层解析修改

## Goal

把协议11（HDC 1.0）应用层分派的 D1~D5 修改同步到协议10（国网新一代 `gw_new_gen_parser.py`）：MAC 头类型判据单一来源、按业务 ID（低 12 位）分派、`app` 级别收口、fallback 命名与依据两分文案、安全模式非 0 警告行；并补回归测试与文档同步。

## 背景（实测依据）

现场与构造帧实测确认协议10 存在以下缺陷（协议11 已于 1.23.20 修好，协议10 当时未列入范围）：

1. **带安全机制的报文 ID 名字与解析全丢**：报文 ID `0x2004`（高 4 位=完整性保护，低 12 位=`0x004` 校时）在协议10 下解析出「未知(0x2004)」，且业务数据「未解析」——实际应为「校时」并按校时字段展开。协议11 同一报文 ID 能正确显示为「校时」。
2. **表外业务 ID 没有任何依据说明**：`0x0347` 只得到「未解析」，不说明「该业务未在本规范报文 ID 表定义」，现场无法判断是解析器缺陷还是规范未定义。
3. **安全模式非 0 无提示**：数据域受保护时仍按明文解析，字段看似正常实则无效，且没有任何警示行。
4. **MSDU 类型判据硬编码**：`is_app = (msdu_type == 128)` / `(msdu_type == 48)` 分散在 4 处，IPv4 也硬编码 `49`，与协议11 的 `APP_MSDU_TYPES` / `IPV4_MSDU_TYPES` 单一来源不一致。
5. **`app` 级别无收口方法**：协议10 的 `app` 级别逻辑内联在 `parse_to_table`，缺「完整 MPDU 仍走 FC」「强制回退标 ⚠ 推测解析」两条协议11 已固化的口径。

## Requirements

### D1 MAC 头类型判据单一来源
- 新增模块级常量 `APP_MSDU_TYPES = frozenset({48, 128})`（表10 标准头 48、表13 单跳头 128）、`IPV4_MSDU_TYPES = frozenset({49, 129})`。
- 替换 `_parse_mac_and_msdu` / `_parse_pb_by_frame_type` 内 4 处硬编码判据。
- IPv4 分支给出「暂不展开载荷」说明（与协议11 同语义），不展开报文内容。

### D2 按业务 ID（低 12 位）分派
- `biz_id = msg_id & 0x0FFF`；名称查表、`parse_command_payload` 分派、深度解析全部用 `biz_id`。
- 「报文ID」行的**原始值仍显示完整 16 位**（保留安全位可追溯），**解析值仍为业务名**（不得改成裸 hex——批量摘要 `_gw_app_biz_summary` 的协议10 优先 ② 依赖此语义，见 `test/test_gw_app_summary_detail.py:140`）。
- 新增「业务报文ID」行（在「安全机制」行之后、「报文控制字」之前），显示低 12 位业务功能码。

### D3 `app` 级别收口
- 抽出 `_parse_app_only(data, std_version)` 方法，与协议11 同结构的三段：
  1. 通用头判据命中（`data[0] in PORT_NAMES`，或 `len>=4 and data[3]==0 and not looks_like_fc`）→ 从偏移 0 解析应用层；
  2. 输入是完整 MPDU → 剥离 FC 后走管理消息/PB+MAC 路径；
  3. 智能扫描失败 → 强制按应用层解析，并在首行标注 `⚠ 推测解析`。
- `len(data) < 4` 给出可读失败行（不得静默空表）。

### D4 fallback 命名与依据两分
- 命中业务名且实现存在但未命中分支 → `⚠ 未按业务格式解析`（附当前端口）；
- 未命中业务名 → `未识别的业务数据(0xNNN)：未在本规范报文ID表中定义` + 原始数据；
- 新增 `MSG_ID_NO_FORMAT_DEFINED` 常量为空集（协议10 的 28 个有名字业务**全部**有解析实现，实测 `MSG_IDS` 28 键 == `_COMMAND_PARSERS` 28 键；**不得**照抄协议11 的 `{0x0A0,0x0A4}`——那是协议11 的规范事实，用在协议10 是事实错误）。

### D5 安全模式非 0 警告
- 安全机制（报文 ID D[15:12]）非 0 时插入 `  ⚠ 安全保护` 行，说明数据域受保护、按明文解析可能无效；**仍保留后续解析**（不在安全报文上直接空白）。
- 安全机制名称表提升为模块级常量 `SECURITY_MODES`（单一来源，替换 `_parse_application_layer` 内联 `security_names`）。

## Constraints

- 只改协议10（`gw_new_gen_parser.py`）；**不得**改动协议11（`hdc10_parser.py`）与协议9。
- 「报文ID」解析值=业务名 的语义必须保留（批量摘要依赖）。
- 新行名 `⚠ 安全保护` 已在桌面 `main_gui._GW_APP_META_FIELDS`(main_gui.py:3459)、Web `web_utils`(919)、`batch_core`(1380) 黑名单中，**不得移除**；若新增其它元数据行必须两端同步。
- 既有回归不得退化：`test/test_gw_new_gen.py`、`test/test_gw_ext_cmd.py`、`test/test_gw_app_summary_detail.py`、`test/test_gw_parse_levels.py`、`test/test_gw_monitor_summary.py`。
- 解析器不得因协议10 改动而影响协议9/11 的输出（`gw_new_gen_parser.py` 仅被协议10 使用，需确认 `parser_registry` 无交叉）。

## Acceptance Criteria

- [ ] 报文 ID `0x2004`（校时，完整性保护）解析名称为「校时」，业务字段按校时格式展开，并出现 `⚠ 安全保护` 行。
- [ ] 表外业务 ID（如 `0x0347`）输出 `未识别的业务数据(0x347)：未在本规范报文ID表中定义` + 原始数据，不冒充解析。
- [ ] `msg_id & 0x0FFF` 分派：`0x0004` 与 `0x2004` / `0x3004` 得到同一业务解析结果（除安全提示行外逐字段一致）。
- [ ] `APP_MSDU_TYPES` / `IPV4_MSDU_TYPES` 生效：全文件不再出现 `msdu_type == 128` / `== 48` / `== 49` 硬编码判据（源码守卫）。
- [ ] `app` 级别：完整 MPDU 输入仍按 FC 解析（不误当应用层）；非端口、非 MPDU 输入给出 `⚠ 推测解析` 标记；`len<4` 给失败行。
- [ ] 「报文ID」行解析值仍为业务名（`test_gw_app_summary_detail.py:140` 断言保持绿）。
- [ ] 新增回归 `test/test_gw10_app_dispatch.py`（覆盖上述各条 + 变异反证），登记进 `release_check.py:CORE_TESTS`。
- [ ] 全部既有相关测试脚本 RC=0；AGENTS §5.8 / §8 陷阱 47 补充协议10 口径说明，`main_gui.py:CHANGELOG` 追加版本条目。
