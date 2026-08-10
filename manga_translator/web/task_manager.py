"""单项目后台任务执行器。

在 ThreadPoolExecutor 中运行 run_full_pipeline / embed，主进程不阻塞。
维护 dict[leaf_folder, TaskStatus] 任务表供 /progress 轮询。

同一项目不可并发执行（start_pipeline / start_embed 内部加锁检查 status），
不同项目可并发；线程池大小默认 2，平衡资源占用与并发能力。

从 web/tasks.py 拆分而来（S1-3.2），tasks.py 保留为 re-export 入口保持
import 兼容：`from manga_translator.web.tasks import TaskManager` 仍可用。
"""
from __future__ import annotations

import asyncio
import logging
import queue as thread_queue
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import AppConfig, ensure_hf_home, load_config, resolve_font_path
from ..core.detector import Detector
from ..core.ocr import OCR
from ..core.paddle_ocr import PaddleOCREngine  # V2.0.4.3：paddleocr 后端
from ..core.paddle_ocr_vl import PaddleOCRVLEngine  # V1.19.4：PaddleOCR-VL 后端
from ..core.qwen_vl_ocr import (  # V2.0.4.4：qwen3_vl_4b / qwen3_vl_8b 后端
    OpenAICompatibleVLOCR,  # V2.3.0：API 模式
    QwenVLOCR,
    get_default_model_for_backend,
)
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
    STAGE_CANCELLED,
    STAGE_CORRECTED,
    STAGE_FAILED,
)
from ..pipeline.embed import embed
from ..pipeline.runner import _load_reference_project, run_full_pipeline
from ..pipeline.utils import ProgressTracker
from ..storage.project_store import load_project, setup_logging
from ..core.image_optimizer import ImageOptimizer, OptimizerConfig  # V2.1.13
from ..core.paddle_ocr_v6 import PaddleOCRV6Engine  # V2.2.0 Spec 4：ppocrv6 后端
from ..infrastructure.detection import PPOCRv6Det  # V2.2.2：倾斜文本检测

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


def _build_optimizer(
    cfg: dict,
    app_cfg: AppConfig,
) -> ImageOptimizer | None:
    """V2.1.13：从请求 cfg dict 与 AppConfig 构造 ImageOptimizer 实例。

    与 CLI 的 _build_optimizer 对齐：optimizer == "off" 时返回 None，
    其他情况用请求体优先、AppConfig 回退的方式填充 OptimizerConfig。

    Args:
        cfg: 请求体转来的 dict（PipelineConfig.model_dump()）
        app_cfg: AppConfig 实例（load_config() 加载）

    Returns:
        ImageOptimizer 实例，或 None（optimizer == "off" 时跳过）
    """
    optimizer_mode = cfg.get("optimizer") or app_cfg.optimizer
    if optimizer_mode == "off":
        return None

    tools_dir = cfg.get("optimizer_tools_dir") or app_cfg.optimizer_tools_dir
    optimizer_cfg = OptimizerConfig(
        mode=optimizer_mode,
        tools_dir=Path(tools_dir),
        jpeg_quality=cfg.get("jpeg_quality") or app_cfg.jpeg_quality,
        webp_quality=cfg.get("webp_quality") or app_cfg.webp_quality,
        png_lossy_quality=cfg.get("png_lossy_quality") or app_cfg.png_lossy_quality,
    )
    return ImageOptimizer(optimizer_cfg)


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


