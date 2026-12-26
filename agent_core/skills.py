# -*- coding: utf-8 -*-
"""Agent 技能（SKILL.md）扫描与读取。

默认目录（优先级从高到低）：
1. ``<repo>/agent_skills``
2. ``<repo>/.agents/skills``
3. ``app_paths.data_path("skills")``
4. ``Path.home()/".config/alma/skills"``
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Union

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _default_dirs() -> List[Path]:
    import app_paths

    dirs = [
        _REPO_ROOT / "agent_skills",
        _REPO_ROOT / ".agents" / "skills",
        Path(app_paths.data_path("skills")),
        Path.home() / ".config" / "alma" / "skills",
    ]
    out: List[Path] = []
    for d in dirs:
        try:
            rd = d.resolve()
        except OSError:
            rd = d
        if rd not in out:
            out.append(d)
    return out


def _parse_frontmatter(text: str) -> tuple[Dict[str, str], str]:
    """解析简单 ``---`` frontmatter（key: value，无 PyYAML）；返回 (meta, body)。"""
    lines = text.splitlines()
    meta: Dict[str, str] = {}
    if lines and lines[0].strip() == "---":
        end = None
        for i in range(1, len(lines)):
            if lines[i].strip() in ("---", "..."):
                end = i
                break
        if end is not None:
            for raw in lines[1:end]:
                if not raw.strip() or raw.lstrip().startswith("#"):
                    continue
                if ":" not in raw:
                    continue
                key, _, value = raw.partition(":")
                key = key.strip()
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                if key:
                    meta[key] = value
            body = "\n".join(lines[end + 1:])
            return meta, body.lstrip("\r\n")
    return meta, text


def _fallback_description(body: str) -> str:
    for line in body.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("#"):
            continue
        return s
    return ""


class SkillRegistry:
    """扫描目录下的 ``<subdir>/SKILL.md``。"""

    def __init__(self, dirs: Optional[List[Union[str, Path]]] = None):
        self._explicit_dirs = [Path(str(d)).expanduser() for d in dirs] if dirs is not None else None
        self._cache: Optional[List[Dict[str, Any]]] = None

    @property
    def dirs(self) -> List[Path]:
        return list(self._explicit_dirs) if self._explicit_dirs is not None else _default_dirs()

    def reload(self) -> None:
        self._cache = None

    def _scan(self) -> List[Dict[str, Any]]:
        if self._cache is not None:
            return self._cache
        candidates: List[Path] = []
        for base in self.dirs:
            try:
                if not base.is_dir():
                    continue
                if (base / "SKILL.md").is_file():
                    candidates.append(base)
                for child in sorted(base.iterdir(), key=lambda p: p.name.lower()):
                    try:
                        if child.is_dir() and (child / "SKILL.md").is_file():
                            candidates.append(child)
                    except OSError:
                        continue
            except OSError:
                continue
        seen = set()
        skills: List[Dict[str, Any]] = []
        for folder in candidates:
            md = folder / "SKILL.md"
            try:
                text = md.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            meta, body = _parse_frontmatter(text)
            name = (meta.get("name") or folder.name).strip() or folder.name
            if name in seen:
                continue  # 先出现的目录优先
            seen.add(name)
            desc = (meta.get("description") or "").strip() or _fallback_description(body)
            skills.append({
                "name": name,
                "description": desc,
                "path": str(md),
                "_body": body,
            })
        skills.sort(key=lambda s: s["name"].lower())
        self._cache = skills
        return skills

    def list_skills(self) -> List[Dict[str, Any]]:
        return [{"name": s["name"], "description": s["description"], "path": s["path"]}
                for s in self._scan()]

    def get(self, name: str) -> Optional[Dict[str, Any]]:
        target = str(name or "").strip()
        if not target:
            return None
        for s in self._scan():
            if s["name"] == target:
                return {"name": s["name"], "description": s["description"],
                        "path": s["path"], "body": s["_body"]}
        # 兜底：按目录名匹配（如 frontmatter name 与目录名不同）
        for s in self._scan():
            if Path(s["path"]).parent.name == target:
                return {"name": s["name"], "description": s["description"],
                        "path": s["path"], "body": s["_body"]}
        return None


__all__ = ["SkillRegistry"]
