"""Web 服务层共享辅助函数。

从 ``web/routes/_shared.py`` 迁入（L2），供 service 层与路由层共同引用。
"""
from __future__ import annotations

from collections.abc import Callable

from PIL import Image

from ...config import load_config
from ...core.engine_registry import get_engine
from ...models.project import Project
from ..schemas import BlockResponse


def _build_images_data(proj: Project) -> list[dict]:
    """构造 images 列表响应数据，复用于 get_project 与 reextract。

    块字段通过 BlockResponse 序列化保证 schema 稳定。
    """
    images_data: list[dict] = []
    for img in proj.images:
        blocks = [BlockResponse(
            id=b.id,
            image_path=b.image_path,
            bbox=list(b.bbox),
            text=b.text,
            translation=b.translation,
            status=b.status,
            orientation=b.orientation,
            embed_bbox=list(b.embed_bbox) if b.embed_bbox else None,
            font_path=b.font_path,
            ocr_fallback=b.ocr_fallback,
            review_flag=b.review_flag,
        ) for b in img.blocks]
        images_data.append({
            "path": img.path,
            "width": img.width,
            "height": img.height,
            "blocks": [b.model_dump() for b in blocks],
        })
    return images_data


def _get_recognize_fn(ocr_backend: str) -> Callable[[Image.Image], str]:
    """V2.0.4.3：按 backend 返回 recognize 可调用对象。

    供 reocr_block / reocr 路由复用，避免重复 if-else 分支。
    所有引擎均为进程级单例（懒加载），首次调用时才加载模型权重。

    Args:
        ocr_backend: OCR 后端名称（paddleocr / paddleocr_vl_manga / qwen3_vl_4b / qwen3_vl_8b）

    Returns:
        recognize 函数，签名为 (image: Image.Image) -> str

    Raises:
        ValueError: 未知后端（manga_ocr 不走此路径，由调用方直接用 manga-ocr）
    """
    if ocr_backend == "paddleocr":
        return get_engine("paddleocr", load_config()).recognize
    if ocr_backend == "paddleocr_vl_manga":
        return get_engine("paddleocr_vl_manga", load_config()).recognize
    if ocr_backend in ("qwen3_vl_4b", "qwen3_vl_8b"):
        return get_engine(ocr_backend, load_config()).recognize
    raise ValueError(f"未知后端: {ocr_backend}")