"""会话 API（M1-5 从 server.py 机械搬迁：default-session / sessions CRUD / messages）。"""
import uuid

from fastapi import APIRouter
from pydantic import BaseModel

from ...runtime import TaskControl
from ...session import Session
from ..responses import fail, ok
from ..state import (
    GoalRequest,
    _emit_task_close,
    _sessions,
    _sessions_lock,
    _task_controls,
    _task_controls_lock,
    get_agent,
    get_executor,
    get_repo,
)

router = APIRouter()


class CreateSessionRequest(BaseModel):
    user_id: str = "default"


@router.get("/api/agent/default-session")
async def api_get_default_session():
    """获取或创建默认会话 ID。

    默认会话是 Agent 维护的隐式 Session，前端无需手动创建 Session
    即可执行任务。多次调用返回同一个 session_id。

    首次调用时同步持久化 Session 到 DB，避免后续 create_task 时 FK 约束失败。
    """
    agent = get_agent()
    session_id = agent._session.session_id
    # 确保默认 Session 在注册表中
    with _sessions_lock:
        if session_id not in _sessions:
            _sessions[session_id] = agent._session
            # 持久化到 DB（首次时可能不存在，导致 create_task FK 失败）
            try:
                get_repo().create_session(session_id, user_id="default")
            except Exception as e:
                print(f"[Web] default-session 持久化失败: {e}")
    return ok({"session_id": session_id})


# ── Session API（任务级隔离的会话外壳）──────────────────────


@router.post("/api/agent/sessions")
async def api_create_session(req: CreateSessionRequest = CreateSessionRequest()):
    """创建新会话（连接/UI 入口）。

    Session 是会话外壳：不持有跨任务的短期记忆；每次 /messages 调用
    新建任务级上下文，不跨 Turn 共享。返回 session_id 供后续 /messages 调用。
    """
    agent = get_agent()
    session = Session(agent._runtime, user_id=req.user_id)
    with _sessions_lock:
        _sessions[session.session_id] = session

    # 持久化
    try:
        get_repo().create_session(session.session_id, req.user_id)
    except Exception:
        pass  # DB 不可用时降级为内存模式

    print(f"[Web] Session 创建: {session.session_id} user={req.user_id}")
    return ok({"session_id": session.session_id, "status": "idle"})


@router.get("/api/agent/sessions/{session_id}")
async def api_get_session(session_id: str):
    """获取会话状态 + Turn 列表。"""
    with _sessions_lock:
        session = _sessions.get(session_id)
    if session is None:
        # 尝试从 DB 恢复（重启后内存丢失）
        record = get_repo().get_session(session_id)
        if record is None:
            return fail(404, f"会话 {session_id} 不存在")
        return ok({
            "session_id": record["session_id"],
            "user_id": record["user_id"],
            "status": record["status"],
            "turns": get_repo().get_session_tasks(session_id),
            "created_at": record["created_at"],
            "updated_at": record["updated_at"],
        })

    return ok({
        "session_id": session.session_id,
        "user_id": session.user_id,
        "status": session.status,
        "turns": [
            {"turn_id": t.turn_id, "goal": t.goal, "status": t.status,
             "result": t.result, "started_at": t.started_at, "finished_at": t.finished_at}
            for t in session.turns
        ],
        "created_at": session.created_at,
        "updated_at": session.updated_at,
    })


@router.post("/api/agent/sessions/{session_id}/messages")
async def api_session_send_message(session_id: str, req: GoalRequest):
    """在会话中执行一个独立任务（创建新 Turn 并执行）。

    任务级隔离语义：
    - 每次调用新建任务级 ShortTermMemory，不追加在此前的对话之后
    - 任务结束上下文即丢弃，下一次调用不受之前任务影响
    - 返回 turn_id（复用 task_id 字段名，兼容前端）
    """
    with _sessions_lock:
        session = _sessions.get(session_id)
    if session is None:
        return fail(404, f"会话 {session_id} 不存在或已过期（重启后需重新创建）")

    if session.status == "ended":
        return fail(400, "会话已结束")
    if session.status == "running":
        return fail(429, "会话正在执行中，请等待完成后再发送消息")

    turn_id = str(uuid.uuid4())[:8]
    print(f"[Web] Session {session_id} turn={turn_id} goal={req.goal[:50]}...")

    # 创建 TaskControl 并注册
    task_control = TaskControl(turn_id)
    task_control.set_goal(req.goal)
    with _task_controls_lock:
        _task_controls[turn_id] = task_control

    # 持久化 Turn 记录
    try:
        get_repo().create_task(
            turn_id, req.goal,
            max_iterations=req.max_iterations,
            session_id=session_id,
        )
    except Exception as e:
        print(f"[Web] Turn {turn_id} 持久化失败: {e}")

    def _run():
        try:
            session.send_message(
                req.goal,
                task_id=turn_id,
                task_control=task_control,
                max_steps=req.max_iterations,
            )
        except Exception as e:
            print(f"[Web] Turn {turn_id} 执行异常: {e}")
            try:
                get_repo().update_task_status(turn_id, "failed", error=str(e)[:2000])
            except Exception:
                pass
        finally:
            with _task_controls_lock:
                _task_controls.pop(turn_id, None)
            # 兜底：任务线程以任何方式退出时，确保 DB 落到终态，
            # 避免 send_message 异常/提前返回时任务永久停留在 running（孤儿任务源头）。
            try:
                t = get_repo().get_task(turn_id)
                if t and t["status"] == "running":
                    if task_control.is_cancelled():
                        get_repo().update_task_status(
                            turn_id, "cancelled",
                            result="任务已取消，提前退出",
                        )
                    else:
                        get_repo().update_task_status(
                            turn_id, "failed",
                            result="任务线程异常退出，状态兜底写入",
                            error="task thread exited without terminal status",
                        )
            except Exception:
                pass  # 兜底写入失败不阻塞关闭流程
            _emit_task_close(turn_id)
            try:
                get_repo().update_session_status(session_id, session.status)
            except Exception:
                pass

    get_executor().submit(_run)
    return ok({"turn_id": turn_id, "session_id": session_id, "status": "running"})


@router.delete("/api/agent/sessions/{session_id}")
async def api_end_session(session_id: str):
    """结束会话（不可逆）。"""
    with _sessions_lock:
        session = _sessions.get(session_id)
    if session is None:
        return fail(404, f"会话 {session_id} 不存在")

    if session.status == "running":
        return fail(400, "会话正在执行中，请等待完成后再结束")

    session.end()
    try:
        get_repo().update_session_status(session_id, "ended")
    except Exception:
        pass
    return ok({"session_id": session_id, "status": "ended"})


@router.get("/api/agent/sessions")
async def api_list_sessions():
    """列出所有活跃会话。"""
    with _sessions_lock:
        result = [
            {"session_id": s.session_id, "user_id": s.user_id,
             "status": s.status, "turn_count": len(s.turns)}
            for s in _sessions.values()
        ]
    return ok({"sessions": result})