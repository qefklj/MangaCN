"""V2.4.1：问题块重做（问题块重新提取 / 问题块重新翻译）测试。

覆盖：
- rework_service.collect_rework_targets 严格并集（标记块 ∪ 失败块）
- 重翻译无 text 块 skipped 逻辑
- 单项目 POST /api/projects/{leaf}/rework 端点参数校验与提交
- 批量 POST /api/projects/batch/rework 端点参数校验
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from manga_translator.models.project import ImageRecord, Project
from manga_translator.models.text_block import (
    ORIENTATION_HORIZONTAL,
    STATUS_EXTRACTED,
    STATUS_FAILED,
    STATUS_TRANSLATED,
    TextBlock,
)
from manga_translator.storage.project_store import load_project, save_project


def _make_project(ch1: Path, blocks: list[TextBlock], stage: str = "extracted"):
    """构造含指定块的项目并持久化。"""
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=blocks)
    proj = Project(root_path=str(ch1), stage=stage, images=[img])
    save_project(proj, ch1)
    return ch1


def _block(blk_id: str, *, text: str = "", translation: str | None = None,
           status: str = STATUS_EXTRACTED, review_flag: str | None = None) -> TextBlock:
    return TextBlock(
        id=blk_id,
        image_path="page_001.jpg",
        bbox=(10, 20, 110, 80),
        text=text,
        translation=translation,
        orientation=ORIENTATION_HORIZONTAL,
        status=status,
        review_flag=review_flag,
    )


# === rework_service 问题块收集 ===


def test_collect_rework_targets_strict_union():
    """问题块收集：标记块 ∪ 失败块（严格并集）。"""
    from manga_translator.web.services.rework_service import collect_rework_targets

    blocks = [
        _block("b1", status=STATUS_FAILED, text=""),  # 提取失败 → 问题块
        _block("b2", status=STATUS_FAILED, text="こんにちは"),  # 翻译失败 → 问题块
        _block("b3", text="正常", status=STATUS_TRANSLATED, review_flag="含日文"),  # 标记块 → 问题块
        _block("b4", text="正常", status=STATUS_TRANSLATED),  # 正常 → 非问题块
    ]
    proj = Project(root_path="/tmp/x", images=[
        ImageRecord(path="page_001.jpg", width=10, height=10, blocks=blocks)
    ])
    targets = collect_rework_targets(proj)
    assert sorted(b.id for b in targets) == ["b1", "b2", "b3"]


def test_collect_rework_targets_empty_when_no_problem():
    """无标记块且无失败块时返回空列表。"""
    from manga_translator.web.services.rework_service import collect_rework_targets

    blocks = [
        _block("b1", text="正常", status=STATUS_TRANSLATED),
        _block("b2", text="正常", status=STATUS_TRANSLATED),
    ]
    proj = Project(root_path="/tmp/x", images=[
        ImageRecord(path="page_001.jpg", width=10, height=10, blocks=blocks)
    ])
    assert collect_rework_targets(proj) == []


def test_retranslate_target_blocks_clears_review_flag_and_saves(tmp_path, monkeypatch):
    """retranslate_target_blocks 成功后清除校正标记并持久化。"""
    from manga_translator.web.services.rework_service import retranslate_target_blocks

    _make_project(tmp_path / "ch1", [
        _block("b1", text="こんにちは", status=STATUS_TRANSLATED,
               translation="こんにちは残留", review_flag="含日文"),
    ], stage="corrected")

    fake_translator = MagicMock()
    fake_translator.translate_batch = MagicMock(return_value={"b1": "你好"})
    fake_translator.close = MagicMock()
    fake_translator.__enter__.return_value = fake_translator
    monkeypatch.setattr(
        "manga_translator.web.services.rework_service.load_config",
        lambda: _fake_cfg(),
    )
    monkeypatch.setattr(
        "manga_translator.web.services.rework_service.create_translator",
        lambda cfg: fake_translator,
    )

    proj = load_project(tmp_path / "ch1")
    result = retranslate_target_blocks(
        proj, tmp_path / "ch1", [proj.images[0].blocks[0]],
    )
    assert result["updated"] == 1
    assert result["skipped"] == 0
    saved = load_project(tmp_path / "ch1")
    block = saved.images[0].blocks[0]
    assert block.translation == "你好"
    assert block.status == STATUS_TRANSLATED
    # V2.4.3：重翻后执行自动校正，"你好" 无日英文数字残留 → 无标记
    assert block.review_flag is None
    # V2.4.3：状态栏的 translate / correct 统计已更新
    assert saved.stage_stats["translate"]["success_blocks"] == 1
    assert saved.stage_stats["correct"]["corrected_count"] == 1
    assert saved.stage_stats["correct"]["flagged_block_ids"] == []


def test_retranslate_target_blocks_sets_review_flag_on_residual(tmp_path, monkeypatch):
    """V2.4.3：重翻后自动校正，译文含残留（英文/数字）时写入 review_flag。"""
    from manga_translator.web.services.rework_service import retranslate_target_blocks

    _make_project(tmp_path / "ch1", [
        _block("b1", text="こんにちは", status=STATUS_TRANSLATED,
               translation="hello 123", review_flag="含日文"),
    ], stage="corrected")

    fake_translator = MagicMock()
    fake_translator.translate_batch = MagicMock(return_value={"b1": "hello 123"})
    fake_translator.close = MagicMock()
    fake_translator.__enter__.return_value = fake_translator
    monkeypatch.setattr(
        "manga_translator.web.services.rework_service.load_config",
        lambda: _fake_cfg(),
    )
    monkeypatch.setattr(
        "manga_translator.web.services.rework_service.create_translator",
        lambda cfg: fake_translator,
    )

    proj = load_project(tmp_path / "ch1")
    result = retranslate_target_blocks(
        proj, tmp_path / "ch1", [proj.images[0].blocks[0]],
    )
    assert result["updated"] == 1
    saved = load_project(tmp_path / "ch1")
    block = saved.images[0].blocks[0]
    # "hello 123" 含英文 + 数字 → review_flag 应为 "含英文,含数字"
    assert block.review_flag == "含英文,含数字"
    assert saved.stage_stats["correct"]["flagged_block_ids"] == ["b1"]


def test_retranslate_target_blocks_skips_blocks_without_text(tmp_path, monkeypatch):
    """重翻译跳过无 text 的失败块，计入 skipped。"""
    from manga_translator.web.services.rework_service import retranslate_target_blocks

    _make_project(tmp_path / "ch1", [
        _block("b1", status=STATUS_FAILED, text=""),  # 无 text → 跳过
        _block("b2", status=STATUS_FAILED, text="こんにちは"),  # 有 text → 翻译
    ], stage="extracted")

    fake_translator = MagicMock()
    fake_translator.translate_batch = MagicMock(return_value={"b2": "你好"})
    fake_translator.close = MagicMock()
    fake_translator.__enter__.return_value = fake_translator
    monkeypatch.setattr(
        "manga_translator.web.services.rework_service.load_config",
        lambda: _fake_cfg(),
    )
    monkeypatch.setattr(
        "manga_translator.web.services.rework_service.create_translator",
        lambda cfg: fake_translator,
    )

    proj = load_project(tmp_path / "ch1")
    blocks = proj.images[0].blocks
    result = retranslate_target_blocks(proj, tmp_path / "ch1", blocks)
    assert result["updated"] == 1
    assert result["skipped"] == 1
    saved = load_project(tmp_path / "ch1")
    saved_blocks = {b.id: b for b in saved.images[0].blocks}
    assert saved_blocks["b2"].translation == "你好"
    assert saved_blocks["b1"].translation is None


def _fake_cfg():
    """返回含摘要预算字段的最小配置对象。"""
    class _C:
        context_size = 4096
        summary_budget_min = 0
        summary_budget_max = 512
        summary_budget_ratio = 0.1
    return _C()


def test_retranslate_target_blocks_marks_all_failed_on_translation_error(tmp_path, monkeypatch):
    """分块翻译失败时标记该 chunk 所有块为 failed，不抛错中断。"""
    from manga_translator.web.services.rework_service import retranslate_target_blocks

    _make_project(tmp_path / "ch1", [
        _block("b1", text="こんにちは", status=STATUS_TRANSLATED, review_flag="含日文"),
        _block("b2", text="さようなら", status=STATUS_TRANSLATED, review_flag="含日文"),
    ], stage="corrected")

    from manga_translator.exceptions import TranslationError

    fake_translator = MagicMock()
    fake_translator.translate_batch = MagicMock(
        side_effect=TranslationError("模拟翻译失败")
    )
    fake_translator.close = MagicMock()
    fake_translator.__enter__.return_value = fake_translator
    monkeypatch.setattr(
        "manga_translator.web.services.rework_service.load_config",
        lambda: _fake_cfg(),
    )
    monkeypatch.setattr(
        "manga_translator.web.services.rework_service.create_translator",
        lambda cfg: fake_translator,
    )

    proj = load_project(tmp_path / "ch1")
    result = retranslate_target_blocks(proj, tmp_path / "ch1", proj.images[0].blocks)
    assert result["updated"] == 0
    assert result["failed"] == 2
    assert result["skipped"] == 0
    saved = load_project(tmp_path / "ch1")
    for b in saved.images[0].blocks:
        assert b.status == STATUS_FAILED


# === 单项目 /rework 端点 ===


def test_rework_project_validates_rework_type(client, test_root):
    """rework_type 非法时返回 422。"""
    ch1 = test_root / "ch1"
    _make_project(ch1, [_block("b1", text="こんにちは")])
    resp = client.post("/api/projects/ch1/rework", json={"rework_type": "bogus"})
    assert resp.status_code == 422


def test_rework_project_reextract_returns_202(client, test_root, monkeypatch):
    """reextract 提交成功返回 202。"""
    ch1 = test_root / "ch1"
    _make_project(ch1, [_block("b1", status=STATUS_FAILED, text="")])
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.load_config",
        lambda: _fake_cfg(),
    )
    # start_rework 会走真实 TaskManager，这里只验证端点接受并返回 202
    resp = client.post("/api/projects/ch1/rework", json={"rework_type": "reextract"})
    assert resp.status_code == 202
    assert resp.json()["task_status"] == "running"


def test_rework_project_returns_404_when_missing(client, test_root):
    """项目不存在时返回 404。"""
    resp = client.post("/api/projects/chx/rework", json={"rework_type": "reextract"})
    assert resp.status_code == 404


# === 批量 /batch/rework 端点 ===


def test_batch_rework_validates_rework_type(client, test_root):
    """批量 rework_type 非法时返回 422。"""
    resp = client.post("/api/projects/batch/rework", json={
        "leaf_paths": ["ch1"],
        "rework_type": "bogus",
    })
    assert resp.status_code == 422


def test_batch_rework_accepts_valid(client, test_root):
    """批量 rework 提交成功返回 202 + batch_id。"""
    for ch in ("ch1", "ch2"):
        _make_project(test_root / ch, [_block("b1", status=STATUS_FAILED, text="")])
    resp = client.post("/api/projects/batch/rework", json={
        "leaf_paths": ["ch1", "ch2"],
        "rework_type": "reextract",
    })
    assert resp.status_code == 202
    data = resp.json()
    assert data["total"] == 2
    assert data["batch_id"].startswith("rework_")