"""TextBlock 单元测试。"""
from manga_translator.models.text_block import TextBlock


def test_text_block_ocr_fallback_default_false():
    """新建 TextBlock 的 ocr_fallback 默认 False。"""
    block = TextBlock(
        id="blk_000_000",
        image_path="page.jpg",
        bbox=(0, 0, 10, 10),
        text="",
    )
    assert block.ocr_fallback is False


def test_text_block_ocr_fallback_to_dict_serialized():
    """to_dict 包含 ocr_fallback 字段。"""
    block = TextBlock(
        id="blk_000_000",
        image_path="page.jpg",
        bbox=(0, 0, 10, 10),
        text="",
        ocr_fallback=True,
    )
    d = block.to_dict()
    assert d["ocr_fallback"] is True


def test_text_block_ocr_fallback_from_dict_backward_compat():
    """旧 project.json 无 ocr_fallback 字段时 from_dict 回退 False。"""
    data = {
        "id": "blk_000_000",
        "image_path": "page.jpg",
        "bbox": [0, 0, 10, 10],
        "text": "",
    }
    block = TextBlock.from_dict(data)
    assert block.ocr_fallback is False


def test_text_block_ocr_fallback_from_dict_loaded():
    """from_dict 能正确加载 ocr_fallback=True。"""
    data = {
        "id": "blk_000_000",
        "image_path": "page.jpg",
        "bbox": [0, 0, 10, 10],
        "text": "",
        "ocr_fallback": True,
    }
    block = TextBlock.from_dict(data)
    assert block.ocr_fallback is True


def test_mask_dirty_default_false():
    """新 TextBlock 默认 mask_dirty=False。"""
    block = TextBlock(id="blk_000_000", image_path="p.jpg", bbox=(0, 0, 10, 10), text="hi")
    assert block.mask_dirty is False


def test_mask_dirty_serialization_roundtrip():
    """mask_dirty 序列化/反序列化保持值。"""
    block = TextBlock(
        id="blk_000_000",
        image_path="p.jpg",
        bbox=(0, 0, 10, 10),
        text="hi",
        mask_dirty=True,
    )
    d = block.to_dict()
    assert d["mask_dirty"] is True
    restored = TextBlock.from_dict(d)
    assert restored.mask_dirty is True


def test_mask_dirty_old_project_defaults_false():
    """旧 project.json 无 mask_dirty 字段时默认 False。"""
    old_data = {"id": "blk_000_000", "image_path": "p.jpg", "bbox": [0, 0, 10, 10], "text": "hi"}
    block = TextBlock.from_dict(old_data)
    assert block.mask_dirty is False


# === V2.2.0 新字段测试 ===


def test_text_block_v2_2_0_new_fields_default_none():
    """V2.2.0 新字段默认值应为 None。"""
    block = TextBlock(
        id="blk_000_000",
        image_path="test.jpg",
        bbox=(0, 0, 100, 100),
        text="テスト",
    )
    assert block.text_type is None
    assert block.detection_confidence is None
    assert block.ocr_confidence is None


def test_text_block_v2_2_0_fields_in_to_dict():
    """新字段应包含在 to_dict 输出中。"""
    block = TextBlock(
        id="blk_000_000",
        image_path="test.jpg",
        bbox=(0, 0, 100, 100),
        text="テスト",
        text_type="dialogue",
        detection_confidence=0.9,
        ocr_confidence=1.0,
    )
    d = block.to_dict()
    assert d["text_type"] == "dialogue"
    assert d["detection_confidence"] == 0.9
    assert d["ocr_confidence"] == 1.0


def test_text_block_from_dict_v2_2_0_fields():
    """from_dict 应正确解析 V2.2.0 新字段。"""
    data = {
        "id": "blk_000_000",
        "image_path": "test.jpg",
        "bbox": [0, 0, 100, 100],
        "text": "テスト",
        "text_type": "sfx",
        "detection_confidence": 0.85,
        "ocr_confidence": 0.67,
    }
    block = TextBlock.from_dict(data)
    assert block.text_type == "sfx"
    assert block.detection_confidence == 0.85
    assert block.ocr_confidence == 0.67


def test_text_block_from_dict_legacy_json_compatible():
    """旧 project.json（无 V2.2.0 字段）反序列化应兼容。"""
    legacy_data = {
        "id": "blk_000_000",
        "image_path": "test.jpg",
        "bbox": [0, 0, 100, 100],
        "text": "テスト",
    }
    block = TextBlock.from_dict(legacy_data)
    assert block.text_type is None
    assert block.detection_confidence is None
    assert block.ocr_confidence is None