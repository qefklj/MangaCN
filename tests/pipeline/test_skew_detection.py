"""V2.2.2：倾斜文本检测单元测试。

测试 _detect_skew_centers 和 _is_bbox_contains_any_center 辅助函数，
以及 _extract_image / _extract_image_hybrid 中的倾斜检测集成逻辑。

使用 mock PPOCRv6Det 返回预构造的多边形，避免依赖真实模型。
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image

from manga_translator.infrastructure.detection import TextPolygon
from manga_translator.pipeline.extract import (
    _detect_skew_centers,
    _is_bbox_contains_any_center,
)


# ---------- _detect_skew_centers 单元测试 ----------

def _make_polygon(points: list[tuple[float, float]]) -> TextPolygon:
    """构造 TextPolygon 测试辅助。"""
    return TextPolygon(
        polygon=np.array(points, dtype=np.int32),
        score=0.9,
    )


def _make_horizontal_polygon(cx: float, cy: float, w: int = 100, h: int = 20) -> TextPolygon:
    """构造水平文本多边形（angle ≈ 0°）。"""
    x1, y1 = cx - w / 2, cy - h / 2
    x2, y2 = cx + w / 2, cy + h / 2
    return _make_polygon([(x1, y1), (x2, y1), (x2, y2), (x1, y2)])


def _make_vertical_polygon(cx: float, cy: float, w: int = 20, h: int = 100) -> TextPolygon:
    """构造竖排文本多边形（angle ≈ -90°）。"""
    x1, y1 = cx - w / 2, cy - h / 2
    x2, y2 = cx + w / 2, cy + h / 2
    return _make_polygon([(x1, y1), (x2, y1), (x2, y2), (x1, y2)])


def _make_skewed_polygon(cx: float, cy: float, angle_deg: float = 45) -> TextPolygon:
    """构造倾斜文本多边形（指定旋转角度）。

    cv2.minAreaRect 返回的 angle 范围 [-90, 0)，
    传入 angle_deg 表示期望的 abs(angle) 值。
    """
    w, h = 100, 20
    # 以 (cx, cy) 为中心，旋转 angle_deg 度构造 4 个顶点
    rad = np.radians(angle_deg)
    cos_r, sin_r = np.cos(rad), np.sin(rad)
    corners = [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]
    points = []
    for dx, dy in corners:
        rx = cx + dx * cos_r - dy * sin_r
        ry = cy + dx * sin_r + dy * cos_r
        points.append((rx, ry))
    return _make_polygon(points)


def test_detect_skew_centers_empty():
    """无检测结果时返回空列表。"""
    mock_det = MagicMock()
    mock_det.detect.return_value = []
    img = Image.new("RGB", (100, 100))
    result = _detect_skew_centers(mock_det, img, 5.0)
    assert result == []


def test_detect_skew_centers_horizontal():
    """水平文本（angle ≈ 0°）不被判定为倾斜。"""
    mock_det = MagicMock()
    mock_det.detect.return_value = [_make_horizontal_polygon(50, 50)]
    img = Image.new("RGB", (100, 100))
    result = _detect_skew_centers(mock_det, img, 5.0)
    assert result == [], f"水平文本不应判定为倾斜，got {result}"


def test_detect_skew_centers_vertical():
    """竖排文本（angle ≈ -90°）不被判定为倾斜。"""
    mock_det = MagicMock()
    mock_det.detect.return_value = [_make_vertical_polygon(50, 50)]
    img = Image.new("RGB", (100, 100))
    result = _detect_skew_centers(mock_det, img, 5.0)
    assert result == [], f"竖排文本不应判定为倾斜，got {result}"


def test_detect_skew_centers_skewed_45():
    """倾斜 45° 的文本被判定为倾斜。"""
    mock_det = MagicMock()
    mock_det.detect.return_value = [_make_skewed_polygon(50, 50, 45)]
    img = Image.new("RGB", (100, 100))
    result = _detect_skew_centers(mock_det, img, 5.0)
    assert len(result) == 1, f"45° 倾斜文本应被检测到，got {result}"
    cx, cy = result[0]
    # 中心坐标应在 (50, 50) 附近（旋转不改变中心）
    assert abs(cx - 50) < 5 and abs(cy - 50) < 5


def test_detect_skew_centers_skewed_30():
    """倾斜 30° 的文本被判定为倾斜（在 [5°, 85°] 范围内）。"""
    mock_det = MagicMock()
    mock_det.detect.return_value = [_make_skewed_polygon(50, 50, 30)]
    img = Image.new("RGB", (100, 100))
    result = _detect_skew_centers(mock_det, img, 5.0)
    assert len(result) == 1


def test_detect_skew_centers_mixed():
    """混合场景：水平 + 竖排 + 倾斜，仅倾斜被检出。"""
    mock_det = MagicMock()
    mock_det.detect.return_value = [
        _make_horizontal_polygon(25, 25),   # 水平，不倾斜
        _make_vertical_polygon(75, 25),     # 竖排，不倾斜
        _make_skewed_polygon(50, 75, 45),   # 倾斜
    ]
    img = Image.new("RGB", (100, 100))
    result = _detect_skew_centers(mock_det, img, 5.0)
    assert len(result) == 1


def test_detect_skew_centers_threshold_edge():
    """阈值边界：angle=5° 恰好等于阈值，应判定为倾斜（>=）。"""
    mock_det = MagicMock()
    mock_det.detect.return_value = [_make_skewed_polygon(50, 50, 5)]
    img = Image.new("RGB", (100, 100))
    result = _detect_skew_centers(mock_det, img, 5.0)
    # angle=5° 应被判定为倾斜（>= threshold）
    assert len(result) == 1


# ---------- _is_bbox_contains_any_center 单元测试 ----------

def test_is_bbox_contains_any_center_empty():
    """空中心列表返回 False。"""
    assert _is_bbox_contains_any_center((0, 0, 100, 100), []) is False


def test_is_bbox_contains_any_center_inside():
    """中心在 bbox 内返回 True。"""
    assert _is_bbox_contains_any_center((10, 10, 90, 90), [(50, 50)]) is True


def test_is_bbox_contains_any_center_outside():
    """中心在 bbox 外返回 False。"""
    assert _is_bbox_contains_any_center((10, 10, 90, 90), [(5, 5)]) is False


def test_is_bbox_contains_any_center_edge():
    """中心在 bbox 边界上返回 True（<= 和 >=）。"""
    assert _is_bbox_contains_any_center((10, 10, 90, 90), [(10, 10)]) is True
    assert _is_bbox_contains_any_center((10, 10, 90, 90), [(90, 90)]) is True


def test_is_bbox_contains_any_center_multiple():
    """多个中心，任一在 bbox 内即返回 True。"""
    centers = [(5, 5), (50, 50), (200, 200)]
    assert _is_bbox_contains_any_center((10, 10, 90, 90), centers) is True


# ---------- _extract_image 集成测试 ----------

def test_extract_with_skew_detection_filters_bbox(tmp_path: Path):
    """倾斜检测启用时，包含倾斜中心的 bbox 被过滤。"""
    # 创建测试图片
    img_path = tmp_path / "test.png"
    Image.new("RGB", (200, 200), "white").save(img_path)

    # mock detector: 返回 2 个区域，一个包含倾斜中心，一个不包含
    from manga_translator.core.detector import TextRegion
    mock_detector = MagicMock()
    mock_detector.detect.return_value = [
        TextRegion(bbox=(10, 10, 90, 90), mask=None, orientation="h"),    # 包含 (50, 75)
        TextRegion(bbox=(110, 10, 190, 90), mask=None, orientation="h"),  # 不包含
    ]

    # mock OCR
    mock_ocr = MagicMock()
    mock_ocr.recognize.return_value = "テスト"

    # mock PPOCRv6Det: 返回一个倾斜文本多边形，中心在 (50, 75)
    mock_ppocr_det = MagicMock()
    mock_ppocr_det.detect.return_value = [_make_skewed_polygon(50, 75, 45)]

    from manga_translator.pipeline.extract import _extract_image

    blocks = _extract_image(
        img_path,
        image_idx=0,
        rel_path="test.png",
        detector=mock_detector,
        ocr=mock_ocr,
        orientation_override=None,
        ppocr_det=mock_ppocr_det,
        enable_skew_detection=True,
        skew_angle_threshold=5.0,
    )

    # 应过滤掉第一个 bbox（包含倾斜中心），只保留第二个
    assert len(blocks) == 1
    assert blocks[0].bbox == (110, 10, 190, 90)


def test_extract_without_skew_detection_keeps_all(tmp_path: Path):
    """倾斜检测禁用时，所有 bbox 保留。"""
    img_path = tmp_path / "test.png"
    Image.new("RGB", (200, 200), "white").save(img_path)

    from manga_translator.core.detector import TextRegion
    mock_detector = MagicMock()
    mock_detector.detect.return_value = [
        TextRegion(bbox=(10, 10, 90, 90), mask=None, orientation="h"),
        TextRegion(bbox=(110, 10, 190, 90), mask=None, orientation="h"),
    ]

    mock_ocr = MagicMock()
    mock_ocr.recognize.return_value = "テスト"

    from manga_translator.pipeline.extract import _extract_image

    blocks = _extract_image(
        img_path,
        image_idx=0,
        rel_path="test.png",
        detector=mock_detector,
        ocr=mock_ocr,
        orientation_override=None,
        ppocr_det=None,
        enable_skew_detection=False,
        skew_angle_threshold=5.0,
    )

    # 倾斜检测禁用，两个 bbox 都保留
    assert len(blocks) == 2
