# -*- coding: utf-8 -*-
"""南网本地接口测试 —— 事件驱动用例执行引擎（纯逻辑，无 Qt）。

设计要点：
- 引擎不睡眠、不读系统时钟：由外层喂 on_frame(frame, now_ms) / tick(now_ms)；
- 每条用例是一串声明式步骤；等待是状态（匹配帧到达或超时），因此停止、
  切换协议、断线都能立即收口，QTimer 也能在假时钟下完整回归；
- 收发证据、断言结果都落在 CaseResult 上；未匹配的帧保留为"旁路帧"，
  不会误当应答；可选自动应答后台的「请求集中器时间」/「上报信息确认」。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional

from .assertions import Analyzer, summary_for_evidence
from .catalog import CatalogError, merge_params, resolve_value, validate_params
from .frames import (
    Header, build_confirm_reply, build_frame, describe_frame, extract_header, hex_spaced,
)
from .models import Assertion, CaseResult, CaseStatus, Evidence

#: 模块主动上报（AFN=05H）的 DI 集合：可选自动确认，避免后台上报刷屏
REPORT_DIS = frozenset({
    "E8050501", "E8050502", "E8050503", "E8050504",
    "E8050505", "E80505A0", "E8050511", "E8050512",
})


class EngineError(RuntimeError):
    """用例执行过程中的引擎级错误。"""


@dataclass
class SavedFrame:
    """用例内保存的一帧（TX 请求或 RX 应答）。"""

    name: str
    frame_bytes: bytes
    header: Optional[Header]
    seq: int
    label: str
    analysis: Any = None


class CaseRunner:
    """单条用例的执行状态机。"""

    def __init__(
        self,
        case: Mapping[str, Any],
        params: Optional[Mapping[str, Any]] = None,
        *,
        analyzer: Optional[Analyzer] = None,
        seq_start: int = 1,
        auto_reply_time: bool = False,
        auto_reply_reports: bool = False,
        on_send: Optional[Callable[[bytes, str], None]] = None,
        on_receive: Optional[Callable[[Evidence], None]] = None,
        on_assert: Optional[Callable[[Assertion], None]] = None,
        on_log: Optional[Callable[[str, str], None]] = None,
        on_finish: Optional[Callable[[CaseResult], None]] = None,
    ) -> None:
        self.case = dict(case)
        self.params = merge_params(params)
        self.analyzer = analyzer or Analyzer()
        self.saved: Dict[str, SavedFrame] = {}
        # 用例内最近收到但尚未匹配任何 wait 的完整帧：后续 wait 开始时先回溯匹配，
        # 解决设备应答/主动上报早于等待步骤（如复位后上报先于可选确认到达）的竞态。
        self._recent: List[Any] = []
        self._index = 0
        self._pending: Optional[Dict[str, Any]] = None
        self._start: Optional[float] = None
        self._now: Optional[float] = None
        self.finished = False
        self.stop_requested = False
        self.ignored_frames = 0
        seq_start = int(seq_start)
        if seq_start < 1 or seq_start > 255:
            seq_start = 1
        self._next_seq_value = seq_start
        self.auto_reply_time = bool(auto_reply_time)
        self.auto_reply_reports = bool(auto_reply_reports)
        self._on_send = on_send
        self._on_receive = on_receive
        self._on_assert = on_assert
        self._on_log = on_log
        self._on_finish = on_finish
        self.result = CaseResult(
            case_id=str(case.get("id", "")),
            name=str(case.get("name", "")),
            params={k: v for k, v in self.params.items()},
        )

    # ------------------------------------------------------------------ 对外接口
    @property
    def next_seq(self) -> int:
        """下一条自动序列号（用于同一会话内跨用例避免复用，减少迟到帧误匹配）。"""

        return self._next_seq_value

    @property
    def status(self) -> str:
        return self.result.status

    def start(self, now_ms: float) -> CaseResult:
        if self._start is not None:
            return self.result
        self._start = float(now_ms)
        self._now = float(now_ms)
        self.result.started_at = float(now_ms)
        self.result.status = CaseStatus.RUNNING.value
        problems = validate_params(self.params)
        if problems:
            self._log("参数档非法：" + "；".join(problems), "error")
            self._finish(CaseStatus.ERROR, "参数档非法：" + "；".join(problems), now_ms)
            return self.result
        self._log(f"开始用例 {self.result.case_id} {self.result.name}", "info")
        try:
            self._pump(now_ms)
        except Exception as exc:  # noqa: BLE001
            self._log(f"用例启动异常：{type(exc).__name__}: {exc}", "error")
            self._finish(CaseStatus.ERROR, f"{type(exc).__name__}: {exc}", now_ms)
        return self.result

    def tick(self, now_ms: float) -> CaseResult:
        if self.finished:
            return self.result
        self._now = float(now_ms)
        if self._pending is None:
            try:
                self._pump(now_ms)
            except Exception as exc:  # noqa: BLE001
                self._log(f"用例推进异常：{type(exc).__name__}: {exc}", "error")
                self._finish(CaseStatus.ERROR, f"{type(exc).__name__}: {exc}", now_ms)
            return self.result
        if now_ms >= float(self._pending.get("deadline", 0)):
            pending = self._pending
            self._pending = None
            if pending.get("kind") == "delay":
                self._index += 1
            elif pending.get("kind") == "wait":
                self._handle_wait_timeout(pending, now_ms)
        return self.result

    def on_frame(self, frame: bytes, now_ms: float) -> CaseResult:
        """喂入一帧完整报文；返回当前结果（匹配时可能同步推进若干步骤）。"""

        if self.finished:
            return self.result
        self._now = float(now_ms)
        data = bytes(frame or b"")
        header = extract_header(data)
        pending = self._pending if (self._pending or {}).get("kind") == "wait" else None
        if pending is not None and self._frame_matches(pending.get("match") or {}, header):
            self._accept_match(pending, data, header, now_ms)
            return self.result
        # 未匹配的帧：保留为旁路/主动帧证据，不消耗当前等待
        note = "旁路帧"
        if pending is not None:
            note += f"（当前等待：{pending.get('desc') or ''}）"
            self.ignored_frames += 1
        else:
            note = "主动帧/未期待"
        analysis = self.analyzer.analyze(data)
        evidence = Evidence(
            ts=float(now_ms), direction="RX", hex=hex_spaced(data),
            note=note, parsed_summary=summary_for_evidence(data, self.analyzer),
        )
        self.result.evidence.append(evidence)
        self._log(f"RX {data.hex().upper()}｜{note}", "rx")
        if self._on_receive is not None:
            self._on_receive(evidence)
        self._recent.append((data, header, float(now_ms), evidence))
        if len(self._recent) > 128:
            del self._recent[:-96]
        self._auto_respond(header, now_ms)
        return self.result

    def stop(self, now_ms: Optional[float] = None) -> CaseResult:
        if self.finished:
            return self.result
        self.stop_requested = True
        now = float(now_ms) if now_ms is not None else float(self._now if self._now is not None else self._start or 0)
        self._finish(CaseStatus.ABORTED, "已停止（用户停止/切换协议/断线）", now)
        return self.result

    # ------------------------------------------------------------------ 步骤推进
    def _pump(self, now_ms: float) -> None:
        self._now = float(now_ms)
        while not self.finished:
            if self._pending is not None:
                return
            steps = self.case.get("steps") or []
            if self._index >= len(steps):
                counts = self.result.assertion_counts()
                if counts["unknown"] and not counts["passed"] and not counts["failed"]:
                    self._finish(CaseStatus.INCONCLUSIVE, "全部必测断言均无法判定", now_ms)
                else:
                    self._finish(CaseStatus.PASS, f"全部步骤完成，断言通过 {counts['passed']} 项", now_ms)
                return
            step = steps[self._index]
            op = str(step.get("op", "") or "")
            try:
                if op in ("send", "reply"):
                    self._do_send(step, now_ms)
                elif op == "wait":
                    consumed = self._begin_wait(step, now_ms)
                    if not consumed:
                        return
                elif op == "assert":
                    self._do_assert(step, now_ms)
                elif op == "delay":
                    ms = int(resolve_value(step.get("ms", 0), self.params))
                    self._pending = {"kind": "delay", "deadline": float(now_ms) + max(0, ms)}
                    return
                elif op == "note":
                    self._log(str(step.get("text", "")), "info")
                else:
                    raise EngineError(f"未知步骤类型：{op!r}")
            except Exception as exc:  # noqa: BLE001
                self._log(f"步骤异常：{type(exc).__name__}: {exc}", "error")
                self._finish(CaseStatus.ERROR, f"{type(exc).__name__}: {exc}", now_ms)
                return
            if self.finished:
                return
            self._index += 1

    def _do_send(self, step: Mapping[str, Any], now_ms: float) -> None:
        frame_spec = dict(step.get("frame") or {})
        label = str(step.get("label") or ("发送应答" if step.get("op") == "reply" else "发送请求"))
        auto_seq = None
        uses_auto = False
        if "seq_from" not in frame_spec:
            raw_seq = frame_spec.get("seq", None)
            if raw_seq == "auto":
                auto_seq = self._next_seq_value
                uses_auto = True
            elif raw_seq is None:
                # 未指定时按 auto 处理，便于扩展作者书写；仍支持显式整数
                auto_seq = self._next_seq_value
                uses_auto = True
        built = build_frame(frame_spec, self.params, self.saved, auto_seq=auto_seq, now_ms=now_ms)
        if uses_auto:
            self._advance_seq()
        header = extract_header(built.data)
        evidence = Evidence(
            ts=float(now_ms), direction="TX", hex=hex_spaced(built.data),
            note=label, parsed_summary=describe_frame(built.data),
        )
        self.result.evidence.append(evidence)
        self._log(f"TX {built.data.hex().upper()}｜{label}", "tx")
        if step.get("save"):
            name = str(step["save"])
            self.saved[name] = SavedFrame(
                name=name, frame_bytes=built.data, header=header,
                seq=built.seq, label=label, analysis=self.analyzer.analyze(built.data),
            )
        if self._on_send is not None:
            self._on_send(built.data, label)

    def _advance_seq(self) -> None:
        self._next_seq_value = 1 if self._next_seq_value >= 255 else self._next_seq_value + 1

    def _begin_wait(self, step: Mapping[str, Any], now_ms: float) -> bool:
        """开始等待。返回 True 表示已在用例缓存中找到匹配帧并直接推进；False=进入等待状态。"""

        match = resolve_value(dict(step.get("match") or {}), self.params)
        timeout_ms = int(resolve_value(
            step.get("timeout_ms", self.params.get("request_timeout_ms", 5000)), self.params,
        ))
        timeout_ms = max(1, timeout_ms)
        desc = str(step.get("label") or self._describe_match(match))
        save_name = str(step.get("save") or "")
        optional = bool(step.get("optional", False))
        # 先回溯本用例内已经收到但未匹配的帧（例如复位后先到的运行模式上报、
        # 或在上一步 wait 超时期间已到的目标帧）——按到达顺序取最早匹配者。
        for idx, item in enumerate(self._recent):
            data, header, _ts, evidence = item
            if not self._frame_matches(match, header):
                continue
            del self._recent[idx]
            evidence.note = f"匹配：{desc}（等待开始前已到达，回溯匹配）"
            self._log(f"匹配缓存帧：{data.hex().upper()}｜{desc}", "rx")
            if save_name:
                self.saved[save_name] = SavedFrame(
                    name=save_name, frame_bytes=data, header=header,
                    seq=(header.seq if header is not None else -1), label=desc,
                    analysis=self.analyzer.analyze(data),
                )
            assertion = Assertion(
                name=f"等待：{desc}", ok=True,
                expected=f"{timeout_ms} ms 内收到匹配帧" + ("（可选）" if optional else ""),
                actual="收到匹配帧（等待开始前已到达，回溯匹配）",
                required=not optional,
            )
            self._add_assertion(assertion, now_ms)
            if self._on_receive is not None:
                self._on_receive(evidence)
            return True
        self._pending = {
            "kind": "wait",
            "match": match,
            "desc": desc,
            "timeout_ms": timeout_ms,
            "deadline": float(now_ms) + timeout_ms,
            "save": save_name,
            "optional": optional,
        }
        self._log(f"等待：{desc}（{timeout_ms} ms）", "info")
        return False

    @staticmethod
    def _describe_match(match: Mapping[str, Any]) -> str:
        if match.get("reply_to"):
            text = f"等待 {match['reply_to']} 的应答"
        else:
            text = "等待帧"
        parts = []
        if "afn" in match:
            parts.append(f"AFN={int(match['afn']):02X}")
        if "di" in match:
            dis = match["di"] if isinstance(match["di"], (list, tuple)) else [match["di"]]
            parts.append("DI=" + "/".join(str(d) for d in dis))
        if "dir" in match:
            parts.append(f"DIR={match['dir']}")
        if "prm" in match:
            parts.append(f"PRM={match['prm']}")
        return text + ("（" + "、".join(parts) + "）" if parts else "")

    def _frame_matches(self, match: Mapping[str, Any], header: Optional[Header]) -> bool:
        if header is None:
            return False
        ref_name = match.get("reply_to")
        if ref_name:
            ref = self.saved.get(str(ref_name))
            if ref is None or ref.header is None:
                return False
            if not (header.dir == 1 and header.prm == 0 and header.seq == ref.header.seq):
                return False
        for key in ("dir", "prm", "afn", "add"):
            if key in match and int(match[key]) != getattr(header, key):
                return False
        if "seq" in match and int(match["seq"]) != header.seq:
            return False
        if "seq_from" in match:
            ref = self.saved.get(str(match["seq_from"]))
            if ref is None or ref.header is None or header.seq != ref.header.seq:
                return False
        if "di" in match:
            raw = match["di"]
            values = raw if isinstance(raw, (list, tuple)) else [raw]
            if header.di not in [str(v).replace(" ", "").upper() for v in values]:
                return False
        return True

    def _accept_match(self, pending: Mapping[str, Any], data: bytes, header: Optional[Header], now_ms: float) -> None:
        desc = str(pending.get("desc") or "等待响应")
        save_name = str(pending.get("save") or "")
        optional = bool(pending.get("optional", False))
        analysis = self.analyzer.analyze(data)
        evidence = Evidence(
            ts=float(now_ms), direction="RX", hex=hex_spaced(data),
            note=f"匹配：{desc}", parsed_summary=summary_for_evidence(data, self.analyzer),
        )
        self.result.evidence.append(evidence)
        self._log(f"RX {data.hex().upper()}｜匹配：{desc}", "rx")
        if save_name:
            self.saved[save_name] = SavedFrame(
                name=save_name, frame_bytes=data, header=header,
                seq=(header.seq if header is not None else -1), label=desc, analysis=analysis,
            )
        assertion = Assertion(
            name=f"等待：{desc}",
            ok=True,
            expected=f"{pending.get('timeout_ms')} ms 内收到匹配帧" + ("（可选）" if optional else ""),
            actual="收到匹配帧",
            detail="",
            required=not optional,
        )
        self._add_assertion(assertion, now_ms)
        if self._on_receive is not None:
            self._on_receive(evidence)
        self._pending = None
        self._index += 1
        self._pump(now_ms)

    def _handle_wait_timeout(self, pending: Mapping[str, Any], now_ms: float) -> None:
        desc = str(pending.get("desc") or "等待响应")
        timeout_ms = pending.get("timeout_ms")
        optional = bool(pending.get("optional", False))
        if optional:
            assertion = Assertion(
                name=f"可选等待：{desc}",
                ok=None,
                expected=f"{timeout_ms} ms 内收到匹配帧（可选）",
                actual=f"{timeout_ms} ms 内未收到匹配帧（旁路 {self.ignored_frames} 帧）",
                detail="选配/环境未触发，不据此判失败",
                required=False,
            )
            self._add_assertion(assertion, now_ms)
            self._index += 1
            try:
                self._pump(now_ms)
            except Exception as exc:  # noqa: BLE001
                self._finish(CaseStatus.ERROR, f"{type(exc).__name__}: {exc}", now_ms)
            return
        assertion = Assertion(
            name=f"等待：{desc}",
            ok=False,
            expected=f"{timeout_ms} ms 内收到匹配帧",
            actual=f"{timeout_ms} ms 内未收到匹配帧（旁路 {self.ignored_frames} 帧）",
            detail="超时；请检查设备状态、地址/序号/波特率，或查看旁路帧日志",
            required=True,
        )
        self._add_assertion(assertion, now_ms)
        self._finish(CaseStatus.FAIL, f"超时未收到：{desc}", now_ms)

    def _do_assert(self, step: Mapping[str, Any], now_ms: float) -> None:
        from .assertions import evaluate_check

        target_name = str(step.get("on") or "")
        target = self.saved.get(target_name)
        if target is None:
            if step.get("optional", False):
                assertion = Assertion(
                    name="可选断言：等待的帧未到达",
                    ok=None,
                    expected=f"可选帧 {target_name!r} 已收到",
                    actual=f"未收到可选帧 {target_name!r}（相应断言跳过）",
                    detail="设备可能只上报运行模式而不回确认；按可选断言处理，不判失败",
                    required=False,
                )
                self._add_assertion(assertion, now_ms)
                return
            raise EngineError(f"断言引用了未保存的帧：{target_name!r}")
        checks = step.get("checks") or []
        fail_first: Optional[Assertion] = None
        unknown_first: Optional[Assertion] = None
        skip_first: Optional[Assertion] = None
        for spec in checks:
            assertion = evaluate_check(
                spec, target, self.saved, self.analyzer, self.params, default_required=True,
            )
            self._add_assertion(assertion, now_ms)
            if assertion.skip_case and skip_first is None:
                skip_first = assertion
            elif assertion.required and assertion.ok is False and fail_first is None:
                fail_first = assertion
            elif assertion.required and assertion.ok is None and unknown_first is None:
                unknown_first = assertion
        if skip_first is not None:
            self._finish(CaseStatus.SKIP, f"{skip_first.name}：{skip_first.actual}", now_ms)
        elif fail_first is not None:
            self._finish(CaseStatus.FAIL, f"{fail_first.name}：{fail_first.actual}", now_ms)
        elif unknown_first is not None:
            self._finish(CaseStatus.INCONCLUSIVE, f"{unknown_first.name}：{unknown_first.detail or unknown_first.actual}", now_ms)

    def _add_assertion(self, assertion: Assertion, now_ms: float) -> None:
        self.result.assertions.append(assertion)
        level = "assert_pass" if assertion.ok is True else ("assert_fail" if assertion.ok is False else "assert_warn")
        suffix = f"｜{assertion.actual}" if assertion.actual else ""
        self._log(f"断言[{assertion.label}] {assertion.name}{suffix}", level)
        if self._on_assert is not None:
            self._on_assert(assertion)

    def _auto_respond(self, header: Optional[Header], now_ms: float) -> None:
        if header is None or self.finished:
            return
        if header.dir != 1 or header.prm != 1:
            return
        if self.auto_reply_time and header.afn == 6 and header.di == "E8060601":
            try:
                built = build_frame(
                    {"di": "E8060601", "dir": 0, "prm": 0, "seq": header.seq, "time_payload": True},
                    self.params, self.saved, auto_seq=None, now_ms=now_ms,
                )
                self._record_background_tx(built.data, "后台自动应答：请求集中器时间", now_ms)
            except Exception as exc:  # noqa: BLE001
                self._log(f"后台自动应答失败：{exc}", "error")
        elif self.auto_reply_reports and header.afn == 5 and header.di in REPORT_DIS:
            data = build_confirm_reply(header.seq, wait_time=0)
            self._record_background_tx(data, f"后台自动确认：上报 {header.di}", now_ms)

    def _record_background_tx(self, data: bytes, label: str, now_ms: float) -> None:
        evidence = Evidence(
            ts=float(now_ms), direction="TX", hex=hex_spaced(data),
            note=label, parsed_summary=describe_frame(data),
        )
        self.result.evidence.append(evidence)
        self._log(f"TX {data.hex().upper()}｜{label}", "tx")
        if self._on_send is not None:
            self._on_send(data, label)

    # ------------------------------------------------------------------ 收尾
    def _finish(self, status: CaseStatus, message: str, now_ms: float) -> None:
        if self.finished:
            return
        self.finished = True
        self._pending = None
        self._now = float(now_ms)
        self.result.status = status.value
        self.result.message = message
        self.result.finished_at = float(now_ms)
        if self._start is not None:
            self.result.elapsed_ms = max(0, int(round(float(now_ms) - self._start)))
        self._log(f"用例结束：{status.value}｜{message}", "finish")
        if self._on_finish is not None:
            self._on_finish(self.result)

    def _log(self, text: str, level: str = "info") -> None:
        rel = 0
        if self._start is not None and self._now is not None:
            rel = max(0, int(round(float(self._now) - self._start)))
        self.result.log.append(f"[+{rel} ms] {text}")
        if self._on_log is not None:
            self._on_log(text, level)
