# -*- coding: utf-8 -*-
"""OpenAI 兼容 Chat Completions 客户端（纯标准库 urllib，无 Qt 依赖）。

URL 规范化与 ``llm_preprocess.LLMAPIClient._chat_url`` 保持一致：
endpoint 去掉尾部 ``/``；若已以 ``/chat/completions`` 结尾则不再重复拼接。

冻结契约：
    LLMClient(profile, timeout=120.0, temperature=None, max_tokens=None)
    chat(messages, tools=None, stream=True, on_delta=None, stop_event=None)
        -> {"content", "tool_calls": [{"id","name","arguments": dict}], "finish_reason"}（取消时多 "cancelled": True）
    list_models() -> list[str]
    test_connection() -> tuple[bool, str]
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple, Union


class LLMError(Exception):
    """LLM 调用相关错误（配置缺失、网络、HTTP、响应格式）。"""


class _StreamFallback(Exception):
    """流式请求被服务端拒绝（400 / 不支持）→ 回退非流式一次。"""


class LLMClient:
    """支持 function calling 与 SSE 流式输出的最小 OpenAI 兼容客户端。

    构造方式（互相兼容）：
        LLMClient(profile_dict, timeout=..., temperature=..., max_tokens=...)
        LLMClient(endpoint=..., api_key=..., model=...)
        LLMClient(endpoint, api_key, model, timeout=120)   # 与 LLMAPIClient 同参顺
    """

    def __init__(self, profile: Union[Dict[str, Any], str, None] = None,
                 timeout: float = 120.0,
                 temperature: Optional[float] = None,
                 max_tokens: Optional[int] = None,
                 api_key: Optional[str] = None,
                 model: Optional[str] = None,
                 *,
                 endpoint: Optional[str] = None):
        profile_name = ""
        if isinstance(profile, dict):
            profile_name = str(profile.get("name", ""))
            endpoint = endpoint if endpoint is not None else profile.get("endpoint", "")
            api_key = api_key if api_key is not None else profile.get("api_key", "")
            model = model if model is not None else profile.get("model", "")
        elif isinstance(profile, str):
            endpoint = endpoint if endpoint is not None else profile
        elif profile is not None:
            raise TypeError("profile 必须是 dict / endpoint 字符串 / None")
        self.endpoint = str(endpoint or "").strip()
        self.api_key = str(api_key or "").strip()
        self.model = str(model or "").strip()
        self.timeout = float(timeout or 120.0)
        self.temperature = 0.3 if temperature is None else float(temperature)
        self.max_tokens = 4096 if max_tokens is None else int(max_tokens)
        self.profile_name = profile_name

    # ── URL / 请求头 ─────────────────────────────────────
    def _base_url(self) -> str:
        base = self.endpoint.rstrip("/")
        if not base:
            raise LLMError("未配置 API Endpoint，请先在模型配置中填写")
        if base.endswith("/chat/completions"):
            base = base[: -len("/chat/completions")]
        return base

    def _chat_url(self) -> str:
        base = self._base_url()
        if self.endpoint.rstrip("/").endswith("/chat/completions"):
            return self.endpoint.rstrip("/")
        return f"{base}/chat/completions"

    def _headers(self) -> Dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": "NanwangAgentCore/1.0",
        }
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
        return {
            "content": str(content),
            "tool_calls": tool_calls,
            "finish_reason": str(choice.get("finish_reason") or ""),
        }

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
        if cancelled:
            result["cancelled"] = True
        return result

    # ── 公共 API ─────────────────────────────────────────
    def chat(self, messages: List[Dict[str, Any]],
             tools: Optional[List[Dict[str, Any]]] = None,
             stream: bool = True,
             on_delta: Optional[Callable[[str], Any]] = None,
             stop_event: Optional[threading.Event] = None) -> Dict[str, Any]:
        """调用 chat/completions，返回 ``{"content", "tool_calls", "finish_reason"}``。

        - ``stream=True`` 走 SSE：delta.content 逐块回调 ``on_delta(text)``；
          delta.tool_calls 按 index 聚合后 json.loads 成 dict（坏 JSON → ``{"_raw": 串}``）。
          流式被拒（HTTP 400 等/不支持）时自动回退非流式一次。不发送 stream_options。
        - ``stop_event`` 置位：提前中断，返回带 ``"cancelled": True`` 的已收内容，不抛错。
        - 失败抛 ``LLMError``（错误信息不含 API key）。
        """
        if not self.model:
            raise LLMError("未配置模型名称（model）")
        self._base_url()  # 提前校验 endpoint
        if stop_event is not None and stop_event.is_set():
            return {"content": "", "tool_calls": [], "finish_reason": "", "cancelled": True}
        if stream:
            try:
                return self._chat_stream(messages, tools, on_delta, stop_event)
            except _StreamFallback:
                pass
        return self._chat_nonstream(messages, tools, on_delta, stop_event)

    def list_models(self) -> List[str]:
        """GET ``{base}/models``，返回排序后的模型 id 列表；失败抛 ``LLMError``。"""
        base = self._base_url()
        url = f"{base}/models"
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
            body = json.loads(raw)
        except ValueError as exc:
            raise LLMError(f"模型列表响应格式错误（非 JSON）: {raw[:200]}") from exc
        items = body.get("data") if isinstance(body, dict) else body
        if not isinstance(items, list):
            raise LLMError("模型列表响应结构异常")
        ids = set()
        for it in items:
            if isinstance(it, dict):
                mid = it.get("id")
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
            payload = {
                "model": self.model,
                "messages": [{"role": "user", "content": "hi"}],
                "max_tokens": 1,
            }
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(self._chat_url(), data=data,
                                         headers=self._headers(), method="POST")
            with self._open(req, min(self.timeout, 30.0)) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            try:
                body = json.loads(raw)
            except ValueError:
                return False, "API 响应格式错误（非 JSON）"
            if not isinstance(body, dict) or not body.get("choices"):
                return False, f"API 响应结构异常: {raw[:200]}"
            model_used = body.get("model", self.model)
            return True, f"连接成功，模型: {model_used}"
        except LLMError as exc:
            return False, str(exc)
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)


__all__ = ["LLMClient", "LLMError"]
