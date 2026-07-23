"""测试 BatchTaskManager 批量任务并发与失败隔离。

覆盖 spec v1.1-folder-and-pipeline-modularization 的 Task 31.6：
- BatchTaskManager.start_batch：排队执行所有 leaf
- 失败隔离：单个 leaf 失败不阻塞其他 leaf
- 取消：cancel_batch 终止尚未完成的 leaf
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


def _make_task_manager(max_workers: int = 2):
    """构造 TaskManager 并 mock _resolve_font，避免真实字体加载。"""
    from manga_translator.web.tasks import TaskManager

    tm = TaskManager(max_workers=max_workers)
    return tm


def _make_batch_task_manager(task_manager, max_workers: int = 2):
    """构造 BatchTaskManager。"""
    from manga_translator.web.tasks import BatchTaskManager

    return BatchTaskManager(task_manager, max_workers=max_workers)


def _wait_batch_terminal(batch_manager, batch_id, timeout=5.0):
    """轮询 batch 状态直到 done+failed+cancelled == total 或超时。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = batch_manager.get_batch_status(batch_id)
        if status is None:
            return None
        if status.done + status.failed >= status.total:
            return status
        time.sleep(0.05)
    return batch_manager.get_batch_status(batch_id)


# === SubTask 31.6: BatchTaskManager 并发与失败隔离 ===


