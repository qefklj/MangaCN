"""测试 SolidFill 纯色填充后端：避角采样 + 均值颜色填充。

V1.18.3：采样区域从 bbox 内部改为 bbox 外部四条边，
完全排除 bbox 内部像素（含文字像素），仅采 bbox 边缘向外延伸的背景色。
聚合策略：取采样像素 RGB 均值作为填充颜色。
"""
from __future__ import annotations

from PIL import Image, ImageDraw

from manga_translator.infrastructure.inpainter.solid_fill import SolidFillInpainter


# ---------- 基本属性 ----------

def test_solid_fill_name():
    """name 应为 'solid_fill'。"""
    inpainter = SolidFillInpainter()
    assert inpainter.name == "solid_fill"


# ---------- 采样 + 填充行为 ----------

def test_solid_fill_white_background_with_black_corners():
    """白底图 + bbox 四角外画黑线（模拟气泡边），采样区避开四角，填充白色。

    V1.18.3 采样策略：采样区为 bbox 外部四条边，每条边长度基于中心区
    （bbox 四角内缩 trim），因此 bbox 四角向外延伸的黑线不被采样。
    """
    img = Image.new("RGB", (100, 100), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    # 在 bbox (20,30,80,70) 四角外侧画黑线，模拟气泡边
    draw.rectangle([15, 25, 20, 30], fill=(0, 0, 0))  # 左上外
    draw.rectangle([80, 25, 85, 30], fill=(0, 0, 0))  # 右上外
    draw.rectangle([15, 70, 20, 75], fill=(0, 0, 0))  # 左下外
    draw.rectangle([80, 70, 85, 75], fill=(0, 0, 0))  # 右下外

    inpainter = SolidFillInpainter()
    result = inpainter.fill(img, (20, 30, 80, 70))
    center_pixel = result.getpixel((50, 50))
    # 填充色应接近纯白（RGB 偏差 ≤ 5）
    for channel in center_pixel:
        assert abs(channel - 255) <= 5


def test_solid_fill_gray_background():
    """灰底 RGB(224,224,224) 应填充灰色（偏差 ≤ 2）。"""
    gray = (224, 224, 224)
    img = Image.new("RGB", (100, 100), gray)
    inpainter = SolidFillInpainter()
    result = inpainter.fill(img, (20, 30, 80, 70))
    center_pixel = result.getpixel((50, 50))
    for i in range(3):
        assert abs(center_pixel[i] - gray[i]) <= 2


def test_solid_fill_black_background():
    """黑底应填充黑色。"""
    img = Image.new("RGB", (100, 100), (0, 0, 0))
    inpainter = SolidFillInpainter()
    result = inpainter.fill(img, (20, 30, 80, 70))
    assert result.getpixel((50, 50)) == (0, 0, 0)


def test_solid_fill_bbox_covers_whole_image():
    """bbox 覆盖整图时，四条边采样区都在图像外，回退白色填充。

    V1.18.3 算法：采样区为 bbox 外部四条边，bbox 覆盖整图时
    四条边都在图像范围外，采样区为空 → 触发 _FALLBACK_COLOR 回退 (255,255,255)。
    """
    img = Image.new("RGB", (100, 100), (0, 0, 0))
    inpainter = SolidFillInpainter()
    result = inpainter.fill(img, (-10, -10, 200, 200))
    # bbox 覆盖整图，采样区为空，回退白色
    assert result.getpixel((50, 50)) == (255, 255, 255)


def test_solid_fill_corner_trim_ratio_half_degrades_to_no_trim():
    """corner_trim_ratio=0.5 时中心区宽或高 <= 0，退化为 bbox 外围环带采样（不裁剪四角）。

    对纯色背景应正常工作（填充色与背景一致）。
    """
    gray = (224, 224, 224)
    img = Image.new("RGB", (100, 100), gray)
    inpainter = SolidFillInpainter(corner_trim_ratio=0.5, ring_ratio=0.05)
    result = inpainter.fill(img, (20, 30, 80, 70))
    center_pixel = result.getpixel((50, 50))
    for i in range(3):
        assert abs(center_pixel[i] - gray[i]) <= 2


# ---------- fill_many 多 bbox 独立采样 ----------

def test_solid_fill_fill_many_independent_colors():
    """fill_many 应为每个 bbox 独立采样 + 独立计算颜色。

    构造左半白底 + 右半灰底图，两个 bbox 分别在两侧，
    fill_many 后左 bbox 填充接近白色，右 bbox 填充接近灰色。
    """
    white = (255, 255, 255)
    gray = (224, 224, 224)
    img = Image.new("RGB", (200, 100), white)
    draw = ImageDraw.Draw(img)
    draw.rectangle([100, 0, 200, 100], fill=gray)  # 右半灰

    inpainter = SolidFillInpainter()
    result = inpainter.fill_many(img, [(20, 30, 80, 70), (120, 30, 180, 70)])
    left_center = result.getpixel((50, 50))
    right_center = result.getpixel((150, 50))
    # 左 bbox 填充接近白色
    for i in range(3):
        assert abs(left_center[i] - white[i]) <= 5
    # 右 bbox 填充接近灰色
    for i in range(3):
        assert abs(right_center[i] - gray[i]) <= 5


# ---------- 副作用 + 模式兼容 ----------

def test_solid_fill_does_not_modify_original():
    """fill 不应修改原图。"""
    img = Image.new("RGB", (100, 100), (0, 0, 0))
    original_pixel = img.getpixel((50, 50))
    inpainter = SolidFillInpainter()
    inpainter.fill(img, (20, 30, 80, 70))
    assert img.getpixel((50, 50)) == original_pixel


def test_solid_fill_handles_rgba():
    """RGBA 模式应转为 RGB 后处理，填充色与背景一致。"""
    img = Image.new("RGBA", (100, 100), (0, 0, 0, 255))
    inpainter = SolidFillInpainter()
    result = inpainter.fill(img, (20, 20, 80, 80))
    assert result.mode == "RGB"
    # 背景为黑色，填充色应为黑色
    assert result.getpixel((50, 50)) == (0, 0, 0)


# ---------- V1.18.3 关键验证：bbox 内部文字不被采样 ----------

def test_solid_fill_ignores_text_inside_bbox():
    """V1.18.3：bbox 内部有文字像素时，采样区应完全排除 bbox 内部。

    构造白底 + bbox 内部画黑色文字，采样区只采 bbox 外部白色环带，
    填充色应为白色（不被 bbox 内部黑色文字影响）。
    """
    img = Image.new("RGB", (100, 100), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    # bbox (20,30,80,70) 内部画黑色"文字"
    draw.rectangle([35, 40, 65, 60], fill=(0, 0, 0))

    inpainter = SolidFillInpainter()
    result = inpainter.fill(img, (20, 30, 80, 70))
    center_pixel = result.getpixel((50, 50))
    # 填充色应接近纯白（采样区在 bbox 外部，不受内部黑色文字影响）
    for channel in center_pixel:
        assert abs(channel - 255) <= 5


def test_solid_fill_samples_only_external_ring():
    """V1.18.3：采样区只在 bbox 外部，bbox 内部异色不影响填充色。

    构造灰底 + bbox 内部画黑色块 + bbox 外部画灰色，
    填充色应为灰色（采样 bbox 外部灰色，不受 bbox 内部黑色影响）。
    """
    gray = (200, 200, 200)
    img = Image.new("RGB", (100, 100), gray)
    draw = ImageDraw.Draw(img)
    # bbox (20,30,80,70) 内部画黑色块（模拟文字）
    draw.rectangle([30, 40, 70, 60], fill=(0, 0, 0))

    inpainter = SolidFillInpainter()
    result = inpainter.fill(img, (20, 30, 80, 70))
    center_pixel = result.getpixel((50, 50))
    # 填充色应接近灰色（采样 bbox 外部灰色环带）
    for i in range(3):
        assert abs(center_pixel[i] - gray[i]) <= 5
