"""SolidFill 纯色填充后端：避角采样 + 均值颜色填充。

V1.18.1：从原 white.py 演进，重命名为 SolidFill 以反映实际行为
（自动检测背景色后用纯色填充，非硬编码白色）。
采样优化：bbox 内部中心区外围环带采样，避开四角气泡黑线干扰。
"""
from __future__ import annotations

import numpy as np

from ._color_base import _ColorFillInpainterBase


class SolidFillInpainter(_ColorFillInpainterBase):
    """纯色填充修复器：取采样环带像素均值填充 bbox。

    V1.18.1：避角采样 + 均值统计。适用于气泡内文字（背景为纯色或近似纯色）。
    对于复杂背景上的文字效果有限，请改用 lama_large 或 manga 后端。
    """

    name = "solid_fill"

    def _aggregate_color(self, pixels: np.ndarray) -> tuple[int, int, int]:
        """取采样像素 RGB 均值作为填充颜色。"""
        mean = np.mean(pixels, axis=0).astype(np.uint8)
        return tuple(int(v) for v in mean)
