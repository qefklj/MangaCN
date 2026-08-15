"""单块翻译与翻译后端连通性测试。

从 ``web/routes/blocks.py`` 与 ``web/routes/config.py`` 迁出（L2）。

Usage:
    from ..services.translation_service import translate_single_block
    result = translate_single_block(project, block_id, config)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from ...config import load_config
from ...core.chunker import Chunk
from ...core.translator import create_translator
from ...exceptions import ConfigError, TranslationError
from ...models.text_block import STATUS_TRANSLATED
from ...storage.project_store import save_project

logger = logging.getLogger(__name__)


@dataclass
class TranslationResult:
    """单块翻译结果。"""
    block_id: str
    translation: str
    success: bool


def translate_single_block(
    project,
    block_id: str,
    leaf_path,
    *,
    request=None,
) -> TranslationResult:
    """对指定块重新执行翻译。

    - 使用当前配置的翻译后端翻译该块的 text
    - 更新 block.translation 为新译文，status 置为 translated
    - 返回 TranslationResult

    Raises:
        ConfigError: 配置错误
        TranslationError: 翻译失败
    """
    block = project.block_by_id(block_id)
    config = load_config()

    # S2-4：统一 with 语法，自动调用 __exit__ → close()，无需 finally
    with create_translator(config) as translator:
        chunk = Chunk(index=0, blocks=[block])
        # V1.19.0：单块重翻译恒定关闭思考模式，使用 2 分钟超时
        translations = translator.translate_batch(chunk, think_mode=False)

    if block.id not in translations:
        raise TranslationError("翻译后端未返回该块译文")

    translation = translations[block.id]
    project.update_block(
        block_id,
        translation=translation,
        status=STATUS_TRANSLATED,
    )
    save_project(project, leaf_path, root_path=getattr(request.app.state, "root", None) if request else None)

    return TranslationResult(block_id=block_id, translation=translation, success=True)