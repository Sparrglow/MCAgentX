"""领域处理器：方块分类（JSON 源参考数据）。

block_categories 存储方块分类知识（来自 blocks.json），纯 FTS5 检索。
无运行时写入接口，FTS 索引在 seed 阶段全量重建一次。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from .base import KnowledgeContext, generate_keywords
from ..core.schema import add_source_column, rebuild_fts

_TABLE_DDL = """\
CREATE TABLE IF NOT EXISTS block_categories (
    category TEXT PRIMARY KEY,
    description TEXT,
    blocks TEXT,
    source TEXT NOT NULL DEFAULT 'runtime',
    search_text TEXT,
    keywords TEXT
)"""

_FTS_DDL = """\
CREATE VIRTUAL TABLE IF NOT EXISTS block_categories_fts USING fts5(
    keywords, search_text,
    content='block_categories', content_rowid='rowid'
)"""


class BlockCategoriesHandler:
    """方块分类领域处理器（FTS5 纯检索，无 ChromaDB，无运行时写入）。"""

    name = "block_categories"
    top_k = 5

    def __init__(self, ctx: KnowledgeContext):
        self.ctx = ctx

    def schema_sql(self) -> str:
        return f"{_TABLE_DDL};\n{_FTS_DDL};"

    def migrate(self) -> None:
        conn = self.ctx.conn
        rebuilt = add_source_column(conn, self.name, _TABLE_DDL)
        if rebuilt:
            rebuild_fts(conn, self.name)

    def seed(self) -> None:
        conn = self.ctx.conn
        table = self.name
        # 1. JSON 历史文件迁移（幂等：表已有数据则跳过导入）
        count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        if count == 0:
            json_path = Path(__file__).parent / "blocks" / "blocks.json"
            if json_path.exists():
                try:
                    with open(json_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    categories = data.get("categories", {})
                    for cat_name, cat_info in categories.items():
                        desc = cat_info.get("description", "")
                        blocks = json.dumps(cat_info.get("blocks", []), ensure_ascii=False)
                        search_text = f"{cat_name} {desc} {blocks}"
                        keywords = generate_keywords(search_text)
                        conn.execute(
                            f"INSERT OR REPLACE INTO {table} "
                            "(category, description, blocks, search_text, keywords, source) "
                            "VALUES (?, ?, ?, ?, ?, 'json_migrate')",
                            (cat_name, desc, blocks, search_text, keywords),
                        )
                    print(f"[Seeder] 迁移 blocks.json → {table} ({len(categories)} 条)")
                except (json.JSONDecodeError, IOError) as e:
                    print(f"[Seeder] blocks.json 读取失败: {e}")
        # 2. source 归一化
        n = conn.execute(
            f"UPDATE {table} SET source = 'json_migrate' WHERE source != 'json_migrate'"
        ).rowcount
        if n:
            print(f"[Seeder] {table} source 归一化 json_migrate ({n} 条)")
        # 3. 回填 search_text / keywords（存量行 search_text 为空时从列数据重建）
        rows = conn.execute(
            f"SELECT rowid, category, COALESCE(description, ''), COALESCE(blocks, '') "
            f"FROM {table} WHERE search_text = '' OR search_text IS NULL"
        ).fetchall()
        for rowid, category, desc, blocks in rows:
            search_text = f"{category} {desc} {blocks}"
            keywords = generate_keywords(search_text)
            conn.execute(
                f"UPDATE {table} SET search_text = ?, keywords = ? WHERE rowid = ?",
                (search_text, keywords, rowid),
            )
        if rows:
            print(f"[Seeder] 回填 {table} search_text ({len(rows)} 条)")
        # 4. FTS5 全量重建
        conn.execute(f"INSERT INTO {table}_fts({table}_fts) VALUES('rebuild')")
        print(f"[Seeder] FTS5 'rebuild' {table}_fts")

    def search(self, query: str, top_k: int = 5) -> List[Dict[str, Any]]:
        retrieved = self.ctx.fts_search_ids("block_categories", query, top_k=top_k)
        if not retrieved:
            return []
        ids = [int(r["id"]) for r in retrieved if r["id"].isdigit()]
        if not ids:
            return []
        with self.ctx.sqlite_lock:
            placeholders = ",".join("?" * len(ids))
            rows = self.ctx.conn.execute(
                f"SELECT rowid, category, description, blocks FROM block_categories "
                f"WHERE rowid IN ({placeholders})",
                ids,
            ).fetchall()
        score_map = {r["id"]: r["similarity"] for r in retrieved}
        results = []
        for row in rows:
            try:
                blocks = json.loads(row[3]) if row[3] else []
            except (json.JSONDecodeError, TypeError):
                blocks = []
            results.append({
                "rowid": row[0], "category": row[1],
                "description": row[2] or "", "blocks": blocks,
                "similarity": score_map.get(str(row[0]), 0),
            })
        results.sort(key=lambda x: x["similarity"], reverse=True)
        return results[:top_k]

    def format(self, results: List[Dict[str, Any]]) -> str:
        parts = ["## 相关方块分类参考"]
        for r in results:
            parts.append(f"\n### {r['category']}")
            if r.get("description"):
                parts.append(f"- 说明: {r['description']}")
            blocks = r.get("blocks", [])
            if blocks:
                sample = blocks[:8]
                more = f" +{len(blocks) - 8}个" if len(blocks) > 8 else ""
                parts.append(f"- 方块: {', '.join(str(b) for b in sample)}{more}")
        return "\n".join(parts)

    def list_all(self) -> List[Dict[str, Any]]:
        with self.ctx.sqlite_lock:
            rows = self.ctx.conn.execute(
                "SELECT category, description, blocks FROM block_categories ORDER BY category"
            ).fetchall()
        result = []
        for row in rows:
            try:
                blocks = json.loads(row[2]) if row[2] else []
            except (json.JSONDecodeError, TypeError):
                blocks = []
            result.append({
                "category": row[0], "description": row[1] or "", "blocks": blocks,
            })
        return result

    def count(self) -> int:
        """统计方块条目总数（各分类 blocks 数组长度之和）。"""
        with self.ctx.sqlite_lock:
            return self.ctx.conn.execute(
                "SELECT COALESCE(SUM(json_array_length(blocks)), 0) "
                "FROM block_categories WHERE blocks IS NOT NULL"
            ).fetchone()[0]

    def get_blocks_by_category(self, category: str) -> list:
        with self.ctx.sqlite_lock:
            row = self.ctx.conn.execute(
                "SELECT blocks FROM block_categories WHERE category = ?",
                (category,),
            ).fetchone()
        if row is None:
            return []
        try:
            return json.loads(row[0])
        except (json.JSONDecodeError, TypeError):
            return []
