"""测试 mask_to_fill_bbox：从 mask 文件计算填回 bbox。"""
from pathlib import Path

import numpy as np
from PIL import Image

from manga_translator.infrastructure.inpainter.base import (
    load_and_dilate_mask,
    mask_to_fill_bbox,
)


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


# ---------------------------------------------------------------------------
# V2.3.9.1：load_and_dilate_mask 膨胀量回归测试
# （修复前 kernel (d,d) 实际膨胀 d/2，填回范围减半）
# ---------------------------------------------------------------------------


def test_load_and_dilate_mask_dilates_full_radius(tmp_path: Path):
    """dilate_px=10：mask 边界向四周实际扩展 10px（水平/垂直）。"""
    mask = np.zeros((60, 60), dtype=np.uint8)
    mask[25:35, 25:35] = 255  # x∈[25,34], y∈[25,34]
    mask_path = tmp_path / "mask.png"
    Image.fromarray(mask, "L").save(mask_path)

    result = load_and_dilate_mask(str(mask_path), 10, 60, 60)
    assert result is not None
    arr = np.array(result)
    ys, xs = np.nonzero(arr > 127)
    # 膨胀 10px：x∈[15,44], y∈[15,44]
    assert xs.min() <= 15, f"左边界 {xs.min()} 应 ≤ 15（膨胀量减半 bug）"
    assert xs.max() >= 44, f"右边界 {xs.max()} 应 ≥ 44（膨胀量减半 bug）"
    assert ys.min() <= 15, f"上边界 {ys.min()} 应 ≤ 15（膨胀量减半 bug）"
    assert ys.max() >= 44, f"下边界 {ys.max()} 应 ≥ 44（膨胀量减半 bug）"


def test_load_and_dilate_mask_zero_no_change(tmp_path: Path):
    """dilate_px=0：返回原始 mask，不膨胀。"""
    mask = np.zeros((30, 30), dtype=np.uint8)
    mask[10:20, 10:20] = 255
    mask_path = tmp_path / "mask.png"
    Image.fromarray(mask, "L").save(mask_path)

    result = load_and_dilate_mask(str(mask_path), 0, 30, 30)
    assert result is not None
    assert np.array_equal(np.array(result), mask)


def test_load_and_dilate_mask_none_returns_none(tmp_path: Path):
    """mask_path=None → 返回 None。"""
    assert load_and_dilate_mask(None, 10, 100, 100) is None


def test_load_and_dilate_mask_wrong_size_returns_none(tmp_path: Path):
    """mask 尺寸与原图不一致 → 返回 None。"""
    mask = np.zeros((30, 30), dtype=np.uint8)
    mask_path = tmp_path / "mask.png"
    Image.fromarray(mask, "L").save(mask_path)
    assert load_and_dilate_mask(str(mask_path), 10, 100, 100) is None
