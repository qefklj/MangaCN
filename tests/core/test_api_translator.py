"""测试 OpenAI 兼容 API 翻译后端：mock HTTP 调用。"""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import httpx
import pytest

from manga_translator.core.api_translator import OpenAICompatibleTranslator
from manga_translator.core.budget import RoughEstimateCounter, TokenCounterProtocol
from manga_translator.core.chunker import Chunk
from manga_translator.exceptions import TranslationError
from manga_translator.models.text_block import TextBlock


def _make_block(idx: int, text: str = "こんにちは") -> TextBlock:
    return TextBlock(
        id=f"blk_{idx:03d}_000",
        image_path=f"p{idx:03d}.jpg",
        bbox=(0, 0, 100, 50),
        text=text,
    )


def _mock_response(content: str, status: int = 200) -> MagicMock:
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = status
    resp.json.return_value = {
        "choices": [{"message": {"content": content}}]
    }
    resp.text = content
    return resp


def test_translate_batch_success():
    """正常翻译：LLM 返回 JSON 数组，应正确解析。"""
    translator = OpenAICompatibleTranslator(
        backend="deepseek",
        api_key="sk-test",
        api_base_url="https://api.deepseek.com/v1",
        api_model="deepseek-chat",
    )
    blocks = [_make_block(0, "こんにちは"), _make_block(1, "ありがとう")]
    chunk = Chunk(index=0, blocks=blocks)

    llm_output = json.dumps([
        {"id": "blk_000_000", "translation": "你好"},
        {"id": "blk_001_000", "translation": "谢谢"},
    ])

    with patch.object(httpx.Client, "post", return_value=_mock_response(llm_output)) as mock_post:
        result = translator.translate_batch(chunk)

    assert result == {"blk_000_000": "你好", "blk_001_000": "谢谢"}
    body = mock_post.call_args.kwargs["json"]
    assert body["model"] == "deepseek-chat"
    assert body["messages"][0]["role"] == "system"
    assert body["messages"][1]["role"] == "user"
    assert body["max_tokens"] == translator._num_predict
    translator.close()


def test_translate_batch_with_summary():
    """带前文摘要的翻译：prompt 中应包含摘要。"""
    translator = OpenAICompatibleTranslator(
        backend="qwen",
        api_key="sk-test",
        api_base_url="",
        api_model="qwen-max",
    )
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    llm_output = json.dumps([{"id": "blk_000_000", "translation": "你好"}])

    with patch.object(httpx.Client, "post", return_value=_mock_response(llm_output)) as mock_post:
        translator.translate_batch(chunk, previous_summary="前文摘要内容")

    body = mock_post.call_args.kwargs["json"]
    user_msg = body["messages"][1]["content"]
    assert "前文摘要内容" in user_msg
    translator.close()


def test_translate_batch_parses_json_with_surrounding_text():
    """LLM 输出含多余文本时，应提取 JSON 数组。"""
    translator = OpenAICompatibleTranslator(
        backend="gpt",
        api_key="sk-test",
        api_base_url="",
        api_model="gpt-4o",
    )
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    llm_output = '好的，这是翻译结果：\n[{"id": "blk_000_000", "translation": "你好"}]\n完成。'

    with patch.object(httpx.Client, "post", return_value=_mock_response(llm_output)):
        result = translator.translate_batch(chunk)

    assert result == {"blk_000_000": "你好"}
    translator.close()


def test_translate_batch_invalid_json_raises():
    """LLM 输出无法解析且多块场景抛 TranslationError。

    V1.16.6：单块场景已有容错（直接当译文用），此处用多块场景验证抛错路径。
    """
    translator = OpenAICompatibleTranslator(
        backend="kimi",
        api_key="sk-test",
        api_base_url="",
        api_model="kimi-latest",
    )
    blocks = [_make_block(0), _make_block(1)]
    chunk = Chunk(index=0, blocks=blocks)

    with patch.object(httpx.Client, "post", return_value=_mock_response("这不是 JSON")):
        with pytest.raises(TranslationError, match="无法解析"):
            translator.translate_batch(chunk)
    translator.close()


def test_translate_batch_connection_error():
    """连接失败抛 TranslationError（不重试）。"""
    translator = OpenAICompatibleTranslator(
        backend="deepseek",
        api_key="sk-test",
        api_base_url="https://nonexistent.example.com/v1",
        api_model="deepseek-chat",
    )
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    with patch.object(httpx.Client, "post", side_effect=httpx.ConnectError("refused")):
        with pytest.raises(TranslationError, match="无法连接"):
            translator.translate_batch(chunk)
    translator.close()


def test_translate_batch_retries_on_timeout():
    """超时后应重试，最终成功。"""
    translator = OpenAICompatibleTranslator(
        backend="deepseek",
        api_key="sk-test",
        api_base_url="",
        api_model="deepseek-chat",
    )
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    llm_output = json.dumps([{"id": "blk_000_000", "translation": "你好"}])
    mock_resp = _mock_response(llm_output)

    with patch("time.sleep"):
        with patch.object(httpx.Client, "post", side_effect=[httpx.TimeoutException("slow"), mock_resp]):
            result = translator.translate_batch(chunk)

    assert result == {"blk_000_000": "你好"}
    translator.close()


