"""领域处理器：错题集（LLM 历史错误案例）。

mistakes 存储真实任务中的错误案例，向量检索注入 prompt 帮助 LLM 避免重复犯错。
支持 add/update/delete CRUD + ChromaDB 向量索引同步。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .base import KnowledgeContext
from ..core.schema import add_source_column, rebuild_fts, sync_fts_insert, sync_fts_delete

_TABLE_DDL = """\
CREATE TABLE IF NOT EXISTS mistakes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    domain TEXT,
    subgoal_type TEXT,
    mistake_desc TEXT,
    wrong_approach TEXT,
    correct_approach TEXT,
    reason TEXT,
    search_text TEXT,
    keywords TEXT,
    source TEXT NOT NULL DEFAULT 'runtime',
    created_at TEXT DEFAULT (datetime('now'))
)"""

_FTS_DDL = """\
CREATE VIRTUAL TABLE IF NOT EXISTS mistakes_fts USING fts5(
    keywords, search_text,
    content='mistakes', content_rowid='id'
)"""

_MISTAKE_SEEDS: List[dict] = [
    {
        "domain": "multi_world",
        "subgoal_type": "command",
        "mistake_desc": "execute at @p 不改变维度，@e 选择器默认作用在主世界",
        "wrong_approach": "execute at @p run kill @e[type=#minecraft:monster,distance=..10]",
        "correct_approach": "execute in flatworld1 at @p run kill @e[type=#minecraft:monster,distance=..10]",
        "reason": "execute at @p 只设置位置和旋转，不改变执行维度。@e/@p 等选择器使用执行者（控制台）的默认维度即主世界，而非玩家所在的自定义世界。必须用 execute in <world> 先显式指定维度，再执行 at @p 设置位置。此问题同样影响 fill/setblock 等绝对坐标命令——它们默认作用于主世界，跨世界需用 execute in <world> run ...",
        "keywords": "execute at 维度 世界 多世界 multi-world 跨世界 flatworld @e 选择器 主世界 自定义世界 控制台 默认维度",
    },
    {
        "domain": "scoreboard",
        "subgoal_type": "command",
        "mistake_desc": "level 准则被命令方块 hack 覆盖",
        "wrong_approach": "用 repeating_command_block + store result score 手动更新 level 记分板",
        "correct_approach": "scoreboard objectives add level level + scoreboard objectives setdisplay sidebar level",
        "reason": "level 是 Minecraft 内置自动追踪准则，玩家经验等级变化会自动更新，无需手动更新",
        "keywords": "level 准则 命令方块 记分板 等级 自动追踪 经验",
    },
    {
        "domain": "scoreboard",
        "subgoal_type": "command",
        "mistake_desc": "setdisplay sidebar 不带目标名清空了侧边栏",
        "wrong_approach": "scoreboard objectives setdisplay sidebar",
        "correct_approach": "查询用 scoreboard objectives list，设置必须带目标名：scoreboard objectives setdisplay sidebar <name>",
        "reason": "不带目标名 = 清空侧边栏，不是查询",
        "keywords": "setdisplay sidebar 记分板 侧边栏 清空 显示 排行榜",
    },
    {
        "domain": "scoreboard",
        "subgoal_type": "command",
        "mistake_desc": "中文显示名未用 JSON 格式",
        "wrong_approach": 'scoreboard objectives add level level 等级',
        "correct_approach": 'scoreboard objectives add level level {"text":"等级"}',
        "reason": "1.21 要求显示名必须是 JSON 文本组件，纯文本会被拒绝",
        "keywords": "显示名 JSON 中文 记分板 1.21 文本组件 displayName",
    },
]


class MistakesHandler:
    """错题集领域处理器（ChromaDB 向量检索 + FTS5 降级 + CRUD）。"""

    name = "mistakes"
    top_k = 3

    def __init__(self, ctx: KnowledgeContext):
        self.ctx = ctx
        self._collection = None

    @property
    def collection(self):
        """ChromaDB collection 懒加载。"""
        if self._collection is None and self.ctx.chroma_client is not None:
            self._collection = self.ctx.chroma_client.get_or_create_collection(
                name="mistakes",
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
        conn = self.ctx.conn
        inserted = 0
        tagged = 0
        for seed in _MISTAKE_SEEDS:
            existing = conn.execute(
                "SELECT 1 FROM mistakes WHERE mistake_desc = ?",
                (seed["mistake_desc"],),
            ).fetchone()
            if existing:
                cur = conn.execute(
                    "UPDATE mistakes SET source = 'seed' "
                    "WHERE mistake_desc = ? AND source != 'seed'",
                    (seed["mistake_desc"],),
                )
                tagged += cur.rowcount
                continue
            search_text = " ".join([
                seed["mistake_desc"], seed["correct_approach"], seed["reason"] or "",
            ])
            cursor = conn.execute(
                "INSERT INTO mistakes "
                "(domain, subgoal_type, mistake_desc, wrong_approach, correct_approach, "
                "reason, search_text, keywords, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'seed')",
                (seed["domain"], seed["subgoal_type"], seed["mistake_desc"],
                 seed["wrong_approach"], seed["correct_approach"], seed["reason"],
                 search_text, seed["keywords"]),
            )
            sync_fts_insert(conn, "mistakes", cursor.lastrowid,
                            seed["keywords"], search_text)
            inserted += 1
        if inserted:
            print(f"[Seeder] 插入 mistakes 种子 (+{inserted} 条, source=seed)")
        if tagged:
            print(f"[Seeder] mistakes source 归一化为 seed ({tagged} 条)")

    def search(
        self, query: str, top_k: int = 5,
        subgoal_type: Optional[str] = None,
        min_similarity: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        if min_similarity is None:
            min_similarity = self.ctx.min_similarity
        retrieved = self.ctx.retrieve_ids(
            "mistakes", query, n_results=20, collection=self.collection,
        )
        if not retrieved:
            return []
        ids = [int(r["id"]) for r in retrieved if r["id"].isdigit()]
        if not ids:
            return []
        with self.ctx.sqlite_lock:
            placeholders = ",".join("?" * len(ids))
            rows = self.ctx.conn.execute(
                f"SELECT id, domain, subgoal_type, mistake_desc, wrong_approach, "
                f"correct_approach, reason FROM mistakes WHERE id IN ({placeholders})",
                ids,
            ).fetchall()
        score_map = {r["id"]: r["similarity"] for r in retrieved}
        results = []
        for row in rows:
            item = {
                "id": row[0], "domain": row[1], "subgoal_type": row[2],
                "mistake_desc": row[3], "wrong_approach": row[4],
                "correct_approach": row[5], "reason": row[6],
                "similarity": score_map.get(str(row[0]), 0),
            }
            if subgoal_type and item["subgoal_type"] != subgoal_type:
                continue
            if item["similarity"] < min_similarity:
                continue
            results.append(item)
        results.sort(key=lambda x: x["similarity"], reverse=True)
        return results[:top_k]

    def format(self, results: List[Dict[str, Any]]) -> str:
        parts = ["## 相关错题参考（避免重复犯错）"]
        for r in results:
            parts.append(f"- 错题: {r['mistake_desc']}")
            parts.append(f"  正解: {r['correct_approach']}")
            parts.append(f"  原因: {r['reason']}")
        return "\n".join(parts)

    def list_all(self) -> List[Dict[str, Any]]:
        with self.ctx.sqlite_lock:
            rows = self.ctx.conn.execute(
                "SELECT id, domain, subgoal_type, mistake_desc, wrong_approach, "
                "correct_approach, reason FROM mistakes ORDER BY id"
            ).fetchall()
        return [
            {"id": r[0], "domain": r[1], "subgoal_type": r[2],
             "mistake_desc": r[3], "wrong_approach": r[4],
             "correct_approach": r[5], "reason": r[6]}
            for r in rows
        ]

    def count(self) -> int:
        with self.ctx.sqlite_lock:
            return self.ctx.conn.execute(
                "SELECT COUNT(*) FROM mistakes"
            ).fetchone()[0]

    # ── CRUD ──────────────────────────────────────────────────────

    def add_mistake(
        self, domain: str, subgoal_type: str, desc: str,
        wrong: str, correct: str, reason: str,
        keywords: Optional[str] = None,
    ) -> int:
        from .base import generate_keywords
        search_text = " ".join([desc, correct, reason or ""])
        if keywords is None:
            keywords = generate_keywords(desc + " " + correct)
        with self.ctx.sqlite_lock:
            cursor = self.ctx.conn.execute(
                "INSERT INTO mistakes (domain, subgoal_type, mistake_desc, wrong_approach, "
                "correct_approach, reason, search_text, keywords, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'runtime')",
                (domain, subgoal_type, desc, wrong, correct, reason, search_text, keywords),
            )
            mistake_id = cursor.lastrowid
            sync_fts_insert(self.ctx.conn, "mistakes", mistake_id, keywords, search_text)
            self.ctx.conn.commit()
        if self.collection is not None:
            try:
                with self.ctx.chroma_lock:
                    self.collection.add(
                        ids=[str(mistake_id)], documents=[search_text],
                        metadatas=[{"domain": domain, "subgoal_type": subgoal_type}],
                    )
            except Exception as e:
                print(f"[INDEX_MISS] mistakes id={mistake_id} Chroma 同步失败: {e}")
                print(f"[INDEX_MISS] 数据已写入 SQLite，运行 rebuild_index('mistakes') 修复")
        return mistake_id

    def update_mistake(self, mistake_id: int, **fields) -> None:
        allowed = {
            "domain", "subgoal_type", "mistake_desc", "wrong_approach",
            "correct_approach", "reason", "search_text", "keywords",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        with self.ctx.sqlite_lock:
            row = self.ctx.conn.execute(
                "SELECT domain, subgoal_type, mistake_desc, wrong_approach, "
                "correct_approach, reason, search_text, keywords FROM mistakes WHERE id = ?",
                (mistake_id,),
            ).fetchone()
            if row is None:
                return
            old = dict(zip(
                ["domain", "subgoal_type", "mistake_desc", "wrong_approach",
                 "correct_approach", "reason", "search_text", "keywords"], row
            ))
            merged = {**old, **updates}
            if any(k in updates for k in ("mistake_desc", "correct_approach", "reason")):
                merged["search_text"] = " ".join([
                    merged["mistake_desc"], merged["correct_approach"],
                    merged["reason"] or ""
                ])
            sync_fts_delete(self.ctx.conn, "mistakes", mistake_id, old["keywords"], old["search_text"])
            set_clause = ", ".join(f"{k} = ?" for k in merged)
            self.ctx.conn.execute(
                f"UPDATE mistakes SET {set_clause} WHERE id = ?",
                list(merged.values()) + [mistake_id],
            )
            sync_fts_insert(self.ctx.conn, "mistakes", mistake_id,
                            merged["keywords"], merged["search_text"])
            self.ctx.conn.commit()
        if self.collection is not None:
            try:
                with self.ctx.chroma_lock:
                    self.collection.update(
                        ids=[str(mistake_id)], documents=[merged["search_text"]],
                        metadatas=[{"domain": merged["domain"],
                                    "subgoal_type": merged["subgoal_type"]}],
                    )
            except Exception as e:
                print(f"[INDEX_MISS] mistakes id={mistake_id} Chroma 更新失败: {e}")

    def delete_mistake(self, mistake_id: int) -> None:
        with self.ctx.sqlite_lock:
            row = self.ctx.conn.execute(
                "SELECT keywords, search_text FROM mistakes WHERE id = ?", (mistake_id,)
            ).fetchone()
            if row is None:
                return
            sync_fts_delete(self.ctx.conn, "mistakes", mistake_id, row[0], row[1])
            self.ctx.conn.execute("DELETE FROM mistakes WHERE id = ?", (mistake_id,))
            self.ctx.conn.commit()
        if self.collection is not None:
            try:
                with self.ctx.chroma_lock:
                    self.collection.delete(ids=[str(mistake_id)])
            except Exception as e:
                print(f"[INDEX_MISS] mistakes id={mistake_id} Chroma 删除失败: {e}")

    def rebuild_chroma(self) -> None:
        """从 SQLite 批量重建 Chroma 索引（幂等：先清空再导入）。"""
        collection = self.collection
        if collection is None:
            print(f"[Knowledge] rebuild_index('mistakes'): ChromaDB 未启用，跳过")
            return
        with self.ctx.sqlite_lock:
            rows = self.ctx.conn.execute(
                "SELECT id, search_text, domain, subgoal_type FROM mistakes"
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
                    metadatas=[{"domain": r[2], "subgoal_type": r[3]} for r in rows],
                )
        print(f"[Knowledge] rebuild_index('mistakes'): 重建 {len(rows)} 条")
