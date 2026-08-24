"""实例域玩家路由（M4-12.2）。

数据源（依任务书 12.2.3 经 Bridge 既有 player 域端点组合 + 文件直读，零适配）：
- 在线玩家：Bridge players 域（SDK players.list()；修复 M3 搬运的
  `bridge.players()` 不可调用 bug——PlayersNamespace 无 __call__）
- 白名单 / OP 列表：Bridge 无 whitelist/op 端点（Router.java 核实）→
  root/whitelist.json、root/ops.json 文件直读（Bukkit 原生文件，离线可用）
- 白名单 / OP 写操作：组合既有通道 = 控制台命令（whitelist add/remove、
  op/deop，经 M4-12.1 stdin 管道下发，Paper 在线时有效）

约束：实例域不接触任何 Agent 概念；写操作走实例域控制台管道（12.7 禁令边界内）。
"""
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter
from minecraft_sdk import BridgeError
from pydantic import BaseModel

from ..process.manager import manager as process_manager
from ..process.manager import resolve_server_root
from .server import fail, get_bridge

router = APIRouter()


class _NameBody(BaseModel):
    name: str


def _load_json_list(root: Path, file_name: str) -> Dict[str, Any]:
    """root 下 Bukkit JSON 列表文件（whitelist.json / ops.json）只读。"""
    p = root / file_name
    if not p.is_file():
        return {"entries": [], "ok": True}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return {"entries": data, "ok": True}
        return {"entries": [], "ok": False, "error": f"{file_name} 结构非列表"}
    except (json.JSONDecodeError, OSError) as e:
        return {"entries": [], "ok": False, "error": str(e)}


def _console(body_name: str, command: str) -> Dict[str, Any]:
    """白名单 / OP 写操作统一走控制台命令（Paper 在线时有效）。"""
    name = (body_name or "").strip()
    if not name:
        return fail("name 为必填", code="INVALID_BODY")
    result = process_manager.send_command(f"{command} {name}")
    if result.get("ok"):
        return {"success": True, "data": {"issued": f"{command} {name}"}}
    return fail(result.get("error", "命令下发失败"),
                code=result.get("code") or "SEND_FAILED")


@router.get("/players")
async def api_players_online() -> Dict[str, Any]:
    """在线玩家列表（修复 M3 搬运 bug：players 为命名空间属性，需 .list()）。"""
    bridge = get_bridge()
    try:
        players = bridge.players.list()
    except BridgeError as e:
        return fail(e.message, code=e.code)
    except Exception as e:
        return fail(str(e), code="INTERNAL_ERROR")
    return {
        "success": True,
        "data": [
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
        ],
    }


@router.get("/players/whitelist")
async def api_whitelist() -> Dict[str, Any]:
    """白名单列表（root/whitelist.json 文件直读，离线可用）。"""
    root = resolve_server_root()
    result = _load_json_list(root, "whitelist.json")
    if not result["ok"]:
        return fail(result.get("error", "whitelist.json 读取失败"), code="FILE_READ")
    return {"success": True, "data": result["entries"]}


@router.post("/players/whitelist")
async def api_whitelist_add(body: _NameBody) -> Dict[str, Any]:
    """白名单添加：控制台 `whitelist add <name>`（Paper 在线时有效）。"""
    return _console(body.name, "whitelist add")


@router.delete("/players/whitelist")
async def api_whitelist_remove(name: str) -> Dict[str, Any]:
    """白名单移除：控制台 `whitelist remove <name>`。"""
    return _console(name, "whitelist remove")


@router.get("/players/ops")
async def api_ops() -> Dict[str, Any]:
    """OP 列表（root/ops.json 文件直读，离线可用）。"""
    root = resolve_server_root()
    result = _load_json_list(root, "ops.json")
    if not result["ok"]:
        return fail(result.get("error", "ops.json 读取失败"), code="FILE_READ")
    return {"success": True, "data": result["entries"]}


@router.post("/players/op")
async def api_op_add(body: _NameBody) -> Dict[str, Any]:
    """授予 OP：控制台 `op <name>`。"""
    return _console(body.name, "op")


@router.delete("/players/op")
async def api_op_remove(name: str) -> Dict[str, Any]:
    """撤销 OP：控制台 `deop <name>`。"""
    return _console(name, "deop")