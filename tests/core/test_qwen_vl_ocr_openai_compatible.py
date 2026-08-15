"""OpenAICompatibleVLOCR 单元测试（V2.3.0）。"""
from __future__ import annotations

import base64
import io
from unittest.mock import patch, MagicMock

import httpx
import pytest
from PIL import Image

from manga_translator.core.qwen_vl_ocr import OpenAICompatibleVLOCR, VLOCREngine
from manga_translator.exceptions import OCRError


@pytest.fixture
def sample_crop() -> Image.Image:
    """1x1 测试图片。"""
    return Image.new("RGB", (10, 10), color="white")


@pytest.fixture
def vl_ocr() -> OpenAICompatibleVLOCR:
    return OpenAICompatibleVLOCR(
        api_key="sk-test-key",
        api_base_url="https://api.example.com/v1",
        api_model="test-vl-model",
        vl_recognize_prompt="识别文字",
        vl_temperature=0.0,
        vl_num_predict=256,
        vl_repeat_penalty=1.3,
    )


class TestOpenAICompatibleVLOCRInit:
    def test_init_normal(self):
        ocr = OpenAICompatibleVLOCR(
            api_key="sk-test",
            api_base_url="https://api.example.com/v1",
            api_model="model",
        )
        assert ocr._api_key == "sk-test"
        assert ocr._base_url == "https://api.example.com/v1"
        assert ocr._model == "model"

    def test_init_strips_trailing_slash(self):
        ocr = OpenAICompatibleVLOCR(
            api_key="sk-test",
            api_base_url="https://api.example.com/v1/",
            api_model="model",
        )
        assert ocr._base_url == "https://api.example.com/v1"

    def test_init_empty_base_url_raises(self):
        with pytest.raises(OCRError, match="必须配置 api_base_url"):
            OpenAICompatibleVLOCR(
                api_key="sk-test",
                api_base_url="",
                api_model="model",
            )

    def test_init_default_prompt(self):
        ocr = OpenAICompatibleVLOCR(
            api_key="sk-test",
            api_base_url="https://api.example.com/v1",
            api_model="model",
            vl_recognize_prompt="",
        )
        # 空提示词用内置默认
        assert ocr._vl_recognize_prompt == OpenAICompatibleVLOCR._DEFAULT_RECOGNIZE_PROMPT


