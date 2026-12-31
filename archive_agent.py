# -*- coding: utf-8 -*-
"""档案管理页的 Agent 语义操作层。

只操作 ``ArchiveWidget`` 的状态与既有业务方法，不弹模态对话框；
由 ``gui_agent_bridge.DesktopGuiBackend`` 在主线程排队调用，
再经 ``mcp_service`` 暴露为 MCP / 内置 Agent 工具。

约定：所有函数返回 JSON 可序列化 dict，失败返回 ``{"ok": False, "error": ...}``。
"""

from __future__ import annotations

import copy
import json
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple

import archive_copy_items as C

TABLE_COLUMNS = [
    "选择", "序号", "电表号/从节点地址", "电表协议", "相位/相序", "状态",
    "版本信息", "详细版本", "抄读结果", "其他信息", "抄读耗时", "抄读内容",
]

ROW_FIELDS = [
    "checked", "seq", "meter_id", "protocol", "phase", "status",
    "version", "version_detail", "result", "extra", "elapsed", "content",
]

_BUTTON_ATTRS = (
    "add_node_btn", "del_node_btn", "init_archive_btn",
    "export_archive_btn", "import_archive_btn",
    "query_count_btn", "query_info_btn", "query_version_btn",
    "query_version_detail_btn", "copy_items_btn",
    "copy_test_btn", "concurrent_copy_btn", "stop_copy_btn", "clear_records_btn",
    "add_task_btn", "init_task_btn", "start_task_btn", "pause_task_btn",
)

_SOUTH_ACTIONS = {"add_task", "init_task", "start_task", "pause_task"}
_GDW_ACTIONS = {"copy_test", "concurrent_copy"}
_ALL_ACTIONS = {
    "add_nodes", "delete_nodes", "init_archive", "query_node_count",
    "query_node_info", "query_version", "query_version_detail",
    "copy_test", "concurrent_copy", "add_task", "init_task", "start_task",
    "pause_task", "stop_copy", "clear_records", "clear_table",
}


# ── 基础工具 ────────────────────────────────────────────────────────────

def _ok(**kw: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"ok": True}
    out.update(kw)
    return out


def _err(msg: str, **kw: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"ok": False, "error": msg}
    out.update(kw)
    return out


def _cell_text(widget: Any, row: int, col: int) -> str:
    try:
        item = widget.table.item(row, col)
        return item.text() if item is not None else ""
    except Exception:
        return ""


def _cell_tooltip(widget: Any, row: int, col: int) -> str:
    try:
        item = widget.table.item(row, col)
        return item.toolTip() if item is not None else ""
    except Exception:
        return ""


def _row_checked(widget: Any, row: int) -> bool:
    try:
        from PySide6.QtCore import Qt

        item = widget.table.item(row, 0)
        return bool(item is not None and item.checkState() == Qt.CheckState.Checked)
    except Exception:
        return False


def _set_row_checked(widget: Any, row: int, checked: bool) -> bool:
    try:
        from PySide6.QtCore import Qt

        item = widget.table.item(row, 0)
        if item is None:
            return False
        item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        return True
    except Exception:
        return False


def _combo_info(combo: Any) -> Dict[str, Any]:
    if combo is None:
        return {}
    return {
        "text": combo.currentText(),
        "data": combo.currentData(),
        "index": combo.currentIndex(),
        "options": [combo.itemText(i) for i in range(combo.count())],
    }


def _set_combo(combo: Any, value: Any) -> bool:
    """按索引 / itemData / 文本（全等或包含）设置 QComboBox。"""
    if combo is None or value is None:
        return False
    idx = -1
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        idx = combo.findData(value)
        if idx < 0 and 0 <= value < combo.count():
            idx = value
    else:
        raw = str(value).strip()
        if not raw:
            return False
        idx = combo.findText(raw)
        if idx < 0:
            try:
                idx = combo.findData(int(raw, 0))
            except ValueError:
                pass
        if idx < 0:
            for i in range(combo.count()):
                txt = combo.itemText(i)
                if raw in txt or txt in raw:
                    idx = i
                    break
    if idx < 0:
        return False
    combo.setCurrentIndex(idx)
    return True


def _norm_addr(addr: Any) -> Optional[str]:
    text = str(addr or "").strip().replace(" ", "")
    if not text or len(text) > 12:
        return None
    try:
        int(text, 16)
    except ValueError:
        return None
    return text.zfill(12)


