# -*- coding: utf-8 -*-
"""南网本地接口协议一致性测试纯逻辑包（无 Qt）。

供页面 nw_local_test_widget.py 与回归测试使用；不反向依赖 main_gui。
"""

from .catalog import (
    CASES_DIR, DEFAULT_PARAMS, SUITE_ID, SUITE_NAME, SUITE_VERSION,
    CatalogError, default_params, group_cases, load_cases, merge_params,
    resolve_value, validate_case, validate_params,
)
from .engine import CaseRunner, EngineError, SavedFrame
from .models import Assertion, CaseResult, CaseStatus, Evidence

__all__ = [
    "CASES_DIR", "DEFAULT_PARAMS", "SUITE_ID", "SUITE_NAME", "SUITE_VERSION",
    "CatalogError", "default_params", "group_cases", "load_cases", "merge_params",
    "resolve_value", "validate_case", "validate_params",
    "CaseRunner", "EngineError", "SavedFrame",
    "Assertion", "CaseResult", "CaseStatus", "Evidence",
]
