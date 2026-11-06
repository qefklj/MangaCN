"""文字区域修复后端：solid_fill / dominant_fill / grid_fill / lama_mpe / lama_large / big_lama_manga。

统一接口 InpainterBackend，通过 factory.create_inpainter(name, **kwargs) 创建实例。
六后端均已实现：
    - solid_fill：避角采样 + 均值颜色填充，零依赖
    - dominant_fill：避角采样 + 量化众数颜色填充，零依赖
    - grid_fill：自相关周期检测 + 四方向逐层向内拷贝，零依赖（V1.18.6）
    - lama_mpe：LaMa fp32 ONNX，漫画文字擦除（需 onnxruntime）
    - lama_large：LaMa large ONNX，复杂背景兜底（需 onnxruntime）
    - big_lama_manga：漫画特化 LaMa TorchScript，漫画线稿/网点还原（需 torch）
    - lama_manga：漫画特化 LaMa ONNX（512×512），漫画线稿/网点还原（需 onnxruntime）
    - lama_manga_dynamic：漫画特化 LaMa ONNX（动态输入），原图分辨率直接推理（需 onnxruntime）
    - sd_inpainting：SD1.5 anything-4.0 + LCM-LoRA 扩散修复（需 diffusers + torch）
    - comfyui_qwen：把原图+遮罩送进外部 ComfyUI 工作流（Qwen-Image-2.1 / Edit 等大模型，
      不占本地显存，需 httpx 与已启动的 ComfyUI 服务）

V1.18.1：white 后端重命名为 solid_fill（避角采样优化），新增 dominant_fill 后端。
V1.18.6：新增 grid_fill 后端（网格背景填充，保留 screentone 周期）。
"""
from .base import BBox, InpainterBackend, clamp_bbox, expand_bbox
from .dominant_fill import DominantFillInpainter
from .factory import (
    NAME_BIG_LAMA_MANGA,
    NAME_DOMINANT_FILL,
    NAME_GRID_FILL,
    NAME_LAMA_LARGE,
    NAME_LAMA_MANGA,
    NAME_LAMA_MANGA_DYNAMIC,
    NAME_COMFYUI_QFIX,
    NAME_LAMA_MPE,
    NAME_SD_INPAINTING,
    NAME_SOLID_FILL,
    available_backends,
    clear_inpainter_cache,
    create_inpainter,
    get_inpainter,
    is_supported,
)
from .grid_fill import GridFillInpainter
from .solid_fill import SolidFillInpainter

__all__ = [
    "InpainterBackend",
    "BBox",
    "clamp_bbox",
    "expand_bbox",
    "SolidFillInpainter",
    "DominantFillInpainter",
    "GridFillInpainter",
    "create_inpainter",
    "get_inpainter",
    "clear_inpainter_cache",
    "available_backends",
    "is_supported",
    "NAME_SOLID_FILL",
    "NAME_DOMINANT_FILL",
    "NAME_GRID_FILL",
    "NAME_LAMA_MPE",
    "NAME_LAMA_LARGE",
    "NAME_BIG_LAMA_MANGA",
    "NAME_LAMA_MANGA",
    "NAME_LAMA_MANGA_DYNAMIC",
    "NAME_SD_INPAINTING",
    "NAME_COMFYUI_QFIX",
]
