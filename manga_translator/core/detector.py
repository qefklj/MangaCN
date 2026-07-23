"""文字区域检测：基于 comic-text-detector 的漫画文字检测器。

输入 PIL Image，输出 List[TextRegion]（bbox + 推断方向）。
方向优先使用模型输出的 vertical 属性，否则通过 bbox 长宽比启发式判断。
用户可在更高层用 orientation_override 强制覆盖。

自 0.1.0 起内嵌 dmMaze/comic-text-detector 推理代码，
替代已下线的 comic-text-detector PyPI 包（原 GitHub 仓库已 404）。
模型权重与 manga-image-translator 共用同一份 .pt 文件。
"""
from __future__ import annotations

import logging
import urllib.error
import urllib.request
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

from ..exceptions import DetectionError
from ..models.text_block import ORIENTATION_HORIZONTAL, ORIENTATION_VERTICAL

logger = logging.getLogger(__name__)

# 竖排判定阈值：高度 / 宽度 > 此值视为竖排
VERTICAL_ASPECT_THRESHOLD = 1.2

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


@dataclass(frozen=True)
class TextRegion:
    """检测到的文字区域。"""

    bbox: tuple[int, int, int, int]  # (x1, y1, x2, y2) 像素坐标
    orientation: str  # ORIENTATION_VERTICAL | ORIENTATION_HORIZONTAL
    label: str = "text"


class Detector:
    """文字区域检测器，基于内嵌 comic-text-detector (dmMaze)。

    模型懒加载：首次 detect() 时加载，进程内复用。
    设备自动检测：优先 CUDA，回退 CPU。
    模型权重自动下载到 .models/ 目录（~76 MB）。
    """

    def __init__(self, device: str | None = None, input_size: int = DEFAULT_INPUT_SIZE):
        self._device = device
        self._input_size = input_size
        self._model: Any | None = None

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return

        device = self._device or self._autodetect_device()
        logger.info("加载 YOLO 检测模型（device=%s, input_size=%d）",
                    device, self._input_size)
        try:
            from .comic_text_detector import TextDetector as CTDTextDetector

            model_path = self._resolve_model_path()
            logger.info("使用本地模型: %s", model_path)
            # S2-8：局部抑制 comic_text_detector 内部 torch 的 DeprecationWarning，
            # 不污染进程级 warnings 配置
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                self._model = CTDTextDetector(
                    model_path=str(model_path),
                    input_size=self._input_size,
                    device=device,
                    act='leaky',
                )
        # CTDTextDetector 初始化可能抛：OSError(模型文件不可读)、
        # RuntimeError(torch 模型加载失败)、ImportError(依赖缺失)、
        # ValueError(参数无效)
        except (OSError, RuntimeError, ImportError, ValueError) as e:
            raise DetectionError(f"加载检测模型失败: {e}") from e

    def _resolve_model_path(self) -> Path:
        """解析模型权重路径：优先本地缓存，否则从 URL 下载。

        查找顺序：config.models_dir > 包根 .models/ > 下载。
        """
        from ..config import load_config

        config = load_config()
        cache_dir = config.effective_models_dir()
        cache_dir.mkdir(parents=True, exist_ok=True)
        local_path = cache_dir / "comictextdetector.pt"

        if local_path.exists():
            return local_path

        logger.info("模型权重未缓存，开始下载（~76 MB）...")
        last_error = None
        for url in _MODEL_URLS:
            try:
                logger.info("尝试从 %s 下载", url.split("/")[-2])
                urllib.request.urlretrieve(url, str(local_path))
                logger.info("模型下载完成: %s (%.1f MB)",
                            local_path, local_path.stat().st_size / 1e6)
                return local_path
            # urlretrieve 可能抛：URLError(网络错误)、OSError(本地文件写入失败，
            # 也是 URLError/ConnectionError/TimeoutError 的父类)
            except (urllib.error.URLError, OSError) as e:
                last_error = e
                logger.warning("下载失败 (%s): %s，尝试下一个地址", url.split("/")[-2], e)
                continue
        raise DetectionError(
            f"下载模型权重失败（已尝试 {len(_MODEL_URLS)} 个地址）: {last_error}\n"
            f"请手动从以下任一地址下载并放置到 {local_path}:\n" +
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

    def detect(self, image: Image.Image) -> list[TextRegion]:
        """检测图像中的文字区域，返回按位置排序的列表。"""
        self._ensure_loaded()
        assert self._model is not None

        # PIL Image → BGR numpy array（comic-text-detector 需要 BGR）
        rgb = image.convert("RGB")
        arr = np.array(rgb)
        img_bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)

        try:
            # S2-8：局部抑制 comic_text_detector 推理过程中的 DeprecationWarning
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                _mask, _mask_refined, blk_list = self._model(img_bgr)
        # 模型推理可能抛：RuntimeError(torch 推理失败)、
        # ValueError(输入形状错误)、AttributeError(模型未加载)
        except (RuntimeError, ValueError, AttributeError) as e:
            raise DetectionError(f"检测失败: {e}") from e

        h, w = arr.shape[:2]
        regions: list[TextRegion] = []
        for blk in blk_list:
            x1, y1, x2, y2 = [int(round(float(v))) for v in blk.xyxy]
            # clamp 到图像边界
            x1 = max(0, min(x1, w))
            y1 = max(0, min(y1, h))
            x2 = max(0, min(x2, w))
            y2 = max(0, min(y2, h))
            if x2 <= x1 or y2 <= y1:
                continue
            bbox = (x1, y1, x2, y2)
            # 优先使用模型输出的 vertical 属性
            orientation = (
                ORIENTATION_VERTICAL if getattr(blk, 'vertical', False)
                else self._infer_orientation(bbox)
            )
            regions.append(TextRegion(bbox=bbox, orientation=orientation, label="text"))

        # 按从上到下、从右到左（漫画阅读顺序）排序
        regions.sort(key=lambda r: (r.bbox[1], -r.bbox[0]))
        return regions

    @staticmethod
    def _infer_orientation(bbox: tuple[int, int, int, int]) -> str:
        """根据 bbox 长宽比推断排版方向。

        高 > 宽 * 1.2 视为竖排（日文漫画气泡常为竖长形）。
        用户可在 pipeline 层用 orientation_override 强制覆盖。
        """
        x1, y1, x2, y2 = bbox
        width = x2 - x1
        height = y2 - y1
        if width <= 0:
            return ORIENTATION_HORIZONTAL
        return ORIENTATION_VERTICAL if height > width * VERTICAL_ASPECT_THRESHOLD else ORIENTATION_HORIZONTAL


def detect_image(image_path: str | Path, detector: Detector | None = None) -> list[TextRegion]:
    """便利函数：检测单张图片文件。"""
    detector = detector or Detector()
    with Image.open(image_path) as img:
        return detector.detect(img)