"""阶段3：Embed（嵌字）。

收集所有 translated 块 → 按图片分组 → 每张图：
    1. 加载原图
    2. 按面积降序处理各块（避免重叠覆盖）
    3. 修复区域（inpainter.fill）
    4. 渲染译文（text_renderer.render）
    5. 保存到 output/
"""
from __future__ import annotations

import logging
from pathlib import Path

from PIL import Image

from ..config import OUTPUT_FORMAT_KEEP, _default_models_dir
from ..core.image_optimizer import ImageOptimizer
from ..core.inpainter import InpainterBackend, create_inpainter
from ..core.text_renderer import TextRenderer
from ..exceptions import EmbeddingError, PipelineCancelled
from ..models.project import Project
from ..models.text_block import (
    STATUS_EMBEDDED,
    STATUS_FAILED,
    STATUS_REVIEWED,
    STATUS_TRANSLATED,
    STAGE_EMBEDDED,
)
from ..storage.project_store import output_dir, save_project
from .utils import ProgressTracker

logger = logging.getLogger(__name__)

# 输出 JPEG 质量
DEFAULT_JPEG_QUALITY = 95


def embed(
    project: Project,
    font_path: str | Path,
    inpainter_name: str = "white",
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

    Returns:
        更新后的 Project
    """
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
            # 向后兼容：仅含 STATUS_TRANSLATED（或 force 模式下的 embedded/failed）
            blocks_to_embed = [
                b for b in img_record.blocks
                if (b.status == STATUS_TRANSLATED) or (force and b.status in (STATUS_EMBEDDED, STATUS_FAILED))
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

    # 构造依赖
    owns_inpainter = inpainter is None
    if inpainter is None:
        # white 后端在工厂 _create_white 中吞掉 kwargs，统一传 models_dir / device 无需分支
        models_dir = inpainter_models_dir or _default_models_dir()
        inpainter = create_inpainter(
            inpainter_name,
            models_dir=models_dir,
            device=inpainter_device,
        )
    owns_renderer = renderer is None
    renderer = renderer or TextRenderer(font_path)

    out_dir = output_dir(project.root_path)
    out_dir.mkdir(parents=True, exist_ok=True)

    try:
        for idx, (img_record, blocks) in enumerate(images_with_blocks):
            if progress and progress.is_cancelled:
                raise PipelineCancelled("用户中止")
            img_path = Path(project.root_path) / img_record.path
            logger.info("嵌字 [%d/%d] %s", idx + 1, len(images_with_blocks), img_record.path)
            try:
                _embed_image(
                    img_path, blocks, inpainter, renderer, out_dir,
                    jpeg_quality, optimizer, output_format, only_reviewed,
                )
                # 标记块状态：仅嵌字被 _embed_image 实际处理的块
                _mark_blocks_embedded(blocks, only_reviewed)
            except (EmbeddingError, OSError) as e:
                logger.error("图片 %s 嵌字失败: %s", img_record.path, e)
                _mark_blocks_failed(blocks, only_reviewed, str(e))

            if progress:
                progress.increment(f"已嵌字 {idx + 1}/{len(images_with_blocks)} 张")

        project.stage = STAGE_EMBEDDED
        save_project(project)
        if progress:
            progress.update(len(images_with_blocks), len(images_with_blocks), "嵌字完成", stage="embed")
        return project
    finally:
        # 资源清理（如 LaMa/Manga 后端的模型句柄）
        if owns_inpainter and hasattr(inpainter, "close"):
            try:
                inpainter.close()  # type: ignore[attr-defined]
            except Exception:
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
) -> None:
    """嵌字单张图片。

    only_reviewed=True 时仅嵌字 STATUS_REVIEWED 块，其他块（含 STATUS_TRANSLATED）
    保留原图不擦除不渲染；若该图无任何 reviewed 块，则直接复制原图到 out_dir。
    """
    with Image.open(img_path) as img:
        img.load()
        # 保留 ICC 配置文件，确保输出图色彩与原图一致
        icc_profile = img.info.get("icc_profile")
        source_ext = img_path.suffix
        # 在原图副本上操作
        working = img.convert("RGB")

        # 校对模式：仅嵌字已 reviewed 的块，其他块保留原图
        if only_reviewed:
            blocks_to_render = [b for b in blocks if b.status == STATUS_REVIEWED]
        else:
            blocks_to_render = blocks

        # 无需嵌字（如该图仅含未校对的 translated 块）：直接复制原图到 out_dir
        if not blocks_to_render:
            logger.info("图片 %s 无 reviewed 块，仅复制原图", img_path.name)
            save_image(
                working, out_dir / img_path.name, jpeg_quality,
                optimizer=optimizer, output_format=output_format,
                source_ext=source_ext, icc_profile=icc_profile,
            )
            return

        # 按面积降序处理（避免小区域被大区域覆盖时丢失）
        sorted_blocks = sorted(blocks_to_render, key=lambda b: b.area, reverse=True)

        for block in sorted_blocks:
            if not block.translation:
                logger.warning("块 %s 无译文，跳过", block.id)
                continue
            # 1. 修复原文字区域
            try:
                working = inpainter.fill(working, block.bbox)
            except Exception as e:
                raise EmbeddingError(f"块 {block.id} 修复失败: {e}") from e
            # 2. 渲染译文
            try:
                working = renderer.render(working, block.bbox, block.translation, block.orientation)
            except Exception as e:
                raise EmbeddingError(f"块 {block.id} 渲染失败: {e}") from e

        # 保存
        out_path = out_dir / img_path.name
        save_image(working, out_path, jpeg_quality, optimizer, output_format, source_ext, icc_profile)


def save_image(
    image: Image.Image,
    out_path: Path,
    jpeg_quality: int,
    optimizer: ImageOptimizer | None = None,
    output_format: str = "keep",
    source_ext: str | None = None,
    icc_profile: bytes | None = None,
) -> Path:
    """保存图片，可选调用优化器压缩。

    拆分为路径解析 + Pillow 保存两步，便于单一职责维护。
    """
    final_path = _resolve_output_path(out_path, output_format, source_ext)
    _save_with_pillow(image, final_path, jpeg_quality, icc_profile)
    if optimizer is not None:
        final_path = optimizer.optimize(final_path)
    return final_path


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
    """按扩展名保存图片。

    关键参数：
    - JPEG: subsampling=0 (4:4:4 色度采样，避免动漫纯色边缘色差) + progressive + optimize + ICC
    - PNG: optimize + ICC
    - WebP: quality + method=6 + ICC
    - 未知扩展名回退 JPEG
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
        image.save(path, "WEBP", quality=jpeg_quality, method=6, **save_kwargs)
    else:
        # 未知扩展名回退 JPEG
        path = path.with_suffix(".jpg")
        image.save(path, "JPEG", quality=jpeg_quality, subsampling=0,
                   progressive=True, optimize=True, **save_kwargs)


def embed_block(
    project: Project,
    block_id: str,
    font_path: str | Path,
    inpainter_name: str = "white",
    inpainter: InpainterBackend | None = None,
    renderer: TextRenderer | None = None,
    jpeg_quality: int = DEFAULT_JPEG_QUALITY,
    inpainter_models_dir: Path | None = None,
    inpainter_device: str = "auto",
    optimizer: ImageOptimizer | None = None,
    output_format: str = OUTPUT_FORMAT_KEEP,
) -> Path:
    """对单个块重新嵌字，返回输出图片路径。

    找到块所属图片 → 加载原图 → 修复该块区域 → 渲染译文 → 保存到 output/。
    注意：该图片上其他已嵌字的块不受影响（因为是从原图重新开始）。

    Args:
        project: 项目对象
        block_id: 要重新嵌字的块 ID
        font_path: 字体路径
        inpainter_name: 修复后端名称
        inpainter: 已构造的修复器
        renderer: 已构造的渲染器
        jpeg_quality: JPEG 质量
        inpainter_models_dir: 模型目录
        inpainter_device: 推理设备
        optimizer: 图像优化器
        output_format: 输出格式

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

    # 构造依赖
    owns_inpainter = inpainter is None
    if inpainter is None:
        models_dir = inpainter_models_dir or _default_models_dir()
        inpainter = create_inpainter(
            inpainter_name,
            models_dir=models_dir,
            device=inpainter_device,
        )
    owns_renderer = renderer is None
    renderer = renderer or TextRenderer(font_path)

    out_dir = output_dir(project.root_path)
    out_dir.mkdir(parents=True, exist_ok=True)

    try:
        with Image.open(img_path) as img:
            img.load()
            icc_profile = img.info.get("icc_profile")
            source_ext = img_path.suffix
            working = img.convert("RGB")

            # 1. 修复该块区域
            working = inpainter.fill(working, block.bbox)

            # 2. 渲染译文
            working = renderer.render(working, block.bbox, block.translation, block.orientation)

            # 3. 保存
            out_path = out_dir / img_path.name
            final_path = save_image(
                working, out_path, jpeg_quality,
                optimizer=optimizer, output_format=output_format,
                source_ext=source_ext, icc_profile=icc_profile,
            )
            logger.info("块 %s 重新嵌字完成 → %s", block_id, final_path)
            return final_path
    finally:
        if owns_inpainter and hasattr(inpainter, "close"):
            try:
                inpainter.close()
            except Exception:
                pass
