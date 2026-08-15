"""V1.18.6 网格背景填充后端单元测试。

覆盖：
    - _fill_grid_bbox：四方向逐层向内拷贝
    - GridFillInpainter.fill / fill_many：端到端流程
    - 边界处理：bbox 紧贴边缘 / 覆盖整图
    - 退化场景：纯色背景 → 单色填充
    - RGB 转换保证
"""
from __future__ import annotations

import numpy as np
from PIL import Image

from manga_translator.infrastructure.inpainter.base import BBox
from manga_translator.infrastructure.inpainter.grid_fill import (
    GridFillInpainter,
    _fill_grid_bbox,
)


def _make_grid_image(
    size: tuple[int, int],
    period: int,
    bg_color: tuple[int, int, int] = (255, 255, 255),
    fg_color: tuple[int, int, int] = (200, 200, 200),
) -> Image.Image:
    """构造规律网格图像：每隔 period 像素画一条 fg_color 线。"""
    w, h = size
    arr = np.full((h, w, 3), bg_color, dtype=np.uint8)
    for x in range(0, w, period):
        arr[:, x] = fg_color
    for y in range(0, h, period):
        arr[y, :] = fg_color
    return Image.fromarray(arr, "RGB")


def _make_image_with_text(
    size: tuple[int, int],
    bbox: BBox,
    text_color: tuple[int, int, int] = (0, 0, 0),
    bg_color: tuple[int, int, int] = (255, 255, 255),
) -> Image.Image:
    """构造纯色背景 + bbox 内填文字色的图像（模拟待修复场景）。"""
    w, h = size
    arr = np.full((h, w, 3), bg_color, dtype=np.uint8)
    x1, y1, x2, y2 = bbox
    arr[y1:y2, x1:x2] = text_color
    return Image.fromarray(arr, "RGB")


def _bbox_has_color(
    arr: np.ndarray,
    bbox: BBox,
    color: tuple[int, int, int],
) -> bool:
    """检查 bbox 内是否存在指定颜色的像素。"""
    x1, y1, x2, y2 = bbox
    region = arr[y1:y2, x1:x2]
    target = np.array(color, dtype=region.dtype)
    return bool(np.any(np.all(region == target, axis=-1)))


