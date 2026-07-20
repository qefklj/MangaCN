"""测试 TextBlock 与 Project 数据模型。"""
from __future__ import annotations

from manga_translator.models.project import ImageRecord, Project, TranslationMeta
from manga_translator.models.text_block import (
    ORIENTATION_VERTICAL,
    STATUS_EXTRACTED,
    STATUS_REVIEWED,
    STATUS_TRANSLATED,
    STAGE_APPROVED,
    STAGE_AWAITING_REVIEW,
    TextBlock,
)


def test_text_block_to_dict_roundtrip():
    block = TextBlock(
        id="blk_000_001",
        image_path="p001.jpg",
        bbox=(10, 20, 110, 80),
        text="こんにちは",
        orientation=ORIENTATION_VERTICAL,
        status=STATUS_EXTRACTED,
    )
    d = block.to_dict()
    assert d["bbox"] == [10, 20, 110, 80]
    assert d["text"] == "こんにちは"

    restored = TextBlock.from_dict(d)
    assert restored.id == block.id
    assert restored.bbox == (10, 20, 110, 80)
    assert restored.text == block.text
    assert restored.orientation == ORIENTATION_VERTICAL


def test_text_block_from_dict_list_bbox():
    """from_dict 兼容 bbox 为 list 的情况。"""
    block = TextBlock.from_dict({
        "id": "blk_0_0",
        "image_path": "p.jpg",
        "bbox": [1, 2, 3, 4],
        "text": "x",
    })
    assert block.bbox == (1, 2, 3, 4)


def test_text_block_area():
    block = TextBlock(
        id="b", image_path="p", bbox=(0, 0, 100, 50), text="x"
    )
    assert block.area == 5000


def test_text_block_area_zero():
    block = TextBlock(
        id="b", image_path="p", bbox=(10, 10, 10, 10), text="x"
    )
    assert block.area == 0


def test_project_roundtrip():
    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(10, 20, 110, 80),
        text="こんにちは",
        translation="你好",
        status=STATUS_TRANSLATED,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    project = Project(
        root_path="/tmp/manga",
        stage="translated",
        images=[img],
        translation_meta=TranslationMeta(model="qwen2.5:7b", chunk_count=1),
    )
    d = project.to_dict()
    restored = Project.from_dict(d)
    assert restored.root_path == "/tmp/manga"
    assert restored.stage == "translated"
    assert len(restored.images) == 1
    assert restored.images[0].blocks[0].translation == "你好"
    assert restored.translation_meta.model == "qwen2.5:7b"


def test_project_all_blocks():
    block1 = TextBlock(id="b1", image_path="p1", bbox=(0, 0, 10, 10), text="a")
    block2 = TextBlock(id="b2", image_path="p2", bbox=(0, 0, 10, 10), text="b")
    project = Project(
        root_path="/tmp",
        images=[
            ImageRecord(path="p1", blocks=[block1]),
            ImageRecord(path="p2", blocks=[block2]),
        ],
    )
    all_blocks = project.all_blocks()
    assert len(all_blocks) == 2
    assert {b.id for b in all_blocks} == {"b1", "b2"}


def test_project_update_block():
    block = TextBlock(id="b1", image_path="p", bbox=(0, 0, 10, 10), text="a")
    project = Project(root_path="/tmp", images=[ImageRecord(path="p", blocks=[block])])

    assert project.update_block("b1", translation="译文", status=STATUS_TRANSLATED)
    assert block.translation == "译文"
    assert block.status == STATUS_TRANSLATED

    # 不存在的 id
    assert not project.update_block("nonexistent", translation="x")


def test_status_reviewed_constant():
    """STATUS_REVIEWED 表示人工校对通过的单个块。"""
    assert STATUS_REVIEWED == "reviewed"


def test_stage_awaiting_review_constant():
    """STAGE_AWAITING_REVIEW 表示翻译完成等待人工校对的中间态。"""
    assert STAGE_AWAITING_REVIEW == "awaiting_review"


def test_stage_approved_constant():
    """STAGE_APPROVED 表示校对通过、待嵌字的阶段。"""
    assert STAGE_APPROVED == "approved"


def test_project_errors_default_empty():
    """新建 Project 的 errors 默认为空列表。"""
    project = Project(root_path="/tmp")
    assert project.errors == []


def test_project_errors_roundtrip():
    """errors 字段经 to_dict → from_dict 往返保持一致。"""
    project = Project(
        root_path="/tmp/manga",
        errors=["[translating] OllamaConnectionError: connection refused"],
    )
    restored = Project.from_dict(project.to_dict())
    assert restored.errors == ["[translating] OllamaConnectionError: connection refused"]


def test_project_errors_backward_compatible():
    """旧 project.json 无 errors 字段时 from_dict 返回空列表，保持向后兼容。"""
    legacy_data = {
        "root_path": "/tmp/manga",
        "stage": "translated",
    }
    restored = Project.from_dict(legacy_data)
    assert restored.errors == []
