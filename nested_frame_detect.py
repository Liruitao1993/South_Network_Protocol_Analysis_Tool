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

#: 数据项标识位数（645 DI 书写序 / 698 OAD 四字节，均 8 位十六进制）
ITEM_CODE_LEN = 8

#: 摘要里「=解析值」的字符上限（超出裁剪成 `…`：摘要列窄，不能把行顶出去）
LABEL_VALUE_MAX = 28

#: 内层报文所在的字段名关键字（只在这些行上做识别；批量逐帧调用，不扫全表）
ITEM_ROW_KEYWORDS = ("报文内容", "数据内容")

#: 摘要里最多列出的数据项标识个数（用户选定：3 个，超出给 `(+N)`）
ITEM_IDS_MAX = 3

# HEX 片段（连续的数字/字母）—— 用于容忍各种分隔符写法
_HEX_RUN = re.compile(r"[0-9A-Fa-f]+")
_HEX_PREFIX = re.compile(r"(?:^|[\s,;:、/|(（])(?:0[xX])")

#: 解析器为「节约显示空间」给长报文的原始值加的省略号（半角三点 / 全角省略号）
_TRUNCATED = re.compile(r"\.{3,}|…")


#: 从原始帧偏移处切帧时依次尝试的长度规则（全部转调 `frame_deframe`）
_LENGTH_STRATEGIES = ("ft12_68", "dlt645", "dlt698_45", "hdlc_7e", "dlms_wrapper")


def frame_at(frame: bytes, start: int) -> Optional[bytes]:
    """从原始帧的 ``start`` 处切出**一条完整报文**（依据报文自身声明的长度）。

    长报文在表格里被省略号截断时，行偏移只给「字段起点」，长度必须按报文自身
    的长度域取。这里依次套用既有长度规则（`frame_deframe` / `yw645_wire` /
    `csg_uplink_wire`），只有切出的字节能被 :func:`detect_frame_protocol` 识别
    才采纳；都不成立返回 ``None``（不猜、不截半截）。
    """
    if not frame or not isinstance(start, int) or start < 0 or start >= len(frame):
        return None
    src = bytes(frame[start:])
    lengths = []
    for strategy in _LENGTH_STRATEGIES:
        try:
            lengths.append(frame_deframe.frame_length_for(strategy, src))
        except Exception:
            continue
    for fn in (yw645_wire.frame_total_len, csg_uplink_wire.frame_total_len):
        try:
            lengths.append(fn(src))
        except Exception:
            continue
    for n in lengths:
        if not isinstance(n, int) or n <= 0 or n > len(src):
            continue
        candidate = src[:n]
        if detect_frame_protocol(candidate)[0] is not None:
            return candidate
    return None


def is_truncated_hex_text(text: object) -> bool:
    """单元格文本是否被省略号截断（`...` / `…`）。

    长报文（HDLC 数据块、协议9 可变区域、PLC RF 透传内容等）在表格「原始值」
    里只显示前若干个字节，其余用省略号代替 —— 这种文本**不能直接当整帧解析**。
    调用方（批量详情双击 / 批量摘要）应改用该行在原始帧中的偏移/长度切片。
    """
    if text is None:
        return False
    return bool(_TRUNCATED.search(str(text)))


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

    返回 ``(协议索引 | None, 依据/不确定性说明)``。``None`` 表示认不出，
    但调用方仍应弹窗让用户手动选协议（以当前协议为初始值，用户在弹窗内切换）。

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


