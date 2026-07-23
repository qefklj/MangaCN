"""翻译分块策略：将所有文字块按动态预算切分。

策略：
    1. 使用注入的 ``TokenCounterProtocol`` 实测每个块的 token 数
    2. ``effective_input_budget = chunk_input_budget - summary_budget``
    3. 贪心分块：每块 input ≤ ``effective_input_budget``
    4. 若 ``chunk_input_budget <= 0`` 抛 ``ValueError``（提示用户在设置页保存 context_size 触发预算重算）

预算计算（``chunk_input_budget`` / ``summary_budget``）由 ``budget`` 模块负责，
本模块只负责按预算切分，不负责摘要生成。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from ..models.text_block import TextBlock
from .budget import TokenCounterProtocol

logger = logging.getLogger(__name__)

# 每块在 prompt 中以 {"id": "...", "text": "..."} 形式存在的 JSON 结构开销（粗估）
JSON_OVERHEAD_TOKENS = 20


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
    """估算文本 token 数（粗略近似，无外部依赖）。

    日中字符 ≈ 1 token，ASCII 字符 ≈ 0.25 token（4 字符 1 token，向下取整）。
    这是粗略近似，避免引入 tiktoken 依赖。

    保留作为公共工具函数；新代码应优先使用 ``budget.RoughEstimateCounter``
    或注入的 ``TokenCounterProtocol`` 进行实测。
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
        total += estimate_tokens(b.id) + estimate_tokens(b.text) + JSON_OVERHEAD_TOKENS
    return total


def _count_block_tokens(block: TextBlock, counter: TokenCounterProtocol) -> int:
    """使用注入的计数器实测单个块的 token 数（含 JSON 包装开销）。

    Args:
        block: 待计数的文字块。
        counter: 实现 ``TokenCounterProtocol`` 的计数器。

    Returns:
        ``counter.count(block.id) + counter.count(block.text) + JSON_OVERHEAD_TOKENS``。
    """
    return counter.count(block.id) + counter.count(block.text) + JSON_OVERHEAD_TOKENS


def split_chunks(
    blocks: list[TextBlock],
    chunk_input_budget: int,
    summary_budget: int,
    token_counter: TokenCounterProtocol,
) -> list[Chunk]:
    """将文字块列表切分为翻译分块（基于动态预算）。

    Args:
        blocks: 待切分的文字块列表，按图片顺序排列。
        chunk_input_budget: 单 chunk 输入 token 上限（由 budget 模块计算）。
        summary_budget: 前文摘要预留 token 数（从 ``chunk_input_budget`` 中扣除）。
        token_counter: token 计数器（实现 ``TokenCounterProtocol``），
            用于实测每个块的 token 数（block.id + block.text + JSON 包装开销）。

    Returns:
        ``Chunk`` 列表，按图片顺序排列，索引从 0 开始。

    Raises:
        ValueError: 当 ``chunk_input_budget <= 0`` 时抛出，提示用户在设置页
            保存 context_size 触发预算重算；当 ``effective_input_budget <= 0``
            （即 ``summary_budget >= chunk_input_budget``）时也抛出。
    """
    if not blocks:
        return []

    if chunk_input_budget <= 0:
        # 旧配置或未触发预算计算：直接抛错，避免静默回退到错误行为
        raise ValueError(
            "chunk_input_budget=0，请在设置页保存 context_size 触发预算重算"
        )

    effective_input_budget = chunk_input_budget - summary_budget
    if effective_input_budget <= 0:
        raise ValueError(
            f"effective_input_budget={effective_input_budget} <= 0 "
            f"(chunk_input_budget={chunk_input_budget}, "
            f"summary_budget={summary_budget})，请增大 context_size 或减小摘要预留"
        )

    total_tokens = sum(_count_block_tokens(b, token_counter) for b in blocks)
    logger.info(
        "分块：总 token %d，chunk_input_budget %d，summary_budget %d，effective %d",
        total_tokens, chunk_input_budget, summary_budget, effective_input_budget,
    )

    # 单块即可容纳
    if total_tokens <= effective_input_budget:
        return [Chunk(index=0, blocks=list(blocks), token_estimate=total_tokens)]

    # 多块切分：贪心按顺序累加，超过 effective_input_budget 即开新块
    chunks: list[Chunk] = []
    current_blocks: list[TextBlock] = []
    current_tokens = 0

    for block in blocks:
        block_tokens = _count_block_tokens(block, token_counter)
        if current_blocks and current_tokens + block_tokens > effective_input_budget:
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
