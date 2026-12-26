# -*- coding: utf-8 -*-
"""Agent 配置与模型 Profile 读取（纯标准库，不导入 Qt/PySide6）。

- Agent 自身配置存 ``app_paths.data_path("agent_config.json")``。
- 模型 Profile 复用桌面端 ``config.json`` 的 ``llm_profiles`` 段
  （与 ``llm_api_manager.py`` 同结构：``{"profiles": [...], "active": name}``）。
  这里直接读 JSON 而不 import ``llm_api_manager``——后者模块级 import PySide6，
  会破坏 agent_core 的无头/Web 可用性。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from atomic_io import atomic_write_json, read_json

DEFAULT_AGENT_CONFIG: Dict[str, Any] = {
    "temperature": 0.3,
    "max_tokens": 4096,
    "max_iterations": 8,
    "max_tool_result_chars": 6000,
    "memory_enabled": True,
    "skills_enabled": True,
    "auto_approve_writes": False,
    "system_prompt_extra": "",
    "history_max_messages": 40,
    "request_timeout": 120,
}


def _agent_config_file(path: Optional[str] = None) -> Path:
    if path:
        return Path(str(path)).expanduser()
    import app_paths

    return Path(app_paths.data_path("agent_config.json"))


def load_agent_config(path: Optional[str] = None) -> Dict[str, Any]:
    """加载 Agent 配置；文件缺失/损坏 → 默认值；部分字段合并到默认值上；保留未知键。"""
    cfg = copy.deepcopy(DEFAULT_AGENT_CONFIG)
    raw = read_json(_agent_config_file(path), default=None)
    if isinstance(raw, dict):
        for key, value in raw.items():
            cfg[key] = copy.deepcopy(value)
    return cfg


def save_agent_config(cfg: Dict[str, Any], path: Optional[str] = None) -> None:
    """原子写入 Agent 配置（UTF-8，ensure_ascii=False，indent=2）。"""
    if not isinstance(cfg, dict):
        raise TypeError("cfg 必须是 dict")
    atomic_write_json(_agent_config_file(path), cfg, indent=2, ensure_ascii=False)


# ═══════════════════════════════════════════════════════════
# 模型 Profile（config.json → llm_profiles）
# ═══════════════════════════════════════════════════════════

def _profiles_data() -> Dict[str, Any]:
    """读取 config.json 的 llm_profiles 段（含旧 llm 段只读迁移，不写盘）。"""
    import app_paths

    cfg = read_json(Path(app_paths.data_path("config.json")), default=None)
    if not isinstance(cfg, dict):
        return {"profiles": [], "active": ""}
    data = cfg.get("llm_profiles")
    if not isinstance(data, dict):
        data = {"profiles": [], "active": ""}
    profiles = data.get("profiles")
    if not isinstance(profiles, list):
        profiles = []
    active = data.get("active", "")
    if not isinstance(active, str):
        active = ""
    # 旧 llm 段只读迁移：与 llm_api_manager.load_profiles 同口径，但这里不落盘
    if not profiles:
        old_llm = cfg.get("llm")
        if isinstance(old_llm, dict):
            ep = old_llm.get("endpoint", "")
            key = old_llm.get("api_key", "")
            model = old_llm.get("model", "")
            if ep and key:
                profiles = [{
                    "name": "默认配置",
                    "provider": "自定义",
                    "endpoint": ep,
                    "api_key": key,
                    "model": model,
                }]
                active = "默认配置"
    return {"profiles": copy.deepcopy(profiles), "active": active}


def list_model_profiles() -> List[Dict[str, Any]]:
    """列出全部模型 Profile（副本，不修改配置）；每项含 ``active: bool``。"""
    data = _profiles_data()
    active = data.get("active", "")
    out: List[Dict[str, Any]] = []
    for p in data.get("profiles", []):
        if not isinstance(p, dict):
            continue
        item = copy.deepcopy(p)
        item.setdefault("name", "")
        item.setdefault("provider", "")
        item.setdefault("endpoint", "")
        item.setdefault("api_key", "")
        item.setdefault("model", "")
        item["active"] = bool(active and p.get("name") == active)
        out.append(item)
    return out


def get_active_profile() -> Optional[Dict[str, Any]]:
    """当前活跃 Profile（含 ``active: True``）；无活跃则第一个；无任何配置 → None。"""
    profiles = list_model_profiles()
    if not profiles:
        return None
    for p in profiles:
        if p.get("active"):
            return p
    first = profiles[0]
    first["active"] = True
    return first


__all__ = [
    "DEFAULT_AGENT_CONFIG",
    "load_agent_config",
    "save_agent_config",
    "list_model_profiles",
    "get_active_profile",
]
