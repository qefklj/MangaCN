"""全流程编排 + 叶子文件夹发现。

提供：
    - run_full_pipeline: 对单个叶子文件夹执行 提取→翻译→嵌字
    - run_batch: 对 root 递归发现所有叶子文件夹，批量执行全流程
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from ..core.detector import Detector
from ..core.image_optimizer import ImageOptimizer
from ..core.ocr import OCR
from ..core.paddle_ocr import PaddleOCREngine
from ..core.paddle_ocr_vl import PaddleOCRVLEngine
from ..core.qwen_vl_ocr import QwenVLOCR
from ..config import AppConfig
from ..core.translator import TranslatorBackend
from ..exceptions import MangaTranslatorError, PipelineCancelled
from ..models.project import Project
from ..models.stage import (
    STAGE_KEY_CORRECT,
    STAGE_KEY_EMBED,
    STAGE_KEY_EXTRACT,
    STAGE_KEY_EXPORT,
    STAGE_KEY_TRANSLATE,
    StageSwitch,
)
from ..models.text_block import (
    STAGE_AWAITING_REVIEW,
    STAGE_CORRECTED,
    STAGE_AWAITING_EXTRACT_REVIEW,
    STAGE_AWAITING_EMBED_REVIEW,
    STAGE_CANCELLED,
)
from ..storage.project_store import load_project, save_project
from .correct import correct as correct_stage
from .embed import embed
from .extract import extract
from .translate import translate
from .utils import ProgressTracker, discover_leaf_folders
from ..infrastructure.detection import (  # V2.2.2：倾斜文本检测
    PPOCRv6Det,         # PP-OCRv6 DB 文本检测
)
from ..core.paddle_ocr_v6 import PaddleOCRV6Engine  # V2.2.0 Spec 4：PP-OCRv6 识别引擎

logger = logging.getLogger(__name__)


def run_full_pipeline(
    leaf_folder: str | Path,
    *,
    root_path: str | Path | None = None,  # V2.1.7 新增：用于同步索引
    ollama_url: str,
    model: str,
    context_size: int,
    font_path: str | Path,
    inpainter_name: str = "solid_fill",
    orientation_override: str | None = None,
    detector: Detector | None = None,
    ocr: OCR | None = None,
    translator: TranslatorBackend | None = None,
    progress: ProgressTracker | None = None,
    resume: bool = True,
    # Phase 2 新增参数：透传至 embed()
    inpainter_device: str = "auto",
    inpainter_models_dir: Path | None = None,
    optimizer: ImageOptimizer | None = None,
    output_format: str = "keep",
    # Phase 3 新增：校对检查点
    review_checkpoint: bool = False,
    extract_checkpoint: bool = False,
    embed_checkpoint: bool = False,
    cancel_event: threading.Event | None = None,
    # V1.1 新增：阶段开关与暂停控制
    # stage_switches 的 key 取值见 models.stage.KNOWN_STAGE_KEYS，
    # value 为 StageSwitch；None 或 key 缺失视为 enabled=True，保持向后兼容
    stage_switches: dict[str, StageSwitch] | None = None,
    # pause_after 的 key 同 stage_switches，value 为 bool；True 表示该阶段后暂停
    # 与 stage_switches[key].pause_after 同义，两者同时给出时由本函数决定优先级：
    # pause_after 显式传入时优先生效，避免两套暂停语义冲突
    pause_after: dict[str, bool] | None = None,
    # Task 5 新增：多翻译后端配置；None 时 translate() 用 ollama_url/model 兜底
    config: AppConfig | None = None,
    # V1.16 新增：嵌字描边与无字版项目透传
    # stroke_width 默认 0 不描边；stroke_color 默认白色，构成「黑字白边」双层效果
    stroke_width: int = 0,
    stroke_color: tuple[int, int, int] = (255, 255, 255),
    # V1.17.7 新增：工作流完成后点「重新开始」时强制重做勾选阶段
    # True 时对 stage_switches 中 enabled 的阶段传 force=True 给 translate/embed，
    # 绕过「stage=embedded 跳过」等已完成判断，实现按勾选阶段重新执行
    force_rerun: bool = False,
    # V1.18.1：SolidFill/DominantFill 共享的避角采样参数，透传给 embed()
    corner_trim_ratio: float = 0.2,
    ring_ratio: float = 0.05,
    # V1.17.10 新增：是否保存无字版中间产物，透传给 embed()
    keep_clean_image: bool = False,
    # V1.18.2：LaMa 大图分块修复阈值，透传给 embed()
    large_image_threshold: int = 1048576,
    bbox_side_threshold: int = 683,
    bbox_merge_threshold: int = 720,
    bbox_sum_threshold: int = 1400,
    topaz_exe_path: str = "",
    # V1.18.6：填充扩边比例（仅影响贴回），透传给 embed()
    fill_expand_ratio: float = 0.05,
    # V1.18.6：grid_fill 后端配置，透传给 embed()
    grid_fill_period: int = 1,  # V1.19.3：哨兵值 1=自动检测
    grid_fill_interval_ratio: float = 1.0,
    # V2.3.5：SD inpainting 后端配置，透传给 embed()
    sd_num_steps: int = 6,
    sd_guidance_scale: float = 1.5,
    sd_prompt: str = "anime background, clean, no text, seamless texture",
    # V2.3.6：文字类型双后端路由 + SD denoise，透传给 embed()
    dialogue_inpainter: str = "dominant_fill",
    sfx_inpainter: str = "",
    text_type_override: str = "auto",
    sd_denoise: float = 0.6,
    # V2.3.8.6：SD 蒙版膨胀系数（推理蒙版与贴回蒙版统一），透传给 embed()
    sd_mask_dilate_mode: str = "ratio",
    sd_mask_dilate_ratio: float = 0.015,
    sd_mask_dilate_px: int = 27,
    # V2.3.9：SD 修复色块检测与重修复（透传给 embed）
    sd_color_block_detect: bool = True,
    sd_color_block_guidances: list[float] | None = None,
    sd_color_block_denoises: list[float] | None = None,
    sd_color_block_grad_threshold: float = 10.0,
    sd_color_block_area_ratio: float = 0.7,
    sd_color_block_min_side: int = 32,
    # V1.19.0：OCR mask 引导配置，透传给 extract()
    ocr_use_mask: bool = True,
    ocr_mask_dilate: int = 5,
    # V1.19.0：翻译思考模式配置，透传给 translate()
    translation_think_mode: bool = False,
    translation_timeout: int = 2,
    # V1.19.4：OCR 后端选择，透传给 extract()
    ocr_backend: str = "manga_ocr",
    # V1.19.4：PaddleOCR-VL 引擎，透传给 extract()
    paddle_vl_engine: PaddleOCRVLEngine | None = None,
    # V2.0.4.3：PaddleOCR 引擎（paddleocr 后端），透传给 extract()
    paddle_engine: PaddleOCREngine | None = None,
    # V2.0.4.3：VL/PaddleOCR 后端 bbox 扩边比例，透传给 extract()
    vl_expand_ratio: float = 0.1,
    # V2.2.3：bbox 重叠合并阈值，透传给 extract()（原 V2.0.4.3 抑制策略已改为并集合并）
    bbox_contain_threshold: float = 0.5,
    # V2.0.4.4：Qwen3-VL OCR 引擎（qwen3_vl_4b 后端），透传给 extract()
    qwen_vl_ocr: QwenVLOCR | None = None,
    # V2.2.2：倾斜文本检测
    ppocr_det: PPOCRv6Det | None = None,            # PP-OCRv6 DB 文本检测
    enable_skew_detection: bool = False,             # 是否启用倾斜文本检测
    skew_angle_threshold: float = 5.0,               # 倾斜角度阈值（度）
    ppocr_v6_engine: PaddleOCRV6Engine | None = None,  # classic 流程 ppocrv6 后端
) -> Project:
    """对单个叶子文件夹执行全流程：提取 → 翻译 → 嵌字 → 导出。

    Args:
        leaf_folder: 叶子文件夹路径
        ollama_url: Ollama 服务地址
        model: LLM 模型名称
        context_size: 上下文窗口大小（tokens）
        font_path: 字体路径
        inpainter_name: 修复后端名称
        orientation_override: 强制方向
        detector/ocr/translator: 已构造的依赖（None 内部新建，进程内复用）
        progress: 进度追踪器
        resume: True 则从已有 project.json 续做（跳过已完成阶段）
        inpainter_device: 修复后端推理设备（auto/cuda/cpu）
        inpainter_models_dir: 模型缓存目录（None 用默认 .models/）
        optimizer: 图像输出优化器（None 跳过优化）
        output_format: 输出图片格式（keep/png/jpeg/webp）
        review_checkpoint: True 则翻译完成后暂停在 awaiting_review，等待人工校对后再触发嵌字
        extract_checkpoint: True 则提取完成后暂停在 awaiting_extract_review，等待人工校正 OCR 后再继续
        embed_checkpoint: True 则嵌字完成后暂停在 awaiting_embed_review，等待人工调整位置后再重嵌
        cancel_event: 外部取消事件，设置后流水线将抛出 PipelineCancelled
        stage_switches: V1.1 阶段开关，控制各阶段是否执行；None 保持原有全流程行为
        pause_after: V1.1 阶段后暂停配置，控制各阶段完成后是否暂停返回；None 时由旧 checkpoints 参数推导

    Returns:
        最终的 Project
    """
    leaf_folder = Path(leaf_folder)

    # 兼容旧 checkpoints 参数：自动转换为 pause_after
    # 旧调用方仍传 extract_checkpoint/review_checkpoint/embed_checkpoint，
    # 此处统一转换为 pause_after 字典，避免后续逻辑重复判断两套参数；
    # 仅在 pause_after 未显式传入且至少一个 checkpoint 为 True 时转换，
    # 保证旧调用方行为不变，新调用方优先使用 pause_after
    if pause_after is None and (extract_checkpoint or review_checkpoint or embed_checkpoint):
        pause_after = {
            STAGE_KEY_EXTRACT: extract_checkpoint,
            STAGE_KEY_TRANSLATE: review_checkpoint,
            STAGE_KEY_EMBED: embed_checkpoint,
        }

    # 阶段开关辅助函数：stage_switches 为 None 或 key 缺失时视为 enabled=True
    # 这样旧调用方（stage_switches=None）行为与原版完全一致
    def _stage_enabled(key: str) -> bool:
        if stage_switches is None:
            return True
        switch = stage_switches.get(key)
        return switch is None or switch.enabled

    def _should_pause(key: str) -> bool:
        # 优先检查独立的 pause_after 参数（旧调用方路径）
        if pause_after is not None and pause_after.get(key, False):
            return True
        # 回退检查 stage_switches[key].pause_after
        # 前端 buildStageSwitchesFromUI() 把 pause_after 配置放在 stage_switches 内部，
        # 路由层将空 dict pause_after 转为 None，故必须从 stage_switches 读取才能生效
        if stage_switches is not None:
            switch = stage_switches.get(key)
            if switch is not None and switch.pause_after:
                return True
        return False

    # 将取消事件绑定到 progress，使 extract/translate/embed 循环能感知取消信号
    if progress is not None and cancel_event is not None:
        progress.set_cancel_event(cancel_event)

    # 续做：加载已有项目
    project: Project | None = None
    if resume:
        project = load_project(leaf_folder)

    # 阶段1：提取
    # extract 被禁用时保留现有 project.json 不动；若项目未提取过则后续阶段
    # 因缺少 blocks 自然跳过（translate 需 extracted 块，embed 需 translated 块）
    if _stage_enabled(STAGE_KEY_EXTRACT):
        if project is None or not project.images or project.stage == "" or not _has_blocks(project):
            if project is not None and not _has_blocks(project):
                logger.info("项目 blocks 为空，将重新提取")
            logger.info("=== 阶段1：提取 %s ===", leaf_folder)
            try:
                project = extract(
                    leaf_folder,
                    orientation_override=orientation_override,
                    detector=detector,
                    ocr=ocr,
                    progress=progress,
                    force=project is None,
                    # V1.19.0：透传 OCR mask 配置
                    dilate_px=ocr_mask_dilate,
                    ocr_use_mask=ocr_use_mask,
                    # V1.19.4：透传 OCR 后端选择与引擎
                    ocr_backend=ocr_backend,
                    paddle_vl_engine=paddle_vl_engine,
                    # V2.0.4.3：透传 PaddleOCR 引擎与扩边比例
                    paddle_engine=paddle_engine,
                    vl_expand_ratio=vl_expand_ratio,
                    # V2.0.4.3：透传 bbox 重叠抑制阈值
                    bbox_contain_threshold=bbox_contain_threshold,
                    # V2.0.4.4：透传 Qwen3-VL OCR 引擎（qwen3_vl_4b 后端）
                    qwen_vl_ocr=qwen_vl_ocr,
                    # V2.2.2：倾斜文本检测参数透传
                    ppocr_det=ppocr_det,
                    enable_skew_detection=enable_skew_detection,
                    skew_angle_threshold=skew_angle_threshold,
                    ppocr_v6_engine=ppocr_v6_engine,
                    # V2.3.6：text_type 判定去四角比例（与嵌字采样参数共用）
                    corner_trim_ratio=corner_trim_ratio,
                )
            except PipelineCancelled:
                project.stage = STAGE_CANCELLED
                save_project(project, leaf_folder, root_path=root_path)
                raise
            except Exception as e:
                _record_pipeline_error(project, "extracting", e, leaf_folder, root_path=root_path)
                raise
        else:
            # V2.1.4：续做跳过 — 与"开关禁用"区分，便于排查"勾选框没生效"误判
            logger.info(
                "跳过提取阶段（项目已提取，stage=%s，images=%d，blocks=%d）— "
                "如需重新提取请先删除 project.json 或使用 reextract",
                project.stage, len(project.images), _count_blocks(project),
            )
    else:
        # V2.1.4：开关禁用 — stage_switches.extract.enabled=False
        # extract 阶段被禁用：保留现有 project.json 不动
        # 若项目未提取过，后续 translate/embed 阶段会因缺少 blocks 而跳过
        logger.info("extract 阶段已禁用（stage_switches.extract.enabled=False），跳过提取")
        if project is None:
            logger.warning(
                "extract 阶段被禁用且项目 %s 未提取过，后续阶段将无内容可处理",
                leaf_folder,
            )

    # 提取检查点：提取完成后暂停，由用户校正 OCR 后再继续
    if _should_pause(STAGE_KEY_EXTRACT):
        logger.info("提取完成，暂停在提取检查点")
        if project is not None:
            project.stage = STAGE_AWAITING_EXTRACT_REVIEW
            save_project(project, leaf_folder, root_path=root_path)
        return project

    # 阶段2：翻译
    # translate 被禁用时保留 translation 为空（不自动用原文填充），
    # embed 阶段遇到空翻译块因 status != STATUS_TRANSLATED 自然跳过
    if _stage_enabled(STAGE_KEY_TRANSLATE):
        # V1.17.7：force_rerun 时强制重新翻译（传 force=True），绕过 stage 判断
        should_translate = project is not None and (
            force_rerun or (
                project.stage == ""
                or project.stage == "extracted"
                or project.stage == STAGE_AWAITING_EXTRACT_REVIEW
                or _has_pending_translation(project)
            )
        )
        if should_translate:
            logger.info("=== 阶段2：翻译 %s ===", leaf_folder)
            try:
                project = translate(
                    project,
                    ollama_url=ollama_url,
                    model=model,
                    context_size=context_size,
                    translator=translator,
                    progress=progress,
                    config=config,
                    force=force_rerun,
                )
            except PipelineCancelled:
                project.stage = STAGE_CANCELLED
                save_project(project, leaf_folder, root_path=root_path)
                raise
            # AGENTS.md 合理例外：记录后立即 re-raise，非吞异常。
            # 已合并冗余的 except MangaTranslatorError 块。
            except Exception as e:
                _record_pipeline_error(project, "translating", e, leaf_folder, root_path=root_path)
                raise
        else:
            # V2.1.4：续做跳过 — 与"开关禁用"区分
            logger.info(
                "跳过翻译阶段（stage=%s，无待翻译块）— 如需重翻请使用 force_rerun",
                project.stage if project else "None",
            )
    else:
        # V2.1.4：开关禁用 — stage_switches.translate.enabled=False
        # translate 阶段被禁用：保留 translation 为空
        # spec 明确要求「跳过翻译」时 translation 保留为空，嵌字阶段遇到空翻译跳过该块
        logger.info("translate 阶段已禁用（stage_switches.translate.enabled=False），跳过翻译（保留 translation 为空）")

    # 校对检查点：翻译完成后暂停，由 Web 端校对通过后再触发嵌字
    if _should_pause(STAGE_KEY_TRANSLATE):
        logger.info("翻译完成，暂停在校对检查点")
        if project is not None:
            project.stage = STAGE_AWAITING_REVIEW
            save_project(project, leaf_folder, root_path=root_path)
        return project

    # V2.1.9：阶段 2.5 — AI 校正（翻译后、嵌字前）
    # correct 阶段被禁用时保留 review_flag 为空，review_flag 的读取方
    # （review-layout.js）遇到 None 自然不显示标记
    if _stage_enabled(STAGE_KEY_CORRECT):
        should_correct = project is not None and (
            force_rerun or (
                project.stage in ("translated", "extracted", STAGE_AWAITING_EXTRACT_REVIEW, "")
                and _has_translated_blocks(project)
            )
        )
        if should_correct:
            logger.info("=== 阶段 2.5：自动校正 %s ===", leaf_folder)
            try:
                project = correct_stage(project)
            except PipelineCancelled:
                project.stage = STAGE_CANCELLED
                save_project(project, leaf_folder, root_path=root_path)
                raise
            except Exception as e:
                _record_pipeline_error(project, "correcting", e, leaf_folder, root_path=root_path)
                raise
        else:
            logger.info("跳过校正阶段（stage=%s，无待校正块）", project.stage if project else "None")
    else:
        logger.info("correct 阶段已禁用（stage_switches.correct.enabled=False），跳过校正")

    # 校正检查点：校正完成后暂停，由 Web 端查看标记后再继续
    if _should_pause(STAGE_KEY_CORRECT):
        logger.info("校正完成，暂停在校正检查点")
        if project is not None:
            project.stage = STAGE_CORRECTED
            save_project(project, leaf_folder, root_path=root_path)
        return project

    # 阶段3：嵌字
    # embed 被禁用时不生成导出图，project.stage 保持在翻译后状态
    if _stage_enabled(STAGE_KEY_EMBED):
        # V1.17.7：force_rerun 时强制重新嵌字（传 force=True），绕过 stage=embedded 跳过判断
        should_embed = project is not None and (
            force_rerun or (
                project.stage not in ("embedded", STAGE_AWAITING_EMBED_REVIEW)
                or _has_pending_embedding(project)
            )
        )
        if should_embed:
            logger.info("=== 阶段3：嵌字 %s ===", leaf_folder)
            # V1.16：加载无字版项目（若 project.reference_project_path 已配置）
            # 无字版模式下 embed() 自动跳过 inpaint 与 _extract_text_color，
            # 并从无字版项目读取同名图片作为嵌字底图
            reference_project = _load_reference_project(project)
            try:
                project = embed(
                    project,
                    font_path=font_path,
                    inpainter_name=inpainter_name,
                    progress=progress,
                    inpainter_device=inpainter_device,
                    inpainter_models_dir=inpainter_models_dir,
                    optimizer=optimizer,
                    output_format=output_format,
                    cancel_event=cancel_event,
                    reference_project=reference_project,
                    stroke_width=stroke_width,
                    stroke_color=stroke_color,
                    export_cfg=config,
                    # V1.17.7：force_rerun 时传 force=True 重新嵌字已 embedded 的块，
                    # 并传 rename_on_conflict=True 保护已有导出文件不被覆盖
                    force=force_rerun,
                    rename_on_conflict=force_rerun,
                    corner_trim_ratio=corner_trim_ratio,
                    ring_ratio=ring_ratio,
                    keep_clean_image=keep_clean_image,
                    large_image_threshold=large_image_threshold,
                    bbox_side_threshold=bbox_side_threshold,
                    bbox_merge_threshold=bbox_merge_threshold,
                    bbox_sum_threshold=bbox_sum_threshold,
                    topaz_exe_path=topaz_exe_path,
                    fill_expand_ratio=fill_expand_ratio,
                    grid_fill_period=grid_fill_period,
                    grid_fill_interval_ratio=grid_fill_interval_ratio,
                    # V2.3.5：SD inpainting 后端参数
                    sd_num_steps=sd_num_steps,
                    sd_guidance_scale=sd_guidance_scale,
                    sd_prompt=sd_prompt,
                    # V2.3.6：文字类型双后端路由 + SD denoise
                    dialogue_inpainter=dialogue_inpainter,
                    sfx_inpainter=sfx_inpainter,
                    text_type_override=text_type_override,
                    sd_denoise=sd_denoise,
                    # V2.3.8.6：SD 蒙版膨胀系数（推理蒙版与贴回蒙版统一）
                    sd_mask_dilate_mode=sd_mask_dilate_mode,
                    sd_mask_dilate_ratio=sd_mask_dilate_ratio,
                    sd_mask_dilate_px=sd_mask_dilate_px,
                    # V2.3.9：SD 修复色块检测与重修复
                    sd_color_block_detect=sd_color_block_detect,
                    sd_color_block_guidances=sd_color_block_guidances,
                    sd_color_block_denoises=sd_color_block_denoises,
                    sd_color_block_grad_threshold=sd_color_block_grad_threshold,
                    sd_color_block_area_ratio=sd_color_block_area_ratio,
                    sd_color_block_min_side=sd_color_block_min_side,
                    detector=detector,
                    # V2.1.0.4：透传 mask 膨胀像素，启用按 mask 形状填充
                    mask_dilate_px=ocr_mask_dilate,
                    )
            except PipelineCancelled:
                project.stage = STAGE_CANCELLED
                save_project(project, leaf_folder, root_path=root_path)
                raise
            # AGENTS.md 合理例外：记录后立即 re-raise，非吞异常。
            # 已合并冗余的 except MangaTranslatorError 块。
            except Exception as e:
                _record_pipeline_error(project, "embedding", e, leaf_folder, root_path=root_path)
                raise
        else:
            # V2.1.4：续做跳过 — 与"开关禁用"区分
            logger.info(
                "跳过嵌字阶段（stage=%s，无待嵌字块）— 如需重嵌请使用 force_rerun",
                project.stage if project else "None",
            )
    else:
        # V2.1.4：开关禁用 — stage_switches.embed.enabled=False
        # embed 阶段被禁用：不生成导出图
        logger.info("embed 阶段已禁用（stage_switches.embed.enabled=False），跳过嵌字（不生成导出图）")

    # 嵌字检查点：嵌字完成后暂停，由用户调整位置后再重嵌
    if _should_pause(STAGE_KEY_EMBED):
        logger.info("嵌字完成，暂停在嵌字检查点")
        if project is not None:
            project.stage = STAGE_AWAITING_EMBED_REVIEW
            save_project(project, leaf_folder, root_path=root_path)
        return project

    # 阶段4：导出
    # V1.1：export 阶段控制最终输出文件夹的生成（按 export_dir 命名规则拷贝嵌字图）
    # 当前 embed 已直接输出到原图同目录（_cn 后缀），独立的导出步骤（复制到 export_dir 路径）
    # 由后续 Task 实现完整逻辑；此处先建立阶段开关检查点，保证 stage_switches
    # 中 export key 能被识别并生效，避免后续 Task 改动 runner 控制流
    #
    # 日志使用 debug 而非 info：placeholder 阶段无实际工作，info 级别会在测试
    # 结束后线程仍在执行时触发 logging I/O 错误（caplog handler 已关闭）；
    # 显式禁用时仍用 info 提示用户跳过了导出
    if _stage_enabled(STAGE_KEY_EXPORT):
        logger.debug("=== 阶段4：导出 %s ===", leaf_folder)
        # TODO: 调用 storage.project_store.export_dir(project.root_path, cfg)
        #       生成导出路径，将 _cn 嵌字图复制到导出路径。具体实现由后续 Task 完成。
        logger.debug("导出阶段完成（当前为 placeholder，embed 已直接输出到原图同目录）")
    else:
        # V2.1.4：开关禁用 — stage_switches.export.enabled=False
        # export 阶段被禁用：不进行最终导出（保留 _cn 嵌字图在原图同目录）
        logger.info("export 阶段已禁用（stage_switches.export.enabled=False），跳过导出（不输出最终文件夹）")

    return project


def _record_pipeline_error(
    project: Project | None, stage: str, e: Exception, leaf_folder: Path,
    root_path: str | Path | None = None,
) -> None:
    """将异常信息记录到 project.errors 并持久化，便于 Web 端展示与断点续做。

    统一处理业务异常与未预期异常，避免在多个 except 分支重复 append + save 逻辑。
    若 project 为 None（提取阶段早期失败），临时创建空项目仅用于持久化错误。
    V2.1.7：透传 root_path 用于同步索引。
    """
    if project is None:
        project = Project(root_path=str(leaf_folder))
    project.errors.append(f"[{stage}] {type(e).__name__}: {e}")
    save_project(project, leaf_folder, root_path=root_path)


def _load_reference_project(project: Project) -> Project | None:
    """V1.16：根据 project.reference_project_path 加载无字版项目。

    reference_project_path 为 None 或空字符串时返回 None（不启用无字版模式）。
    路径可以是绝对路径，也可以是相对于当前项目 root_path 的相对路径；
    路径不存在或加载失败时记录 warning 并返回 None，避免阻塞主流水线
    （用户可能在配置后移动/删除了无字版项目目录）。

    Args:
        project: 当前项目（已加载的 Project 实例）

    Returns:
        无字版项目的 Project 实例，或 None 表示不启用无字版模式
    """
    ref_path_str = project.reference_project_path
    if not ref_path_str:
        return None

    ref_path = Path(ref_path_str)
    if not ref_path.is_absolute():
        # 相对路径基于当前项目 root_path 解析
        ref_path = Path(project.root_path) / ref_path

    if not ref_path.is_dir():
        logger.warning(
            "无字版项目目录不存在: %s（项目 %s），回退原图嵌字",
            ref_path, project.root_path,
        )
        return None

    ref_proj = load_project(ref_path)
    if ref_proj is None:
        # V2.1.1：无字版项目未提取时也启用无字版模式，按目录图片 stem 匹配底图
        # 无字版项目没有字，不需要 OCR/修复，直接用作嵌字底图
        logger.info(
            "启用无字版模式（无字版项目未提取，按目录图片 stem 匹配）: %s", ref_path,
        )
        return Project(root_path=str(ref_path), stage="")

    logger.info(
        "启用无字版模式：从 %s 读取嵌字底图", ref_path,
    )
    return ref_proj


def run_batch(
    root: str | Path,
    *,
    ollama_url: str,
    model: str,
    context_size: int,
    font_path: str | Path,
    inpainter_name: str = "solid_fill",
    orientation_override: str | None = None,
    progress: ProgressTracker | None = None,
    resume: bool = True,
    # Phase 2 新增参数：透传至 run_full_pipeline
    inpainter_device: str = "auto",
    inpainter_models_dir: Path | None = None,
    optimizer: ImageOptimizer | None = None,
    output_format: str = "keep",
    # Task 5 新增：多翻译后端配置
    config: AppConfig | None = None,
    # V1.18.1：SolidFill/DominantFill 共享的避角采样参数，透传给 run_full_pipeline
    corner_trim_ratio: float = 0.2,
    ring_ratio: float = 0.05,
    # V1.17.10 新增：是否保存无字版中间产物，透传给 run_full_pipeline
    keep_clean_image: bool = False,
    # V1.18.2：LaMa 大图分块修复阈值，透传给 run_full_pipeline
    large_image_threshold: int = 1048576,
    bbox_side_threshold: int = 683,
    bbox_merge_threshold: int = 720,
    bbox_sum_threshold: int = 1400,
    topaz_exe_path: str = "",
    # V2.3.5：SD inpainting 后端配置，透传给 run_full_pipeline
    sd_num_steps: int = 6,
    sd_guidance_scale: float = 1.5,
    sd_prompt: str = "anime background, clean, no text, seamless texture",
    # V2.3.6：文字类型双后端路由 + SD denoise，透传给 run_full_pipeline
    dialogue_inpainter: str = "dominant_fill",
    sfx_inpainter: str = "",
    text_type_override: str = "auto",
    sd_denoise: float = 0.6,
    # V2.3.8.6：SD 蒙版膨胀系数（推理蒙版与贴回蒙版统一），透传给 run_full_pipeline
    sd_mask_dilate_mode: str = "ratio",
    sd_mask_dilate_ratio: float = 0.015,
    sd_mask_dilate_px: int = 27,
    # V2.3.9：SD 修复色块检测与重修复（透传给 run_full_pipeline）
    sd_color_block_detect: bool = True,
    sd_color_block_guidances: list[float] | None = None,
    sd_color_block_denoises: list[float] | None = None,
    sd_color_block_grad_threshold: float = 10.0,
    sd_color_block_area_ratio: float = 0.7,
    sd_color_block_min_side: int = 32,
) -> list[Project]:
    """递归发现所有叶子文件夹，批量执行全流程。

    每个叶子文件夹独立处理，单个失败不阻塞其他。
    返回所有项目的列表（含失败的）。

    Args:
        root: 根目录
        ollama_url: Ollama 服务地址
        model: LLM 模型名称
        context_size: 上下文窗口大小（tokens）
        font_path: 字体路径
        inpainter_name: 修复后端名称
        orientation_override: 强制方向
        progress: 进度追踪器
        resume: True 则从已有 project.json 续做（跳过已完成阶段）
        inpainter_device: 修复后端推理设备（auto/cuda/cpu）
        inpainter_models_dir: 模型缓存目录（None 用默认 .models/）
        optimizer: 图像输出优化器（None 跳过优化）
        output_format: 输出图片格式（keep/png/jpeg/webp）

    Returns:
        所有项目列表（含失败的）
    """
    root = Path(root)
    leaves = discover_leaf_folders(root)
    if not leaves:
        logger.warning("未发现任何叶子文件夹: %s", root)
        return []

    logger.info("发现 %d 个叶子文件夹", len(leaves))

    # 进程内复用 OCR/检测器（避免重复加载模型）
    detector = Detector()
    ocr = OCR()

    projects: list[Project] = []
    for idx, leaf in enumerate(leaves):
        logger.info("[%d/%d] 处理 %s", idx + 1, len(leaves), leaf)
        if progress:
            progress.update(idx, len(leaves), f"处理 {leaf.name}", stage="batch")
        try:
            project = run_full_pipeline(
                leaf,
                ollama_url=ollama_url,
                model=model,
                context_size=context_size,
                font_path=font_path,
                inpainter_name=inpainter_name,
                orientation_override=orientation_override,
                detector=detector,
                ocr=ocr,
                progress=progress,
                resume=resume,
                inpainter_device=inpainter_device,
                inpainter_models_dir=inpainter_models_dir,
                optimizer=optimizer,
                output_format=output_format,
                config=config,
                corner_trim_ratio=corner_trim_ratio,
                ring_ratio=ring_ratio,
                keep_clean_image=keep_clean_image,
                large_image_threshold=large_image_threshold,
                bbox_side_threshold=bbox_side_threshold,
                bbox_merge_threshold=bbox_merge_threshold,
                bbox_sum_threshold=bbox_sum_threshold,
                topaz_exe_path=topaz_exe_path,
                sd_num_steps=sd_num_steps,
                sd_guidance_scale=sd_guidance_scale,
                sd_prompt=sd_prompt,
                dialogue_inpainter=dialogue_inpainter,
                sfx_inpainter=sfx_inpainter,
                text_type_override=text_type_override,
                sd_denoise=sd_denoise,
                # V2.3.8.6：SD 蒙版膨胀系数（推理蒙版与贴回蒙版统一）
                sd_mask_dilate_mode=sd_mask_dilate_mode,
                sd_mask_dilate_ratio=sd_mask_dilate_ratio,
                sd_mask_dilate_px=sd_mask_dilate_px,
                # V2.3.9：SD 修复色块检测与重修复
                sd_color_block_detect=sd_color_block_detect,
                sd_color_block_guidances=sd_color_block_guidances,
                sd_color_block_denoises=sd_color_block_denoises,
                sd_color_block_grad_threshold=sd_color_block_grad_threshold,
                sd_color_block_area_ratio=sd_color_block_area_ratio,
                sd_color_block_min_side=sd_color_block_min_side,
            )
            projects.append(project)
        # 批处理循环：单个叶子失败不中断其他叶子，但限制捕获范围避免吞掉
        # MemoryError 等严重系统异常（应直接中断批处理）。
        # MangaTranslatorError 走 logger.error（预期业务错误，无 traceback）；
        # 其他具体异常走 logger.exception（含 traceback 便于排查）。
        except MangaTranslatorError as e:
            logger.error("叶子文件夹 %s 处理失败: %s", leaf, e)
        except (RuntimeError, OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            logger.exception("叶子文件夹 %s 处理异常: %s", leaf, e)

    if progress:
        progress.update(len(leaves), len(leaves), "批处理完成", stage="batch")
    return projects


def _has_blocks(project: Project) -> bool:
    """是否有图片包含实际文字块（非空 blocks）。"""
    return any(img.blocks for img in project.images)


def _count_blocks(project: Project) -> int:
    """统计项目中所有图片的文字块总数（供诊断日志使用）。"""
    return sum(len(img.blocks) for img in project.images)


def _has_pending_translation(project: Project) -> bool:
    """是否有块需要翻译。

    判定条件与 translate 阶段的 pending 收集逻辑保持一致：
        - extracted/failed：常规待翻译
        - translation 为空且状态非完成态（translated/embedded/approved）：
          覆盖用户手动改状态（如 reviewed）但译文仍空的场景
    """
    return any(
        b.status in ("extracted", "failed")
        or (
            not b.translation
            and b.status not in ("translated", "embedded", "approved")
        )
        for b in project.all_blocks()
    )


def _has_pending_embedding(project: Project) -> bool:
    """是否有块需要嵌字（translated 但未 embedded）。"""
    return any(b.status == "translated" for b in project.all_blocks())


def _has_translated_blocks(project: Project) -> bool:
    """V2.1.9：是否有已翻译的块（供 correct 阶段判断）。"""
    return any(b.status == "translated" for b in project.all_blocks())



