"""Strategy module — pure algorithmic strategies for Minecraft tasks.

Strategies are pure algorithms that combine atomic tools into systematic
patterns. They have no LLM dependencies, no retry logic, and no decisions.

Available strategies:
- SpiralSearch: Spiral scan from center point to find target blocks
"""

from .base import Strategy
from .spiral_search import SpiralSearch

__all__ = ["Strategy", "SpiralSearch"]