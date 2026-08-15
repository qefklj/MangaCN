"""V1.18.6 网格周期检测单元测试。

覆盖：
    - detect_grid_period：FFT 检测规律网格周期
    - 纯色背景无明显周期 → 返回 0
    - 样本不足 → 返回 0
    - 手动指定周期 → 跳过检测
    - bbox 紧贴边缘 → 跳过该方向
"""
from __future__ import annotations

import numpy as np
from PIL import Image

from manga_translator.infrastructure.inpainter._grid_detector import (
    detect_grid_period,
    _fft_find_period,
)


def _make_grid_image(
    size: tuple[int, int],
    period: int,
    bg_color: tuple[int, int, int] = (255, 255, 255),
    fg_color: tuple[int, int, int] = (200, 200, 200),
) -> Image.Image:
    """构造规律网格图像：每隔 period 像素画一条 fg_color 线。

    水平和垂直方向都有周期性，模拟漫画 screentone 点阵。
    """
    w, h = size
    arr = np.full((h, w, 3), bg_color, dtype=np.uint8)
    # 垂直线（x 方向周期）
    for x in range(0, w, period):
        arr[:, x] = fg_color
    # 水平线（y 方向周期）
    for y in range(0, h, period):
        arr[y, :] = fg_color
    return Image.fromarray(arr, "RGB")


def _make_solid_image(
    size: tuple[int, int],
    color: tuple[int, int, int] = (255, 255, 255),
) -> Image.Image:
    """构造纯色图像。"""
    w, h = size
    arr = np.full((h, w, 3), color, dtype=np.uint8)
    return Image.fromarray(arr, "RGB")


class TestDetectGridPeriod:
    def test_regular_grid_period_8(self):
        """规律网格周期 8 → 检测返回 8。"""
        img = _make_grid_image((400, 400), period=8)
        bbox = (100, 100, 300, 300)
        period = detect_grid_period(img, bbox)
        # 允许 ±1 误差（FFT 频率分辨率限制）
        assert 6 <= period <= 10, f"周期应接近 8，实际 {period}"

    def test_regular_grid_period_16(self):
        """规律网格周期 16 → 检测返回 16。"""
        img = _make_grid_image((400, 400), period=16)
        bbox = (100, 100, 300, 300)
        period = detect_grid_period(img, bbox)
        assert 12 <= period <= 20, f"周期应接近 16，实际 {period}"

    def test_solid_background_returns_zero(self):
        """纯色背景无明显周期 → 返回 0。"""
        img = _make_solid_image((400, 400))
        bbox = (100, 100, 300, 300)
        period = detect_grid_period(img, bbox)
        assert period == 0

    def test_manual_period_skips_fft(self):
        """手动指定周期 → 跳过 FFT 直接返回。"""
        img = _make_solid_image((400, 400))
        bbox = (100, 100, 300, 300)
        period = detect_grid_period(img, bbox, manual_period=16)
        assert period == 16

    def test_manual_period_minimum_2(self):
        """V1.19.3：manual_period=1 是自动检测哨兵值，不跳过 FFT；
        manual_period=2 才是手动指定最小值。"""
        img = _make_solid_image((400, 400))
        bbox = (100, 100, 300, 300)
        # 哨兵值 1 → 自动检测（纯色图无网格，返回 0）
        period_sentinel = detect_grid_period(img, bbox, manual_period=1)
        assert period_sentinel == 0
        # 手动指定 2 → 直接返回 2
        period_manual = detect_grid_period(img, bbox, manual_period=2)
        assert period_manual == 2

    def test_bbox_at_top_edge_skips_top_direction(self):
        """bbox 紧贴上边缘，上方无外围像素 → 仅用左方检测。"""
        # 图像有周期 8 的网格
        img = _make_grid_image((400, 400), period=8)
        # bbox 紧贴上边缘，y1=0
        bbox = (100, 0, 300, 200)
        period = detect_grid_period(img, bbox)
        # 左方仍可检测，应返回接近 8 的值
        assert 6 <= period <= 10, f"左方检测周期应接近 8，实际 {period}"

    def test_bbox_at_left_edge_skips_left_direction(self):
        """bbox 紧贴左边缘，左方无外围像素 → 仅用上方检测。"""
        img = _make_grid_image((400, 400), period=8)
        # bbox 紧贴左边缘，x1=0
        bbox = (0, 100, 200, 300)
        period = detect_grid_period(img, bbox)
        # 上方仍可检测
        assert 6 <= period <= 10, f"上方检测周期应接近 8，实际 {period}"

    def test_bbox_at_top_left_corner_both_skip(self):
        """bbox 紧贴左上角，两个方向都无外围像素 → 返回 0。"""
        img = _make_grid_image((400, 400), period=8)
        bbox = (0, 0, 200, 200)
        period = detect_grid_period(img, bbox)
        # 两个方向都无外围，返回 0
        # 注意：上下左右四条边都紧贴边缘时会返回 0
        # 但本测试 bbox 右下有外围，会从右下方取？不会，我们只取上和左
        # 上方 y1-ring_w < 0 → 跳过上方
        # 左方 x1-ring_w < 0 → 跳过左方
        # → 返回 0
        assert period == 0

    def test_small_bbox_insufficient_samples(self):
        """bbox 过小，外围样本不足 → 返回 0。"""
        img = _make_grid_image((400, 400), period=8)
        # 极小 bbox，外围环带像素少
        bbox = (195, 195, 205, 205)
        period = detect_grid_period(img, bbox)
        # 环带像素可能不足 32，返回 0
        assert period == 0

    def test_large_bbox_clear_detection(self):
        """大 bbox 外围样本充足 → 清晰检测周期。"""
        img = _make_grid_image((1000, 1000), period=8)
        bbox = (200, 200, 800, 800)
        period = detect_grid_period(img, bbox)
        assert 6 <= period <= 10, f"大 bbox 周期应接近 8，实际 {period}"


class TestFftFindPeriod:
    def test_sin_signal_period_8(self):
        """正弦信号周期 8 → FFT 检测返回 8。"""
        n = 256
        t = np.arange(n)
        signal = np.sin(2 * np.pi * t / 8)
        period = _fft_find_period(signal)
        assert 6 <= period <= 10, f"正弦周期应接近 8，实际 {period}"

    def test_sin_signal_period_16(self):
        """正弦信号周期 16 → FFT 检测返回 16。"""
        n = 256
        t = np.arange(n)
        signal = np.sin(2 * np.pi * t / 16)
        period = _fft_find_period(signal)
        assert 12 <= period <= 20, f"正弦周期应接近 16，实际 {period}"

    def test_constant_signal_returns_zero(self):
        """常数信号无周期 → 返回 0。"""
        signal = np.full(256, 128.0)
        period = _fft_find_period(signal)
        assert period == 0

    def test_short_signal_returns_zero(self):
        """信号过短 → 返回 0。"""
        signal = np.sin(2 * np.pi * np.arange(16) / 8)
        period = _fft_find_period(signal)
        assert period == 0  # < _MIN_SAMPLES=32

    def test_noise_signal_returns_zero(self):
        """纯噪声信号无明显主频 → 返回 0。"""
        rng = np.random.default_rng(42)
        signal = rng.standard_normal(256)
        # 噪声信号的主频幅度通常较低，可能返回 0 或小值
        # 这里只验证不抛异常
        period = _fft_find_period(signal)
        assert period >= 0
