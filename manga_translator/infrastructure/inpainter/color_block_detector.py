"""SD 修复结果色块检测：判定修复 mask 区域是否出现纯色/慢渐变纯色块。

V2.3.9 新增。方案（用户确认）：
    检测区域 = 该块实际参与 SD 推理/贴回的 mask 区域（文字 mask + SD 膨胀，
    一般大于 bbox）。
    判定 = 平滑度 + 面积占比：
        - 区域内灰度梯度（Laplacian 幅值）低于 grad_threshold 的像素为「平滑像素」
        - 平滑像素占比 >= area_ratio → 判为色块
    语义：
        - 纯色块：梯度≈0，占比接近 1 → True
        - 慢渐变块（一条由浅到深色带）：相邻像素差值小，梯度低 → True
        - 正常纹理（网点/线条/细节）：梯度高 → False
    纯函数、无状态，不依赖任何后端实例。位于 infrastructure/inpainter 层，
    与 sd_inpainting 同包依赖，不违反「infrastructure 不反向依赖 core」。
"""
from __future__ import annotations

import cv2
import numpy as np

# 区域边长下限：小于此值不做检测（面积太小无统计意义）
_DEFAULT_MIN_SIDE = 32


def detect_color_block(
    img_rgb: np.ndarray,
    region_mask: np.ndarray,
    grad_threshold: float = 10.0,
    area_ratio: float = 0.7,
    min_side: int = _DEFAULT_MIN_SIDE,
) -> bool:
    """判定修复结果中 mask 区域是否为纯色/慢渐变色块。

    Args:
        img_rgb: 修复后图像 RGB ndarray (H, W, 3) uint8
        region_mask: 该区域实际参与 SD 推理/贴回的 mask (H, W) uint8 0/255
        grad_threshold: 平滑度阈值（灰度 Laplacian 幅值），低于视为平滑像素
        area_ratio: 平滑像素占比阈值，>= 该值判为色块
        min_side: 最小检测区域边长（mask 外接矩形宽高均需 >= 该值）

    Returns:
        True = 该区域为纯色/慢渐变色块；False = 非色块或区域过小/无效
    """
    h, w = img_rgb.shape[:2]
    if region_mask is None or region_mask.shape != (h, w):
        return False
    mask_bin = region_mask > 127
    ys, xs = np.nonzero(mask_bin)
    if xs.size == 0:
        return False

    x1, y1, x2, y2 = xs.min(), ys.min(), xs.max(), ys.max()
    if (x2 - x1) < min_side or (y2 - y1) < min_side:
        return False

    gray = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    laplacian = cv2.Laplacian(gray, cv2.CV_32F)
    region_grad = np.abs(laplacian[mask_bin])
    if region_grad.size == 0:
        return False

    smooth_ratio = float((region_grad < grad_threshold).mean())
    return smooth_ratio >= area_ratio
