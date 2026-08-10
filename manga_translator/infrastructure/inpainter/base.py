"""修复后端统一接口。

每个后端实现 InpainterBackend 协议，接收图像 + bbox，返回修复后的图像。
新后端只需实现 fill()，并在 factory.create_inpainter() 注册。

V1.17.10：新增 fill_many() 支持整图单次推理修复多个 bbox。
后端可继承 InpainterMixin 获得 fill_many 默认实现（循环调用 fill），
或覆写为真正的整图修复（合并 mask，单次推理）。
"""
from __future__ import annotations

import logging
from typing import Protocol, runtime_checkable

import numpy as np
from PIL import Image

# bbox 类型：像素坐标 (x1, y1, x2, y2)，左上原点
BBox = tuple[int, int, int, int]

logger = logging.getLogger("manga_translator")


@runtime_checkable
class InpainterBackend(Protocol):
    """修复后端协议。"""

    @property
    def name(self) -> str:
        """后端名称（white / lama_large / manga）。"""
        ...

    def fill(
        self,
        image: Image.Image,
        bbox: BBox,
        mask: np.ndarray | None = None,
        mask_dilate_px: int = 0,
        color_block_report: list[str] | None = None,   # V2.3.9
        report_id: str | None = None,                   # V2.3.9
    ) -> Image.Image:
        """修复 image 中 bbox 指定的区域。

        返回新的 Image（不修改原图）。bbox 越界由实现负责 clamp。

        V2.3.8.2：新增可选 mask（原图同尺寸 uint8 0/255 文字 mask）。
        支持 mask 的后端（sd_inpainting）用 mask 精确修复与贴回；
        不支持的后端忽略该参数（保持 bbox 行为）。

        V2.3.9：新增可选 color_block_report（色块检测报告收集列表，
        由调用方传入共享列表，支持的后端 append 报告条目；不支持的后端忽略）
        与 report_id（当前块编号，用于状态栏归因；不支持的后端忽略）。
        """
        ...

    def fill_many(
        self,
        image: Image.Image,
        bboxes: list[BBox],
        fill_expand_ratio: float = 0.0,
        mask_paths: list[str | None] | None = None,
        mask_dilate_px: int = 0,
        color_block_report: list[str] | None = None,   # V2.3.9
        report_ids: list[str] | None = None,           # V2.3.9
    ) -> Image.Image:
        """修复 image 中多个 bbox 指定的区域（V1.17.10）。

        后端可覆写为真正的整图修复：合并所有 bbox 为单个 mask，单次推理，
        避免多块图逐块推理的性能开销。

        V1.18.6 新增 fill_expand_ratio：仅控制贴回时扩大范围，
        不影响采样和推理。用于消除 bbox 边缘残留的文字点。

        V1.19.0 新增 mask_paths：每 bbox 对应的精确文字像素 mask 文件路径。
        mask_paths[i] 非 None 时，贴回阶段使用 mask 区域（+ fill_expand_ratio 膨胀）
        而非完整 bbox，避免擦除非文字区域。None 或元素为 None 时回退到
        fill_expand_ratio 行为。非 LaMa 后端忽略此参数。

        V2.1.0.4 新增 mask_dilate_px：mask 形态学膨胀像素数。
        mask 有效时按膨胀后 mask 形状填充/贴回（非矩形），
        配合 fill_expand_ratio（转换为额外膨胀像素）实现三者叠加。
        mask 缺失时回退到 bbox + fill_expand_ratio 矩形填充。

        V2.3.9 新增 color_block_report / report_ids：色块检测报告收集列表
        与对应 bbox 标识列表（由调用方传入共享列表，支持的后端 append 报告
        条目；不支持的后端忽略）。
        """
        ...


def compute_total_dilate_px(
    mask_dilate_px: int,
    fill_expand_ratio: float,
    bbox: BBox,
) -> int:
    """V2.1.0.4：计算 mask 总膨胀像素 = mask_dilate_px + fill_expand_ratio 转换的像素。

    fill_expand_ratio 是 bbox 级扩边比例，转换为像素级膨胀：
        int(max(bbox_w, bbox_h) * fill_expand_ratio)

    三者叠加语义：
        - mask 形状：提供精确文字轮廓
        - mask_dilate_px：基础形态学膨胀像素
        - fill_expand_ratio：转换为额外膨胀像素（基于 bbox 尺寸）

    Args:
        mask_dilate_px: 基础膨胀像素（来自 ocr_mask_dilate 配置）
        fill_expand_ratio: bbox 扩边比例（如 0.05 = 5%）
        bbox: 文字块 bbox，用于计算 fill_expand_ratio 转换的像素

    Returns:
        总膨胀像素数（>= 0）
    """
    bbox_w = bbox[2] - bbox[0]
    bbox_h = bbox[3] - bbox[1]
    fill_expand_px = int(max(bbox_w, bbox_h) * fill_expand_ratio)
    return max(0, mask_dilate_px + fill_expand_px)


