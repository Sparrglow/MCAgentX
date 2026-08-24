"""Player state and querying."""

from dataclasses import dataclass, field
from typing import Dict, Any


@dataclass
class PlayerState:
    name: str = ""
    uuid: str = ""
    display_name: str = ""
    health: float = 20.0
    max_health: float = 20.0
    food_level: int = 20
    saturation: float = 5.0
    level: int = 0
    experience: float = 0.0
    game_mode: str = "SURVIVAL"
    world: str = ""
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    yaw: float = 0.0
    pitch: float = 0.0
    is_sneaking: bool = False
    is_sprinting: bool = False
    is_flying: bool = False
    is_online: bool = False
    address: str = ""
    last_played: int = 0
    equipment: Dict[str, Any] = field(default_factory=dict)
    inventory_size: int = 0

    @property
    def displayName(self) -> str: return self.display_name
    @property
    def maxHealth(self) -> float: return self.max_health
    @property
    def foodLevel(self) -> int: return self.food_level
    @property
    def gameMode(self) -> str: return self.game_mode
    @property
    def isSneaking(self) -> bool: return self.is_sneaking
    @property
    def isSprinting(self) -> bool: return self.is_sprinting
    @property
    def isFlying(self) -> bool: return self.is_flying
    @property
    def isOnline(self) -> bool: return self.is_online
    @property
    def lastPlayed(self) -> int: return self.last_played
    @property
    def inventorySize(self) -> int: return self.inventory_size

    def __repr__(self) -> str:
        return (
            f"PlayerState({self.name!r}, hp={self.health:.0f}/{self.max_health:.0f}, "
            f"food={self.food_level}, world={self.world!r})"
        )