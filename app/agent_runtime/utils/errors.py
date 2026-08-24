"""统一错误识别工具。

集中管理 supervisor/executor/condition 三处重复的 LLM 致命错误模式，
提供单一来源的致命错误判定，避免 DRY 违规与模式漂移。
"""

# LLM API 层致命错误：不可恢复，不应重试（欠费/权限/配额等）
_FATAL_API_PATTERNS = (
    "AccountOverdueError",
    "Error code: 403",
    "Error code: 401",
    "InsufficientBalance",
    "quota",
)

# 内部致命错误标记：executor/condition 返回结果带此前缀表示已判定为致命
_FATAL_MARKER = "FATAL:"


def is_fatal_llm_error(message: str) -> bool:
    """判断消息是否为不可恢复的致命错误。

    覆盖两类：
    1. LLM API 层错误（欠费/403/401/quota 等）
    2. 内部已标记的致命错误（executor 返回 "FATAL:..." 前缀）

    Args:
        message: 错误消息或执行结果文本

    Returns:
        True 表示致命错误，调用方应终止任务而非重试
    """
    if not message:
        return False
    return _FATAL_MARKER in message or any(p in message for p in _FATAL_API_PATTERNS)
