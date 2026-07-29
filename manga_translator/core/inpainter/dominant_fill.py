"""DominantFill 主色填充后端：避角采样 + 量化众数颜色填充。

V1.18.1：新增后端，对采样像素做 32³ 量化后取众数（主色）填充。
相比 SolidFill 的均值，众数对少量噪声（线稿/网点）更鲁棒：
当背景色占多数时直接取背景色，不被少量异色像素拉偏。
"""
from __future__ import annotations

import numpy as np

from ._color_base import _ColorFillInpainterBase


class DominantFillInpainter(_ColorFillInpainterBase):
    """主色填充修复器：采样像素 32³ 量化后取众数作为填充颜色。

    V1.18.1：避角采样 + 量化众数统计。
    适用于气泡内文字背景，对少量噪声（线稿/网点）比均值更鲁棒。
    对于复杂背景上的文字效果有限，请改用 lama_large 或 manga 后端。
    """

    name = "dominant_fill"

    def _aggregate_color(self, pixels: np.ndarray) -> tuple[int, int, int]:
        """32³ 量化后取众数索引，反量化为分档中心颜色。

        量化：每通道 rgb >> 3（0-31 共 32 档），合并为单索引
              r_idx*1024 + g_idx*32 + b_idx（共 32768 档）。
        反量化：idx * 8 + 4 取分档中心，避免分档边界偏移。

        V1.18.4 修复：当众数颜色 RGB 三通道均 ≥ 252 时，直接返回纯白
        (255, 255, 255)。背景为纯白时量化众数为 (252, 252, 252)
        （248-255 都量化到 31 档，反量化中心 252），不提升会得到偏灰结果。
        """
        # 量化：rgb >> 3，每通道 32 分档（0-31）
        quantized = pixels >> 3
        # 合并为单索引：r_idx * 1024 + g_idx * 32 + b_idx
        r_idx = quantized[:, 0].astype(np.int64)
        g_idx = quantized[:, 1].astype(np.int64)
        b_idx = quantized[:, 2].astype(np.int64)
        indices = r_idx * 1024 + g_idx * 32 + b_idx
        # 取众数索引
        mode_idx = int(np.bincount(indices).argmax())
        # 反量化：分档中心（idx * 8 + 4）
        r = (mode_idx // 1024) * 8 + 4
        g = ((mode_idx // 32) % 32) * 8 + 4
        b = (mode_idx % 32) * 8 + 4

        # V1.18.4：白场提升——众数颜色接近白时直接返回纯白
        # 量化反量化后最大值为 31*8+4=252，对应原始像素 248-255 范围
        if r >= 252 and g >= 252 and b >= 252:
            return (255, 255, 255)

        return (r, g, b)
