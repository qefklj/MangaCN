"""测试 Ollama 翻译客户端：mock HTTP 调用。"""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import httpx
import pytest

from manga_translator.core.budget import RoughEstimateCounter, TokenCounterProtocol
from manga_translator.core.chunker import Chunk
from manga_translator.core.translation_base import (
    _clean_translation_value,
    _extract_items_by_regex,
    _parse_translation_json,
    _strip_paired_quotes,
)
from manga_translator.core.translator import (
    OllamaTranslator,
    create_translator,
)
from manga_translator.exceptions import ConfigError, OllamaConnectionError, TranslationError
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
    translator = OllamaTranslator("http://localhost:11434", "test-model")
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
    translator = OllamaTranslator("http://localhost:11434", "test-model")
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
    translator = OllamaTranslator()
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    llm_output = '好的，这是翻译结果：\n[{"id": "blk_000_000", "translation": "你好"}]\n完成。'
    mock_resp = _mock_response(llm_output)

    with patch.object(httpx.Client, "post", return_value=mock_resp):
        result = translator.translate_batch(chunk)

    assert result == {"blk_000_000": "你好"}
    translator.close()


def test_translate_batch_invalid_json_raises():
    """LLM 输出无法解析且多块场景抛 TranslationError。

    V1.16.6：单块场景已有容错（直接当译文用），此处用多块场景验证抛错路径。
    """
    translator = OllamaTranslator()
    blocks = [_make_block(0), _make_block(1)]
    chunk = Chunk(index=0, blocks=blocks)

    mock_resp = _mock_response("这不是 JSON")

    with patch.object(httpx.Client, "post", return_value=mock_resp):
        with pytest.raises(TranslationError, match="无法解析"):
            translator.translate_batch(chunk)
    translator.close()


def test_translate_batch_connection_error():
    """连接失败抛 OllamaConnectionError（不重试）。"""
    translator = OllamaTranslator("http://nonexistent:11434")
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    with patch.object(httpx.Client, "post", side_effect=httpx.ConnectError("refused")):
        with pytest.raises(OllamaConnectionError, match="无法连接"):
            translator.translate_batch(chunk)
    translator.close()


def test_translate_batch_retries_on_timeout():
    """超时后应重试，最终成功。"""
    translator = OllamaTranslator()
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
    translator = OllamaTranslator()
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    with patch("time.sleep"):
        with patch.object(httpx.Client, "post", side_effect=httpx.TimeoutException("slow")):
            with pytest.raises(TranslationError, match="已重试"):
                translator.translate_batch(chunk)
    translator.close()


def test_health_check_ok():
    translator = OllamaTranslator()
    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = 200

    with patch.object(httpx.Client, "get", return_value=mock_resp):
        assert translator.health_check() is True
    translator.close()


def test_health_check_fail():
    translator = OllamaTranslator("http://nonexistent:11434")

    with patch.object(httpx.Client, "get", side_effect=httpx.ConnectError("refused")):
        assert translator.health_check() is False
    translator.close()


def test_summarize_success():
    """摘要生成应返回 LLM 输出。"""
    translator = OllamaTranslator()
    blocks = [_make_block(0, "こんにちは")]
    chunk = Chunk(index=0, blocks=blocks)
    translations = {"blk_000_000": "你好"}

    mock_resp = _mock_response("这是一段剧情摘要。")

    with patch.object(httpx.Client, "post", return_value=mock_resp):
        summary = translator.summarize(chunk, translations)

    assert summary == "这是一段剧情摘要。"
    translator.close()


def test_translate_batch_empty_content_raises():
    """LLM 返回空内容抛 TranslationError，错误信息含 done_reason/eval_count 便于诊断。"""
    translator = OllamaTranslator("http://localhost:11434", "test-model")
    blocks = [_make_block(0)]
    chunk = Chunk(index=0, blocks=blocks)

    # 构造带 done_reason / eval_count 的空 content 响应（模拟 Ollama 真实返回）
    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "message": {"content": ""},
        "done_reason": "stop",
        "eval_count": 0,
        "prompt_eval_count": 50,
        "total_duration": 2000000000,
    }
    mock_resp.text = ""

    with patch.object(httpx.Client, "post", return_value=mock_resp):
        with pytest.raises(TranslationError, match="done_reason=stop") as exc_info:
            translator.translate_batch(chunk)
    # 错误信息包含诊断字段与模型名，便于用户排查
    msg = str(exc_info.value)
    assert "eval_count=0" in msg
    assert "test-model" in msg
    translator.close()


