"""纯白填充后端：在 bbox 区域填充 #FFFFFF。

零依赖、瞬间完成。适用于气泡内文字（背景原本为白）。
对于复杂背景上的文字会留下明显白块，请改用 lama_large 或 manga 后端。
"""
from __future__ import annotations

from PIL import Image, ImageDraw

from .base import BBox, clamp_bbox


class WhiteFillInpainter:
    """纯白填充修复器。"""

    name = "white"

    def fill(self, image: Image.Image, bbox: BBox) -> Image.Image:
        """在 bbox 区域填充白色，返回新图像。"""
        # 转为 RGB 统一处理（PNG 可能是 RGBA/P 模式）
        img = image.convert("RGB").copy()
        width, height = img.size
        clamped = clamp_bbox(bbox, width, height)

        draw = ImageDraw.Draw(img)
        x1, y1, x2, y2 = clamped
        # bbox 为 (x1,y1,x2,y2)，ImageDraw.rectangle 需要左上和右下
        # 当 x2==x1 或 y2==y1 时不绘制
        if x2 > x1 and y2 > y1:
            draw.rectangle([x1, y1, x2 - 1, y2 - 1], fill=(255, 255, 255))
        return img
