"""测试 BatchTaskManager 批量任务阶段串行与失败隔离。

V2.1.4：适配阶段串行+项目并发模型。
- 阶段串行：extract → translate → embed 依次执行
- 阶段内并发：多项目同阶段并发执行
- 失败隔离：单个 leaf 失败不阻塞其他 leaf
- 取消：cancel_batch 终止尚未完成的 leaf 并停止后续阶段

覆盖 spec v1.1-folder-and-pipeline-modularization 的 Task 31.6 +
V2.1.4 阶段串行重构。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


def _make_task_manager(max_workers: int = 2):
    """构造 TaskManager 并 mock resolve_font，避免真实字体加载。"""
    from manga_translator.web.tasks import TaskManager

    tm = TaskManager(max_workers=max_workers)
    return tm


def _make_batch_task_manager(task_manager, max_workers: int = 2):
    """构造 BatchTaskManager。"""
    from manga_translator.web.tasks import BatchTaskManager

    return BatchTaskManager(task_manager, max_workers=max_workers)


@pytest.fixture(autouse=True)
def _isolate_batch_status_path(tmp_path: Path, monkeypatch):
    """V2.1.4：每个测试自动重定向 batch_status_store 路径到临时目录。

    避免测试写入真实的 ~/.manga_translator/batch_status.json 污染用户数据。
    使用 autouse + 模块级 set_status_path，确保即使测试未显式调用也会被重定向。
    """
    from manga_translator.storage import batch_status_store

    status_file = tmp_path / "batch_status.json"
    batch_status_store.set_status_path(status_file)
    yield
    # 测试结束后恢复默认路径，避免影响后续测试
    batch_status_store.set_status_path(None)


def _wait_batch_terminal(batch_manager, batch_id, timeout=10.0):
    """轮询 batch 状态直到 finished=True 或超时。

    V2.1.4：阶段串行模型下，done+failed 在每阶段开始时重置，
    不能仅靠 done+failed==total 判断完成，需检查 finished 字段。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = batch_manager.get_batch_status(batch_id)
        if status is None:
            return None
        if status.finished:
            return status
        time.sleep(0.05)
    return batch_manager.get_batch_status(batch_id)


# === 阶段串行基础测试 ===


