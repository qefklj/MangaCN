"""V1.18.2 大图分块修复 Mixin：LaMa ONNX 系列与 big_lama_manga 共享。

把 _lama_base.py 原有的整图/分块切换、小 bbox 合并、3 档分级、
Topaz 超分逻辑抽到独立 Mixin，供 ONNX 后端（lama_mpe / lama_large）
与 TorchScript 后端（big_lama_manga）复用，避免代码重复，统一像素保持约束。

子类契约（必须实现）：
    类属性：
        INPUT_SIZE: tuple[int, int] — 模型输入尺寸（如 (1024, 1024)）
    实例属性（在 __init__ 中初始化）：
        _large_image_threshold: int — 整图/分块切换阈值（默认 1048576）
        _bbox_side_threshold: int — 中心扩展/保比扩边切换（默认 683）
        _bbox_merge_threshold: int — 小 bbox 合并触发（默认 720）
        _bbox_sum_threshold: int — 保比扩边/缩放超分切换（默认 1400）
        _topaz_exe_path: str — Topaz CLI 路径（档 3 超分用）
    方法：
        _run_inference(img_padded, mask_padded) -> np.ndarray (H,W,3) uint8
            子类实现具体推理（ONNX session 或 torch model）

像素保持约束（V1.18.2 用户补充）：
    1. 整数比例缩放：档 3 必须用整数因子 k，w%k==0 且 h%k==0
    2. 坐标对齐：crop_bbox 左上角到 source_bbox 左上角的偏移是 k 的倍数，
       保证 source 在缩放后 crop 坐标系中的位置是精确整数像素
    3. 超分零误差：Topaz 用 --width/--height 精确指定原尺寸
"""
from __future__ import annotations

import logging
from typing import Any

from PIL import Image, ImageChops, ImageDraw

from ._large_image_ops import (
    BBoxGroup,
    InferenceRegion,
    compute_inference_region,
    merge_small_bboxes,
)
from ._onnx_utils import (
    build_mask,
    build_multi_mask,
    composite_inpaint,
    resize_with_pad,
    restore_from_pad,
)
from ._topaz_upscale import is_available as topaz_available
from ._topaz_upscale import upscale_image as topaz_upscale
from .base import (
    BBox,
    clamp_bbox,
    compute_total_dilate_px,
    expand_bbox,
    load_and_dilate_mask,
    mask_to_fill_bbox,
)

logger = logging.getLogger(__name__)


