"""Supervisor — task decomposition, sub-goal scheduling, and replanning.

The Supervisor is the top-level orchestrator:
1. Decompose the user's goal into SubGoals (via one LLM call)
2. Schedule each SubGoal to the Executor
3. Check completion via 执行反馈（从 step_history 提取带成功/失败标记的工具结果）
4. Handle failures with escalating replanning:
   - Level 1: Retry with failure feedback（Executor 接收失败原因，更换策略）
   - Level 2: Full replan（LLM 重新分解，保留未执行子目标）
   - Level 3: Give up (return failure with partial results)
"""

import json
from dataclasses import dataclass
from typing import List, Optional, Callable, Tuple, TYPE_CHECKING

from ..executor.executor import Executor
from ..prompts.system import SUPERVISOR_DECOMPOSE_SYSTEM, SUPERVISOR_DECOMPOSE_USER

import re as _re

from ..utils.errors import is_fatal_llm_error
from .subgoal import SubGoal, SubGoalType
from .routing import (
    infer_subgoal_type,
    build_fallback_subgoals,
    get_failure_instruction,
)
from .state import TaskState, ExecutionContext

if TYPE_CHECKING:
    from ..runtime.context import RuntimeContext
    from ..runtime.task_control import TaskControl
    from ..runtime.observer import TaskObserver
    from ..memory.short_term import ShortTermMemory


# 成功标记：工具返回结果中包含这些关键词即判定为命令成功
# _fmt_result → "[成功] ..." / "[失败] ..."
_SUCCESS_MARKERS = ("[成功]", "[完成]", "✅", "Successfully")


# 明确的失败标记：工具返回结果中包含这些关键词则判定为失败
# 注意：不包含 "No blocks were filled"——fill air 清理空区域时该提示是正常成功，
# 判错会让 LLM 误以为清理失败而陷入重试/重规划死循环。
_FAILURE_MARKERS = ("[失败]", "无法执行", "执行失败")


# Executor 非正常中止标记：子目标执行被「循环检测 / 步数耗尽 / 空响应 /
# 取消 / 致命错误」截断时的 final_result 特征。这类执行不能判定为成功，
# 否则会把「被截断的半成品」误判为已完成。
_EXECUTOR_ABORT_MARKERS = (
    "循环检测",
    "步数耗尽",
    "提前退出",
    "连续返回空响应",
    "任务已取消",
    "FATAL:",
    "LLM 调用失败",
)




@dataclass
class RunResult:
    """Supervisor 运行结果：结构化成功/失败判定 + 人读摘要。

    取代「返回纯文本 summary」的做法，让调用方（Session）能可靠判断
    任务真实状态，而不是靠文本关键词或「是否取消」来推断。
    """
    summary: str
    success: bool
    cancelled: bool


