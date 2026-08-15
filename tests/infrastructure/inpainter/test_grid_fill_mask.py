"""测试 GridFill fill_many 用 mask 决定填回范围。

V2.0.4.4：GridFill 后端与颜色填充 / LaMa 后端统一，
fill_many 接收 mask_paths 参数，用 mask 外接矩形（+ fill_expand_ratio 膨胀）
决定填回范围，避免擦除非文字区域。mask 缺失时回退 bbox + expand 行为。

GridFill 与 SolidFill 的关键区别：
    - SolidFill 从原始 bbox 环带采样颜色 → 用该颜色填充 fill_bbox
    - GridFill 从 fill_bbox 周围拷贝像素（四方向逐层向内）
    → 若 fill_bbox 完全在红色区域内，拷贝源全是红色，无法验证 mask 效果

故测试图像需在 fill_bbox 周围布置蓝色环带（拷贝源=蓝色），
fill_bbox 内部保持红色（被填充后变蓝，可断言"已填充"），
fill_bbox 外部保持红色（未被填充，保持红色，可断言"未填充"）。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

from manga_translator.infrastructure.inpainter.grid_fill import GridFillInpainter

# 红色 = 未填充区域；蓝色 = 拷贝源 / 填充后颜色
_RED = (255, 0, 0)
_BLUE = (0, 0, 255)
# 带宽 = max(_MIN_BANDWIDTH, manual_period * interval_ratio) = max(4, 10*1.0) = 10
_RING_WIDTH = 10


def _make_img_with_blue_ring(
    size: tuple[int, int] = (100, 100),
    ring_around: tuple[int, int, int, int] = (40, 40, 60, 60),
    ring_width: int = _RING_WIDTH,
) -> Image.Image:
    """全红图，在 ring_around 外侧画蓝色环带（GridFill 拷贝源）。

    ring_around 内部保持红色（被填充后变蓝），
    ring_around 外部（环带之外）也保持红色（未被填充）。

    Args:
        ring_around: 蓝色环带环绕的 bbox（即预期的 fill_bbox）
        ring_width: 环带宽度（需 >= GridFill 带宽，确保拷贝源全为蓝色）
    """
    arr = np.full((size[1], size[0], 3), _RED, dtype=np.uint8)
    x1, y1, x2, y2 = ring_around
    w = ring_width
    # 上边环带
    top_y1 = max(0, y1 - w)
    if y1 > top_y1:
        arr[top_y1:y1, x1:x2] = _BLUE
    # 下边环带
    if y2 + w <= size[1]:
        arr[y2:y2 + w, x1:x2] = _BLUE
    # 左边环带
    left_x1 = max(0, x1 - w)
    if x1 > left_x1:
        arr[y1:y2, left_x1:x1] = _BLUE
    # 右边环带
    if x2 + w <= size[0]:
        arr[y1:y2, x2:x2 + w] = _BLUE
    return Image.fromarray(arr, "RGB")


def test_grid_fill_uses_mask_bbox(tmp_path: Path):
    """mask_paths 非 None 时，fill_bbox = mask 外接矩形（非原始 bbox）。"""
    # 蓝色环带在 (40,40,60,60) 外侧 → mask 限制 fill_bbox 到此处
    img = _make_img_with_blue_ring(ring_around=(40, 40, 60, 60))
    mask = np.zeros((100, 100), dtype=np.uint8)
    mask[40:60, 40:60] = 255
    mask_path = tmp_path / "mask.png"
    Image.fromarray(mask, "L").save(mask_path)

    inpainter = GridFillInpainter(manual_period=10)
    # 原始 bbox=(10,10,90,90)，但 mask 限制 fill_bbox 到 (40,40,60,60)
    result = inpainter.fill_many(
        img, [(10, 10, 90, 90)], mask_paths=[str(mask_path)]
    )
    arr = np.array(result)
    # (50,50) 在 mask 外接矩形内 → 被 GridFill 拷贝蓝色源填充 → 变蓝
    assert not np.array_equal(arr[50, 50], _RED)
    # (20,20) 在原始 bbox 但不在 mask 外接矩形 → 未被填充 → 保持红色
    assert np.array_equal(arr[20, 20], _RED)


def test_grid_fill_mask_none_uses_bbox(tmp_path: Path):
    """mask_paths 全 None 时，fill_bbox = bbox + expand（此处 expand=0）。"""
    # 蓝色环带在 (10,10,50,50) 外侧 → fill_bbox = (10,10,50,50)（mask=None 回退）
    img = _make_img_with_blue_ring(ring_around=(10, 10, 50, 50))
    inpainter = GridFillInpainter(manual_period=10)
    result = inpainter.fill_many(img, [(10, 10, 50, 50)], mask_paths=[None])
    arr = np.array(result)
    # (30,30) 在 fill_bbox 内 → 被 GridFill 拷贝蓝色源填充 → 变蓝
    assert not np.array_equal(arr[30, 30], _RED)
