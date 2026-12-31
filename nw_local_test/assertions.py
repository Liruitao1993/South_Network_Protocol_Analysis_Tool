# -*- coding: utf-8 -*-
"""南网本地接口测试 —— 分层断言（纯逻辑，无 Qt）。

L1 帧合法性（NWValidator）
L2 交互规则（控制域、AFN/DI、SEQ 回显、确认/否认）
L3 业务字段（主项目 ProtocolFrameParser 解析后的字段）
所有断言输出 (是否通过/未判定, 期望, 实际, 说明)，由引擎汇总为用例判决。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional

from .catalog import CatalogError, resolve_value
from .frames import Header, describe_frame, extract_header
from .models import Assertion

SENTINEL = object()

_PARSER = None
_VALIDATOR = None


def _default_parser():
    global _PARSER
    if _PARSER is None:
        from protocol_parser import ProtocolFrameParser
        _PARSER = ProtocolFrameParser()
    return _PARSER


def _default_validator():
    global _VALIDATOR
    if _VALIDATOR is None:
        from validator.nw_validator import NWValidator
        _VALIDATOR = NWValidator()
    return _VALIDATOR


@dataclass
class Analysis:
    data: bytes
    header: Optional[Header]
    parsed: Dict[str, Any] = field(default_factory=dict)
    parse_ok: bool = False
    parse_error: str = ""
    user_data: Dict[str, Any] = field(default_factory=dict)
    data_content: Any = None

    @property
    def content_is_dict(self) -> bool:
        return isinstance(self.data_content, dict)

    def content_keys(self) -> List[str]:
        if not self.content_is_dict:
            return []
        return [k for k in self.data_content.keys() if k not in ("原始值", "长度")]

    def lookup(self, path: str) -> Any:
        """在数据标识内容里按点分隔路径取值；找不到返回 SENTINEL。"""

        if not self.content_is_dict:
            return SENTINEL
        text = str(path or "")
        for prefix in ("数据标识内容.", "数据标识内容"):
            if text == prefix:
                return self.data_content
            if text.startswith(prefix + "."):
                text = text[len(prefix) + 1:]
                break
        node: Any = self.data_content
        for part in [p for p in text.split(".") if p]:
            if not isinstance(node, dict) or part not in node:
                return SENTINEL
            node = node[part]
        return node


class Analyzer:
    """帧分析器：主项目解析器 + 校验器的薄封装，可注入替身以便回归测试。"""

    def __init__(self, parser=None, validator=None):
        self.parser = parser if parser is not None else _default_parser()
        self.validator = validator if validator is not None else _default_validator()

    def analyze(self, frame: bytes) -> Analysis:
        data = bytes(frame or b"")
        header = extract_header(data)
        parsed: Dict[str, Any] = {}
        parse_ok = False
        parse_error = ""
        try:
            parsed = self.parser.parse(data) or {}
            status = str(parsed.get("解析状态", "") or "")
            parse_ok = status == "成功"
            if not parse_ok:
                parse_error = str(parsed.get("错误信息") or status or "解析失败")
        except Exception as exc:  # noqa: BLE001 - 解析器失败要变成断言结果，不能拖垮引擎
            parse_error = f"{type(exc).__name__}: {exc}"
        user = parsed.get("用户数据区") if isinstance(parsed, dict) else {}
        if not isinstance(user, dict):
            user = {}
        content = user.get("数据标识内容")
        return Analysis(
            data=data, header=header, parsed=parsed, parse_ok=parse_ok,
            parse_error=parse_error, user_data=user, data_content=content,
        )


def leaf_text(node: Any) -> str:
    """把解析器叶子字典压成可读/可比较文本（优先 解析值，其次 十进制/值/原始值）。"""

    if isinstance(node, dict):
        for key in ("解析值", "十进制", "值", "原始值"):
            if key in node and node[key] not in (None, ""):
                return str(node[key])
        return ""
    if node is SENTINEL:
        return ""
    return "" if node is None else str(node)


def _none_header(required: bool, expected: str) -> Assertion:
    return Assertion(
        name="帧头存在", ok=None if not required else False,
        expected=expected, actual="帧头缺失或不是 68 帧",
        detail="无法定位 AFN/SEQ/DI 字段", required=required,
    )


def _check_frame_valid(args, target, saved, analyzer, case_required):
    result = analyzer.validator.verify(target.frame_bytes)
    failed = [c for c in result.checks if c.level.value == "fail"]
    warned = [c for c in result.checks if c.level.value == "warn"]
    detail_parts = []
    for c in failed:
        detail_parts.append(f"{c.name}：{c.message or ''}（期望 {c.expected}，实际 {c.actual}）")
    for c in warned:
        detail_parts.append(f"警告·{c.name}：{c.message or ''}")
    return Assertion(
        name=args.get("label") or "帧结构/校验合法",
        ok=bool(result.valid),
        expected="起始 68、长度域、校验和、结束 16 全部通过",
        actual=f"通过 {result.pass_count} 项，失败 {result.fail_count} 项，警告 {result.warn_count} 项",
        detail="；".join(detail_parts),
        required=bool(args.get("required", True)),
    )


def _check_decodes(args, target, saved, analyzer, case_required):
    analysis = target.analysis
    actual = "解析状态=成功" if analysis.parse_ok else f"解析失败：{analysis.parse_error or '未知原因'}"
    return Assertion(
        name=args.get("label") or "协议解析成功",
        ok=bool(analysis.parse_ok),
        expected="ProtocolFrameParser 解析状态为成功",
        actual=actual,
        detail="" if analysis.parse_ok else "解析器无法识别该帧的业务字段",
        required=bool(args.get("required", True)),
    )


def _obs_control(args: Any) -> Dict[str, Any]:
    if isinstance(args, dict):
        return args
    return {}


def _check_reply_control(args, target, saved, analyzer, case_required):
    header = target.header
    if header is None:
        return _none_header(case_required, "DIR=1、PRM=0")
    manual = dict(args)
    ok = header.dir == 1 and header.prm == 0
    return Assertion(
        name=manual.get("label") or "应答控制域合规（DIR=1、PRM=0）",
        ok=ok, expected="DIR=1（模块→集中器）、PRM=0（从动站）",
        actual=f"DIR={header.dir}、PRM={header.prm}（控制域 0x{header.ctrl:02X}）",
        detail="" if ok else "应答方向或启动标志不符合应答帧约定",
        required=bool(manual.get("required", True)),
    )


def _check_control(args, target, saved, analyzer, case_required):
    manual = dict(args)
    header = target.header
    if header is None:
        return _none_header(case_required, "控制域字段存在")
    ok = True
    bits = []
    if "dir" in manual:
        ok = ok and header.dir == int(manual["dir"])
        bits.append(f"DIR={header.dir}")
    if "prm" in manual:
        ok = ok and header.prm == int(manual["prm"])
        bits.append(f"PRM={header.prm}")
    if "add" in manual:
        ok = ok and header.add == int(manual["add"])
        bits.append(f"ADD={header.add}")
    expected = "、".join(
        f"{name.upper()}={int(manual[key])}" for name, key in (("DIR", "dir"), ("PRM", "prm"), ("ADD", "add")) if key in manual
    )
    return Assertion(
        name=manual.get("label") or "控制域符合期望",
        ok=ok, expected=expected or "控制域任意",
        actual="、".join(bits) + f"（控制域 0x{header.ctrl:02X}）",
        required=bool(manual.get("required", True)),
    )


def _check_seq_echo(args, target, saved, analyzer, case_required):
    manual = dict(args)
    ref_name = str(manual.get("of") or "req")
    ref = saved.get(ref_name)
    header = target.header
    if header is None:
        return _none_header(case_required, f"SEQ 回显（引用 {ref_name}）")
    if ref is None or ref.header is None:
        return Assertion(
            name=manual.get("label") or "SEQ 回显请求",
            ok=None, expected=f"与 {ref_name} 的 SEQ 相同",
            actual=f"引用帧 {ref_name!r} 不存在或帧头不可读",
            detail="用例引用错误或前面步骤未成功保存请求帧",
            required=bool(manual.get("required", True)),
        )
    ok = header.seq == ref.header.seq
    return Assertion(
        name=manual.get("label") or "SEQ 回显请求",
        ok=ok, expected=f"SEQ=0x{ref.header.seq:02X}（与 {ref_name} 一致）",
        actual=f"SEQ=0x{header.seq:02X}",
        detail="" if ok else "应答帧没有回显请求帧的帧序列号",
        required=bool(manual.get("required", True)),
    )


def _check_afn_is(args, target, saved, analyzer, case_required):
    manual = dict(args)
    raw = manual.get("value")
    try:
        expected_afn = int(str(raw), 0)
    except (TypeError, ValueError):
        expected_afn = int(raw)
    header = target.header
    if header is None:
        return _none_header(case_required, f"AFN={expected_afn:02X}")
    ok = header.afn == expected_afn
    return Assertion(
        name=manual.get("label") or "AFN 符合期望",
        ok=ok, expected=f"AFN=0x{expected_afn:02X}",
        actual=f"AFN=0x{header.afn:02X}",
        detail="" if ok else "应用功能码与协议预期不符",
        required=bool(manual.get("required", True)),
    )


def _norm_di_list(raw: Any) -> List[str]:
    values = raw if isinstance(raw, (list, tuple)) else [raw]
    return [str(v).replace(" ", "").upper() for v in values]


def _deny_detail(analysis: "Analysis") -> str:
    content = analysis.data_content
    if isinstance(content, dict):
        err = content.get("错误状态字")
        if isinstance(err, dict):
            return f"错误状态字 0x{leaf_text(err)}（{err.get('说明', '')}）"
        if err is not None:
            return f"错误状态字 {leaf_text(err)}"
    return "未解析到错误状态字"


def _check_di_is(args, target, saved, analyzer, case_required):
    manual = dict(args)
    expected_dis = _norm_di_list(manual.get("value"))
    header = target.header
    if header is None:
        return _none_header(case_required, "DI=" + "/".join(expected_dis))
    ok = header.di in expected_dis
    actual = f"DI={header.di}（AFN=0x{header.afn:02X}）"
    detail = ""
    if not ok and header.afn == 0 and header.di == "E8010002":
        actual = f"收到否认 DI=E8010002，{_deny_detail(target.analysis)}"
        detail = "设备以否认应答本应成功返回的命令"
    elif not ok:
        detail = "数据标识（或返回标识）与协议预期不符"
    return Assertion(
        name=manual.get("label") or "DI 符合期望",
        ok=ok, expected="DI ∈ {" + ", ".join(expected_dis) + "}",
        actual=actual, detail=detail,
        required=bool(manual.get("required", True)),
    )


def _check_confirm(args, target, saved, analyzer, case_required):
    manual = dict(args)
    header = target.header
    if header is None:
        return _none_header(case_required, "确认帧 AFN=00 DI=E8 01 00 01")
    if header.afn == 0 and header.di == "E8010002":
        deny = True
        on_deny = str(manual.get("on_deny", "fail"))
        skip = on_deny == "skip"
        return Assertion(
            name=manual.get("label") or "确认应答（非否认）",
            ok=None if skip else False,
            expected="确认帧 AFN=00 DI=E8 01 00 01（数据含 2 字节等待时间）",
            actual=f"收到否认 DI=E8010002，{_deny_detail(target.analysis)}",
            detail="设备不支持/拒绝该命令" if skip else "命令未被确认；按否认处理",
            required=False if skip else bool(manual.get("required", True)),
            skip_case=skip,
        )
    if not (header.afn == 0 and header.di == "E8010001"):
        return Assertion(
            name=manual.get("label") or "确认应答（非否认）",
            ok=False,
            expected="确认帧 AFN=00 DI=E8 01 00 01",
            actual=f"AFN=0x{header.afn:02X} DI={header.di}（收到非确认/否认帧）",
            detail="等待到的帧不是确认/否认报文",
            required=bool(manual.get("required", True)),
        )
    analysis = target.analysis
    has_wait = analysis.content_is_dict and ("等待时间" in analysis.data_content)
    ok = analysis.parse_ok and has_wait
    return Assertion(
        name=manual.get("label") or "确认应答（非否认）",
        ok=ok, expected="确认帧含等待时间字段且解析成功",
        actual=("解析成功，含等待时间" if ok else
                ("解析失败：" + (analysis.parse_error or "未知")) if not analysis.parse_ok else
                f"数据内容缺少等待时间（现有键：{', '.join(analysis.content_keys()) or '空'}）"),
        detail="" if ok else "确认帧数据标识内容不完整",
        required=bool(manual.get("required", True)),
    )


def _check_data_present(args, target, saved, analyzer, case_required):
    manual = dict(args)
    analysis = target.analysis
    keys = analysis.content_keys()
    ok = bool(analysis.parse_ok and analysis.content_is_dict and keys)
    return Assertion(
        name=manual.get("label") or "应答含可解析的数据内容",
        ok=ok, expected="数据标识内容非空且可解析",
        actual=(", ".join(keys) if keys else
                ("解析失败：" + (analysis.parse_error or "未知") if not analysis.parse_ok else "数据标识内容为空")),
        detail="" if ok else "返回帧没有携带可解析的数据字段",
        required=bool(manual.get("required", True)),
    )


def _check_field_exists(args, target, saved, analyzer, case_required):
    manual = dict(args)
    path = str(manual.get("path", ""))
    analysis = target.analysis
    node = analysis.lookup(path) if analysis.content_is_dict else SENTINEL
    ok = node is not SENTINEL
    return Assertion(
        name=manual.get("label") or f"字段存在：{path}",
        ok=ok, expected=f"数据标识内容包含字段 {path}",
        actual="字段存在" if ok else (
            "解析失败：" + (analysis.parse_error or "未知") if not analysis.parse_ok
            else f"未找到字段（现有键：{', '.join(analysis.content_keys()) or '空'}）"
        ),
        detail="" if ok else "应答缺少协议要求的数据字段",
        required=bool(manual.get("required", True)),
    )


def _check_field_equals(args, target, saved, analyzer, case_required):
    manual = dict(args)
    path = str(manual.get("path", ""))
    expected = str(manual.get("value", ""))
    node = target.analysis.lookup(path) if target.analysis.content_is_dict else SENTINEL
    ok = node is not SENTINEL and leaf_text(node) == expected
    actual = f"{path}={leaf_text(node)}" if node is not SENTINEL else f"字段 {path} 不存在"
    return Assertion(
        name=manual.get("label") or f"字段等于：{path}={expected}",
        ok=ok, expected=f"{path} = {expected}", actual=actual,
        detail="" if ok else "字段值与预期不符",
        required=bool(manual.get("required", True)),
    )


def _check_field_not_empty(args, target, saved, analyzer, case_required):
    manual = dict(args)
    path = str(manual.get("path", ""))
    node = target.analysis.lookup(path) if target.analysis.content_is_dict else SENTINEL
    text = leaf_text(node)
    ok = node is not SENTINEL and bool(text.strip())
    return Assertion(
        name=manual.get("label") or f"字段非空：{path}",
        ok=ok, expected=f"{path} 存在且非空",
        actual=f"{path}={text}" if node is not SENTINEL else f"字段 {path} 不存在",
        detail="" if ok else "字段缺失或为空",
        required=bool(manual.get("required", True)),
    )


_CHECKS = {
    "frame_valid": _check_frame_valid,
    "decodes": _check_decodes,
    "reply_control": _check_reply_control,
    "control": _check_control,
    "seq_echo": _check_seq_echo,
    "afn_is": _check_afn_is,
    "di_is": _check_di_is,
    "confirm": _check_confirm,
    "data_present": _check_data_present,
    "field_exists": _check_field_exists,
    "field_equals": _check_field_equals,
    "field_not_empty": _check_field_not_empty,
}

SUPPORTED_CHECKS = tuple(sorted(_CHECKS))


def evaluate_check(check: Any, target, saved: Mapping[str, Any], analyzer: Analyzer,
                   params: Mapping[str, Any], *, default_required: bool = True) -> Assertion:
    """执行一条断言规格，返回 Assertion。

    规格可为字符串（如 "frame_valid"）或对象 {"check": "afn_is", "value": 3, ...}。
    """

    if isinstance(check, str):
        args: Dict[str, Any] = {"check": check}
    elif isinstance(check, dict):
        args = dict(check)
    else:
        raise CatalogError(f"非法断言规格：{check!r}")
    name = str(args.get("check", ""))
    if name not in _CHECKS:
        raise CatalogError(f"不支持的断言类型：{name!r}")
    args = resolve_value(args, params)
    result = _CHECKS[name](args, target, saved, analyzer, default_required)
    if "required" in args:
        result.required = bool(args["required"])
    else:
        result.required = bool(default_required)
    # 需要引用帧的断言缺失不可判为失败/通过，统一由引擎按 required 汇总
    return result


def summary_for_evidence(frame: bytes, analyzer: Optional[Analyzer] = None) -> str:
    """证据帧的简短解析摘要（结构头 + 解析器给出的“业务说明”若有）。"""

    text = describe_frame(frame)
    try:
        ana = analyzer or Analyzer()
        parsed = ana.parser.parse(bytes(frame or b"")) or {}
        user = parsed.get("用户数据区") or {}
        di = user.get("数据标识(DI)") or {}
        note = di.get("业务说明")
        if note:
            text += f"｜{note}"
    except Exception:  # noqa: BLE001
        pass
    return text
