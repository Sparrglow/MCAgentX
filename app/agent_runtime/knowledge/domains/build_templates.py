"""领域处理器：建筑模板（SAF 空间分析 + .litematic 导入）。

build_templates 存储建筑蓝图（SAFState 特征 + 压缩体素数据），
向量检索注入 prompt 时通过 encode_blueprint 生成空间语义卡片。
支持 .litematic 文件导入、CRUD + ChromaDB 向量索引同步。
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from .base import KnowledgeContext, generate_keywords
from .buildings.analysis import (
    analyze,
    compress_voxel_data,
    encode_blueprint,
    encode_description,
    get_supported_extensions,
    merge_regions,
    read_litematic,
)
from .buildings.analysis.types import SAFState
from ..core.schema import add_source_column, rebuild_fts, sync_fts_insert, sync_fts_delete

_TABLE_DDL = """\
CREATE TABLE IF NOT EXISTS build_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    category TEXT,
    style TEXT,
    size_x INTEGER,
    size_y INTEGER,
    size_z INTEGER,
    description TEXT,
    materials TEXT,
    layers TEXT,
    search_text TEXT,
    keywords TEXT,
    source TEXT NOT NULL DEFAULT 'runtime',
    created_at TEXT DEFAULT (datetime('now')),
    features TEXT,
    file_hash TEXT
)"""

_FTS_DDL = """\
CREATE VIRTUAL TABLE IF NOT EXISTS build_templates_fts USING fts5(
    keywords, search_text,
    content='build_templates', content_rowid='id'
)"""

_INDEX_DDL = """\
CREATE UNIQUE INDEX IF NOT EXISTS idx_build_templates_file_hash
    ON build_templates(file_hash) WHERE file_hash IS NOT NULL"""


class BuildTemplatesHandler:
    """建筑模板领域处理器（SAF 特征 + ChromaDB 向量检索 + .litematic 导入 + CRUD）。"""

    name = "build_templates"
    top_k = 3

    def __init__(self, ctx: KnowledgeContext):
        self.ctx = ctx
        self._collection = None

    @property
    def collection(self):
        """ChromaDB collection 懒加载。"""
        if self._collection is None and self.ctx.chroma_client is not None:
            self._collection = self.ctx.chroma_client.get_or_create_collection(
                name="build_templates",
                metadata={"hnsw:space": "cosine"},
                embedding_function=self.ctx.embed_fn,
            )
        return self._collection

    def schema_sql(self) -> str:
        return f"{_TABLE_DDL};\n{_FTS_DDL};\n{_INDEX_DDL};"

    def migrate(self) -> None:
        conn = self.ctx.conn
        table = self.name
        rebuilt = add_source_column(conn, table, _TABLE_DDL)
        if rebuilt:
            rebuild_fts(conn, table)
        # 补齐可能缺失的列（source 已存在但 features/file_hash 缺失的旧库）
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
        if "features" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN features TEXT")
            print(f"[Schema] 迁移 {table}: 添加列 features")
        if "file_hash" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN file_hash TEXT")
            print(f"[Schema] 迁移 {table}: 添加列 file_hash")
        # 确保唯一索引存在
        conn.execute(_INDEX_DDL)

    def seed(self) -> None:
        pass  # 无种子数据

    def search(
        self, query: str, top_k: int = 3,
        min_similarity: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        if min_similarity is None:
            min_similarity = self.ctx.min_similarity
        retrieved = self.ctx.retrieve_ids(
            "build_templates", query, n_results=20, collection=self.collection,
        )
        if not retrieved:
            return []
        ids = [int(r["id"]) for r in retrieved if r["id"].isdigit()]
        if not ids:
            return []
        with self.ctx.sqlite_lock:
            placeholders = ",".join("?" * len(ids))
            rows = self.ctx.conn.execute(
                f"SELECT id, name, category, style, size_x, size_y, size_z, "
                f"description, materials, features, source, created_at "
                f"FROM build_templates WHERE id IN ({placeholders})",
                ids,
            ).fetchall()
        score_map = {r["id"]: r["similarity"] for r in retrieved}
        results = []
        for row in rows:
            try:
                materials = json.loads(row[8]) if row[8] else {}
            except (json.JSONDecodeError, TypeError):
                materials = {}
            try:
                features = json.loads(row[9]) if row[9] else {}
            except (json.JSONDecodeError, TypeError):
                features = {}
            item = {
                "id": row[0], "name": row[1], "category": row[2], "style": row[3],
                "size_x": row[4], "size_y": row[5], "size_z": row[6],
                "description": row[7] or "", "materials": materials,
                "features": features, "source": row[10], "created_at": row[11],
                "similarity": score_map.get(str(row[0]), 0),
            }
            if item["similarity"] < min_similarity:
                continue
            results.append(item)
        results.sort(key=lambda x: x["similarity"], reverse=True)
        return results[:top_k]

    def format(self, results: List[Dict[str, Any]]) -> str:
        parts = ["## 建筑模板参考"]
        for r in results:
            parts.append(f"\n### {r['name']} (ID:{r['id']}, {r['category']})")
            feat = r.get("features")
            if feat:
                parts.append(encode_blueprint(feat))
            else:
                size = f"{r.get('size_x', '?')}x{r.get('size_y', '?')}x{r.get('size_z', '?')}"
                parts.append(f"- 尺寸: {size}")
                if r.get("description"):
                    parts.append(f"- 描述: {r['description']}")
        parts.append(
            "\n> 说明: 以上是可参考的建筑蓝图。"
            "\n> 建造优先级（必须遵循）: "
            "1) 先调用 scan_area 或 get_block_at 观察目标位置的地形（高度、障碍物、平整度），"
            "根据实际地形自主设计建造方案（使用 fill / set_block 等工具）；"
            "2) 只有当自主设计遇到困难、或子目标描述明确要求使用模板时，"
            "才考虑使用 build_from_template(template_id, x, y, z) 工具导入模板。"
        )
        return "\n".join(parts)

    def list_all(self) -> List[Dict[str, Any]]:
        with self.ctx.sqlite_lock:
            rows = self.ctx.conn.execute(
                "SELECT id, name, category, style, size_x, size_y, size_z, "
                "description, materials, features, source, created_at "
                "FROM build_templates ORDER BY id"
            ).fetchall()
        result = []
        for row in rows:
            try:
                materials = json.loads(row[8]) if row[8] else {}
            except (json.JSONDecodeError, TypeError):
                materials = {}
            try:
                features = json.loads(row[9]) if row[9] else {}
            except (json.JSONDecodeError, TypeError):
                features = {}
            result.append({
                "id": row[0], "name": row[1], "category": row[2], "style": row[3],
                "size_x": row[4], "size_y": row[5], "size_z": row[6],
                "description": row[7] or "", "materials": materials,
                "features": features, "source": row[10], "created_at": row[11],
            })
        return result

    def count(self) -> int:
        with self.ctx.sqlite_lock:
            return self.ctx.conn.execute(
                "SELECT COUNT(*) FROM build_templates"
            ).fetchone()[0]

    # ── 按模板建造 ──────────────────────────────────────────────

    def get_template_for_build(self, template_id: int) -> Optional[Dict[str, str]]:
        """取出模板的体素数据和空间特征，用于按模板建造。

        返回 {"name", "layers", "features"} 或 None（不存在/无体素数据）。
        layers 为 gzip+base64 压缩体素，features 为 SAFState JSON。
        """
        with self.ctx.sqlite_lock:
            row = self.ctx.conn.execute(
                "SELECT name, layers, features FROM build_templates WHERE id = ?",
                (template_id,),
            ).fetchone()
        if row is None:
            return None
        name, layers, features_json = row
        if not layers:
            return None
        return {"name": name, "layers": layers, "features": features_json or ""}

    # ── CRUD ──────────────────────────────────────────────────────

    def add_build_template(
        self, name: str, category: str, layers: Any,
        style: Optional[str] = None, size_x: Optional[int] = None,
        size_y: Optional[int] = None, size_z: Optional[int] = None,
        description: str = "", materials: Optional[Dict] = None,
        keywords: Optional[str] = None,
    ) -> int:
        search_text = " ".join([name, description or "", category])
        if keywords is None:
            keywords = generate_keywords(search_text)
        materials_json = json.dumps(materials, ensure_ascii=False) if materials else None
        layers_json = json.dumps(layers, ensure_ascii=False) if isinstance(layers, (dict, list)) else layers
        with self.ctx.sqlite_lock:
            cursor = self.ctx.conn.execute(
                "INSERT INTO build_templates (name, category, style, size_x, size_y, size_z, "
                "description, materials, layers, search_text, keywords, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'runtime')",
                (name, category, style, size_x, size_y, size_z,
                 description, materials_json, layers_json, search_text, keywords),
            )
            template_id = cursor.lastrowid
            sync_fts_insert(self.ctx.conn, "build_templates", template_id, keywords, search_text)
            self.ctx.conn.commit()
        if self.collection is not None:
            try:
                with self.ctx.chroma_lock:
                    self.collection.add(
                        ids=[str(template_id)], documents=[search_text],
                        metadatas=[{"category": category, "style": style or ""}],
                    )
            except Exception as e:
                print(f"[INDEX_MISS] build_templates id={template_id} Chroma 同步失败: {e}")
                print(f"[INDEX_MISS] 运行 rebuild_index('build_templates') 修复")
        return template_id

    def update_build_template(self, template_id: int, **fields) -> None:
        allowed = {
            "name", "category", "style", "size_x", "size_y", "size_z",
            "description", "materials", "layers", "features", "search_text", "keywords",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        with self.ctx.sqlite_lock:
            row = self.ctx.conn.execute(
                "SELECT name, category, style, description, search_text, keywords "
                "FROM build_templates WHERE id = ?",
                (template_id,),
            ).fetchone()
            if row is None:
                return
            old = dict(zip(["name", "category", "style", "description", "search_text", "keywords"], row))
            merged = {**old, **updates}
            if any(k in updates for k in ("name", "description", "category")):
                merged["search_text"] = " ".join([
                    merged["name"], merged.get("description") or "", merged["category"]
                ])
            sync_fts_delete(self.ctx.conn, "build_templates", template_id, old["keywords"], old["search_text"])
            set_clause = ", ".join(f"{k} = ?" for k in merged)
            self.ctx.conn.execute(
                f"UPDATE build_templates SET {set_clause} WHERE id = ?",
                list(merged.values()) + [template_id],
            )
            sync_fts_insert(self.ctx.conn, "build_templates", template_id,
                            merged["keywords"], merged["search_text"])
            self.ctx.conn.commit()
        if self.collection is not None:
            try:
                with self.ctx.chroma_lock:
                    self.collection.update(
                        ids=[str(template_id)], documents=[merged["search_text"]],
                        metadatas=[{"category": merged["category"],
                                    "style": merged.get("style") or ""}],
                    )
            except Exception as e:
                print(f"[INDEX_MISS] build_templates id={template_id} Chroma 更新失败: {e}")

    def delete_build_template(self, template_id: int) -> None:
        with self.ctx.sqlite_lock:
            row = self.ctx.conn.execute(
                "SELECT keywords, search_text FROM build_templates WHERE id = ?",
                (template_id,),
            ).fetchone()
            if row is None:
                return
            sync_fts_delete(self.ctx.conn, "build_templates", template_id, row[0], row[1])
            self.ctx.conn.execute("DELETE FROM build_templates WHERE id = ?", (template_id,))
            self.ctx.conn.commit()
        if self.collection is not None:
            try:
                with self.ctx.chroma_lock:
                    self.collection.delete(ids=[str(template_id)])
            except Exception as e:
                print(f"[INDEX_MISS] build_templates id={template_id} Chroma 删除失败: {e}")

    # ── 文件导入：.litematic → 解析 → 特征提取 → 原子幂等写入 ──────

    def import_building(self, file_path: Path, category: str = "file_import") -> Optional[int]:
        """导入单个建筑文件到知识库。

        流程：read_litematic → merge_regions → analyze(SAF) → 计算文件哈希
              → 原子幂等写入 → FTS/ChromaDB 同步。
        """
        file_path = Path(file_path)
        if not file_path.exists():
            print(f"[IMPORT] 文件不存在: {file_path}")
            return None
        if file_path.suffix.lower() not in get_supported_extensions():
            print(f"[IMPORT] 不支持的文件格式: {file_path.suffix}")
            return None
        try:
            regions = read_litematic(file_path)
            field = merge_regions(regions)
            saf = analyze(field)
        except Exception as e:
            print(f"[IMPORT] 解析失败 {file_path.name}: {e}")
            return None
        file_hash = self._compute_sha256(file_path)
        voxel_data = [
            {
                "region_name": r.region_name,
                "position": list(r.position),
                "width": r.width, "height": r.height, "depth": r.depth,
                "palette": r.palette, "block_indices": r.block_indices,
                "tile_entities": r.tile_entities,
            }
            for r in regions
        ]
        compressed_voxel = compress_voxel_data({"regions": voxel_data})
        return self._insert_build_template_from_saf(
            file_name=file_path.name, saf=saf, file_hash=file_hash,
            compressed_voxel=compressed_voxel, category=category,
        )

    def import_buildings_from_dir(self, dir_path: Optional[Path] = None) -> Dict[str, int]:
        """递归批量导入目录下所有支持的建筑文件。

        支持子目录分类：第一级子目录名作为 category 标签。
        """
        if dir_path is None:
            dir_path = self.ctx.buildings_dir
        dir_path = Path(dir_path)
        if not dir_path.exists():
            return {}
        results: Dict[str, int] = {}
        for file_path in sorted(dir_path.rglob("*")):
            if not file_path.is_file():
                continue
            if file_path.suffix.lower() not in get_supported_extensions():
                continue
            rel = file_path.relative_to(dir_path)
            category = rel.parts[0] if len(rel.parts) > 1 else "file_import"
            template_id = self.import_building(file_path, category=category)
            if template_id is not None:
                results[str(rel)] = template_id
        return results

    def _insert_build_template_from_saf(
        self, file_name: str, saf: SAFState, file_hash: str,
        compressed_voxel: str, category: str = "file_import",
    ) -> Optional[int]:
        """原子幂等写入建筑模板（SAFState → DB）。

        使用 INSERT ON CONFLICT(file_hash) DO NOTHING 实现幂等：
        - file_hash 已存在时 cursor.rowcount == 0 → 跳过，返回 None；
        - 无冲突时 cursor.rowcount == 1 → 继续 FTS/ChromaDB 同步。
        """
        saf_json = json.dumps(dataclasses.asdict(saf), ensure_ascii=False)
        materials_json = json.dumps(saf.material_palette, ensure_ascii=False)
        description = encode_description(saf)
        search_text = " ".join([
            file_name, description, category,
            " ".join(saf.material_palette.keys()),
        ])
        keywords = generate_keywords(search_text)
        with self.ctx.sqlite_lock:
            cursor = self.ctx.conn.execute(
                "INSERT INTO build_templates (name, category, style, size_x, size_y, size_z, "
                "description, materials, layers, features, file_hash, "
                "search_text, keywords, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'file_import') "
                "ON CONFLICT(file_hash) WHERE file_hash IS NOT NULL DO NOTHING",
                (file_name, category, None,
                 saf.width, saf.height, saf.depth,
                 description, materials_json,
                 compressed_voxel, saf_json, file_hash,
                 search_text, keywords),
            )
            if cursor.rowcount == 0:
                return None
            template_id = cursor.lastrowid
            sync_fts_insert(self.ctx.conn, "build_templates", template_id, keywords, search_text)
            self.ctx.conn.commit()
        if self.collection is not None:
            try:
                with self.ctx.chroma_lock:
                    self.collection.add(
                        ids=[str(template_id)], documents=[search_text],
                        metadatas=[{"category": category, "style": ""}],
                    )
            except Exception as e:
                print(f"[INDEX_MISS] build_templates id={template_id} Chroma 同步失败: {e}")
                print(f"[INDEX_MISS] 运行 rebuild_index('build_templates') 修复")
        return template_id

    @staticmethod
    def _compute_sha256(file_path: Path) -> str:
        """计算文件 SHA-256 哈希（幂等导入用）。"""
        h = hashlib.sha256()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                h.update(chunk)
        return h.hexdigest()

    def rebuild_chroma(self) -> None:
        """从 SQLite 批量重建 Chroma 索引（幂等：先清空再导入）。"""
        collection = self.collection
        if collection is None:
            print(f"[Knowledge] rebuild_index('build_templates'): ChromaDB 未启用，跳过")
            return
        with self.ctx.sqlite_lock:
            rows = self.ctx.conn.execute(
                "SELECT id, search_text, category, style FROM build_templates"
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
                    metadatas=[{"category": r[2], "style": r[3] or ""} for r in rows],
                )
        print(f"[Knowledge] rebuild_index('build_templates'): 重建 {len(rows)} 条")
