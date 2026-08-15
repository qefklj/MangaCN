"""LaMa 系列 ONNX 修复后端共享基类。

lama_mpe 与 lama_large 仅权重不同，推理流程完全一致，故提取共享基类
避免代码重复。子类只需覆盖 name / MODEL_URL / MODEL_FILENAME / MODEL_SHA256。

V1.17.10：新增 fill_many 整图单次推理，多 bbox 合并为单个 mask，
避免多块图逐块推理的性能开销。
V1.18.2：大图（总像素 > lama_large_image_threshold）采用 bbox 为单位的分块修复，
避免整图缩放导致的信息损失。小 bbox 合并 + 3 档分级 + 档 3 Topaz 超分。
分块调度逻辑由 LargeImageMixin 提供，本类仅实现 ONNX 推理（_run_inference）。
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

from PIL import Image

from ._large_image_mixin import LargeImageMixin
from ._onnx_utils import (
    DEFAULT_INPUT_SIZE,
    create_onnx_session,
    download_weight,
    pick_onnx_providers,
)
from .base import BBox

logger = logging.getLogger(__name__)

# V2.1.4：ONNX 会话懒加载锁，防止多项目并发首次加载同一模型
# onnxruntime.InferenceSession.run() 本身线程安全，但会话创建不是
_session_lock = threading.Lock()


class _OnnxLaMaInpainter(LargeImageMixin):
    """LaMa 系列 ONNX 修复后端基类。

    子类需覆盖：
        name: 后端名称（如 "lama_mpe" / "lama_large"）
        MODEL_URL: 权重下载 URL
        MODEL_FILENAME: 权重文件名（如 "lama_mpe.onnx"）
        MODEL_SHA256: 可选 SHA256 校验值（None 表示不校验）

    推理流程（fill / fill_many 由 LargeImageMixin 提供）：
        1. RGB 转换 + 复制（不改原图）
        2. clamp_bbox（V1.18.5 移除 _expand_ratio 推理扩边，
           改由 V1.18.2 档位算法自动决定上下文）
        3. 构造二值 mask（bbox 区域白）
        4. resize_with_pad 到 INPUT_SIZE（默认 1024×1024）
        5. ONNX 推理：输入 {image, mask}，输出修复图
        6. restore_from_pad 还原原尺寸
        7. composite_inpaint 仅替换 bbox 区域，其他保留原图

    大图（V1.18.2）：原图总像素 > large_image_threshold 时走分块修复，
    详见 LargeImageMixin._fill_tiled。

    V1.19.0：fill_many 新增 mask_paths 参数（由 LargeImageMixin 实现），
    贴回阶段使用 mask 区域（+ fill_expand_ratio 膨胀）替代完整 bbox。
    """

    # 子类必须覆盖以下类属性
    name: str = "lama_base"
    MODEL_URL: str = ""
    MODEL_FILENAME: str = ""
    MODEL_SHA256: str | None = None
    INPUT_SIZE: tuple[int, int] = DEFAULT_INPUT_SIZE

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
            models_dir: 模型根目录（实际权重存放在 models_dir/inpainting/ 下）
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
        self._session: Any = None  # 懒加载

    def _ensure_model(self) -> Path:
        """检查权重是否存在，不存在则下载。返回权重路径。"""
        dest = self._models_dir / self.MODEL_FILENAME
        if not dest.exists():
            download_weight(self.MODEL_URL, dest, sha256=self.MODEL_SHA256)
        return dest

    def _get_session(self):
        """懒加载 ONNX 会话。首次调用时下载权重并创建会话。

        V2.1.4：加锁防止并发首次加载（双重检查锁定模式）。
        onnxruntime.InferenceSession.run() 本身线程安全，多项目可并发推理同一 session；
        但会话创建（含权重下载）非线程安全，需锁保护。
        """
        if self._session is None:
            with _session_lock:
                if self._session is None:  # double-check
                    model_path = self._ensure_model()
                    providers = pick_onnx_providers(self._device)
                    self._session = create_onnx_session(model_path, providers)
        return self._session

    def _run_inference(self, img_padded: Image.Image, mask_padded: Image.Image) -> Any:
        """ONNX 推理：输入 image + mask（INPUT_SIZE 尺寸），返回 uint8 ndarray (H,W,3)。

        LaMa 输入顺序：image (N,3,H,W) + mask (N,1,H,W)，均归一化到 [0,1]。
        """
        import numpy as np

        session = self._get_session()
        inputs = session.get_inputs()
        img_arr = np.array(img_padded, dtype=np.float32) / 255.0
        mask_arr = np.array(mask_padded, dtype=np.float32) / 255.0
        feed = {
            inputs[0].name: img_arr.transpose(2, 0, 1)[None, ...],  # (1,3,H,W)
            inputs[1].name: mask_arr[None, None, ...],  # (1,1,H,W)
        }
        result = session.run(None, feed)[0]
        # result shape: (1, 3, H, W) → (H, W, 3)
        return (result[0].transpose(1, 2, 0) * 255.0).clip(0, 255).astype(np.uint8)

    def close(self) -> None:
        """释放 ONNX 会话。"""
        self._session = None
