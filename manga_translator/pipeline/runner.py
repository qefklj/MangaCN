"""全流程编排 + 叶子文件夹发现。

提供：
    - run_full_pipeline: 对单个叶子文件夹执行 提取→翻译→嵌字
    - run_batch: 对 root 递归发现所有叶子文件夹，批量执行全流程
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from ..core.detector import Detector
from ..core.image_optimizer import ImageOptimizer
from ..core.ocr import OCR
from ..core.translator import Translator
from ..exceptions import MangaTranslatorError, PipelineCancelled
from ..models.project import Project
from ..models.text_block import (
    STAGE_AWAITING_REVIEW,
    STAGE_AWAITING_EXTRACT_REVIEW,
    STAGE_AWAITING_EMBED_REVIEW,
    STAGE_CANCELLED,
)
from ..storage.project_store import load_project, save_project
from .embed import embed
from .extract import extract
from .translate import translate
from .utils import ProgressTracker, discover_leaf_folders

logger = logging.getLogger(__name__)


def run_full_pipeline(
    leaf_folder: str | Path,
    *,
    ollama_url: str,
    model: str,
    context_size: int,
    font_path: str | Path,
    inpainter_name: str = "white",
    orientation_override: str | None = None,
    detector: Detector | None = None,
    ocr: OCR | None = None,
    translator: Translator | None = None,
    progress: ProgressTracker | None = None,
    resume: bool = True,
    # Phase 2 新增参数：透传至 embed()
    inpainter_device: str = "auto",
    inpainter_models_dir: Path | None = None,
    optimizer: ImageOptimizer | None = None,
    output_format: str = "keep",
    # Phase 3 新增：校对检查点
    review_checkpoint: bool = False,
    extract_checkpoint: bool = False,
    embed_checkpoint: bool = False,
    cancel_event: threading.Event | None = None,
) -> Project:
    """对单个叶子文件夹执行全流程：提取 → 翻译 → 嵌字。

    Args:
        leaf_folder: 叶子文件夹路径
        ollama_url: Ollama 服务地址
        model: LLM 模型名称
        context_size: 上下文窗口大小（tokens）
        font_path: 字体路径
        inpainter_name: 修复后端名称
        orientation_override: 强制方向
        detector/ocr/translator: 已构造的依赖（None 内部新建，进程内复用）
        progress: 进度追踪器
        resume: True 则从已有 project.json 续做（跳过已完成阶段）
        inpainter_device: 修复后端推理设备（auto/cuda/cpu）
        inpainter_models_dir: 模型缓存目录（None 用默认 .models/）
        optimizer: 图像输出优化器（None 跳过优化）
        output_format: 输出图片格式（keep/png/jpeg/webp）
        review_checkpoint: True 则翻译完成后暂停在 awaiting_review，等待人工校对后再触发嵌字
        extract_checkpoint: True 则提取完成后暂停在 awaiting_extract_review，等待人工校正 OCR 后再继续
        embed_checkpoint: True 则嵌字完成后暂停在 awaiting_embed_review，等待人工调整位置后再重嵌
        cancel_event: 外部取消事件，设置后流水线将抛出 PipelineCancelled

    Returns:
        最终的 Project
    """
    leaf_folder = Path(leaf_folder)

    # 续做：加载已有项目
    project: Project | None = None
    if resume:
        project = load_project(leaf_folder)

    # 阶段1：提取
    if project is None or not project.images or project.stage == "" or not _has_blocks(project):
        if project is not None and not _has_blocks(project):
            logger.info("项目 blocks 为空，将重新提取")
        logger.info("=== 阶段1：提取 %s ===", leaf_folder)
        try:
            project = extract(
                leaf_folder,
                orientation_override=orientation_override,
                detector=detector,
                ocr=ocr,
                progress=progress,
                force=project is None,
            )
        except PipelineCancelled:
            project.stage = STAGE_CANCELLED
            save_project(project, leaf_folder)
            raise
        except MangaTranslatorError as e:
            # 业务异常：记录到项目错误清单供 Web 端展示，断点续做
            _record_pipeline_error(project, "extracting", e, leaf_folder)
            raise
        except Exception as e:
            # 未预期异常：同样持久化以便排查
            _record_pipeline_error(project, "extracting", e, leaf_folder)
            raise
    else:
        logger.info("跳过提取阶段（已有 %d 张图）", len(project.images))

    # 提取检查点：提取完成后暂停，由用户校正 OCR 后再继续
    if extract_checkpoint:
        logger.info("提取完成，暂停在提取检查点")
        project.stage = STAGE_AWAITING_EXTRACT_REVIEW
        save_project(project, leaf_folder)
        return project

    # 阶段2：翻译
    if project.stage == "" or project.stage == "extracted" or project.stage == STAGE_AWAITING_EXTRACT_REVIEW or _has_pending_translation(project):
        logger.info("=== 阶段2：翻译 %s ===", leaf_folder)
        try:
            project = translate(
                project,
                ollama_url=ollama_url,
                model=model,
                context_size=context_size,
                translator=translator,
                progress=progress,
            )
        except PipelineCancelled:
            project.stage = STAGE_CANCELLED
            save_project(project, leaf_folder)
            raise
        except MangaTranslatorError as e:
            _record_pipeline_error(project, "translating", e, leaf_folder)
            raise
        except Exception as e:
            _record_pipeline_error(project, "translating", e, leaf_folder)
            raise
    else:
        logger.info("跳过翻译阶段（stage=%s）", project.stage)

    # 校对检查点：翻译完成后暂停，由 Web 端校对通过后再触发嵌字
    if review_checkpoint:
        logger.info("翻译完成，暂停在校对检查点")
        project.stage = STAGE_AWAITING_REVIEW
        save_project(project, leaf_folder)
        return project

    # 阶段3：嵌字
    if project.stage not in ("embedded", STAGE_AWAITING_EMBED_REVIEW) or _has_pending_embedding(project):
        logger.info("=== 阶段3：嵌字 %s ===", leaf_folder)
        try:
            project = embed(
                project,
                font_path=font_path,
                inpainter_name=inpainter_name,
                progress=progress,
                inpainter_device=inpainter_device,
                inpainter_models_dir=inpainter_models_dir,
                optimizer=optimizer,
                output_format=output_format,
            )
        except PipelineCancelled:
            project.stage = STAGE_CANCELLED
            save_project(project, leaf_folder)
            raise
        except MangaTranslatorError as e:
            _record_pipeline_error(project, "embedding", e, leaf_folder)
            raise
        except Exception as e:
            _record_pipeline_error(project, "embedding", e, leaf_folder)
            raise
    else:
        logger.info("跳过嵌字阶段（stage=%s）", project.stage)

    # 嵌字检查点：嵌字完成后暂停，由用户调整位置后再重嵌
    if embed_checkpoint:
        logger.info("嵌字完成，暂停在嵌字检查点")
        project.stage = STAGE_AWAITING_EMBED_REVIEW
        save_project(project, leaf_folder)
        return project

    return project


def _record_pipeline_error(
    project: Project | None, stage: str, e: Exception, leaf_folder: Path
) -> None:
    """将异常信息记录到 project.errors 并持久化，便于 Web 端展示与断点续做。

    统一处理业务异常与未预期异常，避免在多个 except 分支重复 append + save 逻辑。
    若 project 为 None（提取阶段早期失败），临时创建空项目仅用于持久化错误。
    """
    if project is None:
        project = Project(root_path=str(leaf_folder))
    project.errors.append(f"[{stage}] {type(e).__name__}: {e}")
    save_project(project, leaf_folder)


def run_batch(
    root: str | Path,
    *,
    ollama_url: str,
    model: str,
    context_size: int,
    font_path: str | Path,
    inpainter_name: str = "white",
    orientation_override: str | None = None,
    progress: ProgressTracker | None = None,
    resume: bool = True,
    # Phase 2 新增参数：透传至 run_full_pipeline
    inpainter_device: str = "auto",
    inpainter_models_dir: Path | None = None,
    optimizer: ImageOptimizer | None = None,
    output_format: str = "keep",
) -> list[Project]:
    """递归发现所有叶子文件夹，批量执行全流程。

    每个叶子文件夹独立处理，单个失败不阻塞其他。
    返回所有项目的列表（含失败的）。

    Args:
        root: 根目录
        ollama_url: Ollama 服务地址
        model: LLM 模型名称
        context_size: 上下文窗口大小（tokens）
        font_path: 字体路径
        inpainter_name: 修复后端名称
        orientation_override: 强制方向
        progress: 进度追踪器
        resume: True 则从已有 project.json 续做（跳过已完成阶段）
        inpainter_device: 修复后端推理设备（auto/cuda/cpu）
        inpainter_models_dir: 模型缓存目录（None 用默认 .models/）
        optimizer: 图像输出优化器（None 跳过优化）
        output_format: 输出图片格式（keep/png/jpeg/webp）

    Returns:
        所有项目列表（含失败的）
    """
    root = Path(root)
    leaves = discover_leaf_folders(root)
    if not leaves:
        logger.warning("未发现任何叶子文件夹: %s", root)
        return []

    logger.info("发现 %d 个叶子文件夹", len(leaves))

    # 进程内复用 OCR/检测器（避免重复加载模型）
    detector = Detector()
    ocr = OCR()

    projects: list[Project] = []
    for idx, leaf in enumerate(leaves):
        logger.info("[%d/%d] 处理 %s", idx + 1, len(leaves), leaf)
        if progress:
            progress.update(idx, len(leaves), f"处理 {leaf.name}", stage="batch")
        try:
            project = run_full_pipeline(
                leaf,
                ollama_url=ollama_url,
                model=model,
                context_size=context_size,
                font_path=font_path,
                inpainter_name=inpainter_name,
                orientation_override=orientation_override,
                detector=detector,
                ocr=ocr,
                progress=progress,
                resume=resume,
                inpainter_device=inpainter_device,
                inpainter_models_dir=inpainter_models_dir,
                optimizer=optimizer,
                output_format=output_format,
            )
            projects.append(project)
        except MangaTranslatorError as e:
            logger.error("叶子文件夹 %s 处理失败: %s", leaf, e)
        except Exception as e:
            logger.exception("叶子文件夹 %s 处理异常: %s", leaf, e)

    if progress:
        progress.update(len(leaves), len(leaves), "批处理完成", stage="batch")
    return projects


def _has_blocks(project: Project) -> bool:
    """是否有图片包含实际文字块（非空 blocks）。"""
    return any(img.blocks for img in project.images)


def _has_pending_translation(project: Project) -> bool:
    """是否有块需要翻译（extracted 或 failed）。"""
    return any(b.status in ("extracted", "failed") for b in project.all_blocks())


def _has_pending_embedding(project: Project) -> bool:
    """是否有块需要嵌字（translated 但未 embedded）。"""
    return any(b.status == "translated" for b in project.all_blocks())
