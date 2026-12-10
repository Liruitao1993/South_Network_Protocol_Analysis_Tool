# 设计：协议10 应用层分派同步（D1~D5）

## 1. 边界

- **只改** `gw_new_gen_parser.py`（协议10 专用，`parser_registry._PARSER_SPECS` 里 `gw_new_gen` 唯一使用方）。
- **不改** `hdc10_parser.py`（协议11，已实现且被 `test_hdc10_app_dispatch.py` 钉住）、`csg_new_gen_parser.py`（协议9）。
- **不改** 两端摘要黑名单内容（`⚠ 安全保护` 已就位：`main_gui.py:3459`、`reflex_web/reflex_web/web_utils.py:919`、`batch_core.py:1380`）。
- 新增源码文件：`test/test_gw10_app_dispatch.py`（回归）。

## 2. 数据结构 / 常量（单一来源）

```python
# 模块级，紧邻 _CRC24_MPDU_FUN 等常量区
APP_MSDU_TYPES = frozenset({48, 128})    # 表10 标准头应用层 / 表13 单跳头应用层
IPV4_MSDU_TYPES = frozenset({49, 129})   # 表10 标准头 IPv4 / 表13 单跳头 IPv4
SECURITY_MODES = {0: "明文传输", 1: "数据机密性保护", 2: "数据完整性保护", 3: "数据全面保护"}
# 协议10 的 28 个有名字业务 ID 全部在 _COMMAND_PARSERS 中实现（实测 28==28），
# 因此「规范有名字但无字段格式」的集合为空。禁止照抄协议11 的 {0x0A0, 0x0A4}
# ——那是第4-3部分（协议11）的规范事实，套到协议10 是事实错误。
MSG_ID_NO_FORMAT_DEFINED = frozenset()
```

判断依据（事实来源）：
- `GWNewGenParser.MSG_IDS` 28 键，最大 `0xE5` ⇒ **全部 ≤ 0x0FFF**，因此「按低 12 位查表」对已有键是恒等映射，不会漏名。
- `gw_new_gen_cmd_payloads._COMMAND_PARSERS` 28 键，与 `MSG_IDS` **完全一致** ⇒ 不存在「有名字无实现」的业务。
- 表10 标准 MAC 头 MSDU 类型 48=应用层、49=IPv4；表13 单跳头 128=应用层、129=IPv4（与协议11 的 `APP_MSDU_TYPES`/`IPV4_MSDU_TYPES` 同值，故协议9/10/11 语义一致）。

## 3. `_parse_application_layer` 改造

现状（`gw_new_gen_parser.py:1362`）：`msg_name = self.MSG_IDS.get(msg_id, 未知)`、`parse_command_payload(payload, msg_id, ...)`、内联 `security_names`。

改造后顺序：

```
port = data[offset]; offset += 1
msg_id = data[offset] | (data[offset+1] << 8)          # 完整 16 位（含安全位）
biz_id = msg_id & 0x0FFF                               # 业务功能码
security = (msg_id >> 12) & 0x0F
msg_name = self.MSG_IDS.get(biz_id, f"未知(0x{biz_id:03X})")   # ← 用 biz_id
sec_name = SECURITY_MODES.get(security, f"保留({security})")
```

行输出（顺序，保持既有相对次序以免破坏 `test_gw_new_gen.py:157` 的 `msg_rows[0]` 断言）：

| 行名 | 原始值 | 解析值 | 说明 |
| --- | --- | --- | --- |
| `应用层报文`（顶层） | — | — | 端口=… 报文ID=… 上下行 |
| `  报文端口号` | `0xNN` | 端口名 | 业务端口 |
| `  报文ID` | `0x{msg_id:04X}`（**完整**） | **msg_name**（保持语义） | `安全机制: …` |
| `  安全机制` | `D[15:12]={security:04b}` | sec_name | 0=明文 1=机密性 2=完整性 3=全面保护 |
| `  ⚠ 安全保护`（仅 `security != 0`） | `安全机制={security}` | 数据受保护 | 说明按明文解析的字段可能无效、不阻断解析 |
| `  业务报文ID`（新增） | `0x{biz_id:03X}` | 业务功能低 12 位 | `报文ID D[11:0]`（安全位剥离后的分派键） |
| `  报文控制字` | `0xNN` | 十进制 | 默认设置为 0 |

> 「报文ID」解析值**必须**仍是业务名：批量摘要 `_gw_app_biz_summary`（桌面 `main_gui` / Web `web_utils`）对协议10 走「报文ID 解析值非 hex 即业务名」这条优先级，被 `test/test_gw_app_summary_detail.py:140` 断言钉住。`业务报文ID` 已在元数据黑名单内，不占关键字段位。

