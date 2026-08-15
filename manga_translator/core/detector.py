"""文字区域检测：基于 comic-text-detector 的漫画文字检测器。

输入 PIL Image，输出 List[TextRegion]（bbox + 推断方向）。
方向优先使用模型输出的 vertical 属性，否则通过 bbox 长宽比启发式判断。
用户可在更高层用 orientation_override 强制覆盖。

自 0.1.0 起内嵌 dmMaze/comic-text-detector 推理代码，
替代已下线的 comic-text-detector PyPI 包（原 GitHub 仓库已 404）。
模型权重与 manga-image-translator 共用同一份 .pt 文件。

2.3.15 L4：CTD 适配逻辑迁至 infrastructure/detection/ctd_adapter.py，
core 通过依赖注入接收检测后端实例，不再直接 import infrastructure。
"""
from __future__ import annotations

import logging
import warnings
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from PIL import Image

from ..exceptions import DetectionError
from ..models.text_block import ORIENTATION_HORIZONTAL, ORIENTATION_VERTICAL

logger = logging.getLogger(__name__)

# 竖排判定阈值：高度 / 宽度 > 此值视为竖排
VERTICAL_ASPECT_THRESHOLD = 1.2

# 检测默认输入尺寸
DEFAULT_INPUT_SIZE = 1024


@dataclass(frozen=True)
class TextRegion:
    """检测到的文字区域。"""

    bbox: tuple[int, int, int, int]  # (x1, y1, x2, y2) 像素坐标
    orientation: str  # ORIENTATION_VERTICAL | ORIENTATION_HORIZONTAL
    label: str = "text"
    mask: np.ndarray | None = None  # V1.19.0 新增：与原图同尺寸的 mask_refined（uint8 0/255）


def _area(bbox: tuple[int, int, int, int]) -> int:
    """计算 bbox 面积。

    V2.0.4.3：bbox 重叠抑制的辅助函数。
    退化 bbox（宽或高为 0）返回 0。
    """
    return (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])


def _contain_ratio(
    big: tuple[int, int, int, int],
    small: tuple[int, int, int, int],
) -> float:
    """计算小框被大框包含的面积占小框自身面积的比例。

    V2.0.4.3：重叠抑制判定核心。
    小框完全在大框外返回 0.0，完全被包含返回 1.0。
    小框面积为 0 时返回 0.0（避免除零）。

    Args:
        big: 大框 bbox (x1, y1, x2, y2)
        small: 小框 bbox (x1, y1, x2, y2)

    Returns:
        0.0~1.0 的比例值
    """
    ix1 = max(big[0], small[0])
    iy1 = max(big[1], small[1])
    ix2 = min(big[2], small[2])
    iy2 = min(big[3], small[3])
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    small_area = (small[2] - small[0]) * (small[3] - small[1])
    return inter / small_area if small_area > 0 else 0.0


def _merge_overlapping(
    regions: list[TextRegion],
    contain_threshold: float = 0.5,
) -> list[TextRegion]:
    """V2.2.3：重叠合并后处理。

    规则：当大框覆盖小框面积 ≥ contain_threshold（默认 50%）时，
    将这些互相覆盖的文本框合并为一个更大的文本框（并集 bbox），
    删除原来互相覆盖的文本框。

    V2.2.3 替代 V2.0.4.3 的"删除小框"策略：旧版直接删除小框会导致
    小框内的文字丢失，新版取并集合并为大框，保留所有文字区域。

    使用并查集处理连锁合并：A和B重叠→合并为AB，AB又和C重叠→合并为ABC。

    Args:
        regions: detector 原始输出（已按阅读顺序排序）
        contain_threshold: 大框覆盖小框的面积比例阈值。小框被覆盖面积
            占自身面积的比例超过此值时触发合并。
            0.5=一半重叠就合并（默认），1.0=完全包含才合并

    Returns:
        合并后的 regions 列表（保持原排序，合并框放在组内首个框的位置）
    """
    if len(regions) <= 1:
        return list(regions)

    n = len(regions)

    # 并查集：处理连锁合并
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: int, y: int) -> None:
        px, py = find(x), find(y)
        if px != py:
            parent[px] = py

    # 按面积降序排序（大框优先判定），仅用于遍历顺序
    order = sorted(range(n), key=lambda i: -_area(regions[i].bbox))

    for pos_i, i in enumerate(order):
        for j in order[pos_i + 1:]:
            # i 是大框，j 是小框
            contain_ratio = _contain_ratio(regions[i].bbox, regions[j].bbox)
            if contain_ratio >= contain_threshold:
                union(i, j)

    # 按根节点分组
    groups: dict[int, list[int]] = {}
    for i in range(n):
        root = find(i)
        groups.setdefault(root, []).append(i)

    # 每组取并集，记录组内最小原始索引以保持阅读顺序
    result_with_order: list[tuple[int, TextRegion]] = []
    for group_indices in groups.values():
        min_idx = min(group_indices)  # 组内最小原始索引，用于排序
        if len(group_indices) == 1:
            result_with_order.append((min_idx, regions[group_indices[0]]))
            continue

        # 并集 bbox
        x1 = min(regions[i].bbox[0] for i in group_indices)
        y1 = min(regions[i].bbox[1] for i in group_indices)
        x2 = max(regions[i].bbox[2] for i in group_indices)
        y2 = max(regions[i].bbox[3] for i in group_indices)
        merged_bbox = (x1, y1, x2, y2)

        # 取面积最大的框的方向
        max_area_idx = max(group_indices, key=lambda i: _area(regions[i].bbox))
        merged_orientation = regions[max_area_idx].orientation

        # 合并 mask（取并集：np.maximum）
        merged_mask = None
        for i in group_indices:
            if regions[i].mask is not None:
                if merged_mask is None:
                    merged_mask = np.zeros_like(regions[i].mask)
                merged_mask = np.maximum(merged_mask, regions[i].mask)

        result_with_order.append((min_idx, TextRegion(
            bbox=merged_bbox,
            orientation=merged_orientation,
            label="text",
            mask=merged_mask,
        )))
        logger.debug(
            "合并 %d 个重叠框 → bbox=%s",
            len(group_indices), merged_bbox,
        )

    # 按组内最小原始索引排序，保持阅读顺序
    result_with_order.sort(key=lambda x: x[0])
    return [r for _, r in result_with_order]


