"""块编辑 API 路由。

提供 PATCH 接口修改单个 TextBlock 的 text / translation / status 字段，
是 Web 工作台校对流程的核心写入入口。
"""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException
from PIL import Image

from ...config import load_config
from ...core.chunker import Chunk
from ...core.translator import create_translator
from ...exceptions import ConfigError, MangaTranslatorError, OCRError, TranslationError
from ...models.text_block import (
    STATUS_EXTRACTED,
    STATUS_REVIEWED,
    STATUS_TRANSLATED,
    TextBlock,
)
from ...pipeline.embed import embed_block
from ...pipeline.runner import _load_reference_project
from ...storage.project_store import load_project, save_project
from ..deps import ensure_not_running, get_task_manager, validate_leaf
from ..schemas import (
    BatchBlockUpdate,
    BlockResponse,
    BlockUpdate,
    CreateBlockRequest,
    ReembedRequest,
)
from ..tasks import TaskManager, _resolve_font, _resolve_stroke_params, get_detector_and_ocr

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/projects", tags=["blocks"])

# S1-4：OCR 单例统一使用 tasks.get_detector_and_ocr()，避免双单例内存翻倍。


def _build_changes(payload: BlockUpdate) -> dict:
    """根据 payload 构造更新字典。

    translation 被修改时自动将 status 设为 reviewed（spec 要求）：
    校对者修改译文意味着该块已通过人工确认，标记为 reviewed 后
    embed(only_reviewed=True) 才会将其嵌入图片，避免遗漏。
    显式传入的 status 优先级最高，覆盖自动设置的 reviewed。
    """
    changes: dict = {}
    if payload.text is not None:
        changes["text"] = payload.text
    if payload.translation is not None:
        changes["translation"] = payload.translation
        changes["status"] = STATUS_REVIEWED
    if payload.bbox is not None:
        if len(payload.bbox) != 4:
            raise ValueError("bbox 必须为 4 个整数 [x1, y1, x2, y2]")
        x1, y1, x2, y2 = payload.bbox
        if any(v < 0 for v in (x1, y1, x2, y2)):
            raise ValueError("bbox 坐标不能为负数")
        if x2 <= x1 or y2 <= y1:
            raise ValueError("bbox 必须满足 x2 > x1 且 y2 > y1")
        changes["bbox"] = tuple(payload.bbox)
    if payload.status is not None:
        changes["status"] = payload.status
    return changes


def _to_response(block: TextBlock) -> BlockResponse:
    """将 TextBlock 转换为 API 响应体（bbox 由 tuple 转 list 以便 JSON 序列化）。"""
    return BlockResponse(
        id=block.id,
        image_path=block.image_path,
        bbox=list(block.bbox),
        text=block.text,
        translation=block.translation,
        status=block.status,
        orientation=block.orientation,
    )


@router.patch("/{leaf:path}/blocks/{block_id}")
def update_block(
    block_id: str,
    payload: BlockUpdate,
    leaf_path: Path = Depends(validate_leaf),
) -> BlockResponse:
    """更新指定块的 text / translation / status 字段。

    - 修改 translation 后 status 自动设为 reviewed
    - 修改 text 不影响 status（除非显式修改）
    - 持久化到 project.json

    错误响应：
    - 404 项目不存在或尚未提取
    - 404 块不存在
    - 422 未提供任何更新字段（Pydantic 字段非法由 FastAPI 自动 422）
    """
    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(status_code=404, detail="项目不存在或尚未提取")

    try:
        changes = _build_changes(payload)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if not changes:
        raise HTTPException(status_code=422, detail="未提供任何更新字段")

    if not proj.update_block(block_id, **changes):
        raise HTTPException(status_code=404, detail="块不存在")

    save_project(proj, leaf_path)
    return _to_response(proj.block_by_id(block_id))


@router.patch("/{leaf:path}/blocks")
def batch_update_blocks(
    payload: BatchBlockUpdate,
    leaf_path: Path = Depends(validate_leaf),
) -> dict:
    """批量更新块：设置状态或清空译文。

    - 批量标记 reviewed：payload.status = "reviewed"
    - 批量清空译文：payload.translation = ""
    """
    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(status_code=404, detail="项目不存在或尚未提取")

    updated = 0
    for block_id in payload.block_ids:
        if payload.status is not None:
            proj.update_block(block_id, status=payload.status)
            updated += 1
        elif payload.translation is not None:
            proj.update_block(block_id, translation=payload.translation, status=STATUS_REVIEWED)
            updated += 1

    save_project(proj, leaf_path)
    return {"updated": updated}


