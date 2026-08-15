"""测试翻译分块策略。"""
from __future__ import annotations

import pytest

from manga_translator.core.budget import RoughEstimateCounter
from manga_translator.core.chunker import (
    Chunk,
    estimate_blocks_tokens,
    estimate_tokens,
    split_chunks,
)
from manga_translator.models.text_block import TextBlock


def _make_block(idx: int, text: str) -> TextBlock:
    return TextBlock(
        id=f"blk_{idx:03d}_000",
        image_path=f"p{idx:03d}.jpg",
        bbox=(0, 0, 100, 50),
        text=text,
    )


# 用于测试的粗略计数器实例（CJK 1:1，ASCII ceil(n/4)）
_COUNTER = RoughEstimateCounter()


def _block_tokens(idx: int, text: str) -> int:
    """计算单个 _make_block(idx, text) 在 RoughEstimateCounter 下的 token 数。

    = counter.count(id) + counter.count(text) + 20 (JSON 开销)
    id 固定为 "blk_{idx:03d}_000"（11 ASCII）→ ceil(11/4) = 3 token
    """
    return _COUNTER.count(f"blk_{idx:03d}_000") + _COUNTER.count(text) + 20


def test_estimate_tokens_cjk():
    """中日韩字符按 1 token 估算。"""
    assert estimate_tokens("こんにちは") == 5
    assert estimate_tokens("你好世界") == 4


def test_estimate_tokens_ascii():
    """ASCII 字符按 4 字符 1 token 估算。"""
    # "hello" 5 字符 → 5//4 = 1
    assert estimate_tokens("hello") == 1
    # "hello world" 11 字符 → 11//4 = 2
    assert estimate_tokens("hello world") == 2


def test_estimate_tokens_empty():
    assert estimate_tokens("") == 0


def test_split_chunks_single_block_fits():
    """少量文本应放入单个 chunk。"""
    blocks = [_make_block(0, "こんにちは")]
    chunks = split_chunks(
        blocks,
        chunk_input_budget=4096,
        summary_budget=250,
        token_counter=_COUNTER,
    )
    assert len(chunks) == 1
    assert chunks[0].index == 0
    assert len(chunks[0].blocks) == 1


def test_split_chunks_empty():
    """空块列表应返回空 chunk 列表（不触发 budget 校验）。"""
    assert split_chunks([], chunk_input_budget=4096, summary_budget=0, token_counter=_COUNTER) == []


def test_split_chunks_multiple_when_exceeds():
    """总文本超出 effective budget 时应切分多块。"""
    # 每块 123 token（"あ"*100 → 100 CJK = 100 token；id 3 token；JSON 20 token）
    # 10 块共 1230 token
    # chunk_input_budget=200, summary_budget=50, effective=150
    # 每块 123 ≤ 150，但 2 块 246 > 150 → 每块独占一个 chunk → 10 chunks
    blocks = [_make_block(i, "あ" * 100) for i in range(10)]
    chunks = split_chunks(
        blocks,
        chunk_input_budget=200,
        summary_budget=50,
        token_counter=_COUNTER,
    )
    assert len(chunks) > 1
    # 每个 chunk 应有 token 估算
    for chunk in chunks:
        assert chunk.token_estimate > 0
    # 所有块都被覆盖
    total_blocks = sum(len(c.blocks) for c in chunks)
    assert total_blocks == 10
    # chunk 索引连续
    for i, chunk in enumerate(chunks):
        assert chunk.index == i


def test_split_chunks_preserves_order():
    """切分后块顺序应保持。"""
    blocks = [_make_block(i, f"テキスト{i}") for i in range(20)]
    chunks = split_chunks(
        blocks,
        chunk_input_budget=200,
        summary_budget=50,
        token_counter=_COUNTER,
    )
    all_blocks = [b for c in chunks for b in c.blocks]
    assert [b.id for b in all_blocks] == [b.id for b in blocks]


