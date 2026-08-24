"""MCAgentX 实例后端 FastAPI 入口（M3-2 → M4-12.1）。

- 统一挂 /api/instance 前缀（实例域唯一命名空间）
- 端口 INSTANCE_API_PORT（默认 9002），仅绑 127.0.0.1（§11.0 端口策略，
  两后端不提供绑定覆盖）
- CORS 与智能面直启路径 server.py 保持一致（dev 期跨端口联调可用）
- M4-12.1：生命周期挂接 process/ 模块——startup 自行拉起 Paper（任务书
  12.1.1），shutdown 兜底优雅停服（防 Paper 变无管进程）

Usage:
    cd Minecraft-Agent-Platform
    python -m uvicorn instance.app:app --host 127.0.0.1 --port 9002
"""
import asyncio
import os
import sys

# Windows 控制台/管道默认 GBK：统一重配置标准流为 UTF-8
# （与 agent_runtime/web/server.py 同款，防 UnicodeEncodeError）
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .process.manager import manager as process_manager
from .routers import (
    performance,
    player,
    plugins,
    process as process_router,
    server as instance_server,
    server_properties,
    world,
)

app = FastAPI(
    title="MCAgentX Instance Backend",
    description="服务器职责唯一归属：控制台 / 性能 / 世界 / 玩家（/api/instance/*）",
    version=instance_server.APP_VERSION,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(instance_server.router, prefix="/api/instance")
app.include_router(process_router.router, prefix="/api/instance")
app.include_router(performance.router, prefix="/api/instance")
app.include_router(world.router, prefix="/api/instance")
app.include_router(player.router, prefix="/api/instance")
app.include_router(plugins.router, prefix="/api/instance")
app.include_router(server_properties.router, prefix="/api/instance")


@app.on_event("startup")
async def _on_startup() -> None:
    """实例启动：进程管理就绪 + 事件源 + 自行拉起 Paper（12.1.1）。"""
    process_manager.set_loop(asyncio.get_running_loop())
    instance_server.start_event_source()
    result = process_manager.autostart()
    if not result.get("ok"):
        # 无 jar / 无 java 等环境约束：instance 照常服务，state 可查原因
        print(f"[instance] Paper 未启动: {result.get('error')}")


@app.on_event("shutdown")
async def _on_shutdown() -> None:
    """实例退出兜底：先优雅停 Paper（防孤儿），再关闭事件源。"""
    await asyncio.to_thread(process_manager.shutdown)
    instance_server.shutdown_event_source()


def main() -> None:
    """命令行入口：python -m instance.app（默认 127.0.0.1:9002）。"""
    import uvicorn

    port = int(os.getenv("INSTANCE_API_PORT", "9002"))
    uvicorn.run(
        "instance.app:app",
        host="127.0.0.1",
        port=port,
        reload=False,
        timeout_graceful_shutdown=5,
    )


if __name__ == "__main__":
    main()