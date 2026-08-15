"""V1.19.2：TranslateStateStore 单元测试（B8）。"""
from __future__ import annotations

from pathlib import Path


def test_mark_start_creates_marker_and_snapshot(tmp_path):
    """V1.19.2：mark_start 后 marker 和 snapshot 文件存在（B8）。"""
    from manga_translator.models.text_block import TextBlock, STATUS_EXTRACTED, ORIENTATION_HORIZONTAL
    from manga_translator.storage.translate_state_store import TranslateStateStore

    block = TextBlock(
        id="blk_000_000", image_path="page_001.jpg",
        bbox=(10, 20, 110, 80), text="こんにちは",
        orientation=ORIENTATION_HORIZONTAL, status=STATUS_EXTRACTED,
    )
    store = TranslateStateStore(tmp_path)
    store.mark_start([block])

    marker = tmp_path / ".manga_translator" / "translate_in_progress"
    snapshot = tmp_path / ".manga_translator" / "translate_snapshot.json"
    assert marker.exists()
    assert snapshot.exists()

    # snapshot 内容验证
    import json
    with snapshot.open("r", encoding="utf-8") as f:
        data = json.load(f)
    assert len(data["pending_blocks"]) == 1
    assert data["pending_blocks"][0]["id"] == "blk_000_000"
    assert data["pending_blocks"][0]["status"] == STATUS_EXTRACTED


def test_mark_done_deletes_marker_and_snapshot(tmp_path):
    """V1.19.2：mark_done 后 marker 和 snapshot 文件不存在（B8）。"""
    from manga_translator.models.text_block import TextBlock, STATUS_EXTRACTED, ORIENTATION_HORIZONTAL
    from manga_translator.storage.translate_state_store import TranslateStateStore

    block = TextBlock(
        id="blk_000_000", image_path="page_001.jpg",
        bbox=(10, 20, 110, 80), text="こんにちは",
        orientation=ORIENTATION_HORIZONTAL, status=STATUS_EXTRACTED,
    )
    store = TranslateStateStore(tmp_path)
    store.mark_start([block])
    store.mark_done()

    marker = tmp_path / ".manga_translator" / "translate_in_progress"
    snapshot = tmp_path / ".manga_translator" / "translate_snapshot.json"
    assert not marker.exists()
    assert not snapshot.exists()


def test_is_interrupted_returns_false_when_no_marker(tmp_path):
    """V1.19.2：无 marker 文件时 is_interrupted 返回 False（B8）。"""
    from manga_translator.storage.translate_state_store import TranslateStateStore

    store = TranslateStateStore(tmp_path)
    assert store.is_interrupted() is False


def test_is_interrupted_returns_true_when_marker_exists(tmp_path):
    """V1.19.2：marker 文件存在时 is_interrupted 返回 True（B8）。"""
    from manga_translator.models.text_block import TextBlock, STATUS_EXTRACTED, ORIENTATION_HORIZONTAL
    from manga_translator.storage.translate_state_store import TranslateStateStore

    block = TextBlock(
        id="blk_000_000", image_path="page_001.jpg",
        bbox=(10, 20, 110, 80), text="こんにちは",
        orientation=ORIENTATION_HORIZONTAL, status=STATUS_EXTRACTED,
    )
    store = TranslateStateStore(tmp_path)
    store.mark_start([block])
    assert store.is_interrupted() is True


def test_is_interrupted_returns_true_when_marker_corrupted(tmp_path):
    """V1.19.2：损坏的 marker 文件也视为中断（B8 决策 8）。"""
    from manga_translator.storage.translate_state_store import TranslateStateStore

    manga_dir = tmp_path / ".manga_translator"
    manga_dir.mkdir(parents=True)
    marker = manga_dir / "translate_in_progress"
    # 写入损坏的 JSON
    marker.write_text("不是合法JSON", encoding="utf-8")

    store = TranslateStateStore(tmp_path)
    # 损坏的 marker 仍返回 True（is_interrupted 只检查文件是否存在）
    assert store.is_interrupted() is True


