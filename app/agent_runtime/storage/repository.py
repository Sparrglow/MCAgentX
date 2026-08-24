"""TaskRepository — tasks.db 的 CRUD 与查询接口。

所有 SQL 操作在全局锁内串行执行（沿用 knowledge 模块已验证模式）。
check_same_thread=False + 全局锁是安全的：FastAPI ThreadPoolExecutor
跨线程访问时，锁保证同一时刻只有一个线程操作连接。

接口分组：
- 任务 CRUD：create_task, update_task_status, update_task_metrics, get_task, list_tasks
- 子目标：create_subgoal, update_subgoal_status, get_subgoals
- 事件流：append_event, get_events_after
- 追踪：record_tool_call, record_llm_call, get_tool_traces, get_llm_traces
- 记忆（玩家/地点/事件/事实）：UPSERT + 查询
- 模板：CRUD
- 维护：cleanup_old_tasks, search_tasks (FTS5)
"""
import json
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

from .schema import (
    SCHEMA_SQL,
    migrate_schema,
    sync_fts_insert,
    sync_fts_replace,
    sync_fts_delete,
    rebuild_tasks_fts,
)
from .seeds import seed_builtin_templates


# 工具结果截断阈值（4KB，避免大返回撑爆数据库）
_RESULT_TRUNCATE_SIZE = 4096
# LLM 响应摘要截断（500 字符）
_LLM_SUMMARY_TRUNCATE = 500