class Supervisor:
    """Task decomposition and sub-goal scheduling.

    Usage:
        supervisor = Supervisor(ctx, short_term, executor)
        result = supervisor.run("传送玩家到末地传送门", on_progress=callback)
    """

    def __init__(
        self,
        ctx: "RuntimeContext",
        short_term: "ShortTermMemory",
        executor: Executor,
    ):
        self._ctx = ctx
        self._short_term = short_term
        self._executor = executor
        self._max_replans = 2  # Maximum full replans before giving up

    # ── Main Entry ─────────────────────────────────────────────────

    def run(
        self,
        goal: str,
        max_total_steps: int = 50,
        on_progress: Optional[Callable[[str], None]] = None,
        current_world: Optional[str] = None,
        task_control: Optional["TaskControl"] = None,
        observer: Optional["TaskObserver"] = None,
    ) -> RunResult:
        """Execute the full task: decompose → execute sub-goals → return result.

        Args:
            goal: Natural language goal
            max_total_steps: Total step budget across all sub-goals
            on_progress: Optional callback for progress updates
            current_world: 玩家当前所在世界，作为工具默认操作世界（多世界适配）
            task_control: 任务级控制信号（中断/干预/跳过/快照），None 时无中断能力
            observer: 任务执行观察器（事件持久化+SSE+指标+追踪），None 时仅 on_progress

        Returns:
            RunResult（summary + success + cancelled）
        """
        # observer 缺省时创建轻量实例（CLI/交互模式，无持久化追踪）
        if observer is None:
            from ..runtime.observer import TaskObserver
            observer = TaskObserver(on_progress=on_progress)

        if task_control:
            task_control.set_goal(goal)

        ctx = ExecutionContext(
            on_progress=on_progress,
            current_world=current_world,
            task_control=task_control,
            observer=observer,
        )
        state = self._build_initial_state(goal, ctx)
        ctx.object_registry = state.object_registry

        self._persist_subgoals(ctx.observer, state.subgoals, start_idx=0)
        self._update_snapshot(ctx.task_control, state.subgoals, state.current_idx, goal)
        self._save_checkpoint(state, ctx)

        return self._run_loop(state, ctx, max_total_steps)

    def resume(
        self,
        task_id: str,
        max_total_steps: int = 50,
        on_progress: Optional[Callable[[str], None]] = None,
        current_world: Optional[str] = None,
        task_control: Optional["TaskControl"] = None,
        observer: Optional["TaskObserver"] = None,
    ) -> RunResult:
        """从子目标级检查点恢复未完成任务（从下一个未完成子目标继续）。

        与 run() 的区别：goal/subgoals 来自 task_checkpoints 表，不重新分解。
        恢复粒度是子目标级——中断的子目标会从头重做，不做 step 级续传。

        Args:
            task_id: 待恢复的任务 ID（对应 task_checkpoints 主键）
            其余参数同 run()

        Returns:
            RunResult（summary + success + cancelled）

        Raises:
            ValueError: 无对应检查点（任务不存在或已完成/未开启检查点）
        """
        if observer is None:
            from ..runtime.observer import TaskObserver
            observer = TaskObserver(task_id=task_id, on_progress=on_progress)

        state = self._load_checkpoint(task_id)
        if state is None:
            raise ValueError(f"任务 {task_id} 无可用检查点，无法恢复")

        if task_control:
            task_control.set_goal(state.goal)

        ctx = ExecutionContext(
            on_progress=on_progress,
            current_world=current_world,
            task_control=task_control,
            observer=observer,
        )
        ctx.object_registry = state.object_registry
        observer.emit(
            "log",
            f"[Supervisor] 从检查点恢复任务: {state.goal} "
            f"(子目标 {state.current_idx + 1}/{len(state.subgoals)})",
        )
        return self._run_loop(state, ctx, max_total_steps)

    # ── Phase: Decompose ───────────────────────────────────────────

    def _build_initial_state(self, goal: str, ctx: "ExecutionContext") -> "TaskState":
        """分解节点：LLM 分解失败时用场景路由表兜底，产出初始 TaskState。"""
        ctx.observer.emit("log", f"[Supervisor] 分解目标: {goal}")

        subgoals = self._decompose(goal)
        if not subgoals:
            subgoals = build_fallback_subgoals(goal, infer_subgoal_type(goal))

        ctx.observer.emit(
            "log",
            f"[Supervisor] 分解为 {len(subgoals)} 个子目标: "
            + " → ".join(sg.description[:30] for sg in subgoals),
        )
        return TaskState(goal=goal, subgoals=subgoals)

    # ── Phase: Orchestration Loop ──────────────────────────────────

    def _run_loop(
        self,
        state: "TaskState",
        ctx: "ExecutionContext",
        max_total_steps: int,
    ) -> str:
        """编排节点：顺序调度子目标，处理跳过/中断/干预/重试/重规划。

        只负责"何时执行哪个节点"，具体行为委托给阶段函数：
        - _execute_subgoal：dispatch + check
        - _handle_failure：retry / replan / give up
        - _replan_for_intervention：人工指令触发的局部重规划
        """
        observer = ctx.observer
        task_control = ctx.task_control

        while state.current_idx < len(state.subgoals):
            idx = state.current_idx
            sg = state.subgoals[idx]

            # 子目标边界写入检查点：崩溃后从当前未完成子目标恢复
            self._save_checkpoint(state, ctx)

            # ── 中断检查（循环边界）──
            if task_control and task_control.is_cancelled():
                observer.emit(
                    "cancel",
                    f"[Supervisor] 任务已取消（子目标 {idx + 1} 执行前）",
                )
                state.completed_results.append("✗ 任务已取消")
                break

            # ── 跳过子目标检查 ──
            if task_control and task_control.should_skip(idx):
                sg.status = "skipped"
                observer.update_subgoal_status(sg.db_id, "skipped")
                observer.emit(
                    "skip",
                    f"[Supervisor] 跳过子目标 {idx + 1}: {sg.description}",
                    subgoal_idx=idx,
                )
                state.completed_results.append(f"⊘ {sg.description}: 已跳过（人工干预）")
                state.current_idx += 1
                self._update_snapshot(task_control, state.subgoals, state.current_idx, state.goal)
                continue

            # ── 追加指令检查（子目标边界，触发局部重规划）──
            if task_control:
                intervention = task_control.poll_intervention()
                if intervention:
                    self._replan_for_intervention(state, ctx, intervention)
                    # 重规划后回到同一 idx 重新调度（可能已替换当前子目标）
                    continue

            # Check total step budget
            if state.total_steps_used >= max_total_steps:
                state.completed_results.append(
                    f"✗ {sg.description}: 总步数已用尽 "
                    f"({state.total_steps_used}/{max_total_steps})"
                )
                observer.update_subgoal_status(
                    sg.db_id, "failed", failure_feedback="总步数耗尽"
                )
                break

            # ── 执行节点：dispatch + check ──
            remaining = max_total_steps - state.total_steps_used
            passed, reason = self._execute_subgoal(state, ctx, idx, remaining)
            if passed:
                continue  # _execute_subgoal 已推进 current_idx

            # ── 失败处理节点 ──
            if self._handle_failure(state, ctx, idx, reason) == "break":
                break
            # "retry" / "replan" 均不推进 idx，回到同一位置重新调度

        # 3. Build final summary
        observer.update_task_metrics(
            total_steps=state.total_steps_used,
            replan_count=state.replan_count,
        )
        # 全部子目标处理完毕 → 清理检查点，避免陈旧检查点被误恢复
        if state.current_idx >= len(state.subgoals):
            self._delete_checkpoint(ctx.observer.task_id)

        # 任务真实状态判定：成功 = 所有子目标均 completed（无失败/未完成）
        cancelled = bool(task_control and task_control.is_cancelled())
        success = (
            not cancelled
            and state.current_idx >= len(state.subgoals)
            and all(sg.status == "completed" for sg in state.subgoals)
        )

        if cancelled:
            headline = f"任务已取消: {state.goal}\n"
        elif success:
            headline = f"任务完成: {state.goal}\n"
        else:
            headline = f"任务失败: {state.goal}\n"

        summary_parts = [headline]
        summary_parts.extend(state.completed_results)
        return RunResult(
            summary="\n".join(summary_parts),
            success=success,
            cancelled=cancelled,
        )

    # ── Phase: Dispatch + Check ────────────────────────────────────

    def _execute_subgoal(
        self,
        state: "TaskState",
        ctx: "ExecutionContext",
        idx: int,
        remaining: int,
    ) -> Tuple[bool, str]:
        """执行节点：运行单个子目标并判定完成。返回 (passed, reason)。

        成功时推进 state.current_idx，失败时不推进（交由失败处理节点决定）。
        """
        sg = state.subgoals[idx]
        observer = ctx.observer
        task_control = ctx.task_control

        sg.max_steps = min(sg.max_steps, remaining)
        sg.status = "running"
        # 清空 step_history（重试时也需清空，避免上次历史污染本次判定）
        sg.step_history = []
        observer.update_subgoal_status(sg.db_id, "running")

        observer.emit(
            "subgoal_start",
            f"[Supervisor] 执行子目标 {idx + 1}/{len(state.subgoals)}: {sg.description}",
            subgoal_idx=idx,
            subgoal_desc=sg.description,
            total=len(state.subgoals),
        )
        self._update_snapshot(task_control, state.subgoals, idx, state.goal)

        result = self._executor.run(
            sg,
            on_progress=ctx.on_progress,
            current_world=ctx.current_world,
            task_control=task_control,
            observer=observer,
            subgoal_id=sg.db_id,
            object_registry=ctx.object_registry,
        )
        sg.result = result
        state.total_steps_used += sg.steps_used

        passed, reason = self._judge_completion(sg, result)

        if passed:
            sg.status = "completed"
            observer.update_subgoal_status(
                sg.db_id, "completed", result=reason, steps_used=sg.steps_used
            )
            observer.emit(
                "subgoal_status",
                f"[Supervisor] ✓ 子目标 {idx + 1} 完成: {reason}",
                subgoal_idx=idx,
                status="completed",
            )
            state.completed_results.append(f"✓ {sg.description}: {reason}")
            state.current_idx += 1
            self._update_snapshot(task_control, state.subgoals, state.current_idx, state.goal)

        return passed, reason

    # ── Phase: Failure Handling ────────────────────────────────────

    def _handle_failure(
        self,
        state: "TaskState",
        ctx: "ExecutionContext",
        idx: int,
        reason: str,
    ) -> str:
        """失败处理节点：致命错误终止 / 带反馈重试 / 升级重规划。

        Returns:
            "retry"（同 idx 重试）| "replan"（同 idx 换新子目标）| "break"（终止）
        """
        sg = state.subgoals[idx]
        observer = ctx.observer

        sg.status = "failed"

        # 致命 LLM 错误（403/401/欠费等）不可恢复，直接终止
        if is_fatal_llm_error(reason) or is_fatal_llm_error(sg.result or ""):
            observer.update_subgoal_status(sg.db_id, "failed", failure_feedback=reason)
            observer.emit(
                "subgoal_status",
                f"[Supervisor] ✗ LLM 致命错误，终止任务: {reason[:120]}",
                subgoal_idx=idx,
                status="failed",
            )
            state.completed_results.append(
                f"✗ {sg.description}: LLM 致命错误 (不可恢复)"
            )
            return "break"

        sg.retry_count += 1

        if sg.retry_count <= sg.max_retries:
            sg.failure_feedback = self._build_failure_feedback(
                sg, sg.result or "", reason, state.object_registry
            )
            observer.update_subgoal_status(
                sg.db_id, "failed",
                failure_feedback=sg.failure_feedback,
                retry_count=sg.retry_count,
            )
            observer.emit(
                "subgoal_status",
                f"[Supervisor] 子目标失败，带反馈重试 "
                f"({sg.retry_count}/{sg.max_retries}): {reason}",
                subgoal_idx=idx,
                status="failed",
                retry=sg.retry_count,
            )
            sg.max_steps = min(int(sg.max_steps * 1.5), 20)
            return "retry"

        # Max retries exceeded — escalate to replan
        state.replan_count += 1
        observer.record_replan()

        if state.replan_count > self._max_replans:
            observer.update_subgoal_status(sg.db_id, "failed", failure_feedback=reason)
            observer.emit(
                "subgoal_status",
                f"[Supervisor] ✗ 子目标 {idx + 1} 失败 (已达最大重规划次数): {reason}",
                subgoal_idx=idx,
                status="failed",
            )
            state.completed_results.append(
                f"✗ {sg.description}: {reason} (已达最大重规划次数)"
            )
            return "break"

        observer.emit(
            "replan",
            f"[Supervisor] 触发重规划 ({state.replan_count}/{self._max_replans})",
            replan_count=state.replan_count,
        )

        # Replan: re-decompose remaining goals
        # 6.3 重规划注入点：拼入对象清单 + 复用指令（同一 summary 渲染器）。
        registry_section = ""
        if state.object_registry is not None:
            registry_section = state.object_registry.injection_message(reuse_objects=True)

        replan_goal = (
            f"原目标: {state.goal}\n"
            f"当前卡住的子目标: {sg.description}\n"
            f"失败原因: {reason[:200]}\n"
            + (f"{registry_section}\n" if registry_section else "")
            + f"请重新规划，生成 1-2 个可以突破该卡点的子目标。"
        )
        # 重规划是同步 LLM 长调用（最多 3 次尝试），期间取消信号不生效，
        # 调用前先检查，已取消则直接终止，避免用户等完整个重规划窗口。
        if ctx.task_control and ctx.task_control.is_cancelled():
            observer.emit(
                "cancel",
                "[Supervisor] 任务已取消（重规划前）",
            )
            state.completed_results.append(f"✗ 任务已取消（重规划前）")
            return "break"
        new_subgoals = self._decompose(replan_goal)
        if not new_subgoals:
            new_subgoals = build_fallback_subgoals(sg.description, sg.subgoal_type)
            observer.emit(
                "log",
                f"[Supervisor] 重规划 LLM 空响应，使用模板兜底: "
                f"{len(new_subgoals)} 个子目标",
            )

        observer.update_subgoal_status(sg.db_id, "failed", failure_feedback=reason)
        self._replace_subgoals_at(state, ctx, idx, new_subgoals)
        return "replan"

    # ── Phase: Intervention Replan ─────────────────────────────────

    def _replan_for_intervention(
        self,
        state: "TaskState",
        ctx: "ExecutionContext",
        instruction: str,
    ) -> None:
        """干预节点：在子目标边界响应人工追加指令，触发局部重规划。"""
        observer = ctx.observer
        idx = state.current_idx

        observer.emit(
            "intervene",
            f"[Supervisor] 收到干预指令: {instruction}",
            instruction=instruction,
        )

        state.replan_count += 1
        if state.replan_count > self._max_replans:
            observer.emit(
                "log",
                f"[Supervisor] 干预触发重规划但已达上限 ({self._max_replans})",
            )
            return

        observer.record_replan()
        # 干预重规划同样是同步 LLM 长调用，调用前检查取消，立即放行终止。
        if ctx.task_control and ctx.task_control.is_cancelled():
            observer.emit("cancel", "[Supervisor] 任务已取消（干预重规划前）")
            return
        new_subgoals = self._decompose(
            f"原目标: {state.goal}\n"
            f"追加指令: {instruction}\n"
            f"请调整后续子目标（1-2 个即可）。"
        )
        if new_subgoals:
            self._replace_subgoals_at(state, ctx, idx, new_subgoals)
            observer.emit(
                "replan",
                f"[Supervisor] 干预重规划: {len(new_subgoals)} 个新子目标",
                replan_count=state.replan_count,
            )

    def _replace_subgoals_at(
        self,
        state: "TaskState",
        ctx: "ExecutionContext",
        idx: int,
        new_subgoals: List[SubGoal],
    ) -> None:
        """将 idx 处及之后的原始子目标替换为新子目标（保留 idx 之前已完成部分）。"""
        remaining_original = state.subgoals[idx + 1:]
        self._persist_subgoals(ctx.observer, new_subgoals, start_idx=idx)
        state.subgoals = state.subgoals[:idx] + new_subgoals + remaining_original
        self._update_snapshot(ctx.task_control, state.subgoals, idx, state.goal)

    # ── Checkpoint Persistence ─────────────────────────────────────

    def _save_checkpoint(self, state: "TaskState", ctx: "ExecutionContext") -> None:
        """将当前 TaskState 写入检查点（仅 Web 模式，task_id 非空）。"""
        repo = self._ctx.task_repository
        task_id = ctx.observer.task_id
        if not repo or not task_id:
            return
        try:
            repo.save_checkpoint(task_id, state.to_dict())
        except Exception as e:
            print(f"[Supervisor] 检查点写入失败: {e}")

    def _load_checkpoint(self, task_id: str) -> Optional["TaskState"]:
        """从检查点还原 TaskState，无记录或损坏时返回 None。"""
        repo = self._ctx.task_repository
        if not repo:
            return None
        try:
            data = repo.load_checkpoint(task_id)
        except Exception as e:
            print(f"[Supervisor] 检查点读取失败: {e}")
            return None
        if not data:
            return None
        return TaskState.from_dict(data)

    def _delete_checkpoint(self, task_id: Optional[str]) -> None:
        """任务完成后清理检查点，避免陈旧检查点被误恢复。"""
        repo = self._ctx.task_repository
        if not repo or not task_id:
            return
        try:
            repo.delete_checkpoint(task_id)
        except Exception as e:
            print(f"[Supervisor] 检查点清理失败: {e}")

    # ── Snapshot & Persistence Helpers ─────────────────────────────

    def _update_snapshot(
        self,
        task_control: Optional["TaskControl"],
        subgoals: List[SubGoal],
        current_idx: int,
        goal: str,
    ) -> None:
        """更新 task_control 快照（供追踪面板读取）。"""
        if not task_control:
            return
        task_control.update_snapshot({
            "current_idx": current_idx,
            "total": len(subgoals),
            "subgoals": [
                {
                    "idx": i,
                    "desc": sg.description[:60],
                    "status": sg.status,
                    "retry": sg.retry_count,
                    "steps_used": sg.steps_used,
                    "max_steps": sg.max_steps,
                }
                for i, sg in enumerate(subgoals)
            ],
        })

    def _persist_subgoals(
        self,
        observer: "TaskObserver",
        subgoals: List[SubGoal],
        start_idx: int,
    ) -> None:
        """在 DB 中创建子目标记录，填充 sg.db_id。"""
        for offset, sg in enumerate(subgoals):
            if sg.db_id is not None:
                continue  # 已持久化（重试时不重复创建）
            sg.db_id = observer.create_subgoal(
                idx=start_idx + offset,
                description=sg.description,
                subgoal_type=sg.subgoal_type.value,
                max_steps=sg.max_steps,
            )

    # ── Decomposition ──────────────────────────────────────────────

    def _decompose(self, goal: str) -> List[SubGoal]:
        """Decompose a natural language goal into SubGoals via LLM.

        三层保障（符合 DeepSeek json_object 规范）：
        1. response_format={"type": "json_object"} — API 层强制合法 JSON
        2. system prompt 明确声明"只返回 JSON 对象" — DeepSeek 要求必须在 system 声明
        3. JSON 提取 fallback — 上述两层偶发失效时用正则提取 {...} 范围

        Args:
            goal: Natural language goal

        Returns:
            List of SubGoal objects, or empty list if decomposition fails
        """
        knowledge_ctx = self._ctx.knowledge.get_prompt_context(task_desc=goal)
        system_content = SUPERVISOR_DECOMPOSE_SYSTEM.format(
            knowledge_context=knowledge_ctx,
        )
        world_context = self._build_world_context()
        user_content = SUPERVISOR_DECOMPOSE_USER.format(
            goal=goal, world_context=world_context
        )
        # 工具能力清单注入：分解时必须知道有哪些工具可用（否则只能凭游戏常识
        # 臆造命令，编出 /enchant 主手之类的弯路）。从注册表取全部工具的
        # name + 描述首句，仅作能力提示，不引导具体调用顺序。
        try:
            cap_lines = []
            for td in self._ctx.registry.get_all_tools():
                fn = td.get("function", {})
                name = fn.get("name", "?")
                desc = (fn.get("description") or "").strip().split("\n")[0][:120]
                cap_lines.append(f"- {name}: {desc}")
            if cap_lines:
                user_content += (
                    "\n\n## 可用工具能力清单\n"
                    "分解子目标时必须基于这些真实能力规划，禁止臆造不存在的命令/工具。\n"
                    + "\n".join(cap_lines)
                )
        except Exception as e:  # 注入失败不应阻断分解
            print(f"[Supervisor] WARN: 工具能力清单注入失败: {e}")

        last_error = ""

        for attempt in range(3):
            try:
                # 重试时注入失败反馈，引导 LLM 修正输出格式
                messages = [
                    {"role": "system", "content": system_content},
                    {"role": "user", "content": user_content},
                ]
                if last_error:
                    messages.append({
                        "role": "user",
                        "content": (
                            f"【重要】上一次响应不是合法的 JSON 对象，错误：{last_error}\n"
                            f"请只输出一个合法的 JSON 对象，不要包含任何其他文字、代码块标记或注释。"
                        ),
                    })
                response = self._ctx.llm.chat(
                    messages,
                    tools=None,
                    response_format={"type": "json_object"},
                )
                choice = response.choices[0]
                text = choice.message.content
                # 部分模型（如 DeepSeek-Reasoner）将内容放在 reasoning_content 中
                if not text:
                    text = getattr(choice.message, "reasoning_content", None) or ""

                if not text or not text.strip():
                    finish_reason = getattr(choice, "finish_reason", "unknown")
                    usage = getattr(response, "usage", None)
                    print(
                        f"[Supervisor] 分解返回空响应 "
                        f"(finish_reason={finish_reason}, usage={usage})，"
                        f"重试 ({attempt + 1}/3)..."
                    )
                    last_error = "空响应"
                    continue

                # 预修复：修复常见 JSON 语法错误（尾部逗号等），提高首次解析成功率
                repaired = self._repair_json(text)

                # Fallback 提取：如果直接 json.loads 失败，先用提取器拿到可能的 JSON 段，
                # 然后用 JSONDecoder.raw_decode 解析首个对象以容忍尾部注释/多文档拼接场景。
                try:
                    data = json.loads(repaired)
                except json.JSONDecodeError:
                    extracted = self._extract_json_object(text)
                    if not extracted:
                        raise
                    # 对提取的 JSON 也做修复
                    extracted = self._repair_json(extracted)
                    # 尝试用 raw_decode 解析第一份合法 JSON，对多文档或尾部注释容错
                    decoder = json.JSONDecoder()
                    try:
                        obj, idx = decoder.raw_decode(extracted)
                        extra = extracted[idx:].strip()
                        if extra:
                            print(f"[Supervisor] WARN: 解析到 JSON 后有额外数据，已忽略尾部内容: {extra[:200].replace('\n','\\n')}")
                        data = obj
                    except json.JSONDecodeError:
                        # 最后退回到直接解析（以便产生更详细的异常信息），
                        # 让外层 except 捕获并触发重试逻辑。
                        data = json.loads(extracted)

                specs = data.get("subgoals", [])
                if not specs:
                    print(f"[Supervisor] 分解结果 subgoals 为空，重试 ({attempt + 1}/3)...")
                    last_error = "subgoals 数组为空"
                    continue

                return [self._parse_subgoal_spec(spec, i) for i, spec in enumerate(specs)]

            except json.JSONDecodeError as e:
                preview = text[:200].replace("\n", "\\n") if text else "<empty>"
                print(
                    f"[Supervisor] 分解 JSON 解析失败: {e}，"
                    f"重试 ({attempt + 1}/3)... 响应预览: {preview}"
                )
                last_error = str(e)
                continue
            except Exception as e:
                err_msg = str(e)
                if is_fatal_llm_error(err_msg):
                    print(f"[Supervisor] 分解遇到致命 LLM 错误: {err_msg[:120]}")
                    raise
                print(f"[Supervisor] 分解失败: {e}")
                break

        print("[Supervisor] 分解彻底失败，使用单子目标兜底")
        return []

    # ── Helpers ────────────────────────────────────────────────────

    def _build_world_context(self) -> str:
        """从短时记忆的世界快照提取「在线玩家 + 默认世界」，注入分解提示。

        解决第一人称指代（如「我」）被 LLM 臆造成不存在玩家名（如 Steve）的
        问题：把真实在线玩家清单作为「当前世界上下文」出示给规划器，令其把
        「我」映射到真实玩家。零硬编码——只读世界快照的 players/current_world。
        """
        snapshots = getattr(self._short_term, "world_snapshots", None) or []
        if not snapshots:
            return ""
        snap = snapshots[-1]
        lines = []
        players = snap.get("players")
        if isinstance(players, list):
            names = [
                getattr(p, "name", "") for p in players if getattr(p, "name", "")
            ]
            if names:
                lines.append(
                    f"- 当前在线玩家（「我」/「当前玩家」等指代必须映射为以下名字"
                    f"之一，禁止臆造玩家名）: {', '.join(names)}"
                )
            else:
                lines.append("- 当前在线玩家: 无")
        current_world = snap.get("current_world")
        if current_world:
            lines.append(f"- 当前默认操作世界: {current_world}")
        worlds = snap.get("worlds")
        if isinstance(worlds, list) and worlds:
            names = ", ".join(w.get("name") for w in worlds if w.get("name"))
            if names:
                lines.append(f"- 已加载世界: {names}")
        if not lines:
            return ""
        return "## 当前世界上下文\n" + "\n".join(lines)

    @staticmethod
    def _repair_json(text: str) -> str:
        """修复常见 JSON 语法错误（尾部逗号等），不影响字符串内容。

        当前修复：
        - 移除对象/数组末尾的逗号（如 `,}` → `}`、`,]` → `]`）
        """
        if not text:
            return text
        prev = None
        while prev != text:
            prev = text
            text = _re.sub(r',\s*([}\]])', r'\1', text)
        return text

    @staticmethod
    def _extract_json_object(text: str) -> Optional[str]:
        """从含杂质的 LLM 响应中提取最外层 JSON 对象。

        作为 response_format 偶发失效时的 fallback：
        1. 优先匹配 markdown 代码块 ```json ... ```（容忍尾部无换行）
        2. 否则从第一个 { 到匹配的 } 范围提取（正确处理字符串中的 {}）
        返回 None 表示无法提取。
        """
        text = text.strip()

        # 修复：允许代码块末尾没有换行就直接闭合（原版要求 \n 在 ``` 前）
        code_block = _re.search(
            r"```(?:json)?\s*\n(.*?)(?:\n\s*)?```", text, _re.DOTALL
        )
        if code_block:
            return code_block.group(1).strip()

        first = text.find("{")
        if first != -1:
            depth = 0
            in_string = False
            escape = False
            for i in range(first, len(text)):
                ch = text[i]
                # 跳过字符串内部内容，避免误判字符串中的 {} 为 JSON 结构
                if in_string:
                    if escape:
                        escape = False
                    elif ch == '\\':
                        escape = True
                    elif ch == '"':
                        in_string = False
                    continue
                if ch == '"':
                    in_string = True
                elif ch == '{':
                    depth += 1
                elif ch == '}':
                    depth -= 1
                    if depth == 0:
                        return text[first:i + 1].strip()

        return None

    def _parse_subgoal_spec(self, spec: dict, index: int) -> SubGoal:
        """Parse a single sub-goal spec from LLM JSON output."""
        description = spec.get("description", "")

        # 解析 subgoal_type，LLM 未提供时按描述推断
        subgoal_type_str = spec.get("subgoal_type") or spec.get("type", "general")
        try:
            subgoal_type = SubGoalType(subgoal_type_str)
        except ValueError:
            # 无效值时按描述推断
            subgoal_type = infer_subgoal_type(description)

        return SubGoal(
            id=spec.get("id", f"sg-{index + 1}"),
            description=description,
            max_steps=spec.get("max_steps", 8),
            strategy_hint=spec.get("strategy_hint"),
            subgoal_type=subgoal_type,
        )

    # ── Completion Judging（执行反馈判定）──────────────────────────

    def _judge_completion(self, sg: SubGoal, result: str) -> tuple:
        """判定子目标是否完成——以「执行反馈」为唯一判据。

        不再叠加任何机械验证（object_state/llm_judge 等）：机械验证用自身
        固定知识二次判定，知识与工具反馈矛盾时（错槽位/错计数/条件与目标
        不匹配）制造假失败；假失败驱动 LLM 重复执行已成功的操作直至步数耗尽。

        判定规则（按优先级）见函数体：
        - 最后一条带标记的工具结果：[失败] → 失败，[成功] → 成功；
        - 观察类子目标（工具返回有效数据、无标记）以 Executor 最终结果为准。

        Args:
            sg: 待判定的子目标
            result: Executor 的最终结果文本

        Returns:
            (passed: bool, reason: str)
        """
        # ── 执行反馈判定（规则见 docstring）──
        last_result = self._extract_last_command_result(sg)
        if last_result:
            is_success = any(m in last_result for m in _SUCCESS_MARKERS)
            is_failure = any(m in last_result for m in _FAILURE_MARKERS)
            if is_failure and not is_success:
                return False, f"工具反馈失败: {last_result[:200]}"
            if is_success:
                return True, f"工具反馈成功: {last_result[:200]}"
        if result and not any(m in result for m in _EXECUTOR_ABORT_MARKERS) \
                and not any(m in result for m in _FAILURE_MARKERS):
            return True, f"执行完成: {result[:200]}"
        return False, f"未产生有效的执行结果: {(result or '')[:120]}"

    def _extract_last_command_result(self, sg: SubGoal) -> Optional[str]:
        """提取最后一条「带成功/失败标记的工具结果」，跳过观察结果。

        建造类子目标常以观察工具（scan_area / get_block_at）结尾确认
        完成状态，观察结果只描述世界状态、没有 [成功]/[失败] 标记。若只看
        最后一条工具结果，会把「建造成功 + 观察确认」误判为「无法判定」，
        触发无谓重试，导致已建成的墙体/地基被重复填充。

        因此从后往前回溯，跳过无成功/失败标记的观察结果，返回最后一条
        带明确标记的工具结果；若全程没有标记，返回 None（由上层按最终
        结果/中止标记判定）。
        """
        for step in reversed(sg.step_history):
            r = step.get("result", "")
            if any(m in r for m in _SUCCESS_MARKERS + _FAILURE_MARKERS):
                return r
        return None

    # ── Failure Feedback ───────────────────────────────────────────

    def _build_failure_feedback(self, sg: SubGoal, result: str, reason: str, object_registry=None) -> str:
        """构建失败反馈文本，注入到 Executor 的 prompt 中。

        设计:
        - 告知 LLM 上次失败原因
        - **强制要求**（不是建议）下一步调用操作类工具
        - 给出具体工具名（基于子目标类型）
        - 列出上次工具调用序列，明确禁止重复
        - 6.3 重试反馈注入点：拼入对象清单（同一 summary 渲染器）
        """
        # 提取上次的工具调用序列（最多 5 步，避免过长）
        recent_tools = []
        for step in sg.step_history[-5:]:
            tool = step.get("tool", "?")
            args = step.get("args", {})
            # 简化 args 展示
            args_str = json.dumps(args, ensure_ascii=False)[:80]
            recent_tools.append(f"  - {tool}({args_str})")

        tools_str = "\n".join(recent_tools) if recent_tools else "  (无工具调用记录)"

        # 统计上次观察步数
        obs_count = sum(
            1 for step in sg.step_history
            if step.get("tool") in ("scan_area", "get_block_at", "get_nearby_entities")
        )

        # 根据子目标类型给出强制指令（不是建议），单一数据源来自 routing 表
        force_instruction = get_failure_instruction(sg.subgoal_type)

        # 如果上次观察步数过多，额外强调
        obs_warning = ""
        if obs_count >= 3:
            obs_warning = (
                f"\n## 观察过载警告\n"
                f"上次执行中有 {obs_count} 步纯观察，已严重浪费步数。"
                f"本次执行**任何观察工具最多调用 1 次**，之后必须切换到操作工具。\n"
            )

        # 6.3 重试反馈注入点：拼入对象清单。
        registry_section = ""
        if object_registry is not None:
            registry_section = object_registry.injection_message()
        if registry_section:
            registry_section = f"\n{registry_section}\n"

        return (
            f"## 上次执行失败复盘\n"
            f"上次结果: {result[:500]}\n"
            f"失败原因: {reason}\n"
            f"上次工具调用序列（禁止重复）:\n{tools_str}\n"
            f"{obs_warning}"
            f"{force_instruction}"
            f"{registry_section}"
        )
