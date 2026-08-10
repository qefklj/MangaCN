"""SD 管线辅助函数测试（_sd_pipeline.py）。

V2.3.9.1：验证 _expand_text_mask 膨胀量 = 配置像素数。
修复前 kernel (d, d) 实际膨胀半径只有 d/2（cv2.dilate 半径 = kernel 一半），
导致「SD 蒙版膨胀系数」参数实际效果减半——用户填回接近文字块大小的小色块。
"""
import numpy as np

from manga_translator.infrastructure.inpainter._sd_pipeline import _expand_text_mask


def test_expand_text_mask_dilates_full_radius():
    """膨胀 10px：mask 边界应向四周扩展 10px（水平/垂直）。"""
    mask = np.zeros((100, 100), dtype=np.uint8)
    mask[50, 50] = 255
    expanded = _expand_text_mask(mask, 10)
    ys, xs = np.nonzero(expanded > 127)
    # 单像素 mask 在 (50,50)，膨胀半径 10 → 覆盖 [40,60]
    assert xs.min() <= 40, f"左边界 {xs.min()} 应 ≤ 40（膨胀量减半 bug）"
    assert xs.max() >= 60, f"右边界 {xs.max()} 应 ≥ 60（膨胀量减半 bug）"
    assert ys.min() <= 40, f"上边界 {ys.min()} 应 ≤ 40（膨胀量减半 bug）"
    assert ys.max() >= 60, f"下边界 {ys.max()} 应 ≥ 60（膨胀量减半 bug）"


def test_expand_text_mask_zero_returns_original():
    """dilate_px=0 时原样返回，不膨胀。"""
    mask = np.zeros((10, 10), dtype=np.uint8)
    mask[3:7, 3:7] = 255
    result = _expand_text_mask(mask, 0)
    assert np.array_equal(result, mask)


def test_expand_text_mask_rect_expands_bbox():
    """矩形 mask 膨胀 5px：bbox 四周各扩 5px。

    mask[20:40, 25:35] 实际像素范围 x∈[25,34], y∈[20,39]；
    膨胀 5px 后 → x∈[20,39], y∈[15,44]。
    """
    mask = np.zeros((60, 60), dtype=np.uint8)
    mask[20:40, 25:35] = 255
    expanded = _expand_text_mask(mask, 5)
    ys, xs = np.nonzero(expanded > 127)
    assert xs.min() <= 20, f"左边界 {xs.min()} 应 ≤ 20"
    assert xs.max() >= 39, f"右边界 {xs.max()} 应 ≥ 39"
    assert ys.min() <= 15, f"上边界 {ys.min()} 应 ≤ 15"
    assert ys.max() >= 44, f"下边界 {ys.max()} 应 ≥ 44"
