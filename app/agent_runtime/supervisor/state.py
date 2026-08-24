"""TaskState / ExecutionContext — 执行态与运行时依赖的显式契约。

将原本散落在 ``Supervisor.run`` 局部变量与 ``SubGoal`` 可变字段中的
执行态，收敛为两个边界清晰的对象：

- ``TaskState``：**可序列化**的执行态。只包含可 JSON 表示的数据，
  是子目标级检查点（P1-2）与恢复的唯一可信源。
- ``ExecutionContext``：**不可序列化**的横切依赖。承载单次任务执行
  需要的线程绑定对象（TaskControl / TaskObserver / 回调 / 当前世界），
  与进程级 ``RuntimeContext`` 分离。

设计原则（对齐 LangGraph 的 state / 依赖注入思想）：
- 阶段函数签名统一为 ``fn(state, ctx) -> partial_update``，通过显式
  ``TaskState`` 传递状态，避免多个对象引用互相隐式改状态。
- ``TaskState`` 不持有任何线程/IO 资源，可自由序列化、深拷贝、恢复。
"""

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, TYPE_CHECKING

from .subgoal import SubGoal
from .object_registry import ObjectRegistry

if TYPE_CHECKING:
    from ..runtime.task_control import TaskControl
    from ..runtime.observer import TaskObserver


@dataclass
class TaskState:
    """任务级执行态（可序列化）。

    是 Supervisor 编排循环的显式状态容器，也是子目标级检查点的载体。
    ``subgoals`` 内的 ``SubGoal`` 对象通过其自身的 ``to_dict/from_dict``
    完成序列化，整个 ``TaskState`` 可无损持久化与恢复。

    Attributes:
        goal: 原始自然语言目标
        subgoals: 已分解/重规划后的子目标列表（含静态定义 + 动态执行态）
        current_idx: 下一个待执行子目标的索引
        replan_count: 已发生的完整重规划次数
        total_steps_used: 累计消耗的步数预算
        completed_results: 每个子目标的结果摘要（用于最终汇总）
    """

    goal: str
    subgoals: List[SubGoal] = field(default_factory=list)
    current_idx: int = 0
    replan_count: int = 0
    total_steps_used: int = 0
    completed_results: List[str] = field(default_factory=list)
    # L2 对象注册表：任务生命周期内的内存态，跨子目标/重试/重规划存活。
    # 不参与 to_dict/from_dict（不做 DB 持久化，见 OBJECT_REGISTRY_TASK 1.3/2.2）。
    object_registry: ObjectRegistry = field(default_factory=ObjectRegistry)

    # ── 序列化 ────────────────────────────────────────────────────

    def to_dict(self) -> Dict[str, Any]:
        return {
            "goal": self.goal,
            "subgoals": [sg.to_dict() for sg in self.subgoals],
            "current_idx": self.current_idx,
            "replan_count": self.replan_count,
            "total_steps_used": self.total_steps_used,
            "completed_results": self.completed_results,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TaskState":
        return cls(
            goal=data["goal"],
            subgoals=[SubGoal.from_dict(d) for d in data.get("subgoals", [])],
            current_idx=data.get("current_idx", 0),
            replan_count=data.get("replan_count", 0),
            total_steps_used=data.get("total_steps_used", 0),
            completed_results=data.get("completed_results", []),
        )


@dataclass
class ExecutionContext:
    """单次任务执行的不可序列化横切依赖。

    与 ``RuntimeContext``（进程级基础设施）区分：本对象承载**任务级**、
    **线程绑定**的运行时对象，随 ``run`` 调用创建，不跨任务共享。

    Attributes:
        on_progress: 实时进度回调（可为 None）
        current_world: 玩家当前所在世界（多世界适配默认操作世界）
        task_control: 协作式中断/干预/跳过控制（可为 None，表示无中断能力）
        observer: 任务执行观察器（事件持久化 + SSE + 指标）
    """

    on_progress: Optional[Callable[[str], None]] = None
    current_world: Optional[str] = None
    task_control: Optional["TaskControl"] = None
    observer: Optional["TaskObserver"] = None
    # L2 对象注册表引用：默认 None，由 Supervisor 在构建 TaskState 后挂接，
    # 经此暴露给 executor（触发点见 OBJECT_REGISTRY_TASK 6.1 挂载点）。
    object_registry: Optional[ObjectRegistry] = None
