"""Block state and querying."""

from dataclasses import dataclass, field
from typing import Dict, Any, List


@dataclass
class BlockState:
    x: int = 0
    y: int = 0
    z: int = 0
    world: str = ""
    type: str = "AIR"
    material: str = ""
    is_solid: bool = False
    is_flammable: bool = False
    is_burnable: bool = False
    is_occluding: bool = False
    is_empty: bool = True
    is_liquid: bool = False
    hardness: float = 0.0
    blast_resistance: float = 0.0
    light_level: int = 0
    block_data: Dict[str, Any] = field(default_factory=dict)

    # camelCase aliases
    @property
    def isSolid(self) -> bool: return self.is_solid
    @property
    def isFlammable(self) -> bool: return self.is_flammable
    @property
    def isBurnable(self) -> bool: return self.is_burnable
    @property
    def isOccluding(self) -> bool: return self.is_occluding
    @property
    def isEmpty(self) -> bool: return self.is_empty
    @property
    def isLiquid(self) -> bool: return self.is_liquid
    @property
    def blastResistance(self) -> float: return self.blast_resistance
    @property
    def lightLevel(self) -> int: return self.light_level
    @property
    def blockData(self) -> Dict[str, Any]: return self.block_data

    def __repr__(self) -> str:
        return f"BlockState({self.type} at {self.x},{self.y},{self.z} in {self.world})"