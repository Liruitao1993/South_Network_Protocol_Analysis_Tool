# -*- coding: utf-8 -*-
"""「测试方案」页的日志报文解析渲染（纯逻辑，禁止 import Qt）。

用户口径（2026-12-14）：
- 测试方案页要**支持日志报文的解析能力**：按当前选中协议解析，输出**纯文字**的
  解析格式（不是表格），便于把设备应答直接贴进记录/报告；
- 输入既可能是**日志行**（带时间戳/前缀，含一帧或多帧），也可能是行里那串 hex
  响应帧，因此调用方负责先「剥离前缀 + 提取帧」，本模块只做「帧 → 对齐文本」。

排版复用 `testpage_render.format_table_rows`（与 698/645/国网测试页同一套四列口径，
CJK 按 2 列宽对齐、超宽截断），不在本文件另写一份。
"""

from __future__ import annotations

from typing import Callable, List, Sequence

from nested_frame_detect import embedded_frames
from testpage_render import format_table_rows

#: 一次最多展开多少帧（日志行里可能连着几十帧，避免刷屏到无法阅读）
MAX_FRAMES = 20

#: 每帧原始报文的展示上限（纯文本输出，太长直接截断并标长度）
RAW_KEEP = 96


def _hex_of(frame) -> str:
    """提取器输出的元素可能是 ``hex`` 字符串，也可能是 ``(hex, ed_type, line_no)``。"""
    if isinstance(frame, (tuple, list)):
        frame = frame[0] if frame else ""
    return str(frame or "").strip()


def _as_bytes(hex_str: str) -> bytes | None:
    """hex 串 → bytes（容忍空格；奇数长度丢末尾字符；非法字符返回 None）。"""
    compact = "".join(ch for ch in hex_str if not ch.isspace())
    if len(compact) % 2:
        compact = compact[:-1]
    try:
        return bytes.fromhex(compact) if compact else None
    except ValueError:
        return None


def _raw_preview(data: bytes) -> str:
    """原始报文的单行展示（超长截断并标总长；外层帧与内嵌帧共用）。"""
    raw_show = " ".join(f"{b:02X}" for b in data)
    if len(raw_show) > RAW_KEEP:
        raw_show = raw_show[:RAW_KEEP] + f" …（共 {len(data)} 字节）"
    return raw_show


def _append_nested_sections(
    lines: List[str],
    rows: List,
    outer: bytes,
    nested_parse,
    default_index,
) -> None:
    """把外层解析结果里的内嵌 645/698 报文展开成独立段。

    只展开**一层**（内层解析结果里再出现同类字段不再递归，避免 645/698 互为内层
    时形成循环）；没有候选时一个字都不追加。
    """
    if nested_parse is None or not rows:
        return
    try:
        candidates = embedded_frames(rows, frame_bytes=outer, default_index=default_index)
    except Exception:  # noqa: BLE001 —— 识别失败不影响外层解析输出
        return
    for n, (idx, data, note) in enumerate(candidates, 1):
        try:
            name, inner_rows = nested_parse(data, idx)
        except Exception as exc:  # noqa: BLE001 —— 单个内嵌帧异常不能吞掉整段
            lines.append("")
            lines.append(f"内嵌报文 {n} 解析异常：{exc}")
            continue
        lines.append("")
        lines.append(
            f"===== 内嵌报文 {n}：{name or f'协议{idx}'}（{len(data)} 字节）====="
        )
        if note:
            lines.append(f"内嵌依据：{note}")
        lines.append(f"原始：{_raw_preview(data)}")
        inner_rows = inner_rows or []
        if inner_rows:
            lines.extend(format_table_rows(inner_rows))
        else:
            lines.append("（内嵌报文没有可解析字段）")


def render_log_parse(
    text: str,
    protocol_name: str,
    frames: Sequence,
    parse_table: Callable[[bytes], List],
    max_frames: int = MAX_FRAMES,
    *,
    nested_parse: Callable[[bytes, int], tuple] | None = None,
    default_index: int | None = None,
) -> str:
    """日志/报文 → 纯文字解析（多帧分段）。

    Args:
        text: 用户原始输入（仅用于给出字符数，不做二次清洗）
        protocol_name: 当前协议名（如 ``[0] 南网协议 (Q/CSG1209021-2019)``）
        frames: 已提取的帧（hex 串或提取器元组）
        parse_table: ``(bytes) -> [(字段, 原始值, 解析值, 说明[, start, end]), ...]``
        max_frames: 最多展开帧数，超出只提示数量
        nested_parse: 可选，``(bytes, 协议索引) -> (协议显示名, 内层解析行)``；
            提供时把外层结果里的**完整内嵌 645/698 报文**展开成独立段
        default_index: 外层协议索引（仅用于南网/国网同形结构的默认判定）

    Returns:
        纯文字（行以 ``\\n`` 分隔），始终非空：识别不到帧时给出可读原因。
    """
    raw_text = str(text or "")
    frame_list = list(frames or [])
    lines: List[str] = [
        f"协议：{protocol_name}",
        f"输入：{len(raw_text)} 字符，识别 {len(frame_list)} 帧",
    ]
    if not frame_list:
        lines += [
            "",
            "未识别到报文帧。",
            "可能原因：",
            "· 当前协议与报文格式不匹配（先确认「协议选择」是报文的实际协议）；",
            "· 输入只剩日志文字、报文被换行拆断；",
            "· 报文被截断（长度域声明多于实收字节）。",
        ]
        return "\n".join(lines)

    shown = frame_list[: max(0, int(max_frames))]
    for idx, frame in enumerate(shown, 1):
        hex_str = _hex_of(frame)
        data = _as_bytes(hex_str)
        lines.append("")
        if not data:
            lines.append(f"===== 帧 {idx}：不是有效十六进制，跳过 =====")
            continue
        lines.append(f"===== 帧 {idx}（{len(data)} 字节）=====")
        lines.append(f"原始：{_raw_preview(data)}")
        try:
            rows = parse_table(data) or []
        except Exception as exc:  # noqa: BLE001 —— 单帧解析异常不能吞掉整段输出
            lines.append(f"解析异常：{exc}")
            continue
        if not rows:
            lines.append("（该帧没有可解析字段：可能不是完整帧，或协议元数据未登记）")
            continue
        lines.extend(format_table_rows(rows))
        _append_nested_sections(lines, rows, data, nested_parse, default_index)

    if len(frame_list) > len(shown):
        lines.append("")
        lines.append(f"…（共 {len(frame_list)} 帧，此处只展开前 {len(shown)} 帧）")
    return "\n".join(lines)


__all__ = ["MAX_FRAMES", "RAW_KEEP", "render_log_parse"]
