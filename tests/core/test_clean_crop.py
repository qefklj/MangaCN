"""测试干净裁切工具。"""
import numpy as np
from PIL import Image

from manga_translator.core.clean_crop import (
    CleanCropResult,
    make_clean_crop,
)


def _make_test_image(w: int = 200, h: int = 100) -> Image.Image:
    """创建测试用 RGB 图像（白底 + 中央黑色矩形）。"""
    img = Image.new("RGB", (w, h), (255, 255, 255))
    arr = np.array(img)
    arr[40:60, 80:120] = (0, 0, 0)  # 中央黑色矩形模拟文字
    return Image.fromarray(arr)


def _make_test_mask(w: int = 200, h: int = 100) -> np.ndarray:
    """创建测试用 mask（中央矩形区域为 255）。"""
    mask = np.zeros((h, w), dtype=np.uint8)
    mask[40:60, 80:120] = 255
    return mask


# ---------- 基本功能 ----------

def test_clean_crop_returns_result():
    """应返回 CleanCropResult。"""
    img = _make_test_image()
    mask = _make_test_mask()
    result = make_clean_crop(img, mask, (80, 40, 120, 60))
    assert isinstance(result, CleanCropResult)
    assert isinstance(result.image, Image.Image)
    assert isinstance(result.original_crop, Image.Image)


def test_clean_crop_white_background():
    """处理后的图像背景应为纯白（mask 外区域）。"""
    img = _make_test_image()
    mask = _make_test_mask()
    result = make_clean_crop(img, mask, (80, 40, 120, 60))
    arr = np.asarray(result.image)
    # 左上角（边距区域）应为白色
    assert tuple(arr[0, 0]) == (255, 255, 255)


def test_clean_crop_text_pixels_preserved():
    """mask 区域的文字像素应从原图保留。"""
    img = _make_test_image()
    mask = _make_test_mask()
    result = make_clean_crop(img, mask, (80, 40, 120, 60))
    arr = np.asarray(result.image)
    # 应存在黑色像素（文字区域）
    assert (arr < 128).any(axis=2).any()


def test_clean_crop_aligns_28():
    """输出图像宽高应对齐到 28 倍数。"""
    img = _make_test_image()
    mask = _make_test_mask()
    result = make_clean_crop(img, mask, (80, 40, 120, 60))
    w, h = result.image.size
    assert w % 28 == 0
    assert h % 28 == 0


def test_clean_crop_min_short_side():
    """短边应 >= min_short_side。"""
    img = _make_test_image()
    mask = _make_test_mask()
    result = make_clean_crop(img, mask, (80, 40, 120, 60), min_short_side=448)
    w, h = result.image.size
    assert min(w, h) >= 448


# ---------- 原始裁切图 ----------

def test_original_crop_is_raw_bbox():
    """original_crop 应为原始 bbox 裁切（不含 mask 处理）。"""
    img = _make_test_image()
    mask = _make_test_mask()
    result = make_clean_crop(img, mask, (80, 40, 120, 60))
    # original_crop 尺寸应等于 bbox 尺寸
    assert result.original_crop.size == (40, 20)


# ---------- 边距 ----------

def test_pad_ratio_applied():
    """pad_ratio 应扩展裁切区域（边距区域为白色）。"""
    img = _make_test_image()
    mask = _make_test_mask()
    result = make_clean_crop(img, mask, (80, 40, 120, 60), pad_ratio=0.18)
    arr = np.asarray(result.image)
    h, w = arr.shape[:2]
    # 边距区域（左上角）应为白色
    assert tuple(arr[0, 0]) == (255, 255, 255)
    # 由于边距和缩放，输出尺寸应 >= 原始 bbox 裁切（40x20）经缩放后的理论最小值
    assert w >= 448 and h >= 448


# ---------- 错误路径 ----------

def test_mask_size_mismatch_raises():
    """mask 与图像尺寸不匹配应抛 ValueError。"""
    img = _make_test_image(200, 100)
    mask = np.zeros((50, 50), dtype=np.uint8)  # 错误尺寸
    try:
        make_clean_crop(img, mask, (80, 40, 120, 60))
        assert False, "应抛出 ValueError"
    except ValueError:
        pass


def test_empty_mask_returns_white():
    """全零 mask 应返回纯白裁切图（不抛错）。"""
    img = _make_test_image()
    mask = np.zeros((100, 200), dtype=np.uint8)
    result = make_clean_crop(img, mask, (80, 40, 120, 60))
    arr = np.asarray(result.image)
    # 全白
    assert (arr == 255).all()


def test_bbox_out_of_bounds_clamped():
    """bbox 超出图像边界应自动 clamp。"""
    img = _make_test_image(200, 100)
    mask = _make_test_mask(200, 100)
    # bbox 部分超出
    result = make_clean_crop(img, mask, (150, 50, 250, 150))
    assert isinstance(result, CleanCropResult)
    # 不抛错即可