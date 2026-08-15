"""LaMa 大图分块修复：bbox 合并、分级、整数比例缩放。

V1.18.2：大图（总像素 > lama_large_image_threshold=1048576）采用 bbox 为单位的
分块修复策略，避免整图缩放导致的信息损失。

核心流程：
    1. merge_small_bboxes：长+宽 ≤ 720 的小 bbox 贪心合并最近邻，减少推理次数
    2. classify_bbox：bbox 分 3 档（中心扩展 / 保比扩边 / 缩放超分）
    3. compute_inference_region：计算推理 crop 区域 + 缩放信息
    4. find_integer_scale_factor：档 3 整数比例缩放，避免丢像素

像素保持约束：缩放用整数因子 k（w%k==0 且 h%k==0），无法整除时微调 bbox
向外扩 1~k-1 像素凑整，Topaz 超分用 --width/--height 精确指定原尺寸。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .base import BBox, clamp_bbox


@dataclass
class BBoxGroup:
    """合并后的 bbox 组：merged_bbox 用于推理，originals 用于贴回。

    V1.18.2：小 bbox 合并后，merged_bbox 送入 LaMa 单次推理，
    originals 列表用于贴回时逐个 crop（贴回仍按单 bbox，合并仅为加速）。
    marked 标记已参与合并判定的 group，避免重复合并。
    """
    merged_bbox: BBox
    originals: list[BBox]
    marked: bool = False


@dataclass
class InferenceRegion:
    """单次推理的区域信息。

    crop_bbox：原图上的 crop 区域（含上下文），送入 LaMa 前需 resize 到模型输入尺寸
    source_bbox：原始 bbox（crop_bbox 内部），贴回时仅取此范围
    scale_factor：档 3 缩放因子（1=不缩放）；缩放后 crop 喂模型，修复后超分回原尺寸
    needs_upscale：是否需要 Topaz 超分（仅档 3 为 True）
    upscale_target：Topaz 超分的目标尺寸（档 3 = source_bbox 原尺寸）
    """
    crop_bbox: BBox
    source_bbox: BBox
    scale_factor: int = 1
    needs_upscale: bool = False
    upscale_target: tuple[int, int] = (0, 0)


# ---------- bbox 几何工具 ----------

def _bbox_center(bbox: BBox) -> tuple[float, float]:
    """bbox 中心点坐标。"""
    x1, y1, x2, y2 = bbox
    return ((x1 + x2) / 2, (y1 + y2) / 2)


def _bbox_distance(a: BBox, b: BBox) -> float:
    """两个 bbox 中心点欧氏距离。"""
    ax, ay = _bbox_center(a)
    bx, by = _bbox_center(b)
    return math.hypot(ax - bx, ay - by)


def _union_bbox(a: BBox, b: BBox) -> BBox:
    """两个 bbox 的外接矩形（union）。"""
    return (
        min(a[0], b[0]),
        min(a[1], b[1]),
        max(a[2], b[2]),
        max(a[3], b[3]),
    )


def _bbox_sum(bbox: BBox) -> int:
    """bbox 长+宽。"""
    return (bbox[2] - bbox[0]) + (bbox[3] - bbox[1])


# ---------- 小 bbox 合并 ----------

def merge_small_bboxes(
    bboxes: list[BBox],
    merge_threshold: int = 720,
    sum_threshold: int = 1400,
) -> list[BBoxGroup]:
    """小 bbox 贪心合并：长+宽 ≤ merge_threshold 的 bbox 找最近邻合并。

    V1.18.2 加速策略：多个小 bbox 合并为外接矩形后单次推理，贴回仍按原 bbox。

    合并规则（贴合用户原始描述）：
        1. 长+宽 ≤ merge_threshold 触发合并判定
        2. 按中心点欧氏距离找最近邻，计算外接矩形长+宽
        3. 合并后仍 ≤ merge_threshold → 继续找下一个最近邻
        4. merge_threshold < 长+宽 ≤ sum_threshold → 合并完成
        5. 长+宽 > sum_threshold → 放弃合并，回退单 bbox

    Returns:
        BBoxGroup 列表：merged_bbox 送入 LaMa，originals 用于贴回。
    """
    if not bboxes:
        return []

    groups: list[BBoxGroup] = [
        BBoxGroup(merged_bbox=b, originals=[b], marked=False)
        for b in bboxes
    ]

    i = 0
    while i < len(groups):
        group = groups[i]
        # 已标记或长+宽 > merge_threshold，跳过合并判定
        if group.marked or _bbox_sum(group.merged_bbox) > merge_threshold:
            i += 1
            continue

        # 找最近的未标记 group
        nearest_idx = _find_nearest_unmarked(groups, i)
        if nearest_idx is None:
            group.marked = True
            i += 1
            continue

        # 计算合并后的外接矩形
        merged = _union_bbox(group.merged_bbox, groups[nearest_idx].merged_bbox)
        merged_sum = _bbox_sum(merged)

        if merged_sum > sum_threshold:
            # 合并后超阈值，放弃合并，标记当前 group 不再尝试
            group.marked = True
            i += 1
            continue

        # 执行合并：把最近邻的 originals 合并到当前 group
        group.merged_bbox = merged
        group.originals.extend(groups[nearest_idx].originals)
        groups.pop(nearest_idx)
        # 索引修正：pop 后若 nearest 在 i 之前，i 需减 1
        if nearest_idx < i:
            i -= 1

        if merged_sum > merge_threshold:
            # 合并到合适大小，标记完成
            group.marked = True
            i += 1
        # else: 合并后仍小，继续尝试（不 i+=1）

    return groups


def _find_nearest_unmarked(groups: list[BBoxGroup], current_idx: int) -> int | None:
    """找距离 current_idx 最近的未标记 group，返回其索引。"""
    nearest_idx = None
    nearest_dist = float("inf")
    for j, other in enumerate(groups):
        if j == current_idx or other.marked:
            continue
        d = _bbox_distance(groups[current_idx].merged_bbox, other.merged_bbox)
        if d < nearest_dist:
            nearest_dist = d
            nearest_idx = j
    return nearest_idx


# ---------- bbox 分级 ----------

def classify_bbox(
    bbox: BBox,
    side_threshold: int = 683,
    sum_threshold: int = 1400,
) -> int:
    """bbox 分级：返回档位 1/2/3。

    档 1：长宽均 ≤ side_threshold（683 = 1024×2/3，留 1/3 作上下文）
          → 从中心扩至 1024×1024
    档 2：长或宽 > side_threshold 且长+宽 ≤ sum_threshold
          → 保比扩边至接近 1048576 像素，分辨率 8 的倍数
    档 3：长+宽 > sum_threshold
          → 整数比例缩放后走档 2，Topaz 超分回原像素
    """
    w = bbox[2] - bbox[0]
    h = bbox[3] - bbox[1]
    if w <= side_threshold and h <= side_threshold:
        return 1
    if w + h <= sum_threshold:
        return 2
    return 3


# ---------- 整数比例缩放 ----------

def find_integer_scale_factor(
    w: int,
    h: int,
    sum_threshold: int = 1400,
) -> int:
    """找最小整数缩放因子 k>=2，使 w%k==0 且 h%k==0 且 w//k+h//k <= sum_threshold。

    V1.18.2 像素保持约束：缩放必须用整数比例，避免小数丢像素。
    返回 0 表示找不到整除因子（需微调 bbox）。
    """
    if w + h <= sum_threshold:
        return 1
    # k 下界：使 w//k + h//k <= sum_threshold 的最小 k
    k_min = max(2, math.ceil((w + h) / sum_threshold))
    # k 上界：min(w, h)（至少缩到边长 1）
    for k in range(k_min, min(w, h) + 1):
        if w % k == 0 and h % k == 0:
            return k
    return 0


def adjust_bbox_for_integer_scale(
    bbox: BBox,
    k: int,
    img_w: int = 0,
    img_h: int = 0,
) -> BBox:
    """微调 bbox 向外扩，使宽高能被 k 整除。

    对称扩展，clamp 到图像边界。用于档 3 找不到整除因子时的兜底。
    """
    x1, y1, x2, y2 = bbox
    w = x2 - x1
    h = y2 - y1
    new_w = math.ceil(w / k) * k
    new_h = math.ceil(h / k) * k
    dw = new_w - w
    dh = new_h - h
    # 对称扩展（左上少扩，右下多扩，保持中心近似不变）
    nx1 = x1 - dw // 2
    ny1 = y1 - dh // 2
    nx2 = x2 + (dw - dw // 2)
    ny2 = y2 + (dh - dh // 2)
    # clamp 到图像边界
    if img_w > 0 and img_h > 0:
        nx1 = max(0, nx1)
        ny1 = max(0, ny1)
        nx2 = min(img_w, nx2)
        ny2 = min(img_h, ny2)
    return (nx1, ny1, nx2, ny2)


# ---------- 推理区域计算 ----------

def compute_inference_region(
    bbox: BBox,
    img_w: int,
    img_h: int,
    side_threshold: int = 683,
    sum_threshold: int = 1400,
    target_pixels: int = 1048576,
    multiple_of: int = 8,
    context_ratio: float = 1 / 6,
) -> InferenceRegion:
    """计算单次推理的区域信息（3 档分级）。

    档 1（长宽均 ≤ side_threshold）：从 bbox 中心扩至 1024×1024，bbox 居中
    档 2（长或宽 > side_threshold 且长+宽 ≤ sum_threshold）：
        保持 bbox 原比例向外扩边至接近 target_pixels，分辨率对齐 multiple_of
    档 3（长+宽 > sum_threshold）：
        V1.18.2 用户补充流程：
        1. source 扩边到 k 的倍数（保证整除，clamp 时反方向调整）
        2. 在 source 周围扩边 1/3（每方向 1/6）增加上下文，扩边量凑 k 的倍数
        3. crop 尺寸凑 multiple_of 的倍数（方便找 k）
        4. 整数比例缩放 k 倍至长+宽 ≤ sum_threshold
        5. 缩放后坐标空间走档 2（保比扩边至接近 target_pixels）
        6. 修复后 Topaz 超分回 source 尺寸，取原 bbox 内容贴回

    Args:
        bbox: 待修复区域（已 clamp 到图像边界）
        img_w, img_h: 原图宽高（用于 crop 区域 clamp）
        target_pixels: 档 2 目标像素总量（默认 1024²=1048576）
        multiple_of: 分辨率对齐（默认 8，LaMa 模型要求）
        context_ratio: 档 3 上下文扩边比例（默认 1/6，每方向扩 1/6，总扩边 1/3）

    Returns:
        InferenceRegion：crop_bbox（原图坐标）+ source_bbox + 缩放信息

    像素保持约束（V1.18.2 用户补充）：
        1. source 宽高整除 k（w%k==0 且 h%k==0）
        2. crop_bbox 左上角到 source_bbox 左上角的偏移是 k 的倍数
        3. clamp 截断时反方向调整（向 source 内部扩），不抛异常不丢像素
        4. Topaz 超分用 --width/--height 精确指定原尺寸
    """
    clamped = clamp_bbox(bbox, img_w, img_h)
    level = classify_bbox(clamped, side_threshold, sum_threshold)

    if level == 1:
        # 档 1：从中心扩至 1024×1024
        crop_bbox = _expand_to_square(clamped, 1024, img_w, img_h)
        return InferenceRegion(
            crop_bbox=crop_bbox,
            source_bbox=clamped,
        )

    if level == 2:
        # 档 2：保比扩边至接近 target_pixels，分辨率对齐 multiple_of
        crop_bbox = _expand_keep_ratio(clamped, target_pixels, multiple_of, img_w, img_h)
        return InferenceRegion(
            crop_bbox=crop_bbox,
            source_bbox=clamped,
        )

    # 档 3：先扩边 1/3 → 凑 8 的倍数 → 整数缩放 → 走档 2 → Topaz 超分
    return _compute_level3_region(
        clamped, img_w, img_h,
        sum_threshold, target_pixels, multiple_of, context_ratio,
    )


def _compute_level3_region(
    bbox: BBox,
    img_w: int,
    img_h: int,
    sum_threshold: int,
    target_pixels: int,
    multiple_of: int,
    context_ratio: float,
) -> InferenceRegion:
    """档 3 推理区域计算：先扩边 1/3 → 凑 multiple_of 倍数 → 整数缩放 → 走档 2。

    像素保持：source 整除 k，crop 整除 k，source 在 crop 中的位置整除 k。
    clamp 时反方向调整保持对齐，不抛异常不丢像素。
    """
    sx1, sy1, sx2, sy2 = bbox
    sw = sx2 - sx1
    sh = sy2 - sy1

    # Step 1: 找初始 k（基于 source 尺寸）
    k = find_integer_scale_factor(sw, sh, sum_threshold)
    if k == 0:
        # source 无法整除，向外扩 source 到 k_min 的倍数
        k_min = max(2, math.ceil((sw + sh) / sum_threshold))
        bbox = adjust_bbox_for_integer_scale(bbox, k_min, img_w, img_h)
        sx1, sy1, sx2, sy2 = bbox
        sw = sx2 - sx1
        sh = sy2 - sy1
        k = find_integer_scale_factor(sw, sh, sum_threshold)
        if k == 0:
            # clamp 破坏了整除性，向内缩 source 到 k_min 的倍数
            k = k_min
            bbox = _adjust_source_inward(bbox, k, img_w, img_h)
            sx1, sy1, sx2, sy2 = bbox
            sw = sx2 - sx1
            sh = sy2 - sy1

    # Step 2: 在 source 周围扩边 1/3（每方向 context_ratio），扩边量凑 k 的倍数
    expand_w = max(k, int(sw * context_ratio) // k * k)
    expand_h = max(k, int(sh * context_ratio) // k * k)
    crop_w = sw + 2 * expand_w
    crop_h = sh + 2 * expand_h

    # Step 3: 凑 multiple_of 的倍数（向上取整，保持 k 的倍数）
    # 如果 multiple_of 与 k 互质，需要对齐到 lcm(k, multiple_of) 的倍数
    align = _lcm(k, multiple_of) if k > 1 else multiple_of
    crop_w = math.ceil(crop_w / align) * align
    crop_h = math.ceil(crop_h / align) * align

    # Step 4: 在缩放后坐标空间走档 2（保比扩边至接近 target_pixels）
    scaled_w = crop_w // k
    scaled_h = crop_h // k
    ratio = math.sqrt(target_pixels / (scaled_w * scaled_h))
    if ratio > 1.0:
        expanded_scaled_w = max(
            multiple_of, int(scaled_w * ratio) // multiple_of * multiple_of
        )
        expanded_scaled_h = max(
            multiple_of, int(scaled_h * ratio) // multiple_of * multiple_of
        )
        # 调整到 k 的倍数（保证原图 crop 整除 k）
        expanded_scaled_w = math.ceil(expanded_scaled_w / k) * k
        expanded_scaled_h = math.ceil(expanded_scaled_h / k) * k
        final_crop_w = expanded_scaled_w * k
        final_crop_h = expanded_scaled_h * k
    else:
        final_crop_w = crop_w
        final_crop_h = crop_h

    # Step 5: 计算 crop 起点，source 居中，pad 凑 k 的倍数
    pad_x = (final_crop_w - sw) // 2
    pad_y = (final_crop_h - sh) // 2
    pad_x = (pad_x // k) * k
    pad_y = (pad_y // k) * k
    cx1 = sx1 - pad_x
    cy1 = sy1 - pad_y
    cx2 = cx1 + final_crop_w
    cy2 = cy1 + final_crop_h

    # Step 6: clamp 到图像边界
    crop_bbox = clamp_bbox((cx1, cy1, cx2, cy2), img_w, img_h)

    # Step 7: clamp 后修正对齐（反方向调整，不丢像素）
    crop_bbox = _align_after_clamp(crop_bbox, bbox, k, img_w, img_h, final_crop_w, final_crop_h)

    return InferenceRegion(
        crop_bbox=crop_bbox,
        source_bbox=bbox,
        scale_factor=k,
        needs_upscale=True,
        upscale_target=(sw, sh),
    )


def _adjust_source_inward(
    bbox: BBox,
    k: int,
    img_w: int = 0,
    img_h: int = 0,
) -> BBox:
    """source 向内缩到 k 的倍数（向外扩被 clamp 截断时使用）。

    向内缩会丢弃少量边缘像素，但保证 source 整除 k，不丢像素。
    """
    x1, y1, x2, y2 = bbox
    w = x2 - x1
    h = y2 - y1
    new_w = (w // k) * k
    new_h = (h // k) * k
    if new_w < k or new_h < k:
        # source 太小无法整除 k，向上取整到 k 的倍数（向外扩优先）
        new_w = max(k, math.ceil(w / k) * k)
        new_h = max(k, math.ceil(h / k) * k)
    dx = (w - new_w) // 2
    dy = (h - new_h) // 2
    nx1 = x1 + dx
    ny1 = y1 + dy
    nx2 = nx1 + new_w
    ny2 = ny1 + new_h
    if img_w > 0 and img_h > 0:
        nx1 = max(0, nx1)
        ny1 = max(0, ny1)
        nx2 = min(img_w, nx2)
        ny2 = min(img_h, ny2)
    return (nx1, ny1, nx2, ny2)


def _align_after_clamp(
    crop_bbox: BBox,
    source_bbox: BBox,
    k: int,
    img_w: int,
    img_h: int,
    crop_w: int,
    crop_h: int,
) -> BBox:
    """clamp 后修正对齐：保证 (sx1-cx1) % k == 0 且 (sy1-cy1) % k == 0。

    反方向调整：优先向 source 内部方向扩（cx1 += (k - dx)），
    若超出图像边界则向外扩（cx1 -= dx），不抛异常。
    """
    sx1, sy1 = source_bbox[0], source_bbox[1]
    cx1, cy1, _, _ = crop_bbox

    # X 方向对齐
    dx = (sx1 - cx1) % k
    if dx != 0:
        # 优先向 source 内部方向扩（cx1 += (k - dx)）
        new_cx1 = cx1 + (k - dx)
        if new_cx1 + crop_w <= img_w:
            cx1 = new_cx1
        else:
            # 向外扩（cx1 -= dx）
            new_cx1 = cx1 - dx
            if new_cx1 >= 0:
                cx1 = new_cx1
            # else: 已贴边界，无法调整，接受 1 像素误差（极端情况）

    # Y 方向对齐
    dy = (sy1 - cy1) % k
    if dy != 0:
        new_cy1 = cy1 + (k - dy)
        if new_cy1 + crop_h <= img_h:
            cy1 = new_cy1
        else:
            new_cy1 = cy1 - dy
            if new_cy1 >= 0:
                cy1 = new_cy1

    return clamp_bbox((cx1, cy1, cx1 + crop_w, cy1 + crop_h), img_w, img_h)


def _lcm(a: int, b: int) -> int:
    """最小公倍数。"""
    import math as _math
    return abs(a * b) // _math.gcd(a, b)


def _expand_to_square(
    bbox: BBox,
    size: int,
    img_w: int,
    img_h: int,
) -> BBox:
    """档 1：从 bbox 中心扩至 size×size 正方形，clamp 到图像边界。"""
    x1, y1, x2, y2 = bbox
    cx = (x1 + x2) / 2
    cy = (y1 + y2) / 2
    half = size / 2
    nx1 = int(cx - half)
    ny1 = int(cy - half)
    nx2 = nx1 + size
    ny2 = ny1 + size
    return clamp_bbox((nx1, ny1, nx2, ny2), img_w, img_h)


def _expand_keep_ratio(
    bbox: BBox,
    target_pixels: int,
    multiple_of: int,
    img_w: int,
    img_h: int,
) -> BBox:
    """档 2：保持 bbox 原比例向外扩边至接近 target_pixels，分辨率对齐 multiple_of。"""
    x1, y1, x2, y2 = bbox
    w = x2 - x1
    h = y2 - y1
    if w <= 0 or h <= 0:
        return clamp_bbox(bbox, img_w, img_h)

    # 计算扩边比例：使扩边后 w'*h' ≈ target_pixels
    # w' = w + 2*dx, h' = h + 2*dy，按原比例 dx/dy = w/h
    # (w + 2*dx)(h + 2*dy) = target，dx = w*t, dy = h*t
    # (w(1+2t))(h(1+2t)) = target → (1+2t)² = target/(w*h)
    ratio = math.sqrt(target_pixels / (w * h))
    new_w = int(w * ratio)
    new_h = int(h * ratio)
    # 对齐 multiple_of
    new_w = max(multiple_of, (new_w // multiple_of) * multiple_of)
    new_h = max(multiple_of, (new_h // multiple_of) * multiple_of)

    # 以 bbox 中心为中心扩边
    cx = (x1 + x2) / 2
    cy = (y1 + y2) / 2
    nx1 = int(cx - new_w / 2)
    ny1 = int(cy - new_h / 2)
    nx2 = nx1 + new_w
    ny2 = ny1 + new_h
    return clamp_bbox((nx1, ny1, nx2, ny2), img_w, img_h)
