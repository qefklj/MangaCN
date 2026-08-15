"""V2.0.4.4：Qwen3-VL OCR 后端响应解析单元测试。

覆盖 QwenVLOCR._parse_response / _extract_json_array 的容错处理：
- 纯 JSON 数组
- ```json ... ``` 包裹
- 前后有说明文字
- 空/非数组/字段缺失等异常输入
- bbox clamp 到图片边界
- 启发式方向判断

不依赖 Ollama 服务，直接调用 _parse_response 静态方法。
"""
from __future__ import annotations

from manga_translator.core.qwen_vl_ocr import QwenVLOCR


def _make_ocr() -> QwenVLOCR:
    """构造 QwenVLOCR 实例（不连接 Ollama，仅用 _parse_response）。"""
    return QwenVLOCR(ollama_url="http://localhost:11434", model="test")


def test_parse_response_pure_json_array():
    """纯 JSON 数组直接解析。"""
    ocr = _make_ocr()
    content = '[{"bbox": [10, 20, 110, 80], "text": "你好"}]'
    results = ocr._parse_response(content, img_w=200, img_h=200)
    assert len(results) == 1
    assert results[0].bbox == (10, 20, 110, 80)
    assert results[0].text == "你好"


def test_parse_response_json_code_block():
    """```json ... ``` 包裹的 JSON 数组。"""
    ocr = _make_ocr()
    content = '```json\n[{"bbox": [10, 20, 110, 80], "text": "测试"}]\n```'
    results = ocr._parse_response(content, img_w=200, img_h=200)
    assert len(results) == 1
    assert results[0].text == "测试"


def test_parse_response_json_with_surrounding_text():
    """JSON 前后有说明文字。"""
    ocr = _make_ocr()
    content = '好的，我找到了以下文字区域：\n[{"bbox": [10, 20, 110, 80], "text": "文字"}]\n以上就是所有文字。'
    results = ocr._parse_response(content, img_w=200, img_h=200)
    assert len(results) == 1
    assert results[0].text == "文字"


def test_parse_response_empty_array():
    """空数组返回空列表。"""
    ocr = _make_ocr()
    results = ocr._parse_response("[]", img_w=200, img_h=200)
    assert results == []


def test_parse_response_no_json_returns_empty():
    """无 JSON 数组返回空列表（不抛异常）。"""
    ocr = _make_ocr()
    results = ocr._parse_response("图片中没有文字", img_w=200, img_h=200)
    assert results == []


def test_parse_response_invalid_json_returns_empty():
    """JSON 格式错误返回空列表。"""
    ocr = _make_ocr()
    results = ocr._parse_response("[{invalid}]", img_w=200, img_h=200)
    assert results == []


def test_parse_response_non_list_json_returns_empty():
    """非数组 JSON 返回空列表。"""
    ocr = _make_ocr()
    results = ocr._parse_response('{"bbox": [10, 20, 110, 80], "text": "测试"}', img_w=200, img_h=200)
    assert results == []


def test_parse_response_skip_invalid_bbox():
    """跳过无效 bbox（字段缺失/类型错/宽高<=0）。"""
    ocr = _make_ocr()
    content = '''[
        {"bbox": [10, 20, 110, 80], "text": "有效"},
        {"bbox": [10, 20], "text": "bbox长度不对"},
        {"bbox": [10, 20, 110, 80], "text": ""},
        {"bbox": [50, 50, 50, 80], "text": "宽度为0"},
        {"bbox": "not_list", "text": "bbox类型错"},
        {"text": "缺bbox字段"}
    ]'''
    results = ocr._parse_response(content, img_w=200, img_h=200)
    assert len(results) == 1
    assert results[0].text == "有效"


def test_parse_response_clamp_bbox_to_image():
    """bbox 超出图片边界时 clamp。"""
    ocr = _make_ocr()
    content = '[{"bbox": [-10, -20, 300, 400], "text": "超出边界"}]'
    results = ocr._parse_response(content, img_w=200, img_h=200)
    assert len(results) == 1
    assert results[0].bbox == (0, 0, 200, 200)


def test_parse_response_swap_inverted_bbox():
    """x1>x2 / y1>y2 时自动交换。"""
    ocr = _make_ocr()
    content = '[{"bbox": [110, 80, 10, 20], "text": "反转bbox"}]'
    results = ocr._parse_response(content, img_w=200, img_h=200)
    assert len(results) == 1
    assert results[0].bbox == (10, 20, 110, 80)


