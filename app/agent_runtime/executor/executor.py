"""Executor — LLM execution loop for a single SubGoal.

The Executor manages the LLM tool-calling loop for one sub-goal:
1. Build a focused prompt for the current sub-goal（含场景化知识、失败反馈）
2. Run the LLM loop: LLM selects tools → execute → feed results back
3. Detect cycles via 行为指纹（同类工具连续调用，不依赖参数完全相同）
4. Handle empty responses with retry
5. Write step_history to SubGoal（供 Supervisor 提取执行反馈判定成功/失败）
6. 隔离短时记忆：子目标结束时只保留总结，丢弃中间 tool 结果

The Executor does NOT:
- Judge whether the sub-goal is complete (Supervisor does that)
- Decompose goals (Supervisor does that)
- Retry with different parameters for strategy tools (Supervisor does that)
"""

import json
import re
import time
from typing import Dict, Any, List, Optional, Callable, Tuple, TYPE_CHECKING

from ..supervisor.routing import get_tool_groups_for_subgoal
from ..supervisor.subgoal import SubGoal, SubGoalType
from ..prompts.system import EXECUTOR_CORE_RULES

from ..utils.errors import is_fatal_llm_error

if TYPE_CHECKING:
    from ..runtime.context import RuntimeContext
    from ..runtime.task_control import TaskControl
    from ..runtime.observer import TaskObserver
    from ..memory.short_term import ShortTermMemory
    from ..supervisor.object_registry import ObjectRegistry


# 观察类工具集合（仅用于观察步数软限制计数，不参与硬性循环判定）
_OBSERVATION_TOOLS = {"scan_area", "get_block_at", "get_nearby_entities",
                       "get_server_status", "get_world_state",
                       "get_online_players", "get_player_state", "get_player_inventory",
                       "get_entity_state", "nbt_get"}

# fallback 命令工具：效果无法由 effect_type 静态确定，需按 command 字符串前缀匹配。
# 结构化变更工具（set_block/fill/clone 等）改为由 registry 的 effect_type 元数据
# 识别（8.3），不在此硬编码。
_FALLBACK_COMMAND_TOOLS = {"execute_command", "run_commands"}

# 工具结果最大字符数（添加到 LLM messages 前截断，防止上下文爆炸）
_MAX_TOOL_RESULT_CHARS = 2000

# 知识/记忆/历史注入每段最大字符数
_MAX_INJECT_CHARS = 1200

# P0-4：观察导向型子目标（搜索/定位类本质需要连续观察），豁免「必须操作」强制注入。
# 按 SubGoalType 元数据门控（禁止按 description 关键词判断）；豁免集合见 deviation_log。
_OBSERVATION_ORIENTED_SUBGOAL_TYPES = {SubGoalType.SEARCH, SubGoalType.LOCATE}

# 7.1 @obj:N 句柄：任务内自增整数句柄，在工具参数字符串（含 command 字符串）中
# 引用对象注册表条目；执行前由 _resolve_handles 替换为真实 id（UUID/坐标串等）。
_HANDLE_RE = re.compile(r"@obj:(\d+)")


class _HandleNotFound(Exception):
    """句柄解析失败（对象已删除/淘汰）时的内部异常。"""

    def __init__(self, handle: int):
        super().__init__(f"对象 {handle} 已不存在")
        self.handle = handle


