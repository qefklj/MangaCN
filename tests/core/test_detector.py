"""测试 core/detector.py 的异常类型规范（S1-5）。

验证 Detector 模块不再使用过宽的 except Exception，改为底层库实际抛出的具体异常类型组合,
避免捕获 KeyboardInterrupt 等不应拦截的异常。

V2.0.4.3：新增 _area / _contain_ratio / _merge_overlapping 单元测试。
V2.2.3：_suppress_overlapping 改为 _merge_overlapping，行为从"删除小框"改为"并集合并"。
"""
from __future__ import annotations

import numpy as np
from PIL import Image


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


def test_merge_overlapping_merges_when_above_threshold():
    """大框覆盖小框 ≥ 阈值面积，合并为并集。"""
    from manga_translator.core.detector import _merge_overlapping

    # big=100x100=10000，small=50x80=4000
    # small 位于 (25,25)-(75,105)，与 big 相交 (25,25)-(75,100)=50*75=3750
    # 3750/4000=0.9375 ≥ 0.5，合并为并集 (0,0,100,105)
    big = _make_region((0, 0, 100, 100))
    small = _make_region((25, 25, 75, 105))
    result = _merge_overlapping([big, small], contain_threshold=0.5)
    assert len(result) == 1
    # 并集 bbox
    assert result[0].bbox == (0, 0, 100, 105)


def test_merge_overlapping_keeps_disjoint_when_below_threshold():
    """大框覆盖小框 < 阈值面积，两个框都保留。"""
    from manga_translator.core.detector import _merge_overlapping

    # big=100x100，small=100x100，相交 50x50=2500，small 面积 10000，比例 0.25
    big = _make_region((0, 0, 100, 100))
    small = _make_region((50, 50, 150, 150))
    result = _merge_overlapping([big, small], contain_threshold=0.5)
    assert len(result) == 2
    assert big in result and small in result


def test_merge_overlapping_keeps_completely_disjoint():
    """不相交的框全部保留。"""
    from manga_translator.core.detector import _merge_overlapping

    r1 = _make_region((0, 0, 50, 50))
    r2 = _make_region((100, 100, 150, 150))
    r3 = _make_region((200, 200, 250, 250))
    result = _merge_overlapping([r1, r2, r3], contain_threshold=0.5)
    assert len(result) == 3


def test_merge_overlapping_preserves_order():
    """合并后保持原始阅读顺序，合并框放在组内首个框的位置。"""
    from manga_translator.core.detector import _merge_overlapping

    # 输入顺序：r1(上) → r_big(中) → r2_small(被包含) → r3(下)
    r1 = _make_region((0, 0, 100, 50))
    r_big = _make_region((0, 100, 100, 300))
    r2_small = _make_region((10, 110, 90, 200))  # 完全在 r_big 内
    r3 = _make_region((0, 350, 100, 400))
    result = _merge_overlapping([r1, r_big, r2_small, r3], contain_threshold=0.5)
    # r_big 和 r2_small 合并为 (0,100,100,300)，放在 r_big 的位置
    assert len(result) == 3
    assert result[0] == r1
    assert result[1].bbox == (0, 100, 100, 300)  # 合并后的并集
    assert result[2] == r3


def test_merge_overlapping_single_region():
    """单个框直接返回（长度不变）。"""
    from manga_translator.core.detector import _merge_overlapping

    r = _make_region((0, 0, 100, 100))
    result = _merge_overlapping([r], contain_threshold=0.5)
    assert result == [r]


def test_merge_overlapping_empty_list():
    """空列表返回空列表。"""
    from manga_translator.core.detector import _merge_overlapping

    result = _merge_overlapping([], contain_threshold=0.5)
    assert result == []


def test_merge_overlapping_nested_large_small_small():
    """一个大框包含两个小框，三个框合并为一个并集。"""
    from manga_translator.core.detector import _merge_overlapping

    big = _make_region((0, 0, 200, 200))
    small1 = _make_region((10, 10, 50, 50))     # 完全在 big 内
    small2 = _make_region((100, 100, 150, 150))  # 完全在 big 内
    result = _merge_overlapping([big, small1, small2], contain_threshold=0.5)
    assert len(result) == 1
    # 并集就是 big 本身（small1 和 small2 都在 big 内）
    assert result[0].bbox == (0, 0, 200, 200)


