"""实例后端路由（M3-2 由 agent_runtime/web/routers/status.py 迁入）。

迁入端点（5 个实例域，端点路径加 /api/instance 前缀，其余路径与响应
JSON 结构零变化）：
    /api/status         → /api/instance/status
    /api/players        → /api/instance/players
    /api/world          → /api/instance/world
    /api/panel          → /api/instance/panel
    /api/events/stream  → /api/instance/events/stream

迁出说明：/api/metrics 与 /api/tools 是智能面数据（Agent 运行时指标 /
工具注册表，依赖 agent_runtime 内部 metrics 与 tool_registry），按
10.1.3 命名空间归属留在 agent_runtime（前端经 /api/agent/metrics、
/api/agent/tools 调用），不随本文件迁移。

独立依赖（严禁 import agent_runtime，登记 DEVIATION_LOG）：
- BridgeClient / EventClient：直接 import minecraft-sdk（中立层，两域可引）
- ok / fail、_format_sse：响应契约小副本（与 web/responses.py 同形）
- resolve_current_world：Session._resolve_current_world 等价小副本
- _find_bridge_token：config.py 等价小副本（plugins/AIWorldBridge/config.yml
  自动发现，.env 未设 BRIDGE_TOKEN 时兜底）
- _list_recent_tasks：tasks.db 只读直查（sqlite，路径经 mcax/paths 中立层解析）
- _llm_panel_info：读磁盘 llm_profiles.json（智能面启动时生成；运行时热切换
  不落盘，instance 只能给到启动默认——降级语义，见 DEVIATION_LOG）
- running_tasks：运行中任务表存于智能面进程内，instance 不可感知 → 恒空列表
  （隔离性验收「杀 Agent 后 /api/instance/* 仍活」的预期行为）
"""
import asyncio
import json
import os
import re
import sqlite3
import sys
import threading
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from minecraft_sdk import BridgeError, BridgeClient, EventClient

# ── 机器无关控制台编码（与 agent_runtime/web/server.py 同款防 GBK 崩溃）──
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

# 仓库根 = instance 包的上级目录（Minecraft-Agent-Platform）
_REPO_ROOT = Path(__file__).resolve().parent.parent

# 自动加载项目根 .env（与 agent_runtime/config.py 同款）
try:
    from dotenv import load_dotenv

    _env_path = _REPO_ROOT / ".env"
    if _env_path.is_file():
        load_dotenv(_env_path)
except ImportError:
    pass

router = APIRouter()


# ── 配置（env 直读；Bridge 配置与智能面 config.py 同一组变量）────────


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _find_bridge_token() -> str:
    """等价小副本：agent_runtime/config.py 的 Bridge token 自动发现。"""
    candidates = [
        _REPO_ROOT / "plugins" / "AIWorldBridge" / "config.yml",
        Path("plugins/AIWorldBridge/config.yml"),
        Path("../plugins/AIWorldBridge/config.yml"),
    ]
    for p in candidates:
        if p.is_file():
            try:
                content = p.read_text(encoding="utf-8")
                m = re.search(r"token:\s*(\S+)", content)
                if m:
                    return m.group(1)
            except Exception:
                pass
    return ""


BRIDGE_HOST = os.getenv("BRIDGE_HOST", "localhost")
BRIDGE_PORT = _env_int("BRIDGE_PORT", 8080)
BRIDGE_TOKEN = os.getenv("BRIDGE_TOKEN") or _find_bridge_token()
WS_HOST = os.getenv("WS_HOST", "localhost")
WS_PORT = _env_int("WS_PORT", 8081)
TARGET_PLAYER = os.getenv("AGENT_TARGET_PLAYER", "")
LLM_MODEL = os.getenv("LLM_MODEL", "deepseek-v4-flash")

APP_VERSION = "3.0.0"
_DASHBOARD_CHANNEL = "GLOBAL:DASHBOARD"

# llm_profiles.json 物理位置（智能面数据文件，instance 只读不改写）
_PROFILES_FILE = (
    _REPO_ROOT / "agent_runtime" / "llm" / "profiles" / "llm_profiles.json"
)


# ── 客户端单例（进程级，仅本进程使用）───────────────────────────────


_bridge: Optional[BridgeClient] = None
_events: Optional[EventClient] = None
_client_lock = threading.Lock()


