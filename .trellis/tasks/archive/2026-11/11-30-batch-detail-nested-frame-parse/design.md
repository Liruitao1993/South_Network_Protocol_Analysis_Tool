# 设计：批量详情双击嵌套报文自动识别

## 1. 边界与单一来源

| 关注点 | 唯一来源 | 说明 |
| --- | --- | --- |
| 68 家族整帧长度与结构互斥 | `frame_deframe.frame_length_for / declared_frame_len / hdlc_frame_len` | 已含前导 FEH 剥离、末字节 `16H` 自证、645/698/南网互斥（AGENTS §8 陷阱 58/59/61/77）。**不得**另写长度算术。 |
| 依瓦 12bit 长度 | `yw645_wire.frame_total_len` | 与标准 645「`12 + L`」互斥：`C` 低 4 位参与长度 ⇒ 标准 645 的 `C&0x0F ∈ 0x01..0x0F` 时天然不匹配。 |
| 南网上行 `L+8` | `csg_uplink_wire.frame_total_len` | 三形态择优，含 CS 自洽。 |
| 前导 `FEH` | `wakeup_prefix`（由 frame_deframe 内部调用） | 检测层不再扫描 FE。 |
| 单元格 HEX → bytes | 新模块 `nested_frame_detect.hex_cell_to_bytes` | 语法与 `message_tool_widget.hex_text_to_bytes` 同义；用 parity 测试防漂移，避免纯逻辑模块 import Qt。 |
| 南网 AFN 名称集合 | `protocol_parser.ProtocolFrameParser.AFN_MAP` | 只用于「南网 vs 国网」的**加权判据**，不改解析行为。 |
| 解析与展示 | `MainWindow._parse_and_show_dialog` | 已带协议下拉（手动纠正）、解析级别/ED 开关、非模态、复制全部。 |

## 2. 新模块 `nested_frame_detect.py`（纯逻辑，零 Qt）

```python
MIN_BYTES = 8                    # 低于 8 字节不视为「报文」，直接忽略双击

def hex_cell_to_bytes(text) -> bytes | None
    # 容忍空格/逗号/分号/冒号/顿号/斜杠/竖线/连字符/全角空格/0x 前缀；
    # 连续写法按字节切；奇数位/非 HEX 返回 None（不静默截断）

def detect_frame_protocol(data, default_index=None) -> tuple[int | None, str]
    # 返回 (协议索引, 识别依据/不确定性说明)；None = 认不出，调用方不弹窗
```

判据顺序（先特异、后泛化，每一步都要求「声明长度 == 实际长度」）：

1. `len < MIN_BYTES` → `(None, "字节不足 8，不视为报文")`
2. 645 / 依瓦：`b[0]=68, b[7]=68, b[-1]=16, len>=12`
   - `yw645_wire.frame_total_len(data) == len(data)` → **13**
   - 否则 `frame_deframe.dlt645_frame_len(data) == len(data)` → **6**
   - 两者都不等 → 继续（不在此层报错）
   - `DLT645Parser.calc_checksum(data) == data[-2]` 只写进 note（`校验和通过 / 校验和不符`），**不做拦截**
3. 698：`frame_deframe.frame_length_for("dlt698_45", data) == len(data) and b[-1]==16` → **8**
4. 南网上行：`csg_uplink_wire.frame_total_len(data) == len(data) and b[-1]==16` → **14**
5. HDLC：`frame_deframe.hdlc_frame_len(data) == len(data)` → **2**
6. DLMS Wrapper：`frame_length_for("dlms_wrapper") == len(data)` → **4**
7. 南网/国网族：`frame_length_for("ft12_68", data) == len(data) and b[-1]==16`
   - **南网加权判据**：`C=ctrl`；`D5=0x20`（地址域存在）→ AFN 在 `[16]`、DI 高位在 `[21]`；
     `D5=0` → AFN 在 `[4]`。命中 `AFN_MAP`（或 `[21] ∈ {0xE8,0xEA}` 命中 `DI3_MAP`）→ **0**，
     note 写「南网：地址域/AFN 位置自证」。
   - 否则落到确定性默认：`default_index ∈ {0, 7}` 用它，否则 **0**；
     note 写「南网/国网链路层同形（`L`=整帧，校验器互判无法区分，见 AGENTS §8 陷阱 57），
     默认使用 `<名称>`，可在顶部协议下拉切换」。
