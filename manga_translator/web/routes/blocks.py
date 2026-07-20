"""块编辑 API 路由。

提供 PATCH 接口修改单个 TextBlock 的 text / translation / status 字段，
是 Web 工作台校对流程的核心写入入口。
"""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from PIL import Image

from ...core.ocr import OCR
from ...models.text_block import STATUS_EXTRACTED, STATUS_REVIEWED, TextBlock
from ...pipeline.embed import embed_block
from ...storage.project_store import load_project, save_project
from ..deps import validate_leaf
from ..schemas import BatchBlockUpdate, BlockResponse, BlockUpdate
from ..tasks import _resolve_font

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/projects", tags=["blocks"])

# 模块级 OCR 单例，懒加载
_ocr_instance: OCR | None = None


def _get_ocr() -> OCR:
    global _ocr_instance
    if _ocr_instance is None:
        _ocr_instance = OCR()
    return _ocr_instance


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
            ocr = _get_ocr()
            text = ocr.recognize(crop)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"OCR 识别失败: {e}")

    proj.update_block(block_id, text=text, status=STATUS_EXTRACTED)
    save_project(proj, leaf_path)

    return _to_response(proj.block_by_id(block_id))


@router.post("/{leaf:path}/blocks/{block_id}/reembed")
def reembed_block(
    block_id: str,
    leaf_path: Path = Depends(validate_leaf),
) -> dict:
    """对指定块重新嵌字（修复区域 + 渲染译文 → 保存到 output/）。

    - 使用当前配置的字体和修复器设置
    - 返回输出图片路径
    """
    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(status_code=404, detail="项目不存在或尚未提取")

    block = proj.block_by_id(block_id)
    if block is None:
        raise HTTPException(status_code=404, detail="块不存在")

    if not block.translation:
        raise HTTPException(status_code=422, detail="块无译文，无法嵌字")

    try:
        font_path = _resolve_font(None)
        out_path = embed_block(
            proj,
            block_id,
            font_path=str(font_path),
        )
        block.status = STATUS_REVIEWED  # 标记为已嵌字
        save_project(proj, leaf_path)
        return {"output_path": str(out_path), "block_id": block_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"嵌字失败: {e}")
