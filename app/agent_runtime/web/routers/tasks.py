"""任务 API（M1-5 从 server.py 机械搬迁：查询 / SSE 流 / 干预 / 规划 / 追踪 / 删除）。"""
import asyncio
import time
from typing import Optional

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ...runtime import get_event_bus
from ..responses import fail, ok
from ..state import (
    _emit_task_close,
    _format_sse,
    _shutdown_signal,
    _task_controls,
    _task_controls_lock,
    get_repo,
)

router = APIRouter()


class InterveneRequest(BaseModel):
    instruction: str


class SkipRequest(BaseModel):
    subgoal_idx: int


# ── 任务查询 API（从 DB 读取）──────────────────────────────────


@router.get("/api/agent/result/{task_id}")
async def api_result(task_id: str):
    """获取任务结果。"""
    try:
        task = get_repo().get_task(task_id)
    except Exception as e:
        return fail(f"数据库查询失败: {e}", "DB_ERROR")
    if task is None:
        return fail("任务不存在", "NOT_FOUND")
    return ok(task)


@router.get("/api/agent/tasks")
async def api_tasks(limit: int = 50, offset: int = 0, status: Optional[str] = None):
    """列出历史任务（按开始时间倒序）。"""
    try:
        tasks = get_repo().list_tasks(
            limit=limit, offset=offset, status_filter=status
        )
        return ok(tasks)
    except Exception as e:
        return fail(f"数据库查询失败: {e}", "DB_ERROR")


# ── SSE 实时日志流 ──────────────────────────────────────────────


@router.get("/api/agent/task/{task_id}/stream")
async def task_stream(task_id: str, last_seq: int = 0):
    """SSE 实时日志流。

    流程：
    1. 从 DB 回放 last_seq 之后的历史事件（支持断线重连）
    2. 历史中若已含 close 事件，回放后直接退出
    3. 检查任务是否已结束（订阅前就完成的任务），合成 close 事件
    4. 订阅 EventBus 实时事件，循环 yield
    5. 30s 无事件发送心跳保活

    事件格式：
        data: {"seq": N, "type": "log|subgoal_start|...", "timestamp": T,
               "message": "...", "payload": {...}}\n\n
    """
    repo = get_repo()
    bus = get_event_bus()

    async def event_generator():
        # 1. 历史回放（断线重连时从 last_seq 继续）
        try:
            historical = repo.get_events_after(task_id, last_seq, limit=1000)
        except Exception as e:
            yield _format_sse({
                "seq": 0,
                "type": "log",
                "timestamp": time.time(),
                "message": f"历史事件回放失败: {e}",
            })
            historical = []

        max_seq = last_seq
        has_close = False
        for ev in historical:
            payload = ev["payload"] if isinstance(ev["payload"], dict) else {}
            event = {
                "seq": ev["seq"],
                "type": ev["event_type"],
                "timestamp": ev["timestamp"],
                "message": payload.get("message", ""),
                "payload": payload,
            }
            # payload 中可能携带 status 字段（close 事件）
            if "status" in payload:
                event["status"] = payload["status"]
            if ev["event_type"] == "close":
                has_close = True
                yield _format_sse(event)
                return
            yield _format_sse(event)
            max_seq = max(max_seq, ev["seq"])

        # 2. 检查任务是否已结束（订阅前就完成的情况）
        task = repo.get_task(task_id)
        if task and task["status"] in ("completed", "failed", "cancelled"):
            if not has_close:
                yield _format_sse({
                    "seq": max_seq + 1,
                    "type": "close",
                    "timestamp": time.time(),
                    "status": task["status"],
                    "message": f"任务已结束: {task['status']}",
                })
            return

        if task is None:
            # 任务不存在，推送错误后退出
            yield _format_sse({
                "seq": 0,
                "type": "log",
                "timestamp": time.time(),
                "message": f"任务 {task_id} 不存在",
            })
            yield _format_sse({
                "seq": 1,
                "type": "close",
                "timestamp": time.time(),
                "status": "unknown",
                "message": "任务不存在",
            })
            return

        # 3) 订阅实时事件
        q = bus.subscribe(task_id)
        try:
            while True:
                get_task = asyncio.create_task(q.get())
                shutdown_task = asyncio.create_task(_shutdown_signal.wait())
                done, pending = await asyncio.wait(
                    {get_task, shutdown_task},
                    return_when=asyncio.FIRST_COMPLETED,
                    timeout=30.0,
                )
                for t in pending:
                    t.cancel()
                # 等待被取消的任务完全清理，避免 "Task was destroyed but it is pending" 警告
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
                if shutdown_task in done:
                    return
                if get_task in done:
                    event = get_task.result()
                    if event.get("type") == "close":
                        yield _format_sse(event)
                        return
                    yield _format_sse(event)
                else:
                    # 心跳保活（SSE 注释行，不触发 onmessage）
                    yield ": heartbeat\n\n"
        except asyncio.CancelledError:
            # 兜底：signal handler 未生效时 uvicorn 强制取消，静默退出
            pass
        finally:
            bus.unsubscribe(task_id, q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # 禁用 Nginx 缓冲
        },
    )


