"""expand_bbox 函数测试：bbox 按短边比例扩边，clamp 到图像边界。

V2.0.4.7：扩边算法从"按各自边长"改为"按短边"。
短边 short = min(w, h)，扩边量 pad = int(short * ratio)，四条边各扩 pad。
"""
import pytest

from manga_translator.pipeline.extract import expand_bbox


def test_expand_bbox_zero_ratio_returns_original_as_tuple():
    """ratio=0 不扩边，返回原 bbox（转为 tuple）。"""
    result = expand_bbox((100, 100, 200, 200), 1000, 1000, 0.0)
    assert result == (100, 100, 200, 200)


def test_expand_bbox_negative_ratio_returns_original():
    """ratio<0 不扩边。"""
    result = expand_bbox((100, 100, 200, 200), 1000, 1000, -0.1)
    assert result == (100, 100, 200, 200)


def test_expand_bbox_10_percent_expand():
    """V2.0.4.7：ratio=0.1 按短边扩边。bbox 100x100（正方形），短边=100，pad=10。"""
    result = expand_bbox((100, 100, 200, 200), 1000, 1000, 0.1)
    assert result == (90, 90, 210, 210)


def test_expand_bbox_accepts_list_input():
    """接受 list 类型的 bbox（block.bbox 是 list）。"""
    result = expand_bbox([100, 100, 200, 200], 1000, 1000, 0.1)
    assert result == (90, 90, 210, 210)
    assert isinstance(result, tuple)


def test_expand_bbox_clamp_left_top_boundary():
    """扩边超出左/上边界时 clamp 到 0。bbox 20x20，短边=20，pad=2。"""
    result = expand_bbox((5, 5, 25, 25), 1000, 1000, 0.1)
    assert result == (3, 3, 27, 27)


def test_expand_bbox_clamp_right_bottom_boundary():
    """扩边超出右/下边界时 clamp 到图像尺寸。bbox 10x10，短边=10，pad=1。"""
    result = expand_bbox((85, 85, 95, 95), 100, 100, 0.1)
    assert result == (84, 84, 96, 96)


def test_expand_bbox_full_cover_image():
    """bbox 已覆盖整图时扩边被 clamp 到图像尺寸。"""
    result = expand_bbox((0, 0, 100, 100), 100, 100, 0.5)
    assert result == (0, 0, 100, 100)


def test_expand_bbox_non_square_short_edge_aligned():
    """V2.0.4.7：非正方形 bbox 按短边扩边（旧版按各自边长）。

    bbox 200x50（宽200，高50），短边=50，ratio=0.1，pad=5
    旧版期望：(80, 95, 320, 155)（dx=20, dy=5）
    新版期望：(95, 95, 305, 155)（pad=5，四边统一）
    """
    result = expand_bbox((100, 100, 300, 150), 1000, 1000, 0.1)
    assert result == (95, 95, 305, 155)


def test_expand_bbox_truncation_to_integer():
    """扩边结果截断为整数（int 转换）。bbox 99x99，短边=99，pad=int(9.9)=9。"""
    result = expand_bbox((101, 101, 200, 200), 1000, 1000, 0.1)
    assert result == (92, 92, 209, 209)


def test_expand_bbox_user_example_50x200_ratio_1():
    """V2.0.4.7：用户示例验证。50×200 bbox，ratio=1.0 → 150×300。

    短边=50，pad=int(50*1.0)=50，四边各扩 50：
    - 宽：0-50 + 50+50 = 150
    - 高：0-200 + 50+50 = 300
    """
    result = expand_bbox((100, 100, 150, 300), 1000, 1000, 1.0)
    assert result == (50, 50, 200, 350)
    # 验证扩边后尺寸：宽 200-50=150，高 350-50=300
    assert (result[2] - result[0], result[3] - result[1]) == (150, 300)
