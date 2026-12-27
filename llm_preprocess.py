# -*- coding: utf-8 -*-
"""LLM 日志预处理模块

提供多协议 LLM API 客户端、大文件分块器和异步工作线程。
用于在批量解析前对原始日志文件进行智能预处理。
"""
from typing import List, Optional, Callable


# ═══════════════════════════════════════════════════════════
# 默认 Prompt 模板
# ═══════════════════════════════════════════════════════════

DEFAULT_PROMPT_TEMPLATES = [
    {
        "name": "提取所有 hex 报文帧",
        "prompt": (
            "你是一个电力通信协议日志分析专家。请从以下日志内容中提取所有有效的十六进制报文帧。\n"
            "规则：\n"
            "1. 每行只输出一个完整的 hex 报文帧（空格分隔的大写十六进制）\n"
            "2. 去除所有时间戳、序号、中文注释、调试信息等非 hex 内容\n"
            "3. 如果一行包含多个帧，分行输出\n"
            "4. 跳过明显不是报文的行（纯文本、空行、分隔线等）\n"
            "5. 保持帧的完整性，不要截断或修改 hex 数据\n"
            "直接输出提取的 hex 帧，每行一个，不要添加解释。"
        )
    },
    {
        "name": "清理日志前缀",
        "prompt": (
            "你是日志清洗专家。请清理以下日志的前缀和无关内容，只保留 hex 报文数据。\n"
            "规则：\n"
            "1. 去除时间戳（如 15:48:16、2026-08-01 10:30:00 等格式）\n"
            "2. 去除行号、序号\n"
            "3. 去除中文注释、调试标记、分隔线\n"
            "4. 保留 hex 数据（空格分隔的大写十六进制字节）\n"
            "5. 每行输出一个干净的 hex 帧\n"
            "直接输出结果，不要解释。"
        )
    },
    {
        "name": "提取 TCP 报文",
        "prompt": (
            "你是网络协议分析专家。请从以下日志中提取所有 TCP 相关的报文数据。\n"
            "规则：\n"
            "1. 识别包含 TCP/IP 协议数据的行\n"
            "2. 提取其中的 hex 载荷数据\n"
            "3. 每行输出一个完整的 hex 报文\n"
            "4. 去除 TCP 头部信息，只保留应用层载荷\n"
            "5. 如果无法确定应用层边界，保留整个 TCP 载荷\n"
            "直接输出 hex 帧，每行一个。"
        )
    },
    {
        "name": "按协议分类提取",
        "prompt": (
            "你是电力通信协议专家。请分析以下日志中的报文，并按协议类型分类。\n"
            "识别以下协议特征：\n"
            "- 南网协议：以 68 开头，含 AFN/DI 字段\n"
            "- 国网协议：以 68 开头，含 AFN+Fn\n"
            "- DLT645：以 68 开头，地址域 6 字节，含 DI\n"
            "- HDLC/DLMS：以 7E 开头\n"
            "- 新一代载波：以 FC 字节开头（低4位 8/9/A/B）\n"
            "- TCP 报文：含 IP/TCP 头部\n"
            "每行输出格式：[协议类型] hex报文\n"
            "例如：[南网] 68 0E 00 00 00 00 01 00 01 E8 00 05 EF 16"
        )
    },
    {
        "name": "修复 hex 格式",
        "prompt": (
            "你是数据清洗专家。请修复以下内容中的 hex 格式问题。\n"
            "规则：\n"
            "1. 统一为大写十六进制，空格分隔\n"
            "2. 修复常见问题：小写转大写、冒号分隔转空格、逗号去除\n"
            "3. 合并被换行打断的帧\n"
            "4. 去除非 hex 字符（保留空格和换行）\n"
            "5. 每行一个完整的 hex 帧\n"
            "直接输出修复后的结果。"
        )
    },
]


# ═══════════════════════════════════════════════════════════
# LLM API 客户端
# ═══════════════════════════════════════════════════════════