def _coerce_indices(indices: Any) -> Optional[List[int]]:
    if indices is None:
        return None
    if isinstance(indices, bool):
        return None
    if isinstance(indices, int):
        return [indices]
    if isinstance(indices, str):
        parts = [p.strip() for p in indices.replace("，", ",").split(",") if p.strip()]
        out: List[int] = []
        for p in parts:
            try:
                out.append(int(p))
            except ValueError:
                return None
        return out
    if isinstance(indices, (list, tuple)):
        out = []
        for v in indices:
            try:
                out.append(int(v))
            except (TypeError, ValueError):
                return None
        return out
    return None


def _resolve_rows(widget: Any, indices: Any = None, addresses: Any = None) -> Tuple[List[int], Optional[str]]:
    """把 indices / addresses 解析成 0 基行号（去重保序）；无效地址返回错误。"""
    rows: List[int] = []
    idx_list = _coerce_indices(indices)
    if indices is not None and idx_list is None:
        return [], "indices 必须是整数或整数数组（0 基行号）"
    total = widget.table.rowCount()
    for r in idx_list or []:
        if 0 <= r < total and r not in rows:
            rows.append(r)
    if addresses is not None:
        if isinstance(addresses, str):
            addrs = [addresses]
        elif isinstance(addresses, (list, tuple)):
            addrs = [str(a) for a in addresses]
        else:
            return [], "addresses 必须是字符串或字符串数组"
        row_by_addr = {}
        for r in range(total):
            row_by_addr.setdefault(_cell_text(widget, r, 2).strip().upper(), []).append(r)
        for raw in addrs:
            key = str(raw or "").strip().upper()
            key12 = key.zfill(12) if key else ""
            hits = row_by_addr.get(key) or row_by_addr.get(key12) or []
            if not hits:
                return [], f"表格中没有地址 {raw}"
            for r in hits:
                if r not in rows:
                    rows.append(r)
    return rows, None


def _busy(widget: Any) -> bool:
    return bool(
        getattr(widget, "_is_copy_testing", False)
        or getattr(widget, "_is_querying_version", False)
        or getattr(widget, "_node_query", None)
    )


def _serial_connected(widget: Any) -> bool:
    worker = getattr(widget, "serial_worker", None)
    if worker is None:
        return False
    try:
        return bool(worker.is_open())
    except Exception:
        return False


def _simple_item(it: Dict[str, Any]) -> Dict[str, Any]:
    out = {
        "key": it.get("key", ""),
        "name": it.get("name", ""),
        "proto": it.get("proto", ""),
        "kind": it.get("kind", ""),
        "di": it.get("di", ""),
        "oad": it.get("oad", ""),
        "enabled": "1" if str(it.get("enabled", "0")) in ("1", "True", "true") else "0",
    }
    if it.get("note"):
        out["note"] = it.get("note")
    if it.get("entries"):
        out["entries"] = copy.deepcopy(it.get("entries"))
    return out


def _log_lines(widget: Any) -> List[str]:
    try:
        text = widget.serial_log.toPlainText()
    except Exception:
        text = ""
    return text.splitlines()


# ── 状态读取 ────────────────────────────────────────────────────────────