class TestOpenAICompatibleVLOCRRecognize:
    def test_recognize_success(self, vl_ocr, sample_crop):
        """正常识别返回文字。"""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "choices": [{"message": {"content": "テスト文字"}}]
        }
        with patch.object(vl_ocr, "_ensure_client") as mock_client:
            mock_client.return_value.post.return_value = mock_resp
            result = vl_ocr.recognize(sample_crop)
        assert result == "テスト文字"

    def test_recognize_cleans_code_block(self, vl_ocr, sample_crop):
        """响应含代码块时清理。"""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "choices": [{"message": {"content": "```json\n\"文字\"\n```"}}]
        }
        with patch.object(vl_ocr, "_ensure_client") as mock_client:
            mock_client.return_value.post.return_value = mock_resp
            result = vl_ocr.recognize(sample_crop)
        assert result == "文字"

    def test_recognize_empty_content(self, vl_ocr, sample_crop):
        """空 content 返回空字符串。"""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "choices": [{"message": {"content": ""}}]
        }
        with patch.object(vl_ocr, "_ensure_client") as mock_client:
            mock_client.return_value.post.return_value = mock_resp
            result = vl_ocr.recognize(sample_crop)
        assert result == ""

    def test_recognize_empty_choices(self, vl_ocr, sample_crop):
        """空 choices 返回空字符串。"""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"choices": []}
        with patch.object(vl_ocr, "_ensure_client") as mock_client:
            mock_client.return_value.post.return_value = mock_resp
            result = vl_ocr.recognize(sample_crop)
        assert result == ""

    def test_recognize_no_api_key_raises(self, sample_crop):
        """未配置 API Key 抛 OCRError。"""
        ocr = OpenAICompatibleVLOCR(
            api_key="",
            api_base_url="https://api.example.com/v1",
            api_model="model",
        )
        with pytest.raises(OCRError, match="API Key 未配置"):
            ocr.recognize(sample_crop)

    def test_recognize_no_model_raises(self, vl_ocr, sample_crop):
        """未配置模型名抛 OCRError。"""
        vl_ocr._model = ""
        with pytest.raises(OCRError, match="模型名未配置"):
            vl_ocr.recognize(sample_crop)

    def test_recognize_non_200_raises(self, vl_ocr, sample_crop):
        """非 200 状态抛 OCRError。"""
        mock_resp = MagicMock()
        mock_resp.status_code = 401
        mock_resp.text = "Unauthorized"
        with patch.object(vl_ocr, "_ensure_client") as mock_client:
            mock_client.return_value.post.return_value = mock_resp
            with pytest.raises(OCRError, match="非 200"):
                vl_ocr.recognize(sample_crop)

    def test_recognize_connect_error_raises(self, vl_ocr, sample_crop):
        """连接错误抛 OCRError。"""
        with patch.object(vl_ocr, "_ensure_client") as mock_client:
            mock_client.return_value.post.side_effect = httpx.ConnectError("conn refused")
            with pytest.raises(OCRError, match="无法连接"):
                vl_ocr.recognize(sample_crop)

    def test_recognize_timeout_raises(self, vl_ocr, sample_crop):
        """超时抛 OCRError。"""
        with patch.object(vl_ocr, "_ensure_client") as mock_client:
            mock_client.return_value.post.side_effect = httpx.TimeoutException("timeout")
            with pytest.raises(OCRError, match="超时"):
                vl_ocr.recognize(sample_crop)

    def test_recognize_sends_vision_message_format(self, vl_ocr, sample_crop):
        """验证请求体为 OpenAI Vision 消息格式（content 数组 + image_url data URL）。"""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "choices": [{"message": {"content": "文字"}}]
        }
        with patch.object(vl_ocr, "_ensure_client") as mock_client:
            mock_client.return_value.post.return_value = mock_resp
            vl_ocr.recognize(sample_crop)
            call_args = mock_client.return_value.post.call_args
            body = call_args.kwargs["json"]
            assert body["model"] == "test-vl-model"
            assert body["temperature"] == 0.0
            assert body["max_tokens"] == 256
            msg = body["messages"][0]
            assert msg["role"] == "user"
            assert isinstance(msg["content"], list)
            assert msg["content"][0]["type"] == "text"
            assert msg["content"][1]["type"] == "image_url"
            assert msg["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
            # repeat_penalty 不应出现在 body 中
            assert "repeat_penalty" not in body


class TestOpenAICompatibleVLOCRHealthCheck:
    def test_health_check_success(self, vl_ocr):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        with patch.object(vl_ocr, "_ensure_client") as mock_client:
            mock_client.return_value.get.return_value = mock_resp
            assert vl_ocr.health_check() is True

    def test_health_check_no_api_key(self):
        ocr = OpenAICompatibleVLOCR(
            api_key="",
            api_base_url="https://api.example.com/v1",
            api_model="model",
        )
        assert ocr.health_check() is False

    def test_health_check_non_200(self, vl_ocr):
        mock_resp = MagicMock()
        mock_resp.status_code = 401
        with patch.object(vl_ocr, "_ensure_client") as mock_client:
            mock_client.return_value.get.return_value = mock_resp
            assert vl_ocr.health_check() is False

    def test_health_check_connect_error(self, vl_ocr):
        with patch.object(vl_ocr, "_ensure_client") as mock_client:
            mock_client.return_value.get.side_effect = httpx.ConnectError("refused")
            assert vl_ocr.health_check() is False


class TestVLOCREngineProtocol:
    def test_qwen_vl_ocr_implements_protocol(self):
        """QwenVLOCR 实现 VLOCREngine 协议（有 recognize 方法）。"""
        from manga_translator.core.qwen_vl_ocr import QwenVLOCR
        ocr = QwenVLOCR(ollama_url="http://localhost:11434", model="test")
        assert hasattr(ocr, "recognize")
        assert callable(ocr.recognize)

    def test_openai_compatible_vl_ocr_implements_protocol(self, vl_ocr):
        """OpenAICompatibleVLOCR 实现 VLOCREngine 协议。"""
        assert hasattr(vl_ocr, "recognize")
        assert callable(vl_ocr.recognize)