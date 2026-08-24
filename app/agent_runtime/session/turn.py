"""Turn — 单次目标执行容器。

Turn 封装了一次 send_message() 的执行上下文：
- TaskControl：中断/干预/跳过信号
- TaskObserver：事件持久化 + SSE + 指标
- 执行状态：running → completed/failed/cancelled

Turn 不持有执行逻辑，仅作为状态容器传递给 Supervisor。
"""

import time
import uuid
from dataclasses import dataclass, field
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from ..runtime.task_control import TaskControl
    from ..runtime.observer import TaskObserver


@dataclass
class Turn:
    """单次目标执行的完整生命周期记录。

    每次 Session.send_message() 创建一个 Turn 实例。
    Turn 结束时 status 变为 completed/failed/cancelled，
    Session 回到 idle 状态。
    """

    turn_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    goal: str = ""
    status: str = "running"          # running | completed | failed | cancelled
    result: Optional[str] = None
    started_at: float = field(default_factory=time.time)
    finished_at: Optional[float] = None

    # 外部注入的执行控制（Web 模式下由 API 层预创建并注册到全局表）
    task_control: Optional["TaskControl"] = None
    observer: Optional["TaskObserver"] = None

    def finish(self, status: str, result: str = "") -> None:
        """标记 Turn 完成。"""
        self.status = status
        self.result = result
        self.finished_at = time.time()