def cell_frame_bytes(
    text: object,
    frame: Optional[bytes] = None,
    start: Optional[int] = None,
    end: Optional[int] = None,
    default_index: Optional[int] = None,
) -> Optional[bytes]:
    """单元格/表格行 → 完整内层报文字节（长报文被省略号截断时按行偏移切片）。

    字节来源优先级：

    1. 行偏移 ``start..end`` 落在原始帧 ``frame`` 内 ⇒ 先取该切片（行范围通常就是
       报文本身）；
    2. 切片不可用或识别不出 ⇒ :func:`frame_at` 按报文自身长度域从 ``frame[start:]``
       切完整一帧；起点前 1~8 字节若像帧头（透传业务码/前导）也在附近定位；
    3. 单元格文本被省略号截断时**只信切片**（文本不完整，直接解析必然失败）；
    4. 文本完整 ⇒ 原样使用（切片只是兜底，不改变既有识别结果）。

    桌面（批量详情双击 / 批量摘要）与 Web（``get_frame_summary``）共用本函数，
    **不要另写一份「按单元格文本解析」或「按偏移切片」的实现**。
    """
    cell_bytes = hex_cell_to_bytes(text)
    sliced = None
    if isinstance(frame, (bytes, bytearray)) and frame:
        frame = bytes(frame)
        if (
            isinstance(start, int)
            and isinstance(end, int)
            and start >= 0
            and end >= start
            and end < len(frame)
        ):
            candidate = frame[start : end + 1]
            if len(candidate) >= MIN_BYTES:
                sliced = candidate
        if isinstance(start, int) and (
            sliced is None
            or detect_frame_protocol(sliced, default_index=default_index)[0] is None
        ):
            refined = frame_at(frame, start)
            if refined is None:
                # 行偏移偶尔落在报文前 1~8 字节（如透传业务码/前导），附近找帧头
                for pos in range(start + 1, min(len(frame), start + 9)):
                    if frame[pos] in (0x68, 0x7E, 0xED, 0xFE, 0x00):
                        refined = frame_at(frame, pos)
                        if refined is not None:
                            break
            if refined is not None:
                sliced = refined
    if is_truncated_hex_text(text):
        return sliced if sliced is not None else cell_bytes
    if cell_bytes is None:
        return sliced
    if sliced is not None:
        # 文本完整却认不出、按偏移切出的帧能认出 ⇒ 以切片为准（偏移比文本更可信）
        if (
            detect_frame_protocol(cell_bytes, default_index=default_index)[0] is None
            and detect_frame_protocol(sliced, default_index=default_index)[0] is not None
        ):
            return sliced
    return cell_bytes


# ══════════════════════════════════════════════════════
# 数据项标识（批量摘要用）：645 → DI，698.45 → OAD
# ══════════════════════════════════════════════════════

# 解析器实例缓存：批量摘要逐帧调用（62999 帧级别），`DLT645Parser()` 构造会加载
# DI 表，每帧新建会把批量拖死。模块级 lazy 单例，**不要改成每帧实例化**。
_PARSER_645 = None
_PARSER_698 = None


def _parser_645():
    """645 解析器单例（延迟导入：解析器模块带 json 表，导入本身不便宜）。"""
    global _PARSER_645
    if _PARSER_645 is None:
        from dlt645_parser import DLT645Parser

        _PARSER_645 = DLT645Parser()
    return _PARSER_645


def _parser_698():
    """698.45 解析器单例（依赖可选包 `crcmod`，导入失败由调用方吞掉）。"""
    global _PARSER_698
    if _PARSER_698 is None:
        from dl_t698_45_parser import DLT69845Parser

        _PARSER_698 = DLT69845Parser()
    return _PARSER_698


def _is_item_code(code: str) -> bool:
    """8 位十六进制（645 DI 书写序 / 698 OAD 四字节）。"""
    return len(code) == ITEM_CODE_LEN and all(c in "0123456789ABCDEF" for c in code)


def _collect_oads(obj, out: list) -> None:
    """递归收集 698 APDU 结果里的 OAD（``OAD`` / ``OAD列表`` 键）。

    只认解析器已经产出的结构（``dl_t698_45_apdu_parser._parse_oad_raw`` 的``原始值``），
    不在这里二次解 APDU —— 那是第二份实现（AGENTS §8 陷阱 101）。
    """
    if isinstance(obj, dict):
        for key, val in obj.items():
            if str(key) in ("OAD", "OAD列表"):
                _oad_values(val, out)
            else:
                _collect_oads(val, out)
    elif isinstance(obj, (list, tuple)):
        for val in obj:
            _collect_oads(val, out)


def _oad_values(node, out: list) -> None:
    """把一个 ``OAD`` 节点（dict / list / 字符串）的原始值取出来。"""
    if isinstance(node, dict):
        raw = str(node.get("原始值") or "").strip().upper()
        if _is_item_code(raw):
            out.append(raw)
        return
    if isinstance(node, (list, tuple)):
        for item in node:
            _oad_values(item, out)
        return
    raw = str(node or "").strip().upper()
    if _is_item_code(raw):
        out.append(raw)