def test_merge_overlapping_chain_merge():
    """连锁合并：A和B重叠→合并为AB，AB又和C重叠→合并为ABC。"""
    from manga_translator.core.detector import _merge_overlapping

    # 三个框依次重叠：A(0,0,100,100), B(50,0,150,100), C(100,0,200,100)
    # A 覆盖 B 的 50%（100x50/100x100=0.5），B 覆盖 C 的 50%
    a = _make_region((0, 0, 100, 100))
    b = _make_region((50, 0, 150, 100))
    c = _make_region((100, 0, 200, 100))
    result = _merge_overlapping([a, b, c], contain_threshold=0.5)
    assert len(result) == 1
    # 并集 (0,0,200,100)
    assert result[0].bbox == (0, 0, 200, 100)


# ---------- V2.0.4.3：Detector 集成测试 ----------


class _FakeBackend:
    """L4：模拟 CTDDetectorBackend，替代旧版 _FakeModel 直接注入 detector._model。"""

    def __init__(self, blk_list_fn=None):
        self._blk_list_fn = blk_list_fn

    def ensure_loaded(self):
        pass

    def detect_raw(self, img_bgr):
        if self._blk_list_fn is None:
            raise RuntimeError("_FakeBackend 未设置 _blk_list_fn")
        return self._blk_list_fn(img_bgr)


def _make_fake_block(xyxy, vertical=False):
    class _FakeBlock:
        pass
    b = _FakeBlock()
    b.xyxy = xyxy
    b.vertical = vertical
    return b


def test_detector_construct_accepts_contain_threshold():
    """Detector 构造函数接受 contain_threshold 参数。"""
    from manga_translator.core.detector import Detector

    d1 = Detector(backend=None, contain_threshold=0.5)
    assert d1._contain_threshold == 0.5
    d2 = Detector(backend=None, contain_threshold=1.0)
    assert d2._contain_threshold == 1.0
    # 默认值 0.5
    d3 = Detector()
    assert d3._contain_threshold == 0.5


def test_detector_construct_accepts_min_side_ratio():
    """V2.4.7：Detector 构造函数接受 min_side_ratio 参数。"""
    from manga_translator.core.detector import Detector

    d1 = Detector(backend=None, min_side_ratio=0.005)
    assert d1._min_side_ratio == 0.005
    # 默认 0=禁用
    d2 = Detector()
    assert d2._min_side_ratio == 0.0


def test_detector_detect_applies_merge():
    """Detector.detect() 末尾调用 _merge_overlapping，合并生效。"""
    from manga_translator.core.detector import Detector

    def _detect(img_bgr):
        blk_list = [
            _make_fake_block([0, 0, 200, 200], vertical=False),
            _make_fake_block([10, 10, 50, 50], vertical=False),
        ]
        mask = np.zeros(img_bgr.shape[:2], dtype=np.uint8)
        return mask, mask, blk_list

    detector = Detector(backend=_FakeBackend(_detect), contain_threshold=0.5)

    img = Image.new("RGB", (300, 300), color="white")
    regions = detector.detect(img)

    # 大框和小框合并为一个并集
    assert len(regions) == 1
    assert regions[0].bbox == (0, 0, 200, 200)


def test_detector_detect_no_merge_when_threshold_1():
    """contain_threshold=1.0 时仅完全包含才合并。"""
    from manga_translator.core.detector import Detector

    def _detect(img_bgr):
        blk_list = [
            _make_fake_block([0, 0, 200, 200], vertical=False),
            # 部分重叠（不完全包含），threshold=1.0 不抑制
            _make_fake_block([150, 150, 300, 300], vertical=False),
        ]
        mask = np.zeros(img_bgr.shape[:2], dtype=np.uint8)
        return mask, mask, blk_list

    detector = Detector(backend=_FakeBackend(_detect), contain_threshold=1.0)

    img = Image.new("RGB", (400, 400), color="white")
    regions = detector.detect(img)
    assert len(regions) == 2  # 都保留


