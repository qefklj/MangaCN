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
from ..exceptions import (
    DetectionError,
    MangaTranslatorError,
    OCRError,
    PipelineCancelled,
)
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


def reextract_image(
    project: Project,
    image_path: str,
    detector: Detector,
    ocr: OCR,
    *,
    orientation_override: str | None = None,
    progress: ProgressTracker | None = None,
) -> Project:
    """重新提取单张图片的文字块。

    替换该 image 在 project.images 中的 blocks 列表，保留其他 image 不变。
    保存 project 后返回。

    复用 extract() 内的 _extract_image 完成「检测 + OCR + TextBlock 构造」，
    保证 id 命名规则、方向处理、单块 OCR 失败降级等行为与首次提取一致，
    避免 reextract 与 extract 行为漂移。

    Args:
        project: 当前项目状态
        image_path: 相对项目根的图片路径（与 ImageRecord.path 一致）
        detector: 已构造的检测器（调用方负责生命周期）
        ocr: 已构造的 OCR（调用方负责生命周期）
        orientation_override: 强制方向（None=沿用 project.orientation_override）
        progress: 进度追踪器（仅用于检查取消信号；进度推送由调用方负责）

    Returns:
        更新后的 Project（已保存）

    Raises:
        MangaTranslatorError: image_path 在 project.images 中找不到或图片文件不存在
        PipelineCancelled: 用户中止
        DetectionError: 检测失败
        OCRError: 图片整体加载失败（单块 OCR 失败已由 _extract_image 内部降级）
        ProjectIOError: 保存失败
    """
    # 定位要重提取的 ImageRecord；用 enumerate 取 image_idx 以保持 block_id 命名规则
    target_idx: int | None = None
    for idx, record in enumerate(project.images):
        if record.path == image_path:
            target_idx = idx
            break
    if target_idx is None:
        # 抛 MangaTranslatorError 而非 ValueError：与项目异常层次一致，
        # 便于 web/cli 层统一捕获并区分「业务失败」与「编程错误」
        raise MangaTranslatorError(
            f"图片不在项目中: {image_path}（项目根: {project.root_path}）"
        )

    if progress and progress.is_cancelled:
        raise PipelineCancelled("用户中止")

    # 完整路径 = project.root_path / ImageRecord.path；兼容 V1.1 嵌套目录相对路径
    full_path = Path(project.root_path) / image_path
    if not full_path.exists():
        # 提前抛具体异常，避免 Image.open 抛 FileNotFoundError 漏到 reextract_all_images
        # 之外（FileNotFoundError 不是 MangaTranslatorError，无法被批量循环捕获）
        raise MangaTranslatorError(f"图片文件不存在: {full_path}")

    # orientation_override 显式传入时优先；否则沿用 project 上的设置，
    # 让「项目级默认方向」对单张重提取仍然生效（与 extract() 默认行为对齐）
    effective_orientation = (
        orientation_override
        if orientation_override is not None
        else project.orientation_override
    )

    # 复用 _extract_image：detector.detect / ocr.recognize 调用方式、
    # block_id 命名规则、单块 OCR 失败降级策略均与首次提取完全一致
    blocks = _extract_image(
        full_path,
        image_idx=target_idx,
        rel_path=image_path,
        detector=detector,
        ocr=ocr,
        orientation_override=effective_orientation,
    )

    # 仅替换 blocks 字段；保留 width/height/path 等其他字段不变
    project.images[target_idx].blocks = blocks

    save_project(project)
    return project


def reextract_all_images(
    project: Project,
    detector: Detector,
    ocr: OCR,
    *,
    orientation_override: str | None = None,
    progress: ProgressTracker | None = None,
) -> Project:
    """重新提取项目内所有图片的文字块。

    逐张调用 reextract_image，单张失败不阻塞其他图片（记录 warning 后继续）；
    每张完成后通过 progress 推送进度（如有）。

    Args:
        project: 当前项目状态
        detector: 已构造的检测器
        ocr: 已构造的 OCR
        orientation_override: 强制方向（None=沿用 project.orientation_override）
        progress: 进度追踪器

    Returns:
        更新后的 Project（每张已增量保存）

    Raises:
        PipelineCancelled: 用户中止
    """
    total = len(project.images)
    if progress:
        progress.update(0, total, "开始重提取", stage="extract")

    # 提前固化 path 列表：reextract_image 内部不会修改 project.images 长度，
    # 但显式 copy 让契约更稳健，避免未来 reextract_image 实现变更时引入迭代异常
    image_paths = [rec.path for rec in project.images]

    for current, image_path in enumerate(image_paths, start=1):
        if progress and progress.is_cancelled:
            raise PipelineCancelled("用户中止")
        try:
            reextract_image(
                project,
                image_path,
                detector,
                ocr,
                orientation_override=orientation_override,
                progress=progress,
            )
        except PipelineCancelled:
            # 用户中止：立即向上传播，避免继续后续图片浪费时间
            raise
        except MangaTranslatorError as e:
            # 单张失败不阻塞其他图片：捕获 MangaTranslatorError 子类
            # （DetectionError / OCRError / ProjectIOError / 图片不存在等）
            # 不使用 except Exception 兜底，让未知错误暴露给调用方
            logger.warning("重提取图片 %s 失败，跳过: %s", image_path, e)
        if progress:
            progress.update(current, total, f"已重提取 {current}/{total} 张")

    if progress:
        progress.update(total, total, "重提取完成", stage="extract")
    return project
