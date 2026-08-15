"""测试 MaskResolver：嵌字阶段按图缓存检测 + mask 匹配。"""
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
from PIL import Image

from manga_translator.core.detector import TextRegion
from manga_translator.core.mask_resolver import MaskResolver
from manga_translator.models.text_block import TextBlock


def _make_block(block_id="blk_000_000", bbox=(10, 10, 50, 50), mask_path=None, mask_dirty=False):
    return TextBlock(
        id=block_id, image_path="p.jpg", bbox=bbox, text="hi",
        mask_path=mask_path, mask_dirty=mask_dirty,
    )


def _make_resolver(detector, leaf_folder, save_mask_fn=None, save_db_fn=None):
    """V2.1.12：MaskResolver 改为参数注入，测试通过此工厂构造。"""
    return MaskResolver(
        detector, leaf_folder,
        save_mask_fn=save_mask_fn or MagicMock(return_value="mock/mask.png"),
        save_mask_to_db_fn=save_db_fn or MagicMock(),
    )


def test_all_masks_available_skips_detect(tmp_path: Path):
    """全部 mask_dirty=False 且 mask_path 文件存在 → 不调 detect。"""
    mask_path = ".manga_translator/masks/p_blk_000_000.png"
    abs_mask = tmp_path / mask_path
    abs_mask.parent.mkdir(parents=True, exist_ok=True)
    Image.new("L", (100, 100), 0).save(abs_mask)

    block = _make_block(mask_path=mask_path, mask_dirty=False)
    detector = MagicMock()
    resolver = _make_resolver(detector, tmp_path)
    resolver.ensure_masks([block], "p.jpg")
    detector.detect.assert_not_called()
    assert block.mask_dirty is False


def test_mask_dirty_true_triggers_detect(tmp_path: Path):
    """mask_dirty=True → 调 detect → IoU 匹配 → 持久化 mask → 清除标签。"""
    block = _make_block(bbox=(10, 10, 50, 50), mask_dirty=True)
    detector = MagicMock()
    fake_mask = np.zeros((100, 100), dtype=np.uint8)
    fake_mask[10:50, 10:50] = 255
    detector.detect.return_value = [
        TextRegion(bbox=(10, 10, 50, 50), orientation="horizontal", mask=fake_mask),
    ]
    # 嵌字阶段 ensure_masks 不会打开 block.image_path（detector 内部处理），
    # 但 save_mask_to_db 需要图像尺寸 → MaskResolver 会打开图像。
    # 先放一张图供 MaskResolver 读取尺寸。
    Image.new("RGB", (100, 100), (255, 255, 255)).save(tmp_path / "p.jpg")

    mock_save = MagicMock(return_value=".manga_translator/masks/p_blk_000_000.png")
    mock_save_db = MagicMock()
    resolver = _make_resolver(detector, tmp_path, mock_save, mock_save_db)
    resolver.ensure_masks([block], "p.jpg")
    detector.detect.assert_called_once()
    mock_save.assert_called_once()
    mock_save_db.assert_called_once()
    assert block.mask_dirty is False
    assert block.mask_path is not None


def test_detect_failure_preserves_dirty(tmp_path: Path):
    """检测失败（异常）→ 标签保留。"""
    block = _make_block(mask_dirty=True)
    detector = MagicMock()
    detector.detect.side_effect = RuntimeError("model load failed")
    resolver = _make_resolver(detector, tmp_path)
    resolver.ensure_masks([block], "p.jpg")
    assert block.mask_dirty is True


def test_iou_below_threshold_preserves_dirty(tmp_path: Path):
    """IoU < 0.3 → 标签保留。"""
    block = _make_block(bbox=(10, 10, 50, 50), mask_dirty=True)
    detector = MagicMock()
    fake_mask = np.zeros((100, 100), dtype=np.uint8)
    fake_mask[80:90, 80:90] = 255
    detector.detect.return_value = [
        TextRegion(bbox=(80, 80, 90, 90), orientation="horizontal", mask=fake_mask),
    ]
    resolver = _make_resolver(detector, tmp_path)
    resolver.ensure_masks([block], "p.jpg")
    assert block.mask_dirty is True


def test_same_image_multiple_blocks_one_detect(tmp_path: Path):
    """同图多块 mask_dirty=True → 只调一次 detect。"""
    Image.new("RGB", (100, 100), (255, 255, 255)).save(tmp_path / "p.jpg")
    block1 = _make_block("blk_000_000", bbox=(10, 10, 50, 50), mask_dirty=True)
    block2 = _make_block("blk_000_001", bbox=(60, 60, 90, 90), mask_dirty=True)
    detector = MagicMock()
    mask1 = np.zeros((100, 100), dtype=np.uint8)
    mask1[10:50, 10:50] = 255
    mask2 = np.zeros((100, 100), dtype=np.uint8)
    mask2[60:90, 60:90] = 255
    detector.detect.return_value = [
        TextRegion(bbox=(10, 10, 50, 50), orientation="h", mask=mask1),
        TextRegion(bbox=(60, 60, 90, 90), orientation="h", mask=mask2),
    ]
    mock_save = MagicMock()
    mock_save.side_effect = [
        ".manga_translator/masks/p_blk_000_000.png",
        ".manga_translator/masks/p_blk_000_001.png",
    ]
    mock_save_db = MagicMock()
    resolver = _make_resolver(detector, tmp_path, mock_save, mock_save_db)
    resolver.ensure_masks([block1, block2], "p.jpg")
    detector.detect.assert_called_once()
    assert block1.mask_dirty is False
    assert block2.mask_dirty is False


def test_mask_path_file_missing_triggers_detect(tmp_path: Path):
    """mask_path 非 None 但文件不存在 → 触发 detect。"""
    Image.new("RGB", (100, 100), (255, 255, 255)).save(tmp_path / "p.jpg")
    block = _make_block(mask_path=".manga_translator/masks/missing.png", mask_dirty=False)
    detector = MagicMock()
    fake_mask = np.zeros((100, 100), dtype=np.uint8)
    fake_mask[10:50, 10:50] = 255
    detector.detect.return_value = [
        TextRegion(bbox=(10, 10, 50, 50), orientation="h", mask=fake_mask),
    ]
    mock_save = MagicMock(return_value=".manga_translator/masks/p_blk_000_000.png")
    mock_save_db = MagicMock()
    resolver = _make_resolver(detector, tmp_path, mock_save, mock_save_db)
    resolver.ensure_masks([block], "p.jpg")
    detector.detect.assert_called_once()
    assert block.mask_dirty is False
