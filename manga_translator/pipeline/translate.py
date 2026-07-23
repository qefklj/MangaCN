"""阶段2：Translate（翻译）。

收集待翻译块 → 分块 → 调用翻译后端翻译 → 回填译文。

待翻译块收集规则（非 force 模式）：
    - status 为 extracted/failed 的块（常规待翻译）
    - translation 为空且 status 不是完成态（translated/embedded/approved）的块
      （覆盖用户通过 Web 界面手动改状态如 reviewed 但译文仍空的场景，避免漏翻）

幂等：已 translated 的块跳过（除非 force=True）。
单块翻译失败标记 failed，不阻塞其他块。

Token 预算策略（简化版）：
    - 翻译开始时按 context_size 固定比例一次性全局计算
    - chunk_input_budget = floor(context_size * CHUNK_INPUT_BUDGET_RATIO)
    - summary_budget 固定为 SUMMARY_BUDGET（约 200 字中文摘要）
    - TokenCounter 统一使用 RoughEstimateCounter（无 AutoTokenizer 动态加载）
"""
from __future__ import annotations

import logging
import math
from datetime import datetime

from ..config import AppConfig
from ..core.budget import (
    CHUNK_INPUT_BUDGET_RATIO,
    RoughEstimateCounter,
    TokenCounterProtocol,
)
from ..core.chunker import split_chunks
from ..core.translator import TranslatorBackend, create_translator
from ..exceptions import OllamaConnectionError, PipelineCancelled, TranslationError
from ..models.project import Project, TranslationMeta
from ..models.text_block import (
    STATUS_EMBEDDED,
    STATUS_EXTRACTED,
    STATUS_FAILED,
    STATUS_TRANSLATED,
    STAGE_TRANSLATED,
)
from ..storage.project_store import save_project
from .utils import ProgressTracker

logger = logging.getLogger(__name__)

# 摘要输出 token 上限（固定值，约 200 字中文摘要）
# split_chunks 据此从 chunk_input_budget 中扣除预留，保证摘要不挤占输入空间
SUMMARY_BUDGET = 400


def translate(
    project: Project,
    ollama_url: str,
    model: str,
    context_size: int,
    translator: TranslatorBackend | None = None,
    progress: ProgressTracker | None = None,
    force: bool = False,
    *,
    config: AppConfig | None = None,
    token_counter: TokenCounterProtocol | None = None,
) -> Project:
    """对项目执行翻译阶段。

    Args:
        project: 已提取的项目
        ollama_url: Ollama 服务地址（config 为 None 时用于构造默认 Ollama 后端）
        model: LLM 模型名称（config 为 None 时用于构造默认 Ollama 后端）
        context_size: LLM 上下文窗口大小（tokens），用于按固定比例计算
            chunk_input_budget
        translator: 已构造的翻译后端（None 则内部新建）
        progress: 进度追踪器
        force: True 则重新翻译所有块（包括已 translated）
        config: 应用配置。提供时通过 ``create_translator(config)`` 创建后端；
            为 None 时回退到 ollama_url/model/context_size 构造 Ollama 后端，
            保持旧调用方向后兼容。
        token_counter: token 计数器（None 时默认使用 ``RoughEstimateCounter``）。

    Returns:
        更新后的 Project
    """
    # 收集待翻译块
    if force:
        pending = [
            b for b in project.all_blocks()
            if b.status in (STATUS_EXTRACTED, STATUS_FAILED, STATUS_TRANSLATED)
        ]
        # 重置状态
        for b in pending:
            b.status = STATUS_EXTRACTED
            b.error = None
            b.translation = None
            b.chunk_id = None
    else:
        # 收集待翻译块：
        # - extracted/failed：常规待翻译
        # - translation 为空且状态非完成态（translated/embedded/approved）：
        #   覆盖用户通过 Web 界面手动改状态（如 reviewed）但译文仍空的场景，
        #   避免该块被跳过导致漏翻
        pending = [
            b for b in project.all_blocks()
            if b.status in (STATUS_EXTRACTED, STATUS_FAILED)
            or (
                not b.translation
                and b.status not in (STATUS_TRANSLATED, STATUS_EMBEDDED, "approved")
            )
        ]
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

    # ---- 一次性全局计算 token 预算（固定比例）----
    counter = token_counter if token_counter is not None else RoughEstimateCounter()
    chunk_input_budget = math.floor(context_size * CHUNK_INPUT_BUDGET_RATIO)
    summary_budget = SUMMARY_BUDGET

    logger.info(
        "翻译预算：chunk_input_budget=%d, summary_budget=%d (context_size=%d)",
        chunk_input_budget, summary_budget, context_size,
    )

    # ---- 健康检查 ----
    owns_translator = translator is None
    if translator is None:
        if config is None:
            config = AppConfig(
                ollama_url=ollama_url,
                ollama_model=model,
                context_size=context_size,
            )
        translator = create_translator(config, token_counter=counter)
    try:
        if not translator.health_check():
            if config is not None and config.translator_backend != "ollama":
                raise TranslationError(
                    f"无法连接 {config.translator_backend} API。请检查网络与 API Key 配置。"
                )
            raise OllamaConnectionError(
                f"无法连接 Ollama 服务 {ollama_url}。请确认 Ollama 已启动（ollama serve）。"
            )

        # 分块（新签名：chunk_input_budget, summary_budget, token_counter）
        chunks = split_chunks(pending, chunk_input_budget, summary_budget, counter)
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
            logger.info(
                "翻译分块 %d/%d（%d 块，约 %d tokens）",
                chunk.index + 1, len(chunks), len(chunk.blocks), chunk.token_estimate,
            )
            try:
                translations = translator.translate_batch(
                    chunk, previous_summary=previous_summary
                )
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

            # 生成前文摘要供下一块使用（仅多块场景，单块无需摘要）
            if summary_budget > 0 and chunk.index < len(chunks) - 1:
                try:
                    previous_summary = translator.summarize(
                        chunk, translations, summary_budget=summary_budget
                    )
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
        # S2-4：translate.py 保留 try/finally 而非 with 语法，因 translator 可能
        # 由外部传入（owns_translator=False），此时由调用方负责关闭，
        # with 语法会无条件调用 __exit__ 导致外部 translator 被提前关闭。
        if owns_translator:
            translator.close()
