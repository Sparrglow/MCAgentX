"""KnowledgeLoader — 基础设施 + 领域 handler 调度器 + facade 代理。

领域垂直切片架构：
- 基础设施：SQLite 连接/锁、ChromaDB 客户端、embedding 函数、KnowledgeContext；
- 调度器：实例化各领域 handler，init_database 编排建表/迁移/播种，
  get_prompt_context 遍历 handler 检索注入；
- facade 代理：保留领域特定方法（search_/list_/CRUD/import/lookup）作为
  单行转发，保证外部调用方零改动。

加新领域 = 新建 domains/xxx.py + 在 domains/__init__.py 注册一行，
core 文件零改动。
"""

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..domains import HANDLER_CLASSES
from ..domains.base import KnowledgeContext
from .seeder import init_database

try:
    import jieba
    _jieba_available = True
except ImportError:
    _jieba_available = False

try:
    import chromadb
    _chroma_available = True
except ImportError:
    _chroma_available = False


# ── jieba 全局初始化 ──────────────────────────────────────────────

_jieba_initialized = False


def _ensure_jieba() -> None:
    """在 KnowledgeLoader 启动时全局初始化一次 jieba 分词器。"""
    global _jieba_initialized
    if not _jieba_initialized:
        if _jieba_available:
            jieba.initialize()
        _jieba_initialized = True


