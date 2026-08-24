"""tasks.db 结构层：DDL + 版本迁移 + FTS5 同步原语。

只负责表结构定义与迁移，不含任何业务数据。
参考 knowledge/schema.py 的设计模式：
- external content FTS5 表（content=主表, content_rowid='id'）
- sync_fts_insert / sync_fts_delete 在主表增删时同步索引
"""
import sqlite3


# ── DDL：建表脚本 ──────────────────────────────────────────────────

SCHEMA_SQL = """
-- 任务主表
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    goal TEXT NOT NULL,
    status TEXT NOT NULL,               -- running/completed/failed/cancelled
    result TEXT,
    error TEXT,
    started_at REAL NOT NULL,
    finished_at REAL,
    max_iterations INTEGER DEFAULT 50,
    current_world TEXT,
    llm_model TEXT,
    total_steps INTEGER DEFAULT 0,
    total_llm_calls INTEGER DEFAULT 0,
    total_tool_calls INTEGER DEFAULT 0,
    total_tokens INTEGER DEFAULT 0,
    replan_count INTEGER DEFAULT 0,
    source TEXT DEFAULT 'web'
);

-- 子目标表
CREATE TABLE IF NOT EXISTS subgoals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    description TEXT NOT NULL,
    subgoal_type TEXT,
    status TEXT NOT NULL,               -- pending/running/completed/failed/skipped
    max_steps INTEGER,
    steps_used INTEGER,
    retry_count INTEGER DEFAULT 0,
    result TEXT,
    failure_feedback TEXT,
    started_at REAL,
    finished_at REAL,
    FOREIGN KEY (task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_subgoals_task ON subgoals(task_id);

-- 任务事件流（统一事件表：日志 + 状态变更 + 工具调用 + LLM调用 + 重规划）
CREATE TABLE IF NOT EXISTS task_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    timestamp REAL NOT NULL,
    event_type TEXT NOT NULL,           -- log/subgoal_start/subgoal_status/tool_call/llm_call/replan/intervene/cancel/skip
    payload TEXT NOT NULL,              -- JSON
    FOREIGN KEY (task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_task_events_seq ON task_events(task_id, seq);

-- 工具调用完整追踪
CREATE TABLE IF NOT EXISTS tool_traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    subgoal_id INTEGER,
    step INTEGER NOT NULL,
    tool_name TEXT NOT NULL,
    args TEXT,                          -- JSON
    result TEXT,                        -- 截断到 4KB
    result_full_size INTEGER,
    duration_ms INTEGER,
    world TEXT,
    timestamp REAL NOT NULL,
    FOREIGN KEY (task_id) REFERENCES tasks(task_id) ON DELETE CASCADE,
    FOREIGN KEY (subgoal_id) REFERENCES subgoals(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_tool_traces_task ON tool_traces(task_id);

-- LLM 调用追踪
CREATE TABLE IF NOT EXISTS llm_traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    subgoal_id INTEGER,
    step INTEGER NOT NULL,
    phase TEXT NOT NULL,                -- decompose/execute/replan
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    duration_ms INTEGER,
    has_tool_calls INTEGER,
    response_summary TEXT,
    timestamp REAL NOT NULL,
    FOREIGN KEY (task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_llm_traces_task ON llm_traces(task_id);

-- 任务全文索引（用于历史任务检索，注入 Agent 记忆）
-- tokenize='trigram'：按 3 字符滑动窗口分词，对中文友好（不需要 jieba 预处理），
-- 支持子串匹配。查询字符串 < 3 字符时无法走 FTS 索引，调用方需降级 LIKE。
CREATE VIRTUAL TABLE IF NOT EXISTS tasks_fts USING fts5(
    task_id UNINDEXED,
    goal,
    result,
    content='tasks',
    content_rowid='rowid',
    tokenize='trigram'
);

-- 玩家记忆（迁移自 agent_memory.json）
CREATE TABLE IF NOT EXISTS memory_players (
    name TEXT PRIMARY KEY,
    first_seen INTEGER,
    last_seen INTEGER,
    join_count INTEGER DEFAULT 0,
    notes TEXT DEFAULT '',
    importance INTEGER DEFAULT 0,
    extra TEXT DEFAULT '{}'              -- JSON 扩展字段
);

-- 地点记忆（迁移自 agent_memory.json）
CREATE TABLE IF NOT EXISTS memory_locations (
    name TEXT PRIMARY KEY,
    x REAL NOT NULL,
    y REAL NOT NULL,
    z REAL NOT NULL,
    world TEXT NOT NULL,
    description TEXT DEFAULT '',
    importance INTEGER DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memory_locations_world ON memory_locations(world);

-- 事件记忆（迁移自 agent_memory.json）
CREATE TABLE IF NOT EXISTS memory_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    description TEXT NOT NULL,
    timestamp INTEGER NOT NULL,
    world TEXT
);
CREATE INDEX IF NOT EXISTS idx_memory_events_type ON memory_events(event_type);
CREATE INDEX IF NOT EXISTS idx_memory_events_timestamp ON memory_events(timestamp);

-- 事实记忆（迁移自 agent_memory.json）
CREATE TABLE IF NOT EXISTS memory_facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fact TEXT NOT NULL UNIQUE,
    importance INTEGER DEFAULT 0,
    created_at INTEGER NOT NULL
);

-- 快捷指令模板
-- goal_text: 自然语言目标（Agent 模式），可为 NULL
-- tool_name + tool_args: 直接工具调用（快捷模式），可为 NULL
-- 两者互斥：有 tool_name 时直接调 Bridge API 绕过 LLM，否则走 Agent
CREATE TABLE IF NOT EXISTS command_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL,
    goal_text TEXT,
    tool_name TEXT,
    tool_args TEXT DEFAULT '{}',
    is_builtin INTEGER DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

-- 会话表（任务级隔离的会话外壳）
-- 一个 Session 包含多个 Task（Turn）；短期记忆按任务瞬时创建，不跨 Turn 共享
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL DEFAULT 'default',
    status TEXT NOT NULL DEFAULT 'idle',  -- idle | running | ended
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

-- 子目标级执行态检查点（P1-2）
-- 存 TaskState.to_dict() 的 JSON，恢复语义为「从下一个未完成子目标继续」
-- task_id 与 tasks 一一对应（PRIMARY KEY），覆盖式写入最新检查点
CREATE TABLE IF NOT EXISTS task_checkpoints (
    task_id TEXT PRIMARY KEY,
    state_json TEXT NOT NULL,
    updated_at REAL NOT NULL,
    FOREIGN KEY (task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
);
"""


