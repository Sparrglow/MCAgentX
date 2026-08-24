"""智能面系统探针（M3-3：原 /api/system/info 拆分——版本 / 启动态字段移交壳引擎 /api/app/info）。

保留字段（智能面视角）：bridge_online / llm_configured / modules。
M4-12.4：扩展 behavior（Agent 行为参数，消费 /api/agent/*）+ PUT /api/agent/settings
（target_player 热更新——运行时每次会话读取 runtime.config，改字段即生效）。
"""
from typing import Any, Dict

from fastapi import APIRouter
from pydantic import BaseModel

from ...config import AgentConfig
from .. import state as web_state
from ..responses import fail, ok
from ..state import LOADED_MODULES, get_agent

router = APIRouter()


@router.get("/api/agent/system/info")
async def system_info():
    """智能面系统探针。

    返回：bridge_online（Agent 未启动为 null）、llm_configured、modules（模块清单）。
    版本 / schema 版本 / data_mode / data_dir 等启动态字段已移交壳引擎
    /api/app/info（M3-4 落位）。M4-12.4 追加 behavior 行为参数摘要。
    """
    agent = web_state._agent
    # bridge 连通性：Agent 未启动为 null，已启动探测 BridgeClient HTTP 健康
    bridge_online = None
    if agent is not None:
        try:
            bridge_online = bool(agent.bridge.health().connected)
        except Exception:
            bridge_online = False

    config = agent.config if agent is not None else AgentConfig()

    return ok({
        "bridge_online": bridge_online,
        "llm_configured": bool(config.llm_api_key),
        "modules": list(LOADED_MODULES),
        "behavior": {
            "target_player": config.target_player,
            "llm_temperature": config.llm_temperature,
            "dynamic_verify_timeout": config.dynamic_verify_timeout,
        },
    })


class _SettingsBody(BaseModel):
    """智能体行为参数写集合（本期仅 target_player 可写）。"""
    target_player: str = ""


@router.put("/api/agent/settings")
async def agent_settings_update(body: _SettingsBody) -> Dict[str, Any]:
    """智能体行为参数热更新（M4-12.4 智能体类可生效改动）。

    target_player：Agent 默认操作世界跟随的目标玩家。Agent 会话每次
    observe 时读 runtime.config.target_player → 改字段即时生效，无需重启。
    """
    agent = get_agent()
    if agent is None:
        return fail("Agent 未启动，无法应用行为参数", code="AGENT_DOWN")
    agent.config.target_player = (body.target_player or "").strip()
    print(
        f"[Web] /api/agent/settings -> target_player={agent.config.target_player!r}"
    )
    return ok({"target_player": agent.config.target_player})


@router.get("/api/agent/modules")
async def modules_list():
    """智能面已加载模块清单（M4-12.3 模块管理页消费）。

    字段与 /api/agent/system/info.modules 同源（LOADED_MODULES）。
    运行期启停无端点支撑（模块装配发生在进程启动时）→ 本期仅只读清单。
    """
    return ok({"modules": list(LOADED_MODULES)})