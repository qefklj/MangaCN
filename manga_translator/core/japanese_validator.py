"""V2.2.0 日文校验器。

校验 OCR 识别结果是否为有效日文文字，拒绝明显的误识别。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# 日文字符 Unicode 范围
_HIRAGANA = re.compile(r"[\u3040-\u309F]")  # 平假名
_KATAKANA = re.compile(r"[\u30A0-\u30FF]")  # 片假名
_KANJI = re.compile(r"[\u4E00-\u9FFF\u3400-\u4DBF]")  # CJK 统一汉字 + 扩展A
_JAPANESE_PUNCTUATION = re.compile(
    r"[\u3000-\u303F\uFF00-\uFFEF]"
)  # CJK标点 + 全角

# 纯数字检测（含全角）
_DIGIT_PATTERN = re.compile(r"^[\d０-９]+$")
# 纯 ASCII 可打印检测
_ASCII_PATTERN = re.compile(r"^[\x20-\x7E]+$")
# 连续重复字符检测
_REPEATED_CHAR_PATTERN = re.compile(r"(.)\1{15,}")


@dataclass(frozen=True)
class ValidationResult:
    """校验结果。

    Attributes:
        valid: 是否通过校验
        reason: 拒绝原因（valid=True 时为空字符串）
        text: 清理后的文字（去除首尾空白、截断重复字符）
    """
    valid: bool
    reason: str
    text: str


def _is_japanese_char(ch: str) -> bool:
    """判断单个字符是否为日文字符（平假名/片假名/CJK汉字/日文标点/全角符号）。"""
    if len(ch) != 1:
        return False
    return bool(
        _HIRAGANA.match(ch)
        or _KATAKANA.match(ch)
        or _KANJI.match(ch)
        or _JAPANESE_PUNCTUATION.match(ch)
    )


def _truncate_repeated(text: str, max_repeat: int = 15) -> str:
    """截断连续重复字符，保留 1 个。"""
    return re.sub(rf"(.)\1{{{max_repeat},}}", r"\1", text)


def validate_japanese(
    text: str,
    route: str = "text_bubble",
    min_japanese_ratio: float = 0.6,
    max_sfx_length: int = 8,
    max_repeat: int = 15,
) -> ValidationResult:
    """校验 OCR 识别结果是否为有效日文文字。

    Args:
        text: OCR 识别的原始文字
        route: 识别路由，"text_bubble"（对话）或 "text_free"（SFX）
        min_japanese_ratio: 日文字符最低占比，默认 0.6
        max_sfx_length: SFX 路由最大文字长度，默认 8
        max_repeat: 连续重复字符最大次数，默认 15

    Returns:
        ValidationResult，valid=False 时 reason 含拒绝原因
    """
    # 1. 空文字检查
    stripped = text.strip()
    if not stripped:
        return ValidationResult(valid=False, reason="空文字", text=stripped)

    # 2. 截断连续重复字符，然后校验
    truncated = _truncate_repeated(stripped, max_repeat)
    if truncated != stripped:
        # 截断后重新校验（递归调用，但跳过重复字符检查）
        # 用截断后的文字重新走一遍完整校验
        stripped = truncated

    # 3. 纯数字检查
    if _DIGIT_PATTERN.match(stripped):
        return ValidationResult(valid=False, reason="纯数字", text=stripped)

    # 4. 纯 ASCII 检查
    if _ASCII_PATTERN.match(stripped):
        return ValidationResult(valid=False, reason="纯 ASCII", text=stripped)

    # 5. 日文占比计算
    non_space_chars = [c for c in stripped if c not in (" ", "\n", "\r", "\t")]
    if not non_space_chars:
        return ValidationResult(valid=False, reason="仅空白字符", text=stripped)

    japanese_count = sum(1 for c in non_space_chars if _is_japanese_char(c))
    ratio = japanese_count / len(non_space_chars)
    if ratio < min_japanese_ratio:
        return ValidationResult(
            valid=False,
            reason=f"日文占比不足 {ratio:.0%} < {min_japanese_ratio:.0%}",
            text=stripped,
        )

    # 6. SFX 长度限制
    if route == "text_free" and len(stripped) > max_sfx_length:
        return ValidationResult(
            valid=False,
            reason=f"SFX 过长 {len(stripped)} > {max_sfx_length}",
            text=stripped,
        )

    # 7. 连续重复字符检查（截断后仍有重复）
    if _REPEATED_CHAR_PATTERN.search(stripped):
        return ValidationResult(
            valid=False,
            reason="连续重复字符过多",
            text=stripped,
        )

    return ValidationResult(valid=True, reason="", text=stripped)