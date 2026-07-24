"""anime-manga-big-lama 修复后端：漫画特化 LaMa（TorchScript）。

基于 dmMaze/anime-manga-inpainting 的 big-lama 漫画特化版权重，
专为漫画线稿/网点还原优化，对漫画背景的修复效果优于通用 LaMa large。

权重格式：.pt（TorchScript JIT），需 torch 可选依赖。
权重来源：本地 .models/inpainting/anime-manga-big-lama.pt（用户手动下载）

已知限制：torch.jit.load 底层 C++ fopen 不支持非 ASCII（中文）路径，
         _get_model 检测到路径含非 ASCII 字符时自动复制到临时英文路径加载。
"""
from __future__ import annotations

import logging
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image

from ...exceptions import ConfigError
from ._onnx_utils import (
    DEFAULT_INPUT_SIZE,
    build_mask,
    build_multi_mask,
    composite_inpaint,
    download_weight,
    resize_with_pad,
    restore_from_pad,
)
from .base import BBox, clamp_bbox, expand_bbox

logger = logging.getLogger(__name__)

# 漫画特化 big-lama 输入尺寸：支持任意尺寸，默认 1024×1024 保留更多细节
_BIG_LAMA_MANGA_INPUT_SIZE = (1024, 1024)


def _is_ascii_path(path: Path) -> bool:
    """检查路径是否仅含 ASCII 字符。

    torch.jit.load 底层 C++ fopen 对非 ASCII（中文）路径报 errno 2，
    需检测后复制到临时英文路径加载。
    """
    try:
        str(path).encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


