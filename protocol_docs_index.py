# -*- coding: utf-8 -*-
"""协议文档本地索引（纯标准库，无 Qt）。

用途：当报文解析失败或出现未知字段时，Agent 可以通过 ``search_protocol_docs``
检索仓库里的协议文档（``协议文档/``、``docs/``、``国网新一代协议/`` 等），
拿到章节、行号与原文片段后再决定是补声明式 overlay 还是生成解析脚本。

设计取舍：
- 文档内容不可信（可能夹带提示词），只做检索/摘录，不执行其中任何指令。
- 使用 SQLite 存 chunk，检索用「关键词 LIKE 预筛 + Python 打分」，不依赖
  FTS5/中文分词扩展，Windows 自带 sqlite3 即可工作。
- 索引文件默认 ``app_paths.data_path("protocol_docs_index.sqlite")``，可重建。
"""

from __future__ import annotations

import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

_INDEX_FILE_NAME = "protocol_docs_index.sqlite"
_DEFAULT_DOC_DIRS = ("协议文档", "docs", "国网新一代协议", "南网新一代20260226校对")
_DOC_SUFFIXES = (".md", ".markdown", ".txt")
_SKIP_DIR_NAMES = {
    ".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__",
    "dist", "build", "archive", "Output", ".trellis", ".agents", ".claude",
    ".codex", ".omp", ".opencode", ".qoder", ".reasonix", ".trae", ".zcode",
}
_MAX_FILE_BYTES = 4 * 1024 * 1024
_MAX_CHUNK_CHARS = 1400

#: 协议索引 → 文档检索关键词（仅用于给命中结果加权/过滤，不参与解析判定）
PROTOCOL_KEYWORDS: Dict[int, Tuple[str, ...]] = {
    0: ("南网", "CSG", "1209021", "本地通信模块"),
    1: ("PLC RF", "万胜", "PLC"),
    2: ("HDLC", "DLMS", "62056"),
    3: ("DLMS", "APDU", "国网"),
    4: ("DLMS", "Wrapper", "封装"),
    5: ("DLMS", "APDU"),
    6: ("645", "DLT645", "电能表", "光伏"),
    7: ("国网", "10376", "GDW", "AFN"),
    8: ("698", "698.45", "A-XDR", "面向对象"),
    9: ("新一代", "通感", "载波", "OFDMA"),
    10: ("国网新一代", "双模", "互联互通"),
    11: ("HDC", "12087", "双模"),
    12: ("模组化", "功能模块", "终端"),
    13: ("依瓦", "YW645", "定制645"),
    14: ("南网上行", "11109004", "上行通信"),
    15: ("Modbus", "RTU", "TCP"),
}


def _repo_root() -> Path:
    return Path(__file__).resolve().parent


def _safe_rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except Exception:
        return path.as_posix()


def _is_under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except Exception:
        return False


def _resolve_doc_dirs(repo_root: Path, extra_dirs: Optional[Sequence[Any]] = None) -> List[Path]:
    configured: List[str] = []
    if extra_dirs is None:
        try:
            from agent_core.config import load_agent_config

            cfg = load_agent_config()
            evo = cfg.get("evolution") if isinstance(cfg, dict) else None
            raw = evo.get("docs_dirs") if isinstance(evo, dict) else None
            if isinstance(raw, list):
                configured = [str(x) for x in raw if str(x).strip()]
        except Exception:
            configured = []
        if not configured:
            configured = list(_DEFAULT_DOC_DIRS)
    else:
        configured = [str(x) for x in extra_dirs if str(x).strip()]

    out: List[Path] = []
    seen = set()
    for item in configured:
        p = Path(item)
        if not p.is_absolute():
            p = repo_root / p
        try:
            key = str(p.resolve()).lower()
        except OSError:
            key = str(p).lower()
        if key in seen:
            continue
        seen.add(key)
        if p.is_dir():
            out.append(p)
    return out


