"""后台任务执行器。

在 ThreadPoolExecutor 中运行 run_full_pipeline / embed，主进程不阻塞。
维护 dict[leaf_folder, TaskStatus] 任务表供 /progress 轮询。

同一项目不可并发执行（start_pipeline / start_embed 内部加锁检查 status），
不同项目可并发；线程池大小默认 2，平衡资源占用与并发能力。

V1.1 新增 BatchTaskManager：包装 TaskManager 提供批量任务队列，按 max_workers
排队执行多个 leaf 任务，单个失败不阻塞其他；维护 BatchStatus 供批量进度总览。
"""
from __future__ import annotations

import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import ensure_hf_home, load_config, resolve_font_path
from ..core.detector import Detector
from ..core.ocr import OCR
from ..exceptions import (
    MangaTranslatorError,
    PipelineCancelled,
    ProjectCorruptedError,
    ProjectIOError,
)
from ..models.text_block import (
    STAGE_AWAITING_EMBED_REVIEW,
    STAGE_AWAITING_EXTRACT_REVIEW,
    STAGE_AWAITING_REVIEW,
)
from ..pipeline.embed import embed
from ..pipeline.runner import _load_reference_project, run_full_pipeline
from ..pipeline.utils import ProgressTracker
from ..storage.project_store import load_project, setup_logging
from .schemas import BatchStatus, LeafBatchStatus

logger = logging.getLogger(__name__)


def _resolve_font(font_path: str | None) -> Path:
    """将请求体中的 font_path 解析为真实路径。

    font_path 为 None / 空字符串时回退到 AppConfig.font_path，
    再回退到内置字体（与 CLI embed / run 命令一致）。
    显式指定但不存在时抛 MangaTranslatorError，避免静默回退掩盖配置错误。
    """
    cfg = load_config()
    if not font_path:
        # 透传给 resolve_font_path：它会在 cfg.font_path 也为空时尝试内置字体
        return resolve_font_path(cfg)
    p = Path(font_path)
    if not p.exists():
        raise MangaTranslatorError(f"请求指定的字体不存在: {p}")
    return p


def _resolve_stroke_params(stroke_width_override: int | None) -> tuple[int, tuple[int, int, int]]:
    """V1.16：解析嵌字描边参数。

    优先使用请求体传入的 stroke_width（非 None），否则回退到 AppConfig.embed_stroke_width。
    颜色统一从 AppConfig.embed_stroke_color 读取，避免请求体与配置页两处颜色配置冲突。

    Args:
        stroke_width_override: 请求体传入的描边宽度，None 表示用 AppConfig 默认值

    Returns:
        (stroke_width, stroke_color) 元组，stroke_color 为 (R, G, B) 整数 tuple
    """
    cfg = load_config()
    width = (
        stroke_width_override
        if stroke_width_override is not None
        else cfg.embed_stroke_width
    )
    # 解析 "R,G,B" 字符串为 tuple；格式非法时回退白色并记录 warning
    color_str = cfg.embed_stroke_color or "255,255,255"
    try:
        parts = [int(c.strip()) for c in color_str.split(",")]
        if len(parts) != 3 or any(not 0 <= v <= 255 for v in parts):
            raise ValueError("RGB 各分量需在 0-255 范围内")
        color = (parts[0], parts[1], parts[2])
    except ValueError as e:
        logger.warning(
            "embed_stroke_color 配置非法 '%s'，回退白色 (255,255,255): %s",
            color_str, e,
        )
        color = (255, 255, 255)
    return max(0, int(width)), color


def _detach_log_handler(handler: logging.Handler | None) -> None:
    """关闭并从 manga_translator logger 移除文件日志 handler。

    任务结束必须移除 handler，否则：
    - 文件句柄泄漏（Windows 上会阻止后续对 run.log 的写入或删除）；
    - 已结束项目的 handler 仍会接收并发运行项目的日志，造成日志串文件。
    """
    if handler is None:
        return
    manga_logger = logging.getLogger("manga_translator")
    try:
        handler.close()
    except OSError:
        # 文件已被外部关闭或不可访问：忽略，仍从 logger 移除
        pass
    manga_logger.removeHandler(handler)


