"""MCAgentX 壳引擎 — 两路流式反代（M3-4）。

- /api/agent/*    → http://127.0.0.1:{AGENT_API_PORT}（默认 9001）
- /api/instance/* → http://127.0.0.1:{INSTANCE_API_PORT}（默认 9002）

SSE 端点必须逐块透传不缓冲（httpx 流式 + StreamingResponse 逐 chunk yield）。
后端不可达 → 统一 503 JSON（对齐 {success, data, error} 惯例，铁律 3：壳引擎零业务逻辑）。
"""
import os
from typing import Optional

import os

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

router = APIRouter()

# hop-by-hop 头不转发（代理层自管连接生命周期）
_HOP_HEADERS = {"host", "content-length", "connection", "keep-alive",
                "proxy-connection", "transfer-encoding", "upgrade"}

_AGENT_BASE = None
_INSTANCE_BASE = None


def _bases() -> tuple:
    """端口读取延迟到调用时（env 可被 kernel 注入覆盖）。"""
    global _AGENT_BASE, _INSTANCE_BASE
    if _AGENT_BASE is None:
        agent_port = int(os.getenv("AGENT_API_PORT", "9001"))
        instance_port = int(os.getenv("INSTANCE_API_PORT", "9002"))
        _AGENT_BASE = f"http://127.0.0.1:{agent_port}"
        _INSTANCE_BASE = f"http://127.0.0.1:{instance_port}"
    return _AGENT_BASE, _INSTANCE_BASE


def _clean_headers(request: Request) -> dict:
    return {k: v for k, v in request.headers.items() if k.lower() not in _HOP_HEADERS}


async def _proxy(base: str, api_prefix: str, path: str, request: Request) -> StreamingResponse:
    """单路流式反代：method/query/body 全透传，SSE 不缓冲。"""
    target = f"{base}/{api_prefix}"
    if path:
        target += "/" + path
    if request.url.query:
        target += "?" + request.url.query

    body = await request.body()

    try:
        client = httpx.AsyncClient(timeout=None)
        req = client.build_request(
            request.method, target, headers=_clean_headers(request), content=body,
        )
        resp = await client.send(req, stream=True)
    except httpx.ConnectError:
        return JSONResponse(
            status_code=503,
            content={"success": False, "data": None,
                     "error": f"目标后端不可达（{base}），请先启动对应服务"},
        )

    content_type = resp.headers.get("content-type", "application/octet-stream")

    async def chunks():
        try:
            async for chunk in resp.aiter_bytes():
                yield chunk
        finally:
            await resp.aclose()
            await client.aclose()

    return StreamingResponse(
        chunks(),
        status_code=resp.status_code,
        media_type=content_type,
        headers={"X-Accel-Buffering": "no"} if "text/event-stream" in content_type else None,
    )


@router.api_route("/api/agent/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy_agent(path: str, request: Request):
    base, _ = _bases()
    return await _proxy(base, "api/agent", path, request)


@router.api_route("/api/instance/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy_instance(path: str, request: Request):
    _, base = _bases()
    return await _proxy(base, "api/instance", path, request)