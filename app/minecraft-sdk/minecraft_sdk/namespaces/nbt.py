"""NBT 子命名空间：结构化 NBT 读写（通用实体/方块实体）。"""

from typing import Any, Callable, Dict, Optional

from ..action import ActionResult, parse_action_result


class NbtNamespace:
    """NBT 域命名空间，组合持有共享 `_request`（低耦合，不继承 BridgeClient）。"""

    def __init__(self, request: Callable[..., Dict[str, Any]]) -> None:
        self._request = request

    def get(self, target_type: str, target: str, world: Optional[str] = None) -> Dict[str, Any]:
        """读取目标（entity 选择器 / block 坐标）的完整 NBT。

        返回 ``{target_type, target, nbt}``，``nbt`` 为 SNBT 字符串。
        """
        body = {"target_type": target_type, "target": target}
        if world:
            body["world"] = world
        data = self._request("POST", "/api/v1/nbt/get", body)
        return data.get("data") or {}

    def merge(self, target_type: str, target: str, nbt: str, world: Optional[str] = None) -> ActionResult:
        """向目标合并写入 NBT（``nbt`` 为 SNBT 字符串，如 ``{Health:20.0f}``）。"""
        body = {"target_type": target_type, "target": target, "nbt": nbt}
        if world:
            body["world"] = world
        return parse_action_result(self._request("POST", "/api/v1/nbt/merge", body))