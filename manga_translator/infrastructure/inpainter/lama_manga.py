"""LaMa manga ONNX 修复后端：漫画特化修复（512×512，~198MB）。

基于 Big LaMa 微调，专为漫画线稿/网点还原优化。
输入尺寸 512×512（与 lama_mpe / lama_large 一致），
GPU 1-3秒/图，CPU 10-30秒/图。

权重来源：本地 .models/inpainting/lama-manga.onnx（用户手动下载）
"""
from __future__ import annotations

from ._lama_base import _OnnxLaMaInpainter


class LaMaMangaInpainter(_OnnxLaMaInpainter):
    """LaMa manga 修复后端（漫画特化 ONNX）。"""

    name = "lama_manga"
    MODEL_URL = ""
    MODEL_FILENAME = "lama-manga.onnx"
    MODEL_SHA256 = "4512ADAB295EE5A5E02CCD1BDF8D45DCCBAC88309D9CFF1532FFD5DE876F02A4"
    INPUT_SIZE = (512, 512)