class KnowledgeLoader:
    """双存储知识库加载器（基础设施 + handler 调度 + facade）。

    Usage:
        kl = KnowledgeLoader(llm_client=llm, config=config)
        kl.load_all()  # 兼容旧接口，实际初始化在 __init__ 完成

        # 结构化查询（facade → structures handler）
        stronghold = kl.get_structure("stronghold")
        ores = kl.get_blocks_by_category("ore")

        # 向量检索（facade → mistakes handler，ChromaDB → FTS5 降级）
        mistakes = kl.search_mistakes("等级排行榜", subgoal_type="command")

        # LLM prompt 上下文（调度器遍历所有 handler 检索注入）
        ctx = kl.get_prompt_context(task_desc="设置记分板")
    """

    def __init__(
        self,
        data_dir: Optional[Path] = None,
        llm_client: Any = None,
        config: Any = None,
        buildings_dir: Optional[Path] = None,
    ):
        _ensure_jieba()

        # ── 目录结构 ──
        self._root = Path(__file__).parent.parent  # knowledge/
        self._data_dir = Path(data_dir) if data_dir else Path(__file__).parent / "data"
        self._buildings_dir = (
            Path(buildings_dir)
            if buildings_dir
            else self._root / "domains" / "buildings" / "imports"
        )
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._buildings_dir.mkdir(parents=True, exist_ok=True)

        self._db_path = self._data_dir / "knowledge.db"
        self._chroma_path = self._data_dir / "chroma_db"

        # ── SQLite（全局读写锁串行化）──────────────────────────────
        self._sqlite_lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self._db_path), check_same_thread=False, timeout=30.0
        )
        with self._sqlite_lock:
            self._conn.execute("PRAGMA busy_timeout = 30000")

        # ── ChromaDB + embedding ──────────────────────────────────
        self._chroma_lock = threading.Lock()
        self._chroma_client = None
        self._embed_fn = None
        embedding_model = getattr(config, "embedding_model", "") if config else ""
        if _chroma_available and llm_client is not None and embedding_model:
            from .embedding import APIEmbeddingFunction
            max_concurrent = getattr(config, "embedding_max_concurrent", 3) if config else 3
            max_cache_size = getattr(config, "embedding_cache_size", 10000) if config else 10000
            self._embed_fn = APIEmbeddingFunction(
                llm_client=llm_client,
                model=embedding_model,
                max_concurrent=max_concurrent,
                max_cache_size=max_cache_size,
            )
            self._chroma_client = chromadb.PersistentClient(path=str(self._chroma_path))

        self._min_similarity = (
            getattr(config, "knowledge_min_similarity", 0.3) if config else 0.3
        )

        # ── 实例化领域 handler ────────────────────────────────────
        ctx = KnowledgeContext(
            conn=self._conn,
            sqlite_lock=self._sqlite_lock,
            chroma_lock=self._chroma_lock,
            chroma_client=self._chroma_client,
            embed_fn=self._embed_fn,
            min_similarity=self._min_similarity,
            knowledge_root=self._root,
            buildings_dir=self._buildings_dir,
        )
        self._handlers: Dict[str, Any] = {}
        for handler_cls in HANDLER_CLASSES:
            h = handler_cls(ctx)
            self._handlers[h.name] = h

        # ── 建表 / 迁移 / 播种 ────────────────────────────────────
        with self._sqlite_lock:
            init_database(self._conn, list(self._handlers.values()))

        # ── block_properties 保留在 JSON（方案书 schema 无此表）─────
        self._block_properties: Dict[str, Any] = {}
        self._load_block_properties_json()

    # ── 兼容旧接口 ──────────────────────────────────────────────────

    def load_all(self) -> None:
        """兼容旧接口：数据库初始化已在 __init__ 中完成。"""
        pass

    # ── block_properties（JSON 保留，非领域 handler）────────────────

    def _load_block_properties_json(self) -> None:
        """从 blocks.json 读取 block_properties（兼容旧接口）。"""
        json_path = self._root / "domains" / "blocks" / "blocks.json"
        if not json_path.exists():
            return
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            props = data.get("block_properties", {})
            self._block_properties = {k.lower(): v for k, v in props.items()}
        except (json.JSONDecodeError, IOError):
            pass

    def get_block_property(self, block_type: str) -> Dict[str, Any]:
        return self._block_properties.get(block_type.lower(), {})

    def is_indestructible(self, block_type: str) -> bool:
        return block_type.lower() in self.get_blocks_by_category("indestructible")

    # ── LLM Prompt Context（调度器：遍历 handler 检索注入）──────────

    def get_prompt_context(self, task_desc: str = "") -> str:
        """统一检索所有知识领域，按相似度召回相关条目注入 prompt。

        全检索架构：不假设 task_desc 属于哪个领域，对所有知识域并行检索，
        各领域独立返回 top-K 结果，相似度决定相关性。LLM 根据注入的内容
        自行判断哪些知识与当前任务相关。

        知识归口：正向规则入 command_rules，错误案例入 mistakes。
        注入顺序：正向知识优先（告知正确做法），错题其次（避免重复犯错）。

        Args:
            task_desc: 任务描述（goal 或子目标描述），为空时返回空串。
        """
        if not task_desc:
            return ""
        parts: List[str] = []
        for h in self._handlers.values():
            results = h.search(task_desc, top_k=h.top_k)
            if not results:
                continue
            snippet = h.format(results)
            if snippet:
                parts.append(snippet)
        return "\n\n".join(parts)

    # ── facade 代理：结构定位（→ structures handler）────────────────

    def get_structure(self, name: str) -> Optional[Dict[str, Any]]:
        return self._handlers["structures"].get_structure(name)

    def get_search_params(self, structure_name: str) -> Dict[str, Any]:
        return self._handlers["structures"].get_search_params(structure_name)

    def get_all_structures(self) -> Dict[str, Any]:
        return self._handlers["structures"].get_all_structures()

    # ── facade 代理：方块分类（→ block_categories handler）──────────

    def get_blocks_by_category(self, category: str) -> list:
        return self._handlers["block_categories"].get_blocks_by_category(category)

    # ── facade 代理：检索（→ 各 handler.search）─────────────────────

    def search_mistakes(
        self,
        query: str,
        subgoal_type: Optional[str] = None,
        top_k: int = 5,
        min_similarity: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        return self._handlers["mistakes"].search(
            query, top_k=top_k, subgoal_type=subgoal_type, min_similarity=min_similarity
        )

    def search_build_templates(
        self,
        query: str,
        top_k: int = 3,
        min_similarity: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        return self._handlers["build_templates"].search(
            query, top_k=top_k, min_similarity=min_similarity
        )

    def search_redstone_circuits(
        self,
        query: str,
        top_k: int = 3,
        min_similarity: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        return self._handlers["redstone_circuits"].search(
            query, top_k=top_k, min_similarity=min_similarity
        )

    def search_command_rules(
        self, query: str, top_k: int = 5
    ) -> List[Dict[str, Any]]:
        return self._handlers["command_rules"].search(query, top_k=top_k)

    def search_block_categories(
        self, query: str, top_k: int = 5
    ) -> List[Dict[str, Any]]:
        return self._handlers["block_categories"].search(query, top_k=top_k)

    def search_structures(
        self, query: str, top_k: int = 5
    ) -> List[Dict[str, Any]]:
        return self._handlers["structures"].search(query, top_k=top_k)

    # ── facade 代理：CRUD 错题集（→ mistakes handler）───────────────

    def add_mistake(
        self,
        domain: str,
        subgoal_type: str,
        desc: str,
        wrong: str,
        correct: str,
        reason: str,
        keywords: Optional[str] = None,
    ) -> int:
        return self._handlers["mistakes"].add_mistake(
            domain, subgoal_type, desc, wrong, correct, reason, keywords=keywords
        )

    def update_mistake(self, mistake_id: int, **fields) -> None:
        self._handlers["mistakes"].update_mistake(mistake_id, **fields)

    def delete_mistake(self, mistake_id: int) -> None:
        self._handlers["mistakes"].delete_mistake(mistake_id)

    # ── facade 代理：CRUD 建筑模板（→ build_templates handler）──────

    def add_build_template(
        self,
        name: str,
        category: str,
        layers: Any,
        style: Optional[str] = None,
        size_x: Optional[int] = None,
        size_y: Optional[int] = None,
        size_z: Optional[int] = None,
        description: str = "",
        materials: Optional[Dict] = None,
        keywords: Optional[str] = None,
    ) -> int:
        return self._handlers["build_templates"].add_build_template(
            name, category, layers, style=style, size_x=size_x, size_y=size_y,
            size_z=size_z, description=description, materials=materials, keywords=keywords,
        )

    def update_build_template(self, template_id: int, **fields) -> None:
        self._handlers["build_templates"].update_build_template(template_id, **fields)

    def delete_build_template(self, template_id: int) -> None:
        self._handlers["build_templates"].delete_build_template(template_id)

    # ── facade 代理：建筑导入（→ build_templates handler）────────────

    def import_building(self, file_path: Path, category: str = "file_import") -> Optional[int]:
        return self._handlers["build_templates"].import_building(file_path, category=category)

    def import_buildings_from_dir(self, dir_path: Optional[Path] = None) -> Dict[str, int]:
        return self._handlers["build_templates"].import_buildings_from_dir(dir_path)

    # ── facade 代理：CRUD 红石电路（→ redstone_circuits handler）─────

    def add_redstone_circuit(
        self,
        name: str,
        search_text: str,
        category: Optional[str] = None,
        function_desc: str = "",
        components: Optional[Any] = None,
        build_steps: Optional[str] = None,
        keywords: Optional[str] = None,
    ) -> int:
        return self._handlers["redstone_circuits"].add_redstone_circuit(
            name, search_text, category=category, function_desc=function_desc,
            components=components, build_steps=build_steps, keywords=keywords,
        )

    def update_redstone_circuit(self, circuit_id: int, **fields) -> None:
        self._handlers["redstone_circuits"].update_redstone_circuit(circuit_id, **fields)

    def delete_redstone_circuit(self, circuit_id: int) -> None:
        self._handlers["redstone_circuits"].delete_redstone_circuit(circuit_id)

    # ── facade 代理：命令规则查询（→ command_rules handler）─────────

    def lookup_command_rule(self, command: str) -> Optional[Dict[str, Any]]:
        return self._handlers["command_rules"].lookup_command_rule(command)

    # ── facade 代理：全量只读列表（→ handler.list_all）──────────────

    def list_block_categories(self) -> List[Dict[str, Any]]:
        return self._handlers["block_categories"].list_all()

    def list_command_rules(self) -> List[Dict[str, Any]]:
        return self._handlers["command_rules"].list_all()

    def list_mistakes(self) -> List[Dict[str, Any]]:
        return self._handlers["mistakes"].list_all()

    def list_build_templates(self) -> List[Dict[str, Any]]:
        return self._handlers["build_templates"].list_all()

    def get_template_for_build(self, template_id: int) -> Optional[Dict[str, str]]:
        """取出模板的体素数据和空间特征，用于按模板建造。

        返回 {"name", "layers", "features"} 或 None（不存在/无体素数据）。
        """
        return self._handlers["build_templates"].get_template_for_build(template_id)

    def list_redstone_circuits(self) -> List[Dict[str, Any]]:
        return self._handlers["redstone_circuits"].list_all()

    # ── facade 代理：索引重建（→ handler.rebuild_chroma）────────────

    def rebuild_index(self, collection_name: Optional[str] = None) -> None:
        """从 SQLite 批量重建 Chroma 索引（幂等：先清空再导入）。"""
        if collection_name:
            targets = [collection_name]
        else:
            targets = [
                h.name for h in self._handlers.values()
                if hasattr(h, "rebuild_chroma")
            ]
        for name in targets:
            h = self._handlers.get(name)
            if h and hasattr(h, "rebuild_chroma"):
                h.rebuild_chroma()

    # ── 总览（→ handler.count）──────────────────────────────────────

    def get_overview(self) -> Dict[str, int]:
        """各知识域条目计数总览，供 Web 页面头部展示。"""
        return {h.name: h.count() for h in self._handlers.values()}

    # ── 生命周期 ────────────────────────────────────────────────────

    def close(self) -> None:
        """关闭 SQLite 连接。"""
        with self._sqlite_lock:
            self._conn.close()
