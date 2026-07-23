"""测试 Project 模型的新 stage 常量与未知 stage 处理。"""
from __future__ import annotations

import pytest

from manga_translator.exceptions import MangaTranslatorError
from manga_translator.models.project import ImageRecord, Project
from manga_translator.models.text_block import (
    ORIENTATION_HORIZONTAL,
    STATUS_EXTRACTED,
    STAGE_AWAITING_EMBED_REVIEW,
    STAGE_AWAITING_EXTRACT_REVIEW,
    STAGE_CANCELLED,
    TextBlock,
)


def test_stage_awaiting_extract_review_constant():
    """STAGE_AWAITING_EXTRACT_REVIEW 表示提取后暂停。"""
    assert STAGE_AWAITING_EXTRACT_REVIEW == "awaiting_extract_review"


def test_stage_awaiting_embed_review_constant():
    """STAGE_AWAITING_EMBED_REVIEW 表示嵌字后暂停。"""
    assert STAGE_AWAITING_EMBED_REVIEW == "awaiting_embed_review"


def test_stage_cancelled_constant():
    """STAGE_CANCELLED 表示已取消。"""
    assert STAGE_CANCELLED == "cancelled"


def test_project_roundtrip_stage_awaiting_extract_review():
    """创建 Project 并设置 stage=STAGE_AWAITING_EXTRACT_REVIEW，保存后加载，确认 stage 正确。"""
    project = Project(
        root_path="/tmp/manga",
        stage=STAGE_AWAITING_EXTRACT_REVIEW,
    )
    restored = Project.from_dict(project.to_dict())
    assert restored.stage == STAGE_AWAITING_EXTRACT_REVIEW


def test_project_roundtrip_stage_awaiting_embed_review():
    """创建 Project 并设置 stage=STAGE_AWAITING_EMBED_REVIEW，保存后加载，确认 stage 正确。"""
    project = Project(
        root_path="/tmp/manga",
        stage=STAGE_AWAITING_EMBED_REVIEW,
    )
    restored = Project.from_dict(project.to_dict())
    assert restored.stage == STAGE_AWAITING_EMBED_REVIEW


def test_project_roundtrip_stage_cancelled():
    """创建 Project 并设置 stage=STAGE_CANCELLED，保存后加载，确认 stage 正确。"""
    project = Project(
        root_path="/tmp/manga",
        stage=STAGE_CANCELLED,
    )
    restored = Project.from_dict(project.to_dict())
    assert restored.stage == STAGE_CANCELLED


def test_project_unknown_stage_falls_back_to_empty():
    """未知 stage 值（如 "unknown_stage"）加载时不报错，回退为空字符串。"""
    data = {
        "root_path": "/tmp/manga",
        "stage": "unknown_stage",
    }
    restored = Project.from_dict(data)
    assert restored.stage == ""


def _make_project_with_blocks() -> Project:
    """构造含 1 张图片、2 个已有 block 的 Project（block_id blk_000_000 / blk_000_001）。"""
    image = ImageRecord(path="a.jpg")
    image.blocks.append(
        TextBlock(id="blk_000_000", image_path="a.jpg", bbox=(0, 0, 10, 10), text="A")
    )
    image.blocks.append(
        TextBlock(id="blk_000_001", image_path="a.jpg", bbox=(0, 0, 20, 20), text="B")
    )
    return Project(root_path="/tmp/manga", images=[image])


def test_add_block_appends_to_image_blocks():
    """add_block 在目标 image.blocks 末尾追加新块，id 自增且 status=extracted。"""
    project = _make_project_with_blocks()
    image = project.images[0]
    assert len(image.blocks) == 2

    new_block = project.add_block(
        image_path="a.jpg", bbox=(1, 2, 3, 4), text="C"
    )

    assert len(image.blocks) == 3
    assert image.blocks[-1] is new_block
    # 现有最大 block_idx=1，新块应为 002
    assert new_block.id == "blk_000_002"
    assert new_block.image_path == "a.jpg"
    assert new_block.bbox == (1, 2, 3, 4)
    assert new_block.text == "C"
    assert new_block.status == STATUS_EXTRACTED
    assert new_block.translation is None


def test_add_block_raises_when_image_not_found():
    """image_path 在 self.images 中不存在时抛 MangaTranslatorError。"""
    project = _make_project_with_blocks()  # 仅含 path="a.jpg"

    with pytest.raises(MangaTranslatorError, match="图片不存在: b.jpg"):
        project.add_block(image_path="b.jpg", bbox=(0, 0, 1, 1))