8. 其余 → `(None, "68 开头但长度域与三种结构都不符，无法确定协议")`

> 为什么 645 判定排在 `ft12_68` 之前：645 帧的 `b[1..2]` 是地址字节，`L` 口径互斥，
> 但先特异判断可避免南网地址字节偶然满足 `L` 口径时的误判。

## 3. GUI 接线（仅 `main_gui.py`）

1. `create_batch_parse_tab`：详情表建好后
   - `self.batch_detail_table.cellDoubleClicked.connect(self._on_batch_detail_cell_double_clicked)`
   - `setToolTip("双击含报文 HEX 的单元格 → 自动识别内层协议并弹出详细解析（可在弹窗内切换协议）")`
2. 新增 `_on_batch_detail_cell_double_clicked(row, col)`：
   ```
   item = table.item(row, col);  text = item.text() if item else ""
   data = nested_frame_detect.hex_cell_to_bytes(text)
   if not data or len(data) < MIN_BYTES: return          # 静默：避免每次双击都弹提示
   index, note = nested_frame_detect.detect_frame_protocol(data, default_index=self.current_protocol)
   if index is None:
       self.batch_status_bar / 状态栏 showMessage(note, 6000); return
   self._parse_and_show_dialog(bytes(data), index, detect_note=note)
   ```
3. `_parse_and_show_dialog(..., detect_note: str = "")`：在 hex 行上方插入一行浅色说明 `QLabel`
   （仅当传入非空时显示），文案形如 `自动识别：DLT645-2007（6）— 645 结构自证，校验和通过`。
   其余行为（下拉切换 → `do_parse`）**一字不动**。

## 4. 取舍与已知限制

- 南网 vs 国网：不做假识别（校验器互判 0 fail 已是实测结论），用确定性默认 + 明确 note + 手动切换。
- 只识别「整帧」：单元格里若是**一段报文中的片段**（长度域声明的帧长 ≠ 单元格长度）→ 认不出，不弹窗。
- 依瓦/645 数据域 ±0x33 由各自解析器处理，检测层只看结构。
- 未覆盖 9/10/11 新一代系、模组化、Modbus 嵌套（用户明确本次范围）。

## 5. 回归与测试

`test/test_nested_frame_detect.py`（新，纯逻辑 + offscreen GUI）：

- A 单元：`hex_cell_to_bytes` 各种写法（紧凑/空格/逗号/0x/奇数位/非 HEX/空）+ 与
  `message_tool_widget.hex_text_to_bytes` 对拍（漂移守卫）。
- B 识别矩阵（真帧，尽量用真实组帧器生成以自证）：用户现场内层 645 帧、698 附录 H.1.1 帧、
  南网 0 帧（含 D5 地址域）、南网上行（`csg_uplink_wire.encode_frame`）、依瓦（`yw645_wire.encode_frame`）、
  `7E` HDLC 帧、Wrapper 帧、带 `FE FE FE FE` 前导的 645、非帧数据（`0xE8020201` / `22字节` / 空）、
  长度域故意不符的 `68` 帧。
- C GUI：真实 `MainWindow`（offscreen）→ 详情表插入一行 `报文内容` → 触发
  `cellDoubleClicked` → 断言 `_parse_and_show_dialog` 收到 `(bytes, 6, note)`；短/非 HEX 单元格不触发；
  `_parse_and_show_dialog` 的真实调用能渲染出 645 字段（用一次性 dialog 实例检查表行数）。
- 反向断言：把识别顺序改成「先 ft12」→ 645 帧会被判成南网（变异反证）。
