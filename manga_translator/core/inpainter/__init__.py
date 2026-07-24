"""文字区域修复后端：white / lama_mpe / lama_large / big_lama_manga。

统一接口 InpainterBackend，通过 factory.create_inpainter(name, **kwargs) 创建实例。
四后端均已实现：
    - white：背景色检测填充，零依赖
    - lama_mpe：LaMa fp32 ONNX，漫画文字擦除（需 onnxruntime）
    - lama_large：LaMa large ONNX，复杂背景兜底（需 onnxruntime）
    - big_lama_manga：漫画特化 LaMa TorchScript，漫画线稿/网点还原（需 torch）
"""
from .base import BBox, InpainterBackend, clamp_bbox, expand_bbox
from .factory import (
    NAME_BIG_LAMA_MANGA,
    NAME_LAMA_LARGE,
    NAME_LAMA_MPE,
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
    "NAME_BIG_LAMA_MANGA",
]
