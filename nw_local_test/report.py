# -*- coding: utf-8 -*-
"""南网本地接口测试 —— 报告生成（纯逻辑，无 Qt）。

输入 CaseResult 列表 + 运行元信息 → 结构化 dict；输出自包含 HTML 与同名 JSON。
HTML 不依赖外链，可直接双击打开或打印；JSON 供再计算/归档。
"""

from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .models import CaseResult, CaseStatus

_STYLE = """
:root { color-scheme: light dark; }
* { box-sizing: border-box; }
body { margin: 0; padding: 24px 28px 60px; font: 14px/1.6 -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; color: #1f2328; background: #fff; }
h1 { font-size: 22px; margin: 0 0 4px; }
h2 { font-size: 16px; margin: 28px 0 10px; padding-bottom: 6px; border-bottom: 1px solid #d0d7de; }
h3 { font-size: 14px; margin: 14px 0 6px; }
.meta { color: #6e7781; font-size: 12px; }
table { border-collapse: collapse; width: 100%; font-size: 13px; }
th, td { border: 1px solid #d0d7de; padding: 5px 8px; text-align: left; vertical-align: top; }
th { background: #f6f8fa; font-weight: 600; }
tr:nth-child(even) td { background: #fbfcfd; }
.kv td:first-child { width: 190px; color: #57606a; background: #f6f8fa; }
.ok { color: #0a7d28; font-weight: 600; }
.err { color: #b42318; font-weight: 600; }
.warn { color: #9a6700; font-weight: 600; }
.mute { color: #8c959f; }
code, .hex { font-family: Consolas, "Courier New", monospace; font-size: 12px; }
.hex { word-break: break-all; color: #57606a; }
.cards { display: flex; flex-wrap: wrap; gap: 12px; margin: 12px 0 4px; }
.card { flex: 1 1 120px; border: 1px solid #d0d7de; border-radius: 8px; padding: 10px 12px; }
.card b { display: block; font-size: 22px; line-height: 1.2; }
.card span { color: #6e7781; font-size: 12px; }
details { margin: 8px 0; border: 1px solid #d0d7de; border-radius: 6px; padding: 6px 10px; }
summary { cursor: pointer; }
footer { margin-top: 32px; color: #8c959f; font-size: 12px; }
"""


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def _fmt_ts(value: Optional[float]) -> str:
    if not value:
        return "—"
    try:
        return datetime.fromtimestamp(float(value) / 1000.0).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return "—"


def _status_counts(results: Sequence[CaseResult]) -> Dict[str, int]:
    counts = {s.value: 0 for s in CaseStatus}
    for res in results:
        counts[res.status] = counts.get(res.status, 0) + 1
    counts["total"] = len(results)
    counts["done"] = sum(1 for r in results if r.status != CaseStatus.PENDING.value)
    return counts


