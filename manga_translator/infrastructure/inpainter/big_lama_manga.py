"""anime-manga-big-lama 修复后端：漫画特化 LaMa（TorchScript）。

基于 dmMaze/anime-manga-inpainting 的 big-lama 漫画特化版权重，
专为漫画线稿/网点还原优化，对漫画背景的修复效果优于通用 LaMa large。

权重格式：.pt（TorchScript JIT），需 torch 可选依赖。
权重来源：本地 .models/inpainting/anime-manga-big-lama.pt（用户手动下载）

已知限制：torch.jit.load 底层 C++ fopen 不支持非 ASCII（中文）路径，
         _get_model 检测到路径含非 ASCII 字符时自动复制到临时英文路径加载。

V1.18.2：大图分块修复逻辑由 LargeImageMixin 提供，本类仅实现 torch 推理
（_run_inference）与模型加载，与 LaMa ONNX 系列共享像素保持约束。
"""
from __future__ import annotations

import logging
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any

from PIL import Image

from ...exceptions import ConfigError
from ._large_image_mixin import LargeImageMixin
from ._onnx_utils import download_weight
from .base import BBox

logger = logging.getLogger(__name__)

# 漫画特化 big-lama 输入尺寸：支持任意尺寸，默认 1024×1024 保留更多细节
_BIG_LAMA_MANGA_INPUT_SIZE = (1024, 1024)

# V2.1.4：torch 模型懒加载锁，防止多项目并发首次加载同一模型
# torch.jit.load 底层 C++ fopen 非线程安全
_model_lock = threading.Lock()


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


class BigLamaMangaInpainter(LargeImageMixin):
    """anime-manga-big-lama 漫画特化修复后端（TorchScript，需 torch）。

    与 LaMa ONNX 系列的区别：
    - 权重格式：.pt（TorchScript JIT）vs .onnx（ONNX Runtime）
    - 训练域：漫画线稿/网点 vs 通用照片
    - 输入尺寸：1024×1024（支持任意尺寸，1024 保留更多细节）

    V1.18.2：fill / fill_many 由 LargeImageMixin 提供，与 LaMa ONNX 系列共享
    大图分块修复逻辑（小 bbox 合并 + 3 档分级 + Topaz 超分 + 像素保持约束）。
    本类仅实现 torch 模型加载与 _run_inference。

    V1.19.0：fill_many 新增 mask_paths 参数（由 LargeImageMixin 实现），
    贴回阶段使用 mask 区域（+ fill_expand_ratio 膨胀）替代完整 bbox。
    """

    name = "big_lama_manga"
    MODEL_URL = (
        "https://huggingface.co/df1412/anime-big-lama/"
        "resolve/main/anime-manga-big-lama.pt"
    )
    MODEL_FILENAME = "anime-manga-big-lama.pt"
    MODEL_SHA256 = "479D3AFDCB7ED2FD944ED4EBCC39CA45B33491F0F2E43EB1000BD623CFB41823"
    INPUT_SIZE: tuple[int, int] = _BIG_LAMA_MANGA_INPUT_SIZE

    def __init__(
        self,
        models_dir: Path,
        device: str = "auto",
        large_image_threshold: int = 1048576,
        bbox_side_threshold: int = 683,
        bbox_merge_threshold: int = 720,
        bbox_sum_threshold: int = 1400,
        topaz_exe_path: str = "",
    ):
        """初始化修复器。

        Args:
            models_dir: 模型根目录（权重存放在 models_dir/inpainting/ 下）
            device: "auto" | "cuda" | "cpu"
            large_image_threshold: V1.18.2 整图/分块切换阈值（原图总像素）。
            bbox_side_threshold: bbox 长宽均 ≤ 此值时中心扩至 1024²（推荐 683）。
            bbox_merge_threshold: bbox 长+宽 ≤ 此值时触发小 bbox 合并。
            bbox_sum_threshold: bbox 长+宽 ≤ 此值时保比扩边；> 时缩放+Topaz 超分。
            topaz_exe_path: Topaz Gigapixel AI 可执行文件路径（档 3 超分用）。
        """
        self._models_dir = Path(models_dir) / "inpainting"
        self._device = device
        self._large_image_threshold = large_image_threshold
        self._bbox_side_threshold = bbox_side_threshold
        self._bbox_merge_threshold = bbox_merge_threshold
        self._bbox_sum_threshold = bbox_sum_threshold
        self._topaz_exe_path = topaz_exe_path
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

        V2.1.4：加锁防止并发首次加载（双重检查锁定模式）。
        torch.jit.load 底层 C++ fopen 非线程安全，多项目并发加载会触发竞争。
        """
        if self._model is None:
            with _model_lock:
                if self._model is None:  # double-check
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

    def _run_inference(self, img_padded: Image.Image, mask_padded: Image.Image) -> Any:
        """torch 推理：输入 image + mask（INPUT_SIZE 尺寸），返回 uint8 ndarray (H,W,3)。

        forward 签名：(image (1,3,H,W), mask (1,1,H,W)) -> Tensor (1,3,H,W)，
        输入归一化到 [0,1]，输出反归一化到 [0,255] uint8。
        """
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

        # result shape: (1, 3, H, W) → (H, W, 3)
        return (result[0].cpu().numpy().transpose(1, 2, 0) * 255.0).clip(0, 255).astype(np.uint8)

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
