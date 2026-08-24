"""TaskObserver — 任务执行观察器。

统一封装任务执行过程中的三类观察行为：
1. 事件流持久化（task_events 表）+ SSE 实时推送（EventBus）
2. 工具/LLM 调用追踪（tool_traces / llm_traces 表）
3. 运行指标收集（AgentMetrics）

设计原则：
- 通过 task_id 是否为 None 决定持久化级别：
  - task_id=None（交互模式）：仅 on_progress 回调 + metrics，不持久化
  - task_id 非空（Web 模式）：完整持久化 + SSE 推送 + metrics
- 全局单例依赖：EventBus / AgentMetrics / TaskRepository 均为进程级单例，
  TaskObserver 仅持有引用，不管理生命周期
- 线程安全：所有底层组件（repo/EventBus/metrics）自身线程安全

Usage:
    # Web 模式（持久化）
    observer = TaskObserver(task_id="abc123", on_progress=print)
    observer.emit("subgoal_start", "执行子目标 1/3: 建造地基")
    observer.record_tool_call(subgoal_id=1, step=1, tool_name="fill", ...)

    # 交互模式（不持久化）
    observer = TaskObserver(on_progress=print)
    observer.emit("log", "开始执行")  # 仅调用 on_progress + metrics
"""

import time
from typing import Any, Dict, Optional

from .event_bus import get_event_bus
from .metrics import get_metrics


class TaskObserver:
    """任务执行观察器。

    贯穿 Supervisor → Executor 执行链路，统一处理事件/追踪/指标。
    """

    def __init__(
        self,
        task_id: Optional[str] = None,
        on_progress: Optional[Any] = None,
    ):
        self.task_id = task_id
        self._on_progress = on_progress
        self._bus = get_event_bus()
        self._metrics = get_metrics()
        # task_id 非空时获取 repo 单例（可能因 DB 未初始化失败，降级为 None）
        self._repo = None
        if task_id:
            try:
                from ..storage import get_repository
                self._repo = get_repository()
            except Exception:
                pass

    @property
    def active(self) -> bool:
        """是否启用持久化（task_id 非空且 repo 可用）。"""
        return self._repo is not None

    # ── 事件流 ────────────────────────────────────────────────────

    def emit(
        self,
        event_type: str,
        message: str = "",
        **payload: Any,
    ) -> None:
        """发送事件：on_progress 回调 + 持久化 + SSE 推送。

        三步顺序：
        1. on_progress(message) — 同步回调（打印日志等）
        2. repo.append_event() — 持久化到 task_events 表，返回 seq
        3. bus.publish() — 跨线程推送到 SSE 订阅者

        Args:
            event_type: 事件类型（log/subgoal_start/subgoal_status/tool_call/
                        llm_call/replan/intervene/cancel/skip）
            message: 可读消息（同时作为 on_progress 的参数）
            **payload: 结构化数据（合并到事件 payload 中）
        """
        if self._on_progress and message:
            self._on_progress(message)

        if not self._repo or not self.task_id:
            return

        data: Dict[str, Any] = dict(payload) if payload else {}
        if message:
            data["message"] = message

        seq = self._repo.append_event(self.task_id, event_type, data)
        self._bus.publish(self.task_id, {
            "seq": seq,
            "type": event_type,
            "timestamp": time.time(),
            "message": message,
            "payload": data,
        })

    # ── 工具调用追踪 ──────────────────────────────────────────────

    def record_tool_call(
        self,
        subgoal_id: Optional[int],
        step: int,
        tool_name: str,
        args: Dict[str, Any],
        result: str,
        duration_ms: int = 0,
        world: Optional[str] = None,
    ) -> None:
        """记录工具调用追踪 + 指标。

        持久化到 tool_traces 表（result 截断到 4KB），
        同时递增 AgentMetrics 的 total_tool_calls 计数器。
        """
        self._metrics.record_tool_call()
        if self._repo and self.task_id:
            self._repo.record_tool_call(
                self.task_id, subgoal_id, step, tool_name,
                args, result, duration_ms, world,
            )

    # ── LLM 调用追踪 ─────────────────────────────────────────────

    def record_llm_call(
        self,
        subgoal_id: Optional[int],
        step: int,
        phase: str,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        duration_ms: int = 0,
        has_tool_calls: bool = False,
        response_summary: str = "",
    ) -> None:
        """记录 LLM 调用追踪 + 指标。

        持久化到 llm_traces 表（response_summary 截断到 500 字符），
        同时递增 AgentMetrics 的 total_llm_calls / total_tokens。
        """
        self._metrics.record_llm_call(prompt_tokens, completion_tokens)
        if self._repo and self.task_id:
            self._repo.record_llm_call(
                self.task_id, subgoal_id, step, phase,
                prompt_tokens, completion_tokens, duration_ms,
                has_tool_calls, response_summary,
            )

    # ── 子目标 CRUD（Supervisor 专用）─────────────────────────────

    def create_subgoal(
        self,
        idx: int,
        description: str,
        subgoal_type: str,
        max_steps: int,
    ) -> Optional[int]:
        """在 DB 中创建子目标记录，返回自增 id（未持久化时返回 None）。"""
        if not self._repo or not self.task_id:
            return None
        return self._repo.create_subgoal(
            self.task_id, idx, description, subgoal_type, max_steps,
        )

    def update_subgoal_status(
        self,
        subgoal_id: Optional[int],
        status: str,
        result: Optional[str] = None,
        steps_used: Optional[int] = None,
        retry_count: Optional[int] = None,
        failure_feedback: Optional[str] = None,
    ) -> None:
        """更新子目标状态（subgoal_id 为 None 时空操作）。"""
        if not self._repo or not self.task_id or subgoal_id is None:
            return
        self._repo.update_subgoal_status(
            subgoal_id, status, result, steps_used,
            retry_count, failure_feedback,
        )

    # ── 任务指标 ──────────────────────────────────────────────────

    def update_task_metrics(self, **metrics: Any) -> None:
        """更新任务运行指标（total_steps/replan_count 等）。"""
        if self._repo and self.task_id:
            self._repo.update_task_metrics(self.task_id, **metrics)

    def record_replan(self) -> None:
        """记录重规划（metrics + 可扩展为持久化事件）。"""
        self._metrics.record_replan()

    def record_task_start(self) -> None:
        """记录任务开始（metrics）。"""
        self._metrics.record_task_start()

    def record_error(self) -> None:
        """记录任务异常（metrics）。"""
        self._metrics.record_error()

    def record_task_duration(
        self,
        duration_seconds: float,
        status: str,
    ) -> None:
        """记录任务耗时（metrics）。"""
        self._metrics.record_task_duration(
            self.task_id or "unknown", duration_seconds, status,
        )
