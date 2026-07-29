"""测试 mask_to_fill_bbox：从 mask 文件计算填回 bbox。"""
from pathlib import Path
import numpy as np
from PIL import Image
from manga_translator.core.inpainter.base import mask_to_fill_bbox, BBox


def test_mask_path_none_returns_fallback_bbox():
    """mask_path=None → 回退 fallback_bbox（无 expand）。"""
    result = mask_to_fill_bbox(None, (10, 10, 50, 50), 0.0, 100, 100)
    assert result == (10, 10, 50, 50)


def test_mask_path_none_with_expand():
    """mask_path=None + expand>0 → fallback_bbox 扩展。"""
    result = mask_to_fill_bbox(None, (40, 40, 60, 60), 0.5, 100, 100)
    # 扩展 0.5：每边扩 (20*0.5)=10
    assert result == (30, 30, 70, 70)


def test_mask_file_not_exists_returns_fallback(tmp_path: Path):
    """mask 文件不存在 → 回退 fallback_bbox。"""
    fake_path = str(tmp_path / "nonexistent.png")
    result = mask_to_fill_bbox(fake_path, (10, 10, 50, 50), 0.0, 100, 100)
    assert result == (10, 10, 50, 50)


def test_mask_valid_returns_nonzero_bbox(tmp_path: Path):
    """mask 有效 → 返回非零像素外接矩形 + expand。"""
    # 创建 100x100 黑底 mask，在 (40,40)-(60,60) 区域画白
    mask = np.zeros((100, 100), dtype=np.uint8)
    mask[40:60, 40:60] = 255
    mask_path = tmp_path / "mask.png"
    Image.fromarray(mask, "L").save(mask_path)
    # expand=0：返回 mask 外接矩形
    result = mask_to_fill_bbox(str(mask_path), (10, 10, 90, 90), 0.0, 100, 100)
    assert result == (40, 40, 60, 60)


def test_mask_valid_with_expand(tmp_path: Path):
    """mask 有效 + expand>0 → 外接矩形 + 膨胀。"""
    mask = np.zeros((100, 100), dtype=np.uint8)
    mask[40:60, 40:60] = 255
    mask_path = tmp_path / "mask.png"
    Image.fromarray(mask, "L").save(mask_path)
    # expand=0.5：每边扩 (20*0.5)=10
    result = mask_to_fill_bbox(str(mask_path), (10, 10, 90, 90), 0.5, 100, 100)
    assert result == (30, 30, 70, 70)


def test_mask_all_black_returns_fallback(tmp_path: Path):
    """mask 全黑（无非零像素）→ 回退 fallback_bbox + expand。"""
    mask = np.zeros((100, 100), dtype=np.uint8)
    mask_path = tmp_path / "mask.png"
    Image.fromarray(mask, "L").save(mask_path)
    result = mask_to_fill_bbox(str(mask_path), (10, 10, 50, 50), 0.0, 100, 100)
    assert result == (10, 10, 50, 50)


def test_mask_clamped_to_image_bounds(tmp_path: Path):
    """mask 外接矩形 + expand 后 clamp 到图像边界。"""
    mask = np.zeros((100, 100), dtype=np.uint8)
    mask[0:20, 0:20] = 255  # 紧贴左上角
    mask_path = tmp_path / "mask.png"
    Image.fromarray(mask, "L").save(mask_path)
    # expand=0.5：每边扩 10，左上 clamp 到 0
    result = mask_to_fill_bbox(str(mask_path), (0, 0, 50, 50), 0.5, 100, 100)
    assert result == (0, 0, 30, 30)
