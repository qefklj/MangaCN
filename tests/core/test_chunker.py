"""测试翻译分块策略。"""
from __future__ import annotations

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
    chunks = split_chunks(blocks, context_size=4096)
    assert len(chunks) == 1
    assert chunks[0].index == 0
    assert len(chunks[0].blocks) == 1


def test_split_chunks_empty():
    assert split_chunks([], 4096) == []


def test_split_chunks_multiple_when_exceeds():
    """总文本超出上下文时应切分多块。"""
    # 每块约 100 字符，10 块共 1000 字符
    # context_size=200 → effective ~ 200-450 = 负数 → 取 max(512, ...) = 512
    # 单块阈值 0.8 * 512 = 409；多块阈值 0.6 * 512 = 307
    # 10 块 × 100 字符 = 1000 token > 409 → 多块
    blocks = [_make_block(i, "あ" * 100) for i in range(10)]
    chunks = split_chunks(blocks, context_size=200)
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
    chunks = split_chunks(blocks, context_size=100)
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
