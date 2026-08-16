"""嵌字阶段编排逻辑：embed 主函数、单图嵌字、单块重嵌。

2.3.15 L3：自 pipeline/embed.py 拆分，存放主编排函数。
"""
from __future__ import annotations

import logging
from pathlib import Path

from PIL import Image

from manga_translator.config import _default_models_dir
from manga_translator.core.mask_resolver import MaskResolver
from manga_translator.core.text_renderer import TextRenderer
from manga_translator.exceptions import EmbeddingError, PipelineCancelled
from manga_translator.infrastructure.inpainter import InpainterBackend
from manga_translator.infrastructure.inpainter.factory import get_inpainter
from manga_translator.models.options import EmbedOptions
from manga_translator.models.project import Project
from manga_translator.models.text_block import (
    STAGE_EMBEDDED,
    STAGE_FAILED,
    STATUS_EMBEDDED,
    STATUS_FAILED,
    STATUS_REVIEWED,
    STATUS_TRANSLATED,
)
from manga_translator.storage.mask_store import save_mask, save_mask_to_db
from manga_translator.storage.project_store import export_dir, save_project

from .mask_prepare import _effective_text_type, _load_block_mask
from .render import (
    DEFAULT_JPEG_QUALITY,
    _resolve_output_path,
    map_images_by_name,
    save_image,
)

logger = logging.getLogger(__name__)