def test_chunk_block_ids():
    chunk = Chunk(index=0, blocks=[
        _make_block(0, "a"),
        _make_block(1, "b"),
    ])
    assert chunk.block_ids == ["blk_000_000", "blk_001_000"]


def test_estimate_blocks_tokens():
    blocks = [_make_block(0, "こんにちは")]  # 5 字符 + JSON 开销
    tokens = estimate_blocks_tokens(blocks)
    # 5 (text) + id tokens + 20 overhead
    assert tokens > 5


# ============================================================
# 新增测试：动态预算行为
# ============================================================


def test_split_chunks_single_chunk_no_summary():
    """summary_budget=0 且总输入 ≤ chunk_input_budget 时返回单个 chunk。"""
    # 单块 28 token（5 CJK + 3 id + 20 JSON）
    blocks = [_make_block(0, "こんにちは")]
    total = _block_tokens(0, "こんにちは")
    assert total == 28

    chunks = split_chunks(
        blocks,
        chunk_input_budget=100,  # effective = 100 - 0 = 100
        summary_budget=0,
        token_counter=_COUNTER,
    )
    assert len(chunks) == 1
    assert chunks[0].token_estimate == total
    assert chunks[0].token_estimate <= 100  # ≤ effective_input_budget


def test_split_chunks_multi_chunk_with_summary():
    """summary_budget=400 时每个 chunk input ≤ chunk_input_budget - 400。"""
    # 每块 123 token，10 块共 1230 token
    blocks = [_make_block(i, "あ" * 100) for i in range(10)]
    chunk_input_budget = 600
    summary_budget = 400
    effective = chunk_input_budget - summary_budget  # = 200

    chunks = split_chunks(
        blocks,
        chunk_input_budget=chunk_input_budget,
        summary_budget=summary_budget,
        token_counter=_COUNTER,
    )
    # 总输入 1230 > effective 200 → 必然多块
    assert len(chunks) > 1
    # 关键断言：每个 chunk 的 input ≤ effective_input_budget
    for chunk in chunks:
        assert chunk.token_estimate <= effective, (
            f"chunk {chunk.index} input {chunk.token_estimate} > effective {effective}"
        )
    # 所有块都被覆盖
    total_blocks = sum(len(c.blocks) for c in chunks)
    assert total_blocks == 10


def test_split_chunks_zero_budget_fallback():
    """chunk_input_budget=0 应抛 ValueError（禁止静默兜底）。

    选择抛错的理由：AGENTS.md 约定"禁止兜底"，且 budget=0 通常意味着
    用户未在设置页保存 context_size，静默回退到固定阈值会掩盖配置问题。
    """
    blocks = [_make_block(0, "こんにちは")]
    with pytest.raises(ValueError, match="chunk_input_budget=0"):
        split_chunks(
            blocks,
            chunk_input_budget=0,
            summary_budget=0,
            token_counter=_COUNTER,
        )


def test_split_chunks_negative_effective_budget_raises():
    """summary_budget >= chunk_input_budget（effective <= 0）应抛 ValueError。"""
    blocks = [_make_block(0, "こんにちは")]
    with pytest.raises(ValueError, match="effective_input_budget"):
        split_chunks(
            blocks,
            chunk_input_budget=100,
            summary_budget=100,  # effective = 0
            token_counter=_COUNTER,
        )


