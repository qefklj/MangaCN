"""阶段2：Translate（翻译）。

收集所有 extracted/failed 块 → 分块 → 调用 Ollama 翻译 → 回填译文。
幂等：已 translated 的块跳过（除非 force=True）。
单块翻译失败标记 failed，不阻塞其他块。
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from ..core.chunker import split_chunks
from ..core.translator import Translator
from ..exceptions import OllamaConnectionError, PipelineCancelled, TranslationError
from ..models.project import Project, TranslationMeta
from ..models.text_block import STATUS_EXTRACTED, STATUS_FAILED, STATUS_TRANSLATED, STAGE_TRANSLATED
from ..storage.project_store import save_project
from .utils import ProgressTracker

logger = logging.getLogger(__name__)


def translate(
    project: Project,
    ollama_url: str,
    model: str,
    context_size: int,
    translator: Translator | None = None,
    progress: ProgressTracker | None = None,
    force: bool = False,
) -> Project:
    """对项目执行翻译阶段。

    Args:
        project: 已提取的项目
        ollama_url: Ollama 服务地址
        model: 模型名称
        context_size: LLM 上下文窗口大小（tokens）
        translator: 已构造的翻译器（None 则内部新建）
        progress: 进度追踪器
        force: True 则重新翻译所有块（包括已 translated）

    Returns:
        更新后的 Project
    """
    # 收集待翻译块
    if force:
        pending = [b for b in project.all_blocks() if b.status in (STATUS_EXTRACTED, STATUS_FAILED, STATUS_TRANSLATED)]
        # 重置状态
        for b in pending:
            b.status = STATUS_EXTRACTED
            b.error = None
            b.translation = None
            b.chunk_id = None
    else:
        pending = [b for b in project.all_blocks() if b.status in (STATUS_EXTRACTED, STATUS_FAILED)]
        # 重置 failed 块以重试
        for b in pending:
            if b.status == STATUS_FAILED:
                b.status = STATUS_EXTRACTED
                b.error = None

    if not pending:
        logger.info("无待翻译块，跳过翻译阶段")
        project.stage = STAGE_TRANSLATED
        save_project(project)
        return project

    # 健康检查
    owns_translator = translator is None
    translator = translator or Translator(ollama_url=ollama_url, model=model)
    try:
        if not translator.health_check():
            raise OllamaConnectionError(
                f"无法连接 Ollama 服务 {ollama_url}。请确认 Ollama 已启动（ollama serve）。"
            )

        # 分块
        chunks = split_chunks(pending, context_size)
        if progress:
            progress.update(0, len(chunks), "开始翻译", stage="translate")

        # 标记块所属 chunk
        for chunk in chunks:
            for block in chunk.blocks:
                block.chunk_id = chunk.index

        previous_summary = ""
        translated_count = 0
        total_blocks = sum(len(c.blocks) for c in chunks)

        for chunk in chunks:
            if progress and progress.is_cancelled:
                raise PipelineCancelled("用户中止")
            logger.info("翻译分块 %d/%d（%d 块，约 %d tokens）",
                        chunk.index + 1, len(chunks), len(chunk.blocks), chunk.token_estimate)
            try:
                translations = translator.translate_batch(chunk, previous_summary=previous_summary)
            except (TranslationError, OllamaConnectionError) as e:
                logger.error("分块 %d 翻译失败: %s", chunk.index, e)
                # 整块失败：标记所有块为 failed
                for block in chunk.blocks:
                    block.status = STATUS_FAILED
                    block.error = str(e)
                continue

            # 回填译文
            for block in chunk.blocks:
                if block.id in translations:
                    block.translation = translations[block.id]
                    block.status = STATUS_TRANSLATED
                    block.error = None
                    translated_count += 1
                else:
                    block.status = STATUS_FAILED
                    block.error = "译文未在 LLM 返回中找到"

            # 生成前文摘要供下一块使用
            if chunk.index < len(chunks) - 1:
                try:
                    previous_summary = translator.summarize(chunk, translations)
                    logger.debug("分块 %d 摘要: %s", chunk.index, previous_summary[:100])
                except TranslationError as e:
                    logger.warning("分块 %d 摘要失败（不影响翻译）: %s", chunk.index, e)
                    # 摘要失败不致命，下一块用空摘要继续
                    previous_summary = ""

            if progress:
                progress.increment(f"已翻译 {translated_count}/{total_blocks} 块")

        # 更新项目元信息
        project.translation_meta = TranslationMeta(
            ollama_url=ollama_url,
            model=model,
            context_size=context_size,
            chunk_count=len(chunks),
            translated_at=datetime.now().isoformat(timespec="seconds"),
        )
        project.stage = STAGE_TRANSLATED
        save_project(project)
        if progress:
            progress.update(len(chunks), len(chunks), "翻译完成", stage="translate")

        logger.info("翻译完成：%d/%d 块成功", translated_count, total_blocks)
        return project
    finally:
        if owns_translator:
            translator.close()