class TestFillGridBbox:
    """_fill_grid_bbox 核心算法测试。"""

    def test_standard_fill_preserves_grid_period(self):
        """标准 bbox → 填充完整，网格周期保留。"""
        img = _make_grid_image((400, 400), period=8)
        bbox = (100, 100, 200, 200)
        # 在 bbox 内填黑色模拟文字（破坏网格）
        arr = np.array(img)
        arr[100:200, 100:200] = (0, 0, 0)

        _fill_grid_bbox(arr, bbox, bandwidth=8)

        # bbox 内不应再有黑色（文字色）
        assert not _bbox_has_color(arr, bbox, (0, 0, 0)), \
            "bbox 内仍有未填充的黑色区域"
        # bbox 内应有网格色 (200, 200, 200)（从外围拷贝过来）
        assert _bbox_has_color(arr, bbox, (200, 200, 200)), \
            "bbox 内未保留网格色"

    def test_non_integer_multiple_dimensions(self):
        """bbox 宽高非带宽整数倍 → 不抛异常。"""
        img = _make_grid_image((400, 400), period=8)
        bbox = (100, 100, 205, 205)  # 105x105，非 8 整数倍
        arr = np.array(img)
        arr[100:205, 100:205] = (0, 0, 0)

        _fill_grid_bbox(arr, bbox, bandwidth=8)

        assert not _bbox_has_color(arr, bbox, (0, 0, 0))

    def test_bbox_at_top_edge_uses_internal_copy(self):
        """bbox 紧贴上边缘 → 从内部拷贝，不抛异常。"""
        img = _make_grid_image((200, 200), period=8)
        bbox = (50, 0, 150, 100)  # y1=0
        arr = np.array(img)
        arr[0:100, 50:150] = (0, 0, 0)

        _fill_grid_bbox(arr, bbox, bandwidth=8)

        # 上边无外围像素，从内部拷贝，仍应填满
        assert not _bbox_has_color(arr, bbox, (0, 0, 0))

    def test_bbox_at_left_edge_uses_internal_copy(self):
        """bbox 紧贴左边缘 → 从内部拷贝，不抛异常。"""
        img = _make_grid_image((200, 200), period=8)
        bbox = (0, 50, 100, 150)  # x1=0
        arr = np.array(img)
        arr[50:150, 0:100] = (0, 0, 0)

        _fill_grid_bbox(arr, bbox, bandwidth=8)

        assert not _bbox_has_color(arr, bbox, (0, 0, 0))

    def test_bbox_covers_full_image_degrades_to_mirror(self):
        """bbox 覆盖整图 → 退化为镜像，不抛异常。

        全黑 bbox 镜像后仍全黑（spec 已确认"质量可能不佳"），
        仅验证不抛异常。
        """
        img = _make_grid_image((100, 100), period=8)
        bbox = (0, 0, 100, 100)
        arr = np.array(img)
        arr[:, :] = (0, 0, 0)  # 全黑

        # 不抛异常即可（镜像填充对全黑 bbox 无效，符合 spec "质量可能不佳"）
        _fill_grid_bbox(arr, bbox, bandwidth=8)

    def test_large_bandwidth_covers_bbox_in_one_layer(self):
        """带宽 >= bbox 尺寸 → 一层填满，不抛异常。"""
        img = _make_grid_image((200, 200), period=8)
        bbox = (80, 80, 120, 120)  # 40x40
        arr = np.array(img)
        arr[80:120, 80:120] = (0, 0, 0)

        _fill_grid_bbox(arr, bbox, bandwidth=50)  # 带宽 > bbox 尺寸

        assert not _bbox_has_color(arr, bbox, (0, 0, 0))

    def test_small_bandwidth_many_layers(self):
        """带宽 1（最小）→ 多层填充，仍能填满。"""
        img = _make_grid_image((200, 200), period=8)
        bbox = (80, 80, 120, 120)  # 40x40
        arr = np.array(img)
        arr[80:120, 80:120] = (0, 0, 0)

        _fill_grid_bbox(arr, bbox, bandwidth=1)

        assert not _bbox_has_color(arr, bbox, (0, 0, 0))

    def test_bbox_with_zero_area_does_nothing(self):
        """bbox 面积为 0 → 不修改，不抛异常。"""
        img = _make_grid_image((200, 200), period=8)
        arr_orig = np.array(img)
        # 零面积 bbox
        _fill_grid_bbox(arr_orig, (100, 100, 100, 100), bandwidth=8)
        # 不应抛异常，arr 不变


