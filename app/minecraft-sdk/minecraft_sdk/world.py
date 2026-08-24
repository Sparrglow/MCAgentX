"""World and block state models.

The AIWorldBridge Paper plugin returns world/block data as JSON; these
dataclasses mirror that shape and are shared by the namespaces that consume
the ``/api/v1/world`` / ``/api/v1/blocks`` endpoints.
"""

from dataclasses import dataclass, field
from typing import Dict, Any


@dataclass
class WorldState:
    """State of a Minecraft world returned by the bridge."""

    name: str = ""
    dimension: str = ""
    time: int = 0
    full_time: int = 0
    is_thundering: bool = False
    has_storm: bool = False
    weather: str = "CLEAR"
    difficulty: str = "EASY"
    seed: int = 0
    max_height: int = 256
    sea_level: int = 63
    game_mode: str = "SURVIVAL"
    game_rules: Dict[str, Any] = field(default_factory=dict)
    player_count: int = 0
    entity_count: int = 0
    loaded_chunks: int = 0

    def __repr__(self) -> str:
        return (
            f"WorldState({self.name!r}, time={self.time}, "
            f"players={self.player_count}, entities={self.entity_count})"
        )


@dataclass
class BlockState:
    """State of a single block returned by the bridge."""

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

    def __repr__(self) -> str:
        return f"BlockState({self.type!r} at {self.x},{self.y},{self.z})"