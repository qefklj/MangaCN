"""测试 core/text_type_judger.py：气泡内文本（dialogue）与游离文本（sfx）判定。

覆盖点（V2.3.6）：
    - 纯色背景 → dialogue
    - 复杂/加噪背景 → sfx
    - 去四角：bbox 含黑线时内缩规避
    - mask 过滤：剔除文字笔画像素
    - mask 缺失 / 背景不足 / 越界 / 内缩退化 / 阈值边界
"""
from __future__ import annotations

import numpy as np

from manga_translator.core.text_type_judger import judge_text_type


def _solid_image(size: tuple[int, int], color: tuple[int, int, int]) -> np.ndarray:
    """构造纯色 uint8 RGB 图。"""
    h, w = size
    return np.full((h, w, 3), color, dtype=np.uint8)


def _noise_image(size: tuple[int, int], mean: int = 128, std: int = 40) -> np.ndarray:
    """构造高斯噪声背景（模拟网点/复杂背景）。"""
    h, w = size
    rng = np.random.default_rng(0)
    img = rng.normal(mean, std, (h, w, 3))
    return np.clip(img, 0, 255).astype(np.uint8)


def test_pure_white_background_is_dialogue():
    """纯白背景（气泡内）应判 dialogue。"""
    img = _solid_image((100, 100), (255, 255, 255))
    assert judge_text_type(img, (20, 20, 80, 80), None) == "dialogue"


def test_noise_background_is_sfx():
    """复杂/加噪背景（游离特效字）应判 sfx。"""
    img = _noise_image((100, 100), mean=128, std=40)
    assert judge_text_type(img, (20, 20, 80, 80), None) == "sfx"


def test_corner_trim_avoids_black_border():
    """去四角：bbox 含黑色边框（气泡线），黑线在中心区外 → 仍判 dialogue。

    构造：白底图，bbox 边缘一圈黑线（8px）。corner_trim_ratio=0.2 时
    中心区 [x1+0.2w, x2-0.2w] 完全避开黑线 → std 为 0 → dialogue。
    """
    img = _solid_image((100, 100), (255, 255, 255))
    # 在 bbox 四边画 8px 黑线
    img[12:88, 12:20] = 0
    img[12:88, 80:88] = 0
    img[12:20, 12:88] = 0
    img[80:88, 12:88] = 0
    bbox = (12, 12, 88, 88)  # 76×76，内缩 0.2 → 中心区 45×45 全白
    assert judge_text_type(img, bbox, None, corner_trim_ratio=0.2) == "dialogue"


def test_mask_filters_text_strokes():
    """mask 过滤：bbox 内包含文字笔画，mask 覆盖笔画后忽略 → 判 dialogue。

    构造：白底图，中心有深色文字块（模拟笔画）。无 mask 时深色像素拉高 std 判 sfx；
    提供覆盖笔画的 mask 后仅统计纯白背景 → dialogue。
    """
    img = _solid_image((100, 100), (255, 255, 255))
    img[40:60, 40:60] = (0, 0, 0)  # 中心文字笔画

    mask = np.zeros((100, 100), dtype=np.uint8)
    mask[38:62, 38:62] = 255  # mask 覆盖笔画并留 2px 余量（膨胀核 5 会覆盖）

    # 无 mask：深色笔画使 std 升高 → 大概率 sfx
    assert judge_text_type(img, (20, 20, 80, 80), None) == "sfx"
    # 有 mask：笔画被排除 → dialogue
    assert judge_text_type(img, (20, 20, 80, 80), mask) == "dialogue"


def test_mask_none_allowed():
    """mask=None 时正常统计全部背景像素。"""
    img = _solid_image((100, 100), (200, 200, 200))
    assert judge_text_type(img, (20, 20, 80, 80), None) == "dialogue"


def test_too_few_bg_pixels_returns_none():
    """背景像素不足（<20）时返回 None。"""
    img = _solid_image((100, 100), (255, 255, 255))
    # 3×3 中心区仅 9 像素 < 20
    assert judge_text_type(img, (48, 48, 51, 51), None) is None


def test_bbox_out_of_bounds_clamps():
    """bbox 越界时 clamp 到图内后正常判定。"""
    img = _solid_image((100, 100), (255, 255, 255))
    # bbox 超出右下边界
    assert judge_text_type(img, (50, 50, 150, 150), None) == "dialogue"


def test_trim_degenerates_to_full_bbox():
    """corner_trim_ratio 过大致中心区退化 → 用原 bbox 判定。"""
    img = _solid_image((100, 100), (255, 255, 255))
    # 0.5 内缩 → 中心区 0 宽 → 退化原 bbox（全白）→ dialogue
    assert judge_text_type(img, (20, 20, 80, 80), None, corner_trim_ratio=0.5) == "dialogue"


def test_threshold_boundary():
    """任一通道值域差恰为阈值 30.0 时按实现判定（<= 阈值 → dialogue）。

    构造：R/G/B 三通道范围均为 [70, 100]，值域差 30，处于阈值边界。
    """
    img = np.full((100, 100, 3), 70, dtype=np.uint8)
    img[10:90, 10:90] = (100, 100, 100)  # 中心值域差 30
    result = judge_text_type(img, (10, 10, 90, 90), None)
    assert result == "dialogue"


def test_single_channel_wide_range_is_sfx():
    """单通道值域差大即判 sfx（模拟 33.23.33 / 156.22.36：R 通道差 123）。"""
    img = np.full((100, 100, 3), (33, 23, 33), dtype=np.uint8)
    img[40:60, 40:60] = (156, 22, 36)  # 仅 R 通道值域差 123，G/B 差 ~1
    assert judge_text_type(img, (20, 20, 80, 80), None) == "sfx"


def test_gray_scale_grid_is_dialogue():
    """浅色网格/网点背景（各通道值域差小）应判 dialogue。

    构造：灰底 + 略浅灰网格线，R/G/B 各通道值域差 215-200=15 ≤ 30 → dialogue。
    """
    img = np.full((100, 100, 3), (200, 200, 200), dtype=np.uint8)
    img[::10, :, :] = (215, 215, 215)  # 横向网格线
    img[:, ::10, :] = (215, 215, 215)  # 纵向网格线
    assert judge_text_type(img, (20, 20, 80, 80), None) == "dialogue"


def test_empty_bbox_returns_none():
    """无效 bbox（宽或高 ≤0）返回 None。"""
    img = _solid_image((100, 100), (255, 255, 255))
    assert judge_text_type(img, (50, 50, 50, 60), None) is None