def test_rollback_restores_block_status(tmp_path):
    """V1.19.2：rollback 恢复 pending 块的原始状态（B8）。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        TextBlock, STATUS_EXTRACTED, STATUS_TRANSLATED, ORIENTATION_HORIZONTAL,
    )
    from manga_translator.storage.translate_state_store import TranslateStateStore

    # 构造 block：原始状态 extracted，无译文
    block = TextBlock(
        id="blk_000_000", image_path="page_001.jpg",
        bbox=(10, 20, 110, 80), text="こんにちは",
        orientation=ORIENTATION_HORIZONTAL, status=STATUS_EXTRACTED,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(tmp_path), stage="extracted", images=[img])

    # mark_start 保存快照
    store = TranslateStateStore(tmp_path)
    store.mark_start([block])

    # 模拟翻译过程修改了 block 状态
    block.status = STATUS_TRANSLATED
    block.translation = "你好"
    block.chunk_id = 0

    # rollback 恢复
    store.rollback(proj)

    # 验证 block 状态已恢复
    assert block.status == STATUS_EXTRACTED
    assert block.translation is None
    assert block.error is None
    assert block.chunk_id is None


def test_rollback_clears_chunk_summaries(tmp_path):
    """V1.19.2：rollback 清除 chunk_summaries.json（B8 用户决策）。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import TextBlock, STATUS_EXTRACTED, ORIENTATION_HORIZONTAL
    from manga_translator.storage.chunk_summary_store import ChunkSummaryRecord, ChunkSummaryStore
    from manga_translator.storage.translate_state_store import TranslateStateStore

    block = TextBlock(
        id="blk_000_000", image_path="page_001.jpg",
        bbox=(10, 20, 110, 80), text="こんにちは",
        orientation=ORIENTATION_HORIZONTAL, status=STATUS_EXTRACTED,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(tmp_path), stage="extracted", images=[img])

    # 预写入 chunk summaries
    chunk_store = ChunkSummaryStore(tmp_path)
    chunk_store.save([
        ChunkSummaryRecord(
            chunk_index=0, chunk_label="1a",
            image_paths=["page_001.jpg"], summary="旧摘要",
        ),
    ], model="test")
    assert (tmp_path / ".manga_translator" / "chunk_summaries.json").exists()

    # mark_start + rollback
    store = TranslateStateStore(tmp_path)
    store.mark_start([block])
    store.rollback(proj)

    # chunk summaries 应被清除
    assert not (tmp_path / ".manga_translator" / "chunk_summaries.json").exists()


def test_rollback_clears_marker_and_snapshot(tmp_path):
    """V1.19.2：rollback 后 marker 和 snapshot 文件不存在（B8）。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import TextBlock, STATUS_EXTRACTED, ORIENTATION_HORIZONTAL
    from manga_translator.storage.translate_state_store import TranslateStateStore

    block = TextBlock(
        id="blk_000_000", image_path="page_001.jpg",
        bbox=(10, 20, 110, 80), text="こんにちは",
        orientation=ORIENTATION_HORIZONTAL, status=STATUS_EXTRACTED,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(tmp_path), stage="extracted", images=[img])

    store = TranslateStateStore(tmp_path)
    store.mark_start([block])
    store.rollback(proj)

    marker = tmp_path / ".manga_translator" / "translate_in_progress"
    snapshot = tmp_path / ".manga_translator" / "translate_snapshot.json"
    assert not marker.exists()
    assert not snapshot.exists()


def test_rollback_without_snapshot_just_clears(tmp_path):
    """V1.19.2：无 snapshot 时 rollback 不报错，只清除 marker + 摘要（B8 决策 16）。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import TextBlock, STATUS_EXTRACTED, ORIENTATION_HORIZONTAL
    from manga_translator.storage.translate_state_store import TranslateStateStore

    block = TextBlock(
        id="blk_000_000", image_path="page_001.jpg",
        bbox=(10, 20, 110, 80), text="こんにちは",
        orientation=ORIENTATION_HORIZONTAL, status=STATUS_EXTRACTED,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(tmp_path), stage="extracted", images=[img])

    # 只创建 marker，不创建 snapshot（模拟 snapshot 被手动删除或损坏的场景）
    manga_dir = tmp_path / ".manga_translator"
    manga_dir.mkdir(parents=True)
    marker = manga_dir / "translate_in_progress"
    marker.write_text('{"created_at": "2026-01-01T00:00:00"}', encoding="utf-8")

    store = TranslateStateStore(tmp_path)
    # rollback 不应抛异常
    store.rollback(proj)

    # marker 应被清除
    assert not marker.exists()


