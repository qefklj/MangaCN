"""TaskManager 发布订阅 + SSE 端点测试。

V1.17.11 Part B：验证 subscribe/unsubscribe/_build_progress_snapshot/_notify
的线程安全与正确性，覆盖 asyncio 与 thread-safe 两类订阅者。

注：本文件混用同步测试与 asyncio 测试。asyncio 测试通过 _run_async helper
在子线程中运行协程，避免全量测试会话中 TestClient 残留的事件循环导致
«Cannot run the event loop while another loop is running» 冲突。子线程创建
独立事件循环，与主线程已运行的循环彻底隔离。
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import queue as thread_queue
from pathlib import Path
from typing import Awaitable, Callable
from unittest.mock import MagicMock

import pytest

from manga_translator.web.task_manager import TaskManager, TaskStatus


def _run_async(coro_factory: Callable[[], Awaitable]) -> None:
    """在子线程中运行协程，隔离事件循环。

    全量测试会话中，其他 TestClient 测试可能在主线程残留运行中的事件循环，
    导致 ``loop.run_until_complete`` 报 «Cannot run the event loop while
    another loop is running»。本 helper 在子线程用 ``asyncio.run`` 创建独立
    循环并立即关闭，与主线程循环彻底隔离；异常通过 future.result() 传播。
    """
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(asyncio.run, coro_factory())
        future.result()


@pytest.fixture
def task_manager():
    return TaskManager(max_workers=1)


# ---- Task 1: subscribe / unsubscribe / _build_progress_snapshot / _ensure_loop ----


def test_subscribe_unsubscribe(task_manager, tmp_path: Path):
    """subscribe 返回 asyncio.Queue 并加入订阅集；unsubscribe 移除。"""
    leaf = tmp_path / "project"

    async def _run():
        q = await task_manager.subscribe(leaf)
        assert leaf in task_manager._sse_hub._subscribers
        assert q in task_manager._sse_hub._subscribers[leaf]
        task_manager.unsubscribe(leaf, q)
        assert leaf not in task_manager._sse_hub._subscribers

    _run_async(_run)


def test_build_progress_snapshot_idle(task_manager, tmp_path: Path):
    """无任务时返回 task_status=idle 的快照。"""
    leaf = tmp_path / "project"
    snapshot = task_manager._build_progress_snapshot(leaf)
    assert snapshot["task_status"] == "idle"
    assert snapshot["current"] == 0
    assert snapshot["ratio"] == 0.0


def test_ensure_loop_captures_running_loop():
    """_ensure_loop 在事件循环线程捕获 loop 引用。"""
    tm = TaskManager(max_workers=1)

    async def _run():
        loop = tm._ensure_loop()
        assert loop is asyncio.get_running_loop()
        # 幂等：再次调用返回同一实例
        assert tm._ensure_loop() is loop

    _run_async(_run)
    assert tm._sse_hub._loop is not None


def test_notify_noop_when_no_loop_and_no_threadsafe_subs(task_manager, tmp_path: Path):
    """_loop=None 且无 thread-safe 订阅者时 _notify 不报错。"""
    tm = task_manager
    tm._notify(tmp_path / "nonexistent")  # 不应抛异常


# ---- Task 2: _notify 跨线程投递 + ProgressTracker callback ----


def test_notify_delivers_to_asyncio_subscriber(task_manager, tmp_path: Path):
    """_notify 通过 loop.call_soon_threadsafe 向 asyncio 订阅者投递快照。"""
    leaf = tmp_path / "project"

    async def _run():
        task_manager._ensure_loop()
        q = await task_manager.subscribe(leaf)
        with task_manager._lock:
            task_manager._tasks[leaf] = TaskStatus(
                leaf=leaf, status="running", stage="translating"
            )
        task_manager._notify(leaf)
        # 让事件循环处理 call_soon_threadsafe 调度
        await asyncio.sleep(0.01)
        snapshot = q.get_nowait()
        assert snapshot["task_status"] == "running"
        assert snapshot["stage"] == "translating"

    _run_async(_run)


def test_notify_noop_without_subscribers(task_manager, tmp_path: Path):
    """无订阅者时 _notify 不报错（_loop 已捕获但订阅集空）。"""
    leaf = tmp_path / "project"

    async def _run():
        task_manager._ensure_loop()
        task_manager._notify(leaf)  # 不应抛异常

    _run_async(_run)


def test_progress_callback_triggers_notify(task_manager, tmp_path: Path):
    """ProgressTracker callback 注入后，update 触发 _notify。"""
    leaf = tmp_path / "project"
    task_manager._sse_hub._loop = MagicMock()  # mock loop 避免 call_soon_threadsafe 真实调度
    # 添加 mock asyncio 订阅者，让 _notify 走 call_soon_threadsafe 分支
    mock_queue = MagicMock()
    with task_manager._lock:
        task_manager._sse_hub._subscribers.setdefault(leaf, set()).add(mock_queue)

    from manga_translator.pipeline.utils import ProgressTracker

    tracker = ProgressTracker(callback=task_manager._make_progress_callback(leaf))
    status = TaskStatus(leaf=leaf, status="running")
    status.progress = tracker
    with task_manager._lock:
        task_manager._tasks[leaf] = status

    tracker.update(1, 3, "processing")

    # _notify 被调用，loop.call_soon_threadsafe 被调用（mock 验证）
    assert task_manager._sse_hub._loop.call_soon_threadsafe.called


# ---- Task 3: cancel 触发 _notify ----


def test_cancel_triggers_notify(task_manager, tmp_path: Path):
    """cancel() 内 status.status='cancelled' 后调用 _notify。"""
    leaf = tmp_path / "project"
    task_manager._sse_hub._loop = MagicMock()
    # 添加 mock asyncio 订阅者，让 _notify 走 call_soon_threadsafe 分支
    mock_queue = MagicMock()
    with task_manager._lock:
        task_manager._sse_hub._subscribers.setdefault(leaf, set()).add(mock_queue)

    status = TaskStatus(leaf=leaf, status="running")
    with task_manager._lock:
        task_manager._tasks[leaf] = status

    task_manager.cancel(leaf)

    assert status.status == "cancelled"
    # _notify 被调用（通过 loop.call_soon_threadsafe 调用验证）
    assert task_manager._sse_hub._loop.call_soon_threadsafe.called


# ---- Task 4: thread-safe 订阅 API ----


def test_subscribe_threadsafe_returns_thread_safe_queue(task_manager, tmp_path: Path):
    """subscribe_threadsafe 返回 queue.Queue（thread-safe）。"""
    leaf = tmp_path / "project"
    q = task_manager.subscribe_threadsafe(leaf)
    assert isinstance(q, thread_queue.Queue)
    assert leaf in task_manager._sse_hub._threadsafe_subscribers
    assert q in task_manager._sse_hub._threadsafe_subscribers[leaf]

def test_unsubscribe_threadsafe_removes_queue(task_manager, tmp_path: Path):
    """unsubscribe_threadsafe 移除订阅。"""
    leaf = tmp_path / "project"
    q = task_manager.subscribe_threadsafe(leaf)
    task_manager.unsubscribe_threadsafe(leaf, q)
    assert leaf not in task_manager._sse_hub._threadsafe_subscribers


def test_notify_delivers_to_threadsafe_subscriber(task_manager, tmp_path: Path):
    """_notify 向 thread-safe 订阅者直接 put 快照。"""
    leaf = tmp_path / "project"
    q = task_manager.subscribe_threadsafe(leaf)

    with task_manager._lock:
        task_manager._tasks[leaf] = TaskStatus(
            leaf=leaf, status="running", stage="embedding"
        )

    task_manager._notify(leaf)  # _loop=None 但有 thread-safe 订阅者

    snapshot = q.get_nowait()
    assert snapshot["task_status"] == "running"
    assert snapshot["stage"] == "embedding"


# ---- Task 5: clear_status 哨兵 + is_leaf_cleared ----


def test_clear_status_sends_sentinel_to_asyncio_subscriber(task_manager, tmp_path: Path):
    """clear_status 向 asyncio 订阅者投递 None 哨兵。"""
    leaf = tmp_path / "project"

    async def _run():
        task_manager._ensure_loop()
        q = await task_manager.subscribe(leaf)
        with task_manager._lock:
            task_manager._tasks[leaf] = TaskStatus(leaf=leaf, status="running")
        task_manager.clear_status(leaf)
        await asyncio.sleep(0.01)  # 让 call_soon_threadsafe 调度
        sentinel = q.get_nowait()
        assert sentinel is None
        assert leaf not in task_manager._sse_hub._subscribers
        assert leaf not in task_manager._tasks

    _run_async(_run)


def test_clear_status_sends_sentinel_to_threadsafe_subscriber(task_manager, tmp_path: Path):
    """clear_status 向 thread-safe 订阅者投递 None 哨兵。"""
    leaf = tmp_path / "project"
    q = task_manager.subscribe_threadsafe(leaf)
    with task_manager._lock:
        task_manager._tasks[leaf] = TaskStatus(leaf=leaf, status="running")
    task_manager.clear_status(leaf)
    sentinel = q.get_nowait()
    assert sentinel is None
    assert leaf not in task_manager._sse_hub._threadsafe_subscribers


def test_is_leaf_cleared(task_manager, tmp_path: Path):
    """is_leaf_cleared 返回 leaf 是否在 _tasks 中。"""
    leaf = tmp_path / "project"
    assert task_manager.is_leaf_cleared(leaf) is True
    with task_manager._lock:
        task_manager._tasks[leaf] = TaskStatus(leaf=leaf, status="running")
    assert task_manager.is_leaf_cleared(leaf) is False


# ---- Task 6: SSE 端点集成测试 ----


def test_sse_endpoint_returns_initial_snapshot(tmp_path: Path):
    """SSE 端点建立连接后先推一次当前快照（task_status=idle）。"""
    import json as json_module

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from manga_translator.web.routes.projects_lifecycle import router

    # 构造最小 app：绕过 validate_leaf 的 root 检查
    leaf_dir = tmp_path / "ch1"
    leaf_dir.mkdir()
    (leaf_dir / ".manga_translator").mkdir()

    app = FastAPI()
    tm = TaskManager(max_workers=1)
    app.state.task_manager = tm
    app.state.root = tmp_path
    app.include_router(router)

    # 用 dependency_overrides 绕过 get_root / validate_leaf
    from manga_translator.web.deps import get_root, get_task_manager, validate_leaf

    app.dependency_overrides[get_root] = lambda: tmp_path
    app.dependency_overrides[get_task_manager] = lambda: tm
    app.dependency_overrides[validate_leaf] = lambda: leaf_dir

    with TestClient(app) as client:
        with client.stream("GET", "/api/projects/ch1/events") as resp:
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/event-stream")
            # 读取第一行（初始快照）
            lines = []
            for line in resp.iter_lines():
                lines.append(line)
                if line.startswith("data: "):
                    data = json_module.loads(line[len("data: "):])
                    assert data["task_status"] == "idle"
                    break


def test_get_progress_uses_build_progress_snapshot(tmp_path: Path):
    """get_progress 端点复用 _build_progress_snapshot，返回结构一致。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from manga_translator.web.routes.projects_lifecycle import router

    leaf_dir = tmp_path / "ch2"
    leaf_dir.mkdir()
    (leaf_dir / ".manga_translator").mkdir()

    app = FastAPI()
    tm = TaskManager(max_workers=1)
    app.state.task_manager = tm
    app.state.root = tmp_path
    app.include_router(router)

    from manga_translator.web.deps import get_root, get_task_manager, validate_leaf

    app.dependency_overrides[get_root] = lambda: tmp_path
    app.dependency_overrides[get_task_manager] = lambda: tm
    app.dependency_overrides[validate_leaf] = lambda: leaf_dir

    with TestClient(app) as client:
        resp = client.get("/api/projects/ch2/progress")
        assert resp.status_code == 200
        data = resp.json()
        assert data["task_status"] == "idle"
        assert data["current"] == 0
        assert data["ratio"] == 0.0