class LogSSEHandler(logging.Handler):
    """V2.1.7.3：日志 SSE 推送 handler。

    挂载到 manga_translator logger，每条日志记录格式化后通过
    TaskManager._notify_logs 推送给日志 SSE 订阅者。
    与 FileHandler 并行工作：FileHandler 写入 run.log 供历史查看，
    LogSSEHandler 推送实时日志给前端（替代轮询）。

    生命周期：_run_pipeline 启动时挂载，finally 中移除。
    无订阅者时 _notify_logs 短路返回，开销极低。
    """

    def __init__(self, leaf: Path, task_manager: "TaskManager"):
        super().__init__(level=logging.INFO)
        self._leaf = leaf
        self._task_manager = task_manager
        # 与 setup_logging 的 FileHandler 保持一致的格式
        self.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record) + "\n"
            self._task_manager._notify_logs(self._leaf, msg)
        except Exception:
            # logging.Handler 约定：emit 异常不传播，调用 handleError 记录
            self.handleError(record)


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
        # V1.17.11：SSE 发布订阅
        # asyncio 订阅者供 SSE 端点（事件循环线程），thread-safe 订阅者供 BatchTaskManager 子线程
        self._subscribers: dict[Path, set[asyncio.Queue]] = {}
        self._threadsafe_subscribers: dict[Path, set[thread_queue.Queue]] = {}
        self._loop: asyncio.AbstractEventLoop | None = None  # 延迟捕获，首个 SSE 端点调用时填充
        # V2.1.7.3：日志 SSE 订阅（事件驱动，替代轮询 run.log）
        self._log_subscribers: dict[Path, set[asyncio.Queue]] = {}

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
        # V1.17.11：SSE 推送 cancelled 状态（锁外调用避免 IO 持锁）
        self._notify(leaf)
        return True

    # ---- V1.17.11：SSE 发布订阅 ----

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        """延迟捕获事件循环引用。

        TaskManager 在 create_app 同步上下文实例化（无运行中事件循环），
        故在首个 SSE 端点调用时通过 asyncio.get_running_loop() 捕获。
        仅可在 async 端点调用；子线程 _notify 通过 self._loop is None 短路。
        """
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
        return self._loop

    async def subscribe(self, leaf: Path) -> asyncio.Queue:
        """订阅指定项目的状态事件，返回 asyncio.Queue（供 SSE 端点使用）。"""
        q: asyncio.Queue = asyncio.Queue()
        with self._lock:
            self._subscribers.setdefault(leaf, set()).add(q)
        return q

    def unsubscribe(self, leaf: Path, q: asyncio.Queue) -> None:
        """取消 asyncio 订阅。"""
        with self._lock:
            subs = self._subscribers.get(leaf)
            if subs:
                subs.discard(q)
                if not subs:
                    del self._subscribers[leaf]

    def subscribe_threadsafe(self, leaf: Path) -> thread_queue.Queue:
        """子线程订阅专用：返回 thread-safe queue，_notify 时直接 put。"""
        q: thread_queue.Queue = thread_queue.Queue()
        with self._lock:
            self._threadsafe_subscribers.setdefault(leaf, set()).add(q)
        return q

    def unsubscribe_threadsafe(self, leaf: Path, q: thread_queue.Queue) -> None:
        """子线程取消订阅。"""
        with self._lock:
            subs = self._threadsafe_subscribers.get(leaf)
            if subs:
                subs.discard(q)
                if not subs:
                    del self._threadsafe_subscribers[leaf]

    # ---- V2.1.7.3：日志 SSE 订阅（事件驱动，替代轮询 run.log）----

    async def subscribe_logs(self, leaf: Path) -> asyncio.Queue:
        """订阅指定项目的日志事件，返回 asyncio.Queue（供日志 SSE 端点使用）。

        LogSSEHandler 在工作线程 emit 日志时，通过 _notify_logs 将格式化消息
        投递到订阅者的 queue。SSE 端点从 queue 读取并推送给前端。
        """
        self._ensure_loop()
        q: asyncio.Queue = asyncio.Queue()
        with self._lock:
            self._log_subscribers.setdefault(leaf, set()).add(q)
        return q

    def unsubscribe_logs(self, leaf: Path, q: asyncio.Queue) -> None:
        """取消日志订阅。SSE 端点断开时调用。"""
        with self._lock:
            subs = self._log_subscribers.get(leaf)
            if subs:
                subs.discard(q)
                if not subs:
                    del self._log_subscribers[leaf]

    def _notify_logs(self, leaf: Path, formatted_msg: str) -> None:
        """向日志订阅者推送一条格式化日志消息。

        通过 loop.call_soon_threadsafe 投递到事件循环线程（跨线程安全）。
        工作线程的 LogSSEHandler.emit 调用此方法。无订阅者时 no-op。
        """
        if self._loop is None:
            return
        with self._lock:
            subs = list(self._log_subscribers.get(leaf, ()))
        if not subs:
            return
        for q in subs:
            self._loop.call_soon_threadsafe(q.put_nowait, formatted_msg)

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

        asyncio 订阅者通过 loop.call_soon_threadsafe 投递（跨线程安全）；
        thread-safe 订阅者直接 queue.put（put 本身线程安全）。
        无订阅者时 no-op。锁外读 project 避免 IO 持锁。
        """
        if self._loop is None and not self._threadsafe_subscribers:
            return
        with self._lock:
            async_subs = list(self._subscribers.get(leaf, ()))
            ts_subs = list(self._threadsafe_subscribers.get(leaf, ()))
        if not async_subs and not ts_subs:
            return
        snapshot = self._build_progress_snapshot(leaf)
        # thread-safe queue 直接 put（put 本身线程安全，无需跨线程调度）
        for q in ts_subs:
            q.put(snapshot)
        # asyncio.Queue 通过 loop.call_soon_threadsafe 投递到事件循环线程
        if self._loop is not None and async_subs:
            for q in async_subs:
                self._loop.call_soon_threadsafe(q.put_nowait, snapshot)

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
        """
        with self._lock:
            self._tasks.pop(leaf, None)
            # 清理订阅者，投递哨兵让 SSE 端点退出
            async_subs = self._subscribers.pop(leaf, set())
            ts_subs = self._threadsafe_subscribers.pop(leaf, set())
            log_subs = self._log_subscribers.pop(leaf, set())
        # 锁外投递哨兵（put/put_nowait 不需锁）
        for q in async_subs:
            if self._loop is not None:
                self._loop.call_soon_threadsafe(q.put_nowait, None)
        for q in ts_subs:
            q.put(None)
        for q in log_subs:
            if self._loop is not None:
                self._loop.call_soon_threadsafe(q.put_nowait, None)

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
            # V1.17.11：注入进度回调，update/increment 时自动 _notify
            status.progress = ProgressTracker(callback=self._make_progress_callback(leaf))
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

        V2.1.7.3：额外挂载 LogSSEHandler，日志产生时通过 TaskManager._notify_logs
        推送给 SSE 订阅者，替代每秒轮询 run.log 文件的方式。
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
            font_path = _resolve_font(cfg.get("font_path"))
            # V1.16：解析描边参数；cfg.stroke_width 为 None 时回退 AppConfig 默认值
            stroke_width, stroke_color = _resolve_stroke_params(cfg.get("stroke_width"))
            # V2.0.3 修复：ocr_backend 未透传时（前端不传字段）从 AppConfig 读取，
            # 避免回退到 manga_ocr 导致 VLM 后端不生效
            ocr_backend_val = cfg.get("ocr_backend")
            if ocr_backend_val is None:
                ocr_backend_val = load_config().ocr_backend
            logger.info("OCR 后端选择: %s", ocr_backend_val)
            # V2.1.13：从 AppConfig + cfg dict 构造 ImageOptimizer，透传给 run_full_pipeline
            app_cfg = load_config()
            optimizer_instance = _build_optimizer(cfg, app_cfg)
            # V2.2.2：倾斜文本检测
            enable_skew_detection_val = bool(cfg.get("enable_skew_detection", app_cfg.enable_skew_detection))
            skew_angle_threshold_val = float(cfg.get("skew_angle_threshold", app_cfg.skew_angle_threshold))
            if enable_skew_detection_val:
                logger.info("倾斜文本检测已启用，阈值: %.1f°", skew_angle_threshold_val)
            run_full_pipeline(
                leaf,
                ollama_url=cfg["ollama_url"],
                model=cfg["model"],
                context_size=cfg["context_size"],
                font_path=font_path,
                inpainter_name=cfg.get("inpainter_name", "solid_fill"),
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
                # V1.18.1：透传 SolidFill/DominantFill 避角采样参数
                corner_trim_ratio=cfg.get("solid_fill_corner_trim_ratio", 0.2),
                ring_ratio=cfg.get("solid_fill_ring_ratio", 0.05),
                # V1.17.10：透传是否保留无字版中间产物
                keep_clean_image=cfg.get("keep_clean_image", False),
                # V1.18.2：透传 LaMa 大图分块修复阈值
                large_image_threshold=cfg.get("lama_large_image_threshold", 1048576),
                bbox_side_threshold=cfg.get("lama_bbox_side_threshold", 683),
                bbox_merge_threshold=cfg.get("lama_bbox_merge_threshold", 720),
                bbox_sum_threshold=cfg.get("lama_bbox_sum_threshold", 1400),
                topaz_exe_path=cfg.get("topaz_exe_path", ""),
                # V1.18.6：透传填充扩边比例 + grid_fill 后端配置
                fill_expand_ratio=cfg.get("fill_expand_ratio", 0.05),
                grid_fill_period=cfg.get("grid_fill_period", 1),
                grid_fill_interval_ratio=cfg.get("grid_fill_interval_ratio", 1.0),
                # V2.3.5：透传 SD inpainting 后端配置
                sd_num_steps=cfg.get("sd_num_steps", 6),
                sd_guidance_scale=cfg.get("sd_guidance_scale", 1.5),
                sd_prompt=cfg.get("sd_prompt", "anime background, clean, no text, seamless texture"),
                # V2.3.6：透传文字类型双后端路由 + SD denoise
                dialogue_inpainter=cfg.get("dialogue_inpainter", "dominant_fill"),
                sfx_inpainter=cfg.get("sfx_inpainter", ""),
                text_type_override=cfg.get("text_type_override", "auto"),
                sd_denoise=cfg.get("sd_denoise", 0.6),
                # V2.3.8.6：SD 蒙版膨胀系数（长边比例/固定像素）
                sd_mask_dilate_mode=cfg.get("sd_mask_dilate_mode", "ratio"),
                sd_mask_dilate_ratio=cfg.get("sd_mask_dilate_ratio", 0.015),
                sd_mask_dilate_px=cfg.get("sd_mask_dilate_px", 27),
                # V2.3.9：SD 色块检测与重修复
                sd_color_block_detect=cfg.get("sd_color_block_detect", True),
                sd_color_block_guidances=cfg.get("sd_color_block_guidances"),
                sd_color_block_denoises=cfg.get("sd_color_block_denoises"),
                sd_color_block_grad_threshold=cfg.get("sd_color_block_grad_threshold", 10.0),
                sd_color_block_area_ratio=cfg.get("sd_color_block_area_ratio", 0.7),
                sd_color_block_min_side=cfg.get("sd_color_block_min_side", 32),
                # V1.19.0：透传 OCR mask 配置
                ocr_use_mask=cfg.get("ocr_use_mask", True),
                ocr_mask_dilate=cfg.get("ocr_mask_dilate", 5),
                # V1.19.0：透传翻译思考模式
                translation_think_mode=cfg.get("translation_think_mode", False),
                translation_timeout=cfg.get("translation_timeout", 2),
                # V1.16.1：透传 AppConfig 让 embed 按命名规则导出到同层级文件夹
                config=load_config(),
                # V1.17.7：工作流完成后点「重新开始」时强制重做勾选阶段
                force_rerun=cfg.get("force_rerun", False),
                # V1.19.4：透传 OCR 后端选择与引擎
                # V2.0.3：paddleocr_vl_manga 使用漫画特化微调权重
                # V2.0.4.3：paddleocr 后端引擎 + VL/PaddleOCR 扩边比例
                # V2.0.4.5：paddleocr_vl 已移除（与 paddleocr_vl_manga 重复）
                paddle_engine=(
                    get_paddle_engine()
                    if ocr_backend_val == "paddleocr"
                    else None
                ),
                vl_expand_ratio=cfg.get("vl_expand_ratio", 0.1),
                # V2.2.3：透传 bbox 重叠合并阈值（默认 0.5，原 V2.0.4.3 抑制策略已改为并集合并）
                bbox_contain_threshold=cfg.get("bbox_contain_threshold", 0.5),
                # ocr_backend_val 已在上方解析（cfg 未传时从 AppConfig 读取）
                ocr_backend=ocr_backend_val,
                paddle_vl_engine=(
                    get_paddle_vl_engine(variant="manga")
                    if ocr_backend_val == "paddleocr_vl_manga"
                    else None
                ),
                # V2.0.4.4：qwen3_vl_4b / qwen3_vl_8b 后端透传 QwenVLOCR 实例
                # V2.0.4.5：8b 后端与 4b 同逻辑，由 get_qwen_vl_engine 推导默认模型
                qwen_vl_ocr=(
                    get_qwen_vl_engine(ocr_backend=ocr_backend_val)
                    if ocr_backend_val in ("qwen3_vl_4b", "qwen3_vl_8b")
                    else None
                ),
                # V2.1.13：透传图像优化器
                optimizer=optimizer_instance,
                # V2.2.2：倾斜文本检测（按需创建 PPOCRv6Det 单例）
                ppocr_det=(
                    get_ppocr_det()
                    if enable_skew_detection_val
                    else None
                ),
                enable_skew_detection=enable_skew_detection_val,
                skew_angle_threshold=skew_angle_threshold_val,
                # classic 流程 ppocrv6 后端
                ppocr_v6_engine=(
                    get_ppocr_v6_engine()
                    if ocr_backend_val == "ppocrv6"
                    else None
                ),
            )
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
            status.progress = ProgressTracker(callback=self._make_progress_callback(leaf))
            self._tasks[leaf] = status
        future = self._executor.submit(self._run_embed, leaf, cfg, status)
        status.future = future
        return True

    def _run_embed(self, leaf: Path, cfg: dict, status: TaskStatus) -> None:
        """嵌字执行体：在子线程内运行 embed(only_reviewed=False)。

        所有异常被捕获并记入 status.error。成功后 status=done / stage=embedded。
        font_path 为 None 时通过 _resolve_font 解析为真实路径，与 CLI 行为一致。

        V1.16：从 project.reference_project_path 加载无字版项目并透传给 embed()，
        同时透传 stroke_width / stroke_color 让嵌字渲染黑白双层效果。

        日志：与 _run_pipeline 一致，挂载 FileHandler 写入 run.log 供日志端点读取。
        V2.1.7.3：同时挂载 LogSSEHandler 推送实时日志。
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
            font_path = _resolve_font(cfg.get("font_path"))
            # V1.16：解析描边参数与无字版项目
            stroke_width, stroke_color = _resolve_stroke_params(cfg.get("stroke_width"))
            reference_project = _load_reference_project(proj)
            # V1.16.1：加载 AppConfig 透传给 embed，按命名规则计算导出目录
            app_cfg = load_config()
            # V2.1.13：构造 ImageOptimizer 透传给 embed
            optimizer_instance = _build_optimizer(cfg, app_cfg)
            embed(
                proj,
                font_path=font_path,
                inpainter_name=cfg.get("inpainter_name", "solid_fill"),
                inpainter_device=cfg.get("inpainter_device", "auto"),
                inpainter_models_dir=cfg.get("inpainter_models_dir"),
                output_format=cfg.get("output_format", "keep"),
                progress=status.progress,
                # V1.17.5: 改为 False，与完整流水线行为一致，嵌字所有 STATUS_TRANSLATED 块，避免未校对时空嵌字
                only_reviewed=False,
                cancel_event=status.cancel_event,
                reference_project=reference_project,
                stroke_width=stroke_width,
                stroke_color=stroke_color,
                export_cfg=app_cfg,
                # V1.18.1：透传 SolidFill/DominantFill 避角采样参数
                corner_trim_ratio=cfg.get("solid_fill_corner_trim_ratio", 0.2),
                ring_ratio=cfg.get("solid_fill_ring_ratio", 0.05),
                # V1.17.10：透传是否保留无字版中间产物
                keep_clean_image=cfg.get("keep_clean_image", False),
                # V1.18.2：透传 LaMa 大图分块修复阈值
                large_image_threshold=cfg.get("lama_large_image_threshold", 1048576),
                bbox_side_threshold=cfg.get("lama_bbox_side_threshold", 683),
                bbox_merge_threshold=cfg.get("lama_bbox_merge_threshold", 720),
                bbox_sum_threshold=cfg.get("lama_bbox_sum_threshold", 1400),
                topaz_exe_path=cfg.get("topaz_exe_path", ""),
                # V1.18.6：透传填充扩边比例 + grid_fill 后端配置
                fill_expand_ratio=cfg.get("fill_expand_ratio", 0.05),
                grid_fill_period=cfg.get("grid_fill_period", 1),
                grid_fill_interval_ratio=cfg.get("grid_fill_interval_ratio", 1.0),
                # V2.3.5：透传 SD inpainting 后端配置
                sd_num_steps=cfg.get("sd_num_steps", 6),
                sd_guidance_scale=cfg.get("sd_guidance_scale", 1.5),
                sd_prompt=cfg.get("sd_prompt", "anime background, clean, no text, seamless texture"),
                # V2.3.6：透传文字类型双后端路由 + SD denoise
                dialogue_inpainter=cfg.get("dialogue_inpainter", "dominant_fill"),
                sfx_inpainter=cfg.get("sfx_inpainter", ""),
                text_type_override=cfg.get("text_type_override", "auto"),
                sd_denoise=cfg.get("sd_denoise", 0.6),
                # V2.1.0.4：透传 mask 膨胀像素，启用按 mask 形状填充（非矩形）
                mask_dilate_px=cfg.get("ocr_mask_dilate", 5),
                # V2.1.13：透传图像优化器
                optimizer=optimizer_instance,
            )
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
        except (MangaTranslatorError, ProjectIOError, ProjectCorruptedError, RuntimeError, OSError, ValueError) as e:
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

    def shutdown(self) -> None:
        """关闭线程池，释放后台线程资源。

        V2.1.7.1：先取消所有 running 任务再关闭线程池，避免工作线程
        非守护态阻塞主进程退出。cancel 发出信号后等待最多 5 秒让工作线程
        自然退出，超时后强制 shutdown(wait=False) 放弃等待。
        """
        # 取消所有正在运行的任务
        with self._lock:
            running_leaves = [
                leaf for leaf, status in self._tasks.items()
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


# 模块级 Detector / OCR 单例缓存，配合 get_detector_and_ocr() 使用。
# 设计为模块级而非 TaskManager 实例字段：单例的生命周期应独立于 TaskManager，
# 避免热重载或替换 TaskManager 时丢失已加载的模型权重；同时让重提取路由等
# 非流水线调用方也能复用同一份模型，避免重复加载（~76MB 检测器 + manga-ocr）。
_detector_singleton: Detector | None = None
_ocr_singleton: OCR | None = None
_detector_ocr_lock = threading.Lock()

# V1.19.4：PaddleOCR-VL 引擎单例（paddleocr_vl_manga 后端复用，避免重复加载 1.8GB 模型）
# V2.0.3：缓存 variant 标记，切换 default/manga 时重建引擎
# V2.0.4.5：paddleocr_vl 已移除，仅保留 manga 变体（仍保留 variant 字段供未来扩展）
_paddle_vl_engine_singleton: PaddleOCRVLEngine | None = None
_paddle_vl_engine_variant: str | None = None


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


def get_paddle_vl_engine(variant: str = "default") -> PaddleOCRVLEngine:
    """V1.19.4：获取进程级单例 PaddleOCRVLEngine 实例。

    PaddleOCRVLEngine 内部懒加载：__init__ 仅创建 Python 对象，首次调用
    recognize() / detect_and_recognize() 时才加载 PaddleOCR-VL 模型（~1.8GB，需 GPU）。
    线程安全：复用 _detector_ocr_lock 保护单例赋值。

    V2.0.3：variant 参数选择模型权重。"default" 用原版 PaddleOCR-VL，
    "manga" 用 jzhang533/PaddleOCR-VL-For-Manga 漫画特化微调权重。
    切换 variant 时丢弃旧单例并重建（旧模型显存在新引擎加载后由 Python GC 回收）。
    """
    global _paddle_vl_engine_singleton, _paddle_vl_engine_variant
    with _detector_ocr_lock:
        if _paddle_vl_engine_singleton is None or _paddle_vl_engine_variant != variant:
            logger.info(
                "创建 PaddleOCR-VL 引擎实例：variant=%s（旧 variant=%s）",
                variant, _paddle_vl_engine_variant,
            )
            _paddle_vl_engine_singleton = PaddleOCRVLEngine(variant=variant)
            _paddle_vl_engine_variant = variant
        return _paddle_vl_engine_singleton


# V2.0.4.3：PaddleOCR 引擎单例（paddleocr 后端复用，避免重复加载 ~50MB 模型）
_paddle_engine_singleton: PaddleOCREngine | None = None


def get_paddle_engine() -> PaddleOCREngine:
    """V2.0.4.3：获取进程级单例 PaddleOCREngine 实例。

    PaddleOCREngine 内部懒加载：__init__ 仅创建 Python 对象，首次调用
    recognize() 时才加载 PaddleOCR PP-OCRv4 模型。
    线程安全：复用 _detector_ocr_lock 保护单例赋值。

    V2.1.7.3：从 AppConfig.paddle_device 读取推理设备，映射后透传给 PaddleOCREngine。
    - auto → None（PaddleOCR 3.x 自动检测：优先 GPU 0，无则 CPU）
    - gpu → "gpu"（强制 GPU，环境不支持时 PaddleOCR 加载抛错中止任务，不回退）
    - cpu → "cpu"（强制 CPU）

    用户显式选 GPU 时必须用 GPU，环境不支持则报错中止，不做静默回退
    （避免用户以为在用 GPU 实际跑 CPU）。
    """
    global _paddle_engine_singleton
    with _detector_ocr_lock:
        if _paddle_engine_singleton is None:
            cfg = load_config()
            # auto 映射为 None（PaddleOCR 3.x 的自动检测语义）
            device = None if cfg.paddle_device == "auto" else cfg.paddle_device
            logger.info(
                "创建 PaddleOCREngine 实例（paddle_device=%s, 透传 device=%s）",
                cfg.paddle_device, device,
            )
            _paddle_engine_singleton = PaddleOCREngine(device=device)
        return _paddle_engine_singleton


# V2.0.4.4：QwenVLOCR 引擎单例（qwen3_vl_4b / qwen3_vl_8b 后端复用，避免重复创建 httpx.Client）
# V2.0.4.5：model 参数改为可选，由 ocr_backend 自动绑定默认模型；qwen_vl_model 配置非空时覆盖
# 模型名变更时重建实例（Ollama 模型切换）
_qwen_vl_ocr_singleton: QwenVLOCR | OpenAICompatibleVLOCR | None = None
_qwen_vl_ocr_model: tuple | None = None  # V2.3.0：改为元组，存 (backend, ...) 用于判断重建


def get_qwen_vl_engine(
    ocr_backend: str = "qwen3_vl_4b",
    model: str | None = None,
) -> QwenVLOCR | OpenAICompatibleVLOCR:
    """V2.0.4.4：获取进程级单例 VL OCR 引擎。

    V2.3.0：根据 AppConfig.vl_backend 选择 Ollama 或 API 后端：
        - vl_backend == "api"：构造 OpenAICompatibleVLOCR（OpenAI 兼容 /v1/chat/completions）
        - vl_backend == "ollama"：构造 QwenVLOCR（Ollama /api/chat，用 vl_ollama_url）

    V2.0.4.5 模型名解析优先级（仅 ollama 模式）：
        1. 显式传入的 model 参数（最高，供高级场景使用）
        2. AppConfig.qwen_vl_model 非空（config.toml 自定义覆盖）
        3. get_default_model_for_backend(ocr_backend)（后端默认模型）

    引擎类型或模型名变更时重建实例。

    Args:
        ocr_backend: OCR 后端名（qwen3_vl_4b / qwen3_vl_8b），用于推导默认模型
        model: Ollama 模型名；None 时按上述优先级解析（仅 ollama 模式生效）

    Returns:
        VL OCR 引擎单例（QwenVLOCR 或 OpenAICompatibleVLOCR）
    """
    global _qwen_vl_ocr_singleton, _qwen_vl_ocr_model
    cfg = load_config()

    # V2.3.0：API 模式分支
    if cfg.vl_backend == "api":
        # API 模式单例键：用 (backend, api_base_url, api_model) 判断是否需重建
        api_singleton_key = ("api", cfg.vl_api_base_url, cfg.vl_api_model)
        with _detector_ocr_lock:
            if _qwen_vl_ocr_singleton is None or _qwen_vl_ocr_model != api_singleton_key:
                logger.info(
                    "创建 OpenAICompatibleVLOCR 实例：api_base_url=%s, api_model=%s",
                    cfg.vl_api_base_url, cfg.vl_api_model,
                )
                # 关闭旧实例（若类型不同）
                if _qwen_vl_ocr_singleton is not None and hasattr(_qwen_vl_ocr_singleton, "close"):
                    _qwen_vl_ocr_singleton.close()
                _qwen_vl_ocr_singleton = OpenAICompatibleVLOCR(
                    api_key=cfg.vl_api_key,
                    api_base_url=cfg.vl_api_base_url,
                    api_model=cfg.vl_api_model,
                    vl_recognize_prompt=cfg.vl_recognize_prompt,
                    vl_temperature=cfg.vl_temperature,
                    vl_num_predict=cfg.vl_num_predict,
                    vl_repeat_penalty=cfg.vl_repeat_penalty,
                )
                _qwen_vl_ocr_model = api_singleton_key
            return _qwen_vl_ocr_singleton

    # Ollama 模式（原逻辑，ollama_url 改为 vl_ollama_url）
    if model is None:
        cfg_model = cfg.qwen_vl_model.strip() if cfg.qwen_vl_model else ""
        if cfg_model:
            model = cfg_model
        else:
            model = get_default_model_for_backend(ocr_backend)
    ollama_singleton_key = ("ollama", model)
    with _detector_ocr_lock:
        if _qwen_vl_ocr_singleton is None or _qwen_vl_ocr_model != ollama_singleton_key:
            logger.info(
                "创建 QwenVLOCR 实例：model=%s, ocr_backend=%s（旧 key=%s）",
                model, ocr_backend, _qwen_vl_ocr_model,
            )
            # 关闭旧实例（若类型不同）
            if _qwen_vl_ocr_singleton is not None and hasattr(_qwen_vl_ocr_singleton, "close"):
                _qwen_vl_ocr_singleton.close()
            _qwen_vl_ocr_singleton = QwenVLOCR(
                ollama_url=cfg.vl_ollama_url,  # V2.3.0：改用 vl_ollama_url
                model=model,
                vl_recognize_prompt=cfg.vl_recognize_prompt,
                vl_temperature=cfg.vl_temperature,
                vl_num_predict=cfg.vl_num_predict,
                vl_repeat_penalty=cfg.vl_repeat_penalty,
            )
            _qwen_vl_ocr_model = ollama_singleton_key
        return _qwen_vl_ocr_singleton


# V2.2.2：倾斜文本检测模型单例
_ppocr_det_singleton: PPOCRv6Det | None = None
_ppocr_v6_engine_singleton: PaddleOCRV6Engine | None = None


def _map_paddle_device_to_onnx(device: str) -> str:
    """V2.2.0 Spec 5：将 AppConfig.paddle_device 映射为 ONNX 适配器的 device 参数。

    - "auto" → "auto"：ONNX Runtime 自动选择（CUDA 可用则 GPU，否则 CPU 回退）
    - "gpu" → "cuda"：强制 CUDA，不支持则报错
    - "cpu" → "cpu"：强制 CPU
    """
    if device == "gpu":
        return "cuda"
    if device == "cpu":
        return "cpu"
    return "auto"


def get_ppocr_det() -> PPOCRv6Det:
    """V2.2.2：获取进程级单例 PPOCRv6Det 实例（用于倾斜文本检测）。

    apply_unclip=False：不扩张多边形，输出原始 contour，用于精准定位倾斜文本。
    PPOCRv6Det 内部懒加载：__init__ 仅创建 Python 对象，首次调用
    detect() 时才加载 ONNX 模型（~60MB）。
    线程安全：复用 _detector_ocr_lock 保护单例赋值。
    推理设备：从 AppConfig.paddle_device 映射，与用户选择一致。
    """
    global _ppocr_det_singleton
    with _detector_ocr_lock:
        if _ppocr_det_singleton is None:
            cfg = load_config()
            models_dir = Path(cfg.effective_models_dir())
            model_path = models_dir / "detection" / "PP-OCRv6_medium_det" / "PP-OCRv6_medium_det.onnx"
            onnx_device = _map_paddle_device_to_onnx(cfg.paddle_device)
            logger.info(
                "创建 PPOCRv6Det 实例（倾斜检测模式）：model=%s, device=%s",
                model_path, onnx_device,
            )
            _ppocr_det_singleton = PPOCRv6Det(
                str(model_path),
                device=onnx_device,
                apply_unclip=False,
            )
        return _ppocr_det_singleton


def get_ppocr_v6_engine() -> PaddleOCRV6Engine:
    """V2.2.0 Spec 5：获取进程级单例 PaddleOCRV6Engine 实例。

    PaddleOCRV6Engine 内部懒加载：__init__ 仅创建 Python 对象，首次调用
    recognize() 时才加载 PaddleOCR PP-OCRv6 模型。
    推理设备从 AppConfig.paddle_device 读取，与 PaddleOCREngine 一致。
    线程安全：复用 _detector_ocr_lock 保护单例赋值。
    """
    global _ppocr_v6_engine_singleton
    with _detector_ocr_lock:
        if _ppocr_v6_engine_singleton is None:
            cfg = load_config()
            device = None if cfg.paddle_device == "auto" else cfg.paddle_device
            logger.info(
                "创建 PaddleOCRV6Engine 实例（paddle_device=%s, 透传 device=%s）",
                cfg.paddle_device, device,
            )
            _ppocr_v6_engine_singleton = PaddleOCRV6Engine(device=device)
        return _ppocr_v6_engine_singleton