def test_clear_deletes_marker_and_snapshot(tmp_path):
    """V1.19.2：clear 删除 marker 和 snapshot 文件（B8）。"""
    from manga_translator.models.text_block import TextBlock, STATUS_EXTRACTED, ORIENTATION_HORIZONTAL
    from manga_translator.storage.translate_state_store import TranslateStateStore

    block = TextBlock(
        id="blk_000_000", image_path="page_001.jpg",
        bbox=(10, 20, 110, 80), text="こんにちは",
        orientation=ORIENTATION_HORIZONTAL, status=STATUS_EXTRACTED,
    )
    store = TranslateStateStore(tmp_path)
    store.mark_start([block])
    store.clear()

    marker = tmp_path / ".manga_translator" / "translate_in_progress"
    snapshot = tmp_path / ".manga_translator" / "translate_snapshot.json"
    assert not marker.exists()
    assert not snapshot.exists()


def test_clear_no_error_when_files_missing(tmp_path):
    """V1.19.2：文件不存在时 clear 不报错（幂等操作，B8）。"""
    from manga_translator.storage.translate_state_store import TranslateStateStore

    store = TranslateStateStore(tmp_path)
    # 不创建任何文件，直接 clear
    store.clear()  # 不应抛异常


def test_rollback_with_corrupted_snapshot_still_clears(tmp_path):
    """V1.19.2：snapshot 损坏时 rollback 记 warning，仍清除 marker + 摘要（B8 决策 17）。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import TextBlock, STATUS_EXTRACTED, ORIENTATION_HORIZONTAL
    from manga_translator.storage.chunk_summary_store import ChunkSummaryRecord, ChunkSummaryStore
    from manga_translator.storage.translate_state_store import TranslateStateStore

    block = TextBlock(
        id="blk_000_000", image_path="page_001.jpg",
        bbox=(10, 20, 110, 80), text="こんにちは",
        orientation=ORIENTATION_HORIZONTAL, status=STATUS_EXTRACTED,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(tmp_path), stage="extracted", images=[img])

    # 创建损坏的 snapshot + marker
    manga_dir = tmp_path / ".manga_translator"
    manga_dir.mkdir(parents=True)
    marker = manga_dir / "translate_in_progress"
    snapshot = manga_dir / "translate_snapshot.json"
    marker.write_text('{"created_at": "2026-01-01T00:00:00"}', encoding="utf-8")
    snapshot.write_text("损坏的JSON内容", encoding="utf-8")

    # 预写入 chunk summaries
    chunk_store = ChunkSummaryStore(tmp_path)
    chunk_store.save([
        ChunkSummaryRecord(
            chunk_index=0, chunk_label="1a",
            image_paths=["page_001.jpg"], summary="旧摘要",
        ),
    ], model="test")

    store = TranslateStateStore(tmp_path)
    # rollback 不应抛异常（snapshot 损坏时记 warning）
    store.rollback(proj)

    # marker + snapshot + 摘要 都应被清除
    assert not marker.exists()
    assert not snapshot.exists()
    assert not (manga_dir / "chunk_summaries.json").exists()