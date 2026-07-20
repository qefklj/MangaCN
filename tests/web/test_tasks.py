"""TaskManager 与 start/approve/progress 路由测试。"""
from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from manga_translator.exceptions import MangaTranslatorError


def test_start_pipeline_returns_true_and_status_running(tmp_path: Path, monkeypatch):
    """start_pipeline 提交后任务表状态为 running（提交瞬间）。"""
    from manga_translator.web.tasks import TaskManager

    tm = TaskManager(max_workers=1)
    leaf = tmp_path / "test_manga"
    leaf.mkdir()
    cfg = {
        "ollama_url": "http://localhost:11434",
        "model": "test",
        "context_size": 4096,
        "font_path": None,
    }
    # mock _resolve_font 避免真实文件存在性校验
    monkeypatch.setattr(
        "manga_translator.web.tasks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )

    with patch("manga_translator.web.tasks.run_full_pipeline") as mock_run:
        # 让 mock 阻塞一会儿，使我们能看到 running 状态
        def slow_run(*args, **kwargs):
            time.sleep(0.1)
            return MagicMock()

        mock_run.side_effect = slow_run

        result = tm.start_pipeline(leaf, cfg, review_checkpoint=True)
        assert result is True
        # 提交瞬间应为 running
        status = tm.get_status(leaf)
        assert status.status == "running"
        assert status.started_at is not None
        # 等待完成
        time.sleep(0.5)
        status = tm.get_status(leaf)
        assert status.status in ("done", "paused", "failed")
    tm.shutdown()


def test_start_pipeline_rejects_duplicate(tmp_path: Path, monkeypatch):
    """is_running 时再次 start 返回 False。"""
    from manga_translator.web.tasks import TaskManager

    tm = TaskManager(max_workers=1)
    leaf = tmp_path / "test_manga"
    leaf.mkdir()
    cfg = {
        "ollama_url": "http://localhost:11434",
        "model": "test",
        "context_size": 4096,
        "font_path": None,
    }
    monkeypatch.setattr(
        "manga_translator.web.tasks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )

    with patch("manga_translator.web.tasks.run_full_pipeline") as mock_run:
        def slow_run(*args, **kwargs):
            time.sleep(0.3)
            return MagicMock()

        mock_run.side_effect = slow_run

        assert tm.start_pipeline(leaf, cfg) is True
        # 立即第二次应失败
        assert tm.start_pipeline(leaf, cfg) is False
        time.sleep(0.5)
    tm.shutdown()


def test_start_pipeline_records_failure(tmp_path: Path, monkeypatch):
    """run_full_pipeline 抛异常后任务表为 failed。"""
    from manga_translator.web.tasks import TaskManager

    tm = TaskManager(max_workers=1)
    leaf = tmp_path / "test_manga"
    leaf.mkdir()
    cfg = {
        "ollama_url": "http://localhost:11434",
        "model": "test",
        "context_size": 4096,
        "font_path": None,
    }
    monkeypatch.setattr(
        "manga_translator.web.tasks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )

    with patch("manga_translator.web.tasks.run_full_pipeline") as mock_run:
        mock_run.side_effect = MangaTranslatorError("Ollama connection refused")
        tm.start_pipeline(leaf, cfg, review_checkpoint=False)
        time.sleep(0.3)
        status = tm.get_status(leaf)
        assert status.status == "failed"
        assert "MangaTranslatorError" in status.error
        assert "Ollama connection refused" in status.error
        assert status.finished_at is not None
    tm.shutdown()


def test_start_embed_transitions_to_done(tmp_path: Path, monkeypatch):
    """start_embed 成功后 status=done / stage=embedded。"""
    from manga_translator.web.tasks import TaskManager

    tm = TaskManager(max_workers=1)
    leaf = tmp_path / "test_manga"
    leaf.mkdir()
    cfg = {"font_path": None}
    monkeypatch.setattr(
        "manga_translator.web.tasks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )

    with patch("manga_translator.web.tasks.embed") as mock_embed, \
            patch("manga_translator.web.tasks.load_project") as mock_load:
        mock_embed.return_value = MagicMock()
        mock_load.return_value = MagicMock(stage="embedded")
        tm.start_embed(leaf, cfg)
        time.sleep(0.3)
        status = tm.get_status(leaf)
        assert status.status == "done"
        assert status.stage == "embedded"
    tm.shutdown()


def test_post_start_returns_202(client, monkeypatch):
    """POST /api/projects/{leaf}/start 返回 202。"""
    # mock run_full_pipeline 避免真实执行
    def fake_run(*args, **kwargs):
        time.sleep(0.5)
        return MagicMock()

    monkeypatch.setattr("manga_translator.web.tasks.run_full_pipeline", fake_run)
    monkeypatch.setattr(
        "manga_translator.web.tasks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )

    cfg = {
        "ollama_url": "http://localhost:11434",
        "model": "test",
        "context_size": 4096,
        "font_path": None,
    }
    resp = client.post("/api/projects/ch1/start", json=cfg)
    assert resp.status_code == 202
    data = resp.json()
    assert data["task_status"] == "running"


def test_post_start_409_when_running(client, monkeypatch):
    """is_running 时 POST /start 返回 409。"""
    def slow_run(*args, **kwargs):
        time.sleep(1.0)
        return MagicMock()

    monkeypatch.setattr("manga_translator.web.tasks.run_full_pipeline", slow_run)
    monkeypatch.setattr(
        "manga_translator.web.tasks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )

    cfg = {
        "ollama_url": "http://localhost:11434",
        "model": "test",
        "context_size": 4096,
        "font_path": None,
    }
    # 第一次成功
    resp1 = client.post("/api/projects/ch1/start", json=cfg)
    assert resp1.status_code == 202
    # 第二次 409
    resp2 = client.post("/api/projects/ch1/start", json=cfg)
    assert resp2.status_code == 409


def test_post_approve_409_when_not_awaiting_review(client, monkeypatch):
    """stage 非 awaiting_review 时 POST /approve 返回 409。"""
    monkeypatch.setattr(
        "manga_translator.web.tasks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )
    # ch1 项目初始 stage 为 ""（未提取），approve 应 409
    cfg = {
        "ollama_url": "http://localhost:11434",
        "model": "test",
        "context_size": 4096,
        "font_path": None,
    }
    resp = client.post("/api/projects/ch1/approve", json=cfg)
    assert resp.status_code == 409


def test_get_progress_returns_idle_for_new_project(client):
    """未启动的项目 GET /progress 返回 task_status=idle。"""
    resp = client.get("/api/projects/ch1/progress")
    assert resp.status_code == 200
    data = resp.json()
    assert data["task_status"] == "idle"
    assert data["ratio"] == 0.0
    assert data["current"] == 0
    assert data["total"] == 0


def test_post_start_accepts_null_font_path(client, monkeypatch):
    """font_path=null 时 POST /start 不再 422，回退到 resolve_font_path 解析。

    覆盖 Phase 3.1 修复：PipelineConfig.font_path 由必填改为可空，
    与 ConfigResponse / AppConfig 字段定义一致。
    """
    def fake_run(*args, **kwargs):
        time.sleep(0.3)
        return MagicMock()

    monkeypatch.setattr("manga_translator.web.tasks.run_full_pipeline", fake_run)
    # mock _resolve_font 避免真实加载内置字体（测试环境可能无 CJK 字体）
    monkeypatch.setattr(
        "manga_translator.web.tasks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )

    cfg = {
        "ollama_url": "http://localhost:11434",
        "model": "test",
        "context_size": 4096,
        "font_path": None,
    }
    resp = client.post("/api/projects/ch1/start", json=cfg)
    assert resp.status_code == 202
    assert resp.json()["task_status"] == "running"


def test_post_start_omits_font_path(client, monkeypatch):
    """请求体完全不含 font_path 字段时也能正常启动（默认 None）。"""
    def fake_run(*args, **kwargs):
        time.sleep(0.3)
        return MagicMock()

    monkeypatch.setattr("manga_translator.web.tasks.run_full_pipeline", fake_run)
    monkeypatch.setattr(
        "manga_translator.web.tasks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )

    cfg = {
        "ollama_url": "http://localhost:11434",
        "model": "test",
        "context_size": 4096,
    }
    resp = client.post("/api/projects/ch1/start", json=cfg)
    assert resp.status_code == 202


def test_resolve_font_falls_back_to_resolve_font_path(monkeypatch, tmp_path):
    """_resolve_font 在 font_path 为 None 时调用 resolve_font_path（用 AppConfig + 内置）。"""
    from manga_translator.web import tasks

    fake_cfg = MagicMock(font_path=None)
    monkeypatch.setattr(tasks, "load_config", lambda: fake_cfg)
    # resolve_font_path 返回的 Path 透传
    expected_path = tmp_path / "builtin.ttf"
    expected_path.touch()
    monkeypatch.setattr(tasks, "resolve_font_path", lambda cfg: expected_path)

    result = tasks._resolve_font(None)
    assert result == expected_path


def test_resolve_font_uses_explicit_path_when_provided(tmp_path: Path):
    """_resolve_font 在 font_path 显式指定且存在时直接返回该路径。"""
    from manga_translator.web.tasks import _resolve_font

    font_file = tmp_path / "custom.ttf"
    font_file.touch()
    result = _resolve_font(str(font_file))
    assert result == font_file


def test_resolve_font_raises_when_explicit_path_missing(tmp_path: Path):
    """_resolve_font 在显式指定但文件不存在时抛 MangaTranslatorError。"""
    from manga_translator.web.tasks import _resolve_font

    missing = tmp_path / "nonexistent.ttf"
    with pytest.raises(MangaTranslatorError, match="请求指定的字体不存在"):
        _resolve_font(str(missing))