def test_translate_batch_non_200_status_raises():
    """非 200 状态码抛 TranslationError 并触发重试。"""
    translator = OllamaTranslator()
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

    translator = OllamaTranslator()
    with patch.object(httpx.Client, "post", return_value=mock_resp):
        result = translator.translate_batch(chunk)

    # 只应有 expected id
    assert "blk_000_000" in result
    assert "blk_999_999" not in result
    translator.close()


def test_translator_context_manager():
    """上下文管理器应正确关闭客户端。"""
    with OllamaTranslator() as translator:
        assert translator._client is None  # 懒加载
    # 退出后应已清理


# ---- V1.2 一次性预算计算测试 ----


def test_translator_num_predict_calculated_from_context_size():
    """num_predict 应在构造时按 floor(context_size * 0.6) 一次性计算。

    V2.4.4：NUM_PREDICT_RATIO 从 0.5 提到 0.6。
    """
    translator = OllamaTranslator(context_size=8192)
    # floor(8192 * 0.6) = 4915
    assert translator._num_predict == 4915
    translator.close()


def test_translator_chunk_input_budget_calculated_from_context_size():
    """chunk_input_budget 应在构造时按 floor(context_size * 0.3) 一次性计算。"""
    translator = OllamaTranslator(context_size=8192)
    # floor(8192 * 0.3) = floor(2457.6) = 2457
    assert translator._chunk_input_budget == 2457
    translator.close()


def test_translator_default_token_counter():
    """不传 token_counter 时应默认使用 RoughEstimateCounter。"""
    translator = OllamaTranslator()
    assert isinstance(translator._token_counter, RoughEstimateCounter)
    translator.close()


def test_translator_custom_token_counter():
    """传入自定义 token_counter 时应被采用。"""
    mock_counter = MagicMock(spec=TokenCounterProtocol)
    translator = OllamaTranslator(token_counter=mock_counter)
    assert translator._token_counter is mock_counter
    translator.close()


def test_translator_summarize_uses_override():
    """summarize() 应将 summary_budget 作为 num_predict_override 传入 _call_ollama。"""
    translator = OllamaTranslator()
    blocks = [_make_block(0, "こんにちは")]
    chunk = Chunk(index=0, blocks=blocks)
    translations = {"blk_000_000": "你好"}

    with patch.object(translator, "_call_ollama", return_value="摘要内容") as mock_call:
        translator.summarize(chunk, translations)

    # summarize 默认 summary_budget=400
    assert mock_call.called
    # _call_ollama(prompt, system, temperature, num_predict_override)
    call_kwargs = mock_call.call_args
    # 第 4 个位置参数或 num_predict_override 关键字
    override = call_kwargs.kwargs.get("num_predict_override")
    if override is None:
        override = call_kwargs.args[3] if len(call_kwargs.args) >= 4 else None
    assert override == 400
    translator.close()


def test_translator_call_ollama_without_override_uses_default():
    """_call_ollama 不传 override 时，options.num_predict 应为 self._num_predict。"""
    translator = OllamaTranslator(context_size=8192)
    # floor(8192 * 0.6) = 4915（V2.4.4：NUM_PREDICT_RATIO 从 0.5 提到 0.6）
    assert translator._num_predict == 4915

    mock_resp = _mock_response("some content")
    with patch.object(httpx.Client, "post", return_value=mock_resp) as mock_post:
        translator._call_ollama("prompt", "system", 0.3)

    body = mock_post.call_args.kwargs["json"]
    assert body["options"]["num_predict"] == 4915
    translator.close()


def test_translator_call_ollama_with_override():
    """_call_ollama 传入 override 时，options.num_predict 应为 override 值。"""
    translator = OllamaTranslator(context_size=8192)

    mock_resp = _mock_response("some content")
    with patch.object(httpx.Client, "post", return_value=mock_resp) as mock_post:
        translator._call_ollama("prompt", "system", 0.3, num_predict_override=200)

    body = mock_post.call_args.kwargs["json"]
    assert body["options"]["num_predict"] == 200
    translator.close()


def _mock_chat_400_template_error() -> MagicMock:
    """构造 /api/chat 因 chat template 解析失败返回 400 的 mock 响应。"""
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = 400
    resp.text = '{"error":"Unable to generate parser for this template. Automatic parser generation failed"}'
    resp.json.return_value = {"error": resp.text}
    return resp


def _mock_generate_response(content: str) -> MagicMock:
    """构造 /api/generate 成功响应（response 字段而非 message.content）。"""
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = 200
    resp.json.return_value = {"response": content}
    resp.text = content
    return resp


