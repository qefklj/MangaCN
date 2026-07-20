"""翻译分块策略：将所有文字块按上下文窗口大小切分。

策略：
    1. 估算总 token 数（日中字符 ≈ 1 token，简单近似）
    2. 若全部 ≤ context_size 的 80% → 单块翻译
    3. 否则按图片顺序贪心分块，每块 ≤ context_size 的 60%
       （留 40% 给 prompt 模板 + 前文摘要 + 输出）

前文摘要由 translator 在每块翻译后生成，传给下一块作为上下文。
本模块只负责切分，不负责摘要生成。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from ..models.text_block import TextBlock

logger = logging.getLogger(__name__)

# 单块最多使用上下文窗口的比例（留余量给 prompt/摘要/输出）
SINGLE_CHUNK_RATIO = 0.8
MULTI_CHUNK_RATIO = 0.6

# 摘要预留 token 数（前文摘要约 200 字）
SUMMARY_RESERVE_TOKENS = 250

# prompt 模板固定开销（粗估）
PROMPT_OVERHEAD_TOKENS = 200


@dataclass
class Chunk:
    """一个翻译分块。"""

    index: int
    blocks: list[TextBlock] = field(default_factory=list)
    token_estimate: int = 0

    @property
    def block_ids(self) -> list[str]:
        return [b.id for b in self.blocks]


def estimate_tokens(text: str) -> int:
    """估算文本 token 数。

    日中字符 ≈ 1 token，ASCII 字符 ≈ 0.25 token（4 字符 1 token）。
    这是粗略近似，避免引入 tiktoken 依赖；后续可替换为精确 tokenizer。
    """
    if not text:
        return 0
    cjk_count = sum(1 for c in text if ord(c) > 0x2E80)  # CJK 范围粗判
    ascii_count = len(text) - cjk_count
    return cjk_count + ascii_count // 4


def estimate_blocks_tokens(blocks: list[TextBlock]) -> int:
    """估算所有块的原文 token 总数（含每块 JSON 包装开销）。"""
    total = 0
    for b in blocks:
        # 每块在 prompt 中以 {"id": "...", "text": "..."} 形式存在
        total += estimate_tokens(b.id) + estimate_tokens(b.text) + 20  # 20 为 JSON 结构开销
    return total


def split_chunks(
    blocks: list[TextBlock],
    context_size: int,
) -> list[Chunk]:
    """将文字块列表切分为翻译分块。

    context_size 为 LLM 上下文窗口大小（tokens）。
    返回的 Chunk 列表按图片顺序排列，索引从 0 开始。
    """
    if not blocks:
        return []

    effective_context = max(512, context_size - PROMPT_OVERHEAD_TOKENS - SUMMARY_RESERVE_TOKENS)
    single_limit = int(effective_context * SINGLE_CHUNK_RATIO)
    multi_limit = int(effective_context * MULTI_CHUNK_RATIO)

    total_tokens = estimate_blocks_tokens(blocks)
    logger.info(
        "分块：总 token 估算 %d，上下文窗口 %d，单块阈值 %d，多块阈值 %d",
        total_tokens, context_size, single_limit, multi_limit,
    )

    # 单块即可容纳
    if total_tokens <= single_limit:
        return [Chunk(index=0, blocks=list(blocks), token_estimate=total_tokens)]

    # 多块切分：贪心按顺序累加，超过 multi_limit 即开新块
    chunks: list[Chunk] = []
    current_blocks: list[TextBlock] = []
    current_tokens = 0

    for block in blocks:
        block_tokens = estimate_tokens(block.id) + estimate_tokens(block.text) + 20
        if current_blocks and current_tokens + block_tokens > multi_limit:
            chunks.append(Chunk(
                index=len(chunks),
                blocks=current_blocks,
                token_estimate=current_tokens,
            ))
            current_blocks = []
            current_tokens = 0
        current_blocks.append(block)
        current_tokens += block_tokens

    if current_blocks:
        chunks.append(Chunk(
            index=len(chunks),
            blocks=current_blocks,
            token_estimate=current_tokens,
        ))

    logger.info("切分为 %d 块", len(chunks))
    return chunks
