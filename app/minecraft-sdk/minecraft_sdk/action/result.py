"""ActionResult data class for action responses."""

from dataclasses import dataclass, field
from typing import Dict, Any, List, Optional


@dataclass
class ActionResult:
    """Result of an action performed on the Minecraft server.

    Attributes:
        success: Whether the action succeeded
        message: Human-readable description of the result
        data: Optional additional data returned by the action
        touched_objects: L2 对象注册表捕获源（Java 写操作的 touched_objects）。
            None = 本次无持久对象变更 / 纯读操作。
    """
    success: bool = False
    message: str = ""
    data: Dict[str, Any] = field(default_factory=dict)
    touched_objects: Optional[List[Dict[str, Any]]] = None

    def __repr__(self) -> str:
        status = "OK" if self.success else "FAIL"
        return f"ActionResult({status}, {self.message!r})"

    def __bool__(self) -> bool:
        return self.success


def parse_action_result(data: Dict[str, Any]) -> ActionResult:
    """从 Bridge 顶层响应 dict 解析 ActionResult（data["data"]）。"""
    result = data.get("data") or {}
    return ActionResult(
        success=result.get("success", False),
        message=result.get("message", ""),
        data=result.get("data") or {},
        touched_objects=result.get("touched_objects"),
    )