# ---- Task 7: BatchTaskManager 事件订阅 + 批量 SSE 端点 ----


def test_batch_sse_endpoint_returns_initial_snapshot(tmp_path: Path):
    """批量 SSE 端点建立连接后先推一次当前 BatchStatus 快照。

    用终态批量验证：避免 pending 批量导致 SSE 无限循环、TestClient 无法早退。
    """
    import json as json_module

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from manga_translator.web.batch_task_manager import BatchTaskManager
    from manga_translator.web.routes.projects_batch import router
    from manga_translator.web.schemas import BatchStatus, LeafBatchStatus

    app = FastAPI()
    tm = TaskManager(max_workers=1)
    btm = BatchTaskManager(tm, max_workers=1)
    app.state.task_manager = tm
    app.state.batch_task_manager = btm
    app.include_router(router)

    # 用终态批量（finished=True）验证初始快照内容，避免无限循环
    batch_id = "test_batch_snapshot"
    btm._batches[batch_id] = BatchStatus(
        batch_id=batch_id,
        total=2,
        done=1,
        failed=1,
        finished=True,
        leaf_statuses={
            "ch1": LeafBatchStatus(leaf="ch1", status="done"),
            "ch2": LeafBatchStatus(leaf="ch2", status="failed", error="mock error"),
        },
    )

    with TestClient(app) as client:
        with client.stream("GET", f"/api/projects/batch/{batch_id}/events") as resp:
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/event-stream")
            for line in resp.iter_lines():
                if line.startswith("data: "):
                    data = json_module.loads(line[len("data: "):])
                    assert data["batch_id"] == batch_id
                    assert data["total"] == 2
                    assert data["done"] == 1
                    assert data["failed"] == 1
                    break
    tm.shutdown()
    btm.shutdown()


