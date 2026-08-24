"""LLM 配置 API（M1-5 从 server.py 机械搬迁：profiles / switch；M3-3 前缀改 /api/agent/*）。"""
from fastapi import APIRouter
from pydantic import BaseModel

from ..responses import fail, ok
from ..state import get_agent

router = APIRouter()


class LLMSwitchRequest(BaseModel):
    profile_name: str


@router.get("/api/agent/llm/profiles")
async def api_llm_profiles():
    """获取可用 LLM 配置列表及当前选中。"""
    agent = get_agent()
    return ok({
        "profiles": agent.llm_profiles.profiles,
        "current": agent.llm_profiles.current,
    })


@router.post("/api/agent/llm/switch")
async def api_llm_switch(req: LLMSwitchRequest):
    """切换到指定 LLM 配置（热更新，同步 LLMClient + AgentConfig）。

    通过 Agent.update_llm_config() 原子式更新两套配置源，
    确保切换后 agent.llm.model 与 agent.config.llm_model 一致。
    """
    agent = get_agent()
    try:
        new_config = agent.llm_profiles.switch(agent, req.profile_name)
        print(f"[Web] /api/agent/llm/switch -> profile={req.profile_name} model={new_config['model']} llm.model={agent.llm.model} config.model={agent.config.llm_model}")
        return ok(new_config)
    except ValueError as e:
        return fail(str(e), "PROFILE_NOT_FOUND")
    except Exception as e:
        return fail(f"切换失败: {e}", "SWITCH_FAILED")