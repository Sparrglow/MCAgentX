"""Embedding function for ChromaDB — calls LLM API with global LRU cache.

规范2：Embedding LRU 缓存
- 缓存抽到独立全局对象，不绑定实例方法（多实例共享）
- 最大文本长度截断（512 字符），避免超长文本打爆缓存
- 简易 LRU 淘汰：达到上限时移除最早的 1/4
- 并发信号量控制 API 请求，限流、防扣费风暴
"""

import threading
from typing import List, Dict, Any

try:
    from chromadb.api.types import EmbeddingFunction
    _CHROMA_PROTOCOL = True
except ImportError:
    _CHROMA_PROTOCOL = False
    EmbeddingFunction = object  # type: ignore[assignment,misc]

# ── 全局缓存（独立于实例，多 KnowledgeLoader 实例共享）──────────

_embedding_cache: Dict[str, List[float]] = {}
_embedding_cache_lock = threading.Lock()

_MAX_CACHE_SIZE = 10000
_MAX_TEXT_LENGTH = 512
_DEFAULT_MODEL = "text-embedding-3-small"


class APIEmbeddingFunction(EmbeddingFunction):  # type: ignore[misc]
    """调 LLM API 生成 embedding，带全局缓存 + 并发控制。

    作为 ChromaDB collection 的 embedding_function 传入。
    继承 ChromaDB 1.5.x EmbeddingFunction 协议，自动获得
    embed_query / embed_documents / default_space 等默认实现
    （均委托 __call__），并满足 name / get_config / build_from_config 协议方法。

    model 必须由调用方显式传入（从 AgentConfig.embedding_model 读取），
    不设默认值——DeepSeek 等不支持 embedding 的 API 会 404。
    """

    def __init__(
        self,
        llm_client: Any,
        model: str,
        max_concurrent: int = 3,
        max_cache_size: int = _MAX_CACHE_SIZE,
    ):
        self._llm = llm_client
        self._semaphore = threading.Semaphore(max_concurrent)
        self._max_cache_size = max_cache_size
        self._model = model

    @staticmethod
    def name() -> str:
        """ChromaDB 协议：返回 embedding function 标识名。

        用于 get_or_create_collection 时校验持久化配置与传入 ef 是否一致。
        """
        return "api_embedding"

    def get_config(self) -> Dict[str, Any]:
        """ChromaDB 协议：返回可序列化的配置，用于持久化与重建。"""
        return {
            "max_concurrent": self._semaphore._value,
            "max_cache_size": self._max_cache_size,
            "model": self._model,
        }

    @classmethod
    def build_from_config(cls, config: Dict[str, Any]) -> "APIEmbeddingFunction":
        """ChromaDB 协议：从持久化配置重建实例。

        注意：重建的实例没有 llm_client，无法实际调用 embedding API。
        ChromaDB 仅在反序列化时用于配置校验，真正查询时会用传入的带
        llm_client 的实例替换，因此这里 llm_client 传 None 即可。
        """
        return cls(
            llm_client=None,
            max_concurrent=config.get("max_concurrent", 3),
            max_cache_size=config.get("max_cache_size", _MAX_CACHE_SIZE),
            model=config.get("model", _DEFAULT_MODEL),
        )

    def _generate_single(self, text: str) -> List[float]:
        cache_key = text[:_MAX_TEXT_LENGTH]

        # 1. 查缓存
        with _embedding_cache_lock:
            if cache_key in _embedding_cache:
                return _embedding_cache[cache_key]

        # 2. 调 API（信号量限流）
        with self._semaphore:
            response = self._llm.embeddings.create(
                input=cache_key,
                model=self._model,
            )
            embedding = response.data[0].embedding

        # 3. 写缓存（LRU 淘汰）
        with _embedding_cache_lock:
            if len(_embedding_cache) >= self._max_cache_size:
                keys = list(_embedding_cache.keys())
                for k in keys[: self._max_cache_size // 4]:
                    _embedding_cache.pop(k, None)
            _embedding_cache[cache_key] = embedding

        return embedding

    def __call__(self, input: List[str]) -> List[List[float]]:
        """ChromaDB embedding_function 协议入口。"""
        return [self._generate_single(text) for text in input]

    @classmethod
    def clear_cache(cls) -> None:
        """清空全局 embedding 缓存。"""
        with _embedding_cache_lock:
            _embedding_cache.clear()

    @classmethod
    def cache_size(cls) -> int:
        """返回当前缓存条目数（调试/巡检用）。"""
        with _embedding_cache_lock:
            return len(_embedding_cache)
