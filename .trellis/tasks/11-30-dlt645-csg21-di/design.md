# 设计：协议6 南网21 扩展数据项

## 分层与单一来源

```
dlt645_csg21_di.py        新增：南网21 数据项表（生成物，勿手改）+ 变体展开 + 记录块结构
dlt645_data_codec.py      扩充：decode_generic_by_format（按「数据格式」通用解码）
dlt645_parser.py          接线：_load_di_map() 里 merge_csg21_di_map()，命中即走通用解码
dlt645_di_lookup.py       接线：查询页合并同一函数（禁止另建一份清单）
reflex_web/lookup_utils.py 接线：Web 查询页同函数
```

三条既有约定必须继承（见 AGENTS §5.4 / §8 陷阱 48、88）：

1. **DI 表只在模块里定义一份**，解析器/查询页/Web 都通过 `merge_csg21_di_map()` 合并 —— 不新增第二份清单，不手改 `dlt645_di.json`。
2. **合并永不覆盖既有标准键**：`dlt645_di.json`（1099 条）优先，冲突集由 `csg21_conflicts()` 暴露（测试断言为空或显式白名单）。
3. **解不出不许编造**：新增 `⚠` 行 + 原始 HEX，`valid` 语义不变（`dlt645_sim` 等消费方依赖）。

## 数据表（生成物）

- 源：`research/di-all.tsv`（503 条，由 `tools/gen_dlt645_csg21_di.py` 从 PDF 抽取）+ 记录类字段结构（第二遍抽取，按族取「字段表」）。
- 生成到 `dlt645_csg21_di.py` 的模块级常量：

```python
CSG21_DI = {                       # 精确 DI（8 位书写序）
    "05060101": Csg21Item(di="05060101", name="日冻结 正向有功总电能",
                          fmt="XXXXXX.X", nbytes=4, unit="kWh", page=50,
                          values=1, record=None),
}
CSG21_VARIANTS = [                 # 变体规则（结算日/费率/数据块）
    VariantRule(prefix="0001", tmpl="{day}", name_tmpl="上{day}结算日 正向有功总电能", ...),
]
CSG21_RECORDS = {                  # 记录类族：族前缀 -> 字段结构
    "0330": RecordSpec(time_tag="YYMMDDhhmmss", fields=[("清零类型","NN",1,"") ...]),
}
```

- 生成脚本进 `tools/`（与 `tools/gen_csg_uplink_di.py` 同族，仅离线使用，**不进打包**）。
- 选 `.py` 字面量而非新 JSON：避免改 `南网解析工具.spec` 的 `datas`（AGENTS §2 打包检查项）。

## 通用解码契约

```python
decode_generic_by_format(data: bytes, fmt: str, nbytes: int, unit: str) -> dict
    # 返回 {"values": [float|str, ...], "rows": [...], "warnings": [...], "unit": unit}
```

- **位宽推导**：`digits = len([c for c in fmt if c in "XN"])`（`.` 不计），`bytes = ceil(digits/2)`，`decimals = fmt 中小数点后字符数`；
  与文档「字节数」列**必须一致**，不一致记 `⚠ 格式与字节数不符` 并以字节数列为准（同 §8 陷阱 91 口径）。
- **多值**：`points = len(data) // bytes`，`points > 1` 时逐点编号 `值1…值n`（南网21 冻结/曲线族即此形态）。
- **特例**：`BSxx` → 位串（复用 `dlt645_data_codec` 的位域格式化器）；`YYMMDDhhmm(ss)` → 时标（线序 `ss mm hh DD MM YY`）；
  `NN`/`XXX` 等纯数值 → BCD 无符号；带符号位（功率/功率因数）按既有 `_decode_signed_bcd` 约定。
- 任何形态不成立 → `warnings` 里给原因，**不出臆造值**。

## 记录块

- `CSG21_RECORDS[族前缀]` 给出「时标宽度 + 有序字段表」，解码时逐字段推进；剩余字节给 `⚠ 多余字节`。
- 字段表缺失的族 → 只输出「记录块(原始 HEX)」+ `⚠ 该记录结构未录入`（不回退到单值解码）。

## 兼容与回归

- 标准 DI 1099 条的解析输出逐行不变（`test_dlt645_tolerant_parse.py` A4 / `test_dlt645_lme.py` 守护）。
- 扩展 DI 的表格行沿用既有 4 元组（`名称/值/说明/原始`）包装（pv/LME 同款），点击不高亮属既有行为。
- Web 侧只接 `lookup_utils` 的数据源，不改 `reflex_web.py` 的渲染链。
