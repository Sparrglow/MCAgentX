"""Agent configuration management.

All LLM and Bridge connection parameters are read from environment variables
with sensible defaults. The bridge token is auto-discovered from Paper's
plugin config when available.

On import, .env is automatically loaded from the project root.
"""

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from mcax.paths import is_data_mode, resolve_paths

# Auto-load .env from project root
try:
    from dotenv import load_dotenv
    _env_path = Path(__file__).resolve().parent.parent.parent / ".env"
    if _env_path.is_file():
        load_dotenv(_env_path)
    # 分层发布形态（快捷方式直连无注入 env）：DATA_DIR/.env 用户侧优先级更高
    # （安装目录 Program Files 只读，用户 Key 等只能落用户数据目录）
    try:
        from mcax.paths import resolve_paths
        _rp = resolve_paths()
        if _rp.data_dir is not None and (_rp.data_dir / ".env").is_file():
            load_dotenv(_rp.data_dir / ".env", override=True)
    except Exception:
        pass
except ImportError:
    pass


def _find_bridge_token() -> str:
    """Try to read the auth token from Paper's AIWorldBridge config.yml."""
    candidates = [
        Path("plugins/AIWorldBridge/config.yml"),
        Path("../plugins/AIWorldBridge/config.yml"),
        Path("PaperServer/plugins/AIWorldBridge/config.yml"),
    ]
    for p in candidates:
        if p.is_file():
            try:
                content = p.read_text(encoding="utf-8")
                m = re.search(r"token:\s*(\S+)", content)
                if m:
                    return m.group(1)
            except Exception:
                pass
    return ""


@dataclass
class AgentConfig:
    """Central configuration for the Minecraft AI Agent.

    All values can be overridden via environment variables.
    """

    # ── LLM Configuration ────────────────────────────────────────

    llm_api_key: str = field(
        default_factory=lambda: os.getenv("LLM_API_KEY", "")
    )
    llm_base_url: str = field(
        default_factory=lambda: os.getenv("LLM_BASE_URL", "https://api.deepseek.com")
    )
    llm_model: str = field(
        default_factory=lambda: os.getenv("LLM_MODEL", "deepseek-v4-flash")
    )
    llm_temperature: float = 0.3
    llm_max_tokens: int = field(
        default_factory=lambda: int(os.getenv("LLM_MAX_TOKENS", "16384"))
    )
    model_context_size: int = field(
        default_factory=lambda: int(os.getenv("LLM_CONTEXT_SIZE", "65536"))
    )

    # ── Bridge Connection ────────────────────────────────────────

    bridge_host: str = field(
        default_factory=lambda: os.getenv("BRIDGE_HOST", "localhost")
    )
    bridge_port: int = field(
        default_factory=lambda: int(os.getenv("BRIDGE_PORT", "8080"))
    )
    bridge_token: str = field(
        default_factory=lambda: os.getenv("BRIDGE_TOKEN") or _find_bridge_token()
    )
    ws_host: str = field(
        default_factory=lambda: os.getenv("WS_HOST", "localhost")
    )
    ws_port: int = field(
        default_factory=lambda: int(os.getenv("WS_PORT", "8081"))
    )

    # 多世界适配：跟踪哪个玩家的所在世界作为 Agent 默认操作世界。
    # 空字符串则取第一个在线玩家（多玩家时会告警）。
    target_player: str = field(
        default_factory=lambda: os.getenv("AGENT_TARGET_PLAYER", "")
    )

    # ── Memory ───────────────────────────────────────────────────

    short_term_max_messages: int = 50
    long_term_path: str = "agent_memory.json"

    # ── Knowledge ──────────────────────────────────────────────────

    knowledge_data_dir: str = ""

    # ── Dynamic Verification & Embedding（知识库重构 v4.1）──────────

    dynamic_verify_timeout: float = field(
        default_factory=lambda: float(os.getenv("DYNAMIC_VERIFY_TIMEOUT", "10"))
    )
    embedding_cache_size: int = field(
        default_factory=lambda: int(os.getenv("EMBEDDING_CACHE_SIZE", "10000"))
    )
    embedding_max_concurrent: int = field(
        default_factory=lambda: int(os.getenv("EMBEDDING_MAX_CONCURRENT", "3"))
    )
    knowledge_min_similarity: float = field(
        default_factory=lambda: float(os.getenv("KNOWLEDGE_MIN_SIMILARITY", "0.3"))
    )
    # Embedding 模型名称。为空时不启用 ChromaDB 向量检索，所有检索走 FTS5。
    # DeepSeek API 不提供 embedding 端点，使用 DeepSeek 时必须留空。
    # 使用 OpenAI（或支持 embedding 的兼容 API）时可设为 text-embedding-3-small。
    embedding_model: str = field(
        default_factory=lambda: os.getenv("EMBEDDING_MODEL", "")
    )