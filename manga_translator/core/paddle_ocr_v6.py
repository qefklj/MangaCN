"""PaddleOCR PP-OCRv6 识别引擎（仅识别，不检测）。

V2.2.0 新增：通过 PaddleOCR 3.x 的 ocr_version="PP-OCRv6" 参数使用 PP-OCRv6 识别模型。
接口与 PaddleOCREngine（PP-OCRv4）完全一致，可直接替换。

PP-OCRv6 相比 PP-OCRv4 的改进：
- 多语言识别精度提升（日文、韩文、中文等）
- 支持复杂排版（竖排、弯曲文字）
- 模型体积略大（~20MB vs ~10MB），自动下载到 ~/.paddleocr/

import 顺序约束：与 paddle_ocr.py 一致，先 import torch 让其完成 DLL 加载，
避免 paddle __init__ 的 os.add_dll_directory 干扰 torch DLL 加载。
"""
from __future__ import annotations

import logging
from typing import Any

import numpy as np
from PIL import Image

from ..exceptions import OCRError

logger = logging.getLogger(__name__)


class PaddleOCRV6Engine:
    """PaddleOCR PP-OCRv6 识别引擎（仅识别，不检测）。

    模型懒加载：首次 recognize() 时加载，进程内复用。
    空识别返回空字符串（不抛异常），由上层 _extract_image_hybrid 决定是否回退。

    与 PaddleOCREngine 的唯一区别：构造 PaddleOCR 时传入 ocr_version="PP-OCRv6"。
    """

    def __init__(self, *, lang: str = "japan", device: str | None = "cpu"):
        """初始化 PP-OCRv6 引擎。

        Args:
            lang: 识别语言，默认 japanese
            device: PaddleOCR 3.x device 参数。
                - "cpu"：强制 CPU
                - "gpu"：强制 GPU（环境不支持时加载会抛 OCRError，不回退）
                - None：自动检测（PaddleOCR 3.x 优先 GPU 0，无则 CPU）
        """
        self._lang = lang
        self._device = device
        self._paddle: Any | None = None

    def _ensure_loaded(self) -> None:
        """懒加载 PaddleOCR 实例（PP-OCRv6）。"""
        if self._paddle is not None:
            return
        try:
            import torch  # noqa: F401
            from paddleocr import PaddleOCR
        except ImportError as e:
            raise OCRError(
                "未安装 paddleocr 或 paddlepaddle。请运行: "
                "pip install paddlepaddle paddleocr"
            ) from e

        logger.info(
            "加载 PaddleOCR PP-OCRv6（lang=%s, device=%s）",
            self._lang, self._device or "auto",
        )
        try:
            self._paddle = PaddleOCR(
                use_textline_orientation=True,
                lang=self._lang,
                device=self._device,
                ocr_version="PP-OCRv6",
            )
        except (ImportError, OSError, RuntimeError, ValueError) as e:
            logger.error(
                "PaddleOCR PP-OCRv6 加载失败（lang=%s, device=%s）: %s",
                self._lang, self._device, e, exc_info=True,
            )
            raise OCRError(
                f"加载 PaddleOCR PP-OCRv6 失败（lang={self._lang}, device={self._device}）: {e}"
            ) from e

    def recognize(self, image: Image.Image) -> str:
        """对裁剪后的文字区域做识别，返回识别文本。

        无识别结果返回空字符串（不抛异常，由上层决定是否回退）。
        多个识别结果用换行拼接（与 PaddleOCREngine.recognize 行为一致）。

        Args:
            image: PIL Image（文字区域裁剪图）

        Returns:
            识别文本，无结果时返回空字符串

        Raises:
            OCRError: 推理失败
        """
        self._ensure_loaded()
        assert self._paddle is not None

        try:
            result_iter = self._paddle.predict(input=np.array(image.convert("RGB")))
            result_list = list(result_iter)
        except (RuntimeError, ValueError, TypeError, AttributeError) as e:
            logger.error("PaddleOCR PP-OCRv6 推理失败: %s", e, exc_info=True)
            raise OCRError(f"PaddleOCR PP-OCRv6 推理失败: {e}") from e

        if not result_list:
            return ""

        r = result_list[0]
        if not hasattr(r, "json"):
            return ""
        res_dict = r.json
        if not isinstance(res_dict, dict) or "res" not in res_dict:
            return ""

        rec_res = res_dict["res"]
        if not isinstance(rec_res, dict):
            return ""

        texts: list[str] = rec_res.get("rec_texts", [])
        if not texts:
            return ""

        non_empty = [t.strip() for t in texts if t and t.strip()]
        return "\n".join(non_empty)