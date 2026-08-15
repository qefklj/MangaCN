"""测试 DominantFill 主色填充后端：避角采样 + 量化众数颜色填充。

V1.18.3：采样区域从 bbox 内部改为 bbox 外部四条边，
完全排除 bbox 内部像素（含文字像素），仅采 bbox 边缘向外延伸的背景色。
V1.18.4：众数颜色 RGB 三通道均 ≥ 252 时，直接返回纯白 (255, 255, 255)，
避免纯白背景被众数取到偏灰像素 (252,252,252)。

量化：每通道 rgb >> 3（0-31 共 32 档），合并为单索引
      r_idx*1024 + g_idx*32 + b_idx（共 32768 档）。
反量化：idx * 8 + 4 取分档中心，避免分档边界偏移。
"""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw

from manga_translator.infrastructure.inpainter.dominant_fill import DominantFillInpainter


# ---------- 基本属性 ----------

def test_dominant_fill_name():
    """name 应为 'dominant_fill'。"""
    inpainter = DominantFillInpainter()
    assert inpainter.name == "dominant_fill"


# ---------- 采样 + 众数聚合行为 ----------

def test_dominant_fill_white_background():
    """纯白背景 → 众数分档 31 → 反量化 (252,252,252) → V1.18.4 提升为纯白 255。

    255 >> 3 = 31，反量化 31*8+4 = 252。
    V1.18.4：252 ≥ 252 触发白场提升，返回 (255, 255, 255)。
    """
    img = Image.new("RGB", (100, 100), (255, 255, 255))
    inpainter = DominantFillInpainter()
    result = inpainter.fill(img, (20, 30, 80, 70))
    center_pixel = result.getpixel((50, 50))
    # V1.18.4：白场提升为 255
    assert center_pixel == (255, 255, 255)


def test_dominant_fill_jpeg_perturbed_background():
    """JPEG 扰动背景（250~255 随机扰动）量化后归为分档 31，V1.18.4 提升为 255。

    250>>3=31, 255>>3=31，所有扰动像素归为同一分档，
    众数取分档 31，反量化 (252, 252, 252) ≥ 252 → V1.18.4 提升为 (255, 255, 255)。
    """
    rng = np.random.default_rng(seed=42)
    arr = rng.integers(low=250, high=256, size=(100, 100, 3), dtype=np.uint8)
    img = Image.fromarray(arr, mode="RGB")
    inpainter = DominantFillInpainter()
    result = inpainter.fill(img, (20, 30, 80, 70))
    center_pixel = result.getpixel((50, 50))
    # V1.18.4：白场提升为 255
    assert center_pixel == (255, 255, 255)


def test_dominant_fill_dot_pattern_background():
    """白底稀疏黑点（每 10×10 区域画 1 个黑点）众数仍为白色分档，V1.18.4 提升为 255。

    白色像素占多数（9900/10000），众数取白色分档 31，
    反量化 (252, 252, 252) ≥ 252 → V1.18.4 提升为 (255, 255, 255)。
    """
    img = Image.new("RGB", (100, 100), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    # 每 10×10 区域画 1 个黑点：x=5,15,25,...,95；y=5,15,25,...,95
    for x in range(5, 100, 10):
        for y in range(5, 100, 10):
            draw.point([x, y], fill=(0, 0, 0))

    inpainter = DominantFillInpainter()
    result = inpainter.fill(img, (20, 30, 80, 70))
    center_pixel = result.getpixel((50, 50))
    # V1.18.4：白场提升为 255
    assert center_pixel == (255, 255, 255)


# ---------- fill_many 多 bbox 独立采样 ----------

def test_dominant_fill_fill_many_independent():
    """fill_many 应为每个 bbox 独立采样 + 独立计算众数。

    构造左半白底 + 右半灰底 (224,224,224) 图，两个 bbox 分别在两侧：
    - 左 bbox 众数为白色分档 31，反量化 (252,252,252) ≥ 252 → V1.18.4 提升为 (255,255,255)
    - 右 bbox 众数为灰色分档 28（224>>3=28），反量化 (228,228,228) < 252 不提升
    """
    img = Image.new("RGB", (200, 100), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([100, 0, 200, 100], fill=(224, 224, 224))  # 右半灰

    inpainter = DominantFillInpainter()
    result = inpainter.fill_many(img, [(20, 30, 80, 70), (120, 30, 180, 70)])
    left_center = result.getpixel((50, 50))
    right_center = result.getpixel((150, 50))
    # 左 bbox 众数白色，V1.18.4 提升为 255
    assert left_center == (255, 255, 255)
    # 右 bbox 众数灰色分档 28，反量化 (228, 228, 228)，不提升
    for channel in right_center:
        assert abs(channel - 228) <= 5


# ---------- V1.18.4 白场提升边界验证 ----------

def test_dominant_fill_gray_below_threshold_not_lifted():
    """V1.18.4：众数颜色 < 252 时不提升，保持反量化值。

    灰底 (200,200,200)：200>>3=25，反量化 25*8+4=204 < 252，不提升，填充 (204,204,204)。
    """
    img = Image.new("RGB", (100, 100), (200, 200, 200))
    inpainter = DominantFillInpainter()
    result = inpainter.fill(img, (20, 30, 80, 70))
    center_pixel = result.getpixel((50, 50))
    # 不提升，保持反量化值 204
    for channel in center_pixel:
        assert abs(channel - 204) <= 5


def test_dominant_fill_threshold_boundary_248():
    """V1.18.4 边界：248 量化到分档 31，反量化 252，触发提升。

    248>>3=31，反量化 31*8+4=252 ≥ 252 → 提升为 255。
    验证 248-255 范围的像素都会被提升为纯白。
    """
    img = Image.new("RGB", (100, 100), (248, 248, 248))
    inpainter = DominantFillInpainter()
    result = inpainter.fill(img, (20, 30, 80, 70))
    center_pixel = result.getpixel((50, 50))
    # 248 量化到分档 31，反量化 252 ≥ 252，提升为 255
    assert center_pixel == (255, 255, 255)


def test_dominant_fill_threshold_boundary_247():
    """V1.18.4 边界：247 量化到分档 30，反量化 244，不提升。

    247>>3=30，反量化 30*8+4=244 < 252，不提升，保持 244。
    """
    img = Image.new("RGB", (100, 100), (247, 247, 247))
    inpainter = DominantFillInpainter()
    result = inpainter.fill(img, (20, 30, 80, 70))
    center_pixel = result.getpixel((50, 50))
    # 247 量化到分档 30，反量化 244 < 252，不提升
    for channel in center_pixel:
        assert abs(channel - 244) <= 5
