# 实施计划 — 批量摘要内层数据项标识

## 涉及文件

| 文件 | 改动 |
| --- | --- |
| `nested_frame_detect.py` | 新增标识提取（`item_ids_from_bytes` / `summary_item_ids`），解析器实例缓存 |
| `main_gui.py` | `_get_summary_from_table_data` 拆为「核心分派 + 末尾追加」，追加逻辑一行委托 |
| `reflex_web/reflex_web/web_utils.py` | `get_frame_summary` 同款拆分（保持既有全部行为，只多一句追加） |
| `test/test_nested_frame_detect.py` | 新增标识提取/摘要拼接/上限/回归不变/两端对拍/性能护栏 |
| `main_gui.py`（CHANGELOG）、`README.md`、`AGENTS.md`、两个 `.iss` | 版本 1.26.34 |

## 步骤

1. **确认既有解析器的标识输出（不写第二份取字逻辑）**
   - 645：`DLT645Parser().parse(frame)` 返回 `di_code`（书写序 8 位，`protocol_registry.DLT645GuiParser`
     就是这么取来展示的）——先跑一次确认键名与格式。
   - 698：`DLT69845Parser().parse(frame)` 的结果里收集 `OAD` / `OAD列表`（`dl_t698_45_apdu_parser._parse_oad_raw`
     给出的 `原始值` 是 4 字节 HEX）。
   - 验证手段：临时脚本（`%TEMP%` 下，不入库）对已知帧打印，确认再写正式实现。

2. **`nested_frame_detect` 新增公开 API**（纯逻辑，零 Qt）
   - `item_ids(data, protocol_index) -> list[str]`：645 取 `di_code`；698 递归收集 OAD 原始值。
   - `summary_item_ids(table_data, default_index=None) -> str`：扫候选行（字段名含 `报文内容` / `数据内容`），
     `hex_cell_to_bytes` → `detect_frame_protocol` → 取标识 → 去重 → 截 3 → 前缀 `DI:` / `OAD:`。
   - 解析器**模块级 lazy 单例**（`_parser_645()` / `_parser_698()`），避免批量线程里每帧构造
     （`DLT645Parser` 构造会加载 DI 表 —— 62999 帧级别会拖死批量）。
   - 全链路 `try/except Exception: return ""`；`crcmod` 缺失 ⇒ 698 分支自然降级。

3. **桌面接线**：`_get_summary_from_table_data` → 原函数体改名为 `_summary_core`，新包装
   `base = self._summary_core(...)` → `nested_frame_detect.summary_item_ids(table_data, proto)` 非空才追加。
   既有各分支 `return` 一句不动（零回归）。

4. **Web 接线**：`get_frame_summary` 同款（`_frame_summary_core` + 包装）；追加走同一个
   `nested_frame_detect.summary_item_ids`（两端同源，无需复制判据）。

5. **测试**（`test/test_nested_frame_detect.py` 追加段）
   - 645 标识矩阵：生成帧（`DLT645FrameGenerator`）/ 现场帧 → `DI:<期望>`；
   - 698 标识矩阵：`GetRequestNormal(OAD)` 帧 → `OAD:`；
   - 摘要拼接：有内层追加、无内层**逐字不变**（改动前基线字符串作 oracle）；
   - 多标识：逗号 + 最多 3 + `(+N)` + 去重；
   - 候选行判定：`数据内容`、说明格（`22字节`）不命中；
   - 桌面 ↔ Web 对拍：同一 `table_data` 产出相同摘要；
   - 护栏：`nested_frame_detect` 不得每帧构造解析器（源码断言存在缓存函数）、摘要路径不抛异常（喂坏 HEX/超长）。

6. **质量门禁** → `python test/test_nested_frame_detect.py`、`python release_check.py`、
   `python release_check.py --with-gui`；摘要相关既有套件（`test_csg_summary.py` / `test_gw_app_summary_detail.py` /
   `test_web_gui_parity.py`）单独复跑。

7. **版本与文档**：`APP_VERSION=1.26.34`、`BUILD_DATE=2026-11-30`、CHANGELOG 首条、
   README 功能表一句、`AGENTS.md §3` 模块注释 + `§8 陷阱 101` 补写「标识提取」「循环/上限」「无内嵌不加字」、
   `python release_check.py --sync-iss`。

## 回滚点

- 步骤 2 独立（新 API 不接线时零影响）；
- 步骤 3/4 每处都是一行委托，回滚 = 删那一行；
- 数据项标识若在真实帧上表现不对，只需回退包装（摘要恢复逐字不变）。

## 风险

- **摘要仍要逐字不变的回归面很大**（协议 0/7/9/10/11 各有既有断言）：包装层只在 `suffix` 非空时拼接，
  且 `suffix` 只可能来自「整格是自证报文」的候选行 —— 既有测试表格里没有这种格子，故不受影响；
  以 `test_web_gui_parity.py` + `test_csg_summary.py` 为准。
- 698 解析器构造较慢：只在识别结果确为 8 时才构造，且带缓存。
