#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""南网解析工具 - MCP（Model Context Protocol）服务器。

让任意支持 MCP 的 AI Agent（Claude Desktop / Cursor / Codex / Cherry Studio /
Dify / 自研 Agent 等）接入本工具，完成报文解析、组帧、校验、帧提取、地址替换、
协议字典查询、串口收发与响应解析等能力。

用法：
    python mcp_server.py                        # stdio 模式（MCP 客户端默认方式）
    python mcp_server.py --transport sse        # SSE 模式（http://127.0.0.1:8765/sse）
    python mcp_server.py --transport http       # Streamable HTTP（http://127.0.0.1:8765/mcp）
    python mcp_server.py --list-tools           # 列出全部 MCP 工具（自检）
    python mcp_server.py --call parse_frame '{"frame_hex":"68 0E ... 16","protocol":0}'

多协议支持（索引 0~15，与桌面 GUI 一致）：
    0 南网协议 / 1 PLC RF / 2 HDLC·DLMS / 3 DLMS-APDU(国网) / 4 DLMS-Wrapper /
    5 DLMS-APDU / 6 DLT645-2007 / 7 国网协议 / 8 698.45 / 9 新一代载波 /
    10 国网新一代 / 11 HDC 1.0 / 12 模组化接口 / 13 依瓦定制645 /
    14 南网上行通信规约 / 15 Modbus
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any, Dict, List, Optional, Union

# 保证从任意工作目录启动都能 import 项目模块
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import mcp_service as svc  # noqa: E402

try:
    from fastmcp import FastMCP
except ImportError as _fastmcp_exc:  # pragma: no cover - 仅在真正启动 MCP 服务器时需要
    FastMCP = None  # type: ignore[assignment]
    _FASTMCP_IMPORT_ERROR = _fastmcp_exc
else:
    _FASTMCP_IMPORT_ERROR = None


SERVER_NAME = "南网解析工具"
SERVER_VERSION = "1.0.0"
SERVER_INSTRUCTIONS = (
    "电力通信报文解析与组帧工具（南网/国网/698.45/DLT645/HDLC-DLMS/新一代载波/HDC/模组化/依瓦645/南网上行/Modbus 等 16 种协议）。\n"
    "典型流程：\n"
    "1) 不确定协议时先调用 detect_protocol，或先 list_protocols 查看协议索引与能力；\n"
    "2) 解析单帧用 parse_frame（protocol 可传索引/协议名，或留空自动识别）；日志多帧用 parse_stream，\n"
    "   只取报文帧用 extract_frames；结构/校验和核对用 validate_frame；\n"
    "3) 组帧：先 list_frame_commands 找命令，再 get_frame_command_schema 看字段名/默认值，\n"
    "   最后 generate_frame(protocol, command, params) 生成帧（返回 frame_hex 并自动回读自检）；\n"
    "4) 改表地址并重算校验用 replace_frame_address；查 DI/OI/AFN 等字典用 lookup_dictionary；\n"
    "5) 解析失败/字段看不懂：先 diagnose_frame，再 search_protocol_docs / get_doc_section 查文档依据；\n"
    "   能声明式补充时 propose_overlay，结构/校验复杂时 propose_parser_plugin 写本地解析脚本；\n"
    "   必须 validate_overlay / validate_parser_plugin 通过后再 promote_*，失败保持 candidate，可用 rollback_evolution_asset 回滚。\n"
    "6) 串口控制：serial_list_ports / serial_status 看端口与当前状态；serial_open 打开（如 COM16 9600 E 校验）；\n"
    "   generate_frame 组好请求帧后 serial_send 发送并等待应答（可传 protocol 自动分帧/解析）；serial_read 读取缓冲；serial_close 关闭。\n"
    "   serial_open / serial_send / serial_close 属于写操作，桌面端询问模式会请求确认。\n"
    "所有工具失败时返回 {ok: false, error: ...}，不会抛异常。"
)

mcp = None
if FastMCP is not None:
    mcp = FastMCP(
        name=SERVER_NAME,
        version=SERVER_VERSION,
        instructions=SERVER_INSTRUCTIONS,
    )


# ══════════════════════════════════════════════════════════════════════
# MCP 工具定义（全部委托 mcp_service）
# ══════════════════════════════════════════════════════════════════════

ProtocolArg = Union[int, str, None]


def list_protocols() -> Dict[str, Any]:
    """列出本工具支持的全部协议（索引、名称、别名、解析级别、是否支持组帧/校验）。

    返回的 index 就是其他工具里 protocol 参数可用的协议索引（0~15）。
    """
    return svc.list_protocols()


def detect_protocol(text: str, default_protocol: int = 0) -> Dict[str, Any]:
    """根据报文特征自动识别协议索引（不确定用什么协议解析时先调它）。

    Args:
        text: 十六进制报文（可带空格/换行/日志前缀；会取最长连续 hex 段）或整段日志。
        default_protocol: 南网/国网链路层同形时的默认索引（0=南网，7=国网）。
    """
    return svc.detect_protocol(text, default_protocol=default_protocol)