class Executor:
    """LLM execution loop for a single SubGoal.

    Usage:
        executor = Executor(ctx, short_term)
        result = executor.run(subgoal, on_progress=callback)
    """

    def __init__(self, ctx: "RuntimeContext", short_term: "ShortTermMemory"):
        self._ctx = ctx
        self._short_term = short_term
        self._verify_timeout = getattr(ctx.config, "dynamic_verify_timeout", 10.0)

    # ── Prompt Building ────────────────────────────────────────────

    def build_prompt(self, subgoal: SubGoal, current_world: Optional[str] = None) -> str:
        """Build the system prompt for a single sub-goal execution.

        Prompt 包含:
        - 子目标描述
        - 策略提示（如有）
        - 失败反馈（重试时由 Supervisor 注入，告知上次失败原因）
        - 可用工具组摘要（按 subgoal_type 动态暴露）
        - 知识上下文（全检索：对所有知识域并行检索，相似度决定相关性）
        - 当前世界（多世界适配，工具默认操作世界）
        """
        # 全检索知识注入（对所有知识域并行检索，相似度决定相关性）
        knowledge_ctx = self._ctx.knowledge.get_prompt_context(
            task_desc=subgoal.description,
        )
        if knowledge_ctx and len(knowledge_ctx) > _MAX_INJECT_CHARS:
            knowledge_ctx = knowledge_ctx[:_MAX_INJECT_CHARS] + "\n...[知识已截断]"

        # 策略提示
        strategy_section = ""
        if subgoal.strategy_hint:
            strategy_section = (
                f"\n\n## 策略提示\n"
                f"建议使用策略工具: `{subgoal.strategy_hint}`\n"
                f"该策略会自动处理搜索逻辑，你只需要调用一次即可。"
            )

        # 失败反馈（重试时注入）
        failure_section = ""
        if subgoal.failure_feedback:
            failure_section = f"\n\n{subgoal.failure_feedback}"

        # 工具组摘要
        groups = get_tool_groups_for_subgoal(subgoal.subgoal_type)
        tools = self._ctx.registry.get_tools_for_groups(groups)
        tool_names = [t["function"]["name"] for t in tools]
        group_names = [g.value for g in groups]
        tool_summary = (
            f"\n\n## 可用工具组 ({', '.join(group_names)})\n"
            f"共 {len(tools)} 个工具可用: {', '.join(tool_names[:15])}"
            + (f" +{len(tool_names) - 15}个" if len(tool_names) > 15 else "")
        )

        knowledge_section = f"\n\n{knowledge_ctx}" if knowledge_ctx else ""

        # v1.1 D.4.3: 长期记忆注入（按当前世界过滤）
        memory_section = ""
        if self._ctx.long_term:
            try:
                memory_summary = self._ctx.long_term.summarize_for_llm(
                    current_world=current_world
                )
                if memory_summary and memory_summary != "暂无长期记忆":
                    if len(memory_summary) > _MAX_INJECT_CHARS:
                        memory_summary = memory_summary[:_MAX_INJECT_CHARS] + "\n...[记忆已截断]"
                    memory_section = f"\n\n## 长期记忆\n{memory_summary}"
            except Exception as e:
                print(f"[Executor] 长期记忆注入失败: {e}")

        # v1.1 3.3.2: 历史任务回忆（FTS5 检索相似任务）
        history_section = ""
        if self._ctx.task_repository:
            history_ctx = self._build_history_context(subgoal.description)
            if history_ctx:
                if len(history_ctx) > _MAX_INJECT_CHARS:
                    history_ctx = history_ctx[:_MAX_INJECT_CHARS] + "\n...[历史已截断]"
                history_section = f"\n\n{history_ctx}"

        world_section = (
            f"\n\n## 当前世界\n玩家所在世界: {current_world}"
            if current_world else
            "\n\n## 当前世界\n无法确定玩家所在世界（玩家可能不在线），"
            "调用带 world 参数的工具时必须显式指定 world。"
        )

        return (
            f"你是一个 Minecraft AI 助手。\n\n"
            f"## 当前子目标\n{subgoal.description}\n\n"
            f"{EXECUTOR_CORE_RULES}"
            f"{strategy_section}"
            f"{failure_section}"
            f"{tool_summary}"
            f"{knowledge_section}"
            f"{memory_section}"
            f"{history_section}"
            f"{world_section}"
        )

    def _build_history_context(self, task_desc: str) -> str:
        """从 tasks.db 检索相似历史任务，注入上下文（v1.1 3.3.2）。

        只注入 goal + status + result 摘要，不注入完整 step_history。
        检索条件：status IN ('completed', 'failed')，排除 running 任务。
        FTS5 trigram tokenizer 支持中文子串匹配。
        """
        if not self._ctx.task_repository:
            return ""

        try:
            similar_tasks = self._ctx.task_repository.search_tasks(task_desc, limit=3)
        except Exception as e:
            print(f"[Executor] 历史任务检索失败: {e}")
            return ""

        if not similar_tasks:
            return ""

        lines = ["## 历史任务参考（过往经验）"]
        for t in similar_tasks:
            status_icon = "✓" if t.get("status") == "completed" else "✗"
            goal_text = (t.get("goal") or "")[:60]
            result_text = (t.get("result") or "")[:80]
            lines.append(
                f"- {status_icon} [{t.get('task_id', '?')}] {goal_text} → {result_text}"
            )
        return "\n".join(lines)

    # ── Main Loop ──────────────────────────────────────────────────

    def run(
        self,
        subgoal: SubGoal,
        on_progress: Optional[Callable[[str], None]] = None,
        current_world: Optional[str] = None,
        task_control: Optional["TaskControl"] = None,
        observer: Optional["TaskObserver"] = None,
        subgoal_id: Optional[int] = None,
        object_registry: Optional["ObjectRegistry"] = None,
    ) -> str:
        """Execute the LLM loop for a single sub-goal.

        Args:
            subgoal: The SubGoal to execute
            on_progress: Optional callback for real-time progress updates
            current_world: 玩家当前所在世界，作为带 world 参数工具的默认操作世界
            task_control: 任务级控制信号（中断检查），None 时无中断能力
            observer: 任务执行观察器（追踪记录+指标+SSE），None 时仅 on_progress
            subgoal_id: 数据库子目标 ID（关联 tool_traces/llm_traces），None 时不持久化追踪
            object_registry: L2 对象注册表引用（经 ExecutionContext 注入）；
                捕获 touched_objects 并在子目标开始边界注入摘要

        Returns:
            Final result string from the LLM or error description
        """
        # observer 缺省时创建轻量实例（CLI/交互模式，无持久化追踪）
        if observer is None:
            from ..runtime.observer import TaskObserver
            observer = TaskObserver(on_progress=on_progress)

        # 短时记忆隔离：快照子目标开始前的状态
        # 子目标结束时只保留总结，丢弃中间 tool 结果，避免污染下一个子目标
        saved_messages = list(self._short_term.messages)

        # Build prompt and messages
        system_prompt = self.build_prompt(subgoal, current_world)
        groups = get_tool_groups_for_subgoal(subgoal.subgoal_type)
        tools = self._ctx.registry.get_tools_for_groups(groups)

        messages: List[Dict[str, Any]] = [
            {"role": "system", "content": system_prompt}
        ]
        # 6.3 注入点①：子目标开始（快照已保存、执行前），注入对象清单摘要。
        if object_registry is not None:
            registry_msg = object_registry.injection_message()
            if registry_msg:
                messages.append({"role": "system", "content": registry_msg})
        # Add existing short-term messages for context
        messages.extend(self._short_term.get_messages())

        # 前序子目标总结以 assistant 角色追加在上下文末尾，若直接交给模型，
        # 豆包/DeepSeek 会把它当作「上一轮对话」去续写（残缺文本或空响应），
        # 而非开始执行当前子目标。末尾补一条 user 指令，把模型拉回执行状态。
        messages.append({
            "role": "user",
            "content": "请开始执行当前子目标，通过调用工具完成任务，不要复述或续写历史总结。",
        })

        recent_calls: List[Tuple[str, str]] = []  # (tool_name, args_key)
        empty_retries = 0
        steps_used = 0
        final_result = ""
        observation_step_count = 0  # 连续观察步数（调用操作工具后重置为 0）

        for step in range(subgoal.max_steps):
            steps_used = step + 1

            # ── 中断检查（循环边界，不抢占 LLM 调用）──
            if task_control and task_control.is_cancelled():
                final_result = "任务已取消，提前退出"
                print(f"[Executor] {final_result}")
                observer.emit("cancel", f"[Executor] 子目标执行被取消 (step={step + 1})")
                break

            # 行为指纹循环检测（重复调用）
            loop_detected, loop_reason = self._detect_loop(recent_calls)
            if loop_detected:
                final_result = f"循环检测：{loop_reason}，提前退出"
                print(f"[Executor] {final_result}")
                if on_progress:
                    on_progress(f"  ↻ {final_result}")
                break

            # 观察步数软限制：超过 max_steps/3 纯观察后强制提示
            # P0-4：观察导向型子目标（SEARCH/LOCATE）豁免——连续观察是其本职，注入即误伤
            if (
                observation_step_count > 0
                and observation_step_count >= max(3, subgoal.max_steps // 3)
                and subgoal.subgoal_type not in _OBSERVATION_ORIENTED_SUBGOAL_TYPES
            ):
                if step == observation_step_count - 1 or step % 2 == 0:
                    # 注入强制操作提示
                    messages.append({
                        "role": "system",
                        "content": (
                            f"⚠️ 你已经连续观察了 {observation_step_count} 步，"
                            f"已超过子目标步数预算的 1/3。"
                            f"**下一步必须调用操作类工具**（fill / set_block / "
                            f"teleport_player 等），不要再调用 "
                            f"scan_area / get_block_at 等观察工具。"
                        ),
                    })

            # LLM call
            llm_start = time.time()
            try:
                response = self._ctx.llm.chat_with_tools(messages, tools)
            except Exception as e:
                err_msg = str(e)
                if is_fatal_llm_error(err_msg):
                    final_result = f"FATAL:LLM 致命错误 (步骤 {step + 1}): {err_msg}"
                else:
                    final_result = f"LLM 调用失败 (步骤 {step + 1}): {err_msg}"
                print(f"[Executor] {final_result}")
                observer.record_llm_call(
                    subgoal_id, step + 1, "execute",
                    duration_ms=int((time.time() - llm_start) * 1000),
                    has_tool_calls=False,
                    response_summary=f"LLM 调用异常: {e}",
                )
                break

            llm_duration_ms = int((time.time() - llm_start) * 1000)
            choice = response.choices[0]
            msg = choice.message
            finish_reason = getattr(choice, "finish_reason", "unknown")

            # 记录 LLM 调用追踪
            usage = getattr(response, "usage", None)
            prompt_tokens = getattr(usage, "prompt_tokens", 0) or 0 if usage else 0
            completion_tokens = getattr(usage, "completion_tokens", 0) or 0 if usage else 0
            has_tools = bool(msg.tool_calls)
            if msg.content:
                response_summary = msg.content[:200]
            elif msg.tool_calls:
                response_summary = f"[tool_calls x{len(msg.tool_calls)}]"
            else:
                # 空响应：把关键诊断信息落库，便于事后定位根因
                # （finish_reason 区分 content_filter/length/stop，reasoning_len 区分深度思考残留）
                _reasoning = getattr(msg, "reasoning_content", None) or ""
                response_summary = (
                    f"[空响应] finish_reason={finish_reason}, "
                    f"reasoning_len={len(_reasoning)}"
                )
            observer.record_llm_call(
                subgoal_id, step + 1, "execute",
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                duration_ms=llm_duration_ms,
                has_tool_calls=has_tools,
                response_summary=response_summary,
            )

            # Case 1: Final answer (text, no tool calls)
            if msg.content and not msg.tool_calls:
                # 空谈检测：如果 step_history 为空（未执行任何工具），
                # LLM 返回纯文本说明在"空谈"而非执行，不应结束循环
                if not subgoal.step_history and step < subgoal.max_steps - 1:
                    print(f"[Executor] LLM 返回纯文本但未执行任何工具，强制继续 (step={step + 1})")
                    if on_progress:
                        on_progress(f"  ⚠️ 未执行任何工具，强制继续")
                    # 注入强制提示，要求下一步必须调用工具
                    messages.append({"role": "assistant", "content": msg.content})
                    messages.append({
                        "role": "user",
                        "content": (
                            "你刚才返回了文字但**没有调用任何工具**。"
                            "你必须通过调用工具来完成任务，不能用文字描述代替执行。"
                            "**下一步必须调用工具**（如 fill / set_block / scan_area 等），"
                            "不要再说'我先了解一下'或'我将开始'之类的话。"
                        ),
                    })
                    continue

                self._short_term.add_message("assistant", msg.content)
                if on_progress:
                    on_progress(f"[完成] {msg.content[:200]}")
                final_result = msg.content
                break

            # Case 2: Tool calls
            if msg.tool_calls:
                # Record assistant message
                tool_call_records = []
                for tc in msg.tool_calls:
                    tool_call_records.append({
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    })

                self._short_term.add_message(
                    "assistant",
                    content=msg.content or "",
                    tool_calls=tool_call_records,
                )
                messages.append({
                    "role": "assistant",
                    "content": msg.content,
                    "tool_calls": tool_call_records,
                })

                # Execute each tool call
                for tc in msg.tool_calls:
                    # P0-3：取消粒度——工具级循环入口检查，命中即停，剩余工具不再执行
                    if task_control and task_control.is_cancelled():
                        print("[Executor] 任务已取消，跳过剩余工具调用")
                        break
                    tool_name = tc.function.name

                    try:
                        from ..utils.json_utils import safe_load_first_json

                        obj, extra = safe_load_first_json(tc.function.arguments or "")
                        if extra:
                            print(f"[Executor] WARN: tool args contained extra data after JSON, ignored: {extra[:200].replace('\n','\\n')}")
                        tool_args = obj
                    except json.JSONDecodeError as e:
                        result = f"参数解析失败: {e}"
                        print(f"[Executor] {tool_name} 参数错误: {e}")
                    else:
                        # 世界参数自动注入（多世界适配，schema 驱动）
                        tool_args, world_err = self._inject_world(
                            tool_name, tool_args, current_world
                        )

                        # 7.1 句柄解析（执行前通用变换）：@obj:N → 注册表对象 id
                        handle_err = None
                        if not world_err:
                            tool_args, handle_err = self._resolve_handles(
                                tool_args, object_registry
                            )

                        # Track for cycle detection
                        args_key = json.dumps(tool_args, sort_keys=True)
                        recent_calls.append((tool_name, args_key))

                        print(f"[Executor] 调用 {tool_name}({tool_args})")
                        if on_progress:
                            on_progress(
                                f"[步骤 {step + 1}] {tool_name} → "
                                f"{json.dumps(tool_args, ensure_ascii=False)}"
                            )

                        skip_err = world_err or handle_err
                        if skip_err:
                            result = skip_err
                            tool_duration_ms = 0
                            print(f"[Executor] {tool_name} 跳过: {skip_err}")
                            if on_progress:
                                on_progress(f"  ✗ {skip_err}")
                        else:
                            tool_start = time.time()
                            try:
                                result = self._ctx.registry.execute(tool_name, tool_args)
                                print(f"[Executor] 结果: {str(result)[:100]}")
                                if on_progress:
                                    on_progress(f"  ↳ {str(result)[:200]}")
                            except Exception as e:
                                result = f"工具执行失败: {e}"
                                print(f"[Executor] {tool_name} 执行失败: {e}")
                                if on_progress:
                                    on_progress(f"  ✗ 失败: {str(e)[:200]}")
                            tool_duration_ms = int((time.time() - tool_start) * 1000)

                        # 6.2 捕获钩子（单点、零工具名、零场景判断）：
                        # 工具结果携带 touched_objects → 机械登记进对象注册表。
                        if object_registry is not None:
                            touched_objects = getattr(result, "touched_objects", None)
                            if touched_objects:
                                object_registry.apply(touched_objects)

                        # 写入 step_history，供 Supervisor 提取执行反馈判定成功/失败
                        subgoal.step_history.append({
                            "step": step + 1,
                            "tool": tool_name,
                            "args": tool_args,
                            "result": str(result),
                        })

                        # 记录工具调用追踪 + 指标 + SSE 事件
                        observer.record_tool_call(
                            subgoal_id, step + 1, tool_name,
                            tool_args, str(result),
                            duration_ms=tool_duration_ms,
                            world=tool_args.get("world") if isinstance(tool_args, dict) else None,
                        )
                        observer.emit(
                            "tool_call",
                            f"[步骤 {step + 1}] {tool_name} → {str(result)[:100]}",
                            tool=tool_name,
                            step=step + 1,
                            args=tool_args,
                            world=tool_args.get("world") if isinstance(tool_args, dict) else None,
                        )

                        # 动态任务效果验证（规范6）
                        # 对结构化变更工具与 fallback 命令工具触发，wait_for 同步等待事件
                        if (
                            self._is_dynamic_verify_tool(tool_name)
                            and not str(result).startswith("工具执行失败")
                            and not str(result).startswith("参数解析失败")
                        ):
                            verify_ok, verify_msg = self._verify_dynamic_effect(
                                tool_name=tool_name,
                                command_args=tool_args,
                                task_control=task_control,
                            )
                            if not verify_ok:
                                result = f"{result}\n⚠️ 效果验证失败: {verify_msg}"
                                if on_progress:
                                    on_progress(f"  ⚠️ 效果验证: {verify_msg}")
                            elif verify_msg != "非动态任务" and verify_msg != "EventClient 未启用":
                                if on_progress:
                                    on_progress(f"  ✓ 效果验证: {verify_msg}")

                        # 更新连续观察步数：观察工具 +1，操作工具归零
                        if tool_name in _OBSERVATION_TOOLS:
                            observation_step_count += 1
                        else:
                            observation_step_count = 0

                    # Add tool result (截断防止上下文爆炸)
                    result_str = str(result)
                    if len(result_str) > _MAX_TOOL_RESULT_CHARS:
                        result_str = result_str[:_MAX_TOOL_RESULT_CHARS] + "\n...[结果已截断]"
                    tool_msg = {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": result_str,
                    }
                    messages.append(tool_msg)
                    self._short_term.add_message(
                        "tool",
                        content=result_str,
                        tool_call_id=tc.id,
                        tool_name=tool_name,
                    )
            else:
                # Empty response — retry with diagnostics
                reasoning = getattr(msg, "reasoning_content", None) or ""
                empty_retries += 1
                # 重试前检查取消：桥接掉线时 LLM 可能连续空响应，若用户已取消
                # 立即退出，避免信号被后续重试的阻塞调用吞掉。
                if task_control and task_control.is_cancelled():
                    final_result = "任务已取消，提前退出"
                    break
                if empty_retries < 3:
                    print(
                        f"[Executor] LLM 返回空响应 "
                        f"(finish_reason={finish_reason}, "
                        f"prompt_tokens={prompt_tokens}, "
                        f"completion_tokens={completion_tokens}, "
                        f"reasoning_content_len={len(reasoning)})，"
                        f"重试 ({empty_retries}/3)..."
                    )
                    continue
                print(
                    f"[Executor] LLM 连续返回空响应，放弃 "
                    f"(finish_reason={finish_reason}, "
                    f"prompt_tokens={prompt_tokens}, "
                    f"completion_tokens={completion_tokens})"
                )
                # 连续 3 次空响应表明 LLM 服务端异常（非请求/参数问题），
                # 标记为致命错误，让 Supervisor 快速终止而非陷入重试/重规划风暴。
                final_result = "FATAL:LLM 服务异常，连续返回空响应"
                break

        # Track steps used and update subgoal
        subgoal.steps_used = steps_used

        # 短时记忆隔离：恢复快照 + 仅追加子目标总结
        # 丢弃中间 tool 结果（scan_area 海量数据等），保留前序子目标的历史总结。
        # 但无论成败都必须留下「执行摘要」：步数耗尽/失败时若不追加任何信息，
        # 下一个子目标（重试/重规划）的 LLM 会彻底失忆——看不到本子目标里
        # 已经成功的工具（如 give 已发出、附魔已验证），只能盲目重做，
        # 表现为物品增殖/重复建造直至步数耗尽。
        summary_lines = []
        for step in subgoal.step_history:
            r = str(step.get("result", ""))
            if "[成功]" in r or "[失败]" in r or "工具执行失败" in r:
                summary_lines.append(f"- {step.get('tool', '?')}: {r[:120]}")
        if summary_lines:
            execution_summary = "本子目标执行摘要（供后续子目标参考，勿重复执行已成功的操作）：\n" + "\n".join(summary_lines)
        else:
            execution_summary = "本子目标未产生带成功/失败标记的工具结果。"
        subgoal_note = final_result[:300] if final_result else "子目标步数耗尽（未给出最终结论）"
        self._short_term.messages = saved_messages + [
            {"role": "assistant", "content": f"[{subgoal.id} 结果] {subgoal_note}\n{execution_summary}"}
        ]

        return final_result or f"子目标步数耗尽 ({subgoal.max_steps} 步)，任务未完成"

    # ── 多世界适配：world 参数自动注入 ─────────────────────────────

    def _inject_world(
        self,
        tool_name: str,
        tool_args: Dict[str, Any],
        current_world: Optional[str],
    ) -> Tuple[Dict[str, Any], Optional[str]]:
        """按 schema 判定工具是否接受 world 参数，未指定时自动填充当前世界。

        三层优先级：
        1. LLM 显式指定 world → 原样透传，存在性校验交给 Java 端（单一可信源）
        2. 未指定但 current_world 可用 → 注入 current_world
        3. 未指定且 current_world 为空 → 返回错误，提示指定 world

        schema 驱动：仅当工具 JSON schema 的 properties 含 `world` 字段时才处理，
        避免硬编码工具名，新增工具自动适配。

        Returns:
            (处理后的 args, 错误信息) — 错误信息非空时跳过工具执行
        """
        tool_def = self._ctx.registry.get_definition(tool_name)
        if not tool_def:
            return tool_args, None  # 未知工具，交给 execute() 报错

        props = (
            tool_def.get("function", {})
            .get("parameters", {})
            .get("properties", {})
        )
        if "world" not in props:
            return tool_args, None  # 工具不接受 world 参数，原样返回

        # 已显式指定 → 透传
        if tool_args.get("world"):
            return tool_args, None

        # 未指定 → 用当前世界填充
        if current_world:
            tool_args = dict(tool_args)
            tool_args["world"] = current_world
            return tool_args, None

        # 无法确定世界 → 明确报错，不静默落到默认世界
        return tool_args, (
            f"无法确定目标世界：玩家不在线且未显式指定 world 参数。"
            f"请在调用 {tool_name} 时传入 world 参数。"
        )

    # ── 句柄解析（执行前通用变换）────────────────────────────────

    def _resolve_handles(
        self,
        tool_args: Dict[str, Any],
        object_registry: Optional["ObjectRegistry"],
    ) -> Tuple[Dict[str, Any], Optional[str]]:
        """将字符串参数中的 ``@obj:N`` 句柄替换为注册表对象 id。

        通用化（对齐 2.1）：
        - 递归遍历 args 的字符串值，仅对命中 ``@obj:(\\d+)`` 的字符串做替换；
        - 数字型/布尔型/None 参数原样透传，不参与句柄替换；
        - 替换目标 id（entity=UUID、block=坐标串等）由注册表条目决定，零 kind 分支。

        覆盖 command 字符串：execute_command 的 ``command`` 参数同为字符串值，
        递归遍历自然命中，是 fallback DSL 引用注册表对象的通道。

        Returns:
            (处理后的 args, 错误信息) — 错误信息非空时跳过工具执行
        """
        if object_registry is None:
            return tool_args, None

        def _resolve_string(s: str) -> str:
            def _repl(match: "re.Match") -> str:
                handle = int(match.group(1))
                entry = object_registry.resolve(handle)
                if entry is None:
                    raise _HandleNotFound(handle)
                return entry["id"]

            return _HANDLE_RE.sub(_repl, s)

        def _walk(node: Any) -> Any:
            if isinstance(node, str):
                return _resolve_string(node)
            if isinstance(node, list):
                return [_walk(v) for v in node]
            if isinstance(node, dict):
                return {k: _walk(v) for k, v in node.items()}
            return node

        try:
            return _walk(tool_args), None
        except _HandleNotFound as e:
            return tool_args, f"OBJECT_NOT_FOUND: {e}"

    # ── 行为指纹循环检测 ──────────────────────────────────────────

    def _detect_loop(
        self,
        recent_calls: List[Tuple[str, str]],
    ) -> Tuple[bool, str]:
        """行为指纹循环检测，覆盖参数微调绕过的场景。

        规则：
        1. 连续 3 次完全相同的 (tool_name, args) → 重复循环（无前置条件）

        Returns:
            (is_loop, reason) — is_loop=True 时 reason 描述循环类型
        """
        if not recent_calls:
            return False, ""

        # 规则 1: 连续 3 次完全相同的 (tool_name, args) → 重复循环
        # 不设「后期阶段」前置条件：同一操作重复 3 次且参数完全相同，
        # 已是明显死循环（无参数微调推进），及时拦截避免耗尽任务步数预算。
        if len(recent_calls) >= 3:
            last3 = recent_calls[-3:]
            if last3[0] == last3[1] == last3[2]:
                return True, f"连续 3 次完全相同的工具调用 ({last3[0][0]})"

        return False, ""

    # ── 动态任务效果验证（规范6）──────────────────────────────────

    def _is_dynamic_verify_tool(self, tool_name: str) -> bool:
        """判断工具是否触发动态效果验证（8.3 单一数据源）。

        - fallback 命令工具（execute_command/run_commands）恒为候选，按 command 前缀匹配；
        - 结构化变更工具通过 registry 的 effect_type 元数据识别。
        """
        return (
            tool_name in _FALLBACK_COMMAND_TOOLS
            or self._ctx.registry.get_effect_type(tool_name) is not None
        )

    def _verify_dynamic_effect(
        self,
        tool_name: str,
        command_args: Dict[str, Any],
        task_control: Optional["TaskControl"] = None,
    ) -> Tuple[bool, str]:
        """动态任务效果验证。

        P0-1 后，验证仅对 fallback 命令工具保留：
        1. 结构化变更工具（registry 含 effect_type）同步返回 achieved，直接信任，
           不再 wait_for 事件（避免竞态导致每步双超时 + 假警报污染 LLM 反馈）；
        2. fallback 命令工具按 command 字符串前缀匹配 trigger_event + predicate。

        P0-3 取消粒度：wait_for 入口检查取消，取消即跳过阻塞；wait_for 内部
        通过 abort_check 在等待中可被中断，避免取消延迟达整个 timeout。
        """
        if not self._ctx.events:
            return True, "EventClient 未启用"

        effect_type = self._ctx.registry.get_effect_type(tool_name)
        if effect_type:
            # P0-1：结构化工具同步返回 achieved（ActionResult.data），无需事件反查。
            # 事件验证竞态（事件先于 wait_for 注册回调抵达即丢失）会导致每步双超时
            # + 「效果验证失败」假警报污染 LLM 反馈；结构化结果即同一响应内的可信
            # ground truth，应直接采用，不再 wait_for('verify_end'/'block_update')。
            return True, "结构化结果已直接采用（无需事件验证）"

        command = command_args.get("command", "")
        rule = self._ctx.knowledge.lookup_command_rule(command)
        if rule is None or not rule.get("trigger_event"):
            return True, "非动态任务"

        # P0-3：wait_for 入口检查取消，命中即不进入阻塞
        if task_control and task_control.is_cancelled():
            return True, "任务已取消，跳过效果验证"

        event_type = rule["trigger_event"]
        predicate = self._build_predicate(command, command_args, rule)

        abort_check = task_control.is_cancelled if task_control is not None else None
        result = self._ctx.events.wait_for(
            event_type=event_type,
            timeout=self._verify_timeout,
            predicate=predicate,
            abort_check=abort_check,
        )

        if result is None:
            if task_control and task_control.is_cancelled():
                return True, "任务已取消，跳过效果验证"
            return False, f"等待 {self._verify_timeout}s 未观察到匹配的 {event_type} 事件"
        return True, f"效果验证成功: {result.type}"

    def _build_predicate(
        self,
        command: str,
        command_args: Dict[str, Any],
        rule: Dict[str, Any],
    ) -> Optional[Callable]:
        """根据命令内容构建精细化校验函数。

        - 记分板任务：提取 objective 名称
        - 红石/方块更新（命令字符串）：校验坐标范围
        - 传送：校验玩家名
        - 默认：仅校验事件类型（返回 None）
        """
        cmd_lower = command.lower()

        # 记分板任务：提取 objective 名称
        if "scoreboard" in cmd_lower and "objectives" in cmd_lower:
            parts = command.split()
            if "add" in parts:
                name_idx = parts.index("add") + 2
                if name_idx < len(parts):
                    obj_name = parts[name_idx]
                    return lambda e: e.data.get("objective") == obj_name
            if "setdisplay" in parts:
                name_idx = parts.index("setdisplay") + 2
                if name_idx < len(parts):
                    obj_name = parts[name_idx]
                    return lambda e: e.data.get("objective") == obj_name

        # 红石/方块更新：校验坐标范围
        if "setblock" in cmd_lower or "fill" in cmd_lower:
            coords = self._extract_coords_from_args(command_args)
            if coords:
                x1, y1, z1, x2, y2, z2 = coords
                return lambda e: (
                    x1 <= e.data.get("x", 0) <= x2
                    and y1 <= e.data.get("y", 0) <= y2
                    and z1 <= e.data.get("z", 0) <= z2
                )

        # 传送：校验玩家名
        if "teleport" in cmd_lower or "tp" in cmd_lower:
            target = command_args.get("player") or command_args.get("target")
            if target:
                return lambda e: e.data.get("player") == target

        return None  # 默认仅校验事件类型

    def _extract_coords_from_args(
        self, command_args: Dict[str, Any]
    ) -> Optional[Tuple[int, int, int, int, int, int]]:
        """从工具参数中提取坐标范围 (x1, y1, z1, x2, y2, z2)。"""
        if "x1" in command_args and "x2" in command_args:
            return (
                int(command_args.get("x1", 0)),
                int(command_args.get("y1", 0)),
                int(command_args.get("z1", 0)),
                int(command_args.get("x2", 0)),
                int(command_args.get("y2", 0)),
                int(command_args.get("z2", 0)),
            )
        if "x" in command_args:
            x = int(command_args.get("x", 0))
            y = int(command_args.get("y", 0))
            z = int(command_args.get("z", 0))
            return (x, y, z, x, y, z)
        return None
