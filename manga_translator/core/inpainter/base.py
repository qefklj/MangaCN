"""修复后端统一接口。

每个后端实现 InpainterBackend 协议，接收图像 + bbox，返回修复后的图像。
新后端只需实现 fill()，并在 factory.create_inpainter() 注册。
"""
from __future__ import annotations

from typing import Protocol, runtime_checkable

from PIL import Image

# bbox 类型：像素坐标 (x1, y1, x2, y2)，左上原点
BBox = tuple[int, int, int, int]


@runtime_checkable
class InpainterBackend(Protocol):
    """修复后端协议。"""

    @property
    def name(self) -> str:
        """后端名称（white / lama_large / manga）。"""
        ...

    def fill(self, image: Image.Image, bbox: BBox) -> Image.Image:
        """修复 image 中 bbox 指定的区域。

        返回新的 Image（不修改原图）。bbox 越界由实现负责 clamp。
        """
        ...


def clamp_bbox(bbox: BBox, width: int, height: int) -> BBox:
    """将 bbox 限制在图像边界内。"""
    x1, y1, x2, y2 = bbox
    x1 = max(0, min(x1, width))
    y1 = max(0, min(y1, height))
    x2 = max(0, min(x2, width))
    y2 = max(0, min(y2, height))
    return (x1, y1, x2, y2)


def expand_bbox(bbox: BBox, ratio: float, width: int, height: int) -> BBox:
    """向外扩展 bbox（AI 修复后端用，提供上下文）。

    ratio=0.1 表示向外扩展 10%。结果 clamp 到图像边界。
    """
    x1, y1, x2, y2 = bbox
    w = x2 - x1
    h = y2 - y1
    dx = int(w * ratio)
    dy = int(h * ratio)
    expanded = (x1 - dx, y1 - dy, x2 + dx, y2 + dy)
    return clamp_bbox(expanded, width, height)