def test_batch_task_manager_runs_all_leaves(tmp_path: Path, monkeypatch):
    """BatchTaskManager 阶段串行执行所有 leaf 的所有阶段。"""
    tm = _make_task_manager(max_workers=2)
    btm = _make_batch_task_manager(tm, max_workers=2)
    monkeypatch.setattr(
        "manga_translator.web.tasks.resolve_font",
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

        final = _wait_batch_terminal(btm, batch_id, timeout=15.0)
    tm.shutdown()
    btm.shutdown()

    assert final is not None
    assert final.finished is True
    # 最后一个阶段（embed）完成后，所有 leaf 应为 done
    assert final.done == 3
    assert final.failed == 0


def test_batch_task_manager_isolates_failures(tmp_path: Path, monkeypatch):
    """单个 leaf 失败不阻塞其他 leaf，失败 leaf 后续阶段被跳过。"""
    from manga_translator.exceptions import MangaTranslatorError

    tm = _make_task_manager(max_workers=2)
    btm = _make_batch_task_manager(tm, max_workers=2)
    monkeypatch.setattr(
        "manga_translator.web.tasks.resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )
    # 创建 2 个 leaf 目录
    leaf_paths = []
    for name in ("ch1_fail", "ch2_ok"):
        leaf = tmp_path / name
        leaf.mkdir()
        leaf_paths.append(str(leaf))

    # mock run_full_pipeline：对 ch1_fail 抛异常，对 ch2_ok 正常
    def fake_run(leaf, options, **kwargs):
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
        final = _wait_batch_terminal(btm, batch_id, timeout=15.0)
    tm.shutdown()
    btm.shutdown()

    assert final is not None
    assert final.finished is True
    assert final.total == 2
    # ch1_fail 失败，ch2_ok 成功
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
            barrier.wait(timeout=5.0)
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
    _wait_batch_terminal(btm, batch_id, timeout=15.0)
    tm.shutdown()
    btm.shutdown()


def test_batch_task_manager_cancel_batch(tmp_path: Path, monkeypatch):
    """cancel_batch 取消尚未完成的 leaf 并停止后续阶段。"""
    tm = _make_task_manager(max_workers=1)
    btm = _make_batch_task_manager(tm, max_workers=1)
    monkeypatch.setattr(
        "manga_translator.web.tasks.resolve_font",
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
        barrier.wait(timeout=10.0)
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
        time.sleep(0.3)
        # cancel_batch 应返回 True（至少有 pending / running 的 leaf 可取消）
        result = btm.cancel_batch(batch_id)
        assert result is True
        barrier.set()
        # 等待终态
        final = _wait_batch_terminal(btm, batch_id, timeout=15.0)
    tm.shutdown()
    btm.shutdown()

    assert final is not None
    assert final.finished is True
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


# === V2.1.4 阶段串行模型测试 ===


def test_batch_stage_serial_executes_stages_in_order(tmp_path: Path, monkeypatch):
    """阶段串行：extract 全部完成后才进入 translate，再 embed。"""
    tm = _make_task_manager(max_workers=2)
    btm = _make_batch_task_manager(tm, max_workers=2)
    monkeypatch.setattr(
        "manga_translator.web.tasks.resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )

    leaf_paths = [str(tmp_path / "ch1"), str(tmp_path / "ch2")]
    for p in leaf_paths:
        Path(p).mkdir()

    # 记录每个 leaf 的阶段执行顺序
    execution_log: list[tuple[str, str]] = []
    log_lock = threading.Lock()

    def fake_run(leaf, options, **kwargs):
        stage_switches = options.stage_switches
        # 从 stage_switches 推断当前阶段（只有一个 enabled=True）
        from manga_translator.models.stage import (
            STAGE_KEY_EXTRACT,
            STAGE_KEY_TRANSLATE,
            STAGE_KEY_CORRECT,
            STAGE_KEY_EMBED,
        )
        current_stage = "unknown"
        for s in [STAGE_KEY_EXTRACT, STAGE_KEY_TRANSLATE, STAGE_KEY_CORRECT, STAGE_KEY_EMBED]:
            sw = stage_switches.get(s)
            if sw is not None and sw.enabled:
                current_stage = s
                break
        with log_lock:
            execution_log.append((str(leaf), current_stage))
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
        final = _wait_batch_terminal(btm, batch_id, timeout=15.0)
    tm.shutdown()
    btm.shutdown()

    assert final is not None
    assert final.finished is True

    # 验证阶段串行：所有 extract 在 translate 之前，所有 translate 在 correct 之前，所有 correct 在 embed 之前
    with log_lock:
        stages = [s for _, s in execution_log]
    assert len(stages) == 8  # 2 leaf × 4 stage
    extract_count = stages.count("extract")
    translate_count = stages.count("translate")
    correct_count = stages.count("correct")
    embed_count = stages.count("embed")
    assert extract_count == 2
    assert translate_count == 2
    assert correct_count == 2
    assert embed_count == 2
    # 验证顺序：前 2 个是 extract，中间 2 个是 translate，再 2 个是 correct，后 2 个是 embed
    assert stages[0] == "extract" and stages[1] == "extract"
    assert stages[2] == "translate" and stages[3] == "translate"
    assert stages[4] == "correct" and stages[5] == "correct"
    assert stages[6] == "embed" and stages[7] == "embed"


def test_batch_stage_serial_single_stage_switch(tmp_path: Path, monkeypatch):
    """仅启用单个阶段时，只执行该阶段。"""
    from manga_translator.web.schemas import StageSwitch as WebStageSwitch

    tm = _make_task_manager(max_workers=2)
    btm = _make_batch_task_manager(tm, max_workers=2)
    monkeypatch.setattr(
        "manga_translator.web.tasks.resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )

    leaf_paths = [str(tmp_path / "ch1")]
    Path(leaf_paths[0]).mkdir()

    executed_stages: list[str] = []
    lock = threading.Lock()

    def fake_run(leaf, options, **kwargs):
        stage_switches = options.stage_switches
        from manga_translator.models.stage import (
            STAGE_KEY_EXTRACT,
            STAGE_KEY_TRANSLATE,
            STAGE_KEY_CORRECT,
            STAGE_KEY_EMBED,
        )
        for s in [STAGE_KEY_EXTRACT, STAGE_KEY_TRANSLATE, STAGE_KEY_CORRECT, STAGE_KEY_EMBED]:
            sw = stage_switches.get(s)
            if sw is not None and sw.enabled:
                with lock:
                    executed_stages.append(s)
                break
        return MagicMock()

    # 只启用 translate 阶段
    stage_switches = {
        "extract": WebStageSwitch(enabled=False),
        "translate": WebStageSwitch(enabled=True),
        "correct": WebStageSwitch(enabled=False),
        "embed": WebStageSwitch(enabled=False),
    }

    with patch("manga_translator.web.task_manager.run_full_pipeline", side_effect=fake_run):
        batch_id = btm.start_batch(
            leaf_paths=leaf_paths,
            pipeline_config={
                "ollama_url": "http://x",
                "model": "x",
                "context_size": 4096,
                "font_path": None,
            },
            stage_switches=stage_switches,
        )
        final = _wait_batch_terminal(btm, batch_id, timeout=10.0)
    tm.shutdown()
    btm.shutdown()

    assert final is not None
    assert final.finished is True
    # 只执行了 translate 阶段
    with lock:
        assert executed_stages == ["translate"]


def test_batch_stage_serial_persists_stage_results(
    tmp_path: Path, monkeypatch
):
    """阶段完成后聚合统计写入 batch_status.json。"""
    from manga_translator.storage import batch_status_store

    tm = _make_task_manager(max_workers=2)
    btm = _make_batch_task_manager(tm, max_workers=2)
    monkeypatch.setattr(
        "manga_translator.web.tasks.resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )

    # 重定向 batch_status 路径到临时目录
    status_file = tmp_path / "batch_status.json"
    batch_status_store.set_status_path(status_file)

    leaf_paths = [str(tmp_path / "ch1")]
    Path(leaf_paths[0]).mkdir()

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
        final = _wait_batch_terminal(btm, batch_id, timeout=15.0)
    tm.shutdown()
    btm.shutdown()

    assert final is not None
    assert final.finished is True

    # 验证 batch_status.json 已写入
    data = batch_status_store.load_batch_status()
    assert "stages" in data
    # 4 个阶段都应写入
    assert "extract" in data["stages"]
    assert "translate" in data["stages"]
    assert "correct" in data["stages"]
    assert "embed" in data["stages"]
    # 每个阶段有 results
    for stage_name in ("extract", "translate", "correct", "embed"):
        stage_data = data["stages"][stage_name]
        assert "results" in stage_data
        assert len(stage_data["results"]) == 1
        assert stage_data["results"][0]["leaf"] == leaf_paths[0]

    # 恢复默认路径
    batch_status_store.set_status_path(None)


def test_batch_stage_serial_cancel_stops_next_stage(tmp_path: Path, monkeypatch):
    """取消后，后续阶段不再执行。"""
    tm = _make_task_manager(max_workers=1)
    btm = _make_batch_task_manager(tm, max_workers=1)
    monkeypatch.setattr(
        "manga_translator.web.tasks.resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )

    leaf_paths = [str(tmp_path / "ch1")]
    Path(leaf_paths[0]).mkdir()

    barrier = threading.Event()
    executed_stages: list[str] = []
    lock = threading.Lock()

    def fake_run(leaf, options, **kwargs):
        stage_switches = options.stage_switches
        from manga_translator.models.stage import (
            STAGE_KEY_EXTRACT,
            STAGE_KEY_TRANSLATE,
            STAGE_KEY_CORRECT,
            STAGE_KEY_EMBED,
        )
        for s in [STAGE_KEY_EXTRACT, STAGE_KEY_TRANSLATE, STAGE_KEY_CORRECT, STAGE_KEY_EMBED]:
            sw = stage_switches.get(s)
            if sw is not None and sw.enabled:
                with lock:
                    executed_stages.append(s)
                break
        barrier.wait(timeout=10.0)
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
        # 等 extract 阶段进入 running
        time.sleep(0.3)
        # 取消
        btm.cancel_batch(batch_id)
        barrier.set()
        final = _wait_batch_terminal(btm, batch_id, timeout=15.0)
    tm.shutdown()
    btm.shutdown()

    assert final is not None
    assert final.finished is True
    # 只执行了 extract 阶段（取消后 translate/embed 不再执行）
    with lock:
        assert "extract" in executed_stages
        assert "translate" not in executed_stages
        assert "embed" not in executed_stages
