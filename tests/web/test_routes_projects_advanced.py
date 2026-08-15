"""测试 projects 路由进阶场景：abort / extract / translate / embed / resume / 409 校验。

步骤 5 补充：覆盖 routes/projects.py 的 abort、extract_only、translate_only、embed_only、
resume_pipeline 端点的状态校验与成功路径，提高 projects 路由覆盖率（65% → 85%+）。
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch


from manga_translator.models.project import ImageRecord, Project
from manga_translator.models.text_block import (
    ORIENTATION_HORIZONTAL,
    STAGE_AWAITING_EMBED_REVIEW,
    STAGE_AWAITING_EXTRACT_REVIEW,
    STAGE_AWAITING_REVIEW,
    STAGE_EMBEDDED,
    STAGE_EXTRACTED,
    TextBlock,
)
from manga_translator.storage.project_store import save_project

# V1.19.2：复用 test_routes_projects.py 的项目构造 helper（B6 测试需要）
from .test_routes_projects import _save_project_with_block

# PipelineConfig 必填字段：ollama_url + model + context_size + font_path
FULL_CFG = {
    "ollama_url": "http://localhost:11434",
    "model": "test",
    "context_size": 4096,
    "font_path": None,
}


# === abort 端点 ===


def test_post_abort_returns_404_when_no_running_task(client):
    """无运行中任务时 POST /abort 返回 404。"""
    resp = client.post("/api/projects/ch1/abort")
    assert resp.status_code == 404
    assert "无运行中任务" in resp.json()["detail"]


def test_post_abort_returns_200_when_running(client, monkeypatch):
    """任务 running 时 POST /abort 返回 200，task_status=cancelled。"""
    barrier = __import__("threading").Event()

    def blocking_run(*args, **kwargs):
        barrier.wait(timeout=2.0)
        return MagicMock()

    monkeypatch.setattr("manga_translator.web.task_manager.run_full_pipeline", blocking_run)
    monkeypatch.setattr(
        "manga_translator.web.tasks.resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )
    cfg = {
        "ollama_url": "http://localhost:11434",
        "model": "test",
        "context_size": 4096,
        "font_path": None,
    }
    client.post("/api/projects/ch1/start", json=cfg)
    try:
        resp = client.post("/api/projects/ch1/abort")
        assert resp.status_code == 200
        data = resp.json()
        assert data["task_status"] == "cancelled"
        assert data["leaf"] == "ch1"
    finally:
        barrier.set()


# === extract 端点校验 ===


def test_post_extract_returns_409_when_already_extracted(client, test_root: Path):
    """已存在提取结果时 POST /extract 返回 409。"""
    ch1 = test_root / "ch1"
    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(10, 20, 110, 80),
        text="こんにちは",
        orientation=ORIENTATION_HORIZONTAL,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(ch1), stage="extracted", images=[img])
    save_project(proj, ch1)

    cfg = FULL_CFG
    resp = client.post("/api/projects/ch1/extract", json=cfg)
    assert resp.status_code == 409
    assert "已存在提取结果" in resp.json()["detail"]


def test_post_extract_returns_202_when_no_existing_blocks(client, monkeypatch):
    """未提取过的项目 POST /extract 返回 202。"""
    barrier = __import__("threading").Event()

    def blocking_run(*args, **kwargs):
        barrier.wait(timeout=2.0)
        return MagicMock()

    monkeypatch.setattr("manga_translator.web.task_manager.run_full_pipeline", blocking_run)
    monkeypatch.setattr(
        "manga_translator.web.tasks.resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )
    cfg = FULL_CFG
    resp = client.post("/api/projects/ch1/extract", json=cfg)
    try:
        assert resp.status_code == 202
        assert resp.json()["task_status"] == "running"
    finally:
        barrier.set()


def test_post_extract_returns_409_when_running(client, monkeypatch):
    """任务 running 时 POST /extract 返回 409。"""
    barrier = __import__("threading").Event()

    def blocking_run(*args, **kwargs):
        barrier.wait(timeout=2.0)
        return MagicMock()

    monkeypatch.setattr("manga_translator.web.task_manager.run_full_pipeline", blocking_run)
    monkeypatch.setattr(
        "manga_translator.web.tasks.resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )
    cfg = FULL_CFG
    # 先启动一个
    client.post("/api/projects/ch1/start", json={
        "ollama_url": "http://localhost:11434", "model": "test",
        "context_size": 4096, "font_path": None,
    })
    try:
        # 此时再 extract 应被拒绝
        resp = client.post("/api/projects/ch1/extract", json=cfg)
        assert resp.status_code == 409
        assert "任务正在运行" in resp.json()["detail"]
    finally:
        barrier.set()


# === translate 端点校验 ===


def test_post_translate_returns_409_when_stage_invalid(client, test_root: Path):
    """stage 非 extracted / awaiting_extract_review 时 POST /translate 返回 409。"""
    ch1 = test_root / "ch1"
    proj = Project(root_path=str(ch1), stage="")
    save_project(proj, ch1)

    cfg = FULL_CFG
    resp = client.post("/api/projects/ch1/translate", json=cfg)
    assert resp.status_code == 409
    assert "当前状态不允许翻译" in resp.json()["detail"]


def test_post_translate_returns_202_when_extracted(client, monkeypatch, test_root: Path):
    """stage=extracted 时 POST /translate 返回 202。"""
    ch1 = test_root / "ch1"
    proj = Project(root_path=str(ch1), stage=STAGE_EXTRACTED)
    save_project(proj, ch1)

    barrier = __import__("threading").Event()

    def blocking_run(*args, **kwargs):
        barrier.wait(timeout=2.0)
        return MagicMock()

    monkeypatch.setattr("manga_translator.web.task_manager.run_full_pipeline", blocking_run)
    monkeypatch.setattr(
        "manga_translator.web.tasks.resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )
    cfg = FULL_CFG
    try:
        resp = client.post("/api/projects/ch1/translate", json=cfg)
        assert resp.status_code == 202
        assert resp.json()["task_status"] == "running"
    finally:
        barrier.set()


# === embed 端点校验 ===


def test_post_embed_returns_409_when_stage_invalid(client, test_root: Path):
    """stage 非 awaiting_review/approved 时 POST /embed 返回 409。"""
    ch1 = test_root / "ch1"
    proj = Project(root_path=str(ch1), stage="")
    save_project(proj, ch1)

    cfg = FULL_CFG
    resp = client.post("/api/projects/ch1/embed", json=cfg)
    assert resp.status_code == 409
    assert "当前状态不允许嵌字" in resp.json()["detail"]


def test_post_embed_returns_202_when_awaiting_review(client, monkeypatch, test_root: Path):
    """stage=awaiting_review 时 POST /embed 返回 202。"""
    ch1 = test_root / "ch1"
    proj = Project(root_path=str(ch1), stage=STAGE_AWAITING_REVIEW)
    save_project(proj, ch1)

    monkeypatch.setattr(
        "manga_translator.web.tasks.resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )
    with patch("manga_translator.web.task_manager.embed", return_value=MagicMock()), \
            patch("manga_translator.web.task_manager.load_project", return_value=MagicMock(stage=STAGE_EMBEDDED)):
        cfg = FULL_CFG
        resp = client.post("/api/projects/ch1/embed", json=cfg)
        assert resp.status_code == 202
        assert resp.json()["task_status"] == "running"


# === resume 端点校验 ===


def test_post_resume_returns_409_when_project_missing(client):
    """项目不存在（无 project.json）时 POST /resume 返回 409。"""
    cfg = FULL_CFG
    resp = client.post("/api/projects/ch1/resume", json=cfg)
    assert resp.status_code == 409
    assert "项目不存在" in resp.json()["detail"]


def test_post_resume_translates_from_awaiting_extract_review(client, monkeypatch, test_root: Path):
    """stage=awaiting_extract_review 时 POST /resume 触发翻译。"""
    ch1 = test_root / "ch1"
    proj = Project(root_path=str(ch1), stage=STAGE_AWAITING_EXTRACT_REVIEW)
    save_project(proj, ch1)

    barrier = __import__("threading").Event()

    def blocking_run(*args, **kwargs):
        barrier.wait(timeout=2.0)
        return MagicMock()

    monkeypatch.setattr("manga_translator.web.task_manager.run_full_pipeline", blocking_run)
    monkeypatch.setattr(
        "manga_translator.web.tasks.resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )
    cfg = FULL_CFG
    try:
        resp = client.post("/api/projects/ch1/resume", json=cfg)
        assert resp.status_code == 202
        assert resp.json()["task_status"] == "running"
    finally:
        barrier.set()


def test_post_resume_embeds_from_awaiting_review(client, monkeypatch, test_root: Path):
    """stage=awaiting_review 时 POST /resume 触发嵌字。"""
    ch1 = test_root / "ch1"
    proj = Project(root_path=str(ch1), stage=STAGE_AWAITING_REVIEW)
    save_project(proj, ch1)

    monkeypatch.setattr(
        "manga_translator.web.tasks.resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )
    with patch("manga_translator.web.task_manager.embed", return_value=MagicMock()), \
            patch("manga_translator.web.task_manager.load_project", return_value=MagicMock(stage=STAGE_EMBEDDED)):
        cfg = FULL_CFG
        resp = client.post("/api/projects/ch1/resume", json=cfg)
        assert resp.status_code == 202


def test_post_resume_marks_done_from_awaiting_embed_review(client, test_root: Path):
    """stage=awaiting_embed_review 时 POST /resume 直接标记 done。"""
    ch1 = test_root / "ch1"
    proj = Project(root_path=str(ch1), stage=STAGE_AWAITING_EMBED_REVIEW)
    save_project(proj, ch1)

    cfg = FULL_CFG
    resp = client.post("/api/projects/ch1/resume", json=cfg)
    assert resp.status_code == 202
    assert resp.json()["task_status"] == "done"

    # 验证已持久化为 embedded
    from manga_translator.storage.project_store import load_project
    proj2 = load_project(ch1)
    assert proj2.stage == STAGE_EMBEDDED


def test_post_resume_returns_409_for_unsupported_stage(client, test_root: Path):
    """stage=embedded 时 POST /resume 返回 409（无可恢复阶段）。"""
    ch1 = test_root / "ch1"
    proj = Project(root_path=str(ch1), stage=STAGE_EMBEDDED)
    save_project(proj, ch1)

    cfg = FULL_CFG
    resp = client.post("/api/projects/ch1/resume", json=cfg)
    assert resp.status_code == 409
    assert "不支持恢复" in resp.json()["detail"]


# === DELETE 端点：删除项目记录 ===
#
# V1.1 bug 修复：用户报告「无法删除提取的记录，无法重新开始流程」。
# 新增 DELETE /api/projects/{leaf} 端点，删除 .manga_translator/ 元数据目录，
# 保留原图与嵌字图，便于重新开始流程。


def test_delete_project_returns_200_and_removes_metadata(client, test_root: Path):
    """已存在的项目 DELETE 后返回 200 且 .manga_translator/ 目录被删除。"""
    ch1 = test_root / "ch1"
    proj = Project(root_path=str(ch1), stage=STAGE_EXTRACTED)
    save_project(proj, ch1)
    assert (ch1 / ".manga_translator").exists()

    resp = client.delete("/api/projects/ch1")
    assert resp.status_code == 200
    data = resp.json()
    assert data["leaf"] == "ch1"
    assert data["deleted"] is True
    # 元数据目录应被删除
    assert not (ch1 / ".manga_translator").exists()
    # 原图应保留
    assert (ch1 / "page_001.jpg").exists()


def test_delete_project_returns_200_when_no_metadata(client, test_root: Path):
    """未提取过的项目 DELETE 仍返回 200（幂等，无 .manga_translator/ 可删）。"""
    ch1 = test_root / "ch1"
    assert not (ch1 / ".manga_translator").exists()

    resp = client.delete("/api/projects/ch1")
    assert resp.status_code == 200
    assert resp.json()["deleted"] is True


def test_delete_project_returns_404_when_leaf_missing(client, test_root: Path):
    """叶子文件夹不存在时 DELETE 返回 404（由 validate_leaf 抛出）。"""
    resp = client.delete("/api/projects/nonexistent")
    assert resp.status_code == 404


def test_delete_project_returns_409_when_running(client, monkeypatch, test_root: Path):
    """任务运行中 DELETE 返回 409，避免与后台线程竞争元数据目录。"""
    barrier = __import__("threading").Event()

    def blocking_run(*args, **kwargs):
        barrier.wait(timeout=2.0)
        return MagicMock()

    monkeypatch.setattr("manga_translator.web.task_manager.run_full_pipeline", blocking_run)
    monkeypatch.setattr(
        "manga_translator.web.tasks.resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )
    client.post("/api/projects/ch1/start", json={
        "ollama_url": "http://localhost:11434", "model": "test",
        "context_size": 4096, "font_path": None,
    })
    try:
        resp = client.delete("/api/projects/ch1")
        assert resp.status_code == 409
        assert "任务正在运行" in resp.json()["detail"]
    finally:
        barrier.set()


def test_delete_project_clears_task_manager_status(client, test_root: Path):
    """V1.16.9：DELETE 项目记录后 task_manager 内存任务表也应清理。

    场景：项目暂停后用户删除记录重新开始，若 task_manager 仍保留 paused 状态，
    前端 pollProgress 会继续显示「校正继续」按钮而非「开始」。
    """
    ch1 = test_root / "ch1"
    proj = Project(root_path=str(ch1), stage="extracted")
    save_project(proj, ch1)

    # 从 client.app.state 取 task_manager，注入一个 paused 状态
    task_manager = client.app.state.task_manager
    leaf_path = ch1
    from manga_translator.web.tasks import TaskStatus
    task_manager._tasks[leaf_path] = TaskStatus(leaf=leaf_path, status="paused")
    assert task_manager.get_status(leaf_path).status == "paused"

    # DELETE 后任务表应被清理
    resp = client.delete("/api/projects/ch1")
    assert resp.status_code == 200

    status = task_manager.get_status(leaf_path)
    assert status.status == "idle", "删除记录后 task_status 应复位为 idle"


# === v1.1.5 Task 3：批量重新 OCR / 重新翻译进阶场景 ===


def _make_extracted_project_with_block(test_root: Path) -> Path:
    """创建含一个文字块的项目并持久化。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        TextBlock,
    )
    from manga_translator.storage.project_store import save_project

    ch1 = test_root / "ch1"
    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(10, 20, 110, 80),
        text="こんにちは",
        translation="",
        orientation=ORIENTATION_HORIZONTAL,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(ch1), stage="extracted", images=[img])
    save_project(proj, ch1)
    return ch1


