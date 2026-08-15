"""重提取调度服务。

从 ``web/routes/projects_rework.py`` 迁出（L2），封装 reextract 的 OCR 后端调度逻辑。

Usage:
    from ..services.rework_service import reextract
    result = reextract(project, leaf_path, all_images=False, image_path="...")
"""
from __future__ import annotations

import logging
import math
from pathlib import Path

from PIL import Image

from ...config import load_config
from ...core.budget import CHUNK_INPUT_BUDGET_RATIO, RoughEstimateCounter
from ...core.chunker import split_chunks
from ...core.engine_registry import get_engine
from ...core.translator import create_translator
from ...exceptions import OCRError, PipelineCancelled, TranslationError
from ...models.text_block import (
    STATUS_EXTRACTED,
    STATUS_FAILED,
    STATUS_TRANSLATED,
    TextBlock,
)
from ...pipeline.correct import _correct_block
from ...pipeline.extract import expand_bbox, reextract_all_images, reextract_image
from ...storage.project_store import load_project, save_project
from ..tasks import get_detector_and_ocr
from ._shared import _build_images_data, _get_recognize_fn

logger = logging.getLogger(__name__)


def reextract(
    project,
    leaf_path: Path,
    *,
    all_images: bool = False,
    image_path: str | None = None,
) -> dict:
    """重提取单张或全部图片（同步阻塞）。

    Args:
        project: 已加载的 Project 实例
        leaf_path: 项目根目录
        all_images: 是否重提取所有图片
        image_path: 仅重提取指定单张图片

    Returns:
        {"leaf": str, "stage": str, "images": list, "errors": list}

    Raises:
        PipelineCancelled: 用户中止
        DetectionError: 检测失败
        OCRError: OCR 失败
        MangaTranslatorError: 其他业务异常
    """
    cfg = load_config()
    ocr_backend = cfg.ocr_backend
    logger.info(
        "reextract 请求：leaf=%s, ocr_backend=%s, all=%s, image_path=%s",
        leaf_path.name, ocr_backend, all_images, image_path,
    )

    if ocr_backend == "paddleocr":
        paddle_engine = get_engine("paddleocr", cfg)
        detector, ocr = get_detector_and_ocr()
        if all_images:
            reextract_all_images(
                project, detector, ocr,
                ocr_backend=ocr_backend, paddle_engine=paddle_engine,
                vl_expand_ratio=cfg.vl_expand_ratio,
                bbox_contain_threshold=cfg.bbox_contain_threshold,
                bbox_min_side_ratio=cfg.bbox_min_side_ratio,
                corner_trim_ratio=cfg.solid_fill_corner_trim_ratio,
            )
        else:
            reextract_image(
                project, image_path, detector, ocr,
                ocr_backend=ocr_backend, paddle_engine=paddle_engine,
                vl_expand_ratio=cfg.vl_expand_ratio,
                bbox_contain_threshold=cfg.bbox_contain_threshold,
                bbox_min_side_ratio=cfg.bbox_min_side_ratio,
                corner_trim_ratio=cfg.solid_fill_corner_trim_ratio,
            )
    elif ocr_backend in ("paddleocr_vl_manga", "qwen3_vl_4b", "qwen3_vl_8b"):
        detector, ocr = get_detector_and_ocr()
        if ocr_backend == "paddleocr_vl_manga":
            engine = get_engine("paddleocr_vl_manga", cfg)
        else:
            engine = get_engine(ocr_backend, cfg)
        if all_images:
            reextract_all_images(
                project, detector, ocr,
                ocr_backend=ocr_backend,
                paddle_vl_engine=engine if ocr_backend == "paddleocr_vl_manga" else None,
                qwen_vl_ocr=engine if ocr_backend in ("qwen3_vl_4b", "qwen3_vl_8b") else None,
                vl_expand_ratio=cfg.vl_expand_ratio,
                bbox_contain_threshold=cfg.bbox_contain_threshold,
                bbox_min_side_ratio=cfg.bbox_min_side_ratio,
                corner_trim_ratio=cfg.solid_fill_corner_trim_ratio,
            )
        else:
            reextract_image(
                project, image_path, detector, ocr,
                ocr_backend=ocr_backend,
                paddle_vl_engine=engine if ocr_backend == "paddleocr_vl_manga" else None,
                qwen_vl_ocr=engine if ocr_backend in ("qwen3_vl_4b", "qwen3_vl_8b") else None,
                vl_expand_ratio=cfg.vl_expand_ratio,
                bbox_contain_threshold=cfg.bbox_contain_threshold,
                bbox_min_side_ratio=cfg.bbox_min_side_ratio,
                corner_trim_ratio=cfg.solid_fill_corner_trim_ratio,
            )
    else:
        # manga_ocr 后端
        detector, ocr = get_detector_and_ocr()
        if all_images:
            reextract_all_images(
                project, detector, ocr,
                bbox_contain_threshold=cfg.bbox_contain_threshold,
                bbox_min_side_ratio=cfg.bbox_min_side_ratio,
                corner_trim_ratio=cfg.solid_fill_corner_trim_ratio,
            )
        else:
            reextract_image(
                project, image_path, detector, ocr,
                bbox_contain_threshold=cfg.bbox_contain_threshold,
                bbox_min_side_ratio=cfg.bbox_min_side_ratio,
                corner_trim_ratio=cfg.solid_fill_corner_trim_ratio,
            )

    # 重新加载以反映 reextract_* 内部的 save_project 持久化结果
    proj = load_project(leaf_path)
    return {
        "leaf": leaf_path.name,
        "stage": proj.stage if proj else "",
        "images": _build_images_data(proj) if proj else [],
        "errors": proj.errors if proj else [],
    }