def test_batch_sse_endpoint_returns_error_for_nonexistent_batch(tmp_path: Path):
    """批量 SSE 端点对不存在的 batch_id 推送 error 事件后退出。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from manga_translator.web.batch_task_manager import BatchTaskManager
    from manga_translator.web.routes.projects_batch import router

    app = FastAPI()
    tm = TaskManager(max_workers=1)
    btm = BatchTaskManager(tm, max_workers=1)
    app.state.task_manager = tm
    app.state.batch_task_manager = btm
    app.include_router(router)

    with TestClient(app) as client:
        with client.stream("GET", "/api/projects/batch/nonexistent/events") as resp:
            assert resp.status_code == 200
            found_error = False
            for line in resp.iter_lines():
                if line.startswith("event: error"):
                    found_error = True
                    break
            assert found_error
    tm.shutdown()
    btm.shutdown()


def test_batch_sse_endpoint_exits_on_terminal_state(tmp_path: Path):
    """批量 SSE 端点在 batch 完成后推送终态快照并退出。"""
    import json as json_module

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from manga_translator.web.batch_task_manager import BatchTaskManager
    from manga_translator.web.routes.projects_batch import router
    from manga_translator.web.schemas import BatchStatus, LeafBatchStatus

    app = FastAPI()
    tm = TaskManager(max_workers=1)
    btm = BatchTaskManager(tm, max_workers=1)
    app.state.task_manager = tm
    app.state.batch_task_manager = btm
    app.include_router(router)

    # 构造已完成的 batch（finished=True）
    batch_id = "test_batch_terminal"
    btm._batches[batch_id] = BatchStatus(
        batch_id=batch_id,
        total=1,
        done=1,
        finished=True,
        leaf_statuses={
            "ch1": LeafBatchStatus(leaf="ch1", status="done"),
        },
    )

    with TestClient(app) as client:
        with client.stream("GET", f"/api/projects/batch/{batch_id}/events") as resp:
            assert resp.status_code == 200
            received_terminal = False
            for line in resp.iter_lines():
                if line.startswith("data: "):
                    data = json_module.loads(line[len("data: "):])
                    if data["done"] + data["failed"] >= data["total"]:
                        received_terminal = True
                        break
            assert received_terminal
    tm.shutdown()
    btm.shutdown()
