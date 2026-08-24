"""RuntimeContext — 基础设施依赖注入载体。

不可变值对象，封装 Agent 运行时所有全局共享的基础设施组件。
由 AgentRuntime（或当前 Agent）创建，注入 Supervisor/Executor，
替代原来的 6-8 个独立构造函数参数。

设计原则：
- frozen=True：多 Session 共享时不可被意外修改
- 只持有引用，不持有行为：区别于 God Object
- Optional 字段：仅在依赖可能不可用时使用（如 task_repository 延迟初始化）
"""

from dataclasses import dataclass
from typing import Any, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from ..llm.client import LLMClient
    from ..knowledge import KnowledgeLoader
    from ..memory.long_term import LongTermMemory
    from ..tools.registry import ToolRegistry
    from ..config import AgentConfig
    from ..storage.repository import TaskRepository


@dataclass(frozen=True)
class RuntimeContext:
    """进程级基础设施依赖集合。

    由 Agent 在 __init__ 中创建，传入 Supervisor/Executor。
    不可变保证多 Session 并发安全。

    Fields:
        llm: LLM 客户端（chat/completion 调用）
        bridge: Minecraft 桥接客户端（HTTP）
        events: Minecraft 事件客户端（WebSocket）
        knowledge: 知识库加载器（SQLite + ChromaDB 检索）
        registry: 工具注册表（66 个工具 + 策略）
        long_term: 长期记忆（SQLite 持久化，跨 Session 共享）
        config: Agent 配置（超时、token 上限等）
        task_repository: 任务持久化仓库（None=DB 未初始化，历史检索降级为空）
    """

    llm: "LLMClient"
    bridge: Any
    events: Any
    knowledge: "KnowledgeLoader"
    registry: "ToolRegistry"
    long_term: "LongTermMemory"
    config: "AgentConfig"
    task_repository: Optional["TaskRepository"] = None
