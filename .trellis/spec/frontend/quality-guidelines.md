# Quality Guidelines

> 本项目实际执行的质量口径。权威细节见仓库根 `AGENTS.md`（§7 测试、§8 陷阱、§9 开发原则）。

---

## Overview

- 无 pytest/unittest 框架：`test/*.py` 是独立脚本，直接 `python test/xxx.py` 跑，退出码即结果。
- 测试必须放在 `test/` 下，文件头必须有 `import _path_setup  # noqa: E402,F401`（**F401 也要抑制**，否则
  `ruff check --fix` 会删掉这一行并让测试 `ModuleNotFoundError`）。
- 解析器改动必须在 `release_check.py` 的 `CORE_TESTS` 登记（GUI 相关登 `GUI_TESTS`），
  `python release_check.py` 是发版门禁。
- 静态分析只采信项目 `ruff.toml`（仅 pyflakes `F` 规则，`quote-style="preserve"`）；
  `.pi-lens.json` 关闭自动格式化与自动修复，**任何批量重排都会被拒收**（见 AGENTS 陷阱 46）。

---

## Forbidden Patterns

- **禁止把常量判据散落在分支里**：同一条协议判据（MSDU 类型、安全机制、报文ID 分派位宽等）
  只能有一个模块级常量/函数来源。反例：`is_app = (msdu_type == 128)` 在多处硬编码 ——
  协议11 已改为 `APP_MSDU_TYPES` 时协议10 仍是硬编码，导致同族协议口径漂移（1.26.37 实测）。
- **禁止照抄另一个协议的「事实」**：如协议11 的 `MSG_ID_NO_FORMAT_DEFINED = {0x0A0, 0x0A4}`
  不适用于协议10（协议10 的 28 个有名字业务全部有实现 ⇒ 该集合为空）。依据必须在本协议内成立，
  并给出可复核证据（如「`MSG_IDS` 键集 == `_COMMAND_PARSERS` 键集」）。
- **禁止「有校验不过就不解析」**：结构/校验不符时仍须输出可解析字段 + 醒目 `⚠` 行（AGENTS 陷阱 23/49）。
- **禁止在测试文件与产品模块同名**（`test/test_plan_widget.py` 曾与产品模块同名导致 `sys.path` 抢解析）。
- **禁止用 `setFixedWidth` 给带文字的按钮定宽**（字号可配置，必裁字，见 AGENTS 陷阱 63）。

## Required Patterns

- **单一来源常量 + 源码守卫**：新增常量后，测试里要有「源码不再出现硬编码字面判据」的断言
  （示例：`msdu_type == 48/128/49` 不得出现在 `gw_new_gen_parser.py`）。
- **同一逻辑跨协议/跨端同步时，逐字段对齐**：协议10 ↔ 协议11、桌面 ↔ Web 的同一段逻辑
  要么共享实现，要么两端同规则 + 对拍断言（AGENTS 陷阱 31/44）。
- **诚实性优先**：解析器不得把「没证据」写成成功。表外业务 ID 必须给出「未在本规范…定义」这类依据文案，
  而不是只给「未解析」；安全模式非 0 时必须显式提示「按明文解析的字段可能无效」。
- **保留可追溯性**：分派键（如报文ID 低 12 位）改变时，原始值列仍显示完整 16 位。
- 解析器改动优先改「加法」（新增行/常量），少改既有条件表达式（AGENTS 陷阱 41/§5.6）。

## Testing Requirements

- 每个修复/同步必须有**独立回归脚本**，断言要能区分「修复前/修复后」的精确文案与行数。
- **必须做变异反证**：把产品代码临时改回缺陷形态（≥3 条不同变异），确认测试确实变红，再还原并逐字节核对。
- **基线对拍**：改前后跑同一组输入并 diff，明确列出「允许变化的行」，其余必须逐字符一致。
- 既有相邻套件必须复跑（协议10：`test_gw_new_gen` / `test_gw_ext_cmd` / `test_gw_app_summary_detail` /
  `test_gw_parse_levels` / `test_gw_monitor_summary` / `test_frame_corpus` / `test_parser_fuzz`）。
- 从 cmd 侧批量跑测试必须套一层 pwsh（AGENTS 陷阱 62：`cmd.exe → python` 会让 GUI 测试 0xC0000409 假红）。

## Code Review Checklist

- [ ] 改动是否只落在声明的文件范围内（同族协议/Web 端是否被意外影响）？
- [ ] 新判据是否单一来源？是否留下硬编码副本？
- [ ] 新文案的依据是否在本协议规范内成立（不是从别的协议照抄）？
- [ ] 是否新增了消费方依赖的行名/列语义？（如批量摘要依赖「报文ID」解析值 = 业务名）
- [ ] 回归脚本是否登记进 `release_check.py`，且变异反证确实变红？
- [ ] 静态告警是否为本次引入？既有告警（PySide6 类型误报等）**不得**借机重构（AGENTS 陷阱 45/71）。
