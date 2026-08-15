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
    """一个翻译分块。

    V1.19.2：新增 ``image_index`` / ``sub_index`` 字段用于按图切分时的显示标签。
    ``chunk_label`` 属性返回 ``"1a"`` / ``"2b"`` 等格式，仅用于日志和 UI 显示，
    不入 project.json（``block.chunk_id`` 仍存 int 全局递增）。
    """

    index: int
    blocks: list[TextBlock] = field(default_factory=list)
    token_estimate: int = 0
    # V1.19.2：按图切分时的图片序号（从 1 开始）；by_block 模式下为 None
    image_index: int | None = None
    # V1.19.2：同图内的 sub_chunk 序号（"a", "b", "c", ...）；by_block 模式下为 None
    sub_index: str | None = None

    @property
    def block_ids(self) -> list[str]:
        return [b.id for b in self.blocks]

    @property
    def chunk_label(self) -> str:
        """V1.19.2：显示用标签，如 ``"1a"`` / ``"2b"``。

        - ``by_image`` 模式且 ``image_index`` / ``sub_index`` 均非 None：返回 ``f"{image_index}{sub_index}"``
        - ``by_block`` 模式或字段为 None：返回 ``str(self.index)``（如 ``"0"``）
        """
        if self.image_index is not None and self.sub_index is not None:
            return f"{self.image_index}{self.sub_index}"
        return str(self.index)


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
        ``counter.count_incremental(block.id) + counter.count_incremental(block.text) + JSON_OVERHEAD_TOKENS``。

    V1.19.2：改用 ``count_incremental``，避免 counter 含 ``base_overhead`` 时
    每个 block 累加 2×overhead（id + text 各加一次），导致整块 token 膨胀。
    """
    return (
        counter.count_incremental(block.id)
        + counter.count_incremental(block.text)
        + JSON_OVERHEAD_TOKENS
    )


def split_chunks(
    blocks: list[TextBlock],
    chunk_input_budget: int,
    summary_budget: int,
    token_counter: TokenCounterProtocol,
    *,
    chunk_strategy: str = "by_block",
) -> list[Chunk]:
    """将文字块列表切分为翻译分块（基于动态预算）。

    Args:
        blocks: 待切分的文字块列表，按图片顺序排列。
        chunk_input_budget: 单 chunk 输入 token 上限（由 budget 模块计算）。
        summary_budget: 前文摘要预留 token 数（从 ``chunk_input_budget`` 中扣除）。
        token_counter: token 计数器（实现 ``TokenCounterProtocol``），
            用于实测每个块的 token 数（block.id + block.text + JSON 包装开销）。
        chunk_strategy: V1.19.2 分块策略，默认 ``"by_block"``（向后兼容）。
            - ``"by_block"``：纯按 token 贪心切（现状行为）
            - ``"by_image"``：按图切，单图超预算时内部退化为按 block 切

    Returns:
        ``Chunk`` 列表，按图片顺序排列，索引从 0 开始。

    Raises:
        ValueError: 当 ``chunk_input_budget <= 0`` 时抛出，提示用户在设置页
            保存 context_size 触发预算重算；当 ``effective_input_budget <= 0``
            （即 ``summary_budget >= chunk_input_budget``）时也抛出；
            当 ``chunk_strategy`` 不是合法值时抛出。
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

    # V1.19.2：策略分发
    if chunk_strategy not in ("by_block", "by_image"):
        raise ValueError(
            f"chunk_strategy 必须是 'by_block' 或 'by_image'，当前: {chunk_strategy}"
        )

    total_tokens = sum(_count_block_tokens(b, token_counter) for b in blocks)
    logger.info(
        "分块：策略 %s，总 token %d，chunk_input_budget %d，summary_budget %d，effective %d",
        chunk_strategy, total_tokens, chunk_input_budget, summary_budget, effective_input_budget,
    )

    # 单块即可容纳（两种策略共用快速路径）
    if total_tokens <= effective_input_budget:
        # by_image 模式下仍需设置 image_index / sub_index
        if chunk_strategy == "by_image":
            return [_build_single_chunk_by_image(blocks, token_counter, total_tokens)]
        return [Chunk(index=0, blocks=list(blocks), token_estimate=total_tokens)]

    # V1.19.2：按策略分发多块切分逻辑
    if chunk_strategy == "by_image":
        chunks = _split_by_image(blocks, effective_input_budget, token_counter)
    else:
        chunks = _split_by_block(blocks, effective_input_budget, token_counter)

    logger.info("切分为 %d 块（策略 %s）", len(chunks), chunk_strategy)
    return chunks


def _split_by_block(
    blocks: list[TextBlock],
    effective_input_budget: int,
    token_counter: TokenCounterProtocol,
) -> list[Chunk]:
    """按 block 贪心切分（现状行为，``by_block`` 策略）。

    V1.19.2：从 ``split_chunks`` 抽取为独立函数，``image_index`` / ``sub_index`` 均为 None。
    """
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

    return chunks


