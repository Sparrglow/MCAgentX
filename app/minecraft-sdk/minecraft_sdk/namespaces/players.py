"""Players 子命名空间：玩家观测与写操作。"""

from typing import Any, Callable, Dict, List, Optional

from ..entity import PlayerState
from ..action import ActionResult, parse_action_result


class PlayersNamespace:
    """玩家域命名空间，组合持有共享 `_request`（低耦合，不继承 BridgeClient）。"""

    def __init__(self, request: Callable[..., Dict[str, Any]]) -> None:
        self._request = request

    def list(self) -> List[PlayerState]:
        """获取所有在线玩家。"""
        data = self._request("GET", "/api/v1/players")
        items = data.get("data") or []
        return [self._parse_player(p) for p in items]

    def get(self, name: str) -> PlayerState:
        """获取指定玩家（在线或离线）。"""
        data = self._request("GET", f"/api/v1/players/{name}")
        return self._parse_player(data.get("data") or {})

    def teleport(self, name: str, x: float, y: float, z: float,
                 yaw: float = 0, pitch: float = 0,
                 world: Optional[str] = None) -> ActionResult:
        body = {"x": x, "y": y, "z": z, "yaw": yaw, "pitch": pitch}
        if world:
            body["world"] = world
        return parse_action_result(self._request("POST", f"/api/v1/players/{name}/teleport", body))

    def message(self, name: str, message: str) -> ActionResult:
        return parse_action_result(
            self._request("POST", f"/api/v1/players/{name}/message", {"message": message})
        )

    def give(self, name: str, item: str, amount: int = 1) -> ActionResult:
        return parse_action_result(
            self._request("POST", f"/api/v1/players/{name}/give", {"item": item, "amount": amount})
        )

    def effect(self, name: str, effect: str, duration: int = 30,
               amplifier: int = 0) -> ActionResult:
        body = {"effect": effect, "duration": duration, "amplifier": amplifier}
        return parse_action_result(self._request("POST", f"/api/v1/players/{name}/effect", body))

    def set_gamemode(self, name: str, mode: str) -> ActionResult:
        return parse_action_result(
            self._request("POST", f"/api/v1/players/{name}/gamemode", {"mode": mode})
        )

    def add_xp(self, name: str, amount: int, levels: bool = False) -> ActionResult:
        body = {"amount": amount, "levels": levels}
        return parse_action_result(self._request("POST", f"/api/v1/players/{name}/xp", body))

    @staticmethod
    def _parse_player(p: Dict[str, Any]) -> PlayerState:
        return PlayerState(
            name=p.get("name", ""),
            uuid=p.get("uuid", ""),
            display_name=p.get("displayName", ""),
            health=p.get("health", 20.0),
            max_health=p.get("maxHealth", 20.0),
            food_level=p.get("foodLevel", 20),
            saturation=p.get("saturation", 5.0),
            level=p.get("level", 0),
            experience=p.get("experience", 0.0),
            game_mode=p.get("gameMode", "SURVIVAL"),
            world=p.get("world", ""),
            x=p.get("x", 0.0),
            y=p.get("y", 0.0),
            z=p.get("z", 0.0),
            yaw=p.get("yaw", 0.0),
            pitch=p.get("pitch", 0.0),
            is_sneaking=p.get("isSneaking", False),
            is_sprinting=p.get("isSprinting", False),
            is_flying=p.get("isFlying", False),
            is_online=p.get("isOnline", False),
            address=p.get("address", ""),
            last_played=p.get("lastPlayed", 0),
            equipment=p.get("equipment", {}),
            inventory_size=p.get("inventorySize", 0),
        )