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
    """NUM_PREDICT_RATIO 应为 0.5（输出 token 占 context_size 的 50%）。

    V1.16.8：从 0.3 提到 0.5，配合 /no_think 指令避免 qwen3 thinking 耗尽额度。
    """
    assert NUM_PREDICT_RATIO == 0.5


def test_chunk_input_budget_ratio_value():
    """CHUNK_INPUT_BUDGET_RATIO 应为 0.4（输入分块 token 占 context_size 的 40%）。"""
    assert CHUNK_INPUT_BUDGET_RATIO == 0.4


def test_budget_ratios_sum_within_context():
    """NUM_PREDICT_RATIO + CHUNK_INPUT_BUDGET_RATIO 应 ≤ 1.0，不超出上下文窗口。

    50% 输出 + 40% 输入 = 90%，剩余 10% 留给 system prompt、JSON 包装等开销。
    V1.16.8：输出比例从 30% 提到 50% 后余量收窄，但 /no_think 关闭思考后
    实际输出 token 需求远低于 50%，开销足够。
    """
    assert NUM_PREDICT_RATIO + CHUNK_INPUT_BUDGET_RATIO <= 1.0


def test_budget_floor_calculation_8k():
    """8K 上下文：num_predict=floor(8192*0.5)=4096, chunk_input_budget=floor(8192*0.4)=3276。"""
    context_size = 8192
    assert math.floor(context_size * NUM_PREDICT_RATIO) == 4096
    assert math.floor(context_size * CHUNK_INPUT_BUDGET_RATIO) == 3276


def test_budget_floor_calculation_4k():
    """4K 上下文：num_predict=floor(4096*0.5)=2048, chunk_input_budget=floor(4096*0.4)=1638。"""
    context_size = 4096
    assert math.floor(context_size * NUM_PREDICT_RATIO) == 2048
    assert math.floor(context_size * CHUNK_INPUT_BUDGET_RATIO) == 1638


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
