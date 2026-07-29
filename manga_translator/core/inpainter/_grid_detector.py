"""V1.18.6 网格周期检测：自相关分析。

对 bbox 外围环带像素做自相关找峰值间距，转换为网格周期。
用于 grid_fill 后端决定每层拷贝带宽。

设计要点：
    - 自相关法（非 FFT）：方波信号（网格线）的 FFT 频谱有大量谐波，
      基频能量分散，短信号易被谐波盖过；自相关在基频周期处有明确峰值，
      不受谐波干扰，对方波/脉冲信号更鲁棒
    - 分方向分析：水平方向（上方环带）和垂直方向（左方环带）分别检测
    - 取两个方向周期的较小值作为带宽（覆盖更细的网格）
    - 某方向无外围像素（bbox 紧贴边缘）时跳过该方向
    - 样本不足或无明显周期时返回 0，由调用方回退单色填充
    - manual_period > 0 时跳过检测直接返回
"""
from __future__ import annotations

import logging

import numpy as np
from PIL import Image

from .base import BBox

logger = logging.getLogger("manga_translator")

# 最小样本数（短于此时无法可靠检测周期）
_MIN_SAMPLES = 32

# 自相关峰值阈值：归一化自相关（lag=0 时为1.0）超过此值视为找到周期
# 方波信号在基频周期处自相关=1.0（完美对齐），半周期处约 0.5-0.7
# 设 0.5 可检测到半周期，设 0.7 更严格只找完整周期
_AUTOCORR_THRESHOLD = 0.5


def detect_grid_period(
    img: Image.Image,
    bbox: BBox,
    corner_trim_ratio: float = 0.2,
    ring_ratio: float = 0.05,
    manual_period: int = 1,
) -> int:
    """检测 bbox 外围背景的网格周期。

    Args:
        img: 原图（RGB）
        bbox: 待修复区域（已 clamp 到图像边界）
        corner_trim_ratio: 避角比例（与 SolidFill 共享语义）
        ring_ratio: 环带宽度系数（与 SolidFill 共享语义）
        manual_period: 手动指定周期，>1 时跳过 FFT 直接返回；
            1=自动检测（哨兵值，网格周期不可能为 1）

    Returns:
        网格周期（像素数），>=2；无法检测时返回 0
    """
    # V1.19.3：哨兵值从 0 改为 1（1 是 truthy，避免前端 || 短路清空）
    if manual_period > 1:
        return manual_period

    arr = np.array(img)
    width, height = img.size
    x1, y1, x2, y2 = bbox
    w = x2 - x1
    h = y2 - y1

    # 中心区（避开四角气泡黑线）
    trim_x = int(w * corner_trim_ratio)
    trim_y = int(h * corner_trim_ratio)
    cx1 = x1 + trim_x
    cy1 = y1 + trim_y
    cx2 = x2 - trim_x
    cy2 = y2 - trim_y
    if cx2 <= cx1 or cy2 <= cy1:
        cx1, cy1, cx2, cy2 = x1, y1, x2, y2

    ring_w = max(5, int((w + h) * ring_ratio))

    # 水平方向：取 bbox 上方环带（多条行），沿 x 方向分析
    x_period = _detect_period_along_axis(
        arr, width, height,
        band_x1=cx1, band_x2=cx2,
        band_y1=max(0, y1 - ring_w), band_y2=y1,
        axis=1,  # 沿 x 方向
    )

    # 垂直方向：取 bbox 左方环带（多条列），沿 y 方向分析
    y_period = _detect_period_along_axis(
        arr, width, height,
        band_x1=max(0, x1 - ring_w), band_x2=x1,
        band_y1=cy1, band_y2=cy2,
        axis=0,  # 沿 y 方向
    )

    periods = [p for p in (x_period, y_period) if p > 0]
    if not periods:
        logger.debug("bbox %s 未检测到网格周期（外围样本不足或无明显周期）", bbox)
        return 0

    # 取较小值：覆盖更细的网格（漫画网格通常 x/y 周期相同，取 min 防御性更强）
    period = min(periods)
    logger.debug(
        "bbox %s 检测到网格周期 %d（x=%d, y=%d）",
        bbox, period, x_period, y_period,
    )
    return period