def test_parse_response_orientation_vertical():
    """高 > 宽 × 1.2 判为竖排。"""
    ocr = _make_ocr()
    # bbox 50×100，高/宽=2.0 > 1.2
    content = '[{"bbox": [10, 10, 60, 110], "text": "竖排文字"}]'
    results = ocr._parse_response(content, img_w=200, img_h=200)
    assert len(results) == 1
    assert results[0].orientation == "vertical"


def test_parse_response_orientation_horizontal():
    """宽 >= 高 / 1.2 判为横排。"""
    ocr = _make_ocr()
    # bbox 100×50，宽/高=2.0
    content = '[{"bbox": [10, 10, 110, 60], "text": "横排文字"}]'
    results = ocr._parse_response(content, img_w=200, img_h=200)
    assert len(results) == 1
    assert results[0].orientation == "horizontal"


def test_extract_json_array_pure():
    """_extract_json_array 纯 JSON 数组。"""
    assert QwenVLOCR._extract_json_array('[{"a": 1}]') == '[{"a": 1}]'


def test_extract_json_array_code_block():
    """_extract_json_array ```json ... ``` 包裹。"""
    content = '```json\n[{"a": 1}]\n```'
    assert QwenVLOCR._extract_json_array(content) == '[{"a": 1}]'


def test_extract_json_array_code_block_no_lang():
    """_extract_json_array ``` ... ``` 包裹（无 json 标识）。"""
    content = '```\n[{"a": 1}]\n```'
    assert QwenVLOCR._extract_json_array(content) == '[{"a": 1}]'


def test_extract_json_array_with_text():
    """_extract_json_array 前后有文字。"""
    content = '说明文字 [{"a": 1}] 结尾'
    assert QwenVLOCR._extract_json_array(content) == '[{"a": 1}]'


def test_extract_json_array_no_array():
    """_extract_json_array 无数组返回 None。"""
    assert QwenVLOCR._extract_json_array("纯文字无JSON") is None


# === V2.0.4.8：_truncate_repeated_chars / _clean_recognize_text 重复字符截断 ===


def test_truncate_repeated_chars_no_repeat():
    """无重复字符的文本不变。"""
    text = "これは漫画の文字です"
    assert QwenVLOCR._truncate_repeated_chars(text, max_repeat=15) == text


def test_truncate_repeated_chars_short_repeat_untouched():
    """短重复（≤15 次）不截断（如笑声"ハハハ"）。"""
    text = "ハ" * 15
    assert QwenVLOCR._truncate_repeated_chars(text, max_repeat=15) == text


def test_truncate_repeated_chars_long_repeat_truncated():
    """长重复（>15 次）截断到 15 次。"""
    text = "ぁ" * 100
    result = QwenVLOCR._truncate_repeated_chars(text, max_repeat=15)
    assert len(result) == 15
    assert result == "ぁ" * 15


def test_truncate_repeated_chars_mixed_text():
    """混合文本：正常文字 + 重复字符 + 正常文字。"""
    text = "あ" + "ぁ" * 100 + "終わり"
    result = QwenVLOCR._truncate_repeated_chars(text, max_repeat=15)
    assert result == "あ" + "ぁ" * 15 + "終わり"


def test_truncate_repeated_chars_newlines_truncated():
    """换行符重复也截断（避免 100 个空行）。"""
    text = "文字" + "\n" * 50 + "结尾"
    result = QwenVLOCR._truncate_repeated_chars(text, max_repeat=15)
    assert result == "文字" + "\n" * 15 + "结尾"


def test_truncate_repeated_chars_custom_max_repeat():
    """自定义 max_repeat 参数生效。"""
    text = "ぁ" * 30
    assert QwenVLOCR._truncate_repeated_chars(text, max_repeat=5) == "ぁ" * 5


def test_clean_recognize_text_strips_code_block_and_quotes():
    """V2.0.4.7：清理代码块包裹和引号包裹。"""
    assert QwenVLOCR._clean_recognize_text('```json\n"文字"\n```') == "文字"
    assert QwenVLOCR._clean_recognize_text('```\n文字\n```') == "文字"
    assert QwenVLOCR._clean_recognize_text('"文字"') == "文字"
    assert QwenVLOCR._clean_recognize_text("'文字'") == "文字"


