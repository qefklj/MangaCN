"""测试 core/detector.py 的异常类型规范（S1-5）。

验证 Detector 模块不再使用过宽的 except Exception，改为底层库实际抛出的具体异常类型组合,
避免捕获 KeyboardInterrupt 等不应拦截的异常。

V2.0.4.3：新增 _area / _contain_ratio / _suppress_overlapping 单元测试。
"""
from __future__ import annotations


def test_detector_catches_specific_exceptions_not_bare_exception():
    """S1-5：Detector 应捕获具体异常类型，不应使用 except Exception。

    验证方式：检查 detector.py 源码不含 'except Exception'。
    """
    import inspect
    from manga_translator.core import detector

    source = inspect.getsource(detector)
    # 不应再有 except Exception（detector.py 有 3 处）
    assert "except Exception" not in source, \
        "detector.py 不应使用 except Exception，应改为具体异常类型"


# ---------- V2.0.4.3：bbox 重叠抑制辅助函数测试 ----------


def test_area_basic():
    """_area 计算 bbox 面积。"""
    from manga_translator.core.detector import _area

    assert _area((0, 0, 100, 50)) == 5000
    # (30-10) * (20-10) = 20 * 10 = 200
    assert _area((10, 10, 30, 20)) == 200
    # 退化 bbox 面积 0
    assert _area((50, 50, 50, 100)) == 0


def test_contain_ratio_fully_contained():
    """小框完全在大框内，返回 1.0。"""
    from manga_translator.core.detector import _contain_ratio

    big = (0, 0, 100, 100)
    small = (10, 10, 50, 50)
    assert _contain_ratio(big, small) == 1.0


def test_contain_ratio_partially_overlapping():
    """小框部分在大框内，返回正确比例。"""
    from manga_translator.core.detector import _contain_ratio

    # big=100x100, small=100x100, 小框左上角在 (50,50)，相交区域 50x50=2500
    # 小框面积 100*100=10000，比例 2500/10000=0.25
    big = (0, 0, 100, 100)
    small = (50, 50, 150, 150)
    assert _contain_ratio(big, small) == 0.25


def test_contain_ratio_disjoint():
    """两框不相交，返回 0.0。"""
    from manga_translator.core.detector import _contain_ratio

    big = (0, 0, 100, 100)
    small = (200, 200, 300, 300)
    assert _contain_ratio(big, small) == 0.0


def test_contain_ratio_zero_area_small():
    """小框面积为 0，返回 0.0（避免除零）。"""
    from manga_translator.core.detector import _contain_ratio

    big = (0, 0, 100, 100)
    # 宽 0 的退化 bbox
    small = (50, 50, 50, 100)
    assert _contain_ratio(big, small) == 0.0


def _make_region(bbox, orientation="vertical"):
    """构造测试用 TextRegion。"""
    from manga_translator.core.detector import TextRegion
    return TextRegion(bbox=bbox, orientation=orientation, label="text", mask=None)


def test_suppress_overlapping_removes_small_when_80_percent():
    """大框包含小框 ≥ 80% 面积，小框被删除。"""
    from manga_translator.core.detector import _suppress_overlapping

    # big=100x100=10000，small=50x80=4000
    # small 位于 (25,25)-(75,105)，与 big 相交 (25,25)-(75,100)=50*75=3750
    # 3750/4000=0.9375 ≥ 0.8，small 被删除
    big = _make_region((0, 0, 100, 100))
    small = _make_region((25, 25, 75, 105))
    result = _suppress_overlapping([big, small], contain_threshold=0.8)
    assert small not in result
    assert big in result
    assert len(result) == 1


def test_suppress_overlapping_keeps_small_when_below_threshold():
    """大框包含小框 < 阈值面积，小框保留。"""
    from manga_translator.core.detector import _suppress_overlapping

    # big=100x100，small=100x100，相交 50x50=2500，small 面积 10000，比例 0.25
    big = _make_region((0, 0, 100, 100))
    small = _make_region((50, 50, 150, 150))
    result = _suppress_overlapping([big, small], contain_threshold=0.8)
    assert len(result) == 2
    assert big in result and small in result


def test_suppress_overlapping_keeps_completely_disjoint():
    """不相交的框全部保留。"""
    from manga_translator.core.detector import _suppress_overlapping

    r1 = _make_region((0, 0, 50, 50))
    r2 = _make_region((100, 100, 150, 150))
    r3 = _make_region((200, 200, 250, 250))
    result = _suppress_overlapping([r1, r2, r3], contain_threshold=0.8)
    assert len(result) == 3


def test_suppress_overlapping_preserves_order():
    """抑制后保持原始阅读顺序。"""
    from manga_translator.core.detector import _suppress_overlapping

    # 输入顺序：r1(上) → r_big(中) → r2_small(被包含) → r3(下)
    r1 = _make_region((0, 0, 100, 50))
    r_big = _make_region((0, 100, 100, 300))
    r2_small = _make_region((10, 110, 90, 200))  # 完全在 r_big 内
    r3 = _make_region((0, 350, 100, 400))
    result = _suppress_overlapping([r1, r_big, r2_small, r3], contain_threshold=0.8)
    # 顺序应保持 r1 → r_big → r3（r2_small 被删除）
    assert result == [r1, r_big, r3]


def test_suppress_overlapping_single_region():
    """单个框直接返回（长度不变）。"""
    from manga_translator.core.detector import _suppress_overlapping

    r = _make_region((0, 0, 100, 100))
    result = _suppress_overlapping([r], contain_threshold=0.8)
    assert result == [r]


def test_suppress_overlapping_empty_list():
    """空列表返回空列表。"""
    from manga_translator.core.detector import _suppress_overlapping

    result = _suppress_overlapping([], contain_threshold=0.8)
    assert result == []


def test_suppress_overlapping_nested_large_small_small():
    """一个大框包含两个小框，两个小框都被删除。"""
    from manga_translator.core.detector import _suppress_overlapping

    big = _make_region((0, 0, 200, 200))
    small1 = _make_region((10, 10, 50, 50))     # 完全在 big 内
    small2 = _make_region((100, 100, 150, 150))  # 完全在 big 内
    result = _suppress_overlapping([big, small1, small2], contain_threshold=0.8)
    assert result == [big]