# ---------- V2.1.0.1：mask 按 bbox 分割测试 ----------


def test_detector_detect_mask_isolated_per_region():
    """V2.1.0.1：每个 region 的 mask 只包含自身 bbox 范围内的像素，互不重叠。

    修复前：所有 region 共享同一张整图合并 mask，导致嵌字时填回范围重叠。
    修复后：从整图 mask_refined 按 bbox 裁剪，每个 region 的 mask 独立。
    """
    from manga_translator.core.detector import Detector

    def _detect(img_bgr):
        h, w = img_bgr.shape[:2]
        blk_list = [
            _make_fake_block([10, 10, 60, 40], vertical=False),
            _make_fake_block([100, 100, 150, 130], vertical=False),
        ]
        # 整图合并 mask：两个区域都有文字像素
        mask_refined = np.zeros((h, w), dtype=np.uint8)
        mask_refined[15:35, 20:50] = 255   # 区域1 文字像素
        mask_refined[105:125, 110:140] = 255  # 区域2 文字像素
        return mask_refined, mask_refined, blk_list

    detector = Detector(backend=_FakeBackend(_detect), contain_threshold=1.0)  # 不合并，保留两个框

    img = Image.new("RGB", (200, 200), color="white")
    regions = detector.detect(img)
    assert len(regions) == 2

    # 按 bbox 找回对应 region（detect 末尾按阅读顺序排序）
    reg1 = next(r for r in regions if r.bbox == (10, 10, 60, 40))
    reg2 = next(r for r in regions if r.bbox == (100, 100, 150, 130))

    # 两个 region 的 mask 都应存在
    assert reg1.mask is not None
    assert reg2.mask is not None

    # reg1 的 mask 只在自身 bbox 内有像素，reg2 bbox 范围应为 0
    assert np.any(reg1.mask[15:35, 20:50] > 0)  # 自身文字像素保留
    assert np.all(reg1.mask[100:130, 100:150] == 0)  # reg2 区域为 0

    # reg2 的 mask 只在自身 bbox 内有像素，reg1 bbox 范围应为 0
    assert np.any(reg2.mask[105:125, 110:140] > 0)  # 自身文字像素保留
    assert np.all(reg2.mask[10:40, 10:60] == 0)  # reg1 区域为 0

    # 两个 mask 应不同（修复前会完全相同）
    assert not np.array_equal(reg1.mask, reg2.mask)


def test_detector_detect_mask_getbbox_returns_block_local_bbox():
    """V2.1.0.1：mask 的 getbbox() 返回该 block 文字在整图中的外接矩形。

    嵌字阶段 mask_to_fill_bbox 依赖此行为决定填回范围。
    修复前所有 mask 的 getbbox() 返回整图所有文字的外接矩形（相同大矩形）。
    """
    from manga_translator.core.detector import Detector

    def _detect(img_bgr):
        h, w = img_bgr.shape[:2]
        blk_list = [
            _make_fake_block([10, 10, 60, 40], vertical=False),
            _make_fake_block([100, 100, 150, 130], vertical=False),
        ]
        mask_refined = np.zeros((h, w), dtype=np.uint8)
        mask_refined[15:35, 20:50] = 255
        mask_refined[105:125, 110:140] = 255
        return mask_refined, mask_refined, blk_list

    detector = Detector(backend=_FakeBackend(_detect), contain_threshold=1.0)
    img = Image.new("RGB", (200, 200), color="white")
    regions = detector.detect(img)

    reg1 = next(r for r in regions if r.bbox == (10, 10, 60, 40))
    reg2 = next(r for r in regions if r.bbox == (100, 100, 150, 130))

    from PIL import Image as PILImage

    bbox1 = PILImage.fromarray(reg1.mask).convert("L").getbbox()
    bbox2 = PILImage.fromarray(reg2.mask).convert("L").getbbox()

    # reg1 的 getbbox 应在自身 bbox 范围内（文字像素 20-50, 15-35）
    assert bbox1 is not None
    assert bbox1[0] >= 10 and bbox1[2] <= 60  # x 范围在 bbox1 内
    assert bbox1[1] >= 10 and bbox1[3] <= 40  # y 范围在 bbox1 内

    # reg2 的 getbbox 应在自身 bbox 范围内
    assert bbox2 is not None
    assert bbox2[0] >= 100 and bbox2[2] <= 150
    assert bbox2[1] >= 100 and bbox2[3] <= 130

    # 两个 getbbox 应不同
    assert bbox1 != bbox2


