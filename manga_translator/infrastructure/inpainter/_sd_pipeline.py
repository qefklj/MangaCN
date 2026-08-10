"""SD 修复后端的 bbox 预处理管线：清洗、合并、canvas 生成、mask 构建。

V2.3.5.4：从 LargeImageMixin 独立，专为 SD 1.5 设计。
提供纯函数式 bbox 处理，便于未来扩展 SDXL（修改 TARGET_AREA 等全局常量即可）。

设计原则：
- 纯函数，不持有状态
- 输入 bbox 列表 + 图像尺寸，输出 group/canvas/mask 信息
- 所有参数集中管理，不散落在各处
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

from .base import BBox, clamp_bbox

logger = logging.getLogger(__name__)

# =============================================================================
# 参数常量
# =============================================================================

# bbox 清洗
BBOX_MIN_W = 4
BBOX_MIN_H = 4
BBOX_MIN_AREA = 16

# 小 bbox 判定
SMALL_SHORT_SIDE = 128
SMALL_AREA = 16384

# bbox 合并
MERGE_GAP_MAX = 48
MERGE_CANDIDATE_AREA_MAX_FACTOR = 4.0
MERGE_CANDIDATE_AREA_MIN_LIMIT = 16384
MERGE_AREA_RATIO_MAX = 2.0
MERGE_ASPECT_MAX = 3.0
MERGE_LONG_SIDE_MAX = 1024
MERGE_COUNT_MAX = 6

# canvas 扩边（V2.3.8.5：PAD_MIN 56px，保证每边至少 56px 上下文）
PAD_MIN = 56
PAD_MAX = 96
PAD_RATIO = 0.25
ASPECT_MAX = 3.0
MIN_CANVAS_SIDE = 256
ALIGN = 64

# SD 输入尺寸
TARGET_AREA = 262144          # 512×512
TARGET_MAX_SIDE = 768
TARGET_MIN_SIDE = 256
MAX_UPSCALE = 2.0
SPLIT_DOWNSCALE_THRESHOLD = 0.5

# 分块（V2.3.8.5：重叠 72px，保证 tile 间上下文衔接）
TILE_SIZE = 512
TILE_OVERLAP = 72
TILE_STRIDE = 440

# mask 贴回
# V2.3.8.6：推理蒙版与贴回蒙版统一使用 SD 膨胀系数（设置页配置：
# 长边比例 0.015 ≈ 27px 或固定像素），覆盖背景边缘给 SD 生成锚点，
# 避免蒙版仅覆盖笔画时生成灰色。
PASTE_FEATHER = 2
BLACK_PAD_VALUE = (0, 0, 0)


# =============================================================================
# 数据类
# =============================================================================


@dataclass
class SDBboxGroup:
    """SD 修复的 bbox 组。

    merged_bbox: 组内所有 bbox 的外接矩形
    originals: 组内原始 bbox 列表
    is_small: 是否为未合并小 bbox（仅 1 个且 is_small_bbox）
    """
    merged_bbox: BBox
    originals: list[BBox]
    is_small: bool = False


@dataclass
class SDCanvas:
    """单个 group 的 crop 画布信息。

    canvas_bbox: 画布在原图上的 bbox（含 padding）
    canvas_w: 对齐后的画布宽度
    canvas_h: 对齐后的画布高度
    offset_x: group_bbox 左上角在画布中的 x 偏移
    offset_y: group_bbox 左上角在画布中的 y 偏移
    is_small: 是否为未合并小 bbox 的画布
    canvas_image: 从原图提取的画布图像（越界区域黑色填充）
    """
    canvas_bbox: BBox
    canvas_w: int
    canvas_h: int
    offset_x: int
    offset_y: int
    is_small: bool = False
    canvas_image: Image.Image | None = None


# =============================================================================
# bbox 清洗
# =============================================================================


def clean_bboxes(bboxes: list[BBox], img_w: int, img_h: int) -> list[BBox]:
    """清洗 bbox：clamp 到边界 + 过滤过小 bbox。"""
    result: list[BBox] = []
    for bbox in bboxes:
        x1, y1, x2, y2 = clamp_bbox(bbox, img_w, img_h)
        w = x2 - x1
        h = y2 - y1
        if w < BBOX_MIN_W or h < BBOX_MIN_H:
            continue
        if w * h < BBOX_MIN_AREA:
            continue
        result.append((x1, y1, x2, y2))
    return result


# =============================================================================
# 小 bbox 判定
# =============================================================================


def is_small_bbox(bbox: BBox) -> bool:
    """min(w,h) < 128 或 area < 16384 视为小 bbox。"""
    w = bbox[2] - bbox[0]
    h = bbox[3] - bbox[1]
    return min(w, h) < SMALL_SHORT_SIDE or w * h < SMALL_AREA


# =============================================================================
# bbox 合并
# =============================================================================


def _edge_gap(a: BBox, b: BBox) -> int:
    """两个 bbox 的边缘距离（相交时为 0）。"""
    gap_x = max(0, a[0] - b[2], b[0] - a[2])
    gap_y = max(0, a[1] - b[3], b[1] - a[3])
    return max(gap_x, gap_y)


def _union_bbox(a: BBox, b: BBox) -> BBox:
    """两个 bbox 的外接矩形。"""
    return (
        min(a[0], b[0]),
        min(a[1], b[1]),
        max(a[2], b[2]),
        max(a[3], b[3]),
    )


def _bbox_area(bbox: BBox) -> int:
    return (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])


def merge_small_bboxes_sd(bboxes: list[BBox]) -> list[SDBboxGroup]:
    """Qwen 风格的小 bbox 合并。

    流程：
    1. 小 bbox 按面积升序排列
    2. 每个小 bbox 作为种子，查找满足距离+面积条件的候选
    3. 合并后校验硬性条件（面积比 ≤ 2.0, 宽高比 ≤ 3.0, 长边 ≤ 1024, 最多 6 个）
    4. 未合并小 bbox 成为独立 group（标记 is_small=True）
    5. 大 bbox 成为独立 group（is_small=False）
    """
    if not bboxes:
        return []

    # 分类
    small_indices = [i for i, b in enumerate(bboxes) if is_small_bbox(b)]
    large_indices = [i for i, b in enumerate(bboxes) if not is_small_bbox(b)]

    # 小 bbox 按面积升序
    small_indices.sort(key=lambda i: _bbox_area(bboxes[i]))

    assigned = [False] * len(bboxes)
    groups: list[SDBboxGroup] = []

    # 合并小 bbox
    for seed_idx in small_indices:
        if assigned[seed_idx]:
            continue
        assigned[seed_idx] = True
        seed = bboxes[seed_idx]
        seed_area = _bbox_area(seed)

        group = [seed]
        group_bbox = seed
        group_area_sum = seed_area
        base_area = seed_area

        while len(group) < MERGE_COUNT_MAX:
            best_candidate: BBox | None = None
            best_candidate_idx = -1
            best_gap = float("inf")
            best_area = float("inf")

            for j, bbox in enumerate(bboxes):
                if assigned[j]:
                    continue
                gap = _edge_gap(group_bbox, bbox)
                if gap > MERGE_GAP_MAX:
                    continue
                bbox_area = _bbox_area(bbox)
                candidate_limit = max(
                    base_area * MERGE_CANDIDATE_AREA_MAX_FACTOR,
                    MERGE_CANDIDATE_AREA_MIN_LIMIT,
                )
                if bbox_area > candidate_limit:
                    continue
                # 按 gap 最小、面积最小排序
                if gap < best_gap or (gap == best_gap and bbox_area < best_area):
                    best_candidate = bbox
                    best_candidate_idx = j
                    best_gap = gap
                    best_area = bbox_area

            if best_candidate is None:
                break

            # 校验合并条件
            merged = _union_bbox(group_bbox, best_candidate)
            merged_w = merged[2] - merged[0]
            merged_h = merged[3] - merged[1]
            merged_area = merged_w * merged_h
            new_area_sum = group_area_sum + best_area

            if merged_area / new_area_sum > MERGE_AREA_RATIO_MAX:
                break
            if max(merged_w, merged_h) / min(merged_w, merged_h) > MERGE_ASPECT_MAX:
                break
            if max(merged_w, merged_h) > MERGE_LONG_SIDE_MAX:
                break

            # 执行合并
            assigned[best_candidate_idx] = True
            group.append(best_candidate)
            group_bbox = merged
            group_area_sum = new_area_sum

        groups.append(SDBboxGroup(
            merged_bbox=group_bbox,
            originals=group,
            is_small=len(group) == 1 and is_small_bbox(group[0]),
        ))

    # 未分配的大 bbox 成为独立 group
    for idx in large_indices:
        if not assigned[idx]:
            bbox = bboxes[idx]
            groups.append(SDBboxGroup(
                merged_bbox=bbox,
                originals=[bbox],
                is_small=False,
            ))

    # 按阅读顺序排序（从上到下，从右到左）
    groups.sort(key=lambda g: (g.merged_bbox[1], -g.merged_bbox[0]))
    return groups


# =============================================================================
# Canvas 生成
# =============================================================================


def _ceil64(x: int) -> int:
    """向上对齐到 64 的倍数。"""
    return ((x + ALIGN - 1) // ALIGN) * ALIGN


def compute_canvas(
    group_bbox: BBox,
    is_small: bool,
    img_w: int,
    img_h: int,
) -> SDCanvas:
    """为单个 group 生成 canvas 画布信息。

    未合并小 bbox：
        - 每侧 32px 固定 padding
        - 画布短边 ≥ 256px
        - 越界区域用黑色填充
    普通 group：
        - padding = clamp(min_side × 0.25, 32, 96)
        - 越界区域用边缘复制填充
    """
    gw = group_bbox[2] - group_bbox[0]
    gh = group_bbox[3] - group_bbox[1]

    if is_small:
        req_w = gw + 2 * PAD_MIN
        req_h = gh + 2 * PAD_MIN
    else:
        short_side = min(gw, gh)
        pad = int(short_side * PAD_RATIO)
        pad = max(PAD_MIN, min(PAD_MAX, pad))
        req_w = gw + 2 * pad
        req_h = gh + 2 * pad

    # 强制宽高比 ≤ 3.0
    if max(req_w, req_h) / min(req_w, req_h) > ASPECT_MAX:
        if req_w > req_h:
            req_h = math.ceil(req_w / ASPECT_MAX)
        else:
            req_w = math.ceil(req_h / ASPECT_MAX)

    # 对齐到 64 倍数
    canvas_w = _ceil64(req_w)
    canvas_h = _ceil64(req_h)

    # V2.3.8.5 过小补黑：所有 group 短边强制 ≥ MIN_CANVAS_SIDE，
    # 不足部分由 extract_canvas_image 用黑色像素填充（避免小 canvas 放大推理导致模糊）
    if canvas_w < MIN_CANVAS_SIDE:
        canvas_w = MIN_CANVAS_SIDE
    if canvas_h < MIN_CANVAS_SIDE:
        canvas_h = MIN_CANVAS_SIDE
    canvas_w = _ceil64(canvas_w)
    canvas_h = _ceil64(canvas_h)

    # group_bbox 在画布中居中
    offset_x = (canvas_w - gw) // 2
    offset_y = (canvas_h - gh) // 2

    # 画布在原图上的理论区域
    cx1 = group_bbox[0] - offset_x
    cy1 = group_bbox[1] - offset_y
    cx2 = cx1 + canvas_w
    cy2 = cy1 + canvas_h

    canvas_bbox = (cx1, cy1, cx2, cy2)
    return SDCanvas(
        canvas_bbox=canvas_bbox,
        canvas_w=canvas_w,
        canvas_h=canvas_h,
        offset_x=offset_x,
        offset_y=offset_y,
        is_small=is_small,
    )


def extract_canvas_image(
    img: Image.Image,
    canvas: SDCanvas,
) -> Image.Image:
    """从原图提取 canvas 画布图像。

    未合并小 bbox：越界区域用黑色填充。
    普通 group：越界区域用边缘复制填充。
    """
    w, h = img.size
    cx1, cy1, cx2, cy2 = canvas.canvas_bbox

    # 创建黑色画布
    canvas_img = Image.new("RGB", (canvas.canvas_w, canvas.canvas_h), BLACK_PAD_VALUE)

    # 与原图重叠的区域
    ox1 = max(0, cx1)
    oy1 = max(0, cy1)
    ox2 = min(w, cx2)
    oy2 = min(h, cy2)

    if ox2 > ox1 and oy2 > oy1:
        overlap = img.crop((ox1, oy1, ox2, oy2))
        canvas_img.paste(overlap, (ox1 - cx1, oy1 - cy1))

    # 普通 group：边缘复制填充越界区域
    if not canvas.is_small:
        canvas_arr = np.array(canvas_img)
        # 找到黑色填充区域（原图越界区域）
        # 使用与原图重叠区域的边界做边缘复制
        overlap_left = ox1 - cx1
        overlap_top = oy1 - cy1
        overlap_right = ox2 - cx1
        overlap_bottom = oy2 - cy1

        # 上边缘复制
        if overlap_top > 0 and overlap_bottom > overlap_top:
            edge_row = canvas_arr[overlap_top, overlap_left:overlap_right]
            for y in range(overlap_top):
                canvas_arr[y, overlap_left:overlap_right] = edge_row

        # 下边缘复制
        if overlap_bottom < canvas.canvas_h and overlap_top < overlap_bottom:
            edge_row = canvas_arr[overlap_bottom - 1, overlap_left:overlap_right]
            for y in range(overlap_bottom, canvas.canvas_h):
                canvas_arr[y, overlap_left:overlap_right] = edge_row

        # 左边缘复制
        if overlap_left > 0:
            edge_col = canvas_arr[overlap_top:overlap_bottom, overlap_left]
            for x in range(overlap_left):
                canvas_arr[overlap_top:overlap_bottom, x] = edge_col

        # 右边缘复制
        if overlap_right < canvas.canvas_w:
            edge_col = canvas_arr[overlap_top:overlap_bottom, overlap_right - 1]
            for x in range(overlap_right, canvas.canvas_w):
                canvas_arr[overlap_top:overlap_bottom, x] = edge_col

        canvas_img = Image.fromarray(canvas_arr)

    return canvas_img


# =============================================================================
# SD 输入尺寸计算
# =============================================================================


def _round64(x: float) -> int:
    """四舍五入到 64 的倍数。"""
    return int(round(x / 64.0) * 64)


def compute_sd_input_size(
    canvas_w: int,
    canvas_h: int,
) -> tuple[int, int, bool]:
    """计算 SD 输入尺寸，返回 (target_w, target_h, needs_split)。

    needs_split=True 时，(target_w, target_h) 为 (0, 0)，调用方应走分块流程。
    """
    canvas_area = canvas_w * canvas_h
    scale = math.sqrt(TARGET_AREA / canvas_area)

    if scale > MAX_UPSCALE:
        scale = MAX_UPSCALE

    if scale < SPLIT_DOWNSCALE_THRESHOLD:
        return 0, 0, True  # 需要分块

    target_w = canvas_w * scale
    target_h = canvas_h * scale

    # 限制长边
    if max(target_w, target_h) > TARGET_MAX_SIDE:
        limit_scale = TARGET_MAX_SIDE / max(target_w, target_h)
        target_w *= limit_scale
        target_h *= limit_scale

    # 限制短边
    if min(target_w, target_h) < TARGET_MIN_SIDE:
        min_scale = TARGET_MIN_SIDE / min(target_w, target_h)
        target_w *= min_scale
        target_h *= min_scale

    # 对齐到 64 倍数
    target_w = max(64, min(TARGET_MAX_SIDE, _round64(target_w)))
    target_h = max(64, min(TARGET_MAX_SIDE, _round64(target_h)))

    return int(target_w), int(target_h), False


# =============================================================================
# mask 加载与变换
# =============================================================================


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


def _rect_mask(bbox: BBox, img_w: int, img_h: int) -> np.ndarray:
    """生成 bbox 矩形区域的 mask（全 255）。"""
    mask = np.zeros((img_h, img_w), dtype=np.uint8)
    x1, y1, x2, y2 = clamp_bbox(bbox, img_w, img_h)
    mask[y1:y2, x1:x2] = 255
    return mask


def _crop_to_canvas(mask: np.ndarray, canvas_bbox: BBox) -> np.ndarray:
    """将全图尺寸 mask 裁剪到 canvas 区域。

    超出 canvas 的部分丢弃，canvas 中在原图外的部分填 0。
    """
    cx1, cy1, cx2, cy2 = canvas_bbox
    img_h, img_w = mask.shape
    canvas_h = cy2 - cy1
    canvas_w = cx2 - cx1

    result = np.zeros((canvas_h, canvas_w), dtype=np.uint8)

    # 与原图重叠的区域
    ox1 = max(0, cx1)
    oy1 = max(0, cy1)
    ox2 = min(img_w, cx2)
    oy2 = min(img_h, cy2)

    if ox2 > ox1 and oy2 > oy1:
        result[oy1 - cy1:oy2 - cy1, ox1 - cx1:ox2 - cx1] = mask[oy1:oy2, ox1:ox2]

    return result


def _expand_text_mask(mask: np.ndarray, dilate_px: int) -> np.ndarray:
    """对文字 mask 做固定像素二值膨胀。

    V2.3.8.4：移除基于 mask 外接矩形尺寸的比例膨胀。原比例膨胀对狭长
    bbox（如竖排特效字，长边可达近千像素）会把 mask 放大到覆盖整个 bbox，
    造成"bbox+上下文级"修复/填回。膨胀量完全由设置页"Mask 膨胀像素"
    （mask_dilate_px）控制。

    V2.3.9.1：修复膨胀量减半 bug——cv2.dilate 的膨胀半径是 kernel 尺寸的
    一半（kernel (d,d) 实际只膨胀 d/2 像素），原实现导致设置页"SD 蒙版
    膨胀系数"实际效果减半，填回范围接近文字块大小。kernel 改为
    (2*dilate_px+1, 2*dilate_px+1)，使水平/垂直方向膨胀量 = dilate_px。

    Args:
        mask: uint8 0/255 文字 mask
        dilate_px: 固定膨胀像素（<= 0 时不膨胀）

    Returns:
        膨胀后的 mask（dilate_px <= 0 时原样返回）
    """
    if dilate_px <= 0:
        return mask
    # V2.3.9.1：kernel 直径 = 2*dilate_px+1（cv2 半径 = (size-1)//2 = dilate_px）
    kernel = np.ones((2 * dilate_px + 1, 2 * dilate_px + 1), dtype=np.uint8)
    return cv2.dilate(mask, kernel, iterations=1)


# =============================================================================
# mask 构建（SD 推理用 + 贴回用）
# =============================================================================


def _zero_out_of_bounds(
    mask_np: np.ndarray,
    canvas: SDCanvas,
    img_w: int,
    img_h: int,
) -> None:
    """将 canvas 中原图边界外（越界黑色填充区）的 mask 置 0。

    V2.3.7 从 build_group_masks 抽取：推理 mask（bbox 矩形）与贴回 mask
    （文字 mask 膨胀）共用同一越界剔除逻辑，避免两处重复实现。
    """
    canvas_w = canvas.canvas_w
    canvas_h = canvas.canvas_h
    cx1, cy1, cx2, cy2 = canvas.canvas_bbox
    overlap_left = max(0, cx1) - cx1 if cx1 < 0 else 0
    overlap_top = max(0, cy1) - cy1 if cy1 < 0 else 0
    overlap_right = canvas_w - (cx2 - img_w) if cx2 > img_w else canvas_w
    overlap_bottom = canvas_h - (cy2 - img_h) if cy2 > img_h else canvas_h
    # 左边界外
    if overlap_left > 0:
        mask_np[:, :overlap_left] = 0
    # 上边界外
    if overlap_top > 0:
        mask_np[:overlap_top, :] = 0
    # 右边界外
    if overlap_right < canvas_w:
        mask_np[:, overlap_right:] = 0
    # 下边界外
    if overlap_bottom < canvas_h:
        mask_np[overlap_bottom:, :] = 0


def build_group_masks(
    group: SDBboxGroup,
    canvas: SDCanvas,
    img_w: int,
    img_h: int,
    bbox_to_mask: dict[BBox, str | None],
    target_w: int | None = None,
    target_h: int | None = None,
    mask_dilate_px: int = 0,
) -> tuple[np.ndarray, np.ndarray]:
    """构建 group 的 SD mask 和 paste mask。

    Args:
        group: bbox 组
        canvas: 画布信息
        img_w, img_h: 原图尺寸
        bbox_to_mask: bbox → mask_path 映射
        target_w, target_h: SD 目标尺寸（None 时使用 canvas 尺寸，即 paste mask）
        mask_dilate_px: V2.3.8.4 设置页"Mask 膨胀像素"透传，唯一膨胀来源
            （固定像素膨胀，代码不做任何比例膨胀）

    Returns:
        (sd_mask, paste_mask):
            sd_mask: (target_h, target_w) uint8，0/255，SD 推理用
            paste_mask: (canvas_h, canvas_w) uint8，0/255，贴回用
    """
    canvas_w = canvas.canvas_w
    canvas_h = canvas.canvas_h

    # V2.3.8.6：文字 mask 蒙版，推理蒙版与贴回蒙版统一使用 SD 膨胀系数
    # （mask_dilate_px，由设置页配置：长边比例 0.015 或固定像素）。
    accumulated = np.zeros((canvas_h, canvas_w), dtype=np.uint8)

    for bbox in group.originals:
        mask_path = bbox_to_mask.get(bbox)
        # 加载文字 mask
        text_mask = _load_text_mask(mask_path, bbox, img_w, img_h)
        if text_mask is None:
            text_mask = _rect_mask(bbox, img_w, img_h)
        # 裁剪到 canvas 坐标系
        canvas_mask = _crop_to_canvas(text_mask, canvas.canvas_bbox)
        # 统一膨胀（推理 = 贴回 = SD 膨胀系数）
        expanded = _expand_text_mask(canvas_mask, mask_dilate_px)
        # 合并
        accumulated = np.maximum(accumulated, expanded)

    # 黑色填充区域强制不参与修复
    _zero_out_of_bounds(accumulated, canvas, img_w, img_h)

    paste_mask = accumulated.copy()

    # 缩放到 SD 目标尺寸
    if target_w is not None and target_h is not None:
        sd_mask = cv2.resize(accumulated, (target_w, target_h), interpolation=cv2.INTER_NEAREST)
        sd_mask = (sd_mask > 127).astype(np.uint8) * 255
    else:
        sd_mask = accumulated

    return sd_mask, paste_mask


def feather_mask(mask: np.ndarray, radius: int = PASTE_FEATHER) -> np.ndarray:
    """对 mask 做羽化（高斯模糊），返回 float32 数组 [0, 1]。"""
    if radius <= 0:
        return (mask > 127).astype(np.float32)
    blurred = cv2.GaussianBlur(mask.astype(np.float32), (0, 0), sigmaX=radius)
    return blurred / 255.0


# =============================================================================
# 分块
# =============================================================================


def compute_tiles(
    canvas_w: int,
    canvas_h: int,
) -> list[tuple[int, int, int, int]]:
    """计算 canvas 的分块网格，返回 [(x, y, x+tile, y+tile), ...]。

    每个 tile 固定 TILE_SIZE × TILE_SIZE，stride = TILE_STRIDE。
    边缘 tile 超出 canvas 的部分补齐到 TILE_SIZE。
    """
    tiles: list[tuple[int, int, int, int]] = []
    for y in range(0, max(canvas_h, TILE_SIZE), TILE_STRIDE):
        for x in range(0, max(canvas_w, TILE_SIZE), TILE_STRIDE):
            x1 = x
            y1 = y
            x2 = x + TILE_SIZE
            y2 = y + TILE_SIZE
            # 限制到 canvas 边界
            x1 = max(0, min(x1, canvas_w))
            y1 = max(0, min(y1, canvas_h))
            x2 = max(0, min(x2, canvas_w))
            y2 = max(0, min(y2, canvas_h))
            if x2 > x1 and y2 > y1:
                tiles.append((x1, y1, x2, y2))
    return tiles


def blend_tile(
    canvas: np.ndarray,
    tile_result: np.ndarray,
    tile_bbox: tuple[int, int, int, int],
    overlap: int = TILE_OVERLAP,
) -> None:
    """将单个 tile 的推理结果融合到 canvas 中（重叠区线性融合）。"""
    tx1, ty1, tx2, ty2 = tile_bbox
    tile_h = ty2 - ty1
    tile_w = tx2 - tx1

    # 生成权重图（线性渐变）
    weight = np.ones((tile_h, tile_w), dtype=np.float32)

    # 左重叠区渐变
    if tx1 > 0:
        overlap_w = min(overlap, tile_w)
        for x in range(overlap_w):
            weight[:, x] = x / overlap_w

    # 右重叠区渐变
    if tx2 < canvas.shape[1]:
        overlap_w = min(overlap, tile_w)
        for x in range(tile_w - overlap_w, tile_w):
            weight[:, x] = (tile_w - 1 - x) / overlap_w

    # 上重叠区渐变
    if ty1 > 0:
        overlap_h = min(overlap, tile_h)
        for y in range(overlap_h):
            weight[y, :] = weight[y, :] * (y / overlap_h)

    # 下重叠区渐变
    if ty2 < canvas.shape[0]:
        overlap_h = min(overlap, tile_h)
        for y in range(tile_h - overlap_h, tile_h):
            weight[y, :] = weight[y, :] * ((tile_h - 1 - y) / overlap_h)

    # 融合
    weight = np.clip(weight, 0, 1)
    canvas_slice = canvas[ty1:ty2, tx1:tx2]
    tile_resized = cv2.resize(tile_result, (tile_w, tile_h))
    blended = canvas_slice * (1 - weight[..., np.newaxis]) + tile_resized * weight[..., np.newaxis]
    canvas[ty1:ty2, tx1:tx2] = blended.astype(np.uint8)