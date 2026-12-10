# 实施清单（协议6 南网21 扩展数据项）

> 目标：文档 503 条 DI 全部有名称、342 条带格式的全部能解；标准 1099 条零回归。
> 三档（A 变体 / B 大族 / C 记录块）在同一模块里按数据驱动实现，**不逐条手写解码分支**。

## 步骤

- [ ] **1. 生成物**：写 `tools/gen_dlt645_csg21_di.py`（读 `research/di-all.tsv` + PDF 记录类字段表），
      产出 `dlt645_csg21_di.py`：`CSG21_DI`（精确 503 条）/ `CSG21_VARIANTS`（结算日×费率变体规则）/
      `CSG21_RECORDS`（记录族字段表）+ `merge_csg21_di_map()` + `csg21_conflicts()` + `decode_hint(di)`。
      验收：`503` 条、`342` 条带 fmt、变体展开后总数上报到日志；与 `dlt645_di.json` 的冲突集为空或白名单。
- [ ] **2. 通用解码**：`dlt645_data_codec.decode_generic_by_format(data, fmt, nbytes, unit)`；
      覆盖 `NN` / `XXX` / `XXXXXX.X` / `XX.XXXXXX` / `BSxx` / `YYMMDDhhmm(ss)` / 多值平分。
- [ ] **3. 记录块**：`decode_record_block(data, spec)`；至少 `0330`(清零/校时)、`0335`~`0337`(干扰/误动作/电源)、`03BD` 三族 golden。
- [ ] **4. 接线（单一来源）**：`dlt645_parser._load_di_map()`、`dlt645_di_lookup`、`reflex_web/lookup_utils` 全部走
      `merge_csg21_di_map()`；解析时命中即调通用解码/记录块，解不出给 `⚠` + 原始 HEX。
- [ ] **5. 测试**：`test/test_dlt645_csg21_di.py`（表完整性 / 解码矩阵 / 3 族记录 golden / 端到端解析 + 查询页 + Web 数据源 /
      标准表零回归 / 变异反证），登记进 `release_check.py:CORE_TESTS`。
- [ ] **6. 文档与发版**：AGENTS §5.4 补南网21 段、§8 补陷阱；README 协议6 说明；`main_gui.CHANGELOG`；
      `APP_VERSION` bump + `python release_check.py --sync-iss`。

## 验证命令（本机：bash 工具已坏，统一走 bg_run + pwsh）

```bat
chcp 65001 >nul & pwsh.exe -NoProfile -NoLogo -NonInteractive -Command "Set-Location 'E:\python\南网解析工具'; $env:PYTHONIOENCODING='utf-8'; python -u test/test_dlt645_csg21_di.py"
chcp 65001 >nul & pwsh.exe -NoProfile -NoLogo -NonInteractive -Command "Set-Location 'E:\python\南网解析工具'; $env:PYTHONIOENCODING='utf-8'; python -u test/test_dlt645_tolerant_parse.py; python -u test/test_dlt645_lme.py; python -u test/test_dlt645_pv_ext.py"
chcp 65001 >nul & pwsh.exe -NoProfile -NoLogo -NonInteractive -Command "Set-Location 'E:\python\南网解析工具'; $env:PYTHONIOENCODING='utf-8'; python -u release_check.py"
```

## 回滚点

1. 步骤 1 后：`dlt645_csg21_di.py` 是纯新增文件，删掉即回滚；
2. 步骤 4 后：`merge_csg21_di_map()` 三处接线是各 1 行 import+1 行调用，可逐处撤销；
3. 步骤 6 后：版本 bump 与 iss 同步可用 `git checkout -- 南网解析工具.iss 2222.iss` 回退。