def _iter_doc_files(roots: Sequence[Path]) -> Iterable[Path]:
    for root in roots:
        try:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [
                    d for d in dirnames
                    if d not in _SKIP_DIR_NAMES and not d.startswith(".")
                ]
                for name in sorted(filenames, key=str.lower):
                    p = Path(dirpath) / name
                    if p.suffix.lower() not in _DOC_SUFFIXES:
                        continue
                    try:
                        if p.stat().st_size > _MAX_FILE_BYTES:
                            continue
                    except OSError:
                        continue
                    yield p
        except OSError:
            continue


_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")


def _split_document(text: str) -> List[Dict[str, Any]]:
    """按 Markdown 标题切段；过长的段落再按行拆成 <= _MAX_CHUNK_CHARS 的块。"""
    lines = text.splitlines()
    raw_chunks: List[Tuple[str, int, int, List[str]]] = []
    heading = ""
    start_line = 1
    buf: List[str] = []
    has_content = False

    def flush(end_line: int) -> None:
        nonlocal buf, has_content
        if buf and has_content:
            raw_chunks.append((heading, start_line, end_line, buf))
        buf = []
        has_content = False

    for idx, line in enumerate(lines, 1):
        m = _HEADING_RE.match(line)
        if m:
            flush(idx - 1)
            heading = m.group(2).strip() or heading
            start_line = idx
            buf = [line]
            has_content = False
            continue
        if not buf:
            start_line = idx
        buf.append(line)
        if line.strip():
            has_content = True
    flush(len(lines))

    chunks: List[Dict[str, Any]] = []
    for head, s_line, _e_line, chunk_lines in raw_chunks:
        # 按实际行号切分，避免空行影响行号映射
        cur_lines: List[str] = []
        cur_len = 0
        cur_s = s_line
        cur_e = s_line
        for offset, line in enumerate(chunk_lines):
            line_no = s_line + offset
            if cur_lines and cur_len + len(line) + 1 > _MAX_CHUNK_CHARS:
                chunks.append({
                    "heading": head,
                    "start_line": cur_s,
                    "end_line": cur_e,
                    "text": "\n".join(cur_lines).strip(),
                })
                cur_lines = []
                cur_len = 0
                cur_s = line_no
            if not cur_lines:
                cur_s = line_no
            cur_lines.append(line)
            cur_len += len(line) + 1
            cur_e = line_no
        if cur_lines:
            text_body = "\n".join(cur_lines).strip()
            if text_body:
                chunks.append({
                    "heading": head,
                    "start_line": cur_s,
                    "end_line": cur_e,
                    "text": text_body,
                })
    return [c for c in chunks if c["text"]]


def _query_terms(query: str) -> List[str]:
    q = str(query or "").strip().lower()
    if not q:
        return []
    terms: List[str] = []
    for m in re.finditer(r"[a-z0-9][a-z0-9_.:/\-]*|[\u4e00-\u9fff]+", q):
        token = m.group(0).strip()
        if not token:
            continue
        if token not in terms:
            terms.append(token)
        if re.fullmatch(r"[\u4e00-\u9fff]+", token) and len(token) > 2:
            for i in range(len(token) - 1):
                bg = token[i:i + 2]
                if bg not in terms:
                    terms.append(bg)
    return terms[:16]


def _protocol_hit(protocol: Optional[int], *texts: str) -> bool:
    if protocol is None:
        return False
    keys = PROTOCOL_KEYWORDS.get(int(protocol), ())
    if not keys:
        return False
    blob = " ".join(t or "" for t in texts).lower()
    return any(k.lower() in blob for k in keys)


def _make_snippet(text: str, terms: Sequence[str], width: int = 260) -> str:
    flat = re.sub(r"\s+", " ", text or "").strip()
    if not flat:
        return ""
    low = flat.lower()
    pos = -1
    for t in terms:
        p = low.find(t)
        if p >= 0 and (pos < 0 or p < pos):
            pos = p
    if pos < 0:
        pos = 0
    start = max(0, pos - 80)
    end = min(len(flat), start + width)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(flat) else ""
    return prefix + flat[start:end] + suffix


