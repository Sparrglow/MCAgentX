"""实例域性能路由（M4-12.2）。

数据源核实（任务书 12.2.1【M3后·需核实】→ 登记偏离，见 DEVIATION_LOG）：
- Bridge 路由表（Router.java）无 metrics / health 域端点——只有 status /
  world / players / entities / blocks / inventory / command / nbt 等 Bukkit 原生域。
- TPS：GET /api/v1/status 的 tps（SDK status()）。
- MSPT：无原生字段 → 由 TPS 推导（1000/tps；页面标注「由 TPS 换算」，
  组合既有数据，符合 12.2.5 聚合规则）。
- 实体统计：每世界 entity_count（GET /api/v1/world 已含），无 per-type 细分。
- 区块热点：无任何既有数据源（entities 端点仅半径查询 nearby，给不出全服
  热点）→ 返回不可用数据项 + 原因；新增 Java 端点是 M5 范围，本期禁止。

响应契约：{success, data, error}；Bridge 离线返回明确离线态 fail（非 500）。
"""
from typing import Any, Dict, List, Optional

from fastapi import APIRouter
from minecraft_sdk import BridgeError

from .server import fail, get_bridge  # 同域小副本复用（M3-2 登记允许）

router = APIRouter()


@router.get("/performance")
async def api_performance() -> Dict[str, Any]:
    """服务器性能：TPS / MSPT(推导) / 实体统计 / 区块热点（不可用项显式标注）。"""
    bridge = get_bridge()
    try:
        status = bridge.status()
    except BridgeError as e:
        return fail(e.message, code=e.code)
    except Exception as e:
        return fail(str(e), code="INTERNAL_ERROR")

    tps = float(getattr(status, "tps", 20.0) or 20.0)
    mspt = round(1000.0 / tps, 1) if tps > 0 else None

    # 每世界实体统计（world 端点已含 entity_count）
    entity_stats: List[Dict[str, Any]] = []
    world_errors: List[str] = []
    for wname in list(getattr(status, "worlds", []) or []):
        try:
            w = bridge.world.get(wname)
            entity_stats.append({
                "world": wname,
                "entity_count": w.entity_count,
                "player_count": w.player_count,
                "loaded_chunks": w.loaded_chunks,
            })
        except BridgeError as e:
            world_errors.append(f"{wname}: {e.message}")
        except Exception:
            world_errors.append(f"{wname}: 读取失败")

    return {
        "success": True,
        "data": {
            "tps": tps,
            "mspt": mspt,
            "mspt_source": "derived_from_tps",
            "version": status.version,
            "online_players": status.online_players,
            "max_players": status.max_players,
            "world_count": len(getattr(status, "worlds", []) or []),
            "entity_stats": entity_stats,
            "chunk_hotspots": {
                "available": False,
                "reason": "Bridge 无区块级端点（entities 仅半径查询）；区块热点属 M5 新增端点范围",
            },
            "world_errors": world_errors,
        },
    }