# ── 版本迁移 ──────────────────────────────────────────────────────

# Phase 4 工具改名全量映射（契约 A），用于 tasks.db 历史 tool_traces 迁移。
# 键为旧名，值为新名；原样保留的工具不在此列。
_TOOL_NAME_MIGRATION = {
    "place_block": "set_block",
    "replace_blocks": "fill",
    "cmd_set_block": "set_block",
    "cmd_fill": "fill",
    "cmd_clone": "clone",
    "cmd_summon": "spawn_entity",
    "cmd_kill": "remove_entity",
    "cmd_damage": "damage",
    "cmd_tag_add": "tag",
    "cmd_tag_remove": "tag",
    "cmd_particle": "particle",
    "cmd_set_difficulty": "set_difficulty",
    "cmd_get_data": "nbt_get",
    "cmd_merge_data": "nbt_merge",
    "cmd_modify_data": "nbt_merge",
    "cmd_create_objective": "create_objective",
    "cmd_set_score": "set_score",
    "cmd_add_score": "add_score",
    "cmd_reset_score": "reset_score",
    "cmd_save_structure": "save_structure",
    "cmd_load_structure": "load_structure",
    "cmd_run_function": "run_function",
    "cmd_run_commands": "run_commands",
    "cmd_get_player_position": "get_player_state",
    "cmd_bounding_box": "bounding_box",
    "cmd_distance": "distance",
    "cmd_set_gamemode": "set_gamemode",
    "cmd_give": "give_item_to_player",
    "cmd_teleport": "teleport_player",
    "cmd_apply_effect": "apply_effect_to_player",
    "cmd_add_xp": "add_xp",
    "cmd_get_player_list": "get_online_players",
    "cmd_replace_item": "replace_item",
    "cmd_loot": "loot",
}

# Phase 4 首次引入的 schema 版本号（tool_traces.tool_name 迁移）
_SCHEMA_VERSION = 5


def migrate_schema(conn: sqlite3.Connection) -> None:
    """版本迁移与结构修复。"""
    conn.execute("PRAGMA foreign_keys = ON")

    # v2: command_templates 新增 tool_name / tool_args 列
    cols = {row[1] for row in conn.execute("PRAGMA table_info(command_templates)").fetchall()}
    if "tool_name" not in cols:
        conn.execute("ALTER TABLE command_templates ADD COLUMN tool_name TEXT")
    if "tool_args" not in cols:
        conn.execute("ALTER TABLE command_templates ADD COLUMN tool_args TEXT DEFAULT '{}'")

    # v3: tasks 表新增 session_id 列（Phase 3 Session 支持）
    # 现有任务为隐式 Session（session_id=NULL），新任务关联到显式 Session
    task_cols = {row[1] for row in conn.execute("PRAGMA table_info(tasks)").fetchall()}
    if "session_id" not in task_cols:
        conn.execute(
            "ALTER TABLE tasks ADD COLUMN session_id TEXT REFERENCES sessions(session_id)"
        )

    # v4: tool_traces.tool_name 历史数据迁移（Phase 4 工具改名，8.6）
    # 幂等：UPDATE 只命中旧名行，重复跑无副作用；user_version 门控避免重复扫描。
    # v5: 移除 subgoals.success_condition 列（机械验证整体拆除，判定改执行反馈）
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version < _SCHEMA_VERSION:
        _migrate_tool_trace_names(conn)
        sg_cols = {row[1] for row in conn.execute("PRAGMA table_info(subgoals)").fetchall()}
        if "success_condition" in sg_cols:
            conn.execute("ALTER TABLE subgoals DROP COLUMN success_condition")
        conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")


