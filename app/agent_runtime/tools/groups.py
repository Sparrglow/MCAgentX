"""ToolGroup — 工具组分类枚举。

工具组按语义划分为三类，用于二级工具选择（LLM 先选组，再选具体工具）。
场景路由（按 SubGoalType 决定暴露哪些组）已收敛到 supervisor/routing.py。
"""

from enum import Enum


class ToolGroup(str, Enum):
    """Three tool groups for two-level tool selection.

    The LLM first decides which group it needs (observation/action/strategy),
    then selects a specific tool within that group.
    """
    OBSERVATION = "observation"   # Read-only: get_server_status, scan_area, get_block_at, ...
    ACTION = "action"             # World-modifying: teleport_player, set_block, ...
    STRATEGY = "strategy"         # Algorithmic: spiral_search, binary_scan, ...
