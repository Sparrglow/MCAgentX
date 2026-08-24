"""World 子命名空间：世界观测与写操作。"""

from typing import Any, Callable, Dict, Optional
from urllib.parse import urlencode

from ..world import WorldState
from ..action import ActionResult, parse_action_result


class WorldNamespace:
    """世界域命名空间，组合持有共享 `_request`（低耦合，不继承 BridgeClient）。"""

    def __init__(self, request: Callable[..., Dict[str, Any]]) -> None:
        self._request = request

    def get(self, world_name: Optional[str] = None) -> WorldState:
        """获取世界状态。"""
        params = {}
        if world_name:
            params["world"] = world_name
        qs = "?" + urlencode(params) if params else ""
        data = self._request("GET", f"/api/v1/world{qs}")
        w = data.get("data") or {}
        return WorldState(
            name=w.get("name", ""),
            dimension=w.get("dimension", ""),
            time=w.get("time", 0),
            full_time=w.get("fullTime", 0),
            is_thundering=w.get("isThundering", False),
            has_storm=w.get("hasStorm", False),
            weather=w.get("weather", "CLEAR"),
            difficulty=w.get("difficulty", "EASY"),
            seed=w.get("seed", 0),
            max_height=w.get("maxHeight", 256),
            sea_level=w.get("seaLevel", 63),
            game_mode=w.get("gameMode", "SURVIVAL"),
            game_rules=w.get("gameRules", {}),
            player_count=w.get("playerCount", 0),
            entity_count=w.get("entityCount", 0),
            loaded_chunks=w.get("loadedChunks", 0),
        )

    def set_time(self, time: int, world: Optional[str] = None) -> ActionResult:
        body = {"time": time}
        if world:
            body["world"] = world
        return parse_action_result(self._request("POST", "/api/v1/world/time", body))

    def set_weather(self, weather: str, world: Optional[str] = None) -> ActionResult:
        body = {"weather": weather}
        if world:
            body["world"] = world
        return parse_action_result(self._request("POST", "/api/v1/world/weather", body))

    def set_gamerule(self, rule: str, value: str, world: Optional[str] = None) -> ActionResult:
        body = {"rule": rule, "value": value}
        if world:
            body["world"] = world
        return parse_action_result(self._request("POST", "/api/v1/world/gamerule", body))

    def particle(
        self,
        type: str,
        x: float,
        y: float,
        z: float,
        count: int = 0,
        offset: float = 0,
        speed: float = 0,
        world: Optional[str] = None,
    ) -> ActionResult:
        body = {
            "type": type, "x": x, "y": y, "z": z,
            "count": count, "offset": offset, "speed": speed,
        }
        if world:
            body["world"] = world
        return parse_action_result(self._request("POST", "/api/v1/world/particle", body))

    def set_difficulty(self, difficulty: str, world: Optional[str] = None) -> ActionResult:
        body = {"difficulty": difficulty}
        if world:
            body["world"] = world
        return parse_action_result(self._request("POST", "/api/v1/world/difficulty", body))