"""测试 PP-OCRv6 DB 文本检测适配器。"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image

from manga_translator.exceptions import DetectionError
from manga_translator.infrastructure.detection.ppocr_det import (
    PPOCRv6Det,
    TextPolygon,
    _compute_region_score,
    _sigmoid,
    _unclip,
)


# ---------- 工具函数 ----------

def test_sigmoid():
    assert _sigmoid(np.array([0.0]))[0] == pytest.approx(0.5)


def test_unclip_expands_polygon():
    """unclip 应扩大多边形面积。"""
    # 正方形
    points = np.array([[0, 0], [100, 0], [100, 100], [0, 100]], dtype=np.float32)
    expanded = _unclip(points, 1.8)
    assert expanded is not None
    assert len(expanded) >= 3
    # 扩张后面积应更大
    from shapely.geometry import Polygon
    orig_area = Polygon(points).area
    expanded_area = Polygon(expanded).area
    assert expanded_area > orig_area


def test_unclip_degenerate_returns_none():
    """退化多边形（点/线）应返回 None。"""
    points = np.array([[0, 0], [1, 1]], dtype=np.float32)  # 线段
    assert _unclip(points, 1.8) is None


def test_compute_region_score():
    """区域 score 应为 prob_map 在多边形内的平均值。"""
    prob_map = np.zeros((100, 100), dtype=np.float32)
    prob_map[20:80, 20:80] = 0.8  # 中心区域高概率
    polygon = np.array([[20, 20], [80, 20], [80, 80], [20, 80]], dtype=np.float32)
    score = _compute_region_score(prob_map, polygon, 100, 100)
    # fillPoly 边界像素的取舍会导致微小偏差，用宽松容差
    assert score == pytest.approx(0.8, abs=0.05)


def test_compute_region_score_empty_polygon():
    """空多边形应返回 0。"""
    prob_map = np.zeros((100, 100), dtype=np.float32)
    polygon = np.array([[200, 200], [210, 200], [210, 210]], dtype=np.float32)
    score = _compute_region_score(prob_map, polygon, 100, 100)
    assert score == 0.0


# ---------- 构造与懒加载 ----------

def test_init_default_path():
    det = PPOCRv6Det()
    assert str(det._model_path).endswith(
        "detection/PP-OCRv6_medium_det/PP-OCRv6_medium_det.onnx"
    )


def test_init_custom_params(tmp_path: Path):
    det = PPOCRv6Det(
        model_path=tmp_path / "m.onnx",
        device="cpu",
        thresh=0.4,
        unclip_ratio=2.0,
        min_area=20,
    )
    assert det._thresh == 0.4
    assert det._unclip_ratio == 2.0
    assert det._min_area == 20


def test_ensure_loaded_missing_file(tmp_path: Path):
    det = PPOCRv6Det(model_path=tmp_path / "no.onnx")
    with pytest.raises(DetectionError, match="模型文件不存在"):
        det._ensure_loaded()


# ---------- 预处理 ----------

def test_preprocess_shape_aligned_32(tmp_path: Path):
    """预处理输出 H/W 应对齐到 32 倍数。"""
    det = PPOCRv6Det(model_path=tmp_path / "m.onnx")
    img = Image.new("RGB", (800, 600))
    tensor, ratio = det._preprocess(img, 800, 600)
    assert tensor.shape[2] % 32 == 0
    assert tensor.shape[3] % 32 == 0
    assert tensor.dtype == np.float32


def test_preprocess_normalization(tmp_path: Path):
    """预处理应做 mean/std 标准化。"""
    det = PPOCRv6Det(model_path=tmp_path / "m.onnx")
    # 纯灰图 (128,128,128)
    img = Image.new("RGB", (320, 320), (128, 128, 128))
    tensor, _ = det._preprocess(img, 320, 320)
    # 标准化后: (128/255 - mean) / std
    expected = (128.0 / 255 - 0.485) / 0.229
    assert abs(tensor[0, 0, 0, 0] - expected) < 0.01


# ---------- 后处理 ----------

def test_postprocess_empty_prob_map(tmp_path: Path):
    """全低值概率图（sigmoid 后低于阈值）应返回空列表。"""
    det = PPOCRv6Det(model_path=tmp_path / "m.onnx", thresh=0.3)
    # 用 -10.0 确保 sigmoid 后 ≈ 0 < 0.3
    prob_map = np.full((100, 100), -10.0, dtype=np.float32)
    polygons = det._postprocess(prob_map, 100, 100, (0, 0))
    assert polygons == []


def test_postprocess_single_text_region(tmp_path: Path):
    """单个高概率区域应生成一个 TextPolygon。"""
    det = PPOCRv6Det(
        model_path=tmp_path / "m.onnx", thresh=0.3, min_area=10, unclip_ratio=1.5
    )
    prob_map = np.zeros((100, 100), dtype=np.float32)
    prob_map[30:70, 30:70] = 0.9  # 高概率区域
    polygons = det._postprocess(prob_map, 100, 100, (0, 0))
    assert len(polygons) >= 1
    assert all(isinstance(p, TextPolygon) for p in polygons)
    assert all(p.score > 0.5 for p in polygons)


def test_postprocess_offset_applied(tmp_path: Path):
    """offset 应加到多边形坐标上。"""
    det = PPOCRv6Det(model_path=tmp_path / "m.onnx", thresh=0.3)
    prob_map = np.zeros((100, 100), dtype=np.float32)
    prob_map[30:70, 30:70] = 0.9
    polygons_no_offset = det._postprocess(prob_map, 100, 100, (0, 0))
    polygons_offset = det._postprocess(prob_map, 100, 100, (200, 100))
    assert len(polygons_no_offset) == len(polygons_offset)
    # offset 后坐标应偏移
    p1 = polygons_no_offset[0].polygon
    p2 = polygons_offset[0].polygon
    # unclip 扩张会改变多边形顶点数，偏移量 ≈ 200/100
    assert (p2[:, 0] - p1[:, 0]).mean() == pytest.approx(200, abs=5)
    assert (p2[:, 1] - p1[:, 1]).mean() == pytest.approx(100, abs=5)


def test_postprocess_min_area_filter(tmp_path: Path):
    """小于 min_area 的区域应被过滤。"""
    det = PPOCRv6Det(model_path=tmp_path / "m.onnx", thresh=0.3, min_area=1000)
    prob_map = np.full((100, 100), -10.0, dtype=np.float32)
    prob_map[40:60, 40:60] = 0.9  # 小区域（20×20=400 < 1000），但背景为低值
    polygons = det._postprocess(prob_map, 100, 100, (0, 0))
    assert polygons == []


# ---------- detect 集成 ----------

def test_detect_returns_polygons(tmp_path: Path):
    det = PPOCRv6Det(model_path=tmp_path / "m.onnx")
    fake_sess = MagicMock()
    # 构造概率图输出: (1, 1, H, W) 全 -10.0 → sigmoid ≈ 0 → 空结果
    fake_sess.run.return_value = (
        np.full((1, 1, 320, 320), -10.0, dtype=np.float32),
    )
    det._sess = fake_sess
    img = Image.new("RGB", (320, 320))
    polygons = det.detect(img)
    assert polygons == []


def test_detect_inference_error(tmp_path: Path):
    det = PPOCRv6Det(model_path=tmp_path / "m.onnx")
    fake_sess = MagicMock()
    fake_sess.run.side_effect = RuntimeError("fail")
    det._sess = fake_sess
    with pytest.raises(DetectionError, match="PP-OCRv6 Det 推理失败"):
        det.detect(Image.new("RGB", (100, 100)))


def _cuda_available() -> bool:
    """CUDA 是否真正可用（driver/runtime 匹配且 GPU 可初始化）。

    V2.5.0：仅 onnxruntime 编译含 CUDAExecutionProvider 不代表可用，
    driver/runtime 版本不匹配时运行时会回退 CPU（CUDA failure 35）。
    """
    try:
        import torch

        return torch.cuda.is_available()
    except ImportError:
        return False


@pytest.mark.gpu
@pytest.mark.skipif(
    not _cuda_available(),
    reason="CUDA 不可用（driver/runtime 不匹配或未安装 GPU torch）",
)
def test_gpu_inference_real_model():
    """GPU 推理验证。"""
    det = PPOCRv6Det(device="cuda")
    img = Image.new("RGB", (640, 480), (255, 255, 255))
    polygons = det.detect(img)
    assert "CUDAExecutionProvider" in det._sess.get_providers()