业务分派：

```
payload_result = parse_command_payload(payload, biz_id, direction, port, offset)
```

fallback 文案三分（按事实，不猜）：

1. `biz_id in MSG_ID_NO_FORMAT_DEFINED`（协议10 目前恒为空）→ `业务名` + `⚠ 格式未定义`；
2. `biz_id` 有名字（⇒ 必有实现）→ `⚠ 未按业务格式解析`，说明「端口 0xNN 未命中已实现分支」；
3. 无名字 → `未识别的业务数据(0xNNN)` + `未在本规范报文ID表中定义` + 原始 HEX（≤32 字节截断）。

## 4. `_parse_app_only` 收口（D3）

抽出方法，`parse_to_table` 的 `if parse_level == "app"` 分支只调它（现内联 ~35 行）。三段逻辑与协议11 对齐：

```
① len(data) < 4 → ❌ 解析失败（帧数据过短，至少需 4 字节通用头）
② 通用头判据命中：data[0] in PORT_NAMES
   or (len>=4 and data[3] == 0 and not _looks_like_fc(data))   # data[3]=报文控制字默认 0
   → 从 0 解析应用层（抄表类 0x0001/2/3 仍按选项字 bit0 判方向）
③ 完整 MPDU：剥离 FC 后 → 管理消息 / PB+MAC 路径
④ 智能扫描 `_parse_msdu_from_frame` 成功 → 返回
⑤ 强制回退：在首行追加「解析模式=应用层报文（⚠ 推测解析）」后按应用层从 0 解析
```

`_looks_like_fc` 提为模块级/静态函数（现 `parse_to_table` 内联定义，`_strip_fc_prefix_if_present` 里另有等价判据）：

```
def _looks_like_fc(data) -> bool:
    return len(data) >= 16 and (data[0] & 0x07) <= 0x03 and ((data[0] >> 3) & 0x01) == 1
```

**`data[3] == 0` 必须与 `not _looks_like_fc` 合取**（协议11 同类守卫）：FC 的 byte3 是网络标识高字节，取 0 概率约 1/256，光看「控制字=0」会把合法完整 MPDU 错位解析（协议11 的 `test_hdc10_app_dispatch.py` A6d / 变异 7.5 钉住同一条）。

## 5. 已知重复（本次刻意不动）

`_parse_mac_and_msdu`（:840）与 `_parse_pb_by_frame_type`（:1168）的「MSDU 类型 → 应用层/MME/单跳/IPv4」分派各写一遍（约 40 行 ×2）。本次只在两处把硬编码换成常量，**不合并**：合并会改变两路径的异常/回退行为，风险大于收益，留作独立任务（已在 AGENTS §5.8 记「协议10 缺口」处备注）。

## 6. 兼容性影响表

| 输入 | 改前 | 改后 | 是否预期 |
| --- | --- | --- | --- |
| `msg_id=0x0004`（无安全位） | 校时 + 解析 | 校时 + 解析（多一行 `业务报文ID`） | ✅ 允许（新增行） |
| `msg_id=0x2004` | `未知(0x2004)` + 未解析 | `校时` + 解析 + `⚠ 安全保护` | ✅ 缺陷修复 |
| `msg_id=0x0347`（表外） | `未知(0x0347)` + 未解析 | `未识别的业务数据(0x347)` + 依据 | ✅ 缺陷修复 |
| MSDU 类型 48/128 | 应用层 | 应用层（同） | ⚪ 无变化 |
| MSDU 类型 49/129 | 「IP报文」/「MSDU类型129」 | 归一为「IPv4 报文（暂不展开载荷）」 | ✅ 允许（文案归一，协议11 同口径） |
| `app` 级别 + 完整 MPDU | 走 `_parse_msdu_from_frame` | 同（先剥离 FC 再走同一路径） | ⚪ 无变化 |
| `app` 级别 + 乱码 4 字节 | 强制解析、无标记 | 强制解析 + `⚠ 推测解析` | ✅ 允许（诚实标注） |

批量摘要不受影响：业务名仍来自「报文ID」解析值；新增/改动行均在元数据黑名单或缩进结构内，`_GW_APP_SUMMARY_KEY_FIELDS=2` 的取值窗口不变（回归含摘要对拍）。

## 7. 回滚

单文件改动（`gw_new_gen_parser.py`）+ 新测试文件。回滚 = `git checkout -- gw_new_gen_parser.py` 并删除 `test/test_gw10_app_dispatch.py` 与 `release_check.py` 中的登记行；无数据/配置迁移。
