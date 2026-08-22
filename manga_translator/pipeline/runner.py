"""全流程编排 + 叶子文件夹发现。

提供：
    - run_full_pipeline: 对单个叶子文件夹执行 提取→翻译→嵌字
    - run_batch: 对 root 递归发现所有叶子文件夹，批量执行全流程
"""
from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..config import AppConfig
from ..core.detector import Detector
from ..core.image_optimizer import ImageOptimizer
from ..core.manga_ocr import OCR
from ..core.translator import TranslatorBackend
from ..exceptions import MangaTranslatorError, PipelineCancelled
from ..models.options import PipelineOptions
from ..models.project import Project
from ..models.stage import (
    STAGE_KEY_CORRECT,
    STAGE_KEY_EMBED,
    STAGE_KEY_EXPORT,
    STAGE_KEY_EXTRACT,
    STAGE_KEY_TRANSLATE,
)
from ..models.text_block import (
    STAGE_AWAITING_EMBED_REVIEW,
    STAGE_AWAITING_EXTRACT_REVIEW,
    STAGE_AWAITING_REVIEW,
    STAGE_CANCELLED,
    STAGE_CORRECTED,
    STAGE_FAILED,
)
from ..storage.project_store import load_project, save_project
from .correct import correct as correct_stage
from .embed import embed
from .extract import extract
from .translate import translate
from .utils import ProgressTracker, discover_leaf_folders

logger = logging.getLogger(__name__)


# 阶段守卫中需要「记录后 re-raise」的异常类型。
# 业务异常（MangaTranslatorError 体系）自不必说；同时保留 run_batch 已采用的
# 具体系统异常清单（RuntimeError/OSError/ValueError/TypeError/KeyError/AttributeError），
# 使未包装成业务异常的系统故障也能写入 project.errors 供 Web 端展示，避免用
# except Exception 兜底。这与 run_batch 的 catch 清单保持一致。
_STAGE_GUARD_RECORDABLE: tuple[type[BaseException], ...] = (
    MangaTranslatorError,
    RuntimeError,
    OSError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
)


@contextmanager
def stage_guard(
    stage_name: str,
    project: Project | None,
    leaf_folder: Path,
    *,
    root_path: str | Path | None = None,
):
    """阶段执行守卫：统一处理取消与业务异常的「记录后 re-raise」语义。

    - PipelineCancelled：将项目标记为 cancelled 并保存进度后原样抛出（用户主动取消，非错误）
    - 可记录异常（业务异常 + 具体系统异常）：调用 _record_pipeline_error 记录到
      project.errors 并持久化后原样抛出，交给上层（cli/web）处理

    M1 spec：将 runner 四处重复的双块样板收敛为单一实现。行为等价是硬约束，
    取消时是否保存、业务异常是否记录，均与原四处样板一致。
    """
    try:
        yield
    except PipelineCancelled:
        # 取消仅发生在已加载项目（project 非 None）的阶段；提取阶段首个项目
        # 尚未落盘时 project 可能为 None，此时无进度可保存，直接原样抛出。
        if project is not None:
            project.stage = STAGE_CANCELLED
            save_project(project, leaf_folder, root_path=root_path)
        raise
    except _STAGE_GUARD_RECORDABLE as exc:
        _record_pipeline_error(project, stage_name, exc, leaf_folder, root_path=root_path)
        raise


