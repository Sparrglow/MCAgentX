"""buildings — 建筑知识域。

包含空间分析结构（analysis/）和用户投放区（imports/）。
analysis/ 专用：读取 .litematic → VoxelField → SAFState → 空间语义卡片 / 覆盖计划。
"""
from . import analysis

__all__ = ["analysis"]
