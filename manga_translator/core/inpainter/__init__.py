"""文字区域修复后端：white / lama_mpe / lama_large / manga。

统一接口 InpainterBackend，通过 factory.create_inpainter(name, **kwargs) 创建实例。
Phase 2 四后端均已实现：
    - white：纯白填充，零依赖
    - lama_mpe：LaMa_mpe ONNX，漫画文字擦除首选（需 onnxruntime）
    - lama_large：LaMa large ONNX，复杂背景兜底（需 onnxruntime）
    - manga：erika/manga_inpaintor，漫画线稿/网点还原（需 torch）
"""
from .base import BBox, InpainterBackend, clamp_bbox, expand_bbox
from .factory import (
    NAME_LAMA_LARGE,
    NAME_LAMA_MPE,
    NAME_MANGA,
    NAME_WHITE,
    available_backends,
    create_inpainter,
    is_supported,
)
from .white import WhiteFillInpainter

__all__ = [
    "InpainterBackend",
    "BBox",
    "clamp_bbox",
    "expand_bbox",
    "WhiteFillInpainter",
    "create_inpainter",
    "available_backends",
    "is_supported",
    "NAME_WHITE",
    "NAME_LAMA_MPE",
    "NAME_LAMA_LARGE",
    "NAME_MANGA",
]
