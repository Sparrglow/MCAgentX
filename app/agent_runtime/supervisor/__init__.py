"""Supervisor module — task decomposition and sub-goal scheduling.

Provides:
- Supervisor: Decomposes goals, schedules sub-goals, handles replanning
- SubGoal: Sub-goal data class（完成与否由执行反馈判定，无机械验证条件）
- SubGoalType: 子目标场景类型枚举（决定工具组与知识注入）

Supervisor 通过模块级 __getattr__ 懒加载，避免 tools/groups.py 导入
SubGoalType 时触发 supervisor → executor → tools 的循环依赖。
"""

from .subgoal import SubGoal, SubGoalType

__all__ = ["Supervisor", "SubGoal", "SubGoalType"]


def __getattr__(name: str):
    """懒加载 Supervisor，断开 tools → supervisor → executor 循环依赖。"""
    if name == "Supervisor":
        from .supervisor import Supervisor as _Sup
        return _Sup
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")