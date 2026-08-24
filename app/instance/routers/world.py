"""实例域世界路由（M4-12.2）。

数据源（经 Bridge 既有 world 域端点聚合 + 文件直读，零适配）：
- 世界列表：GET /api/v1/status 的 worlds
- 种子 / 时间 / 天气 / 难度 / 游戏规则 / 实体数：GET /api/v1/world?world=<name>
- 世界大小：无 API 字段 → world 目录磁盘扫描（root/<name>，文件系统直读）
- 边界（world border）：无任何既有数据源 → 登记偏离，详情显式标注不可用
- 游戏规则读写：读 world.get().game_rules；写 POST /api/v1/world/gamerule

约束：只读 + Bukkit 层面写（gamerule），不动世界存档文件（12.7 禁令 4）。
"""
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter
from minecraft_sdk import BridgeError
from pydantic import BaseModel

from ..process.manager import resolve_server_root
from .server import fail, get_bridge

router = APIRouter()


class _GameruleBody(BaseModel):
    rule: str
    value: str


def _world_dir_size(root: Path, name: str) -> Optional[int]:
    """世界目录磁盘大小（文件直读；目录缺失返回 None）。"""
    d = root / name
    if not d.is_dir():
        return None
    total = 0
    try:
        for p in d.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
    except OSError:
        return None
    return total


def _collect_world(bridge, root: Path, name: str) -> Dict[str, Any]:
    w = bridge.world.get(name)
    return {
        "name": name,
        "seed": w.seed,
        "time_ticks": w.time,
        "full_time_ticks": w.full_time,
        "day": int(w.full_time / 24000) if w.full_time else 0,
        "weather": w.weather,
        "difficulty": w.difficulty,
        "game_mode": w.game_mode,
        "max_height": w.max_height,
        "sea_level": w.sea_level,
        "entity_count": w.entity_count,
        "player_count": w.player_count,
        "loaded_chunks": w.loaded_chunks,
        "size_bytes": _world_dir_size(root, name),
        "world_border": {
            "available": False,
            "reason": "Bridge 无 world border 字段/端点；宿主页面以“—”展示",
        },
    }


@router.get("/worlds")
async def api_worlds() -> Dict[str, Any]:
    """世界列表（各世界核心字段 + 磁盘大小）。"""
    bridge = get_bridge()
    try:
        status = bridge.status()
    except BridgeError as e:
        return fail(e.message, code=e.code)
    except Exception as e:
        return fail(str(e), code="INTERNAL_ERROR")

    root = resolve_server_root()
    names = list(getattr(status, "worlds", []) or [])
    worlds: List[Dict[str, Any]] = []
    errors: List[str] = []
    for name in names:
        try:
            worlds.append(_collect_world(bridge, root, name))
        except BridgeError as e:
            errors.append(f"{name}: {e.message}")
        except Exception:
            errors.append(f"{name}: 读取失败")
    return {"success": True, "data": {"worlds": worlds, "errors": errors}}


@router.get("/worlds/{name}")
async def api_world_detail(name: str) -> Dict[str, Any]:
    """单世界详情（含 game_rules 全量）。"""
    bridge = get_bridge()
    try:
        w = bridge.world.get(name)
    except BridgeError as e:
        return fail(e.message, code=e.code)
    except Exception as e:
        return fail(str(e), code="INTERNAL_ERROR")

    root = resolve_server_root()
    item = _collect_world(bridge, root, name)
    item["game_rules"] = w.game_rules
    return {"success": True, "data": item}


@router.put("/worlds/{name}/gamerule")
async def api_set_gamerule(name: str, body: _GameruleBody) -> Dict[str, Any]:
    """游戏规则写入（Bukkit 层面，POST /api/v1/world/gamerule）。"""
    bridge = get_bridge()
    rule = (body.rule or "").strip()
    value = (body.value or "").strip()
    if not rule or not value:
        return fail("rule 与 value 均为必填", code="INVALID_BODY")
    try:
        result = bridge.world.set_gamerule(rule, value, world=name)
    except BridgeError as e:
        return fail(e.message, code=e.code)
    except Exception as e:
        return fail(str(e), code="INTERNAL_ERROR")
    if getattr(result, "success", False):
        return {"success": True, "data": {"rule": rule, "value": value}}
    return fail(getattr(result, "message", "gamerule 写入失败"), code="ACTION_FAILED")