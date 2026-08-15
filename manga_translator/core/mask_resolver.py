"""嵌字阶段按图缓存检测 + mask 匹配。

V2.0.4.4 新增：嵌字前确保所有块 mask 可用，缺失或过期的重生成。
同一张图多个块需要重生成 mask 时，只跑一次整图检测，结果按 IoU 匹配。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

from PIL import Image

from .detector import Detector, TextRegion
from ..models.text_block import TextBlock

logger = logging.getLogger(__name__)

# IoU 匹配阈值：低于此值视为无匹配
_IOU_THRESHOLD = 0.3


class MaskResolver:
    """嵌字阶段按图缓存检测，为 mask_dirty 或 mask_path 缺失的块生成 mask。

    同一张图多个块需要重生成 mask 时，只跑一次整图检测，
    结果按 IoU 匹配给所有需要的块。
    """

    def __init__(
        self,
        detector: Detector,
        leaf_folder: Path,
        save_mask_fn: Callable[..., str],
        save_mask_to_db_fn: Callable[..., None],
    ):
        """V2.1.12：save_mask / save_mask_to_db 改为参数注入，打破 core → storage 反向依赖。

        Args:
            detector: 文本检测器
            leaf_folder: 叶子项目目录
            save_mask_fn: mask 文件保存函数（签名同 storage.mask_store.save_mask）
            save_mask_to_db_fn: mask DB 元数据写入函数（签名同 storage.mask_store.save_mask_to_db）
        """
        self._detector = detector
        self._leaf_folder = leaf_folder
        self._save_mask_fn = save_mask_fn
        self._save_mask_to_db_fn = save_mask_to_db_fn
        self._cache: dict[str, list[TextRegion]] = {}

    def ensure_masks(self, blocks: list[TextBlock], image_path: str) -> None:
        """确保所有块的 mask 可用，缺失或过期的重生成。

        1. 筛出需要重生成的块（mask_dirty=True 或 mask_path 文件不存在）
        2. 若全部可用，直接返回
        3. 否则跑一次整图检测（缓存命中则跳过）
        4. 对每个待处理块，找 IoU 最大的检测区域
        5. 持久化 mask，更新 block.mask_path 和 block.mask_dirty=False

        检测失败或 IoU < 0.3 的块保留原状态，记录 warning。
        """
        # 筛出需重生成的块
        pending: list[TextBlock] = []
        for block in blocks:
            if block.mask_dirty:
                pending.append(block)
                continue
            # mask_path 非 None 但文件不存在
            if block.mask_path:
                abs_path = self._leaf_folder / block.mask_path
                if not abs_path.exists():
                    pending.append(block)
            # mask_path 为 None 且 mask_dirty=False：不处理（向后兼容）

        if not pending:
            return

        # 跑整图检测（按图缓存）
        regions = self._detect_image(image_path)
        if regions is None:
            # 检测失败，所有 pending 块保留原状态
            return

        # 为每个 pending 块匹配最佳区域
        for block in pending:
            self._match_and_persist(block, regions, image_path)

    def _detect_image(self, image_path: str) -> list[TextRegion] | None:
        """按图缓存检测，失败返回 None。"""
        if image_path in self._cache:
            return self._cache[image_path]
        try:
            abs_img_path = self._leaf_folder / image_path
            with Image.open(abs_img_path) as img:
                img.load()
                regions = self._detector.detect(img)
            self._cache[image_path] = regions
            return regions
        except (OSError, RuntimeError, ValueError) as e:
            logger.warning("MaskResolver 检测失败 %s: %s", image_path, e)
            return None

    def _match_and_persist(
        self,
        block: TextBlock,
        regions: list[TextRegion],
        image_path: str,
    ) -> None:
        """为块匹配 IoU 最大的检测区域，持久化 mask。"""
        if not regions:
            logger.warning("块 %s 无检测区域可匹配，保留 mask_dirty=True", block.id)
            return

        best_region = max(regions, key=lambda r: _iou(block.bbox, r.bbox))
        best_iou = _iou(block.bbox, best_region.bbox)
        if best_iou < _IOU_THRESHOLD:
            logger.warning(
                "块 %s 最佳 IoU=%.2f 低于阈值 %.2f，保留 mask_dirty=True",
                block.id, best_iou, _IOU_THRESHOLD,
            )
            return

        if best_region.mask is None:
            logger.warning("块 %s 匹配区域无 mask 字段，保留 mask_dirty=True", block.id)
            return

        # 持久化 mask（V2.1.12：通过注入的 callable 调用，避免 core → storage 反向依赖）
        mask_path = self._save_mask_fn(
            self._leaf_folder, image_path, block.id, best_region.mask,
        )
        # 读取图像尺寸用于 DB
        abs_img_path = self._leaf_folder / image_path
        with Image.open(abs_img_path) as img:
            img_w, img_h = img.size
        self._save_mask_to_db_fn(
            self._leaf_folder, image_path, block.id, mask_path,
            img_w, img_h, block.bbox,
        )
        block.mask_path = mask_path
        block.mask_dirty = False
        logger.info("块 %s mask 已重生成（IoU=%.2f）", block.id, best_iou)


def _iou(bbox_a: tuple[int, int, int, int], bbox_b: tuple[int, int, int, int]) -> float:
    """计算两个 bbox 的交并比。"""
    ax1, ay1, ax2, ay2 = bbox_a
    bx1, by1, bx2, by2 = bbox_b
    inter_x1 = max(ax1, bx1)
    inter_y1 = max(ay1, by1)
    inter_x2 = min(ax2, bx2)
    inter_y2 = min(ay2, by2)
    if inter_x2 <= inter_x1 or inter_y2 <= inter_y1:
        return 0.0
    inter = (inter_x2 - inter_x1) * (inter_y2 - inter_y1)
    area_a = (ax2 - ax1) * (ay2 - ay1)
    area_b = (bx2 - bx1) * (by2 - by1)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0
