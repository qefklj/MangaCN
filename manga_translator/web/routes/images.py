"""图像预览路由：bbox 叠加预览图。

提供 GET /api/projects/{leaf}/images/{img_path}/preview 端点：
- show_bbox=false：返回原图字节流（按原 Content-Type）
- show_bbox=true：在原图上绘制每个 TextBlock 的 bbox 红色矩形 + 块 id 后 4 位
  标注，导出 PNG 返回

设计选择：服务端 Pillow 绘制避免前端 canvas 跨域图片处理；
仅 show_bbox=true 时才加载 project.json，减少无谓 IO。
"""
from __future__ import annotations

import io
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from PIL import Image, ImageDraw, ImageFont

from ...models.text_block import TextBlock
from ...storage.project_store import load_project
from ..deps import validate_leaf

router = APIRouter(prefix="/api/projects", tags=["images"])

# 扩展名 → Content-Type 映射；显式枚举避免依赖 mimetypes 模块的系统差异
_MEDIA_TYPE_MAP = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


@router.get("/{leaf:path}/images/{img_path:path}/preview")
def image_preview(
    img_path: str,
    leaf_path: Path = Depends(validate_leaf),
    show_bbox: bool = Query(default=False),
):
    """返回图片预览，可选叠加 bbox 框。

    Args:
        img_path: 相对 leaf 的图片路径（如 "page_001.jpg"）。
        leaf_path: 由 validate_leaf 注入的叶子文件夹绝对路径。
        show_bbox: true 时叠加 bbox 框并返回 PNG；false 返回原图。

    Returns:
        FileResponse（原图）或 StreamingResponse（PNG 预览图）。

    Raises:
        HTTPException 400: 图片路径越界（含 .. 等穿越尝试）。
        HTTPException 404: 图片不存在。
    """
    # 拼接图片绝对路径并校验仍在 leaf 下，防止 img_path 含 ../ 等穿越
    leaf_resolved = leaf_path.resolve()
    abs_img = (leaf_path / img_path).resolve()
    try:
        abs_img.relative_to(leaf_resolved)
    except ValueError:
        raise HTTPException(status_code=400, detail="图片路径越界")
    if not abs_img.exists():
        raise HTTPException(status_code=404, detail="图片不存在")

    if not show_bbox:
        # 直接返回原图：按扩展名映射 Content-Type，未知类型回退 octet-stream
        media_type = _MEDIA_TYPE_MAP.get(abs_img.suffix.lower(), "application/octet-stream")
        return FileResponse(abs_img, media_type=media_type)

    # show_bbox=true：加载 project.json 找到该图片对应的 blocks
    blocks = _find_blocks_for_image(leaf_path, img_path)
    png_bytes = _render_bbox_preview(abs_img, blocks)
    return StreamingResponse(io.BytesIO(png_bytes), media_type="image/png")


def _find_blocks_for_image(leaf_path: Path, img_path: str) -> list[TextBlock]:
    """从 project.json 中查找指定图片的 TextBlock 列表。

    路径匹配同时兼容正斜杠与反斜杠（Windows 下 img_rec.path 可能含 \\）。
    项目不存在时返回空列表（视为无 bbox 可绘制）。
    """
    proj = load_project(leaf_path)
    if proj is None:
        return []
    for img_rec in proj.images:
        # 双向归一化为正斜杠后比较，兼容 Windows 反斜杠路径
        if img_rec.path == img_path or img_rec.path.replace("\\", "/") == img_path:
            return img_rec.blocks
    return []


def _render_bbox_preview(img_path: Path, blocks: list[TextBlock]) -> bytes:
    """在原图上绘制 bbox 框与块 id 标注，返回 PNG 字节流。

    - 红色矩形框（width=2）勾勒每个 block.bbox
    - 块 id 后 4 位文字标注（红色），默认置于框上方；
      若框贴近图片顶部（y1 < 18）则放框内顶部，避免文字被裁切
    - 字体优先 arial.ttf（Windows 系统字体），失败回退 PIL 默认位图字体
    """
    with Image.open(img_path) as img:
        img = img.convert("RGB")
        draw = ImageDraw.Draw(img)

        # 字体加载：arial.ttf 在 Windows 上可由 PIL 自动定位；
        # Linux/WSL 无该字体时回退到 PIL 内置默认字体（位图，足够辨识）
        try:
            font = ImageFont.truetype("arial.ttf", 16)
        except (OSError, IOError):
            font = ImageFont.load_default()

        for block in blocks:
            x1, y1, x2, y2 = block.bbox
            # 红色矩形框，width=2 在缩放预览下仍清晰可辨
            draw.rectangle([x1, y1, x2, y2], outline=(255, 0, 0), width=2)
            # 块 id 后 4 位作为标签，便于用户对照块表
            label = block.id[-4:]
            # 框上方 18px 处放标签；若框贴顶则改放框内顶部，避免越界
            label_y = y1 - 18 if y1 > 18 else y1 + 2
            draw.text((x1 + 2, label_y), label, fill=(255, 0, 0), font=font)
            # OCR 文字前 20 字标注（黄色），显示在框下方
            if block.text:
                ocr_text = block.text[:20] + ("..." if len(block.text) > 20 else "")
                text_y = y2 + 2 if y2 + 18 < img.height else y2 - 18
                draw.text((x1 + 2, text_y), ocr_text, fill=(255, 255, 0), font=font)

        # 导出 PNG（无损，便于二次处理；JPEG 会引入压缩伪影模糊标注）
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()


@router.get("/{leaf:path}/images/{img_path:path}/embedded")
def embedded_image(
    img_path: str,
    leaf_path: Path = Depends(validate_leaf),
):
    """返回嵌字后的图片（原图同目录下 _cn 后缀文件）。

    用于嵌字前后对比。若嵌字图不存在，返回 404。
    """
    leaf_resolved = leaf_path.resolve()
    abs_img = (leaf_path / img_path).resolve()
    try:
        abs_img.relative_to(leaf_resolved)
    except ValueError:
        raise HTTPException(status_code=400, detail="图片路径越界")

    img_path_obj = Path(img_path)
    cn_name = f"{img_path_obj.stem}_cn{img_path_obj.suffix}"
    out_img = leaf_path / cn_name
    if not out_img.exists():
        raise HTTPException(status_code=404, detail="嵌字图片尚未生成，请先运行嵌字")

    media_type = _MEDIA_TYPE_MAP.get(out_img.suffix.lower(), "application/octet-stream")
    return FileResponse(out_img, media_type=media_type)