def build_report(results: Iterable[CaseResult], meta: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """生成可序列化报告结构。meta 里的 started_at/finished_at 用毫秒时间戳。"""

    results = list(results)
    info = dict(meta or {})
    counts = _status_counts(results)
    report = {
        "schema": 1,
        "title": "南网本地接口协议一致性测试报告",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "meta": {
            "software_version": str(info.get("software_version", "") or ""),
            "suite_name": str(info.get("suite_name", "") or ""),
            "suite_version": str(info.get("suite_version", "") or ""),
            "started_at": info.get("started_at"),
            "finished_at": info.get("finished_at"),
            "serial": dict(info.get("serial") or {}),
            "params": {k: str(v) for k, v in (info.get("params") or {}).items()},
            "auto_reply_time": bool(info.get("auto_reply_time", False)),
            "auto_reply_reports": bool(info.get("auto_reply_reports", False)),
        },
        "summary": counts,
        "cases": [r.to_dict() for r in results],
    }
    return report


def _case_status_class(status: str) -> str:
    if status == CaseStatus.PASS.value:
        return "ok"
    if status in (CaseStatus.FAIL.value, CaseStatus.ERROR.value):
        return "err"
    if status in (CaseStatus.SKIP.value, CaseStatus.INCONCLUSIVE.value):
        return "warn"
    return "mute"


def _assertion_icon(ok: Optional[bool]) -> str:
    if ok is True:
        return "✓ 通过"
    if ok is False:
        return "✗ 失败"
    return "? 未判定"


def render_html(report: Mapping[str, Any]) -> str:
    """报告 dict → 自包含 HTML 字符串。"""

    meta = report.get("meta") or {}
    summary = report.get("summary") or {}
    cases = report.get("cases") or []
    serial = meta.get("serial") or {}
    serial_text = "、".join(f"{k}={v}" for k, v in serial.items() if v not in (None, ""))
    parts: List[str] = []
    parts.append("<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">")
    parts.append(f"<title>{_e(report.get('title'))}</title><style>{_STYLE}</style></head><body>")
    parts.append(f"<h1>{_e(report.get('title'))}</h1>")
    parts.append(f"<p class=\"meta\">生成时间：{_e(report.get('generated_at'))}"
                 + (f"　软件版本：{_e(meta.get('software_version'))}" if meta.get("software_version") else "")
                 + "</p>")
    parts.append("<div class=\"cards\">")
    for label, key in (("总数", "total"), ("通过", "通过"), ("失败", "失败"),
                       ("未判定", "未判定"), ("跳过", "跳过"), ("错误", "错误"), ("已停止", "已停止")):
        parts.append(f"<div class=\"card\"><b>{int(summary.get(key, 0) or 0)}</b><span>{label}</span></div>")
    parts.append("</div>")
    parts.append("<h2>运行信息</h2><table class=\"kv\">")
    rows = [
        ("用例包", f"{meta.get('suite_name', '')} v{meta.get('suite_version', '')}"),
        ("开始时间", _fmt_ts(meta.get("started_at"))),
        ("结束时间", _fmt_ts(meta.get("finished_at"))),
        ("串口参数", serial_text or "—"),
        ("后台自动应答", ("请求集中器时间" if meta.get("auto_reply_time") else "")
         + ("／" if (meta.get("auto_reply_time") and meta.get("auto_reply_reports")) else "")
         + ("上报信息确认" if meta.get("auto_reply_reports") else "") or "关闭"),
    ]
    params = meta.get("params") or {}
    if params:
        rows.append(("测试参数", "；".join(f"{k}={v}" for k, v in params.items() if str(v) != "")))
    for k, v in rows:
        parts.append(f"<tr><td>{_e(k)}</td><td>{_e(v)}</td></tr>")
    parts.append("</table>")

    parts.append("<h2>用例结果</h2><table><thead><tr>")
    parts.append("<th>序号</th><th>用例</th><th>状态</th><th>耗时</th><th>结论摘要</th></tr></thead><tbody>")
    for idx, case in enumerate(cases, 1):
        status = str(case.get("status", ""))
        cls = _case_status_class(status)
        parts.append("<tr>")
        parts.append(f"<td>{idx}</td><td>{_e(case.get('case_id'))} {_e(case.get('name'))}</td>")
        parts.append(f"<td class=\"{cls}\">{_e(status)}</td>")
        parts.append(f"<td>{int(case.get('elapsed_ms', 0) or 0)} ms</td>")
        parts.append(f"<td>{_e(case.get('message'))}</td></tr>")
    parts.append("</tbody></table>")

    parts.append("<h2>逐用例断言与证据</h2>")
    for idx, case in enumerate(cases, 1):
        status = str(case.get("status", ""))
        cls = _case_status_class(status)
        parts.append("<details>")
        parts.append(f"<summary><b>{idx}. {_e(case.get('case_id'))} {_e(case.get('name'))}</b>"
                     f"　<span class=\"{cls}\">{_e(status)}</span>"
                     f"　<span class=\"mute\">{_e(case.get('message'))}</span></summary>")
        assertions = case.get("assertions") or []
        if assertions:
            parts.append("<h3>断言</h3><table><thead><tr><th>结果</th><th>断言</th><th>期望</th><th>实际</th><th>说明</th></tr></thead><tbody>")
            for a in assertions:
                acls = "ok" if a.get("ok") is True else ("err" if a.get("ok") is False else "warn")
                parts.append("<tr>")
                parts.append(f"<td class=\"{acls}\">{_assertion_icon(a.get('ok'))}</td>")
                parts.append(f"<td>{_e(a.get('name'))}{'' if a.get('required', True) else '（可选）'}</td>")
                parts.append(f"<td>{_e(a.get('expected'))}</td><td>{_e(a.get('actual'))}</td>")
                parts.append(f"<td>{_e(a.get('detail'))}</td></tr>")
            parts.append("</tbody></table>")
        evidence = case.get("evidence") or []
        if evidence:
            parts.append("<h3>收发证据</h3><table><thead><tr><th>时间</th><th>方向</th><th>说明</th><th>报文（HEX）</th><th>摘要</th></tr></thead><tbody>")
            for ev in evidence:
                parts.append("<tr>")
                parts.append(f"<td>{_e(_fmt_ts(ev.get('ts')))}</td><td>{_e(ev.get('direction'))}</td>")
                parts.append(f"<td>{_e(ev.get('note'))}</td>")
                parts.append(f"<td class=\"hex\">{_e(ev.get('hex'))}</td>")
                parts.append(f"<td>{_e(ev.get('parsed_summary'))}</td></tr>")
            parts.append("</tbody></table>")
        log_lines = case.get("log") or []
        if log_lines:
            parts.append("<h3>执行日志</h3><pre style=\"font-size:12px;white-space:pre-wrap;color:#57606a\">"
                         + _e("\n".join(log_lines)) + "</pre>")
        parts.append("</details>")
    started = _fmt_ts(meta.get("started_at"))
    parts.append(f"<footer>南网本地接口协议一致性测试报告 · {_e(started)} · 本报告由软件自动生成，判定以逐条断言与原始报文为准。</footer>")
    parts.append("</body></html>")
    return "".join(parts)


def unique_stem(output_dir: Path, prefix: str = "南网本地接口一致性测试") -> str:
    base = f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    stem = base
    suffix = 2
    while (output_dir / f"{stem}.html").exists() or (output_dir / f"{stem}.json").exists():
        stem = f"{base}_{suffix}"
        suffix += 1
    return stem


def write_report(results: Iterable[CaseResult], meta: Optional[Mapping[str, Any]],
                 output_dir: Path, stem: Optional[str] = None) -> Tuple[Path, Path]:
    """写出 HTML + JSON，返回 (html_path, json_path)。"""

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    report = build_report(results, meta)
    html_text = render_html(report)
    stem = stem or unique_stem(out_dir)
    html_path = out_dir / f"{stem}.html"
    json_path = out_dir / f"{stem}.json"
    html_path.write_text(html_text, encoding="utf-8")
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return html_path, json_path
