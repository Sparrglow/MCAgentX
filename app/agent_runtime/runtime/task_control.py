"""TaskControl — 任务级控制信号容器，贯穿 Supervisor/Executor 执行链路。

设计原则：协作式中断（Cooperative Cancellation）
- 只在循环边界生效，不抢占 LLM 调用（openai SDK 同步阻塞无法取消）
- threading.Event 实现无锁中断信号
- queue.Queue 实现线程安全指令投递
- threading.Lock 保护快照读写

线程安全说明：
- Supervisor/Executor 是 Agent 内单例，被 ThreadPoolExecutor(max_workers=3) 复用
- 多个任务可能并发调用 supervisor.run() / executor.run()
- 因此 task_control 必须通过 run() 参数传递，不能存为实例属性
- 每个 task_control 实例绑定一个 task_id，任务间隔离

信号类型：
1. cancel — 取消整个任务（Supervisor/Executor 循环边界检查）
2. intervene — 追加自然语言指令（Supervisor 子目标边界检查，触发重规划）
3. skip — 跳过指定子目标（Supervisor 子目标边界检查）
4. snapshot — 实时状态快照（Supervisor 更新，API 读取）
"""

import copy
import queue
import threading
import time
from typing import Any, Dict, Optional


class TaskControl:
    """任务级控制信号容器。

    一个 TaskControl 实例对应一个运行中的任务，贯穿：
        Agent.run() → Supervisor.run() → Executor.run()

    所有方法线程安全，可被以下线程并发访问：
    - 任务执行线程（Supervisor/Executor 读取信号、更新快照）
    - FastAPI 请求线程（写入信号：cancel/intervene/skip，读取快照）

    Usage:
        tc = TaskControl("task-abc")

        # 外部线程：取消任务
        tc.cancel()

        # Supervisor 循环边界：
        if tc.is_cancelled():
            break

        # 外部线程：追加指令
        tc.intervene("改用红石方案")

        # Supervisor 子目标边界：
        instruction = tc.poll_intervention()
        if instruction:
            # 触发重规划...

        # Supervisor 更新快照（供追踪面板读取）
        tc.update_snapshot({"current_idx": 2, "total": 4, "subgoals": [...]})
    """

    def __init__(self, task_id: str):
        self.task_id = task_id

        # ── 中断信号（Event：无锁，set 后所有 is_set() 立即返回 True）──
        self._cancel_event = threading.Event()

        # ── 追加指令队列（Queue：线程安全 FIFO）──
        # maxsize 防止无限积压，满时 intervene() 阻塞
        self._interventions: "queue.Queue[str]" = queue.Queue(maxsize=32)

        # ── 跳过子目标集合（set + Lock 保护）──
        self._skip_subgoals: set = set()
        self._skip_lock = threading.Lock()

        # ── 实时状态快照（供追踪面板读取）──
        self._snapshot: Dict[str, Any] = {}
        self._snapshot_lock = threading.Lock()

        # ── 元信息 ──
        self._created_at = time.time()
        self._goal: Optional[str] = None

    # ── 元信息 ────────────────────────────────────────────────────

    def set_goal(self, goal: str) -> None:
        """记录任务目标（供快照展示）。"""
        self._goal = goal

    @property
    def goal(self) -> Optional[str]:
        return self._goal

    @property
    def created_at(self) -> float:
        return self._created_at

    # ── 中断信号 ──────────────────────────────────────────────────

    def cancel(self) -> None:
        """外部线程调用，设置取消信号。

        信号设置后不可撤销——取消是终态操作。
        Supervisor/Executor 在循环边界检测到后优雅退出。
        """
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        """Executor/Supervisor 循环中轮询（轻量，无锁）。"""
        return self._cancel_event.is_set()

    # ── 追加指令 ──────────────────────────────────────────────────

    def intervene(self, instruction: str) -> bool:
        """追加人工指令，触发 Supervisor 在下一个子目标边界重规划。

        指令在子目标边界生效（当前子目标会执行完毕），避免子目标状态不一致。

        Args:
            instruction: 自然语言指令（如"改用红石方案"、"增加照明"）

        Returns:
            True=投递成功，False=队列满（前端应提示稍后重试）
        """
        try:
            self._interventions.put_nowait(instruction)
            return True
        except queue.Full:
            return False

    def poll_intervention(self) -> Optional[str]:
        """Supervisor 在子目标切换时非阻塞检查。

        Returns:
            最早的未处理指令，无则 None
        """
        try:
            return self._interventions.get_nowait()
        except queue.Empty:
            return None

    def pending_interventions(self) -> int:
        """返回待处理指令数（供前端展示队列状态）。"""
        return self._interventions.qsize()

    # ── 跳过子目标 ────────────────────────────────────────────────

    def skip_subgoal(self, subgoal_idx: int) -> None:
        """标记跳过某个子目标（按 idx）。

        跳过的子目标在 Supervisor 循环中标记为 skipped 状态，
        不执行但不阻止后续子目标（依赖缺失风险由 LLM 自行处理）。
        """
        with self._skip_lock:
            self._skip_subgoals.add(subgoal_idx)

    def should_skip(self, subgoal_idx: int) -> bool:
        """Supervisor 检查子目标是否应跳过。"""
        with self._skip_lock:
            return subgoal_idx in self._skip_subgoals

    def get_skipped_indices(self) -> list:
        """返回所有已标记跳过的子目标 idx（快照展示用）。"""
        with self._skip_lock:
            return sorted(self._skip_subgoals)

    # ── 实时状态快照 ──────────────────────────────────────────────

    def update_snapshot(self, snapshot: Dict[str, Any]) -> None:
        """Supervisor 更新子目标树状态（供追踪面板读取）。

        快照频率：每次子目标状态变更时更新，不每步更新（避免锁竞争）。
        快照内容：
            {
                "goal": str,
                "current_idx": int,
                "total": int,
                "subgoals": [
                    {"idx": int, "desc": str, "status": str,
                     "retry": int, "steps_used": int, "max_steps": int}
                ],
                "updated_at": float
            }
        """
        snapshot = dict(snapshot)
        snapshot["updated_at"] = time.time()
        if self._goal and "goal" not in snapshot:
            snapshot["goal"] = self._goal
        with self._snapshot_lock:
            self._snapshot = snapshot

    def get_snapshot(self) -> Dict[str, Any]:
        """读取快照（深拷贝，避免调用方修改内部状态）。"""
        with self._snapshot_lock:
            return copy.deepcopy(self._snapshot)

    # ── 状态查询 ──────────────────────────────────────────────────

    def get_status(self) -> Dict[str, Any]:
        """返回控制信号综合状态（供 /api/metrics 或调试用）。"""
        snapshot = self.get_snapshot()
        return {
            "task_id": self.task_id,
            "goal": self._goal,
            "cancelled": self.is_cancelled(),
            "pending_interventions": self.pending_interventions(),
            "skipped_subgoals": self.get_skipped_indices(),
            "current_idx": snapshot.get("current_idx"),
            "total": snapshot.get("total"),
            "created_at": self._created_at,
            "updated_at": snapshot.get("updated_at"),
        }