class Detector:
    """文字区域检测器，接收检测后端实例（依赖注入）。

    编排逻辑（方向推断、排序、重叠合并）保留在 core 层，
    模型加载与推理通过后端委托给 infrastructure。

    Args:
        backend: CTD 检测后端实例（``CTDDetectorBackend``），None 时检测会失败。
        contain_threshold: bbox 重叠合并阈值（默认 0.5）。
        min_side_ratio: 微小 bbox 过滤比例（V2.4.7）。bbox 短边小于图片
            短边的该比例时视为微小 bbox 并从结果中过滤。0（默认）表示禁用。
    """

    def __init__(
        self,
        backend: Any | None = None,
        contain_threshold: float = 0.5,
        min_side_ratio: float = 0.0,
    ):
        self._backend = backend
        # V2.2.3：bbox 重叠合并阈值，detect() 末尾调用 _merge_overlapping
        self._contain_threshold = contain_threshold
        # V2.4.7：微小 bbox 过滤比例（相对图片短边），detect() 中过滤
        self._min_side_ratio = min_side_ratio

    def _ensure_loaded(self) -> None:
        """确保后端已加载模型（无后端时抛出异常）。"""
        if self._backend is not None:
            self._backend.ensure_loaded()

    def detect(self, image: Image.Image) -> list[TextRegion]:
        """检测图像中的文字区域，返回按位置排序的列表。

        Raises:
            DetectionError: 后端未注入或推理失败。
        """
        if self._backend is None:
            raise DetectionError(
                "Detector 未注入检测后端，请通过构造函数传入 CTDDetectorBackend 实例"
            )

        # PIL Image → BGR numpy array（comic-text-detector 需要 BGR）
        rgb = image.convert("RGB")
        arr = np.array(rgb)
        img_bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)

        try:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                _mask, mask_refined, blk_list = self._backend.detect_raw(img_bgr)
        except (RuntimeError, ValueError, AttributeError) as e:
            raise DetectionError(f"检测失败: {e}") from e

        h, w = arr.shape[:2]
        regions: list[TextRegion] = []
        for blk in blk_list:
            x1, y1, x2, y2 = [int(round(float(v))) for v in blk.xyxy]
            # clamp 到图像边界
            x1 = max(0, min(x1, w))
            y1 = max(0, min(y1, h))
            x2 = max(0, min(x2, w))
            y2 = max(0, min(y2, h))
            if x2 <= x1 or y2 <= y1:
                continue
            bbox = (x1, y1, x2, y2)
            # 优先使用模型输出的 vertical 属性
            orientation = (
                ORIENTATION_VERTICAL if getattr(blk, 'vertical', False)
                else self._infer_orientation(bbox)
            )
            # V2.1.0.1：为每个 region 生成独立 mask
            block_mask = None
            if mask_refined is not None:
                block_mask = np.zeros_like(mask_refined)
                block_mask[y1:y2, x1:x2] = mask_refined[y1:y2, x1:x2]
            regions.append(TextRegion(bbox=bbox, orientation=orientation, label="text", mask=block_mask))

        # V2.4.7：微小 bbox 过滤：bbox 短边小于图片短边的 min_side_ratio 时视为微小 bbox 并过滤
        # 在排序/重叠合并之前过滤，避免微小框被并入大字框后意外保留
        if self._min_side_ratio > 0:
            img_short_side = min(h, w)
            min_side = max(1, img_short_side * self._min_side_ratio)
            regions = [
                r for r in regions
                if min(r.bbox[2] - r.bbox[0], r.bbox[3] - r.bbox[1]) >= min_side
            ]

        # 按从上到下、从右到左（漫画阅读顺序）排序
        regions.sort(key=lambda r: (r.bbox[1], -r.bbox[0]))
        # V2.2.3：重叠合并后处理（所有后端统一生效）
        regions = _merge_overlapping(regions, contain_threshold=self._contain_threshold)
        return regions

    @staticmethod
    def _infer_orientation(bbox: tuple[int, int, int, int]) -> str:
        """根据 bbox 长宽比推断排版方向。"""
        x1, y1, x2, y2 = bbox
        width = x2 - x1
        height = y2 - y1
        if width <= 0:
            return ORIENTATION_HORIZONTAL
        return ORIENTATION_VERTICAL if height > width * VERTICAL_ASPECT_THRESHOLD else ORIENTATION_HORIZONTAL


def detect_image(image_path: str | Path, detector: Detector | None = None) -> list[TextRegion]:
    """便利函数：检测单张图片文件。

    注意：detector 必须已注入后端，否则调用 detect 会抛出 DetectionError。
    """
    detector = detector or Detector()
    with Image.open(image_path) as img:
        return detector.detect(img)