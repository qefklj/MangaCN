"""OCR 识别：封装 manga-ocr。

输入 PIL Image（已裁剪的文字区域），输出日文字符串。
模型懒加载：首次 recognize() 时加载，进程内复用。
"""
from __future__ import annotations

import logging
from typing import Any

from PIL import Image

from ..exceptions import OCRError

logger = logging.getLogger(__name__)


class OCR:
    """manga-ocr 封装。

    模型默认从 HuggingFace 下载，下载位置由 HF_HOME 环境变量控制
    （config.ensure_hf_home 负责设置）。
    """

    def __init__(self, model_name: str = "kha-white/manga-ocr-base", force_cpu: bool = False):
        self._model_name = model_name
        self._force_cpu = force_cpu
        self._mocr: Any | None = None

    def _ensure_loaded(self) -> None:
        if self._mocr is not None:
            return
        try:
            from manga_ocr import MangaOcr
        except ImportError as e:
            raise OCRError(
                "未安装 manga-ocr。请运行: pip install manga-ocr"
            ) from e

        device = "cpu" if self._force_cpu else None  # None 让 manga-ocr 自行选择
        logger.info("加载 manga-ocr 模型 %s（device=%s）", self._model_name, device or "auto")
        try:
            self._mocr = MangaOcr(self._model_name, force_cpu=self._force_cpu)
        except Exception as e:
            raise OCRError(f"加载 manga-ocr 模型失败: {e}") from e

    def recognize(self, image: Image.Image) -> str:
        """识别 PIL Image 中的日文，返回字符串。"""
        self._ensure_loaded()
        assert self._mocr is not None

        rgb = image.convert("RGB")
        try:
            text = self._mocr(rgb)
        except Exception as e:
            raise OCRError(f"OCR 识别失败: {e}") from e

        # manga-ocr 偶尔返回 None
        return (text or "").strip()


def recognize_image(image: Image.Image, ocr: OCR | None = None) -> str:
    """便利函数：识别单张 PIL Image。"""
    ocr = ocr or OCR()
    return ocr.recognize(image)
