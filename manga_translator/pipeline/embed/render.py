"""嵌字阶段渲染与导出相关函数。

2.3.15 L3：自 pipeline/embed.py 拆分，存放图片保存、路径解析、文件映射等。
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image

from manga_translator.core.image_optimizer import ImageOptimizer

# 输出 JPEG 质量（无损导出：固定最高质量）
DEFAULT_JPEG_QUALITY = 100

# V1.16：无字版模式下文字默认颜色与描边颜色，构成黑白双层效果
# 黑字白边在任何背景色上都清晰可见，避免依赖背景修复
REFERENCE_MODE_TEXT_COLOR = (0, 0, 0)
REFERENCE_MODE_STROKE_COLOR = (255, 255, 255)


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
    from manga_translator.models.text_block import SUPPORTED_IMAGE_EXTS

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