"""PaddleOCREngine 单元测试（仅识别，不检测）。

mock paddleocr.PaddleOCR 避免真实加载 ~50MB 模型。
验证 recognize 方法对 PaddleOCR 3.x API 的正确适配。
"""
from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image

from manga_translator.core.paddle_ocr_v4 import PaddleOCREngine
from manga_translator.exceptions import OCRError


def _make_paddleocr_result_mock(texts: list[str]) -> MagicMock:
    """构造 PaddleOCR 3.x predict() 返回值的 mock。

    3.x API: result[0].json = {'res': {'rec_texts': [...], 'rec_polys': [...], 'rec_scores': [...]}}
    """
    result = MagicMock()
    res_dict = {
        "res": {
            "rec_texts": texts,
            "rec_polys": [[0, 0, 10, 0, 10, 10, 0, 10]] * len(texts),
            "rec_scores": [0.9] * len(texts),
        }
    }
    result.json = res_dict
    return result


def test_paddle_ocr_engine_recognize_returns_text():
    """recognize 对裁剪图返回识别文本（3.x API 解析正确）。"""
    engine = PaddleOCREngine()
    fake_paddle = MagicMock()
    fake_paddle.predict.return_value = iter([_make_paddleocr_result_mock(["こんにちは"])])
    engine._paddle = fake_paddle  # 绕过懒加载

    img = Image.new("RGB", (50, 30), color="white")
    text = engine.recognize(img)
    assert text == "こんにちは"


def test_paddle_ocr_engine_recognize_multi_text_joined_by_newline():
    """多个识别结果用换行拼接（与 VL engine 行为一致）。"""
    engine = PaddleOCREngine()
    fake_paddle = MagicMock()
    fake_paddle.predict.return_value = iter([_make_paddleocr_result_mock(["hello", "world"])])
    engine._paddle = fake_paddle

    img = Image.new("RGB", (50, 30), color="white")
    text = engine.recognize(img)
    assert text == "hello\nworld"


def test_paddle_ocr_engine_recognize_empty_returns_empty_string():
    """无识别结果返回空字符串（不抛异常，由上层决定回退）。"""
    engine = PaddleOCREngine()
    fake_paddle = MagicMock()
    fake_paddle.predict.return_value = iter([_make_paddleocr_result_mock([])])
    engine._paddle = fake_paddle

    img = Image.new("RGB", (50, 30), color="white")
    text = engine.recognize(img)
    assert text == ""


def test_paddle_ocr_engine_recognize_empty_result_list_returns_empty():
    """predict 返回空列表时返回空字符串。"""
    engine = PaddleOCREngine()
    fake_paddle = MagicMock()
    fake_paddle.predict.return_value = iter([])
    engine._paddle = fake_paddle

    img = Image.new("RGB", (50, 30), color="white")
    text = engine.recognize(img)
    assert text == ""


def test_paddle_ocr_engine_recognize_inference_failure_raises_ocr_error():
    """推理抛异常时转为 OCRError。"""
    engine = PaddleOCREngine()
    fake_paddle = MagicMock()
    fake_paddle.predict.side_effect = RuntimeError("CUDA error")
    engine._paddle = fake_paddle

    img = Image.new("RGB", (50, 30), color="white")
    try:
        engine.recognize(img)
        assert False, "应抛 OCRError"
    except OCRError as e:
        assert "PaddleOCR" in str(e)


def test_paddle_ocr_engine_ensure_loaded_uses_device_not_use_gpu():
    """3.x API：构造 PaddleOCR 时使用 device 参数，不传 use_gpu。"""
    engine = PaddleOCREngine(device="cpu")
    # PaddleOCR 在 _ensure_loaded 内部 from paddleocr import PaddleOCR 导入，
    # 需 patch 源头模块属性而非 manga_translator.core.paddle_ocr_v4.PaddleOCR（顶层无此属性）
    with patch("paddleocr.PaddleOCR") as mock_paddle_cls:
        mock_paddle_cls.return_value = MagicMock()
        engine._ensure_loaded()
        # 验证构造参数：device 存在，use_gpu 不存在
        _, kwargs = mock_paddle_cls.call_args
        assert "device" in kwargs
        assert "use_gpu" not in kwargs
        assert kwargs["device"] == "cpu"


def test_paddle_ocr_engine_ensure_loaded_uses_use_textline_orientation():
    """3.x API：use_angle_cls 改名为 use_textline_orientation。"""
    engine = PaddleOCREngine()
    with patch("paddleocr.PaddleOCR") as mock_paddle_cls:
        mock_paddle_cls.return_value = MagicMock()
        engine._ensure_loaded()
        _, kwargs = mock_paddle_cls.call_args
        assert "use_textline_orientation" in kwargs
        assert "use_angle_cls" not in kwargs