# ── 任务人工干预 API ────────────────────────────────────────────


@router.post("/api/agent/task/{task_id}/stop")
async def task_stop(task_id: str):
    """强制终止运行中的任务（协作式中断，在循环边界生效）。"""
    with _task_controls_lock:
        tc = _task_controls.get(task_id)

    # 兜底：内存注册表无此任务（典型为服务重启后 DB 中遗留的 running 孤儿任务），
    # 但 DB 仍标记 running → 直接落 cancelled 终态并广播 close，
    # 避免前端"运行中"任务点终止永远返回 NOT_RUNNING。
    if tc is None:
        try:
            task = get_repo().get_task(task_id)
        except Exception:
            task = None
        if task is None:
            return fail("任务不存在", "NOT_FOUND")
        if task["status"] != "running":
            return fail("任务不在运行中或不存在", "NOT_RUNNING")
        try:
            get_repo().update_task_status(
                task_id, "cancelled",
                result="任务已取消（服务重启后遗留的孤儿任务）",
                error="任务在运行中被服务重启中断",
            )
        except Exception as e:
            print(f"[Web] 孤儿任务取消落库失败: {e}")
            return fail(f"取消落库失败: {e}", "DB_ERROR")
        _emit_task_close(task_id)
        return ok({"task_id": task_id, "status": "cancelled", "orphan": True})

    tc.cancel()

    # 持久化 + 广播 cancel 事件
    try:
        repo = get_repo()
        seq = repo.append_event(task_id, "cancel", {"reason": "user_requested"})
        get_event_bus().publish(task_id, {
            "seq": seq,
            "type": "cancel",
            "timestamp": time.time(),
            "message": "用户已取消任务",
        })
    except Exception as e:
        print(f"[Web] cancel 事件持久化失败: {e}")

    return ok({"task_id": task_id, "status": "cancelling"})


@router.post("/api/agent/task/{task_id}/intervene")
async def task_intervene(task_id: str, req: InterveneRequest):
    """追加自然语言指令，触发 Supervisor 在下一子目标边界重规划。

    指令不会立即生效，会在当前子目标执行完毕后的边界处被消费。
    """
    with _task_controls_lock:
        tc = _task_controls.get(task_id)
    if tc is None:
        return fail("任务不在运行中", "NOT_RUNNING")

    ok_flag = tc.intervene(req.instruction)
    if not ok_flag:
        return fail("干预队列已满，请稍后重试", "QUEUE_FULL")

    try:
        repo = get_repo()
        seq = repo.append_event(
            task_id, "intervene", {"instruction": req.instruction}
        )
        get_event_bus().publish(task_id, {
            "seq": seq,
            "type": "intervene",
            "timestamp": time.time(),
            "message": f"已追加指令: {req.instruction}",
            "payload": {"instruction": req.instruction},
        })
    except Exception as e:
        print(f"[Web] intervene 事件持久化失败: {e}")

    return ok({"task_id": task_id, "instruction": req.instruction})


@router.post("/api/agent/task/{task_id}/skip")
async def task_skip(task_id: str, req: SkipRequest):
    """跳过指定 idx 的子目标（不阻止后续子目标执行）。"""
    with _task_controls_lock:
        tc = _task_controls.get(task_id)
    if tc is None:
        return fail("任务不在运行中", "NOT_RUNNING")

    tc.skip_subgoal(req.subgoal_idx)

    try:
        repo = get_repo()
        seq = repo.append_event(task_id, "skip", {"subgoal_idx": req.subgoal_idx})
        get_event_bus().publish(task_id, {
            "seq": seq,
            "type": "skip",
            "timestamp": time.time(),
            "message": f"已跳过子目标 {req.subgoal_idx + 1}",
            "payload": {"subgoal_idx": req.subgoal_idx},
        })
    except Exception as e:
        print(f"[Web] skip 事件持久化失败: {e}")

    return ok({"task_id": task_id, "skipped_idx": req.subgoal_idx})


