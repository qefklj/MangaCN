"""V2.2.0 干净裁切工具。

从原图 + mask 生成"干净裁切图"：把文字像素从原图中抠出，贴到纯白底上，
消除背景干扰，提高 OCR 识别精度。

处理流程：
1. mask 膨胀（5×5 椭圆核，2 次迭代）
2. 文字像素抠出（mask 区域贴原图像素，其余纯白）
3. 加边距（pad_ratio 比例白色边距）
4. 短边放大（min_short_side=448）
5. 对齐 28 倍数（Qwen-VL patch size）
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image


@dataclass(frozen=True)
class CleanCropResult:
    """干净裁切结果。

    Attributes:
        image: 处理后的 PIL RGB 图像（纯白底 + 文字像素 + 边距 + 放大 + 对齐）
        original_crop: 原始裁切图（不含 mask 处理），供 SFX 路由额外保留
    """
    image: Image.Image
    original_crop: Image.Image


def _clamp_bbox(
    bbox: tuple[int, int, int, int],
    img_w: int,
    img_h: int,
) -> tuple[int, int, int, int]:
    """将 bbox 坐标 clamp 到图像边界内。"""
    x1, y1, x2, y2 = bbox
    x1 = max(0, min(x1, img_w - 1))
    y1 = max(0, min(y1, img_h - 1))
    x2 = max(x1 + 1, min(x2, img_w))
    y2 = max(y1 + 1, min(y2, img_h))
    return (x1, y1, x2, y2)


def make_clean_crop(
    image: Image.Image,
    mask: np.ndarray,
    bbox: tuple[int, int, int, int],
    pad_ratio: float = 0.18,
    min_short_side: int = 448,
    align: int = 28,
    dilate_kernel_size: int = 5,
    dilate_iterations: int = 2,
) -> CleanCropResult:
    """生成干净裁切图。

    Args:
        image: 原图 PIL RGB Image
        mask: 文字 mask，形状 (H, W) 的 uint8 数组，非零值为文字区域。
              应与原图同尺寸。
        bbox: 文字区域 bbox (x1, y1, x2, y2) 像素坐标
        pad_ratio: 边距比例，相对于 bbox 短边，默认 0.18
        min_short_side: 短边最小像素，默认 448（Qwen-VL 推荐尺寸）
        align: 对齐倍数，默认 28（Qwen-VL patch size）
        dilate_kernel_size: mask 膨胀核大小，默认 5
        dilate_iterations: mask 膨胀次数，默认 2

    Returns:
        CleanCropResult，包含处理后的图像和原始裁切图

    Raises:
        ValueError: mask 与 image 尺寸不匹配，或 bbox 非法
    """
    img_w, img_h = image.size

    # 校验 mask 尺寸
    if mask.shape[:2] != (img_h, img_w):
        raise ValueError(
            f"mask 尺寸 {mask.shape[:2]} 与图像尺寸 {(img_h, img_w)} 不匹配"
        )

    # clamp bbox
    x1, y1, x2, y2 = _clamp_bbox(bbox, img_w, img_h)

    # 保存原始裁切图
    original_crop = image.crop((x1, y1, x2, y2))

    # 1. mask 膨胀
    if mask.dtype != np.uint8:
        mask_uint8 = (mask > 0).astype(np.uint8) * 255
    else:
        mask_uint8 = mask

    if dilate_kernel_size > 0 and dilate_iterations > 0:
        kernel = cv2.getStructuringElement(
            cv2.MORPH_ELLIPSE, (dilate_kernel_size, dilate_kernel_size)
        )
        mask_dilated = cv2.dilate(mask_uint8, kernel, iterations=dilate_iterations)
    else:
        mask_dilated = mask_uint8

    # 2. 文字像素抠出（mask 区域贴原图像素，其余纯白）
    img_arr = np.asarray(image.convert("RGB"))
    crop_arr = img_arr[y1:y2, x1:x2]
    mask_crop = mask_dilated[y1:y2, x1:x2]

    # 纯白底
    result_arr = np.full_like(crop_arr, 255, dtype=np.uint8)
    if mask_crop.sum() > 0:
        result_arr[mask_crop > 0] = crop_arr[mask_crop > 0]

    result_img = Image.fromarray(result_arr)

    # 3. 加边距
    bbox_w = x2 - x1
    bbox_h = y2 - y1
    pad = int(min(bbox_w, bbox_h) * pad_ratio)
    pad = max(pad, 0)
    new_w = bbox_w + 2 * pad
    new_h = bbox_h + 2 * pad

    padded = Image.new("RGB", (new_w, new_h), (255, 255, 255))
    padded.paste(result_img, (pad, pad))
    result_img = padded

    # 4. 短边放大
    w, h = result_img.size
    if min(w, h) < min_short_side:
        scale = min_short_side / min(w, h)
        new_w = max(1, int(round(w * scale)))
        new_h = max(1, int(round(h * scale)))
        result_img = result_img.resize((new_w, new_h), Image.LANCZOS)

    # 5. 对齐 28 倍数
    w, h = result_img.size
    align_w = ((w + align - 1) // align) * align
    align_h = ((h + align - 1) // align) * align
    if align_w != w or align_h != h:
        aligned = Image.new("RGB", (align_w, align_h), (255, 255, 255))
        aligned.paste(result_img, (0, 0))
        result_img = aligned

    return CleanCropResult(image=result_img, original_crop=original_crop)