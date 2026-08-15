"""paddleocr 后端端到端集成测试。

mock PaddleOCREngine 避免真实加载模型，验证 extract() 完整流程
正确调用 _extract_image_hybrid 并持久化结果。
"""
import importlib
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

# 通过 importlib 获取 extract 模块对象，避免 pipeline/__init__.py 的
# `from .extract import extract` 导致 patch 字符串解析拿到函数而非模块。
_extract_module = importlib.import_module("manga_translator.pipeline.extract")


@pytest.fixture
def leaf_folder(tmp_path):
    """创建含两张图片的叶子文件夹。"""
    for i in range(2):
        img = Image.new("RGB", (200, 200), color="white")
        img.save(tmp_path / f"page_{i:03d}.jpg")
    return tmp_path


def test_extract_paddleocr_backend_full_flow(leaf_folder):
    """paddleocr 后端完整流程：CT 检测 + PaddleOCR 识别 + 空回退。"""
    fake_detector = MagicMock()
    # 模拟每张图检测到 1 个区域
    from manga_translator.core.detector import TextRegion
    import numpy as np
    fake_detector.detect.return_value = [
        TextRegion(bbox=(10, 10, 110, 60), mask=np.zeros((50, 100), dtype=np.uint8), orientation="vertical"),
    ]

    fake_paddle_engine = MagicMock()
    # 第一张图识别成功，第二张图识别为空触发回退
    fake_paddle_engine.recognize.side_effect = ["PaddleOCR结果", ""]
    fake_manga_ocr = MagicMock()
    fake_manga_ocr.recognize.return_value = "回退结果"

    with patch.object(_extract_module, "Detector", return_value=fake_detector), \
         patch.object(_extract_module, "OCR", return_value=fake_manga_ocr):
        proj = _extract_module.extract(
            leaf_folder,
            ocr_backend="paddleocr",
            paddle_engine=fake_paddle_engine,
            vl_expand_ratio=0.1,
        )

    assert proj.stage == "extracted"
    assert len(proj.images) == 2

    # 第一张图：PaddleOCR 成功
    block1 = proj.images[0].blocks[0]
    assert block1.text == "PaddleOCR结果"
    assert block1.ocr_fallback is False
    assert block1.status == "extracted"

    # 第二张图：PaddleOCR 空 -> 回退 manga-ocr
    block2 = proj.images[1].blocks[0]
    assert block2.text == "回退结果"
    assert block2.ocr_fallback is True
    assert block2.status == "extracted"

    # 验证 mask 持久化（两个块都有 mask_path）
    assert block1.mask_path is not None
    assert block2.mask_path is not None


def test_extract_paddleocr_vl_manga_backend_uses_manga_variant(leaf_folder):
    """paddleocr_vl_manga 后端使用 manga variant 的引擎。"""
    fake_detector = MagicMock()
    from manga_translator.core.detector import TextRegion
    import numpy as np
    fake_detector.detect.return_value = [
        TextRegion(bbox=(10, 10, 110, 60), mask=None, orientation="vertical"),
    ]

    fake_vl_engine = MagicMock()
    fake_vl_engine.recognize.return_value = "Manga VL结果"
    fake_manga_ocr = MagicMock()

    with patch.object(_extract_module, "Detector", return_value=fake_detector), \
         patch.object(_extract_module, "OCR", return_value=fake_manga_ocr), \
         patch.object(_extract_module, "PaddleOCRVLEngine", return_value=fake_vl_engine) as mock_vl_cls:
        proj = _extract_module.extract(
            leaf_folder,
            ocr_backend="paddleocr_vl_manga",
            vl_expand_ratio=0.1,
        )

    # 验证内部新建 PaddleOCRVLEngine(variant="manga")
    mock_vl_cls.assert_called_once_with(variant="manga")
    assert proj.images[0].blocks[0].text == "Manga VL结果"
    assert proj.images[0].blocks[0].ocr_fallback is False