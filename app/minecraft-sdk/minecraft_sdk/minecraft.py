"""Top-level entry point for the Minecraft SDK.

Provides convenient connect() and event_client() factory functions.
"""

from .client.http_client import BridgeClient
from .client.websocket_client import EventClient


def connect(
    host: str = "localhost",
    port: int = 8080,
    token: str = "",
    timeout: float = 10.0,
) -> BridgeClient:
    """Create a connection to the AIWorldBridge Paper plugin.

    Args:
        host: Bridge host address (default: localhost)
        port: Bridge HTTP port (default: 8080)
        token: Authentication token (default: empty, uses IP whitelist)
        timeout: Request timeout in seconds (default: 10.0)

    Returns:
        BridgeClient instance ready for use

    Example:
        client = connect("localhost", 8080)
        status = client.status()
        print(f"Server: {status.version}, Players: {status.online_players}")
        client.close()
    """
    return BridgeClient(
        base_url=f"http://{host}:{port}",
        token=token,
        timeout=timeout,
    )


def event_client(
    host: str = "localhost",
    port: int = 8081,
    token: str = "",
) -> EventClient:
    """Create an EventClient for real-time Minecraft events.

    Args:
        host: Bridge host address (default: localhost)
        port: WebSocket port (default: 8081)
        token: Authentication token

    Returns:
        EventClient instance ready for use

    Example:
        ec = event_client("localhost", 8081, token="abc123")
        ec.on("player_join", lambda e: print(f"{e.data['name']} joined"))
        ec.start()
        # ... events arrive ...
        ec.stop()
    """
    return EventClient(host=host, port=port, token=token)