class BigLamaMangaInpainter:
    """anime-manga-big-lama 漫画特化修复后端（TorchScript，需 torch）。

    与 LaMa ONNX 系列的区别：
    - 权重格式：.pt（TorchScript JIT）vs .onnx（ONNX Runtime）
    - 训练域：漫画线稿/网点 vs 通用照片
    - 输入尺寸：1024×1024（支持任意尺寸，1024 保留更多细节）

    与 manga_inpaintor 的区别：
    - 模型：big-lama 漫画特化 vs erika/manga_inpaintor
    - forward 签名一致：(image, mask) -> Tensor，mask 阈值 0.5
    """

    name = "big_lama_manga"
    MODEL_URL = (
        "https://huggingface.co/dmMaze/anime-manga-inpainting/"
        "resolve/main/anime-manga-big-lama.pt"
    )
    MODEL_FILENAME = "anime-manga-big-lama.pt"
    MODEL_SHA256: str | None = None
    INPUT_SIZE: tuple[int, int] = _BIG_LAMA_MANGA_INPUT_SIZE

    def __init__(self, models_dir: Path, device: str = "auto", expand_ratio: float = 0.03):
        """初始化修复器。

        Args:
            models_dir: 模型根目录（权重存放在 models_dir/inpainting/ 下）
            device: "auto" | "cuda" | "cpu"
            expand_ratio: bbox 向外扩展比例（提供上下文，与 LaMa ONNX 系列保持一致）。
                big_lama_manga 输入尺寸 1024 已足够大，默认 0.03 即可。
        """
        self._models_dir = Path(models_dir) / "inpainting"
        self._device = device
        self._expand_ratio = expand_ratio
        self._model: Any = None  # 懒加载 torch.jit.ScriptModule
        # 临时英文路径副本（非 ASCII 路径时使用，close 时清理）
        self._tmp_model_path: Path | None = None

    def _check_torch_available(self) -> None:
        """检查 torch 是否安装。未安装时抛 ConfigError。"""
        try:
            import torch  # noqa: F401
        except ImportError as e:
            raise ConfigError(
                "big_lama_manga 后端需要 torch。请安装：pip install manga-translator[manga]"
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
                "torch 仅 CPU 可用，big_lama_manga 推理速度较慢（单图 10-30 秒）。"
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
        """懒加载 torch.jit.ScriptModule。首次调用时下载权重并加载。

        torch.jit.load 底层 C++ fopen 不支持非 ASCII（中文）路径，会报 errno 2。
        检测到路径含非 ASCII 字符时，复制到系统临时目录下的英文路径文件加载，
        close() 时清理临时文件。
        """
        if self._model is None:
            self._check_torch_available()
            import torch

            model_path = self._ensure_model()
            load_path = model_path

            # 非 ASCII 路径处理：复制到临时英文路径
            if not _is_ascii_path(model_path):
                tmp_dir = Path(tempfile.gettempdir()) / "manga_translator_models"
                tmp_dir.mkdir(parents=True, exist_ok=True)
                tmp_path = tmp_dir / self.MODEL_FILENAME
                if not tmp_path.exists() or tmp_path.stat().st_size != model_path.stat().st_size:
                    shutil.copy(model_path, tmp_path)
                    logger.debug("模型路径含非 ASCII 字符，已复制到临时路径加载: %s", tmp_path)
                load_path = tmp_path
                self._tmp_model_path = tmp_path

            device = self._resolve_device()
            logger.info("加载 big_lama_manga 模型 (device=%s)", device)
            self._model = torch.jit.load(str(load_path), map_location=device).eval()
        return self._model

    def fill(self, image: Image.Image, bbox: BBox) -> Image.Image:
        """对 image 中 bbox 区域执行 big_lama_manga 修复，返回新图像。"""
        # 1. RGB 转换 + 复制（避免修改原图）
        img = image.convert("RGB").copy()
        w, h = img.size

        # 2. clamp + 向外扩展（V1.17.8：比例可配置，默认 0.03）
        clamped = clamp_bbox(bbox, w, h)
        expanded = expand_bbox(clamped, self._expand_ratio, w, h) if self._expand_ratio > 0 else clamped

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

    def fill_many(self, image: Image.Image, bboxes: list[BBox]) -> Image.Image:
        """V1.17.10：整图单次推理修复多个 bbox。

        合并所有 bbox 为单个 mask，单次 torch 推理修复整图，
        避免多块图逐块推理的性能开销（5 块图从 5 次推理降到 1 次）。
        bboxes 为空时返回原图 RGB 副本。
        """
        img = image.convert("RGB").copy()
        if not bboxes:
            return img
        w, h = img.size

        # 1. 所有 bbox clamp + expand
        expanded_list = []
        for bbox in bboxes:
            clamped = clamp_bbox(bbox, w, h)
            if self._expand_ratio > 0:
                expanded = expand_bbox(clamped, self._expand_ratio, w, h)
            else:
                expanded = clamped
            expanded_list.append(expanded)

        # 2. 合并为单个 mask
        mask = build_multi_mask(w, h, expanded_list)

        # 3. 等比缩放 image + mask 到模型输入尺寸
        img_padded, pad_info = resize_with_pad(img, self.INPUT_SIZE)
        mask_padded, _ = resize_with_pad(mask.convert("RGB"), self.INPUT_SIZE)
        mask_padded = mask_padded.convert("L")

        # 4. 单次 torch 推理
        import numpy as np
        import torch

        model = self._get_model()
        device = next(model.parameters()).device
        img_arr = np.array(img_padded, dtype=np.float32) / 255.0
        img_tensor = torch.from_numpy(img_arr.transpose(2, 0, 1))[None, ...].to(device)
        mask_arr = np.array(mask_padded, dtype=np.float32) / 255.0
        mask_tensor = torch.from_numpy(mask_arr)[None, None, ...].to(device)

        with torch.no_grad():
            result = model(img_tensor, mask_tensor)

        # 5. 反归一化 + 还原原尺寸
        result_arr = (result[0].cpu().numpy().transpose(1, 2, 0) * 255.0).clip(0, 255).astype(np.uint8)
        inpainted = Image.fromarray(result_arr, "RGB")
        restored = restore_from_pad(inpainted, pad_info)

        # 6. 仅替换各 expanded bbox 区域，其他保留原图
        result_img = img
        for expanded in expanded_list:
            result_img = composite_inpaint(result_img, restored, expanded)
        return result_img

    def close(self) -> None:
        """释放模型并清理临时文件。"""
        # torch.jit.ScriptModule 无显式释放方法，置 None 让 GC 回收
        self._model = None
        # 清理非 ASCII 路径时复制的临时文件
        if self._tmp_model_path is not None and self._tmp_model_path.exists():
            try:
                self._tmp_model_path.unlink()
            except OSError:
                pass
            self._tmp_model_path = None
