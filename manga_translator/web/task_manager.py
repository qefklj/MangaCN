"""单项目后台任务执行器。

在 ThreadPoolExecutor 中运行 run_full_pipeline / embed，主进程不阻塞。
维护 dict[leaf_folder, TaskStatus] 任务表供 /progress 轮询。

同一项目不可并发执行（start_pipeline / start_embed 内部加锁检查 status），
不同项目可并发；线程池大小默认 2，平衡资源占用与并发能力。

从原 web/tasks.py 拆分，L3 进一步拆分：TaskStatus → task_registry.py，
LogSSEHandler → log_sse_handler.py，SSE 订阅 → sse_hub.py。
tasks.py 保留为 re-export 入口保持 import 兼容：
`from manga_translator.web.tasks import TaskManager` 仍可用。
"""

from __future__ import annotations

import asyncio
import logging
import queue as thread_queue
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from ..config import ensure_hf_home, load_config, resolve_font_path
from ..core.detector import Detector
from ..core.engine_registry import get_engine  # M5：引擎注册表
from ..core.image_optimizer import build_optimizer  # V2.1.13
from ..core.manga_ocr import OCR
from ..exceptions import (
    MangaTranslatorError,
    PipelineCancelled,
    ProjectCorruptedError,
    ProjectIOError,
)
from ..logging_setup import setup_logging
from ..models.options import EmbedOptions, PipelineOptions
from ..models.stage import STAGE_KEY_EMBED, STAGE_KEY_EXTRACT, STAGE_KEY_TRANSLATE
from ..models.text_block import (
    STAGE_AWAITING_EMBED_REVIEW,
    STAGE_AWAITING_EXTRACT_REVIEW,
    STAGE_AWAITING_REVIEW,
    STAGE_CANCELLED,
    STAGE_CORRECTED,
    STAGE_FAILED,
)
from ..pipeline.embed import embed
from ..pipeline.runner import load_reference_project, run_full_pipeline
from ..pipeline.utils import ProgressTracker
from ..storage.project_store import load_project
from .log_sse_handler import LogSSEHandler
from .services.render_params import resolve_font, resolve_stroke_params
from .sse_hub import SSEHub
from .task_registry import TaskStatus, _detach_log_handler