def test_translator_call_ollama_falls_back_to_generate_on_template_error():
    """_call_ollama 在 chat template 解析失败时应自动回退到 /api/generate。"""
    translator = OllamaTranslator("http://localhost:11434", "test-model", context_size=8192)

    chat_400 = _mock_chat_400_template_error()
    generate_ok = _mock_generate_response("回退生成内容")
    responses = [chat_400, generate_ok]

    def _fake_post(url, json=None, **kwargs):
        return responses.pop(0)

    with patch.object(httpx.Client, "post", side_effect=_fake_post) as mock_post:
        result = translator._call_ollama("prompt", "system", 0.3)

    assert result == "回退生成内容"
    # 第一次调用 /api/chat，第二次回退到 /api/generate
    assert mock_post.call_count == 2
    assert "/api/chat" in str(mock_post.call_args_list[0])
    assert "/api/generate" in str(mock_post.call_args_list[1])
    translator.close()


def test_translator_call_ollama_no_fallback_on_other_400():
    """_call_ollama 对非 template 解析的 400 错误应正常抛出，不回退。"""
    translator = OllamaTranslator("http://localhost:11434", "test-model", context_size=8192)

    resp_400 = MagicMock(spec=httpx.Response)
    resp_400.status_code = 400
    resp_400.text = '{"error":"model not found"}'
    resp_400.json.return_value = {"error": "model not found"}

    with patch.object(httpx.Client, "post", return_value=resp_400):
        with pytest.raises(TranslationError, match="非 200"):
            translator._call_ollama("prompt", "system", 0.3)
    translator.close()


def test_translator_call_ollama_generate_parses_response_field():
    """_call_ollama_generate 应正确解析 /api/generate 返回的 response 字段。"""
    translator = OllamaTranslator("http://localhost:11434", "test-model", context_size=8192)

    mock_resp = _mock_generate_response("生成结果")
    with patch.object(httpx.Client, "post", return_value=mock_resp) as mock_post:
        result = translator._call_ollama_generate("prompt", "system", 0.3, 4096)

    assert result == "生成结果"
    body = mock_post.call_args.kwargs["json"]
    # /api/generate 用 prompt 字段而非 messages
    assert "prompt" in body
    assert "messages" not in body
    assert body["options"]["num_predict"] == 4096
    translator.close()


def test_call_ollama_logs_current_model():
    """V1.16.6：_call_ollama 应记录当前使用的模型名，便于排查切换不生效问题。"""
    translator = OllamaTranslator("http://localhost:11434", "my-model:7b", context_size=8192)

    chat_200 = MagicMock(spec=httpx.Response)
    chat_200.status_code = 200
    chat_200.json.return_value = {"message": {"content": "ok"}}
    chat_200.text = '{"message": {"content": "ok"}}'

    with patch.object(httpx.Client, "post", return_value=chat_200):
        with patch.object(translator, "_log_model_in_use") as mock_log:
            translator._call_ollama("prompt", "system", 0.3)

    mock_log.assert_called_once_with("my-model:7b")
    translator.close()


# ---- V1.16.6 单块容错解析测试 ----


def test_parse_translation_json_single_block_plain_text_fallback():
    """V1.16.6：单块场景下 LLM 返回纯文本译文时，容错作为该块译文。"""
    result = _parse_translation_json("啊，你们两人回来了", {"blk_000_000"})
    assert result == {"blk_000_000": "啊，你们两人回来了"}


def test_parse_translation_json_single_object_accepted():
    """V2.5.3：format:json 下模型可能返回单个对象而非数组，应视为单块成功解析。"""
    raw = '{"id": "blk_000_000", "translation": "我们走！"}'
    result = _parse_translation_json(raw, {"blk_000_000"})
    assert result == {"blk_000_000": "我们走！"}


def test_parse_translation_json_single_object_filters_unknown_id():
    """V2.5.3：单个对象 id 不在期望集合时丢弃（不误吞）。

    用多块预期避免触发单块容错（单块无论解析成败都整段兜底），
    此时返回单个对象且 id 不在 expected 中，应无结果。
    """
    # 多块预期 + 单个对象 id 不在 expected 中 → 全部无法匹配 → 抛错（而非误吞）
    raw = '{"id": "blk_999_999", "translation": "无关"}'
    with pytest.raises(TranslationError, match="无法解析"):
        _parse_translation_json(raw, {"blk_000_000", "blk_000_001"})

    # 单个对象 id 匹配 expected 时正常提取（对多块预期也能部分成功）
    raw2 = '{"id": "blk_000_001", "translation": "匹配"}'
    result2 = _parse_translation_json(raw2, {"blk_000_000", "blk_000_001"})
    assert result2 == {"blk_000_001": "匹配"}


