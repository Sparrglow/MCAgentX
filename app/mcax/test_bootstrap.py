"""bootstrap 与模块装配路径的服务名一致性测试（标准库 unittest）。

任务书 M2-2 验收①：断言 bootstrap 与模块装配的服务名集合一致。
- test_service_names_match_modules_provides：modules/*/module.py 的
  MANIFEST.provides 并集 == bootstrap.SERVICE_NAMES（静态一致性）
- test_register_defaults_registers_all_service_names：register_defaults
  真实注册后 registered_names() == SERVICE_NAMES（动态一致性）
其余用例：幂等、Noop 方法子集、AgentRuntime 降级行为。
"""
import importlib.util
import pathlib
import unittest

from mcax.bootstrap import NoopKnowledge, NoopMemory, SERVICE_NAMES
from mcax.services import ServiceRegistry

MODULES_DIR = pathlib.Path(__file__).resolve().parent.parent / "modules"


def _load_module_provides() -> set:
    """读取 modules/*/module.py 的 MANIFEST.provides 并集（无副作用执行）。"""
    provides = set()
    for mod_dir in sorted(d for d in MODULES_DIR.iterdir() if d.is_dir()):
        module_file = mod_dir / "module.py"
        if not module_file.is_file():
            continue
        spec = importlib.util.spec_from_file_location("_m2b_verify", module_file)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        provides.update(module.MANIFEST.provides)
    return provides


class BootstrapConsistencyTest(unittest.TestCase):
    def test_service_names_match_modules_provides(self):
        """两条路径注册的服务名集合必须一致（任务书验收①）。"""
        provides = _load_module_provides()
        self.assertEqual(provides, set(SERVICE_NAMES))
        self.assertEqual(len(provides), 4)

    def test_register_defaults_registers_all_service_names(self):
        from mcax.bootstrap import register_defaults

        registry = ServiceRegistry()
        register_defaults(registry)
        self.assertEqual(set(registry.registered_names()), set(SERVICE_NAMES))
        # 实例非空抽检（AgentRuntime 构造在 register_defaults 内完成）
        for name in SERVICE_NAMES:
            self.assertIsNotNone(registry.get(name), name)

    def test_register_defaults_idempotent(self):
        from mcax.bootstrap import register_defaults

        registry = ServiceRegistry()
        register_defaults(registry)
        register_defaults(registry)  # 二次调用不抛、不覆盖任何服务
        self.assertEqual(set(registry.registered_names()), set(SERVICE_NAMES))

    def test_register_defaults_only_fills_missing(self):
        """部分装配（如模块已注册某服务）时只补缺失，不覆盖已有。"""
        from mcax.bootstrap import register_defaults

        registry = ServiceRegistry()
        sentinel = object()
        registry.register("knowledge:loader", sentinel)
        register_defaults(registry)
        self.assertIs(registry.get("knowledge:loader"), sentinel)
        self.assertEqual(
            set(registry.registered_names()), set(SERVICE_NAMES)
        )


class NoopSurfaceTest(unittest.TestCase):
    def test_noop_knowledge_runtime_surface(self):
        """Supervisor/Executor 实际调用的方法子集（磁盘核实）。"""
        kb = NoopKnowledge()
        self.assertEqual(kb.get_prompt_context("任意任务"), "")
        self.assertIsNone(kb.lookup_command_rule("/give"))
        self.assertIsNone(kb.get_template_for_build(1))
        self.assertEqual(kb.get_overview(), {})
        self.assertEqual(kb.get_all_structures(), {})
        self.assertIsNone(kb.close())

    def test_noop_memory_web_surface(self):
        """web/routers/memory.py 无 try/except，方法必须齐全（空操作）。"""
        mem = NoopMemory()
        mem.remember_player("P1", {"notes": "x"})
        mem.remember_event("player_chat", "msg")
        mem.remember_fact("fact")
        mem.remember_location("home", 0, 0, 0, "world")
        self.assertIsNone(mem.recall_player("P1"))
        self.assertIsNone(mem.recall_location("home"))
        self.assertEqual(mem.get_all_players(), {})
        self.assertEqual(mem.get_all_locations(), {})
        self.assertEqual(mem.get_all_facts(), [])
        self.assertEqual(mem.recall_recent_events(), [])
        self.assertEqual(mem.summarize_for_llm(), "")


class AgentRuntimeDegradeTest(unittest.TestCase):
    def test_agentruntime_degrades_missing_knowledge_memory(self):
        """拆卸/禁用场景：registry 缺 knowledge/memory 时 Noop 降级，agent 可运行。"""
        from mcax.bootstrap import _register_tools
        from agent_runtime.config import AgentConfig

        registry = ServiceRegistry()
        _register_tools(registry, AgentConfig())  # 仅注册 tools:registry

        from agent_runtime.runtime.agent_runtime import AgentRuntime
        rt = AgentRuntime(registry=registry)
        self.assertIsNotNone(rt.tool_registry)
        self.assertIsInstance(rt.knowledge, NoopKnowledge)
        self.assertIsInstance(rt.long_term, NoopMemory)
        self.assertEqual(rt.knowledge.get_prompt_context("x"), "")
        self.assertIsNone(rt.long_term.recall_player("anyone"))

    def test_agentruntime_tools_missing_fails_fast(self):
        """tools 缺失 → RuntimeError（agent 无工具即无意义，fail fast）。"""
        from agent_runtime.runtime.agent_runtime import AgentRuntime

        with self.assertRaises(RuntimeError):
            AgentRuntime(registry=ServiceRegistry())


if __name__ == "__main__":
    unittest.main()