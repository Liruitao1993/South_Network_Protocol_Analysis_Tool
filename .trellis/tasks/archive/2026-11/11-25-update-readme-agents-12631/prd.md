# 更新 README 与 AGENTS 对齐 1.26.31 现状

## Goal

把 `README.md` / `README.en.md` / `AGENTS.md` 三份对外与对内文档，同步到当前代码事实（`main_gui.py:APP_VERSION = "1.26.31"`，`protocol_registry.py` 共 16 条 `ProtocolSpec`，索引 0–15）。

## 根因 / 背景

文档长期滞后于代码演进，累积出以下**可核实的具体偏差**：

| 位置 | 原内容 | 代码事实 |
| --- | --- | --- |
| README 徽章 / 正文 ×3 处 | `protocols-15` / 「15 种协议」 | `protocol_registry._PROTOS` 16 条（新增 Modbus 索引 15） |
| README 功能表「多端」 | 「PySide6 GUI、Textual TUI、NiceGUI Web、实验性 Reflex Web」 | TUI / NiceGUI 已于 2026-08-17 移除，仓库无对应文件 |
| README 功能表 | 缺「生产测试架」「收发机控制」 | `production_testbench_widget.py`（1.23.88）、`splc_transceiver_widget.py`（1.26.26）均常驻 |
| README 功能表「查询与档案」 | 只有 DI/AFN/OBIS 等 | 另有 依瓦 DI / Modbus 寄存器 / 南网上行 DI；档案页已支持点抄/并发抄表 + 抄读数据项 |
| README 协议表脚注 | 「13/14/15 仅主程序；Web 支持 0–10」 | Web 实际支持 0–11 与 13（`reflex_web.py` 协议选项列表） |
| README.en 协议表 | 缺索引 15 | 同上 |
| README.en 说明行 | 「15 protocols」 | 16 |
| AGENTS §1 | 「现 `1.23.77`」「共 15 种」 | 1.26.31 / 16 种 |
| AGENTS §3 目录注释 | `current_protocol 硬编码索引(0~10)` | 0~15 |
| AGENTS §5 | 缺依瓦定制645（13）、Modbus（15）两节 | 两个协议各有完整模块族与测试 |
| AGENTS §6 Tab 可见性 | 组帧/预设只写 0/6/7/8；缺 9/12/13/14 | 注册表实际 8 个协议有 `frame_gen_mode` |
| AGENTS §6 查询页 | 无 `lookup_kind` 分派清单 | 16 个 `lookup_kind` 值 |
| AGENTS §10 变更日志 | 最新为 1.26.26 | `main_gui.CHANGELOG` 已到 1.26.31 |

## Requirements

1. **只改文档，不改代码**（本次不涉及任何 `.py` 逻辑变更）。
2. 所有数字（协议数、索引范围、Web 覆盖）必须以 `protocol_registry.py` / `reflex_web/reflex_web/reflex_web.py` 为准，**不得凭 CHANGELOG 推测**。
3. AGENTS §5 新增两节须遵守既有体例（协议/帧格式/单源约定/容错/组帧/回归），且把「文档缺陷」显式标注（依瓦 D1 写模式命令码缺失、D2 DI 字节序歧义、D3 ±0x33 自相矛盾；Modbus「未选寄存器列表时按通用解析，绝不假装知道品牌含义」）。
4. AGENTS §10 补 1.26.27~1.26.31 摘要，并声明「不再逐版复制 CHANGELOG」，避免下次继续累积偏差。
5. 不改动与本次无关的历史条目；不新增版本号硬编码（AGENTS 里提示以 `APP_VERSION` 为准）。

## Acceptance Criteria

- [x] 三份文档中不再出现 `15 种` / `protocols-15` / `15 protocols` / `Textual TUI` / `NiceGUI Web` / `0–10` 等过期表述（脚本核验计数为 0）
- [x] README / README.en 协议表均为 16 行（索引 0–15），字段齐全
- [x] AGENTS §1 版本号与协议数为 1.26.31 / 16 种
- [x] AGENTS §5 新增 §5.12 依瓦定制645、§5.13 Modbus，均含单源模块、关键字节序/校验、已知文档缺陷、回归测试清单
- [x] AGENTS §6 组帧/预设清单覆盖 0/6/7/8/9/12/13/14，并说明 `frame_gen_mode` 与 `preset_mode` 判据分离
- [x] AGENTS §10 含 1.26.27~1.26.31 五条摘要
- [x] `python release_check.py` 结果 `PASS=150 FAIL=0`（唯一 WARN 是 `BUILD_DATE 非今天`，属发版时才更新的既有检查，与本次无关）

## 实现位置

- `README.md`：徽章、导语、协议表脚注、功能一览表（组帧/协议测试/新增两行/查询与档案/多端）
- `README.en.md`：`16 protocols`、协议表补索引 15、Web 覆盖说明
- `AGENTS.md`：
  - §1 概览（版本号 + 协议数 + 索引范围）
  - §3 目录树 `current_protocol` 注释
  - 协议覆盖差异长引用块（首句补 Web 覆盖 0–11、13）
  - §5 新增 §5.12 / §5.13
  - §6 Tab 可见性（组帧/预设、查询页 `lookup_kind` 清单）
  - §7 内 `parse_level` 透传说明去掉已移除的 TUI
  - §10 变更日志补 1.26.27~1.26.31