def test_parse_translation_json_single_value_extracted_from_broken_json():
    """V2.5.3：整体 JSON 因值引号不成对 parse 失败时，单块值级提取仍救回译文。

    模拟模型在值内混用弯引号（U+2018/U+201C 不成对），归一化后 json.loads
    仍失败；此时单块容错应优先提取 `"translation"` 值而非把整段 JSON 当译文。
    """
    raw = '[{"id": "blk_077_001", "translation": \u201c\u98de\u51fb\u54df\u2018}]'
    result = _parse_translation_json(raw, {"blk_077_001"})
    assert "blk_077_001" in result
    assert "\u98de\u51fb\u54df" in result["blk_077_001"]


def test_parse_translation_json_single_block_strips_translation_prefix():
    """单块容错应过滤「译文：」「翻译：」前缀。"""
    result = _parse_translation_json("译文：回来了", {"blk_001"})
    assert result == {"blk_001": "回来了"}


def test_parse_translation_json_single_block_strips_explanatory_tail():
    """单块容错应截断 LLM 解释性尾注（首个空行后内容）。"""
    raw = "啊，你们两人回来了\n\n以上是翻译内容，请查收。"
    result = _parse_translation_json(raw, {"blk_001"})
    assert result == {"blk_001": "啊，你们两人回来了"}


def test_parse_translation_json_multi_block_no_fallback():
    """多块场景下 LLM 返回纯文本时仍抛 TranslationError（无法可靠匹配）。"""
    with pytest.raises(TranslationError, match="无法解析"):
        _parse_translation_json("啊，你们两人回来了", {"blk_001", "blk_002"})


# ---- V1.17.6：中文引号归一化 + 截断容错 ----


def test_parse_translation_json_chinese_quotes_normalized():
    """V1.17.6：LLM 输出中文引号包裹译文值时，归一化后应解析成功。

    根因：qwen3.5-abliterated 等模型在中文语境下倾向用 " " (U+201C/U+201D)
    包裹 JSON 值，导致 json.loads 报 "Expecting value"。归一化为标准引号后可解析。
    """
    raw = (
        '[\n'
        '  {\n'
        '    "id": "blk_000_000",\n'
        '    "translation": \u201c哇！两位都回来啦！\u201d\n'
        '  },\n'
        '  {\n'
        '    "id": "blk_000_001",\n'
        '    "translation": \u201c啊，提督……作战完毕舰队归来了！\u201d\n'
        '  }\n'
        ']'
    )
    result = _parse_translation_json(raw, {"blk_000_000", "blk_000_001"})
    assert result == {
        "blk_000_000": "哇！两位都回来啦！",
        "blk_000_001": "啊，提督……作战完毕舰队归来了！",
    }


def test_parse_translation_json_truncated_output_regex_fallback():
    """V1.17.6：输出被截断（无闭合 ]）时，正则逐项提取已完成的译文。

    场景：num_predict 不够导致输出在某个块中途截断，json.loads 全部失败，
    但前面的块已完成，应通过正则逐项提取挽救而非整块丢弃。
    """
    # 模拟截断输出：最后一个块没有闭合的 } 和 ]
    raw = (
        '[\n'
        '  {\n'
        '    "id": "blk_000_000",\n'
        '    "translation": "你好"\n'
        '  },\n'
        '  {\n'
        '    "id": "blk_000_001",\n'
        '    "translation": "谢谢"\n'
        '  },\n'
        '  {\n'
        '    "id": "blk_000_002",\n'
        '    "translation": "唔'
    )
    result = _parse_translation_json(raw, {"blk_000_000", "blk_000_001", "blk_000_002"})
    # 前两个完整块应被提取，第三个截断块不提取
    assert result.get("blk_000_000") == "你好"
    assert result.get("blk_000_001") == "谢谢"
    # 第三个块因截断无闭合引号，不应出现在结果中
    assert "blk_000_002" not in result or result.get("blk_000_002") == ""


def test_parse_translation_json_chinese_quotes_truncated_regex_fallback():
    """V1.17.6：中文引号 + 截断同时存在时，归一化后正则逐项提取。"""
    raw = (
        '[\n'
        '  {\n'
        '    "id": "blk_000_000",\n'
        '    "translation": \u201c你好\u201d\n'
        '  },\n'
        '  {\n'
        '    "id": "blk_000_001",\n'
        '    "translation": \u201c谢谢\u201d\n'
        '  },\n'
        '  {\n'
        '    "id": "blk_000_002",\n'
        '    "translation": \u201c唔'
    )
    result = _parse_translation_json(raw, {"blk_000_000", "blk_000_001", "blk_000_002"})
    assert result.get("blk_000_000") == "你好"
    assert result.get("blk_000_001") == "谢谢"


