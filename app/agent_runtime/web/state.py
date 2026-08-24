"""Web 层全局态。M1-5 拆分的配套集中地（纯搬迁，不改语义）。

迁入：_agent、_executor、_task_controls(+lock)、_sessions(+lock)、
      _DASHBOARD_CHANNEL、_shutdown_signal、_loop、_prev_sig_handlers、
      get_agent()、get_executor()、get_repo()
各 router 一律 `from ..state import get_agent, _task_controls, ...` 访问。
下划线名跨模块 import 属于可接受的既成事实（改名会扩大 diff），
M3 宿主壳阶段再统一收敛为公开 API——此处登记为已知债务，不改。

另含三个被多个 router 共用的符号（偏离登记 §15：避免 router 间横向 import）：
- _format_sse：SSE 帧格式化（status/tasks 两个流端点共用）
- _emit_task_close：任务结束时 EventBus 广播 close（sessions/tasks 共用）
- GoalRequest：任务请求模型（sessions /tasks 共用）
"""
import asyncio
import json
import threading
import time
from typing import Any, Dict, Optional

from pydantic import BaseModel

from ..agent import Agent
from ..config import AgentConfig
from ..runtime import get_event_bus
from ..storage import get_repository

# ── 全局状态 ────────────────────────────────────────────────────

# 应用版本（唯一同源常量）：server.py 的 FastAPI(version=...) 与
# /api/system/info 的 app_version 均引用此处，禁止硬编码第二份。
APP_VERSION = "3.0.0"

# 已加载模块名清单：M2-2 模块装配后填充，供 /api/system/info.modules 读取。
# M1 阶段为空数组占位；bootstrap 直启路径（无模块参加）保持空。
LOADED_MODULES: list = []

# 装配后的 ServiceRegistry（M2-2）：server.py startup 填充；
# 未装配时 get_registry() 惰性 bootstrap 兜底（直启且无 startup 的场景）。
_registry = None

_agent: Optional[Agent] = None
_executor = None

# TaskControl 注册表：task_id → TaskControl（仅含运行中任务）
# 干预 API 通过此表路由到对应 TaskControl 实例
_task_controls: Dict[str, Any] = {}
_task_controls_lock = threading.Lock()

# Session 注册表（Phase 3）：session_id → Session
# Session 生命周期由 API 控制（create/delete），不绑定 Agent 实例
_sessions: Dict[str, Any] = {}
_sessions_lock = threading.Lock()

# 全局仪表盘通道 ID（EventBus 订阅 key）
_DASHBOARD_CHANNEL = "GLOBAL:DASHBOARD"

# 关闭信号：startup 时创建，signal handler 中 set()。
# 必须在 uvicorn 开始等待连接关闭之前 set，否则 SSE 长连接无法退出。
_shutdown_signal: Optional[asyncio.Event] = None
_loop: Optional[asyncio.AbstractEventLoop] = None
_prev_sig_handlers: Dict[int, Any] = {}


# ── 依赖获取 ────────────────────────────────────────────────────


def get_registry():
    """获取装配后的 ServiceRegistry；未装配时惰性 bootstrap 兜底（幂等）。"""
    global _registry
    if _registry is None:
        from mcax.services import ServiceRegistry
        from mcax.bootstrap import register_defaults

        _registry = ServiceRegistry()
        register_defaults(_registry)
    return _registry


def get_agent() -> Agent:
    """获取或创建全局 Agent 实例。

    M2-2：Agent 复用装配好的 agent:runtime 服务（registry 传入 Agent），
    直启/未装配场景由 get_registry() 惰性 bootstrap 兜底。
    """
    global _agent
    if _agent is None:
        config = AgentConfig()
        _agent = Agent(config, registry=get_registry())
        _agent.start()
    return _agent


def get_executor():
    """获取或创建线程池（任务执行隔离于 FastAPI 事件循环）。"""
    global _executor
    if _executor is None:
        from concurrent.futures import ThreadPoolExecutor
        _executor = ThreadPoolExecutor(max_workers=3)
    return _executor


def get_repo():
    """获取 TaskRepository 单例（tasks.db）。"""
    return get_repository()


# ── 共享请求模型 ────────────────────────────────────────────────


class GoalRequest(BaseModel):
    goal: str
    max_iterations: int = 50


# ── 共享 SSE / 事件工具 ─────────────────────────────────────────


def _format_sse(event: dict) -> str:
    """格式化事件为 SSE 文本帧。"""
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def _emit_task_close(task_id: str) -> None:
    """任务结束时通过 EventBus 推送 close 事件，触发 SSE 端点退出。

    从 DB 读取最终状态（Agent.run 的 finally 已写入），写入 task_events 表
    并广播到所有 SSE 订阅者。
    """
    bus = get_event_bus()
    final_status = "completed"

    try:
        task = get_repo().get_task(task_id)
        if task:
            final_status = task["status"]
    except Exception:
        pass

    # 持久化 close 事件（供后续重连的历史回放使用）
    try:
        seq = get_repo().append_event(
            task_id, "close", {"status": final_status}
        )
    except Exception:
        seq = 0

    bus.publish(task_id, {
        "seq": seq,
        "type": "close",
        "timestamp": time.time(),
        "status": final_status,
        "message": f"任务已结束: {final_status}",
    })