@router.post("/{leaf:path}/blocks/{block_id}/reocr")
def reocr_block(
    block_id: str,
    leaf_path: Path = Depends(validate_leaf),
) -> BlockResponse:
    """对指定块重新执行 OCR（裁剪原图 bbox 区域 → manga-ocr 识别）。

    - 更新 block.text 为重新识别的结果
    - 块状态保持不变（不自动设为 reviewed）
    """
    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(status_code=404, detail="项目不存在或尚未提取")

    block = proj.block_by_id(block_id)
    if block is None:
        raise HTTPException(status_code=404, detail="块不存在")

    # 找到原图文件
    img_path = leaf_path / block.image_path
    if not img_path.exists():
        raise HTTPException(status_code=404, detail=f"图片不存在: {block.image_path}")

    try:
        with Image.open(img_path) as img:
            x1, y1, x2, y2 = block.bbox
            crop = img.crop((x1, y1, x2, y2))
            _, ocr = get_detector_and_ocr()
            text = ocr.recognize(crop)
    # Image.open 可能抛 OSError/FileNotFoundError；ocr.recognize 可能抛 OCRError；
    # crop 可能抛 ValueError/TypeError（bbox 非法时）
    except (OCRError, OSError, ValueError, TypeError) as e:
        raise HTTPException(status_code=500, detail=f"OCR 识别失败: {e}")

    proj.update_block(block_id, text=text, status=STATUS_EXTRACTED)
    save_project(proj, leaf_path)

    return _to_response(proj.block_by_id(block_id))


@router.post("/{leaf:path}/blocks/{block_id}/retranslate")
def retranslate_block(
    block_id: str,
    leaf_path: Path = Depends(validate_leaf),
) -> BlockResponse:
    """对指定块重新执行翻译。

    - 使用当前配置的翻译后端翻译该块的 text
    - 更新 block.translation 为新译文，status 置为 translated
    - 翻译后端未返回该块译文时抛 500（视为单块翻译失败）

    错误响应：
    - 404 项目不存在或尚未提取
    - 404 块不存在
    - 422 块无 text，无法翻译
    - 400 翻译后端配置错误
    - 500 翻译失败
    """
    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(status_code=404, detail="项目不存在或尚未提取")

    block = proj.block_by_id(block_id)
    if block is None:
        raise HTTPException(status_code=404, detail="块不存在")

    if not block.text:
        raise HTTPException(status_code=422, detail="块无原文，无法翻译")

    try:
        config = load_config()
    except ConfigError as e:
        raise HTTPException(status_code=400, detail=f"配置错误: {e}") from e

    # S2-4：统一 with 语法，自动调用 __exit__ → close()，无需 finally
    with create_translator(config) as translator:
        try:
            chunk = Chunk(index=0, blocks=[block])
            translations = translator.translate_batch(chunk)
        except TranslationError as e:
            raise HTTPException(status_code=500, detail=f"翻译失败: {e}") from e

    if block.id not in translations:
        raise HTTPException(status_code=500, detail="翻译后端未返回该块译文")

    proj.update_block(
        block_id,
        translation=translations[block.id],
        status=STATUS_TRANSLATED,
    )
    save_project(proj, leaf_path)

    return _to_response(proj.block_by_id(block_id))


@router.post("/{leaf:path}/blocks/{block_id}/reembed")
def reembed_block(
    block_id: str,
    payload: ReembedRequest = Body(default_factory=ReembedRequest),
    leaf_path: Path = Depends(validate_leaf),
) -> dict:
    """对指定块重新嵌字（修复区域 + 渲染译文 → 保存到原图同目录加 _cn 后缀）。

    使用当前配置的字体和修复器设置。
    支持块级覆盖：请求体 font_path / embed_bbox 非 None 时先持久化到
    block.font_path / block.embed_bbox，再透传给 embed_block() 重新嵌字。
    返回输出图片路径。

    错误响应：
    - 404 项目不存在或尚未提取
    - 404 块不存在
    - 422 块无译文，无法嵌字
    - 500 嵌字失败（修复或渲染异常）
    """
    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(status_code=404, detail="项目不存在或尚未提取")

    block = proj.block_by_id(block_id)
    if block is None:
        raise HTTPException(status_code=404, detail="块不存在")

    if not block.translation:
        raise HTTPException(status_code=422, detail="块无译文，无法嵌字")

    # 块级覆盖参数持久化：spec Task 23.2 要求「拖拽译文块到新位置，保存到
    # block.embed_bbox」，重嵌字时同样需要持久化，保证下次不传参数也能复用。
    # 仅在显式传入新值时覆盖，避免误清空已保存的块级配置。
    if payload.font_path is not None:
        block.font_path = payload.font_path
    if payload.embed_bbox is not None:
        block.embed_bbox = payload.embed_bbox
    # 上述块级字段更新后立即落盘，避免后续 embed_block 内部异常导致配置丢失
    save_project(proj, leaf_path)

    try:
        font_path = _resolve_font(None)
        # V1.16：解析描边参数与无字版项目，与 _run_embed 保持一致
        stroke_width, stroke_color = _resolve_stroke_params(None)
        reference_project = _load_reference_project(proj)
        # V1.17.8：从配置读取 bbox 扩边比例
        app_cfg = load_config()
        out_path = embed_block(
            proj,
            block_id,
            font_path=str(font_path),
            # 显式透传块级覆盖参数，保持调用清晰；
            # embed_block 内部回退链：函数参数 > TextBlock 字段 > 全局 font_path / bbox
            block_font_path=block.font_path,
            block_embed_bbox=block.embed_bbox,
            reference_project=reference_project,
            stroke_width=stroke_width,
            stroke_color=stroke_color,
            expand_ratio=app_cfg.inpainter_expand_ratio,
        )
        block.status = STATUS_REVIEWED  # 标记为已嵌字
        save_project(proj, leaf_path)
        return {"output_path": str(out_path), "block_id": block_id}
    except (MangaTranslatorError, OSError, ValueError, RuntimeError) as e:
        raise HTTPException(status_code=500, detail=f"嵌字失败: {e}")


