"""后台任务执行器。

在 ThreadPoolExecutor 中运行 run_full_pipeline / embed，主进程不阻塞。
维护 dict[leaf_folder, TaskStatus] 任务表供 /progress 轮询。

同一项目不可并发执行（start_pipeline / start_embed 内部加锁检查 status），
不同项目可并发；线程池大小默认 2，平衡资源占用与并发能力。
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import ensure_hf_home, load_config, resolve_font_path
from ..exceptions import MangaTranslatorError, PipelineCancelled
from ..models.text_block import STAGE_AWAITING_REVIEW
from ..pipeline.embed import embed
from ..pipeline.runner import run_full_pipeline
from ..pipeline.utils import ProgressTracker
from ..storage.project_store import load_project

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


@dataclass
class TaskStatus:
    """单个叶子文件夹的任务状态。

    progress 字段持有独立 ProgressTracker 实例，供进度轮询 API 读取。
    """

    leaf: Path
    status: str = "idle"  # idle | running | paused | done | failed | cancelled
    stage: str = ""
    started_at: str | None = None
    finished_at: str | None = None
    error: str | None = None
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

    def cancel(self, leaf: Path) -> bool:
        """协作式中止任务。返回是否成功发送中止信号。

        先设置 cancel_event（让 runner 在下一循环检查点抛出 PipelineCancelled），
        再尝试 future.cancel() 防止还在队列中未开始的任务。
        """
        with self._lock:
            status = self._tasks.get(leaf)
            if status is None or status.status != "running":
                return False
            status.cancel_event.set()
            if status.future is not None:
                status.future.cancel()
            # 状态由 _run_pipeline/_run_embed 的 except PipelineCancelled 分支更新
            return True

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
        """
        try:
            # 加载 OCR 模型前设置 HF 环境变量（HF_HOME + 国内镜像）
            ensure_hf_home(load_config())
            font_path = _resolve_font(cfg.get("font_path"))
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
            )
            proj = load_project(leaf)
            final_stage = proj.stage if proj else ""
            if review_checkpoint and final_stage == STAGE_AWAITING_REVIEW:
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
            except Exception:
                pass
        except Exception as e:
            logger.exception("流水线执行失败: %s", e)
            status.status = "failed"
            status.error = f"{type(e).__name__}: {e}"
        finally:
            status.finished_at = datetime.now().isoformat(timespec="seconds")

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
        """
        try:
            proj = load_project(leaf)
            if proj is None:
                raise MangaTranslatorError("项目不存在")
            font_path = _resolve_font(cfg.get("font_path"))
            embed(
                proj,
                font_path=font_path,
                inpainter_name=cfg.get("inpainter_name", "white"),
                inpainter_device=cfg.get("inpainter_device", "auto"),
                inpainter_models_dir=cfg.get("inpainter_models_dir"),
                output_format=cfg.get("output_format", "keep"),
                progress=status.progress,
                only_reviewed=True,
            )
            status.status = "done"
            status.stage = "embedded"
        except PipelineCancelled:
            logger.info("嵌字已中止: %s", leaf)
            status.status = "cancelled"
            status.stage = "cancelled"
        except Exception as e:
            logger.exception("嵌字执行失败: %s", e)
            status.status = "failed"
            status.error = f"{type(e).__name__}: {e}"
        finally:
            status.finished_at = datetime.now().isoformat(timespec="seconds")

    def shutdown(self) -> None:
        """关闭线程池，释放后台线程资源。"""
        self._executor.shutdown(wait=False)