def get_state(
    widget: Any,
    include_rows: bool = True,
    log_tail: int = 0,
    max_rows: int = 500,
) -> Dict[str, Any]:
    """读取档案管理页完整状态：模式/配置/运行态/表格/统计/日志尾部。"""
    table = widget.table
    total_rows = table.rowCount()
    limit = max(1, int(max_rows or 500))
    rows: List[Dict[str, Any]] = []
    if include_rows:
        for r in range(min(total_rows, limit)):
            cells = [_cell_text(widget, r, c) for c in range(table.columnCount())]
            row: Dict[str, Any] = {"row": r, "checked": _row_checked(widget, r)}
            for i, field in enumerate(ROW_FIELDS):
                row[field] = cells[i] if i < len(cells) else ""
            row["cells"] = cells
            tooltips = {}
            for c in (6, 7, 11):
                tip = _cell_tooltip(widget, r, c)
                if tip:
                    tooltips[str(c)] = tip
            if tooltips:
                row["tooltips"] = tooltips
            rows.append(row)

    buttons: Dict[str, Dict[str, Any]] = {}
    for attr in _BUTTON_ATTRS:
        btn = getattr(widget, attr, None)
        if btn is None:
            continue
        try:
            buttons[attr[:-4]] = {
                "text": btn.text(),
                "visible": bool(btn.isVisibleTo(widget)),
                "enabled": bool(btn.isEnabled()),
                "tooltip": btn.toolTip(),
            }
        except Exception:
            continue

    copy_config = {
        "count": widget.copy_count_input.text(),
        "timeout_ms": widget.copy_timeout_input.text(),
        "summary": widget.copy_summary_label.text(),
    }
    try:
        copy_config["enabled_items"] = [
            {"key": it.get("key", ""), "name": it.get("name", ""),
             "di": it.get("di", ""), "oad": it.get("oad", "")}
            for it in C.enabled_items(widget._copy_items)
        ]
    except Exception:
        copy_config["enabled_items"] = []

    state: Dict[str, Any] = {
        "ok": True,
        "protocol_mode": widget.protocol_mode,
        "serial_connected": _serial_connected(widget),
        "status_text": widget.status_label.text() if hasattr(widget, "status_label") else "",
        "busy": _busy(widget),
        "running": {
            "copy": bool(getattr(widget, "_is_copy_testing", False)),
            "copy_mode": getattr(widget, "_copy_test_mode", ""),
            "version_query": bool(getattr(widget, "_is_querying_version", False)),
            "version_query_mode": getattr(widget, "_version_query_mode", ""),
            "node_query": bool(getattr(widget, "_node_query", None)),
            "south_init_pending": bool(getattr(widget, "_south_init_pending", False)),
            "south_need_start": bool(getattr(widget, "_south_need_start", False)),
        },
        "copy_config": copy_config,
        "config": {
            "south": {
                "src_addr": widget.src_addr.text(),
                "dst_addr": widget.dst_addr.text(),
                "dir": _combo_info(widget.dir_combo),
                "prm": _combo_info(widget.prm_combo),
                "add": _combo_info(widget.add_combo),
            },
            "gdw": {
                "src_addr": widget.gdw_src_addr.text(),
                "dst_addr": widget.gdw_dst_addr.text(),
                "seq": widget.gdw_seq.text(),
                "dir": _combo_info(widget.gdw_dir),
                "prm": _combo_info(widget.gdw_prm),
                "comm_module": _combo_info(widget.gdw_comm_module),
                "relay_level": _combo_info(widget.gdw_relay_level),
            },
        },
        "buttons": buttons,
        "node_count": total_rows,
        "columns": TABLE_COLUMNS[:table.columnCount()],
        "copy_stats": copy.deepcopy(getattr(widget, "_copy_test_stats", {}) or {}),
        "version_query_stats": copy.deepcopy(getattr(widget, "_version_query_stats", {}) or {}),
    }
    if include_rows:
        state["rows"] = rows
        state["rows_truncated"] = total_rows > len(rows)
    try:
        tail = max(0, int(log_tail or 0))
    except (TypeError, ValueError):
        tail = 0
    if tail:
        state["log_tail"] = _log_lines(widget)[-tail:]
    return state


def get_log(widget: Any, limit: int = 100) -> Dict[str, Any]:
    """读取操作日志尾部。"""
    try:
        lim = max(1, int(limit))
    except (TypeError, ValueError):
        lim = 100
    lines = _log_lines(widget)
    return _ok(lines=lines[-lim:], count=min(len(lines), lim), total=len(lines))


# ── 配置 ────────────────────────────────────────────────────────────────

