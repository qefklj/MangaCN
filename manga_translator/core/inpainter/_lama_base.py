"""LaMa 系列 ONNX 修复后端共享基类。

lama_mpe 与 lama_large 仅权重不同，推理流程完全一致，故提取共享基类
避免代码重复。子类只需覆盖 name / MODEL_URL / MODEL_FILENAME / MODEL_SHA256。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from PIL import Image

from ._onnx_utils import (
    DEFAULT_INPUT_SIZE,
    build_mask,
    composite_inpaint,
    create_onnx_session,
    download_weight,
    pick_onnx_providers,
    resize_with_pad,
    restore_from_pad,
)
from .base import BBox, clamp_bbox, expand_bbox

logger = logging.getLogger(__name__)


class _OnnxLaMaInpainter:
    """LaMa 系列 ONNX 修复后端基类。

    子类需覆盖：
        name: 后端名称（如 "lama_mpe" / "lama_large"）
        MODEL_URL: 权重下载 URL
        MODEL_FILENAME: 权重文件名（如 "lama_mpe.onnx"）
        MODEL_SHA256: 可选 SHA256 校验值（None 表示不校验）

    推理流程：
        1. RGB 转换 + 复制（不改原图）
        2. clamp_bbox + expand_bbox(0.1)（10% 上下文扩边）
        3. 构造二值 mask（bbox 区域白）
        4. resize_with_pad 到 INPUT_SIZE（默认 1024×1024）
        5. ONNX 推理：输入 {image, mask}，输出修复图
        6. restore_from_pad 还原原尺寸
        7. composite_inpaint 仅替换 bbox 区域，其他保留原图
    """

    # 子类必须覆盖以下类属性
    name: str = "lama_base"
    MODEL_URL: str = ""
    MODEL_FILENAME: str = ""
    MODEL_SHA256: str | None = None
    INPUT_SIZE: tuple[int, int] = DEFAULT_INPUT_SIZE

    def __init__(self, models_dir: Path, device: str = "auto"):
        """初始化修复器。

        Args:
            models_dir: 模型根目录（实际权重存放在 models_dir/inpainting/ 下）
            device: "auto" | "cuda" | "cpu"
        """
        self._models_dir = Path(models_dir) / "inpainting"
        self._device = device
        self._session: Any = None  # 懒加载

    def _ensure_model(self) -> Path:
        """检查权重是否存在，不存在则下载。返回权重路径。"""
        dest = self._models_dir / self.MODEL_FILENAME
        if not dest.exists():
            download_weight(self.MODEL_URL, dest, sha256=self.MODEL_SHA256)
        return dest

    def _get_session(self):
        """懒加载 ONNX 会话。首次调用时下载权重并创建会话。"""
        if self._session is None:
            model_path = self._ensure_model()
            providers = pick_onnx_providers(self._device)
            self._session = create_onnx_session(model_path, providers)
        return self._session

    def fill(self, image: Image.Image, bbox: BBox) -> Image.Image:
        """对 image 中 bbox 区域执行 LaMa 修复，返回新图像。"""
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
        # mask 需同步缩放：先转 RGB 复用 resize_with_pad，再转回 L
        mask_padded, _ = resize_with_pad(mask.convert("RGB"), self.INPUT_SIZE)
        mask_padded = mask_padded.convert("L")

        # 5. ONNX 推理
        import numpy as np

        session = self._get_session()
        inputs = session.get_inputs()
        # LaMa 输入顺序：image (N,3,H,W) + mask (N,1,H,W)，均归一化到 [0,1]
        img_arr = np.array(img_padded, dtype=np.float32) / 255.0
        mask_arr = np.array(mask_padded, dtype=np.float32) / 255.0
        feed = {
            inputs[0].name: img_arr.transpose(2, 0, 1)[None, ...],  # (1,3,H,W)
            inputs[1].name: mask_arr[None, None, ...],  # (1,1,H,W)
        }
        result = session.run(None, feed)[0]

        # 6. 后处理：反归一化 + 还原原尺寸
        # result shape: (1, 3, H, W) → (H, W, 3)
        result_arr = (result[0].transpose(1, 2, 0) * 255.0).clip(0, 255).astype(np.uint8)
        inpainted = Image.fromarray(result_arr, "RGB")
        restored = restore_from_pad(inpainted, pad_info)

        # 7. 仅替换 expanded bbox 区域，其他保留原图
        return composite_inpaint(img, restored, expanded)

    def close(self) -> None:
        """释放 ONNX 会话。"""
        self._session = None
