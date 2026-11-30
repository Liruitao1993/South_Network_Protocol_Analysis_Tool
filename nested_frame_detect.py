"""批量详情「内层报文」协议自动识别（纯逻辑，零 Qt）。

背景（用户需求 2026-11-30）：批量解析右侧「选中帧详细解析」里，某些字段的原始值
本身就是**一整条别的协议的报文**（例：南网 `02H 管理任务` 的「报文内容」里是
DL/T645 读报文、`上报任务数据` 里是 698.45 报文）。双击该单元格应弹出该协议
**已有解析器**的详细解析（`MainWindow._parse_and_show_dialog`，其内部就带协议下拉，
识别错了可手动切换）。

## 长度判据一律复用既有实现（禁止第二份）

| 结构 | 来源 |
| --- | --- |
| 645（`12 + L`）、698.45（`L + 2`）、南网/国网（`L` 即整帧）、HDLC（`7E..7E`）、Wrapper（`8 + L`） | `frame_deframe.frame_length_for / hdlc_frame_len` |
| 依瓦定制645（`12 + ((C&0x0F)<<8` 与低 4 位 L 拼成 12bit 长度） | `yw645_wire.frame_total_len` |
| 南网上行（`L + 8`，长度域 4 字节） | `csg_uplink_wire.frame_total_len` |
| 帧首连续 `FEH` 前导 | `wakeup_prefix.wakeup_prefix_len`（frame_deframe 内部同样用它） |

识别口径 = **「声明长度 == 实际长度」**（不是"像不像 68 开头"）。每个分支都要求
该结构自证成立，因此 645/698/南网三者同形（都以 `68 L L …` 起头）也能互斥判别。

## 南网 vs 国网：不做假识别

两者链路层同形（`L` 即整帧、末字节 `16H`），**校验器互判 0 fail**（AGENTS.md §8 陷阱 57
的实测结论），单帧字节无法可靠区分。故：

- 若控制域 `D5=1`（地址域 12B 存在）且 AFN 落在
  `protocol_parser.ProtocolFrameParser.AFN_MAP` → 判 **南网**（位置自证，强证据）；
- 其余情况回落到**确定性默认**（当前主界面协议为 0/7 时用它，否则 0），并在 note 里
  写明「南网/国网链路层同形，默认使用 X，可在顶部协议下拉切换」——不冒充已识别。
"""

import re
from typing import Optional, Tuple

import csg_uplink_wire
import frame_deframe
import yw645_wire
from wakeup_prefix import wakeup_prefix_len

#: 少于该字节数不当作「内层报文」（`22字节`、`0xE8020201` 这类单元格会被忽略）
MIN_BYTES = 8

#: 单个单元格最多解析的报文长度上限（防御性：避免把一整段粘贴日志当一帧）
MAX_BYTES = 8192

# HEX 片段（连续的数字/字母）—— 用于容忍各种分隔符写法
_HEX_RUN = re.compile(r"[0-9A-Fa-f]+")
_HEX_PREFIX = re.compile(r"(?:^|[\s,;:、/|(（])(?:0[xX])")


def hex_cell_to_bytes(text: object) -> Optional[bytes]:
    """把单元格文本按 HEX 解析成字节。

    容忍：空格（半角/全角）、逗号（半角/全角）、分号、冒号、顿号、斜杠、竖线、
    连字符、`0x` 前缀、以及**连续无分隔**的写法（`687380...B16`）。

    **拒绝**（返回 None，绝不静默截断）：空、少于 :data:`MIN_BYTES` 字节、
    奇数位、超过 :data:`MAX_BYTES` 字节。

    ⚠ 语法与 `message_tool_widget.hex_text_to_bytes` 同义；本模块无 Qt 依赖，
    由 `test/test_nested_frame_detect.py` 的 parity 用例防止两条口径漂移。
    """
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None
    # `0xNN` 前缀先把 `0x` 去掉，否则 `x` 不是 HEX 字符，会被当成片段分隔
    s = _HEX_PREFIX.sub(lambda m: m.group(0)[: -2], s)
    runs = _HEX_RUN.findall(s)
    if not runs:
        return None
    merged = "".join(runs)
    if len(merged) < 2 * MIN_BYTES or len(merged) > 2 * MAX_BYTES:
        return None
    if len(merged) % 2:
        return None
    try:
        return bytes.fromhex(merged)
    except ValueError:
        return None


def _cs_note(body: bytes) -> str:
    """645 家族校验和自洽性说明（只写进 note，不做拦截）。"""
    try:
        from dlt645_parser import DLT645Parser

        expected = DLT645Parser.calc_checksum(body)
    except Exception:
        return ""
    if expected == body[-2]:
        return "，校验和通过"
    return "，校验和不符（0x%02X ≠ 0x%02X，解析器仍会完整解析并给出正确值）" % (
        body[-2],
        expected,
    )


def _afn_hit(body: bytes) -> Tuple[bool, str]:
    """南网 AFN 位置自证：仅有地址域（`D5=1`）时采信，避免与国网信息域误撞。"""
    if len(body) < 8 or not (body[3] & 0x20):
        return False, ""
    if len(body) <= 16:
        return False, ""
    try:
        from protocol_parser import ProtocolFrameParser

        afn_map = ProtocolFrameParser.AFN_MAP
    except Exception:
        return False, ""
    afn = body[16]
    if afn in afn_map:
        return True, "控制域 D5=1（地址域 12B 存在），AFN=0x%02X（%s）位置自证" % (
            afn,
            afn_map[afn],
        )
    return False, ""