# ---- V1.1.5 Task 5：多翻译后端工厂 ----


def test_create_translator_ollama():
    """create_translator 对 ollama 后端返回 OllamaTranslator。"""
    from manga_translator.config import AppConfig

    cfg = AppConfig(translator_backend="ollama")
    translator = create_translator(cfg)
    assert isinstance(translator, OllamaTranslator)
    translator.close()


def test_create_translator_openai_compatible_backends():
    """create_translator 对 OpenAI 兼容后端返回 OpenAICompatibleTranslator。"""
    from manga_translator.config import AppConfig
    from manga_translator.core.api_translator import OpenAICompatibleTranslator

    for backend in ("deepseek", "qwen", "gpt", "kimi"):
        cfg = AppConfig(
            translator_backend=backend,
            api_key="sk-test",
            api_base_url="https://api.example.com/v1",
            api_model="test-model",
        )
        translator = create_translator(cfg)
        assert isinstance(translator, OpenAICompatibleTranslator), backend
        assert translator._backend == backend
        translator.close()


def test_create_translator_unsupported_backend_raises():
    """create_translator 遇到不支持的 backend 时抛 ConfigError。"""
    from manga_translator.config import AppConfig

    cfg = AppConfig(translator_backend="unknown")
    with pytest.raises(ConfigError, match="不支持的翻译后端"):
        create_translator(cfg)


def test_create_translator_passes_token_counter():
    """create_translator 应将 token_counter 注入到后端实现。"""
    from manga_translator.config import AppConfig

    counter = RoughEstimateCounter()
    cfg = AppConfig(translator_backend="ollama")
    translator = create_translator(cfg, token_counter=counter)
    assert translator._token_counter is counter
    translator.close()


# ============================================================
# V1.19.2：OllamaTranslator base_overhead 测试
# ============================================================


def test_ollama_translator_default_counter_has_overhead():
    """V1.19.2：OllamaTranslator 默认 counter 含 base_overhead=10。"""
    translator = OllamaTranslator()
    counter = translator._token_counter
    assert isinstance(counter, RoughEstimateCounter)
    # 默认 base_overhead=10
    assert counter.count("hello") == 10 + 2  # overhead + ceil(5/4)
    assert counter.count_incremental("hello") == 2
    translator.close()


def test_ollama_translator_injected_counter_respected():
    """V1.19.2：外部注入 counter 时，token_base_overhead 参数不生效。"""
    # 注入 base_overhead=0 的 counter
    injected = RoughEstimateCounter(base_overhead=0)
    translator = OllamaTranslator(token_counter=injected, token_base_overhead=10)
    # 注入的 counter 被尊重，base_overhead 仍为 0
    assert translator._token_counter is injected
    assert translator._token_counter.count("hello") == 2  # 无 overhead
    translator.close()


def test_ollama_translator_custom_base_overhead():
    """V1.19.2：token_base_overhead 参数可自定义。"""
    translator = OllamaTranslator(token_base_overhead=20)
    counter = translator._token_counter
    assert isinstance(counter, RoughEstimateCounter)
    # 自定义 base_overhead=20
    assert counter.count("hello") == 20 + 2  # overhead + ceil(5/4)
    translator.close()


# ============================================================
# V2.0.5：num_ctx 同步测试
# ============================================================


def test_call_ollama_options_includes_num_ctx():
    """V2.0.5：_call_ollama 的 options 必须包含 num_ctx=context_size。"""
    translator = OllamaTranslator(context_size=16384)

    mock_resp = _mock_response("some content")
    with patch.object(httpx.Client, "post", return_value=mock_resp) as mock_post:
        translator._call_ollama("prompt", "system", 0.3)

    body = mock_post.call_args.kwargs["json"]
    assert body["options"]["num_ctx"] == 16384
    translator.close()


def test_call_ollama_generate_options_includes_num_ctx():
    """V2.0.5：_call_ollama_generate 的 options 必须包含 num_ctx=context_size。"""
    translator = OllamaTranslator("http://localhost:11434", "test-model", context_size=16384)

    mock_resp = _mock_generate_response("生成内容")
    with patch.object(httpx.Client, "post", return_value=mock_resp) as mock_post:
        translator._call_ollama_generate("prompt", "system", 0.3, 4096)

    body = mock_post.call_args.kwargs["json"]
    assert body["options"]["num_ctx"] == 16384
    translator.close()


