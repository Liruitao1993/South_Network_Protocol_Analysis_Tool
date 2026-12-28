# -*- coding: utf-8 -*-
"""内置 Agent 系统提示词文件（agent.md）与经验库管理（纯标准库，无 Qt/fastmcp）。

设计目标：
- 工具启动 / Agent 启动时自动加载 ``agent.md``；文件不存在时自动创建默认模板。
- 每次对话结束后可由 Agent 自动归纳经验，追加或更新到 ``agent.md``（摘要、标签、触发词、详情）。
- 分层存储：常规经验直接内联在 ``agent.md``；当 ``agent.md`` 超过体积阈值（``max_chars``）
  或单条详情超出 ``detail_inline_chars`` 时，详情自动移入独立经验库目录 ``experience/``
  （``index.json`` + ``<id>.md``），``agent.md`` 仅保留摘要、标签与触发词。
- 问答时按 ``agent.md`` 中的摘要/触发词匹配用户问题，自动触发检索经验库详情，
  也可由 Agent 调用 ``experience_search`` / ``experience_get`` 主动检索。

默认路径（``app_paths.data_path`` 下）：
- 经验文件：``agent/agent.md``（放在独立子目录，避免在 Windows 上与被 git 跟踪的仓库根
  ``AGENTS.md`` 大小写冲突）
- 经验库目录：``agent/experience/``
"""

from __future__ import annotations

import copy
import json
import re
import uuid
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union

from atomic_io import atomic_write_json, atomic_write_text, read_json

AGENT_MD_FILENAME = "agent.md"
AGENT_MD_DIRNAME = "agent"
EXPERIENCE_DIRNAME = "experience"
DEFAULT_MAX_CHARS = 6000
DEFAULT_DETAIL_INLINE_CHARS = 800
DEFAULT_PROMPT_DETAIL_MAX_CHARS = 1800
MAX_SUMMARY_CHARS = 300
MAX_DETAIL_CHARS = 12000

EXPERIENCE_START_MARKER = "<!-- AGENT_MD_EXPERIENCES_START -->"
EXPERIENCE_END_MARKER = "<!-- AGENT_MD_EXPERIENCES_END -->"

EXPERIENCE_SUMMARY_MARKER = "EXPERIENCE_SUMMARIZER"

DEFAULT_AGENT_MD_CONTENT = """# 「南网解析工具」内置 AI 助手系统提示词与经验记录（agent.md）

> 本文件在工具 / Agent 启动时自动加载到系统提示词中；不存在时自动创建，每次对话结束后自动总结经验并更新，避免同类问题重复发生。
> 当本文件过大时，详细内容会自动移入同目录经验库 `experience/`，本文件仅保留摘要、标签与触发词；遇到匹配问题时按摘要触发检索经验库详情（`experience_search` / `experience_get`）。

## 核心工作规范
1. 需要解析、组帧、校验、查字典、读写测试方案或串口操作时，必须调用工具获取真实结果，不得编造字段、偏移或校验值。
2. 展示解析结果必须完整呈现工具返回的全部逐字段 rows（Markdown 表格），不得自行裁剪为「关键字段」；长帧按 `parse_ref` 分页读完直到 `has_more=false`。
3. 区分协议差异（例如国网 CCO 详细版本使用协议 7 的 `240:62`，南网 `E800F032` 不要发到国网设备）；协议不确定时先用 `detect_protocol` / `list_protocols`。
4. 串口操作先确认端口与状态再打开，发送时显式传 `protocol`，完成后关闭；写操作按权限模式执行并说明影响。
5. 回答使用中文、结论先行，字段/结果用 Markdown 表格呈现，不直接倾倒大段原始 JSON。
6. 解析失败或字段不认识时，按 `diagnose_frame` → `search_protocol_docs` → `propose_overlay` / `propose_parser_plugin` → 验证 → 提升 的流程处理，不跳过验证。

<!-- AGENT_MD_EXPERIENCES_START -->
## 经验摘要与规则

_暂无经验记录。每次对话结束后会自动总结并更新；若需要详情，可调用 `experience_search` / `experience_get` 检索经验库。_

<!-- AGENT_MD_EXPERIENCES_END -->
"""


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _one_line(text: Any) -> str:
    return " ".join(str(text or "").strip().split())


def _normalize_list(value: Any, *, strip_hash: bool = False) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = value.replace("，", ",").replace("；", ",").replace(";", ",").replace("、", ",")
        parts: List[str] = []
        for chunk in raw.split(","):
            parts.extend(chunk.split())
        items = parts
    elif isinstance(value, (list, tuple, set)):
        items = [str(v) for v in value]
    else:
        items = [str(value)]
    out: List[str] = []
    seen = set()
    for item in items:
        text = _one_line(item)
        if strip_hash:
            text = text.lstrip("#")
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


_normalize_tags = _normalize_list


def _bigrams(text: str) -> List[str]:
    chars = [c for c in text.lower() if not c.isspace() and c.isalnum()]
    if len(chars) < 2:
        return chars
    return [chars[i] + chars[i + 1] for i in range(len(chars) - 1)]


