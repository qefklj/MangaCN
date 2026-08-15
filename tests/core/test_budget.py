"""Token 计数器与预算比例常量单元测试。

覆盖：
    - ``RoughEstimateCounter`` 对 CJK / ASCII / 混合文本的计数正确性
    - ``_is_cjk`` 辅助函数对各类字符的判断
    - ``TokenCounterProtocol`` 运行时检查
    - ``NUM_PREDICT_RATIO`` / ``CHUNK_INPUT_BUDGET_RATIO`` 比例常量值正确

设计说明：
    - Token 预算已简化为翻译开始时一次性全局计算（固定比例），
      不再使用 AutoTokenizer 动态加载，故本文件不包含相关测试。
    - ``RoughEstimateCounter`` 是唯一的 token 计数器实现（纯算法，无外部依赖）。
"""
from __future__ import annotations

import math

from manga_translator.core.budget import (
    CHUNK_INPUT_BUDGET_RATIO,
    NUM_PREDICT_RATIO,
    RoughEstimateCounter,
    TokenCounterProtocol,
    _is_cjk,
)


# ============================================================
# 比例常量测试
# ============================================================


def test_num_predict_ratio_value():
    """NUM_PREDICT_RATIO 应为 0.6（输出 token 占 context_size 的 60%）。

    V2.4.4：从 0.5 提到 0.6，缓解长 chunk 生成完整 JSON 时的输出截断。
    """
    assert NUM_PREDICT_RATIO == 0.6


def test_chunk_input_budget_ratio_value():
    """CHUNK_INPUT_BUDGET_RATIO 应为 0.3（输入分块 token 占 context_size 的 30%）。"""
    assert CHUNK_INPUT_BUDGET_RATIO == 0.3


def test_budget_ratios_sum_within_context():
    """NUM_PREDICT_RATIO + CHUNK_INPUT_BUDGET_RATIO 应 ≤ 1.0，不超出上下文窗口。

    60% 输出 + 30% 输入 = 90%，剩余 10% 留给 system prompt、前文摘要、JSON 包装等开销。
    """
    assert NUM_PREDICT_RATIO + CHUNK_INPUT_BUDGET_RATIO <= 1.0


def test_budget_floor_calculation_8k():
    """8K 上下文：num_predict=floor(8192*0.6)=4915, chunk_input_budget=floor(8192*0.3)=2457。"""
    context_size = 8192
    assert math.floor(context_size * NUM_PREDICT_RATIO) == 4915
    assert math.floor(context_size * CHUNK_INPUT_BUDGET_RATIO) == 2457


def test_budget_floor_calculation_4k():
    """4K 上下文：num_predict=floor(4096*0.6)=2457, chunk_input_budget=floor(4096*0.3)=1228。"""
    context_size = 4096
    assert math.floor(context_size * NUM_PREDICT_RATIO) == 2457
    assert math.floor(context_size * CHUNK_INPUT_BUDGET_RATIO) == 1228


# ============================================================
# RoughEstimateCounter 测试
# ============================================================


def test_rough_estimate_counter_cjk():
    """CJK 字符按 1:1 计数（"漫画翻译" = 4 tokens）。"""
    counter = RoughEstimateCounter()
    assert counter.count("漫画翻译") == 4
    # 日文假名同样按 1:1
    assert counter.count("こんにちは") == 5
    # 韩文音节
    assert counter.count("안녕") == 2


def test_rough_estimate_counter_ascii():
    """ASCII 字符按 4:1 计数（向上取整：hello=2, test=1）。"""
    counter = RoughEstimateCounter()
    # "hello" 5 字符 → ceil(5/4) = 2
    assert counter.count("hello") == 2
    # "test" 4 字符 → ceil(4/4) = 1
    assert counter.count("test") == 1
    # 空字符串
    assert counter.count("") == 0


def test_rough_estimate_counter_mixed():
    """混合文本：CJK 1:1 + ASCII 4:1（"漫画翻译 hello" = 4 + 2 = 6 tokens）。

    spec 等式 "4 + 2 = 6"：
        - "漫画翻译" 4 个 CJK 字符 → 4 token
        - " hello" 6 个非 CJK 字符（1 空格 + 5 ASCII）→ ceil(6/4) = 2 token
        - 合计 6 token
    """
    counter = RoughEstimateCounter()
    assert counter.count("漫画翻译 hello") == 6