def _south_or_gdw(body: bytes, default_index: Optional[int]) -> Tuple[int, str]:
    hit, why = _afn_hit(body)
    if hit:
        return 0, "南网协议（Q/CSG1209021-2019）：" + why
    fallback = 7 if default_index == 7 else 0
    name = "国网协议" if fallback == 7 else "南网协议"
    return fallback, (
        "南网/国网链路层同形（L 即整帧、末字节 16H，校验器互判无法区分），"
        "默认使用「%s」，如不符请在顶部协议下拉切换" % name
    )


def _is_645_shape(body: bytes) -> bool:
    """双 68H + 16H 收尾 + 最短 12 字节（645 家族的结构外形）。"""
    return (
        len(body) >= 12
        and body[0] == 0x68
        and body[7] == 0x68
        and body[-1] == 0x16
    )


def _detect_strict_645(raw: bytes, body: bytes, total: int, head_note: str):
    """645 家族：长度域自证（依瓦 12bit 优先，其 COMMAND 低 4 位参与长度）。"""
    if not _is_645_shape(body):
        return None
    try:
        if yw645_wire.frame_total_len(body) == len(body):
            return 13, "依瓦定制645：12bit 长度域自证" + _cs_note(body) + head_note
    except Exception:
        pass
    if frame_deframe.dlt645_frame_len(raw) == total:
        return 6, "DL/T645-2007：双 68H + 控制码 + 数据长度自证" + _cs_note(body) + head_note
    return None


def _detect_698(raw: bytes, body: bytes, total: int, head_note: str):
    """698.45：`68 | L(2B) | C | … | FCS | 16`（无第二个 68H，整帧 = L+2）。"""
    if len(body) < 3 or body[0] != 0x68 or body[-1] != 0x16:
        return None
    if frame_deframe.frame_length_for("dlt698_45", raw) == total:
        return 8, "DL/T 698.45-2017：链路层 L+2 长度自证" + head_note
    return None


def _detect_uplink(body: bytes, head_note: str):
    """南网上行：`68 | L(2B)×2 | 68 | C | A | … | CS | 16`（整帧 = L+8）。"""
    if len(body) < 8 or body[0] != 0x68:
        return None
    try:
        if csg_uplink_wire.frame_total_len(body) == len(body):
            return 14, "南网上行通信规约：长度域重复 + 第二个 68H 自证" + head_note
    except Exception:
        pass
    return None


def _detect_tolerant_645(body: bytes, head_note: str):
    """645 结构但长度域与实际不符（现场偶有坏 L）：仍按 645 提示，不冒充其他协议。"""
    if not _is_645_shape(body):
        return None
    declared = body[9] + 12
    return 6, (
        "DL/T645-2007 结构（双 68H + 16H 收尾）但长度域声明 %d 字节 ≠ 实际 %d 字节，"
        "按 645 解析（解析器会给出正确长度/校验值）" % (declared, len(body))
    ) + _cs_note(body) + head_note


def detect_frame_protocol(
    data: bytes, default_index: Optional[int] = None
) -> Tuple[Optional[int], str]:
    """识别内层报文的协议索引。

    返回 ``(协议索引 | None, 依据/不确定性说明)``。``None`` 表示认不出
    （调用方不应弹窗，只在状态栏提示说明）。

    ``default_index`` 用于「南网/国网」这一组同形结构：它是当前主界面所选协议，
    仅取 0/7 有效，其余情况回落 0。
    """
    if not data:
        return None, "空内容，不是报文"
    raw = bytes(data)
    if len(raw) < MIN_BYTES:
        return None, "不足 %d 字节，不视为内层报文" % MIN_BYTES
    if len(raw) > MAX_BYTES:
        return None, "超过 %d 字节，不按单条报文解析" % MAX_BYTES

    base = wakeup_prefix_len(raw)
    body = raw[base:]
    total = len(raw)
    head_note = "（含 %d 字节 FEH 前导）" % base if base else ""

    # 判据顺序：先特异结构（长度域自证），再同形家族，最后同形默认。
    # ① 645 / ② 698.45 / ③ 南网上行 / ④ HDLC / ⑤ Wrapper / ⑥ 坏 L 的 645 / ⑦ 南网·国网
    for found in (
        _detect_strict_645(raw, body, total, head_note),
        _detect_698(raw, body, total, head_note),
        _detect_uplink(body, head_note),
    ):
        if found:
            return found

    if frame_deframe.hdlc_frame_len(raw) == total:
        return 2, "HDLC/DLMS：7EH 定界自证（输出含首尾 7E）"
    if frame_deframe.frame_length_for("dlms_wrapper", raw) == total:
        return 4, "DLMS Wrapper：版本 0001 + 长度域自证"

    found = _detect_tolerant_645(body, head_note)
    if found:
        return found

    if body and body[0] == 0x68 and body[-1] == 0x16:
        if frame_deframe.frame_length_for("ft12_68", raw) == total:
            idx, why = _south_or_gdw(body, default_index)
            return idx, why + head_note

    return None, "68 家族长度域与 645 / 698.45 / 南网·国网三种结构都不符，无法确定协议"
