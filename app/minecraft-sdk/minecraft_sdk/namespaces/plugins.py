"""Plugins 子命名空间：插件域只读查询（M5-5）。

按 Bridge /api/v1/plugins 的激活 adapter capability 自描述动态驱动
（§13.5：SDK 命名空间 ``mc.plugins.<plugin>.<capability>()``）。

用法::

    client.plugins.plugin("Multiverse-Core").worlds()
    client.plugins.plugin("Multiverse-Core").world_summary(name="world")

- 首版只读（§13.6 禁令 1）：所有能力均发 GET，不提供任何写操作。
- 返回遵守 ActionResult 契约：``success / message / data``；只读能力无写
  语义，故 state_before / state_after / diff 不填。
- 动态同步：``capabilities(refresh=True)`` 强制重拉自描述（Agent 重连 /
  Bridge 重载后同步，§13.5.3）；能力未激活时调用返回失败 ActionResult，
  具体可用能力以自描述为准（Bridge 是权威，Python 侧零插件解析逻辑）。
"""
import threading
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote

from ..action import ActionResult


class PluginsNamespace:
    """插件域命名空间，组合持有共享 `_request`（与其它子命名空间同构）。"""

    def __init__(self, request: Callable[..., Dict[str, Any]]) -> None:
        self._request = request
        self._lock = threading.Lock()
        self._cache: Optional[Dict[str, List[Dict[str, Any]]]] = None

    def capabilities(self, refresh: bool = False) -> Dict[str, List[Dict[str, Any]]]:
        """激活 adapter 的 capability 自描述：{plugin: [capability, ...]}。

        refresh=True 时强制重拉（Agent 重连 / Bridge 重载后同步）。
        """
        with self._lock:
            if self._cache is None or refresh:
                resp = self._request("GET", "/api/v1/plugins")
                self._cache = (resp.get("data") or {}).get("adapters") or {}
            return dict(self._cache)

    def refresh(self) -> None:
        """主动失效缓存，下一次调用即重拉（对外暴露的同步入口）。"""
        with self._lock:
            self._cache = None

    def plugin(self, name: str) -> "_PluginFacade":
        """按插件名取能力门面（mc.plugins.<plugin>.<capability>()）。"""
        return _PluginFacade(name, self._request, self.capabilities)


class _PluginFacade:
    """单个插件的动态能力门面：``facade.<capability>(**params)``。

    能力集合来自 Bridge 自描述（本类不做任何插件专属解析）。
    """

    def __init__(
        self,
        plugin: str,
        request: Callable[..., Dict[str, Any]],
        loader: Callable[..., Dict[str, List[Dict[str, Any]]]],
    ) -> None:
        self._plugin = plugin
        self._request = request
        self._loader = loader

    def _caps(self) -> Dict[str, Dict[str, Any]]:
        caps = self._loader()
        cache = getattr(self, "_cache", None)
        if cache is None:
            cache = {c.get("name"): c for c in caps.get(self._plugin, [])}
            self._cache = cache
        return cache

    def __getattr__(self, name: str) -> Callable[..., ActionResult]:
        if name.startswith("_"):
            raise AttributeError(name)
        cap = self._caps().get(name)
        if cap is None:
            raise AttributeError(
                f"插件 {self._plugin} 无激活能力 {name}（可用: {sorted(self._caps())}）"
            )

        method = (cap.get("method") or "GET").upper()
        path_tpl = (cap.get("path") or "").strip("/")
        plug = self._plugin

        def invoke(**params: Any) -> ActionResult:
            """执行该只读能力，返回 ActionResult（契约：success/message/data）。"""
            sub = path_tpl
            for key, val in (params or {}).items():
                sub = sub.replace("{" + key + "}", quote(str(val)))
            try:
                resp = self._request(method, f"/api/v1/plugins/{plug}/{sub}")
            except Exception as e:  # BridgeError 等：转失败 ActionResult 而非抛给工具层
                return ActionResult(
                    success=False,
                    message=f"插件 {plug} 能力 {name} 查询失败: {e}",
                )
            return ActionResult(
                success=True,
                message=f"插件 {plug} 能力 {name} 查询成功",
                data=resp.get("data"),
            )

        invoke.__name__ = name
        invoke.__doc__ = (cap.get("description") or "") + (
            f"\n响应: {cap.get('response_schema', '')}" if cap.get("response_schema") else ""
        )
        return invoke