"""Token 计数抽象与粗略估算实现。

分层约定（AGENTS.md）：
    - 本模块位于 ``core`` 层，不依赖任何外部框架（如 transformers）。
    - 仅定义抽象接口 ``TokenCounterProtocol`` 与纯算法实现 ``RoughEstimateCounter``。

计数约定：
    - CJK 字符（含日文假名、汉字、韩文）1 字符 ≈ 1 token
    - ASCII 字符 4 字符 ≈ 1 token（向上取整）
    - 空字符串返回 0

预算比例常量：
    - ``NUM_PREDICT_RATIO``：输出 token 预算占 context_size 的比例（60%）
    - ``CHUNK_INPUT_BUDGET_RATIO``：输入分块 token 预算占 context_size 的比例（30%）
    翻译开始时一次性全局计算，不做运行时动态计算。
"""
from __future__ import annotations

import math
from typing import Protocol, runtime_checkable


# 输出 token 预算占 context_size 的比例（60%）
# V2.4.4：从 0.5 提到 0.6。此前 0.5 在长 chunk（60+ 块）生成完整 JSON 时
# 仍可能顶到 num_predict 上限被截断（done_reason=length），模型对后续块
# 退化为「空」占位。提高到 0.6 后输出更充裕，配合输入预算降至 0.3
# （单 chunk 块数减少），显著降低长输出截断与尾部退化风险。
# 历史：V1.16.8 从 0.3 提到 0.5（配合 /no_think 指令避免 qwen3 thinking 耗尽额度）。
NUM_PREDICT_RATIO = 0.6
# 输入分块 token 预算占 context_size 的比例（30%）
# V2.4.4：从 0.4 降至 0.3。输入占比降低使单 chunk 块数减少，
# 单次 JSON 输出更短，从源头降低截断与「空」占位退化；代价是 chunk 数
# 略增（摘要与翻译轮次小幅增加）。
CHUNK_INPUT_BUDGET_RATIO = 0.3


@runtime_checkable
class TokenCounterProtocol(Protocol):
    """Token 计数器抽象接口。

    所有 token 计数实现 SHALL 实现本接口，以便上层（Translator / chunker）
    通过依赖注入解耦具体 tokenizer 实现。

    V1.19.2：新增 ``count_incremental`` 方法，用于 chunker 累加场景
    （不含模型固定开销，避免每 block 重复累加）。
    """

    def count(self, text: str) -> int:
        """返回 ``text`` 的 token 数（含模型固定开销）。

        Args:
            text: 待计数文本，允许为空字符串。

        Returns:
            token 数（非负整数；空文本返回 0）。
        """
        ...

    def count_incremental(self, text: str) -> int:
        """返回 ``text`` 的增量 token 数（不含模型固定开销）。

        Args:
            text: 待计数文本，允许为空字符串。

        Returns:
            token 数（非负整数；空文本返回 0）。

        说明：
            - 用于多次调用累加场景（如 chunker 对多个 block 计数）
            - 与 ``count`` 的关系由实现定义（RoughEstimateCounter 中
              ``count(text) == base_overhead + count_incremental(text)``）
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
        - V1.19.2：``count()`` 额外加 ``base_overhead``，覆盖模型 chat template 固定开销

    实现说明：
        - 与 ``manga_translator.core.chunker.estimate_tokens`` 行为类似，
          但 ASCII 部分采用 ``math.ceil`` 以更接近真实 tokenizer 行为
          （短文本下 ``//`` 会显著低估）。
        - 实现 ``TokenCounterProtocol``，作为唯一 token 计数器。
        - V1.19.2：``base_overhead`` 默认 0（向后兼容）；OllamaTranslator 默认传 10
          （覆盖 qwen3.5 实测的 9-11 token 固定开销）。
        - V1.19.2：``count_incremental`` 不含 ``base_overhead``，专供 chunker
          累加场景使用，避免每个 block 重复累加固定开销。
    """

    def __init__(
        self,
        cjk_ratio: float = 1.0,
        ascii_ratio: float = 0.25,
        base_overhead: int = 0,
    ):
        """构造粗略 token 估算器。

        Args:
            cjk_ratio: CJK 字符的 token 系数（默认 1.0，即 1 字符 = 1 token）。
                V1.19.2：预留为可调，供 B4 自适应学习写入实测系数。
            ascii_ratio: ASCII 等非 CJK 字符的 token 系数（默认 0.25，即 4 字符 = 1 token）。
                V1.19.2：预留为可调，供 B4 自适应学习写入实测系数。
            base_overhead: 模型 chat template 的固定 token 开销（默认 0，向后兼容）。
                V1.19.2：OllamaTranslator 默认传 10（qwen3.5 实测 9-11 token）。
                仅 ``count()`` 含此开销，``count_incremental()`` 不含。
                约束：应为非负整数（模型固定开销物理上 ≥ 0）。本批次不强制 clamp，
                留给 B4 自适应学习决策是否需要下限保护。
        """
        self._cjk_ratio = cjk_ratio
        self._ascii_ratio = ascii_ratio
        self._base_overhead = base_overhead

    def count(self, text: str) -> int:
        """返回 ``text`` 的粗略 token 估算值（含 ``base_overhead``）。

        Args:
            text: 待计数文本，允许为空字符串。

        Returns:
            token 估算值（非负整数；空文本返回 0，不含 ``base_overhead``）。

        说明：
            - 空文本返回 0（不加 ``base_overhead``），与"无输入即无开销"语义一致
            - 非空文本返回 ``base_overhead + cjk×cjk_ratio + ceil(non_cjk×ascii_ratio)``
            - V1.19.2：``base_overhead`` 覆盖模型 chat template 固定开销
        """
        if not text:
            return 0
        cjk_count = sum(1 for char in text if _is_cjk(char))
        non_cjk_count = len(text) - cjk_count
        return (
            self._base_overhead
            + math.ceil(cjk_count * self._cjk_ratio)
            + math.ceil(non_cjk_count * self._ascii_ratio)
        )

    def count_incremental(self, text: str) -> int:
        """返回 ``text`` 的增量 token 估算值（不含 ``base_overhead``）。

        Args:
            text: 待计数文本，允许为空字符串。

        Returns:
            token 估算值（非负整数；空文本返回 0）。

        说明：
            - V1.19.2：专供 chunker 的 ``_count_block_tokens`` 累加场景使用
            - 多次调用 ``count_incremental`` 累加时，``base_overhead`` 不应被重复计入
            - 与 ``count`` 的关系：``count(text) == base_overhead + count_incremental(text)``
              （当 text 非空时；空文本两者都返回 0）
        """
        if not text:
            return 0
        cjk_count = sum(1 for char in text if _is_cjk(char))
        non_cjk_count = len(text) - cjk_count
        return (
            math.ceil(cjk_count * self._cjk_ratio)
            + math.ceil(non_cjk_count * self._ascii_ratio)
        )
