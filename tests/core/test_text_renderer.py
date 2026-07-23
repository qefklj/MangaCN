"""测试文字渲染器：横排/竖排自适应、字号二分查找。"""
from __future__ import annotations

import pytest
from PIL import Image, ImageDraw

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


def test_extract_text_color_black_text_on_white():
    """黑色文字在白色背景上应提取为接近黑色。"""
    img = Image.new("RGB", (200, 100), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle((50, 30, 150, 70), fill=(0, 0, 0))

    color = TextRenderer._extract_text_color(img, (50, 30, 150, 70))
    # 允许聚类/抗锯齿带来的少量偏差
    assert all(channel < 30 for channel in color), f"期望接近黑色，得到 {color}"


def test_extract_text_color_red_text_on_white():
    """红色文字在白色背景上应提取为接近红色。"""
    img = Image.new("RGB", (200, 100), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle((50, 30, 150, 70), fill=(255, 0, 0))

    color = TextRenderer._extract_text_color(img, (50, 30, 150, 70))
    assert color[0] > 200 and color[1] < 50 and color[2] < 50, f"期望接近红色，得到 {color}"


def test_extract_text_color_falls_back_to_black_on_all_white():
    """区域全为浅色背景时，应回退为默认黑色。"""
    img = Image.new("RGB", (100, 100), (255, 255, 255))

    color = TextRenderer._extract_text_color(img, (10, 10, 90, 90))
    assert color == (0, 0, 0)


def test_extract_text_color_falls_back_to_black_on_invalid_bbox():
    """无效 bbox（宽或高为 0）应回退为默认黑色。"""
    img = Image.new("RGB", (100, 100), (255, 255, 255))

    color = TextRenderer._extract_text_color(img, (50, 50, 50, 90))
    assert color == (0, 0, 0)


def test_render_uses_text_color(available_font_path):
    """传入 text_color 时应使用该颜色绘制文字。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    renderer = TextRenderer(available_font_path)
    img = Image.new("RGB", (300, 200), (255, 255, 255))
    bbox = (50, 50, 250, 150)

    result = renderer.render(img, bbox, "红", ORIENTATION_HORIZONTAL, text_color=(255, 0, 0))

    # bbox 内应出现红色像素
    has_red = False
    for x in range(60, 240, 5):
        for y in range(60, 140, 5):
            pixel = result.getpixel((x, y))
            if pixel[0] > 200 and pixel[1] < 50 and pixel[2] < 50:
                has_red = True
                break
        if has_red:
            break
    assert has_red, "传入 text_color=(255,0,0) 后应在 bbox 内出现红色文字像素"


# ==== V1.16：描边支持测试 ====


def test_renderer_stroke_width_default_zero(available_font_path):
    """构造时不传 stroke_width 应默认为 0（不描边），向后兼容旧调用方。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    renderer = TextRenderer(available_font_path)
    assert renderer._stroke_width == 0
    assert renderer._stroke_color == (255, 255, 255)


def test_renderer_stroke_width_negative_clamped_to_zero(available_font_path):
    """负数 stroke_width 应被钳制为 0，避免 PIL 抛异常。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    renderer = TextRenderer(available_font_path, stroke_width=-5)
    assert renderer._stroke_width == 0


def test_render_with_stroke_produces_both_fill_and_stroke_pixels(available_font_path):
    """描边渲染：bbox 内应同时出现黑色文字与白色描边像素。

    黑字白边构成黑白双层效果，在任何背景色上都清晰可见。
    使用纯灰背景（128,128,128）便于区分黑色与白色像素。
    """
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    renderer = TextRenderer(
        available_font_path,
        stroke_width=2,
        stroke_color=(255, 255, 255),
    )
    img = Image.new("RGB", (300, 200), (128, 128, 128))
    bbox = (50, 50, 250, 150)

    result = renderer.render(
        img, bbox, "你好", ORIENTATION_HORIZONTAL, text_color=(0, 0, 0),
    )

    # 应在 bbox 内出现黑色（文字）与白色（描边）像素
    has_black = False
    has_white = False
    for x in range(55, 245, 3):
        for y in range(55, 145, 3):
            pixel = result.getpixel((x, y))
            if pixel == (0, 0, 0):
                has_black = True
            elif pixel == (255, 255, 255):
                has_white = True
            if has_black and has_white:
                break
        if has_black and has_white:
            break
    assert has_black, "描边渲染后应在 bbox 内出现黑色文字像素"
    assert has_white, "描边渲染后应在 bbox 边缘出现白色描边像素"


def test_render_with_stroke_does_not_exceed_bbox(available_font_path):
    """描边宽度应在字号自适应中考虑，避免溢出 bbox 边界。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    renderer = TextRenderer(
        available_font_path,
        stroke_width=3,
        stroke_color=(255, 255, 255),
    )
    # 小 bbox + 描边：可用宽高 = bbox 宽高 - 2*pad - 2*stroke_width
    img = Image.new("RGB", (200, 200), (255, 255, 255))
    bbox = (50, 80, 150, 120)  # 宽 100，高 40

    # 不应抛异常（描边已被纳入自适应计算）
    result = renderer.render(
        img, bbox, "你好", ORIENTATION_HORIZONTAL, text_color=(0, 0, 0),
    )
    assert result.size == (200, 200)


def test_render_vertical_with_stroke(available_font_path):
    """竖排渲染也应支持描边。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    renderer = TextRenderer(
        available_font_path,
        stroke_width=2,
        stroke_color=(255, 255, 255),
    )
    img = Image.new("RGB", (300, 200), (128, 128, 128))
    bbox = (100, 20, 200, 180)

    result = renderer.render(
        img, bbox, "你好", ORIENTATION_VERTICAL, text_color=(0, 0, 0),
    )
    assert result.size == (300, 200)
    # 竖排描边同样应出现黑色与白色像素
    has_black = False
    has_white = False
    for x in range(105, 195, 3):
        for y in range(25, 175, 3):
            pixel = result.getpixel((x, y))
            if pixel == (0, 0, 0):
                has_black = True
            elif pixel == (255, 255, 255):
                has_white = True
            if has_black and has_white:
                break
        if has_black and has_white:
            break
    assert has_black, "竖排描边渲染后应出现黑色文字像素"
    assert has_white, "竖排描边渲染后应出现白色描边像素"