def test_clean_recognize_text_truncates_repeated_chars():
    """V2.0.4.8：清理流程包含重复字符截断。"""
    # 模型抽风输出"あぁぁぁ..."几百次
    content = "あ" + "ぁ" * 200
    result = QwenVLOCR._clean_recognize_text(content)
    assert len(result) == 16  # "あ" + 15 个"ぁ"
    assert result == "あ" + "ぁ" * 15


def test_clean_recognize_text_normal_text_untouched():
    """正常文字不受清理流程影响。"""
    text = "これは漫画の文字です"
    assert QwenVLOCR._clean_recognize_text(text) == text


# === V2.2.0：recognize_with_route ===

from unittest.mock import MagicMock

import pytest
from PIL import Image

from manga_translator.core.qwen_vl_ocr import (
    OCRError,
    RoutedRecognitionResult,
)


def test_recognize_with_route_dialogue():
    """对话路由应使用贪心解码（1 次）。"""
    ocr = _make_ocr()
    # 直接 mock _recognize_single 方法
    ocr._recognize_single = MagicMock(return_value="こんにちは")  # type: ignore[method-assign]

    result = ocr.recognize_with_route(
        Image.new("RGB", (100, 100)),
        route="text_bubble",
    )
    assert isinstance(result, RoutedRecognitionResult)
    assert result.text == "こんにちは"
    assert result.text_type == "dialogue"
    assert result.confidence == 1.0
    assert result.valid is True
    # 确保只调用 1 次
    ocr._recognize_single.assert_called_once()


def test_recognize_with_route_sfx_voting():
    """SFX 路由应采样 3 次投票。"""
    ocr = _make_ocr()
    # 模拟 3 次返回相同结果
    ocr._recognize_single = MagicMock(return_value="ドン")  # type: ignore[method-assign]

    result = ocr.recognize_with_route(
        Image.new("RGB", (100, 100)),
        route="text_free",
    )
    assert result.text == "ドン"
    assert result.text_type == "sfx"
    assert result.confidence == 1.0  # 3/3 一致
    # 确保调用 3 次
    assert ocr._recognize_single.call_count == 3


def test_recognize_with_route_sfx_disagreement():
    """SFX 路由 3 次不一致时 confidence 应 < 1.0。"""
    ocr = _make_ocr()
    # 2 次 ドン + 1 次 バン
    ocr._recognize_single = MagicMock(  # type: ignore[method-assign]
        side_effect=["ドン", "ドン", "バン"]
    )

    result = ocr.recognize_with_route(
        Image.new("RGB", (100, 100)),
        route="text_free",
    )
    # 多数票: ドン (2/3)
    assert result.text == "ドン"
    assert result.confidence == pytest.approx(2 / 3, abs=0.01)


def test_recognize_with_route_invalid_text_marked_unclear():
    """校验失败的文字应标记为 [UNCLEAR]。"""
    ocr = _make_ocr()
    # 返回纯数字，校验失败
    ocr._recognize_single = MagicMock(return_value="12345")  # type: ignore[method-assign]

    result = ocr.recognize_with_route(
        Image.new("RGB", (100, 100)),
        route="text_bubble",
    )
    assert result.text == "[UNCLEAR]"
    assert result.valid is False
    assert result.confidence == 0.0


def test_recognize_with_route_invalid_route_raises():
    """未知路由应抛 ValueError。"""
    ocr = _make_ocr()
    with pytest.raises(ValueError, match="未知路由"):
        ocr.recognize_with_route(
            Image.new("RGB", (100, 100)),
            route="invalid",
        )


def test_recognize_with_route_ollama_error_raises():
    """Ollama 连接失败应抛 OCRError。"""
    ocr = _make_ocr()
    ocr._recognize_single = MagicMock(  # type: ignore[method-assign]
        side_effect=OCRError("无法连接 Ollama 服务 http://fake。请确认 Ollama 已启动。详情: refused")
    )

    with pytest.raises(OCRError, match="无法连接"):
        ocr.recognize_with_route(
            Image.new("RGB", (100, 100)),
            route="text_bubble",
        )


def test_recognize_still_works_after_refactor():
    """重构后 recognize() 行为应不变（通过 _recognize_single 转发）。"""
    ocr = _make_ocr()
    # Mock _recognize_single 来验证 recognize 调用了它
    ocr._recognize_single = MagicMock(return_value="テスト")  # type: ignore[method-assign]

    text = ocr.recognize(Image.new("RGB", (100, 100)))
    assert text == "テスト"
    ocr._recognize_single.assert_called_once()
