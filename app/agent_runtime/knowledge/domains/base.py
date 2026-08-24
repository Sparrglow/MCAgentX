"""domains/base — 领域处理器统一接口 + 基础设施上下文。

领域垂直切片架构：
- 每个知识领域是一个自包含模块（DDL + seed + search + format + list + count），
  实现 DomainHandler 接口，放在 domains/ 下。
- core/loader 只提供 DB/FTS/Chroma 基础设施 + handler 调度，不含领域逻辑。
- 加新领域 = 新建 domains/xxx.py + 在 domains/__init__.py 注册一行，core 零改动。
"""

from __future__ import annotations

import re
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, List, Protocol, runtime_checkable

try:
    import jieba
    _jieba_available = True
except ImportError:
    _jieba_available = False

# FTS5 MATCH 语法保留字符（引号/括号/冒号/通配符/布尔操作符等）：
# token 构造 `"token" OR ...` 时必须剥离，否则引号错乱会报
# "unterminated string" / "no such column: OR"，使整个知识域检索降级为空。
_FTS_SAFE_TOKEN = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)


def generate_keywords(text: str) -> str:
    """jieba 分词生成关键词串（FTS5 索引用）。jieba 不可用时回退原文。"""
    if not text:
        return ""
    if not _jieba_available:
        return text
    return " ".join(jieba.cut(text))


class KnowledgeContext:
    """提供给领域 handler 的基础设施访问上下文。

    封装 SQLite 连接、锁、ChromaDB 客户端、embedding 函数等共享基础设施。
    handler 通过本对象访问 DB，不直接依赖 KnowledgeLoader。
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        sqlite_lock: threading.RLock,
        chroma_lock: threading.Lock,
        chroma_client: Any,
        embed_fn: Any,
        min_similarity: float,
        knowledge_root: Path,
        buildings_dir: Path,
    ):
        self.conn = conn
        self.sqlite_lock = sqlite_lock
        self.chroma_lock = chroma_lock
        self.chroma_client = chroma_client
        self.embed_fn = embed_fn
        self.min_similarity = min_similarity
        self.knowledge_root = knowledge_root
        self.buildings_dir = buildings_dir

    def retrieve_ids(
        self,
        table: str,
        query: str,
        n_results: int = 20,
        collection: Any = None,
    ) -> List[Dict[str, Any]]:
        """向量检索 id+score，失败降级 FTS5。

        collection 为 None 或检索异常时降级到 FTS5 关键词检索。
        """
        if collection is not None:
            try:
                results = collection.query(
                    query_texts=[query],
                    n_results=n_results,
                    include=["distances"],
                )
                formatted = []
                for i, doc_id in enumerate(results["ids"][0]):
                    distance = results["distances"][0][i]
                    similarity = 1 - distance
                    formatted.append({"id": doc_id, "similarity": similarity})
                if formatted:
                    print(
                        f"[Knowledge] 向量检索 {table}: query='{query[:30]}', "
                        f"top1={formatted[0]['similarity']:.3f}, 召回={len(formatted)}条"
                    )
                return formatted
            except Exception as e:
                print(f"[Knowledge] 向量检索失败，降级 FTS5: {e}")
        return self.fts_search_ids(table, query, n_results)

    def fts_search_ids(
        self, table: str, query: str, top_k: int = 20
    ) -> List[Dict[str, Any]]:
        """FTS5 关键词检索降级（external content table 模式）。

        jieba 分词后的多个 token 用 OR 连接：FTS5 中空格为隐式 AND，
        多词查询会要求所有 token 同时出现导致几乎无法命中；OR 语义
        召回任一命中条目，符合降级检索"宽召回 + 上层排序"的设计。
        """
        keywords = generate_keywords(query)
        tokens = []
        for t in keywords.split():
            clean = _FTS_SAFE_TOKEN.sub("", t)
            if clean:
                tokens.append(clean)
        if not tokens:
            return []
        match_expr = " OR ".join(f'"{t}"' for t in tokens)
        with self.sqlite_lock:
            try:
                rows = self.conn.execute(
                    f"SELECT rowid FROM {table}_fts WHERE {table}_fts MATCH ? LIMIT ?",
                    (match_expr, top_k),
                ).fetchall()
            except Exception as e:
                print(f"[Knowledge] FTS5 检索失败 ({table}): {e}")
                return []
        return [{"id": str(r[0]), "similarity": 0.5} for r in rows]

    def generate_keywords(self, text: str) -> str:
        """jieba 分词（兼容旧接口，转发到模块函数）。"""
        return generate_keywords(text)


@runtime_checkable
class DomainHandler(Protocol):
    """领域处理器统一接口。

    每个知识领域实现本接口，自包含 DDL + seed + search + format + list + count。
    handler 实例持有 KnowledgeContext（构造时注入），通过 ctx 访问共享基础设施。
    领域特定方法（CRUD / import / lookup 等）由各 handler 自行定义，不在本 Protocol 内。
    """

    name: str
    top_k: int

    def schema_sql(self) -> str:
        """返回该领域的建表 DDL（业务表 + FTS5 虚拟表）。"""
        ...

    def migrate(self) -> None:
        """执行该领域特定的结构迁移（调用 core 通用迁移辅助 + 自身特定迁移）。"""
        ...

    def seed(self) -> None:
        """播种初始数据 / 迁移历史 JSON（幂等）。无种子的领域空实现。"""
        ...

    def search(self, query: str, top_k: int) -> List[Dict[str, Any]]:
        """检索领域知识，返回 top-K 结果（供 get_prompt_context 遍历调用）。"""
        ...

    def format(self, results: List[Dict[str, Any]]) -> str:
        """格式化检索结果为 prompt 上下文片段。"""
        ...

    def list_all(self) -> List[Dict[str, Any]]:
        """列出所有记录（供 Web 只读展示）。"""
        ...

    def count(self) -> int:
        """返回记录数（供 get_overview 统计）。"""
        ...
