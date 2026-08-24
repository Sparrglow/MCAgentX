"""ModuleManager 单元测试（标准库 unittest，临时目录 + 假模块文件）。"""
import logging
import os
import pathlib
import tempfile
import unittest

from mcax.modules import (
    ModuleDependencyError,
    ModuleLoadError,
    ModuleManager,
)

# 假模块模板：模块级 CALLS 与实例共享（instance.calls 断言生命周期顺序）
_MODULE_TMPL = """\
from mcax.contracts import ModuleManifest

CALLS = []

MANIFEST = ModuleManifest(name={name!r}, version="0.1", requires={requires!r})
HOLD = CALLS


def create():
    return _M()


class _M:
    calls = HOLD

    def on_load(self, ctx):
        self.calls.append({name!r} + ":load")

    def on_start(self, ctx):
        self.calls.append({name!r} + ":start")

    def on_stop(self, ctx):
        self.calls.append({name!r} + ":stop")
"""

_FORWARD_COMPAT_EXTRA = """\
MODULE_PROCESSES = [{"command": ["echo"], "ports": [8081]}]  # 未来 Lab 式声明
SOME_FUTURE_FIELD = {"anything": True}


"""

_BOOM_TMPL = """\
from mcax.contracts import ModuleManifest

CALLS = []

MANIFEST = ModuleManifest(name="a", version="0.1", requires=("b",))
HOLD = CALLS


def create():
    return _M()


class _M:
    calls = HOLD

    def on_load(self, ctx):
        self.calls.append("a:load")

    def on_start(self, ctx):
        self.calls.append("a:start")
        raise RuntimeError("boom in a")

    def on_stop(self, ctx):
        self.calls.append("a:stop")
"""


class ModuleManagerTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._manager = ModuleManager()
        self._old_env = {}
        self._env_keys = set()
        self.addCleanup(self._restore_env)

    # ── fixtures ───────────────────────────────────────
    def _write(self, name: str, content: str):
        mod_dir = pathlib.Path(self._tmp.name) / name
        mod_dir.mkdir(parents=True, exist_ok=True)
        (mod_dir / "module.py").write_text(content, encoding="utf-8")

    def _write_module(self, name: str, requires=(), future_fields=False):
        extra = _FORWARD_COMPAT_EXTRA if future_fields else ""
        self._write(name, extra + _MODULE_TMPL.format(name=name, requires=requires))

    def _set_env(self, key: str, value):
        if key not in self._env_keys:
            self._old_env[key] = os.environ.get(key)
            self._env_keys.add(key)
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value

    def _restore_env(self):
        for key in self._env_keys:
            old = self._old_env[key]
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old

    def _capture_warnings(self):
        """收集 WARNING 及以上日志，断言前向兼容不产生任何警告输出。"""
        records = []

        class _Handler(logging.Handler):
            def emit(self, record):  # pragma: no cover - 简单转发
                records.append(record)

        handler = _Handler(level=logging.WARNING)
        logging.getLogger().addHandler(handler)
        self.addCleanup(logging.getLogger().removeHandler, handler)
        return records

    # ── 发现 ───────────────────────────────────────────
    def test_discover_simple(self):
        self._write_module("fake")
        names = self._manager.discover(self._tmp.name)
        self.assertEqual(names, ["fake"])
        self.assertIn("fake", self._manager.loaded)
        self.assertEqual(self._manager.loaded["fake"].manifest.name, "fake")

    def test_forward_compat_future_fields_ignored(self):
        """前向兼容（铁律 5）：MODULE_PROCESSES/SOME_FUTURE_FIELD 一律无视，
        加载成功、清单含 'fake'、不产生任何警告输出。"""
        warnings_ = self._capture_warnings()
        self._write_module("fake", future_fields=True)
        names = self._manager.discover(self._tmp.name)
        self.assertEqual(names, ["fake"])
        self.assertIn("fake", self._manager.loaded)
        self.assertEqual(warnings_, [])

    def test_discover_missing_modules_dir_returns_empty(self):
        names = self._manager.discover(pathlib.Path(self._tmp.name) / "nope")
        self.assertEqual(names, [])

    def test_missing_manifest_raises(self):
        self._write("fake", "def create():\n    return object()\n")
        with self.assertRaises(ModuleLoadError):
            self._manager.discover(self._tmp.name)

    def test_missing_create_raises(self):
        self._write(
            "fake",
            "from mcax.contracts import ModuleManifest\n"
            'MANIFEST = ModuleManifest(name="fake", version="0.1")\n',
        )
        with self.assertRaises(ModuleLoadError):
            self._manager.discover(self._tmp.name)

    def test_syntax_error_raises(self):
        self._write("fake", "def broken(:\n")
        with self.assertRaises(ModuleLoadError):
            self._manager.discover(self._tmp.name)

    def test_create_failure_raises(self):
        self._write(
            "fake",
            "from mcax.contracts import ModuleManifest\n"
            'MANIFEST = ModuleManifest(name="fake", version="0.1")\n'
            "def create():\n"
            "    raise RuntimeError('ctor fail')\n",
        )
        with self.assertRaises(ModuleLoadError):
            self._manager.discover(self._tmp.name)

    # ── 排序 ───────────────────────────────────────────
    def test_dependency_order(self):
        self._write_module("a", requires=("b",))
        self._write_module("b")
        names = self._manager.discover(self._tmp.name)
        self.assertEqual(names, ["b", "a"])

    def test_dependency_order_chain(self):
        self._write_module("a", requires=("b",))
        self._write_module("b", requires=("c",))
        self._write_module("c")
        names = self._manager.discover(self._tmp.name)
        self.assertEqual(names, ["c", "b", "a"])

    def test_missing_dependency_raises(self):
        self._write_module("a", requires=("b",))
        with self.assertRaises(ModuleDependencyError) as ctx:
            self._manager.discover(self._tmp.name)
        self.assertIn("b", str(ctx.exception))

    def test_cyclic_dependency_raises(self):
        self._write_module("a", requires=("b",))
        self._write_module("b", requires=("a",))
        with self.assertRaises(ModuleDependencyError):
            self._manager.discover(self._tmp.name)

    # ── 禁用 ───────────────────────────────────────────
    def test_disabled_via_env(self):
        self._set_env("MCAI_DISABLED_MODULES", "fake")
        self._write_module("fake")
        names = self._manager.discover(self._tmp.name)
        self.assertEqual(names, [])
        self.assertNotIn("fake", self._manager.loaded)

    def test_disabled_other_module_not_affected(self):
        self._set_env("MCAI_DISABLED_MODULES", "other")
        self._write_module("fake")
        names = self._manager.discover(self._tmp.name)
        self.assertEqual(names, ["fake"])

    def test_disabled_dependency_counts_as_missing(self):
        self._set_env("MCAI_DISABLED_MODULES", "b")
        self._write_module("a", requires=("b",))
        self._write_module("b")
        with self.assertRaises(ModuleDependencyError):
            self._manager.discover(self._tmp.name)

    # ── 生命周期 ───────────────────────────────────────
    def test_start_stop_order(self):
        self._write_module("a", requires=("b",))
        self._write_module("b")
        names = self._manager.discover(self._tmp.name)
        self.assertEqual(names, ["b", "a"])
        # 注入共享时间线：验证生命周期事件的全局交错顺序（load 全部 → start 全部 → stop 逆序）
        timeline = []
        self._manager.loaded["b"].instance.calls = timeline
        self._manager.loaded["a"].instance.calls = timeline
        self._manager.start_all(ctx=None)
        self._manager.stop_all(ctx=None)
        self.assertEqual(
            timeline,
            ["b:load", "a:load", "b:start", "a:start", "a:stop", "b:stop"],
        )

    def test_start_all_fail_fast_cleans_up(self):
        """单模块 on_start 抛异常 → 整体启动失败；已启动模块逆序 on_stop 清理。"""
        self._write_module("b")
        self._write("a", _BOOM_TMPL)
        self._manager.discover(self._tmp.name)
        with self.assertRaises(RuntimeError) as ctx:
            self._manager.start_all(ctx=None)
        self.assertEqual(str(ctx.exception), "boom in a")
        self.assertEqual(
            self._manager.loaded["b"].instance.calls, ["b:load", "b:start", "b:stop"]
        )


if __name__ == "__main__":
    unittest.main()