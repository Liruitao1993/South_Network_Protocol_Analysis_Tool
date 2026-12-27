# -*- coding: utf-8 -*-
"""多协议 LLM API 客户端（纯标准库 urllib，无 Qt 依赖）。

支持协议：OpenAI 兼容 Chat Completions（默认）、Anthropic Messages、
Google Gemini、Ollama 原生 /api/chat、Azure OpenAI。

URL 规范化：endpoint 去掉尾部 ``/``；OpenAI 兼容协议若已以
``/chat/completions`` 结尾则不再重复拼接。其他协议会按各自规则补全
``/v1/messages``、``/v1beta/models/{model}:generateContent``、``/api/chat`` 等路径。

冻结契约：
    LLMClient(profile, timeout=120.0, temperature=None, max_tokens=None, protocol=..., api_version=...)
    chat(messages, tools=None, stream=True, on_delta=None, stop_event=None)
        -> {"content", "tool_calls": [{"id","name","arguments": dict}], "finish_reason"}（取消时多 "cancelled": True）
    list_models() -> list[str]
    test_connection() -> tuple[bool, str]
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple, Union


class LLMError(Exception):
    """LLM 调用相关错误（配置缺失、网络、HTTP、响应格式）。"""


class _StreamFallback(Exception):
    """流式请求被服务端拒绝（400 / 不支持）→ 回退非流式一次。"""


# ── 支持的 API 协议 ──────────────────────────────────────────
PROTOCOL_OPENAI = "openai"
PROTOCOL_ANTHROPIC = "anthropic"
PROTOCOL_GEMINI = "gemini"
PROTOCOL_OLLAMA = "ollama"
PROTOCOL_AZURE_OPENAI = "azure_openai"

PROTOCOLS = (
    PROTOCOL_OPENAI,
    PROTOCOL_ANTHROPIC,
    PROTOCOL_GEMINI,
    PROTOCOL_OLLAMA,
    PROTOCOL_AZURE_OPENAI,
)

PROTOCOL_LABELS: Dict[str, str] = {
    PROTOCOL_OPENAI: "OpenAI 兼容",
    PROTOCOL_ANTHROPIC: "Anthropic Messages",
    PROTOCOL_GEMINI: "Google Gemini",
    PROTOCOL_OLLAMA: "Ollama 原生",
    PROTOCOL_AZURE_OPENAI: "Azure OpenAI",
}

_PROTOCOL_ALIASES: Dict[str, str] = {
    "": PROTOCOL_OPENAI,
    "openai": PROTOCOL_OPENAI,
    "openai_compatible": PROTOCOL_OPENAI,
    "openai-compatible": PROTOCOL_OPENAI,
    "openai_compat": PROTOCOL_OPENAI,
    "openai-chat": PROTOCOL_OPENAI,
    "chat_completions": PROTOCOL_OPENAI,
    "anthropic": PROTOCOL_ANTHROPIC,
    "claude": PROTOCOL_ANTHROPIC,
    "messages": PROTOCOL_ANTHROPIC,
    "anthropic_messages": PROTOCOL_ANTHROPIC,
    "gemini": PROTOCOL_GEMINI,
    "google": PROTOCOL_GEMINI,
    "google_gemini": PROTOCOL_GEMINI,
    "generativelanguage": PROTOCOL_GEMINI,
    "ollama": PROTOCOL_OLLAMA,
    "ollama_native": PROTOCOL_OLLAMA,
    "azure": PROTOCOL_AZURE_OPENAI,
    "azure_openai": PROTOCOL_AZURE_OPENAI,
    "azure-openai": PROTOCOL_AZURE_OPENAI,
}

DEFAULT_AZURE_API_VERSION = "2024-10-21"
ANTHROPIC_VERSION = "2023-06-01"


def normalize_protocol(value: Any) -> str:
    """把 profile.protocol / 中文标签 / 别名统一成规范协议键。"""
    text = str(value or "").strip().lower()
    if text in _PROTOCOL_ALIASES:
        return _PROTOCOL_ALIASES[text]
    for key, label in PROTOCOL_LABELS.items():
        if text == label.lower():
            return key
    return PROTOCOL_OPENAI


def is_local_endpoint(endpoint: str, protocol: str = "") -> bool:
    """本地模型服务（Ollama / localhost）通常不需要 API Key。"""
    if normalize_protocol(protocol) == PROTOCOL_OLLAMA:
        return True
    ep = str(endpoint or "").strip().lower()
    return ep.startswith((
        "http://localhost",
        "http://127.0.0.1",
        "http://0.0.0.0",
        "http://[::1]",
        "https://localhost",
        "https://127.0.0.1",
    ))


DEFAULT_CONTEXT_WINDOW = 128_000
_CONTEXT_WINDOW_RULES: Tuple[Tuple[str, int], ...] = (
    ("gpt-5", 400_000),
    ("gpt-4.1", 1_000_000),
    ("gpt-4o", 128_000),
    ("gpt-4-turbo", 128_000),
    ("gpt-4", 128_000),
    ("gpt-3.5", 16_000),
    ("o1", 200_000),
    ("o3", 200_000),
    ("o4", 200_000),
    ("claude", 200_000),
    ("gemini", 1_000_000),
    ("qwen-long", 10_000_000),
    ("qwen", 128_000),
    ("deepseek", 128_000),
    ("kimi", 128_000),
    ("moonshot", 128_000),
    ("glm", 128_000),
    ("llama-3.1", 128_000),
    ("llama", 128_000),
    ("mistral", 128_000),
)


def guess_context_window(model: str = "", protocol: str = "") -> int:
    """按模型名估算上下文窗口大小（token）；未知模型回落 128K。

    用户可在 llm_profiles 中写 ``context_window`` 显式覆盖。
    """
    text = str(model or "").strip().lower()
    if not text:
        return DEFAULT_CONTEXT_WINDOW
    for needle, window in _CONTEXT_WINDOW_RULES:
        if needle in text:
            return window
    proto = normalize_protocol(protocol)
    if proto == PROTOCOL_GEMINI:
        return 1_000_000
    if proto == PROTOCOL_ANTHROPIC:
        return 200_000
    return DEFAULT_CONTEXT_WINDOW


def format_context_window(tokens: Any) -> str:
    """把 token 数格式化成紧凑展示（128K / 200K / 1M / 1.5M）。"""
    try:
        value = int(tokens or 0)
    except (TypeError, ValueError):
        value = 0
    if value <= 0:
        return "—"
    if value >= 1_000_000:
        millions = value / 1_000_000
        if abs(millions - round(millions)) < 1e-9:
            return f"{int(round(millions))}M"
        return f"{millions:.1f}M"
    if value >= 1000:
        thousands = value / 1000
        if abs(thousands - round(thousands)) < 1e-9:
            return f"{int(round(thousands))}K"
        return f"{thousands:.1f}K"
    return str(value)


def _content_to_text(content: Any) -> str:
    """把 OpenAI 风格的 content（str / list[dict] / None）转成纯文本。"""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == "text":
                    parts.append(str(item.get("text") or ""))
                elif "text" in item:
                    parts.append(str(item.get("text") or ""))
            elif item is not None:
                parts.append(str(item))
        return "".join(parts)
    return str(content)


def _parse_tool_call_args(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    text = str(raw or "").strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except Exception:
        return {"_raw": text}
    return parsed if isinstance(parsed, dict) else {"_raw": text}


def _openai_tool_calls(message: Dict[str, Any]) -> List[Dict[str, Any]]:
    """从 OpenAI 风格 assistant 消息里取 tool_calls（统一成 {id,name,arguments}）。"""
    out: List[Dict[str, Any]] = []
    for i, tc in enumerate(message.get("tool_calls") or []):
        if not isinstance(tc, dict):
            continue
        fn = tc.get("function") or {}
        out.append({
            "id": str(tc.get("id") or f"call_{i}"),
            "name": str(fn.get("name") or tc.get("name") or ""),
            "arguments": _parse_tool_call_args(fn.get("arguments", tc.get("arguments", ""))),
        })
    return out


def _url_with_query(url: str, params: Dict[str, Any]) -> str:
    if not params:
        return url
    parts = urllib.parse.urlsplit(url)
    query = dict(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
    for key, value in params.items():
        if value is not None and value != "":
            query[key] = str(value)
    new_query = urllib.parse.urlencode(query)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, new_query, parts.fragment))


def _clean_gemini_schema(schema: Any) -> Any:
    """去掉 Gemini 不接受的 JSON Schema 关键字（$schema / additionalProperties 等）。"""
    if isinstance(schema, dict):
        out: Dict[str, Any] = {}
        for key, value in schema.items():
            if key in ("$schema", "additionalProperties", "title", "default"):
                continue
            out[key] = _clean_gemini_schema(value)
        return out
    if isinstance(schema, list):
        return [_clean_gemini_schema(x) for x in schema]
    return schema


class LLMClient:
    """支持多种 LLM API 协议的最小客户端（纯标准库）。

    支持协议：
    - ``openai``：OpenAI 兼容 Chat Completions（默认）
    - ``anthropic``：Anthropic Messages API
    - ``gemini``：Google Gemini API（generateContent / streamGenerateContent）
    - ``ollama``：Ollama 原生 /api/chat
    - ``azure_openai``：Azure OpenAI（api-key + api-version）

    构造方式（互相兼容）：
        LLMClient(profile_dict, timeout=..., temperature=..., max_tokens=...)
        LLMClient(endpoint=..., api_key=..., model=..., protocol=...)
        LLMClient(endpoint, api_key, model, timeout=120)   # 与 LLMAPIClient 同参顺
    """

    def __init__(self, profile: Union[Dict[str, Any], str, None] = None,
                 timeout: float = 120.0,
                 temperature: Optional[float] = None,
                 max_tokens: Optional[int] = None,
                 api_key: Optional[str] = None,
                 model: Optional[str] = None,
                 *,
                 endpoint: Optional[str] = None,
                 protocol: Optional[str] = None,
                 api_version: Optional[str] = None,
                 reasoning_effort: Optional[str] = None):
        profile_name = ""
        profile_protocol = ""
        profile_api_version = ""
        if isinstance(profile, dict):
            profile_name = str(profile.get("name", ""))
            endpoint = endpoint if endpoint is not None else profile.get("endpoint", "")
            api_key = api_key if api_key is not None else profile.get("api_key", "")
            model = model if model is not None else profile.get("model", "")
            profile_protocol = str(profile.get("protocol") or "")
            profile_api_version = str(profile.get("api_version") or "")
        elif isinstance(profile, str):
            endpoint = endpoint if endpoint is not None else profile
        elif profile is not None:
            raise TypeError("profile 必须是 dict / endpoint 字符串 / None")
        self.endpoint = str(endpoint or "").strip()
        self.api_key = str(api_key or "").strip()
        self.model = str(model or "").strip()
        self.protocol = normalize_protocol(protocol if protocol is not None else profile_protocol)
        self.api_version = (
            str(api_version if api_version is not None else profile_api_version).strip()
            or DEFAULT_AZURE_API_VERSION
        )
        self.timeout = float(timeout or 120.0)
        self.temperature = 0.3 if temperature is None else float(temperature)
        self.max_tokens = 4096 if max_tokens is None else int(max_tokens)
        self.reasoning_effort = None if reasoning_effort is None else str(reasoning_effort)
        self.profile_name = profile_name

    # ── URL / 请求头 ─────────────────────────────────────
    def _require_endpoint(self) -> str:
        if not self.endpoint:
            raise LLMError("未配置 API Endpoint，请先在模型配置中填写")
        return self.endpoint

    def _base_url(self) -> str:
        base = self._require_endpoint().rstrip("/")
        if base.endswith("/chat/completions"):
            base = base[: -len("/chat/completions")]
        return base

    def _openai_chat_url(self) -> str:
        base = self._base_url()
        if self.endpoint.rstrip("/").endswith("/chat/completions"):
            return self.endpoint.rstrip("/")
        return f"{base}/chat/completions"

    def _azure_resource_base(self) -> str:
        base = self._require_endpoint().rstrip("/")
        parsed = urllib.parse.urlsplit(base)
        path = parsed.path or ""
        lower = path.lower()
        idx = lower.find("/openai")
        resource_path = path[:idx] if idx >= 0 else path
        return urllib.parse.urlunsplit(
            (parsed.scheme, parsed.netloc, resource_path.rstrip("/"), "", "")
        )

    def _azure_chat_url(self) -> str:
        base = self._require_endpoint().rstrip("/")
        parsed = urllib.parse.urlsplit(base)
        path = parsed.path or ""
        model = urllib.parse.quote(self.model, safe="-._~")
        lower = path.lower()
        if lower.endswith("/chat/completions"):
            url_path = path
        elif "/openai/deployments/" in lower:
            url_path = path.rstrip("/") + "/chat/completions"
        elif lower.endswith("/openai"):
            url_path = path.rstrip("/") + f"/deployments/{model}/chat/completions"
        else:
            url_path = path.rstrip("/") + f"/openai/deployments/{model}/chat/completions"
        url = urllib.parse.urlunsplit(
            (parsed.scheme, parsed.netloc, url_path, parsed.query, "")
        )
        return _url_with_query(url, {"api-version": self.api_version})

    def _anthropic_base(self) -> str:
        base = self._require_endpoint().rstrip("/")
        if base.lower().endswith("/messages"):
            base = base[: -len("/messages")]
        parsed = urllib.parse.urlsplit(base)
        path = parsed.path or ""
        if not path or path == "/":
            base = base + "/v1"
        return base

    def _gemini_base(self) -> str:
        base = self._require_endpoint().rstrip("/")
        if base.lower().endswith("/models"):
            base = base[: -len("/models")]
        parsed = urllib.parse.urlsplit(base)
        path = parsed.path or ""
        if not path or path == "/":
            base = base + "/v1beta"
        return base

    def _gemini_model(self) -> str:
        model = self.model.strip()
        if model.lower().startswith("models/"):
            model = model[len("models/"):]
        return model

    def _gemini_url(self, stream: bool = False) -> str:
        model = urllib.parse.quote(self._gemini_model(), safe="-._~")
        base = self._gemini_base()
        if stream:
            return _url_with_query(
                f"{base}/models/{model}:streamGenerateContent", {"alt": "sse"}
            )
        return f"{base}/models/{model}:generateContent"

    def _ollama_base(self) -> str:
        base = self._require_endpoint().rstrip("/")
        lower = base.lower()
        if lower.endswith("/api/chat"):
            base = base[: -len("/api/chat")]
        elif lower.endswith("/api"):
            base = base[: -len("/api")]
        elif lower.endswith("/v1"):
            base = base[: -len("/v1")]
        return base.rstrip("/")

    def _ollama_chat_url(self) -> str:
        return f"{self._ollama_base()}/api/chat"

    def _ollama_tags_url(self) -> str:
        return f"{self._ollama_base()}/api/tags"

    def _chat_url(self) -> str:
        if self.protocol == PROTOCOL_ANTHROPIC:
            return f"{self._anthropic_base()}/messages"
        if self.protocol == PROTOCOL_GEMINI:
            return self._gemini_url(False)
        if self.protocol == PROTOCOL_OLLAMA:
            return self._ollama_chat_url()
        if self.protocol == PROTOCOL_AZURE_OPENAI:
            return self._azure_chat_url()
        return self._openai_chat_url()

    def _models_url(self) -> str:
        if self.protocol == PROTOCOL_ANTHROPIC:
            return _url_with_query(f"{self._anthropic_base()}/models", {"limit": 1000})
        if self.protocol == PROTOCOL_GEMINI:
            return _url_with_query(f"{self._gemini_base()}/models", {"pageSize": 1000})
        if self.protocol == PROTOCOL_OLLAMA:
            return self._ollama_tags_url()
        if self.protocol == PROTOCOL_AZURE_OPENAI:
            return _url_with_query(
                f"{self._azure_resource_base()}/openai/models",
                {"api-version": self.api_version},
            )
        return f"{self._base_url()}/models"

    def _headers(self) -> Dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": "NanwangAgentCore/1.0",
        }
        if self.protocol == PROTOCOL_ANTHROPIC:
            if self.api_key:
                headers["x-api-key"] = self.api_key
            headers["anthropic-version"] = ANTHROPIC_VERSION
            return headers
        if self.protocol == PROTOCOL_GEMINI:
            if self.api_key:
                headers["x-goog-api-key"] = self.api_key
            return headers
        if self.protocol == PROTOCOL_AZURE_OPENAI:
            if self.api_key:
                headers["api-key"] = self.api_key
            return headers
        if self.protocol == PROTOCOL_OLLAMA:
            if self.api_key:
                headers["Authorization"] = f"Bearer {self.api_key}"
            return headers
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    @staticmethod
    def _http_error_to_message(exc: urllib.error.HTTPError, endpoint: str) -> str:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")[:400]
        except Exception:
            pass
        code = exc.code
        if code == 401:
            return "API key 无效（401 Unauthorized）"
        if code == 429:
            return "API 速率限制（429 Too Many Requests），请稍后重试"
        if code == 403:
            return f"API 返回 403 Forbidden：权限不足或模型不可用。详情: {body}"
        if code == 404:
            return f"API 返回 404：端点不存在，请检查 Endpoint '{endpoint}'。详情: {body}"
        return f"HTTP {code}: {body or exc.reason}"

    def _open(self, req: urllib.request.Request, timeout: float):
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            raise LLMError(self._http_error_to_message(exc, self.endpoint)) from exc
        except urllib.error.URLError as exc:
            if isinstance(getattr(exc, "reason", None), TimeoutError):
                raise LLMError(f"API 请求超时（{timeout:g}s）: {self.endpoint}") from exc
            raise LLMError(f"API 连接失败: {exc.reason}") from exc
        except TimeoutError as exc:
            raise LLMError(f"API 请求超时（{timeout:g}s）: {self.endpoint}") from exc

    # ── 结果构造 ─────────────────────────────────────────
    @staticmethod
    def _parse_args(raw: Any) -> Dict[str, Any]:
        if isinstance(raw, dict):
            return raw
        text = str(raw or "").strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
        except Exception:
            return {"_raw": text}
        return parsed if isinstance(parsed, dict) else {"_raw": text}

    @classmethod
    def _parse_nonstream_body(cls, body: Dict[str, Any]) -> Dict[str, Any]:
        try:
            choice = body["choices"][0]
            msg = choice["message"]
            if not isinstance(msg, dict):
                raise TypeError
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(
                f"API 响应结构异常: {json.dumps(body, ensure_ascii=False)[:300]}"
            ) from exc
        content = msg.get("content")
        if content is None:
            content = ""
        tool_calls: List[Dict[str, Any]] = []
        for i, tc in enumerate(msg.get("tool_calls") or []):
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") or {}
            tool_calls.append({
                "id": tc.get("id") or f"call_{i}",
                "name": str(fn.get("name", "")),
                "arguments": cls._parse_args(fn.get("arguments", "")),
            })
        result = {
            "content": str(content),
            "tool_calls": tool_calls,
            "finish_reason": str(choice.get("finish_reason") or ""),
        }
        usage = body.get("usage") if isinstance(body, dict) else None
        if isinstance(usage, dict):
            result["usage"] = usage
        return result

    # ── 非流式 ───────────────────────────────────────────
    def _chat_nonstream(self, messages: List[Dict[str, Any]],
                        tools: Optional[List[Dict[str, Any]]],
                        on_delta: Optional[Callable[[str], Any]],
                        stop_event: Optional[threading.Event]) -> Dict[str, Any]:
        if stop_event is not None and stop_event.is_set():
            return {"content": "", "tool_calls": [], "finish_reason": "", "cancelled": True}
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self._chat_url(), data=data, headers=self._headers(), method="POST")
        try:
            with self._open(req, self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except LLMError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise LLMError(f"API 请求失败: {exc}") from exc
        try:
            body = json.loads(raw)
        except ValueError as exc:
            raise LLMError(f"API 响应格式错误（非 JSON）: {raw[:200]}") from exc
        result = self._parse_nonstream_body(body)
        if stop_event is not None and stop_event.is_set():
            result["cancelled"] = True
            return result
        if on_delta is not None and result["content"]:
            try:
                on_delta(result["content"])
            except Exception:
                pass
        return result

    # ── 流式（SSE）──────────────────────────────────────
    def _chat_stream(self, messages: List[Dict[str, Any]],
                     tools: Optional[List[Dict[str, Any]]],
                     on_delta: Optional[Callable[[str], Any]],
                     stop_event: Optional[threading.Event]) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "stream": True,
        }
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self._chat_url(), data=data, headers=self._headers(), method="POST")
        try:
            resp = urllib.request.urlopen(req, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 404, 405, 422, 501):
                try:
                    exc.read()
                except Exception:
                    pass
                raise _StreamFallback() from exc
            raise LLMError(self._http_error_to_message(exc, self.endpoint)) from exc
        except urllib.error.URLError as exc:
            if isinstance(getattr(exc, "reason", None), TimeoutError):
                raise LLMError(f"API 请求超时（{self.timeout:g}s）: {self.endpoint}") from exc
            raise LLMError(f"API 连接失败: {exc.reason}") from exc
        except TimeoutError as exc:
            raise LLMError(f"API 请求超时（{self.timeout:g}s）: {self.endpoint}") from exc

        content_parts: List[str] = []
        tc_map: Dict[int, Dict[str, str]] = {}
        finish_reason = ""
        saw_data = False
        cancelled = False
        usage: Optional[Dict[str, Any]] = None

        try:
            with resp:
                for raw_line in resp:
                    if stop_event is not None and stop_event.is_set():
                        cancelled = True
                        break
                    if isinstance(raw_line, bytes):
                        line = raw_line.decode("utf-8", errors="replace").strip()
                    else:
                        line = str(raw_line).strip()
                    if not line or not line.startswith("data:"):
                        continue
                    chunk = line[len("data:"):].strip()
                    if chunk == "[DONE]":
                        break
                    try:
                        obj = json.loads(chunk)
                    except ValueError:
                        continue
                    saw_data = True
                    chunk_usage = obj.get("usage")
                    if isinstance(chunk_usage, dict):
                        usage = chunk_usage
                    choices = obj.get("choices") or []
                    if not choices:
                        continue
                    ch = choices[0] or {}
                    if ch.get("finish_reason"):
                        finish_reason = str(ch.get("finish_reason"))
                    delta = ch.get("delta") or {}
                    piece = delta.get("content")
                    if piece:
                        content_parts.append(piece)
                        if on_delta is not None:
                            try:
                                on_delta(piece)
                            except Exception:
                                pass
                    for tcd in delta.get("tool_calls") or []:
                        if not isinstance(tcd, dict):
                            continue
                        try:
                            idx = int(tcd.get("index", 0) or 0)
                        except (TypeError, ValueError):
                            idx = 0
                        slot = tc_map.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                        if tcd.get("id"):
                            slot["id"] = str(tcd["id"])
                        fn = tcd.get("function") or {}
                        if fn.get("name"):
                            slot["name"] += str(fn["name"])
                        if fn.get("arguments") is not None:
                            slot["arguments"] += str(fn["arguments"])
        except LLMError:
            raise
        except Exception as exc:  # noqa: BLE001
            if content_parts or tc_map:
                # 已收到部分内容：作为取消/提前结束返回，不丢已收内容
                cancelled = True
            else:
                raise LLMError(f"读取流式响应失败: {exc}") from exc

        if stop_event is not None and stop_event.is_set():
            cancelled = True

        if not saw_data and not cancelled:
            # 服务端忽略 stream 或返回空流：回退非流式一次
            raise _StreamFallback()

        tool_calls: List[Dict[str, Any]] = []
        for idx in sorted(tc_map):
            slot = tc_map[idx]
            tool_calls.append({
                "id": slot["id"] or f"call_{idx}",
                "name": slot["name"],
                "arguments": self._parse_args(slot["arguments"]),
            })
        result: Dict[str, Any] = {
            "content": "".join(content_parts),
            "tool_calls": tool_calls,
            "finish_reason": finish_reason,
        }
        if usage:
            result["usage"] = usage
        if cancelled:
            result["cancelled"] = True
        return result

    # ── 通用 POST 辅助 ───────────────────────────────────
    def _post_json(self, url: str, payload: Dict[str, Any],
                   timeout: Optional[float] = None) -> Dict[str, Any]:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, headers=self._headers(), method="POST"
        )
        try:
            with self._open(req, timeout or self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except LLMError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise LLMError(f"API 请求失败: {exc}") from exc
        try:
            body = json.loads(raw)
        except ValueError as exc:
            raise LLMError(f"API 响应格式错误（非 JSON）: {raw[:200]}") from exc
        if not isinstance(body, dict):
            raise LLMError(f"API 响应结构异常: {raw[:200]}")
        return body

    def _post_stream(self, url: str, payload: Dict[str, Any]):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, headers=self._headers(), method="POST"
        )
        try:
            return urllib.request.urlopen(req, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 404, 405, 422, 501):
                try:
                    exc.read()
                except Exception:
                    pass
                raise _StreamFallback() from exc
            raise LLMError(self._http_error_to_message(exc, self.endpoint)) from exc
        except urllib.error.URLError as exc:
            if isinstance(getattr(exc, "reason", None), TimeoutError):
                raise LLMError(f"API 请求超时（{self.timeout:g}s）: {self.endpoint}") from exc
            raise LLMError(f"API 连接失败: {exc.reason}") from exc
        except TimeoutError as exc:
            raise LLMError(f"API 请求超时（{self.timeout:g}s）: {self.endpoint}") from exc

    # ── Anthropic Messages ───────────────────────────────
    @staticmethod
    def _anthropic_messages(messages: List[Dict[str, Any]]) -> Tuple[str, List[Dict[str, Any]]]:
        system_parts: List[str] = []
        out: List[Dict[str, Any]] = []

        def add(role: str, blocks: List[Dict[str, Any]]) -> None:
            if not blocks:
                return
            if out and out[-1].get("role") == role:
                out[-1]["content"].extend(blocks)
            else:
                out.append({"role": role, "content": list(blocks)})

        for msg in messages or []:
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or "")
            if role == "system":
                text = _content_to_text(msg.get("content"))
                if text:
                    system_parts.append(text)
            elif role == "user":
                text = _content_to_text(msg.get("content"))
                if text:
                    add("user", [{"type": "text", "text": text}])
            elif role == "assistant":
                blocks: List[Dict[str, Any]] = []
                text = _content_to_text(msg.get("content"))
                if text:
                    blocks.append({"type": "text", "text": text})
                for tc in _openai_tool_calls(msg):
                    blocks.append({
                        "type": "tool_use",
                        "id": tc["id"],
                        "name": tc["name"],
                        "input": tc["arguments"],
                    })
                if blocks:
                    add("assistant", blocks)
            elif role == "tool":
                tid = str(msg.get("tool_call_id") or "")
                content = _content_to_text(msg.get("content"))
                add("user", [{
                    "type": "tool_result",
                    "tool_use_id": tid,
                    "content": content,
                }])
        return "\n\n".join(system_parts), out

    @staticmethod
    def _anthropic_tools(tools: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for tool in tools or []:
            if not isinstance(tool, dict):
                continue
            fn = tool.get("function") if tool.get("type") == "function" else tool
            if not isinstance(fn, dict):
                continue
            name = str(fn.get("name") or "")
            if not name:
                continue
            out.append({
                "name": name,
                "description": str(fn.get("description") or ""),
                "input_schema": fn.get("parameters") or {
                    "type": "object", "properties": {}
                },
            })
        return out

    def _anthropic_payload(self, messages: List[Dict[str, Any]],
                           tools: Optional[List[Dict[str, Any]]],
                           stream: bool) -> Dict[str, Any]:
        system, msgs = self._anthropic_messages(messages)
        payload: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": max(1, int(self.max_tokens)),
            "temperature": max(0.0, min(1.0, self.temperature)),
            "messages": msgs,
        }
        if stream:
            payload["stream"] = True
        if system:
            payload["system"] = system
        anth_tools = self._anthropic_tools(tools)
        if anth_tools:
            payload["tools"] = anth_tools
        return payload

    def _anthropic_parse_message(
        self, body: Dict[str, Any]
    ) -> Tuple[str, List[Dict[str, Any]], str]:
        content_parts: List[str] = []
        tool_calls: List[Dict[str, Any]] = []
        for block in body.get("content") or []:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text":
                content_parts.append(str(block.get("text") or ""))
            elif btype == "tool_use":
                raw_args = block.get("input")
                args = raw_args if isinstance(raw_args, dict) else self._parse_args(raw_args)
                tool_calls.append({
                    "id": str(block.get("id") or f"call_{len(tool_calls)}"),
                    "name": str(block.get("name") or ""),
                    "arguments": args,
                })
        return "".join(content_parts), tool_calls, str(body.get("stop_reason") or "")

    def _chat_anthropic_nonstream(
        self, messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]],
        on_delta: Optional[Callable[[str], Any]],
        stop_event: Optional[threading.Event],
    ) -> Dict[str, Any]:
        if stop_event is not None and stop_event.is_set():
            return {"content": "", "tool_calls": [], "finish_reason": "", "cancelled": True}
        payload = self._anthropic_payload(messages, tools, False)
        body = self._post_json(f"{self._anthropic_base()}/messages", payload)
        if body.get("type") == "error":
            err = body.get("error") or {}
            raise LLMError(str(err.get("message") or err))
        content, tool_calls, finish = self._anthropic_parse_message(body)
        if on_delta is not None and content:
            try:
                on_delta(content)
            except Exception:
                pass
        result = {
            "content": content,
            "tool_calls": tool_calls,
            "finish_reason": finish,
        }
        if stop_event is not None and stop_event.is_set():
            result["cancelled"] = True
        return result

    def _chat_anthropic_stream(
        self, messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]],
        on_delta: Optional[Callable[[str], Any]],
        stop_event: Optional[threading.Event],
    ) -> Dict[str, Any]:
        payload = self._anthropic_payload(messages, tools, True)
        resp = self._post_stream(f"{self._anthropic_base()}/messages", payload)
        content_parts: List[str] = []
        tc_map: Dict[int, Dict[str, str]] = {}
        finish_reason = ""
        saw_data = False
        cancelled = False
        try:
            with resp:
                for raw_line in resp:
                    if stop_event is not None and stop_event.is_set():
                        cancelled = True
                        break
                    line = (
                        raw_line.decode("utf-8", errors="replace").strip()
                        if isinstance(raw_line, bytes)
                        else str(raw_line).strip()
                    )
                    if not line.startswith("data:"):
                        continue
                    chunk = line[len("data:"):].strip()
                    if not chunk or chunk == "[DONE]":
                        continue
                    try:
                        obj = json.loads(chunk)
                    except ValueError:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    saw_data = True
                    etype = str(obj.get("type") or "")
                    if etype == "content_block_start":
                        try:
                            idx = int(obj.get("index", 0) or 0)
                        except (TypeError, ValueError):
                            idx = 0
                        block = obj.get("content_block") or {}
                        btype = block.get("type")
                        if btype == "tool_use":
                            slot = tc_map.setdefault(
                                idx, {"id": "", "name": "", "arguments": ""}
                            )
                            if block.get("id"):
                                slot["id"] = str(block["id"])
                            if block.get("name"):
                                slot["name"] = str(block["name"])
                            inp = block.get("input")
                            if isinstance(inp, dict) and inp:
                                slot["arguments"] = json.dumps(inp, ensure_ascii=False)
                        elif btype == "text":
                            text = str(block.get("text") or "")
                            if text:
                                content_parts.append(text)
                                if on_delta is not None:
                                    try:
                                        on_delta(text)
                                    except Exception:
                                        pass
                    elif etype == "content_block_delta":
                        try:
                            idx = int(obj.get("index", 0) or 0)
                        except (TypeError, ValueError):
                            idx = 0
                        delta = obj.get("delta") or {}
                        dtype = delta.get("type")
                        if dtype == "text_delta":
                            text = str(delta.get("text") or "")
                            if text:
                                content_parts.append(text)
                                if on_delta is not None:
                                    try:
                                        on_delta(text)
                                    except Exception:
                                        pass
                        elif dtype == "input_json_delta":
                            slot = tc_map.setdefault(
                                idx, {"id": "", "name": "", "arguments": ""}
                            )
                            slot["arguments"] += str(delta.get("partial_json") or "")
                    elif etype == "message_delta":
                        delta = obj.get("delta") or {}
                        if delta.get("stop_reason"):
                            finish_reason = str(delta.get("stop_reason"))
                    elif etype == "message_stop":
                        break
                    elif etype == "error":
                        err = obj.get("error") or {}
                        raise LLMError(str(err.get("message") or err))
        except LLMError:
            raise
        except Exception as exc:  # noqa: BLE001
            if content_parts or tc_map:
                cancelled = True
            else:
                raise LLMError(f"读取流式响应失败: {exc}") from exc
        if stop_event is not None and stop_event.is_set():
            cancelled = True
        if not saw_data and not cancelled:
            raise _StreamFallback()
        tool_calls: List[Dict[str, Any]] = []
        for idx in sorted(tc_map):
            slot = tc_map[idx]
            tool_calls.append({
                "id": slot["id"] or f"call_{idx}",
                "name": slot["name"],
                "arguments": self._parse_args(slot["arguments"]),
            })
        result: Dict[str, Any] = {
            "content": "".join(content_parts),
            "tool_calls": tool_calls,
            "finish_reason": finish_reason,
        }
        if cancelled:
            result["cancelled"] = True
        return result

    # ── Google Gemini ────────────────────────────────────
    @staticmethod
    def _gemini_contents(messages: List[Dict[str, Any]]) -> Tuple[str, List[Dict[str, Any]]]:
        system_parts: List[str] = []
        out: List[Dict[str, Any]] = []
        tool_names: Dict[str, str] = {}

        def add(role: str, parts: List[Dict[str, Any]]) -> None:
            if not parts:
                return
            if out and out[-1].get("role") == role:
                out[-1]["parts"].extend(parts)
            else:
                out.append({"role": role, "parts": list(parts)})

        for msg in messages or []:
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or "")
            if role == "system":
                text = _content_to_text(msg.get("content"))
                if text:
                    system_parts.append(text)
            elif role == "user":
                text = _content_to_text(msg.get("content"))
                if text:
                    add("user", [{"text": text}])
            elif role == "assistant":
                parts: List[Dict[str, Any]] = []
                text = _content_to_text(msg.get("content"))
                if text:
                    parts.append({"text": text})
                for tc in _openai_tool_calls(msg):
                    if tc["id"]:
                        tool_names[tc["id"]] = tc["name"]
                    parts.append({
                        "functionCall": {
                            "name": tc["name"],
                            "args": tc["arguments"],
                        }
                    })
                if parts:
                    add("model", parts)
            elif role == "tool":
                tid = str(msg.get("tool_call_id") or "")
                name = str(msg.get("name") or tool_names.get(tid) or "")
                text = _content_to_text(msg.get("content"))
                response: Dict[str, Any] = {"result": text}
                try:
                    parsed = json.loads(text)
                    if isinstance(parsed, dict):
                        response = parsed
                except Exception:
                    pass
                add("user", [{
                    "functionResponse": {
                        "name": name,
                        "response": response,
                    }
                }])
        return "\n\n".join(system_parts), out

    @staticmethod
    def _gemini_tools(tools: Optional[List[Dict[str, Any]]]) -> Optional[List[Dict[str, Any]]]:
        decls: List[Dict[str, Any]] = []
        for tool in tools or []:
            if not isinstance(tool, dict):
                continue
            fn = tool.get("function") if tool.get("type") == "function" else tool
            if not isinstance(fn, dict):
                continue
            name = str(fn.get("name") or "")
            if not name:
                continue
            parameters = _clean_gemini_schema(
                fn.get("parameters") or {"type": "object", "properties": {}}
            )
            decls.append({
                "name": name,
                "description": str(fn.get("description") or ""),
                "parameters": parameters,
            })
        return [{"functionDeclarations": decls}] if decls else None

    def _gemini_payload(self, messages: List[Dict[str, Any]],
                        tools: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
        system, contents = self._gemini_contents(messages)
        payload: Dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "temperature": max(0.0, min(2.0, self.temperature)),
                "maxOutputTokens": max(1, int(self.max_tokens)),
            },
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        gtools = self._gemini_tools(tools)
        if gtools:
            payload["tools"] = gtools
        return payload

    def _gemini_parse_body(
        self, body: Dict[str, Any]
    ) -> Tuple[str, List[Dict[str, Any]], str]:
        candidates = body.get("candidates") or []
        if not candidates:
            feedback = body.get("promptFeedback") or {}
            reason = str(feedback.get("blockReason") or "") or json.dumps(
                body, ensure_ascii=False
            )[:300]
            raise LLMError(f"API 响应结构异常: {reason}")
        cand = candidates[0] or {}
        content_obj = cand.get("content") or {}
        content_parts: List[str] = []
        tool_calls: List[Dict[str, Any]] = []
        for part in content_obj.get("parts") or []:
            if not isinstance(part, dict):
                continue
            if part.get("text"):
                content_parts.append(str(part["text"]))
            fc = part.get("functionCall")
            if isinstance(fc, dict):
                raw_args = fc.get("args")
                args = raw_args if isinstance(raw_args, dict) else self._parse_args(raw_args)
                tool_calls.append({
                    "id": f"call_{len(tool_calls)}",
                    "name": str(fc.get("name") or ""),
                    "arguments": args,
                })
        return "".join(content_parts), tool_calls, str(cand.get("finishReason") or "")

    def _chat_gemini_nonstream(
        self, messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]],
        on_delta: Optional[Callable[[str], Any]],
        stop_event: Optional[threading.Event],
    ) -> Dict[str, Any]:
        if stop_event is not None and stop_event.is_set():
            return {"content": "", "tool_calls": [], "finish_reason": "", "cancelled": True}
        payload = self._gemini_payload(messages, tools)
        body = self._post_json(self._gemini_url(False), payload)
        content, tool_calls, finish = self._gemini_parse_body(body)
        if on_delta is not None and content:
            try:
                on_delta(content)
            except Exception:
                pass
        result = {
            "content": content,
            "tool_calls": tool_calls,
            "finish_reason": finish,
        }
        if stop_event is not None and stop_event.is_set():
            result["cancelled"] = True
        return result

    def _chat_gemini_stream(
        self, messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]],
        on_delta: Optional[Callable[[str], Any]],
        stop_event: Optional[threading.Event],
    ) -> Dict[str, Any]:
        payload = self._gemini_payload(messages, tools)
        resp = self._post_stream(self._gemini_url(True), payload)
        content_parts: List[str] = []
        tool_calls: List[Dict[str, Any]] = []
        finish_reason = ""
        saw_data = False
        cancelled = False
        try:
            with resp:
                for raw_line in resp:
                    if stop_event is not None and stop_event.is_set():
                        cancelled = True
                        break
                    line = (
                        raw_line.decode("utf-8", errors="replace").strip()
                        if isinstance(raw_line, bytes)
                        else str(raw_line).strip()
                    )
                    if not line.startswith("data:"):
                        continue
                    chunk = line[len("data:"):].strip()
                    if not chunk or chunk == "[DONE]":
                        continue
                    try:
                        obj = json.loads(chunk)
                    except ValueError:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    saw_data = True
                    feedback = obj.get("promptFeedback") or {}
                    if feedback.get("blockReason"):
                        raise LLMError(
                            f"API 响应结构异常: {feedback.get('blockReason')}"
                        )
                    for cand in obj.get("candidates") or []:
                        if not isinstance(cand, dict):
                            continue
                        if cand.get("finishReason"):
                            finish_reason = str(cand.get("finishReason"))
                        content_obj = cand.get("content") or {}
                        for part in content_obj.get("parts") or []:
                            if not isinstance(part, dict):
                                continue
                            text = part.get("text")
                            if text:
                                content_parts.append(str(text))
                                if on_delta is not None:
                                    try:
                                        on_delta(str(text))
                                    except Exception:
                                        pass
                            fc = part.get("functionCall")
                            if isinstance(fc, dict):
                                raw_args = fc.get("args")
                                args = (
                                    raw_args
                                    if isinstance(raw_args, dict)
                                    else self._parse_args(raw_args)
                                )
                                tool_calls.append({
                                    "id": f"call_{len(tool_calls)}",
                                    "name": str(fc.get("name") or ""),
                                    "arguments": args,
                                })
        except LLMError:
            raise
        except Exception as exc:  # noqa: BLE001
            if content_parts or tool_calls:
                cancelled = True
            else:
                raise LLMError(f"读取流式响应失败: {exc}") from exc
        if stop_event is not None and stop_event.is_set():
            cancelled = True
        if not saw_data and not cancelled:
            raise _StreamFallback()
        result: Dict[str, Any] = {
            "content": "".join(content_parts),
            "tool_calls": tool_calls,
            "finish_reason": finish_reason,
        }
        if cancelled:
            result["cancelled"] = True
        return result

    # ── Ollama 原生 ──────────────────────────────────────
    @staticmethod
    def _ollama_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        tool_names: Dict[str, str] = {}
        for msg in messages or []:
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or "")
            if role in ("system", "user"):
                out.append({"role": role, "content": _content_to_text(msg.get("content"))})
            elif role == "assistant":
                item: Dict[str, Any] = {
                    "role": "assistant",
                    "content": _content_to_text(msg.get("content")),
                }
                calls: List[Dict[str, Any]] = []
                for tc in _openai_tool_calls(msg):
                    if tc["id"]:
                        tool_names[tc["id"]] = tc["name"]
                    calls.append({
                        "function": {
                            "name": tc["name"],
                            "arguments": tc["arguments"],
                        }
                    })
                if calls:
                    item["tool_calls"] = calls
                out.append(item)
            elif role == "tool":
                tid = str(msg.get("tool_call_id") or "")
                name = str(msg.get("name") or tool_names.get(tid) or "")
                item = {
                    "role": "tool",
                    "content": _content_to_text(msg.get("content")),
                }
                if name:
                    item["tool_name"] = name
                out.append(item)
        return out

    @staticmethod
    def _ollama_parse_tool_calls(message: Dict[str, Any]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for i, tc in enumerate(message.get("tool_calls") or []):
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments", tc.get("arguments", {}))
            args = raw_args if isinstance(raw_args, dict) else LLMClient._parse_args(raw_args)
            out.append({
                "id": str(tc.get("id") or f"call_{i}"),
                "name": str(fn.get("name") or tc.get("name") or ""),
                "arguments": args,
            })
        return out

    def _ollama_payload(self, messages: List[Dict[str, Any]],
                        tools: Optional[List[Dict[str, Any]]],
                        stream: bool) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": self._ollama_messages(messages),
            "stream": bool(stream),
            "options": {
                "temperature": max(0.0, min(2.0, self.temperature)),
                "num_predict": max(1, int(self.max_tokens)),
            },
        }
        if tools:
            payload["tools"] = tools
        return payload

    def _chat_ollama_nonstream(
        self, messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]],
        on_delta: Optional[Callable[[str], Any]],
        stop_event: Optional[threading.Event],
    ) -> Dict[str, Any]:
        if stop_event is not None and stop_event.is_set():
            return {"content": "", "tool_calls": [], "finish_reason": "", "cancelled": True}
        payload = self._ollama_payload(messages, tools, False)
        body = self._post_json(self._ollama_chat_url(), payload)
        if body.get("error"):
            raise LLMError(str(body.get("error")))
        msg = body.get("message") if isinstance(body.get("message"), dict) else {}
        content = str(msg.get("content") or "")
        tool_calls = self._ollama_parse_tool_calls(msg)
        finish = str(body.get("done_reason") or ("stop" if body.get("done") else ""))
        if on_delta is not None and content:
            try:
                on_delta(content)
            except Exception:
                pass
        result = {
            "content": content,
            "tool_calls": tool_calls,
            "finish_reason": finish,
        }
        if stop_event is not None and stop_event.is_set():
            result["cancelled"] = True
        return result

    def _chat_ollama_stream(
        self, messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]],
        on_delta: Optional[Callable[[str], Any]],
        stop_event: Optional[threading.Event],
    ) -> Dict[str, Any]:
        payload = self._ollama_payload(messages, tools, True)
        resp = self._post_stream(self._ollama_chat_url(), payload)
        content_parts: List[str] = []
        tool_calls: List[Dict[str, Any]] = []
        finish_reason = ""
        saw_data = False
        cancelled = False
        try:
            with resp:
                for raw_line in resp:
                    if stop_event is not None and stop_event.is_set():
                        cancelled = True
                        break
                    line = (
                        raw_line.decode("utf-8", errors="replace").strip()
                        if isinstance(raw_line, bytes)
                        else str(raw_line).strip()
                    )
                    if not line:
                        continue
                    if line.startswith("data:"):
                        line = line[len("data:"):].strip()
                    if not line or line == "[DONE]":
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    saw_data = True
                    if obj.get("error"):
                        raise LLMError(str(obj.get("error")))
                    msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
                    text = msg.get("content")
                    if text:
                        content_parts.append(str(text))
                        if on_delta is not None:
                            try:
                                on_delta(str(text))
                            except Exception:
                                pass
                    for tc in self._ollama_parse_tool_calls(msg):
                        tc["id"] = f"call_{len(tool_calls)}"
                        tool_calls.append(tc)
                    if obj.get("done"):
                        finish_reason = str(obj.get("done_reason") or finish_reason)
                        break
        except LLMError:
            raise
        except Exception as exc:  # noqa: BLE001
            if content_parts or tool_calls:
                cancelled = True
            else:
                raise LLMError(f"读取流式响应失败: {exc}") from exc
        if stop_event is not None and stop_event.is_set():
            cancelled = True
        if not saw_data and not cancelled:
            raise _StreamFallback()
        result: Dict[str, Any] = {
            "content": "".join(content_parts),
            "tool_calls": tool_calls,
            "finish_reason": finish_reason,
        }
        if cancelled:
            result["cancelled"] = True
        return result

    # ── 公共 API ─────────────────────────────────────────
    def _chat_stream_dispatch(
        self, messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]],
        on_delta: Optional[Callable[[str], Any]],
        stop_event: Optional[threading.Event],
    ) -> Dict[str, Any]:
        if self.protocol == PROTOCOL_ANTHROPIC:
            return self._chat_anthropic_stream(messages, tools, on_delta, stop_event)
        if self.protocol == PROTOCOL_GEMINI:
            return self._chat_gemini_stream(messages, tools, on_delta, stop_event)
        if self.protocol == PROTOCOL_OLLAMA:
            return self._chat_ollama_stream(messages, tools, on_delta, stop_event)
        return self._chat_stream(messages, tools, on_delta, stop_event)

    def _chat_nonstream_dispatch(
        self, messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]],
        on_delta: Optional[Callable[[str], Any]],
        stop_event: Optional[threading.Event],
    ) -> Dict[str, Any]:
        if self.protocol == PROTOCOL_ANTHROPIC:
            return self._chat_anthropic_nonstream(messages, tools, on_delta, stop_event)
        if self.protocol == PROTOCOL_GEMINI:
            return self._chat_gemini_nonstream(messages, tools, on_delta, stop_event)
        if self.protocol == PROTOCOL_OLLAMA:
            return self._chat_ollama_nonstream(messages, tools, on_delta, stop_event)
        return self._chat_nonstream(messages, tools, on_delta, stop_event)

    def chat(self, messages: List[Dict[str, Any]],
             tools: Optional[List[Dict[str, Any]]] = None,
             stream: bool = True,
             on_delta: Optional[Callable[[str], Any]] = None,
             stop_event: Optional[threading.Event] = None) -> Dict[str, Any]:
        """调用当前协议的对话接口，返回 ``{"content", "tool_calls", "finish_reason"}``。

        - ``stream=True`` 走流式：OpenAI/Anthropic/Gemini 用 SSE，Ollama 用 NDJSON；
          流式被拒（HTTP 400 等/不支持）时自动回退非流式一次。
        - ``stop_event`` 置位：提前中断，返回带 ``"cancelled": True`` 的已收内容，不抛错。
        - 失败抛 ``LLMError``（错误信息不含 API key）。
        """
        if not self.model:
            raise LLMError("未配置模型名称（model）")
        self._require_endpoint()  # 提前校验 endpoint
        if self.protocol not in PROTOCOLS:
            self.protocol = PROTOCOL_OPENAI
        if stop_event is not None and stop_event.is_set():
            return {"content": "", "tool_calls": [], "finish_reason": "", "cancelled": True}
        if stream:
            try:
                return self._chat_stream_dispatch(messages, tools, on_delta, stop_event)
            except _StreamFallback:
                pass
        return self._chat_nonstream_dispatch(messages, tools, on_delta, stop_event)

    def _get_json(self, url: str) -> Any:
        headers = self._headers()
        headers.pop("Content-Type", None)
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with self._open(req, min(self.timeout, 60.0)) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except LLMError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise LLMError(f"获取模型列表失败: {exc}") from exc
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise LLMError(f"模型列表响应格式错误（非 JSON）: {raw[:200]}") from exc

    def list_models(self) -> List[str]:
        """按当前协议获取可用模型列表，返回排序去重后的模型 id；失败抛 ``LLMError``。"""
        url = self._models_url()
        body = self._get_json(url)
        if self.protocol == PROTOCOL_GEMINI:
            items = body.get("models") if isinstance(body, dict) else body
            if not isinstance(items, list):
                raise LLMError("模型列表响应结构异常")
            ids = set()
            for it in items:
                if isinstance(it, dict):
                    methods = it.get("supportedGenerationMethods")
                    if (
                        isinstance(methods, list)
                        and methods
                        and "generateContent" not in methods
                    ):
                        continue
                    mid = it.get("name") or it.get("id")
                else:
                    mid = it
                if isinstance(mid, str) and mid:
                    if mid.lower().startswith("models/"):
                        mid = mid[len("models/"):]
                    if mid:
                        ids.add(mid)
            return sorted(ids)
        if self.protocol == PROTOCOL_OLLAMA:
            items = body.get("models") if isinstance(body, dict) else body
            if not isinstance(items, list):
                raise LLMError("模型列表响应结构异常")
            ids = set()
            for it in items:
                if isinstance(it, dict):
                    mid = it.get("name") or it.get("model") or it.get("id")
                else:
                    mid = it
                if isinstance(mid, str) and mid:
                    ids.add(mid)
            return sorted(ids)
        # OpenAI / Azure OpenAI / Anthropic：统一为 {"data": [{"id": ...}]}
        items = body.get("data") if isinstance(body, dict) else body
        if not isinstance(items, list):
            raise LLMError("模型列表响应结构异常")
        ids = set()
        for it in items:
            if isinstance(it, dict):
                mid = it.get("id") or it.get("name")
            else:
                mid = it
            if isinstance(mid, str) and mid:
                ids.add(mid)
        return sorted(ids)

    def test_connection(self) -> Tuple[bool, str]:
        """发送轻量非流式请求验证连通性，返回 ``(ok, message)``，不抛异常。"""
        try:
            if not self.endpoint:
                return False, "未配置 API Endpoint"
            if not self.model:
                return False, "未配置模型名称（model）"
            timeout = min(self.timeout, 30.0)
            if self.protocol == PROTOCOL_OPENAI or self.protocol == PROTOCOL_AZURE_OPENAI:
                payload = {
                    "model": self.model,
                    "messages": [{"role": "user", "content": "hi"}],
                    "max_tokens": 1,
                }
                body = self._post_json(self._chat_url(), payload, timeout=timeout)
                if not body.get("choices"):
                    return False, f"API 响应结构异常: {json.dumps(body, ensure_ascii=False)[:200]}"
                model_used = body.get("model", self.model)
                return True, f"连接成功，模型: {model_used}"
            if self.protocol == PROTOCOL_ANTHROPIC:
                payload = {
                    "model": self.model,
                    "max_tokens": 1,
                    "messages": [{"role": "user", "content": "hi"}],
                }
                body = self._post_json(
                    f"{self._anthropic_base()}/messages", payload, timeout=timeout
                )
                if body.get("type") == "error":
                    err = body.get("error") or {}
                    return False, str(err.get("message") or err)
                if not (body.get("content") or body.get("id")):
                    return False, f"API 响应结构异常: {json.dumps(body, ensure_ascii=False)[:200]}"
                return True, f"连接成功，模型: {body.get('model', self.model)}"
            if self.protocol == PROTOCOL_GEMINI:
                payload = {
                    "contents": [{"role": "user", "parts": [{"text": "hi"}]}],
                    "generationConfig": {"maxOutputTokens": 1},
                }
                body = self._post_json(self._gemini_url(False), payload, timeout=timeout)
                if not (body.get("candidates") or body.get("modelVersion") or body.get("usageMetadata")):
                    feedback = body.get("promptFeedback") or {}
                    reason = feedback.get("blockReason") or json.dumps(
                        body, ensure_ascii=False
                    )[:200]
                    return False, f"API 响应结构异常: {reason}"
                return True, f"连接成功，模型: {body.get('modelVersion', self.model)}"
            if self.protocol == PROTOCOL_OLLAMA:
                payload = {
                    "model": self.model,
                    "messages": [{"role": "user", "content": "hi"}],
                    "stream": False,
                    "options": {"num_predict": 1},
                }
                body = self._post_json(self._ollama_chat_url(), payload, timeout=timeout)
                if body.get("error"):
                    return False, str(body.get("error"))
                if not (body.get("message") or body.get("done")):
                    return False, f"API 响应结构异常: {json.dumps(body, ensure_ascii=False)[:200]}"
                return True, f"连接成功，模型: {body.get('model', self.model)}"
            return False, f"不支持的协议: {self.protocol}"
        except LLMError as exc:
            return False, str(exc)
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)


__all__ = [
    "LLMClient",
    "LLMError",
    "PROTOCOL_OPENAI",
    "PROTOCOL_ANTHROPIC",
    "PROTOCOL_GEMINI",
    "PROTOCOL_OLLAMA",
    "PROTOCOL_AZURE_OPENAI",
    "PROTOCOLS",
    "PROTOCOL_LABELS",
    "normalize_protocol",
    "is_local_endpoint",
]