def run_full_pipeline(
    leaf_folder: str | Path,
    options: PipelineOptions,
    *,
    root_path: str | Path | None = None,
    detector: Detector | None = None,
    ocr: OCR | None = None,
    translator: TranslatorBackend | None = None,
    progress: ProgressTracker | None = None,
    cancel_event: threading.Event | None = None,
    config: AppConfig | None = None,
) -> Project:
    """对单个叶子文件夹执行全流程：提取 → 翻译 → 嵌字 → 导出。

    Args:
        leaf_folder: 叶子文件夹路径
        options: 全流程参数对象（PipelineOptions）
        root_path: 根路径（用于同步索引）
        detector/ocr/translator: 已构造的依赖（None 内部新建，进程内复用）
        progress: 进度追踪器
        cancel_event: 外部取消事件
        config: 多翻译后端配置

    Returns:
        最终的 Project
    """
    leaf_folder = Path(leaf_folder)

    # 阶段开关辅助函数：options.stage_switches 为 None 或 key 缺失时视为 enabled=True
    # 这样旧调用方（stage_switches=None）行为与原版完全一致
    def _stage_enabled(key: str) -> bool:
        ss = options.stage_switches
        if ss is None:
            return True
        switch = ss.get(key)
        return switch is None or switch.enabled

    def _should_pause(key: str) -> bool:
        # 优先检查独立的 pause_after 参数
        pa = options.pause_after
        if pa is not None and pa.get(key, False):
            return True
        # 回退检查 options.stage_switches[key].pause_after
        # 前端 buildStageSwitchesFromUI() 把 pause_after 配置放在 stage_switches 内部，
        # 路由层将空 dict pause_after 转为 None，故必须从 stage_switches 读取才能生效
        ss = options.stage_switches
        if ss is not None:
            switch = ss.get(key)
            if switch is not None and switch.pause_after:
                return True
        return False

    # 将取消事件绑定到 progress，使 extract/translate/embed 循环能感知取消信号
    if progress is not None and cancel_event is not None:
        progress.set_cancel_event(cancel_event)

    # 续做：加载已有项目
    project: Project | None = None
    if options.resume:
        project = load_project(leaf_folder)

    # 阶段1：提取
    # extract 被禁用时保留现有 project.json 不动；若项目未提取过则后续阶段
    # 因缺少 blocks 自然跳过（translate 需 extracted 块，embed 需 translated 块）
    if _stage_enabled(STAGE_KEY_EXTRACT):
        if project is None or not project.images or project.stage == "" or not _has_blocks(project):
            if project is not None and not _has_blocks(project):
                logger.info("项目 blocks 为空，将重新提取")
            logger.info("=== 阶段1：提取 %s ===", leaf_folder)
            with stage_guard(
                "extracting", project, leaf_folder, root_path=root_path,
            ):
                project = extract(
                    leaf_folder,
                    orientation_override=options.orientation_override,
                    detector=detector,
                    ocr=ocr,
                    progress=progress,
                    force=project is None,
                    dilate_px=options.extract.ocr_mask_dilate,
                    ocr_use_mask=options.extract.ocr_use_mask,
                    ocr_backend=options.extract.ocr_backend,
                    paddle_vl_engine=options.extract.paddle_vl_engine,
                    paddle_engine=options.extract.paddle_engine,
                    vl_expand_ratio=options.extract.vl_expand_ratio,
                    bbox_contain_threshold=options.extract.bbox_contain_threshold,
                    bbox_min_side_ratio=options.extract.bbox_min_side_ratio,
                    qwen_vl_ocr=options.extract.qwen_vl_ocr,
                    ppocr_det=options.extract.ppocr_det,
                    enable_skew_detection=options.extract.enable_skew_detection,
                    skew_angle_threshold=options.extract.skew_angle_threshold,
                    ppocr_v6_engine=options.extract.ppocr_v6_engine,
                    corner_trim_ratio=options.extract.corner_trim_ratio,
                )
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
            _save_success_checkpoint(project, STAGE_AWAITING_EXTRACT_REVIEW, leaf_folder, root_path=root_path)
        return project

    # 阶段2：翻译
    # translate 被禁用时保留 translation 为空（不自动用原文填充），
    # embed 阶段遇到空翻译块因 status != STATUS_TRANSLATED 自然跳过
    if _stage_enabled(STAGE_KEY_TRANSLATE):
        # V1.17.7：force_rerun 时强制重新翻译（传 force=True），绕过 stage 判断
        should_translate = project is not None and (
            options.force_rerun or (
                project.stage == ""
                or project.stage == "extracted"
                or project.stage == STAGE_AWAITING_EXTRACT_REVIEW
                or _has_pending_translation(project)
            )
        )
        if should_translate:
            logger.info("=== 阶段2：翻译 %s ===", leaf_folder)
            with stage_guard(
                "translating", project, leaf_folder, root_path=root_path,
            ):
                project = translate(
                    project,
                    ollama_url=options.translate.ollama_url,
                    model=options.translate.model,
                    context_size=options.translate.context_size,
                    translator=options.translate.translator,
                    progress=progress,
                    config=config,
                    force=options.force_rerun,
                )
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
            _save_success_checkpoint(project, STAGE_AWAITING_REVIEW, leaf_folder, root_path=root_path)
        return project

    # V2.1.9：阶段 2.5 — AI 校正（翻译后、嵌字前）
    # correct 阶段被禁用时保留 review_flag 为空，review_flag 的读取方
    # （review-layout.js）遇到 None 自然不显示标记
    corrected_ran = False
    if _stage_enabled(STAGE_KEY_CORRECT):
        # V2.4.4：放宽 stage 白名单，加入 awaiting_review（翻译暂停后只勾校正重跑的
        # 场景）与 corrected（允许重复校正），避免因 stage 不在列表而错误跳过校正。
        should_correct = project is not None and (
            options.force_rerun or (
                project.stage in (
                    "translated", "extracted",
                    STAGE_AWAITING_REVIEW, STAGE_AWAITING_EXTRACT_REVIEW,
                    STAGE_CORRECTED, "",
                )
                and _has_translated_blocks(project)
            )
        )
        if should_correct:
            logger.info("=== 阶段 2.5：自动校正 %s ===", leaf_folder)
            with stage_guard(
                "correcting", project, leaf_folder, root_path=root_path,
            ):
                # V2.4.4：force_rerun 时传 force=True，校正所有已有译文的块
                # （已完成嵌字的块状态为 embedded，默认路径会错误跳过）
                project = correct_stage(project, force=options.force_rerun)
                # V2.4.4：仅当校正实际处理了块（corrected_count>0）才进入校正暂停点。
                # 修复 Bug 2：校正 0 块（无可校正内容）时若仍把 stage 设为 corrected
                # 并返回，会误导前端显示「校正继续」，点击后错误触发嵌字。
                corrected_ran = (
                    project.stage_stats.get("correct", {}).get("corrected_count", 0) > 0
                )
        else:
            logger.info("跳过校正阶段（stage=%s，无待校正块）", project.stage if project else "None")
    else:
        logger.info("correct 阶段已禁用（stage_switches.correct.enabled=False），跳过校正")

    # 校正检查点：校正完成后暂停，由 Web 端查看标记后再继续
    # V2.4.4：仅当校正实际执行（corrected_ran）时才进入校正暂停点。
    # 修复 Bug 2：校正被跳过（should_correct=False）时，若仍因 pause_after 把 stage
    # 设为 corrected 并返回，会误导前端显示「校正继续」，点击后错误触发嵌字。
    if corrected_ran and _should_pause(STAGE_KEY_CORRECT):
        logger.info("校正完成，暂停在校正检查点")
        if project is not None:
            _save_success_checkpoint(project, STAGE_CORRECTED, leaf_folder, root_path=root_path)
        return project

    # 阶段3：嵌字
    # embed 被禁用时不生成导出图，project.stage 保持在翻译后状态
    if _stage_enabled(STAGE_KEY_EMBED):
        # V1.17.7：force_rerun 时强制重新嵌字（传 force=True），绕过 stage=embedded 跳过判断
        should_embed = project is not None and (
            options.force_rerun or (
                project.stage not in ("embedded", STAGE_AWAITING_EMBED_REVIEW)
                or _has_pending_embedding(project)
            )
        )
        if should_embed:
            logger.info("=== 阶段3：嵌字 %s ===", leaf_folder)
            # V1.16：加载无字版项目（若 project.reference_project_path 已配置）
            # 无字版模式下 embed() 自动跳过 inpaint 与 _extract_text_color，
            # 并从无字版项目读取同名图片作为嵌字底图
            reference_project = load_reference_project(project)
            with stage_guard(
                "embedding", project, leaf_folder, root_path=root_path,
            ):
                # 注入运行时 reference_project 到 options.embed
                options.embed.reference_project = reference_project
                # V1.17.7：force_rerun 时强制重新嵌字（传 force=True），并启用重名冲突重命名
                if options.force_rerun:
                    options.embed.force = True
                    options.embed.rename_on_conflict = True
                project = embed(
                    project,
                    options.embed,
                    export_cfg=config,
                )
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
            _save_success_checkpoint(project, STAGE_AWAITING_EMBED_REVIEW, leaf_folder, root_path=root_path)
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
        # DECISION(待产品决策): 独立 export 阶段当前为 placeholder。
        # 导出能力已由 embed 阶段内嵌完成（embed.py 调 project_store.export_dir）。
        # 若确认不需要独立导出阶段，删除本分支与 STAGE_KEY_EXPORT 开关；
        # 若需要，接线 project_store.export_dir 并补 tests/pipeline 用例。
        logger.debug("导出阶段完成（当前为 placeholder，embed 已直接输出到原图同目录）")
    else:
        # V2.1.4：开关禁用 — stage_switches.export.enabled=False
        # export 阶段被禁用：不进行最终导出（保留 _cn 嵌字图在原图同目录）
        logger.info("export 阶段已禁用（stage_switches.export.enabled=False），跳过导出（不输出最终文件夹）")

    # V2.5.6.2：全流程走到末尾（各检查点均未暂停）同样视为成功；排除失败态
    # （embed 内部全块嵌字失败会把 stage 置为 STAGE_FAILED 且已记录 errors），
    # 否则会误清「应当保留」的失败报错。
    if project is not None and project.stage != STAGE_FAILED:
        _save_success_checkpoint(project, None, leaf_folder, root_path=root_path)

    return project


