"""Entities 子命名空间：实体观测与写操作。"""

from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlencode

from ..entity import EntityState
from ..action import ActionResult, parse_action_result


class EntitiesNamespace:
    """实体域命名空间，组合持有共享 `_request`（低耦合，不继承 BridgeClient）。"""

    def __init__(self, request: Callable[..., Dict[str, Any]]) -> None:
        self._request = request

    def nearby(
        self,
        x: float = 0.0,
        y: float = 0.0,
        z: float = 0.0,
        radius: float = 50.0,
        world: Optional[str] = None,
    ) -> List[EntityState]:
        """获取位置附近的实体（半径查询，现有端点）。"""
        params = {"x": x, "y": y, "z": z, "radius": radius}
        if world:
            params["world"] = world
        qs = "?" + urlencode(params)
        data = self._request("GET", f"/api/v1/entities{qs}")
        items = data.get("data") or []
        return [self._parse_entity(e) for e in items]

    def get(self, uuid: str) -> Dict[str, Any]:
        """获取单个实体的详细状态（含六槽位装备，Phase 1 5.3 端点）。

        1:1 映射：GET /api/v1/entities/{uuid}。实体不存在时 Bridge 返回
        404，经 ``_request`` 抛 ``BridgeError``（调用方决定是否按失败处理）。
        """
        data = self._request("GET", f"/api/v1/entities/{uuid}")
        return data.get("data") or {}

    def spawn(self, type: str, x: float, y: float, z: float,
              world: Optional[str] = None) -> ActionResult:
        body = {"type": type, "x": x, "y": y, "z": z}
        if world:
            body["world"] = world
        return parse_action_result(self._request("POST", "/api/v1/entities/spawn", body))

    def remove(self, uuid: str) -> ActionResult:
        return parse_action_result(self._request("POST", "/api/v1/entities/remove", {"uuid": uuid}))

    def teleport(self, uuid: str, x: float, y: float, z: float,
                 world: Optional[str] = None) -> ActionResult:
        body = {"uuid": uuid, "x": x, "y": y, "z": z}
        if world:
            body["world"] = world
        return parse_action_result(self._request("POST", "/api/v1/entities/teleport", body))

    def modify(self, uuid: str, attribute: str, value: float) -> ActionResult:
        body = {"uuid": uuid, "attribute": attribute, "value": value}
        return parse_action_result(self._request("POST", "/api/v1/entities/modify", body))

    def tag(self, target: str, tag: str, op: str) -> ActionResult:
        body = {"target": target, "tag": tag, "op": op}
        return parse_action_result(self._request("POST", "/api/v1/entities/tag", body))

    def damage(self, target: str, amount: float, world: Optional[str] = None) -> ActionResult:
        body = {"target": target, "amount": amount}
        if world:
            body["world"] = world
        return parse_action_result(self._request("POST", "/api/v1/entities/damage", body))

    @staticmethod
    def _parse_entity(e: Dict[str, Any]) -> EntityState:
        return EntityState(
            uuid=e.get("uuid", ""),
            type=e.get("type", ""),
            name=e.get("name", ""),
            world=e.get("world", ""),
            x=e.get("x", 0.0),
            y=e.get("y", 0.0),
            z=e.get("z", 0.0),
            health=e.get("health", 0.0),
            max_health=e.get("maxHealth", 0.0),
            is_alive=e.get("isAlive", True),
            has_ai=e.get("hasAI", False),
            custom_name=e.get("customName"),
            attributes=e.get("attributes", {}),
            metadata=e.get("metadata", {}),
        )