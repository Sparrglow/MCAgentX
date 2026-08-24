"""Inventory 子命名空间：玩家背包观测与写操作。"""

from typing import Any, Callable, Dict

from ..action import ActionResult, parse_action_result


class InventoryNamespace:
    """背包域命名空间，组合持有共享 `_request`（低耦合，不继承 BridgeClient）。"""

    def __init__(self, request: Callable[..., Dict[str, Any]]) -> None:
        self._request = request

    def get(self, player: str) -> Dict[str, Any]:
        """获取玩家背包（返回 data 字段内容）。"""
        data = self._request("GET", f"/api/v1/inventory/{player}")
        return data.get("data") or {}

    def add(self, player: str, item: str, amount: int = 1, slot: int = -1) -> ActionResult:
        body = {"item": item, "amount": amount, "slot": slot}
        return parse_action_result(self._request("POST", f"/api/v1/inventory/{player}/add", body))

    def remove(self, player: str, item: str, amount: int = 1, slot: int = -1) -> ActionResult:
        body = {"item": item, "amount": amount, "slot": slot}
        return parse_action_result(
            self._request("POST", f"/api/v1/inventory/{player}/remove", body)
        )

    def replace_item(self, player: str, slot: int, item: str, amount: int = 1) -> ActionResult:
        body = {"slot": slot, "item": item, "amount": amount}
        return parse_action_result(
            self._request("POST", f"/api/v1/inventory/{player}/replace-item", body)
        )