def load_and_dilate_mask(
    mask_path: str | None,
    dilate_px: int,
    img_w: int,
    img_h: int,
) -> Image.Image | None:
    """V2.1.0.4：加载 mask 文件并做形态学膨胀，返回整图尺寸的 L 模式 mask。

    用于嵌字填回按 mask 形状填充（非矩形）：
        1. 加载 mask PNG 文件（整图尺寸，0/255）
        2. dilate_px > 0 时做形态学膨胀（cv2.dilate）
        3. 返回 L 模式 Image，供后端按 mask alpha 填充/贴回

    Args:
        mask_path: mask PNG 绝对路径，None 时返回 None
        dilate_px: 形态学膨胀像素数（0=不膨胀）
        img_w, img_h: 原图尺寸（用于校验 mask 尺寸一致性）

    Returns:
        L 模式 Image（整图尺寸，0/255），mask 缺失/尺寸不符时 None
    """
    if mask_path is None:
        return None
    try:
        with Image.open(mask_path) as mask_img:
            mask = mask_img.convert("L")
    except (OSError, ValueError, RuntimeError) as e:
        logger.warning("mask 文件加载失败: %s", e)
        return None
    # 尺寸校验：mask 与原图尺寸应一致（整图尺寸 mask）
    if mask.size != (img_w, img_h):
        logger.warning(
            "mask 尺寸 %s 与原图 %s 不一致，跳过 mask 形状填充",
            mask.size, (img_w, img_h),
        )
        return None
    # 形态学膨胀
    if dilate_px > 0:
        import cv2
        import numpy as np

        mask_arr = np.array(mask)
        # V2.3.9.1：kernel 直径 = 2*dilate_px+1。
        # cv2.dilate 膨胀半径 = kernel 尺寸一半，原 (dilate_px, dilate_px)
        # 实际只膨胀 dilate_px/2 像素（填回范围减半），与 _expand_text_mask 同源 bug。
        kernel = np.ones((2 * dilate_px + 1, 2 * dilate_px + 1), np.uint8)
        mask_arr = cv2.dilate(mask_arr, kernel, iterations=1)
        mask = Image.fromarray(mask_arr)
    return mask


class InpainterMixin:
    """修复后端 Mixin：提供 fill_many 的默认实现（循环调用 fill）。

    后端类继承本 Mixin 并实现 fill() 即可获得 fill_many() 默认实现。
    需要整图单次推理优化的后端可覆写 fill_many()。
    """

    def fill_many(
        self,
        image: Image.Image,
        bboxes: list[BBox],
        fill_expand_ratio: float = 0.0,
        mask_paths: list[str | None] | None = None,
        mask_dilate_px: int = 0,
        color_block_report: list[str] | None = None,   # V2.3.9
        report_ids: list[str] | None = None,           # V2.3.9
    ) -> Image.Image:
        """默认实现：逐个调用 fill 修复每个 bbox。

        bboxes 为空时返回原图 RGB 副本，不调用 fill。
        fill_expand_ratio 在默认实现中不生效（fill 不接收该参数），
        需扩边支持的后端应覆写 fill_many。
        mask_paths / mask_dilate_px 在默认实现中忽略（逐个 fill 无需 mask 信息）。
        color_block_report / report_ids 在默认实现中忽略（循环 fill 不收集色块）。
        """
        result = image.convert("RGB").copy()
        for bbox in bboxes:
            # fill 由子类实现；type ignore 因 Protocol 不能直接调用
            result = self.fill(result, bbox)  # type: ignore[attr-defined]
        return result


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


def mask_to_fill_bbox(
    mask_path: str | None,
    fallback_bbox: BBox,
    fill_expand_ratio: float,
    img_w: int,
    img_h: int,
) -> BBox:
    """从 mask 文件计算填回 bbox，mask 缺失时回退到 bbox + expand。

    1. mask_path 为 None 或文件不存在 → 用 fallback_bbox + fill_expand_ratio 扩展
    2. mask 有效 → 取 mask 非零像素的外接矩形 + fill_expand_ratio 膨胀 → clamp 到图像边界

    Args:
        mask_path: mask PNG 绝对路径（调用方负责路径解析），None 时直接回退
        fallback_bbox: mask 缺失时的回退 bbox
        fill_expand_ratio: 膨胀比例（0=不膨胀）
        img_w, img_h: 图像尺寸（用于 clamp）

    Returns:
        填回 bbox (x1, y1, x2, y2)，已 clamp 到 [0, img_w] / [0, img_h]
    """
    if mask_path is None:
        return _expand_or_return(fallback_bbox, fill_expand_ratio, img_w, img_h)

    try:
        with Image.open(mask_path) as mask_img:
            mask_bbox = mask_img.convert("L").getbbox()
    except (OSError, ValueError, RuntimeError) as e:
        logger.warning("mask 文件加载失败，回退 bbox: %s", e)
        mask_bbox = None

    if mask_bbox is None:
        return _expand_or_return(fallback_bbox, fill_expand_ratio, img_w, img_h)

    clamped = clamp_bbox(mask_bbox, img_w, img_h)
    return _expand_or_return(clamped, fill_expand_ratio, img_w, img_h)


def _expand_or_return(bbox: BBox, ratio: float, img_w: int, img_h: int) -> BBox:
    """ratio > 0 时扩展 bbox 并 clamp，否则原样返回。"""
    if ratio > 0:
        return expand_bbox(bbox, ratio, img_w, img_h)
    return bbox
