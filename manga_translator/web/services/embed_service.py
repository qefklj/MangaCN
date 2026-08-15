"""单块嵌字服务。

从 ``web/routes/blocks.py`` 迁出（L2），封装 reembed_block 的业务逻辑。

Usage:
    from ..services.embed_service import reembed_single_block
    result = reembed_single_block(project, block_id, leaf_path, ...)
"""
from __future__ import annotations

import logging
from pathlib import Path

from ...config import load_config
from ...exceptions import MangaTranslatorError
from ...models.options import EmbedOptions
from ...models.text_block import STATUS_REVIEWED
from ...pipeline.embed import embed_block
from ...pipeline.runner import load_reference_project
from ...storage.project_store import save_project
from .render_params import resolve_font, resolve_stroke_params

logger = logging.getLogger(__name__)


def reembed_single_block(
    project,
    block_id: str,
    leaf_path: Path,
    *,
    font_path_override: str | None = None,
    embed_bbox_override: tuple[int, int, int, int] | None = None,
    request=None,
) -> dict:
    """对指定块重新嵌字。

    使用当前配置的字体和修复器设置。
    支持块级覆盖：font_path / embed_bbox 非 None 时先持久化到 block，
    再透传给 embed_block() 重新嵌字。

    Args:
        project: Project 实例
        block_id: 目标块 ID
        leaf_path: 项目根目录
        font_path_override: 块级字体覆盖
        embed_bbox_override: 块级嵌字区域覆盖
        request: FastAPI Request（用于 save_project 的 root_path）

    Returns:
        {"output_path": str, "block_id": str}

    Raises:
        MangaTranslatorError: 嵌字过程中出错
    """
    block = project.block_by_id(block_id)

    # 块级覆盖参数持久化
    if font_path_override is not None:
        block.font_path = font_path_override
    if embed_bbox_override is not None:
        block.embed_bbox = embed_bbox_override
        block.mask_dirty = True
    save_project(project, leaf_path, root_path=getattr(request.app.state, "root", None) if request else None)

    font_path = resolve_font(None)
    stroke_width, stroke_color = resolve_stroke_params(None)
    reference_project = load_reference_project(project)
    app_cfg = load_config()

    out_path = embed_block(
        project,
        block_id,
        font_path=str(font_path),
        block_font_path=block.font_path,
        block_embed_bbox=block.embed_bbox,
        reference_project=reference_project,
        stroke_width=stroke_width,
        stroke_color=stroke_color,
        large_image_threshold=app_cfg.lama_large_image_threshold,
        bbox_side_threshold=app_cfg.lama_bbox_side_threshold,
        bbox_merge_threshold=app_cfg.lama_bbox_merge_threshold,
        bbox_sum_threshold=app_cfg.lama_bbox_sum_threshold,
        topaz_exe_path=app_cfg.topaz_exe_path,
        grid_fill_period=app_cfg.grid_fill_period,
        grid_fill_interval_ratio=app_cfg.grid_fill_interval_ratio,
        sd_num_steps=app_cfg.sd_num_steps,
        sd_guidance_scale=app_cfg.sd_guidance_scale,
        sd_prompt=app_cfg.sd_prompt,
        sd_negative_prompt=app_cfg.sd_negative_prompt,
        dialogue_inpainter=app_cfg.dialogue_inpainter,
        sfx_inpainter=app_cfg.sfx_inpainter,
        text_type_override=app_cfg.text_type_override,
        sd_denoise=app_cfg.sd_denoise,
        sd_mask_dilate_mode=app_cfg.sd_mask_dilate_mode,
        sd_mask_dilate_ratio=app_cfg.sd_mask_dilate_ratio,
        sd_mask_dilate_px=app_cfg.sd_mask_dilate_px,
        sd_color_block_detect=app_cfg.sd_color_block_detect,
        sd_color_block_guidances=app_cfg.sd_color_block_guidances,
        sd_color_block_denoises=app_cfg.sd_color_block_denoises,
        sd_color_block_grad_threshold=app_cfg.sd_color_block_grad_threshold,
        sd_color_block_area_ratio=app_cfg.sd_color_block_area_ratio,
        sd_color_block_min_side=app_cfg.sd_color_block_min_side,
        mask_dilate_px=app_cfg.ocr_mask_dilate,
    )

    block.status = STATUS_REVIEWED
    save_project(project, leaf_path, root_path=getattr(request.app.state, "root", None) if request else None)

    return {"output_path": str(out_path), "block_id": block_id}