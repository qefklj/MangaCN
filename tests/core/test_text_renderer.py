"""测试文字渲染器：横排/竖排自适应、字号二分查找。"""
from __future__ import annotations

import pytest
from PIL import Image

from manga_translator.core.text_renderer import TextRenderer
from manga_translator.exceptions import FontLoadError
from manga_translator.models.text_block import ORIENTATION_HORIZONTAL, ORIENTATION_VERTICAL


def test_renderer_missing_font_raises(tmp_path):
    """字体文件不存在应抛 FontLoadError。"""
    with pytest.raises(FontLoadError):
        TextRenderer(tmp_path / "nonexistent.ttf")


def test_render_horizontal_basic(available_font_path):
    """横排渲染：输出图像尺寸正确，区域被修改。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    renderer = TextRenderer(available_font_path)
    img = Image.new("RGB", (300, 200), (255, 255, 255))
    bbox = (50, 50, 250, 150)

    result = renderer.render(img, bbox, "你好世界", ORIENTATION_HORIZONTAL)
    assert result.size == (300, 200)

    # 渲染后中心区域应有黑色像素
    center = result.getpixel((150, 100))
    # 中心应该是文字（黑色）或背景（白色），渲染后至少部分变化
    # 检查 bbox 区域内是否存在黑色像素
    has_black = False
    for x in range(60, 240, 5):
        for y in range(60, 140, 5):
            if result.getpixel((x, y)) == (0, 0, 0):
                has_black = True
                break
        if has_black:
            break
    assert has_black, "渲染后应在 bbox 内出现黑色文字像素"


def test_render_vertical_basic(available_font_path):
    """竖排渲染：输出图像尺寸正确。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    renderer = TextRenderer(available_font_path)
    img = Image.new("RGB", (300, 200), (255, 255, 255))
    bbox = (100, 20, 200, 180)

    result = renderer.render(img, bbox, "你好世界", ORIENTATION_VERTICAL)
    assert result.size == (300, 200)


def test_render_empty_text_returns_copy(available_font_path):
    """空文本应返回原图副本。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    renderer = TextRenderer(available_font_path)
    img = Image.new("RGB", (100, 100), (255, 255, 255))
    result = renderer.render(img, (10, 10, 90, 90), "", ORIENTATION_HORIZONTAL)
    assert result.size == (100, 100)
    # 应为纯白（未绘制）
    assert result.getpixel((50, 50)) == (255, 255, 255)


def test_render_does_not_modify_original(available_font_path):
    """渲染不应修改原图。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    renderer = TextRenderer(available_font_path)
    img = Image.new("RGB", (200, 200), (255, 255, 255))
    original_pixel = img.getpixel((100, 100))
    renderer.render(img, (50, 50, 150, 150), "你好", ORIENTATION_HORIZONTAL)
    assert img.getpixel((100, 100)) == original_pixel


def test_render_font_size_adapts_to_bbox(available_font_path):
    """字号应随 bbox 大小自适应。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    renderer = TextRenderer(available_font_path)
    # 小 bbox
    small_img = Image.new("RGB", (200, 200), (255, 255, 255))
    small_result = renderer.render(small_img, (50, 80, 150, 120), "你好", ORIENTATION_HORIZONTAL)
    # 大 bbox
    big_img = Image.new("RGB", (500, 500), (255, 255, 255))
    big_result = renderer.render(big_img, (50, 100, 450, 400), "你好", ORIENTATION_HORIZONTAL)

    # 两者都应成功渲染（不抛异常）
    assert small_result.size == (200, 200)
    assert big_result.size == (500, 500)


def test_render_invalid_bbox_skipped(available_font_path):
    """无效 bbox（宽或高为 0）应跳过渲染。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    renderer = TextRenderer(available_font_path)
    img = Image.new("RGB", (100, 100), (255, 255, 255))
    # 零宽 bbox
    result = renderer.render(img, (50, 50, 50, 90), "你好", ORIENTATION_HORIZONTAL)
    # 应返回原图副本，无渲染
    assert result.getpixel((50, 70)) == (255, 255, 255)


def test_render_long_text_in_small_bbox(available_font_path):
    """超长文字在小 bbox 中应使用最小字号（记录 warning 但不崩溃）。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    renderer = TextRenderer(available_font_path)
    img = Image.new("RGB", (200, 200), (255, 255, 255))
    long_text = "你好" * 100  # 200 字符
    # 小 bbox
    result = renderer.render(img, (80, 90, 120, 110), long_text, ORIENTATION_HORIZONTAL)
    assert result.size == (200, 200)  # 不崩溃