def test_post_retranslate_returns_zero_when_no_text_blocks(client, test_root: Path):
    """图片的文字块均无 text 时 POST /retranslate 返回 updated=0。

    V1.19.2：返回体新增 previous_summary_used / chunk_index 字段（B6）。
    """
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.storage.project_store import save_project

    ch1 = test_root / "ch1"
    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(10, 20, 110, 80),
        text="",
        orientation=ORIENTATION_HORIZONTAL,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(ch1), stage="extracted", images=[img])
    save_project(proj, ch1)

    resp = client.post(
        "/api/projects/ch1/retranslate", json={"image_path": "page_001.jpg"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["image_path"] == "page_001.jpg"
    assert data["updated"] == 0
    assert data["previous_summary_used"] is False
    assert data["chunk_index"] is None


def test_post_retranslate_returns_422_when_image_path_missing(client):
    """请求体缺少 image_path 时 POST /retranslate 返回 422。"""
    resp = client.post("/api/projects/ch1/retranslate", json={})
    assert resp.status_code == 422


def test_post_reocr_returns_409_when_running(client, monkeypatch, test_root: Path):
    """任务运行中 POST /reocr 返回 409，避免并发修改 project.json。"""
    from manga_translator.web.tasks import TaskManager

    _make_extracted_project_with_block(test_root)
    monkeypatch.setattr(TaskManager, "is_running", lambda self, leaf: True)

    resp = client.post(
        "/api/projects/ch1/reocr", json={"image_path": "page_001.jpg"}
    )
    assert resp.status_code == 409
    assert "任务正在运行" in resp.json()["detail"]


def test_post_retranslate_returns_404_when_project_missing(client):
    """项目未提取（无 project.json）时 POST /retranslate 返回 404。"""
    resp = client.post(
        "/api/projects/ch1/retranslate", json={"image_path": "page_001.jpg"}
    )
    assert resp.status_code == 404
    assert "项目不存在" in resp.json()["detail"]


# ── V1.19.2 B6 整图重翻上下文恢复 ──────────────────────────────────────────


def test_retranslate_passes_previous_summary_when_summary_exists(client, test_root, monkeypatch):
    """V1.19.2：有历史 chunk_summaries.json 时，translate_batch 收到 previous_summary（B6）。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    ch1 = _save_project_with_block(test_root)

    # 预写入历史摘要：page_001.jpg 在 chunk 1，前一个 chunk 0 的摘要为"前文摘要"
    store = ChunkSummaryStore(ch1)
    store.save([
        ChunkSummaryRecord(
            chunk_index=0, chunk_label="1a",
            image_paths=["page_000.jpg"], summary="前文摘要",
        ),
        ChunkSummaryRecord(
            chunk_index=1, chunk_label="2a",
            image_paths=["page_001.jpg"], summary="",
        ),
    ], model="test")

    fake_translator = MagicMock()
    fake_translator.translate_batch = MagicMock(return_value={"blk_000_000": "你好"})
    fake_translator.summarize = MagicMock(return_value="新摘要")
    fake_translator.close = MagicMock()
    fake_translator.__enter__.return_value = fake_translator
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.create_translator",
        lambda cfg: fake_translator,
    )

    resp = client.post(
        "/api/projects/ch1/retranslate", json={"image_path": "page_001.jpg"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["previous_summary_used"] is True
    assert data["chunk_index"] == 1

    # translate_batch 应被调用，且 previous_summary 参数为"前文摘要"
    fake_translator.translate_batch.assert_called_once()
    call_kwargs = fake_translator.translate_batch.call_args
    # call_args[1] 是 kwargs 字典
    assert call_kwargs.kwargs.get("previous_summary") == "前文摘要"


def test_retranslate_passes_empty_previous_summary_when_no_summary_file(client, test_root, monkeypatch):
    """V1.19.2：无历史 chunk_summaries.json 时，previous_summary 为空字符串（B6）。"""
    ch1 = _save_project_with_block(test_root)

    # 不预写入 chunk_summaries.json

    fake_translator = MagicMock()
    fake_translator.translate_batch = MagicMock(return_value={"blk_000_000": "你好"})
    fake_translator.summarize = MagicMock(return_value="新摘要")
    fake_translator.close = MagicMock()
    fake_translator.__enter__.return_value = fake_translator
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.create_translator",
        lambda cfg: fake_translator,
    )

    resp = client.post(
        "/api/projects/ch1/retranslate", json={"image_path": "page_001.jpg"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["previous_summary_used"] is False
    assert data["chunk_index"] is None

    # translate_batch 应被调用，previous_summary 为空字符串
    call_kwargs = fake_translator.translate_batch.call_args
    assert call_kwargs.kwargs.get("previous_summary") == ""


def test_retranslate_updates_summary_after_success(client, test_root, monkeypatch):
    """V1.19.2：重翻成功后调用 summarize + update_summary 更新该 chunk 的摘要（B6）。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    ch1 = _save_project_with_block(test_root)

    # 预写入历史摘要：page_001.jpg 在 chunk 1，summary 为"旧摘要"
    store = ChunkSummaryStore(ch1)
    store.save([
        ChunkSummaryRecord(
            chunk_index=0, chunk_label="1a",
            image_paths=["page_000.jpg"], summary="前文摘要",
        ),
        ChunkSummaryRecord(
            chunk_index=1, chunk_label="2a",
            image_paths=["page_001.jpg"], summary="旧摘要",
        ),
    ], model="test")

    fake_translator = MagicMock()
    fake_translator.translate_batch = MagicMock(return_value={"blk_000_000": "你好"})
    fake_translator.summarize = MagicMock(return_value="新摘要")
    fake_translator.close = MagicMock()
    fake_translator.__enter__.return_value = fake_translator
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.create_translator",
        lambda cfg: fake_translator,
    )

    resp = client.post(
        "/api/projects/ch1/retranslate", json={"image_path": "page_001.jpg"}
    )
    assert resp.status_code == 200

    # summarize 应被调用一次
    fake_translator.summarize.assert_called_once()
    # chunk_summaries.json 中 chunk 1 的 summary 应被更新为"新摘要"
    records = store.load()
    chunk_1 = [r for r in records if r.chunk_index == 1][0]
    assert chunk_1.summary == "新摘要"
    # chunk 0 的 summary 应保持不变
    chunk_0 = [r for r in records if r.chunk_index == 0][0]
    assert chunk_0.summary == "前文摘要"


def test_retranslate_summary_failure_does_not_block_translation(client, test_root, monkeypatch):
    """V1.19.2：summarize 抛 TranslationError 时不阻塞翻译结果回填（B6 决策 4）。"""
    from manga_translator.exceptions import TranslationError
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    ch1 = _save_project_with_block(test_root)

    store = ChunkSummaryStore(ch1)
    store.save([
        ChunkSummaryRecord(
            chunk_index=0, chunk_label="1a",
            image_paths=["page_000.jpg"], summary="前文摘要",
        ),
        ChunkSummaryRecord(
            chunk_index=1, chunk_label="2a",
            image_paths=["page_001.jpg"], summary="旧摘要",
        ),
    ], model="test")

    fake_translator = MagicMock()
    fake_translator.translate_batch = MagicMock(return_value={"blk_000_000": "你好"})
    # summarize 抛 TranslationError
    fake_translator.summarize = MagicMock(side_effect=TranslationError("摘要失败"))
    fake_translator.close = MagicMock()
    fake_translator.__enter__.return_value = fake_translator
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.create_translator",
        lambda cfg: fake_translator,
    )

    resp = client.post(
        "/api/projects/ch1/retranslate", json={"image_path": "page_001.jpg"}
    )
    # 翻译应成功（200），摘要失败不阻塞
    assert resp.status_code == 200
    data = resp.json()
    assert data["updated"] == 1

    # 翻译结果应被回填
    from manga_translator.storage.project_store import load_project
    proj2 = load_project(ch1)
    assert proj2.images[0].blocks[0].translation == "你好"

    # 摘要未被更新（仍是"旧摘要"）
    records = store.load()
    chunk_1 = [r for r in records if r.chunk_index == 1][0]
    assert chunk_1.summary == "旧摘要"


