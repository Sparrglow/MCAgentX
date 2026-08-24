"""智能面运行时探针（M3-2 偏离#3 承接：/api/metrics、/api/tools 原暂留 status.py，
M3-3 摘除 status 路由时按任务书 10.1 落位 /api/agent/*）。

原 status.py 已随实例域迁出删除（M3-2 偏离#3：两个端点依赖智能面进程内
get_metrics() 与 agent.tool_registry，故保留在 agent_runtime）。
"""
from enum import Enum

from fastapi import APIRouter

from ...runtime.metrics import get_metrics
from ..responses import fail, ok
from ..state import _task_controls, _task_controls_lock, get_agent

router = APIRouter()


@router.get("/api/agent/metrics")
async def api_metrics():
    """Agent 运行时指标：任务 / LLM / 工具 / Token 计数 + 运行中任务列表。"""
    try:
        m = get_metrics().snapshot()
    except Exception as e:
        return fail(f"指标读取失败: {e}", "METRICS_ERROR")

    running = []
    with _task_controls_lock:
        for task_id, tc in _task_controls.items():
            snap = tc.get_snapshot() or {}
            running.append({"task_id": task_id, "goal": snap.get("goal", "")})
    m["running_tasks"] = running
    m["running_count"] = len(running)
    return ok(m)


@router.get("/api/agent/tools")
async def api_tools():
    """工具注册表（按组分类 + 描述），供设置页展示。"""
    agent = get_agent()
    registry = agent.tool_registry
    try:
        names_by_group = registry.get_tool_names_by_group()
    except Exception as e:
        return fail(f"工具读取失败: {e}", "TOOLS_ERROR")

    groups = {}
    for g, names in names_by_group.items():
        gname = g.value if isinstance(g, Enum) else str(g)
        groups[gname] = [
            {
                "name": n,
                "description": (registry.get_definition(n) or {}).get("description", ""),
            }
            for n in names
        ]
    return ok({"total": registry.tool_count, "groups": groups})