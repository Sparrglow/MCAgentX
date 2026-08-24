"""Short-term memory for conversation history and world snapshots.

Stores OpenAI-format messages and recent world state snapshots
in memory, with automatic trimming when limits are exceeded.
"""

from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional


@dataclass
class ShortTermMemory:
    """In-memory storage for recent conversation and world state.

    Attributes:
        messages: OpenAI-format message list for LLM context
        world_snapshots: Recent world state snapshots for change detection
    """

    messages: List[Dict[str, Any]] = field(default_factory=list)
    world_snapshots: List[Dict[str, Any]] = field(default_factory=list)
    max_messages: int = 50
    max_snapshots: int = 10

    def add_message(
        self,
        role: str,
        content: str,
        tool_calls: Optional[List[Dict[str, Any]]] = None,
        tool_call_id: Optional[str] = None,
        tool_name: Optional[str] = None,
    ) -> None:
        """Add a message to the conversation history.

        Args:
            role: Message role (system, user, assistant, tool)
            content: Message content text
            tool_calls: Optional tool call list (for assistant messages)
            tool_call_id: Optional tool call ID (for tool messages)
            tool_name: Optional tool name (for tool messages, stored as metadata)
        """
        msg: Dict[str, Any] = {"role": role, "content": content}

        if tool_calls:
            msg["tool_calls"] = tool_calls

        if tool_call_id:
            msg["tool_call_id"] = tool_call_id

        if tool_name:
            msg["name"] = tool_name

        self.messages.append(msg)
        self._trim()

    def add_world_snapshot(self, snapshot: Dict[str, Any]) -> None:
        """Add a world state snapshot for change detection.

        Args:
            snapshot: Dictionary with server, world, players, events data
        """
        self.world_snapshots.append(snapshot)
        if len(self.world_snapshots) > self.max_snapshots:
            self.world_snapshots = self.world_snapshots[-self.max_snapshots:]

    def get_messages(self) -> List[Dict[str, Any]]:
        """Get all messages for LLM context."""
        return list(self.messages)

    def get_recent_snapshots(self, n: int = 3) -> List[Dict[str, Any]]:
        """Get the most recent n world snapshots."""
        return self.world_snapshots[-n:] if self.world_snapshots else []

    def clear(self) -> None:
        """Clear all messages and snapshots."""
        self.messages.clear()
        self.world_snapshots.clear()

    def _trim(self) -> None:
        """Trim old messages if exceeding max_messages."""
        if len(self.messages) > self.max_messages:
            # Keep system message (first) and trim from the middle
            system_msgs = [m for m in self.messages if m["role"] == "system"]
            other_msgs = [m for m in self.messages if m["role"] != "system"]
            excess = len(self.messages) - self.max_messages
            self.messages = system_msgs + other_msgs[excess:]