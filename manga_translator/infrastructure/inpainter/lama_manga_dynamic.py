"""LaMa manga dynamic ONNX 修复后端：动态输入尺寸，漫画特化（~197MB）。

与 lama_manga（固定 512×512）的区别：
- 支持动态输入尺寸，无需 padding/缩放，消除 padding 伪影
- 以原图分辨率直接推理，保留更多细节
- 推理引擎：ONNX Runtime（与 lama_mpe / lama_large 一致）

权重来源：本地 .models/inpainting/lama-manga-dynamic.onnx（用户手动下载）

设计说明：
本后端不继承 LargeImageMixin / _OnnxLaMaInpainter，因为动态输入
无需 resize_with_pad 流程。fill / fill_many 直接以原图分辨率送入模型，
减少缩放引入的信息损失。
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw

from ._onnx_utils import (
    build_mask,
    build_multi_mask,
    create_onnx_session,
    download_weight,
    pick_onnx_providers,
)
from .base import (
    BBox,
    InpainterBackend,
    clamp_bbox,
    compute_total_dilate_px,
    expand_bbox,
    load_and_dilate_mask,
    mask_to_fill_bbox,
)

logger = logging.getLogger(__name__)

# V2.1.4：ONNX 会话懒加载锁
_session_lock = threading.Lock()


class LaMaMangaDynamicInpainter:
    """LaMa manga dynamic 修复后端（动态输入 ONNX，漫画特化）。

    与固定尺寸 LaMa 后端的区别：
    - 无 resize_with_pad：直接以原图分辨率推理
    - 无大图分块逻辑：动态模型可处理任意尺寸，无需分块
    - 小图（总像素 ≤ large_image_threshold）整图单次推理
    - 大图仍走分块（_fill_tiled），避免超大图 OOM
    """

    name = "lama_manga_dynamic"
    MODEL_URL = ""
    MODEL_FILENAME = "lama-manga-dynamic.onnx"
    MODEL_SHA256 = "DE31FFA5BA26916B8EA35319F6C12151FF9654D4261BCCF0583A69BB095315F9"

    def __init__(
        self,
        models_dir: Path,
        device: str = "auto",
        large_image_threshold: int = 1048576,
        **kwargs,
    ):
        """初始化修复器。

        Args:
            models_dir: 模型根目录（权重存放在 models_dir/inpainting/ 下）
            device: "auto" | "cuda" | "cpu"
            large_image_threshold: 整图/分块切换阈值（原图总像素）。
        """
        self._models_dir = Path(models_dir) / "inpainting"
        self._device = device
        self._large_image_threshold = large_image_threshold
        self._session: Any = None  # 懒加载

    def _ensure_model(self) -> Path:
        """检查权重是否存在。返回权重路径。"""
        dest = self._models_dir / self.MODEL_FILENAME
        if not dest.exists():
            logger.error(
                "权重文件不存在: %s。请手动下载后放入该目录。", dest,
            )
            raise FileNotFoundError(
                f"lama_manga_dynamic 权重不存在: {dest}",
            )
        return dest

    def _get_session(self):
        """懒加载 ONNX 会话。"""
        if self._session is None:
            with _session_lock:
                if self._session is None:
                    model_path = self._ensure_model()
                    providers = pick_onnx_providers(self._device)
                    self._session = create_onnx_session(model_path, providers)
        return self._session

    def _run_inference(self, img: Image.Image, mask: Image.Image) -> Image.Image:
        """ONNX 推理：输入 image + mask（任意尺寸），返回修复后 RGB 图像。

        forward 签名：(image (1,3,H,W), mask (1,1,H,W)) -> (1,3,H,W)，
        输入归一化到 [0,1]，输出反归一化到 [0,255] uint8。
        输出尺寸与输入一致（动态模型保持分辨率）。
        """
        import numpy as np

        session = self._get_session()
        inputs = session.get_inputs()

        img_arr = np.array(img.convert("RGB"), dtype=np.float32) / 255.0
        mask_arr = np.array(mask.convert("L"), dtype=np.float32) / 255.0

        feed = {
            inputs[0].name: img_arr.transpose(2, 0, 1)[None, ...],  # (1,3,H,W)
            inputs[1].name: mask_arr[None, None, ...],  # (1,1,H,W)
        }
        result = session.run(None, feed)[0]
        # result shape: (1, 3, H, W) → (H, W, 3)
        result_arr = (result[0].transpose(1, 2, 0) * 255.0).clip(0, 255).astype(np.uint8)
        return Image.fromarray(result_arr, "RGB")

    def fill(self, image: Image.Image, bbox: BBox, mask=None) -> Image.Image:
        """对 image 中 bbox 区域执行修复，返回新图像。

        与固定尺寸 LaMa 的区别：
        - 无 resize_with_pad：直接以原图分辨率推理
        - 输出与输入尺寸一致，无需 restore_from_pad
        """
        img = image.convert("RGB").copy()
        w, h = img.size
        clamped = clamp_bbox(bbox, w, h)

        mask = build_mask(w, h, clamped)
        inpainted = self._run_inference(img, mask)

        # 仅替换 bbox 区域
        from ._onnx_utils import composite_inpaint

        return composite_inpaint(img, inpainted, clamped)

    def fill_many(
        self,
        image: Image.Image,
        bboxes: list[BBox],
        fill_expand_ratio: float = 0.0,
        mask_paths: list[str | None] | None = None,
        mask_dilate_px: int = 0,
    ) -> Image.Image:
        """修复 image 中多个 bbox 指定的区域。

        总像素 ≤ large_image_threshold：整图单次推理（动态模型，无需缩放）。
        总像素 > large_image_threshold：分块修复（避免 OOM）。
        bboxes 为空时返回原图 RGB 副本。
        """
        img = image.convert("RGB").copy()
        if not bboxes:
            return img
        w, h = img.size
        if w * h <= self._large_image_threshold:
            return self._fill_full_image(
                img, bboxes, fill_expand_ratio, mask_paths, mask_dilate_px,
            )
        return self._fill_tiled(
            img, bboxes, fill_expand_ratio, mask_paths, mask_dilate_px,
        )

    def _fill_full_image(
        self,
        img: Image.Image,
        bboxes: list[BBox],
        fill_expand_ratio: float = 0.0,
        mask_paths: list[str | None] | None = None,
        mask_dilate_px: int = 0,
    ) -> Image.Image:
        """整图单次推理：合并所有 bbox 为单 mask，单次推理。

        与 LargeImageMixin 的区别：
        - 无 resize_with_pad 流程
        - 直接以原图分辨率送入动态模型
        """
        w, h = img.size
        clamped_list = [clamp_bbox(b, w, h) for b in bboxes]
        mask = build_multi_mask(w, h, clamped_list)

        inpainted = self._run_inference(img, mask)

        # 按 mask 形状（膨胀+扩边）贴回
        combined_mask = Image.new("L", (w, h), 0)
        has_any = False
        draw = ImageDraw.Draw(combined_mask)
        for i, clamped in enumerate(clamped_list):
            mask_path = mask_paths[i] if mask_paths and i < len(mask_paths) else None
            total_dilate = compute_total_dilate_px(
                mask_dilate_px, fill_expand_ratio, clamped,
            )
            block_mask = load_and_dilate_mask(mask_path, total_dilate, w, h)
            if block_mask is not None:
                combined_mask = ImageChops.lighter(combined_mask, block_mask)
                has_any = True
            else:
                if mask_path is not None:
                    paste_bbox = mask_to_fill_bbox(
                        mask_path, clamped, fill_expand_ratio, w, h,
                    )
                elif fill_expand_ratio > 0:
                    paste_bbox = expand_bbox(clamped, fill_expand_ratio, w, h)
                else:
                    paste_bbox = clamped
                x1, y1, x2, y2 = paste_bbox
                if x2 > x1 and y2 > y1:
                    draw.rectangle([x1, y1, x2 - 1, y2 - 1], fill=255)
                has_any = True

        if has_any:
            result_img = img.copy()
            result_img.paste(inpainted, (0, 0), combined_mask)
        else:
            result_img = img
        return result_img

    def _fill_tiled(
        self,
        img: Image.Image,
        bboxes: list[BBox],
        fill_expand_ratio: float = 0.0,
        mask_paths: list[str | None] | None = None,
        mask_dilate_px: int = 0,
    ) -> Image.Image:
        """大图分块修复：逐 bbox 独立推理，避免 OOM。

        动态模型虽可处理任意尺寸，但超大图（如 4K 以上）单次推理
        仍可能 OOM。分块策略按 bbox 为单位独立推理，逐个贴回。
        """
        w, h = img.size
        bbox_to_mask: dict[BBox, str] = {}
        if mask_paths:
            for bbox, mp in zip(bboxes, mask_paths):
                if mp is not None:
                    bbox_to_mask[bbox] = mp

        for bbox in bboxes:
            clamped = clamp_bbox(bbox, w, h)
            # 在 bbox 周围扩 10% 上下文（动态模型直接从原图 crop）
            expanded = expand_bbox(clamped, 0.1, w, h)
            crop = img.crop(expanded)

            # 构建 mask（在 crop 坐标系中）
            cx1, cy1, cx2, cy2 = expanded
            source_in_crop = (
                clamped[0] - cx1,
                clamped[1] - cy1,
                clamped[2] - cx1,
                clamped[3] - cy1,
            )
            cw, ch = crop.size
            mask = build_mask(cw, ch, source_in_crop)

            # 动态模型推理（crop 尺寸）
            inpainted = self._run_inference(crop, mask)

            # 贴回
            mask_path = bbox_to_mask.get(bbox)
            total_dilate = compute_total_dilate_px(
                mask_dilate_px, fill_expand_ratio, clamped,
            )
            block_mask = load_and_dilate_mask(mask_path, total_dilate, w, h)
            if block_mask is not None:
                mask_crop = block_mask.crop(expanded)
                img.paste(inpainted, (expanded[0], expanded[1]), mask_crop)
            else:
                img.paste(inpainted, (expanded[0], expanded[1]))

        return img

    def close(self) -> None:
        """释放 ONNX 会话。"""
        self._session = None