def _brief(text: object, limit: int = LABEL_VALUE_MAX) -> str:
    """压缩成一行并限长（摘要列窄，长文一律裁剪并标 ``…``）。"""
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def _parsed_value_645(res: dict) -> str:
    """从 645 解析结果的 4 元组字段里取「解析值」（优先「数据值」行）。"""
    for row in res.get("fields") or []:
        try:
            name = str(row[0])
        except Exception:
            continue
        if len(row) >= 4 and ("数据值" in name or name.startswith("时间点")):
            value = str(row[2] or "").strip()
            if value:
                return value
    return ""


def _labels_645(data: bytes) -> list:
    """645 内层报文的摘要标签：``DI + 数据项名 + 解析值/曲线首点信息``。

    用户口径（m00589）：摘要不能只有裸 DI 号，要能看出「是什么数据项、值是多少」；
    解析值一律取自解析器输出（``di_desc`` / ``curve`` / 4 元组字段的解析值列），
    不在这里二次换算字节。
    """
    res = _parser_645().parse(bytes(data))
    code = str(res.get("di_code") or "").strip().upper()
    if not _is_item_code(code):
        return []
    name = _brief(res.get("di_desc") or "", 20)
    curve = res.get("curve") or {}
    points = curve.get("points")
    points = points if isinstance(points, int) else 0
    if points > 0:
        head = " ".join(p for p in (code, name) if p)
        span = f"{points}点"
        if curve.get("time"):
            span += f" 起{curve['time']}"
        return [f"{head} {span}"]
    value = _parsed_value_645(res)
    if not name or name.startswith("未知数据标识"):
        # 未登记的 DI：名称本身没有信息量，值是原始字节回显 ⇒ 只给 DI，不编造
        return [code]
    return [f"{code} {name}" + (f"={_brief(value)}" if value else "")]


def item_ids(data: bytes, protocol_index: Optional[int]) -> list:
    """内层报文的**数据项标识**列表（645 → DI / 698.45 → OAD）。

    - 645（协议 6）：``DLT645Parser().parse()`` 的 ``di_code`` 就是书写序 8 位 DI
      （解析器内部 ``int.from_bytes(data[0:4], "little")``，DI 线上低字节在前）。
    - 698.45（协议 8）：递归收集 APDU 结果里的 ``OAD`` / ``OAD列表`` 原始值。
    - 其它协议（含依瓦定制645 的 2 字节 DI）**不取**（PRD 明确不在范围）。
    - 任何异常 / 可选依赖缺失（``crcmod``）⇒ 返回空列表，绝不让摘要抛异常。
    """
    if not data:
        return []
    try:
        if protocol_index == 6:
            res = _parser_645().parse(bytes(data))
            code = str(res.get("di_code") or "").strip().upper()
            return [code] if _is_item_code(code) else []
        if protocol_index == 8:
            found: list = []
            _collect_oads(_parser_698().parse(bytes(data)), found)
            return found
    except Exception:
        return []
    return []


def item_labels(data: bytes, protocol_index: Optional[int]) -> list:
    """摘要用的数据项标签（645 带名称与解析值，698 仍只用 OAD）。"""
    if not data:
        return []
    try:
        if protocol_index == 6:
            return _labels_645(data)
    except Exception:
        pass
    return item_ids(data, protocol_index)


def _cap(ids: list, kind: str) -> str:
    """``<kind>:a,b,c(+N)`` —— 最多 :data:`ITEM_IDS_MAX` 个，超出给计数。"""
    head = ids[:ITEM_IDS_MAX]
    extra = len(ids) - len(head)
    text = ",".join(head)
    return "%s:%s(+%d)" % (kind, text, extra) if extra else "%s:%s" % (kind, text)


