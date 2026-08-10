"""纯色填充修复后端共享基类：避角采样 + 子类聚合颜色。

V1.18.1：从原 white.py 提取共享逻辑，子类只需覆盖 _aggregate_color。
采样策略：bbox 外部四条边环带采样（V1.18.3），避开四角气泡黑线。
"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod

import numpy as np
from PIL import Image, ImageDraw

from .base import (
    BBox,
    clamp_bbox,
    compute_total_dilate_px,
    load_and_dilate_mask,
    mask_to_fill_bbox,
)

logger = logging.getLogger("manga_translator")

# 检测失败时（bbox 覆盖整图无外围像素）的回退颜色
_FALLBACK_COLOR = (255, 255, 255)


class _ColorFillInpainterBase(ABC):
    """纯色填充修复器基类：避角采样 + 子类聚合颜色。

    采样策略（V1.18.1）：
        - 中心采样区 = bbox 四角内缩 corner_trim_ratio 比例
        - 采样环带 = 中心区向外扩展 ring_w 像素
        - 排除中心区本身，只采环带像素
        - 中心区宽或高 <= 0（corner_trim_ratio 过大）时，
          退化为整个 bbox 外围环带采样（不裁剪四角）

    子类需实现：
        - name: 后端名称
        - _aggregate_color: 从采样像素数组计算填充颜色

    fill_many 行为：在原图上对每个 bbox 独立采样 + 独立计算颜色，
    一次 ImageDraw.Draw 批量填充（每 bbox 用自己的颜色），不互相干扰。
    """

    def __init__(
        self,
        corner_trim_ratio: float = 0.2,
        ring_ratio: float = 0.05,
    ) -> None:
        self.corner_trim_ratio = corner_trim_ratio
        self.ring_ratio = ring_ratio

    @property
    @abstractmethod
    def name(self) -> str:
        """后端名称（solid_fill / dominant_fill）。"""
        ...

    @abstractmethod
    def _aggregate_color(self, pixels: np.ndarray) -> tuple[int, int, int]:
        """从采样像素数组计算填充颜色，由子类实现。"""
        ...

    def _sample_ring_pixels(self, img: Image.Image, bbox: BBox) -> np.ndarray:
        """避角采样：bbox 外部四条边的环带像素（完全排除 bbox 内部）。

        V1.18.3 修复：采样区域从「bbox 内部中心区外围环带」改为
        「bbox 外部四条边」，完全排除 bbox 内部所有像素（包括文字像素），
        仅采 bbox 边缘向外延伸的背景色。

        采样流程（贴合用户原始描述）：
            1. 计算中心区 = bbox 四角内缩 corner_trim_ratio
               （中心区长度 = 避开四角后的有效边长）
            2. 环带宽度 ring_w = bbox 周长 * ring_ratio
            3. 构造四条边采样区域（bbox 外部）：
               - 上边：x 在 [cx1, cx2]，y 在 [y1-ring_w, y1]
               - 下边：x 在 [cx1, cx2]，y 在 [y2, y2+ring_w]
               - 左边：x 在 [x1-ring_w, x1]，y 在 [cy1, cy2]
               - 右边：x 在 [x2, x2+ring_w]，y 在 [cy1, cy2]
            4. 每条边长度 = 中心区长度（自然避开四角）
            5. 四条边都无像素（bbox 覆盖整图）时回退白色

        避角逻辑：四条边的 x/y 范围基于中心区（非 bbox），
        因此 bbox 四个角向外延伸的区域（可能触碰气泡黑线）不在采样范围内。

        Returns:
            shape (N, 3) 的 uint8 数组；无采样像素时为 (0, 3)。
        """
        width, height = img.size
        arr = np.array(img)  # img 已为 RGB
        x1, y1, x2, y2 = bbox
        w = x2 - x1
        h = y2 - y1

        # 中心区：bbox 四角内缩 trim（避开四角后的有效边长）
        trim_x = int(w * self.corner_trim_ratio)
        trim_y = int(h * self.corner_trim_ratio)
        cx1 = x1 + trim_x
        cy1 = y1 + trim_y
        cx2 = x2 - trim_x
        cy2 = y2 - trim_y

        # 中心区宽或高 <= 0（corner_trim_ratio 过大）→ 退化为 bbox 本身
        if cx2 <= cx1 or cy2 <= cy1:
            cx1, cy1, cx2, cy2 = x1, y1, x2, y2

        # 环带宽度：基于 bbox 周长动态计算，最小 5 像素
        ring_w = max(5, int((w + h) * self.ring_ratio))

        # 构造四条边的采样区域（bbox 外部，避开四角）
        regions: list[np.ndarray] = []

        # 上边：x 在 [cx1, cx2]，y 在 [y1-ring_w, y1]
        top_x1, top_y1 = max(0, cx1), max(0, y1 - ring_w)
        top_x2, top_y2 = min(width, cx2), min(height, y1)
        if top_x2 > top_x1 and top_y2 > top_y1:
            regions.append(arr[top_y1:top_y2, top_x1:top_x2])

        # 下边：x 在 [cx1, cx2]，y 在 [y2, y2+ring_w]
        bot_x1, bot_y1 = max(0, cx1), max(0, y2)
        bot_x2, bot_y2 = min(width, cx2), min(height, y2 + ring_w)
        if bot_x2 > bot_x1 and bot_y2 > bot_y1:
            regions.append(arr[bot_y1:bot_y2, bot_x1:bot_x2])

        # 左边：x 在 [x1-ring_w, x1]，y 在 [cy1, cy2]
        left_x1, left_y1 = max(0, x1 - ring_w), max(0, cy1)
        left_x2, left_y2 = min(width, x1), min(height, cy2)
        if left_x2 > left_x1 and left_y2 > left_y1:
            regions.append(arr[left_y1:left_y2, left_x1:left_x2])

        # 右边：x 在 [x2, x2+ring_w]，y 在 [cy1, cy2]
        right_x1, right_y1 = max(0, x2), max(0, cy1)
        right_x2, right_y2 = min(width, x2 + ring_w), min(height, cy2)
        if right_x2 > right_x1 and right_y2 > right_y1:
            regions.append(arr[right_y1:right_y2, right_x1:right_x2])

        if not regions:
            logger.warning(
                "bbox %s 采样环带为空（bbox 覆盖整图无外围像素），回退白色填充",
                bbox,
            )
            return np.zeros((0, 3), dtype=np.uint8)

        return np.concatenate([r.reshape(-1, 3) for r in regions], axis=0)

    def fill(self, image: Image.Image, bbox: BBox, mask=None) -> Image.Image:
        """采样 → 计算颜色 → ImageDraw 填充 bbox 区域，返回新图像。"""
        img = image.convert("RGB").copy()
        width, height = img.size
        clamped = clamp_bbox(bbox, width, height)

        pixels = self._sample_ring_pixels(img, clamped)
        if len(pixels) == 0:
            bg_color = _FALLBACK_COLOR
        else:
            bg_color = self._aggregate_color(pixels)

        draw = ImageDraw.Draw(img)
        x1, y1, x2, y2 = clamped
        # ImageDraw.rectangle 需要左上和右下；x2==x1 或 y2==y1 时不绘制
        if x2 > x1 and y2 > y1:
            draw.rectangle([x1, y1, x2 - 1, y2 - 1], fill=bg_color)
        return img

    def fill_many(
        self,
        image: Image.Image,
        bboxes: list[BBox],
        fill_expand_ratio: float = 0.0,
        mask_paths: list[str | None] | None = None,
        mask_dilate_px: int = 0,
        color_block_report: list[str] | None = None,  # V2.3.9
        report_ids: list[str] | None = None,          # V2.3.9
    ) -> Image.Image:
        """每 bbox 独立采样 + 独立计算颜色，按 mask 形状填充纯色。

        在原图上对每个 bbox 独立采样（不被前一个 bbox 填充结果干扰），
        计算各自的填充颜色后填充。bboxes 为空时返回原图 RGB 副本。

        V1.18.6 新增 fill_expand_ratio：仅控制贴回时扩大范围，
        采样仍按原 bbox（保证颜色不受扩边影响），填充时用 expand 后的 bbox。
        消除 bbox 边缘残留的文字点（OCR bbox 未完全包住文字时）。
        V2.0.4.4：用 mask 决定填回范围（与 LaMa 后端统一），mask 缺失时回退 bbox + expand。
        V2.1.0.4：mask 有效时按膨胀后 mask 形状填充纯色（非矩形），
        三者叠加 = mask 形状 + mask_dilate_px 膨胀 + fill_expand_ratio 转换的额外膨胀像素。
        mask 缺失时回退 bbox + fill_expand_ratio 矩形填充。
        V2.3.9：color_block_report / report_ids 仅签名兼容（embed 层统一透传），
        纯色后端无色块检测概念，忽略不收集。
        """
        img = image.convert("RGB").copy()
        if not bboxes:
            return img
        width, height = img.size

        # 每 bbox 独立采样 + 独立计算颜色（基于原图，不互相干扰）
        # 采样仍用原 bbox（颜色不受 fill_expand_ratio 影响）
        colors: list[tuple[int, int, int]] = []
        clamped_bboxes: list[BBox] = []
        for b in bboxes:
            clamped = clamp_bbox(b, width, height)
            clamped_bboxes.append(clamped)
            pixels = self._sample_ring_pixels(img, clamped)
            if len(pixels) == 0:
                colors.append(_FALLBACK_COLOR)
            else:
                colors.append(self._aggregate_color(pixels))

        # V2.1.0.4：按 mask 形状（膨胀+扩边）填充纯色，mask 缺失时回退矩形
        # mask_paths 传入的是绝对路径（由 embed.py 负责路径解析）
        draw = ImageDraw.Draw(img)
        for i, (clamped, color) in enumerate(zip(clamped_bboxes, colors)):
            mask_path = mask_paths[i] if mask_paths and i < len(mask_paths) else None
            # 计算总膨胀像素 = mask_dilate_px + fill_expand_ratio 转换的像素
            total_dilate = compute_total_dilate_px(
                mask_dilate_px, fill_expand_ratio, clamped,
            )
            # 加载并膨胀 mask
            mask_img = load_and_dilate_mask(mask_path, total_dilate, width, height)
            if mask_img is not None:
                # 按 mask alpha 填充纯色（只填充 mask 白色区域，保留非文字区域原图）
                color_layer = Image.new("RGB", (width, height), color)
                img.paste(color_layer, (0, 0), mask_img)
            else:
                # 回退：bbox + fill_expand_ratio 矩形填充
                fill_bbox = mask_to_fill_bbox(
                    mask_path, clamped, fill_expand_ratio, width, height,
                )
                x1, y1, x2, y2 = fill_bbox
                if x2 > x1 and y2 > y1:
                    draw.rectangle([x1, y1, x2 - 1, y2 - 1], fill=color)
        return img
