"""V1.18.6 网格背景填充后端：自相关检测周期 + 四方向逐层向内拷贝。

对规律网格背景（漫画 screentone 点阵、排线）保留网格周期性，
优于 SolidFill/DominantFill 的纯色填充。

核心流程：
    1. detect_grid_period 检测 bbox 外围网格周期
    2. 周期 = 0 → 退化为 DominantFill 单色填充（纯色/样本不足场景）
    3. 周期 > 0 → _fill_grid_bbox 四方向逐层向内拷贝原始背景像素

边界处理：bbox 紧贴图像边缘时，从 bbox 内部对应方向取像素拷贝。
"""
from __future__ import annotations

import logging

import numpy as np
from PIL import Image, ImageDraw

from .base import (
    BBox,
    clamp_bbox,
    compute_total_dilate_px,
    load_and_dilate_mask,
    mask_to_fill_bbox,
)
from ._color_base import _FALLBACK_COLOR
from ._grid_detector import detect_grid_period
from .dominant_fill import DominantFillInpainter

logger = logging.getLogger("manga_translator")

# 最小带宽：避免带宽过小导致填充层数过多（性能与质量权衡）
_MIN_BANDWIDTH = 4


class GridFillInpainter(DominantFillInpainter):
    """网格背景填充修复器：自相关检测周期 + 四方向逐层向内拷贝。

    适用于规律网格背景（漫画 screentone 点阵、排线）。
    对纯色/不规则背景退化为 DominantFill 单色填充。

    V1.18.6：新增后端，方案 C（阶梯式拷贝）。
    """

    name = "grid_fill"

    def __init__(
        self,
        corner_trim_ratio: float = 0.2,
        ring_ratio: float = 0.05,
        manual_period: int = 1,  # V1.19.3：哨兵值 1=自动检测
        interval_ratio: float = 1.0,
    ) -> None:
        super().__init__(
            corner_trim_ratio=corner_trim_ratio,
            ring_ratio=ring_ratio,
        )
        self.manual_period = manual_period
        # interval_ratio 下限 0.1，避免带宽过小
        self.interval_ratio = max(0.1, interval_ratio)

    def fill(self, image: Image.Image, bbox: BBox, mask=None) -> Image.Image:
        """单 bbox 填充：检测周期 → 网格拷贝或退化单色填充。"""
        img = image.convert("RGB").copy()
        width, height = img.size
        clamped = clamp_bbox(bbox, width, height)

        period = detect_grid_period(
            img, clamped,
            corner_trim_ratio=self.corner_trim_ratio,
            ring_ratio=self.ring_ratio,
            manual_period=self.manual_period,
        )

        if period == 0:
            logger.debug("bbox %s 周期检测失败，退化为单色填充", clamped)
            return self._fill_solid(img, clamped)

        bandwidth = max(_MIN_BANDWIDTH, int(period * self.interval_ratio))
        arr = np.array(img)
        _fill_grid_bbox(arr, clamped, bandwidth)
        return Image.fromarray(arr, "RGB")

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
        """多 bbox 填充：每 bbox 独立检测周期 + 独立填充。

        bboxes 为空时返回原图 RGB 副本。
        周期检测基于原图（img 不变），填充修改 arr（共享）。
        假设 bbox 不重叠（spec 已确认）。

        V1.18.6 新增 fill_expand_ratio：仅控制贴回时扩大范围，
        周期检测仍按原 bbox（保证周期不受扩边影响），填充时用 expand 后的 bbox。
        扩边部分按网格周期延伸拷贝，消除 bbox 边缘残留文字点。
        V2.0.4.4：用 mask 决定填回范围（与 LaMa 后端统一），mask 缺失时回退 bbox + expand。
        V2.1.0.4：mask 有效时按膨胀后 mask 形状填充（非矩形），三者叠加。
        先矩形填充 fill_bbox（网格拷贝/纯色），再按 mask alpha 恢复非 mask 区域原图。
        mask 缺失时回退 bbox + fill_expand_ratio 矩形填充。
        V2.3.9：color_block_report / report_ids 仅签名兼容（embed 层统一透传），
        网格拷贝后端无色块检测概念，忽略不收集。
        """
        img = image.convert("RGB").copy()
        if not bboxes:
            return img
        width, height = img.size
        arr = np.array(img)
        # V2.1.0.4：保存原图副本，mask 有效时按 mask alpha 恢复非 mask 区域
        original_arr = arr.copy()

        for i, bbox in enumerate(bboxes):
            clamped = clamp_bbox(bbox, width, height)
            # 周期检测仍用原 bbox（不受 fill_expand_ratio 影响）
            period = detect_grid_period(
                img, clamped,
                corner_trim_ratio=self.corner_trim_ratio,
                ring_ratio=self.ring_ratio,
                manual_period=self.manual_period,
            )
            # V2.0.4.4：用 mask 决定填回范围（与 LaMa 后端统一）
            mask_path = mask_paths[i] if mask_paths and i < len(mask_paths) else None
            fill_bbox = mask_to_fill_bbox(mask_path, clamped, fill_expand_ratio, width, height)
            if period == 0:
                self._fill_solid_arr(arr, fill_bbox)
            else:
                bandwidth = max(_MIN_BANDWIDTH, int(period * self.interval_ratio))
                _fill_grid_bbox(arr, fill_bbox, bandwidth)

            # V2.1.0.4：mask 有效时按 mask alpha 恢复非 mask 区域原图
            # 先矩形填充 fill_bbox，再把 mask=0 的区域恢复为原图，只保留 mask 区域的填充结果
            total_dilate = compute_total_dilate_px(
                mask_dilate_px, fill_expand_ratio, clamped,
            )
            block_mask = load_and_dilate_mask(mask_path, total_dilate, width, height)
            if block_mask is not None:
                mask_arr = np.array(block_mask)
                # mask>0 区域保留填充结果，mask=0 区域恢复原图
                mask_3d = (mask_arr > 0)[:, :, None]
                np.copyto(arr, original_arr, where=~mask_3d)

        return Image.fromarray(arr, "RGB")

    def _fill_solid(self, img: Image.Image, bbox: BBox) -> Image.Image:
        """退化为单色填充（复用 DominantFill 的众数逻辑）。

        用于周期检测失败（纯色背景/样本不足）的场景。
        """
        pixels = self._sample_ring_pixels(img, bbox)
        if len(pixels) == 0:
            bg_color = _FALLBACK_COLOR
        else:
            bg_color = self._aggregate_color(pixels)
        draw = ImageDraw.Draw(img)
        x1, y1, x2, y2 = bbox
        if x2 > x1 and y2 > y1:
            draw.rectangle([x1, y1, x2 - 1, y2 - 1], fill=bg_color)
        return img

    def _fill_solid_arr(self, arr: np.ndarray, bbox: BBox) -> None:
        """退化为单色填充（in-place 修改 arr，用于 fill_many）。

        从 arr 构造临时 Image 采样（避免重复 np.array 复制），
        采样后直接写回 arr。
        """
        img = Image.fromarray(arr, "RGB")
        pixels = self._sample_ring_pixels(img, bbox)
        if len(pixels) == 0:
            bg_color = _FALLBACK_COLOR
        else:
            bg_color = self._aggregate_color(pixels)
        x1, y1, x2, y2 = bbox
        if x2 > x1 and y2 > y1:
            arr[y1:y2, x1:x2] = bg_color


