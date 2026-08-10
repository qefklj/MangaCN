"""块编辑 API 路由。

提供 PATCH 接口修改单个 TextBlock 的 text / translation / status 字段，
是 Web 工作台校对流程的核心写入入口。
"""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from PIL import Image

import numpy as np

from ...config import load_config
from ...core.chunker import Chunk
from ...core.text_renderer import TextRenderer
from ...core.translator import create_translator
from ...exceptions import ConfigError, MangaTranslatorError, OCRError, TranslationError
from ...models.text_block import (
    STATUS_EXTRACTED,
    STATUS_FAILED,
    STATUS_REVIEWED,
    STATUS_TRANSLATED,
    TextBlock,
)
from ...pipeline.embed import embed_block
from ...pipeline.runner import _load_reference_project
from ...storage.mask_store import load_mask
from ...storage.project_store import load_project, save_project
from ..deps import ensure_not_running, get_task_manager, validate_leaf
from ..schemas import (
    BatchBlockUpdate,
    BlockResponse,
    BlockUpdate,
    CreateBlockRequest,
    ReembedRequest,
    ReocrRequest,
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
    # V1.19.0 新增：embed_bbox 校验与持久化
    if payload.embed_bbox is not None:
        if len(payload.embed_bbox) != 4:
            raise ValueError("embed_bbox 必须为 4 个数字 [x1, y1, x2, y2]")
        changes["embed_bbox"] = tuple(payload.embed_bbox)
    if payload.status is not None:
        changes["status"] = payload.status
    # V2.0.4.4：bbox/embed_bbox 变更需重生成 mask，打 mask_dirty 标签
    if payload.bbox is not None or payload.embed_bbox is not None:
        changes["mask_dirty"] = True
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
        ocr_fallback=block.ocr_fallback,  # V2.0.4.3
    )


