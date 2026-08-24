"""快捷指令模板 CRUD API（M1-5 从 server.py 机械搬迁；M3-3 前缀改 /api/agent/*）。"""
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

from ..responses import fail, ok
from ..state import get_agent, get_repo

router = APIRouter()


class TemplateCreate(BaseModel):
    name: str
    category: str
    goal_text: Optional[str] = None
    tool_name: Optional[str] = None
    tool_args: Optional[str] = None
    is_builtin: bool = False


class TemplateUpdate(BaseModel):
    name: Optional[str] = None
    category: Optional[str] = None
    goal_text: Optional[str] = None
    tool_name: Optional[str] = None
    tool_args: Optional[str] = None


@router.get("/api/agent/templates")
async def templates_list(category: Optional[str] = None):
    """列出快捷指令模板，可按分类过滤。"""
    try:
        templates = get_repo().list_templates(category=category)
        return ok(templates)
    except Exception as e:
        return fail(f"查询失败: {e}", "DB_ERROR")


@router.post("/api/agent/templates")
async def template_create(req: TemplateCreate):
    """创建自定义模板。"""
    try:
        template_id = get_repo().create_template(
            req.name, req.category, req.goal_text,
            req.tool_name, req.tool_args, req.is_builtin,
        )
        return ok(get_repo().get_template(template_id))
    except Exception as e:
        return fail(f"创建失败: {e}", "UPDATE_FAILED")


@router.put("/api/agent/templates/{template_id}")
async def template_update(template_id: int, req: TemplateUpdate):
    """更新模板。"""
    try:
        updated = get_repo().update_template(
            template_id, req.name, req.category, req.goal_text,
            req.tool_name, req.tool_args,
        )
    except Exception as e:
        return fail(f"更新失败: {e}", "DB_ERROR")
    if not updated:
        return fail("模板不存在或无更新字段", "NOT_FOUND")
    return ok(get_repo().get_template(template_id))


@router.delete("/api/agent/templates/{template_id}")
async def template_delete(template_id: int):
    """删除模板（内置模板不可删）。"""
    try:
        deleted = get_repo().delete_template(template_id)
    except Exception as e:
        return fail(f"删除失败: {e}", "DB_ERROR")
    if not deleted:
        return fail("模板不存在或为内置模板（不可删除）", "NOT_FOUND")
    return ok({"id": template_id, "deleted": True})


@router.post("/api/agent/templates/{template_id}/execute")
async def template_execute(template_id: int):
    """执行快捷指令模板。

    - tool_name 存在：直接调 ToolRegistry.execute() 绕过 LLM，秒级返回
    - 仅有 goal_text：返回 mode=agent + goal_text，前端走 Session API 流程
    """
    tpl = get_repo().get_template(template_id)
    if tpl is None:
        return fail("模板不存在", "NOT_FOUND")

    # Agent 模式：返回 goal_text，前端自行调 POST /api/agent/sessions/{id}/messages
    if not tpl.get("tool_name"):
        if not tpl.get("goal_text"):
            return fail("模板未配置 tool_name 或 goal_text", "INVALID_TEMPLATE")
        return ok({"mode": "agent", "goal_text": tpl["goal_text"], "name": tpl["name"]})

    # 快捷模式：直接调 Bridge 工具
    agent = get_agent()
    registry = agent.tool_registry

    import json as _json
    try:
        args = _json.loads(tpl.get("tool_args") or "{}")
    except _json.JSONDecodeError:
        return fail("tool_args JSON 解析失败", "INVALID_TEMPLATE")

    # 注入当前世界参数（与 Executor._inject_world 一致）
    tool_def = registry.get_definition(tpl["tool_name"])
    if tool_def:
        props = tool_def.get("function", {}).get("parameters", {}).get("properties", {})
        if "world" in props and "world" not in args:
            args["world"] = agent._current_world

    result = registry.execute(tpl["tool_name"], args)
    return ok({"mode": "direct", "tool": tpl["tool_name"], "args": args, "result": result})