def test_rough_estimate_counter_implements_protocol():
    """RoughEstimateCounter 实现 TokenCounterProtocol。"""
    counter = RoughEstimateCounter()
    assert isinstance(counter, TokenCounterProtocol)


def test_is_cjk_helper():
    """_is_cjk 辅助函数对常见 CJK 字符返回 True，ASCII 返回 False。"""
    assert _is_cjk("漫") is True
    assert _is_cjk("あ") is True  # 平假名
    assert _is_cjk("カ") is True  # 片假名
    assert _is_cjk("한") is True  # 韩文
    assert _is_cjk("a") is False
    assert _is_cjk(" ") is False
    assert _is_cjk("") is False
    assert _is_cjk("ab") is False  # 长度非 1


# ============================================================
# V1.19.2：base_overhead 与 count_incremental 测试
# ============================================================


def test_rough_estimate_counter_default_no_overhead():
    """V1.19.2：默认 base_overhead=0，count 行为与旧版完全一致。"""
    counter = RoughEstimateCounter()
    # 旧版行为：cjk + ceil(non_cjk/4)，无 overhead
    assert counter.count("漫画翻译") == 4  # 4 CJK
    assert counter.count("hello") == 2  # ceil(5/4)
    assert counter.count("") == 0
    assert counter.count("漫画翻译 hello") == 6  # 4 + ceil(6/4)=2


def test_rough_estimate_counter_with_base_overhead():
    """V1.19.2：base_overhead=10 时，非空文本 count 增加 10。"""
    counter = RoughEstimateCounter(base_overhead=10)
    # "漫画翻译" 旧版 4 + overhead 10 = 14
    assert counter.count("漫画翻译") == 14
    # "hello" 旧版 2 + overhead 10 = 12
    assert counter.count("hello") == 12
    # 空文本不加 overhead（与"无输入即无开销"语义一致）
    assert counter.count("") == 0


def test_count_incremental_excludes_overhead():
    """V1.19.2：count_incremental 不含 base_overhead，与 count 关系明确。"""
    counter = RoughEstimateCounter(base_overhead=10)
    # count_incremental 不含 overhead
    assert counter.count_incremental("漫画翻译") == 4
    assert counter.count_incremental("hello") == 2
    assert counter.count_incremental("") == 0
    # 关系：count(text) == base_overhead + count_incremental(text)（非空时）
    assert counter.count("漫画翻译") == 10 + counter.count_incremental("漫画翻译")
    assert counter.count("hello") == 10 + counter.count_incremental("hello")
    # 空文本两者都返回 0
    assert counter.count("") == counter.count_incremental("") == 0


def test_count_equals_incremental_when_no_overhead():
    """V1.19.2：base_overhead=0 时，count 与 count_incremental 结果相同。"""
    counter = RoughEstimateCounter()  # 默认 base_overhead=0
    assert counter.count("漫画翻译") == counter.count_incremental("漫画翻译")
    assert counter.count("hello") == counter.count_incremental("hello")
    assert counter.count("") == counter.count_incremental("") == 0


def test_custom_ratios():
    """V1.19.2：cjk_ratio 和 ascii_ratio 可调（B4 自适应学习预留）。

    本批次仅验证参数传入与计算逻辑，不验证学习系数（B4 负责）。
    """
    # cjk_ratio=0.7：CJK 字符实际 0.7 token/字（qwen3.5 实测）
    counter = RoughEstimateCounter(cjk_ratio=0.7, ascii_ratio=0.2, base_overhead=11)
    # "漫画翻译" 4 CJK → ceil(4×0.7)=ceil(2.8)=3
    assert counter.count("漫画翻译") == 11 + 3  # overhead + cjk
    # "hello" 5 ASCII → ceil(5×0.2)=ceil(1.0)=1
    assert counter.count("hello") == 11 + 1  # overhead + ascii
    # count_incremental 不含 overhead
    assert counter.count_incremental("漫画翻译") == 3
    assert counter.count_incremental("hello") == 1


def test_count_incremental_in_protocol():
    """V1.19.2：RoughEstimateCounter 实现 TokenCounterProtocol 的 count_incremental。"""
    counter = RoughEstimateCounter()
    # runtime_checkable Protocol 通过 isinstance 检查方法存在
    assert isinstance(counter, TokenCounterProtocol)
    # 显式验证 count_incremental 方法存在且可调用
    assert callable(getattr(counter, "count_incremental", None))