def parse_frame(
    frame_hex: Optional[str] = None,
    protocol: ProtocolArg = None,
    parse_level: Optional[str] = None,
    frame_type: Optional[str] = None,
    channel: Optional[str] = None,
    include_rows: bool = True,
    include_parsed: bool = False,
    max_rows: int = 1000,
    verify: bool = False,
    row_offset: int = 0,
    parse_ref: Optional[str] = None,
) -> Dict[str, Any]:
    """解析单帧报文（一帧 hex），返回状态、摘要、帧类型与逐字段解析表。

    长帧分页：成功解析会返回 ``parse_ref``；如果 ``has_more=true``，用
    ``parse_frame(parse_ref=..., row_offset=next_row_offset, max_rows=60)``
    继续取后续 rows，直到 ``has_more=false``。分页时无需重传 frame_hex。

    Args:
        frame_hex: 十六进制报文，如 "68 0E 00 00 00 00 01 00 01 E8 00 05 EF 16"；
            传了 parse_ref 时可省略。
        protocol: 协议索引（0~15）或协议名/别名（"南网"、"645"、"698"、"国网"…）；
            留空/"auto" 时自动识别。
        parse_level: 解析级别（仅协议 8/9/10/11 有效）。
            698(8)：auto/frame/apdu/data；
            新一代(9)：auto/fc_pb/fc_efc/fc_only/app/mac_only/pb_only/mac_concat；
            国网新一代(10)/HDC(11)：auto/fc_only/fc_pb/fc_mac/mac_only/pb_only/app。
        frame_type: 新一代 PB 帧类型（仅协议 9 的 pb_only 场景，一般不用）。
        channel: 载波通道 plc / hrf（默认 plc；ED 包装帧会自动按物理信道识别）。
        include_rows: 是否返回逐字段解析表 rows（默认 True）。大帧/只看摘要时可设 False。
        include_parsed: 是否附带解析器原始 parse() 结构化结果（dict，默认 False）。
        max_rows: rows 最大返回行数（超出的截断并标记 rows_truncated）。
        verify: 是否附带协议校验器结果 validation（默认 False）。
        row_offset: rows 起始行偏移（默认 0；配合 parse_ref 分页）。
        parse_ref: 上一次 parse_frame / serial_send 返回的解析缓存引用（分页读取 rows）。

    返回 rows 每行字段：字段 / 原始值 / 解析值 / 说明 / 起始偏移 / 结束偏移 / 子字段。
    状态 status 为 "成功"/"失败"；失败时 summary 给出原因。
    返回含 parse_ref / row_count / rows_returned / has_more / next_row_offset。
    """
    return svc.parse_frame(
        frame_hex,
        protocol=protocol,
        parse_level=parse_level,
        frame_type=frame_type,
        channel=channel,
        include_rows=include_rows,
        include_parsed=include_parsed,
        max_rows=max_rows,
        verify=verify,
        row_offset=row_offset,
        parse_ref=parse_ref,
    )


def parse_stream(
    text: str,
    protocol: ProtocolArg = None,
    parse_level: Optional[str] = None,
    frame_type: Optional[str] = None,
    channel: Optional[str] = None,
    max_frames: int = 200,
    include_rows: bool = False,
    max_rows: int = 300,
) -> Dict[str, Any]:
    """从日志/多帧文本中提取每一帧并逐帧解析（批量解析）。

    Args:
        text: 日志或含多帧的文本（支持监控日志前缀、时间戳、一行多帧等）。
        protocol: 协议索引/名称；留空时自动猜测协议。
        parse_level/frame_type/channel: 同 parse_frame。
        max_frames: 最多解析多少帧（默认 200，超出返回 truncated=true）。
        include_rows: 每帧是否附带逐字段 rows（默认 False，只返回摘要）。
        max_rows: 每帧 rows 最大行数（include_rows=True 时生效）。

    返回 frame_count / success_count / failed_count 与 frames 列表
    （每帧：index、frame_hex、status、frame_type、summary，可选 rows）。
    """
    return svc.parse_stream(
        text,
        protocol=protocol,
        parse_level=parse_level,
        frame_type=frame_type,
        channel=channel,
        max_frames=max_frames,
        include_rows=include_rows,
        max_rows=max_rows,
    )


def extract_frames(text: str, protocol: Union[int, str], parse_level: Optional[str] = None, limit: int = 0) -> Dict[str, Any]:
    """按协议分帧策略从日志/文本中提取报文帧（只提帧不解析）。

    Args:
        text: 日志或文本。
        protocol: 协议索引或名称。
        parse_level: 协议 9/10/11 日志剥离用解析级别（默认 auto）。
        limit: 最多返回多少帧（0=全部）。
    """
    return svc.extract_frames(text, protocol, parse_level=parse_level, limit=limit)


def validate_frame(frame_hex: str, protocol: Union[int, str]) -> Dict[str, Any]:
    """用协议校验器校验报文（起始符/长度/校验和/CRC 等逐项检查）。

    返回 valid（整体是否通过）、summary 以及 checks 列表：
    每项含 名称 / 状态(pass|fail|warn) / 期望 / 实际 / 说明。
    """
    return svc.validate_frame(frame_hex, protocol)


def list_frame_commands(protocol: Union[int, str], keyword: str = "", limit: int = 100) -> Dict[str, Any]:
    """列出某协议可组帧的命令/模板（组帧前先查这个）。

    Args:
        protocol: 协议索引或名称。支持组帧：0 南网、6 DLT645、7 国网、8 698.45、
            9 新一代载波、12 模组化、13 依瓦645、14 南网上行、15 Modbus。
        keyword: 名称/编号/别名关键词（支持自然语言，如 "国网 CCO 详细版本"、
            "CCO 版本"、"240:62"；国网详细版本命令为 240:62）。
        limit: 最多返回条数（0=全部）。

    每条命令给出 id（供 get_frame_command_schema / generate_frame 使用）与名称。
    """
    return svc.list_frame_commands(protocol, keyword=keyword, limit=limit)


def get_frame_command_schema(protocol: Union[int, str], command: str) -> Dict[str, Any]:
    """查看某条组帧命令的参数字段定义（字段名/类型/默认值/说明）与地址参数说明。

    Args:
        protocol: 协议索引或名称。
        command: list_frame_commands 返回的命令 id，例如：
            0 南网: "E8000203"（DI 4 字节 hex）
            6 645: "req:11" / "rsp:11"（方向:功能码 hex）
            7 国网: "1:1"（afn:fn，支持 0x 前缀）
            8 698: "GET-Request/get_normal"
            9 新一代: 模式键如 "loopback"、"link"（链路层组帧）
            12 模组化: 模板键如 "get_module_info"，或 "raw"
            13 依瓦645: 模板键如 "read_dev_type"，或 "custom"
            14 南网上行: "tpl:0" 或模板名
            15 Modbus: "03" / "10" 等功能码 hex

    国网协议(7)还会返回 aliases（别名）、priority（推荐排序）与 doc（纯文本说明），
    例如 command="240:62" 即「查询CCO详细版本信息（LME扩展）」。
    """
    return svc.get_frame_command_schema(protocol, command)