class TestGridFillInpainter:
    """GridFillInpainter 端到端测试。"""

    def test_fill_returns_rgb_image(self):
        """fill 返回 RGB 模式 Image。"""
        img = _make_grid_image((400, 400), period=8)
        inpainter = GridFillInpainter()
        result = inpainter.fill(img, (100, 100, 200, 200))
        assert result.mode == "RGB"

    def test_fill_converts_non_rgb_input(self):
        """输入 L 模式 → 内部转 RGB，返回 RGB。"""
        img_l = _make_grid_image((400, 400), period=8).convert("L")
        inpainter = GridFillInpainter()
        result = inpainter.fill(img_l, (100, 100, 200, 200))
        assert result.mode == "RGB"

    def test_fill_many_returns_rgb_image(self):
        """fill_many 返回 RGB 模式 Image。"""
        img = _make_grid_image((400, 400), period=8)
        inpainter = GridFillInpainter()
        result = inpainter.fill_many(img, [(100, 100, 200, 200)])
        assert result.mode == "RGB"

    def test_fill_many_empty_bboxes_returns_copy(self):
        """空 bbox 列表 → 返回原图 RGB 副本。"""
        img = _make_grid_image((400, 400), period=8)
        inpainter = GridFillInpainter()
        result = inpainter.fill_many(img, [])
        assert result.mode == "RGB"
        assert result.size == img.size
        # 内容应与原图相同
        assert np.array_equal(np.array(result), np.array(img.convert("RGB")))

    def test_fill_many_multiple_bboxes_independent(self):
        """多 bbox 独立填充，不互相干扰。"""
        img = _make_grid_image((400, 400), period=8)
        # 在两个 bbox 内填黑色
        arr = np.array(img)
        arr[50:150, 50:150] = (0, 0, 0)
        arr[250:350, 250:350] = (0, 0, 0)
        img_with_text = Image.fromarray(arr, "RGB")

        inpainter = GridFillInpainter()
        result = inpainter.fill_many(img_with_text, [(50, 50, 150, 150), (250, 250, 350, 350)])

        result_arr = np.array(result)
        # 两个 bbox 都不应有黑色
        assert not _bbox_has_color(result_arr, (50, 50, 150, 150), (0, 0, 0))
        assert not _bbox_has_color(result_arr, (250, 250, 350, 350), (0, 0, 0))

    def test_fill_many_preserves_outside_bbox(self):
        """fill_many 不修改 bbox 外部像素。"""
        img = _make_grid_image((400, 400), period=8)
        arr_orig = np.array(img)
        inpainter = GridFillInpainter()
        result = inpainter.fill_many(img, [(100, 100, 200, 200)])
        result_arr = np.array(result)

        # bbox 外部应保持不变
        # 取 bbox 上方区域 (50, 100, 150, 80)
        assert np.array_equal(
            result_arr[0:100, :],
            arr_orig[0:100, :],
        ), "bbox 上方像素被修改"

    def test_solid_background_degrades_to_color_fill(self):
        """纯色背景 → 周期检测返回 0 → 退化为单色填充。"""
        # 纯白背景 + bbox 内黑色
        img = _make_image_with_text((400, 400), (100, 100, 200, 200), text_color=(0, 0, 0))
        inpainter = GridFillInpainter()
        result = inpainter.fill(img, (100, 100, 200, 200))
        result_arr = np.array(result)

        # bbox 内不应有黑色，应有白色（背景色）
        assert not _bbox_has_color(result_arr, (100, 100, 200, 200), (0, 0, 0))
        # 退化后用众数填充，纯白背景应填白色
        bbox_region = result_arr[100:200, 100:200]
        # 至少大部分像素是白色
        white_pixels = np.sum(np.all(bbox_region == (255, 255, 255), axis=-1))
        total = bbox_region.shape[0] * bbox_region.shape[1]
        assert white_pixels / total > 0.5, "退化单色填充未用背景色填充"

    def test_manual_period_skips_detection(self):
        """手动指定周期 → 跳过自相关检测，直接用指定周期。"""
        # 用周期 8 的网格图，但手动指定周期 16
        img = _make_grid_image((400, 400), period=8)
        arr = np.array(img)
        arr[100:200, 100:200] = (0, 0, 0)

        inpainter = GridFillInpainter(manual_period=16)
        result = inpainter.fill(Image.fromarray(arr, "RGB"), (100, 100, 200, 200))

        result_arr = np.array(result)
        # 仍能填满（带宽 = 16，每层 16 像素）
        assert not _bbox_has_color(result_arr, (100, 100, 200, 200), (0, 0, 0))

    def test_manual_period_below_minimum_returns_two(self):
        """V1.19.3：manual_period=2 是手动指定最小值，直接返回 2。"""
        img = _make_grid_image((400, 400), period=8)
        arr = np.array(img)
        arr[100:200, 100:200] = (0, 0, 0)

        # manual_period=2，detect_grid_period 直接返回 2（跳过 FFT）
        inpainter = GridFillInpainter(manual_period=2)
        result = inpainter.fill(Image.fromarray(arr, "RGB"), (100, 100, 200, 200))

        result_arr = np.array(result)
        assert not _bbox_has_color(result_arr, (100, 100, 200, 200), (0, 0, 0))

    def test_interval_ratio_affects_bandwidth(self):
        """interval_ratio 影响带宽计算（带宽 = 周期 × ratio）。"""
        img = _make_grid_image((400, 400), period=8)
        arr = np.array(img)
        arr[100:200, 100:200] = (0, 0, 0)

        # interval_ratio=2.0，带宽 = 8 × 2 = 16
        inpainter = GridFillInpainter(interval_ratio=2.0)
        result = inpainter.fill(Image.fromarray(arr, "RGB"), (100, 100, 200, 200))

        result_arr = np.array(result)
        assert not _bbox_has_color(result_arr, (100, 100, 200, 200), (0, 0, 0))

    def test_interval_ratio_below_minimum_clamped(self):
        """interval_ratio < 0.1 → 内部 clamp 到 0.1。"""
        inpainter = GridFillInpainter(interval_ratio=0.01)
        assert inpainter.interval_ratio == 0.1

    def test_name_is_grid_fill(self):
        """后端名称为 grid_fill。"""
        inpainter = GridFillInpainter()
        assert inpainter.name == "grid_fill"

    def test_inherits_dominant_fill_aggregation(self):
        """退化场景复用 DominantFill 的众数颜色聚合。"""
        # 构造非纯色背景（有噪声），众数应能选出主色
        img = _make_image_with_text((400, 400), (100, 100, 200, 200), text_color=(0, 0, 0))
        # 在外围加少量噪声像素
        arr = np.array(img)
        arr[50:55, 50:55] = (100, 100, 100)  # 噪声
        img_noisy = Image.fromarray(arr, "RGB")

        inpainter = GridFillInpainter()
        result = inpainter.fill(img_noisy, (100, 100, 200, 200))
        result_arr = np.array(result)
        # 众数应为白色（255, 255, 255）
        assert not _bbox_has_color(result_arr, (100, 100, 200, 200), (0, 0, 0))


