"""Scoreboard 子命名空间：记分板写操作。"""

from typing import Any, Callable, Dict, Optional

from ..action import ActionResult, parse_action_result


class ScoreboardNamespace:
    """记分板域命名空间，组合持有共享 `_request`（低耦合，不继承 BridgeClient）。"""

    def __init__(self, request: Callable[..., Dict[str, Any]]) -> None:
        self._request = request

    def op(
        self,
        op: str,
        objective: Optional[str] = None,
        target: Optional[str] = None,
        value: Optional[int] = None,
        criteria: Optional[str] = None,
    ) -> ActionResult:
        body: Dict[str, Any] = {"op": op}
        if objective is not None:
            body["objective"] = objective
        if target is not None:
            body["target"] = target
        if value is not None:
            body["value"] = value
        if criteria is not None:
            body["criteria"] = criteria
        return parse_action_result(self._request("POST", "/api/v1/scoreboard/op", body))