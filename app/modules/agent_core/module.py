"""agent_core 模块：AgentRuntime 装配点。

一个模块文件 = manifest + 生命周期钩子 + 对现有实现的最薄包装。
包装层禁止包含业务逻辑（铁律：模块是壳，实现在 agent_runtime 域内）。

requires 说明（偏离 §16）：任务书规格表为 ("tools","knowledge","memory")，
但任务书验收②③要求 knowledge/memory 模块被拆卸或禁用时系统仍降级可用
（AgentRuntime 规格 2 的 Noop 替补）。若硬依赖二者，拆卸将触发
ModuleDependencyError 导致整体启动失败。以可验收行为与规格 2 为准，
requires 收缩为 ("tools",)，知识/记忆的缺席由 AgentRuntime 降级承载。
"""
from mcax.contracts import ModuleManifest

MANIFEST = ModuleManifest(
    name="agent_core",
    version="3.0.0",               # 与 FastAPI app version 对齐
    requires=("tools",),
    provides=("agent:runtime",),
    description="AgentRuntime 装配点：LLM/Bridge/Event/Session/TaskRepository 组装",
)


def create():
    return _AgentCoreModule()


class _AgentCoreModule:
    def on_load(self, ctx):
        from agent_runtime.runtime.agent_runtime import AgentRuntime

        runtime = AgentRuntime(config=ctx.config, registry=ctx.services)
        ctx.services.register("agent:runtime", runtime)

    def on_start(self, ctx):
        pass

    def on_stop(self, ctx):
        pass