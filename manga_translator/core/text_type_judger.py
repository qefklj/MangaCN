"""文字类型判定：区分"复杂背景"（走 SD 修复）与"纯色/网格/接近纯色背景"（走 fill 类）。

V2.3.6 新增。判定方案（用户确认的「方案 C」）：
    bbox 去四角（复用 solid_fill_corner_trim_ratio）→ 排除文字 mask（膨胀后）
    → 统计中心区剩余背景像素 RGB 通道值域范围

V2.3.8 澄清语义：判定的本质不是"气泡 vs 游离文本"，而是背景复杂度——
    任一 RGB 通道 max-min ≤ 30（纯色 / 网点网格 / 接近纯色）→ dialogue（fill 类高效擦除）；
    任一通道 max-min > 30（复杂纹理 / 渐变）→ sfx（SD 重建背景）。
    V2.3.8 起去四角后中心采样区外扩 3 像素，采到更多文字边缘外的真实背景，
    提升背景复杂度估计的稳健性。

设计要点：
    - 纯函数，无状态，不依赖任何后端实例
    - 去四角：气泡为椭圆形，bbox 常框到气泡黑线；两列文字一长一短时 bbox 长边
      可能跨到另一列，内缩后中心区规避
    - mask 过滤：bbox 未精准框住文字时，外扩采样会采到文字像素导致误判；
      直接用 mask 剔除文字笔画，只统计纯背景
    - 阈值 30：直接硬计算通道值域差（max-min），任一通道超过 30 即视为复杂背景。
      与 std 均值相比，值域差对"黑白夹杂"（如 33,23,33 / 156,22,36）更敏感，
      对纯色与网格背景（各通道值域都很小）判 dialogue 更稳健
"""
from __future__ import annotations

import logging

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# 判定阈值：任一 RGB 通道值域差（max-min）≤ 此值判 dialogue（fill 类后端），否则 sfx
_CHANNEL_RANGE_THRESHOLD = 30.0
# mask 膨胀核：剔除文字边缘像素（文字笔画相邻的背景也排除）
_MASK_DILATE_KERNEL = 5
# 背景像素最小数量：少于此时无法可靠统计值域，返回 None
_MIN_BG_PIXELS = 20
# V2.3.8：去四角后中心采样区外扩像素数（采到文字边缘外的更多真实背景）
_TRIM_EXPAND_PX = 3


def judge_text_type(
    img_rgb: np.ndarray,
    bbox: tuple[int, int, int, int],
    text_mask: np.ndarray | None,
    corner_trim_ratio: float = 0.2,
    channel_range_threshold: float = _CHANNEL_RANGE_THRESHOLD,
) -> str | None:
    """判定文字块类型。

    Args:
        img_rgb: 原图 RGB ndarray (H, W, 3)，uint8
        bbox: (x1, y1, x2, y2) 半开坐标
        text_mask: 文字 mask (H, W) uint8 0/255；None 时不做文字过滤
        corner_trim_ratio: 去四角比例（与 solid_fill 的 corner_trim_ratio 同语义），
            0.2 表示各边内缩 20%
        channel_range_threshold: 通道值域差阈值，任一 RGB 通道 (max-min) 超过该值
            判定为复杂背景（sfx）。默认 30。

    Returns:
        "dialogue"（纯色/网格/接近纯色背景，fill 类后端）/ "sfx"（复杂背景，SD 后端）；
        背景像素不足无法判定时返回 None（调用方保持原 text_type 或默认 sfx）
    """
    h, w = img_rgb.shape[:2]
    x1, y1, x2, y2 = bbox
    x1 = max(0, min(x1, w))
    y1 = max(0, min(y1, h))
    x2 = max(0, min(x2, w))
    y2 = max(0, min(y2, h))
    if x2 <= x1 or y2 <= y1:
        return None

    # 去四角：各边内缩 ratio 比例
    bw, bh = x2 - x1, y2 - y1
    trim_x = int(bw * corner_trim_ratio)
    trim_y = int(bh * corner_trim_ratio)
    cx1, cy1, cx2, cy2 = x1 + trim_x, y1 + trim_y, x2 - trim_x, y2 - trim_y
    # V2.3.8：去角边后中心采样区外扩 3 像素，采到更多文字边缘外的真实背景
    cx1 = max(x1, cx1 - _TRIM_EXPAND_PX)
    cy1 = max(y1, cy1 - _TRIM_EXPAND_PX)
    cx2 = min(x2, cx2 + _TRIM_EXPAND_PX)
    cy2 = min(y2, cy2 + _TRIM_EXPAND_PX)
    # 内缩过大时退化为原 bbox（与 solid_fill 行为一致）
    if cx2 <= cx1 or cy2 <= cy1:
        cx1, cy1, cx2, cy2 = x1, y1, x2, y2

    center = img_rgb[cy1:cy2, cx1:cx2]

    # 排除文字 mask（膨胀后）
    # 防御：mask 尺寸与原图不一致时（检测器异常或测试 mock），
    # 切片可能越界为空数组或与 center 形状不匹配，此时跳过 mask 过滤（等价 text_mask=None）
    if text_mask is not None:
        sub_mask = text_mask[cy1:cy2, cx1:cx2] > 127
        if sub_mask.shape == center.shape[:2] and sub_mask.size > 0:
            kernel = np.ones((_MASK_DILATE_KERNEL, _MASK_DILATE_KERNEL), np.uint8)
            text_dil = cv2.dilate(sub_mask.astype(np.uint8), kernel).astype(bool)
            bg = center[~text_dil]
        else:
            bg = center.reshape(-1, 3)
    else:
        bg = center.reshape(-1, 3)

    if bg.shape[0] < _MIN_BG_PIXELS:
        logger.debug("bbox %s 背景像素不足 %d，无法判定 text_type", bbox, _MIN_BG_PIXELS)
        return None

    # 通道值域差：任一 RGB 通道 (max-min) 超过阈值视为复杂背景（sfx）
    channel_range = float((bg.max(axis=0) - bg.min(axis=0)).max())
    if channel_range <= channel_range_threshold:
        return "dialogue"
    return "sfx"
