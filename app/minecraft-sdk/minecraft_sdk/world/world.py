"""World state and querying."""

from dataclasses import dataclass, field
from typing import Dict, Optional


@dataclass
class WorldState:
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
    game_rules: Dict[str, str] = field(default_factory=dict)
    player_count: int = 0
    entity_count: int = 0
    loaded_chunks: int = 0

    # camelCase aliases for Java bridge compatibility
    @property
    def fullTime(self) -> int: return self.full_time
    @property
    def isThundering(self) -> bool: return self.is_thundering
    @property
    def hasStorm(self) -> bool: return self.has_storm
    @property
    def maxHeight(self) -> int: return self.max_height
    @property
    def seaLevel(self) -> int: return self.sea_level
    @property
    def gameMode(self) -> str: return self.game_mode
    @property
    def gameRules(self) -> Dict[str, str]: return self.game_rules
    @property
    def playerCount(self) -> int: return self.player_count
    @property
    def entityCount(self) -> int: return self.entity_count
    @property
    def loadedChunks(self) -> int: return self.loaded_chunks

    def __repr__(self) -> str:
        return f"WorldState({self.name!r}, {self.weather}, {self.player_count} players)"