@router.patch("/{leaf:path}/blocks/{block_id}")
def update_block(
    block_id: str,
    payload: BlockUpdate,
    leaf_path: Path = Depends(validate_leaf),
    request: Request = None,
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

    save_project(proj, leaf_path, root_path=getattr(request.app.state, "root", None) if request else None)
    return _to_response(proj.block_by_id(block_id))


@router.patch("/{leaf:path}/blocks")
def batch_update_blocks(
    payload: BatchBlockUpdate,
    leaf_path: Path = Depends(validate_leaf),
    request: Request = None,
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

    save_project(proj, leaf_path, root_path=getattr(request.app.state, "root", None) if request else None)
    return {"updated": updated}


@router.post("/{leaf:path}/blocks/{block_id}/reocr")
def reocr_block(
    block_id: str,
    payload: ReocrRequest | None = Body(default=None),
    leaf_path: Path = Depends(validate_leaf),
    request: Request = None,
) -> BlockResponse:
    """对指定块重新执行 OCR（裁剪原图 bbox 区域 → 识别引擎）。

    V1.19.0：支持可选 use_mask / dilate 参数，用于 mask 引导 OCR。
    V2.0.4.3：按 ``ocr_backend`` 配置选择识别引擎，与首次提取保持一致。
    V2.0.4.5：paddleocr_vl 已移除（与 paddleocr_vl_manga 重复），仅保留 manga 变体。
    V2.0.4.7：qwen3_vl_* 改为混合模式，与 VL/PaddleOCR 后端同逻辑。
    - ``manga_ocr``：直接用 manga-ocr 识别原 bbox 裁剪图（不扩边）
    - ``paddleocr`` / ``paddleocr_vl_manga`` / ``qwen3_vl_4b`` / ``qwen3_vl_8b``：
      扩边裁剪 → VL/PP-OCRv4/Qwen3-VL 识别 → 空识别回退 manga-ocr（标记 ``ocr_fallback=True``）

    - 更新 block.text 为重新识别的结果
    - 块状态置为 extracted（有 text）或 failed（无 text）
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

    # V1.19.0：可选使用 mask 引导（仅 manga_ocr 后端生效）
    use_mask = payload.use_mask if payload and payload.use_mask else False
    dilate = payload.dilate if payload and payload.dilate is not None else 0
    dilate = max(0, min(50, dilate))  # clamp 0-50

    # V2.0.4.3：读取后端配置 + 扩边比例，与首次提取行为对齐
    cfg = load_config()
    ocr_backend = cfg.ocr_backend
    vl_expand_ratio = cfg.vl_expand_ratio
    logger.info(
        "reocr_block: block_id=%s, ocr_backend=%s", block_id, ocr_backend,
    )

    try:
        with Image.open(img_path) as img:
            img.load()
            img_w, img_h = img.size
            x1, y1, x2, y2 = block.bbox
            crop = img.crop((x1, y1, x2, y2))
            detector, ocr = get_detector_and_ocr()

            if ocr_backend == "manga_ocr":
                # manga_ocr 后端：直接识别原 bbox 裁剪图（不扩边）
                text = ocr.recognize(crop)
                block.ocr_fallback = False
            else:
                # V2.0.4.7：所有 VL/PaddleOCR/Qwen3-VL 后端统一走扩边识别路径
                # 扩边裁剪 → 识别 → 空回退 manga-ocr
                from ...pipeline.extract import expand_bbox
                from ._shared import _get_recognize_fn

                ex1, ey1, ex2, ey2 = expand_bbox(
                    block.bbox, img_w, img_h, vl_expand_ratio,
                )
                expanded_crop = img.crop((ex1, ey1, ex2, ey2))
                recognize_fn = _get_recognize_fn(ocr_backend)

                try:
                    text = recognize_fn(expanded_crop)
                except OCRError as e:
                    logger.warning(
                        "块 %s %s reocr 识别失败，回退 manga-ocr: %s",
                        block_id, ocr_backend, e,
                    )
                    text = ""

                if not text:
                    # 回退 manga-ocr（用原始 bbox 裁剪，不扩边）
                    text = ocr.recognize(crop)
                    block.ocr_fallback = bool(text)
                    if block.ocr_fallback:
                        logger.info("块 %s reocr 回退 manga-ocr 成功", block_id)
                else:
                    block.ocr_fallback = False

            # V2.0.4.4：消耗 mask_dirty 标签，重生成 mask
            # mask_dirty=True 表示 bbox/embed_bbox 曾被修改或块为新建，
            # 需重跑 comic-text-detector 生成与新 bbox 匹配的 mask。
            if block.mask_dirty:
                try:
                    regions = detector.detect(img)
                except (OSError, RuntimeError, ValueError) as e:
                    logger.warning("块 %s reocr detect 失败: %s", block_id, e)
                    regions = []
                if regions:
                    from ...core.mask_resolver import _iou
                    best_region = max(regions, key=lambda r: _iou(block.bbox, r.bbox))
                    best_iou = _iou(block.bbox, best_region.bbox)
                    if best_iou >= 0.3 and best_region.mask is not None:
                        from ...storage.mask_store import save_mask, save_mask_to_db
                        new_mask_path = save_mask(
                            leaf_path, block.image_path, block.id, best_region.mask,
                        )
                        save_mask_to_db(
                            leaf_path, block.image_path, block.id, new_mask_path,
                            img_w, img_h, block.bbox,
                        )
                        block.mask_path = new_mask_path
                        block.mask_dirty = False
                        logger.info(
                            "块 %s reocr 重生成 mask（IoU=%.2f）", block_id, best_iou,
                        )
                    else:
                        logger.warning(
                            "块 %s reocr 无匹配检测区域（IoU=%.2f），保留 mask_dirty",
                            block_id, best_iou,
                        )
                else:
                    logger.warning("块 %s reocr 检测无区域，保留 mask_dirty", block_id)
    # Image.open 可能抛 OSError/FileNotFoundError；ocr.recognize 可能抛 OCRError；
    # crop 可能抛 ValueError/TypeError（bbox 非法时）
    except (OCRError, OSError, ValueError, TypeError) as e:
        raise HTTPException(status_code=500, detail=f"OCR 识别失败: {e}")

    proj.update_block(
        block_id,
        text=text,
        status=STATUS_EXTRACTED if text else STATUS_FAILED,
        ocr_fallback=block.ocr_fallback,
    )
    save_project(proj, leaf_path, root_path=getattr(request.app.state, "root", None) if request else None)

    return _to_response(proj.block_by_id(block_id))


@router.post("/{leaf:path}/blocks/{block_id}/retranslate")
def retranslate_block(
    block_id: str,
    leaf_path: Path = Depends(validate_leaf),
    request: Request = None,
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
            # V1.19.0：单块重翻译恒定关闭思考模式，使用 2 分钟超时
            translations = translator.translate_batch(chunk, think_mode=False)
        except TranslationError as e:
            raise HTTPException(status_code=500, detail=f"翻译失败: {e}") from e

    if block.id not in translations:
        raise HTTPException(status_code=500, detail="翻译后端未返回该块译文")

    proj.update_block(
        block_id,
        translation=translations[block.id],
        status=STATUS_TRANSLATED,
    )
    save_project(proj, leaf_path, root_path=getattr(request.app.state, "root", None) if request else None)

    return _to_response(proj.block_by_id(block_id))


@router.post("/{leaf:path}/blocks/{block_id}/reembed")
def reembed_block(
    block_id: str,
    payload: ReembedRequest = Body(default_factory=ReembedRequest),
    leaf_path: Path = Depends(validate_leaf),
    request: Request = None,
) -> BlockResponse | dict:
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
        block.mask_dirty = True  # V2.0.4.4：embed_bbox 变更需重生成 mask
    # 上述块级字段更新后立即落盘，避免后续 embed_block 内部异常导致配置丢失
    save_project(proj, leaf_path, root_path=getattr(request.app.state, "root", None) if request else None)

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
            # V1.18.2：透传 LaMa 大图分块修复阈值
            large_image_threshold=app_cfg.lama_large_image_threshold,
            bbox_side_threshold=app_cfg.lama_bbox_side_threshold,
            bbox_merge_threshold=app_cfg.lama_bbox_merge_threshold,
            bbox_sum_threshold=app_cfg.lama_bbox_sum_threshold,
            topaz_exe_path=app_cfg.topaz_exe_path,
            # V1.18.6：透传 grid_fill 后端配置（fill_expand_ratio 仅 fill_many 生效，块级重嵌字不透传）
            grid_fill_period=app_cfg.grid_fill_period,
            grid_fill_interval_ratio=app_cfg.grid_fill_interval_ratio,
            # V2.3.5：透传 SD inpainting 后端配置
            sd_num_steps=app_cfg.sd_num_steps,
            sd_guidance_scale=app_cfg.sd_guidance_scale,
            sd_prompt=app_cfg.sd_prompt,
            # V2.3.6：透传文字类型双后端路由 + SD denoise
            dialogue_inpainter=app_cfg.dialogue_inpainter,
            sfx_inpainter=app_cfg.sfx_inpainter,
            text_type_override=app_cfg.text_type_override,
            sd_denoise=app_cfg.sd_denoise,
            # V2.3.8.6：SD 蒙版膨胀系数
            sd_mask_dilate_mode=app_cfg.sd_mask_dilate_mode,
            sd_mask_dilate_ratio=app_cfg.sd_mask_dilate_ratio,
            sd_mask_dilate_px=app_cfg.sd_mask_dilate_px,
            # V2.3.9：SD 色块检测与重修复
            sd_color_block_detect=app_cfg.sd_color_block_detect,
            sd_color_block_guidances=app_cfg.sd_color_block_guidances,
            sd_color_block_denoises=app_cfg.sd_color_block_denoises,
            sd_color_block_grad_threshold=app_cfg.sd_color_block_grad_threshold,
            sd_color_block_area_ratio=app_cfg.sd_color_block_area_ratio,
            sd_color_block_min_side=app_cfg.sd_color_block_min_side,
            # V2.3.8.3：透传"Mask 膨胀像素"，膨胀统一由设置页控制
            mask_dilate_px=app_cfg.ocr_mask_dilate,
            )
        block.status = STATUS_REVIEWED  # 标记为已嵌字
        save_project(proj, leaf_path, root_path=getattr(request.app.state, "root", None) if request else None)
        return {"output_path": str(out_path), "block_id": block_id}
    except (MangaTranslatorError, OSError, ValueError, RuntimeError) as e:
        raise HTTPException(status_code=500, detail=f"嵌字失败: {e}")


@router.post("/{leaf:path}/blocks", response_model=BlockResponse, status_code=201)
def create_block(
    leaf: str,
    req: CreateBlockRequest,
    leaf_path: Path = Depends(validate_leaf),
    request: Request = None,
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
        mask_dirty=True,  # V2.0.4.4：新块无 mask，需重生成
    )
    try:
        block = proj.add_block_with_reorder(block, req.image_path)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))

    save_project(proj, leaf_path, root_path=getattr(request.app.state, "root", None) if request else None)
    return _to_response(block)


# ---- V2.1.10：字体颜色过滤 ----

def _find_block(proj, block_id: str) -> TextBlock | None:
    """遍历项目图片查找指定 block_id 的块。"""
    for img_info in proj.images:
        for block in img_info.blocks:
            if block.id == block_id:
                return block
    return None


@router.get("/{leaf:path}/blocks/{block_id}/color")
def get_block_color(
    leaf: str,
    block_id: str,
    leaf_path: Path = Depends(validate_leaf),
) -> dict:
    """V2.1.10：提取单个块的字体颜色。

    复用 TextRenderer._extract_text_color 加权众数算法：
    - 有 mask 时：仅提取 mask 范围内像素，白色排除，黑色权重降低，量化取加权众数色块
    - 无 mask 时：回退黑色 (0,0,0)

    返回 {"block_id": str, "color": [R,G,B], "color_hex": "#RRGGBB"}
    """
    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(status_code=404, detail="项目不存在")

    block = _find_block(proj, block_id)
    if block is None:
        raise HTTPException(status_code=404, detail="块不存在")

    # 加载原图
    img_path = leaf_path / block.image_path
    if not img_path.exists():
        raise HTTPException(status_code=404, detail=f"图片不存在: {block.image_path}")

    image = Image.open(img_path).convert("RGB")

    # 加载 mask（如果有）
    mask = None
    if block.mask_path:
        mask = load_mask(leaf_path, block.mask_path)

    color = TextRenderer._extract_text_color(image, block.bbox, mask=mask)
    color_list = [int(color[0]), int(color[1]), int(color[2])]
    color_hex = "#{:02X}{:02X}{:02X}".format(*color_list)

    return {
        "block_id": block_id,
        "color": color_list,
        "color_hex": color_hex,
    }


@router.post("/{leaf:path}/blocks:match-color")
def match_blocks_by_color(
    leaf: str,
    payload: dict,
    leaf_path: Path = Depends(validate_leaf),
) -> dict:
    """V2.1.10：按颜色匹配所有同色块。

    以指定块的颜色为基准，遍历项目所有块提取颜色，
    RGB 欧氏距离 ≤ tolerance 视为匹配。

    性能优化：按图片分组加载，避免重复读取同一张图。

    返回 {"matching_block_ids": [...], "color": [R,G,B], "color_hex": str, "count": int}
    """
    from ..schemas import MatchColorRequest

    req = MatchColorRequest(**payload)

    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(status_code=404, detail="项目不存在")

    block = _find_block(proj, req.block_id)
    if block is None:
        raise HTTPException(status_code=404, detail="块不存在")

    # 提取基准块颜色
    img_path = leaf_path / block.image_path
    if not img_path.exists():
        raise HTTPException(status_code=404, detail=f"图片不存在: {block.image_path}")

    base_image = Image.open(img_path).convert("RGB")
    base_mask = load_mask(leaf_path, block.mask_path) if block.mask_path else None
    base_color = TextRenderer._extract_text_color(base_image, block.bbox, mask=base_mask)
    base_color_arr = np.array(base_color, dtype=np.float32)

    # 按图片分组遍历所有块
    matching_ids: list[str] = []
    image_cache: dict[str, Image.Image] = {}

    for img_info in proj.images:
        img_rel = img_info.path
        if img_rel not in image_cache:
            full_path = leaf_path / img_rel
            if not full_path.exists():
                continue
            image_cache[img_rel] = Image.open(full_path).convert("RGB")

        image = image_cache[img_rel]

        for b in img_info.blocks:
            mask = load_mask(leaf_path, b.mask_path) if b.mask_path else None
            color = TextRenderer._extract_text_color(image, b.bbox, mask=mask)
            color_arr = np.array(color, dtype=np.float32)

            # RGB 欧氏距离
            distance = np.sqrt(np.sum((color_arr - base_color_arr) ** 2))
            if distance <= req.tolerance:
                matching_ids.append(b.id)

    color_list = [int(base_color[0]), int(base_color[1]), int(base_color[2])]
    color_hex = "#{:02X}{:02X}{:02X}".format(*color_list)

    return {
        "matching_block_ids": matching_ids,
        "color": color_list,
        "color_hex": color_hex,
        "count": len(matching_ids),
    }


@router.post("/{leaf:path}/blocks:batch-delete")
def batch_delete_blocks(
    leaf: str,
    payload: dict,
    leaf_path: Path = Depends(validate_leaf),
    request: Request = None,
    _check: None = Depends(ensure_not_running),
) -> dict:
    """V2.1.10：批量删除文字块。

    循环调用 proj.remove_block()，一次性 save_project 落盘。
    不存在的 block_id 静默跳过。

    返回 {"deleted": int}
    """
    from ..schemas import BatchBlockDeleteRequest

    req = BatchBlockDeleteRequest(**payload)

    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(status_code=404, detail="项目不存在")

    deleted = 0
    for block_id in req.block_ids:
        if proj.remove_block(block_id):
            deleted += 1

    save_project(proj, leaf_path, root_path=getattr(request.app.state, "root", None) if request else None)

    return {"deleted": deleted}


@router.delete("/{leaf:path}/blocks/{block_id}", status_code=204)
def delete_block(
    leaf: str,
    block_id: str,
    leaf_path: Path = Depends(validate_leaf),
    request: Request = None,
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

    save_project(proj, leaf_path, root_path=getattr(request.app.state, "root", None) if request else None)
