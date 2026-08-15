"""嵌字阶段 mask 预处理与文本类型判定。

2.3.15 L3：自 pipeline/embed.py 拆分，存放 mask 加载和文本类型辅助函数。
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

from manga_translator.models.text_block import TextBlock
from manga_translator.storage.mask_store import load_mask

logger = logging.getLogger(__name__)


def _load_block_mask(
    block: TextBlock,
    leaf_folder: Path | None,
) -> np.ndarray | None:
    """V2.1.8：加载块的 mask 用于颜色提取。

    返回与原图同尺寸的 uint8 mask（0/255），mask 不存在或加载失败时返回 None。
    """
    if block.mask_path and leaf_folder is not None:
        try:
            return load_mask(leaf_folder, block.mask_path)
        except (OSError, ValueError, KeyError):
            logger.debug("加载块 %s mask 失败，回退默认颜色", block.id)
    return None


def _effective_text_type(block: TextBlock, override: str) -> str:
    """V2.3.6：解析块的生效 text_type（override 优先）。

    - override 为 dialogue / sfx 时强制返回对应类型
    - override 为 auto 时用 block.text_type；None（判定失败）/ 未知归入 sfx
    """
    if override in ("dialogue", "sfx"):
        return override
    return block.text_type or "sfx"
