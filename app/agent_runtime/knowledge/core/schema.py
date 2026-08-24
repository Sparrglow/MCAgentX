"""SQLite schema 层 — 通用建表/迁移框架 + FTS5 底层工具。

领域垂直切片架构下，本模块只保留通用框架：
- apply_schema：执行所有 handler 的 schema_sql()（业务表 + FTS5 虚拟表）；
- migrate_all：调用各 handler.migrate()（handler 内部调用本模块的通用迁移辅助）；
- add_source_column / rebuild_fts：通用结构迁移原语，供 handler.migrate 复用；
- sync_fts_insert / sync_fts_delete：FTS5 索引同步原语，供 handler 写主表时调用。

各领域的 DDL、种子、特定迁移逻辑均在 domains/xxx.py 自包含。
"""

import sqlite3
from typing import List, Protocol

__all__ = [
    "apply_schema",
    "migrate_all",
    "add_source_column",
    "rebuild_fts",
    "sync_fts_insert",
    "sync_fts_delete",
]


# ── DomainHandler 最小接口（避免循环导入，结构镜像 domains.base.DomainHandler）──

class _HandlerLike(Protocol):
    name: str

    def schema_sql(self) -> str: ...
    def migrate(self) -> None: ...


# ── 通用建表 ──────────────────────────────────────────────────────

def apply_schema(conn: sqlite3.Connection, handlers: List[_HandlerLike]) -> None:
    """执行所有 handler 的建表 DDL（业务表 + FTS5 虚拟表）。

    每个 handler.schema_sql() 返回该领域的完整建表脚本（含 FTS5 external
    content table），用 executescript 原子执行。幂等（CREATE IF NOT EXISTS）。
    """
    for h in handlers:
        conn.executescript(h.schema_sql())


# ── 通用迁移原语（供 handler.migrate 调用）─────────────────────────

def add_source_column(conn: sqlite3.Connection, table: str, ddl: str) -> bool:
    """为已有表补齐 source TEXT NOT NULL 列（标准 SQLite 重建范式）。

    SQLite 不支持 ALTER 修改列约束，按方案要求执行：
      1. 临时新增可空 source（ALTER ADD COLUMN，可空合法）
      2. 批量 UPDATE 回填默认来源标记（legacy 存量统一标记 runtime）
      3. 建新表（含 source NOT NULL）→ 导数据 → 删旧表 → 重命名

    数据与 rowid 不变；但 DROP+RENAME 内容表会使 FTS5 external content 影子表
    失配，返回 True 提示调用方执行 FTS 'rebuild'。新建库 DDL 已含 source，本函数
    空操作返回 False。

    Args:
        conn: SQLite 连接。
        table: 表名。
        ddl: 该表业务表 DDL（CREATE TABLE IF NOT EXISTS <table> ...），用于重建。
    Returns:
        True 表示执行了表重建（调用方需 rebuild_fts）；False 表示无需迁移。
    """
    cols = [row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()]
    if "source" in cols:
        return False

    # 1. 临时新增可空 source
    conn.execute(f"ALTER TABLE {table} ADD COLUMN source TEXT")
    # 2. 回填默认来源标记
    conn.execute(f"UPDATE {table} SET source = 'runtime' WHERE source IS NULL")
    # 3. 重建：建新表 → 导数据 → 删旧表 → 重命名
    tmp = f"_{table}__migrate_tmp"
    conn.execute(f"DROP TABLE IF EXISTS {tmp}")
    tmp_ddl = ddl.replace(f"CREATE TABLE IF NOT EXISTS {table}", f"CREATE TABLE {tmp}", 1)
    conn.execute(tmp_ddl)
    cur_cols = [row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()]
    tmp_cols = [row[1] for row in conn.execute(f"PRAGMA table_info({tmp})").fetchall()]
    copy_cols = [c for c in cur_cols if c in tmp_cols]
    col_list = ", ".join(copy_cols)
    conn.execute(f"INSERT INTO {tmp} ({col_list}) SELECT {col_list} FROM {table}")
    conn.execute(f"DROP TABLE {table}")
    conn.execute(f"ALTER TABLE {tmp} RENAME TO {table}")
    print(f"[Schema] 迁移 {table}: 重建表添加 source NOT NULL 列")
    return True


def rebuild_fts(conn: sqlite3.Connection, table: str) -> None:
    """重建 FTS5 external content 索引（内容表重建后调用）。

    DROP+RENAME 内容表会使 FTS 影子表与新内容表失配，后续 FTS delete/insert
    会抛 "database disk image is malformed"。用 'rebuild' 从内容表全量重建索引。
    """
    conn.execute(f"INSERT INTO {table}_fts({table}_fts) VALUES('rebuild')")


def migrate_all(handlers: List[_HandlerLike]) -> None:
    """调用各 handler.migrate()（统一事务包裹）。

    handler.migrate() 内部调用 add_source_column 等通用原语 + 自身特定迁移。
    整体在一个事务内执行，失败回滚。
    """
    # handler.migrate 操作同一 conn，事务由调用方（init_database）统一管控；
    # 此处仅依次调用，不额外开事务（避免嵌套事务）。
    for h in handlers:
        h.migrate()


# ── FTS5 索引同步原语（供 handler 写主表时调用）─────────────────────

def sync_fts_insert(
    conn: sqlite3.Connection,
    table: str,
    rowid: int,
    keywords: str,
    search_text: str,
) -> None:
    """主表插入后同步 FTS 索引（external content table 模式）。"""
    conn.execute(
        f"INSERT INTO {table}_fts (rowid, keywords, search_text) VALUES (?, ?, ?)",
        (rowid, keywords or "", search_text),
    )


def sync_fts_delete(
    conn: sqlite3.Connection,
    table: str,
    rowid: int,
    keywords: str,
    search_text: str,
) -> None:
    """主表删除前同步清除 FTS 索引（external content table delete 语法）。"""
    conn.execute(
        f"INSERT INTO {table}_fts ({table}_fts, rowid, keywords, search_text) "
        f"VALUES ('delete', ?, ?, ?)",
        (rowid, keywords or "", search_text),
    )