class LargeImageMixin:
    """V1.18.2 大图分块修复 Mixin：整图/分块切换 + 小 bbox 合并 + 3 档分级 + Topaz 超分。

    继承本 Mixin 的后端只需实现 _run_inference()，即可获得 fill / fill_many
    的完整能力：
        - 小图（总像素 ≤ large_image_threshold）：整图单次推理
        - 大图：bbox 为单位的分块修复，避免整图缩放导致的信息损失

    像素保持约束在 _large_image_ops.compute_inference_region 中保证。
    """

    # 子类必须覆盖以下类属性
    INPUT_SIZE: tuple[int, int] = (1024, 1024)

    # 子类必须在 __init__ 中初始化以下实例属性
    _large_image_threshold: int
    _bbox_side_threshold: int
    _bbox_merge_threshold: int
    _bbox_sum_threshold: int
    _topaz_exe_path: str

    def _run_inference(self, img_padded: Image.Image, mask_padded: Image.Image) -> Any:
        """子类实现：输入 INPUT_SIZE 尺寸的 image + mask，返回 uint8 ndarray (H,W,3)。"""
        raise NotImplementedError

    def _clamp_bboxes(self, bboxes: list[BBox], w: int, h: int) -> list[BBox]:
        """clamp 多个 bbox，返回限制到图像边界后的列表。"""
        return [clamp_bbox(bbox, w, h) for bbox in bboxes]

    def fill(self, image: Image.Image, bbox: BBox, mask=None) -> Image.Image:
        """对 image 中 bbox 区域执行修复，返回新图像。

        单 bbox 走整图推理流程（不触发分块，分块仅用于 fill_many 大图多 bbox）。
        V1.18.5：移除 _expand_ratio 推理扩边，mask 直接用原 bbox。
        """
        img = image.convert("RGB").copy()
        w, h = img.size

        clamped = clamp_bbox(bbox, w, h)

        mask = build_mask(w, h, clamped)

        img_padded, pad_info = resize_with_pad(img, self.INPUT_SIZE)
        mask_padded, _ = resize_with_pad(mask.convert("RGB"), self.INPUT_SIZE)
        mask_padded = mask_padded.convert("L")

        result_arr = self._run_inference(img_padded, mask_padded)
        inpainted = Image.fromarray(result_arr, "RGB")
        restored = restore_from_pad(inpainted, pad_info)

        return composite_inpaint(img, restored, clamped)

    def fill_many(
        self,
        image: Image.Image,
        bboxes: list[BBox],
        fill_expand_ratio: float = 0.0,
        mask_paths: list[str | None] | None = None,
        mask_dilate_px: int = 0,
    ) -> Image.Image:
        """V1.18.2：按原图总像素切换整图/分块修复。

        总像素 ≤ large_image_threshold：整图单次推理（V1.17.10 原逻辑）。
        总像素 > large_image_threshold：bbox 为单位的分块修复
        （小 bbox 合并 + 3 档分级 + 档 3 Topaz 超分）。
        bboxes 为空时返回原图 RGB 副本。

        V1.18.6 新增 fill_expand_ratio：仅控制贴回时扩大范围，
        推理 mask 仍用原 bbox（不影响推理），贴回时扩 fill_expand_ratio
        消除边缘残留。

        V1.19.0 新增 mask_paths：每 bbox 对应的精确文字像素 mask 文件路径。
        mask_paths[i] 非 None 时，贴回阶段使用 mask 区域
        （+ fill_expand_ratio 膨胀）而非完整 bbox，避免擦除非文字区域。

        V2.1.0.4 新增 mask_dilate_px：mask 形态学膨胀像素数。
        mask 有效时按膨胀后 mask 形状贴回（非矩形），三者叠加。
        mask 缺失时回退 bbox + fill_expand_ratio 矩形贴回。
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
        """V1.17.10 整图单次推理：合并所有 bbox 为单 mask，单次推理。

        V1.18.5：移除 _expand_ratio 推理扩边，mask 直接用原 bbox。
        V1.18.6：fill_expand_ratio > 0 时贴回范围在原 bbox 基础上扩，
        消除 bbox 边缘残留文字点。推理 mask 仍用原 bbox（不影响推理）。
        V1.19.0：mask_paths 非 None 时，贴回使用 mask 区域（+ fill_expand_ratio 膨胀）。
        V2.1.0.4：mask 有效时按膨胀后 mask 形状贴回（非矩形），三者叠加。
        合并所有 block 的膨胀 mask 为单个 alpha mask，一次 paste restored。
        mask 缺失的 block 用 bbox + fill_expand_ratio 矩形加入合并 mask。
        """
        w, h = img.size
        clamped_list = self._clamp_bboxes(bboxes, w, h)
        mask = build_multi_mask(w, h, clamped_list)

        img_padded, pad_info = resize_with_pad(img, self.INPUT_SIZE)
        mask_padded, _ = resize_with_pad(mask.convert("RGB"), self.INPUT_SIZE)
        mask_padded = mask_padded.convert("L")

        result_arr = self._run_inference(img_padded, mask_padded)
        inpainted = Image.fromarray(result_arr, "RGB")
        restored = restore_from_pad(inpainted, pad_info)

        # V2.1.0.4：按 mask 形状（膨胀+扩边）贴回，mask 缺失时回退矩形
        # 合并所有 block 的 alpha mask 为单个 mask，一次 paste restored
        combined_mask = Image.new("L", (w, h), 0)
        has_any = False
        draw = ImageDraw.Draw(combined_mask)
        for i, clamped in enumerate(clamped_list):
            mask_path = mask_paths[i] if mask_paths and i < len(mask_paths) else None
            # 计算总膨胀像素 = mask_dilate_px + fill_expand_ratio 转换的像素
            total_dilate = compute_total_dilate_px(
                mask_dilate_px, fill_expand_ratio, clamped,
            )
            block_mask = load_and_dilate_mask(mask_path, total_dilate, w, h)
            if block_mask is not None:
                # 合并膨胀 mask（取并集）
                combined_mask = ImageChops.lighter(combined_mask, block_mask)
                has_any = True
            else:
                # mask 缺失：用 bbox + fill_expand_ratio 矩形加入合并 mask
                if mask_path is not None:
                    paste_bbox = self._mask_path_to_paste_bbox(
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
            result_img.paste(restored, (0, 0), combined_mask)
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
        """V1.18.2 大图分块修复：小 bbox 合并 + 3 档分级 + 贴回。

        流程：
            1. merge_small_bboxes：长+宽 ≤ merge_threshold 的 bbox 贪心合并最近邻
            2. 对每个 group 调用 compute_inference_region 计算推理区域
               （档 3 在此保证 crop_bbox 与 source_bbox 的 k 倍数对齐）
            3. _infer_region：crop + 缩放（档3）+ mask + 推理 + 还原
            4. _paste_back：每个 original bbox 独立 crop + Topaz 超分（档3）+ 贴回

        V1.18.6：fill_expand_ratio 在分块模式下暂未生效（分块修复通过
        档位算法自动提供 source 上下文，扩边贴回收益有限）。
        保留参数签名是为了与 fill_many 接口一致，便于未来扩展。

        V1.19.0：mask_paths 非 None 时，贴回使用 mask 区域（+ fill_expand_ratio 膨胀）。
        V2.1.0.4：mask_dilate_px 透传给 _paste_back，mask 有效时按膨胀形状贴回。
        """
        w, h = img.size
        groups = merge_small_bboxes(
            bboxes,
            merge_threshold=self._bbox_merge_threshold,
            sum_threshold=self._bbox_sum_threshold,
        )
        # V1.19.0：建立 original bbox → mask_path 映射
        bbox_to_mask: dict[BBox, str] = {}
        if mask_paths:
            for bbox, mp in zip(bboxes, mask_paths):
                if mp is not None:
                    bbox_to_mask[bbox] = mp
        for group in groups:
            region = compute_inference_region(
                group.merged_bbox, w, h,
                side_threshold=self._bbox_side_threshold,
                sum_threshold=self._bbox_sum_threshold,
            )
            restored = self._infer_region(img, region)
            self._paste_back(
                img, restored, group, region,
                bbox_to_mask, fill_expand_ratio, mask_dilate_px,
            )
        return img

    def _infer_region(self, img: Image.Image, region: InferenceRegion) -> Image.Image:
        """单次推理：crop + 缩放 + mask + 推理，返回 restored（缩放后坐标空间）。

        返回的 restored 尺寸 = 缩放后 crop 尺寸（档 3）或原图 crop 尺寸（档 1/2）。
        贴回时调用方需自行处理坐标转换与 Topaz 超分。

        像素保持：compute_inference_region 已保证 crop_w/crop_h 整除 k，
        且 source 在 crop 中的偏移是 k 的倍数，因此 (sx - cx) // k 是精确整数。
        """
        crop = img.crop(region.crop_bbox)
        k = region.scale_factor
        if k > 1:
            # 档 3：整数比例缩放（像素保持约束，crop_w % k == 0）
            cw = region.crop_bbox[2] - region.crop_bbox[0]
            ch = region.crop_bbox[3] - region.crop_bbox[1]
            crop = crop.resize((cw // k, ch // k), Image.LANCZOS)

        # source_bbox 在 crop 坐标系内的位置（缩放后坐标）
        # 对齐保证：(sx - cx) % k == 0，// k 精确无小数
        cx1, cy1 = region.crop_bbox[0], region.crop_bbox[1]
        sx1, sy1, sx2, sy2 = region.source_bbox
        source_in_crop = (
            (sx1 - cx1) // k,
            (sy1 - cy1) // k,
            (sx2 - cx1) // k,
            (sy2 - cy1) // k,
        )
        cw, ch = crop.size
        mask = build_mask(cw, ch, source_in_crop)

        img_padded, pad_info = resize_with_pad(crop, self.INPUT_SIZE)
        mask_padded, _ = resize_with_pad(mask.convert("RGB"), self.INPUT_SIZE)
        mask_padded = mask_padded.convert("L")

        result_arr = self._run_inference(img_padded, mask_padded)
        inpainted = Image.fromarray(result_arr, "RGB")
        return restore_from_pad(inpainted, pad_info)

    def _paste_back(
        self,
        img: Image.Image,
        restored: Image.Image,
        group: BBoxGroup,
        region: InferenceRegion,
        bbox_to_mask: dict[BBox, str] | None = None,
        fill_expand_ratio: float = 0.0,
        mask_dilate_px: int = 0,
    ) -> None:
        """把推理结果贴回原图：每个 original bbox 独立 crop + 超分（档3）+ paste。

        坐标转换：original 在原图坐标 → restored 坐标（缩放后 crop 坐标系）。
        档 3：restored 中 crop 出的 source 区域需 Topaz 超分回原尺寸。

        像素保持：(orig - crop_start) // k 是精确整数，cropped 尺寸严格等于
        (orig_w // k, orig_h // k)，Topaz 超分用 --width/--height 精确指定原尺寸。

        V1.19.0：bbox_to_mask 非 None 时，贴回使用 mask 区域（+ fill_expand_ratio 膨胀）。
        V2.1.0.4：mask 有效时按膨胀后 mask 形状贴回（非矩形），三者叠加。
        mask 缺失时回退矩形贴回。needs_upscale 场景 mask 也同步缩放。
        """
        cx1, cy1 = region.crop_bbox[0], region.crop_bbox[1]
        k = region.scale_factor
        img_w, img_h = img.size
        for orig in group.originals:
            mask_path = bbox_to_mask.get(orig) if bbox_to_mask else None
            # V2.1.0.4：计算总膨胀像素，加载并膨胀 mask
            total_dilate = compute_total_dilate_px(
                mask_dilate_px, fill_expand_ratio, orig,
            )
            block_mask = load_and_dilate_mask(mask_path, total_dilate, img_w, img_h)
            # V1.19.0：确定贴回 bbox（mask 优先，否则原 bbox + fill_expand_ratio）
            if mask_path is not None:
                paste_bbox = self._mask_path_to_paste_bbox(
                    mask_path, orig, fill_expand_ratio, img_w, img_h,
                )
            elif fill_expand_ratio > 0:
                paste_bbox = expand_bbox(orig, fill_expand_ratio, img_w, img_h)
            else:
                paste_bbox = orig
            # paste_bbox 在 restored（缩放后 crop 坐标系）的位置
            ox1 = (paste_bbox[0] - cx1) // k
            oy1 = (paste_bbox[1] - cy1) // k
            ox2 = (paste_bbox[2] - cx1) // k
            oy2 = (paste_bbox[3] - cy1) // k
            # clamp 到 restored 边界（边缘情况下 crop 可能被图像边界截断）
            rw, rh = restored.size
            ox1 = max(0, min(ox1, rw))
            oy1 = max(0, min(oy1, rh))
            ox2 = max(0, min(ox2, rw))
            oy2 = max(0, min(oy2, rh))
            if ox2 <= ox1 or oy2 <= oy1:
                continue
            cropped = restored.crop((ox1, oy1, ox2, oy2))
            # 档 3：Topaz 超分回 paste_bbox 原尺寸
            if region.needs_upscale:
                target_w = paste_bbox[2] - paste_bbox[0]
                target_h = paste_bbox[3] - paste_bbox[1]
                cropped = self._upscale(cropped, target_w, target_h)
            # V2.1.0.4：mask 有效时按 mask alpha 贴回，否则矩形贴回
            if block_mask is not None:
                # mask 是原图坐标系，crop 到 paste_bbox 区域
                mask_crop = block_mask.crop(paste_bbox)
                if region.needs_upscale:
                    # mask 也缩放到 cropped 尺寸（与 restored crop 同步）
                    mask_crop = mask_crop.resize(cropped.size, Image.LANCZOS)
                img.paste(cropped, (paste_bbox[0], paste_bbox[1]), mask_crop)
            else:
                img.paste(cropped, (paste_bbox[0], paste_bbox[1]))

    def _upscale(self, image: Image.Image, target_w: int, target_h: int) -> Image.Image:
        """Topaz 超分；不可用时用 LANCZOS 兜底（仅档 3，保证尺寸精确）。

        像素保持：Topaz 用 --width/--height 精确指定 (target_w, target_h)，
        强制零误差输出。LANCZOS 兜底也 resize 到精确尺寸。
        """
        if self._topaz_exe_path and topaz_available(self._topaz_exe_path):
            try:
                return topaz_upscale(image, target_w, target_h, self._topaz_exe_path)
            except (RuntimeError, FileNotFoundError, OSError) as e:
                logger.warning("Topaz 超分失败，回退 LANCZOS: %s", e)
        return image.resize((target_w, target_h), Image.LANCZOS)

    def _mask_path_to_paste_bbox(
        self,
        mask_path: str,
        fallback_bbox: BBox,
        fill_expand_ratio: float,
        img_w: int,
        img_h: int,
    ) -> BBox:
        """V2.0.4.4：委托给公共 mask_to_fill_bbox（消除重复实现）。"""
        return mask_to_fill_bbox(mask_path, fallback_bbox, fill_expand_ratio, img_w, img_h)
