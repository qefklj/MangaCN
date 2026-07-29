"""项目重做 API 路由。

从 projects.py 拆分而来（S1-3.1），负责单图/单块的重提取、重 OCR、重翻译，
以及仅执行某阶段（translate-only / embed-only）。
"""
from __future__ import annotations

import logging
import math
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from PIL import Image, UnidentifiedImageError

from ...config import load_config
from ...core.chunker import Chunk
from ...core.translator import create_translator
from ...exceptions import (
    ConfigError,
    DetectionError,
    MangaTranslatorError,
    OCRError,
    PipelineCancelled,
    ProjectIOError,
    TranslationError,
)
from ...models.project import ImageRecord, Project
from ...models.text_block import (
    STAGE_APPROVED,
    STAGE_AWAITING_EMBED_REVIEW,
    STAGE_AWAITING_EXTRACT_REVIEW,
    STAGE_AWAITING_REVIEW,
    STAGE_EXTRACTED,
    STATUS_EXTRACTED,
    STATUS_FAILED,
    STATUS_TRANSLATED,
)
from ...pipeline.extract import reextract_all_images, reextract_image
from ...storage.chunk_summary_store import ChunkSummaryStore
from ...storage.project_store import load_project, save_project
from ..deps import ensure_not_running, get_task_manager, validate_leaf
from ..schemas import (
    BlockResponse,
    PipelineConfig,
    ReextractRequest,
    ReocrImageRequest,
    ReocrRequest,
    RetranslateRequest,
    RewriteSummaryRequest,
)
from ..tasks import TaskManager, get_detector_and_ocr, get_paddle_vl_engine
from .projects_lifecycle import _build_images_data

router = APIRouter(prefix="/api/projects", tags=["projects"])

logger = logging.getLogger(__name__)


