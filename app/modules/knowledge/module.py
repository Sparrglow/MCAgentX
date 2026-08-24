"""knowledge 模块：包装 agent_runtime.knowledge 域。

一个模块文件 = manifest + 生命周期钩子 + 对现有实现的最薄包装。
包装层禁止包含业务逻辑（铁律：模块是壳，实现在 agent_runtime 域内）。
"""
from mcax.contracts import ModuleManifest

MANIFEST = ModuleManifest(
    name="knowledge",
    version="3.0.0",               # 与 FastAPI app version 对齐
    requires=(),
    provides=("knowledge:loader",),
    description="MC 知识库：FTS5 + ChromaDB 检索",
)


def create():
    return _KnowledgeModule()


class _KnowledgeModule:
    def on_load(self, ctx):
        from agent_runtime.knowledge import KnowledgeLoader

        # llm_client 缺省：LLM 归 agent_core 域组装，模块加载时 LLM 尚未就绪。
        # 默认 EMBEDDING_MODEL 为空（DeepSeek 配置本就关闭向量检索），行为等价
        # （偏离 §16）。
        loader = KnowledgeLoader(llm_client=None, config=ctx.config)
        ctx.services.register("knowledge:loader", loader)

    def on_start(self, ctx):
        pass

    def on_stop(self, ctx):
        pass