# ── 子目标规划树 API ────────────────────────────────────────────


@router.get("/api/agent/task/{task_id}/plan")
async def task_plan(task_id: str):
    """获取任务的子目标规划树。

    优先级：
    1. 运行中任务：从 TaskControl.get_snapshot() 获取实时状态
    2. 已完成任务：从 DB subgoals 表查询

    Returns:
        {status, goal, current_idx, total, subgoals, ...}
        subgoals: [{idx, desc, status, retry, steps_used, max_steps, result?}]
    """
    # 1. 运行中任务：从快照读取
    with _task_controls_lock:
        tc = _task_controls.get(task_id)
    if tc is not None:
        snapshot = tc.get_snapshot()
        if snapshot:
            return ok({
                "status": "running",
                "goal": snapshot.get("goal"),
                "current_idx": snapshot.get("current_idx"),
                "total": snapshot.get("total"),
                "subgoals": snapshot.get("subgoals", []),
                "pending_interventions": tc.pending_interventions(),
                "skipped_indices": tc.get_skipped_indices(),
                "updated_at": snapshot.get("updated_at"),
            })

    # 2. 已完成任务：从 DB 查询
    try:
        task = get_repo().get_task(task_id)
    except Exception as e:
        return fail(f"数据库查询失败: {e}", "DB_ERROR")

    if task is None:
        return fail("任务不存在", "NOT_FOUND")

    try:
        subgoals = get_repo().get_subgoals(task_id)
    except Exception as e:
        return fail(f"子目标查询失败: {e}", "DB_ERROR")

    # 转换 DB subgoals 为前端展示格式（与快照格式对齐）
    formatted = [
        {
            "idx": sg["idx"],
            "desc": sg["description"],
            "status": sg["status"],
            "retry": sg.get("retry_count", 0) or 0,
            "steps_used": sg.get("steps_used", 0) or 0,
            "max_steps": sg.get("max_steps", 0) or 0,
            "result": sg.get("result"),
        }
        for sg in subgoals
    ]

    return ok({
        "status": task["status"],
        "goal": task["goal"],
        "current_idx": None,
        "total": len(formatted),
        "subgoals": formatted,
        "pending_interventions": 0,
        "skipped_indices": [],
    })


# ── 任务完整追踪 API ────────────────────────────────────────────


@router.get("/api/agent/task/{task_id}/trace")
async def task_trace(task_id: str):
    """获取任务完整执行链路（子目标 + 工具调用 + LLM 调用 + 事件流）。

    用于任务追踪视图的完整回放：一次性返回所有历史数据，
    前端加载后对运行中任务再启动 SSE 增量推送（last_seq=events 最大 seq），
    避免历史回放与初始加载重复。

    Returns:
        {task, subgoals, tool_traces, llm_traces, events}
    """
    repo = get_repo()
    try:
        task = repo.get_task(task_id)
    except Exception as e:
        return fail(f"数据库查询失败: {e}", "DB_ERROR")
    if task is None:
        return fail("任务不存在", "NOT_FOUND")

    try:
        subgoals = repo.get_subgoals(task_id)
        tool_traces = repo.get_tool_traces(task_id)
        llm_traces = repo.get_llm_traces(task_id)
        events = repo.get_events_after(task_id, 0, limit=10000)
    except Exception as e:
        return fail(f"追踪数据查询失败: {e}", "DB_ERROR")

    return ok({
        "task": task,
        "subgoals": subgoals,
        "tool_traces": tool_traces,
        "llm_traces": llm_traces,
        "events": events,
    })


@router.delete("/api/agent/task/{task_id}")
async def task_delete(task_id: str):
    """删除任务（含 FTS 索引与所有子表，级联由外键保证）。"""
    # 运行中任务不可删除
    with _task_controls_lock:
        if task_id in _task_controls:
            return fail("任务运行中，请先终止", "TASK_RUNNING")
    try:
        deleted = get_repo().delete_task(task_id)
    except Exception as e:
        return fail(f"删除失败: {e}", "DB_ERROR")
    if not deleted:
        return fail("任务不存在", "NOT_FOUND")
    return ok({"task_id": task_id, "deleted": True})