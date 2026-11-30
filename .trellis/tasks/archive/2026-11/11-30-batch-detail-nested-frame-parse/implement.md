# 实施清单：批量详情双击嵌套报文自动识别

> 轻量任务，PRD + 设计已在上两份；本清单只列顺序、验证命令与回滚点。

## 步骤

- [x] 1. 新增 `nested_frame_detect.py`（纯逻辑：`MIN_BYTES` / `hex_cell_to_bytes` / `detect_frame_protocol`），
      长度判据全部转调 `frame_deframe` / `yw645_wire` / `csg_uplink_wire`，AFN 集合取
      `protocol_parser.ProtocolFrameParser.AFN_MAP`（惰性 import，避免模块级耦合重量级解析器）。
- [x] 2. `main_gui.py` 接线：
      - [x] 顶部 import `nested_frame_detect`
      - [x] 详情表 `cellDoubleClicked` → `_on_batch_detail_cell_double_clicked`
      - [x] 详情表 tooltip（可发现性）
      - [x] `_parse_and_show_dialog` 增可选 `detect_note`（默认空 = 行为不变），含 UI 行
      - [x] 新增 `_on_batch_detail_cell_double_clicked` 方法（放在 `_populate_batch_detail` 之后）
- [x] 3. 新增 `test/test_nested_frame_detect.py`（`import _path_setup  # noqa: E402,F401`）：
      A 单元 / B 识别矩阵 / C GUI 接线 + 变异反证说明。
- [x] 4. `release_check.py`：把新测试登记进 `GUI_TESTS`（若含 offscreen）；纯逻辑段无 GUI 依赖但文件含 GUI 用例 ⇒ 归 GUI 组。
- [x] 5. `main_gui.py:CHANGELOG` 头部追加一条（版本 `1.26.33`，日期 `2026-11-30`）；
      `APP_VERSION` / `BUILD_DATE` 同步；README 批量解析段补一句。
- [x] 6. AGENTS.md：§5.4（645）/§5.6（698）附近不必改，只在 §8 新增陷阱 101，并在 §3 模块表登记 `nested_frame_detect.py`。

## 验证命令（AGENTS §8 陷阱 62：从 cmd 侧跑批量测试必须套 pwsh）

```
pwsh.exe -NoProfile -NoLogo -NonInteractive -Command "cd E:\python\南网解析工具; $env:PYTHONUNBUFFERED=1; python test/test_nested_frame_detect.py"
pwsh.exe -NoProfile -NoLogo -NonInteractive -Command "cd E:\python\南网解析工具; python release_check.py"
```

- 逐项断言必须真实通过（非 `exit=0` 假绿）；输出 `exit=0` 且 `PASS` 计数增加。
- 变异反证（手动、跑完还原）：把识别顺序改成 `ft12_68` 先判 → 645 用例变红。

## 验证结果（2026-11-30）

- `test/test_nested_frame_detect.py`：**PASS=52 FAIL=0，退出码 0**（连续 3 次复跑稳定）。
- **变异反证**：删掉 `_detect_698` 分支 → `PASS=47 FAIL=5`（698 识别 / 语料 698 / 698 单元格 → 8 /
  非报文不弹窗 ×2），还原后 52/52 全绿。
- `release_check.py` 全量（`CORE_TESTS` + GUI）：PASS=149，两处失败均为**既有**问题，已顺带修好：
  1. `test_wakeup_fe_prefix.py` 单一来源白名单 —— `nested_frame_detect.py` 复用 `wakeup_prefix_len`
     需入白名单（修后 73/73 通过）；
  2. `test_web_download_url.py` 把资产体积写死 `100.62 MB` —— 1.26.32 的 `version.json` 已是 103.09 MB，
     发版就会红；改为按 `exe_size_bytes` 推导（修后 57/57 通过）。
- offscreen 收尾陷阱：测试里**不能** `dlg.accept()` / `win.deleteLater()`（本机 0xC0000409），
  断言完直接 `dlg.hide()` + `flush()` + `os._exit(...)`。

## 回滚点

- 仅新增一个模块 + 两处 `main_gui` 接线 + 一个测试；回滚 = 删除新模块与两处 connect/方法，
  还原 `_parse_and_show_dialog` 签名（`detect_note` 默认值保证旧调用零影响）。
- 不动批量 worker / 详情缓存 / 单帧表 DLMS 双击 → 无连带回归面。
