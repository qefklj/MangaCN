"""Token 计数抽象与粗略估算实现。

分层约定（AGENTS.md）：
    - 本模块位于 ``core`` 层，不依赖任何外部框架（如 transformers）。
    - 仅定义抽象接口 ``TokenCounterProtocol`` 与纯算法实现 ``RoughEstimateCounter``。

计数约定：
    - CJK 字符（含日文假名、汉字、韩文）1 字符 ≈ 1 token
    - ASCII 字符 4 字符 ≈ 1 token（向上取整）
    - 空字符串返回 0

预算比例常量：
    - ``NUM_PREDICT_RATIO``：输出 token 预算占 context_size 的比例（30%）
    - ``CHUNK_INPUT_BUDGET_RATIO``：输入分块 token 预算占 context_size 的比例（40%）
    翻译开始时一次性全局计算，不做运行时动态计算。
"""
from __future__ import annotations

import math
from typing import Protocol, runtime_checkable


# 输出 token 预算占 context_size 的比例（50%）
# V1.16.8：从 0.3 提到 0.5。此前 0.3（context_size=16384 时 num_predict=4915）在
# qwen3 thinking 模式下被思考过程耗尽，导致翻译内容为空。配合 prompt 中的 /no_think
# 指令关闭思考后，50% 余量足以容纳翻译输出，即使模型仍部分思考也不会截断。
NUM_PREDICT_RATIO = 0.5
# 输入分块 token 预算占 context_size 的比例（40%）
CHUNK_INPUT_BUDGET_RATIO = 0.4


@runtime_checkable
class TokenCounterProtocol(Protocol):
    """Token 计数器抽象接口。

    所有 token 计数实现 SHALL 实现本接口，以便上层（Translator / chunker）
    通过依赖注入解耦具体 tokenizer 实现。
    """

    def count(self, text: str) -> int:
        """返回 ``text`` 的 token 数。

        Args:
            text: 待计数文本，允许为空字符串。

        Returns:
            token 数（非负整数；空文本返回 0）。
        """
        ...


def _is_cjk(char: str) -> bool:
    """判断单个字符是否属于 CJK 字符（含日文假名、汉字、韩文）。

    覆盖 Unicode 范围：
        - U+3000–U+303F：CJK 标点符号
        - U+3040–U+309F：日文平假名
        - U+30A0–U+30FF：日文片假名
        - U+31F0–U+31FF：CJK 兼容假名
        - U+3400–U+4DBF：CJK 统一汉字扩展 A
        - U+4E00–U+9FFF：CJK 统一汉字
        - U+AC00–U+D7AF：韩文音节
        - U+F900–U+FAFF：CJK 兼容汉字
        - U+FF66–U+FF9F：半角片假名

    Args:
        char: 单个字符（长度为 1 的字符串）。

    Returns:
        属于上述任一范围返回 True，否则 False。
    """
    if len(char) != 1:
        return False
    code = ord(char)
    return any(
        start <= code <= end
        for start, end in (
            (0x3000, 0x303F),
            (0x3040, 0x309F),
            (0x30A0, 0x30FF),
            (0x31F0, 0x31FF),
            (0x3400, 0x4DBF),
            (0x4E00, 0x9FFF),
            (0xAC00, 0xD7AF),
            (0xF900, 0xFAFF),
            (0xFF66, 0xFF9F),
        )
    )


class RoughEstimateCounter:
    """粗略 token 估算器（纯算法，无外部依赖）。

    规则：
        - CJK 字符（含日文假名、汉字、韩文）1 字符 ≈ 1 token
        - ASCII 等非 CJK 字符 4 字符 ≈ 1 token（向上取整）

    实现说明：
        - 与 ``manga_translator.core.chunker.estimate_tokens`` 行为类似，
          但 ASCII 部分采用 ``math.ceil`` 以更接近真实 tokenizer 行为
          （短文本下 ``//`` 会显著低估）。
        - 实现 ``TokenCounterProtocol``，作为唯一 token 计数器。
    """

    def count(self, text: str) -> int:
        """返回 ``text`` 的粗略 token 估算值。

        Args:
            text: 待计数文本，允许为空字符串。

        Returns:
            token 估算值（非负整数；空文本返回 0）。
        """
        if not text:
            return 0
        cjk_count = sum(1 for char in text if _is_cjk(char))
        non_cjk_count = len(text) - cjk_count
        return cjk_count + math.ceil(non_cjk_count / 4)