# ============================================================
# V2.4.1：问题块重做（问题块重新提取 / 问题块重新翻译）
# ============================================================
#
# 服务于项目列表页与详情页的「问题块重新提取」「问题块重新翻译」两个按钮。
# 问题块为严格并集：自动校正标记块（review_flag 非空）∪ 失败块（status=failed）。
# 两个按钮均作用于同一批问题块，按各自语义处理：
# - 重新提取：对所有问题块逐个重新 OCR（含已有 text 的标记块，重新覆盖原文）
# - 重新翻译：对所有问题块重新翻译；无 text 的失败块跳过（不可翻译）
# 运行时仅处理目标块，不重建其他正常块，避免破坏已校对内容。


def collect_rework_targets(project) -> list[TextBlock]:
    """收集「问题块」：校正标记块 ∪ 失败块（严格并集）。

    - 校正标记块：review_flag 非空（AI 校正时标记含日文/英文/数字等残留）
    - 失败块：status=failed（提取失败或翻译失败）

    两个按钮（重新提取 / 重新翻译）均以本函数的返回为目标集合。

    Returns:
        问题块 TextBlock 列表（按原顺序）
    """
    return [
        b for img in project.images for b in img.blocks
        if b.review_flag or b.status == STATUS_FAILED
    ]


def reextract_target_blocks(
    project,
    leaf_path: Path,
    targets: list[TextBlock],
    *,
    progress=None,
    cancel_event=None,
) -> dict:
    """对问题块逐个重新 OCR（块级，仅更新这些块的 text/status）。

    V2.4.1：作用于 ``collect_rework_targets`` 返回的问题块（标记 ∪ 失败）。
    对所有问题块重新 OCR，含已有 text 的标记块（重新覆盖原文为预期行为）。

    复用进程级单例 Detector/OCR 与 ``_get_recognize_fn``，与单块 reocr 路由
    保持一致的识别后端调度（manga_ocr 直识别 / VL/Paddle 扩边+回退）。

    Args:
        project: 已加载的 Project
        leaf_path: 项目根目录
        targets: collect_rework_targets 收集的问题块
        progress: 可选 ProgressTracker，用于进度回调
        cancel_event: 可选 threading.Event，设置后抛 PipelineCancelled

    Returns:
        {"updated": int, "failed": int, "total": int}

    Raises:
        PipelineCancelled: 用户中止
        OCRError: OCR 引擎级失败
    """
    if not targets:
        return {"updated": 0, "failed": 0, "total": 0}

    cfg = load_config()
    ocr_backend = cfg.ocr_backend
    vl_expand_ratio = cfg.vl_expand_ratio
    _, ocr = get_detector_and_ocr()
    recognize_fn = _get_recognize_fn(ocr_backend) if ocr_backend != "manga_ocr" else None

    if progress is not None:
        progress.total = len(targets)
        progress.current = 0

    updated = 0
    failed = 0
    for block in targets:
        if cancel_event is not None and cancel_event.is_set():
            raise PipelineCancelled("重新提取被中止")
        img_path = leaf_path / block.image_path
        if not img_path.exists():
            failed += 1
            continue
        try:
            with Image.open(img_path) as img:
                img.load()
                img_w, img_h = img.size
                x1, y1, x2, y2 = block.bbox
                crop = img.crop((x1, y1, x2, y2))
                if ocr_backend == "manga_ocr":
                    text = ocr.recognize(crop)
                    block.ocr_fallback = False
                else:
                    ex1, ey1, ex2, ey2 = expand_bbox(
                        block.bbox, img_w, img_h, vl_expand_ratio,
                    )
                    expanded_crop = img.crop((ex1, ey1, ex2, ey2))
                    try:
                        text = recognize_fn(expanded_crop) if recognize_fn else ""
                    except OCRError as e:
                        logger.warning(
                            "块 %s %s 识别失败，回退 manga-ocr: %s",
                            block.id, ocr_backend, e,
                        )
                        text = ""
                    if not text:
                        try:
                            text = ocr.recognize(crop)
                            block.ocr_fallback = bool(text)
                        except OCRError:
                            block.ocr_fallback = False
                            text = ""
                    else:
                        block.ocr_fallback = False
            block.text = text
            block.status = STATUS_EXTRACTED if text else STATUS_FAILED
            block.error = None if text else "OCR 识别为空"
            if text:
                updated += 1
            else:
                failed += 1
        except OCRError as e:
            block.status = STATUS_FAILED
            block.error = str(e)
            failed += 1
        if progress is not None:
            progress.current += 1
            progress.update(
                progress.current, len(targets),
                message=f"重新提取 {progress.current}/{len(targets)}",
            )

    save_project(project, leaf_path)
    return {"updated": updated, "failed": failed, "total": len(targets)}


