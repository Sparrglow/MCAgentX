r"""FastAPI web server for the Minecraft AI Agent.

阶段 1.2 改造：
- 移除内联 INDEX_HTML，挂载 web/static/ 静态资源（前端工程化拆分）
- /api/run 创建 TaskControl 并注入 Agent.run()，注册到全局表供干预 API 路由
- /api/result|/api/tasks|/api/panel 的任务部分改读 tasks.db（移除内存 _tasks 字典）
- 新增 SSE 端点 /api/task/{id}/stream（DB 历史回放 + EventBus 实时推送 + 心跳）
- 新增干预 API /api/task/{id}/stop | /intervene | /skip
- 新增 plan API /api/task/{id}/plan（运行中走 TaskControl 快照，已结束走 DB）

阶段 1.3 改造（实时状态 & 健康检测）：
- 新增 /api/events/stream：全局仪表盘 SSE，推送 player_join / player_quit /
  world 变化 / event_connection 等实时事件，前端据此取消硬编码轮询
- 所有 Bridge 调用路径统一捕获 BridgeError，错误码通过 fail(code=...) 暴露，
  前端 api.js 据此区分 "Bridge 断连" vs "业务错误"
- /api/panel 聚合端点嵌入 health 字段（BridgeClient 缓存 + EventClient 状态），
  前端 SSE 事件驱动刷新 panel 即可获得最新连接状态

M1-5 改造（MCAgentX 模块化，纯搬迁零行为变化）：
- 50 个路由按域拆至 web/routers/（status/sessions/tasks/memory/templates/llm/knowledge/system）
- 全局态与依赖获取迁至 web/state.py（TaskControl 锁、sessions 锁等集中地）
- 本文件仅保留：app 定义、CORS、生命周期钩子、
  signal handler、各 router 的 include_router

M3-3 改造（骨架分离，agent_runtime 转 headless 纯 API）：
- 移除 StaticFiles 静态挂载与 / index（静态托管移交壳引擎，见 M3-4）
- 删除 /static 挂载；status 路由器注册移除（服务器职责已迁 instance/ 进程）
- 全部路由前缀统一 /api/agent/*（tasks/templates/sessions/memory/llm/knowledge/system）
- 直启语义变更：python -m uvicorn agent_runtime.web.server:app = headless /api/agent/*
  （kernel 拉起时用同端口 9001）；M2 模块系统 bootstrap 挂接点原样保留

Usage:
    cd PaperServer
    $env:PYTHONPATH = ".\Minecraft-Agent-Platform\minecraft-sdk;.\Minecraft-Agent-Platform\agent_runtime"
    $env:LLM_API_KEY = "your-api-key"
    python -m uvicorn agent_runtime.web.server:app --reload --port 9000
"""

import asyncio
import os
import signal
import sys
from pathlib import Path

# Windows 控制台/管道默认 GBK，LLM 文本可能含 emoji（如 📦 \U0001f4e6），
# 若不重配置，print/日志会在编码时抛 UnicodeEncodeError，导致任务中断
# （表现为 [Session] 任务异常: 'gbk' codec can't encode character ...）。
# 统一重配置为标准流为 UTF-8。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import state as web_state
from .routers import knowledge, llm, memory, sessions, system, tasks, templates, tools_metrics
from .state import APP_VERSION

# ── FastAPI App ──────────────────────────────────────────────────

