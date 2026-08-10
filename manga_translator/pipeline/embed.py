"""阶段3：Embed（嵌字）。

收集所有 translated 块 → 按图片分组 → 每张图：
    1. 加载原图
    2. 按面积降序处理各块（避免重叠覆盖）
    3. 修复区域（inpainter.fill）
    4. 渲染译文（text_renderer.render）
    5. 保存到导出目录（原项目同层级新建文件夹），文件名保持原名

V1.16 新增无字版项目嵌字模式：
    - reference_project 非 None 时，从无字版项目读取同名图片作为嵌字底图，
      跳过 inpaint（无字版已无原文字）。
V1.17 调整 reference_mode 颜色提取：
    - 不再强制黑色，改为从原项目原图 img_path 加载并调用 _extract_text_color，
      实现「原文粉色→译文粉字白边」的统一（无字版底图无原文字，故需从原图提取）。
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

import numpy as np
from PIL import Image

from ..config import OUTPUT_FORMAT_KEEP, _default_models_dir
from ..core.detector import Detector
from ..core.image_optimizer import ImageOptimizer
from ..infrastructure.inpainter import InpainterBackend
from ..infrastructure.inpainter.factory import get_inpainter
from ..core.mask_resolver import MaskResolver
from ..core.text_renderer import TextRenderer
from ..exceptions import EmbeddingError, PipelineCancelled
from ..models.project import Project
from ..models.text_block import (
    STATUS_EMBEDDED,
    STATUS_FAILED,
    STATUS_REVIEWED,
    STATUS_TRANSLATED,
    STAGE_EMBEDDED,
    STAGE_FAILED,
    TextBlock,
)
from ..storage.mask_store import load_mask, save_mask, save_mask_to_db
from ..storage.project_store import export_dir, save_project
from .utils import ProgressTracker

logger = logging.getLogger(__name__)

# 输出 JPEG 质量（无损导出：固定最高质量）
DEFAULT_JPEG_QUALITY = 100

# V1.16：无字版模式下文字默认颜色与描边颜色，构成黑白双层效果
# 黑字白边在任何背景色上都清晰可见，避免依赖背景修复
REFERENCE_MODE_TEXT_COLOR = (0, 0, 0)
REFERENCE_MODE_STROKE_COLOR = (255, 255, 255)


def embed(
    project: Project,
    font_path: str | Path,
    inpainter_name: str = "solid_fill",
    inpainter: InpainterBackend | None = None,
    renderer: TextRenderer | None = None,
    jpeg_quality: int = DEFAULT_JPEG_QUALITY,
    progress: ProgressTracker | None = None,
    force: bool = False,
    # Phase 2 新增参数
    inpainter_models_dir: Path | None = None,
    inpainter_device: str = "auto",
    optimizer: ImageOptimizer | None = None,
    output_format: str = OUTPUT_FORMAT_KEEP,
    # Phase 3 新增：仅嵌字已校对通过的块
    only_reviewed: bool = False,
    # Phase 3 新增：取消事件
    cancel_event: threading.Event | None = None,
    # V1.16 新增：无字版项目嵌字
    reference_project: Project | None = None,
    skip_inpaint: bool = False,
    stroke_width: int = 0,
    stroke_color: tuple[int, int, int] = (255, 255, 255),
    # V1.16.1 新增：导出目录配置（AppConfig 或 None）；None 时回退原图目录
    export_cfg=None,
    # V1.17.7 新增：重名自动重命名，重新嵌字时保护已有导出文件
    rename_on_conflict: bool = False,
    # V1.18.1：SolidFill/DominantFill 共享的避角采样参数
    corner_trim_ratio: float = 0.2,
    ring_ratio: float = 0.05,
    # V1.17.10 新增：是否保存无字版中间产物到 out_dir/clean/
    keep_clean_image: bool = False,
    # V1.18.2：LaMa 大图分块修复阈值，透传给 inpainter 构造
    large_image_threshold: int = 1048576,
    bbox_side_threshold: int = 683,
    bbox_merge_threshold: int = 720,
    bbox_sum_threshold: int = 1400,
    topaz_exe_path: str = "",
    # V1.18.6：填充扩边比例（仅影响贴回，0=不扩边），消除 bbox 边缘残留文字点
    fill_expand_ratio: float = 0.05,
    # V1.18.6：grid_fill 后端配置（V1.19.3：哨兵值 1=自动检测，>1 手动指定）
    grid_fill_period: int = 1,
    grid_fill_interval_ratio: float = 1.0,
    # V2.3.5：SD inpainting 后端配置（仅 sd_inpainting 后端生效）
    sd_num_steps: int = 6,
    sd_guidance_scale: float = 1.5,
    sd_prompt: str = "anime background, clean, no text, seamless texture",
    # V2.3.6：文字类型双后端路由
    # dialogue_inpainter: 气泡内文本（dialogue）专用修复后端
    # sfx_inpainter: 游离文本（sfx）专用修复后端，空 = 沿用 inpainter_name
    # text_type_override: auto（按判定结果）/ dialogue / sfx（强制覆盖）
    dialogue_inpainter: str = "dominant_fill",
    sfx_inpainter: str = "",
    text_type_override: str = "auto",
    # V2.3.6：SD denoise 透传（仅 sd_inpainting 后端生效）
    sd_denoise: float = 0.6,
    # V2.3.8.6：SD 蒙版膨胀系数（仅 sd_inpainting 后端生效，推理/贴回统一）
    sd_mask_dilate_mode: str = "ratio",
    sd_mask_dilate_ratio: float = 0.015,
    sd_mask_dilate_px: int = 27,
    # V2.3.9：SD 修复色块检测与重修复（透传给 inpainter 构造）
    sd_color_block_detect: bool = True,
    sd_color_block_guidances: list[float] | None = None,
    sd_color_block_denoises: list[float] | None = None,
    sd_color_block_grad_threshold: float = 10.0,
    sd_color_block_area_ratio: float = 0.7,
    sd_color_block_min_side: int = 32,
    # V2.0.4.4：嵌字前重生成 mask_dirty/缺失的 mask（None 时跳过，保持向后兼容）
    detector: Detector | None = None,
    # V2.1.0.4：mask 形态学膨胀像素数，透传给 inpainter.fill_many
    # mask 有效时按膨胀后 mask 形状填充（非矩形），与 fill_expand_ratio 叠加
    mask_dilate_px: int = 0,
    ) -> Project:
    """对项目执行嵌字阶段。

    Args:
        project: 已翻译的项目
        font_path: 字体文件路径
        inpainter_name: 修复后端名称
        inpainter: 已构造的修复器（None 则按 inpainter_name 新建）
        renderer: 已构造的渲染器（None 则内部新建）
        jpeg_quality: 输出 JPEG 质量
        progress: 进度追踪器
        force: True 则重新嵌字所有块（包括已 embedded）
        inpainter_models_dir: 模型缓存目录（None 用默认 .models/）
        inpainter_device: 修复后端推理设备（auto/cuda/cpu）
        optimizer: 图像输出优化器（None 跳过优化）
        output_format: 输出图片格式（keep/png/jpeg/webp）
        only_reviewed: True 时仅嵌字 STATUS_REVIEWED 块；含 STATUS_TRANSLATED 块的图片仅复制原图到 out_dir
        cancel_event: 外部取消事件，设置后流水线将抛出 PipelineCancelled
        reference_project: V1.16 无字版项目；非 None 时从该项目读取同名图片作为嵌字底图，
            跳过 inpaint。V1.17 起文字颜色改为从原项目原图提取（不再强制黑色）
        skip_inpaint: V1.16 True 时跳过 inpainter.fill 调用（无字版模式或测试场景使用）
        stroke_width: V1.16 文字描边宽度（像素），0 表示不描边
        stroke_color: V1.16 文字描边颜色（RGB），默认白色
        export_cfg: V1.16.1 导出目录配置（AppConfig 或 None）。非 None 时按
            export_dir() 规则计算导出目录（原项目同层级新建文件夹）；
            None 时回退到原图目录（向后兼容）
        sd_color_block_detect: V2.3.9 是否启用修复后色块检测与重修复
            （仅 sd_inpainting 后端生效，其余后端在工厂吞掉）
        sd_color_block_guidances: V2.3.9 色块重修复尝试的 CFG 引导强度序列
            （None 用后端默认 [1.1, 1.5, 1.9]）
        sd_color_block_denoises: V2.3.9 色块重修复尝试的 denoise 强度序列
            （None 用后端默认 [0.6, 0.8, 1.0]）
        sd_color_block_grad_threshold: V2.3.9 色块检测梯度阈值
        sd_color_block_area_ratio: V2.3.9 色块面积占 bbox 比例阈值
        sd_color_block_min_side: V2.3.9 色块最小边长（px）

    Returns:
        更新后的 Project
    """
    # 将取消事件绑定到 progress，使循环检查点能感知取消信号
    if progress is not None and cancel_event is not None:
        progress.set_cancel_event(cancel_event)
    # 收集待处理图片：按图片分组
    images_with_blocks = []
    for img_record in project.images:
        if only_reviewed:
            # 校对模式：含 reviewed 或 translated 块的图片都进入处理流程
            # reviewed 块将被嵌字；translated 块仅保留原图（_embed_image 内处理）
            relevant = [
                b for b in img_record.blocks
                if b.status in (STATUS_REVIEWED, STATUS_TRANSLATED)
            ]
            if relevant:
                images_with_blocks.append((img_record, relevant))
        else:
            # 向后兼容：嵌字所有 STATUS_TRANSLATED 和 STATUS_REVIEWED 块
            blocks_to_embed = [
                b for b in img_record.blocks
                if (b.status in (STATUS_TRANSLATED, STATUS_REVIEWED)) or (force and b.status in (STATUS_EMBEDDED, STATUS_FAILED))
            ]
            if blocks_to_embed:
                images_with_blocks.append((img_record, blocks_to_embed))

    if not images_with_blocks:
        logger.info("无待嵌字块，跳过嵌字阶段")
        project.stage = STAGE_EMBEDDED
        save_project(project)
        return project

    if progress:
        total_images = len(images_with_blocks)
        progress.update(0, total_images, "开始嵌字", stage="embed")

    # V1.16：无字版模式下自动跳过 inpaint，避免对无字图做无意义的修复
    effective_skip_inpaint = skip_inpaint or reference_project is not None

    # 构造依赖
    # V2.1.4：使用模块级单例，多项目共享同一 inpainter 实例
    # 避免并发嵌字时 VRAM 线性增长（每项目独立加载 LaMa 模型）
    # 单例生命周期由进程管理，不随单个项目结束而 close()
    if inpainter is None and not effective_skip_inpaint:
        models_dir = inpainter_models_dir or _default_models_dir()
        inpainter = get_inpainter(
            inpainter_name,
            models_dir=models_dir,
            device=inpainter_device,
            corner_trim_ratio=corner_trim_ratio,
            ring_ratio=ring_ratio,
            large_image_threshold=large_image_threshold,
            bbox_side_threshold=bbox_side_threshold,
            bbox_merge_threshold=bbox_merge_threshold,
            bbox_sum_threshold=bbox_sum_threshold,
            topaz_exe_path=topaz_exe_path,
            # V1.18.6：grid_fill 后端参数（其他后端在工厂吞掉）
            manual_period=grid_fill_period,
            interval_ratio=grid_fill_interval_ratio,
            # V2.3.5：SD inpainting 后端参数（其他后端在工厂吞掉）
            num_inference_steps=sd_num_steps,
            guidance_scale=sd_guidance_scale,
            prompt=sd_prompt,
            # V2.3.6：SD denoise（其他后端在工厂吞掉）
            denoise=sd_denoise,
            # V2.3.8.6：SD 蒙版膨胀系数（其他后端在工厂吞掉）
            mask_dilate_mode=sd_mask_dilate_mode,
            mask_dilate_ratio=sd_mask_dilate_ratio,
            mask_dilate_px=sd_mask_dilate_px,
            # V2.3.9：SD 色块检测与重修复参数（其他后端在工厂吞掉）
            color_block_detect=sd_color_block_detect,
            color_block_guidances=sd_color_block_guidances,
            color_block_denoises=sd_color_block_denoises,
            color_block_grad_threshold=sd_color_block_grad_threshold,
            color_block_area_ratio=sd_color_block_area_ratio,
            color_block_min_side=sd_color_block_min_side,
        )
    # V2.3.6：按文字类型解析两个后端实例。
    # 目标后端与主后端同名时复用主实例（避免重复构造/加载模型）；
    # 否则走 get_inpainter 按 name 缓存创建。仅 inpainter 已构造时生效。
    if effective_skip_inpaint or inpainter is None:
        dialogue_inpainter_inst: InpainterBackend | None = None
        sfx_inpainter_inst: InpainterBackend | None = None
    else:
        effective_dialogue = dialogue_inpainter or inpainter_name
        effective_sfx = sfx_inpainter or inpainter_name
        dialogue_inpainter_inst = (
            inpainter
            if inpainter_name == effective_dialogue
            else get_inpainter(
                effective_dialogue,
                models_dir=models_dir,
                device=inpainter_device,
                corner_trim_ratio=corner_trim_ratio,
                ring_ratio=ring_ratio,
                large_image_threshold=large_image_threshold,
                bbox_side_threshold=bbox_side_threshold,
                bbox_merge_threshold=bbox_merge_threshold,
                bbox_sum_threshold=bbox_sum_threshold,
                topaz_exe_path=topaz_exe_path,
                manual_period=grid_fill_period,
                interval_ratio=grid_fill_interval_ratio,
                num_inference_steps=sd_num_steps,
                guidance_scale=sd_guidance_scale,
                prompt=sd_prompt,
                denoise=sd_denoise,
                mask_dilate_mode=sd_mask_dilate_mode,
                mask_dilate_ratio=sd_mask_dilate_ratio,
                mask_dilate_px=sd_mask_dilate_px,
                color_block_detect=sd_color_block_detect,
                color_block_guidances=sd_color_block_guidances,
                color_block_denoises=sd_color_block_denoises,
                color_block_grad_threshold=sd_color_block_grad_threshold,
                color_block_area_ratio=sd_color_block_area_ratio,
                color_block_min_side=sd_color_block_min_side,
            )
        )
        sfx_inpainter_inst = (
            inpainter
            if inpainter_name == effective_sfx
            else get_inpainter(
                effective_sfx,
                models_dir=models_dir,
                device=inpainter_device,
                corner_trim_ratio=corner_trim_ratio,
                ring_ratio=ring_ratio,
                large_image_threshold=large_image_threshold,
                bbox_side_threshold=bbox_side_threshold,
                bbox_merge_threshold=bbox_merge_threshold,
                bbox_sum_threshold=bbox_sum_threshold,
                topaz_exe_path=topaz_exe_path,
                manual_period=grid_fill_period,
                interval_ratio=grid_fill_interval_ratio,
                num_inference_steps=sd_num_steps,
                guidance_scale=sd_guidance_scale,
                prompt=sd_prompt,
                denoise=sd_denoise,
                mask_dilate_mode=sd_mask_dilate_mode,
                mask_dilate_ratio=sd_mask_dilate_ratio,
                mask_dilate_px=sd_mask_dilate_px,
                color_block_detect=sd_color_block_detect,
                color_block_guidances=sd_color_block_guidances,
                color_block_denoises=sd_color_block_denoises,
                color_block_grad_threshold=sd_color_block_grad_threshold,
                color_block_area_ratio=sd_color_block_area_ratio,
                color_block_min_side=sd_color_block_min_side,
            )
        )
    # V1.16：renderer 必须使用带描边参数的构造；若外部传入则尊重外部实例
    # （外部实例已配置好 stroke_width/stroke_color），否则内部新建带描边参数
    if renderer is None:
        renderer = TextRenderer(
            font_path,
            stroke_width=stroke_width,
            stroke_color=stroke_color,
        )

    # V1.16.1：export_cfg 非 None 时按命名规则计算导出目录（原项目同层级新建文件夹），
    # 否则回退到原图目录（向后兼容旧调用方 / 测试场景）
    if export_cfg is not None:
        out_dir = export_dir(Path(project.root_path), export_cfg)
    else:
        out_dir = Path(project.root_path)
    out_dir.mkdir(parents=True, exist_ok=True)

    # V1.16：构建无字版图片名映射，用于按文件名 stem 对应原图与无字版图
    ref_image_map: dict[str, Path] = {}
    if reference_project is not None:
        ref_image_map = map_images_by_name(
            [img.path for img in project.images],
            Path(reference_project.root_path),
        )

    # V1.17.6：累计失败块数，全部失败时标记项目 stage=failed，
    # 避免前端误显示绿色"已嵌字"而实际无任何块成功嵌字
    total_blocks = 0
    failed_blocks = 0
    # V2.3.9：SD 修复色块检测结果汇总（每张图收集后 append，去掉 blk_ 前缀）
    all_color_block_ids: list[str] = []
    try:
        for idx, (img_record, blocks) in enumerate(images_with_blocks):
            if progress and progress.is_cancelled:
                raise PipelineCancelled("用户中止")
            img_path = Path(project.root_path) / img_record.path
            # V1.16：无字版模式下源图路径切换为无字版项目对应图
            source_img_path: Path | None = None
            if reference_project is not None:
                source_img_path = ref_image_map.get(Path(img_record.path).stem)
                if source_img_path is None:
                    logger.warning(
                        "无字版项目 %s 未找到与 %s 同名图片，回退原图",
                        reference_project.root_path, img_record.path,
                    )
            logger.info("嵌字 [%d/%d] %s", idx + 1, len(images_with_blocks), img_record.path)
            # 统计本图待嵌字块数（与 _embed_image 内 blocks_to_render 过滤逻辑一致）
            if only_reviewed:
                blocks_to_count = [b for b in blocks if b.status == STATUS_REVIEWED]
            else:
                blocks_to_count = blocks
            total_blocks += len(blocks_to_count)
            try:
                _embed_image(
                    img_path, blocks, inpainter, renderer, out_dir,
                    jpeg_quality, optimizer, output_format, only_reviewed,
                    source_img_path=source_img_path,
                    skip_inpaint=effective_skip_inpaint,
                    reference_mode=reference_project is not None,
                    rename_on_conflict=rename_on_conflict,
                    keep_clean_image=keep_clean_image,
                    fill_expand_ratio=fill_expand_ratio,
                    detector=detector,
                    leaf_folder=Path(project.root_path),
                    mask_dilate_px=mask_dilate_px,
                    # V2.3.6：双后端路由
                    dialogue_inpainter=dialogue_inpainter_inst,
                    sfx_inpainter=sfx_inpainter_inst,
                    text_type_override=text_type_override,
                    # V2.3.9：SD 色块报告收集
                    all_color_block_ids=all_color_block_ids,
                )
                # 标记块状态：仅嵌字被 _embed_image 实际处理的块
                _mark_blocks_embedded(blocks, only_reviewed)
            except (EmbeddingError, OSError) as e:
                logger.error("图片 %s 嵌字失败: %s", img_record.path, e)
                _mark_blocks_failed(blocks, only_reviewed, str(e))
                failed_blocks += len(blocks_to_count)
                # V2.0.7：标记整图嵌字失败，供 stage_stats 统计失败图片编号
                img_record.failed = True

            if progress:
                progress.increment(f"已嵌字 {idx + 1}/{len(images_with_blocks)} 张")

        # V1.17.6：全部块嵌字失败时标记项目失败，确保前端状态与实际一致。
        # 部分失败时保持 embedded（已成功的块已输出到 out_dir，失败块为 STATUS_FAILED
        # 可在校对界面看到红色徽章并通过「重新嵌字此图」重试）。
        if total_blocks > 0 and failed_blocks == total_blocks:
            project.stage = STAGE_FAILED
            logger.error("全部 %d 个块嵌字失败，项目标记为 failed", total_blocks)
        else:
            project.stage = STAGE_EMBEDDED
            if failed_blocks > 0:
                logger.warning("部分块嵌字失败: %d/%d", failed_blocks, total_blocks)
                # V1.19.1：记录失败摘要到 project.errors，
                # 供 SSE 快照传给前端，触发 warning toast 而非 success toast。
                # 格式参考 runner.py 的 [stage] 前缀模式
                project.errors.append(
                    f"[embed] 部分块嵌字失败: {failed_blocks}/{total_blocks}"
                )
        # V2.0.7：计算嵌字阶段统计并写入 stage_stats
        from ..models.project import compute_embed_stats
        # V2.3.9：汇总 SD 色块检测结果写入 stage_stats
        embed_stats = compute_embed_stats(project)
        embed_stats["color_block_ids"] = all_color_block_ids
        project.stage_stats["embed"] = embed_stats
        save_project(project)
        if progress:
            progress.update(len(images_with_blocks), len(images_with_blocks), "嵌字完成", stage="embed")
        return project
    finally:
        # V2.1.4：inpainter 改为模块级单例，生命周期由进程管理
        # 不再在单个项目结束时 close()，避免影响其他并发项目
        pass


def _mark_blocks_embedded(blocks: list, only_reviewed: bool) -> None:
    """嵌字成功后标记块状态。

    only_reviewed=True 时仅标记 STATUS_REVIEWED 块；其他块保留原状态（保留原图未动）。
    """
    for b in blocks:
        if only_reviewed and b.status != STATUS_REVIEWED:
            continue
        b.status = STATUS_EMBEDDED
        b.error = None


def _mark_blocks_failed(blocks: list, only_reviewed: bool, error: str) -> None:
    """嵌字失败时标记块状态。

    only_reviewed=True 时仅标记 STATUS_REVIEWED 块；其他块保留原状态（保留原图未动）。
    """
    for b in blocks:
        if only_reviewed and b.status != STATUS_REVIEWED:
            continue
        b.status = STATUS_FAILED
        b.error = error


def _embed_image(
    img_path: Path,
    blocks: list,
    inpainter: InpainterBackend,
    renderer: TextRenderer,
    out_dir: Path,
    jpeg_quality: int,
    optimizer: ImageOptimizer | None,
    output_format: str,
    only_reviewed: bool = False,
    # V1.16 新增：无字版模式相关参数
    source_img_path: Path | None = None,
    skip_inpaint: bool = False,
    reference_mode: bool = False,
    # V1.17.7 新增：重名自动重命名
    rename_on_conflict: bool = False,
    # V1.17.10 新增：是否保存无字版中间产物到 out_dir/clean/
    keep_clean_image: bool = False,
    # V1.18.6 新增：填充扩边比例（仅影响贴回），透传给 inpainter.fill_many
    fill_expand_ratio: float = 0.05,
    # V2.0.4.4 新增：嵌字前重生成 mask_dirty/缺失的 mask
    detector: Detector | None = None,
    leaf_folder: Path | None = None,
    # V2.1.0.4 新增：mask 形态学膨胀像素数，透传给 inpainter.fill_many
    mask_dilate_px: int = 0,
    # V2.3.6 新增：双后端路由（dialogue / sfx 实例 + 强制覆盖）
    dialogue_inpainter: InpainterBackend | None = None,
    sfx_inpainter: InpainterBackend | None = None,
    text_type_override: str = "auto",
    # V2.3.9 新增：SD 色块检测报告收集（None 时忽略收集，保持向后兼容）
    all_color_block_ids: list[str] | None = None,
    ) -> None:
    """嵌字单张图片。

    only_reviewed=True 时仅嵌字 STATUS_REVIEWED 块，其他块（含 STATUS_TRANSLATED）
    保留原图不擦除不渲染；若该图无任何 reviewed 块，则直接复制原图到 out_dir。

    V1.16 新增参数：
    - source_img_path: 嵌字底图路径（默认 None 用 img_path 原图）。
      无字版模式下指向无字版项目的同名图片。
    - skip_inpaint: True 时跳过 inpainter.fill 调用，不擦除原文字。
    - reference_mode: True 时从原项目原图 img_path 加载并调用 _extract_text_color
      提取文字颜色（V1.17 起不再强制黑色；无字版底图无原文字，故需从原图提取）。

    V1.17.10 重构为两阶段流程（整图修复 + 批量嵌字）：
    1. 预提取阶段：在修复前从原图提取所有块的文字颜色（避免修复后颜色丢失）
    2. 整图修复阶段：合并所有 bbox 为单个 mask，单次 fill_many 调用
    3. 批量渲染阶段：在修复后的底图上逐块渲染译文
    效率提升：多块图从 N 次推理降到 1 次；同时消除逐块修复的接缝问题。
    """
    # V1.16：source_img_path 决定底图；img_path 仍用于确定输出文件名与 ICC 元数据
    base_img_path = source_img_path if source_img_path is not None else img_path
    with Image.open(base_img_path) as img:
        img.load()
        # 保留 ICC 配置文件，确保输出图色彩与原图一致
        icc_profile = img.info.get("icc_profile")
        source_ext = img_path.suffix
        # 在底图副本上操作
        working = img.convert("RGB")

        # 校对模式：仅嵌字已 reviewed 的块，其他块保留原图
        if only_reviewed:
            blocks_to_render = [b for b in blocks if b.status == STATUS_REVIEWED]
        else:
            blocks_to_render = blocks

        # 无需嵌字（如该图仅含未校对的 translated 块）：直接复制底图到 out_dir，文件名保持原名
        if not blocks_to_render:
            out_name = img_path.name
            logger.info("图片 %s 无 reviewed 块，仅复制底图", img_path.name)
            save_image(
                working, out_dir / out_name, jpeg_quality,
                optimizer=optimizer, output_format=output_format,
                source_ext=source_ext, icc_profile=icc_profile,
                rename_on_conflict=rename_on_conflict,
            )
            return

        # 按面积降序处理（避免小区域被大区域覆盖时丢失）
        sorted_blocks = sorted(blocks_to_render, key=lambda b: b.area, reverse=True)

        # ===== V2.1.8 + V2.0.4.4：嵌字前确保所有块 mask 可用（供颜色提取和修复使用）=====
        if detector is not None and leaf_folder is not None:
            resolver = MaskResolver(
                detector, leaf_folder,
                save_mask_fn=save_mask,
                save_mask_to_db_fn=save_mask_to_db,
            )
            resolver.ensure_masks(blocks_to_render, img_path.name)

        # ===== V1.17.10 阶段1：预提取文字颜色（修复前原图保留原始文字）=====
        # reference_mode 时从原项目原图 img_path 提取；否则从当前底图 working 提取
        if reference_mode:
            with Image.open(img_path) as orig_img:
                orig_img.load()
                original_rgb = orig_img.convert("RGB")
        else:
            original_rgb = None  # 不需要，直接从 working 提取

        block_tasks = []  # [(block, effective_bbox, block_renderer, text_color)]
        bboxes_to_fill = []  # 待修复的 bbox 列表
        for block in sorted_blocks:
            if not block.translation:
                logger.warning("块 %s 无译文，跳过", block.id)
                continue
            effective_bbox = block.embed_bbox or block.bbox
            # 字体优先级：TextBlock.font_path 字段 > 全局 renderer
            if block.font_path:
                block_renderer = TextRenderer(
                    block.font_path,
                    stroke_width=renderer._stroke_width,
                    stroke_color=renderer._stroke_color,
                )
            else:
                block_renderer = renderer
            # 提取文字颜色：reference_mode 从原图，否则从当前底图
            color_source = original_rgb if reference_mode else working
            # V2.1.8: 加载 mask 用于颜色提取（众色）
            block_mask = _load_block_mask(block, leaf_folder)
            text_color = renderer._extract_text_color(color_source, effective_bbox, mask=block_mask)
            block_tasks.append((block, effective_bbox, block_renderer, text_color))
            if not skip_inpaint:
                bboxes_to_fill.append(effective_bbox)

        # ===== V1.17.10 阶段2：整图修复（V2.3.6 起按文字类型分组）=====
        clean_image = working
        if bboxes_to_fill:
            # V1.19.0：传入 block.mask_path 让 inpainter 知道精确文字像素范围
            # V2.0.4.4：转为绝对路径（core 层不应知道 leaf_folder）
            # block_tasks 与 bboxes_to_fill 顺序一致（skip_inpaint=False 时长度相同）
            # leaf_folder 参数优先；None 时回退 img_path.parent（image_path 只是文件名）
            effective_leaf_folder = leaf_folder if leaf_folder is not None else img_path.parent
            abs_mask_paths = [
                str(effective_leaf_folder / b.mask_path) if b.mask_path else None
                for b, _, _, _ in block_tasks
            ]
            # V2.3.6：按生效 text_type 分组，各组调用对应后端。
            # None/未知归入 sfx；后端实例缺失时回退主 inpainter。
            dialogue_idx = [
                i for i, (b, _, _, _) in enumerate(block_tasks)
                if _effective_text_type(b, text_type_override) == "dialogue"
            ]
            sfx_idx = [
                i for i, (b, _, _, _) in enumerate(block_tasks)
                if _effective_text_type(b, text_type_override) != "dialogue"
            ]
            dialogue_inst = dialogue_inpainter or inpainter
            sfx_inst = sfx_inpainter or inpainter
            # V2.3.9：SD 色块检测报告收集。每组传入组内块编号列表 report_ids
            # （与 bboxes_to_fill 下标对应），SD 后端检出色块时按 report_id 回传。
            color_block_report: list[str] = []
            if dialogue_idx and dialogue_inst is not None:
                clean_image = _fill_many_group(
                    clean_image, dialogue_idx, block_tasks, bboxes_to_fill,
                    abs_mask_paths, fill_expand_ratio, mask_dilate_px,
                    dialogue_inst,
                    color_block_report=color_block_report,
                    report_ids=[block_tasks[i][0].id for i in dialogue_idx],
                )
            if sfx_idx and sfx_inst is not None:
                clean_image = _fill_many_group(
                    clean_image, sfx_idx, block_tasks, bboxes_to_fill,
                    abs_mask_paths, fill_expand_ratio, mask_dilate_px,
                    sfx_inst,
                    color_block_report=color_block_report,
                    report_ids=[block_tasks[i][0].id for i in sfx_idx],
                )
            # 收集图片级报告（去掉 blk_ 前缀，与 stage_stats 格式对齐）
            if all_color_block_ids is not None:
                for bid in color_block_report:
                    all_color_block_ids.append(bid.removeprefix("blk_"))

        # V1.17.10：可选保存无字版中间产物到 out_dir/clean/
        if keep_clean_image and bboxes_to_fill:
            clean_dir = out_dir / "clean"
            clean_dir.mkdir(parents=True, exist_ok=True)
            save_image(
                clean_image, clean_dir / img_path.name, jpeg_quality,
                optimizer=optimizer, output_format=output_format,
                source_ext=source_ext, icc_profile=icc_profile,
                rename_on_conflict=rename_on_conflict,
            )

        # ===== V1.17.10 阶段3：批量渲染译文到修复后的底图 =====
        working = clean_image
        for block, effective_bbox, block_renderer, text_color in block_tasks:
            try:
                working = block_renderer.render(
                    working, effective_bbox, block.translation, block.orientation,
                    text_color=text_color,
                )
            except (OSError, ValueError, RuntimeError) as e:
                raise EmbeddingError(f"块 {block.id} 渲染失败: {e}") from e

        # 保存到导出目录，文件名保持原名
        out_name = img_path.name
        out_path = out_dir / out_name
        save_image(
            working, out_path, jpeg_quality, optimizer, output_format,
            source_ext, icc_profile, rename_on_conflict=rename_on_conflict,
        )


def save_image(
    image: Image.Image,
    out_path: Path,
    jpeg_quality: int,
    optimizer: ImageOptimizer | None = None,
    output_format: str = "keep",
    source_ext: str | None = None,
    icc_profile: bytes | None = None,
    rename_on_conflict: bool = False,
) -> Path:
    """保存图片，可选调用优化器压缩。

    拆分为路径解析 + Pillow 保存两步，便于单一职责维护。

    V1.17.7 新增 rename_on_conflict：True 时若目标文件已存在，自动加序号后缀
   （stem_1.ext, stem_2.ext...），避免重新嵌字时覆盖已有导出文件。
    """
    final_path = _resolve_output_path(out_path, output_format, source_ext)
    if rename_on_conflict:
        final_path = _resolve_conflict_path(final_path)
    _save_with_pillow(image, final_path, jpeg_quality, icc_profile)
    if optimizer is not None:
        final_path = optimizer.optimize(final_path)
    return final_path


def _resolve_conflict_path(path: Path) -> Path:
    """文件已存在时自动加序号后缀（_1, _2...）直到不冲突。

    V1.17.7 新增：重新嵌字场景下保护已有导出文件不被覆盖。
    例：page_001.jpg 存在 → page_001_1.jpg；page_001_1.jpg 也存在 → page_001_2.jpg。
    """
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    parent = path.parent
    counter = 1
    while True:
        candidate = parent / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def _resolve_output_path(out_path: Path, output_format: str, source_ext: str | None) -> Path:
    """根据 output_format 决定最终输出路径。

    - keep: 保留 out_path 原扩展名（若 out_path 无扩展名则用 source_ext）
    - png/jpeg/webp: 替换为对应扩展名（jpeg 同时映射 .jpg）
    """
    if output_format == "keep":
        if out_path.suffix:
            return out_path
        if source_ext:
            return out_path.with_suffix(source_ext)
        return out_path.with_suffix(".jpg")
    ext_map = {"png": ".png", "jpeg": ".jpg", "webp": ".webp"}
    new_ext = ext_map.get(output_format, f".{output_format}")
    return out_path.with_suffix(new_ext)


def _save_with_pillow(
    image: Image.Image,
    path: Path,
    jpeg_quality: int,
    icc_profile: bytes | None,
) -> None:
    """按扩展名保存图片（高质量导出）。

    关键参数：
    - JPEG: quality=jpeg_quality + subsampling=0 (4:4:4) + progressive + optimize + ICC
    - PNG: optimize=True（Pillow 原生无损优化）+ ICC，不经过 pngquant 有损压缩
    - WebP: quality=100 + method=6 + ICC
    - 未知扩展名回退 JPEG

    S2-6：jpeg_quality 参数现在真正生效（原先硬编码 100）。
    默认值 DEFAULT_JPEG_QUALITY=100 与 AppConfig.jpeg_quality 对齐。
    """
    ext = path.suffix.lower()
    save_kwargs = {}
    if icc_profile is not None:
        save_kwargs["icc_profile"] = icc_profile
    if ext in (".jpg", ".jpeg"):
        image.save(path, "JPEG", quality=jpeg_quality, subsampling=0,
                   progressive=True, optimize=True, **save_kwargs)
    elif ext == ".png":
        image.save(path, "PNG", optimize=True, **save_kwargs)
    elif ext == ".webp":
        image.save(path, "WEBP", quality=100, method=6, **save_kwargs)
    else:
        # 未知扩展名回退 JPEG
        path = path.with_suffix(".jpg")
        image.save(path, "JPEG", quality=jpeg_quality, subsampling=0,
                   progressive=True, optimize=True, **save_kwargs)


def _load_block_mask(
    block: TextBlock,
    leaf_folder: Path | None,
) -> np.ndarray | None:
    """V2.1.8：加载块的 mask 用于颜色提取。

    返回与原图同尺寸的 uint8 mask（0/255），mask 不存在或加载失败时返回 None。
    """
    if block.mask_path and leaf_folder is not None:
        try:
            return load_mask(leaf_folder, block.mask_path)
        except Exception:
            logger.debug("加载块 %s mask 失败，回退默认颜色", block.id)
    return None


def _effective_text_type(block: TextBlock, override: str) -> str:
    """V2.3.6：解析块的生效 text_type（override 优先）。

    - override 为 dialogue / sfx 时强制返回对应类型
    - override 为 auto 时用 block.text_type；None（判定失败）/ 未知归入 sfx
    """
    if override in ("dialogue", "sfx"):
        return override
    return block.text_type or "sfx"


def _fill_many_group(
    working: Image.Image,
    indices: list[int],
    block_tasks: list,
    bboxes_to_fill: list,
    abs_mask_paths: list[str | None],
    fill_expand_ratio: float,
    mask_dilate_px: int,
    inpainter_inst: InpainterBackend,
    # V2.3.9：SD 色块检测报告收集（None 时忽略收集，保持向后兼容）
    color_block_report: list[str] | None = None,
    report_ids: list[str] | None = None,
) -> Image.Image:
    """V2.3.6：对一组块调用 fill_many，返回修复后的图。

    indices 为 block_tasks / bboxes_to_fill / abs_mask_paths 中选中的下标，
    三者一一对应（skip_inpaint=False 时长度相同）。
    失败时抛 EmbeddingError（与旧版整图修复行为一致）。

    V2.3.9：透传 color_block_report / report_ids 给 fill_many（与 bboxes 下标对应），
    SD 后端检出色块时按 report_id 原样回传（其余后端忽略）。
    """
    group_bboxes = [bboxes_to_fill[i] for i in indices]
    group_masks = [abs_mask_paths[i] for i in indices]
    try:
        return inpainter_inst.fill_many(
            working, group_bboxes, fill_expand_ratio=fill_expand_ratio,
            mask_paths=group_masks, mask_dilate_px=mask_dilate_px,
            color_block_report=color_block_report, report_ids=report_ids,
        )
    except (OSError, ValueError, RuntimeError, AttributeError) as e:
        raise EmbeddingError(f"整图修复失败: {e}") from e


def embed_block(
    project: Project,
    block_id: str,
    font_path: str | Path,
    inpainter_name: str = "solid_fill",
    inpainter: InpainterBackend | None = None,
    renderer: TextRenderer | None = None,
    jpeg_quality: int = DEFAULT_JPEG_QUALITY,
    inpainter_models_dir: Path | None = None,
    inpainter_device: str = "auto",
    optimizer: ImageOptimizer | None = None,
    output_format: str = OUTPUT_FORMAT_KEEP,
    block_font_path: str | Path | None = None,
    block_embed_bbox: tuple[float, float, float, float] | None = None,
    # V1.16 新增：无字版模式相关参数
    reference_project: Project | None = None,
    skip_inpaint: bool = False,
    stroke_width: int = 0,
    stroke_color: tuple[int, int, int] = (255, 255, 255),
    # V1.18.1：SolidFill/DominantFill 共享的避角采样参数
    corner_trim_ratio: float = 0.2,
    ring_ratio: float = 0.05,
    # V1.18.2：LaMa 大图分块修复阈值，透传给 inpainter 构造
    large_image_threshold: int = 1048576,
    bbox_side_threshold: int = 683,
    bbox_merge_threshold: int = 720,
    bbox_sum_threshold: int = 1400,
    topaz_exe_path: str = "",
    # V1.18.6：grid_fill 后端配置（V1.19.3：哨兵值 1=自动检测，>1 手动指定）
    grid_fill_period: int = 1,
    grid_fill_interval_ratio: float = 1.0,
    # V2.3.5：SD inpainting 后端配置（仅 sd_inpainting 后端生效）
    sd_num_steps: int = 6,
    sd_guidance_scale: float = 1.5,
    sd_prompt: str = "anime background, clean, no text, seamless texture",
    # V2.3.6：SD denoise 透传（仅 sd_inpainting 后端生效）
    sd_denoise: float = 0.6,
    # V2.3.8.6：SD 蒙版膨胀系数（仅 sd_inpainting 后端生效，推理/贴回统一）
    sd_mask_dilate_mode: str = "ratio",
    sd_mask_dilate_ratio: float = 0.015,
    sd_mask_dilate_px: int = 27,
    # V2.3.9：SD 修复色块检测与重修复（透传给 inpainter 构造）
    sd_color_block_detect: bool = True,
    sd_color_block_guidances: list[float] | None = None,
    sd_color_block_denoises: list[float] | None = None,
    sd_color_block_grad_threshold: float = 10.0,
    sd_color_block_area_ratio: float = 0.7,
    sd_color_block_min_side: int = 32,
    # V2.3.6：双后端路由（实例 + 强制覆盖）
    dialogue_inpainter: InpainterBackend | None = None,
    sfx_inpainter: InpainterBackend | None = None,
    text_type_override: str = "auto",
    # V2.3.8.3：mask 膨胀像素（设置页"Mask 膨胀像素"），透传给 SD 单块修复
    mask_dilate_px: int = 0,
    ) -> Path:
    """对单个块重新嵌字，返回输出图片路径。

    找到块所属图片 → 加载原图 → 修复该块区域 → 渲染译文 → 保存到导出目录，文件名保持原名。
    注意：该图片上其他已嵌字的块不受影响（因为是从原图重新开始）。

    Args:
        project: 项目对象
        block_id: 要重新嵌字的块 ID
        font_path: 字体路径（全局回退值）
        inpainter_name: 修复后端名称
        inpainter: 已构造的修复器
        renderer: 已构造的渲染器（按全局 font_path 构造；若块级字体覆盖则内部新建临时渲染器）
        jpeg_quality: JPEG 质量
        inpainter_models_dir: 模型目录
        inpainter_device: 推理设备
        optimizer: 图像优化器
        output_format: 输出格式
        block_font_path: 块级字体路径，覆盖全局 font_path 与 TextBlock.font_path 字段
        block_embed_bbox: 块级嵌字 bbox（用户调整后的位置），覆盖 TextBlock.embed_bbox 与原始 bbox
        reference_project: V1.16 无字版项目；非 None 时从该项目读取同名图片作为嵌字底图
        skip_inpaint: V1.16 True 时跳过 inpainter.fill 调用
        stroke_width: V1.16 文字描边宽度，0 表示不描边
        stroke_color: V1.16 文字描边颜色，默认白色
        sd_color_block_detect: V2.3.9 是否启用修复后色块检测与重修复
            （仅 sd_inpainting 后端生效，其余后端在工厂吞掉）
        sd_color_block_guidances: V2.3.9 色块重修复尝试的 CFG 引导强度序列
            （None 用后端默认 [1.1, 1.5, 1.9]）
        sd_color_block_denoises: V2.3.9 色块重修复尝试的 denoise 强度序列
            （None 用后端默认 [0.6, 0.8, 1.0]）
        sd_color_block_grad_threshold: V2.3.9 色块检测梯度阈值
        sd_color_block_area_ratio: V2.3.9 色块面积占 bbox 比例阈值
        sd_color_block_min_side: V2.3.9 色块最小边长（px）

    Returns:
        输出图片的路径
    """
    block = project.block_by_id(block_id)
    if block is None:
        raise EmbeddingError(f"块不存在: {block_id}")

    if not block.translation:
        raise EmbeddingError(f"块 {block_id} 无译文，无法嵌字")

    # 找到块所属图片
    img_record = None
    for img in project.images:
        if img.path == block.image_path:
            img_record = img
            break
    if img_record is None:
        raise EmbeddingError(f"图片记录不存在: {block.image_path}")

    img_path = Path(project.root_path) / block.image_path
    if not img_path.exists():
        raise EmbeddingError(f"原图不存在: {img_path}")

    # V1.16：无字版模式下自动跳过 inpaint，并解析同名无字版图片路径
    effective_skip_inpaint = skip_inpaint or reference_project is not None
    reference_mode = reference_project is not None
    source_img_path: Path | None = None
    if reference_project is not None:
        ref_map = map_images_by_name(
            [block.image_path],
            Path(reference_project.root_path),
        )
        source_img_path = ref_map.get(Path(block.image_path).stem)
        if source_img_path is None:
            raise EmbeddingError(
                f"无字版项目 {reference_project.root_path} 未找到与 {block.image_path} 同名图片"
            )
        if not source_img_path.exists():
            raise EmbeddingError(f"无字版图片不存在: {source_img_path}")

    # 构造依赖
    # V2.1.4：使用模块级单例，多项目共享同一 inpainter 实例
    if inpainter is None and not effective_skip_inpaint:
        models_dir = inpainter_models_dir or _default_models_dir()
        inpainter = get_inpainter(
            inpainter_name,
            models_dir=models_dir,
            device=inpainter_device,
            corner_trim_ratio=corner_trim_ratio,
            ring_ratio=ring_ratio,
            large_image_threshold=large_image_threshold,
            bbox_side_threshold=bbox_side_threshold,
            bbox_merge_threshold=bbox_merge_threshold,
            bbox_sum_threshold=bbox_sum_threshold,
            topaz_exe_path=topaz_exe_path,
            # V1.18.6：grid_fill 后端参数（其他后端在工厂吞掉）
            manual_period=grid_fill_period,
            interval_ratio=grid_fill_interval_ratio,
            # V2.3.5：SD inpainting 后端参数（其他后端在工厂吞掉）
            num_inference_steps=sd_num_steps,
            guidance_scale=sd_guidance_scale,
            prompt=sd_prompt,
            # V2.3.6：SD denoise（其他后端在工厂吞掉）
            denoise=sd_denoise,
            # V2.3.8.6：SD 蒙版膨胀系数（其他后端在工厂吞掉）
            mask_dilate_mode=sd_mask_dilate_mode,
            mask_dilate_ratio=sd_mask_dilate_ratio,
            mask_dilate_px=sd_mask_dilate_px,
            # V2.3.9：SD 色块检测与重修复参数（其他后端在工厂吞掉）
            color_block_detect=sd_color_block_detect,
            color_block_guidances=sd_color_block_guidances,
            color_block_denoises=sd_color_block_denoises,
            color_block_grad_threshold=sd_color_block_grad_threshold,
            color_block_area_ratio=sd_color_block_area_ratio,
            color_block_min_side=sd_color_block_min_side,
        )
    # 字体优先级回退链：函数参数 > TextBlock.font_path 字段 > 全局 font_path
    effective_font_path = block_font_path or block.font_path or font_path
    # bbox 优先级回退链：函数参数 > TextBlock.embed_bbox 字段 > 原始 bbox
    # 保留 OCR 原始 bbox 用于复跑，同时让嵌字按用户调整后的位置渲染。
    effective_bbox = block_embed_bbox or block.embed_bbox or block.bbox

    # 若外部传入 renderer（按全局 font_path 构造）与块级字体不一致，
    # 则为该块临时新建 TextRenderer；外部 renderer 由调用方管理，此处不持有。
    # 路径统一转 Path 比较，避免 str/Path 类型差异造成误判。
    if renderer is None or Path(effective_font_path) != Path(font_path):
        renderer = TextRenderer(
            effective_font_path,
            stroke_width=stroke_width,
            stroke_color=stroke_color,
        )

    out_dir = Path(project.root_path)

    base_img_path = source_img_path if source_img_path is not None else img_path
    try:
        with Image.open(base_img_path) as img:
            img.load()
            icc_profile = img.info.get("icc_profile")
            source_ext = img_path.suffix
            working = img.convert("RGB")

            # V1.17：reference_mode 也从原项目原图提取颜色，保持原文译文字颜色统一。
            # working 来自无字版底图（无原文字），故需加载原项目原图 img_path 提取颜色。
            # V2.1.8: 加载 mask 用于颜色提取（众色）
            block_mask = _load_block_mask(block, Path(project.root_path))
            if reference_mode:
                with Image.open(img_path) as orig_img:
                    orig_img.load()
                    original_rgb = orig_img.convert("RGB")
                text_color = renderer._extract_text_color(original_rgb, effective_bbox, mask=block_mask)
            else:
                # 1. 从原图文字区域提取主色调（修复前原图仍保留原始文字）
                text_color = renderer._extract_text_color(working, effective_bbox, mask=block_mask)

            # 2. 修复该块区域（无字版模式跳过；使用 effective_bbox 贴合用户调整后的位置）
            # V2.3.6：按生效 text_type 选择后端实例（缺失时回退主 inpainter）
            if not effective_skip_inpaint:
                effective_inst = (
                    dialogue_inpainter
                    if _effective_text_type(block, text_type_override) == "dialogue"
                    else sfx_inpainter or inpainter
                )
                # V2.3.8.2：SD 后端传入精确文字 mask，只用 mask 范围修复与贴回，
                # 避免整 bbox 重绘/贴回导致上下文被替换
                # V2.3.8.3：透传设置页"Mask 膨胀像素"，膨胀统一由设置控制
                # V2.3.9：单块重嵌同样收集 SD 色块报告。embed_block 无
                # stage_stats 注入通道（返回输出路径），故仅记录日志。
                if getattr(effective_inst, "name", "") == "sd_inpainting":
                    color_block_report: list[str] = []
                    working = effective_inst.fill(
                        working, effective_bbox, mask=block_mask,
                        mask_dilate_px=mask_dilate_px,
                        color_block_report=color_block_report,
                        report_id=block.id,
                    )
                    for bid in color_block_report:
                        logger.info(
                            "块 %s 重嵌检出 SD 色块（%s）",
                            block_id, bid.removeprefix("blk_"),
                        )
                else:
                    working = effective_inst.fill(working, effective_bbox)

            # 3. 渲染译文（按 effective_bbox 定位）
            working = renderer.render(
                working, effective_bbox, block.translation, block.orientation,
                text_color=text_color,
            )

            # 4. 保存到 out_dir，文件名保持原名
            out_name = img_path.name
            out_path = out_dir / out_name
            final_path = save_image(
                working, out_path, jpeg_quality,
                optimizer=optimizer, output_format=output_format,
                source_ext=source_ext, icc_profile=icc_profile,
            )
            logger.info("块 %s 重新嵌字完成 → %s", block_id, final_path)
            return final_path
    finally:
        # V2.1.4：inpainter 改为模块级单例，生命周期由进程管理
        # 不再在单个项目结束时 close()，避免影响其他并发项目
        pass


def map_images_by_name(
    src_image_paths: list[str],
    ref_root: Path,
) -> dict[str, Path]:
    """按文件名 stem（去扩展名）建立原图与无字版图片的映射。

    V1.16 新增：无字版项目嵌字时使用。原图列表与无字版项目目录下的图片
    按 stem 一一对应；若双方数量或 stem 集合不一致则抛 ValueError，
    避免错位嵌字到错误的图片。

    Args:
        src_image_paths: 原图相对路径列表（来自 Project.images[].path）
        ref_root: 无字版项目根目录的绝对路径

    Returns:
        {src_stem: ref_image_abs_path} 字典，key 为原图文件名 stem，
        value 为无字版图片的绝对路径

    Raises:
        ValueError: 双方 stem 集合不一致或无字版目录无图片
    """
    from ..models.text_block import SUPPORTED_IMAGE_EXTS

    if not src_image_paths:
        return {}

    # 收集无字版项目下所有支持扩展名的图片，按文件名 stem 索引
    ref_root = Path(ref_root)
    if not ref_root.is_dir():
        raise ValueError(f"无字版项目目录不存在: {ref_root}")

    ref_images: dict[str, Path] = {}
    for p in ref_root.iterdir():
        if p.is_file() and p.suffix.lower() in SUPPORTED_IMAGE_EXTS:
            ref_images[p.stem] = p

    if not ref_images:
        raise ValueError(f"无字版项目目录无图片: {ref_root}")

    # 校验 stem 一一对应：原图 stem 必须全部能在无字版找到
    src_stems = [Path(p).stem for p in src_image_paths]
    missing = [s for s in src_stems if s not in ref_images]
    if missing:
        raise ValueError(
            f"无字版项目缺少 {len(missing)} 张同名图片: {missing[:5]}"
            f"{'...' if len(missing) > 5 else ''}"
        )

    return {stem: ref_images[stem] for stem in src_stems}
