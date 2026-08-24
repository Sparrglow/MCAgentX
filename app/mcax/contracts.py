"""MCAgentX 契约层：Kernel 与模块之间的全部协议定义。零实现。"""
import asyncio
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Protocol, runtime_checkable

# ── 数据契约 ──────────────────────────────────────────────
# ActionResult 是 SDK 侧数据契约的 typing 协议。
# 注意：真实类在 minecraft_sdk.action.result.py，此处只做结构协议，
# isinstance 检查一律用 runtime_checkable 协议或 duck typing，禁止重新实现该类。

@runtime_checkable
class ActionResultLike(Protocol):
    """与 minecraft_sdk.action.result.ActionResult 对齐的结构协议。

    磁盘实际字段（2026-08-24 核实）：success / message / data / touched_objects。
    （任务书 3.2 所述 {achieved, state_before, state_after, diff} 为撰写时
    推断，与磁盘不符，已按现实登记偏离记录。）
    """
    success: bool
    message: str
    data: Dict[str, Any]
    touched_objects: Optional[List[Dict[str, Any]]]


# ── 通道 1：服务注册表 ────────────────────────────────────
@runtime_checkable
class ServiceProvider(Protocol):
    """服务名命名约定：'<域>:<服务>'，如 'knowledge:loader'、'tools:registry'。"""
    service_name: str


@dataclass(frozen=True)
class ServiceRef:
    name: str            # 'knowledge:loader'
    interface: type      # 协议或抽象类
    description: str = ""


# ── 通道 2：事件总线协议 ──────────────────────────────────
@runtime_checkable
class EventBusLike(Protocol):
    """与 agent_runtime.runtime.event_bus.EventBus 对齐的结构协议。

    方法签名照抄现实（2026-08-24 核实 event_bus.py）：
    - subscribe(task_id) → asyncio.Queue（SSE 端点按 task_id 订阅）
    - unsubscribe(task_id, q)（断开时清理）
    - publish(task_id, event)（agent 线程跨线程广播）
    """

    def subscribe(self, task_id: str) -> asyncio.Queue: ...
    def unsubscribe(self, task_id: str, q: asyncio.Queue) -> None: ...
    def publish(self, task_id: str, event: Dict[str, Any]) -> None: ...


# ── 模块生命周期 ──────────────────────────────────────────
@dataclass(frozen=True)
class ModuleManifest:
    """模块清单 —— 封闭字段集。

    前向兼容约定（铁律 5）：本 dataclass 是封闭字段集。未来模块需要额外声明
    （如子进程规格、端口需求）时，在模块自己的 module.py 中定义模块级常量
    （如 PROCESS_SPECS = [...]），由未来的消费者（M3 kernel API / 宿主壳）
    读取。ModuleManager 与本 dataclass 均不认识、不校验、不拒绝这些额外声明。
    """
    name: str                    # 模块名，小写下划线，如 'knowledge'
    version: str                 # 语义化版本，与模块包装的实现包版本一致
    requires: tuple = ()         # 依赖的模块名，如 ('tools',)
    provides: tuple = ()         # ServiceRef 列表
    description: str = ""


class ModuleBase(Protocol):
    """模块必须实现的三个生命周期钩子。"""
    manifest: ModuleManifest

    def on_load(self, ctx: "KernelContext") -> None: ...
    def on_start(self, ctx: "KernelContext") -> None: ...
    def on_stop(self, ctx: "KernelContext") -> None: ...


@dataclass(frozen=True)
class KernelContext:
    """传给模块的上下文——模块能触达的一切都在这里（铁律 2 的落点）。"""
    services: Any            # ServiceRegistry
    events: Any              # EventBusLike
    config: Any              # AgentConfig
    paths: Any               # mcax.paths.ResolvedPaths