def generate_frame(protocol: Union[int, str], command: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """按协议与命令组帧，返回 frame_hex（空格分隔大写 hex）并默认自动回读解析自检。

    params 为参数对象，通用约定：
      - "fields": {字段名: 值}  —— 字段名取自 get_frame_command_schema；
        也可直接把字段放在 params 顶层（与保留参数不冲突时）。
      - "verify": False 可关闭生成后的回读自检（默认开启）。
    各协议常用参数：
      0 南网: fields、src_addr/dst_addr（12 位 hex）、dir_flag、prm、add_flag
      6 645: fields（如 {"数据标识 DI":"00010000"}）、addr（表地址，缺省用命令默认地址）
      7 国网: fields、src_addr/dst_addr、relay_addrs、info（信息域配置覆盖）、extra_data
      8 698: fields、sa（在线 hex，含地址特征字节）/sa_raw+sa_len/sa_broadcast、
             ca、dir_bit、prm_bit、seg_bit、sc_bit、func_code
      9 新一代: fields/模式字段、msg_port、msg_id、header、ed、layer（app/business/ed/mpdu）；
             command="link" 时按 LinkFrameConfig 字段组链路层 MPDU（msdu_payload 等）
      12 模组化: 模板参数 fid；command="raw" 时 data_hex、func、dir_bit、prm、fid
      13 依瓦645: 模板可传 addr / mode / items / body；command="custom" 必须 mode+addr
      14 南网上行: 模板默认信息体，可覆盖 bodies / info / a1 / a2 / a3 / dir_up 等
      15 Modbus: mode(rtu/tcp)、slave、address、quantity、value、values、data_hex、pdu_hex
    """
    return svc.generate_frame(protocol, command, params)


def replace_frame_address(frame_hex: str, protocol: Union[int, str], addresses: Dict[str, Any]) -> Dict[str, Any]:
    """替换报文中的地址字段并自动重算校验和（支持协议 0/6/7/8/13/14）。

    Args:
        frame_hex: 原报文 hex。
        protocol: 协议索引或名称。
        addresses: 地址字段字典，键名见各协议：
            0 南网: {"src": "12位表号", "dst": "..."}
            6 645: {"addr": "12位表号"}（或 6 字节 hex）
            7 国网: {"src": "...", "dst": "..."}
            8 698: {"sa": "书写序 hex", "ca": "0~255"}
            13 依瓦645: {"addr": "12位十进制表号"}
            14 南网上行: {"a2": "终端地址(十进制)"}
    """
    return svc.replace_frame_address(frame_hex, protocol, addresses)


def lookup_dictionary(protocol: Union[int, str], keyword: str, limit: int = 50) -> Dict[str, Any]:
    """按协议查询数据字典（645 DI / 698 OI / 南网 DI / 国网 AFN·Fn / 南网上行 DI）。

    Args:
        protocol: 0 南网 DI、6 DLT645 DI、7 国网 AFN·Fn、8 698 OI、14 南网上行 DI。
        keyword: 中文名称或编号关键字（如 "正向有功"、"0001"、"E8"、"有功"）。
        limit: 最多返回条数（默认 50）。
    """
    return svc.lookup_dictionary(protocol, keyword, limit=limit)


# ── 测试方案页（读写方案 + 离线判定）─────────────────────────────────


def get_test_plan(case_id: Optional[str] = None, include_steps: bool = True) -> Dict[str, Any]:
    """读取桌面端「测试方案」页的方案（test_plan.json）：用例列表 + 选中用例的步骤。

    Args:
        case_id: 用例 id 或唯一名称；留空/"active" = 当前活动用例。
        include_steps: 是否返回步骤详情（默认 True）。

    返回 plan_path、active_case、cases 概览，以及 case（含 steps：name/frame_hex/
    match_rule/match_mode/timeout_ms/send_enabled/match_enabled/verdict/…）。
    """
    return svc.get_test_plan(case_id=case_id, include_steps=include_steps)


def save_test_case(
    name: Optional[str] = None,
    steps: Optional[list[dict[str, Any]]] = None,
    case_id: Optional[str] = None,
    description: Optional[str] = None,
    round_count: Optional[int] = None,
    round_gap_ms: Optional[int] = None,
    enabled: Optional[bool] = None,
    active: bool = False,
    append: bool = False,
) -> Dict[str, Any]:
    """新建/更新一个测试用例并写回 test_plan.json（原子写，保留其它用例）。

    Args:
        name: 用例名称（更新时可省略 = 保留原名）。
        steps: 步骤对象数组；每步字段同测试方案页：
            name、frame_hex（发送帧）、match_rule（匹配规则，XX 通配）、
            match_mode（"HEX" / "HEX包含" / "ASCII"）、timeout_ms（默认 2000）、
            send_enabled、match_enabled、response_frame（自动应答帧）、repeat_count、
            verdict（{"logic":"all|any","conditions":[{"group","field","op","expected","enabled"}]}）。
            缺省字段按页面默认值补齐。更新已有用例时：步骤里带 step_id 可保留原
            稳定 ID（分支/循环目标依赖它）；不带 step_id 会分配新 ID。
        case_id: 不传 = 新建用例；传已有用例 id/唯一名称 或 "active" = 更新该用例。
        description / round_count / round_gap_ms / enabled: 用例级可选设置。
        append: true 且更新已有用例时 = 追加 steps（默认替换）。
        active: true = 把该用例设为活动用例。

    返回 case_id、step_count、steps 概要、warnings（判决条件检查）与注意事项。
    注意：桌面端若正打开测试方案页，请重新加载/重启桌面端以免旧内存覆盖文件。
    """
    return svc.save_test_case(
        name=name, steps=steps, case_id=case_id, description=description,
        round_count=round_count, round_gap_ms=round_gap_ms, enabled=enabled,
        active=active, append=append,
    )


def delete_test_case(case_id: str) -> Dict[str, Any]:
    """删除一个测试用例（id 或唯一名称）；至少保留一个用例。"""
    return svc.delete_test_case(case_id)


def evaluate_verdict(
    frame_hex: str,
    protocol: Union[int, str],
    conditions: list[dict[str, Any]],
    logic: str = "all",
) -> Dict[str, Any]:
    """按判决条件离线判定一帧响应报文（测试方案页「判决」的纯逻辑版）。

    Args:
        frame_hex: 响应帧十六进制。
        protocol: 协议索引或名称（判决基于该协议的 parse() 结构化结果；
            0/6/8/15 等支持，国网/新一代等无 parse() 的解析器会返回「无法判定」）。
        conditions: 条件数组，每条 {"group":"地址或#序号(可空)","field":"字段名",
            "op":"eq|ne|contains|not_contains|regex|in|not_in|gt|ge|lt|le|exists|absent",
            "expected":"期望值","enabled":true}。
        logic: "all"（全部满足，默认）或 "any"（任一满足）。

    返回 passed（true/false/null=无法判定）、result、passed_count/failed_count、
    lines（逐条明细）、condition_problems。
    """
    return svc.evaluate_verdict(frame_hex, protocol, conditions, logic=logic)


def check_test_step(
    response_hex: str,
    step: Union[int, str, dict[str, Any]],
    protocol: Optional[Union[int, str]] = None,
    case_id: Optional[str] = None,
) -> Dict[str, Any]:
    """用测试方案的一个步骤离线核对响应帧（匹配规则 + 判决条件）。

    Args:
        response_hex: 收到的响应报文。
        step: 步骤序号（从 1 开始）、step_id、步骤名，或内联步骤对象
            （如 {"match_rule":"682F0080","match_mode":"HEX包含",
            "verdict":{"logic":"all","conditions":[...]}}）。
        protocol: 判决解析用协议（建议显式给）；省略时按响应帧自动识别。
        case_id: 步骤来自方案文件时选哪个用例（默认活动用例）。

    返回 passed（true=通过 / false=失败 / null=无法判定或忽略）、result（通过/不通过/
    无法判定/忽略）、match（规则匹配结果）、verdict（判决明细 lines 等）、step 信息。
    """
    return svc.check_test_step(response_hex, step, protocol=protocol, case_id=case_id)


# ══════════════════════════════════════════════════════════════════════
# 串口控制：列端口 / 状态 / 打开 / 发送等待 / 读取 / 关闭
# ══════════════════════════════════════════════════════════════════════

def serial_list_ports() -> Dict[str, Any]:
    """列出系统可用串口（端口名与描述）；打开前先用它确认 COM 端口号。"""
    return svc.serial_list_ports()


def serial_status() -> Dict[str, Any]:
    """读取当前串口连接状态：是否已打开、端口、波特率、校验位、数据位、停止位与待读字节数。"""
    return svc.serial_status()


def serial_open(
    port: str,
    baudrate: int = 9600,
    parity: str = "N",
    bytesize: int = 8,
    stopbits: float = 1.0,
) -> Dict[str, Any]:
    """按指定参数打开串口（或切换到新参数）；已相同参数打开时幂等返回。

    Args:
        port: 串口名，如 "COM16"。
        baudrate: 波特率（默认 9600）。
        parity: 校验位：N/E/O 或 无/偶/奇（默认 N 无校验；E=偶校验）。
        bytesize: 数据位（5/6/7/8，默认 8）。
        stopbits: 停止位（1/1.5/2，默认 1）。

    桌面端此工具会复用主窗口串口并同步顶栏状态；属于写操作，询问模式需确认。
    """
    return svc.serial_open(
        port,
        baudrate=baudrate,
        parity=parity,
        bytesize=bytesize,
        stopbits=stopbits,
    )


def serial_send(
    frame_hex: str,
    protocol: ProtocolArg = None,
    wait_ms: int = 3000,
    quiet_ms: int = 300,
    parse_response: bool = True,
    include_rows: bool = True,
    max_rows: int = 40,
) -> Dict[str, Any]:
    """向已打开的串口发送十六进制报文并等待应答；可选按协议分帧并解析响应。

    等待策略：收到完整帧（按协议长度域/定界符自证）立即返回；长帧（如国网
    240:62 的 1919 字节应答）默认最多等 3000ms，不会被 120ms 静默提前截断。
    解析结果含 parse_ref；rows 未取完时按 parse_hint 用
    parse_frame(parse_ref=..., row_offset=next_row_offset, max_rows=60) 分页。

    Args:
        frame_hex: 要发送的十六进制报文（空格可有可无）。
        protocol: 响应分帧/解析使用的协议索引或名称；国网协议必须显式传 7（"国网"），
            因为南网/国网链路层同形，留空自动识别会按南网(0)解析。留空仅建议用于
            确定是南网/645/698 等可自证帧。
        wait_ms: 等待应答的最长毫秒数（默认 3000，0~30000）。
        quiet_ms: 收全一帧前的静默毫秒数（默认 300，收全完整帧会立即返回）。
        parse_response: 是否对收到的帧调用 parse_frame（默认 True）。
        include_rows: 解析响应时是否返回逐字段 rows（默认 True）。
        max_rows: 每帧解析 rows 最大行数（默认 40；超出返回 parse_ref 分页）。

    返回 tx_hex / rx_hex / frames / frame_count / timed_out / elapsed_ms，
    parse_response=True 时附带 parsed_frames（或 parsed_raw）。
    发送成功但无应答时 ok=true 且 timed_out=true；属于写操作，询问模式需确认。
    """
    return svc.serial_send(
        frame_hex,
        protocol=protocol,
        wait_ms=wait_ms,
        quiet_ms=quiet_ms,
        parse_response=parse_response,
        include_rows=include_rows,
        max_rows=max_rows,
    )


def serial_read(
    timeout_ms: int = 500,
    protocol: ProtocolArg = None,
    parse_response: bool = True,
    include_rows: bool = True,
    max_rows: int = 40,
) -> Dict[str, Any]:
    """读取串口已到达/等待到达的数据（不发送），按协议分帧并自动解析响应。

    Args:
        timeout_ms: 无数据时最多等待毫秒数（默认 500，0 表示立即读取缓冲）。
        protocol: 分帧/解析所用协议索引或名称（如 7/"国网"）；留空按 68 帧启发式切帧。
        parse_response: 是否对收到的帧调用 parse_frame（默认 True）。
        include_rows: 解析响应时是否返回逐字段 rows（默认 True）。
        max_rows: 每帧解析 rows 最大行数（默认 40；超出返回 parse_ref 分页）。

    返回 rx_hex / rx_byte_length / frames / frame_count / timed_out / elapsed_ms，
    以及 parsed_frames（含 parse_ref，便于长帧分页）。
    """
    return svc.serial_read(
        timeout_ms=timeout_ms,
        protocol=protocol,
        parse_response=parse_response,
        include_rows=include_rows,
        max_rows=max_rows,
    )


def serial_close() -> Dict[str, Any]:
    """关闭当前串口（未打开时也返回成功）；属于写操作，询问模式需确认。"""
    return svc.serial_close()


# ══════════════════════════════════════════════════════════════════════
# 桌面 GUI 自动化 + 档案管理页语义工具（需桌面端主窗口在线）
# ══════════════════════════════════════════════════════════════════════

def gui_get_state() -> Dict[str, Any]:
    """读取桌面主窗口当前状态：当前标签页、当前协议、串口连接、可见对话框。"""
    return svc.gui_get_state()


def gui_list_tabs() -> Dict[str, Any]:
    """列出主窗口所有可见标签页（索引、标题、是否当前页）。"""
    return svc.gui_list_tabs()


def gui_select_tab(tab: Any) -> Dict[str, Any]:
    """切换主窗口标签页。

    Args:
        tab: 标签页索引或标题（如 5 / "档案管理" / "archive"）。
    """
    return svc.gui_select_tab(tab)


def gui_list_widgets(
    tab: Any = None,
    scope: str = "tab",
    include_hidden: bool = False,
    filter: str = "",
    limit: int = 200,
) -> Dict[str, Any]:
    """列出桌面控件树（DevTools 风格），返回带 ref 的控件列表。

    Args:
        tab: 标签页索引/标题；scope=tab 时使用，留空=当前标签页。
        scope: tab（默认）/ window / dialog（当前弹窗）/ dialogs（全部可见弹窗）。
        include_hidden: 是否包含隐藏控件。
        filter: 关键字过滤（文本/对象名/类名/提示）。
        limit: 最多返回条数（默认 200）。
    """
    return svc.gui_list_widgets(
        tab=tab, scope=scope, include_hidden=include_hidden,
        filter=filter, limit=limit,
    )


def gui_inspect_widget(ref: str) -> Dict[str, Any]:
    """查看控件详情（文本/值/提示/几何/可点击或可编辑）。

    Args:
        ref: gui_list_widgets 返回的 ref（w1…）或 objectName / "text:文字"。
    """
    return svc.gui_inspect_widget(ref)


def gui_click(target: str, wait_ms: int = 0) -> Dict[str, Any]:
    """点击按钮/复选框/单选框（异步排入事件循环，避免弹窗卡死桥接）。

    Args:
        target: ref、objectName 或 "text:按钮文字"。
        wait_ms: 点击后等待毫秒数并附带最新窗口状态（0=不等待）。
    """
    return svc.gui_click(target, wait_ms=wait_ms)


def gui_set_value(target: str, value: Any) -> Dict[str, Any]:
    """修改输入框/文本框/下拉框/复选框/数字框的值。

    Args:
        target: ref、objectName 或 "text:控件文字"。
        value: 新值（下拉框可传文本或索引；复选框传 true/false）。
    """
    return svc.gui_set_value(target, value)


def gui_set_protocol(protocol: Any) -> Dict[str, Any]:
    """切换主窗口当前协议（索引 / 协议名 / 别名，如 0、'南网'、'国网'、7）。"""
    return svc.gui_set_protocol(protocol)


def gui_screenshot(path: Optional[str] = None) -> Dict[str, Any]:
    """截取主窗口为 PNG 图片（默认保存到工作区 agent_screenshots/）。

    Args:
        path: 可选保存路径；留空自动按时间戳命名。
    """
    return svc.gui_screenshot(path)


def archive_get_state(
    include_rows: bool = True,
    log_tail: int = 0,
    max_rows: int = 500,
) -> Dict[str, Any]:
    """读取档案管理页完整状态（配置/运行态/表格行/统计/可选日志尾部）。"""
    return svc.archive_get_state(
        include_rows=include_rows, log_tail=log_tail, max_rows=max_rows,
    )


def archive_get_log(limit: int = 100) -> Dict[str, Any]:
    """读取档案管理页操作日志尾部（发送/接收/应答/超时）。"""
    return svc.archive_get_log(limit)


def archive_set_config(
    protocol_mode: Optional[str] = None,
    src_addr: Optional[str] = None,
    dst_addr: Optional[str] = None,
    dir: Any = None,
    prm: Any = None,
    add: Any = None,
    gdw_src_addr: Optional[str] = None,
    gdw_dst_addr: Optional[str] = None,
    gdw_dir: Any = None,
    gdw_prm: Any = None,
    gdw_comm_module: Any = None,
    gdw_relay_level: Any = None,
    gdw_seq: Any = None,
    copy_count: Optional[int] = None,
    timeout_ms: Optional[int] = None,
) -> Dict[str, Any]:
    """修改档案管理页配置（协议模式/南网与国网帧参数/抄读次数与超时）。"""
    return svc.archive_set_config(
        protocol_mode=protocol_mode, src_addr=src_addr, dst_addr=dst_addr,
        dir=dir, prm=prm, add=add, gdw_src_addr=gdw_src_addr,
        gdw_dst_addr=gdw_dst_addr, gdw_dir=gdw_dir, gdw_prm=gdw_prm,
        gdw_comm_module=gdw_comm_module, gdw_relay_level=gdw_relay_level,
        gdw_seq=gdw_seq, copy_count=copy_count, timeout_ms=timeout_ms,
    )


def archive_add_meter(
    meter_id: str,
    protocol: str = "DL/T645-2007",
    phase: str = "-",
    status: str = "在线",
    comm_type: str = "电力载波",
    module_id: str = "",
    meter_type: str = "电能表",
    remark: str = "",
    extra: str = "",
) -> Dict[str, Any]:
    """向档案表格添加一块电表（不弹对话框）。

    Args:
        meter_id: 电表号/从节点地址（1~12 位十六进制，自动补前导 0）。
        protocol: 电表协议（DL/T645-2007 / DL/T698.45 / DL/T645-1997 / Wrapper / HDLC / 透明传输）。
        phase: 相位/相序文本（如 A相 / -）。
        status: 状态文本（默认 在线）。
        comm_type: 抄收方式。
        module_id: 采集模块地址。
        meter_type: 电表类型。
        remark: 备注。
        extra: 其他信息列文本。
    """
    return svc.archive_add_meter(
        meter_id=meter_id, protocol=protocol, phase=phase, status=status,
        comm_type=comm_type, module_id=module_id, meter_type=meter_type,
        remark=remark, extra=extra,
    )


def archive_delete_meters(
    indices: Any = None,
    addresses: Any = None,
    all_rows: bool = False,
) -> Dict[str, Any]:
    """删除档案表格行（不弹确认框）。

    Args:
        indices: 0 基行号或行号数组。
        addresses: 电表地址或地址数组。
        all_rows: True 删除全部行。
    """
    return svc.archive_delete_meters(
        indices=indices, addresses=addresses, all_rows=all_rows,
    )


def archive_select_rows(
    indices: Any = None,
    addresses: Any = None,
    checked: bool = True,
    all_rows: bool = False,
    clear_first: bool = False,
) -> Dict[str, Any]:
    """勾选/取消勾选档案表格行（供查询、抄读、批量动作使用）。

    Args:
        indices: 0 基行号或行号数组。
        addresses: 电表地址或地址数组。
        checked: True 勾选 / False 取消。
        all_rows: True 操作全部行。
        clear_first: 操作前先全部取消勾选。
    """
    return svc.archive_select_rows(
        indices=indices, addresses=addresses, checked=checked,
        all_rows=all_rows, clear_first=clear_first,
    )


def archive_get_copy_items() -> Dict[str, Any]:
    """读取「抄读数据项」配置（645 DI / 698 OAD / STA 模块项及勾选状态）。"""
    return svc.archive_get_copy_items()


def archive_set_copy_items(
    enabled: Optional[List[str]] = None,
    items: Optional[List[Dict[str, Any]]] = None,
    replace: bool = False,
) -> Dict[str, Any]:
    """修改「抄读数据项」配置（勾选集合 / 新增项 / 整体替换）。

    Args:
        enabled: 勾选集合（key/name/di/oad 任一匹配）；空数组=全不勾；不传=保持原值。
        items: 新增/覆盖的数据项对象数组（name/di/oad/proto/kind/enabled…）。
        replace: True 时用 items 整体替换现有列表。
    """
    return svc.archive_set_copy_items(
        enabled=enabled, items=items, replace=replace,
    )


def archive_export(path: str) -> Dict[str, Any]:
    """导出档案到指定 JSON 文件（不弹文件选择框）。"""
    return svc.archive_export(path)


def archive_import(path: str) -> Dict[str, Any]:
    """从指定 JSON 文件导入档案（覆盖当前表格，不弹确认框）。"""
    return svc.archive_import(path)


def archive_action(action: str) -> Dict[str, Any]:
    """执行档案管理页按钮动作（不弹模态框）：add_nodes/delete_nodes/init_archive/query_node_count/query_node_info/query_version/query_version_detail/copy_test/concurrent_copy/add_task/init_task/start_task/pause_task/stop_copy/clear_records/clear_table。

    Args:
        action: 动作名，见首行列表。
    """
    return svc.archive_action(action)


def archive_wait_idle(timeout_ms: int = 30000, poll_ms: int = 200) -> Dict[str, Any]:
    """等待档案页抄读/版本查询/节点信息查询全部结束。

    Args:
        timeout_ms: 最长等待毫秒数（默认 30000）。
        poll_ms: 轮询间隔毫秒数（默认 200）。
    """
    return svc.archive_wait_idle(timeout_ms=timeout_ms, poll_ms=poll_ms)


# ══════════════════════════════════════════════════════════════════════
# 协议自进化：诊断 / 文档检索 / overlay / 本地解析脚本插件
# ══════════════════════════════════════════════════════════════════════

def diagnose_frame(
    frame_hex: str,
    protocol: ProtocolArg = None,
    parse_level: Optional[str] = None,
    include_rows: bool = True,
    max_rows: int = 200,
) -> Dict[str, Any]:
    """诊断单帧：解析结果、校验失败项、未解析字节区间、相关协议文档与现有 overlay/plugin。

    解析失败或字段看不懂时先调本工具，再决定补 overlay、写本地解析脚本，还是核对协议/级别。
    Args:
        frame_hex: 十六进制报文。
        protocol: 协议索引/名称/别名；留空自动识别。
        parse_level: 解析级别（仅 8/9/10/11 有效）。
        include_rows: 是否返回逐字段 rows（默认 True）。
        max_rows: rows 最大行数。
    """
    return svc.diagnose_frame(
        frame_hex, protocol=protocol, parse_level=parse_level,
        include_rows=include_rows, max_rows=max_rows,
    )


def search_protocol_docs(
    query: str,
    protocol: ProtocolArg = None,
    limit: int = 5,
    rebuild: bool = False,
    strict_protocol: bool = False,
) -> Dict[str, Any]:
    """检索本地协议文档（协议文档/ docs/ 等），返回章节、行号、分数与原文片段。

    Args:
        query: 检索词（协议名、字段名、DI/OI/AFN、报文特征等）。
        protocol: 协议索引/名称/别名（可选，用于加权/过滤）。
        limit: 最多返回条数（默认 5）。
        rebuild: 是否重建索引（默认 False，索引缺失时自动构建）。
        strict_protocol: True 时只返回命中该协议关键词的文档。
    """
    return svc.search_protocol_docs(
        query, protocol=protocol, limit=limit, rebuild=rebuild,
        strict_protocol=strict_protocol,
    )


def get_doc_section(doc_path: str, heading: Optional[str] = None,
                    max_chars: int = 8000) -> Dict[str, Any]:
    """读取协议文档的指定章节（不传 heading 返回整篇，最多 max_chars 字符）。

    Args:
        doc_path: 文档相对路径（来自 search_protocol_docs 的 doc_path）。
        heading: 章节标题关键词（可选）。
        max_chars: 返回文本最大字符数（默认 8000）。
    """
    return svc.get_doc_section(doc_path, heading=heading, max_chars=max_chars)


def list_evolution_assets(kind: str = "all", protocol: ProtocolArg = None,
                          status: Optional[str] = None) -> Dict[str, Any]:
    """列出协议自进化资产：overlay 规则与本地解析脚本插件（可按协议/状态过滤）。

    Args:
        kind: all / overlay / plugin。
        protocol: 协议索引/名称/别名（可选）。
        status: candidate / active / deprecated（可选）。
    """
    return svc.list_evolution_assets(kind=kind, protocol=protocol, status=status)


def propose_overlay(
    protocol: ProtocolArg,
    name: str,
    fields: Any = None,
    dictionary: Any = None,
    examples: Any = None,
    match: Any = None,
    apply_mode: str = "append",
    detect: Any = None,
    description: str = "",
    source_docs: Any = None,
    confidence: Any = None,
    id: Optional[str] = None,
) -> Dict[str, Any]:
    """生成候选 overlay 规则（只写 candidate，不生效；验证通过后 promote_overlay 才生效）。

    适合补充：字段偏移/长度/字节序/类型/枚举、字典条目、识别提示、样例。
    Args:
        protocol: 协议索引/名称/别名。
        name: 规则名称。
        fields: 字段规则数组（对象或 JSON 字符串），每项含 name/offset/length/dtype/endian 等。
        dictionary: 字典条目数组（code/name/description 等）。
        examples: 验证样例数组（frame_hex + expect_rows）。
        match: 匹配条件对象（prefix/contains/regex/min_len/max_len/offset/equals）。
        apply_mode: append（只补不重叠字段）或 replace（替换重叠字段）。
        detect: 识别提示（match 对象或数组）。
        description: 说明。
        source_docs: 文档依据路径数组。
        confidence: 置信度 0~1。
        id: 可选资产 id。
    """
    return svc.propose_overlay(
        protocol, name, fields=fields, dictionary=dictionary, examples=examples,
        match=match, apply_mode=apply_mode, detect=detect, description=description,
        source_docs=source_docs, confidence=confidence, id=id,
    )


def validate_overlay(overlay_id: Optional[str] = None, overlay: Any = None,
                     include_regression: bool = True) -> Dict[str, Any]:
    """验证候选 overlay：schema、样例 expect_rows、回归语料（不激活）。

    Args:
        overlay_id: 候选 overlay id（propose_overlay 返回）。
        overlay: 也可直接传 overlay 对象/JSON 字符串做离线验证。
        include_regression: 是否跑 test/frames 回归（默认 True）。
    """
    return svc.validate_overlay(
        overlay_id=overlay_id, overlay=overlay, include_regression=include_regression
    )


def promote_overlay(overlay_id: str) -> Dict[str, Any]:
    """验证并提升 overlay 为 active；验证不通过会拒绝并返回 validation 明细。"""
    return svc.promote_overlay(overlay_id)


def propose_parser_plugin(
    protocol: ProtocolArg,
    name: str,
    code: str,
    mode: str = "post",
    match: Any = None,
    examples: Any = None,
    description: str = "",
    source_docs: Any = None,
    timeout_s: float = 5.0,
    id: Optional[str] = None,
) -> Dict[str, Any]:
    """生成候选本地解析脚本（只写 candidate，不生效；验证通过后 promote 才生效）。

    脚本必须定义顶层 ``parse(frame_hex, protocol=0, parse_level=None, context=None)``，
    返回 dict（rows/status/summary/frame_type）或 rows 列表。脚本在独立子进程、受限导入、
    超时环境下运行；适合核心解析器覆盖不到的帧（mode=replace）或补充字段（mode=post）。
    Args:
        protocol: 协议索引/名称/别名。
        name: 插件名称。
        code: Python 脚本源码。
        mode: post（核心解析后追加）或 replace（替换核心解析结果）。
        match: 匹配条件对象（仅命中帧执行）。
        examples: 验证样例数组（frame_hex + expect_rows）。
        description: 说明。
        source_docs: 文档依据路径数组。
        timeout_s: 执行超时秒数（0.1~10，默认 5）。
        id: 可选插件 id。
    """
    return svc.propose_parser_plugin(
        protocol, name, code, mode=mode, match=match, examples=examples,
        description=description, source_docs=source_docs, timeout_s=timeout_s, id=id,
    )


def validate_parser_plugin(plugin_id: str,
                           include_regression: bool = True) -> Dict[str, Any]:
    """验证候选本地解析脚本：AST 安全、元数据、样例、回归语料（不激活）。"""
    return svc.validate_parser_plugin(plugin_id, include_regression=include_regression)


def promote_parser_plugin(plugin_id: str) -> Dict[str, Any]:
    """验证并提升本地解析脚本为 active；验证不通过会拒绝并返回 validation 明细。"""
    return svc.promote_parser_plugin(plugin_id)


def rollback_evolution_asset(kind: str, asset_id: str) -> Dict[str, Any]:
    """回滚 overlay 或本地解析脚本到上一历史版本。

    Args:
        kind: overlay 或 plugin。
        asset_id: 资产 id。
    """
    return svc.rollback_evolution_asset(kind, asset_id)


# ══════════════════════════════════════════════════════════════════════
# 注册为 MCP 工具（保留上面的普通函数供 --call 直接调用）
# ══════════════════════════════════════════════════════════════════════

_TOOLS = (
    list_protocols, detect_protocol, parse_frame, parse_stream, extract_frames,
    validate_frame, list_frame_commands, get_frame_command_schema, generate_frame,
    replace_frame_address, lookup_dictionary,
    get_test_plan, save_test_case, delete_test_case, evaluate_verdict, check_test_step,
    serial_list_ports, serial_status, serial_open, serial_send, serial_read, serial_close,
    gui_get_state, gui_list_tabs, gui_select_tab, gui_list_widgets,
    gui_inspect_widget, gui_click, gui_set_value, gui_set_protocol, gui_screenshot,
    archive_get_state, archive_get_log, archive_set_config,
    archive_add_meter, archive_delete_meters, archive_select_rows,
    archive_get_copy_items, archive_set_copy_items,
    archive_export, archive_import, archive_action, archive_wait_idle,
    diagnose_frame, search_protocol_docs, get_doc_section, list_evolution_assets,
    propose_overlay, validate_overlay, promote_overlay,
    propose_parser_plugin, validate_parser_plugin, promote_parser_plugin,
    rollback_evolution_asset,
)
if mcp is not None:
    for _fn in _TOOLS:
        mcp.tool()(_fn)


# ══════════════════════════════════════════════════════════════════════
# 本地命令行入口 / 自检
# ══════════════════════════════════════════════════════════════════════

_DIRECT_CALLS = {
    "list_protocols": list_protocols,
    "detect_protocol": detect_protocol,
    "parse_frame": parse_frame,
    "parse_stream": parse_stream,
    "extract_frames": extract_frames,
    "validate_frame": validate_frame,
    "list_frame_commands": list_frame_commands,
    "get_frame_command_schema": get_frame_command_schema,
    "generate_frame": generate_frame,
    "replace_frame_address": replace_frame_address,
    "lookup_dictionary": lookup_dictionary,
    "get_test_plan": get_test_plan,
    "save_test_case": save_test_case,
    "delete_test_case": delete_test_case,
    "evaluate_verdict": evaluate_verdict,
    "check_test_step": check_test_step,
    "serial_list_ports": serial_list_ports,
    "serial_status": serial_status,
    "serial_open": serial_open,
    "serial_send": serial_send,
    "serial_read": serial_read,
    "serial_close": serial_close,
    "gui_get_state": gui_get_state,
    "gui_list_tabs": gui_list_tabs,
    "gui_select_tab": gui_select_tab,
    "gui_list_widgets": gui_list_widgets,
    "gui_inspect_widget": gui_inspect_widget,
    "gui_click": gui_click,
    "gui_set_value": gui_set_value,
    "gui_set_protocol": gui_set_protocol,
    "gui_screenshot": gui_screenshot,
    "archive_get_state": archive_get_state,
    "archive_get_log": archive_get_log,
    "archive_set_config": archive_set_config,
    "archive_add_meter": archive_add_meter,
    "archive_delete_meters": archive_delete_meters,
    "archive_select_rows": archive_select_rows,
    "archive_get_copy_items": archive_get_copy_items,
    "archive_set_copy_items": archive_set_copy_items,
    "archive_export": archive_export,
    "archive_import": archive_import,
    "archive_action": archive_action,
    "archive_wait_idle": archive_wait_idle,
    "diagnose_frame": diagnose_frame,
    "search_protocol_docs": search_protocol_docs,
    "get_doc_section": get_doc_section,
    "list_evolution_assets": list_evolution_assets,
    "propose_overlay": propose_overlay,
    "validate_overlay": validate_overlay,
    "promote_overlay": promote_overlay,
    "propose_parser_plugin": propose_parser_plugin,
    "validate_parser_plugin": validate_parser_plugin,
    "promote_parser_plugin": promote_parser_plugin,
    "rollback_evolution_asset": rollback_evolution_asset,
}


def _list_tool_names() -> list:
    if mcp is None:
        return sorted(_DIRECT_CALLS.keys())
    try:
        tools = asyncio.run(mcp.get_tools())
        if isinstance(tools, dict):
            return sorted(tools.keys())
        return sorted(getattr(t, "name", str(t)) for t in tools)
    except Exception:
        return sorted(_DIRECT_CALLS.keys())


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(
        description="南网解析工具 MCP 服务器（stdio / sse / streamable-http）"
    )
    parser.add_argument(
        "--transport", "-t", default="stdio",
        choices=["stdio", "sse", "http", "streamable-http"],
        help="传输方式（默认 stdio；sse/http 用于远程或调试）",
    )
    parser.add_argument("--host", default="127.0.0.1", help="HTTP/SSE 监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=8765, help="HTTP/SSE 端口（默认 8765）")
    parser.add_argument("--list-tools", action="store_true", help="列出全部 MCP 工具名后退出")
    parser.add_argument("--call", nargs="+", metavar="TOOL [JSON_ARGS]", help="本地调用某个工具并打印 JSON 结果")
    parser.add_argument("--no-banner", action="store_true", help="关闭 FastMCP 启动横幅")
    args = parser.parse_args(argv)

    if args.list_tools:
        info = {"server": SERVER_NAME, "version": SERVER_VERSION, "tools": _list_tool_names()}
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    if args.call:
        tool_name = args.call[0]
        fn = _DIRECT_CALLS.get(tool_name)
        if fn is None:
            print(json.dumps({"ok": False, "error": f"未知工具：{tool_name}",
                              "tools": sorted(_DIRECT_CALLS)}, ensure_ascii=False))
            return 2
        payload = " ".join(args.call[1:]).strip() if len(args.call) > 1 else ""
        try:
            if payload:
                call_args = json.loads(payload)
            else:
                call_args = {}
            result = fn(**call_args) if isinstance(call_args, dict) else fn(*call_args)
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        # Windows 控制台编码兼容：强制 UTF-8 输出
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if mcp is None:
        sys.stderr.write(
            "缺少依赖 fastmcp（MCP 服务器框架）。请先安装：\n"
            "    pip install \"fastmcp>=2.0\"\n"
            "（或 pip install mcp 后自行接入）\n"
            f"导入失败原因：{type(_FASTMCP_IMPORT_ERROR).__name__}: {_FASTMCP_IMPORT_ERROR}\n"
        )
        return 1

    transport = args.transport
    if transport == "stdio":
        mcp.run(transport="stdio", show_banner=not args.no_banner)
    else:
        mcp.run(
            transport=transport,
            host=args.host,
            port=args.port,
            show_banner=not args.no_banner,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