def test_detector_detect_mask_none_when_model_returns_none():
    """V2.1.0.1：模型返回 mask_refined=None 时，region.mask 保持 None。"""
    from manga_translator.core.detector import Detector

    def _detect(img_bgr):
        blk_list = [_make_fake_block([0, 0, 100, 100], vertical=False)]
        # 模型未返回 mask（None）
        return None, None, blk_list

    detector = Detector(backend=_FakeBackend(_detect))
    img = Image.new("RGB", (200, 200), color="white")
    regions = detector.detect(img)
    assert len(regions) == 1
    assert regions[0].mask is None


# ---------- V2.4.7：微小 bbox 过滤测试 ----------


def test_detector_detect_filters_tiny_bbox():
    """V2.4.7：bbox 短边小于图片短边的 min_side_ratio 时被过滤。

    图片 2000x2000，短边=2000。min_side_ratio=0.005 → 阈值=10px。
    一个 bbox 短边 5px（微小），一个短边 100px（正常），微小框被过滤、正常框保留。
    """
    from manga_translator.core.detector import Detector

    def _detect(img_bgr):
        blk_list = [
            _make_fake_block([0, 0, 5, 5], vertical=False),            # 微小框（短边 5px）
            _make_fake_block([100, 100, 200, 200], vertical=False),    # 正常框
        ]
        mask = np.zeros(img_bgr.shape[:2], dtype=np.uint8)
        return mask, mask, blk_list

    # 禁用合并，避免微小框被并入大框影响判定
    detector = Detector(backend=_FakeBackend(_detect), contain_threshold=1.0, min_side_ratio=0.005)
    img = Image.new("RGB", (2000, 2000), color="white")
    regions = detector.detect(img)
    assert len(regions) == 1
    assert regions[0].bbox == (100, 100, 200, 200)


def test_detector_detect_keeps_all_when_disabled():
    """V2.4.7：min_side_ratio=0（默认）时不做过滤，所有框保留。"""
    from manga_translator.core.detector import Detector

    def _detect(img_bgr):
        blk_list = [
            _make_fake_block([0, 0, 5, 5], vertical=False),
            _make_fake_block([100, 100, 200, 200], vertical=False),
        ]
        mask = np.zeros(img_bgr.shape[:2], dtype=np.uint8)
        return mask, mask, blk_list

    detector = Detector(backend=_FakeBackend(_detect), contain_threshold=1.0, min_side_ratio=0.0)
    img = Image.new("RGB", (2000, 2000), color="white")
    regions = detector.detect(img)
    assert len(regions) == 2


def test_detector_detect_filters_by_image_short_side():
    """V2.4.7：阈值基于图片短边而非长边计算。

    图片 2000(宽)x1000(高)，图片短边=1000。min_side_ratio=0.01 → 阈值=10px。
    一个 bbox 短边 5px（微小）被过滤，一个短边 40px（正常）保留。
    """
    from manga_translator.core.detector import Detector

    def _detect(img_bgr):
        blk_list = [
            _make_fake_block([0, 0, 50, 5], vertical=False),            # 微小框（短边 5px）
            _make_fake_block([60, 60, 100, 100], vertical=False),       # 正常框
        ]
        mask = np.zeros(img_bgr.shape[:2], dtype=np.uint8)
        return mask, mask, blk_list

    detector = Detector(backend=_FakeBackend(_detect), contain_threshold=1.0, min_side_ratio=0.01)
    img = Image.new("RGB", (2000, 1000), color="white")
    regions = detector.detect(img)
    assert len(regions) == 1
    assert regions[0].bbox == (60, 60, 100, 100)
