# 实施计划

## 1. 解析层（单一来源）

`dlt645_data_codec.py` 新增（纯逻辑，无 Qt，与既有 `decode_value` 同处）：

- `CURVE_DI_PREFIX = "0610"`、`CURVE_TIME_BYTES = 5`
- `is_curve_di(di_code)`：`di_code[:4] == "0610"` 且 `di_code[6:8] != "FF"`（数据块 DI 排除）
- `curve_time_label(raw5)` → `"YYYY-MM-DD hh:mm"`（线上 分/时/日/月/年 BCD，半字节 >9 ⇒ None，不硬猜）
- `decode_curve(di_code, body, data_type, unit, name)` → `(rows, meta)`：
  - `rows` 为 4 元组列表（`名称 / 原始值 / 解析值 / 说明`），首行「曲线时标」，其后「时间点 n」，
    余数字节给 `⚠ 多余字节` 行，全 FF 点给「该时刻无记录」。
  - `meta = {"time": "2026-11-28 17:30", "points": 4, "values": ["24.3026", …]}`
  - 不满足形状（len < 5 / 点长为 0 / 点数 0）⇒ `(None, None)`，调用方回退旧行为。

## 2. 解析器接线

`dlt645_parser.py` 读数据应答分支（现 `decode_value` 处）之前插入：

```python
curve_rows, curve_meta = decode_curve(...)   # 仅 curve DI
if curve_rows:  result['fields'].extend(curve_rows)
else:           既有 decode_value 单值分支（逐字不变）
```

结果 dict 增 `result['curve'] = curve_meta`（供摘要侧复用，避免二次解析）。

## 3. 摘要层

`nested_frame_detect.py` 的 645 分支：

- `_PARSER_645.parse()` 已给 `di_desc` / `curve` / `数据值`；`summary_item_ids` 追加：
  - 曲线：`DI:<code> <name> <n>点 起<时标>`
  - 单值：`DI:<code> <name>=<值><单位>`（值超长裁剪到 40 字符 + `…`）
  - 无名称：保持裸 `DI:<code>`

## 4. 测试

- 新增 `test/test_dlt645_curve_points.py`：现场帧 golden（时标/4 点/无拼接数）、余数字节、
  全 FF、短数据体、非曲线 DI 逐字不变、摘要拼接（曲线/单值/无名）、699 边界。
- 更新 `test/test_nested_frame_detect.py` 里断言 `DI:06100300` **精确等于**的用例。
- 变异反证：把 `n = (len-5)//point_len` 改回「单值」⇒ 变红；点长写死 3 ⇒ 电流/电压曲线用例变红。

## 5. 收尾

- `APP_VERSION` → 1.26.35、`BUILD_DATE` 更新、CHANGELOG 追加、`release_check --sync-iss`
- 跑 `test_dlt645_curve_points.py` + `test_nested_frame_detect.py` + `test_dlt645_tolerant_parse.py`
  + `test_gui_batch_perf.py`，再跑 `python release_check.py` 全量
- AGENTS.md §5.4 补曲线解析约定、§8 陷阱 101 更新摘要口径、§10 CHANGELOG 摘要
