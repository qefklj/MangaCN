"""TaskManager 单元测试。"""
from __future__ import annotations

from pathlib import Path

from manga_translator.web.tasks import TaskManager, TaskStatus


def test_clear_status_removes_existing_task():
    """clear_status 清理已存在的任务记录后 get_status 返回 idle 默认状态。"""
    tm = TaskManager(max_workers=1)
    leaf = Path("/tmp/fake_leaf")
    # 模拟已有任务记录：直接注入 _tasks
    tm._tasks[leaf] = TaskStatus(leaf=leaf, status="paused")

    tm.clear_status(leaf)

    status = tm.get_status(leaf)
    assert status.status == "idle"
    assert leaf not in tm._tasks


def test_clear_status_idempotent_for_missing_task():
    """clear_status 对不存在的任务记录不报错（幂等）。"""
    tm = TaskManager(max_workers=1)
    leaf = Path("/tmp/fake_leaf")

    # 不存在也不应抛错
    tm.clear_status(leaf)

    assert leaf not in tm._tasks


def test_task_status_stores_error_detail_on_failure():
    """V1.17：TaskStatus 失败时存储 error_detail（原始异常 message）。"""
    from pathlib import Path
    from manga_translator.web.tasks import TaskStatus
    status = TaskStatus(leaf=Path("/tmp/test"))
    status.status = "failed"
    status.error = "MangaTranslatorError: 上下文超限"
    status.error_detail = "context length exceeded: 4096 > 2048"
    assert status.error_detail == "context length exceeded: 4096 > 2048"
    assert status.status == "failed"


def test_task_status_error_detail_defaults_none():
    """V1.17：TaskStatus.error_detail 默认 None，向后兼容。"""
    from pathlib import Path
    from manga_translator.web.tasks import TaskStatus
    status = TaskStatus(leaf=Path("/tmp/test"))
    assert status.error_detail is None