@router.post("/{leaf:path}/blocks", response_model=BlockResponse, status_code=201)
def create_block(
    leaf: str,
    req: CreateBlockRequest,
    leaf_path: Path = Depends(validate_leaf),
    _check: None = Depends(ensure_not_running),
    task_manager: TaskManager = Depends(get_task_manager),
) -> BlockResponse:
    """V1.1.3 创建新文字块。

    流程：
    1. 加载 project，不存在抛 404
    2. 检查 task_manager.is_running(leaf_path)，运行中抛 409
    3. 校验 req.bbox 长度为 4（Pydantic 已用 Field(min_length=4, max_length=4)
       约束，此处兜底返回友好 422 提示）
    4. 校验 req.image_path 在 project.images 中（否则 422）
    5. 校验 bbox 合法：x2 > x1+10, y2 > y1+10（否则 422）
    6. 校验 bbox 不超出图片边界：x2 <= img.width, y2 <= img.height（否则 422）
    7. 调用 project.add_block(image_path, tuple(bbox), text, orientation)
    8. save_project 持久化
    9. 返回 201 + BlockResponse
    """
    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(status_code=404, detail="项目不存在")

    if len(req.bbox) != 4:
        raise HTTPException(
            status_code=422, detail="bbox 必须为 4 个整数 [x1,y1,x2,y2]"
        )

    target_image = None
    for img in proj.images:
        if img.path == req.image_path:
            target_image = img
            break
    if target_image is None:
        raise HTTPException(status_code=422, detail=f"图片不存在: {req.image_path}")

    x1, y1, x2, y2 = req.bbox
    if x2 <= x1 + 10 or y2 <= y1 + 10:
        raise HTTPException(
            status_code=422,
            detail="bbox 非法：x2 必须 > x1+10, y2 必须 > y1+10",
        )

    if x2 > target_image.width or y2 > target_image.height:
        raise HTTPException(
            status_code=422,
            detail=f"bbox 超出图片边界 ({target_image.width}x{target_image.height})",
        )

    block = TextBlock(
        id=req.block_id or "",
        image_path=req.image_path,
        bbox=tuple(req.bbox),
        text=req.text,
        orientation=req.orientation,
        status=STATUS_EXTRACTED,
        translation=None,
    )
    try:
        block = proj.add_block_with_reorder(block, req.image_path)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))

    save_project(proj, leaf_path)
    return _to_response(block)


@router.delete("/{leaf:path}/blocks/{block_id}", status_code=204)
def delete_block(
    leaf: str,
    block_id: str,
    leaf_path: Path = Depends(validate_leaf),
    _check: None = Depends(ensure_not_running),
    task_manager: TaskManager = Depends(get_task_manager),
):
    """V1.1.3 删除文字块。

    流程：
    1. 加载 project，不存在抛 404
    2. 检查 task_manager.is_running(leaf_path)，运行中抛 409
    3. 调用 project.remove_block(block_id)
    4. 返回 True 则 save_project + 返回 204
    5. 返回 False 则抛 404
    """
    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(status_code=404, detail="项目不存在")

    if not proj.remove_block(block_id):
        raise HTTPException(status_code=404, detail="块不存在")

    save_project(proj, leaf_path)
