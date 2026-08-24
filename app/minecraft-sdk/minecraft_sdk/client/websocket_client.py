"""WebSocket client for receiving real-time Minecraft events.

Uses the websocket-client library to connect to the AIWorldBridge
WebSocket server and receive event broadcasts.

Usage:
    client = EventClient("localhost", 8081, token="abc123")
    client.on("player_join", lambda e: print(f"{e.data['name']} joined"))
    client.start()
    # ... events arrive in background thread ...
    client.stop()
"""

import json
import threading
import time
from collections import defaultdict, deque
from typing import Any, Callable, Dict, List, Optional

try:
    from websocket import WebSocketApp
except ImportError:
    raise ImportError(
        "websocket-client is required for EventClient. "
        "Install it with: pip install websocket-client"
    )

from ..events import EventMessage


class EventClient:
    """WebSocket client for receiving real-time Minecraft events.

    Features:
    - Callback-based event handling (on specific type or on any)
    - Auto-reconnection with exponential backoff
    - Background thread for non-blocking operation
    - Context manager support

    Example:
        ec = EventClient("localhost", 8081, token="abc123")

        @ec.on("player_join")
        def on_join(event):
            print(f"Welcome {event.data['name']}!")

        ec.start()
        # Keep running...
        ec.stop()
    """

    def __init__(
        self,
        host: str = "localhost",
        port: int = 8081,
        token: str = "",
        reconnect: bool = True,
        reconnect_interval: float = 1.0,
        max_reconnect_interval: float = 30.0,
    ):
        self.host = host
        self.port = port
        self.token = token
        self.ws_url = f"ws://{host}:{port}/?token={token}"

        self.reconnect = reconnect
        self.reconnect_interval = reconnect_interval
        self.max_reconnect_interval = max_reconnect_interval
        self._current_reconnect_interval = reconnect_interval

        self._callbacks: Dict[str, List[Callable[[EventMessage], None]]] = defaultdict(list)
        self._catch_all_callbacks: List[Callable[[EventMessage], None]] = []
        # 连接状态变更回调：(connected: bool, code: str, message: str) -> None
        self._connection_callbacks: List[Callable[[bool, str, str], None]] = []

        self._ws: Optional[WebSocketApp] = None
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self._stop_event = threading.Event()  # 用于可中断等待（替代 time.sleep）
        self._callback_lock = threading.Lock()

        # P0-1：per-type 有界缓冲，解决「事件先于 wait_for 注册回调抵达即丢失」的
        # 竞态。_on_message 先入缓冲再派发；wait_for 注册回调后先扫缓冲再阻塞等待。
        self._event_buffer_lock = threading.Lock()
        self._event_buffers: Dict[str, deque] = defaultdict(lambda: deque(maxlen=64))

        # 连接状态缓存（线程安全）
        self._state_lock = threading.Lock()
        self._connected = False
        self._last_state_code = "DISCONNECTED"   # DISCONNECTED / CONNECTED / ERROR / RECONNECTING
        self._last_state_message = "未启动"
        self._last_state_ts: float = 0.0

    # ── Callback Registration ──────────────────────────────────

    def on(self, event_type: str):
        """Decorator to register a callback for a specific event type.

        Args:
            event_type: Event type string (e.g., "player_join", "block_break")
                        Use EventTypes constants for type safety.

        Example:
            @client.on(EventTypes.PLAYER_CHAT)
            def on_chat(event):
                print(f"{event.data['name']}: {event.data['message']}")
        """
        def decorator(func: Callable[[EventMessage], None]):
            with self._callback_lock:
                self._callbacks[event_type].append(func)
            return func
        return decorator

    def on_any(self, func: Callable[[EventMessage], None]) -> Callable[[EventMessage], None]:
        """Register a callback that fires for every event type.

        Args:
            func: Callback function receiving an EventMessage

        Example:
            client.on_any(lambda e: print(f"[{e.type}] at {e.timestamp}"))
        """
        with self._callback_lock:
            self._catch_all_callbacks.append(func)
        return func

    def on_connection(self, func: Callable[[bool, str, str], None]) -> Callable[[bool, str, str], None]:
        """Register a callback for WebSocket 连接状态变更。

        回调签名: (connected: bool, code: str, message: str) -> None
            connected: 当前是否处于已连接状态
            code:    DISCONNECTED / CONNECTED / ERROR / RECONNECTING
            message: 人类可读描述
        """
        with self._callback_lock:
            self._connection_callbacks.append(func)
        return func

    def connection_state(self) -> Dict[str, Any]:
        """返回当前 EventClient 连接状态快照（线程安全）。"""
        with self._state_lock:
            return {
                "connected": self._connected,
                "code": self._last_state_code,
                "message": self._last_state_message,
                "changed_at": self._last_state_ts,
                "host": self.host,
                "port": self.port,
            }

    def _notify_connection(self, connected: bool, code: str, message: str) -> None:
        """更新状态缓存并通知订阅者。"""
        ts = time.time()
        with self._state_lock:
            self._connected = connected
            self._last_state_code = code
            self._last_state_message = message
            self._last_state_ts = ts

        with self._callback_lock:
            callbacks = list(self._connection_callbacks)
        for cb in callbacks:
            try:
                cb(connected, code, message)
            except Exception as e:
                print(f"[EventClient] connection callback error: {e}")

    # ── Lifecycle ──────────────────────────────────────────────

    def start(self) -> None:
        """Start the WebSocket connection in a background thread.

        This method is non-blocking. Events are dispatched to callbacks
        from the background thread. Call stop() to disconnect.
        """
        if self._running:
            return

        self._running = True
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the WebSocket connection and the background thread."""
        self._running = False
        self._stop_event.set()  # 立即唤醒 _schedule_reconnect 中的 wait()
        if self._ws:
            try:
                self._ws.close()
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def close(self) -> None:
        """Alias for stop()."""
        self.stop()

    def __enter__(self) -> "EventClient":
        self.start()
        return self

    def __exit__(self, *args) -> None:
        self.stop()

    # ── Internal ───────────────────────────────────────────────

    def _run(self) -> None:
        """Internal: create and run the WebSocketApp."""
        self._ws = WebSocketApp(
            self.ws_url,
            on_open=self._on_open,
            on_message=self._on_message,
            on_error=self._on_error,
            on_close=self._on_close,
        )
        try:
            self._ws.run_forever()
        except Exception as e:
            if self._running:
                print(f"[EventClient] WebSocket error: {e}")
                self._schedule_reconnect()

    def _on_open(self, ws) -> None:
        """Called when the WebSocket connection is established."""
        self._current_reconnect_interval = self.reconnect_interval
        print(f"[EventClient] Connected to {self.host}:{self.port}")
        self._notify_connection(True, "CONNECTED", f"Connected to {self.host}:{self.port}")

    def _on_message(self, ws, message: str) -> None:
        """Called when a message is received. Parses JSON and dispatches to callbacks."""
        try:
            data = json.loads(message)
            event = EventMessage(
                type=data.get("type", ""),
                timestamp=data.get("timestamp", 0),
                data=data.get("data", {}),
            )

            # P0-1：先入有界缓冲，再派发回调，确保 wait_for 能回放「注册前已抵达」的事件
            with self._event_buffer_lock:
                self._event_buffers[event.type].append(event)

            # 统一锁读取回调列表快照，避免遍历时被修改（规范1）
            with self._callback_lock:
                catch_all = list(self._catch_all_callbacks)
                specific = list(self._callbacks.get(event.type, []))
                all_types = list(self._callbacks.get("*", []))

            for cb in catch_all + specific + all_types:
                try:
                    cb(event)
                except Exception as e:
                    print(f"[EventClient] Callback error: {e}")

        except json.JSONDecodeError as e:
            print(f"[EventClient] Failed to parse message: {e}")
        except Exception as e:
            print(f"[EventClient] Error handling message: {e}")

    # ── Synchronous Wait（规范1：动态任务效果验证）──────────────

    def wait_for(
        self,
        event_type: str,
        timeout: float = 10.0,
        predicate: Optional[Callable[[EventMessage], bool]] = None,
        abort_check: Optional[Callable[[], bool]] = None,
    ) -> Optional[EventMessage]:
        """同步等待指定事件（用于动态任务效果验证）。

        注册一次性回调，在指定事件类型抵达且 predicate 通过时解除阻塞。
        finally 强制清理回调，杜绝僵尸回调内存泄漏。

        Args:
            event_type: 要等待的事件类型字符串
            timeout: 最长等待秒数
            predicate: 可选的精细化校验函数，返回 True 才算命中
            abort_check: 可选的中断检查函数（P0-3），返回 True 时立即中断阻塞并返回 None

        Returns:
            命中的 EventMessage，超时或 abort_check 命中时返回 None
        """
        event_done = threading.Event()
        result_holder: List[Optional[EventMessage]] = [None]

        def callback(msg: EventMessage):
            if predicate is None or predicate(msg):
                result_holder[0] = msg
                event_done.set()

        with self._callback_lock:
            self._callbacks[event_type].append(callback)

        try:
            # P0-1：先扫缓冲回放「注册前已抵达」的事件，命中即返回，避免假超时
            with self._event_buffer_lock:
                buffered = list(self._event_buffers[event_type])
            for buffered_event in buffered:
                if predicate is None or predicate(buffered_event):
                    result_holder[0] = buffered_event
                    return result_holder[0]

            if abort_check is None:
                triggered = event_done.wait(timeout=timeout)
                if not triggered:
                    print(f"[EventClient] wait_for('{event_type}') 超时 {timeout}s")
                return result_holder[0] if triggered else None

            # P0-3：切片轮询，取消信号到达即中断阻塞（避免取消延迟达整个 timeout）
            deadline = time.monotonic() + timeout
            while True:
                if abort_check():
                    return None
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    print(f"[EventClient] wait_for('{event_type}') 超时 {timeout}s")
                    return None
                if event_done.wait(timeout=min(remaining, 0.1)):
                    return result_holder[0]
        finally:
            with self._callback_lock:
                cb_list = self._callbacks.get(event_type, [])
                if callback in cb_list:
                    cb_list.remove(callback)

    def _on_error(self, ws, error) -> None:
        """Called when a WebSocket error occurs."""
        print(f"[EventClient] WebSocket error: {error}")
        self._notify_connection(False, "ERROR", f"WebSocket error: {error}")

    def _on_close(self, ws, close_status_code, close_msg) -> None:
        """Called when the WebSocket connection is closed."""
        print(f"[EventClient] Disconnected (code={close_status_code})")
        self._notify_connection(
            False,
            "DISCONNECTED",
            f"Disconnected (code={close_status_code}, msg={close_msg})",
        )
        if self._running and self.reconnect:
            self._schedule_reconnect()

    def _schedule_reconnect(self) -> None:
        """Schedule a reconnection attempt with exponential backoff."""
        if not self._running:
            return

        self._notify_connection(
            False,
            "RECONNECTING",
            f"Reconnecting in {self._current_reconnect_interval:.1f}s...",
        )
        print(f"[EventClient] Reconnecting in {self._current_reconnect_interval:.1f}s...")
        # 可中断等待：stop() 调用 _stop_event.set() 时立即唤醒，不卡 join
        self._stop_event.wait(self._current_reconnect_interval)
        if not self._running:
            return

        # Exponential backoff
        self._current_reconnect_interval = min(
            self._current_reconnect_interval * 2,
            self.max_reconnect_interval,
        )

        if self._running:
            self._run()