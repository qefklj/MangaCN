"""PaddleOCRV6Engine 单元测试（仅识别，不检测）。

mock paddleocr.PaddleOCR 避免真实加载模型。
验证 ocr_version="PP-OCRv6" 参数和 recognize 方法。
"""
from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image

from manga_translator.core.paddle_ocr_v6 import PaddleOCRV6Engine
from manga_translator.exceptions import OCRError


def _make_paddleocr_result_mock(texts: list[str]) -> MagicMock:
    """构造 PaddleOCR 3.x predict() 返回值的 mock。"""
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


# ---------- recognize 方法测试 ----------

def test_ppocrv6_recognize_returns_text():
    """recognize 对裁剪图返回识别文本。"""
    engine = PaddleOCRV6Engine()
    fake_paddle = MagicMock()
    fake_paddle.predict.return_value = iter([_make_paddleocr_result_mock(["こんにちは"])])
    engine._paddle = fake_paddle

    img = Image.new("RGB", (50, 30), color="white")
    text = engine.recognize(img)
    assert text == "こんにちは"


def test_ppocrv6_recognize_multi_text_joined_by_newline():
    """多个识别结果用换行拼接。"""
    engine = PaddleOCRV6Engine()
    fake_paddle = MagicMock()
    fake_paddle.predict.return_value = iter([_make_paddleocr_result_mock(["hello", "world"])])
    engine._paddle = fake_paddle

    img = Image.new("RGB", (50, 30), color="white")
    text = engine.recognize(img)
    assert text == "hello\nworld"


def test_ppocrv6_recognize_empty_returns_empty_string():
    """无识别结果返回空字符串。"""
    engine = PaddleOCRV6Engine()
    fake_paddle = MagicMock()
    fake_paddle.predict.return_value = iter([_make_paddleocr_result_mock([])])
    engine._paddle = fake_paddle

    img = Image.new("RGB", (50, 30), color="white")
    text = engine.recognize(img)
    assert text == ""


def test_ppocrv6_recognize_empty_result_list_returns_empty():
    """predict 返回空列表时返回空字符串。"""
    engine = PaddleOCRV6Engine()
    fake_paddle = MagicMock()
    fake_paddle.predict.return_value = iter([])
    engine._paddle = fake_paddle

    img = Image.new("RGB", (50, 30), color="white")
    text = engine.recognize(img)
    assert text == ""


def test_ppocrv6_recognize_inference_failure_raises_ocr_error():
    """推理抛异常时转为 OCRError。"""
    engine = PaddleOCRV6Engine()
    fake_paddle = MagicMock()
    fake_paddle.predict.side_effect = RuntimeError("CUDA error")
    engine._paddle = fake_paddle

    img = Image.new("RGB", (50, 30), color="white")
    try:
        engine.recognize(img)
        assert False, "应抛 OCRError"
    except OCRError as e:
        assert "PP-OCRv6" in str(e)


# ---------- _ensure_loaded 参数测试 ----------

def test_ppocrv6_ensure_loaded_passes_ocr_version_ppocrv6():
    """构造 PaddleOCR 时必须传入 ocr_version='PP-OCRv6'。"""
    engine = PaddleOCRV6Engine(device="cpu")
    with patch("paddleocr.PaddleOCR") as mock_paddle_cls:
        mock_paddle_cls.return_value = MagicMock()
        engine._ensure_loaded()
        _, kwargs = mock_paddle_cls.call_args
        assert kwargs.get("ocr_version") == "PP-OCRv6"


def test_ppocrv6_ensure_loaded_uses_device_not_use_gpu():
    """3.x API：构造时使用 device 参数，不传 use_gpu。"""
    engine = PaddleOCRV6Engine(device="cpu")
    with patch("paddleocr.PaddleOCR") as mock_paddle_cls:
        mock_paddle_cls.return_value = MagicMock()
        engine._ensure_loaded()
        _, kwargs = mock_paddle_cls.call_args
        assert "device" in kwargs
        assert "use_gpu" not in kwargs
        assert kwargs["device"] == "cpu"


def test_ppocrv6_ensure_loaded_uses_use_textline_orientation():
    """3.x API：使用 use_textline_orientation。"""
    engine = PaddleOCRV6Engine()
    with patch("paddleocr.PaddleOCR") as mock_paddle_cls:
        mock_paddle_cls.return_value = MagicMock()
        engine._ensure_loaded()
        _, kwargs = mock_paddle_cls.call_args
        assert "use_textline_orientation" in kwargs
        assert "use_angle_cls" not in kwargs


def test_ppocrv6_ensure_loaded_load_failure_raises_ocr_error():
    """PaddleOCR 加载失败时抛 OCRError。"""
    engine = PaddleOCRV6Engine()
    with patch("paddleocr.PaddleOCR", side_effect=RuntimeError("model not found")):
        try:
            engine._ensure_loaded()
            assert False, "应抛 OCRError"
        except OCRError as e:
            assert "PP-OCRv6" in str(e)