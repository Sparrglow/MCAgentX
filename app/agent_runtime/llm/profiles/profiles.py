"""LLM profile management — load profiles from JSON, switch at runtime.

Profiles are stored in llm/profiles/llm_profiles.json as an array of:
    {"name": str, "model": str, "base_url": str, "api_key": str}

If the file doesn't exist, a default profile is generated from .env values.
"""

import json
from pathlib import Path
from typing import List, Dict, Optional

_PROFILES_FILENAME = "llm_profiles.json"


class LLMProfileManager:
    """Load, list, and switch LLM profiles.

    Usage:
        mgr = LLMProfileManager(data_dir)
        mgr.profiles          # list of all profiles
        mgr.current           # current profile name
        mgr.switch(agent, name) # apply profile to Agent (LLMClient + config)
    """

    def __init__(self, profile_dir: Path):
        self._profiles: List[Dict[str, str]] = []
        self._current: str = ""
        self._load(profile_dir)

    # ── Public API ────────────────────────────────────────────────

    @property
    def profiles(self) -> List[Dict[str, str]]:
        """All available profiles (name, model, base_url, no api_key)."""
        return [
            {"name": p["name"], "model": p["model"], "base_url": p["base_url"]}
            for p in self._profiles
        ]

    @property
    def current(self) -> str:
        return self._current

    def get_profile(self, name: str) -> Optional[Dict[str, str]]:
        """Get full profile by name, including api_key."""
        for p in self._profiles:
            if p["name"] == name:
                return dict(p)
        return None

    def switch(self, agent, name: str) -> Dict:
        """切换到指定 profile（同步更新 LLMClient + AgentConfig）。

        通过 Agent.update_llm_config() 原子式更新两套配置源，保证一致性。
        架构文档 7.3 节规定 LLMClient 与 AgentConfig 必须同步，
        此处为热切换的唯一入口。

        Args:
            agent: Agent 实例（含 llm + config）或含 update_llm_config() 方法的对象
            name: Profile name to switch to

        Returns:
            New config snapshot from LLMClient.get_config()

        Raises:
            ValueError: Profile not found
        """
        profile = self.get_profile(name)
        if not profile:
            raise ValueError(f"Profile not found: {name}")
        agent.update_llm_config(
            api_key=profile["api_key"],
            base_url=profile["base_url"],
            model=profile["model"],
            # 模型特有请求体参数（如豆包 seed 的 thinking 开关）。
            # 未配置时显式传 None，清空上一模型遗留的 extra_body。
            extra_body=profile.get("extra_body"),
        )
        self._current = name
        return agent.llm.get_config()

    # ── Internal ─────────────────────────────────────────────────

    def _load(self, profile_dir: Path) -> None:
        """Load profiles from JSON file, falling back to default."""
        json_path = profile_dir / _PROFILES_FILENAME
        if json_path.is_file():
            with open(json_path, "r", encoding="utf-8") as f:
                self._profiles = json.load(f)
        else:
            self._profiles = self._default_profile()
            profile_dir.mkdir(parents=True, exist_ok=True) 
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(self._profiles, f, ensure_ascii=False, indent=2)

        if self._profiles:
            self._current = self._profiles[0]["name"]

    @staticmethod
    def _default_profile() -> List[Dict[str, str]]:
        """Generate a single profile from environment variables."""
        import os
        return [{
            "name": "Default",
            "model": os.getenv("LLM_MODEL", "deepseek-v4-flash"),
            "base_url": os.getenv("LLM_BASE_URL", "https://api.deepseek.com"),
            "api_key": os.getenv("LLM_API_KEY", ""),
        }]