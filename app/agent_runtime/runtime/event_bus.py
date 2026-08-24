"""EventBus — 跨线程事件广播，桥接同步 agent 线程和异步 SSE 端点。

架构：
    agent.run() 线程（sync）          SSE 连接线程（asyncio）
        │                                  │
        │ on_progress(msg)                 │ subscribe(task_id)
        ↓                                  ↓
    EventBus.publish(task_id, event) ←─── asyncio.Queue
        │                                  │
        ├─→ Repository.append_event()      │
        │   (持久化到 task_events 表)       │
        │                                  │
        └─→ loop.call_soon_threadsafe ────→│ yield SSE event
            (跨线程安全投递)

线程安全：
- publish() 从 sync 线程调用，用 loop.call_soon_threadsafe 投递到 event loop
- subscribe()/unsubscribe() 从 async 线程调用，用 _lock 保护订阅者列表
- 每个 subscriber 持有独立的 asyncio.Queue，互不影响

背压策略：
- asyncio.Queue maxsize=1000
- 满时丢弃最旧事件（保最新），通过 get_nowait+put_nowait 实现
- 丢弃时记录 warning（不阻塞 publisher）

事件格式（统一）：
    {
        "seq": int,          # 单调递增序列号（来自 Repository.append_event）
        "timestamp": float,  # Unix 时间戳
        "type": str,         # log/subgoal_start/subgoal_status/tool_call/...
        "message": str,      # 可读消息（type=log 时）
        "payload": dict,     # 结构化数据（type=tool_call 等时）
    }
"""

import asyncio
import threading
from typing import Any, Dict, List, Tuple


# 单个订阅者的队列上限（超过则丢弃旧事件）
_SUBSCRIBER_QUEUE_MAX = 1000


class EventBus:
    """跨线程事件广播总线。

    Usage:
        bus = EventBus()

        # SSE 端点（async）
        async def task_stream(task_id):
            q = bus.subscribe(task_id)
            try:
                while True:
                    event = await q.get()
                    if event.get("type") == "close":
                        break
                    yield event
            finally:
                bus.unsubscribe(task_id, q)

        # agent 线程（sync）
        bus.publish(task_id, {"seq": 1, "type": "log", "message": "开始执行"})
    """

    def __init__(self):
        # task_id → [(asyncio.Queue, event_loop), ...]
        self._subscribers: Dict[str, List[Tuple[asyncio.Queue, asyncio.AbstractEventLoop]]] = {}
        self._lock = threading.Lock()

    def subscribe(self, task_id: str) -> asyncio.Queue:
        """SSE 端点调用，返回 asyncio.Queue 订阅指定任务的事件。

        必须在 asyncio 事件循环中调用（使用 get_running_loop）。

        Args:
            task_id: 任务 ID

        Returns:
            asyncio.Queue，事件通过 put 投递，consumer 通过 await get 消费
        """
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue(maxsize=_SUBSCRIBER_QUEUE_MAX)
        with self._lock:
            self._subscribers.setdefault(task_id, []).append((q, loop))
        return q

    def unsubscribe(self, task_id: str, q: asyncio.Queue) -> None:
        """SSE 端点断开时调用，移除订阅者。"""
        with self._lock:
            if task_id in self._subscribers:
                self._subscribers[task_id] = [
                    (qq, l) for qq, l in self._subscribers[task_id] if qq is not q
                ]
                # 清理空列表，避免内存泄漏
                if not self._subscribers[task_id]:
                    del self._subscribers[task_id]

    def publish(self, task_id: str, event: Dict[str, Any]) -> None:
        """agent 线程调用，跨线程通知所有订阅者。

        使用 loop.call_soon_threadsafe 安全投递到 asyncio 事件循环。
        事件投递是尽力而为：队列满时丢弃旧事件保最新。

        Args:
            task_id: 任务 ID
            event: 事件字典（含 seq/type/message 等字段）
        """
        with self._lock:
            subscribers = list(self._subscribers.get(task_id, []))

        if not subscribers:
            return  # 无订阅者，无需投递

        for q, loop in subscribers:
            # 用闭包捕获 q 和 event，在 event loop 线程中执行
            def _safe_put(_q: asyncio.Queue = q, _event: Dict[str, Any] = event) -> None:
                try:
                    _q.put_nowait(_event)
                except asyncio.QueueFull:
                    # 队列满：丢弃最旧事件，腾出空间投递最新
                    try:
                        _q.get_nowait()
                        _q.put_nowait(_event)
                    except (asyncio.QueueEmpty, asyncio.QueueFull):
                        # 极端情况：丢弃事件，不阻塞 publisher
                        pass

            try:
                loop.call_soon_threadsafe(_safe_put)
            except RuntimeError:
                # event loop 已关闭（SSE 连接断开未清理）
                # 静默忽略，unsubscribe 会在 finally 中清理
                pass

    def subscriber_count(self, task_id: str) -> int:
        """返回指定任务的订阅者数量（调试/监控用）。"""
        with self._lock:
            return len(self._subscribers.get(task_id, []))

    def total_subscribers(self) -> int:
        """返回所有任务的订阅者总数。"""
        with self._lock:
            return sum(len(subs) for subs in self._subscribers.values())

    def clear(self) -> None:
        """清空所有订阅者（进程退出时调用）。"""
        with self._lock:
            self._subscribers.clear()


# ── 全局单例 ──────────────────────────────────────────────────────

_bus: EventBus = EventBus()


def get_event_bus() -> EventBus:
    """获取全局 EventBus 单例。"""
    return _bus
