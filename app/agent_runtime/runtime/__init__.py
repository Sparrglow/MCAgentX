"""运行时基础设施模块。

包含任务执行链路的控制信号、事件广播和指标收集组件：
- AgentRuntime：进程级基础设施容器（LLM/Bridge/Knowledge/ToolRegistry）
- RuntimeContext：基础设施依赖注入载体（frozen dataclass）
- TaskControl：任务级控制信号（中断/干预/跳过/快照）
- EventBus：跨线程事件广播（SSE 实时推送）
- AgentMetrics：运行指标收集（线程安全）
- TaskObserver：统一观察器（事件持久化 + SSE + 指标 + 追踪）

这些组件是阶段0-1基础设施层的核心，被 Agent/Supervisor/Executor
和 Web 层共用，通过 run() 参数或全局单例传递。
"""

from .agent_runtime import AgentRuntime
from .context import RuntimeContext
from .task_control import TaskControl
from .event_bus import EventBus, get_event_bus
from .metrics import AgentMetrics, get_metrics, reset_metrics
from .observer import TaskObserver

__all__ = [
    "AgentRuntime",
    "RuntimeContext",
    "TaskControl",
    "EventBus",
    "get_event_bus",
    "AgentMetrics",
    "get_metrics",
    "reset_metrics",
    "TaskObserver",
]
