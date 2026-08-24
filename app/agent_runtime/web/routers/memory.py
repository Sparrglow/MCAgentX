"""长期记忆 CRUD API（M1-5 从 server.py 机械搬迁；M3-3 前缀改 /api/agent/*）。"""
from typing import Any, Dict, Optional

from fastapi import APIRouter
from pydantic import BaseModel

from ..responses import fail, ok
from ..state import get_agent, get_repo

router = APIRouter()


class PlayerMemoryUpsert(BaseModel):
    name: str
    notes: Optional[str] = ""
    importance: int = 0
    extra: Optional[Dict[str, Any]] = None


class LocationMemoryUpsert(BaseModel):
    name: str
    x: float
    y: float
    z: float
    world: str
    description: Optional[str] = ""
    importance: int = 0


class FactMemoryUpsert(BaseModel):
    fact: str
    importance: int = 0


class EventMemoryCreate(BaseModel):
    event_type: str
    description: str
    world: Optional[str] = None


@router.get("/api/agent/memory")
async def api_memory():
    """获取长期记忆全量数据（players/locations/facts/events）。

    底层从 tasks.db 读取（LongTermMemory v1.1 已迁移到 SQLite）。
    返回格式与 repository 的 list_* 方法对齐，供 dashboard 摘要展示
    和 memory 视图 CRUD 共用。
    """
    agent = get_agent()
    lt = agent.long_term
    return ok({
        "summary": lt.summarize_for_llm(),
        "players": lt.get_all_players(),
        "locations": lt.get_all_locations(),
        "facts": lt.get_all_facts(),
        "recent_events": lt.recall_recent_events(50),
    })


@router.post("/api/agent/memory/players")
async def memory_player_upsert(req: PlayerMemoryUpsert):
    """新增/更新玩家记忆。"""
    agent = get_agent()
    facts: Dict[str, Any] = {"notes": req.notes or ""}
    if req.extra:
        facts.update(req.extra)
    try:
        agent.long_term.remember_player(req.name, facts, req.importance)
        return ok(agent.long_term.recall_player(req.name))
    except Exception as e:
        return fail(f"保存失败: {e}", "UPDATE_FAILED")


@router.delete("/api/agent/memory/players/{name}")
async def memory_player_delete(name: str):
    """删除玩家记忆。"""
    try:
        deleted = get_repo().delete_player_memory(name)
    except Exception as e:
        return fail(f"删除失败: {e}", "DB_ERROR")
    if not deleted:
        return fail("玩家记忆不存在", "NOT_FOUND")
    return ok({"name": name, "deleted": True})


@router.post("/api/agent/memory/locations")
async def memory_location_upsert(req: LocationMemoryUpsert):
    """新增/更新地点记忆。"""
    agent = get_agent()
    try:
        agent.long_term.remember_location(
            req.name, req.x, req.y, req.z, req.world,
            req.description or "", req.importance,
        )
        return ok(agent.long_term.recall_location(req.name))
    except Exception as e:
        return fail(f"保存失败: {e}", "UPDATE_FAILED")


@router.delete("/api/agent/memory/locations/{name}")
async def memory_location_delete(name: str):
    """删除地点记忆。"""
    try:
        deleted = get_repo().delete_location_memory(name)
    except Exception as e:
        return fail(f"删除失败: {e}", "DB_ERROR")
    if not deleted:
        return fail("地点记忆不存在", "NOT_FOUND")
    return ok({"name": name, "deleted": True})


@router.post("/api/agent/memory/facts")
async def memory_fact_upsert(req: FactMemoryUpsert):
    """新增/更新事实记忆。"""
    agent = get_agent()
    try:
        agent.long_term.remember_fact(req.fact, req.importance)
        return ok({"fact": req.fact, "importance": req.importance})
    except Exception as e:
        return fail(f"保存失败: {e}", "UPDATE_FAILED")


@router.delete("/api/agent/memory/facts/{fact_id}")
async def memory_fact_delete(fact_id: int):
    """删除事实记忆（按 id）。"""
    try:
        deleted = get_repo().delete_fact_memory(fact_id)
    except Exception as e:
        return fail(f"删除失败: {e}", "DB_ERROR")
    if not deleted:
        return fail("事实记忆不存在", "NOT_FOUND")
    return ok({"id": fact_id, "deleted": True})


@router.post("/api/agent/memory/events")
async def memory_event_create(req: EventMemoryCreate):
    """追加事件记忆。"""
    agent = get_agent()
    try:
        agent.long_term.remember_event(req.event_type, req.description, world=req.world)
        return ok({"event_type": req.event_type, "description": req.description})
    except Exception as e:
        return fail(f"保存失败: {e}", "UPDATE_FAILED")


@router.delete("/api/agent/memory/events")
async def memory_events_clear():
    """清空所有事件记忆。"""
    try:
        count = get_repo().clear_event_memories()
    except Exception as e:
        return fail(f"清空失败: {e}", "DB_ERROR")
    return ok({"deleted_count": count})