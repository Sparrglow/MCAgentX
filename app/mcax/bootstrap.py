"""默认装配：不经过 modules/ 目录时，把内置四域实现注册进 ServiceRegistry。

这是「直启 uvicorn 仍可用」的保证（全局禁令 5）：
- ModuleManager 装配路径：模块各自 register
- bootstrap 路径：registry 为空时自动调用，注册与模块完全相同的服务名
  （'tools:registry' / 'knowledge:loader' / 'memory:long_term' / 'agent:runtime'）
两条路径注册的服务名集合必须一致——用 unittest 断言一致性（见 mcax/test_bootstrap.py）。

另含降级 Noop（M2-2 规格 2）：
- NoopKnowledge：知识检索返回空结果，agent 可运行
- NoopMemory：读写为空操作
Noop 方法集 = KnowledgeLoader / LongTermMemory 被 AgentRuntime、Supervisor、
Executor 及 web 层实际调用的方法子集（2026-08-24 磁盘核实，禁止凭空猜接口）。
"""
from typing import Any, Dict, List, Optional

# 两条路径必须注册的封闭服务名集合（与 modules/*/module.py 的 MANIFEST.provides 一致）
SERVICE_NAMES = frozenset({
    "tools:registry",
    "knowledge:loader",
    "memory:long_term",
    "agent:runtime",
})


# ── 降级 Noop ─────────────────────────────────────────────────


class NoopKnowledge:
    """知识服务降级替补：检索返回空结果、读操作返回空容器/None。

    方法集覆盖 loader.py 的公开 facade 中被 Supervisor/Executor（get_prompt_context、
    lookup_command_rule、get_template_for_build、close）与 web 层使用的子集；
    其余未列出的方法不做承诺（web 层知识路由自带 try/except 降级，不会 500）。
    """

    def load_all(self) -> None:
        pass

    def get_prompt_context(self, task_desc: str = "") -> str:
        return ""

    def lookup_command_rule(self, command: str) -> Optional[Dict[str, Any]]:
        return None

    def get_template_for_build(self, template_id: int) -> Optional[Dict[str, Any]]:
        return None

    def get_overview(self) -> Dict[str, int]:
        return {}

    def get_all_structures(self) -> Dict[str, Any]:
        return {}

    def get_structure(self, name: str) -> Optional[Dict[str, Any]]:
        return None

    def get_search_params(self, structure_name: str) -> Dict[str, Any]:
        return {}

    def get_blocks_by_category(self, category: str) -> list:
        return []

    def get_block_property(self, block_type: str) -> Dict[str, Any]:
        return {}

    def is_indestructible(self, block_type: str) -> bool:
        return False

    def search_mistakes(self, query, subgoal_type=None, top_k=5, min_similarity=None) -> List[Dict[str, Any]]:
        return []

    def search_build_templates(self, query, top_k=3, min_similarity=None) -> List[Dict[str, Any]]:
        return []

    def search_redstone_circuits(self, query, top_k=3, min_similarity=None) -> List[Dict[str, Any]]:
        return []

    def search_command_rules(self, query, top_k=5) -> List[Dict[str, Any]]:
        return []

    def search_block_categories(self, query, top_k=5) -> List[Dict[str, Any]]:
        return []

    def search_structures(self, query, top_k=5) -> List[Dict[str, Any]]:
        return []

    def list_block_categories(self) -> List[Dict[str, Any]]:
        return []

    def list_command_rules(self) -> List[Dict[str, Any]]:
        return []

    def list_mistakes(self) -> List[Dict[str, Any]]:
        return []

    def list_build_templates(self) -> List[Dict[str, Any]]:
        return []

    def list_redstone_circuits(self) -> List[Dict[str, Any]]:
        return []

    def close(self) -> None:
        pass


class NoopMemory:
    """记忆服务降级替补：读写均为空操作。

    方法集覆盖 memory/long_term.py 被 agent/executor/web（routers/memory.py，
    该路由无 try/except，方法必须齐全）实际调用的子集。
    """

    def remember_player(self, name: str, facts: Dict[str, Any], importance: int = 0) -> None:
        pass

    def recall_player(self, name: str) -> Optional[Dict[str, Any]]:
        return None

    def get_all_players(self) -> Dict[str, Dict[str, Any]]:
        return {}

    def remember_location(self, name, x, y, z, world, desc="", importance=0) -> None:
        pass

    def recall_location(self, name: str) -> Optional[Dict[str, Any]]:
        return None

    def get_all_locations(self, world: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
        return {}

    def remember_event(self, event_type, description, timestamp=None, world=None) -> None:
        pass

    def recall_recent_events(self, n=20, world=None) -> List[Dict[str, Any]]:
        return []

    def remember_fact(self, fact: str, importance: int = 0) -> None:
        pass

    def get_all_facts(self) -> List[Dict[str, Any]]:
        return []

    def summarize_for_llm(self, current_world: Optional[str] = None) -> str:
        return ""


# ── 默认装配 ───────────────────────────────────────────────────


def register_defaults(registry, config=None) -> None:
    """幂等注册内置四域实现（已注册的同名服务不覆盖）。

    服务名与 modules/<name>/module.py 的 MANIFEST.provides 完全一致（偏离 §16：
    agent_core 的 requires 按实际装配语义，见任务书规格 2）。
    """
    if config is None:
        from agent_runtime.config import AgentConfig
        config = AgentConfig()

    from agent_runtime.knowledge import KnowledgeLoader
    from agent_runtime.memory.long_term import LongTermMemory

    if not registry.has("knowledge:loader"):
        # llm_client 缺省：KnowledgeLoader 的向量检索仅在显式配置 EMBEDDING_MODEL
        # 且提供 llm_client 时启用；默认 DeepSeek 配置本就走 FTS5，行为等价。
        registry.register(
            "knowledge:loader", KnowledgeLoader(llm_client=None, config=config)
        )
    if not registry.has("memory:long_term"):
        registry.register(
            "memory:long_term",
            LongTermMemory(legacy_json_path=config.long_term_path),
        )
    if not registry.has("tools:registry"):
        _register_tools(registry, config)
    if not registry.has("agent:runtime"):
        # 延迟 import：避免 mcax.bootstrap 与 agent_runtime 的包级循环
        from agent_runtime.runtime.agent_runtime import AgentRuntime
        registry.register(
            "agent:runtime", AgentRuntime(config=config, registry=registry)
        )


def _register_tools(registry, config) -> None:
    """构建并注册 tools:registry。

    executor 闭包绑定一个独立的 BridgeClient（偏离 §16：connect() 为无 I/O 的
    HTTP 客户端工厂，无状态、指向同一桥接服务，与 AgentRuntime 侧 bridge
    行为一致；build_tool_registry 强依赖 client 参数，双实例是现实落点）。
    """
    from minecraft_sdk import connect
    from agent_runtime.tools.definitions import build_tool_registry
    from agent_runtime.strategy import SpiralSearch

    bridge = connect(config.bridge_host, config.bridge_port, config.bridge_token)
    registry_tools = build_tool_registry(
        bridge, knowledge=registry.try_get("knowledge:loader")
    )
    registry_tools.register_strategy(SpiralSearch, instance=SpiralSearch(bridge))
    registry.register("tools:registry", registry_tools)