def test_retranslate_no_chunk_index_skips_summary_update(client, test_root, monkeypatch):
    """V1.19.2：目标图不在任何历史 chunk 时 chunk_index 为 None，不调用 summarize（B6 决策 2）。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    ch1 = _save_project_with_block(test_root)

    # 预写入历史摘要：page_001.jpg 不在任何 chunk 中
    store = ChunkSummaryStore(ch1)
    store.save([
        ChunkSummaryRecord(
            chunk_index=0, chunk_label="1a",
            image_paths=["page_000.jpg"], summary="前文摘要",
        ),
    ], model="test")

    fake_translator = MagicMock()
    fake_translator.translate_batch = MagicMock(return_value={"blk_000_000": "你好"})
    fake_translator.summarize = MagicMock(return_value="不应被调用")
    fake_translator.close = MagicMock()
    fake_translator.__enter__.return_value = fake_translator
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.create_translator",
        lambda cfg: fake_translator,
    )

    resp = client.post(
        "/api/projects/ch1/retranslate", json={"image_path": "page_001.jpg"}
    )
    assert resp.status_code == 200
    data = resp.json()
    # 目标图不在任何 chunk，chunk_index 为 None
    assert data["chunk_index"] is None
    # previous_summary 为空字符串（get_summary_before_image 无匹配）
    assert data["previous_summary_used"] is False

    # summarize 不应被调用（chunk_index is None 时跳过摘要更新）
    fake_translator.summarize.assert_not_called()


def test_retranslate_first_image_previous_summary_used_false(client, test_root, monkeypatch):
    """V1.19.2：目标图在第一个 chunk 时 previous_summary_used 为 False（首图无前文摘要）。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    ch1 = _save_project_with_block(test_root)

    # 预写入历史摘要：page_001.jpg 在 chunk 0（首图）
    store = ChunkSummaryStore(ch1)
    store.save([
        ChunkSummaryRecord(
            chunk_index=0, chunk_label="1a",
            image_paths=["page_001.jpg"], summary="",
        ),
        ChunkSummaryRecord(
            chunk_index=1, chunk_label="2a",
            image_paths=["page_002.jpg"], summary="",
        ),
    ], model="test")

    fake_translator = MagicMock()
    fake_translator.translate_batch = MagicMock(return_value={"blk_000_000": "你好"})
    fake_translator.summarize = MagicMock(return_value="新摘要")
    fake_translator.close = MagicMock()
    fake_translator.__enter__.return_value = fake_translator
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.create_translator",
        lambda cfg: fake_translator,
    )

    resp = client.post(
        "/api/projects/ch1/retranslate", json={"image_path": "page_001.jpg"}
    )
    assert resp.status_code == 200
    data = resp.json()
    # 首图：get_summary_before_image 返回空字符串
    assert data["previous_summary_used"] is False
    # chunk_index 仍为 0（首图所在 chunk）
    assert data["chunk_index"] == 0
    # summarize 仍应被调用（chunk_index 非 None，重翻后更新摘要）
    fake_translator.summarize.assert_called_once()