def embed(
    project: Project,
    options: EmbedOptions,
    *,
    inpainter: InpainterBackend | None = None,
    renderer: TextRenderer | None = None,
    jpeg_quality: int = DEFAULT_JPEG_QUALITY,
    export_cfg=None,
) -> Project:
    """对项目执行嵌字阶段。

    Args:
        project: 已翻译的项目
        options: 嵌字阶段参数对象（EmbedOptions），包含所有配置参数
        inpainter: 已构造的修复器（None 则按 options.inpainter_name 新建）
        renderer: 已构造的渲染器（None 则内部新建）
        jpeg_quality: 输出 JPEG 质量
        export_cfg: V1.16.1 导出目录配置（AppConfig 或 None）。非 None 时按
            export_dir() 规则计算导出目录（原项目同层级新建文件夹）；
            None 时回退到原图目录（向后兼容）

    Returns:
        更新后的 Project
    """
    # 将取消事件绑定到 progress，使循环检查点能感知取消信号
    if options.progress is not None and options.cancel_event is not None:
        options.progress.set_cancel_event(options.cancel_event)
    # 收集待处理图片：按图片分组
    images_with_blocks = []
    for img_record in project.images:
        if options.only_reviewed:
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
                if (b.status in (STATUS_TRANSLATED, STATUS_REVIEWED)) or (options.force and b.status in (STATUS_EMBEDDED, STATUS_FAILED))
            ]
            if blocks_to_embed:
                images_with_blocks.append((img_record, blocks_to_embed))

    if not images_with_blocks:
        logger.info("无待嵌字块，跳过嵌字阶段")
        project.stage = STAGE_EMBEDDED
        save_project(project)
        return project

    if options.progress:
        total_images = len(images_with_blocks)
        options.progress.update(0, total_images, "开始嵌字", stage="embed")

    # V1.16：无字版模式下自动跳过 inpaint，避免对无字图做无意义的修复
    effective_skip_inpaint = options.skip_inpaint or options.reference_project is not None

    # 构造依赖
    # V2.1.4：使用模块级单例，多项目共享同一 inpainter 实例
    # 避免并发嵌字时 VRAM 线性增长（每项目独立加载 LaMa 模型）
    # 单例生命周期由进程管理，不随单个项目结束而 close()
    if inpainter is None and not effective_skip_inpaint:
        models_dir = options.inpainter_models_dir or _default_models_dir()
        inpainter = get_inpainter(
            options.inpainter_name,
            models_dir=models_dir,
            device=options.inpainter_device,
            corner_trim_ratio=options.corner_trim_ratio,
            ring_ratio=options.ring_ratio,
            large_image_threshold=options.large_image_threshold,
            bbox_side_threshold=options.bbox_side_threshold,
            bbox_merge_threshold=options.bbox_merge_threshold,
            bbox_sum_threshold=options.bbox_sum_threshold,
            topaz_exe_path=options.topaz_exe_path,
            # V1.18.6：grid_fill 后端参数（其他后端在工厂吞掉）
            manual_period=options.grid_fill_period,
            interval_ratio=options.grid_fill_interval_ratio,
            # V2.3.5：SD inpainting 后端参数（其他后端在工厂吞掉）
            num_inference_steps=options.sd_num_steps,
            guidance_scale=options.sd_guidance_scale,
            prompt=options.sd_prompt,
            # V2.3.6：SD denoise（其他后端在工厂吞掉）
            denoise=options.sd_denoise,
            # V2.3.8.6：SD 蒙版膨胀系数（其他后端在工厂吞掉）
            mask_dilate_mode=options.sd_mask_dilate_mode,
            mask_dilate_ratio=options.sd_mask_dilate_ratio,
            mask_dilate_px=options.sd_mask_dilate_px,
            # V2.3.9：SD 色块检测与重修复参数（其他后端在工厂吞掉）
            color_block_detect=options.sd_color_block_detect,
            color_block_guidances=options.sd_color_block_guidances,
            color_block_denoises=options.sd_color_block_denoises,
            color_block_grad_threshold=options.sd_color_block_grad_threshold,
            color_block_area_ratio=options.sd_color_block_area_ratio,
            color_block_min_side=options.sd_color_block_min_side,
        )
    # V2.3.6：按文字类型解析两个后端实例。
    # 目标后端与主后端同名时复用主实例（避免重复构造/加载模型）；
    # 否则走 get_inpainter 按 name 缓存创建。仅 inpainter 已构造时生效。
    if effective_skip_inpaint or inpainter is None:
        dialogue_inpainter_inst: InpainterBackend | None = None
        sfx_inpainter_inst: InpainterBackend | None = None
    else:
        effective_dialogue = options.dialogue_inpainter or options.inpainter_name
        effective_sfx = options.sfx_inpainter or options.inpainter_name
        dialogue_inpainter_inst = (
            inpainter
            if options.inpainter_name == effective_dialogue
            else get_inpainter(
                effective_dialogue,
                models_dir=models_dir,
                device=options.inpainter_device,
                corner_trim_ratio=options.corner_trim_ratio,
                ring_ratio=options.ring_ratio,
                large_image_threshold=options.large_image_threshold,
                bbox_side_threshold=options.bbox_side_threshold,
                bbox_merge_threshold=options.bbox_merge_threshold,
                bbox_sum_threshold=options.bbox_sum_threshold,
                topaz_exe_path=options.topaz_exe_path,
                manual_period=options.grid_fill_period,
                interval_ratio=options.grid_fill_interval_ratio,
                num_inference_steps=options.sd_num_steps,
                guidance_scale=options.sd_guidance_scale,
                prompt=options.sd_prompt,
                denoise=options.sd_denoise,
                mask_dilate_mode=options.sd_mask_dilate_mode,
                mask_dilate_ratio=options.sd_mask_dilate_ratio,
                mask_dilate_px=options.sd_mask_dilate_px,
                color_block_detect=options.sd_color_block_detect,
                color_block_guidances=options.sd_color_block_guidances,
                color_block_denoises=options.sd_color_block_denoises,
                color_block_grad_threshold=options.sd_color_block_grad_threshold,
                color_block_area_ratio=options.sd_color_block_area_ratio,
                color_block_min_side=options.sd_color_block_min_side,
            )
        )
        sfx_inpainter_inst = (
            inpainter
            if options.inpainter_name == effective_sfx
            else get_inpainter(
                effective_sfx,
                models_dir=models_dir,
                device=options.inpainter_device,
                corner_trim_ratio=options.corner_trim_ratio,
                ring_ratio=options.ring_ratio,
                large_image_threshold=options.large_image_threshold,
                bbox_side_threshold=options.bbox_side_threshold,
                bbox_merge_threshold=options.bbox_merge_threshold,
                bbox_sum_threshold=options.bbox_sum_threshold,
                topaz_exe_path=options.topaz_exe_path,
                manual_period=options.grid_fill_period,
                interval_ratio=options.grid_fill_interval_ratio,
                num_inference_steps=options.sd_num_steps,
                guidance_scale=options.sd_guidance_scale,
                prompt=options.sd_prompt,
                denoise=options.sd_denoise,
                mask_dilate_mode=options.sd_mask_dilate_mode,
                mask_dilate_ratio=options.sd_mask_dilate_ratio,
                mask_dilate_px=options.sd_mask_dilate_px,
                color_block_detect=options.sd_color_block_detect,
                color_block_guidances=options.sd_color_block_guidances,
                color_block_denoises=options.sd_color_block_denoises,
                color_block_grad_threshold=options.sd_color_block_grad_threshold,
                color_block_area_ratio=options.sd_color_block_area_ratio,
                color_block_min_side=options.sd_color_block_min_side,
            )
        )
    # V1.16：renderer 必须使用带描边参数的构造；若外部传入则尊重外部实例
    # （外部实例已配置好 stroke_width/stroke_color），否则内部新建带描边参数
    if renderer is None:
        renderer = TextRenderer(
            options.font_path,
            stroke_width=options.stroke_width,
            stroke_color=options.stroke_color,
        )

    # V1.16.1：export_cfg 非 None 时按命名规则计算导出目录（原项目同层级新建文件夹），
    # 否则回退到原图目录（向后兼容旧调用方 / 测试场景）
    if export_cfg is not None:
        out_dir = export_dir(Path(project.root_path), export_cfg)
    else:
        out_dir = Path(project.root_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    # V2.5.2：先扫描输出目录已有文件名（仅顶层文件；clean/ 等子目录产物不参与跳过判断），
    # 供后续跳过已导出图片使用。force 模式强制重做，不参与跳过。
    existing_output_names: set[str] = set()
    if not options.force:
        existing_output_names = {
            p.name for p in out_dir.iterdir() if p.is_file()
        }

    # V1.16：构建无字版图片名映射，用于按文件名 stem 对应原图与无字版图
    ref_image_map: dict[str, Path] = {}
    if options.reference_project is not None:
        ref_image_map = map_images_by_name(
            [img.path for img in project.images],
            Path(options.reference_project.root_path),
        )

    # V1.17.6：累计失败块数，全部失败时标记项目 stage=failed，
    # 避免前端误显示绿色"已嵌字"而实际无任何块成功嵌字
    total_blocks = 0
    failed_blocks = 0
    # V2.3.9：SD 修复色块检测结果汇总（每张图收集后 append，去掉 blk_ 前缀）
    all_color_block_ids: list[str] = []
    try:
        for idx, (img_record, blocks) in enumerate(images_with_blocks):
            if options.progress and options.progress.is_cancelled:
                raise PipelineCancelled("用户中止")
            img_path = Path(project.root_path) / img_record.path
            # V2.5.2：非 force 且目标输出文件已存在时跳过该图片（断点续做/增量嵌字）。
            # 目标文件名按 output_format 规则计算（keep 时与源图同名，png/jpeg/webp 时替换扩展名）。
            # 排除源图自身：legacy 模式（输出目录=原图目录）下源图天然存在，
            # 不能视为"已导出"；仅当输出文件路径与源图路径不同时才跳过。
            if not options.force:
                target_path = _resolve_output_path(
                    out_dir / img_path.name, options.output_format, img_path.suffix
                )
                if (
                    target_path.name in existing_output_names
                    and target_path.resolve() != img_path.resolve()
                ):
                    target_name = target_path.name
                    logger.info(
                        "输出文件 %s 已存在，跳过嵌字 %s（如需重做请使用强制重做）",
                        target_name, img_record.path,
                    )
                    _mark_blocks_embedded(blocks, options.only_reviewed)
                    if options.only_reviewed:
                        blocks_to_count = [b for b in blocks if b.status == STATUS_REVIEWED]
                    else:
                        blocks_to_count = blocks
                    total_blocks += len(blocks_to_count)
                    if options.progress:
                        options.progress.increment(
                            f"已跳过 {idx + 1}/{len(images_with_blocks)} 张"
                        )
                    continue
            # V1.16：无字版模式下源图路径切换为无字版项目对应图
            source_img_path: Path | None = None
            if options.reference_project is not None:
                source_img_path = ref_image_map.get(Path(img_record.path).stem)
                if source_img_path is None:
                    logger.warning(
                        "无字版项目 %s 未找到与 %s 同名图片，回退原图",
                        options.reference_project.root_path, img_record.path,
                    )
            logger.info("嵌字 [%d/%d] %s", idx + 1, len(images_with_blocks), img_record.path)
            # 统计本图待嵌字块数（与 _embed_image 内 blocks_to_render 过滤逻辑一致）
            if options.only_reviewed:
                blocks_to_count = [b for b in blocks if b.status == STATUS_REVIEWED]
            else:
                blocks_to_count = blocks
            total_blocks += len(blocks_to_count)
            try:
                _embed_image(
                    img_path, blocks, inpainter, renderer, out_dir,
                    jpeg_quality, options,
                    source_img_path=source_img_path,
                    skip_inpaint=effective_skip_inpaint,
                    reference_mode=options.reference_project is not None,
                    leaf_folder=Path(project.root_path),
                    dialogue_inpainter=dialogue_inpainter_inst,
                    sfx_inpainter=sfx_inpainter_inst,
                    all_color_block_ids=all_color_block_ids,
                )
                # 标记块状态：仅嵌字被 _embed_image 实际处理的块
                _mark_blocks_embedded(blocks, options.only_reviewed)
            except (EmbeddingError, OSError) as e:
                logger.error("图片 %s 嵌字失败: %s", img_record.path, e)
                _mark_blocks_failed(blocks, options.only_reviewed, str(e))
                failed_blocks += len(blocks_to_count)
                # V2.0.7：标记整图嵌字失败，供 stage_stats 统计失败图片编号
                img_record.failed = True

            if options.progress:
                options.progress.increment(f"已嵌字 {idx + 1}/{len(images_with_blocks)} 张")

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
        from manga_translator.models.project import compute_embed_stats
        # V2.3.9：汇总 SD 色块检测结果写入 stage_stats
        embed_stats = compute_embed_stats(project)
        embed_stats["color_block_ids"] = all_color_block_ids
        project.stage_stats["embed"] = embed_stats
        save_project(project)
        if options.progress:
            options.progress.update(len(images_with_blocks), len(images_with_blocks), "嵌字完成", stage="embed")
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
    options: EmbedOptions,
    *,
    source_img_path: Path | None = None,
    skip_inpaint: bool = False,
    reference_mode: bool = False,
    leaf_folder: Path | None = None,
    dialogue_inpainter: InpainterBackend | None = None,
    sfx_inpainter: InpainterBackend | None = None,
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
        if options.only_reviewed:
            blocks_to_render = [b for b in blocks if b.status == STATUS_REVIEWED]
        else:
            blocks_to_render = blocks

        # 无需嵌字（如该图仅含未校对的 translated 块）：直接复制底图到 out_dir，文件名保持原名
        if not blocks_to_render:
            out_name = img_path.name
            logger.info("图片 %s 无 reviewed 块，仅复制底图", img_path.name)
            save_image(
                working, out_dir / out_name, jpeg_quality,
                optimizer=options.optimizer, output_format=options.output_format,
                source_ext=source_ext, icc_profile=icc_profile,
                rename_on_conflict=options.rename_on_conflict,
            )
            return

        # 按面积降序处理（避免小区域被大区域覆盖时丢失）
        sorted_blocks = sorted(blocks_to_render, key=lambda b: b.area, reverse=True)

        # ===== V2.1.8 + V2.0.4.4：嵌字前确保所有块 mask 可用（供颜色提取和修复使用）=====
        if options.detector is not None and leaf_folder is not None:
            resolver = MaskResolver(
                options.detector, leaf_folder,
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
                if _effective_text_type(b, options.text_type_override) == "dialogue"
            ]
            sfx_idx = [
                i for i, (b, _, _, _) in enumerate(block_tasks)
                if _effective_text_type(b, options.text_type_override) != "dialogue"
            ]
            dialogue_inst = dialogue_inpainter or inpainter
            sfx_inst = sfx_inpainter or inpainter
            # V2.3.9：SD 色块检测报告收集。每组传入组内块编号列表 report_ids
            # （与 bboxes_to_fill 下标对应），SD 后端检出色块时按 report_id 回传。
            color_block_report: list[str] = []
            if dialogue_idx and dialogue_inst is not None:
                clean_image = _fill_many_group(
                    clean_image, dialogue_idx, block_tasks, bboxes_to_fill,
                    abs_mask_paths, options.fill_expand_ratio, options.mask_dilate_px,
                    dialogue_inst,
                    color_block_report=color_block_report,
                    report_ids=[block_tasks[i][0].id for i in dialogue_idx],
                )
            if sfx_idx and sfx_inst is not None:
                clean_image = _fill_many_group(
                    clean_image, sfx_idx, block_tasks, bboxes_to_fill,
                    abs_mask_paths, options.fill_expand_ratio, options.mask_dilate_px,
                    sfx_inst,
                    color_block_report=color_block_report,
                    report_ids=[block_tasks[i][0].id for i in sfx_idx],
                )
            # 收集图片级报告（去掉 blk_ 前缀，与 stage_stats 格式对齐）
            if all_color_block_ids is not None:
                for bid in color_block_report:
                    all_color_block_ids.append(bid.removeprefix("blk_"))

        # V1.17.10：可选保存无字版中间产物到 out_dir/clean/
        if options.keep_clean_image and bboxes_to_fill:
            clean_dir = out_dir / "clean"
            clean_dir.mkdir(parents=True, exist_ok=True)
            save_image(
                clean_image, clean_dir / img_path.name, jpeg_quality,
                optimizer=options.optimizer, output_format=options.output_format,
                source_ext=source_ext, icc_profile=icc_profile,
                rename_on_conflict=options.rename_on_conflict,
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
            working, out_path, jpeg_quality, options.optimizer, options.output_format,
            source_ext, icc_profile, rename_on_conflict=options.rename_on_conflict,
        )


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
    options: EmbedOptions,
    *,
    block_font_path: str | Path | None = None,
    block_embed_bbox: tuple[float, float, float, float] | None = None,
    inpainter: InpainterBackend | None = None,
    renderer: TextRenderer | None = None,
    jpeg_quality: int = DEFAULT_JPEG_QUALITY,
) -> Path:
    """对单个块重新嵌字，返回输出图片路径。

    找到块所属图片 → 加载原图 → 修复该块区域 → 渲染译文 → 保存到导出目录，文件名保持原名。
    注意：该图片上其他已嵌字的块不受影响（因为是从原图重新开始）。

    Args:
        project: 项目对象
        block_id: 要重新嵌字的块 ID
        options: 嵌字阶段参数对象（EmbedOptions），包含所有配置参数
        block_font_path: 块级字体路径，覆盖全局 font_path 与 TextBlock.font_path 字段
        block_embed_bbox: 块级嵌字 bbox（用户调整后的位置），覆盖 TextBlock.embed_bbox 与原始 bbox
        inpainter: 已构造的修复器
        renderer: 已构造的渲染器（按全局 font_path 构造；若块级字体覆盖则内部新建临时渲染器）
        jpeg_quality: JPEG 质量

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
    effective_skip_inpaint = options.skip_inpaint or options.reference_project is not None
    reference_mode = options.reference_project is not None
    source_img_path: Path | None = None
    if options.reference_project is not None:
        ref_map = map_images_by_name(
            [block.image_path],
            Path(options.reference_project.root_path),
        )
        source_img_path = ref_map.get(Path(block.image_path).stem)
        if source_img_path is None:
            raise EmbeddingError(
                f"无字版项目 {options.reference_project.root_path} 未找到与 {block.image_path} 同名图片"
            )
        if not source_img_path.exists():
            raise EmbeddingError(f"无字版图片不存在: {source_img_path}")

    # 构造依赖
    # V2.1.4：使用模块级单例，多项目共享同一 inpainter 实例
    if inpainter is None and not effective_skip_inpaint:
        models_dir = options.inpainter_models_dir or _default_models_dir()
        inpainter = get_inpainter(
            options.inpainter_name,
            models_dir=models_dir,
            device=options.inpainter_device,
            corner_trim_ratio=options.corner_trim_ratio,
            ring_ratio=options.ring_ratio,
            large_image_threshold=options.large_image_threshold,
            bbox_side_threshold=options.bbox_side_threshold,
            bbox_merge_threshold=options.bbox_merge_threshold,
            bbox_sum_threshold=options.bbox_sum_threshold,
            topaz_exe_path=options.topaz_exe_path,
            # V1.18.6：grid_fill 后端参数（其他后端在工厂吞掉）
            manual_period=options.grid_fill_period,
            interval_ratio=options.grid_fill_interval_ratio,
            # V2.3.5：SD inpainting 后端参数（其他后端在工厂吞掉）
            num_inference_steps=options.sd_num_steps,
            guidance_scale=options.sd_guidance_scale,
            prompt=options.sd_prompt,
            # V2.3.6：SD denoise（其他后端在工厂吞掉）
            denoise=options.sd_denoise,
            # V2.3.8.6：SD 蒙版膨胀系数（其他后端在工厂吞掉）
            mask_dilate_mode=options.sd_mask_dilate_mode,
            mask_dilate_ratio=options.sd_mask_dilate_ratio,
            mask_dilate_px=options.sd_mask_dilate_px,
            # V2.3.9：SD 色块检测与重修复参数（其他后端在工厂吞掉）
            color_block_detect=options.sd_color_block_detect,
            color_block_guidances=options.sd_color_block_guidances,
            color_block_denoises=options.sd_color_block_denoises,
            color_block_grad_threshold=options.sd_color_block_grad_threshold,
            color_block_area_ratio=options.sd_color_block_area_ratio,
            color_block_min_side=options.sd_color_block_min_side,
        )
    # 字体优先级回退链：函数参数 > TextBlock.font_path 字段 > 全局 font_path
    effective_font_path = block_font_path or block.font_path or options.font_path
    # bbox 优先级回退链：函数参数 > TextBlock.embed_bbox 字段 > 原始 bbox
    # 保留 OCR 原始 bbox 用于复跑，同时让嵌字按用户调整后的位置渲染。
    effective_bbox = block_embed_bbox or block.embed_bbox or block.bbox

    # 若外部传入 renderer（按全局 font_path 构造）与块级字体不一致，
    # 则为该块临时新建 TextRenderer；外部 renderer 由调用方管理，此处不持有。
    # 路径统一转 Path 比较，避免 str/Path 类型差异造成误判。
    if renderer is None or Path(effective_font_path) != Path(options.font_path):
        renderer = TextRenderer(
            effective_font_path,
            stroke_width=options.stroke_width,
            stroke_color=options.stroke_color,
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
                    options.dialogue_inpainter
                    if _effective_text_type(block, options.text_type_override) == "dialogue"
                    else options.sfx_inpainter or inpainter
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
                        mask_dilate_px=options.mask_dilate_px,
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
                optimizer=options.optimizer, output_format=options.output_format,
                source_ext=source_ext, icc_profile=icc_profile,
            )
            logger.info("块 %s 重新嵌字完成 → %s", block_id, final_path)
            return final_path
    finally:
        # V2.1.4：inpainter 改为模块级单例，生命周期由进程管理
        # 不再在单个项目结束时 close()，避免影响其他并发项目
        pass