def get_bridge() -> BridgeClient:
    """获取 Bridge HTTP 客户端单例（惰性创建）。"""
    global _bridge
    if _bridge is None:
        with _client_lock:
            if _bridge is None:
                _bridge = BridgeClient(
                    f"http://{BRIDGE_HOST}:{BRIDGE_PORT}", token=BRIDGE_TOKEN
                )
    return _bridge


def get_events() -> EventClient:
    """获取 EventClient（WebSocket 事件）单例（惰性创建）。"""
    global _events
    if _events is None:
        with _client_lock:
            if _events is None:
                _events = EventClient(WS_HOST, WS_PORT, token=BRIDGE_TOKEN)
    return _events


# ── 响应契约小副本（对齐 agent_runtime/web/responses.py）────────────


def ok(data: Any = None) -> Dict[str, Any]:
    """成功响应 {"success": True, "data": data}。"""
    return {"success": True, "data": data}


def fail(error: str, code: Optional[str] = None) -> Dict[str, Any]:
    """失败响应 {"success": False, "error": error[, "code": code]}。"""
    resp: Dict[str, Any] = {"success": False, "error": error}
    if code:
        resp["code"] = code
    return resp


def _format_sse(event: dict) -> str:
    """格式化事件为 SSE 文本帧。"""
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


# ── 健康快照（逻辑与 status.py 逐行对齐）────────────────────────────


def _collect_health_snapshot() -> Dict[str, Any]:
    """统一组装 Bridge HTTP + EventClient WS 健康快照（结构同迁移前）。"""
    http_health = get_bridge().health()
    ws_state = get_events().connection_state()
    snap: Dict[str, Any] = {
        "bridge_http": asdict(http_health),
        "event_ws": ws_state,
        "timestamp": time.time(),
    }
    snap["overall"] = _classify_overall_state(snap)
    return snap


def _classify_overall_state(snap: Dict[str, Any]) -> str:
    """online（双通道通）| degraded（单通道）| offline（双通道断）。"""
    http = snap.get("bridge_http") or {}
    ws = snap.get("event_ws") or {}
    http_up = bool(http.get("connected"))
    ws_up = bool(ws.get("connected"))
    if http_up and ws_up:
        return "online"
    if http_up or ws_up:
        return "degraded"
    return "offline"


# ── 多世界适配小副本（对齐 session.py _resolve_current_world）────────


def resolve_current_world(players: list) -> Optional[str]:
    """从在线玩家解析默认操作世界（AGENT_TARGET_PLAYER 优先）。"""
    if not players:
        return None
    if TARGET_PLAYER:
        for p in players:
            if getattr(p, "name", None) == TARGET_PLAYER:
                return p.world
        return None
    return players[0].world


# ── tasks.db 只读直查小副本（panel.tasks 需要）──────────────────────


def _tasks_db_path() -> Optional[Path]:
    """data 模式经 mcax/paths 解析；legacy 模式回退 agent_runtime/storage/tasks.db。"""
    from mcax.paths import resolve_paths

    resolved = resolve_paths().tasks_db
    if resolved is not None:
        return resolved
    return _REPO_ROOT / "agent_runtime" / "storage" / "tasks.db"


