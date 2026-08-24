"""Structures 子命名空间：结构保存/加载。"""

from typing import Any, Callable, Dict, Optional

from ..action import ActionResult, parse_action_result


class StructuresNamespace:
    """结构域命名空间，组合持有共享 `_request`（低耦合，不继承 BridgeClient）。"""

    def __init__(self, request: Callable[..., Dict[str, Any]]) -> None:
        self._request = request

    def save(
        self,
        name: str,
        x1: int, y1: int, z1: int,
        x2: int, y2: int, z2: int,
        world: Optional[str] = None,
    ) -> ActionResult:
        body = {
            "name": name,
            "x1": x1, "y1": y1, "z1": z1,
            "x2": x2, "y2": y2, "z2": z2,
        }
        if world:
            body["world"] = world
        return parse_action_result(self._request("POST", "/api/v1/structures/save", body))

    def load(
        self,
        name: str,
        x: int,
        y: int,
        z: int,
        world: Optional[str] = None,
    ) -> ActionResult:
        body = {"name": name, "x": x, "y": y, "z": z}
        if world:
            body["world"] = world
        return parse_action_result(self._request("POST", "/api/v1/structures/load", body))