class TestFillGridBboxEdgeCases:
    """_fill_grid_bbox 边界 case 测试。"""

    def test_bbox_at_bottom_edge(self):
        """bbox 紧贴下边缘。"""
        img = _make_grid_image((200, 200), period=8)
        bbox = (50, 100, 150, 200)  # y2=200=height
        arr = np.array(img)
        arr[100:200, 50:150] = (0, 0, 0)

        _fill_grid_bbox(arr, bbox, bandwidth=8)

        assert not _bbox_has_color(arr, bbox, (0, 0, 0))

    def test_bbox_at_right_edge(self):
        """bbox 紧贴右边缘。"""
        img = _make_grid_image((200, 200), period=8)
        bbox = (100, 50, 200, 150)  # x2=200=width
        arr = np.array(img)
        arr[50:150, 100:200] = (0, 0, 0)

        _fill_grid_bbox(arr, bbox, bandwidth=8)

        assert not _bbox_has_color(arr, bbox, (0, 0, 0))

    def test_bbox_at_all_four_edges_covers_full_image(self):
        """bbox 四边都紧贴边缘（覆盖整图）→ 全从内部镜像，不抛异常。"""
        img = _make_grid_image((100, 100), period=8)
        bbox = (0, 0, 100, 100)
        arr = np.array(img)
        arr[:, :] = (0, 0, 0)

        # 不抛异常即可（全黑 bbox 镜像后仍全黑，符合 spec "质量可能不佳"）
        _fill_grid_bbox(arr, bbox, bandwidth=8)

    def test_very_small_bbox(self):
        """极小 bbox（小于带宽）→ 一层填满。"""
        img = _make_grid_image((200, 200), period=8)
        bbox = (95, 95, 105, 105)  # 10x10
        arr = np.array(img)
        arr[95:105, 95:105] = (0, 0, 0)

        _fill_grid_bbox(arr, bbox, bandwidth=8)

        assert not _bbox_has_color(arr, bbox, (0, 0, 0))

    def test_wide_bbox(self):
        """宽扁 bbox（w >> h）→ 正确填充。"""
        img = _make_grid_image((400, 200), period=8)
        bbox = (50, 80, 350, 120)  # 300x40
        arr = np.array(img)
        arr[80:120, 50:350] = (0, 0, 0)

        _fill_grid_bbox(arr, bbox, bandwidth=8)

        assert not _bbox_has_color(arr, bbox, (0, 0, 0))

    def test_tall_bbox(self):
        """高瘦 bbox（h >> w）→ 正确填充。"""
        img = _make_grid_image((200, 400), period=8)
        bbox = (80, 50, 120, 350)  # 40x300
        arr = np.array(img)
        arr[50:350, 80:120] = (0, 0, 0)

        _fill_grid_bbox(arr, bbox, bandwidth=8)

        assert not _bbox_has_color(arr, bbox, (0, 0, 0))