def test_remove_block_returns_true_and_removes():
    """remove_block 命中现有 id 时返回 True 并从 blocks 列表移除。"""
    project = _make_project_with_blocks()
    image = project.images[0]
    assert len(image.blocks) == 2

    result = project.remove_block("blk_000_000")

    assert result is True
    assert len(image.blocks) == 1
    assert all(b.id != "blk_000_000" for b in image.blocks)


def test_remove_block_returns_false_when_not_found():
    """remove_block 未命中时返回 False，blocks 列表保持不变。"""
    project = _make_project_with_blocks()
    image = project.images[0]
    original_len = len(image.blocks)

    result = project.remove_block("nonexistent")

    assert result is False
    assert len(image.blocks) == original_len


def _make_block(block_id: str, bbox: tuple[int, int, int, int] = (0, 0, 10, 10)) -> TextBlock:
    """构造一个最小化的 TextBlock 用于 add_block_with_reorder 测试。"""
    return TextBlock(
        id=block_id,
        image_path="a.jpg",
        bbox=bbox,
        text="",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_EXTRACTED,
    )


def test_add_block_with_reorder_inserts_without_conflict():
    """指定不冲突的编号时直接追加，不触发重排。"""
    project = _make_project_with_blocks()  # blk_000_000, blk_000_001
    block = _make_block("blk_000_005")

    result = project.add_block_with_reorder(block, "a.jpg")

    assert result.id == "blk_000_005"
    ids = [b.id for b in project.images[0].blocks]
    assert ids == ["blk_000_000", "blk_000_001", "blk_000_005"]


def test_add_block_with_reorder_reorders_on_conflict():
    """指定已有编号时，冲突块及后续块编号 +1 重排。"""
    project = _make_project_with_blocks()  # blk_000_000, blk_000_001
    # 再追加两个块，使场景更接近 spec：001-004
    project.images[0].blocks.append(_make_block("blk_000_002"))
    project.images[0].blocks.append(_make_block("blk_000_003"))

    block = _make_block("blk_000_002")
    result = project.add_block_with_reorder(block, "a.jpg")

    assert result.id == "blk_000_002"
    ids = {b.id for b in project.images[0].blocks}
    assert ids == {
        "blk_000_000",
        "blk_000_001",
        "blk_000_002",  # 新块
        "blk_000_003",  # 原 002
        "blk_000_004",  # 原 003
    }


def test_add_block_with_reorder_auto_generates_empty_id():
    """block.id 为空时自动顺延生成下一个编号。"""
    project = _make_project_with_blocks()  # blk_000_000, blk_000_001
    block = _make_block("")

    result = project.add_block_with_reorder(block, "a.jpg")

    assert result.id == "blk_000_002"


def test_add_block_with_reorder_accepts_numeric_id():
    """支持仅传入编号（如 005），自动补齐为完整 block_id。"""
    project = _make_project_with_blocks()
    block = _make_block("005")

    result = project.add_block_with_reorder(block, "a.jpg")

    assert result.id == "blk_000_005"


def test_add_block_with_reorder_rejects_out_of_range_id():
    """编号超过 999 时抛 ValueError。"""
    project = _make_project_with_blocks()
    block = _make_block("1000")

    with pytest.raises(ValueError, match="编号超出范围"):
        project.add_block_with_reorder(block, "a.jpg")


def test_add_block_with_reorder_rejects_overflow_on_reorder():
    """重排会导致已有块编号超过 999 时抛 ValueError。"""
    project = _make_project_with_blocks()
    project.images[0].blocks.append(_make_block("blk_000_999"))

    block = _make_block("blk_000_999")
    with pytest.raises(ValueError, match="编号超出范围"):
        project.add_block_with_reorder(block, "a.jpg")


def test_add_block_with_reorder_rejects_mismatched_image_index():
    """完整 block_id 中的图片索引与目标图片不一致时抛 ValueError。"""
    project = _make_project_with_blocks()  # 目标图片索引为 0
    block = _make_block("blk_001_005")

    with pytest.raises(ValueError, match="图片索引"):
        project.add_block_with_reorder(block, "a.jpg")


def test_add_block_with_reorder_raises_when_image_missing():
    """image_path 不存在时抛 MangaTranslatorError。"""
    project = _make_project_with_blocks()
    block = _make_block("blk_000_005")

    with pytest.raises(MangaTranslatorError, match="图片不存在: b.jpg"):
        project.add_block_with_reorder(block, "b.jpg")