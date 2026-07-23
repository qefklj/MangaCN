"""LaMa fp32 ONNX 修复后端：漫画文字擦除（~200MB）。

LaMa fp32 基于 big-lama 衍生，fp32 精度，通用修复能力强。
输入尺寸 512×512，GPU 1-3秒/图，CPU 10-30秒/图。

权重来源：本地 .models/inpainting/lama_fp32.onnx
"""
from __future__ import annotations

from ._lama_base import _OnnxLaMaInpainter


class LaMaMpeInpainter(_OnnxLaMaInpainter):
    """LaMa fp32 修复后端（漫画文字擦除）。"""

    name = "lama_mpe"
    MODEL_URL = (
        "https://huggingface.co/manga-image-translator/lama_mpe/"
        "resolve/main/lama_mpe.onnx"
    )
    MODEL_FILENAME = "lama_fp32.onnx"
    MODEL_SHA256: str | None = None
    INPUT_SIZE = (512, 512)
