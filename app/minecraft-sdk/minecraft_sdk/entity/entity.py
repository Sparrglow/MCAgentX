"""Entity state and querying."""

from dataclasses import dataclass, field
from typing import Dict, Any, Optional


@dataclass
class EntityState:
    uuid: str = ""
    type: str = ""
    name: str = ""
    world: str = ""
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    health: float = 0.0
    max_health: float = 0.0
    is_alive: bool = True
    has_ai: bool = False
    custom_name: Optional[str] = None
    attributes: Dict[str, Any] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def maxHealth(self) -> float: return self.max_health
    @property
    def isAlive(self) -> bool: return self.is_alive
    @property
    def hasAI(self) -> bool: return self.has_ai
    @property
    def customName(self) -> Optional[str]: return self.custom_name

    def __repr__(self) -> str:
        return f"EntityState({self.type!r} {self.name!r} at {self.x:.1f},{self.y:.1f},{self.z:.1f})"