def _migrate_tool_trace_names(conn: sqlite3.Connection) -> None:
    """把 tool_traces.tool_name 中的旧工具名改写为新名（契约 A 全量）。"""
    for old, new in _TOOL_NAME_MIGRATION.items():
        conn.execute(
            "UPDATE tool_traces SET tool_name = ? WHERE tool_name = ?",
            (new, old),
        )


# ── FTS5 同步原语（external content 模式）──────────────────────────
#
# external content FTS5 表的 delete 必须用特殊语法：
#     INSERT INTO tasks_fts(tasks_fts, rowid, goal, result)
#         VALUES('delete', :rowid, :goal, :result);
# 不能用 `DELETE FROM tasks_fts WHERE rowid = ?`——会导致 FTS5 内部
# 影子表（tasks_fts_data/idx/docsize）状态失配，后续操作抛
# "database disk image is malformed"（参考 knowledge/schema.py 的已验证实现）。
#
# 约定：tasks_fts 索引列 = (task_id UNINDEXED, goal, result)
# 索引列（不含 UNINDEXED）：goal, result。
# 'delete' 命令要求提供所有索引列的当前值（用于校验）。
# UNINDEXED 列（task_id）不参与索引，无需提供。


def sync_fts_insert(
    conn: sqlite3.Connection,
    task_id: str,
    goal: str,
    result: str = "",
) -> None:
    """主表插入后同步 tasks_fts 索引。

    external content 模式下，FTS 表不存储原始数据，只索引。
    插入时用 rowid 关联主表。
    """
    # 查主表 rowid（task_id 是 TEXT PRIMARY KEY，不是 rowid 别名，需显式查）
    row = conn.execute(
        "SELECT rowid FROM tasks WHERE task_id = ?", (task_id,)
    ).fetchone()
    if row is None:
        return
    rowid = row[0]
    conn.execute(
        "INSERT INTO tasks_fts(rowid, task_id, goal, result) VALUES (?, ?, ?, ?)",
        (rowid, task_id, goal, result or ""),
    )


def sync_fts_replace(
    conn: sqlite3.Connection,
    task_id: str,
    old_goal: str,
    old_result: str,
    new_goal: str,
    new_result: str,
) -> None:
    """主表更新后同步 tasks_fts 索引（delete 旧值 + insert 新值）。

    external content 模式下，FTS5 'delete' 命令用提供的值与索引内部状态
    做校验——必须提供**更新前**的旧值，否则校验失配导致
    "database disk image is malformed"。

    因此调用方必须在 UPDATE 主表**之前** SELECT 旧值，UPDATE 之后再
    调用本函数传入 old_*/new_* 两组值。

    Args:
        conn: 数据库连接
        task_id: 任务 ID
        old_goal: 更新前的 goal（FTS delete 校验用）
        old_result: 更新前的 result（FTS delete 校验用）
        new_goal: 更新后的 goal（FTS insert 用）
        new_result: 更新后的 result（FTS insert 用）
    """
    row = conn.execute(
        "SELECT rowid FROM tasks WHERE task_id = ?", (task_id,)
    ).fetchone()
    if row is None:
        return
    rowid = row[0]
    # 'delete'：用旧值删除索引项（goal, result 是索引列，必须匹配索引时的值）
    conn.execute(
        "INSERT INTO tasks_fts(tasks_fts, rowid, goal, result) "
        "VALUES ('delete', ?, ?, ?)",
        (rowid, old_goal or "", old_result or ""),
    )
    # 重新插入新值
    conn.execute(
        "INSERT INTO tasks_fts(rowid, task_id, goal, result) VALUES (?, ?, ?, ?)",
        (rowid, task_id, new_goal or "", new_result or ""),
    )


def sync_fts_delete(conn: sqlite3.Connection, task_id: str) -> None:
    """主表删除前清除 tasks_fts 索引（external content 'delete' 命令）。

    必须在 DELETE FROM tasks 之前调用，否则主表行已删除无法读取旧值。
    """
    row = conn.execute(
        "SELECT rowid, goal, result FROM tasks WHERE task_id = ?", (task_id,)
    ).fetchone()
    if row is None:
        return
    rowid, goal, result = row
    conn.execute(
        "INSERT INTO tasks_fts(tasks_fts, rowid, goal, result) "
        "VALUES ('delete', ?, ?, ?)",
        (rowid, goal or "", result or ""),
    )


def rebuild_tasks_fts(conn: sqlite3.Connection) -> None:
    """全量重建 tasks_fts 索引（修复索引不一致）。

    external content 模式下用 'rebuild' 命令从主表全量重建。
    """
    conn.execute("INSERT INTO tasks_fts(tasks_fts) VALUES('rebuild')")
