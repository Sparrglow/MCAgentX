"""tools 模块：包装 agent_runtime.tools 域。

一个模块文件 = manifest + 生命周期钩子 + 对现有实现的最薄包装。
包装层禁止包含业务逻辑（铁律：模块是壳，实现在 agent_runtime 域内）。
"""
from mcax.contracts import ModuleManifest

MANIFEST = ModuleManifest(
    name="tools",
    version="3.0.0",               # 与 FastAPI app version 对齐
    requires=(),
    provides=("tools:registry",),
    description="Minecraft 工具集：ToolRegistry + 55 工具 + 策略注册",
)


def create():
    return _ToolsModule()


class _ToolsModule:
    def on_load(self, ctx):
        # 构造方式与 mcax.bootstrap._register_tools 完全对称（服务名/实例均一致）
        from minecraft_sdk import connect
        from agent_runtime.tools.definitions import build_tool_registry
        from agent_runtime.strategy import SpiralSearch

        bridge = connect(
            ctx.config.bridge_host, ctx.config.bridge_port, ctx.config.bridge_token
        )
        registry = build_tool_registry(
            bridge, knowledge=ctx.services.try_get("knowledge:loader")
        )
        registry.register_strategy(SpiralSearch, instance=SpiralSearch(bridge))
        ctx.services.register("tools:registry", registry)

    def on_start(self, ctx):
        pass

    def on_stop(self, ctx):
        pass