class TaskRepository:
    """tasks.db 仓库，线程安全（全局锁串行所有 SQL）。"""

    def __init__(self, db_path: str):
        self._db_path = db_path
        # check_same_thread=False：跨线程共用连接的必要条件
        # 全局锁 _lock 保证同一时刻只有一个线程操作连接
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False, timeout=30.0)
        # busy_timeout：SQLite 锁冲突时等待 30s 而非立即报 "database is locked"
        # （Windows 文件锁释放有延迟，ThreadPoolExecutor 并发写时必需）
        self._conn.execute("PRAGMA busy_timeout = 30000")
        # 启用外键级联删除
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._init_schema()

    def _init_schema(self) -> None:
        """初始化 schema + 迁移 + 种子数据。"""
        with self._lock:
            self._conn.executescript(SCHEMA_SQL)
            migrate_schema(self._conn)
            seed_builtin_templates(self._conn)
            self._conn.commit()

    def close(self) -> None:
        """关闭数据库连接。"""
        with self._lock:
            self._conn.close()

    def get_schema_version(self) -> int:
        """读取当前 schema 版本（PRAGMA user_version，真实落库状态）。"""
        with self._lock:
            row = self._conn.execute("PRAGMA user_version").fetchone()
            return int(row[0]) if row else 0

    # ── Session CRUD（Phase 3）─────────────────────────────────────

    def create_session(
        self,
        session_id: str,
        user_id: str = "default",
        status: str = "idle",
    ) -> None:
        """创建新会话记录。"""
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO sessions (session_id, user_id, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (session_id, user_id, status, now, now),
            )
            self._conn.commit()

    def get_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        """获取会话记录。"""
        with self._lock:
            row = self._conn.execute(
                "SELECT session_id, user_id, status, created_at, updated_at "
                "FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "session_id": row[0], "user_id": row[1], "status": row[2],
            "created_at": row[3], "updated_at": row[4],
        }

    def list_sessions(self, user_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """列出会话（可按 user_id 过滤）。"""
        with self._lock:
            if user_id:
                rows = self._conn.execute(
                    "SELECT session_id, user_id, status, created_at, updated_at "
                    "FROM sessions WHERE user_id = ? ORDER BY updated_at DESC",
                    (user_id,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT session_id, user_id, status, created_at, updated_at "
                    "FROM sessions ORDER BY updated_at DESC"
                ).fetchall()
        return [
            {"session_id": r[0], "user_id": r[1], "status": r[2],
             "created_at": r[3], "updated_at": r[4]}
            for r in rows
        ]

    def update_session_status(self, session_id: str, status: str) -> None:
        """更新会话状态。"""
        with self._lock:
            self._conn.execute(
                "UPDATE sessions SET status = ?, updated_at = ? WHERE session_id = ?",
                (status, time.time(), session_id),
            )
            self._conn.commit()

    def delete_session(self, session_id: str) -> None:
        """删除会话记录（级联删除关联 tasks）。"""
        with self._lock:
            self._conn.execute(
                "DELETE FROM sessions WHERE session_id = ?", (session_id,)
            )
            self._conn.commit()

    def get_session_tasks(self, session_id: str) -> List[Dict[str, Any]]:
        """获取会话下所有 Turn（按时间排序）。"""
        with self._lock:
            rows = self._conn.execute(
                "SELECT task_id, goal, status, result, started_at, finished_at "
                "FROM tasks WHERE session_id = ? ORDER BY started_at ASC",
                (session_id,),
            ).fetchall()
        return [
            {"task_id": r[0], "goal": r[1], "status": r[2], "result": r[3],
             "started_at": r[4], "finished_at": r[5]}
            for r in rows
        ]

    # ── 任务 CRUD ──────────────────────────────────────────────────

    def create_task(
        self,
        task_id: str,
        goal: str,
        max_iterations: int = 50,
        current_world: Optional[str] = None,
        llm_model: Optional[str] = None,
        source: str = "web",
        session_id: Optional[str] = None,
    ) -> None:
        """创建新任务记录。

        Phase 3: session_id 关联到会话外壳 Session（NULL=隐式独立 Session）。
        """
        with self._lock:
            self._conn.execute(
                "INSERT INTO tasks "
                "(task_id, goal, status, started_at, max_iterations, "
                "current_world, llm_model, source, session_id) "
                "VALUES (?, ?, 'running', ?, ?, ?, ?, ?, ?)",
                (task_id, goal, time.time(), max_iterations,
                 current_world, llm_model, source, session_id),
            )
            sync_fts_insert(self._conn, task_id, goal, "")
            self._conn.commit()

    def update_task_status(
        self,
        task_id: str,
        status: str,
        result: Optional[str] = None,
        error: Optional[str] = None,
    ) -> None:
        """更新任务状态（completed/failed/cancelled）。

        result 变化时同步 tasks_fts 索引：UPDATE 前先 SELECT 旧值，
        UPDATE 后用旧值执行 FTS 'delete' + 用新值 insert，
        避免索引校验失配导致 "malformed"。
        """
        with self._lock:
            if result is not None or error is not None:
                # UPDATE 前查旧值（FTS 'delete' 校验需要更新前的值）
                old_row = self._conn.execute(
                    "SELECT goal, result FROM tasks WHERE task_id = ?", (task_id,)
                ).fetchone()
                # UPDATE 主表
                self._conn.execute(
                    "UPDATE tasks SET status = ?, result = ?, error = ?, finished_at = ? "
                    "WHERE task_id = ?",
                    (status, result, error, time.time(), task_id),
                )
                # 同步 FTS（仅当 result 实际变化时才 replace，避免无谓操作）
                if old_row:
                    old_goal, old_result = old_row
                    new_result = result if result is not None else ""
                    if (old_result or "") != new_result:
                        sync_fts_replace(
                            self._conn, task_id,
                            old_goal=old_goal or "",
                            old_result=old_result or "",
                            new_goal=old_goal or "",
                            new_result=new_result,
                        )
            else:
                self._conn.execute(
                    "UPDATE tasks SET status = ?, finished_at = ? WHERE task_id = ?",
                    (status, time.time(), task_id),
                )
            self._conn.commit()

    def update_task_metrics(self, task_id: str, **metrics) -> None:
        """更新任务运行指标（步数/调用次数/Token 等）。

        支持的 metrics 键：total_steps, total_llm_calls, total_tool_calls,
        total_tokens, replan_count, current_world。
        """
        if not metrics:
            return
        allowed = {
            "total_steps", "total_llm_calls", "total_tool_calls",
            "total_tokens", "replan_count", "current_world",
        }
        updates = {k: v for k, v in metrics.items() if k in allowed}
        if not updates:
            return
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        params = list(updates.values()) + [task_id]
        with self._lock:
            self._conn.execute(
                f"UPDATE tasks SET {set_clause} WHERE task_id = ?", params
            )
            self._conn.commit()

    def mark_stale_running_tasks(self) -> int:
        """服务启动时清理 DB 中遗留的 running 任务（进程重启导致的内存孤儿）。

        进程崩溃/重启后，内存 _task_controls 丢失，DB 中所有 running 任务
        永远无法再被终止（task_stop 查不到 TaskControl）。启动时统一落终态，
        返回受影响的任务数。
        """
        with self._lock:
            cur = self._conn.execute(
                "UPDATE tasks SET status = 'cancelled', finished_at = ?, "
                "error = '服务重启，遗留的运行中任务已自动取消' "
                "WHERE status = 'running'",
                (time.time(),),
            )
            self._conn.commit()
            return cur.rowcount

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        """获取任务详情。"""
        with self._lock:
            row = self._conn.execute(
                "SELECT task_id, goal, status, result, error, started_at, finished_at, "
                "max_iterations, current_world, llm_model, total_steps, total_llm_calls, "
                "total_tool_calls, total_tokens, replan_count, source "
                "FROM tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
        if row is None:
            return None
        keys = [
            "task_id", "goal", "status", "result", "error", "started_at",
            "finished_at", "max_iterations", "current_world", "llm_model",
            "total_steps", "total_llm_calls", "total_tool_calls",
            "total_tokens", "replan_count", "source",
        ]
        return dict(zip(keys, row))

    def list_tasks(
        self,
        limit: int = 50,
        offset: int = 0,
        status_filter: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """列出任务（按开始时间倒序）。"""
        with self._lock:
            if status_filter:
                rows = self._conn.execute(
                    "SELECT task_id, goal, status, result, started_at, finished_at, "
                    "current_world, llm_model, total_steps "
                    "FROM tasks WHERE status = ? "
                    "ORDER BY started_at DESC LIMIT ? OFFSET ?",
                    (status_filter, limit, offset),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT task_id, goal, status, result, started_at, finished_at, "
                    "current_world, llm_model, total_steps "
                    "FROM tasks ORDER BY started_at DESC LIMIT ? OFFSET ?",
                    (limit, offset),
                ).fetchall()
        keys = [
            "task_id", "goal", "status", "result", "started_at",
            "finished_at", "current_world", "llm_model", "total_steps",
        ]
        return [dict(zip(keys, row)) for row in rows]

    def search_tasks(self, keyword: str, limit: int = 5) -> List[Dict[str, Any]]:
        """FTS5 trigram 检索相似任务（用于历史任务注入 Agent prompt）。

        tasks_fts 使用 trigram tokenizer（按 3 字符滑动窗口分词），
        对中文友好，不需要 jieba 预处理，支持子串匹配。

        trigram 要求查询字符串 >= 3 字符才能走 FTS 索引；
        < 3 字符时降级 LIKE 查询（任务数据量小，LIKE 性能足够）。
        """
        if not keyword or not keyword.strip():
            return []
        kw = keyword.strip()
        keys = ["task_id", "goal", "status", "result"]
        with self._lock:
            if len(kw) >= 3:
                # trigram 查询：用双引号包裹避免特殊字符解析，FTS5 自动按 3 字符切分
                match_expr = f'"{kw}"'
                try:
                    rows = self._conn.execute(
                        "SELECT t.task_id, t.goal, t.status, t.result "
                        "FROM tasks_fts f JOIN tasks t ON t.rowid = f.rowid "
                        "WHERE tasks_fts MATCH ? AND t.status IN ('completed', 'failed') "
                        "ORDER BY rank LIMIT ?",
                        (match_expr, limit),
                    ).fetchall()
                except sqlite3.OperationalError:
                    # FTS 查询语法错误（特殊字符等），降级 LIKE
                    rows = self._conn.execute(
                        "SELECT task_id, goal, status, result FROM tasks "
                        "WHERE status IN ('completed', 'failed') "
                        "AND (goal LIKE ? OR result LIKE ?) "
                        "ORDER BY started_at DESC LIMIT ?",
                        (f"%{kw}%", f"%{kw}%", limit),
                    ).fetchall()
            else:
                # < 3 字符：trigram 无法匹配，降级 LIKE
                rows = self._conn.execute(
                    "SELECT task_id, goal, status, result FROM tasks "
                    "WHERE status IN ('completed', 'failed') "
                    "AND (goal LIKE ? OR result LIKE ?) "
                    "ORDER BY started_at DESC LIMIT ?",
                    (f"%{kw}%", f"%{kw}%", limit),
                ).fetchall()
        return [dict(zip(keys, row)) for row in rows]

    # ── 子目标 ──────────────────────────────────────────────────────

    def create_subgoal(
        self,
        task_id: str,
        idx: int,
        description: str,
        subgoal_type: str,
        max_steps: int,
    ) -> int:
        """创建子目标记录，返回自增 id。"""
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO subgoals "
                "(task_id, idx, description, subgoal_type, status, max_steps, "
                "started_at) "
                "VALUES (?, ?, ?, ?, 'pending', ?, ?)",
                (task_id, idx, description, subgoal_type, max_steps, time.time()),
            )
            self._conn.commit()
            return cur.lastrowid

    def update_subgoal_status(
        self,
        subgoal_id: int,
        status: str,
        result: Optional[str] = None,
        steps_used: Optional[int] = None,
        retry_count: Optional[int] = None,
        failure_feedback: Optional[str] = None,
    ) -> None:
        """更新子目标状态。"""
        with self._lock:
            sets = ["status = ?"]
            params: List[Any] = [status]
            if result is not None:
                sets.append("result = ?")
                params.append(result)
            if steps_used is not None:
                sets.append("steps_used = ?")
                params.append(steps_used)
            if retry_count is not None:
                sets.append("retry_count = ?")
                params.append(retry_count)
            if failure_feedback is not None:
                sets.append("failure_feedback = ?")
                params.append(failure_feedback)
            if status in ("completed", "failed", "skipped"):
                sets.append("finished_at = ?")
                params.append(time.time())
            params.append(subgoal_id)
            self._conn.execute(
                f"UPDATE subgoals SET {', '.join(sets)} WHERE id = ?", params
            )
            self._conn.commit()

    def get_subgoals(self, task_id: str) -> List[Dict[str, Any]]:
        """获取任务的所有子目标。"""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, task_id, idx, description, subgoal_type, status, "
                "max_steps, steps_used, retry_count, result, failure_feedback, "
                "started_at, finished_at "
                "FROM subgoals WHERE task_id = ? ORDER BY idx",
                (task_id,),
            ).fetchall()
        keys = [
            "id", "task_id", "idx", "description", "subgoal_type", "status",
            "max_steps", "steps_used", "retry_count", "result",
            "failure_feedback", "started_at", "finished_at",
        ]
        return [dict(zip(keys, row)) for row in rows]

    def get_subgoal_id_by_task_idx(self, task_id: str, idx: int) -> Optional[int]:
        """按 task_id + idx 查找子目标 id（跳过操作需要）。"""
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM subgoals WHERE task_id = ? AND idx = ?",
                (task_id, idx),
            ).fetchone()
        return row[0] if row else None

    # ── 子目标级检查点（P1-2）───────────────────────────────────────

    def save_checkpoint(self, task_id: str, state: Dict[str, Any]) -> None:
        """覆盖式写入任务执行态检查点（TaskState.to_dict() 的 JSON）。"""
        with self._lock:
            self._conn.execute(
                "INSERT INTO task_checkpoints (task_id, state_json, updated_at) "
                "VALUES (?, ?, ?) "
                "ON CONFLICT(task_id) DO UPDATE SET "
                "state_json = excluded.state_json, updated_at = excluded.updated_at",
                (task_id, json.dumps(state, ensure_ascii=False), time.time()),
            )
            self._conn.commit()

    def load_checkpoint(self, task_id: str) -> Optional[Dict[str, Any]]:
        """读取任务执行态检查点，无记录或损坏时返回 None。"""
        with self._lock:
            row = self._conn.execute(
                "SELECT state_json FROM task_checkpoints WHERE task_id = ?",
                (task_id,),
            ).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row[0])
        except (json.JSONDecodeError, TypeError):
            return None

    def delete_checkpoint(self, task_id: str) -> bool:
        """删除任务检查点（任务完成后清理）。"""
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM task_checkpoints WHERE task_id = ?", (task_id,)
            )
            self._conn.commit()
            return cur.rowcount > 0

    # ── 事件流 ──────────────────────────────────────────────────────

    def append_event(
        self,
        task_id: str,
        event_type: str,
        payload: Dict[str, Any],
    ) -> int:
        """追加任务事件，返回 seq（单调递增，按 task_id 分组）。

        seq 用于 SSE 增量推送游标。
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT MAX(seq) FROM task_events WHERE task_id = ?", (task_id,)
            ).fetchone()
            seq = (row[0] or 0) + 1
            self._conn.execute(
                "INSERT INTO task_events (task_id, seq, timestamp, event_type, payload) "
                "VALUES (?, ?, ?, ?, ?)",
                (task_id, seq, time.time(), event_type,
                 json.dumps(payload, ensure_ascii=False)),
            )
            self._conn.commit()
            return seq

    def get_events_after(
        self,
        task_id: str,
        last_seq: int,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """获取 last_seq 之后的事件（用于 SSE 历史回放 + 断线重连）。"""
        with self._lock:
            rows = self._conn.execute(
                "SELECT seq, timestamp, event_type, payload "
                "FROM task_events WHERE task_id = ? AND seq > ? "
                "ORDER BY seq LIMIT ?",
                (task_id, last_seq, limit),
            ).fetchall()
        result = []
        for row in rows:
            try:
                payload = json.loads(row[3])
            except (json.JSONDecodeError, TypeError):
                payload = {"raw": row[3]}
            result.append({
                "seq": row[0], "timestamp": row[1],
                "event_type": row[2], "payload": payload,
            })
        return result

    # ── 工具调用追踪 ────────────────────────────────────────────────

    def record_tool_call(
        self,
        task_id: str,
        subgoal_id: Optional[int],
        step: int,
        tool_name: str,
        args: Dict[str, Any],
        result: str,
        duration_ms: int,
        world: Optional[str] = None,
    ) -> None:
        """记录工具调用完整追踪（result 截断到 4KB）。"""
        result_str = str(result)
        result_full_size = len(result_str.encode("utf-8"))
        truncated = result_str[:_RESULT_TRUNCATE_SIZE]
        with self._lock:
            self._conn.execute(
                "INSERT INTO tool_traces "
                "(task_id, subgoal_id, step, tool_name, args, result, "
                "result_full_size, duration_ms, world, timestamp) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (task_id, subgoal_id, step, tool_name,
                 json.dumps(args, ensure_ascii=False), truncated,
                 result_full_size, duration_ms, world, time.time()),
            )
            self._conn.commit()

    def get_tool_traces(self, task_id: str) -> List[Dict[str, Any]]:
        """获取任务的所有工具调用追踪。"""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, task_id, subgoal_id, step, tool_name, args, result, "
                "result_full_size, duration_ms, world, timestamp "
                "FROM tool_traces WHERE task_id = ? ORDER BY id",
                (task_id,),
            ).fetchall()
        keys = [
            "id", "task_id", "subgoal_id", "step", "tool_name", "args",
            "result", "result_full_size", "duration_ms", "world", "timestamp",
        ]
        result = []
        for row in rows:
            item = dict(zip(keys, row))
            try:
                item["args"] = json.loads(item["args"]) if item["args"] else {}
            except (json.JSONDecodeError, TypeError):
                pass
            result.append(item)
        return result

    # ── LLM 调用追踪 ───────────────────────────────────────────────

    def record_llm_call(
        self,
        task_id: str,
        subgoal_id: Optional[int],
        step: int,
        phase: str,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        duration_ms: int = 0,
        has_tool_calls: bool = False,
        response_summary: str = "",
    ) -> None:
        """记录 LLM 调用追踪。"""
        with self._lock:
            self._conn.execute(
                "INSERT INTO llm_traces "
                "(task_id, subgoal_id, step, phase, prompt_tokens, completion_tokens, "
                "duration_ms, has_tool_calls, response_summary, timestamp) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (task_id, subgoal_id, step, phase, prompt_tokens,
                 completion_tokens, duration_ms, 1 if has_tool_calls else 0,
                 response_summary[:_LLM_SUMMARY_TRUNCATE], time.time()),
            )
            self._conn.commit()

    def get_llm_traces(self, task_id: str) -> List[Dict[str, Any]]:
        """获取任务的所有 LLM 调用追踪。"""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, task_id, subgoal_id, step, phase, prompt_tokens, "
                "completion_tokens, duration_ms, has_tool_calls, response_summary, timestamp "
                "FROM llm_traces WHERE task_id = ? ORDER BY id",
                (task_id,),
            ).fetchall()
        keys = [
            "id", "task_id", "subgoal_id", "step", "phase", "prompt_tokens",
            "completion_tokens", "duration_ms", "has_tool_calls",
            "response_summary", "timestamp",
        ]
        return [dict(zip(keys, row)) for row in rows]

    # ── 玩家记忆 ────────────────────────────────────────────────────

    def upsert_player_memory(
        self,
        name: str,
        facts: Dict[str, Any],
        importance: int = 0,
    ) -> None:
        """UPSERT 玩家记忆。

        已存在 → 合并 facts（importance 取 max），不存在 → 新建。
        特殊字段 last_join/last_seen 等动态字段存入 extra JSON。
        """
        now = int(time.time())
        with self._lock:
            row = self._conn.execute(
                "SELECT first_seen, last_seen, join_count, notes, importance, extra "
                "FROM memory_players WHERE name = ?",
                (name,),
            ).fetchone()
            if row is None:
                # 新玩家
                first_seen = facts.get("first_seen", now)
                last_seen = facts.get("last_seen", facts.get("last_join", now))
                join_count = facts.get("join_count", 0)
                notes = facts.get("notes", "")
                extra = {k: v for k, v in facts.items()
                         if k not in ("first_seen", "last_seen", "last_join",
                                       "join_count", "notes")}
                self._conn.execute(
                    "INSERT INTO memory_players "
                    "(name, first_seen, last_seen, join_count, notes, importance, extra) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (name, first_seen, last_seen, join_count, notes,
                     importance, json.dumps(extra, ensure_ascii=False)),
                )
            else:
                # 已存在 → 合并
                first_seen, last_seen, join_count, notes, old_imp, extra_str = row
                try:
                    extra = json.loads(extra_str) if extra_str else {}
                except (json.JSONDecodeError, TypeError):
                    extra = {}
                # 合并 facts
                if "last_seen" in facts:
                    last_seen = facts["last_seen"]
                if "last_join" in facts:
                    last_seen = facts["last_join"]
                if "join_count" in facts:
                    join_count = facts["join_count"]
                if "notes" in facts and facts["notes"]:
                    notes = f"{notes}; {facts['notes']}" if notes else facts["notes"]
                # 其他动态字段存入 extra
                for k, v in facts.items():
                    if k not in ("first_seen", "last_seen", "last_join",
                                 "join_count", "notes"):
                        extra[k] = v
                new_imp = max(old_imp, importance)
                self._conn.execute(
                    "UPDATE memory_players SET last_seen = ?, join_count = ?, "
                    "notes = ?, importance = ?, extra = ? WHERE name = ?",
                    (last_seen, join_count, notes, new_imp,
                     json.dumps(extra, ensure_ascii=False), name),
                )
            self._conn.commit()

    def get_player_memory(self, name: str) -> Optional[Dict[str, Any]]:
        """获取玩家记忆。"""
        with self._lock:
            row = self._conn.execute(
                "SELECT name, first_seen, last_seen, join_count, notes, importance, extra "
                "FROM memory_players WHERE name = ?",
                (name,),
            ).fetchone()
        if row is None:
            return None
        try:
            extra = json.loads(row[6]) if row[6] else {}
        except (json.JSONDecodeError, TypeError):
            extra = {}
        result = {
            "name": row[0], "first_seen": row[1], "last_seen": row[2],
            "join_count": row[3], "notes": row[4], "importance": row[5],
        }
        result.update(extra)
        return result

    def list_player_memories(self) -> Dict[str, Dict[str, Any]]:
        """列出所有玩家记忆。"""
        with self._lock:
            rows = self._conn.execute(
                "SELECT name, first_seen, last_seen, join_count, notes, importance, extra "
                "FROM memory_players ORDER BY importance DESC, last_seen DESC"
            ).fetchall()
        result = {}
        for row in rows:
            try:
                extra = json.loads(row[6]) if row[6] else {}
            except (json.JSONDecodeError, TypeError):
                extra = {}
            item = {
                "first_seen": row[1], "last_seen": row[2], "join_count": row[3],
                "notes": row[4], "importance": row[5],
            }
            item.update(extra)
            result[row[0]] = item
        return result

    def delete_player_memory(self, name: str) -> bool:
        """删除玩家记忆。"""
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM memory_players WHERE name = ?", (name,)
            )
            self._conn.commit()
            return cur.rowcount > 0

    # ── 地点记忆 ────────────────────────────────────────────────────

    def upsert_location_memory(
        self,
        name: str,
        x: float,
        y: float,
        z: float,
        world: str,
        description: str = "",
        importance: int = 0,
    ) -> None:
        """UPSERT 地点记忆。"""
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                "INSERT INTO memory_locations "
                "(name, x, y, z, world, description, importance, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET "
                "x = excluded.x, y = excluded.y, z = excluded.z, "
                "world = excluded.world, description = excluded.description, "
                "importance = MAX(memory_locations.importance, excluded.importance)",
                (name, x, y, z, world, description, importance, now),
            )
            self._conn.commit()

    def get_location_memory(self, name: str) -> Optional[Dict[str, Any]]:
        """获取地点记忆。"""
        with self._lock:
            row = self._conn.execute(
                "SELECT name, x, y, z, world, description, importance, created_at "
                "FROM memory_locations WHERE name = ?",
                (name,),
            ).fetchone()
        if row is None:
            return None
        return {
            "name": row[0], "x": row[1], "y": row[2], "z": row[3],
            "world": row[4], "description": row[5],
            "importance": row[6], "created_at": row[7],
        }

    def list_location_memories(
        self, world: Optional[str] = None
    ) -> Dict[str, Dict[str, Any]]:
        """列出地点记忆，可按世界过滤。"""
        with self._lock:
            if world:
                rows = self._conn.execute(
                    "SELECT name, x, y, z, world, description, importance, created_at "
                    "FROM memory_locations WHERE world = ? "
                    "ORDER BY importance DESC, created_at DESC",
                    (world,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT name, x, y, z, world, description, importance, created_at "
                    "FROM memory_locations ORDER BY importance DESC, created_at DESC"
                ).fetchall()
        result = {}
        for row in rows:
            result[row[0]] = {
                "x": row[1], "y": row[2], "z": row[3], "world": row[4],
                "description": row[5], "importance": row[6], "created_at": row[7],
            }
        return result

    def delete_location_memory(self, name: str) -> bool:
        """删除地点记忆。"""
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM memory_locations WHERE name = ?", (name,)
            )
            self._conn.commit()
            return cur.rowcount > 0

    # ── 事件记忆 ────────────────────────────────────────────────────

    def append_event_memory(
        self,
        event_type: str,
        description: str,
        timestamp: Optional[int] = None,
        world: Optional[str] = None,
    ) -> None:
        """追加事件记忆（保留最近 200 条）。"""
        ts = timestamp or int(time.time())
        with self._lock:
            self._conn.execute(
                "INSERT INTO memory_events (event_type, description, timestamp, world) "
                "VALUES (?, ?, ?, ?)",
                (event_type, description, ts, world),
            )
            # 保留最近 200 条
            self._conn.execute(
                "DELETE FROM memory_events WHERE id NOT IN "
                "(SELECT id FROM memory_events ORDER BY id DESC LIMIT 200)"
            )
            self._conn.commit()

    def list_event_memories(
        self,
        n: int = 20,
        world: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """获取最近 n 条事件记忆，可按世界过滤。"""
        with self._lock:
            if world:
                rows = self._conn.execute(
                    "SELECT id, event_type, description, timestamp, world "
                    "FROM memory_events WHERE world = ? OR world IS NULL "
                    "ORDER BY id DESC LIMIT ?",
                    (world, n),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT id, event_type, description, timestamp, world "
                    "FROM memory_events ORDER BY id DESC LIMIT ?",
                    (n,),
                ).fetchall()
        return [
            {
                "id": row[0], "type": row[1], "description": row[2],
                "timestamp": row[3], "world": row[4],
            }
            for row in reversed(rows)  # 反转为时间正序
        ]

    def clear_event_memories(self) -> int:
        """清空事件记忆，返回删除条数。"""
        with self._lock:
            cur = self._conn.execute("DELETE FROM memory_events")
            self._conn.commit()
            return cur.rowcount

    # ── 事实记忆 ────────────────────────────────────────────────────

    def upsert_fact_memory(self, fact: str, importance: int = 0) -> None:
        """UPSERT 事实记忆（保留最近 100 条）。"""
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                "INSERT INTO memory_facts (fact, importance, created_at) "
                "VALUES (?, ?, ?) "
                "ON CONFLICT(fact) DO UPDATE SET "
                "importance = MAX(memory_facts.importance, excluded.importance)",
                (fact, importance, now),
            )
            # 保留最近 100 条
            self._conn.execute(
                "DELETE FROM memory_facts WHERE id NOT IN "
                "(SELECT id FROM memory_facts ORDER BY id DESC LIMIT 100)"
            )
            self._conn.commit()

    def list_fact_memories(self) -> List[Dict[str, Any]]:
        """列出所有事实记忆（按 importance 降序）。"""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, fact, importance, created_at "
                "FROM memory_facts ORDER BY importance DESC, created_at DESC"
            ).fetchall()
        return [
            {"id": row[0], "fact": row[1], "importance": row[2], "created_at": row[3]}
            for row in rows
        ]

    def delete_fact_memory(self, fact_id: int) -> bool:
        """按 id 删除事实记忆。"""
        with self._lock:
            cur = self._conn.execute("DELETE FROM memory_facts WHERE id = ?", (fact_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # ── 快捷指令模板 ────────────────────────────────────────────────

    def list_templates(
        self, category: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """列出快捷指令模板。"""
        with self._lock:
            if category:
                rows = self._conn.execute(
                    "SELECT id, name, category, goal_text, tool_name, tool_args, is_builtin, created_at, updated_at "
                    "FROM command_templates WHERE category = ? ORDER BY is_builtin DESC, name",
                    (category,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT id, name, category, goal_text, tool_name, tool_args, is_builtin, created_at, updated_at "
                    "FROM command_templates ORDER BY is_builtin DESC, name"
                ).fetchall()
        keys = ["id", "name", "category", "goal_text", "tool_name", "tool_args", "is_builtin", "created_at", "updated_at"]
        return [dict(zip(keys, row)) for row in rows]

    def get_template(self, template_id: int) -> Optional[Dict[str, Any]]:
        """获取模板详情。"""
        with self._lock:
            row = self._conn.execute(
                "SELECT id, name, category, goal_text, tool_name, tool_args, is_builtin, created_at, updated_at "
                "FROM command_templates WHERE id = ?",
                (template_id,),
            ).fetchone()
        if row is None:
            return None
        keys = ["id", "name", "category", "goal_text", "tool_name", "tool_args", "is_builtin", "created_at", "updated_at"]
        return dict(zip(keys, row))

    def create_template(
        self,
        name: str,
        category: str,
        goal_text: Optional[str] = None,
        tool_name: Optional[str] = None,
        tool_args: Optional[str] = None,
        is_builtin: bool = False,
    ) -> int:
        """创建自定义模板，返回 id。"""
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO command_templates "
                "(name, category, goal_text, tool_name, tool_args, is_builtin, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (name, category, goal_text, tool_name, tool_args or "{}", 1 if is_builtin else 0, now, now),
            )
            self._conn.commit()
            return cur.lastrowid

    def update_template(
        self,
        template_id: int,
        name: Optional[str] = None,
        category: Optional[str] = None,
        goal_text: Optional[str] = None,
        tool_name: Optional[str] = None,
        tool_args: Optional[str] = None,
    ) -> bool:
        """更新模板。"""
        sets = []
        params: List[Any] = []
        if name is not None:
            sets.append("name = ?")
            params.append(name)
        if category is not None:
            sets.append("category = ?")
            params.append(category)
        if goal_text is not None:
            sets.append("goal_text = ?")
            params.append(goal_text)
        if tool_name is not None:
            sets.append("tool_name = ?")
            params.append(tool_name)
        if tool_args is not None:
            sets.append("tool_args = ?")
            params.append(tool_args)
        if not sets:
            return False
        sets.append("updated_at = ?")
        params.append(time.time())
        params.append(template_id)
        with self._lock:
            cur = self._conn.execute(
                f"UPDATE command_templates SET {', '.join(sets)} WHERE id = ?", params
            )
            self._conn.commit()
            return cur.rowcount > 0

    def delete_template(self, template_id: int) -> bool:
        """删除模板（内置模板不可删）。"""
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM command_templates WHERE id = ? AND is_builtin = 0",
                (template_id,),
            )
            self._conn.commit()
            return cur.rowcount > 0

    # ── JSON 迁移 ──────────────────────────────────────────────────

    def migrate_from_json(self, json_path: str) -> int:
        """从 agent_memory.json 迁移数据到 SQLite（幂等）。

        Returns: 迁移的记录数
        """
        import os
        if not os.path.exists(json_path):
            return 0
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, IOError):
            return 0
        if not isinstance(data, dict):
            return 0
        count = 0
        # 迁移玩家
        for name, info in data.get("players", {}).items():
            if isinstance(info, dict):
                self.upsert_player_memory(name, info)
                count += 1
        # 迁移地点
        for name, loc in data.get("locations", {}).items():
            if isinstance(loc, dict) and "x" in loc and "world" in loc:
                self.upsert_location_memory(
                    name, float(loc["x"]), float(loc["y"]), float(loc["z"]),
                    loc["world"], loc.get("desc", loc.get("description", "")),
                )
                count += 1
        # 迁移事件
        for ev in data.get("events", []):
            if isinstance(ev, dict) and "type" in ev:
                self.append_event_memory(
                    ev["type"], ev.get("description", ""),
                    ev.get("timestamp"), ev.get("world"),
                )
                count += 1
        # 迁移事实
        for fact in data.get("facts", []):
            if isinstance(fact, str):
                self.upsert_fact_memory(fact)
                count += 1
        return count

    # ── 维护 ────────────────────────────────────────────────────────

    def cleanup_old_tasks(self, keep_count: int = 100) -> int:
        """清理旧任务，保留最近 keep_count 个（级联删除子表）。"""
        with self._lock:
            # 查保留的 task_id 边界
            row = self._conn.execute(
                "SELECT task_id FROM tasks ORDER BY started_at DESC LIMIT 1 OFFSET ?",
                (keep_count,),
            ).fetchone()
            if row is None:
                return 0  # 任务数未超 keep_count
            boundary_task_id = row[0]
            # 删除早于边界的任务（级联删除子表）
            cur = self._conn.execute(
                "DELETE FROM tasks WHERE started_at < "
                "(SELECT started_at FROM tasks WHERE task_id = ?)",
                (boundary_task_id,),
            )
            self._conn.commit()
            return cur.rowcount

    def delete_task(self, task_id: str) -> bool:
        """删除单个任务（含 FTS 索引与所有子表，级联由外键保证）。

        用于测试清理与手动删除任务，调用方无需直接操作 _conn。
        """
        with self._lock:
            # 先同步 FTS（external content 模式需手动维护）
            sync_fts_delete(self._conn, task_id)
            # 删除主表（外键 ON DELETE CASCADE 自动级联 subgoals/task_events/tool_traces/llm_traces）
            cur = self._conn.execute(
                "DELETE FROM tasks WHERE task_id = ?", (task_id,)
            )
            self._conn.commit()
            return cur.rowcount > 0

    def rebuild_fts(self) -> None:
        """全量重建 tasks_fts 索引（修复索引不一致，调试用）。"""
        with self._lock:
            rebuild_tasks_fts(self._conn)
            self._conn.commit()