def set_config(widget: Any, **kwargs: Any) -> Dict[str, Any]:
    """设置档案页配置（协议模式 / 南网与国网帧配置 / 抄读次数与超时）。"""
    applied: Dict[str, Any] = {}
    errors: List[str] = []

    mode = kwargs.get("protocol_mode")
    if mode is not None:
        raw = str(mode).strip().lower()
        if raw in ("south", "0", "南网", "南网协议", "protocol0"):
            widget.set_protocol_mode("south")
            applied["protocol_mode"] = "south"
        elif raw in ("gdw", "7", "国网", "国网协议", "protocol7"):
            widget.set_protocol_mode("gdw")
            applied["protocol_mode"] = "gdw"
        else:
            errors.append(f"protocol_mode 只能是 south / gdw：{mode!r}")

    for key, attr in (("src_addr", "src_addr"), ("dst_addr", "dst_addr"),
                      ("gdw_src_addr", "gdw_src_addr"), ("gdw_dst_addr", "gdw_dst_addr")):
        val = kwargs.get(key)
        if val is None:
            continue
        addr = _norm_addr(val)
        if addr is None:
            errors.append(f"{key} 必须是 1~12 位十六进制地址：{val!r}")
            continue
        getattr(widget, attr).setText(addr)
        applied[key] = addr

    combo_keys = {
        "dir": "dir_combo", "prm": "prm_combo", "add": "add_combo",
        "gdw_dir": "gdw_dir", "gdw_prm": "gdw_prm",
        "gdw_comm_module": "gdw_comm_module", "gdw_relay_level": "gdw_relay_level",
        "gdw_seq": "gdw_seq",
    }
    for key, attr in combo_keys.items():
        val = kwargs.get(key)
        if val is None:
            continue
        combo = getattr(widget, attr, None)
        if attr == "gdw_seq":
            try:
                seq = int(val) & 0xFF
            except (TypeError, ValueError):
                errors.append(f"gdw_seq 必须是 0~255 整数：{val!r}")
                continue
            widget.gdw_seq.setText(str(seq))
            widget._gdw_seq_counter = seq
            applied[key] = seq
            continue
        if _set_combo(combo, val):
            applied[key] = _combo_info(combo)
        else:
            errors.append(f"{key} 无法匹配选项：{val!r}")

    if kwargs.get("copy_count") is not None:
        try:
            count = int(kwargs["copy_count"])
        except (TypeError, ValueError):
            errors.append(f"copy_count 必须是整数：{kwargs.get('copy_count')!r}")
        else:
            if 1 <= count <= 100000:
                widget.copy_count_input.setText(str(count))
                applied["copy_count"] = count
            else:
                errors.append("copy_count 有效范围 1~100000")
    if kwargs.get("timeout_ms") is not None:
        try:
            timeout = int(kwargs["timeout_ms"])
        except (TypeError, ValueError):
            errors.append(f"timeout_ms 必须是整数：{kwargs.get('timeout_ms')!r}")
        else:
            if 500 <= timeout <= 3600000:
                widget.copy_timeout_input.setText(str(timeout))
                applied["timeout_ms"] = timeout
            else:
                errors.append("timeout_ms 有效范围 500~3600000")

    widget._log(f"[Agent] 设置配置：{applied}" if applied else "[Agent] 设置配置失败")
    out = _ok(applied=applied)
    if errors:
        out["warnings"] = errors
    out["state"] = get_state(widget, include_rows=False, log_tail=0)
    return out


def get_copy_items(widget: Any) -> Dict[str, Any]:
    """读取抄读数据项配置（645 / 698 / STA 模块）。"""
    items = [_simple_item(it) for it in (getattr(widget, "_copy_items", None) or C.load_items())]
    return _ok(
        items=items,
        enabled=[it for it in items if it["enabled"] == "1"],
        count=len(items),
    )


def _item_identifiers(it: Dict[str, Any]) -> List[str]:
    out = []
    for k in ("key", "name", "di", "oad"):
        v = str(it.get(k) or "").strip()
        if v:
            out.append(v.upper())
    return out