@pytest.mark.parametrize("context_size", [4096, 16384, 32768])
def test_num_ctx_matches_context_size(context_size):
    """V2.0.5：不同 context_size 下 num_ctx 正确传递给 Ollama。"""
    translator = OllamaTranslator(context_size=context_size)

    mock_resp = _mock_response("content")
    with patch.object(httpx.Client, "post", return_value=mock_resp) as mock_post:
        translator._call_ollama("prompt", "system", 0.3)

    body = mock_post.call_args.kwargs["json"]
    assert body["options"]["num_ctx"] == context_size
    translator.close()


# ============================================================
# V2.0.5：正则提取改进测试
# ============================================================


def test_extract_items_by_regex_with_escaped_quotes():
    """V2.0.5：LLM 输出含 \\\" 转义的译文，正则提取后应还原为 "。"""
    raw = (
        '[\n'
        '  {"id": "blk_000_000", "translation": "他说\\"你好\\""}\n'
        ']'
    )
    result = _extract_items_by_regex(raw, {"blk_000_000"})
    assert result.get("blk_000_000") == '他说"你好"'


def test_extract_items_by_regex_with_backslash():
    """V2.0.5：LLM 输出含 \\\\ 转义，正则提取后应还原为 \\。"""
    raw = (
        '[\n'
        '  {"id": "blk_000_000", "translation": "路径C:\\\\Program"}\n'
        ']'
    )
    result = _extract_items_by_regex(raw, {"blk_000_000"})
    assert result.get("blk_000_000") == "路径C:\\Program"


def test_extract_items_by_regex_no_residual_quotes():
    """V2.0.5：回归测试，正则提取的译文不含残留引号。"""
    raw = (
        '[\n'
        '  {"id": "blk_000_000", "translation": "普通译文"}\n'
        '  {"id": "blk_000_001", "translation": "含\\"引号\\"的译文"}\n'
        ']'
    )
    result = _extract_items_by_regex(raw, {"blk_000_000", "blk_000_001"})
    assert result.get("blk_000_000") == "普通译文"
    assert result.get("blk_000_001") == '含"引号"的译文'
    # 确保译文首尾不含残留引号
    assert not result["blk_000_000"].startswith('"')
    assert not result["blk_000_000"].endswith('"')
    assert not result["blk_000_001"].startswith('"')
    assert not result["blk_000_001"].endswith('"')


def test_extract_items_by_regex_malformed_escape():
    """V2.0.5：畸形转义序列不崩溃，原样返回。"""
    # \x 是非法 JSON 转义，json.loads 会失败，应原样返回
    raw = (
        '[\n'
        '  {"id": "blk_000_000", "translation": "含\\x畸形"}\n'
        ']'
    )
    result = _extract_items_by_regex(raw, {"blk_000_000"})
    # json.loads 还原失败时原样返回 raw_value
    assert result.get("blk_000_000") == "含\\x畸形"


def test_parse_translation_json_escaped_quotes_via_regex_fallback():
    """V2.0.5：json.loads 失败时正则提取应正确还原转义引号。"""
    # 构造 json.loads 会失败的输出（缺尾 ]）
    raw = (
        '[\n'
        '  {"id": "blk_000_000", "translation": "他说\\"你好\\""}\n'
        '  {"id": "blk_000_001", "translation": "再见"\n'  # 截断
    )
    result = _parse_translation_json(raw, {"blk_000_000", "blk_000_001"})
    assert result.get("blk_000_000") == '他说"你好"'


# ============================================================
# V2.1.0.2：正则提取诊断日志测试
# ============================================================


def test_extract_items_by_regex_unescaped_quote_in_translation(caplog):
    """V2.1.0.2：译文含未转义 ASCII 双引号导致正则匹配失败时，应记录诊断日志。

    场景：LLM 输出 ``"translation": "他说"你好"吗"`` （未转义内嵌引号），
    正则在 ``他说`` 后的第一个 ``"`` 处提前结束，后续 ``好`` 不匹配
    ``\\s*(?:,|}|\\n|$)``，整个 match 失败 → 该 block 丢失。
    诊断日志应识别「id 在文本中存在但 translation 字段匹配失败」。
    """
    import logging

    # 构造 LLM 输出：第 1 个 block 译文含未转义引号，第 2 个 block 正常
    raw = (
        '[\n'
        '  {"id": "blk_000_000", "translation": "他说"你好"吗"},\n'
        '  {"id": "blk_000_001", "translation": "正常译文"}\n'
        ']'
    )
    with caplog.at_level(logging.WARNING, logger="manga_translator.core.translator"):
        result = _extract_items_by_regex(raw, {"blk_000_000", "blk_000_001"})

    # blk_000_000 因译文含未转义引号匹配失败，仅提取到 blk_000_001
    assert "blk_000_001" in result
    assert result["blk_000_001"] == "正常译文"

    # 诊断日志应包含「id 在 LLM 输出中存在但 translation 字段匹配失败」
    diag_messages = [r.message for r in caplog.records]
    assert any(
        "translation 字段匹配失败" in msg and "blk_000_000" in msg
        for msg in diag_messages
    ), f"期望诊断日志识别 blk_000_000 匹配失败，实际: {diag_messages}"