def _build_single_chunk_by_image(
    blocks: list[TextBlock],
    token_counter: TokenCounterProtocol,
    total_tokens: int,
) -> Chunk:
    """构造单 chunk 的 by_image 快速路径。

    V1.19.2：所有 block 在同一 chunk（快速路径已保证），可能跨多图。
    image_index 为首块所属图片序号，sub_index 为 "a"（单图单块）。
    """
    # 所有 block 在同一 chunk（可能跨多图），取首块 image_path 计算图片序号
    image_paths = _get_sorted_image_paths(blocks)
    image_idx = image_paths.index(blocks[0].image_path) + 1
    return Chunk(
        index=0,
        blocks=list(blocks),
        token_estimate=total_tokens,
        image_index=image_idx,
        sub_index="a",
    )


def _get_sorted_image_paths(blocks: list[TextBlock]) -> list[str]:
    """V1.19.2：提取 blocks 中所有 image_path 的唯一排序列表。

    用于将 image_path 映射为图片序号（从 1 开始）。
    排序保持稳定（按首次出现顺序），避免不同 OS 的字母序差异。
    """
    seen: list[str] = []
    seen_set: set[str] = set()
    for b in blocks:
        if b.image_path not in seen_set:
            seen.append(b.image_path)
            seen_set.add(b.image_path)
    return seen


def _split_by_image(
    blocks: list[TextBlock],
    effective_input_budget: int,
    token_counter: TokenCounterProtocol,
) -> list[Chunk]:
    """按图切分（``by_image`` 策略）。

    V1.19.2 算法：
        1. 按 image_path 分组，保持图片出现顺序
        2. 累加图的 token，加下一张图后超预算则在下一张图前切分
        3. 单张图超预算时，内部按 block 贪心切（复用 _split_by_block 逻辑）
        4. 每个 chunk 设置 image_index 和 sub_index

    Args:
        blocks: 所有待切分块（已按图片顺序排列）。
        effective_input_budget: 单 chunk 输入 token 上限。
        token_counter: token 计数器。

    Returns:
        ``Chunk`` 列表，索引从 0 开始全局递增。
    """
    image_paths = _get_sorted_image_paths(blocks)
    # 按 image_path 分组
    image_to_blocks: dict[str, list[TextBlock]] = {p: [] for p in image_paths}
    for b in blocks:
        image_to_blocks[b.image_path].append(b)

    chunks: list[Chunk] = []
    current_image_blocks: list[TextBlock] = []
    current_tokens = 0
    current_image_idx = 0  # 当前 chunk 起始图在 image_paths 中的索引

    for img_idx, img_path in enumerate(image_paths):
        img_blocks = image_to_blocks[img_path]
        img_tokens = sum(_count_block_tokens(b, token_counter) for b in img_blocks)

        # 判断加这张图后是否超预算
        if current_image_blocks and current_tokens + img_tokens > effective_input_budget:
            # 切分点：当前图前
            _emit_image_chunks(
                chunks, current_image_blocks, current_image_idx, image_paths,
                effective_input_budget, token_counter,
            )
            current_image_blocks = []
            current_tokens = 0
            current_image_idx = img_idx

        current_image_blocks.extend(img_blocks)
        current_tokens += img_tokens

    if current_image_blocks:
        _emit_image_chunks(
            chunks, current_image_blocks, current_image_idx, image_paths,
            effective_input_budget, token_counter,
        )

    return chunks


def _emit_image_chunks(
    chunks: list[Chunk],
    image_blocks: list[TextBlock],
    start_image_idx: int,
    image_paths: list[str],
    effective_input_budget: int,
    token_counter: TokenCounterProtocol,
) -> None:
    """V1.19.2：将一组图的 blocks 切分为 chunk 并追加到 chunks 列表。

    若这组图的总 token ≤ 预算，作为单个 chunk（sub_index="a"）。
    若超预算（单图退化场景），内部按 block 贪心切，sub_index 为 "a", "b", "c", ...。

    Args:
        chunks: 全局 chunks 列表，本函数追加新 chunk 到此列表。
        image_blocks: 这组图的所有 blocks。
        start_image_idx: 这组图的首图在 image_paths 中的索引（0-based）。
        image_paths: 全局图片路径排序列表。
        effective_input_budget: 单 chunk 输入 token 上限。
        token_counter: token 计数器。
    """
    total_tokens = sum(_count_block_tokens(b, token_counter) for b in image_blocks)

    if total_tokens <= effective_input_budget:
        # 单图单块（这组图可能跨多图，但总 token 不超预算，作为单 chunk）
        # image_index 用首图序号（从 1 开始）
        chunks.append(Chunk(
            index=len(chunks),
            blocks=list(image_blocks),
            token_estimate=total_tokens,
            image_index=start_image_idx + 1,
            sub_index="a",
        ))
        return

    # 单图超预算退化：按 block 贪心切
    # sub_chunk 的 sub_index 为 "a", "b", "c", ...
    sub_chunks = _split_by_block(image_blocks, effective_input_budget, token_counter)
    for i, sub in enumerate(sub_chunks):
        sub_letter = chr(ord("a") + i)
        chunks.append(Chunk(
            index=len(chunks),
            blocks=sub.blocks,
            token_estimate=sub.token_estimate,
            image_index=start_image_idx + 1,
            sub_index=sub_letter,
        ))