def set_copy_items(
    widget: Any,
    enabled: Optional[List[str]] = None,
    items: Optional[List[Dict[str, Any]]] = None,
    replace: bool = False,
) -> Dict[str, Any]:
    """修改抄读数据项。

    - ``items``：新增/覆盖数据项（字段同 archive_copy_items：name/di/oad/proto/kind…）
    - ``replace=True`` 时用 ``items`` 整体替换现有列表（默认按 key 或 proto+标识合并）
    - ``enabled``：传入标识列表（key/name/di/oad 任一匹配）替换「勾选集合」；
      传空列表表示全部不勾；不传则保持原勾选。
    """
    current = [dict(it) for it in (getattr(widget, "_copy_items", None) or C.load_items())]

    if items is not None:
        if not isinstance(items, list):
            return _err("items 必须是对象数组")
        if replace:
            current = []
        normalized: List[Dict[str, Any]] = []
        for idx, raw in enumerate(items):
            if not isinstance(raw, dict):
                return _err(f"items[{idx}] 必须是对象")
            norm = C.normalize_item(dict(raw))
            if norm is None:
                return _err(f"items[{idx}] 数据标识不合法（645/模块需 8 位 DI，698 需 8 位 OAD）")
            normalized.append(norm)
        for norm in normalized:
            replaced = False
            for i, exist in enumerate(current):
                same_key = exist.get("key") and exist.get("key") == norm.get("key")
                same_ident = (
                    exist.get("proto") == norm.get("proto")
                    and exist.get("di") == norm.get("di")
                    and exist.get("oad") == norm.get("oad")
                    and exist.get("name") == norm.get("name")
                )
                if same_key or same_ident:
                    current[i] = norm
                    replaced = True
                    break
            if not replaced:
                current.append(norm)

    if enabled is not None:
        if isinstance(enabled, str):
            wanted = [enabled]
        elif isinstance(enabled, (list, tuple)):
            wanted = [str(x) for x in enabled]
        else:
            return _err("enabled 必须是标识字符串数组")
        wanted_u = {w.strip().upper() for w in wanted if str(w).strip()}
        for it in current:
            idents = {x.upper() for x in _item_identifiers(it)}
            it["enabled"] = "1" if (idents & wanted_u) else "0"
        if wanted_u:
            matched = any(
                {x.upper() for x in _item_identifiers(it)} & wanted_u for it in current
            )
            if not matched:
                return _err(f"enabled 未匹配到任何已有数据项：{wanted}")

    if not C.enabled_items(current):
        return _err("至少需要勾选一个数据项")
    try:
        C.save_items(current)
    except Exception as exc:  # noqa: BLE001
        return _err(f"保存抄读数据项失败：{exc}")
    widget._copy_items = current
    chosen = C.enabled_items(current)
    widget._log("[Agent] 更新抄读数据项：" + "、".join(
        f"{it.get('name')}({it.get('di') or it.get('oad')})" for it in chosen))
    return _ok(
        items=[_simple_item(it) for it in current],
        enabled=[_simple_item(it) for it in chosen],
        count=len(current),
    )


# ── 档案表格读写 ────────────────────────────────────────────────────────

def add_meter(widget: Any, **kwargs: Any) -> Dict[str, Any]:
    """向档案表格添加一块电表（参数同「添加电表」对话框）。"""
    if _busy(widget):
        return _err("当前有抄读/查询任务在运行，请先停止再修改档案表格")
    meter_id = _norm_addr(kwargs.get("meter_id"))
    if meter_id is None:
        return _err(f"meter_id 必须是 1~12 位十六进制电表号：{kwargs.get('meter_id')!r}")
    protocol = str(kwargs.get("protocol") or "DL/T645-2007").strip()
    allowed_protos = {"DL/T698.45", "DL/T645-2007", "DL/T645-1997",
                      "Wrapper", "HDLC", "透明传输"}
    if protocol not in allowed_protos:
        return _err(f"protocol 不支持：{protocol!r}（可选：{sorted(allowed_protos)}）")
    phase = str(kwargs.get("phase") or "-").strip()
    info = {
        "meter_id": meter_id,
        "module_id": str(kwargs.get("module_id") or "").strip(),
        "comm_type": str(kwargs.get("comm_type") or "电力载波").strip(),
        "protocol": protocol,
        "phase": phase,
        "meter_type": str(kwargs.get("meter_type") or "电能表").strip(),
        "remark": str(kwargs.get("remark") or "").strip(),
        "status": str(kwargs.get("status") or "在线").strip(),
        "extra": str(kwargs.get("extra") or "").strip(),
    }
    row = widget.table.rowCount()
    try:
        widget._add_meter_to_table(info, save=False)
    except Exception as exc:  # noqa: BLE001
        return _err(f"添加电表失败：{exc}")
    widget._save_archive()
    widget._log(f"[Agent] 添加电表 {meter_id}（{protocol}）")
    return _ok(row=row, meter=info, node_count=widget.table.rowCount())


def delete_meters(
    widget: Any,
    indices: Any = None,
    addresses: Any = None,
    all_rows: bool = False,
) -> Dict[str, Any]:
    """删除档案表格行（按 0 基行号 / 地址 / all_rows=True 全删），不弹确认框。"""
    if _busy(widget):
        return _err("当前有抄读/查询任务在运行，请先停止再修改档案表格")
    total = widget.table.rowCount()
    if all_rows:
        if total == 0:
            return _ok(removed=[], node_count=0)
        rows = list(range(total))
    else:
        rows, err = _resolve_rows(widget, indices=indices, addresses=addresses)
        if err:
            return _err(err)
    if not rows:
        return _err("没有指定要删除的行（传 indices / addresses / all_rows=True）")
    removed = []
    for r in sorted(rows, reverse=True):
        removed.append({
            "row": r,
            "meter_id": _cell_text(widget, r, 2).strip(),
            "protocol": _cell_text(widget, r, 3).strip(),
        })
        widget.table.removeRow(r)
        if 0 <= r < len(widget._node_data):
            widget._node_data.pop(r)
    for r in range(widget.table.rowCount()):
        item = widget.table.item(r, 1)
        if item is not None:
            item.setText(str(r + 1))
    widget._save_archive()
    widget._log(f"[Agent] 删除 {len(removed)} 条档案行")
    return _ok(removed=list(reversed(removed)), node_count=widget.table.rowCount())


