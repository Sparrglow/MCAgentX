"""HTTP client for communicating with the AIWorldBridge Paper plugin."""

from dataclasses import dataclass, field
from time import perf_counter, time
from typing import Optional, Dict, Any, List

import httpx

from ..action import ActionResult, BatchResult, parse_action_result, parse_batch_result
from ..namespaces import (
    BlocksNamespace,
    EntitiesNamespace,
    PlayersNamespace,
    WorldNamespace,
    ScoreboardNamespace,
    InventoryNamespace,
    StructuresNamespace,
    ReactiveNamespace,
    UtilsNamespace,
    NbtNamespace,
    PluginsNamespace,
)


# ── Phase 1: ServerStatus ──────────────────────────────────────

@dataclass
class BridgeHealth:
    """Bridge 连接健康状态。

    Attributes:
        connected:   最近一次健康检测是否连通
        code:        错误码（连接失败时填充，如 CONNECTION_FAILED / TIMEOUT）
        message:     错误描述或 "ok"
        last_check:  最近一次检测时间戳（秒）
        latency_ms:  最近一次探测往返耗时（毫秒，失败时为 None）
    """

    connected: bool = False
    code: str = "NOT_CHECKED"
    message: str = "未检测"
    last_check: float = 0.0
    latency_ms: Optional[float] = None


@dataclass
class ServerStatus:
    """Server status information returned by the bridge."""

    version: str = ""
    bukkit_version: str = ""
    motd: str = ""
    online_players: int = 0
    max_players: int = 0
    tps: float = 20.0
    uptime_seconds: int = 0
    worlds: List[str] = field(default_factory=list)
    difficulty: str = "PEACEFUL"
    gamemode: str = "SURVIVAL"

    @property
    def bukkitVersion(self) -> str:
        return self.bukkit_version

    @property
    def onlinePlayers(self) -> int:
        return self.online_players

    @property
    def maxPlayers(self) -> int:
        return self.max_players

    @property
    def uptimeSeconds(self) -> int:
        return self.uptime_seconds

    def __repr__(self) -> str:
        return (
            f"ServerStatus(version={self.version!r}, "
            f"players={self.online_players}/{self.max_players}, "
            f"tps={self.tps}, worlds={self.worlds})"
        )


# ── Error ──────────────────────────────────────────────────────

