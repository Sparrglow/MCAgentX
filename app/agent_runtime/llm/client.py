"""LLM API client for OpenAI-compatible APIs.

Supports OpenAI, DeepSeek, and any other API that follows the
OpenAI Chat Completions format with function calling.
"""

import threading
from typing import List, Dict, Any, Optional

from openai import OpenAI

from ..config import AgentConfig

# reconfigure() 中「未提供」的哨兵值：区分「不修改」与「显式清空/更新」。
# profile 切换需要能显式清空上一模型的 extra_body（如豆包→DeepSeek），
# 因此不能沿用 None 表示「不修改」的语义。
_UNSET = object()

# 单次 LLM 请求超时（秒）。豆包 seed 深度思考模型耗时远超普通模型，
# 若不设超时会无限挂起；此超时在「关闭深度思考」后足够覆盖正常响应。
# 300s 会导致取消信号（协作式，在循环边界生效）在最坏情况下延迟 5 分钟，
# 120s 在覆盖正常 DeepSeek 响应与中断延迟之间取折中。
_DEFAULT_TIMEOUT = 120.0


class LLMClient:
    """OpenAI-compatible LLM API client with function calling support.

    Usage:
        config = AgentConfig()
        llm = LLMClient(config)
        response = llm.chat_with_tools(messages, tools)

    Hot reconfiguration (v1.1 7.3):
        llm.reconfigure(model="gpt-4o", temperature=0.7)
        # 后续 chat() 调用立即使用新配置，线程安全

    Thread safety:
        reconfigure() 与 chat() 不会并发执行同一代码段——reconfigure 持锁
        重建 _client 并替换引用，chat() 读取引用后释放锁再发起 HTTP 请求。
        正在执行的 chat() 使用旧 client 完成请求，不影响进行中的调用。
    """

    def __init__(self, config: AgentConfig):
        if not config.llm_api_key:
            raise ValueError(
                "LLM_API_KEY is required. Set it via environment variable:\n"
                "  $env:LLM_API_KEY = 'your-api-key'"
            )

        self._lock = threading.Lock()
        self._api_key = config.llm_api_key
        self._base_url = config.llm_base_url
        self._timeout = _DEFAULT_TIMEOUT
        self._client = OpenAI(
            api_key=self._api_key,
            base_url=self._base_url,
            timeout=self._timeout,
        )
        self._model = config.llm_model
        self._temperature = config.llm_temperature
        self._max_tokens = config.llm_max_tokens
        self._context_size = config.model_context_size
        # 模型特有请求参数（如豆包 seed 的 thinking 开关），透传给 OpenAI SDK 的
        # extra_body。由 profile 注入，未设置时为空（DeepSeek 等无需此参数）。
        self._extra_body: Optional[Dict[str, Any]] = None

    def reconfigure(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        extra_body: Optional[Dict[str, Any]] = _UNSET,
        timeout: Optional[float] = _UNSET,
    ) -> Dict[str, Any]:
        """运行时热更新 LLM 配置（线程安全）。

        仅更新非 None 参数，None 表示保持当前值。
        api_key 或 base_url 变化时重建 OpenAI client（连接池重置）。

        Args:
            api_key: 新 API Key（None 保持不变，空串视为不修改）
            base_url: 新 Base URL
            model: 新模型名
            temperature: 新温度（0.0-2.0）
            max_tokens: 新最大 token 数
            extra_body: 模型特有请求体参数（如豆包 thinking 开关）；
                显式传 None 表示清空，不传（_UNSET）表示保持不变
            timeout: 请求超时秒数；不传（_UNSET）表示保持不变

        Returns:
            更新后的配置快照（不含 api_key 明文）
        """
        with self._lock:
            client_rebuilt = False
            if api_key is not None and api_key != self._api_key:
                self._api_key = api_key
                client_rebuilt = True
            if base_url is not None and base_url != self._base_url:
                self._base_url = base_url
                client_rebuilt = True
            if timeout is not _UNSET and timeout != self._timeout:
                self._timeout = timeout
                client_rebuilt = True
            if client_rebuilt:
                self._client = OpenAI(
                    api_key=self._api_key,
                    base_url=self._base_url,
                    timeout=self._timeout,
                )
            if model is not None:
                self._model = model
            if temperature is not None:
                self._temperature = temperature
            if max_tokens is not None:
                self._max_tokens = max_tokens
            if extra_body is not _UNSET:
                self._extra_body = extra_body

        return self.get_config()

    def get_config(self) -> Dict[str, Any]:
        """返回当前配置快照（不含 API Key 明文）。"""
        with self._lock:
            return {
                "model": self._model,
                "base_url": self._base_url,
                "temperature": self._temperature,
                "max_tokens": self._max_tokens,
                "has_api_key": bool(self._api_key),
            }

    @property
    def model(self) -> str:
        with self._lock:
            return self._model

    @property
    def embeddings(self):
        """暴露 OpenAI embeddings 接口，供 APIEmbeddingFunction 调用。

        知识库重构 v4.1 规范2：KnowledgeLoader 传入 llm_client，
        embedding 模块通过此属性调用 embeddings.create()。
        """
        with self._lock:
            return self._client.embeddings

    def chat(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        response_format: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """Send a chat completion request.

        Args:
            messages: OpenAI-format message list [{role, content, ...}]
            tools: Optional function calling tool definitions
            response_format: Optional response format specification,
                             e.g. {"type": "json_object"} forces valid JSON output.
                             Requires "json" to appear in messages when using json_object.

        Returns:
            OpenAI ChatCompletion object
        """
        # 持锁读取快照后释放，HTTP 请求在锁外执行（不阻塞 reconfigure）
        with self._lock:
            client = self._client
            max_tokens = self._max_tokens
            context_size = self._context_size
            extra_body = self._extra_body

        # 动态压缩 max_tokens：防止 prompt 膨胀后无剩余空间。
        # 估算 prompt 大小（消息总字符数 // 3，中英混合约 3 char/token）。
        # 注意：reasoning 模型（如 deepseek-reasoner）的 completion 预算由
        # 「推理 + 最终输出」共用，若 context_size 配置过小，此钳制会把
        # max_tokens 压得过低，导致全部预算耗尽在 reasoning 上、最终无
        # tool_calls（finish_reason=length）。因此 context_size 必须
        # ≥ llm_max_tokens + 预估 prompt（见 config.py / .env）。
        estimated_prompt = sum(
            len(str(m.get("content", ""))) +
            len(str(m.get("tool_calls", "")))
            for m in messages
        ) // 3
        safe_max = max(1024, context_size - estimated_prompt - 200)
        if max_tokens > safe_max:
            max_tokens = safe_max

        kwargs = {
            "model": self._model,
            "messages": messages,
            "temperature": self._temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        if response_format:
            kwargs["response_format"] = response_format
        if extra_body:
            kwargs["extra_body"] = extra_body

        return client.chat.completions.create(**kwargs)

    def chat_with_tools(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
    ) -> Any:
        """Send a chat completion request with function calling enabled.

        This is a convenience wrapper around chat() that always enables
        tool_choice="auto".

        Args:
            messages: OpenAI-format message list
            tools: Function calling tool definitions

        Returns:
            OpenAI ChatCompletion object
        """
        return self.chat(messages, tools=tools)