def test_parse_translation_json_logs_missing_ids_and_raw_output(caplog):
    """V2.1.0.2：正则提取不完整时，应记录未匹配 id 与 LLM 原始输出片段。"""
    import logging

    # 构造 LLM 输出：缺 blk_000_001（LLM 漏输出），缺尾 ] 触发正则提取
    raw = (
        '[\n'
        '  {"id": "blk_000_000", "translation": "译文1"},\n'
        '  {"id": "blk_000_002", "translation": "译文3"\n'
    )
    expected = {"blk_000_000", "blk_000_001", "blk_000_002"}
    with caplog.at_level(logging.WARNING, logger="manga_translator.core.translator"):
        result = _parse_translation_json(raw, expected)

    # 仅提取到 2/3 项
    assert len(result) == 2
    assert "blk_000_000" in result
    assert "blk_000_002" in result
    assert "blk_000_001" not in result

    # 诊断日志应包含未匹配 id 和 LLM 原始输出片段
    diag_messages = [r.message for r in caplog.records]
    assert any(
        "未匹配" in msg and "blk_000_001" in msg
        for msg in diag_messages
    ), f"期望日志含未匹配 id，实际: {diag_messages}"
    assert any(
        "LLM 原始输出前 500 字符" in msg
        for msg in diag_messages
    ), f"期望日志含 LLM 原始输出片段，实际: {diag_messages}"


def test_extract_items_by_regex_empty_translation_diagnosis(caplog):
    """V2.1.0.2：匹配到 id 但译文为空时，应记录诊断日志。"""
    import logging

    raw = (
        '[\n'
        '  {"id": "blk_000_000", "translation": ""},\n'
        '  {"id": "blk_000_001", "translation": "正常译文"}\n'
        ']'
    )
    with caplog.at_level(logging.WARNING, logger="manga_translator.core.translator"):
        result = _extract_items_by_regex(raw, {"blk_000_000", "blk_000_001"})

    # 空译文 block 不应出现在结果中
    assert "blk_000_001" in result
    assert "blk_000_000" not in result

    # 诊断日志应包含空译文 id
    diag_messages = [r.message for r in caplog.records]
    assert any(
        "空译文" in msg and "blk_000_000" in msg
        for msg in diag_messages
    ), f"期望日志含空译文 id，实际: {diag_messages}"


# ============================================================
# V2.0.5：单块容错引号清理测试
# ============================================================


def test_strip_paired_quotes_ascii():
    """V2.0.5：去除 ASCII 双引号首尾配对。"""
    assert _strip_paired_quotes('"你好"') == "你好"


def test_strip_paired_quotes_chinese():
    """V2.0.5：去除中文双引号首尾配对。"""
    assert _strip_paired_quotes("\u201c你好\u201d") == "你好"


def test_strip_paired_quotes_japanese_corner():
    """V2.0.5：去除日式直角引号首尾配对。"""
    assert _strip_paired_quotes("\u300c你好\u300d") == "你好"


def test_strip_paired_quotes_japanese_double_corner():
    """V2.0.5：去除日式双直角引号首尾配对。"""
    assert _strip_paired_quotes("\u300e你好\u300f") == "你好"


def test_strip_paired_quotes_preserves_inner():
    """V2.0.5：中间引号保留，仅去首尾配对。"""
    assert _strip_paired_quotes('"他说"你好"走了"') == '他说"你好"走了'


def test_strip_paired_quotes_no_strip_unpaired():
    """V2.0.5：不配对的引号不去除。"""
    assert _strip_paired_quotes('"你好') == '"你好'
    assert _strip_paired_quotes('你好"') == '你好"'


def test_strip_paired_quotes_short_string():
    """V2.0.5：长度 <2 的字符串原样返回。"""
    assert _strip_paired_quotes('"') == '"'
    assert _strip_paired_quotes("") == ""


def test_parse_translation_json_single_block_strips_ascii_quotes():
    """V2.0.5：单块容错去除 ASCII 首尾引号。"""
    result = _parse_translation_json('"你好"', {"blk_000_000"})
    assert result.get("blk_000_000") == "你好"