def test_translate_batch_max_retries_exceeded():
    """超过最大重试次数后抛 TranslationError。"""
    translator = OpenAICompatibleTranslator(
        backend="deepseek",
        api_key="sk-test",
        api_base_url="",
        api_model="deepseek-chat",
    )
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    with patch("time.sleep"):
        with patch.object(httpx.Client, "post", side_effect=httpx.TimeoutException("slow")):
            with pytest.raises(TranslationError, match="已重试"):
                translator.translate_batch(chunk)
    translator.close()


def test_translate_batch_missing_api_key_raises():
    """未配置 API Key 时应抛 TranslationError。"""
    translator = OpenAICompatibleTranslator(
        backend="deepseek",
        api_key="",
        api_base_url="",
        api_model="deepseek-chat",
    )
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    with pytest.raises(TranslationError, match="API Key 未配置"):
        translator.translate_batch(chunk)
    translator.close()


def test_health_check_ok():
    """health_check 对 /v1/models 返回 200 时认为连通。"""
    translator = OpenAICompatibleTranslator(
        backend="deepseek",
        api_key="sk-test",
        api_base_url="",
        api_model="deepseek-chat",
    )
    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = 200

    with patch.object(httpx.Client, "get", return_value=mock_resp):
        assert translator.health_check() is True
    translator.close()


def test_health_check_fail():
    """health_check 连接失败时返回 False。"""
    translator = OpenAICompatibleTranslator(
        backend="deepseek",
        api_key="sk-test",
        api_base_url="https://nonexistent.example.com/v1",
        api_model="deepseek-chat",
    )

    with patch.object(httpx.Client, "get", side_effect=httpx.ConnectError("refused")):
        assert translator.health_check() is False
    translator.close()


def test_default_base_url():
    """未传 api_base_url 时应使用服务商默认地址。"""
    translator = OpenAICompatibleTranslator(
        backend="qwen",
        api_key="sk-test",
        api_base_url="",
        api_model="qwen-max",
    )
    assert translator._base_url == "https://dashscope.aliyuncs.com/compatible-mode/v1"
    translator.close()


def test_custom_base_url():
    """传入 api_base_url 时应采用自定义地址。"""
    translator = OpenAICompatibleTranslator(
        backend="deepseek",
        api_key="sk-test",
        api_base_url="https://custom.example.com/v1/",
        api_model="deepseek-chat",
    )
    assert translator._base_url == "https://custom.example.com/v1"
    translator.close()


def test_api_key_header_set():
    """_ensure_client 应在 Authorization 头中携带 Bearer token。"""
    translator = OpenAICompatibleTranslator(
        backend="deepseek",
        api_key="sk-secret",
        api_base_url="https://api.deepseek.com/v1",
        api_model="deepseek-chat",
    )
    client = translator._ensure_client()
    assert client.headers["Authorization"] == "Bearer sk-secret"
    translator.close()


def test_summarize_success():
    """摘要生成应返回 LLM 输出。"""
    translator = OpenAICompatibleTranslator(
        backend="deepseek",
        api_key="sk-test",
        api_base_url="",
        api_model="deepseek-chat",
    )
    blocks = [_make_block(0, "こんにちは")]
    chunk = Chunk(index=0, blocks=blocks)
    translations = {"blk_000_000": "你好"}

    with patch.object(httpx.Client, "post", return_value=_mock_response("这是一段剧情摘要。")):
        summary = translator.summarize(chunk, translations)

    assert summary == "这是一段剧情摘要。"
    translator.close()


def test_translate_batch_non_200_status_raises():
    """非 200 状态码抛 TranslationError 并触发重试。"""
    translator = OpenAICompatibleTranslator(
        backend="deepseek",
        api_key="sk-test",
        api_base_url="",
        api_model="deepseek-chat",
    )
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = 500
    mock_resp.text = "Internal Server Error"

    with patch("time.sleep"):
        with patch.object(httpx.Client, "post", return_value=mock_resp):
            with pytest.raises(TranslationError):
                translator.translate_batch(chunk)
    translator.close()


def test_translate_batch_empty_choices_raises():
    """choices 为空时抛 TranslationError。"""
    translator = OpenAICompatibleTranslator(
        backend="deepseek",
        api_key="sk-test",
        api_base_url="",
        api_model="deepseek-chat",
    )
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"choices": []}

    with patch.object(httpx.Client, "post", return_value=mock_resp):
        with pytest.raises(TranslationError, match="choices 为空"):
            translator.translate_batch(chunk)
    translator.close()


def test_default_token_counter():
    """不传 token_counter 时应默认使用 RoughEstimateCounter。"""
    translator = OpenAICompatibleTranslator(
        backend="deepseek",
        api_key="sk-test",
        api_base_url="",
        api_model="deepseek-chat",
    )
    assert isinstance(translator._token_counter, RoughEstimateCounter)
    translator.close()


def test_custom_token_counter():
    """传入自定义 token_counter 时应被采用。"""
    mock_counter = MagicMock(spec=TokenCounterProtocol)
    translator = OpenAICompatibleTranslator(
        backend="deepseek",
        api_key="sk-test",
        api_base_url="",
        api_model="deepseek-chat",
        token_counter=mock_counter,
    )
    assert translator._token_counter is mock_counter
    translator.close()
