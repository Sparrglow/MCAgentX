"""Strategy abstract base class with auto-generated tool definitions.

Strategies are pure algorithms — no LLM calls, no retry logic, no decisions.
They combine atomic tools (scan_area, get_block_at, etc.) into systematic
search patterns that the LLM can invoke as a single tool call.

Design principles:
1. Strategy = pure algorithm, dependencies injected via constructor
2. No LLM calls inside any strategy
3. No retry logic — execute once, return result
4. Tool definitions auto-generated from docstring + parameter signature
5. Zero import of minecraft_sdk — BridgeClient injected at construction
"""

import inspect
from abc import ABC, abstractmethod
from typing import Dict, Any, get_type_hints


class Strategy(ABC):
    """Abstract base for all strategy classes.

    Subclasses must define:
    - name: Tool name for LLM (e.g. "strategy_spiral_search")
    - description: Tool description for LLM
    - execute(): The strategy logic

    Tool definitions are auto-generated from the class docstring and
    execute() method signature via to_tool_definition().

    Example:
        class SpiralSearch(Strategy):
            \"""Spiral search: scan outward from center to find target blocks.

            :param center_x: Search center X coordinate
            :param center_z: Search center Z coordinate
            :param y_min: Minimum Y to search
            :param y_max: Maximum Y to search
            :param target_block: Block type to find, e.g. "end_portal_frame"
            :param max_radius: Maximum search radius (default 32)
            \"""

            name = "strategy_spiral_search"
            description = "Spiral search from center point to find target blocks"

            def __init__(self, bridge):
                self._bridge = bridge

            def execute(self, center_x, center_z, y_min, y_max,
                        target_block, max_radius=32):
                ...
    """

    name: str = ""
    description: str = ""

    @abstractmethod
    def execute(self, **kwargs) -> str:
        """Execute the strategy. Must be overridden by subclasses.

        Returns:
            A string result describing what was found (or not found).
        """
        pass

    # ── Auto-generated Tool Definition ─────────────────────────────

    @classmethod
    def to_tool_definition(cls) -> Dict[str, Any]:
        """Generate an OpenAI function calling tool definition.

        Uses the class docstring and execute() parameter signature
        to automatically build the JSON schema. No manual schema
        writing needed when adding a new strategy.

        Returns:
            Dict in OpenAI function calling format:
            {"type": "function", "function": {"name": ..., "description": ..., "parameters": ...}}
        """
        sig = inspect.signature(cls.execute)
        type_hints = get_type_hints(cls.execute)

        properties = {}
        required = []
        for param_name, param in sig.parameters.items():
            if param_name == "self":
                continue
            # Skip **kwargs (VAR_KEYWORD) parameters
            if param.kind == inspect.Parameter.VAR_KEYWORD:
                continue

            py_type = type_hints.get(param_name, str)
            prop = _python_type_to_json(py_type)
            prop["description"] = cls._extract_param_desc(param_name) or f"{param_name} 参数"

            properties[param_name] = prop

            if param.default is inspect.Parameter.empty:
                required.append(param_name)

        return {
            "type": "function",
            "function": {
                "name": cls.name,
                "description": cls.description or cls.__doc__ or "",
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                },
            },
        }

    @classmethod
    def _extract_param_desc(cls, param_name: str) -> str:
        """Extract parameter description from docstring :param tags.

        Parses reStructuredText-style :param name: description lines.
        """
        if not cls.__doc__:
            return ""
        for line in cls.__doc__.split("\n"):
            line = line.strip()
            if line.startswith(f":param {param_name}:"):
                return line.split(":", 2)[-1].strip()
        return ""


# ── Type Mapping ───────────────────────────────────────────────────

def _python_type_to_json(py_type) -> Dict[str, Any]:
    """Map Python type annotations to JSON Schema types."""
    if py_type is int:
        return {"type": "integer"}
    elif py_type is float:
        return {"type": "number"}
    elif py_type is bool:
        return {"type": "boolean"}
    elif py_type is str:
        return {"type": "string"}
    elif py_type is list or getattr(py_type, "__origin__", None) is list:
        return {"type": "array", "items": {"type": "string"}}
    elif py_type is dict or getattr(py_type, "__origin__", None) is dict:
        return {"type": "object"}
    else:
        return {"type": "string"}