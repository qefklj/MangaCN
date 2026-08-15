"""comic_text_detector (vendored) 的适配器：模型加载 + 权重下载 + 推理封装。

自 core/detector.py 迁入（2.3.15 L4 分层清偿）：infrastructure 封装外部推理引擎，
core 只保留检测编排（TextRegion 构造、方向推断、重叠合并等）。

用法：
    backend = CTDDetectorBackend(device="cuda", input_size=1024)
    backend.ensure_loaded()
    mask, mask_refined, blk_list = backend.detect_raw(img_bgr)
"""
from __future__ import annotations

import logging
import urllib.error
import urllib.request
import warnings
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from manga_translator.config import load_config
from manga_translator.exceptions import DetectionError

logger = logging.getLogger(__name__)

# 检测默认输入尺寸
DEFAULT_INPUT_SIZE = 1024

# 模型权重下载地址（与 manga-image-translator 共用 beta-0.3 版本）
# 主地址 + 镜像 fallback（国内用户直连 GitHub 可能超时）
_MODEL_URLS = [
    "https://github.com/zyddnys/manga-image-translator/releases/download/"
    "beta-0.3/comictextdetector.pt",
    "https://ghproxy.net/https://github.com/zyddnys/manga-image-translator/"
    "releases/download/beta-0.3/comictextdetector.pt",
]


class CTDDetectorBackend:
    """comic_text_detector 推理适配器。

    封装模型懒加载、权重路径解析（ONNX 优先 / PT 回退 / 自动下载）、
    设备自动检测与原始推理调用。

    Args:
        device: 推理设备（"cuda" / "cpu" / None=自动检测）。
        input_size: 检测输入尺寸。
    """

    def __init__(
        self,
        device: str | None = None,
        input_size: int = DEFAULT_INPUT_SIZE,
    ):
        self._device = device
        self._input_size = input_size
        self._model: Any | None = None

    def ensure_loaded(self) -> None:
        """加载模型权重（懒加载，首次调用时加载）。"""
        if self._model is not None:
            return

        device = self._device or self._autodetect_device()
        logger.info("加载 YOLO 检测模型（device=%s, input_size=%d）",
                    device, self._input_size)
        try:
            from manga_translator.infrastructure.vendored.comic_text_detector import (
                TextDetector as CTDTextDetector,
            )

            model_path = self._resolve_model_path()
            logger.info("使用本地模型: %s", model_path)
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                self._model = CTDTextDetector(
                    model_path=str(model_path),
                    input_size=self._input_size,
                    device=device,
                    act='leaky',
                )
        except (OSError, RuntimeError, ImportError, ValueError) as e:
            raise DetectionError(f"加载检测模型失败: {e}") from e

    def _resolve_model_path(self) -> Path:
        """解析模型权重路径：优先 ONNX，回退 PT，最后从 URL 下载。

        V2.2.2.3：默认使用 ONNX 版本（onnxruntime GPU 推理，安全性优于 PT）。
        保留 PT 相关代码和模型，但不再默认调用。

        查找顺序：
        1. ONNX: {models_dir}/detection/comic-text-detector-onnx/comic-text-detector.onnx
        2. PT:   {models_dir}/comictextdetector.pt（回退，保留不删除）
        3. 下载 PT（仅当 ONNX 和 PT 都不存在时）
        """
        config = load_config()
        cache_dir = config.effective_models_dir()
        cache_dir.mkdir(parents=True, exist_ok=True)

        # V2.2.2.3：优先 ONNX
        onnx_path = cache_dir / "detection" / "comic-text-detector-onnx" / "comic-text-detector.onnx"
        if onnx_path.exists():
            logger.info("使用 ONNX 检测模型: %s", onnx_path)
            return onnx_path

        # 回退 PT（保留代码路径，不删除）
        pt_path = cache_dir / "comictextdetector.pt"
        if pt_path.exists():
            logger.warning(
                "ONNX 模型不存在，回退到 PT 模型: %s（建议下载 ONNX 版本以获得更好的安全性）",
                pt_path,
            )
            return pt_path

        # 两者都不存在，下载 PT
        logger.info("ONNX 和 PT 模型均未缓存，开始下载 PT（~76 MB）...")
        last_error = None
        for url in _MODEL_URLS:
            try:
                logger.info("尝试从 %s 下载", url.split("/")[-2])
                urllib.request.urlretrieve(url, str(pt_path))
                logger.info("模型下载完成: %s (%.1f MB)",
                            pt_path, pt_path.stat().st_size / 1e6)
                return pt_path
            except (urllib.error.URLError, OSError) as e:
                last_error = e
                logger.warning("下载失败 (%s): %s，尝试下一个地址", url.split("/")[-2], e)
                continue
        raise DetectionError(
            f"下载模型权重失败（已尝试 {len(_MODEL_URLS)} 个地址）: {last_error}\n"
            f"请手动从以下任一地址下载并放置到 {pt_path}:\n" +
            "\n".join(f"  {u}" for u in _MODEL_URLS)
        ) from last_error

    @staticmethod
    def _autodetect_device() -> str:
        """优先 CUDA，回退 CPU。"""
        try:
            import torch
            if torch.cuda.is_available():
                return "cuda"
        except ImportError:
            pass
        return "cpu"

    def detect_raw(self, img_bgr: np.ndarray) -> tuple[Any, Any, list[Any]]:
        """执行 CTD 原始推理，返回 ``(mask, mask_refined, blk_list)``。

        Args:
            img_bgr: BGR 格式的 numpy 数组（OpenCV 输出格式）。

        Returns:
            ``(mask, mask_refined, blk_list)`` 三元组，与 CTD 模型输出一致。

        Raises:
            DetectionError: 推理失败。
        """
        self.ensure_loaded()
        assert self._model is not None

        try:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                return self._model(img_bgr)
        except (RuntimeError, ValueError, AttributeError) as e:
            raise DetectionError(f"检测失败: {e}") from e