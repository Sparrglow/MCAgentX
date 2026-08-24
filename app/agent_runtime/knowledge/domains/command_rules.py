"""领域处理器：命令规则（正向知识库）。

命令知识已整体重置为 0：不再向 LLM 注入任何命令模板 / 槽位映射 /
附魔清单等确定性正向知识。工具选择与命令组合完全交由 LLM 基于
工具描述 + 执行反馈自由判断（结构化工具优先，命令仅作 fallback）。

保留本 handler 骨架（DDL / lookup / search 空表安全返回）：
- lookup_command_rule 返回 None 时 executor 安全降级为"非动态任务"；
- 若未来确需重新引入命令知识，重新填充 _COMMAND_RULE_SEEDS 并重启即可。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .base import KnowledgeContext
from ..core.schema import add_source_column, rebuild_fts, sync_fts_insert, sync_fts_delete

_TABLE_DDL = """\
CREATE TABLE IF NOT EXISTS command_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    command_name TEXT NOT NULL UNIQUE,
    syntax TEXT,
    params_desc TEXT,
    side_effects TEXT,
    examples TEXT,
    keywords TEXT,
    search_text TEXT,
    trigger_event TEXT,
    effect_type TEXT,
    source TEXT NOT NULL DEFAULT 'runtime'
)"""

_FTS_DDL = """\
CREATE VIRTUAL TABLE IF NOT EXISTS command_rules_fts USING fts5(
    keywords, search_text,
    content='command_rules', content_rowid='id'
)"""

# 命令知识已重置为 0（2026-08 决策）：空种子，不再向 LLM 注入命令模板。
_COMMAND_RULE_SEEDS: List[dict] = []


def _derive_effect_type(command_name: str) -> Optional[str]:
    """从 command_name 前缀推导 effect_type（8.3 种子与迁移共用单一来源）。"""
    if command_name.startswith("scoreboard"):
        return "SCOREBOARD_CHANGE"
    if (
        command_name.startswith("fill")
        or command_name.startswith("redstone")
        or command_name.startswith("setblock")
    ):
        return "BLOCK_CHANGE"
    return None


class CommandRulesHandler:
    """命令规则领域处理器（FTS5 纯检索，无 ChromaDB）。"""

    name = "command_rules"
    top_k = 5

    def __init__(self, ctx: KnowledgeContext):
        self.ctx = ctx

    def schema_sql(self) -> str:
        return f"{_TABLE_DDL};\n{_FTS_DDL};"

    def migrate(self) -> None:
        conn = self.ctx.conn
        rebuilt = add_source_column(conn, self.name, _TABLE_DDL)
        self._migrate_effect_type(conn)
        if rebuilt:
            rebuild_fts(conn, self.name)

    def _migrate_effect_type(self, conn) -> None:
        """8.3：effect_type 列迁移 + 按 command_name 前缀回填（幂等）。

        新库建表即含 effect_type 列；旧库需 ALTER TABLE 补列，再用
        command_name 前缀推导 effect_type 填充 NULL 行。结构化工具
        （set_block/fill/clone → BLOCK_CHANGE）据此反查 trigger_event。
        """
        cols = {row[1] for row in conn.execute("PRAGMA table_info(command_rules)").fetchall()}
        if "effect_type" not in cols:
            conn.execute("ALTER TABLE command_rules ADD COLUMN effect_type TEXT")
        rows = conn.execute(
            "SELECT id, command_name FROM command_rules WHERE effect_type IS NULL"
        ).fetchall()
        for (rowid, command_name) in rows:
            et = _derive_effect_type(command_name)
            if et:
                conn.execute(
                    "UPDATE command_rules SET effect_type = ? WHERE id = ?",
                    (et, rowid),
                )

    def seed(self) -> None:
        conn = self.ctx.conn
        inserted = 0
        for seed in _COMMAND_RULE_SEEDS:
            search_text = " ".join([
                seed["command_name"], seed["syntax"],
                seed["params_desc"] or "", seed["examples"] or "",
                seed["keywords"] or "",
            ])
            existing = conn.execute(
                "SELECT id, keywords, search_text FROM command_rules WHERE command_name = ?",
                (seed["command_name"],),
            ).fetchone()
            if existing:
                rowid, old_kw, old_st = existing
                sync_fts_delete(conn, "command_rules", rowid, old_kw, old_st)
            else:
                rowid = None
            cursor = conn.execute(
                "INSERT OR REPLACE INTO command_rules "
                "(id, command_name, syntax, params_desc, side_effects, examples, "
                "keywords, search_text, trigger_event, effect_type, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'seed')",
                (rowid, seed["command_name"], seed["syntax"], seed["params_desc"],
                 seed["side_effects"], seed["examples"], seed["keywords"],
                 search_text, seed["trigger_event"],
                 _derive_effect_type(seed["command_name"])),
            )
            sync_fts_insert(conn, "command_rules", cursor.lastrowid,
                            seed["keywords"], search_text)
            if not existing:
                inserted += 1
        if inserted:
            print(f"[Seeder] 插入 command_rules 种子 (+{inserted} 条, source=seed)")

    def search(self, query: str, top_k: int = 5) -> List[Dict[str, Any]]:
        retrieved = self.ctx.fts_search_ids("command_rules", query, top_k=top_k)
        if not retrieved:
            return []
        ids = [int(r["id"]) for r in retrieved if r["id"].isdigit()]
        if not ids:
            return []
        with self.ctx.sqlite_lock:
            placeholders = ",".join("?" * len(ids))
            rows = self.ctx.conn.execute(
                f"SELECT id, command_name, syntax, params_desc, side_effects, "
                f"examples, keywords, trigger_event FROM command_rules "
                f"WHERE id IN ({placeholders})",
                ids,
            ).fetchall()
        score_map = {r["id"]: r["similarity"] for r in retrieved}
        results = []
        for row in rows:
            results.append({
                "id": row[0], "command_name": row[1], "syntax": row[2],
                "params_desc": row[3], "side_effects": row[4],
                "examples": row[5], "keywords": row[6],
                "trigger_event": row[7],
                "similarity": score_map.get(str(row[0]), 0),
            })
        results.sort(key=lambda x: x["similarity"], reverse=True)
        return results[:top_k]

    def format(self, results: List[Dict[str, Any]]) -> str:
        parts = ["## 相关命令规则参考（正向知识，务必遵循）"]
        for r in results:
            parts.append(f"\n### {r['command_name']}")
            parts.append(f"- 语法: `{r['syntax']}`")
            if r.get("params_desc"):
                parts.append(f"- 参数说明: {r['params_desc']}")
            if r.get("side_effects"):
                parts.append(f"- 副作用/警告: {r['side_effects']}")
            if r.get("examples"):
                parts.append(f"- 示例:\n```\n{r['examples']}\n```")
        return "\n".join(parts)

    def list_all(self) -> List[Dict[str, Any]]:
        with self.ctx.sqlite_lock:
            rows = self.ctx.conn.execute(
                "SELECT id, command_name, syntax, params_desc, side_effects, "
                "examples, keywords, trigger_event FROM command_rules ORDER BY id"
            ).fetchall()
        return [
            {"id": r[0], "command_name": r[1], "syntax": r[2],
             "params_desc": r[3], "side_effects": r[4], "examples": r[5],
             "keywords": r[6], "trigger_event": r[7]}
            for r in rows
        ]

    def count(self) -> int:
        with self.ctx.sqlite_lock:
            return self.ctx.conn.execute(
                "SELECT COUNT(*) FROM command_rules"
            ).fetchone()[0]

    def lookup_command_rule(self, command: str) -> Optional[Dict[str, Any]]:
        """根据命令文本查询命令规则（含副作用警告 + 事件映射）。

        匹配逻辑：从每条规则的 syntax 字段提取命令前缀（第一个占位符
        <...> 或 [...] 之前的文本），检查 command 是否以该前缀开头
        （含词边界，避免 "fill" 误匹配 "filler"）。多条命中时取前缀
        最长的（最精确匹配）。无占位符的 syntax（如纯参考条目
        armor_slot_names）不参与命令匹配。

        精确化校验：syntax 中占位符之后的字面量 token（如
        redstone_place 的 "redstone_wire"）也必须出现在 command 中，
        否则视为未命中——避免 "setblock 0 64 0 repeating_command_block"
        误命中"放置红石粉"规则并触发 block_update 事件等待。
        """
        if not command:
            return None
        cmd_lower = command.lower().strip()
        with self.ctx.sqlite_lock:
            rows = self.ctx.conn.execute(
                "SELECT command_name, syntax, params_desc, side_effects, "
                "examples, keywords, trigger_event FROM command_rules"
            ).fetchall()
        best_match = None
        best_len = 0
        for row in rows:
            syntax = row[1] or ""
            tokens = syntax.split()
            if not tokens:
                continue
            prefix_parts: List[str] = []
            literal_after: List[str] = []
            seen_placeholder = False
            for tok in tokens:
                if tok.startswith("<") or tok.startswith("["):
                    seen_placeholder = True
                    continue
                if not seen_placeholder:
                    prefix_parts.append(tok)
                elif "<" not in tok and "[" not in tok:
                    literal_after.append(tok.strip("{}").lower())
            prefix = " ".join(prefix_parts).strip().lower()
            if not prefix:
                continue
            if not (cmd_lower == prefix or cmd_lower.startswith(prefix + " ")):
                continue
            if literal_after and not all(f" {lit}" in f" {cmd_lower}" for lit in literal_after):
                continue
            if len(prefix) > best_len:
                best_match = {
                    "command_name": row[0], "syntax": row[1],
                    "params_desc": row[2], "side_effects": row[3],
                    "examples": row[4], "keywords": row[5],
                    "trigger_event": row[6],
                }
                best_len = len(prefix)
        return best_match
