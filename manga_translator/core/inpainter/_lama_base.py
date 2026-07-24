"""LaMa 系列 ONNX 修复后端共享基类。

lama_mpe 与 lama_large 仅权重不同，推理流程完全一致，故提取共享基类
避免代码重复。子类只需覆盖 name / MODEL_URL / MODEL_FILENAME / MODEL_SHA256。

V1.17.10：新增 fill_many 整图单次推理，多 bbox 合并为单个 mask，
避免多块图逐块推理的性能开销。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from PIL import Image

from ._onnx_utils import (
    DEFAULT_INPUT_SIZE,
    build_mask,
    build_multi_mask,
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

    V1.17.10 fill_many 流程：
        1. RGB 转换 + 复制
        2. 所有 bbox clamp + expand 后合并为单个 mask
        3. 单次 ONNX 推理修复整图
        4. 仅替换各 bbox 区域，其他保留原图
    """

    # 子类必须覆盖以下类属性
    name: str = "lama_base"
    MODEL_URL: str = ""
    MODEL_FILENAME: str = ""
    MODEL_SHA256: str | None = None
    INPUT_SIZE: tuple[int, int] = DEFAULT_INPUT_SIZE

    def __init__(self, models_dir: Path, device: str = "auto", expand_ratio: float = 0.03):
        """初始化修复器。

        Args:
            models_dir: 模型根目录（实际权重存放在 models_dir/inpainting/ 下）
            device: "auto" | "cuda" | "cpu"
            expand_ratio: V1.17.8 bbox 向外扩展比例（提供上下文）。
                默认 0.03（3%），原 0.1（10%）导致修复区域过大。0 表示不扩展。
        """
        self._models_dir = Path(models_dir) / "inpainting"
        self._device = device
        self._expand_ratio = expand_ratio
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

    def _expand_bboxes(self, bboxes: list[BBox], w: int, h: int) -> list[BBox]:
        """clamp + expand 多个 bbox，返回扩展后的列表。"""
        expanded_list = []
        for bbox in bboxes:
            clamped = clamp_bbox(bbox, w, h)
            if self._expand_ratio > 0:
                expanded = expand_bbox(clamped, self._expand_ratio, w, h)
            else:
                expanded = clamped
            expanded_list.append(expanded)
        return expanded_list

    def fill(self, image: Image.Image, bbox: BBox) -> Image.Image:
        """对 image 中 bbox 区域执行 LaMa 修复，返回新图像。"""
        # 1. RGB 转换 + 复制（避免修改原图）
        img = image.convert("RGB").copy()
        w, h = img.size

        # 2. clamp + 向外扩展作为上下文（V1.17.8：比例可配置，默认 0.03）
        clamped = clamp_bbox(bbox, w, h)
        expanded = expand_bbox(clamped, self._expand_ratio, w, h) if self._expand_ratio > 0 else clamped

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

    def fill_many(self, image: Image.Image, bboxes: list[BBox]) -> Image.Image:
        """V1.17.10：整图单次推理修复多个 bbox。

        合并所有 bbox 为单个 mask，单次 ONNX 推理修复整图，
        避免多块图逐块推理的性能开销（5 块图从 5 次推理降到 1 次）。
        bboxes 为空时返回原图 RGB 副本。
        """
        img = image.convert("RGB").copy()
        if not bboxes:
            return img
        w, h = img.size

        # 1. 所有 bbox clamp + expand
        expanded_list = self._expand_bboxes(bboxes, w, h)

        # 2. 合并为单个 mask
        mask = build_multi_mask(w, h, expanded_list)

        # 3. 等比缩放 image + mask 到模型输入尺寸
        img_padded, pad_info = resize_with_pad(img, self.INPUT_SIZE)
        mask_padded, _ = resize_with_pad(mask.convert("RGB"), self.INPUT_SIZE)
        mask_padded = mask_padded.convert("L")

        # 4. 单次 ONNX 推理
        import numpy as np

        session = self._get_session()
        inputs = session.get_inputs()
        img_arr = np.array(img_padded, dtype=np.float32) / 255.0
        mask_arr = np.array(mask_padded, dtype=np.float32) / 255.0
        feed = {
            inputs[0].name: img_arr.transpose(2, 0, 1)[None, ...],
            inputs[1].name: mask_arr[None, None, ...],
        }
        result = session.run(None, feed)[0]

        # 5. 反归一化 + 还原原尺寸
        result_arr = (result[0].transpose(1, 2, 0) * 255.0).clip(0, 255).astype(np.uint8)
        inpainted = Image.fromarray(result_arr, "RGB")
        restored = restore_from_pad(inpainted, pad_info)

        # 6. 仅替换各 expanded bbox 区域，其他保留原图
        # 逐块 composite 确保非文字区域像素级不变
        result_img = img
        for expanded in expanded_list:
            result_img = composite_inpaint(result_img, restored, expanded)
        return result_img

    def close(self) -> None:
        """释放 ONNX 会话。"""
        self._session = None
