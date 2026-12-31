# -*- coding: utf-8 -*-
"""南网本地接口一致性测试 —— 数据模型（纯逻辑，无 Qt）。

包含用例运行结果、断言、证据，供引擎写入、页面展示、报告导出共用。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class CaseStatus(str, Enum):
    """用例状态。字符串值即界面/报告显示文案。"""

    PENDING = "未测"
    RUNNING = "运行中"
    PASS = "通过"
    FAIL = "失败"
    INCONCLUSIVE = "未判定"
    SKIP = "跳过"
    ERROR = "错误"
    ABORTED = "已停止"

    @property
    def counts_as_done(self) -> bool:
        return self in (
            CaseStatus.PASS, CaseStatus.FAIL, CaseStatus.INCONCLUSIVE,
            CaseStatus.SKIP, CaseStatus.ERROR, CaseStatus.ABORTED,
        )


@dataclass
class Assertion:
    """一条断言结果。ok=None 表示无法判定（不是通过）。"""

    name: str
    ok: Optional[bool]
    expected: str = ""
    actual: str = ""
    detail: str = ""
    required: bool = True
    skip_case: bool = False

    @property
    def label(self) -> str:
        if self.ok is True:
            return "通过"
        if self.ok is False:
            return "失败"
        return "未判定"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "label": self.label,
            "expected": self.expected,
            "actual": self.actual,
            "detail": self.detail,
            "required": bool(self.required),
            "skip_case": bool(self.skip_case),
        }


@dataclass
class Evidence:
    """一条收发证据帧。"""

    ts: float
    direction: str          # TX / RX
    hex: str
    note: str = ""
    parsed_summary: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ts": self.ts,
            "direction": self.direction,
            "hex": self.hex,
            "note": self.note,
            "parsed_summary": self.parsed_summary,
        }


@dataclass
class CaseResult:
    """一次用例运行的结果快照。"""

    case_id: str
    name: str
    status: str = CaseStatus.PENDING.value
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    elapsed_ms: int = 0
    message: str = ""
    assertions: List[Assertion] = field(default_factory=list)
    evidence: List[Evidence] = field(default_factory=list)
    log: List[str] = field(default_factory=list)
    params: Dict[str, Any] = field(default_factory=dict)

    def assertion_counts(self) -> Dict[str, int]:
        return {
            "passed": sum(1 for a in self.assertions if a.ok is True),
            "failed": sum(1 for a in self.assertions if a.ok is False),
            "unknown": sum(1 for a in self.assertions if a.ok is None),
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "case_id": self.case_id,
            "name": self.name,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "elapsed_ms": int(self.elapsed_ms),
            "message": self.message,
            "assertions": [a.to_dict() for a in self.assertions],
            "evidence": [e.to_dict() for e in self.evidence],
            "log": list(self.log),
            "params": {k: str(v) for k, v in self.params.items()},
        }
