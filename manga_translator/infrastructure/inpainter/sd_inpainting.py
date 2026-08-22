"""Stable Diffusion 修复后端：anything-4.0 + LCM-LoRA 加速。

V2.3.5.4：脱离 LargeImageMixin，使用独立 SD 管线。
支持 canvas 级 bbox 预处理（合并、生成、mask 构建、羽化贴回）。
后续可扩展 SDXL 基础模型（修改 _SD_INPUT_SIZE 等配置即可）。

基于 Anything V4.0 inpainting 模型（SD 1.5 架构），配合 LCM-LoRA 加速推理。
相比 LaMa 系列，SD 修复能生成更丰富的背景细节（适合气泡外特效字区域），
但推理速度较慢（6 步 LCM 约 2-5 秒/块 vs LaMa 0.3-2 秒/块）。

权重格式：Diffusers 目录结构（unet/vae/text_encoder/safety_checker/...）
权重来源：本地 .models/inpainting/anything-4.0/（用户手动下载）
LCM-LoRA：.models/inpainting/lcm-lora-sdv1.5/pytorch_lora_weights.safetensors
"""
from __future__ import annotations

import logging
import math
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from ...exceptions import ConfigError
from ._onnx_utils import (
    resize_with_pad,
    restore_from_pad,
)
from ._sd_pipeline import (
    _expand_text_mask,
    build_group_masks,
    clean_bboxes,
    compute_canvas,
    compute_sd_input_size,
    compute_tiles,
    extract_canvas_image,
    feather_mask,
    merge_small_bboxes_sd,
)
from .base import (
    BBox,
    InpainterMixin,
    clamp_bbox,
)
from .color_block_detector import detect_color_block

logger = logging.getLogger(__name__)

# SD 1.5 标准输入分辨率
_SD_INPUT_SIZE = (512, 512)

# 模型路径（相对于 models_dir/inpainting/）
_SD_MODEL_SUBDIR = "anything-4.0"
_LCM_LORA_SUBDIR = "lcm-lora-sdv1.5"

# LCM-LoRA 推荐参数
_DEFAULT_NUM_STEPS = 6
_DEFAULT_GUIDANCE_SCALE = 1.5
_DEFAULT_PROMPT = "anime background, clean, no text, seamless texture"
# V2.3.11.1：SD 反向提示词默认值
_DEFAULT_NEGATIVE_PROMPT = "text, watermark, signature, logo, blurry, low quality"

# 大图/小图切换阈值（默认 1048576 = 1024×1024）
_DEFAULT_LARGE_IMAGE_THRESHOLD = 1048576

# 色块重修复参数序列（V2.3.9）：guidance × denoise 组合，默认 3×3 = 9 组
_DEFAULT_COLOR_BLOCK_GUIDANCES = (1.1, 1.5, 1.9)
_DEFAULT_COLOR_BLOCK_DENOISES = (0.6, 0.8, 1.0)

# 模型懒加载锁（diffusers pipeline 加载非线程安全）
_pipe_lock = threading.Lock()