class BridgeError(Exception):
    """Error returned by the bridge API."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"[{code}] {message}")


# ── Client ─────────────────────────────────────────────────────

class BridgeClient:
    """HTTP client for the AIWorldBridge Paper plugin.

    Usage:
        client = BridgeClient("http://localhost:8080", token="your-token")
        status = client.status()
        world = client.world.get()
        client.blocks.set(0, 64, 0, "stone")
        client.close()
    """

    def __init__(
        self,
        base_url: str = "http://localhost:8080",
        token: str = "",
        timeout: float = 10.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self._client = httpx.Client(timeout=timeout)
        # 健康检测缓存：线程安全，供上层 /api/health 与 SSE 总线读取
        import threading as _threading
        self._health_lock = _threading.Lock()
        self._health = BridgeHealth()

        # 组合式子命名空间（非继承），每个只依赖共享 _request
        self.blocks = BlocksNamespace(self._request)
        self.entities = EntitiesNamespace(self._request)
        self.players = PlayersNamespace(self._request)
        self.world = WorldNamespace(self._request)
        self.scoreboard = ScoreboardNamespace(self._request)
        self.inventory = InventoryNamespace(self._request)
        self.structures = StructuresNamespace(self._request)
        self.reactive = ReactiveNamespace(self._request)
        self.utils = UtilsNamespace()
        self.nbt = NbtNamespace(self._request)
        self.plugins = PluginsNamespace(self._request)

    def _update_health_on_success(self, latency_ms: float) -> None:
        with self._health_lock:
            self._health = BridgeHealth(
                connected=True,
                code="OK",
                message="ok",
                last_check=time(),
                latency_ms=latency_ms,
            )

    def _update_health_on_error(self, code: str, message: str) -> None:
        with self._health_lock:
            self._health = BridgeHealth(
                connected=False,
                code=code,
                message=message,
                last_check=time(),
                latency_ms=None,
            )

    def health(self) -> BridgeHealth:
        """读取最近一次请求后的健康快照（不发请求）。"""
        with self._health_lock:
            return BridgeHealth(
                connected=self._health.connected,
                code=self._health.code,
                message=self._health.message,
                last_check=self._health.last_check,
                latency_ms=self._health.latency_ms,
            )

    def _request(self, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Send a request to the bridge and return parsed JSON data.

        统一入口：GET 不带 body，POST/DELETE 带 body 时序列化为 JSON。
        子命名空间与根方法都复用它，避免平铺方法各写一套请求逻辑。
        """
        headers = {}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if body is not None:
            headers["Content-Type"] = "application/json"

        url = f"{self.base_url}{path}"
        t0 = perf_counter()

        try:
            response = self._client.request(method, url, json=body, headers=headers)
            response.raise_for_status()
        except httpx.ConnectError:
            err = BridgeError(
                "CONNECTION_FAILED",
                f"Cannot connect to bridge at {self.base_url}. Is the Paper server running?",
            )
            self._update_health_on_error(err.code, err.message)
            raise err
        except httpx.TimeoutException:
            err = BridgeError(
                "TIMEOUT",
                f"Request to {url} timed out after {self._client.timeout}s.",
            )
            self._update_health_on_error(err.code, err.message)
            raise err
        except httpx.HTTPStatusError as e:
            try:
                data = e.response.json()
                err_data = data.get("error", {})
                err = BridgeError(
                    err_data.get("code", "HTTP_ERROR"),
                    err_data.get("message", str(e)),
                )
            except (ValueError, KeyError):
                err = BridgeError(
                    "HTTP_ERROR",
                    f"HTTP {e.response.status_code}: {e.response.text[:200]}",
                )
            self._update_health_on_error(err.code, err.message)
            raise err

        data = response.json()
        latency_ms = (perf_counter() - t0) * 1000.0

        if not data.get("success"):
            err_data = data.get("error", {})
            err = BridgeError(
                err_data.get("code", "UNKNOWN_ERROR"),
                err_data.get("message", "Unknown error"),
            )
            self._update_health_on_error(err.code, err.message)
            raise err

        self._update_health_on_success(latency_ms)
        return data

    # ── Server Status（根命名空间） ─────────────────────────────

    def status(self) -> ServerStatus:
        """Get current server status."""
        data = self._request("GET", "/api/v1/status")
        server_data = data.get("data", {}).get("server", data.get("data", {}))

        return ServerStatus(
            version=server_data.get("version", ""),
            bukkit_version=server_data.get("bukkitVersion", ""),
            motd=server_data.get("motd", ""),
            online_players=server_data.get("onlinePlayers", 0),
            max_players=server_data.get("maxPlayers", 0),
            tps=server_data.get("tps", 20.0),
            uptime_seconds=server_data.get("uptimeSeconds", 0),
            worlds=server_data.get("worlds", []),
            difficulty=server_data.get("difficulty", "PEACEFUL"),
            gamemode=server_data.get("gamemode", "SURVIVAL"),
        )

    # ── Command fallback（根命名空间，保留） ────────────────────

    def execute_command(self, command: str) -> ActionResult:
        """Execute a Minecraft command via the fallback endpoint."""
        data = self._request("POST", "/api/v1/command", {"command": command})
        return parse_action_result(data)

    def execute_batch(self, commands: List[str]) -> BatchResult:
        """Execute multiple Minecraft commands in a single HTTP round-trip."""
        data = self._request("POST", "/api/v1/commands", {"commands": commands})
        return parse_batch_result(data)

    # ── Lifecycle ───────────────────────────────────────────────

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._client.close()

    def __enter__(self) -> "BridgeClient":
        return self

    def __exit__(self, *args) -> None:
        self.close()