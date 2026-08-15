"""SSE 发布订阅中心。

2.3.15 L3：自 web/task_manager.py 拆分，存放双通道 SSE 订阅管理逻辑。

支持两种订阅方式：
- asyncio.Queue：供 SSE 端点（事件循环线程）使用
- thread_queue.Queue：供 BatchTaskManager 子线程订阅使用
"""
from __future__ import annotations

import asyncio
import queue as thread_queue
import logging
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class SSEHub:
    """SSE 事件发布订阅中心。

    维护按 leaf 分组的订阅者集合，支持跨线程安全的事件推送。
    分离为独立模块后职责清晰：TaskManager 专注任务生命周期，
    SSEHub 专注订阅管理与事件分发。
    """

    def __init__(self):
        self._lock = threading.Lock()
        # V1.17.11：SSE 发布订阅
        # asyncio 订阅者供 SSE 端点（事件循环线程），
        # thread-safe 订阅者供 BatchTaskManager 子线程
        self._subscribers: dict[Path, set[asyncio.Queue]] = {}
        self._threadsafe_subscribers: dict[Path, set[thread_queue.Queue]] = {}
        self._loop: asyncio.AbstractEventLoop | None = (
            None  # 延迟捕获，首个 SSE 端点调用时填充
        )
        # V2.1.7.3：日志 SSE 订阅（事件驱动，替代轮询 run.log）
        self._log_subscribers: dict[Path, set[asyncio.Queue]] = {}

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        """延迟捕获事件循环引用。

        TaskManager 在 create_app 同步上下文实例化（无运行中事件循环），
        故在首个 SSE 端点调用时通过 asyncio.get_running_loop() 捕获。
        仅可在 async 端点调用；子线程 _notify 通过 self._loop is None 短路。
        """
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
        return self._loop

    async def subscribe(self, leaf: Path) -> asyncio.Queue:
        """订阅指定项目的状态事件，返回 asyncio.Queue（供 SSE 端点使用）。"""
        q: asyncio.Queue = asyncio.Queue()
        with self._lock:
            self._subscribers.setdefault(leaf, set()).add(q)
        return q

    def unsubscribe(self, leaf: Path, q: asyncio.Queue) -> None:
        """取消 asyncio 订阅。"""
        with self._lock:
            subs = self._subscribers.get(leaf)
            if subs:
                subs.discard(q)
                if not subs:
                    del self._subscribers[leaf]

    def subscribe_threadsafe(self, leaf: Path) -> thread_queue.Queue:
        """子线程订阅专用：返回 thread-safe queue，_notify 时直接 put。"""
        q: thread_queue.Queue = thread_queue.Queue()
        with self._lock:
            self._threadsafe_subscribers.setdefault(leaf, set()).add(q)
        return q

    def unsubscribe_threadsafe(self, leaf: Path, q: thread_queue.Queue) -> None:
        """子线程取消订阅。"""
        with self._lock:
            subs = self._threadsafe_subscribers.get(leaf)
            if subs:
                subs.discard(q)
                if not subs:
                    del self._threadsafe_subscribers[leaf]

    # ---- 日志 SSE 订阅 ----

    async def subscribe_logs(self, leaf: Path) -> asyncio.Queue:
        """订阅指定项目的日志事件，返回 asyncio.Queue（供日志 SSE 端点使用）。

        LogSSEHandler 在工作线程 emit 日志时，通过 _notify_logs 将格式化消息
        投递到订阅者的 queue。SSE 端点从 queue 读取并推送给前端。
        """
        self._ensure_loop()
        q: asyncio.Queue = asyncio.Queue()
        with self._lock:
            self._log_subscribers.setdefault(leaf, set()).add(q)
        return q

    def unsubscribe_logs(self, leaf: Path, q: asyncio.Queue) -> None:
        """取消日志订阅。SSE 端点断开时调用。"""
        with self._lock:
            subs = self._log_subscribers.get(leaf)
            if subs:
                subs.discard(q)
                if not subs:
                    del self._log_subscribers[leaf]

    def _notify_logs(self, leaf: Path, formatted_msg: str) -> None:
        """向日志订阅者推送一条格式化日志消息。

        通过 loop.call_soon_threadsafe 投递到事件循环线程（跨线程安全）。
        工作线程的 LogSSEHandler.emit 调用此方法。无订阅者时 no-op。
        """
        if self._loop is None:
            return
        with self._lock:
            subs = list(self._log_subscribers.get(leaf, ()))
        if not subs:
            return
        for q in subs:
            self._loop.call_soon_threadsafe(q.put_nowait, formatted_msg)

    def _notify(
        self,
        leaf: Path,
        snapshot: dict[str, Any],
    ) -> None:
        """向订阅者推送当前快照。

        asyncio 订阅者通过 loop.call_soon_threadsafe 投递（跨线程安全）；
        thread-safe 订阅者直接 queue.put（put 本身线程安全）。
        无订阅者时 no-op。锁外读 project 避免 IO 持锁。
        """
        if self._loop is None and not self._threadsafe_subscribers:
            return
        with self._lock:
            async_subs = list(self._subscribers.get(leaf, ()))
            ts_subs = list(self._threadsafe_subscribers.get(leaf, ()))
        if not async_subs and not ts_subs:
            return
        # thread-safe queue 直接 put（put 本身线程安全，无需跨线程调度）
        for q in ts_subs:
            q.put(snapshot)
        # asyncio.Queue 通过 loop.call_soon_threadsafe 投递到事件循环线程
        if self._loop is not None and async_subs:
            for q in async_subs:
                self._loop.call_soon_threadsafe(q.put_nowait, snapshot)

    def clear_status(self, leaf: Path) -> None:
        """清理指定项目的所有订阅者。

        清理任务状态时调用，向所有订阅者投递 None 哨兵让其退出。
        """
        with self._lock:
            async_subs = self._subscribers.pop(leaf, set())
            ts_subs = self._threadsafe_subscribers.pop(leaf, set())
            log_subs = self._log_subscribers.pop(leaf, set())
        # 锁外投递哨兵（put/put_nowait 不需锁）
        for q in async_subs:
            if self._loop is not None:
                self._loop.call_soon_threadsafe(q.put_nowait, None)
        for q in ts_subs:
            q.put(None)
        for q in log_subs:
            if self._loop is not None:
                self._loop.call_soon_threadsafe(q.put_nowait, None)