class SDInpaintingInpainter(InpainterMixin):
    """Stable Diffusion 修复后端（anything-4.0 + LCM-LoRA）。

    独立管线，不继承 LargeImageMixin。
    fill_many() 实现 Qwen 风格的 canvas 级预处理：
        1. 清洗 bbox
        2. 小 bbox 合并
        3. 每个 group 生成独立 canvas
        4. 计算 SD 输入尺寸（非分块或分块）
        5. SD 推理
        6. 按文字 mask 羽化贴回

    fill() 保持单 bbox 修复逻辑（pad to 512² → infer → paste back）。
    """

    name = "sd_inpainting"
    INPUT_SIZE: tuple[int, int] = _SD_INPUT_SIZE

    def __init__(
        self,
        models_dir: Path,
        device: str = "auto",
        large_image_threshold: int = _DEFAULT_LARGE_IMAGE_THRESHOLD,
        bbox_side_threshold: int = 341,
        bbox_merge_threshold: int = 720,
        bbox_sum_threshold: int = 1400,
        topaz_exe_path: str = "",
        num_inference_steps: int = _DEFAULT_NUM_STEPS,
        guidance_scale: float = _DEFAULT_GUIDANCE_SCALE,
        prompt: str = _DEFAULT_PROMPT,
        negative_prompt: str = _DEFAULT_NEGATIVE_PROMPT,
        denoise: float = 0.8,
        use_lcm_lora: bool = True,
        # V2.3.8.6：SD 蒙版膨胀系数（推理蒙版与贴回蒙版统一使用）
        mask_dilate_mode: str = "ratio",
        mask_dilate_ratio: float = 0.015,
        mask_dilate_px: int = 27,
        # V2.3.9：SD 色块检测与重修复配置
        color_block_detect: bool = True,
        color_block_guidances: list[float] | None = None,
        color_block_denoises: list[float] | None = None,
        color_block_grad_threshold: float = 10.0,
        color_block_area_ratio: float = 0.7,
        color_block_min_side: int = 32,
    ):
        """初始化 SD 修复后端。

        Args:
            models_dir: 模型根目录（权重存放在 models_dir/inpainting/ 下）
            device: "auto" | "cuda" | "cpu"
            large_image_threshold: 整图/分块切换阈值（原图总像素）。
            bbox_side_threshold: 保留参数，SD 管线不使用（与 LargeImageMixin 接口兼容）。
            bbox_merge_threshold: 保留参数，SD 管线不使用。
            bbox_sum_threshold: 保留参数，SD 管线不使用。
            topaz_exe_path: 保留参数，SD 管线不使用。
            num_inference_steps: LCM 推理步数（4-8，推荐 6）。
            guidance_scale: CFG 引导强度（1.0-2.0，推荐 1.5）。
            prompt: 修复提示词（指导背景生成方向）。
            denoise: SD 重绘强度（0.1-2.0，默认 0.6）。
                配置上限 2.0 供误配容错，推理层按 diffusers 语义 clamp 到 1.0
                （>1.0 等同完全重绘）。实际去噪步数 = effective_steps × denoise，
                其中 effective_steps = max(steps, ceil(steps/denoise))，保证重绘步数不缩水。
            use_lcm_lora: V2.3.8.2 新增。True 时加载 LCM-LoRA 并切换 LCMScheduler
                （4-8 步快速推理）；False 时用模型自带调度器（DDIM 系，需更多步数）。
            mask_dilate_mode: V2.3.8.6 "ratio"（按图片长边比例）/ "fixed"（固定像素）。
            mask_dilate_ratio: 长边比例（mode="ratio" 时生效，默认 0.015 ≈ 1920 下 27px）。
            mask_dilate_px: 固定膨胀像素（mode="fixed" 时生效）。
            color_block_detect: V2.3.9 是否启用修复后色块检测与重修复。
            color_block_guidances: 色块重修复尝试的 CFG 引导强度序列（默认 [1.1, 1.5, 1.9]）。
            color_block_denoises: 色块重修复尝试的 denoise 强度序列（默认 [0.6, 0.8, 1.0]）。
            color_block_grad_threshold: 色块检测梯度阈值。
            color_block_area_ratio: 色块面积占 bbox 比例阈值。
            color_block_min_side: 色块最小边长（px）。
        """
        self._models_dir = Path(models_dir) / "inpainting"
        self._device = device
        self._large_image_threshold = large_image_threshold
        # 保留下列参数仅为与工厂接口兼容，SD 管线不使用
        self._bbox_side_threshold = bbox_side_threshold
        self._bbox_merge_threshold = bbox_merge_threshold
        self._bbox_sum_threshold = bbox_sum_threshold
        self._topaz_exe_path = topaz_exe_path
        self._num_inference_steps = num_inference_steps
        self._guidance_scale = guidance_scale
        self._prompt = prompt
        self._negative_prompt = negative_prompt
        self._denoise = max(0.1, min(2.0, denoise))
        self._use_lcm_lora = use_lcm_lora
        # V2.3.8.6：SD 蒙版膨胀系数
        self._mask_dilate_mode = mask_dilate_mode if mask_dilate_mode in ("ratio", "fixed") else "ratio"
        self._mask_dilate_ratio = max(0.001, min(0.2, mask_dilate_ratio))
        self._mask_dilate_px = max(0, min(200, mask_dilate_px))
        # V2.3.9：色块检测与重修复参数
        self._color_block_detect = color_block_detect
        self._color_block_guidances = color_block_guidances or list(_DEFAULT_COLOR_BLOCK_GUIDANCES)
        self._color_block_denoises = color_block_denoises or list(_DEFAULT_COLOR_BLOCK_DENOISES)
        self._color_block_grad_threshold = color_block_grad_threshold
        self._color_block_area_ratio = color_block_area_ratio
        self._color_block_min_side = color_block_min_side
        self._pipe: Any = None  # 懒加载 StableDiffusionInpaintPipeline

    def _compute_mask_dilate(self, img_w: int, img_h: int) -> int:
        """V2.3.8.6：计算 SD 蒙版膨胀像素。

        mode="ratio"：int(图片长边 × 比例)（默认 0.015，1920 长边 ≈ 27px）；
        mode="fixed"：固定像素。
        """
        if self._mask_dilate_mode == "fixed":
            return max(0, int(self._mask_dilate_px))
        long_side = max(img_w, img_h)
        return max(1, int(long_side * self._mask_dilate_ratio))

    @staticmethod
    def _pad_mask_to_input(mask_np: np.ndarray) -> Image.Image:
        """原始尺寸 mask → 512×512 padded L 图（LANCZOS 缩放后重新二值化）。

        V2.3.8.3：LANCZOS 缩放产生灰度边缘，diffusers 按 0.5 阈值二值化，
        边缘灰值被误判为"保留"导致文字轮廓残留，缩放后重新二值化。
        """
        mask_img = Image.fromarray(mask_np, "L").convert("RGB")
        padded, _ = resize_with_pad(mask_img, _SD_INPUT_SIZE)
        padded = padded.convert("L")
        arr = np.array(padded)
        arr = (arr > 127).astype(np.uint8) * 255
        return Image.fromarray(arr, "L")

    # ------------------------------------------------------------------
    # 单 bbox 修复（fill）
    # ------------------------------------------------------------------

    def fill(
        self,
        image: Image.Image,
        bbox: BBox,
        mask: np.ndarray | None = None,
        mask_dilate_px: int = 0,
        color_block_report: list[str] | None = None,  # V2.3.9
        report_id: str | None = None,                  # V2.3.9
    ) -> Image.Image:
        """对 image 中 bbox 区域执行修复，返回新图像。

        流程：clamp → 构建文字 mask 蒙版（+ SD 膨胀系数）→ pad to 512² → 推理 → 恢复 → 贴回。

        V2.3.8.6：推理蒙版与贴回蒙版统一 = 文字 mask + SD 膨胀系数
        （设置页配置：长边比例 0.015 ≈ 27px 或固定像素），覆盖背景边缘
        给 SD 生成锚点，避免蒙版仅覆盖笔画时生成灰色。mask 缺失时回退
        bbox 矩形（无 mask 信息可用）。

        V2.3.9：色块检测 + 重修复闭环。启用 color_block_detect 时，
        推理结果经 detect_color_block 检测（检测区域 = 贴回 mask 区域），
        检出含色块则按 guidance×denoise 序列重修复（_repair_with_retry）；
        9 组全失败回退首结果并追加 report_id 到 color_block_report。

        Args:
            image: 原图（RGB）
            bbox: (x1, y1, x2, y2) 待修复区域
            mask: 原图同尺寸文字 mask（uint8 0/255），None 时回退 bbox 矩形
            mask_dilate_px: 保留参数（SD 膨胀由构造参数控制，此处忽略）
            color_block_report: 色块状态回传列表（含色块时追加 report_id）
            report_id: 块编号（如 "002_004"）
        """
        img = image.convert("RGB").copy()
        w, h = img.size
        clamped = clamp_bbox(bbox, w, h)

        # V2.3.8.6：蒙版 = 文字 mask + SD 膨胀系数（推理 = 贴回 = 同一蒙版）
        dilate = self._compute_mask_dilate(w, h)
        if mask is not None:
            infer_mask_np = _expand_text_mask(mask, dilate)
            paste_mask_np = infer_mask_np
        else:
            infer_mask_np = np.zeros((h, w), dtype=np.uint8)
            infer_mask_np[clamped[1]:clamped[3], clamped[0]:clamped[2]] = 255
            paste_mask_np = infer_mask_np

        mask_img = Image.fromarray(infer_mask_np, "L").convert("RGB")
        img_padded, pad_info = resize_with_pad(img, self.INPUT_SIZE)
        mask_padded, _ = resize_with_pad(mask_img, self.INPUT_SIZE)
        mask_padded = mask_padded.convert("L")
        # V2.3.8.3：LANCZOS 缩放产生灰度边缘，diffusers 按 0.5 阈值二值化，
        # 边缘灰值被误判为"保留"导致文字轮廓残留，缩放后重新二值化
        mask_padded_arr = np.array(mask_padded)
        mask_padded_arr = (mask_padded_arr > 127).astype(np.uint8) * 255
        mask_padded = Image.fromarray(mask_padded_arr, "L")

        # V2.3.9.2：核心挖空区 = 整个 SD 蒙版膨胀区域（推理 mask）。
        # 实测仅挖"原始 mask + 恒定小膨胀"无效：VAE 感受野约 8 latent 像素，
        # mask 环带内的文字边缘仍会渗入 latent。挖空整个重绘区域最可靠。
        hollow_padded = mask_padded

        # V2.3.9：色块检测 + 重修复闭环（仅 SD 后端启用检测时）
        if self._color_block_detect:
            def _infer(g: float, d: float) -> Image.Image:
                arr = self._run_inference(
                    img_padded, mask_padded, strength=d, guidance_scale=g,
                    hollow_mask=hollow_padded,
                )
                return restore_from_pad(Image.fromarray(arr, "RGB"), pad_info)

            def _detect(restored_img: Image.Image) -> bool:
                arr = np.array(restored_img, dtype=np.uint8)
                return detect_color_block(
                    arr, paste_mask_np,
                    grad_threshold=self._color_block_grad_threshold,
                    area_ratio=self._color_block_area_ratio,
                    min_side=self._color_block_min_side,
                )

            restored, _passed = self._repair_with_retry(
                _infer, _detect, color_block_report, report_id,
            )
        else:
            result_arr = self._run_inference(
                img_padded, mask_padded, hollow_mask=hollow_padded,
            )
            inpainted = Image.fromarray(result_arr, "RGB")
            restored = restore_from_pad(inpainted, pad_info)

        # 按 bbox+扩边矩形羽化贴回
        restored_arr = np.array(restored, dtype=np.uint8)
        img_arr = np.array(img, dtype=np.uint8)
        paste_alpha = feather_mask(paste_mask_np, radius=2)
        alpha_3 = np.stack([paste_alpha] * 3, axis=-1)
        blended = (
            img_arr * (1 - alpha_3) + restored_arr * alpha_3
        ).astype(np.uint8)
        return Image.fromarray(blended, "RGB")

    # ------------------------------------------------------------------
    # 多 bbox 修复（fill_many）
    # ------------------------------------------------------------------

    def fill_many(
        self,
        image: Image.Image,
        bboxes: list[BBox],
        fill_expand_ratio: float = 0.0,
        mask_paths: list[str | None] | None = None,
        mask_dilate_px: int = 0,
        color_block_report: list[str] | None = None,  # V2.3.9
        report_ids: list[str] | None = None,          # V2.3.9
    ) -> Image.Image:
        """修复 image 中多个 bbox 区域（V2.3.5.4：独立 SD 管线）。

        小图（总像素 ≤ large_image_threshold）：整图单次推理（合并 mask），
        利用已有 mask_paths 机制精确贴回。
        大图：Qwen 风格 canvas 级预处理管线。

        color_block_report / report_ids: V2.3.9 色块状态回传。
            report_ids 按传入 bboxes 顺序对应；clean_bboxes 过滤过小 bbox 后
            可能存在下标偏移，仅影响状态栏归因。
        """
        img = image.convert("RGB").copy()
        if not bboxes:
            return img
        w, h = img.size

        # 清洗 bbox
        cleaned = clean_bboxes(bboxes, w, h)
        if not cleaned:
            logger.warning("所有 bbox 被清洗过滤，返回原图")
            return img

        # 建立 bbox → mask_path 映射
        bbox_to_mask: dict[BBox, str | None] = {}
        for bbox, mp in zip(bboxes, cleaned):
            idx = bboxes.index(bbox)
            bbox_to_mask[bbox] = mask_paths[idx] if mask_paths and idx < len(mask_paths) else None
        # 补充：cleaned 中可能包含 bboxes 中不存在的 bbox（clamp 后坐标变化）
        # 实际上 clean_bboxes 返回的是 clamp 后的 bbox，坐标可能微变
        # 需要重新建立映射
        bbox_to_mask = {}
        for i, orig_bbox in enumerate(bboxes):
            mp = mask_paths[i] if mask_paths and i < len(mask_paths) else None
            # 找匹配的 cleaned bbox（clamp 后坐标可能微变）
            for cleaned_bbox in cleaned:
                if abs(cleaned_bbox[0] - orig_bbox[0]) <= 1 and \
                   abs(cleaned_bbox[1] - orig_bbox[1]) <= 1 and \
                   abs(cleaned_bbox[2] - orig_bbox[2]) <= 1 and \
                   abs(cleaned_bbox[3] - orig_bbox[3]) <= 1:
                    bbox_to_mask[cleaned_bbox] = mp
                    break

        # V2.3.8.2：放弃环带颜色预填充（实测让 SD 结果模糊）。
        # SD 直接以原图为输入，mask 区域从噪声 latent 重绘。

        # 小图优化：整图单次推理（合并 mask）
        total_px = w * h
        threshold = self._large_image_threshold
        if total_px <= threshold:
            logger.info(
                "SD 整图修复路径: 原图 %dx%d = %d px ≤ %d threshold",
                w, h, total_px, threshold,
            )
            return self._fill_single_full_image(
                img, cleaned, fill_expand_ratio, bbox_to_mask, mask_dilate_px,
                color_block_report=color_block_report, report_ids=report_ids,
            )

        logger.info(
            "SD Canvas 管线路径: 原图 %dx%d = %d px > %d threshold",
            w, h, total_px, threshold,
        )
        # 大图：Qwen canvas 管线
        return self._fill_sd_pipeline(
            img, cleaned, bbox_to_mask, mask_dilate_px=mask_dilate_px,
            color_block_report=color_block_report, report_ids=report_ids,
        )

    def _fill_single_full_image(
        self,
        img: Image.Image,
        bboxes: list[BBox],
        fill_expand_ratio: float,
        bbox_to_mask: dict[BBox, str | None],
        mask_dilate_px: int,
        color_block_report: list[str] | None = None,  # V2.3.9
        report_ids: list[str] | None = None,          # V2.3.9
    ) -> Image.Image:
        """小图优化：整图单次推理，合并所有文字 mask（+ SD 膨胀）后贴回。

        与 LargeImageMixin._fill_full_image 逻辑一致，
        但使用 canvas 风格的蒙版构建。
        V2.3.8.6：推理蒙版与贴回蒙版统一 = 文字 mask + SD 膨胀系数。
        V2.3.9：色块检测 + 重修复闭环（检测区域 = 整图累加 mask）。
        """
        w, h = img.size

        # V2.3.8.6：合并所有 bbox 的文字 mask（+ SD 膨胀系数）为修复蒙版
        dilate = self._compute_mask_dilate(w, h)
        accumulated = np.zeros((h, w), dtype=np.uint8)
        for bbox in bboxes:
            mask_path = bbox_to_mask.get(bbox)
            text_mask = self._load_text_mask(mask_path, bbox, w, h)
            if text_mask is None:
                # fallback: 矩形 mask
                text_mask = np.zeros((h, w), dtype=np.uint8)
                x1, y1, x2, y2 = clamp_bbox(bbox, w, h)
                text_mask[y1:y2, x1:x2] = 255
            accumulated = np.maximum(
                accumulated, _expand_text_mask(text_mask, dilate),
            )

        # 推理蒙版 = 贴回蒙版 = 文字 mask + SD 膨胀系数（V2.3.8.6）
        infer_mask_np = accumulated

        # 缩放到 512×512 推理
        img_padded, pad_info = resize_with_pad(img, self.INPUT_SIZE)
        infer_mask_padded = self._pad_mask_to_input(infer_mask_np)

        # V2.3.9.2：核心挖空区 = 整个 SD 蒙版膨胀区域（推理 mask），
        # 避免 VAE 感受野导致文字边缘渗入 latent（灰白规则色带根因）
        hollow_padded = infer_mask_padded

        # V2.3.9：色块检测 + 重修复闭环（小图整图路径）
        restored = None  # type: Image.Image | None
        if self._color_block_detect:
            def _infer(g: float, d: float) -> Image.Image:
                arr = self._run_inference(
                    img_padded, infer_mask_padded, strength=d, guidance_scale=g,
                    hollow_mask=hollow_padded,
                )
                return restore_from_pad(Image.fromarray(arr, "RGB"), pad_info)

            def _detect(restored_img: Image.Image) -> bool:
                return detect_color_block(
                    np.array(restored_img, dtype=np.uint8), infer_mask_np,
                    grad_threshold=self._color_block_grad_threshold,
                    area_ratio=self._color_block_area_ratio,
                    min_side=self._color_block_min_side,
                )

            _group_report_id = report_ids[0] if report_ids else None
            restored, _passed = self._repair_with_retry(
                _infer, _detect, color_block_report, _group_report_id,
            )
        if restored is None:
            result_arr = self._run_inference(
                img_padded, infer_mask_padded, hollow_mask=hollow_padded,
            )
            inpainted = Image.fromarray(result_arr, "RGB")
            restored = restore_from_pad(inpainted, pad_info)

        # V2.3.8.6：贴回 = bbox+扩边矩形 + 羽化
        paste_mask = accumulated.copy()

        # 羽化
        paste_alpha = feather_mask(paste_mask, radius=2)

        # 贴回（防御：确保 dims 匹配）
        result = img.copy()
        restored_arr = np.array(restored, dtype=np.uint8)
        img_arr = np.array(result, dtype=np.uint8)

        # 确保 paste_alpha 是 2D (H, W)，不是 1D 或 (H, 1)
        if paste_alpha.ndim == 1:
            paste_alpha = paste_alpha[:, np.newaxis]
        if paste_alpha.ndim != 2:
            raise ValueError(f"paste_alpha 维度异常: {paste_alpha.shape}")

        # 确保 img_arr 是 3D (H, W, 3)
        if img_arr.ndim != 3:
            raise ValueError(f"img_arr 维度异常: {img_arr.shape}")

        alpha_3 = np.stack([paste_alpha] * 3, axis=-1)
        # 防御：检查 alpha_3 与 img_arr 的 H/W 是否匹配
        if alpha_3.shape[:2] != img_arr.shape[:2]:
            logger.warning(
                "alpha_3 shape %s 与 img_arr shape %s 不匹配，跳过整图修复",
                alpha_3.shape, img_arr.shape,
            )
            return img
        blended = (img_arr * (1 - alpha_3) + restored_arr * alpha_3).astype(np.uint8)
        return Image.fromarray(blended, "RGB")

    def _fill_sd_pipeline(
        self,
        img: Image.Image,
        bboxes: list[BBox],
        bbox_to_mask: dict[BBox, str | None],
        mask_dilate_px: int = 0,
        color_block_report: list[str] | None = None,  # V2.3.9
        report_ids: list[str] | None = None,          # V2.3.9
    ) -> Image.Image:
        """Qwen 风格 canvas 级预处理管线。

        流程：
        1. 合并小 bbox 为 group
        2. 每个 group 生成 canvas
        3. 计算 SD 输入尺寸（可能分块）
        4. 非分块：单次推理
        5. 分块：逐 tile 推理 + 融合
        6. 按文字 mask 羽化贴回

        mask_dilate_px: 设置页"Mask 膨胀像素"（V2.3.8.4 透传），
            唯一膨胀来源（固定像素），代码不做任何比例膨胀。
        color_block_report / report_ids: V2.3.9 色块状态回传。
            report_ids 与 bboxes 下标对应；group 的色块归因到组内首个 bbox。
        """
        w, h = img.size
        result = img.copy()

        # V2.3.8.6：SD 蒙版膨胀系数（长边比例/固定像素，覆盖外部 mask_dilate_px）
        sd_dilate = self._compute_mask_dilate(w, h)

        # 1. 合并小 bbox
        groups = merge_small_bboxes_sd(bboxes)
        logger.debug("SD 管线: %d 个 bbox → %d 个 group", len(bboxes), len(groups))

        for group in groups:
            # 2. 生成 canvas
            canvas = compute_canvas(group.merged_bbox, group.is_small, w, h)
            canvas_img = extract_canvas_image(img, canvas)

            # 3. 计算 SD 输入尺寸
            target_w, target_h, needs_split = compute_sd_input_size(
                canvas.canvas_w, canvas.canvas_h,
            )

            # 4. 构建推理蒙版（sd_mask，仅文字区域）与贴回蒙版
            #    非分块时 sd_mask 缩放到 SD 输入尺寸；分块时保持 canvas 尺寸
            if needs_split:
                sd_mask, paste_mask_np = build_group_masks(
                    group, canvas, w, h, bbox_to_mask, mask_dilate_px=sd_dilate,
                )
            else:
                sd_mask, paste_mask_np = build_group_masks(
                    group, canvas, w, h, bbox_to_mask,
                    target_w=target_w, target_h=target_h,
                    mask_dilate_px=sd_dilate,
                )

            # V2.3.9.2：核心挖空区 = 整个 SD 蒙版膨胀区域（推理 mask）。
            # 实测仅挖"原始 mask + 恒定小膨胀"无效：VAE 感受野约 8 latent 像素，
            # mask 环带内的文字边缘仍会渗入 latent。挖空整个重绘区域最可靠。
            hollow_mask = sd_mask

            # V2.3.9：group 色块归因到组内首个 bbox 的 report_id
            # （originals[0] 即该 bbox 在 bboxes 中的原对象，值相等可 index 定位）
            _group_report_id = None
            if report_ids:
                try:
                    _group_report_id = report_ids[bboxes.index(group.originals[0])]
                except (ValueError, IndexError):
                    _group_report_id = None

            # 5. SD 推理：仅重绘文字 mask 区域，canvas 其余部分保留作上下文
            # V2.3.9：group 级色块检测 + 重修复闭环。
            # 闭包用默认参数绑定循环变量（定义时求值快照），避免延迟绑定问题
            if self._color_block_detect:
                paste_mask_bin = (paste_mask_np > 127).astype(np.uint8) * 255

                if needs_split:
                    def _infer(
                        g: float, d: float,
                        _canvas_img: Image.Image = canvas_img,
                        _canvas_w: int = canvas.canvas_w,
                        _canvas_h: int = canvas.canvas_h,
                        _sd_mask: np.ndarray | None = sd_mask,
                        _hollow: np.ndarray | None = hollow_mask,
                    ) -> Image.Image:
                        return self._infer_tiled(
                            _canvas_img, _canvas_w, _canvas_h,
                            _sd_mask, hollow_mask=_hollow,
                            guidance_scale=g, strength=d,
                        )
                else:
                    def _infer(
                        g: float, d: float,
                        _canvas_img: Image.Image = canvas_img,
                        _target_w: int = target_w,
                        _target_h: int = target_h,
                        _canvas_w: int = canvas.canvas_w,
                        _canvas_h: int = canvas.canvas_h,
                        _sd_mask: np.ndarray | None = sd_mask,
                        _hollow: np.ndarray | None = hollow_mask,
                    ) -> Image.Image:
                        return self._infer_canvas(
                            _canvas_img, _target_w, _target_h,
                            _canvas_w, _canvas_h,
                            _sd_mask, hollow_mask=_hollow,
                            guidance_scale=g, strength=d,
                        )

                def _detect(
                    restored: Image.Image,
                    _paste_mask_bin: np.ndarray = paste_mask_bin,
                ) -> bool:
                    return detect_color_block(
                        np.array(restored, dtype=np.uint8), _paste_mask_bin,
                        grad_threshold=self._color_block_grad_threshold,
                        area_ratio=self._color_block_area_ratio,
                        min_side=self._color_block_min_side,
                    )

                restored_canvas, _passed = self._repair_with_retry(
                    _infer, _detect, color_block_report, _group_report_id,
                )
            else:
                if needs_split:
                    # 分块流程
                    restored_canvas = self._infer_tiled(
                        canvas_img, canvas.canvas_w, canvas.canvas_h,
                        sd_mask, hollow_mask=hollow_mask,
                    )
                else:
                    # 非分块：缩放 canvas → 推理 → 恢复 canvas 尺寸
                    restored_canvas = self._infer_canvas(
                        canvas_img, target_w, target_h,
                        canvas.canvas_w, canvas.canvas_h, sd_mask,
                        hollow_mask=hollow_mask,
                    )

            # 黑色填充区域不贴回
            if canvas.canvas_bbox is not None:
                cx1, cy1, cx2, cy2 = canvas.canvas_bbox
                canvas_w_ = canvas.canvas_w
                canvas_h_ = canvas.canvas_h
                # 与原图重叠的边界
                if cx1 < 0:
                    paste_mask_np[:, :(-cx1)] = 0
                if cy1 < 0:
                    paste_mask_np[:(-cy1), :] = 0
                if cx2 > w:
                    paste_mask_np[:, (canvas_w_ - (cx2 - w)):] = 0
                if cy2 > h:
                    paste_mask_np[(canvas_h_ - (cy2 - h)):, :] = 0

            # 羽化
            paste_alpha = feather_mask(paste_mask_np, radius=2)

            # 5. 贴回原图
            restored_canvas_arr = np.array(restored_canvas, dtype=np.uint8)
            result_arr = np.array(result, dtype=np.uint8)

            # canvas 在原图上的位置
            cx1, cy1, cx2, cy2 = canvas.canvas_bbox
            # 裁剪到原图边界
            paste_x1 = max(0, cx1)
            paste_y1 = max(0, cy1)
            paste_x2 = min(w, cx2)
            paste_y2 = min(h, cy2)

            if paste_x2 <= paste_x1 or paste_y2 <= paste_y1:
                continue

            canvas_slice_x1 = paste_x1 - cx1
            canvas_slice_y1 = paste_y1 - cy1
            canvas_slice_x2 = canvas_slice_x1 + (paste_x2 - paste_x1)
            canvas_slice_y2 = canvas_slice_y1 + (paste_y2 - paste_y1)

            alpha_slice = paste_alpha[canvas_slice_y1:canvas_slice_y2, canvas_slice_x1:canvas_slice_x2]
            restored_slice = restored_canvas_arr[canvas_slice_y1:canvas_slice_y2, canvas_slice_x1:canvas_slice_x2]
            img_slice = result_arr[paste_y1:paste_y2, paste_x1:paste_x2]

            # 防御：确保 paste_alpha 是 2D
            if alpha_slice.ndim == 1:
                alpha_slice = alpha_slice[:, np.newaxis]
            if alpha_slice.ndim != 2:
                logger.warning("alpha_slice 维度异常: %s，跳过该 group", alpha_slice.shape)
                continue

            alpha_3 = np.stack([alpha_slice] * 3, axis=-1)
            # 防御：检查维度匹配
            if alpha_3.shape[:2] != img_slice.shape[:2]:
                logger.warning(
                    "alpha_3 shape %s 与 img_slice shape %s 不匹配，跳过该 group",
                    alpha_3.shape, img_slice.shape,
                )
                continue

            blended = (img_slice * (1 - alpha_3) + restored_slice * alpha_3).astype(np.uint8)
            result_arr[paste_y1:paste_y2, paste_x1:paste_x2] = blended

            result = Image.fromarray(result_arr, "RGB")

        return result

    def _infer_canvas(
        self,
        canvas_img: Image.Image,
        target_w: int,
        target_h: int,
        canvas_w: int,
        canvas_h: int,
        sd_mask: np.ndarray | None = None,
        hollow_mask: np.ndarray | None = None,  # V2.3.9.2
        guidance_scale: float | None = None,  # V2.3.9
        strength: float | None = None,         # V2.3.9
    ) -> Image.Image:
        """对单个 canvas 执行 SD 推理：缩放 → 推理 → 恢复尺寸。

        Args:
            canvas_img: canvas 原始图像
            target_w, target_h: SD 输入目标尺寸
            canvas_w, canvas_h: canvas 原始尺寸
            sd_mask: 文字区域 mask（target_w × target_h，0/255）。
                为 None 时回退为全白（整 canvas 重绘，仅用于兼容）。
            hollow_mask: V2.3.9.2 核心挖空 mask（与 sd_mask 同尺寸，0/255），
                推理前把该区域挖空，避免原图文字 latent 混入；None 不挖空。
            guidance_scale / strength: V2.3.9 色块重修复覆盖参数，
                为 None 时用 self._guidance_scale / self._denoise。

        Returns:
            恢复后的 canvas 图像（canvas_w × canvas_h）
        """
        # 缩放 canvas 到 SD 输入尺寸
        sd_input = canvas_img.resize((target_w, target_h), Image.LANCZOS)

        # 构建推理 mask：仅覆盖文字区域，canvas 其余部分保留作上下文
        if sd_mask is None:
            infer_mask = Image.new("L", (target_w, target_h), 255)
        else:
            infer_mask = Image.fromarray(sd_mask, "L")

        # V2.3.9.2：hollow_mask 已是 SD 输入尺寸（build_group_masks 缩放），
        # 转为 Image 传入 _run_inference
        hollow_img = None
        if hollow_mask is not None:
            hollow_img = Image.fromarray(hollow_mask, "L")

        # SD 推理
        result_arr = self._run_inference(
            sd_input, infer_mask, strength=strength, guidance_scale=guidance_scale,
            hollow_mask=hollow_img,
        )

        # 恢复回 canvas 尺寸
        result = Image.fromarray(result_arr, "RGB").resize(
            (canvas_w, canvas_h), Image.LANCZOS,
        )
        return result

    def _infer_tiled(
        self,
        canvas_img: Image.Image,
        canvas_w: int,
        canvas_h: int,
        sd_mask: np.ndarray | None = None,
        hollow_mask: np.ndarray | None = None,  # V2.3.9.2
        guidance_scale: float | None = None,  # V2.3.9
        strength: float | None = None,         # V2.3.9
    ) -> Image.Image:
        """分块推理：对整个 canvas 分块，逐 tile 推理，融合拼接。

        Args:
            canvas_img: canvas 原始图像
            canvas_w, canvas_h: canvas 尺寸
            sd_mask: 文字区域 mask（canvas_h × canvas_w，0/255）。
                为 None 时回退为全白（整 canvas 重绘，仅用于兼容）。
            hollow_mask: V2.3.9.2 核心挖空 mask（canvas_h × canvas_w，0/255），
                逐 tile 裁剪后推理前挖空；None 不挖空。
            guidance_scale / strength: V2.3.9 色块重修复覆盖参数，
                为 None 时用 self._guidance_scale / self._denoise。

        Returns:
            修复后的 canvas 图像（canvas_w × canvas_h）
        """
        canvas_arr = np.array(canvas_img, dtype=np.uint8)
        # V2.5.6：累加缓冲须为 float32——tile 结果 * 权重为 float32，
        # 若按 uint8 初始化，`+=`（same_kind 规则）无法把 float32 写入 uint8，
        # 大图走 tiles 融合时抛 UFuncTypeError。统一用 float 累加，末尾归一化转 uint8。
        result = np.zeros((canvas_h, canvas_w, 3), dtype=np.float32)
        weight_sum = np.zeros((canvas_h, canvas_w, 1), dtype=np.float32)

        tiles = compute_tiles(canvas_w, canvas_h)
        for tx1, ty1, tx2, ty2 in tiles:
            tile = canvas_img.crop((tx1, ty1, tx2, ty2))

            # pad 到 512×512
            tile_padded = Image.new("RGB", _SD_INPUT_SIZE, (0, 0, 0))
            tile_padded.paste(tile, (0, 0))

            # 构建 tile mask：仅覆盖文字区域，其余保留作上下文
            if sd_mask is None:
                tile_mask = Image.new("L", _SD_INPUT_SIZE, 255)
            else:
                tile_mask_np = np.zeros(_SD_INPUT_SIZE, dtype=np.uint8)
                tile_mask_np[: ty2 - ty1, : tx2 - tx1] = sd_mask[ty1:ty2, tx1:tx2]
                tile_mask = Image.fromarray(tile_mask_np, "L")

            # V2.3.9.2：hollow tile mask（canvas 尺寸 → tile 裁剪）
            tile_hollow = None
            if hollow_mask is not None:
                hollow_tile_np = np.zeros(_SD_INPUT_SIZE, dtype=np.uint8)
                hollow_tile_np[: ty2 - ty1, : tx2 - tx1] = hollow_mask[ty1:ty2, tx1:tx2]
                tile_hollow = Image.fromarray(hollow_tile_np, "L")

            # 推理
            tile_result = self._run_inference(
                tile_padded, tile_mask, strength=strength, guidance_scale=guidance_scale,
                hollow_mask=tile_hollow,
            )

            # 裁剪回 tile 尺寸
            tile_result = Image.fromarray(tile_result, "RGB").crop((0, 0, tx2 - tx1, ty2 - ty1))
            tile_result_arr = np.array(tile_result, dtype=np.uint8)

            # 生成权重
            weight = np.ones((ty2 - ty1, tx2 - tx1, 1), dtype=np.float32)
            # 重叠区线性权重
            if tx1 > 0:
                ow = min(64, tx2 - tx1)
                for x in range(ow):
                    weight[:, x, 0] = x / max(ow, 1)
            if tx2 < canvas_w:
                ow = min(64, tx2 - tx1)
                for x in range((tx2 - tx1) - ow, tx2 - tx1):
                    weight[:, x, 0] = ((tx2 - tx1) - 1 - x) / max(ow, 1)
            if ty1 > 0:
                oh = min(64, ty2 - ty1)
                for y in range(oh):
                    weight[y, :, 0] = weight[y, :, 0] * (y / max(oh, 1))
            if ty2 < canvas_h:
                oh = min(64, ty2 - ty1)
                for y in range((ty2 - ty1) - oh, ty2 - ty1):
                    weight[y, :, 0] = weight[y, :, 0] * (((ty2 - ty1) - 1 - y) / max(oh, 1))

            result[ty1:ty2, tx1:tx2] += tile_result_arr * weight
            weight_sum[ty1:ty2, tx1:tx2] += weight

        # 归一化
        weight_sum = np.maximum(weight_sum, 1e-6)
        result = (result / weight_sum).astype(np.uint8)
        return Image.fromarray(result, "RGB")

    # ------------------------------------------------------------------
    # 工具方法
    # ------------------------------------------------------------------

    @staticmethod
    def _load_text_mask(
        mask_path: str | None,
        bbox: BBox,
        img_w: int,
        img_h: int,
    ) -> np.ndarray | None:
        """加载文字 mask 文件，返回 (img_h, img_w) uint8 数组（0/255）。

        mask 缺失或加载失败时返回 None，调用方应 fallback 到矩形 mask。
        """
        if mask_path is None:
            return None
        try:
            with Image.open(mask_path) as m:
                mask = m.convert("L")
        except (OSError, ValueError, RuntimeError) as e:
            logger.warning("mask 加载失败: %s", e)
            return None
        if mask.size != (img_w, img_h):
            logger.warning("mask 尺寸 %s 与原图 %s 不一致，跳过", mask.size, (img_w, img_h))
            return None
        return np.array(mask, dtype=np.uint8)

    # ------------------------------------------------------------------
    # SD 推理核心
    # ------------------------------------------------------------------

    def _check_diffusers_available(self) -> None:
        """检查 diffusers 和 accelerate 是否安装。"""
        try:
            import accelerate  # noqa: F401
            import diffusers  # noqa: F401
        except ImportError as e:
            raise ConfigError(
                "sd_inpainting 后端需要 diffusers + accelerate。"
                "请安装：pip install diffusers accelerate"
            ) from e

    def _resolve_device(self) -> str:
        """根据 device 参数与可用硬件解析实际推理设备。"""
        import torch

        if self._device == "cpu":
            return "cpu"
        if self._device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError(
                "强制要求 CUDA 但 torch.cuda.is_available() 为 False。"
                "请确认 CUDA 环境或改用 --device auto/cpu。"
            )
        if self._device == "auto" and not torch.cuda.is_available():
            logger.warning(
                "torch 仅 CPU 可用，sd_inpainting 推理速度极慢（单图可能超过 60 秒）。"
                "强烈建议使用 CUDA GPU。"
            )
            return "cpu"
        return "cuda"

    def _get_model_path(self) -> Path:
        """返回 anything-4.0 模型目录路径。"""
        path = self._models_dir / _SD_MODEL_SUBDIR
        if not path.exists():
            raise ConfigError(
                f"SD 修复模型不存在: {path}\n"
                f"请下载 anything-4.0-inpainting 模型并放到 {self._models_dir}/{_SD_MODEL_SUBDIR}/"
            )
        return path

    def _get_lcm_lora_path(self) -> Path | None:
        """返回 LCM-LoRA 权重路径，不存在则返回 None。"""
        path = self._models_dir / _LCM_LORA_SUBDIR / "pytorch_lora_weights.safetensors"
        if path.exists():
            return path
        logger.warning(
            "LCM-LoRA 权重不存在: %s，将使用默认 DDIM 调度器（推理速度慢 3-5 倍）",
            path,
        )
        return None

    def _get_pipe(self):
        """懒加载 SD Inpainting Pipeline。"""
        if self._pipe is None:
            with _pipe_lock:
                if self._pipe is None:  # double-check
                    self._check_diffusers_available()
                    import torch
                    from diffusers import (
                        LCMScheduler,
                        StableDiffusionInpaintPipeline,
                    )

                    model_path = self._get_model_path()
                    device = self._resolve_device()
                    dtype = torch.float16 if device == "cuda" else torch.float32

                    logger.info(
                        "加载 SD 修复模型: %s (device=%s, dtype=%s)",
                        model_path, device, dtype,
                    )
                    self._pipe = StableDiffusionInpaintPipeline.from_pretrained(
                        str(model_path),
                        torch_dtype=dtype,
                        safety_checker=None,
                        requires_safety_checker=False,
                    ).to(device)

                    # V2.3.8.2：use_lcm_lora=False 时跳过 LCM-LoRA，用模型自带调度器
                    if self._use_lcm_lora:
                        lcm_path = self._get_lcm_lora_path()
                        if lcm_path is not None:
                            logger.info("加载 LCM-LoRA 权重: %s", lcm_path)
                            try:
                                self._pipe.load_lora_weights(str(lcm_path.parent))
                            except (ImportError, ValueError, RuntimeError, AttributeError) as e:
                                logger.warning(
                                    "LCM-LoRA 加载失败（%s），将使用默认 DDIM 调度器（推理速度慢 3-5 倍）。"
                                    "如需加速，请安装 peft: pip install peft",
                                    e,
                                )
                            else:
                                self._pipe.scheduler = LCMScheduler.from_config(
                                    self._pipe.scheduler.config,
                                )
                                logger.info(
                                    "LCM-LoRA 已加载，使用 LCMScheduler "
                                    "(steps=%d, cfg=%.1f)",
                                    self._num_inference_steps,
                                    self._guidance_scale,
                                )
                    else:
                        logger.info(
                            "use_lcm_lora=False，使用模型默认调度器（非 LCM，步数需加大）"
                        )

                    # 内存优化
                    if device == "cuda":
                        self._pipe.enable_attention_slicing()

        return self._pipe

    # ------------------------------------------------------------------
    # V2.3.9：色块检测 + 重修复闭环
    # ------------------------------------------------------------------

    def _repair_with_retry(
        self,
        infer_fn: Callable[[float, float], Image.Image],
        detect_fn: Callable[[Image.Image], bool],
        color_block_report: list[str] | None,
        report_id: str | None,
    ) -> tuple[Image.Image, bool]:
        """首次按用户配置修复 → 检测 → 通过则返回；否则 guidance×denoise 循环重修复。

        detect_fn 契约：True = 检出含色块（= 需重修复），False = 未检出（= 通过）。

        首次用默认参数（self._guidance_scale / self._denoise）；
        检出含色块则依次尝试 self._color_block_guidances × self._color_block_denoises
        （最多 9 组），每组重推理后检测，未检出含色块即采用该次结果并停止。

        9 组全失败 → 回退首次结果；若 color_block_report 非 None，则把
        report_id 追加进去（供状态栏声明「含色块」）。

        Args:
            infer_fn: (guidance, denoise) -> 修复结果 Image
            detect_fn: 结果 Image -> 是否含色块（True = 含色块 = 需重修复，内部裁剪 mask 区域检测）
            color_block_report: 状态回传列表；None 时不收集
            report_id: 块编号（如 "002_004"）；report 非 None 时使用

        Returns:
            (最终结果, 是否通过检测)
        """
        # 首次：用户原始配置
        first = infer_fn(self._guidance_scale, self._denoise)
        if not detect_fn(first):
            return first, True

        # 重修复：依次尝试 9 组参数
        for g in self._color_block_guidances:
            for d in self._color_block_denoises:
                result = infer_fn(g, d)
                if not detect_fn(result):
                    return result, True

        # 9 组全失败：回退首次结果
        if color_block_report is not None and report_id is not None:
            color_block_report.append(report_id)
        return first, False

    def _run_inference(
        self,
        img_padded: Image.Image,
        mask_padded: Image.Image,
        strength: float | None = None,
        guidance_scale: float | None = None,
        hollow_mask: Image.Image | None = None,
    ) -> np.ndarray:
        """SD 推理：输入 image + mask（512×512），返回 uint8 ndarray (H,W,3)。

        V2.3.6：denoise 重绘强度支持。
        默认 strength=self._denoise；strength 显式传入时使用调用方值（单 bbox 兼容路径）。

        V2.3.9：guidance_scale 覆盖支持（色块重修复闭环使用）。
        默认 guidance_scale=self._guidance_scale；显式传入时用调用方值。

        V2.3.9.2：hollow_mask 支持（双级别 mask）。
        strength<1 时 diffusers 初始 latent = 完整原图 latent + 噪声（L734），
        mask 区域内的原图文字会混入生成起点，造成灰白规则色带残留。
        传 hollow_mask（与 img_padded 同尺寸，白色=核心挖空区）时，
        推理前把核心区挖空（telea 边缘填充），使初始 latent 不含文字。

        Args:
            img_padded: SD 输入图像
            mask_padded: SD 推理 mask
            strength: denoise 强度（0-1，1 完全重绘）。为 None 时使用 self._denoise。
                配置层允许上限 2.0，但 diffusers strength 语义上限为 1.0，此处 clamp 到 1.0。
            guidance_scale: CFG 引导强度。为 None 时使用 self._guidance_scale。
            hollow_mask: V2.3.9.2 核心挖空 mask（L 模式，与 img_padded 同尺寸），
                白色区域推理前填周围背景色（不参考原图）；None 时 image 原样传入。
        """
        pipe = self._get_pipe()

        # V2.3.6：步数补偿。diffusers 实际去噪步数 = int(steps × strength)，
        # 因此 steps 放大到 effective_steps 保证重绘强度不变的前提下去噪步数不缩水
        s = self._denoise if strength is None else strength
        s = max(0.1, min(1.0, s))
        g = self._guidance_scale if guidance_scale is None else guidance_scale
        effective_steps = max(
            self._num_inference_steps,
            math.ceil(self._num_inference_steps / s),
        )

        # V2.3.9.2：核心区挖空——初始 latent 用完整原图（含文字），
        # 挖空后文字信息不再混入生成起点（strength<1 时的灰白规则色带根因）
        infer_img = img_padded.convert("RGB")
        if hollow_mask is not None:
            hm = np.array(hollow_mask.convert("L")) > 127
            if hm.any():
                import cv2

                img_arr = np.array(infer_img, dtype=np.uint8)
                filled = cv2.inpaint(
                    img_arr, hm.astype(np.uint8) * 255, 3, cv2.INPAINT_TELEA,
                )
                infer_img = Image.fromarray(filled, "RGB")

        kwargs: dict[str, Any] = {
            "prompt": self._prompt,
            "negative_prompt": self._negative_prompt,
            "image": infer_img,
            "mask_image": mask_padded.convert("RGB"),
            "num_inference_steps": effective_steps,
            "guidance_scale": g,
            "strength": s,
        }

        result = pipe(**kwargs).images[0]

        return np.array(result, dtype=np.uint8)

    def close(self) -> None:
        """释放模型资源。"""
        if self._pipe is not None:
            self._pipe = None