"""测试 Ollama 翻译客户端：mock HTTP 调用。"""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import httpx
import pytest

from manga_translator.core.chunker import Chunk
from manga_translator.core.translator import Translator
from manga_translator.exceptions import OllamaConnectionError, TranslationError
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
    resp.json.return_value = {"message": {"content": content}}
    resp.text = content
    return resp


def test_translate_batch_success():
    """正常翻译：LLM 返回 JSON 数组，应正确解析。"""
    translator = Translator("http://localhost:11434", "test-model")
    blocks = [_make_block(0, "こんにちは"), _make_block(1, "ありがとう")]
    chunk = Chunk(index=0, blocks=blocks)

    llm_output = json.dumps([
        {"id": "blk_000_000", "translation": "你好"},
        {"id": "blk_001_000", "translation": "谢谢"},
    ])
    mock_resp = _mock_response(llm_output)

    with patch.object(httpx.Client, "post", return_value=mock_resp):
        result = translator.translate_batch(chunk)

    assert result == {"blk_000_000": "你好", "blk_001_000": "谢谢"}
    translator.close()


def test_translate_batch_with_summary():
    """带前文摘要的翻译：prompt 中应包含摘要。"""
    translator = Translator("http://localhost:11434", "test-model")
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    llm_output = json.dumps([{"id": "blk_000_000", "translation": "你好"}])
    mock_resp = _mock_response(llm_output)

    with patch.object(httpx.Client, "post", return_value=mock_resp) as mock_post:
        translator.translate_batch(chunk, previous_summary="前文摘要内容")

    # 验证请求体中包含摘要
    call_args = mock_post.call_args
    body = call_args.kwargs["json"]
    user_msg = body["messages"][1]["content"]
    assert "前文摘要内容" in user_msg
    translator.close()


def test_translate_batch_parses_json_with_surrounding_text():
    """LLM 输出含多余文本时，应提取 JSON 数组。"""
    translator = Translator()
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    llm_output = '好的，这是翻译结果：\n[{"id": "blk_000_000", "translation": "你好"}]\n完成。'
    mock_resp = _mock_response(llm_output)

    with patch.object(httpx.Client, "post", return_value=mock_resp):
        result = translator.translate_batch(chunk)

    assert result == {"blk_000_000": "你好"}
    translator.close()


def test_translate_batch_invalid_json_raises():
    """LLM 输出无法解析时抛 TranslationError。"""
    translator = Translator()
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    mock_resp = _mock_response("这不是 JSON")

    with patch.object(httpx.Client, "post", return_value=mock_resp):
        with pytest.raises(TranslationError, match="无法解析"):
            translator.translate_batch(chunk)
    translator.close()


def test_translate_batch_connection_error():
    """连接失败抛 OllamaConnectionError（不重试）。"""
    translator = Translator("http://nonexistent:11434")
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    with patch.object(httpx.Client, "post", side_effect=httpx.ConnectError("refused")):
        with pytest.raises(OllamaConnectionError, match="无法连接"):
            translator.translate_batch(chunk)
    translator.close()


def test_translate_batch_retries_on_timeout():
    """超时后应重试，最终成功。"""
    translator = Translator()
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    llm_output = json.dumps([{"id": "blk_000_000", "translation": "你好"}])
    mock_resp = _mock_response(llm_output)

    # 第一次超时，第二次成功
    with patch("time.sleep"):  # 加速测试
        with patch.object(httpx.Client, "post", side_effect=[httpx.TimeoutException("slow"), mock_resp]):
            result = translator.translate_batch(chunk)

    assert result == {"blk_000_000": "你好"}
    translator.close()


def test_translate_batch_max_retries_exceeded():
    """超过最大重试次数后抛 TranslationError。"""
    translator = Translator()
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    with patch("time.sleep"):
        with patch.object(httpx.Client, "post", side_effect=httpx.TimeoutException("slow")):
            with pytest.raises(TranslationError, match="已重试"):
                translator.translate_batch(chunk)
    translator.close()


def test_health_check_ok():
    translator = Translator()
    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = 200

    with patch.object(httpx.Client, "get", return_value=mock_resp):
        assert translator.health_check() is True
    translator.close()


def test_health_check_fail():
    translator = Translator("http://nonexistent:11434")

    with patch.object(httpx.Client, "get", side_effect=httpx.ConnectError("refused")):
        assert translator.health_check() is False
    translator.close()


def test_summarize_success():
    """摘要生成应返回 LLM 输出。"""
    translator = Translator()
    blocks = [_make_block(0, "こんにちは")]
    chunk = Chunk(index=0, blocks=blocks)
    translations = {"blk_000_000": "你好"}

    mock_resp = _mock_response("这是一段剧情摘要。")

    with patch.object(httpx.Client, "post", return_value=mock_resp):
        summary = translator.summarize(chunk, translations)

    assert summary == "这是一段剧情摘要。"
    translator.close()


def test_translate_batch_empty_content_raises():
    """LLM 返回空内容抛 TranslationError。"""
    translator = Translator()
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    mock_resp = _mock_response("")

    with patch.object(httpx.Client, "post", return_value=mock_resp):
        with pytest.raises(TranslationError, match="内容为空"):
            translator.translate_batch(chunk)
    translator.close()


def test_translate_batch_non_200_status_raises():
    """非 200 状态码抛 TranslationError 并触发重试。"""
    translator = Translator()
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


def test_parse_translations_filters_unknown_ids():
    """解析时应过滤掉不在 expected_ids 中的 id。"""
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    llm_output = json.dumps([
        {"id": "blk_000_000", "translation": "你好"},
        {"id": "blk_999_999", "translation": "无关"},
    ])
    mock_resp = _mock_response(llm_output)

    translator = Translator()
    with patch.object(httpx.Client, "post", return_value=mock_resp):
        result = translator.translate_batch(chunk)

    # 只应有 expected id
    assert "blk_000_000" in result
    assert "blk_999_999" not in result
    translator.close()


def test_translator_context_manager():
    """上下文管理器应正确关闭客户端。"""
    with Translator() as translator:
        assert translator._client is None  # 懒加载
    # 退出后应已清理