def test_retranslate_updated_zero_skips_summarize(client, test_root, monkeypatch):
    """V1.19.2：updated=0（翻译返回空）时不调用 summarize（B6 决策 4：updated > 0 才更新）。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    ch1 = _save_project_with_block(test_root)

    store = ChunkSummaryStore(ch1)
    store.save([
        ChunkSummaryRecord(
            chunk_index=0, chunk_label="1a",
            image_paths=["page_000.jpg"], summary="前文摘要",
        ),
        ChunkSummaryRecord(
            chunk_index=1, chunk_label="2a",
            image_paths=["page_001.jpg"], summary="旧摘要",
        ),
    ], model="test")

    fake_translator = MagicMock()
    # translate_batch 返回空字典（无任何块翻译成功）
    fake_translator.translate_batch = MagicMock(return_value={})
    fake_translator.summarize = MagicMock(return_value="不应被调用")
    fake_translator.close = MagicMock()
    fake_translator.__enter__.return_value = fake_translator
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.create_translator",
        lambda cfg: fake_translator,
    )

    resp = client.post(
        "/api/projects/ch1/retranslate", json={"image_path": "page_001.jpg"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["updated"] == 0

    # summarize 不应被调用（updated=0，跳过摘要更新）
    fake_translator.summarize.assert_not_called()
    # 摘要未被更新（仍是"旧摘要"）
    records = store.load()
    chunk_1 = [r for r in records if r.chunk_index == 1][0]
    assert chunk_1.summary == "旧摘要"


# ── V1.19.2 B7 重写摘要按钮 ────────────────────────────────────────────────


def test_rewrite_summary_returns_400_when_no_history_record(client, test_root, monkeypatch):
    """V1.19.2：目标图不在任何历史 chunk 时返回 400（B7 用户咨询 2026-07-27）。

    场景：用户未做过完整翻译，或目标图是新加的。
    路由层不构造新记录（遵守 B5 决策 8）。

    注：spec 3.2.2 代码检查顺序为「无译文 → ConfigError → 无历史摘要记录」，
    本测试需先设置 block.translation（避免被"无译文"分支拦截），且不预写
    chunk_summaries.json（触发"无历史摘要记录"分支）。
    """
    ch1 = _save_project_with_block(test_root)

    # _save_project_with_block 默认 block.translation=""（空字符串，falsy），
    # 需先设置非空译文，否则会被"无译文"的 400 拦截，无法执行到"无历史摘要记录"检查
    from manga_translator.storage.project_store import load_project, save_project
    proj = load_project(ch1)
    proj.images[0].blocks[0].translation = "你好"
    save_project(proj, ch1)

    # 不预写入 chunk_summaries.json

    fake_translator = MagicMock()
    fake_translator.summarize = MagicMock(return_value="不应被调用")
    fake_translator.close = MagicMock()
    fake_translator.__enter__.return_value = fake_translator
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.create_translator",
        lambda cfg: fake_translator,
    )

    resp = client.post(
        "/api/projects/ch1/rewrite-summary", json={"image_path": "page_001.jpg"}
    )
    assert resp.status_code == 400
    assert "无历史摘要记录" in resp.json()["detail"]
    # summarize 不应被调用
    fake_translator.summarize.assert_not_called()


def test_rewrite_summary_returns_400_when_no_translation(client, test_root, monkeypatch):
    """V1.19.2：目标图所有 block 都无 translation 时返回 400（B7 决策）。

    场景：用户未翻译该图，无法生成摘要。
    """
    ch1 = test_root / "ch1"
    ch1.mkdir(exist_ok=True)
    # 构造无译文的 block
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.storage.project_store import save_project

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(10, 20, 110, 80),
        text="こんにちは",
        orientation=ORIENTATION_HORIZONTAL,
        # translation 不设置，默认 None（falsy，会被路由层 if b.translation 过滤）
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(ch1), stage="extracted", images=[img])
    save_project(proj, ch1)

    # 预写入历史摘要：路由层检查顺序为「无译文 → ConfigError → 无历史摘要记录」，
    # 本测试 block.translation=None 会先被"无译文"检查拦截；
    # 预写历史摘要是防御性措施，确保即便路由层检查顺序调整，仍能触发"无译文"分支。
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )
    store = ChunkSummaryStore(ch1)
    store.save([
        ChunkSummaryRecord(
            chunk_index=0, chunk_label="1a",
            image_paths=["page_001.jpg"], summary="旧摘要",
        ),
    ], model="test")

    fake_translator = MagicMock()
    fake_translator.summarize = MagicMock(return_value="不应被调用")
    fake_translator.close = MagicMock()
    fake_translator.__enter__.return_value = fake_translator
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.create_translator",
        lambda cfg: fake_translator,
    )

    resp = client.post(
        "/api/projects/ch1/rewrite-summary", json={"image_path": "page_001.jpg"}
    )
    assert resp.status_code == 400
    assert "无译文" in resp.json()["detail"]
    fake_translator.summarize.assert_not_called()


def test_rewrite_summary_success(client, test_root, monkeypatch):
    """V1.19.2：重写摘要成功，返回正确字段并更新持久化摘要（B7）。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    ch1 = _save_project_with_block(test_root)

    # 预写入历史摘要：page_001.jpg 在 chunk 0，summary 为"旧摘要"
    store = ChunkSummaryStore(ch1)
    store.save([
        ChunkSummaryRecord(
            chunk_index=0, chunk_label="1a",
            image_paths=["page_001.jpg"], summary="旧摘要",
        ),
    ], model="test")

    fake_translator = MagicMock()
    fake_translator.summarize = MagicMock(return_value="新摘要内容")
    fake_translator.close = MagicMock()
    fake_translator.__enter__.return_value = fake_translator
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.create_translator",
        lambda cfg: fake_translator,
    )

    # _save_project_with_block 默认 block.translation=""（空字符串，falsy），需先设置非空译文
    from manga_translator.storage.project_store import load_project, save_project
    proj = load_project(ch1)
    proj.images[0].blocks[0].translation = "你好"
    save_project(proj, ch1)

    resp = client.post(
        "/api/projects/ch1/rewrite-summary", json={"image_path": "page_001.jpg"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["image_path"] == "page_001.jpg"
    assert data["chunk_index"] == 0
    assert data["summary_length"] == len("新摘要内容")
    assert data["summary"] == "新摘要内容"

    # 持久化摘要应被更新
    records = store.load()
    assert records[0].summary == "新摘要内容"


def test_rewrite_summary_returns_500_when_summarize_fails(client, test_root, monkeypatch):
    """V1.19.2：summarize 抛 TranslationError 时返回 500，不更新持久化摘要（B7 决策 9）。"""
    from manga_translator.exceptions import TranslationError
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    ch1 = _save_project_with_block(test_root)

    store = ChunkSummaryStore(ch1)
    store.save([
        ChunkSummaryRecord(
            chunk_index=0, chunk_label="1a",
            image_paths=["page_001.jpg"], summary="旧摘要",
        ),
    ], model="test")

    # _save_project_with_block 默认 block.translation=""（空字符串，falsy），需先设置非空译文
    from manga_translator.storage.project_store import load_project, save_project
    proj = load_project(ch1)
    proj.images[0].blocks[0].translation = "你好"
    save_project(proj, ch1)

    fake_translator = MagicMock()
    fake_translator.summarize = MagicMock(side_effect=TranslationError("摘要失败"))
    fake_translator.close = MagicMock()
    fake_translator.__enter__.return_value = fake_translator
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.create_translator",
        lambda cfg: fake_translator,
    )

    resp = client.post(
        "/api/projects/ch1/rewrite-summary", json={"image_path": "page_001.jpg"}
    )
    assert resp.status_code == 500
    assert "摘要生成失败" in resp.json()["detail"]

    # 持久化摘要应未被更新（仍是"旧摘要"）
    records = store.load()
    assert records[0].summary == "旧摘要"


def test_rewrite_summary_returns_404_when_project_missing(client, test_root):
    """V1.19.2：项目不存在时返回 404（B7）。

    注：实际由 ``validate_leaf`` 依赖拦截（leaf_path 不存在时抛 404，
    detail="项目不存在"），路由函数的 ``if proj is None`` 分支不会被执行，
    但返回 404 的结果与预期一致。
    """
    ch1 = test_root / "ch1"
    # 不创建项目

    resp = client.post(
        "/api/projects/ch1/rewrite-summary", json={"image_path": "page_001.jpg"}
    )
    assert resp.status_code == 404


def test_rewrite_summary_returns_404_when_image_missing(client, test_root):
    """V1.19.2：图片不存在时返回 404（B7）。"""
    ch1 = _save_project_with_block(test_root)

    resp = client.post(
        "/api/projects/ch1/rewrite-summary",
        json={"image_path": "nonexistent.jpg"},
    )
    assert resp.status_code == 404
    assert "图片不存在" in resp.json()["detail"]


def test_rewrite_summary_returns_400_when_config_error(client, test_root, monkeypatch):
    """V1.19.2：load_config 抛 ConfigError 时返回 400（B7）。"""
    from manga_translator.exceptions import ConfigError

    ch1 = _save_project_with_block(test_root)

    # _save_project_with_block 默认 block.translation=""（空字符串，falsy），需先设置非空译文
    from manga_translator.storage.project_store import load_project, save_project
    proj = load_project(ch1)
    proj.images[0].blocks[0].translation = "你好"
    save_project(proj, ch1)

    # 预写入历史摘要：路由层检查顺序为「无译文 → ConfigError → 无历史摘要记录」，
    # 本测试 load_config 抛 ConfigError 会在"无历史摘要记录"检查之前被拦截；
    # 预写历史摘要是防御性措施，确保即便路由层检查顺序调整，仍能触发"配置错误"分支。
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )
    store = ChunkSummaryStore(ch1)
    store.save([
        ChunkSummaryRecord(
            chunk_index=0, chunk_label="1a",
            image_paths=["page_001.jpg"], summary="旧摘要",
        ),
    ], model="test")

    def fake_load_config():
        raise ConfigError("配置文件损坏")

    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.load_config", fake_load_config
    )

    resp = client.post(
        "/api/projects/ch1/rewrite-summary", json={"image_path": "page_001.jpg"}
    )
    assert resp.status_code == 400
    assert "配置错误" in resp.json()["detail"]


