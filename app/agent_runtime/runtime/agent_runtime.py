"""AgentRuntime — 进程级基础设施容器。

AgentRuntime 持有所有全局共享的基础设施组件（LLM、Bridge、EventClient、
KnowledgeLoader、ToolRegistry、LongTermMemory），并提供生命周期管理。

与 Agent 分离的原因：
- Agent 将退化为 Session 门面（Phase 3），需要可独立实例化的基础设施层
- 多 Session 共享同一套 LLM/Bridge/Knowledge，不应随 Session 创建销毁
- 符合单一职责：AgentRuntime 管"有什么能力"，Session 管"正在做什么"

Usage:
    runtime = AgentRuntime(config)
    runtime.start()
    # Agent/Session 使用 runtime.llm / runtime.bridge / ...
    runtime.stop()
"""

from pathlib import Path
from typing import Optional, TYPE_CHECKING

from ..config import AgentConfig
from ..llm.client import LLMClient
from ..llm.profiles.profiles import LLMProfileManager
from .context import RuntimeContext

# SDK 客户端（可能因环境未安装而 ImportError，在 __init__ 中延迟导入）
from minecraft_sdk import connect, event_client, BridgeClient, EventClient

if TYPE_CHECKING:
    from mcax.services import ServiceRegistry
    from ..tools.registry import ToolRegistry
    from ..knowledge import KnowledgeLoader
    from ..memory.long_term import LongTermMemory


class AgentRuntime:
    """进程级基础设施容器。

    持有所有全局共享、无会话状态的组件：
    - LLM 客户端（chat/completion）
    - Minecraft 桥接客户端（HTTP + WebSocket）
    - 知识库加载器（SQLite + ChromaDB）
    - 工具注册表（55 个工具 + 策略）
    - 长期记忆（跨 Session 持久化）

    不持有：
    - ShortTermMemory（会话级，由 Session 管理）
    - Supervisor / Executor（行为组件，由 Session/Turn 创建）
    - 事件处理回调（由 Agent/Session 注册）
    """

    def __init__(
        self,
        config: Optional[AgentConfig] = None,
        registry: Optional["ServiceRegistry"] = None,
    ):
        """构造基础设施容器（M2-2 唯一深度触点）。

        Args:
            config: Agent 配置（缺省自建）。
            registry: 装配好的 ServiceRegistry（模块/bootstrap 两条路径均传入）。
                四域组件从 registry 取：tools:registry / knowledge:loader /
                memory:long_term；缺失按降级规则（任务书规格 2）：
                knowledge → Noop 知识服务、memory → Noop 记忆服务、
                tools → RuntimeError（fail fast）。
            LLM / Bridge / EventClient 为 SDK 与组装点组件，仍由本类自建。
        """
        from mcax.services import ServiceRegistry
        from mcax.bootstrap import NoopKnowledge, NoopMemory

        self.config = config or AgentConfig()
        self.services: "ServiceRegistry" = (
            registry if registry is not None else ServiceRegistry()
        )

        # ── LLM ─────────────────────────────────────────────────
        self.llm = LLMClient(self.config)

        # ── LLM Profiles ────────────────────────────────────────
        _profile_dir = Path(__file__).resolve().parent.parent / "llm" / "profiles"
        self.llm_profiles = LLMProfileManager(_profile_dir)
        self._sync_config_to_current_profile()

        # ── SDK 客户端 ──────────────────────────────────────────
        self.bridge: BridgeClient = connect(
            self.config.bridge_host,
            self.config.bridge_port,
            self.config.bridge_token,
        )
        self.events: EventClient = event_client(
            self.config.ws_host,
            self.config.ws_port,
            self.config.bridge_token,
        )

        # ── 四域组件：从 registry 取，缺失按降级规则 ────────────
        tool_registry = self.services.try_get("tools:registry")
        if tool_registry is None:
            raise RuntimeError(
                "tools:registry 未注册（Agent 无工具即无意义，fail fast）"
            )
        self.tool_registry = tool_registry

        knowledge = self.services.try_get("knowledge:loader")
        if knowledge is None:
            knowledge = NoopKnowledge()          # 检索返回空结果，agent 可运行
        self.knowledge = knowledge

        long_term = self.services.try_get("memory:long_term")
        if long_term is None:
            long_term = NoopMemory()             # 读写为空操作
        self.long_term = long_term

        # ── RuntimeContext（注入 Supervisor/Executor 用）────────
        self._runtime_ctx = RuntimeContext(
            llm=self.llm,
            bridge=self.bridge,
            events=self.events,
            knowledge=self.knowledge,
            registry=self.tool_registry,
            long_term=self.long_term,
            config=self.config,
            task_repository=self._get_task_repository(),
        )

        self._started = False

    # ── 属性访问 ────────────────────────────────────────────────

    @property
    def runtime_ctx(self) -> RuntimeContext:
        """基础设施依赖注入载体，供 Session 创建 Supervisor/Executor。"""
        return self._runtime_ctx

    # ── LLM 配置管理 ────────────────────────────────────────────

    def _sync_config_to_current_profile(self) -> None:
        """启动时将 AgentConfig 同步到当前 profile 的 LLMClient。

        仅当 profile 的 model/base_url/api_key 与 LLMClient 不一致时
        才执行 reconfigure，避免无意义的 client 重建。
        """
        current_name = self.llm_profiles.current
        profile = self.llm_profiles.get_profile(current_name)
        if not profile:
            return
        if (profile["model"] == self.llm.model
                and profile["base_url"] == self.llm.get_config()["base_url"]):
            self.config.llm_model = profile["model"]
            self.config.llm_base_url = profile["base_url"]
            self.config.llm_api_key = profile["api_key"]
            return
        self._apply_profile(profile)

    def update_llm_config(self, **kwargs) -> dict:
        """运行时热更新 LLM 配置（线程安全）。

        同步更新 LLMClient + AgentConfig，保证双源一致。
        这是 LLM 配置变更的唯一入口。
        """
        result = self.llm.reconfigure(**kwargs)
        if 'api_key' in kwargs:
            self.config.llm_api_key = kwargs['api_key']
        if 'base_url' in kwargs:
            self.config.llm_base_url = kwargs['base_url']
        if 'model' in kwargs:
            self.config.llm_model = kwargs['model']
        if 'temperature' in kwargs:
            self.config.llm_temperature = kwargs['temperature']
        if 'max_tokens' in kwargs:
            self.config.llm_max_tokens = kwargs['max_tokens']
        return result

    def _apply_profile(self, profile: dict) -> None:
        """将 profile 应用到 LLMClient 并同步 AgentConfig。"""
        self.update_llm_config(
            api_key=profile["api_key"],
            base_url=profile["base_url"],
            model=profile["model"],
            extra_body=profile.get("extra_body"),
        )

    @staticmethod
    def _get_task_repository():
        """安全获取 TaskRepository 单例（构造期可能未初始化，返回 None 降级）。"""
        try:
            from ..storage import get_repository
            return get_repository()
        except Exception:
            return None

    # ── 生命周期 ────────────────────────────────────────────────

    def start(self) -> None:
        """启动基础设施：WebSocket 事件监听。"""
        if not self._started:
            self.events.start()
            self._started = True
            print("[AgentRuntime] 事件连接已启动")

    def stop(self) -> None:
        """关闭基础设施：停止 WebSocket，关闭 HTTP 连接，释放知识库资源。"""
        if self._started:
            self.events.stop()
            self._started = False
        self.bridge.close()
        self.knowledge.close()
        print("[AgentRuntime] 已停止")
