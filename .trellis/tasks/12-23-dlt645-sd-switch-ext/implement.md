# Implementation Checklist

1. 新增 `dlt645_sd_switch_ext.py`：DI 元数据、合并/判定、应答与请求解析、边界告警。
2. 接入 `dlt645_parser.py` 的 DI 表合并与解析分派。
3. 接入 `dlt645_di_lookup.py` 的 DI 表合并，确认查询页可检索。
4. 新增 `test/test_dlt645_sd_switch_ext.py`，登记到 `release_check.py:CORE_TESTS`。
5. 更新 `AGENTS.md` 的扩展数据项清单与项目 CHANGELOG/版本。
6. 运行新增测试及相邻协议6回归，执行 `python release_check.py`。

## Validation

- `python test/test_dlt645_sd_switch_ext.py`
- `python test/test_dlt645_net_info_ext.py`
- `python test/test_dlt645_pv_wireless.py`
- `python test/test_dlt645_pv_ext.py`
- `python release_check.py`

## Rollback

仅涉及新增模块、解析器/查询页合并接线、测试与文档；回退对应提交即可，不影响既有 645 DI。
