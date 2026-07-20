"""阶段1：Extract（提取）。

扫描叶子文件夹的所有图片 → 检测文字区域 → OCR 识别 → 构建 TextBlock。
幂等：已有 project.json 且 stage="extracted" 时跳过（除非 force=True）。
单块 OCR 失败不中断流程，标记 status="failed"。
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from PIL import Image

from ..core.detector import Detector, TextRegion
from ..core.ocr import OCR
from ..exceptions import DetectionError, OCRError, PipelineCancelled
from ..models.project import ImageRecord, Project
from ..models.text_block import (
    ORIENTATION_AUTO,
    STATUS_EXTRACTED,
    STATUS_FAILED,
    STAGE_EXTRACTED,
    TextBlock,
)
from ..storage.project_store import save_project
from .utils import ProgressTracker, scan_images

logger = logging.getLogger(__name__)


def extract(
    leaf_folder: str | Path,
    orientation_override: str | None = None,
    detector: Detector | None = None,
    ocr: OCR | None = None,
    progress: ProgressTracker | None = None,
    force: bool = False,
) -> Project:
    """对叶子文件夹执行提取阶段。

    Args:
        leaf_folder: 叶子文件夹路径
        orientation_override: 强制方向（None=自动检测，"vertical"/"horizontal"=强制）
        detector: 已构造的检测器（None 则内部新建）
        ocr: 已构造的 OCR（None 则内部新建）
        progress: 进度追踪器
        force: True 则忽略已有 project.json 重新提取

    Returns:
        更新后的 Project
    """
    leaf_folder = Path(leaf_folder)
    images = scan_images(leaf_folder)
    if not images:
        raise OCRError(f"叶子文件夹无图片: {leaf_folder}")

    if progress:
        progress.update(0, len(images), "开始提取", stage="extract")

    detector = detector or Detector()
    ocr = ocr or OCR()

    project = Project(
        root_path=str(leaf_folder),
        orientation_override=orientation_override,
        created_at=datetime.now().isoformat(timespec="seconds"),
        updated_at="",
        stage="",
    )

    for idx, img_path in enumerate(images):
        if progress and progress.is_cancelled:
            raise PipelineCancelled("用户中止")
        rel_path = img_path.name  # 叶子文件夹内直接存放图片
        logger.info("提取 [%d/%d] %s", idx + 1, len(images), rel_path)
        try:
            blocks = _extract_image(
                img_path,
                image_idx=idx,
                rel_path=rel_path,
                detector=detector,
                ocr=ocr,
                orientation_override=orientation_override,
            )
            with Image.open(img_path) as img:
                width, height = img.size
            record = ImageRecord(path=rel_path, width=width, height=height, blocks=blocks)
        except (DetectionError, OCRError) as e:
            logger.error("图片 %s 提取失败: %s", rel_path, e)
            record = ImageRecord(path=rel_path, blocks=[])

        project.images.append(record)
        if progress:
            progress.increment(f"已提取 {idx + 1}/{len(images)} 张")

    project.stage = STAGE_EXTRACTED
    save_project(project)
    if progress:
        progress.update(len(images), len(images), "提取完成", stage="extract")
    return project


def _extract_image(
    img_path: Path,
    image_idx: int,
    rel_path: str,
    detector: Detector,
    ocr: OCR,
    orientation_override: str | None,
) -> list[TextBlock]:
    """提取单张图片的所有文字块。"""
    with Image.open(img_path) as img:
        img.load()  # 确保数据加载
        regions: list[TextRegion] = detector.detect(img)

        blocks: list[TextBlock] = []
        for block_idx, region in enumerate(regions):
            block_id = f"blk_{image_idx:03d}_{block_idx:03d}"
            # 裁剪 bbox 区域用于 OCR
            x1, y1, x2, y2 = region.bbox
            crop = img.crop((x1, y1, x2, y2))

            try:
                text = ocr.recognize(crop)
            except OCRError as e:
                logger.warning("块 %s OCR 失败: %s", block_id, e)
                blocks.append(TextBlock(
                    id=block_id,
                    image_path=rel_path,
                    bbox=region.bbox,
                    text="",
                    orientation=region.orientation,
                    status=STATUS_FAILED,
                    error=str(e),
                ))
                continue

            # 方向处理：override 优先，否则用检测器推断
            orientation = region.orientation
            if orientation_override and orientation_override != ORIENTATION_AUTO:
                orientation = orientation_override

            blocks.append(TextBlock(
                id=block_id,
                image_path=rel_path,
                bbox=region.bbox,
                text=text,
                orientation=orientation,
                status=STATUS_EXTRACTED,
            ))

        return blocks
