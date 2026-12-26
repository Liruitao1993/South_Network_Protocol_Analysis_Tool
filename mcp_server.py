#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""南网解析工具 - MCP（Model Context Protocol）服务器。

让任意支持 MCP 的 AI Agent（Claude Desktop / Cursor / Codex / Cherry Studio /
Dify / 自研 Agent 等）接入本工具，完成报文解析、组帧、校验、帧提取、地址替换、
协议字典查询等能力。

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
from typing import Any, Dict, Optional, Union

# 保证从任意工作目录启动都能 import 项目模块
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import mcp_service as svc  # noqa: E402

try:
    from fastmcp import FastMCP
except ImportError as _fastmcp_exc:  # pragma: no cover - 给出清晰安装提示
    sys.stderr.write(
        "缺少依赖 fastmcp（MCP 服务器框架）。请先安装：\n"
        "    pip install \"fastmcp>=2.0\"\n"
        "（或 pip install mcp 后自行接入）\n"
        f"导入失败原因：{type(_fastmcp_exc).__name__}: {_fastmcp_exc}\n"
    )
    raise SystemExit(1)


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
    "4) 改表地址并重算校验用 replace_frame_address；查 DI/OI/AFN 等字典用 lookup_dictionary。\n"
    "所有工具失败时返回 {ok: false, error: ...}，不会抛异常。"
)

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
    frame_hex: str,
    protocol: ProtocolArg = None,
    parse_level: Optional[str] = None,
    frame_type: Optional[str] = None,
    channel: Optional[str] = None,
    include_rows: bool = True,
    include_parsed: bool = False,
    max_rows: int = 1000,
    verify: bool = False,
) -> Dict[str, Any]:
    """解析单帧报文（一帧 hex），返回状态、摘要、帧类型与逐字段解析表。

    Args:
        frame_hex: 十六进制报文，如 "68 0E 00 00 00 00 01 00 01 E8 00 05 EF 16"。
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

    返回 rows 每行字段：字段 / 原始值 / 解析值 / 说明 / 起始偏移 / 结束偏移 / 子字段。
    状态 status 为 "成功"/"失败"；失败时 summary 给出原因。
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
        keyword: 名称/编号关键词过滤（如 "正向"、"E8"、"get"）。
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
# 注册为 MCP 工具（保留上面的普通函数供 --call 直接调用）
# ══════════════════════════════════════════════════════════════════════

_TOOLS = (
    list_protocols, detect_protocol, parse_frame, parse_stream, extract_frames,
    validate_frame, list_frame_commands, get_frame_command_schema, generate_frame,
    replace_frame_address, lookup_dictionary,
    get_test_plan, save_test_case, delete_test_case, evaluate_verdict, check_test_step,
)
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
}


def _list_tool_names() -> list:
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
