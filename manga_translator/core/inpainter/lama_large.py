"""LaMa large ONNX 修复后端：通用场景修复（~200MB）。

LaMa large 基于 big-lama 衍生，通用修复能力强，适合复杂背景兜底。
体积约 200MB，GPU 1-3秒/图，CPU 10-30秒/图。

权重来源：HuggingFace manga-image-translator/lama_large
"""
from __future__ import annotations

from ._lama_base import _OnnxLaMaInpainter


class LaMaLargeInpainter(_OnnxLaMaInpainter):
    """LaMa large 修复后端（通用场景，复杂背景兜底）。"""

    name = "lama_large"
    MODEL_URL = (
        "https://huggingface.co/manga-image-translator/lama_large/"
        "resolve/main/lama_large.onnx"
    )
    MODEL_FILENAME = "lama_large.onnx"
    MODEL_SHA256: str | None = None
