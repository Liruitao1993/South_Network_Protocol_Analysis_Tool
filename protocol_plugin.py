# -*- coding: utf-8 -*-
"""协议自进化：本地解析脚本插件（纯标准库，无 Qt）。

让 Agent 针对核心解析器覆盖不到的帧，编写一个**本地 Python 解析脚本**，
经「候选 → 验证 → 提升 → 热加载」后，由 ``mcp_service`` 在解析报文时调用。

安全边界（措辞准确：这是「防误伤/防文档注入」的护栏，不是强安全沙箱）：
- 脚本存放在 ``app_paths.data_path("protocol_plugins")/<id>.py``，不直接改项目源码；
- 提交流程先做 AST 静态检查：只允许安全的标准库模块，禁止 os/subprocess/socket/
  网络/动态执行/文件写入等；
- 运行在独立子进程（``python -I``）中，设置超时、临时工作目录，通过 stdin/stdout
  交换 JSON；失败不会影响主进程；
- 必须通过 ``validate_parser_plugin`` 的样例验证才能 ``promote_parser_plugin``；
- 全部写入保留历史备份，可 ``rollback_evolution_asset`` 回滚。

脚本契约：
    必须定义 ``parse(frame_hex, protocol=0, parse_level=None, context=None)``；
    返回 dict（可含 rows/status/summary/frame_type）或 rows 列表。
    rows 元素可为 dict（字段/原始值/解析值/说明/起始偏移/结束偏移）或
    (字段, 原始值, 解析值, 说明, 起始偏移, 结束偏移) 元组。
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from atomic_io import atomic_write_json, atomic_write_text, read_json
from protocol_overlay import (
    merge_rows,
    match_frame,
    normalize_protocol,
    row_tuple,
    sanitize_id,
    validate_match_spec,
)

SCHEMA_VERSION = 1
STATUSES = ("candidate", "active", "deprecated")
MODES = ("post", "replace")
_MAX_CODE_BYTES = 128 * 1024
_MAX_BACKUPS = 10
_DEFAULT_TIMEOUT_S = 5.0
_MAX_TIMEOUT_S = 10.0

#: 允许脚本 import 的顶层模块（只保留纯计算/编解码所需）
ALLOWED_IMPORTS = {
    "__future__", "binascii", "base64", "codecs", "collections", "copy",
    "crcmod", "dataclasses", "datetime", "decimal", "enum", "fractions",
    "functools", "hashlib", "itertools", "json", "math", "re", "statistics",
    "string", "struct", "textwrap", "typing", "unicodedata", "zlib",
}
BANNED_CALLS = {"eval", "exec", "compile", "__import__", "open", "input", "breakpoint"}
BANNED_ATTRS = {"__subclasses__", "__globals__", "__builtins__", "__import__", "__loader__", "__spec__"}


def plugin_dir(base_dir: Optional[Any] = None) -> Path:
    if base_dir is not None:
        return Path(base_dir)
    import app_paths
    return Path(app_paths.data_path("protocol_plugins"))


def _valid_id(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if not text or not re_fullmatch_id(text):
        return None
    return text


def re_fullmatch_id(text: str) -> bool:
    import re
    return bool(re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", text or ""))


def _valid_script_name(name: Any) -> bool:
    text = str(name or "").strip()
    if not text or text in (".", ".."):
        return False
    return "/" not in text and "\\" not in text and text.endswith(".py")


# ── 脚本安全检查 ─────────────────────────────────────────────

def check_script_safety(code: str) -> List[str]:
    """AST 静态检查：返回错误列表（空列表 = 通过）。"""
    errors: List[str] = []
    if not isinstance(code, str) or not code.strip():
        return ["脚本内容为空"]
    if len(code.encode("utf-8", errors="replace")) > _MAX_CODE_BYTES:
        return [f"脚本过大（最多 {_MAX_CODE_BYTES} 字节）"]
    try:
        tree = ast.parse(code, filename="<protocol_plugin>")
    except SyntaxError as exc:
        return [f"脚本语法错误：第 {exc.lineno} 行：{exc.msg}"]
    if not any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "parse"
               for node in tree.body):
        errors.append("脚本必须定义顶层函数 parse(frame_hex, protocol=0, parse_level=None, context=None)")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = (alias.name or "").split(".")[0]
                if top not in ALLOWED_IMPORTS:
                    errors.append(f"禁止 import {alias.name}（允许：{', '.join(sorted(ALLOWED_IMPORTS))}）")
        elif isinstance(node, ast.ImportFrom):
            if getattr(node, "level", 0) > 0 and not node.module:
                errors.append("禁止相对 import")
                continue
            top = (node.module or "").split(".")[0]
            if top not in ALLOWED_IMPORTS:
                errors.append(f"禁止 from {node.module or '.'} import ...")
        elif isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name) and fn.id in BANNED_CALLS:
                errors.append(f"禁止调用 {fn.id}()")
            if isinstance(fn, ast.Attribute) and fn.attr in BANNED_ATTRS:
                errors.append(f"禁止访问 .{fn.attr}")
        elif isinstance(node, ast.Attribute):
            if node.attr in BANNED_ATTRS:
                errors.append(f"禁止访问 .{node.attr}")
    return errors


# ── 元数据 / schema ──────────────────────────────────────────

def validate_meta(meta: Any) -> List[str]:
    errors: List[str] = []
    if not isinstance(meta, dict):
        return ["插件元数据必须是 JSON 对象"]
    proto = normalize_protocol(meta.get("protocol"))
    if proto is None:
        errors.append("protocol 缺失或非法")
    else:
        meta["protocol"] = proto
    if not str(meta.get("name") or "").strip():
        errors.append("name 不能为空")
    status = str(meta.get("status") or "candidate")
    if status not in STATUSES:
        errors.append(f"status 必须是 {STATUSES}")
    mode = str(meta.get("mode") or "post").lower()
    if mode not in MODES:
        errors.append(f"mode 必须是 {MODES}")
    meta["mode"] = mode
    script_file = meta.get("script_file")
    if script_file is not None and not _valid_script_name(script_file):
        errors.append("script_file 必须是同目录下的 .py 文件名（不能含路径）")
    errors.extend(validate_match_spec(meta.get("match"), "match"))
    try:
        timeout = float(meta.get("timeout_s", _DEFAULT_TIMEOUT_S))
    except (TypeError, ValueError):
        errors.append("timeout_s 必须是数字")
    else:
        if not (0.1 <= timeout <= _MAX_TIMEOUT_S):
            errors.append(f"timeout_s 必须在 0.1~{_MAX_TIMEOUT_S:g}")
    examples = meta.get("examples", [])
    if not isinstance(examples, list):
        errors.append("examples 必须是数组")
    else:
        for i, ex in enumerate(examples):
            if not isinstance(ex, dict):
                errors.append(f"examples[{i}] 必须是对象")
                continue
            if not str(ex.get("frame_hex") or "").strip():
                errors.append(f"examples[{i}].frame_hex 不能为空")
            if ex.get("expect_rows") is not None and not isinstance(ex.get("expect_rows"), list):
                errors.append(f"examples[{i}].expect_rows 必须是数组")
    return errors


def normalize_meta(meta: Dict[str, Any], code: str = "",
                   *, status: Optional[str] = None,
                   plugin_id: Optional[str] = None) -> Dict[str, Any]:
    out = dict(meta or {})
    proto = normalize_protocol(out.get("protocol"))
    if proto is None:
        raise ValueError("protocol 缺失或非法")
    out["schema_version"] = SCHEMA_VERSION
    out["protocol"] = proto
    out["status"] = str(status or out.get("status") or "candidate")
    out["id"] = _valid_id(plugin_id) or _valid_id(out.get("id")) or sanitize_id(
        None, proto, out.get("name") or "plugin"
    )
    out["name"] = str(out.get("name") or "").strip()
    out["description"] = str(out.get("description") or "").strip()
    out["mode"] = str(out.get("mode") or "post").lower()
    out["match"] = out.get("match") if isinstance(out.get("match"), dict) else {}
    out["examples"] = list(out.get("examples") or [])
    out["source_docs"] = list(out.get("source_docs") or [])
    out["script_file"] = f"{out['id']}.py"
    try:
        out["timeout_s"] = max(0.1, min(float(out.get("timeout_s", _DEFAULT_TIMEOUT_S)), _MAX_TIMEOUT_S))
    except (TypeError, ValueError):
        out["timeout_s"] = _DEFAULT_TIMEOUT_S
    if code:
        out["sha256"] = hashlib.sha256(code.encode("utf-8")).hexdigest()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    out.setdefault("created_at", now)
    out["updated_at"] = now
    return out


# ── 存储 / 历史 ──────────────────────────────────────────────

def _backup_dir(base: Path) -> Path:
    return base / "backups"


def _backup_pair(asset_id: str, base: Path) -> None:
    meta_path = base / f"{asset_id}.json"
    script_path = base / f"{asset_id}.py"
    if not meta_path.is_file():
        return
    bdir = _backup_dir(base)
    bdir.mkdir(parents=True, exist_ok=True)
    stamp = f"{time.strftime('%Y%m%d_%H%M%S')}_{int(time.time() * 1000) % 1000:03d}"
    try:
        (bdir / f"{asset_id}.{stamp}.json").write_bytes(meta_path.read_bytes())
        if script_path.is_file():
            (bdir / f"{asset_id}.{stamp}.py").write_bytes(script_path.read_bytes())
    except OSError:
        return
    files = sorted(bdir.glob(f"{asset_id}.*.json"), key=lambda p: p.name)
    for old in files[:-_MAX_BACKUPS]:
        stem = old.name[:-5]
        try:
            old.unlink()
        except OSError:
            pass
        try:
            (bdir / f"{stem}.py").unlink()
        except OSError:
            pass


def list_plugins(protocol: Optional[int] = None, status: Optional[str] = None,
                 base_dir: Optional[Any] = None,
                 include_meta: bool = False) -> List[Dict[str, Any]]:
    base = plugin_dir(base_dir)
    if not base.is_dir():
        return []
    proto = normalize_protocol(protocol) if protocol is not None else None
    out: List[Dict[str, Any]] = []
    for path in sorted(base.glob("*.json"), key=lambda p: p.name.lower()):
        data = read_json(path, default=None)
        if not isinstance(data, dict):
            continue
        p = normalize_protocol(data.get("protocol"))
        if p is None:
            continue
        if proto is not None and p != proto:
            continue
        st = str(data.get("status") or "candidate")
        if status is not None and st != status:
            continue
        script_file = str(data.get("script_file") or f"{path.stem}.py")
        script_path = base / script_file
        item = {
            "id": str(data.get("id") or path.stem),
            "protocol": p,
            "name": str(data.get("name") or ""),
            "status": st,
            "mode": str(data.get("mode") or "post"),
            "description": str(data.get("description") or ""),
            "script_file": script_file,
            "script_exists": script_path.is_file(),
            "sha256": str(data.get("sha256") or ""),
            "example_count": len(data.get("examples") or []),
            "source_docs": data.get("source_docs") or [],
            "updated_at": data.get("updated_at", ""),
            "path": str(path),
        }
        if include_meta:
            item["meta"] = data
        out.append(item)
    return out


def get_plugin(plugin_id: str, base_dir: Optional[Any] = None) -> Optional[Dict[str, Any]]:
    aid = _valid_id(plugin_id)
    if aid is None:
        return None
    path = plugin_dir(base_dir) / f"{aid}.json"
    data = read_json(path, default=None)
    return data if isinstance(data, dict) else None


def get_plugin_code(plugin_id: str, base_dir: Optional[Any] = None) -> Optional[str]:
    meta = get_plugin(plugin_id, base_dir=base_dir)
    if not meta:
        return None
    script_file = str(meta.get("script_file") or f"{plugin_id}.py")
    if not _valid_script_name(script_file):
        return None
    path = plugin_dir(base_dir) / script_file
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def propose_plugin(meta: Dict[str, Any], code: str,
                   base_dir: Optional[Any] = None) -> Dict[str, Any]:
    safety = check_script_safety(code)
    if safety:
        raise ValueError("脚本安全/格式校验失败：" + "；".join(safety[:10]))
    normalized = normalize_meta(meta, code, status="candidate")
    errors = validate_meta(normalized)
    if errors:
        raise ValueError("插件元数据校验失败：" + "；".join(errors[:10]))
    base = plugin_dir(base_dir)
    base.mkdir(parents=True, exist_ok=True)
    aid = normalized["id"]
    _backup_pair(aid, base)
    script_path = base / f"{aid}.py"
    atomic_write_text(script_path, code)
    atomic_write_json(base / f"{aid}.json", normalized, indent=2, ensure_ascii=False)
    return normalized


def set_plugin_status(plugin_id: str, status: str,
                      base_dir: Optional[Any] = None) -> Dict[str, Any]:
    if status not in STATUSES:
        raise ValueError(f"status 必须是 {STATUSES}")
    meta = get_plugin(plugin_id, base_dir=base_dir)
    if meta is None:
        raise ValueError(f"插件不存在：{plugin_id}")
    code = get_plugin_code(plugin_id, base_dir=base_dir)
    if code is None:
        raise ValueError(f"插件脚本不存在：{plugin_id}")
    safety = check_script_safety(code)
    if safety:
        raise ValueError("脚本安全/格式校验失败：" + "；".join(safety[:10]))
    normalized = normalize_meta(meta, code, status=status, plugin_id=plugin_id)
    errors = validate_meta(normalized)
    if errors:
        raise ValueError("插件元数据校验失败：" + "；".join(errors[:10]))
    base = plugin_dir(base_dir)
    _backup_pair(normalized["id"], base)
    atomic_write_json(base / f"{normalized['id']}.json", normalized, indent=2, ensure_ascii=False)
    return normalized


def rollback_plugin(plugin_id: str, base_dir: Optional[Any] = None) -> Dict[str, Any]:
    aid = _valid_id(plugin_id)
    if aid is None:
        raise ValueError("非法插件 id")
    base = plugin_dir(base_dir)
    bdir = _backup_dir(base)
    files = sorted(bdir.glob(f"{aid}.*.json"), key=lambda p: p.name) if bdir.is_dir() else []
    if not files:
        raise ValueError(f"插件没有可回滚的历史版本：{aid}")
    latest = files[-1]
    meta = read_json(latest, default=None)
    if not isinstance(meta, dict):
        raise ValueError(f"历史版本损坏：{latest.name}")
    stem = latest.name[:-5]
    script_backup = bdir / f"{stem}.py"
    if not script_backup.is_file():
        raise ValueError(f"历史脚本缺失：{script_backup.name}")
    code = script_backup.read_text(encoding="utf-8", errors="replace")
    _backup_pair(aid, base)
    normalized = normalize_meta(meta, code, plugin_id=aid)
    errors = validate_meta(normalized)
    if errors:
        raise ValueError("历史版本元数据校验失败：" + "；".join(errors[:10]))
    atomic_write_text(base / f"{aid}.py", code)
    atomic_write_json(base / f"{aid}.json", normalized, indent=2, ensure_ascii=False)
    return normalized


# ── 脚本执行 ─────────────────────────────────────────────────

_RUNNER_CODE = r'''
import importlib.util
import json
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

script_path = sys.argv[1]
try:
    payload = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
    spec = importlib.util.spec_from_file_location("nw_protocol_plugin", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载插件脚本")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fn = getattr(mod, "parse", None)
    if not callable(fn):
        raise RuntimeError("插件脚本必须定义 parse(frame_hex, protocol=0, parse_level=None, context=None)")
    result = fn(
        payload.get("frame_hex", ""),
        protocol=payload.get("protocol", 0),
        parse_level=payload.get("parse_level"),
        context=payload.get("context") or {},
    )
    sys.stdout.write(json.dumps(result, ensure_ascii=False, default=str))
except Exception as exc:
    sys.stdout.write(json.dumps({
        "error": "%s: %s" % (type(exc).__name__, exc),
    }, ensure_ascii=False))
'''


def _rows_for_context(rows: Iterable[Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for r in rows or []:
        t = row_tuple(r)
        out.append({
            "字段": str(t[0] if t[0] is not None else ""),
            "原始值": str(t[1] if t[1] is not None else ""),
            "解析值": str(t[2] if t[2] is not None else ""),
            "说明": str(t[3] if t[3] is not None else ""),
            "起始偏移": t[4],
            "结束偏移": t[5],
        })
    return out


def _decode_stdout(stdout: str) -> Dict[str, Any]:
    text = (stdout or "").strip()
    if not text:
        return {"error": "插件无输出"}
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {"rows": obj}
    except ValueError:
        pass
    # 容忍脚本调试打印：取最后一行非空 JSON
    for line in reversed([ln.strip() for ln in text.splitlines() if ln.strip()]):
        try:
            obj = json.loads(line)
            return obj if isinstance(obj, dict) else {"rows": obj}
        except ValueError:
            continue
    return {"error": f"插件输出不是合法 JSON：{text[:200]}"}


def normalize_plugin_result(result: Any) -> Dict[str, Any]:
    """把脚本返回值统一成 {rows(tuple), status, summary, frame_type, error}。"""
    if isinstance(result, list):
        rows_raw = result
        status = "成功" if rows_raw else "失败"
        summary = ""
        frame_type = ""
        error = ""
    elif isinstance(result, dict):
        if result.get("error"):
            return {"rows": [], "status": "失败", "summary": str(result.get("error")),
                    "frame_type": "", "error": str(result.get("error"))}
        rows_raw = result.get("rows")
        if rows_raw is None:
            rows_raw = result.get("result", [])
        if isinstance(rows_raw, dict):
            rows_raw = [rows_raw]
        if not isinstance(rows_raw, list):
            rows_raw = []
        rows_raw = [r for r in rows_raw if r is not None]
        status = str(result.get("status") or ("成功" if rows_raw else "失败"))
        summary = str(result.get("summary") or "")
        frame_type = str(result.get("frame_type") or result.get("type") or "")
        error = str(result.get("error") or "")
    else:
        return {"rows": [], "status": "失败", "summary": "插件返回类型非法",
                "frame_type": "", "error": "插件返回类型非法"}
    rows = [row_tuple(r) for r in rows_raw]
    return {"rows": rows, "status": status, "summary": summary,
            "frame_type": frame_type, "error": error}


def execute_plugin(meta_or_id: Any, frame_hex: str, protocol: int,
                   parse_level: Optional[str] = None,
                   core_rows: Optional[Iterable[Any]] = None,
                   timeout_s: Optional[float] = None,
                   base_dir: Optional[Any] = None) -> Dict[str, Any]:
    """在独立子进程中执行插件，返回 ok/rows/status/summary/frame_type/error。"""
    meta = get_plugin(meta_or_id, base_dir=base_dir) if isinstance(meta_or_id, str) else meta_or_id
    if not isinstance(meta, dict):
        return {"ok": False, "error": f"插件不存在：{meta_or_id}"}
    errors = validate_meta(meta)
    if errors:
        return {"ok": False, "error": "插件元数据非法：" + "；".join(errors[:10])}
    base = plugin_dir(base_dir)
    script_file = str(meta.get("script_file") or f"{meta.get('id')}.py")
    if not _valid_script_name(script_file):
        return {"ok": False, "error": "插件脚本文件名非法"}
    script_path = (base / script_file)
    try:
        script_path = script_path.resolve()
        base_resolved = base.resolve()
        if base_resolved not in script_path.parents and script_path.parent != base_resolved:
            return {"ok": False, "error": "插件脚本路径越界"}
    except OSError as exc:
        return {"ok": False, "error": f"插件脚本路径异常：{exc}"}
    if not script_path.is_file():
        return {"ok": False, "error": f"插件脚本不存在：{script_file}"}
    try:
        code = script_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"ok": False, "error": f"读取插件脚本失败：{exc}"}
    safety = check_script_safety(code)
    if safety:
        return {"ok": False, "error": "插件脚本安全校验失败：" + "；".join(safety[:10])}

    timeout = timeout_s if timeout_s is not None else meta.get("timeout_s", _DEFAULT_TIMEOUT_S)
    try:
        timeout = max(0.1, min(float(timeout), _MAX_TIMEOUT_S))
    except (TypeError, ValueError):
        timeout = _DEFAULT_TIMEOUT_S
    payload = {
        "frame_hex": str(frame_hex or ""),
        "protocol": int(protocol),
        "parse_level": parse_level,
        "context": {"core_rows": _rows_for_context(core_rows or [])},
    }
    try:
        with tempfile.TemporaryDirectory(prefix="nw_plugin_") as td:
            proc = subprocess.run(
                [sys.executable, "-I", "-c", _RUNNER_CODE, str(script_path)],
                input=json.dumps(payload, ensure_ascii=False),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                cwd=td,
                env={
                    "SystemRoot": os.environ.get("SystemRoot", ""),
                    "WINDIR": os.environ.get("WINDIR", ""),
                    "PYTHONIOENCODING": "utf-8",
                    "PYTHONUTF8": "1",
                    "TEMP": td,
                    "TMP": td,
                },
            )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"插件执行超时（{timeout:g}s）"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"插件执行失败：{type(exc).__name__}: {exc}"}

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()[:300]
        return {"ok": False, "error": f"插件退出码 {proc.returncode}：{err}"}
    decoded = _decode_stdout(proc.stdout)
    normalized = normalize_plugin_result(decoded)
    if normalized.get("error"):
        return {"ok": False, "error": normalized["error"]}
    return {"ok": True, **normalized, "raw_result": decoded}


# ── 运行时匹配 / 合并 ────────────────────────────────────────

def matching_plugins(protocol: int, data: bytes, mode: Optional[str] = None,
                     base_dir: Optional[Any] = None) -> List[Dict[str, Any]]:
    out = []
    for item in list_plugins(protocol=protocol, status="active", base_dir=base_dir, include_meta=True):
        meta = item.get("meta") or {}
        if mode and str(meta.get("mode") or "post") != mode:
            continue
        if not item.get("script_exists"):
            continue
        if match_frame(meta.get("match"), data):
            out.append(meta)
    return out


def run_replace_plugins(protocol: int, data: bytes, frame_hex: str,
                        parse_level: Optional[str] = None,
                        base_dir: Optional[Any] = None
                        ) -> Tuple[Optional[List[Tuple[Any, ...]]], List[Dict[str, Any]]]:
    infos: List[Dict[str, Any]] = []
    for meta in matching_plugins(protocol, data, mode="replace", base_dir=base_dir):
        res = execute_plugin(meta, frame_hex, protocol, parse_level=parse_level, base_dir=base_dir)
        info: Dict[str, Any] = {
            "id": meta.get("id"), "name": meta.get("name", ""), "mode": "replace",
            "ok": bool(res.get("ok")),
        }
        if not res.get("ok"):
            info["error"] = res.get("error", "")
            infos.append(info)
            continue
        rows = res.get("rows") or []
        info["rows_added"] = len(rows)
        info["summary"] = res.get("summary", "")
        info["frame_type"] = res.get("frame_type", "")
        infos.append(info)
        if rows:
            return rows, infos
    return None, infos


def run_post_plugins(protocol: int, data: bytes, frame_hex: str,
                     rows: Iterable[Any], parse_level: Optional[str] = None,
                     base_dir: Optional[Any] = None
                     ) -> Tuple[List[Tuple[Any, ...]], List[Dict[str, Any]]]:
    base_rows = [row_tuple(r) for r in rows or []]
    infos: List[Dict[str, Any]] = []
    for meta in matching_plugins(protocol, data, mode="post", base_dir=base_dir):
        res = execute_plugin(
            meta, frame_hex, protocol, parse_level=parse_level,
            core_rows=base_rows, base_dir=base_dir,
        )
        info: Dict[str, Any] = {
            "id": meta.get("id"), "name": meta.get("name", ""), "mode": "post",
            "ok": bool(res.get("ok")),
        }
        if not res.get("ok"):
            info["error"] = res.get("error", "")
            infos.append(info)
            continue
        merged, stats = merge_rows(
            base_rows, res.get("rows") or [], replace=False, allow_overlap=True
        )
        base_rows = merged
        info.update(stats)
        infos.append(info)
    return base_rows, infos


__all__ = [
    "SCHEMA_VERSION",
    "STATUSES",
    "MODES",
    "ALLOWED_IMPORTS",
    "plugin_dir",
    "check_script_safety",
    "validate_meta",
    "normalize_meta",
    "list_plugins",
    "get_plugin",
    "get_plugin_code",
    "propose_plugin",
    "set_plugin_status",
    "rollback_plugin",
    "normalize_plugin_result",
    "execute_plugin",
    "matching_plugins",
    "run_replace_plugins",
    "run_post_plugins",
]
