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
        "manga_translator.web.tasks._resolve_font",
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
        "manga_translator.web.tasks._resolve_font",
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
        "manga_translator.web.tasks._resolve_font",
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
        "manga_translator.web.tasks._resolve_font",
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
        "manga_translator.web.tasks._resolve_font",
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
        "manga_translator.web.tasks._resolve_font",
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
        "manga_translator.web.tasks._resolve_font",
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
        "manga_translator.web.tasks._resolve_font",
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
    """图片的文字块均无 text 时 POST /retranslate 返回 updated=0。"""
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
    assert resp.json() == {"image_path": "page_001.jpg", "updated": 0}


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
