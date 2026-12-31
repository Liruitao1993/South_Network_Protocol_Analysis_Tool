# -*- coding: utf-8 -*-
"""南网本地接口一致性测试用例库元数据（纯逻辑，无 Qt）。

- 默认参数档（地址/超时/文件样本等）与参数校验
- 内置用例 JSON 的加载、校验、分组
- {param} 占位符解析

用例数据在 nw_local_test/cases/ 下，按 AFN 分文件；每个用例带稳定的执行顺序
order（迁移自旧工程的标准流程顺序），"运行全部"按 order 执行以保持设备状态
的衔接关系；左侧分组树按 AFN 分组显示。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

PACKAGE_DIR = Path(__file__).resolve().parent
CASES_DIR = PACKAGE_DIR / "cases"
SUITE_ID = "csg-local-interface-baseline"
SUITE_NAME = "互换性基线（旧工程 37 条迁移）"
SUITE_VERSION = "1.0"

#: 用例 params 可引用的默认参数档。test_time 为空表示用运行时的本机当前时间。
DEFAULT_PARAMS: Dict[str, Any] = {
    "master_addr": "123456789012",
    "slave_addr": "111111111101",
    "slave_addr_2": "111111111102",
    "file_dest": "999999999999",
    # 文件传输样例：单段 64 字节（与 CSG-LI-0702 的段 0 数据、段校验/总校验 0x9999 配套）
    "file_total_segments": 1,
    "file_size": 64,
    "file_checksum": 0x9999,
    "file_timeout_s": 3,
    # 通用命令等待（现场实测确认/返回可能晚于 2 秒；默认放宽到 5 秒）
    "request_timeout_ms": 5000,
    "time_request_timeout_ms": 30000,
    "mode_report_timeout_ms": 20000,
    "task_report_timeout_ms": 34000,
    "test_time": "",
}

#: 参数校验规则：长度/正则/范围。仅校验被改动的核心参数，超时类正整数在通用规则里。
_HEX_ADDR = re.compile(r"^[0-9A-Fa-f]{12}$")
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_ADDR_KEYS = ("master_addr", "slave_addr", "slave_addr_2", "file_dest")
_TIMEOUT_KEYS = (
    "request_timeout_ms", "time_request_timeout_ms",
    "mode_report_timeout_ms", "task_report_timeout_ms",
)
_INT_KEYS = ("file_total_segments", "file_size", "file_checksum", "file_timeout_s")
_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


class CatalogError(ValueError):
    """用例库/参数档非法。"""


def _natural_key(name: str) -> Tuple[Any, ...]:
    return tuple(int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", name))


def default_params() -> Dict[str, Any]:
    return dict(DEFAULT_PARAMS)


def validate_params(params: Mapping[str, Any]) -> List[str]:
    """返回参数问题列表（空列表=通过）。"""

    problems: List[str] = []
    merged = default_params()
    merged.update(dict(params or {}))
    for key in _ADDR_KEYS:
        if not _HEX_ADDR.match(str(merged.get(key, ""))):
            problems.append(f"{key} 必须是 12 位十六进制地址（例如 123456789012）")
    for key in _TIMEOUT_KEYS:
        try:
            value = int(merged.get(key))
            if value < 50 or value > 600000:
                raise ValueError
        except (TypeError, ValueError):
            problems.append(f"{key} 必须是 50~600000 的整数（毫秒）")
    for key in _INT_KEYS:
        try:
            if int(merged.get(key)) < 0:
                raise ValueError
        except (TypeError, ValueError):
            problems.append(f"{key} 必须是非负整数")
    test_time = str(merged.get("test_time", "") or "").strip()
    if test_time and not re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", test_time):
        problems.append("test_time 必须为空或形如 2025-03-18 20:11:04")
    return problems


def merge_params(overrides: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    merged = default_params()
    if overrides:
        merged.update({k: v for k, v in overrides.items() if k in merged})
    return merged


def _lookup(key: str, params: Mapping[str, Any]) -> Any:
    if key not in params:
        raise CatalogError(f"用例引用了不存在的参数：{{{key}}}")
    return params[key]


def resolve_value(value: Any, params: Mapping[str, Any]) -> Any:
    """递归解析 {param} 占位符。整串只有一个占位符时保留参数原始类型。"""

    if isinstance(value, str):
        whole = _PLACEHOLDER_RE.fullmatch(value)
        if whole:
            return _lookup(whole.group(1), params)
        if "{" in value:
            def repl(match: "re.Match[str]") -> str:
                return str(_lookup(match.group(1), params))
            return _PLACEHOLDER_RE.sub(repl, value)
        return value
    if isinstance(value, list):
        return [resolve_value(v, params) for v in value]
    if isinstance(value, tuple):
        return [resolve_value(v, params) for v in value]
    if isinstance(value, dict):
        return {k: resolve_value(v, params) for k, v in value.items()}
    return value


_ALLOWED_OPS = {"send", "reply", "wait", "assert", "delay", "note"}
_ALLOWED_CHECK_HINT = "checks 中每一项必须是字符串或含 check 键的对象"


def _is_int_or_placeholder(value: Any) -> bool:
    if isinstance(value, int) and not isinstance(value, bool):
        return True
    text = str(value or "")
    if _PLACEHOLDER_RE.fullmatch(text):
        return True
    try:
        int(text)
        return True
    except ValueError:
        return False


def validate_case(case: Any, *, where: str = "") -> List[str]:
    """结构校验，返回问题列表。"""

    errors: List[str] = []
    prefix = f"{where}/" if where else ""
    if not isinstance(case, dict):
        return [f"{prefix}用例必须是对象"]
    cid = str(case.get("id", "") or "")
    if not cid:
        errors.append(f"{prefix}缺少 id")
    label = prefix + (cid or "?")
    for key in ("name", "group", "ref", "order"):
        if key not in case or case[key] in (None, ""):
            errors.append(f"{label} 缺少 {key}")
    if not isinstance(case.get("order"), int):
        errors.append(f"{label} order 必须是整数")
    steps = case.get("steps")
    if not isinstance(steps, list) or not steps:
        errors.append(f"{label} steps 必须是非空数组")
        return errors
    saves: set = set()
    for si, step in enumerate(steps, 1):
        sref = f"{label}#{si}"
        if not isinstance(step, dict):
            errors.append(f"{sref} 步骤必须是对象")
            continue
        op = step.get("op")
        if op not in _ALLOWED_OPS:
            errors.append(f"{sref} 未知 op={op!r}")
            continue
        if op in ("send", "reply"):
            frame = step.get("frame")
            if not isinstance(frame, dict) or not frame.get("di"):
                errors.append(f"{sref} {op} 必须提供 frame.di")
            elif not re.match(r"^[0-9A-Fa-f]{8}$", str(frame.get("di"))):
                errors.append(f"{sref} frame.di 必须是 8 位十六进制")
            if step.get("save"):
                saves.add(str(step["save"]))
        elif op == "wait":
            match = step.get("match")
            if not isinstance(match, dict) or not match:
                errors.append(f"{sref} wait 必须提供 match")
            else:
                ref = match.get("reply_to")
                if ref and ref not in saves:
                    errors.append(f"{sref} reply_to 引用了尚未保存的帧 {ref!r}")
            timeout_raw = step.get("timeout_ms", 5000)
            if not _is_int_or_placeholder(timeout_raw):
                errors.append(f"{sref} timeout_ms 不是整数或参数占位")
            if step.get("save"):
                saves.add(str(step["save"]))
        elif op == "assert":
            on = step.get("on")
            if not on or on not in saves:
                errors.append(f"{sref} assert.on 引用了尚未保存的帧 {on!r}")
            checks = step.get("checks")
            if not isinstance(checks, list) or not checks:
                errors.append(f"{sref} assert.checks 必须是非空数组")
            else:
                for chk in checks:
                    if isinstance(chk, str):
                        continue
                    if not isinstance(chk, dict) or not chk.get("check"):
                        errors.append(f"{sref} {_ALLOWED_CHECK_HINT}")
        elif op == "delay":
            if not _is_int_or_placeholder(step.get("ms", 0)):
                errors.append(f"{sref} delay.ms 不是整数或参数占位")
    return errors


def _read_cases_file(path: Path) -> List[dict]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    cases: Any = raw.get("cases") if isinstance(raw, dict) else raw
    if not isinstance(cases, list):
        raise CatalogError(f"{path.name} 中 cases 必须是数组")
    return cases


def load_cases(cases_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """加载并校验内置用例，按 order 升序返回。异常时抛 CatalogError。"""

    base = Path(cases_dir or CASES_DIR)
    if not base.is_dir():
        raise CatalogError(f"用例目录不存在：{base}")
    all_cases: List[Dict[str, Any]] = []
    seen_ids: Dict[str, str] = {}
    for path in sorted(base.glob("*.json"), key=lambda p: _natural_key(p.name)):
        try:
            entries = _read_cases_file(path)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise CatalogError(f"读取 {path.name} 失败：{exc}") from exc
        for entry in entries:
            errors = validate_case(entry, where=path.name)
            if errors:
                raise CatalogError("；".join(errors[:5]))
            cid = str(entry["id"])
            if cid in seen_ids:
                raise CatalogError(f"用例编号重复：{cid}（{seen_ids[cid]} 与 {path.name}）")
            seen_ids[cid] = path.name
            entry = dict(entry)
            entry["_source"] = path.name
            all_cases.append(entry)
    all_cases.sort(key=lambda c: (int(c.get("order", 9999)), str(c.get("id", ""))))
    return all_cases


def group_cases(cases: Iterable[Mapping[str, Any]]) -> List[Tuple[str, List[Mapping[str, Any]]]]:
    """按 AFN 分组（按 AFN 编号排序，组内按执行 order 排序）。"""

    buckets: Dict[str, List[Mapping[str, Any]]] = {}
    for case in cases:
        buckets.setdefault(str(case.get("group", "未分组")), []).append(case)

    def group_key(name: str) -> Tuple[int, str]:
        digits = re.findall(r"AFN(\d+)", name)
        return (int(digits[0]) if digits else 999, name)

    out: List[Tuple[str, List[Mapping[str, Any]]]] = []
    for name in sorted(buckets, key=group_key):
        items = sorted(buckets[name], key=lambda c: (int(c.get("order", 9999)), str(c.get("id", ""))))
        out.append((name, items))
    return out