def test_split_chunks_boundary_1_3_4():
    """构造总输入恰好产生 1/3/4 个 chunk 的场景，验证分块数正确。

    使用 "あ" * 77 → 77 CJK = 77 token；id 3 token；JSON 20 token → 单块 100 token。
    chunk_input_budget=200, summary_budget=50, effective=150：
      - 每块 100 ≤ 150，但 2 块 200 > 150 → 每块独占一个 chunk
      - N 块 → N chunks
    """
    # --- 1 个 chunk：单块且 total ≤ effective ---
    blocks_1 = [_make_block(0, "あ" * 10)]  # 10+3+20 = 33 token
    chunks_1 = split_chunks(
        blocks_1,
        chunk_input_budget=100,  # effective = 100
        summary_budget=0,
        token_counter=_COUNTER,
    )
    assert len(chunks_1) == 1
    assert chunks_1[0].token_estimate == 33

    # --- 3 个 chunk：3 块每块 100 token，effective=150 ---
    blocks_3 = [_make_block(i, "あ" * 77) for i in range(3)]  # 每块 100 token
    # 校验单块 token 计算正确
    assert _block_tokens(0, "あ" * 77) == 100
    chunks_3 = split_chunks(
        blocks_3,
        chunk_input_budget=200,  # effective = 200 - 50 = 150
        summary_budget=50,
        token_counter=_COUNTER,
    )
    assert len(chunks_3) == 3
    for i, chunk in enumerate(chunks_3):
        assert chunk.index == i
        assert chunk.token_estimate == 100  # 每块独占

    # --- 4 个 chunk：4 块每块 100 token，effective=150 ---
    blocks_4 = [_make_block(i, "あ" * 77) for i in range(4)]
    chunks_4 = split_chunks(
        blocks_4,
        chunk_input_budget=200,
        summary_budget=50,
        token_counter=_COUNTER,
    )
    assert len(chunks_4) == 4
    for i, chunk in enumerate(chunks_4):
        assert chunk.index == i
        assert chunk.token_estimate == 100


# ============================================================
# V1.19.2：_count_block_tokens 改用 count_incremental
# ============================================================


def test_split_chunks_counter_with_overhead_no_inflation():
    """V1.19.2：counter 含 base_overhead 时，_count_block_tokens 不膨胀。

    验证改用 count_incremental 后，每个 block 不重复累加 base_overhead。
    场景：3 块每块 100 token（base_overhead=0 时），counter 改为 base_overhead=10 后
    每块仍应为 100 token（不含 overhead），分块数不变。
    """
    from manga_translator.core.chunker import _count_block_tokens

    # base_overhead=0 的 counter（与 _COUNTER 行为一致）
    counter_no_overhead = RoughEstimateCounter(base_overhead=0)
    # base_overhead=10 的 counter
    counter_with_overhead = RoughEstimateCounter(base_overhead=10)

    block = _make_block(0, "あ" * 77)  # 77 CJK + 3 id + 20 JSON = 100 token

    # 两个 counter 对同一 block 的 _count_block_tokens 应相等
    # （因为 count_incremental 不含 overhead）
    tokens_no = _count_block_tokens(block, counter_no_overhead)
    tokens_with = _count_block_tokens(block, counter_with_overhead)
    assert tokens_no == tokens_with == 100


def test_count_block_tokens_uses_incremental():
    """V1.19.2：_count_block_tokens 改用 count_incremental，不重复累加 overhead。"""
    from manga_translator.core.chunker import _count_block_tokens, JSON_OVERHEAD_TOKENS

    counter = RoughEstimateCounter(base_overhead=10)
    block = _make_block(0, "こんにちは")  # 5 CJK

    # count_incremental("blk_000_000") = ceil(11/4) = 3
    # count_incremental("こんにちは") = 5
    # JSON_OVERHEAD_TOKENS = 20
    # 合计 = 3 + 5 + 20 = 28（不含 base_overhead）
    expected = (
        counter.count_incremental("blk_000_000")
        + counter.count_incremental("こんにちは")
        + JSON_OVERHEAD_TOKENS
    )
    assert _count_block_tokens(block, counter) == expected
    # 若用 count 会是 28 + 2×10 = 48，验证未使用 count
    assert _count_block_tokens(block, counter) != (
        counter.count("blk_000_000")
        + counter.count("こんにちは")
        + JSON_OVERHEAD_TOKENS
    )
