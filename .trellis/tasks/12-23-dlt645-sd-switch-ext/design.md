# Design — 协议6 山东量测开关 DI 02810000

## 单一来源

新增纯逻辑模块 `dlt645_sd_switch_ext.py`：

- `SWITCH_DI_MAP`：DI 元数据（名称/单位/格式/长度）。
- `merge_switch_di_map(base)`：浅拷贝并入，不修改入参。
- `is_switch_di(code)`：大小写不敏感判定。
- `parse_switch_di(di_code, ctrl, data)`：返回 `(rows, name)`，行格式为 `(字段, 原始值, 解析值, 说明)`，与 `dlt645_net_info_ext` 一致。

## 数据域契约

`DLT645Parser.parse()` 传入的 `data` 已逐字节减 `33H`，包含前 4 字节 DI。

应答数据单元：

```text
数量 M (1B, BCD/二进制字节值；本协议样例 0x0E=14)
M 条记录，每条 7B：
  通信地址 6B（BCD，低字节在前，与 645 地址域同序）
  通信协议类型 1B（00H透明 / 02H DL/T645-2007 / 03H DL/T698.45 / 其他保留）
```

读请求仅带 DI，没有数据单元；解析器必须输出请求说明，不伪造数量或地址。

## 接线

1. `dlt645_parser.py`
   - 合并入口加入 `merge_switch_di_map`，确保标准 DI 和扩展表均可见。
   - 在 `result['di_code']` 命中后分派 `parse_switch_di`，并在扩展行分支中输出。
2. `dlt645_di_lookup.py`
   - 与解析器共用 `merge_switch_di_map`，查询页可搜索。
3. `test/test_dlt645_sd_switch_ext.py`
   - 覆盖文档请求/应答原帧、字段值、边界与异常。
4. `release_check.py`
   - 登记新回归脚本。

## 兼容性

- 不修改 `dlt645_di.json`（生成物）与其他扩展模块。
- 新 DI 不在既有标准/PV/无线/南网21表中，不产生覆盖冲突。
- `02810000` 的响应行使用既有 4 元组契约，GUI 表格渲染保持兼容。
