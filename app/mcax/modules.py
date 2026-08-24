"""ModuleManager — 模块发现、排序、生命周期驱动（M2-1）。

规则：
- discover(modules_dir)：扫描一级子目录，找 module.py，import 并取 MANIFEST 与 create()
  （import 失败 / 缺 MANIFEST / 缺 create() = 该模块损坏 → 抛 ModuleLoadError，禁止静默跳过）
- 前向兼容（铁律 5）：发现逻辑只读取 MANIFEST 与 create() 两个已知入口。
  模块文件中的任何其他模块级声明（常量、类、函数）一律无视——不校验、不报错、
  不产生警告。唯一例外：文件语法错误导致的 import 失败照常抛 ModuleLoadError。
- 禁用：env MCAI_DISABLED_MODULES（逗号分隔）命中 manifest.name → 跳过（记 log）
- 排序：两遍扫描。第一遍装 requires 全满足的，第二遍装剩余；两遍后仍有未装载 →
  依赖缺失或循环，抛 ModuleDependencyError，错误信息列出模块与缺失依赖
- start_all(ctx)：按序 on_load → on_start；stop_all：逆序 on_stop
- 单个模块 on_start 抛异常 → 整体启动失败（fail fast，禁止带病运行，
  已 on_start 的模块逆序 on_stop 清理后抛出原始异常）
"""
import importlib.util
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Set

logger = logging.getLogger("mcax.modules")


class ModuleLoadError(RuntimeError):
    """模块文件损坏：import 失败 / 缺 MANIFEST / 缺 create()。"""


class ModuleDependencyError(RuntimeError):
    """模块依赖缺失或循环（两遍扫描后仍有未装载）。"""


@dataclass
class LoadedModule:
    name: str                       # manifest.name
    manifest: Any                   # ModuleManifest（duck-typed，仅读 name/requires）
    instance: Any                   # create() 返回的模块实例


class ModuleManager:
    def __init__(self) -> None:
        self._loaded: Dict[str, LoadedModule] = {}
        self._order: List[str] = []

    # ── 发现与装配 ─────────────────────────────────────
    def discover(self, modules_dir) -> List[str]:
        """扫描 modules_dir 的一级子目录装载 module.py，返回按依赖序排列的模块名。

        modules_dir 不存在时为无模块可发现，返回 []（bootstrap 直启路径合法场景）。
        """
        self._loaded.clear()
        self._order = []
        base = Path(modules_dir)
        if not base.is_dir():
            return []

        disabled = self._disabled_names()
        # 一级子目录顺序固定（sorted），保证装载/装配顺序确定性
        for mod_dir in sorted(d for d in base.iterdir() if d.is_dir()):
            module_file = mod_dir / "module.py"
            if not module_file.is_file():
                continue
            manifest, factory = self._load_entry(module_file)
            if manifest.name in disabled:
                logger.info(
                    "module %s skipped (disabled by MCAI_DISABLED_MODULES)", manifest.name
                )
                continue
            # 目录名 == MANIFEST.name 才装载：Rename-Item 目录（如 域名.off）
            # 是常规备份/拆卸操作，目录名不匹配即跳过，不视为损坏（偏离 §16）。
            if manifest.name != mod_dir.name:
                logger.info(
                    "module %s skipped (dir %s != manifest.name)", manifest.name, mod_dir.name
                )
                continue
            instance = self._instantiate(factory, module_file)
            self._loaded[manifest.name] = LoadedModule(
                name=manifest.name, manifest=manifest, instance=instance
            )

        self._order = self._resolve_order()
        return list(self._order)

    @staticmethod
    def _load_entry(module_file: Path):
        """import module.py 并取出 MANIFEST 与 create()。

        前向兼容：只读取这两个名字；模块中其余模块级声明一律不触碰、不校验。
        """
        spec = importlib.util.spec_from_file_location(
            "mcax._module_locator", module_file
        )
        if spec is None or spec.loader is None:
            raise ModuleLoadError(f"{module_file}: cannot create import spec")
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        except Exception as e:
            # 语法错误 / 模块顶层执行失败 = 损坏，禁止静默跳过
            raise ModuleLoadError(f"{module_file}: import failed: {e}") from e

        manifest = getattr(module, "MANIFEST", None)
        if manifest is None or not getattr(manifest, "name", None):
            raise ModuleLoadError(f"{module_file}: missing/invalid MANIFEST")
        factory = getattr(module, "create", None)
        if not callable(factory):
            raise ModuleLoadError(f"{module_file}: missing callable create()")
        return manifest, factory

    @staticmethod
    def _instantiate(factory, module_file: Path) -> Any:
        try:
            return factory()
        except Exception as e:
            raise ModuleLoadError(f"{module_file}: create() failed: {e}") from e

    @staticmethod
    def _disabled_names() -> Set[str]:
        raw = os.environ.get("MCAI_DISABLED_MODULES", "")
        return {name.strip() for name in raw.split(",") if name.strip()}

    def _resolve_order(self) -> List[str]:
        """两遍扫描解析依赖序；剩余未装载 → ModuleDependencyError。

        第一遍：装 requires 全满足的（loaded 尚空 → 即无依赖模块）。
        第二遍：装剩余，内部循环至装不动为止（覆盖链式依赖 a→b→c）；
        两遍后仍有未装载 = 依赖缺失或循环。
        """
        loaded: Set[str] = set()
        order: List[str] = []
        for name, mod in self._loaded.items():
            if not (mod.manifest.requires or ()):
                order.append(name)
                loaded.add(name)
        remaining = {n: m for n, m in self._loaded.items() if n not in loaded}
        while remaining:
            progressed = False
            for name in list(remaining):
                mod = remaining[name]
                if all(r in loaded for r in (mod.manifest.requires or ())):
                    order.append(name)
                    loaded.add(name)
                    del remaining[name]
                    progressed = True
            if not progressed:
                break                     # 无进展 → 缺失或循环，终止
        if remaining:
            missing = {
                name: sorted(set(mod.manifest.requires or ()) - loaded)
                for name, mod in remaining.items()
            }
            detail = "; ".join(f"{n} missing {miss}" for n, miss in missing.items())
            raise ModuleDependencyError(
                f"unresolved modules after two passes: {sorted(remaining)} "
                f"(missing or cyclic deps: {detail})"
            )
        return order

    # ── 生命周期 ───────────────────────────────────────
    def start_all(self, ctx) -> None:
        started: List[str] = []
        try:
            for name in self._order:                 # 按序 on_load
                self._loaded[name].instance.on_load(ctx)
            for name in self._order:                 # 按序 on_start
                self._loaded[name].instance.on_start(ctx)
                started.append(name)
        except Exception:
            self._cleanup(ctx, started)              # fail fast：清理已启动模块
            raise

    def stop_all(self, ctx) -> None:
        for name in reversed(self._order):           # 逆序 on_stop
            self._loaded[name].instance.on_stop(ctx)

    def _cleanup(self, ctx, started: List[str]) -> None:
        """fail fast 后的清理：已 on_start 的逆序 on_stop（清理异常不掩盖原始异常）。"""
        for name in reversed(started):
            try:
                self._loaded[name].instance.on_stop(ctx)
            except Exception:
                logger.exception("cleanup on_stop failed for module %s", name)

    # ── 只读视图 ──────────────────────────────────────
    @property
    def loaded(self) -> Dict[str, LoadedModule]:
        return dict(self._loaded)

    @property
    def order(self) -> List[str]:
        return list(self._order)