def summary_item_ids(
    table_data,
    default_index: Optional[int] = None,
    frame_bytes: Optional[bytes] = None,
) -> str:
    """从解析表提取内层报文的数据项标识，供**批量摘要末尾**追加。

    返回空串 = 这帧不含内嵌 645/698 报文（调用方一个字都不加，PRD R1）；
    否则返回 ``" | DI:06100300"`` / ``" | OAD:00100200"`` 这类可直接拼接的片段。

    只在字段名含「报文内容 / 数据内容」的单元格上做识别（批量逐帧调用，
    不扫全表做 HEX 解析）；识别不到（含南网/国网这种同形不确定）不加标识。

    ``frame_bytes``（可选，原始完整帧）：长报文的「原始值」单元格会被省略号截断，
    传入它后按行偏移从原始帧取全帧（与详情双击同一实现 `cell_frame_bytes`），
    否则截断帧取不出数据项标识。
    """
    if not table_data:
        return ""
    try:
        di_ids: list = []
        oad_ids: list = []
        for row in table_data:
            if not row:
                continue
            name = str(row[0]) if row[0] is not None else ""
            if not any(k in name for k in ITEM_ROW_KEYWORDS):
                continue
            if len(row) < 2:
                continue
            start = row[4] if len(row) > 4 else None
            end = row[5] if len(row) > 5 else None
            if not isinstance(start, int):
                start = None
            if not isinstance(end, int):
                end = None
            data = cell_frame_bytes(
                row[1],
                frame=frame_bytes,
                start=start,
                end=end,
                default_index=default_index,
            )
            if not data:
                continue
            idx, _note = detect_frame_protocol(data, default_index)
            for code in item_labels(data, idx):
                buckets = di_ids if idx == 6 else oad_ids
                if code not in buckets:
                    buckets.append(code)
        parts = []
        if di_ids:
            parts.append(_cap(di_ids, "DI"))
        if oad_ids:
            parts.append(_cap(oad_ids, "OAD"))
        return " | " + " | ".join(parts) if parts else ""
    except Exception:
        return ""


# ══════════════════════════════════════════════════════
# 内嵌报文继续解析（测试方案页收发解析用）：645 / 698.45
# ══════════════════════════════════════════════════════

#: 自动继续解析的内嵌协议索引（6 = DL/T645-2007，8 = DL/T698.45）
EMBEDDED_PARSE_PROTOCOLS = (6, 8)

#: 解析器为已展开的内嵌明细行加的字段名前缀（这些行不能再被当候选）
NESTED_ROW_MARK = "[内嵌"


def embedded_frames(
    table_data,
    frame_bytes: Optional[bytes] = None,
    default_index: Optional[int] = None,
    protocols=EMBEDDED_PARSE_PROTOCOLS,
) -> list:
    """从解析表的字段行提取**完整内嵌 645/698 报文**（按首次出现去重）。

    返回 ``[(协议索引, 报文字节, 识别依据), ...]``。规则：

    - 只认能自证的完整帧（``detect_frame_protocol`` 的长度域自证）；截断或长度
      不自洽的内层字节**不猜、不硬解**；
    - 字段名不是「报文内容 / 数据内容」但单元格文本完整时就用它自身（**不做偏移
      回溯**：``报文长度``、``通信对象地址`` 这类短字段的偏移会误命中后面的内嵌报文）；
    - 字段名含 :data:`NESTED_ROW_MARK` 的派生明细行跳过（避免把已展开的内容再当候选）；
    - 与外层帧字节完全相同（即外层报文自身）跳过；
    - 单行异常吞掉继续下一行，整个函数不抛异常。
    """
    if not table_data:
        return []
    allowed = tuple(int(p) for p in (protocols or ()))
    found: list = []
    seen: set = set()
    outer = bytes(frame_bytes) if isinstance(frame_bytes, (bytes, bytearray)) else None
    for row in table_data:
        try:
            if not row or len(row) < 2:
                continue
            name = str(row[0]) if row[0] is not None else ""
            if NESTED_ROW_MARK in name:
                continue
            payload_like = any(k in name for k in ITEM_ROW_KEYWORDS)
            start = row[4] if len(row) > 4 else None
            end = row[5] if len(row) > 5 else None
            if not isinstance(start, int) or isinstance(start, bool):
                start = None
            if not isinstance(end, int) or isinstance(end, bool):
                end = None
            own = hex_cell_to_bytes(row[1])
            if own is not None and not payload_like:
                data = own
            else:
                data = cell_frame_bytes(
                    row[1],
                    frame=outer,
                    start=start,
                    end=end,
                    default_index=default_index,
                )
            if not data or (outer is not None and data == outer):
                continue
            idx, note = detect_frame_protocol(data, default_index)
            if idx is None or (allowed and idx not in allowed):
                continue
            key = (idx, data)
            if key in seen:
                continue
            seen.add(key)
            found.append((idx, data, note))
        except Exception:
            continue
    return found