def test_rewrite_summary_finds_correct_chunk_index_in_multi_chunk_scenario(client, test_root, monkeypatch):
    """V1.19.2：多 chunk 场景下查找目标图所在 chunk 的 index（B7 决策 5）。

    场景：page_001.jpg 在 chunk 0，page_002.jpg 在 chunk 1。
    重写 page_002.jpg 的摘要时，chunk_index 应为 1。
    """
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )
    from manga_translator.storage.project_store import save_project

    ch1 = test_root / "ch1"
    ch1.mkdir(exist_ok=True)

    # 构造两张图，都有译文
    block1 = TextBlock(
        id="blk_000_000", image_path="page_001.jpg",
        bbox=(10, 20, 110, 80), text="こんにちは",
        orientation=ORIENTATION_HORIZONTAL, translation="你好",
    )
    block2 = TextBlock(
        id="blk_001_000", image_path="page_002.jpg",
        bbox=(10, 20, 110, 80), text="ありがとう",
        orientation=ORIENTATION_HORIZONTAL, translation="谢谢",
    )
    img1 = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block1])
    img2 = ImageRecord(path="page_002.jpg", width=200, height=300, blocks=[block2])
    proj = Project(root_path=str(ch1), stage="translated", images=[img1, img2])
    save_project(proj, ch1)

    # 预写入历史摘要：page_001.jpg 在 chunk 0，page_002.jpg 在 chunk 1
    store = ChunkSummaryStore(ch1)
    store.save([
        ChunkSummaryRecord(
            chunk_index=0, chunk_label="1a",
            image_paths=["page_001.jpg"], summary="第一段摘要",
        ),
        ChunkSummaryRecord(
            chunk_index=1, chunk_label="2a",
            image_paths=["page_002.jpg"], summary="第二段旧摘要",
        ),
    ], model="test")

    fake_translator = MagicMock()
    fake_translator.summarize = MagicMock(return_value="第二段新摘要")
    fake_translator.close = MagicMock()
    fake_translator.__enter__.return_value = fake_translator
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.create_translator",
        lambda cfg: fake_translator,
    )

    # 重写 page_002.jpg 的摘要
    resp = client.post(
        "/api/projects/ch1/rewrite-summary", json={"image_path": "page_002.jpg"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["chunk_index"] == 1
    assert data["summary"] == "第二段新摘要"

    # 持久化摘要：chunk 1 应被更新，chunk 0 应保持不变
    records = store.load()
    chunk_0 = [r for r in records if r.chunk_index == 0][0]
    chunk_1 = [r for r in records if r.chunk_index == 1][0]
    assert chunk_0.summary == "第一段摘要"  # 未被更新
    assert chunk_1.summary == "第二段新摘要"  # 已被更新
