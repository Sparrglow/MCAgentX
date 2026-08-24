"""ServiceRegistry — 通道 1：同步服务注册/解析。

设计约束：
- 线程安全（agent_runtime 是多线程：TaskControl 锁、sessions 锁均为先例）
- register 抛 ServiceAlreadyRegisteredError（重复注册同名服务 = 启动期配置错误，禁止静默覆盖）
- get() 未注册时抛 ServiceNotFoundError；try_get() 返回 None
- 服务在 on_start 前后都允许注册（模块装配顺序两遍扫描的支撑）
"""
import threading
from typing import Any, Dict, Optional, Tuple, Type


class ServiceAlreadyRegisteredError(RuntimeError):
    """同名服务重复注册。"""


class ServiceNotFoundError(KeyError):
    """请求的服务未注册。"""


class ServiceRegistry:
    def __init__(self) -> None:
        # name -> (impl, interface)；interface 可为 None（注册时未显式声明）
        self._services: Dict[str, Tuple[Any, Optional[Type]]] = {}
        self._lock = threading.RLock()

    def register(self, name: str, impl: Any, interface: Optional[Type] = None) -> None:
        """注册服务。重复注册抛 ServiceAlreadyRegisteredError。"""
        with self._lock:
            if name in self._services:
                raise ServiceAlreadyRegisteredError(
                    f"service {name!r} already registered"
                )
            self._services[name] = (impl, interface)

    def get(self, name: str) -> Any:
        """按名取服务。未注册抛 ServiceNotFoundError。"""
        with self._lock:
            try:
                return self._services[name][0]
            except KeyError:
                raise ServiceNotFoundError(name) from None

    def try_get(self, name: str) -> Optional[Any]:
        """按名取服务，未注册返回 None（不抛错）。"""
        with self._lock:
            entry = self._services.get(name)
            return entry[0] if entry is not None else None

    def has(self, name: str) -> bool:
        with self._lock:
            return name in self._services

    def unregister(self, name: str) -> None:
        """注销服务。供测试与 on_stop 清理。未注册时静默（幂等）。"""
        with self._lock:
            self._services.pop(name, None)

    def registered_names(self) -> list:
        """返回当前全部服务名（拷贝，调用方可安全遍历）。"""
        with self._lock:
            return list(self._services.keys())