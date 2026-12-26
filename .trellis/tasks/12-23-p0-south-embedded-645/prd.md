# 协议0内嵌645解析与识别P0修复（未启动积压）

> 状态：`planning`（仅完成审查与方案，尚未修改任何协议0业务代码）。
> 2026-12-23 用户优先切到「协议6 批量从日志抽 DLT645 帧」任务（已完成交付），本任务保留供后续择机启动。

## Goal

修复协议0内嵌645在转发业务码、组合多帧、1B/2B长度嗅探、外层CS异常展示、内层协议识别优先级与单帧/批量/测试方案入口的一致性缺陷。**本轮范围不含档案状态机**。

## Requirements（已实测复现的 P0 根因与方向）

- **R1 `fwd=1` 业务代码重复计入导致偏移 None**：
  - 根因：`protocol_parser.py:1331-1349` 同时输出 `业务代码`(1B，推进 `sub_offset`)、`报文内容`（含业务码字节），`:342-356` 纯字符串长度又含业务码 → `报文内容` 偏移变 `(None, None)`；`nested_frame_detect.py:53` 关键字不含 `报文有效内容`。
  - 后果：`fwd=1` 批量摘要丢 DI、批量详情双击 `报文内容` 按协议0乱解、单帧表格双击 `报文内容` 无反应。
  - 最小安全方向：保持 `parse()` 中 `报文内容` 原值不动以兼容既有 dict 契约，用相对内容偏移（`content["_spans"]`，渲染时跳过 `_` 前缀键）给 `报文内容`/`报文有效内容` 赋精确字节区间，并让 `ITEM_ROW_KEYWORDS` / `is_payload_field_name` 认 `报文有效内容`。
- **R2 `embedded_frames` 短字段偏移回溯与批量双击误触**：
  - 根因：`embedded_frames` 在非 `payload_like` 行 `own` 为 None（短字段 <8B）时仍调 `cell_frame_bytes` 做偏移切片/邻近找 `68`（与 docstring 相反）；实测 12B 无载荷查询帧后紧跟独立 645 帧时被误报为「内嵌报文」。
  - 批量详情 `row_meta` 塞满整行 4 列且双击不筛字段名 → 双击 1B「报文长度」也弹内嵌 645。
  - 方向：非候选行只用完整 `own` 文本、绝不回退偏移切片；双击仅在字段名为候选字段或单元格自身文本即可自证为内层帧时触发（保留 `test_nested_frame_detect.py` 中 col 0 为 None 的合成行兼容）。
- **R3 1B/2B 长度嗅探硬切 2B 吞 `0x68` + PLUZ 固定 2B 兼容不全**：
  - `E8020201`/`E8050501` 在 `data[p]+固定头 != len(data)`（截断或尾随）时盲切 2B，把内层 `68` 并入长度域（实测 `报文长度` 变 26640、`报文内容` 丢 `68`）。
  - 数学事实：`L1_exact` 与 `L2_exact` 互斥（不可能同时成立）。先按严格长度自洽（1B 精确优先），都不自洽时按 D4 / 下一个字节是否 `68/7E` 佐证选宽，仍不定用默认 1B（多播等 `test_nw_lcmi.py` 已锁定的 D4 规则优先，**多播 D4=0 保持 1B 不改**）并在 `报文长度.说明` 写明确截断/长度不符提示，绝不盲切 2B。
  - `E8050502` 补 PLUZ 2B 长度自洽分支（13 文档 1B 默认不变）；`E8040205` 补 D4 长度位与列表字段偏移推进；补 `EA 04 22 01` / `EA 03 22 01`（固定 2B 长度 + 报文内容）解析分支。
