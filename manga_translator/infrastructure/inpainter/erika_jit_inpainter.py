"""erika/manga_inpaintor 修复后端：漫画线稿/网点还原（torch 可选）。

此后端使用 PyTorch JIT 加载 .jit 权重，对漫画线稿与网点还原效果好。
torch 为可选依赖，未安装时抛 ConfigError 提示 pip install manga-translator[manga]。

权重来源：HuggingFace dmpai/manga_inpaintor
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from PIL import Image

from ...exceptions import ConfigError
from ._onnx_utils import (
    DEFAULT_INPUT_SIZE,
    build_mask,
    composite_inpaint,
    download_weight,
    resize_with_pad,
    restore_from_pad,
)
from .base import BBox, clamp_bbox, expand_bbox

logger = logging.getLogger(__name__)

# manga_inpaintor 常用输入尺寸
_MANGA_INPUT_SIZE = (512, 512)


class MangaInpainter:
    """erika/manga_inpaintor 修复后端（漫画专用，需 torch 可选依赖）。

    与 LaMa 系列的区别：
    - 权重格式：.jit（PyTorch JIT）vs .onnx（ONNX Runtime）
    - 输入尺寸：512×512 vs 1024×1024
    - 推理引擎：torch vs onnxruntime
    - 适用场景：漫画线稿/网点还原 vs 文字擦除
    """

    name = "manga"
    MODEL_URL = (
        "https://huggingface.co/dmpai/manga_inpaintor/"
        "resolve/main/inpaintor.jit"
    )
    MODEL_FILENAME = "manga_inpaintor.jit"
    MODEL_SHA256: str | None = None
    INPUT_SIZE: tuple[int, int] = _MANGA_INPUT_SIZE

    def __init__(self, models_dir: Path, device: str = "auto"):
        """初始化修复器。

        Args:
            models_dir: 模型根目录（权重存放在 models_dir/inpainting/ 下）
            device: "auto" | "cuda" | "cpu"
        """
        self._models_dir = Path(models_dir) / "inpainting"
        self._device = device
        self._model: Any = None  # 懒加载 torch.jit.ScriptModule

    def _check_torch_available(self) -> None:
        """检查 torch 是否安装。未安装时抛 ConfigError。"""
        try:
            import torch  # noqa: F401
        except ImportError as e:
            raise ConfigError(
                "manga 后端需要 torch。请安装：pip install manga-translator[manga]"
            ) from e

    def _resolve_device(self) -> str:
        """根据 device 参数与可用硬件解析实际推理设备。"""
        import torch

        if self._device == "cpu":
            return "cpu"
        # auto / cuda：CUDA 可用则用，否则回退 CPU
        if self._device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError(
                "强制要求 CUDA 但 torch.cuda.is_available() 为 False。"
                "请确认 CUDA 环境或改用 --device auto/cpu。"
            )
        if self._device == "auto" and not torch.cuda.is_available():
            logger.warning(
                "torch 仅 CPU 可用，manga 推理速度较慢（单图 10-30 秒）。"
                "如需加速请安装 CUDA 版 torch。"
            )
            return "cpu"
        return "cuda"

    def _ensure_model(self) -> Path:
        """检查权重是否存在，不存在则下载。返回权重路径。"""
        dest = self._models_dir / self.MODEL_FILENAME
        if not dest.exists():
            download_weight(self.MODEL_URL, dest, sha256=self.MODEL_SHA256)
        return dest

    def _get_model(self):
        """懒加载 torch.jit.ScriptModule。首次调用时下载权重并加载。"""
        if self._model is None:
            self._check_torch_available()
            import torch

            model_path = self._ensure_model()
            device = self._resolve_device()
            logger.info("加载 manga_inpaintor 模型: %s (device=%s)", model_path, device)
            self._model = torch.jit.load(str(model_path), map_location=device).eval()
        return self._model

    def fill(self, image: Image.Image, bbox: BBox, mask=None) -> Image.Image:
        """对 image 中 bbox 区域执行 manga_inpaintor 修复，返回新图像。"""
        # 1. RGB 转换 + 复制（避免修改原图）
        img = image.convert("RGB").copy()
        w, h = img.size

        # 2. clamp + 向外扩展 10% 作为上下文
        clamped = clamp_bbox(bbox, w, h)
        expanded = expand_bbox(clamped, 0.1, w, h)

        # 3. 构造 mask：bbox 区域白（255），其余黑（0）
        mask = build_mask(w, h, expanded)

        # 4. 等比缩放 image + mask 到模型输入尺寸
        img_padded, pad_info = resize_with_pad(img, self.INPUT_SIZE)
        mask_padded, _ = resize_with_pad(mask.convert("RGB"), self.INPUT_SIZE)
        mask_padded = mask_padded.convert("L")

        # 5. torch 推理
        import numpy as np
        import torch

        model = self._get_model()
        device = next(model.parameters()).device

        # image (1,3,H,W) float32 [0,1]
        img_arr = np.array(img_padded, dtype=np.float32) / 255.0
        img_tensor = torch.from_numpy(img_arr.transpose(2, 0, 1))[None, ...].to(device)
        # mask (1,1,H,W) float32 [0,1]
        mask_arr = np.array(mask_padded, dtype=np.float32) / 255.0
        mask_tensor = torch.from_numpy(mask_arr)[None, None, ...].to(device)

        with torch.no_grad():
            result = model(img_tensor, mask_tensor)

        # 6. 后处理：反归一化 + 还原原尺寸
        # result shape: (1, 3, H, W) → (H, W, 3)
        result_arr = (result[0].cpu().numpy().transpose(1, 2, 0) * 255.0).clip(0, 255).astype(np.uint8)
        inpainted = Image.fromarray(result_arr, "RGB")
        restored = restore_from_pad(inpainted, pad_info)

        # 7. 仅替换 expanded bbox 区域，其他保留原图
        return composite_inpaint(img, restored, expanded)

    def close(self) -> None:
        """释放模型。"""
        # torch.jit.ScriptModule 无显式释放方法，置 None 让 GC 回收
        self._model = None
