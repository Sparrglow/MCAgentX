"""领域处理器：红石电路。

redstone_circuits 存储红石电路设计知识，向量检索注入 prompt。
支持 add/update/delete CRUD + ChromaDB 向量索引同步。
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from .base import KnowledgeContext, generate_keywords
from ..core.schema import add_source_column, rebuild_fts, sync_fts_insert, sync_fts_delete

_TABLE_DDL = """\
CREATE TABLE IF NOT EXISTS redstone_circuits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    category TEXT,
    function_desc TEXT,
    components TEXT,
    build_steps TEXT,
    search_text TEXT,
    keywords TEXT,
    source TEXT NOT NULL DEFAULT 'runtime',
    created_at TEXT DEFAULT (datetime('now'))
)"""

_FTS_DDL = """\
CREATE VIRTUAL TABLE IF NOT EXISTS redstone_circuits_fts USING fts5(
    keywords, search_text,
    content='redstone_circuits', content_rowid='id'
)"""


class RedstoneCircuitsHandler:
    """红石电路领域处理器（ChromaDB 向量检索 + FTS5 降级 + CRUD）。"""

    name = "redstone_circuits"
    top_k = 3

    def __init__(self, ctx: KnowledgeContext):
        self.ctx = ctx
        self._collection = None

    @property
    def collection(self):
        """ChromaDB collection 懒加载。"""
        if self._collection is None and self.ctx.chroma_client is not None:
            self._collection = self.ctx.chroma_client.get_or_create_collection(
                name="redstone_circuits",
                metadata={"hnsw:space": "cosine"},
                embedding_function=self.ctx.embed_fn,
            )
        return self._collection

    def schema_sql(self) -> str:
        return f"{_TABLE_DDL};\n{_FTS_DDL};"

    def migrate(self) -> None:
        conn = self.ctx.conn
        rebuilt = add_source_column(conn, self.name, _TABLE_DDL)
        if rebuilt:
            rebuild_fts(conn, self.name)

    def seed(self) -> None:
        pass  # 无种子数据

    def search(
        self, query: str, top_k: int = 3,
        min_similarity: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        if min_similarity is None:
            min_similarity = self.ctx.min_similarity
        retrieved = self.ctx.retrieve_ids(
            "redstone_circuits", query, n_results=20, collection=self.collection,
        )
        if not retrieved:
            return []
        ids = [int(r["id"]) for r in retrieved if r["id"].isdigit()]
        if not ids:
            return []
        with self.ctx.sqlite_lock:
            placeholders = ",".join("?" * len(ids))
            rows = self.ctx.conn.execute(
                f"SELECT id, name, category, function_desc, components, "
                f"build_steps, source, created_at FROM redstone_circuits "
                f"WHERE id IN ({placeholders})",
                ids,
            ).fetchall()
        score_map = {r["id"]: r["similarity"] for r in retrieved}
        results = []
        for row in rows:
            try:
                components = json.loads(row[4]) if row[4] else []
            except (json.JSONDecodeError, TypeError):
                components = []
            item = {
                "id": row[0], "name": row[1], "category": row[2],
                "function_desc": row[3] or "", "components": components,
                "build_steps": row[5] or "", "source": row[6], "created_at": row[7],
                "similarity": score_map.get(str(row[0]), 0),
            }
            if item["similarity"] < min_similarity:
                continue
            results.append(item)
        results.sort(key=lambda x: x["similarity"], reverse=True)
        return results[:top_k]

    def format(self, results: List[Dict[str, Any]]) -> str:
        parts = ["## 相关红石电路参考"]
        for r in results:
            parts.append(f"\n### {r['name']}")
            if r.get("function_desc"):
                parts.append(f"- 功能: {r['function_desc']}")
            if r.get("components"):
                parts.append(f"- 组件: {', '.join(str(c) for c in r['components'][:8])}")
            if r.get("build_steps"):
                parts.append(f"- 建造步骤:\n{r['build_steps']}")
        return "\n".join(parts)

    def list_all(self) -> List[Dict[str, Any]]:
        with self.ctx.sqlite_lock:
            rows = self.ctx.conn.execute(
                "SELECT id, name, category, function_desc, components, "
                "build_steps, source, created_at FROM redstone_circuits ORDER BY id"
            ).fetchall()
        result = []
        for row in rows:
            try:
                components = json.loads(row[4]) if row[4] else []
            except (json.JSONDecodeError, TypeError):
                components = []
            result.append({
                "id": row[0], "name": row[1], "category": row[2],
                "function_desc": row[3] or "", "components": components,
                "build_steps": row[5] or "", "source": row[6], "created_at": row[7],
            })
        return result

    def count(self) -> int:
        with self.ctx.sqlite_lock:
            return self.ctx.conn.execute(
                "SELECT COUNT(*) FROM redstone_circuits"
            ).fetchone()[0]

    # ── CRUD ──────────────────────────────────────────────────────

    def add_redstone_circuit(
        self, name: str, search_text: str,
        category: Optional[str] = None, function_desc: str = "",
        components: Optional[Any] = None, build_steps: Optional[str] = None,
        keywords: Optional[str] = None,
    ) -> int:
        if keywords is None:
            keywords = generate_keywords(search_text)
        components_json = json.dumps(components, ensure_ascii=False) if components else None
        with self.ctx.sqlite_lock:
            cursor = self.ctx.conn.execute(
                "INSERT INTO redstone_circuits (name, category, function_desc, components, "
                "build_steps, search_text, keywords, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'runtime')",
                (name, category, function_desc, components_json, build_steps, search_text, keywords),
            )
            circuit_id = cursor.lastrowid
            sync_fts_insert(self.ctx.conn, "redstone_circuits", circuit_id, keywords, search_text)
            self.ctx.conn.commit()
        if self.collection is not None:
            try:
                with self.ctx.chroma_lock:
                    self.collection.add(
                        ids=[str(circuit_id)], documents=[search_text],
                        metadatas=[{"category": category or ""}],
                    )
            except Exception as e:
                print(f"[INDEX_MISS] redstone_circuits id={circuit_id} Chroma 同步失败: {e}")
                print(f"[INDEX_MISS] 运行 rebuild_index('redstone_circuits') 修复")
        return circuit_id

    def update_redstone_circuit(self, circuit_id: int, **fields) -> None:
        allowed = {
            "name", "category", "function_desc", "components",
            "build_steps", "search_text", "keywords",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        with self.ctx.sqlite_lock:
            row = self.ctx.conn.execute(
                "SELECT name, category, search_text, keywords FROM redstone_circuits WHERE id = ?",
                (circuit_id,),
            ).fetchone()
            if row is None:
                return
            old = dict(zip(["name", "category", "search_text", "keywords"], row))
            merged = {**old, **updates}
            sync_fts_delete(self.ctx.conn, "redstone_circuits", circuit_id, old["keywords"], old["search_text"])
            set_clause = ", ".join(f"{k} = ?" for k in merged)
            self.ctx.conn.execute(
                f"UPDATE redstone_circuits SET {set_clause} WHERE id = ?",
                list(merged.values()) + [circuit_id],
            )
            sync_fts_insert(self.ctx.conn, "redstone_circuits", circuit_id,
                            merged["keywords"], merged["search_text"])
            self.ctx.conn.commit()
        if self.collection is not None:
            try:
                with self.ctx.chroma_lock:
                    self.collection.update(
                        ids=[str(circuit_id)], documents=[merged["search_text"]],
                        metadatas=[{"category": merged.get("category") or ""}],
                    )
            except Exception as e:
                print(f"[INDEX_MISS] redstone_circuits id={circuit_id} Chroma 更新失败: {e}")

    def delete_redstone_circuit(self, circuit_id: int) -> None:
        with self.ctx.sqlite_lock:
            row = self.ctx.conn.execute(
                "SELECT keywords, search_text FROM redstone_circuits WHERE id = ?",
                (circuit_id,),
            ).fetchone()
            if row is None:
                return
            sync_fts_delete(self.ctx.conn, "redstone_circuits", circuit_id, row[0], row[1])
            self.ctx.conn.execute("DELETE FROM redstone_circuits WHERE id = ?", (circuit_id,))
            self.ctx.conn.commit()
        if self.collection is not None:
            try:
                with self.ctx.chroma_lock:
                    self.collection.delete(ids=[str(circuit_id)])
            except Exception as e:
                print(f"[INDEX_MISS] redstone_circuits id={circuit_id} Chroma 删除失败: {e}")

    def rebuild_chroma(self) -> None:
        """从 SQLite 批量重建 Chroma 索引（幂等：先清空再导入）。"""
        collection = self.collection
        if collection is None:
            print(f"[Knowledge] rebuild_index('redstone_circuits'): ChromaDB 未启用，跳过")
            return
        with self.ctx.sqlite_lock:
            rows = self.ctx.conn.execute(
                "SELECT id, search_text, category FROM redstone_circuits"
            ).fetchall()
        with self.ctx.chroma_lock:
            try:
                collection.delete(where={})
            except Exception:
                pass
            if rows:
                collection.add(
                    ids=[str(r[0]) for r in rows],
                    documents=[r[1] for r in rows],
                    metadatas=[{"category": r[2] or ""} for r in rows],
                )
        print(f"[Knowledge] rebuild_index('redstone_circuits'): 重建 {len(rows)} 条")