@dataclass
class TaskStatus:
    """单个叶子文件夹的任务状态。

    progress 字段持有独立 ProgressTracker 实例，供进度轮询 API 读取。
    V1.17 新增 error_detail：失败时存储原始异常 message（str(e) 全文），
    供前端错误分类弹窗使用；成功/未启动时为 None。
    """

    leaf: Path
    status: str = "idle"  # idle | running | paused | done | failed | cancelled
    stage: str = ""
    started_at: str | None = None
    finished_at: str | None = None
    error: str | None = None
    error_detail: str | None = None  # V1.17：原始异常 message，供前端错误分类
    progress: ProgressTracker = field(default_factory=ProgressTracker)
    cancel_event: threading.Event = field(default_factory=threading.Event)
    future: Any = field(default=None, compare=False, repr=False)


class TaskManager:
    """后台任务执行器。

    使用 ThreadPoolExecutor 在独立线程运行流水线，主进程不阻塞。
    维护 dict[leaf_folder, TaskStatus] 任务表供轮询。

    同一项目不可并发执行（is_running 检查），不同项目可并发；
    线程池大小默认 2，平衡资源占用与并发能力。
    """

    def __init__(self, max_workers: int = 2):
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="manga-pipeline"
        )
        self._tasks: dict[Path, TaskStatus] = {}
        self._lock = threading.Lock()

    def get_status(self, leaf: Path) -> TaskStatus:
        """获取任务状态，不存在则返回 idle 默认状态。"""
        with self._lock:
            if leaf not in self._tasks:
                return TaskStatus(leaf=leaf)
            return self._tasks[leaf]

    def is_running(self, leaf: Path) -> bool:
        """任务是否正在运行。"""
        status = self.get_status(leaf)
        return status.status == "running"

    def get_running_leaves(self) -> list[Path]:
        """返回所有 status == 'running' 的 leaf 路径列表。

        用于列表页 / 树过滤场景：前端可仅展示「运行中」任务，
        避免遍历所有 leaf 重复调用 get_status。
        """
        with self._lock:
            return [
                leaf for leaf, status in self._tasks.items()
                if status.status == "running"
            ]

    def cancel(self, leaf: Path) -> bool:
        """协作式中止任务。返回是否成功发送中止信号。

        三步顺序：
        1. cancel_event.set() — 让 runner 在下一循环检查点抛出 PipelineCancelled
        2. future.cancel() — 防止还在队列中未开始的任务
        3. status.status = "cancelled" — 同步标记状态，前端立即感知
        """
        with self._lock:
            status = self._tasks.get(leaf)
            if status is None or status.status != "running":
                return False
            status.cancel_event.set()
            if status.future is not None:
                status.future.cancel()
            # 同步标记状态，前端轮询能立即感知；
            # 子线程的 except PipelineCancelled 分支会做持久化 stage=cancelled
            status.status = "cancelled"
            return True

    def clear_status(self, leaf: Path) -> None:
        """清理指定项目的任务状态记录。

        V1.16.9：用于「删除记录重新开始」场景。delete_project_record 端点删除
        磁盘 .manga_translator/ 元数据后，内存任务表也应同步清理，否则前端
        pollProgress 仍查到旧 task_status（paused/cancelled），按钮不复位为「开始」。
        """
        with self._lock:
            self._tasks.pop(leaf, None)

    def start_pipeline(
        self, leaf: Path, cfg: dict, review_checkpoint: bool = True,
        extract_checkpoint: bool = False, embed_checkpoint: bool = False,
    ) -> bool:
        """启动 extract→translate 流水线。返回是否成功提交。

        加锁检查任务表：若该项目已存在 running 任务则返回 False；
        否则创建 TaskStatus(status=running) 并提交到线程池异步执行。
        锁内直接检查 _tasks dict 而非调用 is_running，避免锁重入。
        """
        with self._lock:
            existing = self._tasks.get(leaf)
            if existing is not None and existing.status == "running":
                return False
            status = TaskStatus(
                leaf=leaf,
                status="running",
                stage="starting",
                started_at=datetime.now().isoformat(timespec="seconds"),
            )
            self._tasks[leaf] = status
        # 锁外提交，避免阻塞主线程；status 引用由闭包持有供子线程更新
        future = self._executor.submit(
            self._run_pipeline, leaf, cfg, review_checkpoint, status,
            extract_checkpoint, embed_checkpoint,
        )
        status.future = future
        return True

    def _run_pipeline(
        self, leaf: Path, cfg: dict, review_checkpoint: bool, status: TaskStatus,
        extract_checkpoint: bool = False, embed_checkpoint: bool = False,
    ) -> None:
        """流水线执行体：在子线程内运行 run_full_pipeline。

        所有异常被捕获并记入 status.error，避免 ThreadPoolExecutor 吞异常。
        review_checkpoint 且翻译完成时暂停在 awaiting_review，否则标记 done。
        font_path 为 None 时通过 _resolve_font 解析为真实路径，与 CLI 行为一致。

        V1.1：从 cfg 读取 stage_switches / pause_after 透传给 run_full_pipeline，
        支持批量启动端点（BatchStartRequest）下发的阶段开关；旧调用方不传这两个
        字段时 cfg.get 返回 None，run_full_pipeline 内部兼容逻辑接管，行为不变。

        日志：执行前挂载 FileHandler 写入 leaf/.manga_translator/run.log，
        供「查看完整日志」端点（GET /api/projects/{leaf}/logs）读取；
        任务结束后移除 handler 释放文件句柄，避免日志串入并发项目。
        """
        log_handler: logging.Handler | None = None
        try:
            # 先挂载文件日志，确保后续所有步骤（含失败路径）的日志都被持久化
            log_handler = setup_logging(leaf)
            # 加载 OCR 模型前设置 HF 环境变量（HF_HOME + 国内镜像）
            ensure_hf_home(load_config())
            font_path = _resolve_font(cfg.get("font_path"))
            # V1.16：解析描边参数；cfg.stroke_width 为 None 时回退 AppConfig 默认值
            stroke_width, stroke_color = _resolve_stroke_params(cfg.get("stroke_width"))
            run_full_pipeline(
                leaf,
                ollama_url=cfg["ollama_url"],
                model=cfg["model"],
                context_size=cfg["context_size"],
                font_path=font_path,
                inpainter_name=cfg.get("inpainter_name", "white"),
                inpainter_device=cfg.get("inpainter_device", "auto"),
                inpainter_models_dir=cfg.get("inpainter_models_dir"),
                output_format=cfg.get("output_format", "keep"),
                orientation_override=cfg.get("orientation_override"),
                progress=status.progress,
                resume=True,
                review_checkpoint=review_checkpoint,
                extract_checkpoint=extract_checkpoint,
                embed_checkpoint=embed_checkpoint,
                cancel_event=status.cancel_event,
                stage_switches=cfg.get("stage_switches"),
                pause_after=cfg.get("pause_after"),
                stroke_width=stroke_width,
                stroke_color=stroke_color,
                # V1.16.1：透传 AppConfig 让 embed 按命名规则导出到同层级文件夹
                config=load_config(),
            )
            proj = load_project(leaf)
            final_stage = proj.stage if proj else ""
            # V1.16.6 修复：直接检查 final_stage 是否为任一暂停态，不依赖 checkpoint 标志。
            # 前端通过 pause_after / stage_switches 触发暂停（V1.1 机制），
            # 但 start 端点的 extract_checkpoint/embed_checkpoint 派生自旧 checkpoints 字段，
            # 二者不同步导致 extract/embed 暂停被误标为 done，前端「校正继续」按钮不显示。
            # 改为以 stage 为准：pipeline 暂停时 stage 必为 awaiting_*_review，
            # 完成时 stage 为 embedded/exported，无需 checkpoint 标志参与判断。
            if final_stage in (
                STAGE_AWAITING_REVIEW,
                STAGE_AWAITING_EXTRACT_REVIEW,
                STAGE_AWAITING_EMBED_REVIEW,
            ):
                status.status = "paused"
            else:
                status.status = "done"
            status.stage = final_stage
        except PipelineCancelled:
            logger.info("流水线已中止: %s", leaf)
            status.status = "cancelled"
            status.stage = "cancelled"
            # 保存已完成阶段
            try:
                proj = load_project(leaf)
                if proj:
                    proj.stage = "cancelled"
                    from ..storage.project_store import save_project
                    save_project(proj, leaf)
            except (ProjectIOError, ProjectCorruptedError) as save_err:
                # 持久化取消状态失败不应掩盖原始的 PipelineCancelled
                logger.warning("保存 cancelled 状态失败 %s: %s", leaf, save_err)
        except (MangaTranslatorError, ProjectIOError, ProjectCorruptedError) as e:
            # 捕获具体业务异常：避免吞未预期错误，同时记入 status.error 供前端展示
            # V1.17：error_detail 存储原始 str(e)，供前端按关键词分类弹窗
            logger.exception("流水线执行失败: %s", e)
            status.status = "failed"
            status.error = f"{type(e).__name__}: {e}"
            status.error_detail = str(e)
            # V1.16：保存项目失败状态，确保项目列表仍可见
            try:
                proj = load_project(leaf)
                if proj is not None:
                    proj.stage = "failed"
                    from ..storage.project_store import save_project
                    save_project(proj, leaf)
            except (ProjectIOError, ProjectCorruptedError) as save_err:
                logger.warning("保存 failed 状态失败 %s: %s", leaf, save_err)
        finally:
            status.finished_at = datetime.now().isoformat(timespec="seconds")
            _detach_log_handler(log_handler)

    def start_embed(self, leaf: Path, cfg: dict) -> bool:
        """从 awaiting_review 触发嵌字。返回是否成功提交。

        加锁检查任务表：若该项目已存在 running 任务则返回 False；
        否则创建 TaskStatus(status=running, stage=embedding) 并提交到线程池。
        """
        with self._lock:
            existing = self._tasks.get(leaf)
            if existing is not None and existing.status == "running":
                return False
            status = TaskStatus(
                leaf=leaf,
                status="running",
                stage="embedding",
                started_at=datetime.now().isoformat(timespec="seconds"),
            )
            self._tasks[leaf] = status
        future = self._executor.submit(self._run_embed, leaf, cfg, status)
        status.future = future
        return True

    def _run_embed(self, leaf: Path, cfg: dict, status: TaskStatus) -> None:
        """嵌字执行体：在子线程内运行 embed(only_reviewed=True)。

        所有异常被捕获并记入 status.error。成功后 status=done / stage=embedded。
        font_path 为 None 时通过 _resolve_font 解析为真实路径，与 CLI 行为一致。

        V1.16：从 project.reference_project_path 加载无字版项目并透传给 embed()，
        同时透传 stroke_width / stroke_color 让嵌字渲染黑白双层效果。

        日志：与 _run_pipeline 一致，挂载 FileHandler 写入 run.log 供日志端点读取。
        """
        log_handler: logging.Handler | None = None
        try:
            log_handler = setup_logging(leaf)
            proj = load_project(leaf)
            if proj is None:
                raise MangaTranslatorError("项目不存在")
            font_path = _resolve_font(cfg.get("font_path"))
            # V1.16：解析描边参数与无字版项目
            stroke_width, stroke_color = _resolve_stroke_params(cfg.get("stroke_width"))
            reference_project = _load_reference_project(proj)
            # V1.16.1：加载 AppConfig 透传给 embed，按命名规则计算导出目录
            app_cfg = load_config()
            embed(
                proj,
                font_path=font_path,
                inpainter_name=cfg.get("inpainter_name", "white"),
                inpainter_device=cfg.get("inpainter_device", "auto"),
                inpainter_models_dir=cfg.get("inpainter_models_dir"),
                output_format=cfg.get("output_format", "keep"),
                progress=status.progress,
                only_reviewed=True,
                cancel_event=status.cancel_event,
                reference_project=reference_project,
                stroke_width=stroke_width,
                stroke_color=stroke_color,
                export_cfg=app_cfg,
            )
            status.status = "done"
            status.stage = "embedded"
        except PipelineCancelled:
            logger.info("嵌字已中止: %s", leaf)
            status.status = "cancelled"
            status.stage = "cancelled"
        except (MangaTranslatorError, ProjectIOError, ProjectCorruptedError, RuntimeError, OSError, ValueError) as e:
            logger.exception("嵌字执行失败: %s", e)
            status.status = "failed"
            status.error = f"{type(e).__name__}: {e}"
            status.error_detail = str(e)
            # V1.16：保存项目失败状态，确保项目列表仍可见
            try:
                proj = load_project(leaf)
                if proj is not None:
                    proj.stage = "failed"
                    from ..storage.project_store import save_project
                    save_project(proj, leaf)
            except (ProjectIOError, ProjectCorruptedError) as save_err:
                logger.warning("保存 failed 状态失败 %s: %s", leaf, save_err)
        finally:
            status.finished_at = datetime.now().isoformat(timespec="seconds")
            _detach_log_handler(log_handler)

    def shutdown(self) -> None:
        """关闭线程池，释放后台线程资源。"""
        self._executor.shutdown(wait=False)