def _norm_for_compare(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", str(text or "").lower(), flags=re.UNICODE)


def _similar_summary(a: str, b: str) -> bool:
    na, nb = _norm_for_compare(a), _norm_for_compare(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    shorter, longer = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(shorter) >= 10 and shorter in longer and len(shorter) / max(1, len(longer)) >= 0.78:
        return True
    # 数字/编号不同（如协议0 vs 协议1、240:62 vs 241:62）视为不同经验
    nums_a = re.findall(r"\d+", na)
    nums_b = re.findall(r"\d+", nb)
    if nums_a and nums_b and nums_a != nums_b:
        return False
    return SequenceMatcher(None, na, nb).ratio() >= 0.92


def _derive_triggers(summary: str, tags: List[str]) -> List[str]:
    """从标签与摘要提取触发关键词（用于摘要触发经验库检索）。"""
    out: List[str] = list(tags)
    for token in re.findall(r"[A-Za-z0-9_:#\-]{2,}", str(summary or "")):
        token = token.strip(":#-")
        if len(token) >= 2 and token not in out:
            out.append(token)
    return out


def _decode_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _read_text_safe(path: Path) -> str:
    try:
        return _decode_bytes(path.read_bytes())
    except OSError:
        return ""


def default_agent_md_path() -> Path:
    """默认 agent.md 路径：``<data_dir>/agent/agent.md``。"""
    import app_paths

    return Path(app_paths.data_path(AGENT_MD_DIRNAME)) / AGENT_MD_FILENAME


def _normalize_entry(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    summary = _one_line(raw.get("summary"))
    if not summary:
        return None
    eid = _one_line(raw.get("id")) or f"exp_{uuid.uuid4().hex[:8]}"
    tags = _normalize_tags(raw.get("tags"))
    triggers = _normalize_tags(raw.get("triggers")) or _derive_triggers(summary, tags)
    detail = str(raw.get("detail") or "").strip()[:MAX_DETAIL_CHARS]
    external = bool(raw.get("external"))
    detail_file = _one_line(raw.get("detail_file"))
    if detail_file:
        detail_file = Path(detail_file.replace("\\", "/")).name
        if detail_file in (".", "..") or "/" in detail_file:
            detail_file = ""
    if external and not detail_file:
        detail_file = f"{eid}.md"
    if external:
        detail = ""
    created = _one_line(raw.get("created")) or _now_iso()
    updated = _one_line(raw.get("updated")) or created
    return {
        "id": eid,
        "summary": summary[:MAX_SUMMARY_CHARS],
        "tags": tags,
        "triggers": triggers,
        "detail": detail,
        "external": external,
        "detail_file": detail_file,
        "created": created,
        "updated": updated,
    }


def _parse_entries_from_agent_md(text: str) -> List[Dict[str, Any]]:
    """从 agent.md 的受管区块恢复内联/外链经验条目（索引缺失时的兜底）。"""
    if EXPERIENCE_START_MARKER in text and EXPERIENCE_END_MARKER in text:
        start = text.find(EXPERIENCE_START_MARKER) + len(EXPERIENCE_START_MARKER)
        end = text.find(EXPERIENCE_END_MARKER, start)
        if end > start:
            text = text[start:end]
    entries: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        m = re.match(r"^[-*]\s+\*\*\[(exp_[A-Za-z0-9_]+)\]\*\*\s+(.*)$", line.strip())
        if m:
            if cur is not None:
                entries.append(cur)
            cur = {
                "id": m.group(1).strip(),
                "summary": _one_line(m.group(2)),
                "tags": [],
                "triggers": [],
                "detail": "",
                "external": False,
                "detail_file": "",
                "created": _now_iso(),
                "updated": _now_iso(),
            }
            continue
        if cur is None:
            continue
        sub = re.match(r"^\s+[-*]\s*(标签|触发词|详情)\s*[:：]\s*(.*)$", line)
        if not sub:
            continue
        key, val = sub.group(1), sub.group(2).strip()
        if key == "标签":
            cur["tags"] = _normalize_list(val.replace("、", ","), strip_hash=True)
        elif key == "触发词":
            cur["triggers"] = _normalize_list(val.replace("、", ","))
        elif key == "详情":
            if val.startswith("已存入经验库") or val.startswith("已移入经验库"):
                cur["external"] = True
                dm = re.search(r"experience/([A-Za-z0-9_.\-]+)", val)
                cur["detail_file"] = dm.group(1) if dm else f"{cur['id']}.md"
                cur["detail"] = ""
            else:
                cur["detail"] = "" if val in ("", "（无）") else val
    if cur is not None:
        entries.append(cur)
    normalized: List[Dict[str, Any]] = []
    for item in entries:
        norm = _normalize_entry(item)
        if norm is not None:
            normalized.append(norm)
    return normalized


def _parse_json_payload(text: str) -> Any:
    raw = str(text or "").strip()
    if not raw:
        return None
    # 去除 ```json 围栏
    fence = re.search(r"```(?:json)?\s*(.*?)```", raw, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        raw = fence.group(1).strip()
    try:
        return json.loads(raw)
    except Exception:
        pass
    # 尝试截取首个 JSON 数组或对象
    for open_ch, close_ch in (("[", "]"), ("{", "}")):
        start = raw.find(open_ch)
        end = raw.rfind(close_ch)
        if start >= 0 and end > start:
            try:
                return json.loads(raw[start:end + 1])
            except Exception:
                continue
    return None


def parse_experience_json(text: str) -> List[Dict[str, Any]]:
    """解析经验总结 LLM 的 JSON 输出，返回规范化的条目列表。"""
    data = _parse_json_payload(text)
    if data is None:
        return []
    if isinstance(data, dict):
        for key in ("experiences", "items", "entries", "lessons"):
            val = data.get(key)
            if isinstance(val, list):
                data = val
                break
        else:
            if data.get("summary"):
                data = [data]
            else:
                return []
    if not isinstance(data, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in data:
        if isinstance(item, str):
            summary = _one_line(item)
            if summary:
                out.append({"summary": summary[:MAX_SUMMARY_CHARS], "detail": "",
                            "tags": [], "triggers": []})
            continue
        if not isinstance(item, dict):
            continue
        summary = _one_line(item.get("summary") or item.get("title") or item.get("rule"))
        if not summary:
            continue
        detail = str(item.get("detail") or item.get("content") or item.get("body") or "").strip()
        tags = _normalize_tags(item.get("tags"))
        triggers = _normalize_tags(item.get("triggers") or item.get("keywords"))
        out.append({
            "summary": summary[:MAX_SUMMARY_CHARS],
            "detail": detail[:MAX_DETAIL_CHARS],
            "tags": tags,
            "triggers": triggers,
        })
    return out


EXPERIENCE_SUMMARY_SYSTEM_PROMPT = (
    f"你是「南网解析工具」内置 AI 助手的经验总结器（{EXPERIENCE_SUMMARY_MARKER}）。\n"
    "你的任务是阅读刚刚结束的一轮对话，提取能够指导未来同类任务的长期经验/规则，避免重复犯错或重复试错。\n"
    "请严格只输出 JSON 数组，不要输出任何额外解释。\n\n"
    "规则：\n"
    "1. 只记录可复用的经验：协议命令/字段/解析规则、组帧与校验规则、串口参数与流程、"
    "用户明确的格式偏好或纠正、工具报错及解决方式。\n"
    "2. 不要记录一次性闲聊、临时原始报文大段数据、隐私信息、密钥/密码、API Key。\n"
    "3. 不要重复「已有经验摘要」中已经覆盖的内容；如确有补充，合并成更完整的表述。\n"
    "4. 每条对象字段：\n"
    "   - summary: 一句话摘要（<=80字，必须清楚指出规则/结论）\n"
    "   - detail: 详细说明/适用条件/反例/操作步骤（可选，越具体越好）\n"
    "   - tags: 字符串数组，简短分类标签（如 [\"国网\", \"CCO\", \"版本\"]）\n"
    "   - triggers: 字符串数组，便于今后在用户问题中匹配的触发关键词（如 [\"CCO 详细版本\", \"240:62\"]）\n"
    "5. 如果没有值得记录的新经验，输出 []。\n"
    "6. 示例：[{\"summary\":\"国网 CCO 详细版本用 240:62\","
    "\"detail\":\"读取国网 CCO 详细版本应使用协议7扩展命令 240:62（AFN=F0H F62），不要用南网 E800F032。\","
    "\"tags\":[\"国网\",\"CCO\",\"版本\"],\"triggers\":[\"CCO 详细版本\",\"240:62\"]}]"
)


def build_experience_summary_messages(
    user_message: str,
    assistant_reply: str,
    tool_records: Optional[List[Dict[str, Any]]] = None,
    existing_summaries: Optional[List[str]] = None,
) -> List[Dict[str, str]]:
    """构造经验总结 LLM 的 messages。"""
    existing_text = "\n".join(f"- {s}" for s in (existing_summaries or [])[:30]) or "（无）"
    tool_lines: List[str] = []
    for rec in list(tool_records or [])[:20]:
        if not isinstance(rec, dict):
            continue
        name = str(rec.get("name") or "")
        ok = "成功" if rec.get("ok") else "失败"
        args = rec.get("arguments")
        try:
            args_text = json.dumps(args, ensure_ascii=False, default=str)
        except Exception:
            args_text = str(args)
        error = str(rec.get("error") or rec.get("summary") or "").strip()
        line = f"- {name} [{ok}] 参数: {args_text[:220]}"
        if error:
            line += f"；结果: {error[:260]}"
        tool_lines.append(line)
    tools_text = "\n".join(tool_lines) or "（本轮无工具调用）"
    user_text = str(user_message or "")[:2000]
    reply_text = str(assistant_reply or "")[:2400]
    content = (
        "【已有经验摘要】\n"
        f"{existing_text}\n\n"
        "【本轮用户请求】\n"
        f"{user_text}\n\n"
        "【本轮工具调用】\n"
        f"{tools_text}\n\n"
        "【助手最终回答】\n"
        f"{reply_text}\n\n"
        "请输出需要新增或更新的经验 JSON 数组（没有则输出 []）："
    )
    return [
        {"role": "system", "content": EXPERIENCE_SUMMARY_SYSTEM_PROMPT},
        {"role": "user", "content": content},
    ]


class AgentMdStore:
    """``agent.md`` 系统提示词与分层经验库存储。"""

    def __init__(
        self,
        path: Optional[Union[str, Path]] = None,
        experience_dir: Optional[Union[str, Path]] = None,
        *,
        max_chars: int = DEFAULT_MAX_CHARS,
        detail_inline_chars: int = DEFAULT_DETAIL_INLINE_CHARS,
        prompt_detail_max_chars: int = DEFAULT_PROMPT_DETAIL_MAX_CHARS,
    ):
        self._path = Path(str(path)).expanduser() if path else None
        self._experience_dir = Path(str(experience_dir)).expanduser() if experience_dir else None
        try:
            self.max_chars = max(600, int(max_chars))
        except (TypeError, ValueError):
            self.max_chars = DEFAULT_MAX_CHARS
        try:
            self.detail_inline_chars = max(20, int(detail_inline_chars))
        except (TypeError, ValueError):
            self.detail_inline_chars = DEFAULT_DETAIL_INLINE_CHARS
        try:
            self.prompt_detail_max_chars = max(200, int(prompt_detail_max_chars))
        except (TypeError, ValueError):
            self.prompt_detail_max_chars = DEFAULT_PROMPT_DETAIL_MAX_CHARS
        self.last_compaction: Dict[str, Any] = {}

    @classmethod
    def from_config(cls, config: Optional[Dict[str, Any]] = None) -> "AgentMdStore":
        cfg = config if isinstance(config, dict) else {}
        section = cfg.get("agent_md")
        if not isinstance(section, dict):
            section = {}
        custom_path = str(section.get("path") or "").strip()
        return cls(
            path=custom_path or None,
            max_chars=int(section.get("max_chars", DEFAULT_MAX_CHARS) or DEFAULT_MAX_CHARS),
            detail_inline_chars=int(
                section.get("detail_inline_chars", DEFAULT_DETAIL_INLINE_CHARS)
                or DEFAULT_DETAIL_INLINE_CHARS
            ),
        )

    @property
    def path(self) -> Path:
        return self._path if self._path is not None else default_agent_md_path()

    @property
    def experience_dir(self) -> Path:
        if self._experience_dir is not None:
            return self._experience_dir
        return self.path.parent / EXPERIENCE_DIRNAME

    @property
    def index_path(self) -> Path:
        return self.experience_dir / "index.json"

    # ── 文件读写 ────────────────────────────────────────────
    def exists(self) -> bool:
        try:
            return self.path.is_file()
        except OSError:
            return False

    def ensure(self) -> str:
        """确保 agent.md 存在（缺失/空文件则自动创建）；过大则自动分层压缩。返回当前文本。"""
        if not self.path.exists():
            atomic_write_text(self.path, DEFAULT_AGENT_MD_CONTENT)
            return DEFAULT_AGENT_MD_CONTENT
        text = _read_text_safe(self.path)
        if not text.strip():
            atomic_write_text(self.path, DEFAULT_AGENT_MD_CONTENT)
            return DEFAULT_AGENT_MD_CONTENT
        if self._needs_compact(text):
            try:
                self.compact()
            except Exception:
                pass
            text = _read_text_safe(self.path) or text
        return text

    def read(self) -> str:
        """读取 agent.md 内容（不存在则自动创建）。"""
        try:
            return self.ensure()
        except Exception:
            return _read_text_safe(self.path)

    def write(self, content: str) -> None:
        """整份覆盖写入 agent.md（原子写）。"""
        atomic_write_text(self.path, str(content or ""))
        if self._needs_compact(str(content or "")):
            try:
                self.compact()
            except Exception:
                pass

    def _needs_compact(self, text: str) -> bool:
        if len(text) > self.max_chars:
            return True
        entries = self._load_index()
        return any((not e.get("external")) and len(str(e.get("detail") or "")) > self.detail_inline_chars
                   for e in entries)

    # ── 经验索引与详情文件 ──────────────────────────────────
    def _load_index(self) -> List[Dict[str, Any]]:
        raw = read_json(self.index_path, default=None)
        entries: List[Dict[str, Any]] = []
        if isinstance(raw, dict) and isinstance(raw.get("items"), list):
            for item in raw["items"]:
                norm = _normalize_entry(item)
                if norm is not None:
                    entries.append(norm)
            return entries
        if isinstance(raw, list):
            for item in raw:
                norm = _normalize_entry(item)
                if norm is not None:
                    entries.append(norm)
            return entries
        # 索引缺失/损坏：尝试从 agent.md 恢复
        text = _read_text_safe(self.path)
        if text:
            return _parse_entries_from_agent_md(text)
        return []

    def _save_index(self, entries: List[Dict[str, Any]]) -> None:
        atomic_write_json(
            self.index_path,
            {"version": 1, "items": [self._export_index_entry(e) for e in entries]},
            indent=2,
            ensure_ascii=False,
        )

    @staticmethod
    def _export_index_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
        item = {
            "id": entry.get("id", ""),
            "summary": entry.get("summary", ""),
            "tags": list(entry.get("tags") or []),
            "triggers": list(entry.get("triggers") or []),
            "external": bool(entry.get("external")),
            "detail_file": entry.get("detail_file", ""),
            "created": entry.get("created", ""),
            "updated": entry.get("updated", ""),
        }
        if not item["external"]:
            item["detail"] = str(entry.get("detail") or "")
        return item

    def _new_id(self, entries: List[Dict[str, Any]]) -> str:
        used = {str(e.get("id") or "") for e in entries}
        for _ in range(20):
            candidate = f"exp_{uuid.uuid4().hex[:8]}"
            if candidate not in used:
                return candidate
        return f"exp_{uuid.uuid4().hex[:12]}"

    def _detail_path(self, entry: Dict[str, Any]) -> Path:
        filename = _one_line(entry.get("detail_file")) or f"{entry.get('id', 'exp')}.md"
        filename = Path(filename.replace("\\", "/")).name or f"{entry.get('id', 'exp')}.md"
        return self.experience_dir / filename

    def _write_detail_file(self, entry: Dict[str, Any]) -> str:
        detail_file = _one_line(entry.get("detail_file")) or f"{entry.get('id', 'exp')}.md"
        entry["detail_file"] = detail_file
        target = self.experience_dir / detail_file
        tags = "、".join(entry.get("tags") or [])
        triggers = "、".join(entry.get("triggers") or [])
        body = (
            f"# {entry.get('id', '')}\n\n"
            f"- **摘要**: {entry.get('summary', '')}\n"
            f"- **标签**: {tags}\n"
            f"- **触发词**: {triggers}\n"
            f"- **更新时间**: {entry.get('updated', '')}\n\n"
            f"## 详情\n"
            f"{entry.get('detail', '')}\n"
        )
        atomic_write_text(target, body)
        return detail_file

    def _read_detail_file(self, entry: Dict[str, Any]) -> str:
        target = self._detail_path(entry)
        text = _read_text_safe(target)
        if not text:
            return ""
        marker = "## 详情"
        idx = text.find(marker)
        if idx >= 0:
            return text[idx + len(marker):].strip()
        return text.strip()

    def _externalize(self, entry: Dict[str, Any]) -> None:
        if entry.get("external"):
            return
        detail = str(entry.get("detail") or "")
        entry["detail_file"] = entry.get("detail_file") or f"{entry.get('id', 'exp')}.md"
        entry["detail"] = detail
        self._write_detail_file(entry)
        entry["external"] = True
        entry["detail"] = ""

    def _hydrate_entry(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        item = copy.deepcopy(entry)
        if item.get("external"):
            item["detail"] = self._read_detail_file(item)
        return item

    # ── 渲染 agent.md ───────────────────────────────────────
    @staticmethod
    def _detail_pointer(entry: Dict[str, Any]) -> str:
        detail_file = _one_line(entry.get("detail_file")) or f"{entry.get('id', 'exp')}.md"
        return (
            f"已存入经验库 `experience/{detail_file}`，"
            f"需要时调用 experience_get(id=\"{entry.get('id', '')}\") 或 experience_search(...) 检索。"
        )

    def _render_entries_section(
        self,
        entries: List[Dict[str, Any]],
        *,
        hidden_count: int = 0,
    ) -> str:
        lines: List[str] = ["## 经验摘要与规则", ""]
        if not entries:
            lines.append(
                "_暂无经验记录。每次对话结束后会自动总结并更新；"
                "若需要详情，可调用 `experience_search` / `experience_get` 检索经验库。_"
            )
            return "\n".join(lines)
        for entry in reversed(entries):
            summary = _one_line(entry.get("summary"))
            lines.append(f"- **[{entry.get('id', '')}]** {summary}")
            tags = list(entry.get("tags") or [])
            triggers = list(entry.get("triggers") or [])
            if tags:
                lines.append("  - 标签：" + "、".join(tags))
            if triggers:
                lines.append("  - 触发词：" + "、".join(triggers))
            if entry.get("external"):
                lines.append("  - 详情：" + self._detail_pointer(entry))
            else:
                detail = _one_line(entry.get("detail")) or "（无）"
                lines.append("  - 详情：" + detail)
        if hidden_count > 0:
            lines.append(
                f"- _另有 {hidden_count} 条历史经验已归档至经验库，"
                "需要时调用 `experience_search` / `experience_list` 检索。_"
            )
        return "\n".join(lines)

    def _replace_managed_section(self, base_text: str, section_body: str) -> str:
        managed = (
            f"{EXPERIENCE_START_MARKER}\n"
            f"{section_body.rstrip()}\n"
            f"{EXPERIENCE_END_MARKER}"
        )
        text = str(base_text or "")
        if EXPERIENCE_START_MARKER in text and EXPERIENCE_END_MARKER in text:
            start = text.find(EXPERIENCE_START_MARKER)
            end = text.find(EXPERIENCE_END_MARKER, start)
            if end > start:
                after_end = end + len(EXPERIENCE_END_MARKER)
                before = text[:start].rstrip()
                after = text[after_end:].lstrip()
                parts = [p for p in (before, managed, after) if p]
                return "\n\n".join(parts) + "\n"
        stripped = text.rstrip()
        if stripped:
            return f"{stripped}\n\n{managed}\n"
        return f"{managed}\n"

    def _render_full_text(self, base_text: str, entries: List[Dict[str, Any]]) -> str:
        return self._replace_managed_section(base_text, self._render_entries_section(entries))

    # ── 分层压缩（agent.md 摘要 + 经验库详情）───────────────
    def compact(self, max_chars: Optional[int] = None) -> Dict[str, Any]:
        """压缩 agent.md：把超长/超量经验详情移入经验库，保留摘要与触发词。"""
        limit = self.max_chars if max_chars is None else max(600, int(max_chars))
        entries = self._load_index()
        base_text = _read_text_safe(self.path)
        if not base_text.strip():
            base_text = DEFAULT_AGENT_MD_CONTENT
        moved: List[str] = []
        truncated_summaries = 0

        if not entries:
            result = {
                "compacted": False,
                "moved": moved,
                "truncated_summaries": 0,
                "agent_md_chars": len(base_text),
                "experience_count": 0,
            }
            self.last_compaction = result
            return result

        # 1) 单条详情超长 → 直接移入经验库
        for entry in entries:
            if not entry.get("external") and len(str(entry.get("detail") or "")) > self.detail_inline_chars:
                self._externalize(entry)
                moved.append(entry["id"])

        rendered = self._render_full_text(base_text, entries)
        # 2) 总长度仍超限 → 按时间从旧到新逐条外置详情（同秒按插入顺序）
        if len(rendered) > limit:
            inline = [(idx, e) for idx, e in enumerate(entries) if not e.get("external")]
            inline.sort(key=lambda pair: (
                str(pair[1].get("updated") or ""),
                str(pair[1].get("created") or ""),
                pair[0],
            ))
            for _idx, entry in inline:
                rendered = self._render_full_text(base_text, entries)
                if len(rendered) <= limit:
                    break
                self._externalize(entry)
                moved.append(entry["id"])
            rendered = self._render_full_text(base_text, entries)

        # 3) 仅摘要仍超限 → agent.md 只展示最新若干条，其余归档在经验库
        if len(rendered) > limit:
            # entries 按最新在前排序（同一秒按插入顺序后者更新），逐条保留能放下的摘要
            ordered = [
                e for _idx, e in sorted(
                    list(enumerate(entries)),
                    key=lambda pair: (
                        str(pair[1].get("updated") or ""),
                        str(pair[1].get("created") or ""),
                        pair[0],
                    ),
                    reverse=True,
                )
            ]
            shown: List[Dict[str, Any]] = []
            for entry in ordered:
                trial = shown + [entry]
                hidden = len(entries) - len(trial)
                candidate = self._replace_managed_section(
                    base_text, self._render_entries_section(trial, hidden_count=max(0, hidden))
                )
                if len(candidate) <= limit or not shown:
                    shown = trial
                else:
                    break
            truncated_summaries = max(0, len(entries) - len(shown))
            section = self._render_entries_section(shown, hidden_count=truncated_summaries)
            rendered = self._replace_managed_section(base_text, section)

        changed = bool(moved or truncated_summaries or rendered != base_text)
        if changed:
            atomic_write_text(self.path, rendered)
            self._save_index(entries)

        result = {
            "compacted": bool(moved or truncated_summaries),
            "moved": moved,
            "truncated_summaries": truncated_summaries,
            "agent_md_chars": len(rendered),
            "experience_count": len(entries),
        }
        self.last_compaction = result
        return result

    # ── 经验 CRUD ────────────────────────────────────────────
    def list_experiences(self, limit: int = 20, *, include_detail: bool = False) -> List[Dict[str, Any]]:
        entries = self._load_index()
        items = list(reversed(entries))
        if limit and int(limit) > 0:
            items = items[: int(limit)]
        if include_detail:
            return [self._hydrate_entry(e) for e in items]
        out = []
        for e in items:
            copy_e = copy.deepcopy(e)
            if copy_e.get("external"):
                copy_e["detail"] = ""
            out.append(copy_e)
        return out

    def get_experience(self, exp_id: str) -> Optional[Dict[str, Any]]:
        target = str(exp_id or "").strip()
        if not target:
            return None
        for entry in self._load_index():
            if entry.get("id") == target:
                return self._hydrate_entry(entry)
        return None

    def delete_experience(self, exp_id: str) -> bool:
        target = str(exp_id or "").strip()
        entries = self._load_index()
        kept: List[Dict[str, Any]] = []
        removed: Optional[Dict[str, Any]] = None
        for entry in entries:
            if removed is None and entry.get("id") == target:
                removed = entry
            else:
                kept.append(entry)
        if removed is None:
            return False
        detail_path = self._detail_path(removed) if removed.get("external") else None
        base_text = _read_text_safe(self.path) or DEFAULT_AGENT_MD_CONTENT
        self._save_index(kept)
        atomic_write_text(self.path, self._render_full_text(base_text, kept))
        if detail_path is not None:
            try:
                if detail_path.is_file():
                    detail_path.unlink()
            except OSError:
                pass
        return True

    def _score_entry(self, query: str, entry: Dict[str, Any], detail: str = "",
                     *, allow_query_in_trigger: bool = False) -> float:
        q = str(query or "").strip().lower()
        if not q:
            return 0.0
        summary = str(entry.get("summary") or "").lower()
        tags = [str(t).lower() for t in (entry.get("tags") or [])]
        triggers = [str(t).lower() for t in (entry.get("triggers") or [])]
        detail_low = str(detail or "").lower()
        score = 0.0
        if q in summary:
            score += 10.0
        for t in triggers:
            if len(t) >= 2 and (t in q or (allow_query_in_trigger and len(q) >= 2 and q in t)):
                score += 8.0
        for tag in tags:
            if len(tag) >= 2 and tag in q:
                score += 5.0
        if detail_low and q in detail_low:
            score += 4.0
        tokens = [tok for tok in re.split(r"[\s,，;；、]+", q) if len(tok) >= 2]
        for tok in tokens:
            if tok in summary:
                score += 3.0
            elif tok in detail_low:
                score += 1.5
            if any(tok in t for t in triggers) or any(tok in t for t in tags):
                score += 2.0
        q_grams = set(_bigrams(q))
        if q_grams:
            hay = " ".join([summary, " ".join(tags), " ".join(triggers)])
            overlap = sum(1 for g in q_grams if len(g) >= 2 and g in hay)
            score += min(3.0, overlap * 0.5)
        return score

    def search(self, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        """检索经验（摘要、标签、触发词与经验库详情）。"""
        entries = self._load_index()
        q = str(query or "").strip()
        lim = max(1, int(limit)) if limit else 5
        if not q:
            return self.list_experiences(limit=lim, include_detail=True)
        scored: List[Tuple[float, int, Dict[str, Any]]] = []
        for idx, entry in enumerate(entries):
            detail = self._read_detail_file(entry) if entry.get("external") else str(entry.get("detail") or "")
            score = self._score_entry(q, entry, detail, allow_query_in_trigger=True)
            if score > 0:
                scored.append((score, idx, self._hydrate_entry(entry)))
        scored.sort(key=lambda x: (x[0], str(x[2].get("updated") or ""), x[1]), reverse=True)
        out: List[Dict[str, Any]] = []
        for score, _idx, item in scored[:lim]:
            item["score"] = round(float(score), 2)
            out.append(item)
        return out

    def match_external(
        self,
        message: str,
        *,
        limit: int = 3,
        min_score: float = 4.0,
        external_only: bool = True,
    ) -> List[Dict[str, Any]]:
        """按 agent.md 摘要/触发词匹配问题，返回命中的经验（默认仅外置条目以触发经验库查找）。"""
        q = str(message or "").strip()
        if not q:
            return []
        entries = self._load_index()
        scored: List[Tuple[float, int, Dict[str, Any]]] = []
        for idx, entry in enumerate(entries):
            if external_only and not entry.get("external"):
                continue
            score = self._score_entry(q, entry, "")
            if score >= min_score:
                scored.append((score, idx, self._hydrate_entry(entry)))
        scored.sort(key=lambda x: (x[0], str(x[2].get("updated") or ""), x[1]), reverse=True)
        out: List[Dict[str, Any]] = []
        for score, _idx, item in scored[: max(1, int(limit))]:
            item["score"] = round(float(score), 2)
            out.append(item)
        return out

    def record_experience(
        self,
        summary: str,
        detail: str = "",
        tags: Any = None,
        triggers: Any = None,
        *,
        source: str = "auto",
        dedupe: bool = True,
    ) -> Dict[str, Any]:
        """新增或更新一条经验；自动去重，并在 agent.md 过大时分层压缩到经验库。"""
        clean_summary = _one_line(summary)[:MAX_SUMMARY_CHARS]
        if not clean_summary:
            raise ValueError("经验摘要不能为空")
        clean_detail = str(detail or "").strip()[:MAX_DETAIL_CHARS]
        clean_tags = _normalize_tags(tags, strip_hash=True)
        clean_triggers = _normalize_tags(triggers) or _derive_triggers(clean_summary, clean_tags)
        now = _now_iso()
        entries = self._load_index()
        existing: Optional[Dict[str, Any]] = None
        if dedupe:
            for e in entries:
                if _similar_summary(e.get("summary", ""), clean_summary):
                    existing = e
                    break

        created = False
        if existing is not None:
            for t in clean_tags:
                if t not in existing["tags"]:
                    existing["tags"].append(t)
            for tr in clean_triggers:
                if tr not in existing["triggers"]:
                    existing["triggers"].append(tr)
            if existing.get("external"):
                old_detail = self._read_detail_file(existing)
                if clean_detail and clean_detail not in old_detail:
                    merged = f"{old_detail}\n{clean_detail}" if old_detail else clean_detail
                else:
                    merged = old_detail
                existing["detail"] = merged[:MAX_DETAIL_CHARS]
                existing["detail_file"] = existing.get("detail_file") or f"{existing['id']}.md"
                self._write_detail_file(existing)
                existing["external"] = True
                existing["detail"] = ""
            elif clean_detail:
                old_detail = str(existing.get("detail") or "")
                if not old_detail:
                    existing["detail"] = clean_detail
                elif clean_detail not in old_detail:
                    existing["detail"] = f"{old_detail}\n{clean_detail}"[:MAX_DETAIL_CHARS]
                elif len(clean_detail) > len(old_detail):
                    existing["detail"] = clean_detail
            if clean_summary != existing.get("summary"):
                # 保留更具体（更长）的摘要，或更新为最新改写
                if len(clean_summary) >= len(str(existing.get("summary") or "")):
                    existing["summary"] = clean_summary
            existing["updated"] = now
            entry = existing
        else:
            entry = {
                "id": self._new_id(entries),
                "summary": clean_summary,
                "tags": clean_tags,
                "triggers": clean_triggers,
                "detail": clean_detail,
                "external": False,
                "detail_file": "",
                "created": now,
                "updated": now,
                "source": source,
            }
            entries.append(entry)
            created = True

        base_text = _read_text_safe(self.path)
        if not base_text.strip():
            base_text = DEFAULT_AGENT_MD_CONTENT
        self._save_index(entries)
        rendered = self._render_full_text(base_text, entries)
        atomic_write_text(self.path, rendered)
        compact_result = self.compact() if self._needs_compact(rendered) else {
            "compacted": False, "moved": [], "truncated_summaries": 0,
            "agent_md_chars": len(rendered), "experience_count": len(entries),
        }
        final_text = _read_text_safe(self.path)
        final_entry = self.get_experience(entry["id"]) or dict(entry)
        return {
            "item": final_entry,
            "created": created,
            "updated": not created,
            "compacted": bool(compact_result.get("compacted")),
            "moved": list(compact_result.get("moved") or []),
            "agent_md_chars": len(final_text),
            "experience_count": len(entries),
        }

    def record_many(self, items: Iterable[Dict[str, Any]], *, source: str = "auto") -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        for item in items or []:
            if not isinstance(item, dict):
                continue
            summary = item.get("summary")
            if not str(summary or "").strip():
                continue
            try:
                res = self.record_experience(
                    summary=summary,
                    detail=item.get("detail", ""),
                    tags=item.get("tags"),
                    triggers=item.get("triggers"),
                    source=source,
                )
                results.append(res)
            except Exception:
                continue
        return results

    # ── 系统提示词加载与触发检索 ────────────────────────────
    def load_for_prompt(
        self,
        message: Optional[str] = None,
        *,
        include_triggered: bool = True,
    ) -> str:
        """返回注入系统提示词的文本：agent.md 全文 + 命中摘要触发的外部经验详情。"""
        try:
            content = self.ensure()
        except Exception:
            content = _read_text_safe(self.path)
        prompt_limit = self.max_chars + 500
        if len(content) > prompt_limit:
            content = (
                content[:prompt_limit].rstrip()
                + f"\n…（agent.md 过长，已截断；完整内容见 {self.path}）"
            )
        if not include_triggered or not str(message or "").strip():
            return content
        matches = self.match_external(message, limit=3, min_score=4.0, external_only=True)
        if not matches:
            return content
        detail_lines: List[str] = [
            "## 相关经验详情（由 agent.md 摘要触发，来自经验库）",
            "",
            "以下详细经验因摘要/触发词匹配当前问题而从经验库加载，请优先参考：",
        ]
        used = 0
        budget = self.prompt_detail_max_chars
        for m in matches:
            detail = str(m.get("detail") or "").strip()
            if not detail:
                continue
            block = (
                f"\n### [{m.get('id')}] {m.get('summary')}\n"
                f"- 标签：{'、'.join(m.get('tags') or []) or '无'}\n"
                f"- 触发词：{'、'.join(m.get('triggers') or []) or '无'}\n"
                f"- 详情：{detail}\n"
            )
            if used + len(block) > budget:
                remain = max(0, budget - used - 60)
                if remain > 80:
                    detail_lines.append(block[:remain].rstrip() + "\n…（详情已截断）\n")
                break
            detail_lines.append(block)
            used += len(block)
        if len(detail_lines) <= 3:
            return content
        return content.rstrip() + "\n\n" + "".join(detail_lines).strip()

    def status(self) -> Dict[str, Any]:
        entries = self._load_index()
        text = _read_text_safe(self.path)
        external_count = sum(1 for e in entries if e.get("external"))
        return {
            "path": str(self.path),
            "exists": self.path.exists(),
            "chars": len(text),
            "max_chars": self.max_chars,
            "detail_inline_chars": self.detail_inline_chars,
            "experience_count": len(entries),
            "external_count": external_count,
            "inline_count": len(entries) - external_count,
            "experience_dir": str(self.experience_dir),
            "index_path": str(self.index_path),
        }


def ensure_agent_md(
    path: Optional[Union[str, Path]] = None,
    config: Optional[Dict[str, Any]] = None,
) -> AgentMdStore:
    """确保 agent.md 已创建并加载（供工具启动 / Agent 启动调用）。"""
    if config is not None:
        store = AgentMdStore.from_config(config)
        if path is not None:
            store._path = Path(str(path)).expanduser()
    else:
        store = AgentMdStore(path=path)
    store.ensure()
    return store


__all__ = [
    "AGENT_MD_FILENAME",
    "AGENT_MD_DIRNAME",
    "EXPERIENCE_DIRNAME",
    "EXPERIENCE_START_MARKER",
    "EXPERIENCE_END_MARKER",
    "EXPERIENCE_SUMMARY_MARKER",
    "DEFAULT_MAX_CHARS",
    "DEFAULT_DETAIL_INLINE_CHARS",
    "DEFAULT_PROMPT_DETAIL_MAX_CHARS",
    "DEFAULT_AGENT_MD_CONTENT",
    "EXPERIENCE_SUMMARY_SYSTEM_PROMPT",
    "AgentMdStore",
    "default_agent_md_path",
    "ensure_agent_md",
    "build_experience_summary_messages",
    "parse_experience_json",
]
