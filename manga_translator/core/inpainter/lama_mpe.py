"""LaMa_mpe ONNX 修复后端：漫画文字擦除最优（52MB）。

LaMa_mpe 是 manga-image-translator 项目的默认后端，专为漫画文字擦除微调，
含 Mask Prompt Encoding。体积仅 52MB，GPU 1-2秒/图，CPU 5-15秒/图。

权重来源：HuggingFace manga-image-translator/lama_mpe
"""
from __future__ import annotations

from ._lama_base import _OnnxLaMaInpainter


class LaMaMpeInpainter(_OnnxLaMaInpainter):
    """LaMa_mpe 修复后端（漫画文字擦除首选）。"""

    name = "lama_mpe"
    MODEL_URL = (
        "https://huggingface.co/manga-image-translator/lama_mpe/"
        "resolve/main/lama_mpe.onnx"
    )
    MODEL_FILENAME = "lama_mpe.onnx"
    # SHA256 留空：首次下载后可填入校验值，避免权重被篡改时静默通过
    MODEL_SHA256: str | None = None
