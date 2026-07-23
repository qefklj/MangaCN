"""项目重做 API 路由。

从 projects.py 拆分而来（S1-3.1），负责单图/单块的重提取、重 OCR、重翻译，
以及仅执行某阶段（translate-only / embed-only）。
"""
from __future__ import annotations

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
from ...storage.project_store import load_project, save_project
from ..deps import ensure_not_running, get_task_manager, validate_leaf
from ..schemas import (
    BlockResponse,
    PipelineConfig,
    ReextractRequest,
    ReocrRequest,
    RetranslateRequest,
)
from ..tasks import TaskManager, get_detector_and_ocr
from .projects_lifecycle import _build_images_data

router = APIRouter(prefix="/api/projects", tags=["projects"])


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

    # 复用进程级 Detector / OCR 单例，避免重复加载模型
    detector, ocr = get_detector_and_ocr()

    try:
        if body.all:
            reextract_all_images(proj, detector, ocr)
        else:
            # image_path 已由上方校验保证非 None；assert 给 mypy 静态检查用
            assert body.image_path is not None
            reextract_image(proj, body.image_path, detector, ocr)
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
    body: ReocrRequest = ...,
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

    通过 create_translator(config) 获取配置指定的翻译后端（Ollama / DeepSeek
    / Qwen / GPT / Kimi），使用 translate_batch 批量翻译后回填 block.translation。
    单块失败由后端内部处理；本端点只更新成功返回的译文。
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
        return {"image_path": body.image_path, "updated": 0}

    try:
        config = load_config()
    except ConfigError as e:
        raise HTTPException(status_code=400, detail=f"配置错误: {e}") from e

    # S2-4：统一 with 语法，自动调用 __exit__ → close()，无需 finally
    with create_translator(config) as translator:
        try:
            chunk = Chunk(index=0, blocks=blocks)
            translations = translator.translate_batch(chunk)
        except TranslationError as e:
            raise HTTPException(status_code=500, detail=f"翻译失败: {e}") from e

    updated = 0
    for block in blocks:
        if block.id in translations:
            block.translation = translations[block.id]
            block.status = STATUS_TRANSLATED
            block.error = None
            updated += 1

    save_project(proj, leaf_path)
    return {"image_path": body.image_path, "updated": updated}


def _find_image_record(proj: Project, image_path: str) -> ImageRecord | None:
    """按 image_path 查找项目中的 ImageRecord。

    path 与 ImageRecord.path 匹配即返回；不存在时返回 None，
    供调用方决定返回 404 还是 400。
    """
    for image in proj.images:
        if image.path == image_path:
            return image
    return None
