"""Blocks 子命名空间：方块观测与写操作。"""

from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlencode

from ..world import BlockState
from ..action import ActionResult, parse_action_result


class BlocksNamespace:
    """方块域命名空间，组合持有共享 `_request`（低耦合，不继承 BridgeClient）。"""

    def __init__(self, request: Callable[..., Dict[str, Any]]) -> None:
        self._request = request

    def get(self, x: int, y: int, z: int, world: Optional[str] = None) -> BlockState:
        """获取单个方块状态。"""
        params = {"x": x, "y": y, "z": z}
        if world:
            params["world"] = world
        qs = "?" + urlencode(params)
        data = self._request("GET", f"/api/v1/blocks{qs}")
        return self._parse_block(data.get("data") or {})

    def scan(
        self,
        x1: int, y1: int, z1: int,
        x2: int, y2: int, z2: int,
        world: Optional[str] = None,
    ) -> List[BlockState]:
        """扫描矩形区域内的方块（上限 32768）。"""
        params = {"x1": x1, "y1": y1, "z1": z1, "x2": x2, "y2": y2, "z2": z2}
        if world:
            params["world"] = world
        qs = "?" + urlencode(params)
        data = self._request("GET", f"/api/v1/blocks/area{qs}")
        items = (data.get("data") or {}).get("blocks", [])
        return [self._parse_block(b) for b in items]

    def set(self, x: int, y: int, z: int, type: str, world: Optional[str] = None, tool: Optional[str] = None) -> ActionResult:
        """放置方块（type=air 时等价移除）。tool 透传 Bridge，用于 verify_* 事件关联。"""
        body = {"x": x, "y": y, "z": z, "type": type}
        if world:
            body["world"] = world
        if tool:
            body["tool"] = tool
        return parse_action_result(self._request("POST", "/api/v1/blocks/set", body))

    def fill(
        self,
        x1: int, y1: int, z1: int,
        x2: int, y2: int, z2: int,
        to_type: str,
        from_type: Optional[str] = None,
        world: Optional[str] = None,
        tool: Optional[str] = None,
    ) -> ActionResult:
        """在区域内填充方块。"""
        body = {
            "x1": x1, "y1": y1, "z1": z1,
            "x2": x2, "y2": y2, "z2": z2,
            "to_type": to_type,
        }
        if from_type:
            body["from_type"] = from_type
        if world:
            body["world"] = world
        if tool:
            body["tool"] = tool
        return parse_action_result(self._request("POST", "/api/v1/blocks/fill", body))

    def clone(
        self,
        x1: int, y1: int, z1: int,
        x2: int, y2: int, z2: int,
        dx: int, dy: int, dz: int,
        mask: bool = False,
        world: Optional[str] = None,
        tool: Optional[str] = None,
    ) -> ActionResult:
        """克隆区域内方块到目标偏移。"""
        body = {
            "x1": x1, "y1": y1, "z1": z1,
            "x2": x2, "y2": y2, "z2": z2,
            "dx": dx, "dy": dy, "dz": dz,
            "mask": mask,
        }
        if world:
            body["world"] = world
        if tool:
            body["tool"] = tool
        return parse_action_result(self._request("POST", "/api/v1/blocks/clone", body))

    @staticmethod
    def _parse_block(b: Dict[str, Any]) -> BlockState:
        return BlockState(
            x=b.get("x", 0),
            y=b.get("y", 0),
            z=b.get("z", 0),
            world=b.get("world", ""),
            type=b.get("type", "AIR"),
            material=b.get("material", ""),
            is_solid=b.get("isSolid", False),
            is_flammable=b.get("isFlammable", False),
            is_burnable=b.get("isBurnable", False),
            is_occluding=b.get("isOccluding", False),
            is_empty=b.get("isEmpty", True),
            is_liquid=b.get("isLiquid", False),
            hardness=b.get("hardness", 0.0),
            blast_resistance=b.get("blastResistance", 0.0),
            light_level=b.get("lightLevel", 0),
            block_data=b.get("blockData", {}),
        )