class LLMAPIClient:
    """多协议 LLM API 客户端（委托 ``agent_core.llm_client.LLMClient``）。

    支持 OpenAI 兼容 / Anthropic / Google Gemini / Ollama / Azure OpenAI。
    保留 ``LLMAPIClient(endpoint, api_key, model, timeout)`` 旧构造签名。
    """

    def __init__(self, endpoint: str, api_key: str, model: str,
                 timeout: int = 120, protocol: str = "openai",
                 api_version: str = ""):
        """
        Args:
            endpoint: API 基础 URL，如 "https://api.openai.com/v1"
            api_key: API 密钥（本地 Ollama 可为空）
            model: 模型名称，如 "gpt-4o"
            timeout: 请求超时秒数
            protocol: API 协议（openai / anthropic / gemini / ollama / azure_openai）
            api_version: Azure OpenAI 的 api-version
        """
        self.endpoint = (endpoint or "").rstrip("/")
        self.api_key = api_key or ""
        self.model = model or ""
        self.timeout = timeout
        self.protocol = protocol or "openai"
        self.api_version = api_version or ""

    def _client(self, *, temperature: Optional[float] = None,
                max_tokens: Optional[int] = None,
                reasoning_effort: Optional[str] = None):
        from agent_core.llm_client import LLMClient, normalize_protocol
        protocol = normalize_protocol(self.protocol)
        return LLMClient(
            endpoint=self.endpoint,
            api_key=self.api_key,
            model=self.model,
            protocol=protocol,
            api_version=self.api_version,
            timeout=self.timeout,
            temperature=temperature,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
        )

    def chat(self, system_prompt: str, user_content: str,
             temperature: float = 0.0) -> str:
        """发送聊天请求，返回纯文本响应。

        Raises:
            ConnectionError: 网络连接失败
            TimeoutError: 请求超时
            ValueError: API 返回错误或格式异常
        """
        from agent_core.llm_client import LLMError, normalize_protocol
        protocol = normalize_protocol(self.protocol)
        # 关闭大模型思考，直接输出结果（OpenAI 兼容协议支持该字段）
        effort = "none" if protocol == "openai" else None
        client = self._client(temperature=temperature, max_tokens=4096,
                              reasoning_effort=effort)
        try:
            result = client.chat(
                [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
                stream=False,
            )
        except LLMError as exc:
            msg = str(exc)
            if "超时" in msg:
                raise TimeoutError(msg) from exc
            if "连接失败" in msg or "请求失败" in msg:
                raise ConnectionError(msg) from exc
            raise ValueError(msg) from exc
        return str(result.get("content") or "")

    def _chat_url(self) -> str:
        """兼容旧接口：返回当前协议实际使用的 chat URL。"""
        return self._client()._chat_url()

    def test_connection(self) -> str:
        """测试 API 连接，发送一条轻量级请求验证连通性。"""
        client = self._client()
        ok, msg = client.test_connection()
        if not ok:
            if "超时" in msg:
                raise TimeoutError(msg)
            if "连接失败" in msg or "请求失败" in msg:
                raise ConnectionError(msg)
            raise ValueError(msg)
        return msg


# ═══════════════════════════════════════════════════════════
# 大文件分块器
# ═══════════════════════════════════════════════════════════

class LLMChunker:
    """按行数自动分块，适配 LLM token 限制"""

    def __init__(self, chunk_lines: int = 200):
        """
        Args:
            chunk_lines: 每块最大行数
        """
        self.chunk_lines = max(1, chunk_lines)

    def chunk(self, text: str) -> List[str]:
        """将文本按行数分块

        Args:
            text: 输入文本

        Returns:
            分块后的文本列表
        """
        lines = text.splitlines(keepends=True)
        if not lines:
            return []
        return [
            "".join(lines[i:i + self.chunk_lines])
            for i in range(0, len(lines), self.chunk_lines)
        ]


# ═══════════════════════════════════════════════════════════
# 异步工作线程（Qt）
# ═══════════════════════════════════════════════════════════

try:
    from PySide6.QtCore import QThread, Signal as QtSignal
    _HAS_QT = True
except ImportError:
    _HAS_QT = False

if _HAS_QT:
    class LLMWorker(QThread):
        """异步 LLM 调用工作线程

        Signals:
            progress(str): 处理进度信息
            finished(str): 最终合并结果
            error(str): 错误信息
        """
        progress = QtSignal(str)
        finished = QtSignal(str)
        error = QtSignal(str)

        def __init__(self, client: LLMAPIClient, chunker: LLMChunker,
                     prompt: str, content: str, parent=None):
            super().__init__(parent)
            try:
                import thread_registry
                thread_registry.track(self, "LLMWorker")
            except Exception:
                pass
            self.client = client
            self.chunker = chunker
            self.prompt = prompt
            self.content = content
            self._cancelled = False

        def cancel(self):
            """取消执行"""
            self._cancelled = True

        def run(self):
            try:
                chunks = self.chunker.chunk(self.content)
                if not chunks:
                    self.error.emit("输入内容为空")
                    return

                results = []
                total = len(chunks)
                for i, chunk in enumerate(chunks):
                    if self._cancelled:
                        self.finished.emit("\n".join(results))
                        return

                    self.progress.emit(f"处理中... ({i + 1}/{total})")
                    result = self.client.chat(self.prompt, chunk)
                    results.append(result)

                self.finished.emit("\n".join(results))
            except Exception as e:
                self.error.emit(str(e))