- **R4 外层 CS/结束符错丢全部字段**：
  - 当前 `parse_to_table:60-65` 遇 `解析状态=="失败"` 只返回 2 行；645 早已对齐为「CS 错仍完整展示字段」。
  - 安全兼容方案：`parse(..., verify=True)` 默认状态语义不变（CS 错仍记 `失败`，档案等 `parse()` 调用方不受影响，也满足 `test_wakeup_fe_prefix.py` 外层 FE 仍带 `❌` 的护栏）；`parse_to_table` 不再 early-return 清空字段，改为输出全部已解析字段 + 首行 `❌ 解析失败`（`item[3]` 放错误信息，批量 `batch_parse_worker` 仍判失败且失败摘要与旧版逐字一致）+ 末尾 `原始数据` 行。支持 `parse_to_table(..., verify=False)` 把横幅降级为 `⚠` 并加入 `TOLERANT_PARSE_PROTOCOLS`（0 加入）。
  - 同时修：截断时在 `_parse_user_data` 之后再判长度不足（尽力保留已收字段）、`length < 6` 防负索引、CS/结束符偏移越界时给 `None`、结束符偏移按 `L-1`（非 `frame_len-1`）、尾随字节在长度域说明提示、`parse_to_table` 循环跳过 `_` 私有键。
- **R5 `detect_frame_protocol` 判序与依瓦判别**：
  - 依瓦 12bit `yw_total = L + 12 + 256*(C&0x0F)`；当 `C` 为 `0x10/0x20/0x30/0x40`（恰为 `yw645_wire.MODE_NAMES` 四个文档模式，且均不在标准 `dlt645_data_codec.FUNC_NAMES` 内）且长度 `L+12` 与依瓦同构时，保依瓦 13（保住 `FYW` 测试）；其余 `C&0x0F==0`（如 `0x90` 等）标准 645 `L+12` 自证优先判 6。
  - 把 `ft12_68` 自证移到 `_detect_tolerant_645` 之前，避免内层南网帧因某地址字节恰为 `0x68` 被 tolerant 645 抢走；保持 `_detect_strict_645(raw, body, total, head_note)` 源码位置在 `frame_length_for("ft12_68", raw)` 之前（既有源码守卫 `:331`），保留 `"yw645_wire.frame_total_len"` 字样（`:337` 守卫）。`_afn_hit` / `_south_or_gdw` 不动（`test_nested_frame_detect` 已锁定默认 7 随默认行为）。
- **单帧内嵌交互收敛（P0 内）**：
  - 协议0 单帧表格双击 `报文内容`/`报文有效内容` 承载行时改走 `nested_frame_detect.cell_frame_bytes` + `detect_frame_protocol` + `_parse_and_show_dialog`（修复内层 645 带 `FE FE` 被旧 `_extract_apdu_reparse` 误判成 DLMS-APDU 的问题）；其它行保持旧 DLMS 深解不变。
  - `_parse_and_show_dialog` 对 `idx == 8` 固定 `parse_level="frame"`（防内层 698 被主界面 APDU/data 级别污染，与 `_test_plan_nested_parse` 对齐）。
- **明确不改的硬护栏**：
  - **协议0 外层不做 FE 前导剥离**：AGENTS §8 陷阱 75 与 `test_wakeup_fe_prefix.py:336-344` 明确锁定协议 0 带外层 FE 仍失败且无「唤醒」行、白名单外禁 import `wakeup_prefix`。只支持**内层 645 自带 FE**（走 645 解析器与弹窗）。

## Acceptance Criteria

- [ ] 上述 R1–R5 矩阵样例全部满足：内层承载行 `frame[start:end+1].hex().upper() == row[1]`，单帧双击/批量摘要/批量详情双击/测试方案展开结论一致。
- [ ] 改动前已跑绿的 13 套基线（`test_nw_lcmi` 64、`test_nested_frame_detect` 93、`test_wakeup_fe_prefix` 73、`test_dlt645_tolerant_parse` 135 等）逐字断言不改、全部继续通过。
- [ ] 新增独立回归脚本（含外层 CS 错保留字段但批量仍判失败、`verify=False` 容错、坏长度 1B 不吞 `68`、D4 组合子帧精确偏移、依瓦与 `C=0x10` 无碰撞、尾随独立帧不误报）并做变异反证。
