import numpy as np

from manga_translator.infrastructure.inpainter.color_block_detector import (
    detect_color_block,
)


def _mask(h: int, w: int, x1: int, y1: int, x2: int, y2: int) -> np.ndarray:
    m = np.zeros((h, w), dtype=np.uint8)
    m[y1:y2, x1:x2] = 255
    return m


def test_pure_color_block_detected():
    img = np.full((200, 200, 3), 200, dtype=np.uint8)  # 整图纯色
    mask = _mask(200, 200, 40, 40, 160, 160)
    assert detect_color_block(img, mask) is True


def test_slow_gradient_detected():
    # 水平慢渐变：每列亮度递增 1
    grad = np.tile(np.arange(200, dtype=np.uint8), (200, 1))
    img = np.stack([grad] * 3, axis=-1)
    mask = _mask(200, 200, 40, 40, 160, 160)
    assert detect_color_block(img, mask) is True


def test_texture_not_detected():
    rng = np.random.default_rng(0)
    img = rng.integers(0, 256, (200, 200, 3), dtype=np.uint8)  # 随机噪声
    mask = _mask(200, 200, 40, 40, 160, 160)
    assert detect_color_block(img, mask) is False


def test_small_region_not_detected():
    img = np.full((200, 200, 3), 200, dtype=np.uint8)
    mask = _mask(200, 200, 90, 90, 110, 110)  # 20×20 < min_side(32)
    assert detect_color_block(img, mask) is False


def test_mask_size_mismatch_returns_false():
    img = np.full((200, 200, 3), 200, dtype=np.uint8)
    mask = np.zeros((100, 100), dtype=np.uint8)  # 尺寸不一致
    assert detect_color_block(img, mask) is False


def test_empty_mask_returns_false():
    img = np.full((200, 200, 3), 200, dtype=np.uint8)
    mask = np.zeros((200, 200), dtype=np.uint8)
    assert detect_color_block(img, mask) is False


def test_custom_thresholds():
    # 随机噪声图：Laplacian 幅值分布广
    rng = np.random.default_rng(1)
    img = rng.integers(0, 256, (200, 200, 3), dtype=np.uint8)
    mask = _mask(200, 200, 40, 40, 160, 160)
    # 梯度阈值极低 → 几乎无平滑像素 → 不判色块
    assert detect_color_block(img, mask, grad_threshold=0.001, area_ratio=0.9) is False
    # 梯度阈值极高 → 全部像素视为平滑 → 判色块
    assert (
        detect_color_block(img, mask, grad_threshold=100000.0, area_ratio=0.9) is True
    )
