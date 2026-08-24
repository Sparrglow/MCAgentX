"""领域处理器：结构定位（JSON 源参考数据）。

structures 存储结构定位知识（来自 structures.json），纯 FTS5 检索。
无运行时写入接口，FTS 索引在 seed 阶段全量重建一次。
TEXT PRIMARY KEY 表（隐式 rowid），content_rowid='rowid'。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..base import KnowledgeContext, generate_keywords
from ...core.schema import add_source_column, rebuild_fts

_TABLE_DDL = """\
CREATE TABLE IF NOT EXISTS structures (
    structure_id TEXT PRIMARY KEY,
    name TEXT,
    description TEXT,
    locate_command TEXT,
    fallback_commands TEXT,
    key_blocks TEXT,
    search_strategy TEXT,
    typical_y_range TEXT,
    room_radius INTEGER,
    note TEXT,
    source TEXT NOT NULL DEFAULT 'runtime',
    search_text TEXT,
    keywords TEXT
)"""

_FTS_DDL = """\
CREATE VIRTUAL TABLE IF NOT EXISTS structures_fts USING fts5(
    keywords, search_text,
    content='structures', content_rowid='rowid'
)"""


class StructuresHandler:
    """结构定位领域处理器（FTS5 纯检索，无 ChromaDB，无运行时写入）。"""

    name = "structures"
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
            json_path = Path(__file__).parent / "structures.json"
            if json_path.exists():
                try:
                    with open(json_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    for sid, info in data.items():
                        name = info.get("name", "")
                        desc = info.get("description", "")
                        key_blocks = json.dumps(
                            info.get("key_blocks", []), ensure_ascii=False
                        )
                        note = info.get("note") or ""
                        y_range = info.get("typical_y_range")
                        search_text = f"{sid} {name} {desc} {key_blocks} {note}"
                        keywords = generate_keywords(search_text)
                        conn.execute(
                            f"INSERT OR REPLACE INTO {table} "
                            "(structure_id, name, description, locate_command, "
                            "fallback_commands, key_blocks, search_strategy, "
                            "typical_y_range, room_radius, note, "
                            "search_text, keywords, source) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'json_migrate')",
                            (
                                sid, name, desc,
                                info.get("locate_command", ""),
                                json.dumps(info.get("fallback_commands", []), ensure_ascii=False),
                                key_blocks,
                                info.get("search_strategy"),
                                json.dumps(y_range) if y_range is not None else None,
                                info.get("room_radius"),
                                info.get("note"),
                                search_text, keywords,
                            ),
                        )
                    print(f"[Seeder] 迁移 structures.json → {table} ({len(data)} 条)")
                except (json.JSONDecodeError, IOError) as e:
                    print(f"[Seeder] structures.json 读取失败: {e}")
        # 2. source 归一化
        n = conn.execute(
            f"UPDATE {table} SET source = 'json_migrate' WHERE source != 'json_migrate'"
        ).rowcount
        if n:
            print(f"[Seeder] {table} source 归一化 json_migrate ({n} 条)")
        # 3. 回填 search_text / keywords（存量行 search_text 为空时从列数据重建）
        rows = conn.execute(
            f"SELECT rowid, structure_id, COALESCE(name, ''), COALESCE(description, ''), "
            f"COALESCE(key_blocks, ''), COALESCE(note, '') "
            f"FROM {table} WHERE search_text = '' OR search_text IS NULL"
        ).fetchall()
        for rowid, sid, name, desc, key_blocks, note in rows:
            search_text = f"{sid} {name} {desc} {key_blocks} {note}"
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
        """FTS5 检索结构定位，返回 top-K 匹配条目。

        content_rowid='rowid'（TEXT PRIMARY KEY 表的隐式 rowid），
        FTS 返回隐式 rowid，通过 WHERE rowid IN (...) 查询主表。
        """
        retrieved = self.ctx.fts_search_ids(self.name, query, top_k=top_k)
        if not retrieved:
            return []
        ids = [int(r["id"]) for r in retrieved if r["id"].isdigit()]
        if not ids:
            return []
        with self.ctx.sqlite_lock:
            placeholders = ",".join("?" * len(ids))
            rows = self.ctx.conn.execute(
                f"SELECT rowid, structure_id, name, description, locate_command, "
                f"fallback_commands, key_blocks, search_strategy, typical_y_range, "
                f"room_radius, note FROM {self.name} WHERE rowid IN ({placeholders})",
                ids,
            ).fetchall()
        score_map = {r["id"]: r["similarity"] for r in retrieved}
        results = []
        for row in rows:
            info = self._row_to_structure_dict(row[1:])
            info["similarity"] = score_map.get(str(row[0]), 0)
            results.append(info)
        results.sort(key=lambda x: x["similarity"], reverse=True)
        return results[:top_k]

    def format(self, results: List[Dict[str, Any]]) -> str:
        parts = ["## 相关结构定位参考"]
        for r in results:
            sid = r.get("structure_id", "")
            name = r.get("name", sid)
            parts.append(f"\n### {name} ({sid})")
            cmd = r.get("locate_command", "")
            if cmd:
                parts.append(f"- 定位命令: `{cmd}`")
            fallback = r.get("fallback_commands", [])
            if fallback:
                parts.append(f"- 备用命令: `{', '.join(fallback)}`")
            note = r.get("note")
            if note:
                parts.append(f"- 注意: {note}")
            key_blocks = r.get("key_blocks", [])
            if key_blocks:
                parts.append(f"- 关键方块: {', '.join(str(b) for b in key_blocks[:5])}")
            strategy = r.get("search_strategy")
            if strategy:
                y_range = r.get("typical_y_range", [0, 64])
                radius = r.get("room_radius") or 32
                parts.append(
                    f"- 搜索策略: {strategy} (Y={y_range[0]}-{y_range[1]}, 半径={radius})"
                )
        return "\n".join(parts)

    def list_all(self) -> List[Dict[str, Any]]:
        with self.ctx.sqlite_lock:
            rows = self.ctx.conn.execute(
                "SELECT structure_id, name, description, locate_command, "
                "fallback_commands, key_blocks, search_strategy, typical_y_range, "
                "room_radius, note FROM structures ORDER BY structure_id"
            ).fetchall()
        return [self._row_to_structure_dict(row) for row in rows]

    def count(self) -> int:
        with self.ctx.sqlite_lock:
            return self.ctx.conn.execute(
                "SELECT COUNT(*) FROM structures"
            ).fetchone()[0]

    # ── 领域特定方法（facade 代理转发）──────────────────────────────

    @staticmethod
    def _row_to_structure_dict(row) -> Dict[str, Any]:
        """行元组 → 结构字典（列顺序与 SELECT 对齐，不含 rowid）。"""
        return {
            "structure_id": row[0],
            "name": row[1],
            "description": row[2],
            "locate_command": row[3],
            "fallback_commands": json.loads(row[4]) if row[4] else [],
            "key_blocks": json.loads(row[5]) if row[5] else [],
            "search_strategy": row[6],
            "typical_y_range": json.loads(row[7]) if row[7] else [0, 64],
            "room_radius": row[8],
            "note": row[9],
        }

    def get_structure(self, name: str) -> Optional[Dict[str, Any]]:
        with self.ctx.sqlite_lock:
            row = self.ctx.conn.execute(
                "SELECT structure_id, name, description, locate_command, "
                "fallback_commands, key_blocks, search_strategy, typical_y_range, "
                "room_radius, note FROM structures WHERE structure_id = ?",
                (name,),
            ).fetchone()
        if row is None:
            return None
        return self._row_to_structure_dict(row)

    def get_search_params(self, structure_name: str) -> Dict[str, Any]:
        s = self.get_structure(structure_name) or {}
        y_range = s.get("typical_y_range", [0, 64])
        return {
            "strategy": s.get("search_strategy"),
            "y_min": y_range[0] if y_range else 0,
            "y_max": y_range[1] if y_range else 64,
            "radius": s.get("room_radius") or 32,
            "key_blocks": s.get("key_blocks", []),
        }

    def get_all_structures(self) -> Dict[str, Any]:
        """全量结构字典 {structure_id: structure_dict}，供 Web 只读展示。"""
        with self.ctx.sqlite_lock:
            rows = self.ctx.conn.execute(
                "SELECT structure_id, name, description, locate_command, "
                "fallback_commands, key_blocks, search_strategy, typical_y_range, "
                "room_radius, note FROM structures"
            ).fetchall()
        return {row[0]: self._row_to_structure_dict(row) for row in rows}
