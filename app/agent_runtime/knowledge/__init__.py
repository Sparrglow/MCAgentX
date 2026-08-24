"""Knowledge module — 按知识域组织。

目录结构：
- core/:    共享基础设施（schema / seeder / loader / embedding / runtime data）
- domains/: 知识域集合
    - buildings/:   建筑知识域（analysis + imports）
    - blocks/:      方块分类知识（blocks.json）
    - structures/:  结构定位知识（structures.json）
"""

from .core.loader import KnowledgeLoader
from .core import schema, embedding
from .domains.buildings import analysis

__all__ = ["KnowledgeLoader", "schema", "embedding", "analysis"]
