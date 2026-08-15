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
    - V1.19.2：summary_budget 改为带上下限线性公式
      summary_budget = clamp(floor(context_size × ratio), min, max)
      三参数从 AppConfig 读取，config is None 时用默认值（ratio=0.05, min=200, max=800）
    - TokenCounter 统一使用 RoughEstimateCounter（无 AutoTokenizer 动态加载）
"""
from __future__ import annotations

import logging
import math
from datetime import datetime
from pathlib import Path

from ..config import AppConfig
from ..core.budget import (
    CHUNK_INPUT_BUDGET_RATIO,
    RoughEstimateCounter,
    TokenCounterProtocol,
)
# V1.19.2：自适应 token 计数学习
# 2.3.15 L4：通过 TokenStatsLearner + SQLiteTokenStatsRepository 注入
from ..core.token_stats import TokenStatsLearner, load_token_stats
from ..storage.token_stats_store import SQLiteTokenStatsRepository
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
# V1.19.2：chunk 摘要持久化（B5）
from ..storage.chunk_summary_store import ChunkSummaryRecord, ChunkSummaryStore
# V1.19.2：翻译中断与崩溃检测（B8）
from ..storage.translate_state_store import TranslateStateStore
from .utils import ProgressTracker

logger = logging.getLogger(__name__)


def _create_adaptive_counter(config: AppConfig) -> TokenCounterProtocol:
    """V1.19.2：从 token_stats 数据库读取学习后的系数构造 counter。

    Args:
        config: 应用配置，用于读取 ollama_model。

    Returns:
        含学习系数的 ``RoughEstimateCounter``；无学习记录时返回默认 counter。
    """
    model = config.ollama_model
    repo = SQLiteTokenStatsRepository()
    stats = load_token_stats(model, repo=repo)
    if stats is None:
        logger.info("model %s 无 token 学习记录，使用默认 counter", model)
        return RoughEstimateCounter()
    logger.info(
        "model %s 使用学习后的 counter：cjk_ratio=%.3f, ascii_ratio=%.3f, base_overhead=%d",
        model, stats.cjk_ratio, stats.ascii_ratio, stats.base_overhead,
    )
    return RoughEstimateCounter(
        cjk_ratio=stats.cjk_ratio,
        ascii_ratio=stats.ascii_ratio,
        base_overhead=stats.base_overhead,
    )


def _learn_token_stats_async(project: Project, config: AppConfig) -> None:
    """V1.19.2：翻译完成后同步学习 token 统计（命名为 _async 表语义，实际同步执行）。

    学习失败不致命，仅记日志。

    Args:
        project: 已翻译的项目，用于提取全量 block 文本。
        config: 应用配置，用于读取 ollama_url / ollama_model。
    """
    texts = [b.text for b in project.all_blocks() if b.text]
    if not texts:
        logger.info("无文本可学习，跳过 token 统计更新")
        return

    repo = SQLiteTokenStatsRepository()
    learner = TokenStatsLearner(repo=repo)
    try:
        learner.learn(
            ollama_url=config.ollama_url,
            model=config.ollama_model,
            texts=texts,
            timeout=30.0,
        )
    except (OSError, ValueError) as e:
        # 学习失败不致命，仅记日志
        logger.warning("token 统计学习失败（不影响翻译结果）: %s", e)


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
    # V1.19.2：counter 构造优先级
    # 1. 外部注入的 token_counter（最高优先级，测试用）
    # 2. enable_adaptive_token_counting 开启时，从 token_stats.json 读取学习后的系数构造 counter
    # 3. 默认 RoughEstimateCounter（向后兼容）
    if token_counter is not None:
        counter = token_counter
    elif config is not None and config.enable_adaptive_token_counting:
        counter = _create_adaptive_counter(config)
    else:
        counter = RoughEstimateCounter()
    chunk_input_budget = math.floor(context_size * CHUNK_INPUT_BUDGET_RATIO)
    # V1.19.2：summary_budget 改为带上下限的线性公式
    # summary_budget = clamp(floor(context_size × ratio), min, max)
    # config is None 时用默认值（ratio=0.05, min=200, max=800），向后兼容旧调用方
    if config is not None:
        ratio = config.summary_budget_ratio
        sb_min = config.summary_budget_min
        sb_max = config.summary_budget_max
        # V1.19.2：从 config 读取分块策略
        chunk_strategy = config.chunk_strategy
    else:
        # 默认值与 AppConfig 字段默认值保持一致，避免行为分裂
        # 注意：config is None 时用 "by_block"（保持旧测试向后兼容，
        # 旧测试不断言 chunk_strategy，但默认 "by_image" 会改变分块数）
        ratio = 0.05
        sb_min = 200
        sb_max = 800
        chunk_strategy = "by_block"
    summary_budget = max(
        sb_min,
        min(sb_max, math.floor(context_size * ratio)),
    )

    logger.info(
        "翻译预算：chunk_input_budget=%d, summary_budget=%d (context_size=%d, ratio=%.2f, min=%d, max=%d), chunk_strategy=%s",
        chunk_input_budget, summary_budget, context_size, ratio, sb_min, sb_max, chunk_strategy,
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
    # V1.19.2：chunk 摘要持久化（B5）
    # summary_store 在 try 块内分块后创建，此处初始化为 None 供 except 判空
    summary_store: ChunkSummaryStore | None = None
    # V1.19.2：翻译中断与崩溃检测（B8）
    # state_store 在 try 块内 mark_start，finally 块中 clear（兜底非崩溃异常）
    state_store = TranslateStateStore(Path(project.root_path))
    try:
        # V1.19.2：标记翻译开始，创建 marker + snapshot（B8）
        # 在健康检查前调用，确保健康检查失败时 finally 块能清除 marker
        state_store.mark_start(pending)
        if not translator.health_check():
            if config is not None and config.translator_backend != "ollama":
                raise TranslationError(
                    f"无法连接 {config.translator_backend} API。请检查网络与 API Key 配置。"
                )
            raise OllamaConnectionError(
                f"无法连接 Ollama 服务 {ollama_url}。请确认 Ollama 已启动（ollama serve）。"
            )

        # 分块（新签名：chunk_input_budget, summary_budget, token_counter, chunk_strategy）
        # V1.19.2：chunk_strategy 从 config 读取，默认 "by_block"（向后兼容）
        chunks = split_chunks(
            pending, chunk_input_budget, summary_budget, counter,
            chunk_strategy=chunk_strategy,
        )

        # V1.19.2：chunk 摘要持久化（B5）
        # 健康检查通过 + 分块成功后才创建 store 并清除旧摘要，
        # 避免健康检查失败时误删上次成功翻译的摘要（供 B6 整图重翻使用）
        summary_store = ChunkSummaryStore(Path(project.root_path))
        summary_store.clear()
        summary_records: list[ChunkSummaryRecord] = []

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
            # V1.19.2：日志使用 chunk_label（by_image 模式显示 "1a"/"2b"，by_block 显示索引）
            logger.info(
                "翻译分块 %s (%d/%d)（%d 块，约 %d tokens）",
                chunk.chunk_label, chunk.index + 1, len(chunks),
                len(chunk.blocks), chunk.token_estimate,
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
            # V1.19.2：chunk_summary 记录当前 chunk 的摘要（可能为空，用于 B5 持久化）
            chunk_summary = ""
            if summary_budget > 0 and chunk.index < len(chunks) - 1:
                try:
                    chunk_summary = translator.summarize(
                        chunk, translations, summary_budget=summary_budget
                    )
                    previous_summary = chunk_summary
                    logger.debug("分块 %d 摘要: %s", chunk.index, previous_summary[:100])
                except TranslationError as e:
                    logger.warning("分块 %d 摘要失败（不影响翻译）: %s", chunk.index, e)
                    # 摘要失败不致命，下一块用空摘要继续
                    previous_summary = ""

            # V1.19.2：持久化 chunk 摘要（B5）
            # 每个 chunk 翻译完 + 摘要生成后立即持久化，
            # 中断时由 except PipelineCancelled 清除（避免残留半成品）
            summary_records.append(ChunkSummaryRecord(
                chunk_index=chunk.index,
                chunk_label=chunk.chunk_label,
                image_paths=list({b.image_path for b in chunk.blocks}),
                block_ids=chunk.block_ids,
                summary=chunk_summary,
                generated_at=datetime.now().isoformat(timespec="seconds"),
            ))
            summary_store.save(summary_records, model=model)

            if progress:
                progress.increment(f"已翻译 {translated_count}/{total_blocks} 块")

        # 更新项目元信息
        project.translation_meta = TranslationMeta(
            ollama_url=ollama_url,
            model=model,
            context_size=context_size,
            chunk_count=len(chunks),
            translated_at=datetime.now().isoformat(timespec="seconds"),
            # V1.19.2：记录本次翻译使用的分块策略（B5）
            last_chunk_strategy=chunk_strategy,
        )
        project.stage = STAGE_TRANSLATED
        # V2.0.7：计算翻译阶段统计并写入 stage_stats
        from ..models.project import compute_translate_stats
        project.stage_stats["translate"] = compute_translate_stats(project)
        save_project(project)
        if progress:
            progress.update(len(chunks), len(chunks), "翻译完成", stage="translate")

        logger.info("翻译完成：%d/%d 块成功", translated_count, total_blocks)

        # V1.19.2：翻译成功完成，删除 marker + snapshot（B8）
        # 在 token 统计学习前调用：学习失败不致命，不应影响 marker 清除
        state_store.mark_done()

        # V1.19.2：自适应 token 计数学习（仅 ollama 后端 + 开启时）
        # 学习失败不致命，仅记日志
        if config is not None and config.enable_adaptive_token_counting:
            if config.translator_backend == "ollama":
                _learn_token_stats_async(project, config)
            else:
                logger.info(
                    "非 ollama 后端（%s），跳过 token 统计学习",
                    config.translator_backend,
                )

        return project
    except PipelineCancelled:
        # V1.19.2：用户中止时清除本次翻译的摘要（B5）
        # 避免残留半成品摘要影响下次翻译或 B6 整图重翻
        # summary_store 可能为 None（健康检查阶段中止），需判空
        if summary_store is not None:
            summary_store.clear()
        # V1.19.2：用户中止时清除 marker + snapshot（B8）
        # 与 summary_store.clear() 并列，确保 marker 不残留
        state_store.clear()
        raise
    finally:
        # V1.19.2：非崩溃退出时确保清除 marker（B8）
        # mark_done 已删除 marker，PipelineCancelled 中 clear 已删除
        # 此处处理其他异常退出（如 OllamaConnectionError）的情况
        # 进程崩溃时 finally 不执行，marker 残留供下次检测
        state_store.clear()
        # S2-4：translate.py 保留 try/finally 而非 with 语法，因 translator 可能
        # 由外部传入（owns_translator=False），此时由调用方负责关闭，
        # with 语法会无条件调用 __exit__ 导致外部 translator 被提前关闭。
        if owns_translator:
            translator.close()
