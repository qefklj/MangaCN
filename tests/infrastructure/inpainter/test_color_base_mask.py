"""测试颜色填充后端 fill_many 用 mask 决定填回范围。

V2.0.4.4：颜色填充后端（solid_fill / dominant_fill）与 LaMa 后端统一，
fill_many 接收 mask_paths 参数，用 mask 外接矩形（+ fill_expand_ratio 膨胀）
决定填回范围，避免擦除非文字区域。mask 缺失时回退 bbox + expand 行为。

注意：V1.18.3 后采样区域为 bbox 外部四条边（非 bbox 内部），
故测试图需在 bbox 外围画异色环带才能采到非背景色，否则采样颜色与背景
一致无法验证「填充范围」与「未填充范围」的差异。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from manga_translator.infrastructure.inpainter.solid_fill import SolidFillInpainter

# bbox 内部颜色（红色）与外部颜色（蓝色）不同：
# 采样区为 bbox 外部四条边 → 采样得到蓝色 → 填充后蓝色区域=被填充，红色区域=未被填充
_INSIDE_COLOR = (255, 0, 0)
_OUTSIDE_COLOR = (0, 0, 255)


def _make_two_color_img(
    size: tuple[int, int],
    bbox: tuple[int, int, int, int],
) -> Image.Image:
    """创建两色图：bbox 内部红色，bbox 外部蓝色。

    采样区域为 bbox 外部四条边（V1.18.3），故采样得到蓝色 _OUTSIDE_COLOR。
    填充后：被填充区域变蓝色，未被填充区域保持红色，便于断言区分。
    """
    img = Image.new("RGB", size, _OUTSIDE_COLOR)
    draw = ImageDraw.Draw(img)
    x1, y1, x2, y2 = bbox
    # bbox 内部画红色（不含 x2/y2 边界，保证采样区为蓝色）
    draw.rectangle([x1, y1, x2 - 1, y2 - 1], fill=_INSIDE_COLOR)
    return img


def test_fill_many_uses_mask_bbox_when_provided(tmp_path: Path):
    """mask_paths 非 None 时，填充范围用 mask 外接矩形。"""
    bbox = (10, 10, 90, 90)
    img = _make_two_color_img((100, 100), bbox)

    # 创建 mask：仅在 (40,40)-(60,60) 区域有像素
    mask = np.zeros((100, 100), dtype=np.uint8)
    mask[40:60, 40:60] = 255
    mask_path = tmp_path / "mask.png"
    Image.fromarray(mask, "L").save(mask_path)

    inpainter = SolidFillInpainter()
    # bbox=(10,10,90,90) 但 mask 限制到 (40,40,60,60)
    result = inpainter.fill_many(img, [bbox], mask_paths=[str(mask_path)])
    arr = np.array(result)
    # (50, 50) 在 mask 外接矩形内，应被填充为采样颜色（蓝色，非红）
    assert not np.array_equal(arr[50, 50], _INSIDE_COLOR)
    # (20, 20) 在 bbox 但不在 mask 外接矩形，不应被填充（保持红色）
    assert np.array_equal(arr[20, 20], _INSIDE_COLOR)


def test_fill_many_mask_none_returns_to_bbox_behavior(tmp_path: Path):
    """mask_paths 全 None 时回退到 bbox + expand（与旧行为一致）。"""
    bbox = (10, 10, 50, 50)
    img = _make_two_color_img((100, 100), bbox)
    inpainter = SolidFillInpainter()
    result = inpainter.fill_many(img, [bbox], mask_paths=[None])
    arr = np.array(result)
    # 整个 (10,10,50,50) 应被填充为采样颜色（蓝色，非红）
    assert not np.array_equal(arr[30, 30], _INSIDE_COLOR)


def test_fill_many_no_mask_paths_arg_uses_bbox(tmp_path: Path):
    """不传 mask_paths 参数时用 bbox + expand（向后兼容）。"""
    bbox = (10, 10, 50, 50)
    img = _make_two_color_img((100, 100), bbox)
    inpainter = SolidFillInpainter()
    result = inpainter.fill_many(img, [bbox])
    arr = np.array(result)
    # 整个 (10,10,50,50) 应被填充为采样颜色（蓝色，非红）
    assert not np.array_equal(arr[30, 30], _INSIDE_COLOR)