def _save_success_checkpoint(
    project: Project | None,
    stage: str | None,
    leaf_folder: Path,
    root_path: str | Path | None = None,
) -> None:
    """成功到达检查点：更新 stage 并清空历史 project.errors 后持久化。

    V2.5.6.2：project.errors 此前只增不减（失败时 append），导致历史报错
    「永久存在」、成功重跑后前端仍展示旧报错。成功完成某阶段（含各暂停
    检查点）时清空 errors，使报错只反映最近一次运行的结果。
    """
    if project is None:
        return
    changed = False
    if stage is not None:
        project.stage = stage
        changed = True
    if project.errors:
        # 清空历史 project.errors：报错只反映最近一次运行
        project.errors = []
        changed = True
    if changed:
        save_project(project, leaf_folder, root_path=root_path)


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


def load_reference_project(project: Project) -> Project | None:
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
        config: 多翻译后端配置（AppConfig 实例）
        其余参数（corner_trim_ratio / sd_* 等）透传至 PipelineOptions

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
    from ..infrastructure.detection import CTDDetectorBackend
    detector = Detector(backend=CTDDetectorBackend(device=None, input_size=1024))
    ocr = OCR()

    # L1：通过 PipelineOptions 聚合所有参数，消除逐参数透传
    batch_overrides: dict[str, Any] = {
        "ollama_url": ollama_url,
        "model": model,
        "context_size": context_size,
        "font_path": str(font_path) if font_path else "",
        "inpainter_name": inpainter_name,
        "inpainter_device": inpainter_device,
        "orientation_override": orientation_override,
        "output_format": output_format,
        "resume": resume,
        "corner_trim_ratio": corner_trim_ratio,
        "ring_ratio": ring_ratio,
        "keep_clean_image": keep_clean_image,
        "large_image_threshold": large_image_threshold,
        "bbox_side_threshold": bbox_side_threshold,
        "bbox_merge_threshold": bbox_merge_threshold,
        "bbox_sum_threshold": bbox_sum_threshold,
        "topaz_exe_path": topaz_exe_path,
        "sd_num_steps": sd_num_steps,
        "sd_guidance_scale": sd_guidance_scale,
        "sd_prompt": sd_prompt,
        "dialogue_inpainter": dialogue_inpainter,
        "sfx_inpainter": sfx_inpainter,
        "text_type_override": text_type_override,
        "sd_denoise": sd_denoise,
        "sd_mask_dilate_mode": sd_mask_dilate_mode,
        "sd_mask_dilate_ratio": sd_mask_dilate_ratio,
        "sd_mask_dilate_px": sd_mask_dilate_px,
        "sd_color_block_detect": sd_color_block_detect,
        "sd_color_block_grad_threshold": sd_color_block_grad_threshold,
        "sd_color_block_area_ratio": sd_color_block_area_ratio,
        "sd_color_block_min_side": sd_color_block_min_side,
    }
    if sd_color_block_guidances is not None:
        batch_overrides["sd_color_block_guidances"] = sd_color_block_guidances
    if sd_color_block_denoises is not None:
        batch_overrides["sd_color_block_denoises"] = sd_color_block_denoises
    if inpainter_models_dir is not None:
        batch_overrides["inpainter_models_dir"] = str(inpainter_models_dir)
    batch_opts = PipelineOptions.from_config(config or AppConfig(), batch_overrides)
    batch_opts.optimizer = optimizer
    batch_opts.progress = progress

    projects: list[Project] = []
    for idx, leaf in enumerate(leaves):
        logger.info("[%d/%d] 处理 %s", idx + 1, len(leaves), leaf)
        if progress:
            progress.update(idx, len(leaves), f"处理 {leaf.name}", stage="batch")
        try:
            project = run_full_pipeline(
                leaf,
                batch_opts,
                detector=detector,
                ocr=ocr,
                progress=progress,
                config=config,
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