class TestFillExpandRatio:
    """V1.18.6 fill_expand_ratio 测试。"""

    def test_default_no_expand(self):
        """fill_expand_ratio=0.0 → 贴回范围 = 原 bbox，bbox 外像素不变。"""
        img = _make_grid_image((400, 400), period=8)
        arr = np.array(img)
        arr[100:200, 100:200] = (0, 0, 0)
        img_with_text = Image.fromarray(arr, "RGB")

        inpainter = GridFillInpainter()
        result = inpainter.fill_many(img_with_text, [(100, 100, 200, 200)])
        result_arr = np.array(result)

        # bbox 内无黑色
        assert not _bbox_has_color(result_arr, (100, 100, 200, 200), (0, 0, 0))
        # bbox 外 5 像素处应保持原网格（未被填充）
        # 取 (95, 95, 100, 100) 区域：原网格的 fg_color (200,200,200)
        # 该区域在原 bbox 外，不应被填充为单色
        # 但 fill_expand_ratio=0 不扩边，所以该区域仍是原网格
        assert np.array_equal(
            result_arr[95:100, 95:100],
            np.array(img)[95:100, 95:100],
        ), "fill_expand_ratio=0 时 bbox 外像素应保持不变"

    def test_expand_ratio_extends_fill_region(self):
        """fill_expand_ratio=0.1 → 贴回范围扩大 10%，边缘残留被覆盖。"""
        img = _make_grid_image((400, 400), period=8)
        arr = np.array(img)
        # bbox 内全黑（模拟文字）
        arr[100:200, 100:200] = (0, 0, 0)
        # bbox 外几像素也加黑色（模拟 OCR 未完全包住的边缘残留）
        arr[98:100, 100:200] = (0, 0, 0)
        arr[200:202, 100:200] = (0, 0, 0)
        arr[100:200, 98:100] = (0, 0, 0)
        arr[100:200, 200:202] = (0, 0, 0)
        img_with_text = Image.fromarray(arr, "RGB")

        # fill_expand_ratio=0.1，扩展约 10 像素（bbox 100×100 → ~110×110）
        inpainter = GridFillInpainter()
        result = inpainter.fill_many(
            img_with_text, [(100, 100, 200, 200)], fill_expand_ratio=0.1,
        )
        result_arr = np.array(result)

        # 扩展后的区域 (98, 98, 202, 202) 内不应有黑色残留
        expanded = (98, 98, 202, 202)
        assert not _bbox_has_color(result_arr, expanded, (0, 0, 0)), \
            "fill_expand_ratio=0.1 应覆盖 bbox 外 10% 的边缘残留"

    def test_expand_ratio_clamped_to_image_boundary(self):
        """fill_expand_ratio 扩展范围受图像边界 clamp。"""
        img = _make_grid_image((200, 200), period=8)
        arr = np.array(img)
        arr[0:100, 0:100] = (0, 0, 0)  # bbox 紧贴左上角
        img_with_text = Image.fromarray(arr, "RGB")

        inpainter = GridFillInpainter()
        # fill_expand_ratio=0.5 大幅扩展，但应被 clamp 到图像边界
        result = inpainter.fill_many(
            img_with_text, [(0, 0, 100, 100)], fill_expand_ratio=0.5,
        )
        result_arr = np.array(result)
        # 不抛异常，bbox 内填充完成
        assert not _bbox_has_color(result_arr, (0, 0, 100, 100), (0, 0, 0))

    def test_expand_ratio_does_not_affect_period_detection(self):
        """fill_expand_ratio 不影响周期检测（仍按原 bbox 检测周期）。"""
        # 构造一个原 bbox 区域周期不明显的图，但周围有周期
        # 这里用纯色 bbox 内 + 周期网格外围
        img = _make_grid_image((400, 400), period=8)
        arr = np.array(img)
        # bbox 内填充为纯色（无周期）
        arr[150:170, 150:170] = (128, 128, 128)

        img_with_text = Image.fromarray(arr, "RGB")
        inpainter = GridFillInpainter()
        # fill_expand_ratio=0.2 扩展贴回范围
        # 周期检测仍用原 bbox (150,150,170,170)，外围周期 8 仍可检测
        result = inpainter.fill_many(
            img_with_text, [(150, 150, 170, 170)], fill_expand_ratio=0.2,
        )
        result_arr = np.array(result)
        # 扩展后的区域不应有纯色 (128,128,128)
        expanded = (150 - 4, 150 - 4, 170 + 4, 170 + 4)
        assert not _bbox_has_color(result_arr, expanded, (128, 128, 128))
