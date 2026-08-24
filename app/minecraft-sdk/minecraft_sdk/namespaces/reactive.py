"""Reactive 子命名空间：响应式规则（既有端点，非结构化四字段）。"""

from typing import Any, Callable, Dict, Optional


class ReactiveNamespace:
    """响应式规则域命名空间，组合持有共享 `_request`（低耦合，不继承 BridgeClient）。

    reactive 端点是既有保留端点，响应 data 为自定义结构（rule map / list / message），
    不套 ActionResult，因此直接返回 `_request` 的原始响应 dict。
    """

    def __init__(self, request: Callable[..., Dict[str, Any]]) -> None:
        self._request = request

    def register(
        self,
        event_type: str,
        action_type: str,
        condition: Optional[Dict] = None,
        action_data: Optional[Dict] = None,
    ) -> Dict[str, Any]:
        body = {
            "event_type": event_type,
            "action_type": action_type,
            "condition": condition or {},
            "action_data": action_data or {},
        }
        return self._request("POST", "/api/v1/reactive/rules", body)

    def list(self) -> Dict[str, Any]:
        return self._request("GET", "/api/v1/reactive/rules")

    def remove(self, rule_id: str) -> Dict[str, Any]:
        return self._request("DELETE", f"/api/v1/reactive/rules/{rule_id}")