"""Long-term memory with SQLite persistence (v1.1 D.4 migration).

底层从 JSON 文件迁移到 tasks.db（SQLite），解决三个叠加缺陷：
- 缺陷 A：并发写入无锁 → 复用 TaskRepository 全局锁
- 缺陷 B：记忆未注入 Agent prompt → summarize_for_llm 增加 world 过滤
- 缺陷 C：数据源分散 → 统一到 tasks.db

接口保持完全兼容（remember_*/recall_*/get_all_*），调用方零改动。
所有操作在 repository 的全局锁内串行执行。

迁移策略：
- __init__ 检测旧 agent_memory.json，存在则导入 SQLite 并重命名为 .migrated
- 幂等：已迁移则跳过
- 接口兼容：方法签名不变，底层换存储
"""
import os
from typing import Dict, Any, List, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from ..storage.repository import TaskRepository


class LongTermMemory:
    """SQLite-backed persistent memory for the AI Agent.

    Stores:
    - players: Known players and their metadata
    - locations: Named locations in the world (with world field for multi-world isolation)
    - events: Significant past events
    - facts: General knowledge about the world

    All operations delegate to TaskRepository, inheriting its global lock
    for thread-safe concurrent access from event callbacks, task threads,
    and web API requests.

    Usage:
        # Agent 初始化时传入 repository
        mem = LongTermMemory(repository=repo, legacy_json_path="agent_memory.json")
        mem.remember_player("Player1", {"notes": "likes building"})
        summary = mem.summarize_for_llm(current_world="world")
    """

    def __init__(
        self,
        repository: Optional["TaskRepository"] = None,
        legacy_json_path: str = "agent_memory.json",
    ):
        """初始化长期记忆。

        Args:
            repository: TaskRepository 实例。None 时延迟初始化（首次调用时从全局单例获取）。
            legacy_json_path: 旧 JSON 文件路径，用于一次性迁移。
        """
        self._repo: Optional["TaskRepository"] = repository
        self._legacy_json_path = legacy_json_path
        self._migrated = False

        # 延迟迁移：repository 可能在 LongTermMemory 构造时尚未创建
        # （Agent.__init__ 中 LongTermMemory 先于 repository 初始化的场景）
        if self._repo is not None:
            self._migrate_from_json()

    # ── 内部：确保 repository 可用 ──

    def _ensure_repo(self) -> "TaskRepository":
        """获取 repository 实例，延迟初始化时从全局单例获取。"""
        if self._repo is None:
            from ..storage import get_repository
            self._repo = get_repository()
            # 首次获取时执行迁移
            if not self._migrated:
                self._migrate_from_json()
        return self._repo

    # ── JSON → SQLite 迁移（幂等）──

    def _migrate_from_json(self) -> None:
        """一次性迁移：检测 agent_memory.json，导入到 SQLite 后重命名为 .migrated。

        幂等：已迁移或文件不存在则跳过。
        """
        if self._migrated:
            return
        self._migrated = True

        if not self._legacy_json_path or not os.path.exists(self._legacy_json_path):
            return

        import json
        try:
            with open(self._legacy_json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, IOError):
            return

        if not isinstance(data, dict):
            return

        repo = self._ensure_repo()
        count = 0

        # 迁移玩家
        for name, info in data.get("players", {}).items():
            if isinstance(info, dict):
                repo.upsert_player_memory(name, info)
                count += 1

        # 迁移地点
        for name, loc in data.get("locations", {}).items():
            if isinstance(loc, dict) and "x" in loc and "world" in loc:
                repo.upsert_location_memory(
                    name,
                    float(loc["x"]), float(loc["y"]), float(loc["z"]),
                    loc["world"],
                    loc.get("desc", loc.get("description", "")),
                )
                count += 1

        # 迁移事件
        for ev in data.get("events", []):
            if isinstance(ev, dict) and "type" in ev:
                repo.append_event_memory(
                    ev["type"],
                    ev.get("description", ""),
                    ev.get("timestamp"),
                    ev.get("world"),
                )
                count += 1

        # 迁移事实
        for fact in data.get("facts", []):
            if isinstance(fact, str):
                repo.upsert_fact_memory(fact)
                count += 1

        if count > 0:
            # 重命名旧文件为 .migrated（不删除，保留备份）
            migrated_path = self._legacy_json_path + ".migrated"
            try:
                os.rename(self._legacy_json_path, migrated_path)
                print(f"[LongTermMemory] 从 JSON 迁移 {count} 条记忆到 SQLite，"
                      f"旧文件已重命名为 {migrated_path}")
            except OSError:
                pass

    # ── Player Memory ────────────────────────────────────────────

    def remember_player(
        self,
        name: str,
        facts: Dict[str, Any],
        importance: int = 0,
    ) -> None:
        """Record or update information about a player.

        Args:
            name: Player name
            facts: Dictionary of facts about the player.
                   Special keys: first_seen, last_seen, last_join, join_count, notes.
                   Other keys stored in extra JSON column.
            importance: Priority level (higher = more important)
        """
        self._ensure_repo().upsert_player_memory(name, facts, importance)

    def recall_player(self, name: str) -> Optional[Dict[str, Any]]:
        """Get stored information about a player."""
        return self._ensure_repo().get_player_memory(name)

    def get_all_players(self) -> Dict[str, Dict[str, Any]]:
        """Get all stored players, keyed by name."""
        return self._ensure_repo().list_player_memories()

    # ── Location Memory ──────────────────────────────────────────

    def remember_location(
        self,
        name: str,
        x: float,
        y: float,
        z: float,
        world: str,
        desc: str = "",
        importance: int = 0,
    ) -> None:
        """Record a named location.

        Args:
            name: Location name (e.g., "spawn_house", "diamond_mine")
            x, y, z: Coordinates
            world: World name (required, for multi-world isolation)
            desc: Human-readable description
            importance: Priority level
        """
        self._ensure_repo().upsert_location_memory(
            name, x, y, z, world, desc, importance
        )

    def recall_location(self, name: str) -> Optional[Dict[str, Any]]:
        """Get a stored location by name."""
        return self._ensure_repo().get_location_memory(name)

    def get_all_locations(self, world: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
        """Get all stored locations, optionally filtered by world.

        Args:
            world: If provided, only return locations in this world.
                   None returns all locations.
        """
        return self._ensure_repo().list_location_memories(world)

    # ── Event Memory ─────────────────────────────────────────────

    def remember_event(
        self,
        event_type: str,
        description: str,
        timestamp: Optional[int] = None,
        world: Optional[str] = None,
    ) -> None:
        """Record a significant event.

        Args:
            event_type: Event type (e.g., "player_chat", "player_death", "task_completed")
            description: Human-readable description
            timestamp: Unix timestamp (default: now)
            world: World name where the event occurred (None for server-wide events)
        """
        self._ensure_repo().append_event_memory(
            event_type, description, timestamp, world
        )

    def recall_recent_events(
        self,
        n: int = 20,
        world: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Get the most recent n events, optionally filtered by world.

        Args:
            n: Number of events to return
            world: If provided, only return events in this world (or server-wide events).
                   None returns all events.
        """
        return self._ensure_repo().list_event_memories(n, world)

    # ── Fact Memory ──────────────────────────────────────────────

    def remember_fact(self, fact: str, importance: int = 0) -> None:
        """Record a general fact about the world.

        Args:
            fact: A single fact string (e.g., "Player1 likes oak wood")
            importance: Priority level
        """
        self._ensure_repo().upsert_fact_memory(fact, importance)

    def get_all_facts(self) -> List[Dict[str, Any]]:
        """Get all stored facts (sorted by importance DESC)."""
        return self._ensure_repo().list_fact_memories()

    # ── LLM Summary (core: world filtering + injection-ready) ────

    def summarize_for_llm(self, current_world: Optional[str] = None) -> str:
        """Generate a compact summary of long-term memory for LLM context.

        Args:
            current_world: Current world name. When provided, locations and events
                           are filtered to prioritize this world; other-world
                           locations are shown with a warning prefix.
                           None returns all data without filtering.

        Returns:
            A string suitable for inclusion in the system prompt.
            Returns "暂无长期记忆" if no data exists.
        """
        parts = []

        # ── Players (no world dimension, sorted by importance, top-10) ──
        players = self.get_all_players()
        if players:
            sorted_players = sorted(
                players.items(),
                key=lambda x: x[1].get("importance", 0),
                reverse=True,
            )
            parts.append("已知玩家:")
            for name, info in sorted_players[:10]:
                notes = f" - {info['notes']}" if info.get("notes") else ""
                parts.append(
                    f"  - {name}: 加入 {info.get('join_count', 0)} 次{notes}"
                )

        # ── Locations (world-filtered) ──
        all_locations = self.get_all_locations()
        if current_world:
            same_world = {
                k: v for k, v in all_locations.items()
                if v.get("world") == current_world
            }
            other_world = {
                k: v for k, v in all_locations.items()
                if v.get("world") != current_world
            }
        else:
            same_world = all_locations
            other_world = {}

        if same_world:
            label = f"当前世界({current_world})已知地点:" if current_world else "已知地点:"
            parts.append(label)
            for name, loc in same_world.items():
                desc = f" ({loc['description']})" if loc.get("description") else ""
                parts.append(
                    f"  - {name}: ({loc['x']:.0f}, {loc['y']:.0f}, {loc['z']:.0f}){desc}"
                )

        if other_world:
            parts.append("其他世界地点（仅供参考，勿在当前世界操作）:")
            for name, loc in list(other_world.items())[:5]:
                parts.append(
                    f"  - {name}: ({loc['x']:.0f}, {loc['y']:.0f}, {loc['z']:.0f}) "
                    f"在 {loc.get('world', '?')}"
                )

        # ── Facts (no world dimension, sorted by importance, top-10) ──
        facts = self.get_all_facts()
        if facts:
            parts.append("已知事实:")
            for f in facts[:10]:
                fact_text = f.get("fact", str(f)) if isinstance(f, dict) else str(f)
                parts.append(f"  - {fact_text}")

        # ── Recent events (world-filtered, top-5) ──
        recent_events = self.recall_recent_events(5, current_world)
        if recent_events:
            parts.append("近期事件:")
            for ev in recent_events:
                parts.append(f"  - [{ev.get('type', '?')}] {ev.get('description', '')}")

        return "\n".join(parts) if parts else "暂无长期记忆"
