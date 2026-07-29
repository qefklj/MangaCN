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

    def fill(self, image: Image.Image, bbox: BBox) -> Image.Image:
        """修复 image 中 bbox 指定的区域。

        返回新的 Image（不修改原图）。bbox 越界由实现负责 clamp。
        """
        ...

    def fill_many(
        self,
        image: Image.Image,
        bboxes: list[BBox],
        fill_expand_ratio: float = 0.0,
        mask_paths: list[str | None] | None = None,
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
        """
        ...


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
    ) -> Image.Image:
        """默认实现：逐个调用 fill 修复每个 bbox。

        bboxes 为空时返回原图 RGB 副本，不调用 fill。
        fill_expand_ratio 在默认实现中不生效（fill 不接收该参数），
        需扩边支持的后端应覆写 fill_many。
        mask_paths 在默认实现中忽略（逐个 fill 无需 mask 信息）。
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
