"""实例域进程与控制台路由（M4-12.1）。

端点（前缀 /api/instance 由 app.py 统一注入）：
- GET  /process/state         Paper 进程登记态（壳引擎登记项 / 前端状态栏读取）
- POST /process/start         拉起 Paper（幂等；PAPER 已运行 → already_running）
- POST /process/stop          end-save 优雅停服（save-all + stop，超时强杀兜底，幂等）
- POST /console/command       stdin 命令下发（控制台闭环输入侧，body {"command": ...}）
- GET  /console/stream        SSE 输出行流：hello + 环形缓冲回放 + 实时帧 + 心跳

设计约束（铁律 2 / 12.7）：实例域不接触任何 Agent 概念；统一
{success, data, error} 响应契约；SSE 经壳引擎反代时以
X-Accel-Buffering: no 确保不缓冲（任务书 12.0 验收 3「实时回显」）。
"""
import asyncio
import json
import time
from typing import Any, Dict

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ..process.manager import manager

router = APIRouter()

_STREAM_HANDSHAKE_TIMEOUT = 30.0


class _CommandBody(BaseModel):
    command: str


@router.get("/process/state")
async def process_state() -> Dict[str, Any]:
    """Paper 进程登记态（running / pid / crashed / uptime / jar 就绪度）。"""
    return {"success": True, "data": manager.state()}


@router.post("/process/start")
async def process_start() -> Dict[str, Any]:
    """拉起 Paper（幂等）。失败返回明确 code（JAR_MISSING / JAVA_MISSING 等）。"""
    result = await asyncio.to_thread(manager.start)
    if result.get("ok"):
        return {"success": True, "data": result}
    return {
        "success": False,
        "error": result.get("error", "start failed"),
        "code": result.get("code") or "START_FAILED",
    }


@router.post("/process/stop")
async def process_stop() -> Dict[str, Any]:
    """end-save 优雅停服（save-all + stop；超时强杀兜底）。"""
    result = await asyncio.to_thread(manager.stop)
    return {"success": True, "data": result}


@router.post("/console/command")
async def console_command(body: _CommandBody) -> Dict[str, Any]:
    """stdin 命令下发（控制台闭环输入侧）。"""
    result = await asyncio.to_thread(manager.send_command, body.command)
    if result.get("ok"):
        return {"success": True, "data": {"sent": result.get("command")}}
    return {
        "success": False,
        "error": result.get("error", "send failed"),
        "code": result.get("code") or "SEND_FAILED",
    }


@router.get("/console/stream")
async def console_stream():
    """控制台输出行流 SSE：hello + 环形缓冲历史回放 + 实时帧 + 30s 心跳。

    首帧 hello 携带当前缓冲行数（可回看上限），随后按 seq 顺序回放全部缓冲，
    之后实时推送 stdout 行（一次一帧，含 seq 便于前端去重）。
    """
    async def event_generator():
        q: asyncio.Queue = asyncio.Queue()
        manager.set_loop(asyncio.get_running_loop())
        manager.subscribe(q)
        try:
            yield _frame({
                "seq": 0,
                "type": "hello",
                "timestamp": time.time(),
                "message": "Console SSE connected",
                "payload": {
                    "buffer_lines": manager.state().get("buffer_lines", 0),
                },
            })
            for evt in manager.buffer_events():
                yield _frame(evt)
            while True:
                try:
                    evt = await asyncio.wait_for(q.get(), timeout=_STREAM_HANDSHAKE_TIMEOUT)
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
                    continue
                yield _frame(evt)
        except asyncio.CancelledError:
            pass
        finally:
            manager.unsubscribe(q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # 反代不缓冲（SSE 实时回显）
        },
    )


def _frame(evt: Dict[str, Any]) -> str:
    return f"data: {json.dumps(evt, ensure_ascii=False)}\n\n"