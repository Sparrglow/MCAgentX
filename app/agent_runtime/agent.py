"""Minecraft AI Agent — Observe-Understand-Plan-Act-Feedback loop.

Phase 3: Agent 退化为门面 + 默认 Session 持有者。
- AgentRuntime: 进程级基础设施（LLM/Bridge/Knowledge/ToolRegistry）
- Session: 会话外壳（连接/UI 入口，任务级上下文隔离，不跨 Turn 共享）
- agent.run() → 委托给默认 Session.send_message()

Usage:
    from agent_runtime import Agent, AgentConfig

    config = AgentConfig()
    agent = Agent(config)
    agent.start()
    result = agent.run("建造一个 5x5 的石头平台在出生点")
    agent.stop()
"""

import time
from typing import Dict, Any, Optional, TYPE_CHECKING

from minecraft_sdk import EventTypes, EventMessage

if TYPE_CHECKING:
    from .runtime.task_control import TaskControl
    from mcax.services import ServiceRegistry

from .config import AgentConfig
from .runtime.agent_runtime import AgentRuntime
from .session import Session


class Agent:
    """Minecraft AI Agent with Supervisor + Executor architecture.

    Agent 现在是门面层，持有：
    - _runtime: AgentRuntime（基础设施）
    - _session: Session（会话外壳；短期记忆/行为组件按任务瞬时创建，不跨 Turn 共享）

    Example:
        config = AgentConfig()
        config.llm_model = "gpt-4o"

        agent = Agent(config)
        agent.start()
        result = agent.run("将时间设为正午，然后给 Player1 一把钻石剑")
        print(result)
        agent.stop()
    """

    def __init__(
        self,
        config: Optional[AgentConfig] = None,
        registry: Optional["ServiceRegistry"] = None,
    ):
        # ── 基础设施层（进程单例）────────────────────────────────
        # M2-2：优先复用装配好的 agent:runtime（模块/bootstrap 路径），
        # 避免重复构造基础设施；registry 为空时降级自建。
        if registry is not None and registry.has("agent:runtime"):
            from mcax.services import ServiceRegistry  # noqa: F401  # 仅类型
            self._runtime = registry.get("agent:runtime")
        else:
            from .runtime.agent_runtime import AgentRuntime
            self._runtime = AgentRuntime(config, registry=registry)

        # ── 默认会话（任务级隔离的会话外壳）─────────────────────
        # 会话级组件（ShortTermMemory/Supervisor/Executor）不在此持有，
        # 由 Session.send_message 按任务瞬时创建；会话状态（_current_world）
        # 由 Session 统一管理。
        self._session = Session(self._runtime, user_id="default")

        self._events_started = False

    # ── 属性代理 ────────────────────────────────────────────────
    # bridge/llm/knowledge 等基础设施属性 → AgentRuntime
    # short_term/executor/supervisor → Session
    # _current_world → Session（property 代理，确保双源统一）

    @property
    def _current_world(self) -> Optional[str]:
        """当前世界（统一来源：Session），避免 Agent/Session 双源不一致。"""
        return self._session._current_world

    def __getattr__(self, name: str):
        """代理链：AgentRuntime → Session → AttributeError。"""
        if name.startswith('_'):
            raise AttributeError(f"'{type(self).__name__}' has no attribute '{name}'")
        try:
            return getattr(self._runtime, name)
        except AttributeError:
            pass
        try:
            return getattr(self._session, name)
        except AttributeError:
            raise AttributeError(f"'{type(self).__name__}' has no attribute '{name}'")

    # ── Event Handling ──────────────────────────────────────────

    def _setup_event_handlers(self) -> None:
        """Register event handlers for key event types."""
        self.events.on(EventTypes.PLAYER_JOIN)(self._on_player_join)
        self.events.on(EventTypes.PLAYER_QUIT)(self._on_player_quit)
        self.events.on(EventTypes.PLAYER_CHAT)(self._on_player_chat)
        self.events.on(EventTypes.PLAYER_DEATH)(self._on_player_death)
        self.events.on_any(self._on_any_event)
        self.events.on_connection(self._on_event_connection)

    def _publish_dashboard_event(self, event_type: str, payload: Dict[str, Any]) -> None:
        """向全局 SSE 总线的仪表盘通道广播 Minecraft 事件。"""
        try:
            from .runtime import get_event_bus
            bus = get_event_bus()
        except Exception:
            return
        event = {
            "seq": 0,
            "type": event_type,
            "timestamp": time.time(),
            "payload": payload,
        }
        if "message" in payload and isinstance(payload["message"], str):
            event["message"] = payload["message"]
        bus.publish("GLOBAL:DASHBOARD", event)

    def _on_event_connection(self, connected: bool, code: str, message: str) -> None:
        self._publish_dashboard_event("event_connection", {
            "connected": connected,
            "code": code,
            "message": message,
        })

    def _on_any_event(self, event: EventMessage) -> None:
        self._publish_dashboard_event(event.type, dict(event.data))

    def _on_player_join(self, event: EventMessage) -> None:
        name = event.data.get("name", "?")
        self.long_term.remember_player(name, {"last_join": event.timestamp})
        player = self.long_term.recall_player(name)
        if player:
            self.long_term.remember_player(
                name, {"join_count": player.get("join_count", 0) + 1}
            )

    def _on_player_quit(self, event: EventMessage) -> None:
        name = event.data.get("name", "?")
        self.long_term.remember_player(name, {"last_seen": event.timestamp})

    def _on_player_chat(self, event: EventMessage) -> None:
        name = event.data.get("name", "?")
        message = event.data.get("message", "")
        self.long_term.remember_event("player_chat", f"{name}: {message}", event.timestamp)

    def _on_player_death(self, event: EventMessage) -> None:
        name = event.data.get("name", "?")
        death_msg = event.data.get("deathMessage", "")
        self.long_term.remember_event("player_death", f"{name} died: {death_msg}", event.timestamp)

    # ── Observation ─────────────────────────────────────────────

    def resolve_current_world(self, players: list) -> Optional[str]:
        """从在线玩家解析 Agent 默认操作世界（委托给 Session）。"""
        return self._session._resolve_current_world(players)

    # ── Lifecycle ───────────────────────────────────────────────

    def start(self) -> None:
        """启动事件监听（注册 handlers + 启动 WebSocket）。"""
        if not self._events_started:
            self._setup_event_handlers()
            self._runtime.start()          # 启动 WebSocket 连接
            self._events_started = True
            print("[Agent] 事件监听已启动")

    def stop(self) -> None:
        """停止事件监听，清理资源。"""
        self._runtime.stop()              # 关闭 WebSocket + HTTP + 保存记忆
        self._events_started = False
        print("[Agent] 已停止")

    # ── Main Loop ───────────────────────────────────────────────

    def run(self, goal: str, max_steps: int = None, on_progress=None,
            task_id: Optional[str] = None,
            task_control: Optional["TaskControl"] = None) -> str:
        """执行目标（委托给默认 Session）。

        任务级隔离：每次 run 都是一次独立任务，Session 新建任务级上下文，
        任务结束即丢弃，不跨 run 共享；不引用上一次 run 的对话历史。
        """
        if not self._events_started:
            self.start()

        # 委托给 Session（Session 负责 observe → supervisor.run → 持久化）
        result = self._session.send_message(
            goal,
            task_id=task_id,
            task_control=task_control,
            on_progress=on_progress,
            max_steps=max_steps,
        )
        return result

    def run_interactive(self) -> None:
        """Interactive mode: continuously accept goals from the user."""
        self.start()
        print("Minecraft AI Agent - 交互模式 (Supervisor + Executor)")
        print("输入目标开始执行，输入 'quit' 退出")
        print("命令: 'memory' 查看长期记忆, 'status' 查看服务器状态")

        try:
            while True:
                try:
                    goal = input("\n> 目标: ").strip()
                except (EOFError, KeyboardInterrupt):
                    break
                if goal.lower() in ("quit", "exit", "q"):
                    break
                if not goal:
                    continue
                if goal.lower() == "memory":
                    summary = self.long_term.summarize_for_llm()
                    print(f"\n长期记忆:\n{summary}")
                    continue
                if goal.lower() == "status":
                    try:
                        status = self.bridge.status()
                        print(f"\n服务器: {status.version}")
                        print(f"玩家: {status.online_players}/{status.max_players}")
                        print(f"TPS: {status.tps}")
                    except Exception as e:
                        print(f"获取状态失败: {e}")
                    continue
                self.run(goal)
        finally:
            self.stop()

    # ── Context Manager ─────────────────────────────────────────

    def __enter__(self) -> "Agent":
        self.start()
        return self

    def __exit__(self, *args) -> None:
        self.stop()