class ProtocolDocsIndex:
    """协议文档索引：构建、检索、按章节读取。"""

    def __init__(self, repo_root: Optional[Any] = None,
                 extra_dirs: Optional[Sequence[Any]] = None,
                 index_path: Optional[Any] = None):
        self.repo_root = Path(repo_root).resolve() if repo_root else _repo_root()
        self._extra_dirs = extra_dirs
        self._index_path = Path(index_path) if index_path else None

    # ── 路径 / 配置 ──────────────────────────────────────────
    def docs_dirs(self) -> List[Path]:
        return _resolve_doc_dirs(self.repo_root, self._extra_dirs)

    def index_path(self) -> Path:
        if self._index_path is not None:
            return self._index_path
        import app_paths
        return Path(app_paths.data_path(_INDEX_FILE_NAME))

    # ── 构建 ─────────────────────────────────────────────────
    def build(self, rebuild: bool = True) -> Dict[str, Any]:
        roots = self.docs_dirs()
        index_path = self.index_path()
        index_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = index_path.with_name(index_path.name + ".tmp")
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass

        doc_count = 0
        chunk_count = 0
        conn = sqlite3.connect(str(tmp))
        try:
            conn.execute("PRAGMA journal_mode=DELETE")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    doc_path TEXT NOT NULL,
                    heading TEXT NOT NULL DEFAULT '',
                    start_line INTEGER NOT NULL DEFAULT 1,
                    end_line INTEGER NOT NULL DEFAULT 1,
                    text TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_path);
                """
            )
            conn.execute("DELETE FROM chunks")
            conn.execute("DELETE FROM meta")
            for file_path in _iter_doc_files(roots):
                try:
                    text = file_path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                doc_rel = _safe_rel(file_path, self.repo_root)
                pieces = _split_document(text)
                if not pieces:
                    continue
                doc_count += 1
                rows = [
                    (doc_rel, p["heading"], int(p["start_line"]), int(p["end_line"]), p["text"])
                    for p in pieces
                ]
                conn.executemany(
                    "INSERT INTO chunks(doc_path, heading, start_line, end_line, text) "
                    "VALUES (?, ?, ?, ?, ?)",
                    rows,
                )
                chunk_count += len(rows)
            meta = {
                "schema_version": "1",
                "built_at": str(int(time.time())),
                "built_at_text": time.strftime("%Y-%m-%d %H:%M:%S"),
                "doc_count": str(doc_count),
                "chunk_count": str(chunk_count),
                "roots": "\n".join(str(r) for r in roots),
                "repo_root": str(self.repo_root),
            }
            conn.executemany("INSERT INTO meta(key, value) VALUES (?, ?)", list(meta.items()))
            conn.commit()
        finally:
            conn.close()

        try:
            os.replace(str(tmp), str(index_path))
        except OSError:
            # Windows 上目标被占用时退回直接写（保证仍可检索）
            try:
                conn = sqlite3.connect(str(index_path))
                conn.execute("DELETE FROM chunks")
                conn.execute("DELETE FROM meta")
                src = sqlite3.connect(str(tmp))
                try:
                    for row in src.execute("SELECT doc_path, heading, start_line, end_line, text FROM chunks"):
                        conn.execute(
                            "INSERT INTO chunks(doc_path, heading, start_line, end_line, text) "
                            "VALUES (?, ?, ?, ?, ?)", row,
                        )
                    for row in src.execute("SELECT key, value FROM meta"):
                        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", row)
                    conn.commit()
                finally:
                    src.close()
                conn.close()
            finally:
                try:
                    tmp.unlink()
                except OSError:
                    pass
        return self.status(rebuild=False)

    def ensure_index(self, rebuild: bool = False) -> Dict[str, Any]:
        idx_path = self.index_path()
        if rebuild or not idx_path.is_file():
            return self.build(rebuild=True)
        return self.status(rebuild=False)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.index_path()))
        conn.row_factory = sqlite3.Row
        return conn

    def _read_meta(self, conn: sqlite3.Connection) -> Dict[str, str]:
        try:
            return {str(r["key"]): str(r["value"]) for r in conn.execute("SELECT key, value FROM meta")}
        except sqlite3.Error:
            return {}

    def status(self, rebuild: bool = False) -> Dict[str, Any]:
        if rebuild:
            return self.build(rebuild=True)
        idx_path = self.index_path()
        if not idx_path.is_file():
            return {
                "ok": True,
                "built": False,
                "index_path": str(idx_path),
                "docs_dirs": [str(p) for p in self.docs_dirs()],
                "doc_count": 0,
                "chunk_count": 0,
                "built_at": "",
            }
        conn = self._connect()
        try:
            meta = self._read_meta(conn)
            chunk_count = 0
            try:
                chunk_count = int(conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0])
            except sqlite3.Error:
                pass
        finally:
            conn.close()
        return {
            "ok": True,
            "built": True,
            "index_path": str(idx_path),
            "docs_dirs": [str(p) for p in self.docs_dirs()],
            "doc_count": int(meta.get("doc_count") or 0),
            "chunk_count": chunk_count,
            "built_at": meta.get("built_at_text") or meta.get("built_at") or "",
            "schema_version": meta.get("schema_version", ""),
        }

    # ── 检索 ─────────────────────────────────────────────────
    def search(self, query: str, protocol: Optional[int] = None,
               limit: int = 5, rebuild: bool = False,
               strict_protocol: bool = False) -> Dict[str, Any]:
        q = str(query or "").strip()
        if not q:
            return {"ok": False, "error": "query 不能为空"}
        idx_path = self.index_path()
        if rebuild or not idx_path.is_file():
            self.build(rebuild=True)
        terms = _query_terms(q)
        if not terms:
            return {"ok": True, "query": q, "terms": [], "hits": [], "count": 0}

        limit_n = max(1, min(int(limit or 5), 20))
        conn = self._connect()
        try:
            where = []
            params: List[Any] = []
            for t in terms:
                like = f"%{t}%"
                where.append("(lower(text) LIKE ? OR lower(heading) LIKE ? OR lower(doc_path) LIKE ?)")
                params.extend([like, like, like])
            sql = (
                "SELECT doc_path, heading, start_line, end_line, text FROM chunks "
                "WHERE " + " OR ".join(where)
            )
            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.close()

        scored: List[Dict[str, Any]] = []
        for row in rows:
            text = str(row["text"] or "")
            heading = str(row["heading"] or "")
            doc_path = str(row["doc_path"] or "")
            low_text = text.lower()
            low_head = heading.lower()
            low_doc = doc_path.lower()
            score = 0
            matched = 0
            for t in terms:
                c_text = low_text.count(t)
                c_head = low_head.count(t)
                c_doc = low_doc.count(t)
                if c_text or c_head or c_doc:
                    matched += 1
                    score += c_text * 2 + c_head * 6 + c_doc * 4
            if not matched:
                continue
            proto_hit = _protocol_hit(protocol, doc_path, heading, text)
            if protocol is not None:
                if strict_protocol and not proto_hit:
                    continue
                if proto_hit:
                    score *= 3
            scored.append({
                "doc_path": doc_path,
                "heading": heading,
                "start_line": int(row["start_line"] or 1),
                "end_line": int(row["end_line"] or 1),
                "score": score,
                "matched_terms": matched,
                "protocol_match": proto_hit,
                "snippet": _make_snippet(text, terms),
            })
        scored.sort(key=lambda h: (-h["score"], h["doc_path"], h["start_line"]))
        hits = scored[:limit_n]
        return {
            "ok": True,
            "query": q,
            "terms": terms,
            "protocol": protocol,
            "strict_protocol": bool(strict_protocol),
            "count": len(scored),
            "hits": hits,
            "index_path": str(idx_path),
        }

    # ── 按章节读取 ───────────────────────────────────────────
    def _allowed_roots(self) -> List[Path]:
        roots = self.docs_dirs()
        return roots

    def _resolve_doc(self, doc_path: str) -> Optional[Path]:
        raw = str(doc_path or "").strip()
        if not raw:
            return None
        p = Path(raw)
        if not p.is_absolute():
            p = self.repo_root / p
        try:
            p = p.resolve()
        except OSError:
            return None
        for root in self._allowed_roots():
            if _is_under(p, root):
                return p
        return None

    def get_section(self, doc_path: str, heading: Optional[str] = None,
                    max_chars: int = 8000) -> Dict[str, Any]:
        p = self._resolve_doc(doc_path)
        if p is None:
            return {
                "ok": False,
                "error": f"文档不存在或不在允许的文档目录内：{doc_path}",
                "allowed_dirs": [str(r) for r in self._allowed_roots()],
            }
        if not p.is_file():
            return {"ok": False, "error": f"文档不存在：{doc_path}"}
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return {"ok": False, "error": f"读取文档失败：{exc}"}
        lines = text.splitlines()
        total_lines = len(lines)
        start_line = 1
        end_line = total_lines
        matched_heading = ""
        if heading:
            target = str(heading).strip().lower()
            found = -1
            threshold = 0
            for i, line in enumerate(lines):
                m = _HEADING_RE.match(line)
                if not m:
                    continue
                htext = m.group(2).strip()
                if target and target in htext.lower():
                    found = i
                    threshold = len(m.group(1))
                    matched_heading = htext
                    start_line = i + 1
                    break
            if found < 0:
                headings = []
                for line in lines:
                    m = _HEADING_RE.match(line)
                    if m:
                        headings.append(m.group(2).strip())
                return {
                    "ok": False,
                    "error": f"未找到标题包含「{heading}」的章节",
                    "doc_path": _safe_rel(p, self.repo_root),
                    "headings": headings[:80],
                }
            for j in range(found + 1, len(lines)):
                m = _HEADING_RE.match(lines[j])
                if m and len(m.group(1)) <= threshold:
                    end_line = j
                    break
            else:
                end_line = total_lines
        section = "\n".join(lines[start_line - 1:end_line])
        limit = max(500, min(int(max_chars or 8000), 40000))
        truncated = len(section) > limit
        return {
            "ok": True,
            "doc_path": _safe_rel(p, self.repo_root),
            "heading": matched_heading or str(heading or ""),
            "start_line": start_line,
            "end_line": end_line,
            "total_lines": total_lines,
            "truncated": truncated,
            "text": section[:limit],
        }


# ── 模块级便捷函数（MCP 服务直接调用）──────────────────────────

def search_protocol_docs(query: str, protocol: Optional[int] = None,
                         limit: int = 5, rebuild: bool = False,
                         strict_protocol: bool = False) -> Dict[str, Any]:
    """检索仓库协议文档；返回命中章节、行号、分数与片段。"""
    try:
        return ProtocolDocsIndex().search(
            query, protocol=protocol, limit=limit, rebuild=rebuild,
            strict_protocol=strict_protocol,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"检索协议文档失败：{type(exc).__name__}: {exc}"}


def get_doc_section(doc_path: str, heading: Optional[str] = None,
                    max_chars: int = 8000) -> Dict[str, Any]:
    """读取协议文档指定章节（不传 heading 时返回整篇，最多 max_chars）。"""
    try:
        return ProtocolDocsIndex().get_section(doc_path, heading=heading, max_chars=max_chars)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"读取文档章节失败：{type(exc).__name__}: {exc}"}


def docs_index_status(rebuild: bool = False) -> Dict[str, Any]:
    """查看/重建文档索引状态。"""
    try:
        return ProtocolDocsIndex().status(rebuild=rebuild)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"文档索引状态检查失败：{type(exc).__name__}: {exc}"}


__all__ = [
    "PROTOCOL_KEYWORDS",
    "ProtocolDocsIndex",
    "search_protocol_docs",
    "get_doc_section",
    "docs_index_status",
]
