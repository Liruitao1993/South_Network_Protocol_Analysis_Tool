# -*- coding: utf-8 -*-
"""Agent 持久记忆（JSON 列表，原子写，懒加载，容错）。"""

from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from atomic_io import atomic_write_json, read_json


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _normalize_tags(tags: Any) -> List[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        raw = tags.replace("，", ",").replace(";", ",").replace("；", ",")
        parts = []
        for chunk in raw.split(","):
            parts.extend(chunk.split())
        items = parts
    elif isinstance(tags, (list, tuple, set)):
        items = [str(t) for t in tags]
    else:
        items = [str(tags)]
    out: List[str] = []
    seen = set()
    for t in items:
        t = str(t).strip()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _bigrams(text: str) -> List[str]:
    chars = [c for c in text if not c.isspace()]
    if len(chars) < 2:
        return chars
    return [chars[i] + chars[i + 1] for i in range(len(chars) - 1)]


class MemoryStore:
    """持久记忆：``[{"id", "content", "tags": [...], "created"}]``。"""

    def __init__(self, path: Optional[Union[str, Path]] = None):
        self._path = Path(str(path)).expanduser() if path else None
        self._items: Optional[List[Dict[str, Any]]] = None

    @property
    def path(self) -> Path:
        if self._path is not None:
            return self._path
        import app_paths

        return Path(app_paths.data_path("agent_memory.json"))

    # ── 读写 ──────────────────────────────────────────────
    def _load(self) -> List[Dict[str, Any]]:
        if self._items is None:
            raw = read_json(self.path, default=None)
            items: List[Dict[str, Any]] = []
            if isinstance(raw, list):
                for it in raw:
                    if isinstance(it, dict) and it.get("content"):
                        items.append({
                            "id": str(it.get("id") or uuid.uuid4().hex[:12]),
                            "content": str(it.get("content", "")),
                            "tags": _normalize_tags(it.get("tags")),
                            "created": str(it.get("created") or _now_iso()),
                        })
            self._items = items
        return self._items

    def _save(self) -> None:
        atomic_write_json(self.path, self._load(), indent=2, ensure_ascii=False)

    def reload(self) -> None:
        self._items = None

    # ── API ───────────────────────────────────────────────
    def add(self, content: str, tags: Any = None) -> Dict[str, Any]:
        text = str(content or "").strip()
        if not text:
            raise ValueError("记忆内容不能为空")
        item = {
            "id": uuid.uuid4().hex[:12],
            "content": text,
            "tags": _normalize_tags(tags),
            "created": _now_iso(),
        }
        self._load().append(item)
        self._save()
        return dict(item)

    def search(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        q = str(query or "").strip().lower()
        items = self._load()
        if not q:
            return self.list(limit)
        tokens = [t for t in q.replace("，", " ").replace(",", " ").split() if t]
        grams = _bigrams(q)
        scored = []
        for idx, it in enumerate(items):
            content = it["content"].lower()
            tag_text = " ".join(it.get("tags", [])).lower()
            score = 0.0
            if q in content:
                score += 10
            if q and q in tag_text:
                score += 6
            for tok in tokens:
                if tok and tok in content:
                    score += 3
                if tok and tok in tag_text:
                    score += 2
            for g in grams:
                if len(g) >= 2 and g in content:
                    score += 1
            if score > 0:
                scored.append((score, idx, it))
        # 分数高优先；同分更新（插入更靠后）优先
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        lim = max(1, int(limit)) if limit else 10
        return [dict(it) for _, _, it in scored[:lim]]

    def list(self, limit: int = 50) -> List[Dict[str, Any]]:
        items = self._load()
        lim = max(1, int(limit)) if limit else len(items) or 1
        return [dict(it) for it in reversed(items[-lim:])] if lim < len(items) else [
            dict(it) for it in reversed(items)
        ]

    def delete(self, id: str) -> bool:
        items = self._load()
        target = str(id or "")
        for i, it in enumerate(items):
            if it.get("id") == target:
                items.pop(i)
                self._save()
                return True
        return False

    def clear(self) -> None:
        self._items = []
        self._save()

    def count(self) -> int:
        return len(self._load())


__all__ = ["MemoryStore"]