@router.post("/{leaf:path}/reextract", status_code=200)
def reextract(
    leaf_path: Path = Depends(validate_leaf),
    _check: None = Depends(ensure_not_running),
    body: ReextractRequest = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """重提取单张或全部图片（同步阻塞）。

    V1.1：Task 12 实现。同步执行而非异步提交到 TaskManager，理由：
    - 单张重提取通常 <5 秒，同步即可
    - 全部重提取可能较慢，但 TaskManager 当前仅支持 run_full_pipeline / embed
      两种任务类型，扩展支持 reextract 需引入新方法签名；
      V1.1 接受同步阻塞的权衡，避免本任务过度扩张
    - FastAPI 同步路由（def 而非 async def）会在线程池中执行，
      不会阻塞主事件循环；客户端连接超时由前端控制

    请求体：
    - all=True：重提取项目内所有图片
    - image_path 非 None：仅重提取指定单张
    - 两者同时为 True 或同时为空：返回 422

    成功返回 200 + 新的 images 列表（与 GET /{leaf} 同结构），
    便于前端直接刷新块表而无需再次请求项目详情。

    Detector / OCR 复用进程级单例（get_detector_and_ocr），避免每次请求
    重复加载模型（~76MB 检测器 + manga-ocr）。
    """
    # 参数互斥校验：FastAPI 字段级 validator 难以表达跨字段约束，路由内手动校验
    if body.all and body.image_path is not None:
        raise HTTPException(
            status_code=422,
            detail="image_path 与 all 互斥，不可同时给出",
        )
    if not body.all and body.image_path is None:
        raise HTTPException(
            status_code=422,
            detail="需指定 image_path 或 all=true 之一",
        )

    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(
            status_code=404,
            detail="项目不存在，请先执行 extract 阶段",
        )

    # V2.0.4.2：所有后端恒定使用 comic-text-detector 检测，区别仅在识别引擎
    cfg = load_config()
    ocr_backend = cfg.ocr_backend
    logger.info("reextract 请求：leaf=%s, ocr_backend=%s, all=%s, image_path=%s",
                leaf_path.name, ocr_backend, body.all, body.image_path)

    try:
        if ocr_backend in ("paddleocr_vl", "paddleocr_vl_manga"):
            # VL 后端：comic-text-detector 检测 + VL 识别（不需要 manga-ocr）
            variant = "manga" if ocr_backend == "paddleocr_vl_manga" else "default"
            paddle_vl_engine = get_paddle_vl_engine(variant=variant)
            detector, ocr = get_detector_and_ocr()
            if body.all:
                reextract_all_images(
                    proj, detector,
                    ocr_backend=ocr_backend, paddle_vl_engine=paddle_vl_engine,
                    bbox_contain_threshold=cfg.bbox_contain_threshold,
                )
            else:
                assert body.image_path is not None
                reextract_image(
                    proj, body.image_path, detector,
                    ocr_backend=ocr_backend, paddle_vl_engine=paddle_vl_engine,
                    bbox_contain_threshold=cfg.bbox_contain_threshold,
                )
        else:
            # manga_ocr 后端：复用进程级 Detector / OCR 单例
            detector, ocr = get_detector_and_ocr()
            if body.all:
                reextract_all_images(
                    proj, detector, ocr,
                    bbox_contain_threshold=cfg.bbox_contain_threshold,
                )
            else:
                assert body.image_path is not None
                reextract_image(
                    proj, body.image_path, detector, ocr,
                    bbox_contain_threshold=cfg.bbox_contain_threshold,
                )
    except PipelineCancelled:
        # 用户中止：返回 409 让前端感知冲突状态，引导用户重新触发
        raise HTTPException(status_code=409, detail="重提取被中止")
    except (DetectionError, OCRError) as e:
        # 检测/OCR 失败属于模型层错误，归 500；前端可提示重试
        raise HTTPException(
            status_code=500,
            detail=f"重提取失败: {type(e).__name__}: {e}",
        )
    except (MangaTranslatorError, ProjectIOError) as e:
        # 业务异常：图片不存在 / 项目 IO 失败等，归 400
        raise HTTPException(
            status_code=400,
            detail=f"{type(e).__name__}: {e}",
        )

    # 重新加载以反映 reextract_* 内部的 save_project 持久化结果
    proj = load_project(leaf_path)
    return {
        "leaf": leaf_path.name,
        "stage": proj.stage if proj else "",
        "images": _build_images_data(proj) if proj else [],
        "errors": proj.errors if proj else [],
    }


@router.post("/{leaf:path}/translate", status_code=202)
def translate_only(
    leaf_path: Path = Depends(validate_leaf),
    _check: None = Depends(ensure_not_running),
    cfg: PipelineConfig = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """仅执行翻译阶段。

    要求项目 stage 为 extracted 或 awaiting_extract_review，否则返回 409。
    """
    proj = load_project(leaf_path)
    if proj is None or proj.stage not in (STAGE_EXTRACTED, STAGE_AWAITING_EXTRACT_REVIEW):
        raise HTTPException(status_code=409, detail="当前状态不允许翻译（需先完成提取）")
    if not task_manager.start_pipeline(
        leaf_path, cfg.model_dump(), review_checkpoint=True,
        extract_checkpoint=False, embed_checkpoint=False,
    ):
        raise HTTPException(status_code=409, detail="任务正在运行")
    return {"task_status": "running", "leaf": leaf_path.name}


@router.post("/{leaf:path}/embed", status_code=202)
def embed_only(
    leaf_path: Path = Depends(validate_leaf),
    _check: None = Depends(ensure_not_running),
    cfg: PipelineConfig = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """仅执行嵌字阶段。

    要求项目 stage 为 awaiting_review 或 approved，否则返回 409。
    """
    proj = load_project(leaf_path)
    if proj is None or proj.stage not in (STAGE_AWAITING_REVIEW, STAGE_APPROVED, STAGE_AWAITING_EMBED_REVIEW):
        raise HTTPException(status_code=409, detail="当前状态不允许嵌字（需先完成校对）")
    if not task_manager.start_embed(leaf_path, cfg.model_dump()):
        raise HTTPException(status_code=409, detail="任务正在运行")
    return {"task_status": "running", "leaf": leaf_path.name}


@router.post("/{leaf:path}/reocr", status_code=200)
def reocr(
    leaf_path: Path = Depends(validate_leaf),
    _check: None = Depends(ensure_not_running),
    body: ReocrImageRequest = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """对指定图片上的所有文字块依次重新 OCR 识别。

    复用 TaskManager 进程级 Detector / OCR 单例，避免重复加载模型。
    单块 OCR 失败时标记该块为 failed 并继续处理其余块，不中断整张图片。
    图片无文字块时返回 200 + updated=0，供前端 toast 提示。
    """

    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(
            status_code=404,
            detail="项目不存在，请先执行 extract 阶段",
        )

    image_record = _find_image_record(proj, body.image_path)
    if image_record is None:
        raise HTTPException(status_code=404, detail=f"图片不存在: {body.image_path}")

    blocks = image_record.blocks
    if not blocks:
        return {"image_path": body.image_path, "updated": 0}

    full_path = Path(proj.root_path) / body.image_path
    if not full_path.exists():
        raise HTTPException(
            status_code=400,
            detail=f"图片文件不存在: {body.image_path}",
        )

    # 复用进程级单例；detector 在本端点中无需使用，但工厂返回元组
    _, ocr = get_detector_and_ocr()
    updated = 0

    try:
        with Image.open(full_path) as img:
            img.load()
            for block in blocks:
                x1, y1, x2, y2 = block.bbox
                crop = img.crop((x1, y1, x2, y2))
                try:
                    text = ocr.recognize(crop)
                    block.text = text
                    block.status = STATUS_EXTRACTED
                    block.error = None
                    updated += 1
                except OCRError as e:
                    block.status = STATUS_FAILED
                    block.error = str(e)
    except (OSError, UnidentifiedImageError) as e:
        raise HTTPException(
            status_code=400,
            detail=f"无法打开图片: {e}",
        ) from e

    save_project(proj, leaf_path)
    return {"image_path": body.image_path, "updated": updated}


@router.post("/{leaf:path}/retranslate", status_code=200)
def retranslate(
    leaf_path: Path = Depends(validate_leaf),
    _check: None = Depends(ensure_not_running),
    body: RetranslateRequest = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """对指定图片上有 text 的文字块调用当前翻译后端重新翻译。

    V1.19.2：整图重翻上下文恢复（B6）。
    - 调用 ``translate_batch`` 前从 ``ChunkSummaryStore`` 读取目标图所在 chunk
      的前一个 chunk 的 summary，作为 ``previous_summary`` 传入。
    - 重翻成功后调用 ``translator.summarize`` 重新生成该图所在 chunk 的摘要，
      并通过 ``ChunkSummaryStore.update_summary`` 更新持久化记录。
    - 无历史摘要文件时 ``previous_summary`` 为空字符串，行为与旧版一致。

    通过 create_translator(config) 获取配置指定的翻译后端（Ollama / DeepSeek
    / Qwen / GPT / Kimi），使用 translate_batch 批量翻译后回填 block.translation。
    单块失败由后端内部处理；本端点只更新成功返回的译文。

    返回体：
    - ``image_path``: 目标图片路径
    - ``updated``: 成功翻译的块数
    - ``previous_summary_used``: 是否使用了前文摘要（true 表示 previous_summary 非空）
    - ``chunk_index``: 目标图所在 chunk 的 index（无匹配时为 null）
    """

    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(
            status_code=404,
            detail="项目不存在，请先执行 extract 阶段",
        )

    image_record = _find_image_record(proj, body.image_path)
    if image_record is None:
        raise HTTPException(status_code=404, detail=f"图片不存在: {body.image_path}")

    blocks = [b for b in image_record.blocks if b.text]
    if not blocks:
        # V1.19.2：无待翻译块时也返回新字段，保持响应结构一致
        return {
            "image_path": body.image_path,
            "updated": 0,
            "previous_summary_used": False,
            "chunk_index": None,
        }

    try:
        config = load_config()
    except ConfigError as e:
        raise HTTPException(status_code=400, detail=f"配置错误: {e}") from e

    # V1.19.2：从持久化存储恢复前文摘要（B6）
    # ChunkSummaryStore 在 load_project 之后创建，确保 leaf_path 有效
    summary_store = ChunkSummaryStore(leaf_path)
    previous_summary = summary_store.get_summary_before_image(body.image_path)
    # 查找目标图所在 chunk 的 index（用于重翻后更新该 chunk 的摘要）
    chunk_index: int | None = None
    for record in summary_store.load():
        if body.image_path in record.image_paths:
            chunk_index = record.chunk_index
            break

    # S2-4：统一 with 语法，自动调用 __exit__ → close()，无需 finally
    with create_translator(config) as translator:
        try:
            chunk = Chunk(index=0, blocks=blocks)
            translations = translator.translate_batch(
                chunk, previous_summary=previous_summary
            )
        except TranslationError as e:
            raise HTTPException(status_code=500, detail=f"翻译失败: {e}") from e

        updated = 0
        for block in blocks:
            if block.id in translations:
                block.translation = translations[block.id]
                block.status = STATUS_TRANSLATED
                block.error = None
                updated += 1

        # V1.19.2：重翻成功后更新该图所在 chunk 的摘要（B6）
        # 摘要更新失败不阻塞翻译结果回填（决策 4）
        if chunk_index is not None and updated > 0:
            # summary_budget 从 config 读取（与 translate.py 一致的 clamp 公式）
            summary_budget = max(
                config.summary_budget_min,
                min(
                    config.summary_budget_max,
                    math.floor(config.context_size * config.summary_budget_ratio),
                ),
            )
            try:
                new_summary = translator.summarize(
                    chunk, translations, summary_budget=summary_budget
                )
            except TranslationError as e:
                # 摘要失败不致命，仅记日志，不更新持久化摘要（避免空摘要覆盖）
                logger.warning(
                    "重翻后摘要生成失败（不影响翻译结果）: %s", e
                )
                new_summary = ""
            if new_summary:
                summary_store.update_summary(chunk_index, new_summary)

    save_project(proj, leaf_path)
    return {
        "image_path": body.image_path,
        "updated": updated,
        "previous_summary_used": bool(previous_summary),
        "chunk_index": chunk_index,
    }


@router.post("/{leaf:path}/rewrite-summary", status_code=200)
def rewrite_summary(
    leaf_path: Path = Depends(validate_leaf),
    _check: None = Depends(ensure_not_running),
    body: RewriteSummaryRequest = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """V1.19.2：重写指定图片所在 chunk 的摘要（B7）。

    用当前译文重新调用 ``translator.summarize`` 生成摘要，并通过
    ``ChunkSummaryStore.update_summary`` 更新持久化记录。

    使用场景：
    - 用户手动修改了译文后，希望刷新该 chunk 的摘要以反映最新内容
    - LLM 生成的摘要质量不佳，用户希望重新生成

    返回体：
    - ``image_path``: 目标图片路径
    - ``chunk_index``: 目标图所在 chunk 的 index
    - ``summary_length``: 新摘要的字符数
    - ``summary``: 新摘要内容（供前端调试或未来展示）

    错误场景：
    - 404: 项目不存在 / 图片不存在
    - 400: 无历史摘要记录（目标图不在任何 chunk）/ 无译文（无法生成摘要）
    - 500: 摘要生成失败（TranslationError）
    """

    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(
            status_code=404,
            detail="项目不存在，请先执行 extract 阶段",
        )

    image_record = _find_image_record(proj, body.image_path)
    if image_record is None:
        raise HTTPException(status_code=404, detail=f"图片不存在: {body.image_path}")

    # V1.19.2：仅含有译文的 block 才能用于生成摘要
    blocks = [b for b in image_record.blocks if b.translation]
    if not blocks:
        raise HTTPException(
            status_code=400,
            detail="当前图片无译文，无法生成摘要",
        )

    try:
        config = load_config()
    except ConfigError as e:
        raise HTTPException(status_code=400, detail=f"配置错误: {e}") from e

    # V1.19.2：查找目标图所在 chunk 的 index（B7 决策 5）
    # 无历史摘要记录时返回 400（用户咨询 2026-07-27）
    summary_store = ChunkSummaryStore(leaf_path)
    chunk_index: int | None = None
    for record in summary_store.load():
        if body.image_path in record.image_paths:
            chunk_index = record.chunk_index
            break
    if chunk_index is None:
        raise HTTPException(
            status_code=400,
            detail="无历史摘要记录，请先执行完整翻译生成摘要",
        )

    # V1.19.2：summary_budget 从 config 读取（与 B6 一致的 clamp 公式）
    summary_budget = max(
        config.summary_budget_min,
        min(
            config.summary_budget_max,
            math.floor(config.context_size * config.summary_budget_ratio),
        ),
    )

    # 构造 chunk 与 translations（决策 7 / 8）
    # blocks 已经过滤了无译文的块，translations 构造时无需二次过滤
    chunk = Chunk(index=0, blocks=blocks)
    translations = {b.id: b.translation for b in blocks}

    # S2-4：统一 with 语法，自动调用 __exit__ → close()，无需 finally
    with create_translator(config) as translator:
        try:
            new_summary = translator.summarize(
                chunk, translations, summary_budget=summary_budget
            )
        except TranslationError as e:
            raise HTTPException(
                status_code=500, detail=f"摘要生成失败: {e}"
            ) from e

    # V1.19.2：更新持久化摘要（决策 9）
    # update_summary 是 ChunkSummaryStore 的方法，与 translator 生命周期无关，
    # 可在 with 块外调用（translator 已关闭不影响 store 操作）
    # update_summary 内部找不到记录时记 warning，路由层不额外处理（决策 15）
    summary_store.update_summary(chunk_index, new_summary)

    # 重写摘要不改变项目状态，不调用 save_project（决策 14）
    return {
        "image_path": body.image_path,
        "chunk_index": chunk_index,
        "summary_length": len(new_summary),
        "summary": new_summary,
    }


def _find_image_record(proj: Project, image_path: str) -> ImageRecord | None:
    """按 image_path 查找项目中的 ImageRecord。

    path 与 ImageRecord.path 匹配即返回；不存在时返回 None，
    供调用方决定返回 404 还是 400。
    """
    for image in proj.images:
        if image.path == image_path:
            return image
    return None
