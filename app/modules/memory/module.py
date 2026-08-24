"""memory 模块：包装 agent_runtime.memory 域。

一个模块文件 = manifest + 生命周期钩子 + 对现有实现的最薄包装。
包装层禁止包含业务逻辑（铁律：模块是壳，实现在 agent_runtime 域内）。
"""
from mcax.contracts import ModuleManifest

MANIFEST = ModuleManifest(
    name="memory",
    version="3.0.0",               # 与 FastAPI app version 对齐
    requires=(),
    provides=("memory:long_term",),
    description="长期记忆：SQLite 持久化（tasks.db）",
)


def create():
    return _MemoryModule()


class _MemoryModule:
    def on_load(self, ctx):
        from agent_runtime.memory.long_term import LongTermMemory

        mem = LongTermMemory(legacy_json_path=ctx.config.long_term_path)
        ctx.services.register("memory:long_term", mem)

    def on_start(self, ctx):
        pass

    def on_stop(self, ctx):
        pass