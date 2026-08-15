"""LaMa large ONNX 修复后端：通用场景修复（~200MB）。

LaMa large 基于 big-lama 衍生，通用修复能力强，适合复杂背景兜底。
体积约 200MB，GPU 1-3秒/图，CPU 10-30秒/图。
输入尺寸 512×512（与 lama_mpe 一致，区别仅在权重规模）。

权重来源：本地 .models/inpainting/lama_large.onnx（原 HF 仓库已下线）
"""
from __future__ import annotations

from ._lama_base import _OnnxLaMaInpainter
from ._onnx_utils import DEFAULT_INPUT_SIZE


class LaMaLargeInpainter(_OnnxLaMaInpainter):
    """LaMa large 修复后端（通用场景，复杂背景兜底）。"""

    name = "lama_large"
    MODEL_URL = (
        "https://huggingface.co/manga-image-translator/lama_large/"
        "resolve/main/lama_large.onnx"
    )
    MODEL_FILENAME = "lama_large.onnx"
    MODEL_SHA256: str | None = None
    INPUT_SIZE = (512, 512)