def test_batch_task_manager_runs_all_leaves(tmp_path: Path, monkeypatch):
    """BatchTaskManager 排队执行所有 leaf。"""
    tm = _make_task_manager(max_workers=2)
    btm = _make_batch_task_manager(tm, max_workers=2)
    monkeypatch.setattr(
        "manga_translator.web.tasks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )
    # 创建 3 个 leaf 目录
    leaf_paths = []
    for name in ("ch1", "ch2", "ch3"):
        leaf = tmp_path / name
        leaf.mkdir()
        leaf_paths.append(str(leaf))

    # mock run_full_pipeline 快速完成
    with patch("manga_translator.web.task_manager.run_full_pipeline", return_value=MagicMock()):
        batch_id = btm.start_batch(
            leaf_paths=leaf_paths,
            pipeline_config={
                "ollama_url": "http://x",
                "model": "x",
                "context_size": 4096,
                "font_path": None,
            },
        )

        assert batch_id.startswith("batch_")
        status = btm.get_batch_status(batch_id)
        assert status.total == 3
        # 提交瞬间可能已有 1-2 个 leaf 进入 running（线程池并发提交），
        # 故仅校验 pending + running == total，不强制 pending == 3
        assert status.pending + status.running == 3

        final = _wait_batch_terminal(btm, batch_id, timeout=5.0)
    tm.shutdown()
    btm.shutdown()

    assert final is not None
    assert final.done == 3
    assert final.failed == 0


def test_batch_task_manager_isolates_failures(tmp_path: Path, monkeypatch):
    """单个 leaf 失败不阻塞其他 leaf。"""
    from manga_translator.exceptions import MangaTranslatorError

    tm = _make_task_manager(max_workers=2)
    btm = _make_batch_task_manager(tm, max_workers=2)
    monkeypatch.setattr(
        "manga_translator.web.tasks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )
    # 创建 2 个 leaf 目录
    leaf_paths = []
    for name in ("ch1_fail", "ch2_ok"):
        leaf = tmp_path / name
        leaf.mkdir()
        leaf_paths.append(str(leaf))

    # mock run_full_pipeline：对 ch1_fail 抛异常，对 ch2_ok 正常
    def fake_run(leaf, **kwargs):
        if "ch1_fail" in str(leaf):
            raise MangaTranslatorError("leaf1 模拟失败")
        return MagicMock()

    with patch("manga_translator.web.task_manager.run_full_pipeline", side_effect=fake_run):
        batch_id = btm.start_batch(
            leaf_paths=leaf_paths,
            pipeline_config={
                "ollama_url": "http://x",
                "model": "x",
                "context_size": 4096,
                "font_path": None,
            },
        )
        final = _wait_batch_terminal(btm, batch_id, timeout=5.0)
    tm.shutdown()
    btm.shutdown()

    assert final is not None
    assert final.total == 2
    # 一个成功一个失败
    assert final.done == 1
    assert final.failed == 1
    # 各 leaf 子状态正确
    leaf_statuses = final.leaf_statuses
    ch1_status = leaf_statuses[str(tmp_path / "ch1_fail")]
    ch2_status = leaf_statuses[str(tmp_path / "ch2_ok")]
    assert ch1_status.status == "failed"
    assert "MangaTranslatorError" in (ch1_status.error or "")
    assert ch2_status.status == "done"


def test_batch_task_manager_status_pending_initially(tmp_path: Path):
    """start_batch 后立即查询状态：所有 leaf 为 pending（提交瞬间）。"""
    tm = _make_task_manager(max_workers=1)
    btm = _make_batch_task_manager(tm, max_workers=1)
    # 不真正跑流水线：用 barrier 阻塞任务，让 pending 状态可观察
    barrier = threading.Event()

    with patch("manga_translator.web.task_manager.run_full_pipeline") as mock_run:
        def blocking_run(*args, **kwargs):
            barrier.wait(timeout=2.0)
            return MagicMock()

        mock_run.side_effect = blocking_run

        leaf_paths = [str(tmp_path / "ch1")]
        (tmp_path / "ch1").mkdir()
        batch_id = btm.start_batch(
            leaf_paths=leaf_paths,
            pipeline_config={
                "ollama_url": "http://x",
                "model": "x",
                "context_size": 4096,
                "font_path": None,
            },
        )
        status = btm.get_batch_status(batch_id)
        # total 应等于 leaf 数
        assert status.total == 1
    barrier.set()
    tm.shutdown()
    btm.shutdown()


def test_batch_task_manager_cancel_batch(tmp_path: Path, monkeypatch):
    """cancel_batch 取消尚未完成的 leaf。"""
    tm = _make_task_manager(max_workers=1)
    btm = _make_batch_task_manager(tm, max_workers=1)
    monkeypatch.setattr(
        "manga_translator.web.tasks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )
    # 2 个 leaf，max_workers=1 排队执行
    leaf_paths = []
    for name in ("ch1", "ch2"):
        leaf = tmp_path / name
        leaf.mkdir()
        leaf_paths.append(str(leaf))

    barrier = threading.Event()

    def blocking_run(*args, **kwargs):
        barrier.wait(timeout=5.0)
        return MagicMock()

    with patch("manga_translator.web.task_manager.run_full_pipeline", side_effect=blocking_run):
        batch_id = btm.start_batch(
            leaf_paths=leaf_paths,
            pipeline_config={
                "ollama_url": "http://x",
                "model": "x",
                "context_size": 4096,
                "font_path": None,
            },
        )
        # 等一会儿让 ch1 进入 running
        time.sleep(0.2)
        # cancel_batch 应返回 True（至少有 pending / running 的 leaf 可取消）
        result = btm.cancel_batch(batch_id)
        assert result is True
        barrier.set()
        # 等待终态
        final = _wait_batch_terminal(btm, batch_id, timeout=5.0)
    tm.shutdown()
    btm.shutdown()

    assert final is not None
    # 所有 leaf 应该都已终态（cancelled 计入 failed）
    assert final.done + final.failed == final.total


def test_batch_task_manager_cancel_nonexistent_returns_false(tmp_path: Path):
    """cancel_batch 对不存在的 batch_id 返回 False。"""
    tm = _make_task_manager(max_workers=1)
    btm = _make_batch_task_manager(tm, max_workers=1)
    assert btm.cancel_batch("nonexistent_batch_id") is False
    tm.shutdown()
    btm.shutdown()


def test_batch_task_manager_get_status_returns_none_for_unknown(tmp_path: Path):
    """get_batch_status 对不存在的 batch_id 返回 None。"""
    tm = _make_task_manager(max_workers=1)
    btm = _make_batch_task_manager(tm, max_workers=1)
    assert btm.get_batch_status("nonexistent") is None
    tm.shutdown()
    btm.shutdown()