def _list_recent_tasks(limit: int = 10) -> list:
    """只读直查最近任务（id/goal/status/started_at），异常时返回空表。"""
    db_path = _tasks_db_path()
    if db_path is None or not Path(db_path).is_file():
        return []
    try:
        conn = sqlite3.connect(
            f"file:{Path(db_path).as_posix()}?mode=ro", uri=True, timeout=5.0
        )
        try:
            rows = conn.execute(
                "SELECT task_id, goal, status, started_at FROM tasks "
                "ORDER BY started_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        finally:
            conn.close()
        return [
            {"id": r[0], "goal": r[1], "status": r[2], "started_at": r[3]}
            for r in rows
        ]
    except Exception:
        return []


# ── LLM 面板信息小副本（panel.llm；磁盘近似值）──────────────────────


def _llm_panel_info() -> Dict[str, Any]:
    """读磁盘 llm_profiles.json（智能面启动时生成），降级返回 env 默认。

    注意：智能面 POST /api/llm/switch 的热切换只改内存 current 不落盘，
    instance 独立进程拿不到运行中状态，只能给启动默认——有意降级。
    """
    try:
        if _PROFILES_FILE.is_file():
            profiles = json.loads(_PROFILES_FILE.read_text(encoding="utf-8"))
            if isinstance(profiles, list) and profiles:
                current = profiles[0].get("name", "") or ""
                return {
                    "model": profiles[0].get("model") or LLM_MODEL,
                    "has_api_key": current != "",
                    "profile": current,
                }
    except Exception:
        pass
    return {"model": LLM_MODEL, "has_api_key": False, "profile": ""}


# ── 事件广播（自建事件源，替代智能面 EventBus）───────────────────────

# 订阅队列集合（仅主事件循环使用；EventClient 回调运行于后台线程，
# 经 call_soon_threadsafe 把事件投递回主循环织入各 SSE 流）。
_subscribers: set = set()
_subscribers_lock = threading.Lock()
_event_loop: Optional[asyncio.AbstractEventLoop] = None


def _build_dashboard_event(
    event_type: str, payload: Dict[str, Any], message: Optional[str] = None
) -> dict:
    event: Dict[str, Any] = {
        "seq": 0,
        "type": event_type,
        "timestamp": time.time(),
        "payload": payload,
    }
    if isinstance(message, str):
        event["message"] = message
    return event


def _broadcast(event: dict) -> None:
    """把事件扇形投递到所有 SSE 订阅队列（可跨线程调用）。"""
    with _subscribers_lock:
        queues = list(_subscribers)
    if _event_loop is None or not queues:
        return
    for q in queues:
        try:
            _event_loop.call_soon_threadsafe(q.put_nowait, dict(event))
        except RuntimeError:
            pass  # 事件循环已关闭


def _on_ws_event(event) -> None:
    """EventClient.on_any：Minecraft 原始事件 → 仪表盘 SSE。"""
    _broadcast(_build_dashboard_event(event.type, dict(event.data or {})))


def _on_ws_connection(connected: bool, code: str, message: str) -> None:
    """EventClient.on_connection：连接状态变更 → 仪表盘 SSE。"""
    _broadcast(
        _build_dashboard_event(
            "event_connection",
            {"connected": connected, "code": code, "message": message},
            message,
        )
    )


def start_event_source() -> None:
    """启动事件源（app startup 调用）：注册回调并开启 WS 连接。"""
    global _event_loop
    _event_loop = asyncio.get_running_loop()
    events = get_events()
    events.on_any(_on_ws_event)
    events.on_connection(_on_ws_connection)
    events.start()


def shutdown_event_source() -> None:
    """停止事件源（app shutdown 调用）：关闭 WS 与 HTTP 客户端。"""
    global _events, _bridge
    ev = _events
    if ev is not None:
        try:
            ev.stop()
        except Exception:
            pass
    br = _bridge
    if br is not None:
        try:
            br.close()
        except Exception:
            pass


# ── 端点（前缀 /api/instance 由 app.py 统一注入）────────────────────


@router.get("/status")
async def api_status():
    """获取 Minecraft 服务器状态。"""
    bridge = get_bridge()
    try:
        status = bridge.status()
        return ok(
            {
                "version": status.version,
                "online_players": status.online_players,
                "max_players": status.max_players,
                "tps": status.tps,
                "worlds": status.worlds,
                "difficulty": status.difficulty,
                "uptime_seconds": status.uptime_seconds,
            }
        )
    except BridgeError as e:
        return fail(e.message, code=e.code)
    except Exception as e:
        return fail(str(e), code="INTERNAL_ERROR")


@router.get("/players")
async def api_players():
    """获取在线玩家列表（M4：修复 players 命名空间 .list() 调用）。"""
    bridge = get_bridge()
    try:
        players = bridge.players.list()
        return ok(
            [
                {
                    "name": p.name,
                    "health": p.health,
                    "max_health": p.max_health,
                    "x": p.x,
                    "y": p.y,
                    "z": p.z,
                    "world": p.world,
                    "game_mode": p.game_mode,
                }
                for p in players
            ]
        )
    except BridgeError as e:
        return fail(e.message, code=e.code)
    except Exception as e:
        return fail(str(e), code="INTERNAL_ERROR")


@router.get("/world")
async def api_world():
    """获取当前世界状态。"""
    bridge = get_bridge()
    try:
        world = bridge.world.get()
        return ok(
            {
                "name": world.name,
                "time": world.time,
                "weather": world.weather,
                "difficulty": world.difficulty,
                "player_count": world.player_count,
                "entity_count": world.entity_count,
            }
        )
    except BridgeError as e:
        return fail(e.message, code=e.code)
    except Exception as e:
        return fail(str(e), code="INTERNAL_ERROR")


@router.get("/panel")
async def api_panel():
    """聚合仪表盘数据（单次请求代替多次轮询），响应结构同迁移前。

    - status / players / world / health：Bridge + EventClient 直读
    - llm：磁盘 llm_profiles.json 近似（热切换不落盘，降级）
    - tasks：tasks.db 只读直查
    - running_tasks：运行中任务表在智能面进程内，恒空列表（隔离性预期）
    """
    bridge = get_bridge()

    status_error: Optional[str] = None
    status_code: Optional[str] = None
    try:
        status = bridge.status()
        status_ok = True
    except BridgeError as e:
        status, status_ok, status_error, status_code = {}, False, e.message, e.code
    except Exception as e:
        status, status_ok, status_error, status_code = {}, False, str(e), "INTERNAL_ERROR"

    players_error: Optional[str] = None
    players_code: Optional[str] = None
    try:
        players = bridge.players.list()
        players_ok = True
    except BridgeError as e:
        players, players_ok, players_error, players_code = [], False, e.message, e.code
    except Exception as e:
        players, players_ok, players_error, players_code = [], False, str(e), "INTERNAL_ERROR"

    # 多世界适配：世界状态跟随玩家所在世界（与 Agent.observe 一致）
    current_world = resolve_current_world(players) if players_ok else None

    world_error: Optional[str] = None
    world_code: Optional[str] = None
    try:
        world = bridge.world.get(current_world)
        world_ok = True
    except BridgeError as e:
        world, world_ok, world_error, world_code = {}, False, e.message, e.code
    except Exception as e:
        world, world_ok, world_error, world_code = {}, False, str(e), "INTERNAL_ERROR"

    # 任务列表从 DB 只读（最近 10 个）
    tasks_data = _list_recent_tasks(limit=10)

    # 运行中任务：仅智能面进程内可知，instance 恒空（隔离性验收预期行为）
    running_tasks: list = []

    response_data: Dict[str, Any] = {
        "status": {"ok": status_ok, "data": status, "error": status_error, "code": status_code},
        "world": {"ok": world_ok, "data": world, "error": world_error, "code": world_code},
        "current_world": current_world,
        "players": {"ok": players_ok, "data": players, "error": players_error, "code": players_code},
        "health": _collect_health_snapshot(),
        "llm": _llm_panel_info(),
        "tasks": tasks_data,
        "running_tasks": running_tasks,
    }
    return ok(response_data)


@router.get("/events/stream")
async def api_dashboard_stream():
    """全局仪表盘 SSE 通道：推送实时事件 + 健康状态变化。

    事件类型与迁移前一致：player_join / player_quit / ...（来自 Bridge
    原始事件，payload=event.data）、event_connection（EventClient 连接
    回调）、:heartbeat（30s 保活注释）、:hello / :snapshot（首帧）。
    """
    async def event_generator():
        # 1) 注册本连接订阅队列
        q: asyncio.Queue = asyncio.Queue()
        with _subscribers_lock:
            _subscribers.add(q)
        try:
            # 2) Hello + 当前健康快照
            yield _format_sse(
                {
                    "seq": 0,
                    "type": "hello",
                    "timestamp": time.time(),
                    "message": "Dashboard SSE connected",
                    "payload": {"channel": _DASHBOARD_CHANNEL},
                }
            )
            yield _format_sse(
                {
                    "seq": 0,
                    "type": "snapshot",
                    "timestamp": time.time(),
                    "message": "Initial dashboard snapshot",
                    "payload": _collect_health_snapshot(),
                }
            )
            # 3) 事件转发 + 30s 心跳保活
            while True:
                try:
                    event = await asyncio.wait_for(q.get(), timeout=30.0)
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
                    continue
                yield _format_sse(event)
        except asyncio.CancelledError:
            # 兜底：uvicorn 强制取消时静默退出
            pass
        finally:
            with _subscribers_lock:
                _subscribers.discard(q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # 禁用 Nginx 缓冲
        },
    )