"""domains — 领域 handler 注册表。

每个领域一个自包含模块（DDL + seed + search + format + list + count），
实现统一 DomainHandler 接口。加新领域 = 新建 domains/xxx.py + 在此注册一行。

注册顺序决定 prompt 注入顺序（正向知识优先，错题其次）。
"""

from .command_rules import CommandRulesHandler
from .block_categories import BlockCategoriesHandler
from .structures import StructuresHandler
from .mistakes import MistakesHandler
from .build_templates import BuildTemplatesHandler
from .redstone_circuits import RedstoneCircuitsHandler

HANDLER_CLASSES = [
    CommandRulesHandler,      # 正向知识：命令语法与槽位映射（优先注入）
    BlockCategoriesHandler,   # 正向知识：方块分类
    StructuresHandler,        # 正向知识：结构定位 ID
    MistakesHandler,          # 反向知识：错题集（避免重复犯错）
    BuildTemplatesHandler,    # 建筑蓝图（兜底参考，降低上下文权重）
    RedstoneCircuitsHandler,  # 红石电路参考
]

__all__ = ["HANDLER_CLASSES"]