logger = logging.getLogger(__name__)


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
        # SSE 发布订阅中心（抽出为独立模块）
        self._sse_hub = SSEHub()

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
                leaf
                for leaf, status in self._tasks.items()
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
        # V1.17.11：SSE 推送 cancelled 状态（锁外调用避免 IO 持锁）
        snapshot = self._build_progress_snapshot(leaf)
        self._sse_hub._notify(leaf, snapshot)
        return True

    # ---- V1.17.11：SSE 发布订阅（委托给 _sse_hub）----

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        """延迟捕获事件循环引用。"""
        return self._sse_hub._ensure_loop()

    async def subscribe(self, leaf: Path) -> asyncio.Queue:
        """订阅指定项目的状态事件，返回 asyncio.Queue（供 SSE 端点使用）。"""
        return await self._sse_hub.subscribe(leaf)

    def unsubscribe(self, leaf: Path, q: asyncio.Queue) -> None:
        """取消 asyncio 订阅。"""
        self._sse_hub.unsubscribe(leaf, q)

    def subscribe_threadsafe(self, leaf: Path) -> thread_queue.Queue:
        """子线程订阅专用：返回 thread-safe queue。"""
        return self._sse_hub.subscribe_threadsafe(leaf)

    def unsubscribe_threadsafe(self, leaf: Path, q: thread_queue.Queue) -> None:
        """子线程取消订阅。"""
        self._sse_hub.unsubscribe_threadsafe(leaf, q)

    # ---- V2.1.7.3：日志 SSE 订阅（委托给 _sse_hub）----

    async def subscribe_logs(self, leaf: Path) -> asyncio.Queue:
        """订阅指定项目的日志事件，返回 asyncio.Queue（供日志 SSE 端点使用）。"""
        return await self._sse_hub.subscribe_logs(leaf)

    def unsubscribe_logs(self, leaf: Path, q: asyncio.Queue) -> None:
        """取消日志订阅。SSE 端点断开时调用。"""
        self._sse_hub.unsubscribe_logs(leaf, q)

    def _notify_logs(self, leaf: Path, formatted_msg: str) -> None:
        """向日志订阅者推送一条格式化日志消息。"""
        self._sse_hub._notify_logs(leaf, formatted_msg)

    def _build_progress_snapshot(self, leaf: Path) -> dict:
        """构建进度快照，供 SSE _notify 与 GET /progress 端点复用。

        返回 dict 结构与 ProgressResponse 字段一致，避免两处实现漂移。
        V2.0.7：透传 stage_stats，供前端状态框渲染各阶段统计。
        """
        status = self.get_status(leaf)
        proj = load_project(leaf)
        errors = proj.errors if proj else []
        stage_stats = proj.stage_stats if proj else {}
        return {
            "stage": status.stage or (proj.stage if proj else ""),
            "current": status.progress.current,
            "total": status.progress.total,
            "message": status.progress.message,
            "ratio": status.progress.ratio,
            "task_status": status.status,
            "errors": errors,
            "error_detail": status.error_detail,
            "stage_stats": stage_stats,
        }

    def _notify(self, leaf: Path) -> None:
        """向订阅者推送当前快照。

        构建快照后委托给 SSEHub 分发。无订阅者时 SSEHub._notify 内部短路。
        """
        snapshot = self._build_progress_snapshot(leaf)
        self._sse_hub._notify(leaf, snapshot)

    def _make_progress_callback(self, leaf: Path):
        """创建进度回调：ProgressTracker.update/increment 时触发 _notify。

        ProgressTracker 已有 callback 调用点（pipeline/utils.py），
        注入后无需修改 runner / embed 即可实现进度增量自动通知。
        """

        def _cb(_current: int, _total: int, _message: str) -> None:
            self._notify(leaf)

        return _cb

    def is_leaf_cleared(self, leaf: Path) -> bool:
        """leaf 是否已被 clear_status 清理（不在 _tasks 中）。供 SSE 端点退出检测。"""
        with self._lock:
            return leaf not in self._tasks

    def clear_status(self, leaf: Path) -> None:
        """清理指定项目的任务状态记录与所有订阅者。

        V1.16.9：用于「删除记录重新开始」场景。
        V1.17.11：扩展为同步清理 _subscribers / _threadsafe_subscribers，
        并向所有订阅者投递 None 哨兵，让 SSE 端点退出。
        V2.1.7.3：同步清理 _log_subscribers，让日志 SSE 端点退出。
        L3：清理 _tasks 后委托 SSEHub 处理订阅者清理。
        """
        with self._lock:
            self._tasks.pop(leaf, None)
        # 委托 SSEHub 清理所有订阅者并投递哨兵
        self._sse_hub.clear_status(leaf)

    def start_pipeline(
        self,
        leaf: Path,
        cfg: dict,
        review_checkpoint: bool = True,
        extract_checkpoint: bool = False,
        embed_checkpoint: bool = False,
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
            # V1.17.11：注入进度回调，update/increment 时自动 _notify
            status.progress = ProgressTracker(
                callback=self._make_progress_callback(leaf)
            )
            self._tasks[leaf] = status
        # 锁外提交，避免阻塞主线程；status 引用由闭包持有供子线程更新
        future = self._executor.submit(
            self._run_pipeline,
            leaf,
            cfg,
            review_checkpoint,
            status,
            extract_checkpoint,
            embed_checkpoint,
        )
        status.future = future
        return True

    def _run_pipeline(
        self,
        leaf: Path,
        cfg: dict,
        review_checkpoint: bool,
        status: TaskStatus,
        extract_checkpoint: bool = False,
        embed_checkpoint: bool = False,
    ) -> None:
        """流水线执行体：在子线程内运行 run_full_pipeline。

        所有异常被捕获并记入 status.error，避免 ThreadPoolExecutor 吞异常。
        review_checkpoint 且翻译完成时暂停在 awaiting_review，否则标记 done。
        font_path 为 None 时通过 resolve_font 解析为真实路径，与 CLI 行为一致。

        V1.1：从 cfg 读取 stage_switches / pause_after 透传给 run_full_pipeline，
        支持批量启动端点（BatchStartRequest）下发的阶段开关；旧调用方不传这两个
        字段时 cfg.get 返回 None，run_full_pipeline 内部兼容逻辑接管，行为不变。

        日志：执行前挂载 FileHandler 写入 leaf/.manga_translator/run.log，
        供「查看完整日志」端点（GET /api/projects/{leaf}/logs）读取；
        任务结束后移除 handler 释放文件句柄，避免日志串入并发项目。

        V2.1.7.3：额外挂载 LogSSEHandler，日志产生时通过 TaskManager._notify_logs
        推送给 SSE 订阅者，替代每秒轮询 run.log 文件的方式。

        M5：引擎注册表统一管理所有引擎单例与工厂。
        L1：通过 PipelineOptions 聚合所有参数，消除逐参数透传。
        """
        log_handler: logging.Handler | None = None
        sse_handler: LogSSEHandler | None = None
        try:
            # 先挂载文件日志，确保后续所有步骤（含失败路径）的日志都被持久化
            log_handler = setup_logging(leaf)
            # V2.1.7.3：挂载 SSE 日志 handler，实时推送给前端
            sse_handler = LogSSEHandler(leaf, self)
            logging.getLogger("manga_translator").addHandler(sse_handler)
            # 加载 OCR 模型前设置 HF 环境变量（HF_HOME + 国内镜像）
            ensure_hf_home(load_config())
            app_cfg = load_config()

            # L1：通过 PipelineOptions 聚合所有参数
            options = PipelineOptions.from_config(app_cfg, cfg)

            # ---- 流程控制：checkpoint 标志 → pause_after ----
            pause_after: dict[str, bool] = {}
            if review_checkpoint:
                pause_after[STAGE_KEY_TRANSLATE] = True
            if extract_checkpoint:
                pause_after[STAGE_KEY_EXTRACT] = True
            if embed_checkpoint:
                pause_after[STAGE_KEY_EMBED] = True
            # 合并 cfg 中的 pause_after（如批量启动端点下发）
            cfg_pause = cfg.get("pause_after")
            if cfg_pause:
                pause_after.update(cfg_pause)
            if pause_after:
                options.pause_after = pause_after

            options.force_rerun = cfg.get("force_rerun", False)

            # ---- 字体路径（特殊解析：None → AppConfig → 内置字体） ----
            font_path = resolve_font(cfg.get("font_path"))
            options.embed.font_path = font_path
            options.font_path = font_path

            # ---- 描边参数（特殊解析：字符串 → tuple） ----
            stroke_width, stroke_color = resolve_stroke_params(cfg.get("stroke_width"))
            options.embed.stroke_width = stroke_width
            options.embed.stroke_color = stroke_color

            # ---- OCR 后端解析 ----
            ocr_backend_val = cfg.get("ocr_backend")
            if ocr_backend_val is None:
                ocr_backend_val = app_cfg.ocr_backend
            options.extract.ocr_backend = ocr_backend_val
            logger.info("OCR 后端选择: %s", ocr_backend_val)

            # ---- 引擎实例（注册表获取） ----
            options.extract.paddle_engine = (
                get_engine("paddleocr", app_cfg) if ocr_backend_val == "paddleocr" else None
            )
            options.extract.paddle_vl_engine = (
                get_engine("paddleocr_vl_manga", app_cfg)
                if ocr_backend_val == "paddleocr_vl_manga"
                else None
            )
            options.extract.qwen_vl_ocr = (
                get_engine(ocr_backend_val, app_cfg)
                if ocr_backend_val in ("qwen3_vl_4b", "qwen3_vl_8b")
                else None
            )
            options.extract.ppocr_v6_engine = (
                get_engine("ppocrv6", app_cfg) if ocr_backend_val == "ppocrv6" else None
            )

            # ---- 倾斜文本检测 ----
            enable_skew_detection = bool(
                cfg.get("enable_skew_detection", app_cfg.enable_skew_detection)
            )
            raw_skew = cfg.get("skew_angle_threshold", app_cfg.skew_angle_threshold)
            skew_angle_threshold = float(raw_skew) if raw_skew is not None else 5.0
            options.extract.enable_skew_detection = enable_skew_detection
            options.extract.skew_angle_threshold = skew_angle_threshold
            if enable_skew_detection:
                logger.info("倾斜文本检测已启用，阈值: %.1f°", skew_angle_threshold)
            options.extract.ppocr_det = (
                get_engine("ppocr_det", app_cfg) if enable_skew_detection else None
            )

            # ---- 图像优化器 ----
            options.optimizer = build_optimizer(app_cfg, cfg)
            options.embed.optimizer = options.optimizer

            logger.info("L1-DEBUG: 即将调用 run_full_pipeline leaf=%s", leaf)
            run_full_pipeline(
                leaf,
                options,
                progress=status.progress,
                cancel_event=status.cancel_event,
                config=app_cfg,
            )
            logger.info("L1-DEBUG: run_full_pipeline 返回，stage=%s", status.stage)
            proj = load_project(leaf)
            final_stage = proj.stage if proj else ""
            # V1.16.6 修复：直接检查 final_stage 是否为任一暂停态，不依赖 checkpoint 标志。
            # 前端通过 pause_after / stage_switches 触发暂停（V1.1 机制），
            # 但 start 端点的 extract_checkpoint/embed_checkpoint 派生自旧 checkpoints 字段，
            # 二者不同步导致 extract/embed 暂停被误标为 done，前端「校正继续」按钮不显示。
            # 改为以 stage 为准：pipeline 暂停时 stage 必为 awaiting_*_review 或 corrected，
            # 完成时 stage 为 embedded/exported，无需 checkpoint 标志参与判断。
            if final_stage in (
                STAGE_AWAITING_REVIEW,
                STAGE_AWAITING_EXTRACT_REVIEW,
                STAGE_AWAITING_EMBED_REVIEW,
                STAGE_CORRECTED,
            ):
                status.status = "paused"
            elif final_stage == STAGE_FAILED:
                # V1.17.6：embed 全部块失败时 stage=failed，标记任务失败，
                # 避免前端误显示 done 绿色"已嵌字"
                status.status = "failed"
                status.error = "嵌字失败：全部块嵌字失败"
                status.error_detail = "全部块嵌字失败，请检查 run.log 或重试"
            else:
                status.status = "done"
            status.stage = final_stage
            # V1.17.11：SSE 推送终态/暂停态
            self._notify(leaf)
        except PipelineCancelled:
            logger.info("流水线已中止: %s", leaf)
            status.status = "cancelled"
            status.stage = STAGE_CANCELLED
            # 保存已完成阶段
            try:
                proj = load_project(leaf)
                if proj:
                    proj.stage = STAGE_CANCELLED
                    from ..storage.project_store import save_project

                    save_project(proj, leaf)
            except (ProjectIOError, ProjectCorruptedError) as save_err:
                # 持久化取消状态失败不应掩盖原始的 PipelineCancelled
                logger.warning("保存 cancelled 状态失败 %s: %s", leaf, save_err)
            # V1.17.11：SSE 推送 cancelled 状态
            self._notify(leaf)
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
                    proj.stage = STAGE_FAILED
                    from ..storage.project_store import save_project

                    save_project(proj, leaf)
            except (ProjectIOError, ProjectCorruptedError) as save_err:
                logger.warning("保存 failed 状态失败 %s: %s", leaf, save_err)
            # V1.17.11：SSE 推送 failed 状态
            self._notify(leaf)
        except Exception as e:
            # 捕获所有未预期的异常，避免 ThreadPoolExecutor 吞异常使任务永久 running
            logger.exception("_run_pipeline 未预期异常: %s", e)
            status.status = "failed"
            status.error = f"{type(e).__name__}: {e}"
            status.error_detail = str(e)
            self._notify(leaf)
        finally:
            status.finished_at = datetime.now().isoformat(timespec="seconds")
            _detach_log_handler(log_handler)
            # V2.1.7.3：移除 SSE 日志 handler
            if sse_handler is not None:
                logging.getLogger("manga_translator").removeHandler(sse_handler)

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
            # V1.17.11：注入进度回调，update/increment 时自动 _notify
            status.progress = ProgressTracker(
                callback=self._make_progress_callback(leaf)
            )
            self._tasks[leaf] = status
        future = self._executor.submit(self._run_embed, leaf, cfg, status)
        status.future = future
        return True

    def _run_embed(self, leaf: Path, cfg: dict, status: TaskStatus) -> None:
        """嵌字执行体：在子线程内运行 embed(only_reviewed=False)。

        所有异常被捕获并记入 status.error。成功后 status=done / stage=embedded。
        font_path 为 None 时通过 resolve_font 解析为真实路径，与 CLI 行为一致。

        V1.16：从 project.reference_project_path 加载无字版项目并透传给 embed()，
        同时透传 stroke_width / stroke_color 让嵌字渲染黑白双层效果。

        日志：与 _run_pipeline 一致，挂载 FileHandler 写入 run.log 供日志端点读取。
        V2.1.7.3：同时挂载 LogSSEHandler 推送实时日志。

        L1：通过 EmbedOptions 聚合所有参数，消除逐参数透传。
        """
        log_handler: logging.Handler | None = None
        sse_handler: LogSSEHandler | None = None
        try:
            log_handler = setup_logging(leaf)
            sse_handler = LogSSEHandler(leaf, self)
            logging.getLogger("manga_translator").addHandler(sse_handler)
            proj = load_project(leaf)
            if proj is None:
                raise MangaTranslatorError("项目不存在")

            app_cfg = load_config()
            # L1：通过 EmbedOptions 聚合所有参数
            options = EmbedOptions.from_config(app_cfg, cfg)

            # ---- 特殊解析字段 ----
            options.font_path = resolve_font(cfg.get("font_path"))
            stroke_width, stroke_color = resolve_stroke_params(cfg.get("stroke_width"))
            options.stroke_width = stroke_width
            options.stroke_color = stroke_color
            options.reference_project = load_reference_project(proj)
            options.optimizer = build_optimizer(app_cfg, cfg)

            # ---- 运行时注入 ----
            options.progress = status.progress
            options.cancel_event = status.cancel_event
            # V1.17.5: 改为 False，与完整流水线行为一致，嵌字所有 STATUS_TRANSLATED 块，避免未校对时空嵌字
            options.only_reviewed = False

            embed(proj, options, export_cfg=app_cfg)
            # V1.17.6：embed() 可能因全部块失败而在内部设置 stage=STAGE_FAILED，
            # 需重新加载 proj 读取实际 stage，避免硬编码 "embedded" 掩盖失败状态。
            # 回退到空串而非 "embedded"，与 _run_pipeline 的 None 回退语义一致，
            # 避免 load_project 返回 None 时误标为成功
            proj_after = load_project(leaf)
            final_stage = proj_after.stage if proj_after else ""
            if final_stage == STAGE_FAILED:
                status.status = "failed"
                status.error = "嵌字失败：全部块嵌字失败"
                status.error_detail = "全部块嵌字失败，请检查 run.log 或重试"
            else:
                status.status = "done"
            status.stage = final_stage
            # V1.17.11：SSE 推送终态/失败态
            self._notify(leaf)
        except PipelineCancelled:
            logger.info("嵌字已中止: %s", leaf)
            status.status = "cancelled"
            status.stage = STAGE_CANCELLED
            # V1.17.11：SSE 推送 cancelled 状态
            self._notify(leaf)
        except (
            MangaTranslatorError,
            ProjectIOError,
            ProjectCorruptedError,
            RuntimeError,
            OSError,
            ValueError,
        ) as e:
            logger.exception("嵌字执行失败: %s", e)
            status.status = "failed"
            status.error = f"{type(e).__name__}: {e}"
            status.error_detail = str(e)
            # V1.16：保存项目失败状态，确保项目列表仍可见
            try:
                proj = load_project(leaf)
                if proj is not None:
                    proj.stage = STAGE_FAILED
                    from ..storage.project_store import save_project

                    save_project(proj, leaf)
            except (ProjectIOError, ProjectCorruptedError) as save_err:
                logger.warning("保存 failed 状态失败 %s: %s", leaf, save_err)
            # V1.17.11：SSE 推送 failed 状态
            self._notify(leaf)
        finally:
            status.finished_at = datetime.now().isoformat(timespec="seconds")
            _detach_log_handler(log_handler)
            # V2.1.7.3：移除 SSE 日志 handler
            if sse_handler is not None:
                logging.getLogger("manga_translator").removeHandler(sse_handler)

    # ============================================================
    # V2.4.1：目标块重做任务（重新提取 / 重新翻译）
    # ============================================================

    def start_rework(
        self,
        leaf: Path,
        rework_type: str,
    ) -> bool:
        """启动目标块重做任务（重新提取或重新翻译）。

        rework_type: "reextract" | "retranslate"

        加锁检查任务表：若该项目已存在 running 任务则返回 False；
        否则创建 TaskStatus(status=running, stage=reworking) 并提交到线程池。
        """
        with self._lock:
            existing = self._tasks.get(leaf)
            if existing is not None and existing.status == "running":
                return False
            status = TaskStatus(
                leaf=leaf,
                status="running",
                stage="reworking",
                started_at=datetime.now().isoformat(timespec="seconds"),
            )
            status.progress = ProgressTracker(
                callback=self._make_progress_callback(leaf)
            )
            self._tasks[leaf] = status
        future = self._executor.submit(self._run_rework, leaf, rework_type, status)
        status.future = future
        return True

    def _run_rework(
        self,
        leaf: Path,
        rework_type: str,
        status: TaskStatus,
    ) -> None:
        """目标块重做执行体：在子线程内运行 reextract/retranslate。

        日志：挂载 FileHandler 写入 run.log，任务结束后移除 handler。
        """
        log_handler: logging.Handler | None = None
        try:
            log_handler = setup_logging(leaf)
            from ..storage.project_store import load_project

            proj = load_project(leaf)
            if proj is None:
                raise MangaTranslatorError("项目不存在")

            if rework_type == "reextract":
                from .services.rework_service import (
                    collect_rework_targets,
                    reextract_target_blocks,
                )

                targets = collect_rework_targets(proj)
                result = reextract_target_blocks(
                    proj, leaf, targets,
                    progress=status.progress,
                    cancel_event=status.cancel_event,
                )
                status.stage = "reextracted"
            elif rework_type == "retranslate":
                from .services.rework_service import (
                    collect_rework_targets,
                    retranslate_target_blocks,
                )

                targets = collect_rework_targets(proj)
                result = retranslate_target_blocks(
                    proj, leaf, targets,
                    progress=status.progress,
                    cancel_event=status.cancel_event,
                )
                status.stage = "retranslated"
            else:
                raise MangaTranslatorError(f"未知重做类型: {rework_type}")

            logger.info(
                "目标块重做完成: %s, type=%s, updated=%d, failed=%d",
                leaf.name, rework_type, result.get("updated", 0), result.get("failed", 0),
            )
            status.status = "done"
            self._notify(leaf)
        except PipelineCancelled:
            logger.info("目标块重做已中止: %s", leaf)
            status.status = "cancelled"
            status.stage = "cancelled"
            self._notify(leaf)
        except (MangaTranslatorError, ProjectIOError, ProjectCorruptedError) as e:
            logger.exception("目标块重做失败: %s", e)
            status.status = "failed"
            status.error = f"{type(e).__name__}: {e}"
            status.error_detail = str(e)
            self._notify(leaf)
        except Exception as e:
            logger.exception("_run_rework 未预期异常: %s", e)
            status.status = "failed"
            status.error = f"{type(e).__name__}: {e}"
            status.error_detail = str(e)
            self._notify(leaf)
        finally:
            status.finished_at = datetime.now().isoformat(timespec="seconds")
            _detach_log_handler(log_handler)

    def shutdown(self) -> None:
        """关闭线程池，释放后台线程资源。

        V2.1.7.1：先取消所有 running 任务再关闭线程池，避免工作线程
        非守护态阻塞主进程退出。cancel 发出信号后等待最多 5 秒让工作线程
        自然退出，超时后强制 shutdown(wait=False) 放弃等待。
        """
        with self._lock:
            running_leaves = [
                leaf
                for leaf, status in self._tasks.items()
                if status.status == "running"
            ]
        for leaf in running_leaves:
            self.cancel(leaf)

        # 等待工作线程退出（最多 5 秒）
        if running_leaves:
            logger.info("等待 %d 个运行中任务取消...", len(running_leaves))
            self._executor.shutdown(wait=True, cancel_futures=True)
        else:
            self._executor.shutdown(wait=False)


# M5：引擎注册表统一管理所有引擎单例与工厂。
# 6 个原 getter 函数已迁移至 ``core/engine_registry.py``，
# 通过 ``get_engine()`` 统一查询。
# 此处保留 ``get_detector_and_ocr`` 作为便捷函数，保持向后兼容。

def get_detector_and_ocr() -> tuple[Detector, OCR]:
    """获取进程级单例 Detector 与 OCR 实例（方案 A）。
    通过引擎注册表 ``get_engine`` 获取，确保线程安全与单例语义。
    """
    ensure_hf_home(load_config())
    cfg = load_config()
    return get_engine("detector", cfg), get_engine("ocr", cfg)