def test_parse_translation_json_single_block_strips_chinese_quotes():
    """V2.0.5：单块容错去除中文首尾引号。"""
    result = _parse_translation_json("\u201c你好\u201d", {"blk_000_000"})
    assert result.get("blk_000_000") == "你好"


def test_parse_translation_json_single_block_strips_japanese_quotes():
    """V2.0.5：单块容错去除日式首尾引号。"""
    result = _parse_translation_json("\u300c你好\u300d", {"blk_000_000"})
    assert result.get("blk_000_000") == "你好"


def test_parse_translation_json_single_block_preserves_inner_quotes():
    """V2.0.5：单块容错保留中间引号。"""
    result = _parse_translation_json('他说"你好"走了', {"blk_000_000"})
    assert result.get("blk_000_000") == '他说"你好"走了'


# ============================================================
# V2.4.5：译文值噪声清理（单块/单图重翻解析）
# ============================================================


def test_clean_translation_value_strips_trailing_empty_quotes():
    """V2.4.5：去除末尾空引号对（含换行分隔）。"""
    raw = "再来更多！\n\n『』"
    assert _clean_translation_value(raw) == "再来更多！"


def test_clean_translation_value_strips_repeated_trailing_empty_quotes():
    """V2.4.5：去除连续多个末尾空引号对。"""
    raw = "你好『』「」"
    assert _clean_translation_value(raw) == "你好"


def test_clean_translation_value_merges_adjacent_punctuation():
    """V2.4.5：合并并排冗余标点（，。/。，保留第一个）。"""
    assert _clean_translation_value("俺那止不住的怒涛腰摆，。") == "俺那止不住的怒涛腰摆，"
    assert _clean_translation_value("腰摆。，") == "腰摆。"


def test_clean_translation_value_preserves_inline_quotes():
    """V2.4.5：多行值保留行内合法对白引号，不误删。"""
    raw = (
        "俺那止不住的怒涛腰摆，。\n"
        "啪地送着，溢流而出。\n"
        "『爽过头啦！我也快不行了啊啊♡』\n"
        "『停下停下嘛！』\n"
        "要坏掉了啊♡\n"
        "全部给！\n"
        "再来更多！\n\n"
        "『』"
    )
    expected = (
        "俺那止不住的怒涛腰摆，\n"
        "啪地送着，溢流而出。\n"
        "『爽过头啦！我也快不行了啊啊♡』\n"
        "『停下停下嘛！』\n"
        "要坏掉了啊♡\n"
        "全部给！\n"
        "再来更多！"
    )
    assert _clean_translation_value(raw) == expected


def test_clean_translation_value_strips_single_line_wrapping():
    """V2.4.5：单行整段包裹引号去除。"""
    assert _clean_translation_value("「你好」") == "你好"


def test_clean_translation_value_keeps_clean_text():
    """V2.4.5：正常无噪声译文保持不变。"""
    assert _clean_translation_value("哇！两位都回来啦！") == "哇！两位都回来啦！"
    assert _clean_translation_value('他说"你好"走了') == '他说"你好"走了'


def test_parse_translation_json_single_noise_value_cleaned_via_json():
    """V2.4.5：LLM 输出合法 JSON 但译文值含噪声时，解析后应清理。"""
    raw = (
        '[\n'
        '  {"id": "blk_000_000", "translation": "俺那止不住的怒涛腰摆，。\\n'
        '啪地送着，溢流而出。\\n『爽过头啦！』\\n再来更多！\\n\\n『』"}\n'
        ']'
    )
    result = _parse_translation_json(raw, {"blk_000_000"})
    assert result["blk_000_000"] == "俺那止不住的怒涛腰摆，\n啪地送着，溢流而出。\n『爽过头啦！』\n再来更多！"


def test_parse_translation_json_single_noise_value_cleaned_via_regex():
    """V2.4.5：JSON 解析失败走正则提取时，译文值噪声同样被清理。"""
    # 构造 json.loads 会失败的输出（缺尾 ]），触发正则逐项提取
    raw = (
        '[\n'
        '  {"id": "blk_000_000", "translation": "俺那止不住的怒涛腰摆，。\\n'
        '啪地送着，溢流而出。\\n『爽过头啦！』\\n再来更多！\\n\\n『』"}\n'
    )
    result = _parse_translation_json(raw, {"blk_000_000"})
    assert result["blk_000_000"] == "俺那止不住的怒涛腰摆，\n啪地送着，溢流而出。\n『爽过头啦！』\n再来更多！"
