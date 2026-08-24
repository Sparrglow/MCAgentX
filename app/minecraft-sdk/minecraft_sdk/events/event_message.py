"""Event message data class for real-time Minecraft events."""

from dataclasses import dataclass, field
from typing import Dict, Any


@dataclass
class EventMessage:
    """A real-time event from the Minecraft server.

    Attributes:
        type: Event type string (e.g., "player_join", "block_break")
        timestamp: Unix timestamp in seconds
        data: Event-specific payload dict
    """
    type: str = ""
    timestamp: int = 0
    data: Dict[str, Any] = field(default_factory=dict)

    def __repr__(self) -> str:
        return f"EventMessage({self.type!r}, ts={self.timestamp})"