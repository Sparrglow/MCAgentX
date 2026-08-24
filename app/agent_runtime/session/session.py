"""Session — 持久化会话外壳（连接 / UI 入口）。

Session 是一个用户与 Agent 的持续会话的连接容器：维护状态机、turns
历史与持久化，但**不再持有跨任务的对话上下文**。

状态机：
    created → idle ⇄ running → ended（不可逆）

上下文边界（任务级隔离）：
    每次 send_message（一个任务 / Turn）新建一个独立的 ShortTermMemory，
    并以它构造本次 Turn 的 Supervisor/Executor；任务结束 short_term 随
    Turn 丢弃，不残留到下一次调用。Session 仅保留与上下文无关的连接、
    状态机、turns 列表与持久化。
"""

import time
import uuid
from typing import Dict, Any, Optional, Callable, TYPE_CHECKING

from ..memory.short_term import ShortTermMemory
from ..supervisor import Supervisor
from ..executor import Executor
from .turn import Turn

if TYPE_CHECKING:
    from ..runtime.agent_runtime import AgentRuntime
    from ..runtime.task_control import TaskControl


class Session:
    """任务级隔离的会话外壳。

    Session 是连接的容器（状态机 idle/running/ended、turns 历史、持久化），
    不持有跨任务上下文。每次 send_message 新建任务级 ShortTermMemory 与
    对应的 Supervisor/Executor，任务结束随 Turn 丢弃（杜绝跨任务模式污染）。

    Usage:
        session = Session(runtime, user_id="Player1")
        result1 = session.send_message("建造一个钻石房子")
        result2 = session.send_message("扫描当前位置 20x20 地形")  # 全新上下文
    """

    def __init__(
        self,
        runtime: "AgentRuntime",
        user_id: str = "default",
        session_id: Optional[str] = None,
    ):
        self.session_id = session_id or uuid.uuid4().hex[:16]
        self.user_id = user_id
        self._runtime = runtime

        # 任务级隔离：Session 不持有短期记忆与行为组件。
        # ShortTermMemory / Supervisor / Executor 在 send_message 内按任务
        # 瞬时构造（唯一入口），任务结束随 Turn 丢弃，不残留到下一次调用。
        self._current_world: Optional[str] = None
        self.status: str = "idle"                # idle | running | ended
        self.turns: list = []                    # Turn 历史记录
        self.created_at: float = time.time()
        self.updated_at: float = time.time()

    # ── 观察 ────────────────────────────────────────────────────

    def _observe(self) -> Dict[str, Any]:
        """收集当前世界状态。"""
        observation: Dict[str, Any] = {}
        bridge = self._runtime.bridge
        try:
            observation["server"] = bridge.status()
        except Exception as e:
            observation["server"] = f"无法获取服务器状态: {e}"
        try:
            observation["players"] = bridge.players.list()
        except Exception as e:
            observation["players"] = f"无法获取玩家列表: {e}"

        players_list = observation.get("players")
        self._current_world = self._resolve_current_world(
            players_list if isinstance(players_list, list) else []
        )
        observation["current_world"] = self._current_world

        try:
            observation["world"] = bridge.world.get(self._current_world)
        except Exception as e:
            observation["world"] = f"无法获取世界状态: {e}"
        # 世界清单：所有已加载世界的基本信息（名称/维度/在线玩家数），
        # 让 LLM 知道当前服务器存在哪些世界，避免跨世界坐标混淆。
        try:
            server = observation.get("server")
            world_names = getattr(server, "worlds", None) or []
            world_list: list = []
            if isinstance(world_names, list):
                for wname in world_names:
                    try:
                        ws = bridge.world.get(wname)
                        world_list.append({
                            "name": ws.name,
                            "dimension": ws.dimension,
                            "player_count": ws.player_count,
                        })
                    except Exception:
                        world_list.append({
                            "name": wname, "dimension": "?", "player_count": -1,
                        })
            observation["worlds"] = world_list
        except Exception:
            observation["worlds"] = []
        observation["timestamp"] = time.time()
        return observation

    def _resolve_current_world(self, players: list) -> Optional[str]:
        if not players:
            return None
        target = self._runtime.config.target_player
        if target:
            for p in players:
                if p.name == target:
                    return p.world
            return None
        return players[0].world

    def _format_observation(self, obs: Dict[str, Any]) -> str:
        """格式化观察数据为 LLM 可读文本。"""
        parts = []
        server = obs.get("server")
        if isinstance(server, str):
            parts.append(f"## 服务器状态\n{server}")
        else:
            parts.append(
                f"## 服务器状态\n版本: {server.version}, "
                f"玩家: {server.online_players}/{server.max_players}, "
                f"TPS: {server.tps}, 世界: {server.worlds}"
            )

        world = obs.get("world")
        if isinstance(world, str):
            parts.append(f"## 世界状态\n{world}")
        else:
            parts.append(
                f"## 世界状态\n世界: {world.name}, 时间: {world.time} ticks, "
                f"天气: {world.weather}, 难度: {world.difficulty}"
            )

        current_world = obs.get("current_world")
        if current_world:
            parts.append(
                f"## 当前世界\n{current_world}"
                f"（带 world 参数的工具默认作用于该世界）"
            )

        worlds = obs.get("worlds")
        if isinstance(worlds, list) and worlds:
            world_lines = "\n".join(
                f"- {w.get('name')} (维度={w.get('dimension')}, "
                f"在线玩家={w.get('player_count')})"
                for w in worlds
            )
            parts.append(f"## 已加载世界 ({len(worlds)})\n{world_lines}")

        players = obs.get("players")
        if isinstance(players, list) and players:
            player_list = "\n".join(
                f"- {p.name}: 位置({p.x:.1f},{p.y:.1f},{p.z:.1f}), "
                f"HP={p.health:.0f}/{p.max_health:.0f}, 世界={p.world}"
                for p in players
            )
            parts.append(f"## 在线玩家 ({len(players)})\n{player_list}")
        elif not isinstance(players, str):
            parts.append("## 在线玩家\n无")

        return "\n\n".join(parts)

    # ── 消息发送 ────────────────────────────────────────────────
    # 核心语义：每次 send_message 是一次独立任务，新建任务级上下文（ShortTermMemory）。
    # 三层隔离边界：Session（连接外壳）→ Task（全新 short_term）→ SubGoal（快照/注册表）。
    # 不保留任何跨任务消息残渣——需要引用前任务成果时，查询世界状态即可。

    def send_message(
        self,
        goal: str,
        task_id: Optional[str] = None,
        task_control: Optional["TaskControl"] = None,
        on_progress: Optional[Callable] = None,
        max_steps: Optional[int] = None,
    ) -> str:
        """在本次会话中执行一个独立任务并返回结果。

        每次调用新建任务级 ShortTermMemory，并以其构造本次 Turn 的
        Supervisor/Executor；任务结束 short_term 随 Turn 丢弃，不残留到
        下一次调用（杜绝跨任务模式污染）。

        Args:
            goal: 自然语言目标描述
            task_id: Turn ID（Web 模式传入，用于事件取回）
            task_control: 外部注入的 TaskControl（Web 模式）
            on_progress: 实时进度回调
            max_steps: 最大 LLM 迭代次数

        Returns:
            执行结果文本

        Raises:
            RuntimeError: 会话已结束或正在执行时调用
        """
        if self.status == "ended":
            raise RuntimeError(f"Session {self.session_id} 已结束，无法发送消息")
        if self.status == "running":
            raise RuntimeError(f"Session {self.session_id} 正在执行中，请等待完成")

        self.status = "running"
        self.updated_at = time.time()

        # 任务级上下文：单点构造（唯一入口）。Session 不持有，
        # 每任务新建 ShortTermMemory 及对应的 Supervisor/Executor。
        ctx = self._runtime.runtime_ctx
        short_term = ShortTermMemory(
            max_messages=self._runtime.config.short_term_max_messages
        )
        executor = Executor(ctx, short_term)
        supervisor = Supervisor(ctx, short_term, executor)

        # 创建 Turn
        from ..runtime import TaskControl, TaskObserver
        turn = Turn(
            turn_id=task_id or uuid.uuid4().hex[:12],
            goal=goal,
        )
        if task_control is not None:
            turn.task_control = task_control
        if task_id is None and task_control is None:
            turn.task_control = TaskControl(turn.turn_id)
        turn.observer = TaskObserver(task_id=turn.turn_id, on_progress=on_progress)
        turn.observer.record_task_start()

        try:
            # 观察 → 写入本次任务的全新上下文
            observation = self._observe()
            obs_text = self._format_observation(observation)
            short_term.add_world_snapshot(observation)
            short_term.add_message("system", f"## 当前世界状态\n{obs_text}")
            turn.observer.emit("log", f"[Session] 观察完成，当前世界: {self._current_world or '未知'}")

            # 委托 Supervisor 执行
            run_result = supervisor.run(
                goal,
                max_total_steps=max_steps,
                on_progress=on_progress,
                current_world=self._current_world,
                task_control=turn.task_control,
                observer=turn.observer,
            )

            # 依据 Supervisor 的结构化结果判定最终状态
            if run_result.cancelled:
                turn.finish("cancelled", run_result.summary)
            elif run_result.success:
                turn.finish("completed", run_result.summary)
            else:
                turn.finish("failed", run_result.summary)

            self._persist_turn(turn)
            return run_result.summary

        except Exception as e:
            result = f"任务执行异常: {e}"
            turn.finish("failed", result)
            turn.observer.record_error()
            turn.observer.emit("log", f"[Session] 任务异常: {e}")
            self._persist_turn(turn)
            raise
        finally:
            self.turns.append(turn)
            self.status = "idle"
            self.updated_at = time.time()

    def end(self) -> None:
        """结束会话（不可逆）。"""
        self.status = "ended"

    # ── 持久化 ──────────────────────────────────────────────────

    def _persist_turn(self, turn: Turn) -> None:
        """将 Turn 执行结果持久化到 tasks 表。"""
        turn.observer.record_task_duration(
            (turn.finished_at or time.time()) - turn.started_at,
            turn.status,
        )
        if not turn.turn_id:
            return
        try:
            from ..storage import get_repository
            repo = get_repository()
            error_msg = turn.result if turn.status == "failed" else None
            repo.update_task_status(
                turn.turn_id, turn.status,
                result=(turn.result or "")[:2000],
                error=error_msg,
            )
        except Exception:
            pass  # 持久化失败不影响执行结果