def select_rows(
    widget: Any,
    indices: Any = None,
    addresses: Any = None,
    checked: bool = True,
    all_rows: bool = False,
    clear_first: bool = False,
) -> Dict[str, Any]:
    """勾选/取消勾选表格行。"""
    total = widget.table.rowCount()
    if all_rows:
        rows = list(range(total))
    else:
        rows, err = _resolve_rows(widget, indices=indices, addresses=addresses)
        if err:
            return _err(err)
    if not rows:
        return _err("没有指定要操作的行（传 indices / addresses / all_rows=True）")
    if clear_first:
        for r in range(total):
            _set_row_checked(widget, r, False)
    changed = 0
    for r in rows:
        if _set_row_checked(widget, r, bool(checked)):
            changed += 1
    checked_rows = [r for r in range(total) if _row_checked(widget, r)]
    return _ok(changed=changed, checked_rows=checked_rows)


# ── 导入 / 导出 ────────────────────────────────────────────────────────

def export_archive(widget: Any, path: str) -> Dict[str, Any]:
    """导出档案 JSON（不弹文件选择框）。"""
    p = str(path or "").strip()
    if not p:
        return _err("path 不能为空")
    try:
        from atomic_io import atomic_write_json

        atomic_write_json(p, widget._node_data)
    except Exception as exc:  # noqa: BLE001
        return _err(f"导出失败：{exc}")
    widget._log(f"[本地] 档案已导出: {p}")
    return _ok(path=os.path.abspath(p), count=len(widget._node_data))


def import_archive(widget: Any, path: str) -> Dict[str, Any]:
    """导入档案 JSON（覆盖当前表格，不弹确认框）。"""
    if _busy(widget):
        return _err("当前有抄读/查询任务在运行，请先停止再导入档案")
    p = str(path or "").strip()
    if not p:
        return _err("path 不能为空")
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            return _err("文件格式错误：应为 JSON 数组")
        widget.table.setRowCount(0)
        widget._node_data.clear()
        for info in data:
            if not isinstance(info, dict):
                continue
            info.setdefault("meter_id", "")
            info.setdefault("module_id", "")
            info.setdefault("comm_type", "电力载波")
            info.setdefault("protocol", "DL/T698.45")
            info.setdefault("phase", "未知")
            info.setdefault("meter_type", "电能表")
            info.setdefault("remark", "")
            widget._add_meter_to_table(info, save=False)
        widget._save_archive()
    except Exception as exc:  # noqa: BLE001
        return _err(f"导入失败：{exc}")
    widget._log(f"[本地] 已导入 {len(widget._node_data)} 条档案记录")
    return _ok(path=os.path.abspath(p), count=len(widget._node_data))


# ── 业务动作 ────────────────────────────────────────────────────────────

def _build_delete_nodes_frame(widget: Any, checked_rows: List[int]) -> bytes:
    if widget.protocol_mode == "south":
        node_list = []
        for row in checked_rows:
            addr_str = _cell_text(widget, row, 2).strip() or "0"
            node_list.append({"从节点地址": addr_str.zfill(12)})
        return widget._build_south_frame((0xE8, 0x02, 0x04, 0x03),
                                         {"从节点地址列表": node_list})
    node_list = []
    for row in checked_rows:
        addr_str = _cell_text(widget, row, 2).strip() or "0"
        node_list.append({"从节点地址": addr_str.zfill(12)})
    return widget._build_gdw_frame(0x11, 2, {"从节点列表": node_list})


def _checked(widget: Any) -> List[int]:
    return [r for r in range(widget.table.rowCount()) if _row_checked(widget, r)]