def retranslate_target_blocks(
    project,
    leaf_path: Path,
    targets: list[TextBlock],
    *,
    progress=None,
    cancel_event=None,
) -> dict:
    """对问题块批量重新翻译（按预算分块逐块翻译，复用前文摘要机制）。

    V2.4.2：使用 ``split_chunks`` 按 ``chunk_input_budget`` 将问题块分块，
    逐块调用 ``translate_batch``，降低单次调用规模，减少模型指令跑偏概率。
    与 pipeline 翻译保持一致的预算计算（``chunk_input_budget = floor(context_size * CHUNK_INPUT_BUDGET_RATIO)``）。

    V2.4.1：作用于 ``collect_rework_targets`` 返回的问题块（标记 ∪ 失败）。
    无 text 的失败块不可翻译，跳过（计入 skipped）；其余问题块进入翻译。

    与整图 retranslate 端点一致：
    - 从 ChunkSummaryStore 读取前一个 chunk 的 summary 作为 previous_summary
    - 翻译成功后更新该图所在 chunk 的摘要
    - 校正标记块翻译成功后清除 review_flag（新译文已无残留）

    Args:
        project: 已加载的 Project
        leaf_path: 项目根目录
        targets: collect_rework_targets 收集的问题块
        progress: 可选 ProgressTracker
        cancel_event: 可选 threading.Event

    Returns:
        {"updated": int, "failed": int, "skipped": int, "total": int}

    Raises:
        PipelineCancelled: 用户中止
        TranslationError: 翻译失败
    """
    if not targets:
        return {"updated": 0, "failed": 0, "skipped": 0, "total": 0}

    from ...storage.chunk_summary_store import ChunkSummaryStore

    # 无 text 的失败块不可翻译，跳过；其余问题块进入翻译
    blocks = [b for b in targets if b.text]
    skipped = len(targets) - len(blocks)
    if not blocks:
        return {
            "updated": 0, "failed": 0, "skipped": skipped, "total": len(targets),
        }

    cfg = load_config()
    summary_store = ChunkSummaryStore(leaf_path)
    previous_summary = summary_store.get_summary_before_image(targets[0].image_path)
    chunk_index: int | None = None
    for record in summary_store.load():
        if targets[0].image_path in record.image_paths:
            chunk_index = record.chunk_index
            break

    if progress is not None:
        progress.total = len(blocks)
        progress.current = 0

    # V2.4.2：按预算分块，逐块翻译，降低单次调用规模减少模型跑偏
    # 预算计算与 pipeline 翻译一致：chunk_input_budget = floor(context_size * CHUNK_INPUT_BUDGET_RATIO)
    chunk_input_budget = math.floor(cfg.context_size * CHUNK_INPUT_BUDGET_RATIO)
    summary_budget = max(
        cfg.summary_budget_min,
        min(
            cfg.summary_budget_max,
            math.floor(cfg.context_size * cfg.summary_budget_ratio),
        ),
    )
    chunks = split_chunks(
        blocks, chunk_input_budget, summary_budget,
        token_counter=RoughEstimateCounter(),
    )

    updated = 0
    failed = 0
    progress_count = 0
    flagged_block_ids: list[str] = []
    with create_translator(cfg) as translator:
        translations_all: dict[str, str] = {}
        for chunk in chunks:
            if cancel_event is not None and cancel_event.is_set():
                raise PipelineCancelled("问题块重新翻译被中止")
            try:
                translations = translator.translate_batch(
                    chunk, previous_summary=previous_summary
                )
            except TranslationError as e:
                logger.warning("问题块分块翻译失败: %s", e)
                for b in chunk.blocks:
                    b.status = STATUS_FAILED
                    b.error = str(e)
                failed += len(chunk.blocks)
                progress_count += len(chunk.blocks)
                if progress is not None:
                    progress.current = progress_count
                continue

            for block in chunk.blocks:
                if translations.get(block.id):
                    block.translation = translations[block.id]
                    block.status = STATUS_TRANSLATED
                    block.error = None
                    # V2.4.3：重翻成功后固定调用一次自动校正（仅针对本次重翻的问题块）
                    # 复用 _correct_block 检测含日文/英文/数字并写入 review_flag
                    block.review_flag = _correct_block(block)
                    if block.review_flag:
                        flagged_block_ids.append(block.id)
                    translations_all[block.id] = translations[block.id]
                    updated += 1
                else:
                    block.status = STATUS_FAILED
                    block.error = "译文未在 LLM 返回中找到"
                    failed += 1
                progress_count += 1
                if progress is not None:
                    progress.current = progress_count
                    progress.update(
                        progress_count, len(blocks),
                        message=f"问题块重新翻译 {progress_count}/{len(blocks)}",
                    )

        # 翻译成功后更新该图所在 chunk 的摘要（失败不阻塞回填）
        if chunk_index is not None and updated > 0:
            try:
                new_summary = translator.summarize(
                    chunks[0], translations_all, summary_budget=summary_budget
                )
            except TranslationError as e:
                logger.warning("重翻后摘要生成失败（不影响翻译结果）: %s", e)
                new_summary = ""
            if new_summary:
                summary_store.update_summary(chunk_index, new_summary)

    # V2.4.3：更新状态栏对应统计（翻译 / 自动校正）
    # 重翻后重新计算 translate 与 correct 的阶段统计，供状态栏展示最新结果
    from ...models.project import compute_translate_stats

    project.stage_stats["translate"] = compute_translate_stats(project)
    project.stage_stats["correct"] = {
        "corrected_count": updated,
        "flagged_block_ids": flagged_block_ids,
    }

    save_project(project, leaf_path)
    return {
        "updated": updated,
        "failed": failed,
        "skipped": skipped,
        "total": len(targets),
    }