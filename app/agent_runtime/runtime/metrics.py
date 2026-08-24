"""AgentMetrics — Agent 运行指标收集器，线程安全。

埋点位置（通过依赖注入，非硬编码）：
- total_tasks：Agent.run() 开始时 +1
- total_llm_calls：LLMClient.chat_with_tools() 返回后 +1
- total_tool_calls：ToolRegistry.execute() 返回后 +1
- total_tokens：LLMClient.chat_with_tools() 解析 response.usage
- total_replans：Supervisor.run() 重规划分支 +1
- total_errors：Agent.run() 异常 +1

设计：
- 依赖注入：LLMClient/ToolRegistry 通过构造函数接收 metrics（可选）
- 线程安全：threading.Lock 保护所有计数器
- 轻量：increment() 是 O(1) 加锁操作，不影响热路径性能
- 可扩展：record_task_duration() 等定时指标通过 list 存储（限制上限）

不持久化：指标仅内存，重启清零。
如需跨重启统计，可后续持久化到 tasks.db 的 metadata 表（低优先级）。
"""

import threading
import time
from typing import Any, Dict, List


# 定时指标的历史记录上限（防止内存膨胀）
_DURATION_HISTORY_LIMIT = 100


class AgentMetrics:
    """Agent 运行指标收集器。

    Usage:
        metrics = AgentMetrics()

        # 埋点（任意线程）
        metrics.increment("total_llm_calls")
        metrics.increment("total_tokens", 1523)

        # 读取快照（API 端点）
        snapshot = metrics.snapshot()
        # {"total_tasks": 5, "total_llm_calls": 42, ...}
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._data: Dict[str, Any] = {
            "total_tasks": 0,
            "total_llm_calls": 0,
            "total_tool_calls": 0,
            "total_tokens": 0,
            "total_replans": 0,
            "total_errors": 0,
            "started_at": time.time(),
        }
        # 任务耗时历史（按完成时间正序）
        self._task_durations: List[Dict[str, Any]] = []

    def increment(self, key: str, count: int = 1) -> None:
        """原子递增计数器。

        Args:
            key: 计数器键名（total_tasks/total_llm_calls/...）
            count: 递增量（默认 1，token 统计可能 >1）
        """
        with self._lock:
            self._data[key] = self._data.get(key, 0) + count

    def record_task_duration(
        self,
        task_id: str,
        duration_seconds: float,
        status: str,
    ) -> None:
        """记录任务耗时（供仪表盘展示趋势）。

        Args:
            task_id: 任务 ID
            duration_seconds: 总耗时（秒）
            status: 最终状态（completed/failed/cancelled）
        """
        with self._lock:
            self._task_durations.append({
                "task_id": task_id,
                "duration": round(duration_seconds, 2),
                "status": status,
                "timestamp": time.time(),
            })
            # 限制历史长度
            if len(self._task_durations) > _DURATION_HISTORY_LIMIT:
                self._task_durations = self._task_durations[-_DURATION_HISTORY_LIMIT:]

    def snapshot(self) -> Dict[str, Any]:
        """返回指标快照（深拷贝，调用方修改不影响内部状态）。

        包含：
        - 累计计数器（total_tasks/total_llm_calls/...）
        - 运行时长（uptime_seconds）
        - 任务耗时历史（task_durations）
        """
        with self._lock:
            data = dict(self._data)
            durations = list(self._task_durations)
        data["uptime_seconds"] = int(time.time() - data["started_at"])
        data["task_durations"] = durations
        return data

    def reset(self) -> None:
        """重置所有指标（调试用，生产环境不调用）。"""
        with self._lock:
            self._data = {
                "total_tasks": 0,
                "total_llm_calls": 0,
                "total_tool_calls": 0,
                "total_tokens": 0,
                "total_replans": 0,
                "total_errors": 0,
                "started_at": time.time(),
            }
            self._task_durations.clear()

    # ── 便捷方法（语义化埋点，避免散落的 magic string）──

    def record_task_start(self) -> None:
        """任务开始时调用。"""
        self.increment("total_tasks")

    def record_llm_call(
        self,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
    ) -> None:
        """LLM 调用完成时记录。

        Args:
            prompt_tokens: 输入 token 数
            completion_tokens: 输出 token 数
        """
        self.increment("total_llm_calls")
        total = prompt_tokens + completion_tokens
        if total > 0:
            self.increment("total_tokens", total)

    def record_tool_call(self) -> None:
        """工具调用完成时记录。"""
        self.increment("total_tool_calls")

    def record_replan(self) -> None:
        """Supervisor 触发重规划时记录。"""
        self.increment("total_replans")

    def record_error(self) -> None:
        """任务执行异常时记录。"""
        self.increment("total_errors")


# ── 全局单例 ──────────────────────────────────────────────────────

_metrics: AgentMetrics = AgentMetrics()


def get_metrics() -> AgentMetrics:
    """获取全局 AgentMetrics 单例。

    LLMClient/ToolRegistry/Agent 通过此函数获取单例进行埋点，
    无需通过构造函数注入（降低耦合）。
    """
    return _metrics


def reset_metrics() -> None:
    """重置全局指标（测试用）。"""
    _metrics.reset()
