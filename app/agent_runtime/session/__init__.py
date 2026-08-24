"""Session 模块 — 任务级隔离的会话外壳。

- Turn: 单次目标执行的状态容器（id + 控制信号 + 观察器）
- Session: 持久化会话外壳（连接/UI 入口；短期记忆按任务瞬时创建，不跨 Turn 共享）
"""

from .turn import Turn
from .session import Session

__all__ = ["Turn", "Session"]
