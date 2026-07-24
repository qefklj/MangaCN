"""纯色填充后端：检测 bbox 外围背景色后用近似纯色填充。

零依赖（仅需 numpy）、瞬间完成。适用于气泡内文字（背景为纯色或近似纯色）。
V1.17.9：从硬编码纯白改为自动检测背景色，适配灰底/黑底/白底漫画。
V1.17.10：fill_many 覆写为单次背景色检测 + 批量填充，避免逐块检测偏差。
对于复杂背景上的文字效果有限，请改用 lama_large 或 manga 后端。
"""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw

from .base import BBox, clamp_bbox

# 背景色检测的环带宽度（像素）：bbox 向外扩展此宽度取环带样本
_RING_WIDTH = 5
# 检测失败时（bbox 覆盖整图无外围像素）的回退颜色
_FALLBACK_COLOR = (255, 255, 255)


class WhiteFillInpainter:
    """纯色填充修复器（V1.17.9：自动检测背景色）。

    保留类名 WhiteFillInpainter 以兼容配置中的 "white" 后端名与已有测试，
    但实际行为已从硬编码纯白改为检测 bbox 外围背景色后填充近似纯色。

    V1.17.10：fill_many 基于所有 bbox 之外的区域一次性检测背景色，
    避免逐块检测时因前一块已填充导致后续块检测到错误背景色。
    """

    name = "white"

    def fill(self, image: Image.Image, bbox: BBox) -> Image.Image:
        """检测 bbox 外围背景色后用该颜色填充 bbox 区域，返回新图像。"""
        # 转为 RGB 统一处理（PNG 可能是 RGBA/P 模式）
        img = image.convert("RGB").copy()
        width, height = img.size
        clamped = clamp_bbox(bbox, width, height)

        # V1.17.9：检测 bbox 外围背景色（中位数 RGB）
        bg_color = _detect_bg_color(img, clamped, width, height)

        draw = ImageDraw.Draw(img)
        x1, y1, x2, y2 = clamped
        # bbox 为 (x1,y1,x2,y2)，ImageDraw.rectangle 需要左上和右下
        # 当 x2==x1 或 y2==y1 时不绘制
        if x2 > x1 and y2 > y1:
            draw.rectangle([x1, y1, x2 - 1, y2 - 1], fill=bg_color)
        return img

    def fill_many(self, image: Image.Image, bboxes: list[BBox]) -> Image.Image:
        """V1.17.10：单次背景色检测 + 批量填充。

        基于所有 bbox 之外的环带区域一次性检测背景色（中位数 RGB），
        避免逐块 fill 时前一块已填充影响后续块的背景色检测。
        bboxes 为空时返回原图 RGB 副本。
        """
        img = image.convert("RGB").copy()
        if not bboxes:
            return img
        width, height = img.size

        # 合并所有 bbox 的外围环带，一次性检测背景色
        clamped_bboxes = [clamp_bbox(b, width, height) for b in bboxes]
        bg_color = _detect_bg_color_multi(img, clamped_bboxes, width, height)

        draw = ImageDraw.Draw(img)
        for clamped in clamped_bboxes:
            x1, y1, x2, y2 = clamped
            if x2 > x1 and y2 > y1:
                draw.rectangle([x1, y1, x2 - 1, y2 - 1], fill=bg_color)
        return img


def _detect_bg_color(
    img: Image.Image,
    bbox: BBox,
    width: int,
    height: int,
) -> tuple[int, int, int]:
    """检测 bbox 外围环带的背景色（中位数 RGB）。

    向外扩展 _RING_WIDTH 像素取环带，排除 bbox 内部后计算中位数。
    中位数对少量线稿/网点噪声鲁棒（背景像素占多数时取背景色）。
    如果环带无像素（bbox 覆盖整图），回退到白色。
    """
    x1, y1, x2, y2 = bbox
    # 向外扩展取环带区域
    ex1 = max(0, x1 - _RING_WIDTH)
    ey1 = max(0, y1 - _RING_WIDTH)
    ex2 = min(width, x2 + _RING_WIDTH)
    ey2 = min(height, y2 + _RING_WIDTH)

    arr = np.array(img)
    region = arr[ey1:ey2, ex1:ex2]
    if region.size == 0:
        return _FALLBACK_COLOR

    # 构造环带 mask：True = 背景像素（环带），False = bbox 内部
    # region 内 bbox 的相对坐标
    rx1 = x1 - ex1
    ry1 = y1 - ey1
    rx2 = x2 - ex1
    ry2 = y2 - ey1
    mask = np.ones(region.shape[:2], dtype=bool)
    if rx2 > rx1 and ry2 > ry1:
        mask[ry1:ry2, rx1:rx2] = False

    ring_pixels = region[mask]
    if len(ring_pixels) == 0:
        return _FALLBACK_COLOR

    # 中位数 RGB：对少量噪声鲁棒，背景色占多数时取背景色
    median = np.median(ring_pixels, axis=0).astype(np.uint8)
    return tuple(int(v) for v in median)


def _detect_bg_color_multi(
    img: Image.Image,
    bboxes: list[BBox],
    width: int,
    height: int,
) -> tuple[int, int, int]:
    """检测多个 bbox 共同外围的背景色（V1.17.10 fill_many 用）。

    构造全图 mask：所有 bbox 内部 + 各 bbox 向外扩展 _RING_WIDTH 的环带之外
    的区域均为「背景样本」。取所有 bbox 外扩环带的并集区域作为样本来源，
    排除所有 bbox 内部后计算中位数 RGB。

    与 _detect_bg_color 的区别：一次性处理所有 bbox，避免逐块填充后
    背景色检测受已填充区域影响。bboxes 为空或样本为空时回退白色。
    """
    if not bboxes:
        return _FALLBACK_COLOR

    arr = np.array(img)
    # 构造全图 mask：True = 背景样本（环带），False = bbox 内部或非环带区域
    sample_mask = np.zeros(arr.shape[:2], dtype=bool)

    for bbox in bboxes:
        x1, y1, x2, y2 = bbox
        # 向外扩展取环带区域
        ex1 = max(0, x1 - _RING_WIDTH)
        ey1 = max(0, y1 - _RING_WIDTH)
        ex2 = min(width, x2 + _RING_WIDTH)
        ey2 = min(height, y2 + _RING_WIDTH)
        # 标记环带区域为候选样本
        sample_mask[ey1:ey2, ex1:ex2] = True

    # 排除所有 bbox 内部
    for bbox in bboxes:
        x1, y1, x2, y2 = bbox
        if x2 > x1 and y2 > y1:
            sample_mask[y1:y2, x1:x2] = False

    ring_pixels = arr[sample_mask]
    if len(ring_pixels) == 0:
        return _FALLBACK_COLOR

    median = np.median(ring_pixels, axis=0).astype(np.uint8)
    return tuple(int(v) for v in median)