# 批量任务轮询 TaskManager 状态的间隔：500ms 平衡响应速度与 CPU 开销
# 过短会占用大量 CPU 进行无意义轮询，过长导致 BatchStatus 更新滞后
_BATCH_POLL_INTERVAL_SECONDS = 0.5


class BatchTaskManager:
    """批量任务管理器：包装 TaskManager，按 max_workers 排队执行多个 leaf 任务。

    设计要点：
    - 使用独立 ThreadPoolExecutor 控制批量并发上限，避免单个 batch 占满
      TaskManager 的线程池导致其他单项目任务无法执行
    - 每个 leaf 任务通过 TaskManager.start_pipeline 排队，由 TaskManager 实际执行；
      本类仅维护批量级状态（BatchStatus / LeafBatchStatus）与排队调度
    - 单个 leaf 任务失败不阻塞队列中其他任务：捕获具体业务异常后标记 failed

    并发模型：
        BatchTaskManager 线程池（max_workers=N）→ 提交到 TaskManager 线程池（max_workers=M）
        实际并发上限由 TaskManager 的 max_workers 决定（M），BatchTaskManager 的 max_workers
        仅控制同时「排队 + 轮询」的 leaf 数量；建议 N ≤ M 避免线程空转轮询
    """

    def __init__(
        self,
        task_manager: TaskManager,
        max_workers: int = 2,
        poll_interval: float = _BATCH_POLL_INTERVAL_SECONDS,
    ):
        self._task_manager = task_manager
        self._max_workers = max_workers
        # S2-9：轮询间隔由配置传入，默认保留 _BATCH_POLL_INTERVAL_SECONDS
        self._poll_interval = poll_interval
        # 独立线程池：每个 leaf 任务占用一个线程负责提交 + 轮询，避免阻塞主进程
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="manga-batch"
        )
        self._batches: dict[str, BatchStatus] = {}
        self._lock = threading.Lock()

    def start_batch(
        self,
        leaf_paths: list[str],
        pipeline_config: dict,
        stage_switches: dict | None = None,
        pause_after: dict | None = None,
    ) -> str:
        """排队批量任务，返回 batch_id。

        为每个 leaf 创建 LeafBatchStatus(pending)，提交到线程池异步执行。
        batch_id 用时间戳 + 短 uuid 生成，避免并发冲突且便于日志检索。

        Args:
            leaf_paths: 叶子文件夹相对 root 的路径列表（POSIX 风格）
            pipeline_config: 流水线配置字典（ollama_url / model / font_path 等）
            stage_switches: 阶段开关；None 表示全阶段启用
            pause_after: 阶段后暂停配置；None 表示不暂停

        Returns:
            batch_id 字符串，用于后续查询批量进度与取消
        """
        batch_id = (
            f"batch_{datetime.now().strftime('%Y%m%d%H%M%S')}_"
            f"{uuid.uuid4().hex[:8]}"
        )
        # 初始化所有 leaf 为 pending，便于前端立即渲染完整列表
        leaf_statuses = {
            leaf: LeafBatchStatus(leaf=leaf, status="pending")
            for leaf in leaf_paths
        }
        status = BatchStatus(
            batch_id=batch_id,
            total=len(leaf_paths),
            pending=len(leaf_paths),
            leaf_statuses=leaf_statuses,
        )
        with self._lock:
            self._batches[batch_id] = status

        # 每个 leaf 提交一个独立 future：线程内调用 TaskManager.start_pipeline
        # 并轮询其状态直到终态，从而把单 leaf 生命周期映射到 LeafBatchStatus
        for leaf in leaf_paths:
            self._executor.submit(
                self._run_single,
                batch_id,
                leaf,
                pipeline_config,
                stage_switches,
                pause_after,
            )
        return batch_id

    def _run_single(
        self,
        batch_id: str,
        leaf: str,
        pipeline_config: dict,
        stage_switches: dict | None,
        pause_after: dict | None,
    ) -> None:
        """单个 leaf 任务的执行体：提交到 TaskManager 并轮询直到终态。

        状态机：pending → running → done/failed/cancelled。
        提交失败（已有同名任务在跑）时直接标记 failed，不阻塞队列其他任务。
        仅捕获具体业务异常，避免吞未预期错误；轮询期间线程阻塞，故每个 leaf
        占用本线程池一个线程直到 TaskManager 任务结束。
        """
        leaf_path = Path(leaf)

        # 标记 running：在锁内同步更新计数，避免与 get_batch_status 竞态
        with self._lock:
            batch = self._batches[batch_id]
            leaf_status = batch.leaf_statuses[leaf]
            leaf_status.status = "running"
            batch.pending -= 1
            batch.running += 1

        try:
            # 把 stage_switches / pause_after 放入 cfg，由 TaskManager._run_pipeline
            # 透传给 run_full_pipeline；review_checkpoint=False 让 pause_after 接管暂停
            cfg = dict(pipeline_config)
            if stage_switches is not None:
                cfg["stage_switches"] = stage_switches
            if pause_after is not None:
                cfg["pause_after"] = pause_after

            submitted = self._task_manager.start_pipeline(
                leaf_path, cfg, review_checkpoint=False,
            )
            if not submitted:
                # 已有同名任务在跑：标记 failed 避免阻塞队列其他任务
                # 不抛异常，因为这是预期的资源冲突而非程序错误
                with self._lock:
                    batch = self._batches[batch_id]
                    leaf_status = batch.leaf_statuses[leaf]
                    leaf_status.status = "failed"
                    leaf_status.error = "项目已有任务在运行，未提交"
                    batch.running -= 1
                    batch.failed += 1
                return

            # 轮询 TaskManager 状态直到终态
            # paused 也视为终态：阶段暂停是预期行为，前端可触发后续阶段
            while True:
                task_status = self._task_manager.get_status(leaf_path)
                if task_status.status in ("done", "failed", "cancelled", "paused"):
                    break
                threading.Event().wait(_BATCH_POLL_INTERVAL_SECONDS)

            # 同步最终状态到 LeafBatchStatus
            with self._lock:
                batch = self._batches[batch_id]
                leaf_status = batch.leaf_statuses[leaf]
                batch.running -= 1
                if task_status.status == "done":
                    leaf_status.status = "done"
                    batch.done += 1
                elif task_status.status == "paused":
                    # 阶段暂停视为成功完成本批次调度：前端可基于 project.stage
                    # 判断后续是否需要触发下一阶段
                    leaf_status.status = "done"
                    batch.done += 1
                elif task_status.status == "cancelled":
                    leaf_status.status = "cancelled"
                    batch.failed += 1
                else:
                    leaf_status.status = "failed"
                    leaf_status.error = task_status.error
                    batch.failed += 1
        except (MangaTranslatorError, ProjectIOError, ProjectCorruptedError) as e:
            # 捕获具体业务异常：单个 leaf 失败不应阻塞队列中其他任务
            # start_pipeline 不抛业务异常（返回 bool），此处主要防御 _run_single
            # 内部调用的其他可能抛业务异常的代码路径
            logger.error("批量任务 %s 中 leaf %s 失败: %s", batch_id, leaf, e)
            with self._lock:
                batch = self._batches[batch_id]
                leaf_status = batch.leaf_statuses[leaf]
                if leaf_status.status == "running":
                    batch.running -= 1
                leaf_status.status = "failed"
                leaf_status.error = f"{type(e).__name__}: {e}"
                batch.failed += 1
        except PipelineCancelled as e:
            # 取消信号由 TaskManager.cancel 触发，本路径仅在 _run_single 内部
            # 直接捕获到 PipelineCancelled 时进入（理论上不会发生，因 start_pipeline
            # 不抛此异常，但保留防御性处理避免线程异常退出）
            logger.info("批量任务 %s 中 leaf %s 已取消", batch_id, leaf)
            with self._lock:
                batch = self._batches[batch_id]
                leaf_status = batch.leaf_statuses[leaf]
                if leaf_status.status == "running":
                    batch.running -= 1
                leaf_status.status = "cancelled"
                batch.failed += 1

    def get_batch_status(self, batch_id: str) -> BatchStatus | None:
        """查询批量进度。返回 None 表示 batch_id 不存在（已过期或未创建）。"""
        with self._lock:
            return self._batches.get(batch_id)

    def cancel_batch(self, batch_id: str) -> bool:
        """取消批量任务（已完成的不可取消）。

        遍历 batch 中所有 running/pending 的 leaf，调用 TaskManager.cancel；
        已 done/failed/cancelled 的 leaf 跳过，保留其原状态供进度回顾。

        Returns:
            True 表示至少取消了一个 leaf；False 表示 batch 不存在或已全部终态
        """
        with self._lock:
            batch = self._batches.get(batch_id)
            if batch is None:
                return False
            # 没有可取消的任务（全部已终态）
            if batch.running == 0 and batch.pending == 0:
                return False
            # 收集需要取消的 leaf：锁内快照，避免遍历时其他线程修改
            leaves_to_cancel = [
                (leaf, ls.status)
                for leaf, ls in batch.leaf_statuses.items()
                if ls.status in ("pending", "running")
            ]
            # 锁内同步更新 pending/running 计数与 leaf 状态，
            # 避免 _run_single 轮询到 done 前 cancel_batch 重复减计数
            for leaf, old_status in leaves_to_cancel:
                ls = batch.leaf_statuses[leaf]
                if old_status == "pending":
                    batch.pending -= 1
                elif old_status == "running":
                    batch.running -= 1
                ls.status = "cancelled"
                batch.failed += 1

        # 锁外调用 TaskManager.cancel 避免锁重入（cancel 内部不持有本类锁）
        # running 的 leaf 由 TaskManager.cancel 设置 cancel_event 协作式中止；
        # pending 的 leaf 在 _run_single 中调用 start_pipeline 时会被 TaskManager
        # 的 is_running 检查拦截（若该 leaf 此前已被取消，状态为 cancelled）
        for leaf, _old in leaves_to_cancel:
            self._task_manager.cancel(Path(leaf))
        return True

    def shutdown(self) -> None:
        """关闭批量线程池，释放后台线程资源。

        注意：不会取消正在运行的 leaf 任务，因其由 TaskManager 管理；
        调用方应先调用 cancel_batch 再 shutdown，或由 TaskManager.shutdown 接管。
        """
        self._executor.shutdown(wait=False)