def _detect_period_along_axis(
    arr: np.ndarray,
    width: int,
    height: int,
    band_x1: int,
    band_x2: int,
    band_y1: int,
    band_y2: int,
    axis: int,
) -> int:
    """对指定方向的环带做 FFT 找周期。

    Args:
        arr: 图像 numpy 数组 (H, W, 3)
        band_x1, band_x2, band_y1, band_y2: 环带区域（已 clamp 到图像边界）
        axis: 1=沿 x 方向分析（取多行均值），0=沿 y 方向分析（取多列均值）

    Returns:
        周期（像素数），>=2；无法检测时返回 0
    """
    # clamp 到图像边界
    bx1 = max(0, band_x1)
    bx2 = min(width, band_x2)
    by1 = max(0, band_y1)
    by2 = min(height, band_y2)
    if bx2 <= bx1 or by2 <= by1:
        return 0

    region = arr[by1:by2, bx1:bx2]  # shape (band_h, band_w, 3)
    if region.shape[axis] < _MIN_SAMPLES:
        return 0

    # 沿指定轴求均值：取多行/列的平均，再对 RGB 求均值，得到 1D 信号
    # axis=1（沿 x）：对 (band_h, band_w, 3) 在 axis=0 和 axis=2 求均值 → shape (band_w,)
    # axis=0（沿 y）：在 axis=1 和 axis=2 求均值 → shape (band_h,)
    other_axis = tuple(i for i in (0, 1, 2) if i != axis)
    signal = region.mean(axis=other_axis)  # shape (N,)

    return _fft_find_period(signal)


def _fft_find_period(signal: np.ndarray) -> int:
    """对 1D 信号做自相关找周期。

    Args:
        signal: 1D 灰度信号

    Returns:
        周期（像素数），>=2；无明显周期时返回 0

    算法：归一化自相关。
        autocorr[lag] = sum(sig[i] * sig[i+lag]) / sum(sig[i]^2)
        在周期 T 处 autocorr[T] ≈ 1.0（信号与自身平移 T 后重合）。
        找第一个超过 _AUTOCORR_THRESHOLD 的 lag 即为周期。

    优势（对比 FFT）：
        - 方波信号的自相关在基频周期处有明确峰值（1.0），不受谐波干扰
        - FFT 的方波频谱有大量谐波，短信号基频能量分散，易被谐波盖过
        - 自相关不需要补零，无 sinc 旁瓣问题
    """
    n = len(signal)
    if n < _MIN_SAMPLES:
        return 0

    # 去直流
    sig = signal.astype(np.float64) - signal.mean()
    if np.all(sig == 0):
        return 0  # 常数信号无周期

    # FFT 加速自相关：autocorr = IFFT(|FFT(sig)|^2)
    # 补零到 2*n 避免循环卷积的环绕效应
    fft = np.fft.rfft(sig, n=2 * n)
    power = np.abs(fft) ** 2
    autocorr = np.fft.irfft(power, n=2 * n)[:n]

    # 归一化（lag=0 时 autocorr = sum(sig^2)）
    norm = autocorr[0]
    if norm == 0:
        return 0
    autocorr = autocorr / norm

    # 找第一个局部峰值（同时超过阈值）
    # 局部峰值：autocorr[lag] >= autocorr[lag-1] 且 autocorr[lag] > autocorr[lag+1]
    # 这样可以避免正弦信号在 lag=2 时虽然超过阈值但仍在上升中被误判
    # （正弦信号自相关 = cos(2π lag/T)，在 lag=2 处可能 ≈0.707 ≥ 阈值，
    # 但 lag=1 处更高，不是峰值；直到 lag=T 才是真正的局部峰值）
    for lag in range(2, n - 1):
        if (
            autocorr[lag] >= _AUTOCORR_THRESHOLD
            and autocorr[lag] >= autocorr[lag - 1]
            and autocorr[lag] > autocorr[lag + 1]
        ):
            return lag

    return 0
