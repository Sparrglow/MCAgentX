"""SQLite 数据载入层 — 通用初始化编排。

领域垂直切片架构下，本模块仅保留统一初始化入口：
- apply_schema: 执行所有 handler 的建表 DDL（业务表 + FTS5 虚拟表）；
- migrate_all: 调用各 handler.migrate()（source 列重建、FTS rebuild）；
- handler.seed(): 各领域自包含的种子播种 / JSON 迁移 / source 归一化 / FTS 重建。

所有领域特定逻辑（DDL、种子常量、JSON 历史文件迁移、search_text 回填）
均已移入 domains/xxx.py 自包含模块，core 文件零改动即可加新领域。
"""

import sqlite3
from typing import Sequence

from .schema import apply_schema, migrate_all

__all__ = ["init_database"]


def init_database(
    conn: sqlite3.Connection,
    handlers: Sequence,
) -> None:
    """初始化数据库（幂等）。caller 持有连接生命周期，本函数不关闭连接。

    执行顺序（时序不可调换）：
      1. apply_schema — 执行各 handler.schema_sql()（CREATE IF NOT EXISTS）
      2. migrate_all — 调用各 handler.migrate()（source 列重建、FTS rebuild）
      3. handler.seed() — 各领域种子 / JSON 迁移 / source 归一化 / FTS 重建
      4. conn.commit()

    先结构建表再结构迁移再业务数据播种：source 列由 migrate 落地后，
    seed 阶段的业务插入与归一化才能正确写值（NOT NULL 约束）。

    Args:
        conn: SQLite 连接（caller 管理生命周期）。
        handlers: 已实例化的 DomainHandler 列表（持有 KnowledgeContext）。
    """
    apply_schema(conn, handlers)
    migrate_all(handlers)
    for h in handlers:
        h.seed()
    conn.commit()
