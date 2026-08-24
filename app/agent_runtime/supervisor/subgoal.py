"""SubGoal — pure data structure for plan decomposition.

The Supervisor decomposes a natural-language goal into a list of SubGoals.
Each SubGoal is executed by the Executor; completion is judged by the
Supervisor from the execution feedback (the last tool result carrying a
[成功]/[失败] marker).
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Any, List, Optional


class SubGoalType(str, Enum):
    """子目标场景类型，决定工具组暴露与知识注入。

    - build: 建造类任务（盖房、修路、装饰）
    - search: 搜索类任务（找方块、定位结构内部）→ 使用 STRATEGY 策略工具
    - locate: 定位类任务（locate structure 命令）
    - command: 命令密集型任务（计分板、NBT、execute 子命令）
    - general: 通用任务（默认）

    基础三组（OBSERVATION + ACTION + STRATEGY）对所有类型暴露；
    原 COMMAND 组已并入 ACTION（Phase 4）。
    """
    BUILD = "build"
    SEARCH = "search"
    LOCATE = "locate"
    COMMAND = "command"
    GENERAL = "general"


@dataclass
class SubGoal:
    """A single sub-goal produced by the Supervisor's decomposition.

    The Supervisor decomposes the user's goal into an ordered list of SubGoals.
    Each SubGoal is executed by the Executor; completion is judged by the
    Supervisor from the execution feedback (工具结果 [成功]/[失败] 标记)。

    Attributes:
        id: Unique identifier, e.g. "sg-1"
        description: Natural language description for the LLM
        max_steps: Maximum LLM iterations for this sub-goal
        strategy_hint: Suggested strategy name, e.g. "spiral_search"
        subgoal_type: 场景类型，决定工具组与知识注入（由 Supervisor 推断）
        retry_count: Number of retries already attempted
        max_retries: Maximum retries before escalating to replan
        status: Current status (pending/running/completed/failed)
        result: Execution result text
        failure_feedback: 失败复盘文本，重试时注入 Executor prompt（空字符串表示无）
        step_history: Record of tool calls，供 Supervisor 提取执行反馈判定成功/失败
        db_id: 数据库自增 ID（持久化时由 TaskRepository.create_subgoal 填充，
               未持久化时为 None；Executor 通过此值关联 tool_traces/llm_traces）
        steps_used: 实际消耗的步数（Executor 执行后更新，初始为 0）
    """
    id: str
    description: str
    max_steps: int = 12
    strategy_hint: Optional[str] = None
    subgoal_type: SubGoalType = SubGoalType.GENERAL
    retry_count: int = 0
    max_retries: int = 2
    status: str = "pending"
    result: Optional[str] = None
    failure_feedback: str = ""
    step_history: List[Dict[str, Any]] = field(default_factory=list)
    db_id: Optional[int] = None
    steps_used: int = 0

    # ── 序列化（检查点/恢复用）───────────────────────────────────

    def to_dict(self) -> Dict[str, Any]:
        """序列化为纯 JSON 可表示字典（不含不可序列化引用）。"""
        return {
            "id": self.id,
            "description": self.description,
            "max_steps": self.max_steps,
            "strategy_hint": self.strategy_hint,
            "subgoal_type": self.subgoal_type.value,
            "retry_count": self.retry_count,
            "max_retries": self.max_retries,
            "status": self.status,
            "result": self.result,
            "failure_feedback": self.failure_feedback,
            "step_history": self.step_history,
            "db_id": self.db_id,
            "steps_used": self.steps_used,
        }

    @staticmethod
    def _coerce_subgoal_type(value: Any) -> "SubGoalType":
        """将任意值安全转换为 SubGoalType，未知/损坏值回退到 GENERAL。"""
        if isinstance(value, SubGoalType):
            return value
        try:
            return SubGoalType(value)
        except (ValueError, TypeError):
            return SubGoalType.GENERAL

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SubGoal":
        """从字典还原 SubGoal（与 to_dict 互逆）。

        对损坏/未知的 subgoal_type 做降级兜底，避免单个字段异常阻断整个检查点恢复。
        """
        return cls(
            id=data["id"],
            description=data["description"],
            max_steps=data.get("max_steps", 12),
            strategy_hint=data.get("strategy_hint"),
            subgoal_type=cls._coerce_subgoal_type(data.get("subgoal_type", "general")),
            retry_count=data.get("retry_count", 0),
            max_retries=data.get("max_retries", 2),
            status=data.get("status", "pending"),
            result=data.get("result"),
            failure_feedback=data.get("failure_feedback", ""),
            step_history=data.get("step_history", []),
            db_id=data.get("db_id"),
            steps_used=data.get("steps_used", 0),
        )