app = FastAPI(
    title="Minecraft AI Agent",
    description="Browser-based control panel for the Minecraft AI Agent Platform (Supervisor + Executor architecture)",
    version=APP_VERSION,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── 路由装配（M1-5：按域分组挂载；M3-3：全量 /api/agent/* 前缀、status 域已迁 instance/）────

for _router in (sessions, tasks, memory, templates, llm, knowledge, system, tools_metrics):
    app.include_router(_router.router)


# ── 生命周期 ────────────────────────────────────────────────────


def _assemble_registry():
    """M2-2：装配 ServiceRegistry（模块路径优先，registry 空则 bootstrap）。

    返回 (registry, loaded_modules)：
    - 模块路径：discover modules/ 下非禁用模块并按依赖序 start_all；
      loaded = 模块名列表（供 /api/system/info.modules 读取）。
    - bootstrap 路径（无 modules/ 目录或模块全部被禁用）：registry 空时
      register_defaults 注册内置四域实现；loaded = []。
    模块依赖错误（如 tools 被禁/缺失）时 fail fast 直接传播：
    与「tools 缺失即整体失败」语义一致（无工具即无意义）。
    """
    from mcax.bootstrap import register_defaults
    from mcax.contracts import KernelContext
    from mcax.modules import ModuleManager
    from mcax.paths import resolve_paths
    from mcax.services import ServiceRegistry

    from ..config import AgentConfig
    from ..runtime import get_event_bus

    registry = ServiceRegistry()
    modules_dir = Path(__file__).resolve().parent.parent.parent / "modules"
    mgr = ModuleManager()
    names = mgr.discover(modules_dir)
    if names:
        ctx = KernelContext(
            services=registry,
            events=get_event_bus(),
            config=AgentConfig(),
            paths=resolve_paths(),
        )
        mgr.start_all(ctx)
    if not registry.registered_names():
        register_defaults(registry)          # registry 仍空 → 直启 bootstrap
        return registry, []
    return registry, list(names)


@app.on_event("startup")
async def _on_startup():
    """初始化关闭信号，包装 uvicorn 信号处理器提前通知 SSE 退出。

    uvicorn 的关闭流程：收到信号 → 等待连接关闭（timeout_graceful_shutdown）
    → 强制取消任务 → 执行 lifespan shutdown。SSE 长连接不会自行关闭，
    若等到 lifespan shutdown 才 set 信号已太晚（已被强制取消）。
    因此在信号处理器中第一时间 set，让 SSE 生成器在 uvicorn 等待期间退出。
    """
    # M2-2：装配 ServiceRegistry（模块路径优先，registry 空则 bootstrap）
    web_state._registry, loaded = _assemble_registry()
    web_state.LOADED_MODULES[:] = loaded

    web_state._shutdown_signal = asyncio.Event()
    web_state._loop = asyncio.get_running_loop()

    # 清理 DB 中遗留的 running 任务：进程重启后内存注册表已丢失，
    # 这些任务无法被终止，启动时统一标记为 cancelled，避免前端看到永久"运行中"。
    try:
        n = web_state.get_repo().mark_stale_running_tasks()
        if n:
            print(f"[Web] 启动清理: 将 {n} 个遗留 running 任务标记为 cancelled")
    except Exception as e:
        print(f"[Web] 启动清理遗留任务失败: {e}")

    def _on_signal(signum, frame):
        # 1) 投递到事件循环唤醒 SSE 生成器
        if web_state._shutdown_signal is not None and web_state._loop is not None:
            web_state._loop.call_soon_threadsafe(web_state._shutdown_signal.set)
        # 2) 链式调用 uvicorn 原处理器，启动正常关闭流程
        prev = web_state._prev_sig_handlers.get(signum)
        if callable(prev):
            prev(signum, frame)

    web_state._prev_sig_handlers = {}
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGBREAK):
        try:
            web_state._prev_sig_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, _on_signal)
        except (OSError, ValueError):
            pass  # 某些信号在特定平台不可注册


@app.on_event("shutdown")
async def shutdown():
    """进程退出时清理资源。"""
    # 兜底：signal handler 未触发时（如 kill 命令绕过信号包装）
    if web_state._shutdown_signal:
        web_state._shutdown_signal.set()

    with web_state._task_controls_lock:
        for tc in web_state._task_controls.values():
            tc.cancel()
        web_state._task_controls.clear()

    if web_state._agent:
        web_state._agent.stop()
    if web_state._executor:
        web_state._executor.shutdown(wait=False)

    from ..runtime import get_event_bus
    get_event_bus().clear()


# ── 命令行入口 ──────────────────────────────────────────────────


def main():
    """命令行启动入口（python -m agent_runtime.web）。

    端口可通过环境变量 PORT 覆盖，默认 9000。
    生产环境建议直接用 uvicorn 命令带参数启动：
        python -m uvicorn agent_runtime.web.server:app --host 0.0.0.0 --port 9000
    """
    import uvicorn

    port = int(os.getenv("PORT", "9000"))
    uvicorn.run(
        "agent_runtime.web.server:app",
        host="0.0.0.0",
        port=port,
        reload=False,
        timeout_graceful_shutdown=5,
    )


if __name__ == "__main__":
    main()