# 模块级 Detector / OCR 单例缓存，配合 get_detector_and_ocr() 使用。
# 设计为模块级而非 TaskManager 实例字段：单例的生命周期应独立于 TaskManager，
# 避免热重载或替换 TaskManager 时丢失已加载的模型权重；同时让重提取路由等
# 非流水线调用方也能复用同一份模型，避免重复加载（~76MB 检测器 + manga-ocr）。
_detector_singleton: Detector | None = None
_ocr_singleton: OCR | None = None
_detector_ocr_lock = threading.Lock()


def get_detector_and_ocr() -> tuple[Detector, OCR]:
    """获取进程级单例 Detector 与 OCR 实例（方案 A）。

    Detector / OCR 内部均为懒加载：__init__ 仅创建 Python 对象，首次调用
    detect() / recognize() 时才真正加载模型权重，故此处提前创建实例不会
    引入初始化耗时，仅在真正使用时才付出加载成本。

    线程安全：用模块级 Lock 保护单例赋值，避免并发请求触发重复加载导致
    显存与权重重复占用。已加载后并发读取无需加锁，但为简化实现仍走同一锁，
    临界区极短（仅判断 None）不构成性能瓶颈。

    HF 环境变量：manga-ocr 默认从 HuggingFace 下载，下载位置由 HF_HOME
    控制，故每次确保已加载（首次或环境变更）前调用 ensure_hf_home。
    """
    global _detector_singleton, _ocr_singleton
    # 提前 ensure_hf_home：避免在锁内调用 load_config 拖长临界区
    ensure_hf_home(load_config())
    with _detector_ocr_lock:
        if _detector_singleton is None:
            _detector_singleton = Detector()
        if _ocr_singleton is None:
            _ocr_singleton = OCR()
        return _detector_singleton, _ocr_singleton