def action(widget: Any, action_name: str) -> Dict[str, Any]:
    """执行档案页按钮动作（等价点击，但不弹模态对话框）。

    支持动作：
    add_nodes / delete_nodes / init_archive / query_node_count / query_node_info /
    query_version / query_version_detail / copy_test / concurrent_copy /
    add_task / init_task / start_task / pause_task / stop_copy / clear_records / clear_table
    """
    name = str(action_name or "").strip().lower()
    if name not in _ALL_ACTIONS:
        return _err(f"未知动作 {action_name!r}；可选：{sorted(_ALL_ACTIONS)}")
    mode = widget.protocol_mode

    if name == "clear_table":
        if _busy(widget):
            return _err("当前有抄读/查询任务在运行，请先停止再清空表格")
        widget._clear_table()
        return _ok(action=name, node_count=widget.table.rowCount())

    if name == "clear_records":
        if _busy(widget):
            return _err("抄读/查询进行中；请先 archive_action('stop_copy') 再清除记录")
        widget._on_clear_test_records()
        return _ok(action=name)

    if name == "stop_copy":
        widget._on_stop_copy_test()
        return _ok(action=name, busy=_busy(widget))

    if name in ("add_nodes", "delete_nodes"):
        rows = _checked(widget)
        if not rows:
            return _err("请先勾选要操作的从节点（archive_select_rows）")
        if name == "add_nodes":
            widget._on_add_nodes()
        else:
            if not widget.serial_worker:
                return _err("串口未连接")
            frame = _build_delete_nodes_frame(widget, rows)
            widget._send_hex(frame.hex().upper(), "删除从节点")
        return _ok(action=name, rows=rows)

    if name == "init_archive":
        widget._on_init_archive()
        return _ok(action=name, protocol_mode=mode)

    if name == "query_node_count":
        widget._on_query_node_count()
        return _ok(action=name)

    if name == "query_node_info":
        widget._on_query_node_info()
        return _ok(action=name, busy=_busy(widget))

    if name in ("query_version", "query_version_detail"):
        rows = _checked(widget)
        if not rows:
            return _err("请先勾选要查询版本的从节点（archive_select_rows）")
        if getattr(widget, "_is_copy_testing", False):
            return _err("抄读任务进行中，请先停止")
        widget._start_version_query(rows, "simple" if name == "query_version" else "detail")
        return _ok(action=name, rows=rows, busy=_busy(widget))

    if name in _GDW_ACTIONS:
        if mode != "gdw":
            return _err("点抄测试 / 并发抄表仅国网协议模式（protocol_mode='gdw'）支持")
        rows = _checked(widget)
        if not rows:
            return _err("请先勾选要抄读的电表（archive_select_rows）")
        widget._start_copy_test(rows, "sequential" if name == "copy_test" else "concurrent")
        return _ok(action=name, rows=rows, busy=_busy(widget))

    if name in _SOUTH_ACTIONS:
        if mode != "south":
            return _err("添加/初始化/启动/暂停任务仅南网协议模式支持")
        if name == "init_task":
            widget._on_init_task()
        elif name == "start_task":
            widget._on_start_task()
        elif name == "pause_task":
            widget._on_pause_task()
        else:
            if widget.table.rowCount() == 0:
                return _err("档案表中没有可抄读的电表")
            if getattr(widget, "_is_copy_testing", False) or getattr(widget, "_is_querying_version", False):
                return _err("已有抄读/查询任务在运行，请先停止")
            widget._on_add_task()
        return _ok(action=name, busy=_busy(widget))

    return _err(f"未实现动作：{name}")


# ── 统一分发入口（gui bridge 用）──────────────────────────────────────

_OPS = {
    "get_state": get_state,
    "get_log": get_log,
    "set_config": set_config,
    "get_copy_items": get_copy_items,
    "set_copy_items": set_copy_items,
    "add_meter": add_meter,
    "delete_meters": delete_meters,
    "select_rows": select_rows,
    "export_archive": export_archive,
    "import_archive": import_archive,
    "action": action,
}


def dispatch(widget: Any, op: str, kwargs: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """按操作名调用对应语义函数，永不抛异常。"""
    fn = _OPS.get(str(op or "").strip())
    if fn is None:
        return _err(f"未知档案操作：{op}")
    call_kwargs = dict(kwargs or {})
    if op == "action" and "action" in call_kwargs and "action_name" not in call_kwargs:
        call_kwargs["action_name"] = call_kwargs.pop("action")
    try:
        return fn(widget, **call_kwargs)
    except Exception as exc:  # noqa: BLE001
        return _err(f"{type(exc).__name__}: {exc}")
