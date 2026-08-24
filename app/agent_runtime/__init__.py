"""Minecraft Agent Runtime — Supervisor + Executor architecture.

Provides the core Agent class and supporting components for
implementing the full Observe-Understand-Plan-Act-Feedback loop
with an LLM-powered AI Agent.

Architecture:
    Agent → Supervisor → Executor → Tools

Usage:
    from agent_runtime import Agent, AgentConfig

    config = AgentConfig()
    agent = Agent(config)
    agent.start()
    result = agent.run("Build a 5x5 stone platform at spawn")
    agent.stop()
"""

from .agent import Agent
from .config import AgentConfig
from .llm.client import LLMClient
from .memory.short_term import ShortTermMemory
from .memory.long_term import LongTermMemory
from .supervisor import Supervisor, SubGoal, SubGoalType
from .executor import Executor
from .tools import (
    TOOL_DEFINITIONS,
    build_tool_registry,
    ToolRegistry,
    ToolGroup,
)
from .strategy import Strategy, SpiralSearch
from .knowledge import KnowledgeLoader

__all__ = [
    "Agent",
    "AgentConfig",
    "LLMClient",
    "ShortTermMemory",
    "LongTermMemory",
    "Supervisor",
    "SubGoal",
    "SubGoalType",
    "Executor",
    "ToolRegistry",
    "ToolGroup",
    "build_tool_registry",
    "Strategy",
    "SpiralSearch",
    "KnowledgeLoader",
    "TOOL_DEFINITIONS",
]
