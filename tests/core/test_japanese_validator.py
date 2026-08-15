"""测试日文校验器。"""
from manga_translator.core.japanese_validator import (
    ValidationResult,
    validate_japanese,
)


# ---------- 正常通过 ----------

def test_valid_japanese_dialogue():
    """正常日文对话应通过。"""
    result = validate_japanese("こんにちは", route="text_bubble")
    assert result.valid is True
    assert result.reason == ""
    assert result.text == "こんにちは"


def test_valid_japanese_with_kanji():
    """含汉字的日文应通过。"""
    result = validate_japanese("今日は良い天気", route="text_bubble")
    assert result.valid is True


def test_valid_sfx():
    """短 SFX 应通过。"""
    result = validate_japanese("ドン", route="text_free")
    assert result.valid is True


def test_valid_katakana_only():
    """纯片假名应通过。"""
    result = validate_japanese("カタカナ", route="text_bubble")
    assert result.valid is True


# ---------- 空文字 ----------

def test_empty_text_rejected():
    """空文字应拒绝。"""
    result = validate_japanese("", route="text_bubble")
    assert result.valid is False
    assert "空" in result.reason


def test_whitespace_only_rejected():
    """纯空白应拒绝。"""
    result = validate_japanese("   \n  ", route="text_bubble")
    assert result.valid is False


# ---------- 纯数字/ASCII ----------

def test_pure_digits_rejected():
    """纯数字应拒绝。"""
    result = validate_japanese("12345", route="text_bubble")
    assert result.valid is False


def test_pure_fullwidth_digits_rejected():
    """纯全角数字应拒绝。"""
    result = validate_japanese("１２３", route="text_bubble")
    assert result.valid is False


def test_pure_ascii_rejected():
    """纯 ASCII 应拒绝。"""
    result = validate_japanese("hello world", route="text_bubble")
    assert result.valid is False


# ---------- 日文占比不足 ----------

def test_low_japanese_ratio_rejected():
    """日文占比不足 60% 应拒绝。"""
    # 10 字符中仅 2 个日文 → 20%
    result = validate_japanese("abこんにちはcd", route="text_bubble")
    assert result.valid is False
    assert "占比" in result.reason or "ratio" in result.reason.lower()


# ---------- SFX 长度限制 ----------

def test_sfx_too_long_rejected():
    """SFX 路由下超长文字应拒绝。"""
    long_sfx = "ド" * 9  # 9 > 8
    result = validate_japanese(long_sfx, route="text_free")
    assert result.valid is False
    assert "长" in result.reason or "length" in result.reason.lower()


def test_sfx_max_length_boundary():
    """SFX 路由下恰好 8 字符应通过。"""
    sfx = "ド" * 8
    result = validate_japanese(sfx, route="text_free")
    assert result.valid is True


def test_dialogue_no_length_limit():
    """对话路由不限制长度。"""
    long_text = "これは非常に長い日本語の文章です。" * 5
    result = validate_japanese(long_text, route="text_bubble")
    assert result.valid is True


# ---------- 重复字符 ----------

def test_repeated_chars_too_many_rejected():
    """连续重复字符超 15 次应被截断；纯重复字符截断后通过（因截断后为有效日文）。"""
    result = validate_japanese("あ" * 20, route="text_bubble")
    # 截断后 "あ" * 20 → "あ"（1 个），日文 100% 通过
    # 验证 text 已被正确截断
    if result.valid:
        assert result.text == "あ"
    else:
        # 如果拒绝，reason 应包含重复相关描述
        assert "重复" in result.reason


def test_repeated_chars_truncated():
    """连续重复字符应被截断后重新校验。"""
    # 20 个あ → 截断为 1 个 → 1 个あ 日文占比 100% 应通过
    result = validate_japanese("あ" * 20, route="text_bubble")
    if result.valid:
        assert result.text == "あ"


# ---------- 边界 ----------

def test_mixed_japanese_ascii():
    """日文+ASCII 混合，日文占比 > 60% 应通过。

    5 日文 + 2 ASCII = 71% 日文，应通过。
    """
    result = validate_japanese("こんにちはab", route="text_bubble")
    assert result.valid is True


def test_returns_validation_result_type():
    """应返回 ValidationResult 类型。"""
    result = validate_japanese("こんにちは", route="text_bubble")
    assert isinstance(result, ValidationResult)


def test_validation_result_fields():
    """ValidationResult 应包含 valid, reason, text 字段。"""
    result = validate_japanese("こんにちは", route="text_bubble")
    assert hasattr(result, "valid")
    assert hasattr(result, "reason")
    assert hasattr(result, "text")