def _fill_grid_bbox(
    arr: np.ndarray,
    bbox: BBox,
    bandwidth: int,
) -> None:
    """四方向逐层向内拷贝原始背景像素，in-place 修改 arr。

    每层填充一个"回字形"环：
        - 上边：从 bbox 上方取 bh 行 → 填入 bbox 上边缘内侧 [y1:y1+bh]
        - 下边：从 bbox 下方取 bh 行 → 填入 bbox 下边缘内侧 [y2-bh:y2]
        - 左边：从 bbox 左方取 bw 列 → 填入 bbox 左边缘内侧 [x1:x1+bw]
          （高度 = [y1+bh:y2-bh]，减去上下已填充部分）
        - 右边：从 bbox 右方取 bw 列 → 填入 bbox 右边缘内侧 [x2-bw:x2]
          （高度同左边）

    边界处理：某方向无外围像素时（bbox 紧贴图像边缘），
    从 bbox 内部对应方向取像素拷贝（可能累积误差，用户已确认接受）。

    当 w < 2*bw 或 h < 2*bh 时，左右/上下填充会重叠，后填充覆盖先填充，
    整个 bbox 仍被完全覆盖（最后一层带宽 = min(bandwidth, 剩余尺寸)）。

    Args:
        arr: 图像 numpy 数组 (H, W, 3)，in-place 修改
        bbox: (x1, y1, x2, y2)，已 clamp 到图像边界
        bandwidth: 每层拷贝带宽（像素），>=1
    """
    height, width = arr.shape[:2]
    x1, y1, x2, y2 = bbox
    w = x2 - x1
    h = y2 - y1

    while w > 0 and h > 0:
        bw = min(bandwidth, w)
        bh = min(bandwidth, h)

        # 上边：从 bbox 上方取 bh 行
        src_y_top = y1 - bh
        if src_y_top >= 0:
            src_top = arr[src_y_top:y1, x1:x1 + w].copy()
        else:
            # 上边无外部：优先从下边外部取（对面），垂直翻转使网格方向一致
            src_y_bot_alt = y2 + bh
            if src_y_bot_alt <= height:
                src_top = arr[y2:y2 + bh, x1:x1 + w][::-1].copy()
            else:
                # 上下都无外部：从 bbox 内部 y1+bh 取，垂直翻转（镜像）
                src_top = arr[y1 + bh:y1 + 2 * bh, x1:x1 + w][::-1].copy()
        arr[y1:y1 + bh, x1:x1 + w] = src_top

        # 下边：从 bbox 下方取 bh 行
        src_y_bot = y2 + bh
        if src_y_bot <= height:
            src_bot = arr[y2:y2 + bh, x1:x1 + w].copy()
        else:
            # 下边无外部：优先从上边外部取（对面），垂直翻转
            src_y_top_alt = y1 - bh
            if src_y_top_alt >= 0:
                src_bot = arr[src_y_top_alt:y1, x1:x1 + w][::-1].copy()
            else:
                # 上下都无外部：从 bbox 内部 y2-2*bh 取，垂直翻转（镜像）
                src_bot = arr[y2 - 2 * bh:y2 - bh, x1:x1 + w][::-1].copy()
        arr[y2 - bh:y2, x1:x1 + w] = src_bot

        # 左右边：高度减去上下 bh（避免覆盖已填充的上下环带）
        inner_y1 = y1 + bh
        inner_y2 = y2 - bh
        inner_h = inner_y2 - inner_y1
        if inner_h > 0 and bw > 0:
            # 左边：从 bbox 左方取 bw 列
            src_x_left = x1 - bw
            if src_x_left >= 0:
                src_left = arr[inner_y1:inner_y2, src_x_left:x1].copy()
            else:
                # 左边无外部：优先从右边外部取（对面），水平翻转
                src_x_right_alt = x2 + bw
                if src_x_right_alt <= width:
                    src_left = arr[inner_y1:inner_y2, x2:x2 + bw][:, ::-1].copy()
                else:
                    # 左右都无外部：从 bbox 内部 x1+bw 取，水平翻转（镜像）
                    src_left = arr[inner_y1:inner_y2, x1 + bw:x1 + 2 * bw][:, ::-1].copy()
            arr[inner_y1:inner_y2, x1:x1 + bw] = src_left

            # 右边：从 bbox 右方取 bw 列
            src_x_right = x2 + bw
            if src_x_right <= width:
                src_right = arr[inner_y1:inner_y2, x2:x2 + bw].copy()
            else:
                # 右边无外部：优先从左边外部取（对面），水平翻转
                src_x_left_alt = x1 - bw
                if src_x_left_alt >= 0:
                    src_right = arr[inner_y1:inner_y2, src_x_left_alt:x1][:, ::-1].copy()
                else:
                    # 左右都无外部：从 bbox 内部 x2-2*bw 取，水平翻转（镜像）
                    src_right = arr[inner_y1:inner_y2, x2 - 2 * bw:x2 - bw][:, ::-1].copy()
            arr[inner_y1:inner_y2, x2 - bw:x2] = src_right

        # 向内推进一层
        x1 += bw
        y1 += bh
        x2 -= bw
        y2 -= bh
        w = x2 - x1
        h = y2 - y1
