"""批量任务管理器。

包装 TaskManager，按 max_workers 排队执行多个 leaf 任务，单个失败不阻塞其他；
维护 BatchStatus 供批量进度总览。

从 web/tasks.py 拆分而来（S1-3.2），tasks.py 保留为 re-export 入口保持
import 兼容：`from manga_translator.web.tasks import BatchTaskManager` 仍可用。
"""
from __future__ import annotations

import logging
import queue as thread_queue
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from ..exceptions import (
    MangaTranslatorError,
    PipelineCancelled,
    ProjectCorruptedError,
    ProjectIOError,
)
from .schemas import BatchStatus, LeafBatchStatus

if TYPE_CHECKING:
    from .task_manager import TaskManager

logger = logging.getLogger(__name__)

# V1.17.11：事件订阅超时回查间隔。_run_single 已改为 thread-safe 事件订阅，
# 此间隔仅用于 subscriber_queue.get(timeout=) 与防御性状态回查（极端竞态兜底），
# 不再是高频轮询间隔。500ms 平衡响应速度与 CPU 开销。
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
        仅控制同时「排队 + 等待事件」的 leaf 数量；建议 N ≤ M 避免线程空等。
        V1.17.11：_run_single 改用 thread-safe 事件订阅替代 500ms 轮询，
        TaskManager._notify 在状态变化时直接 put 到订阅者 queue，子线程无需主动轮询。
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
        """单个 leaf 任务的执行体：提交到 TaskManager 并等待终态事件。

        状态机：pending → running → done/failed/cancelled。
        提交失败（已有同名任务在跑）时直接标记 failed，不阻塞队列其他任务。
        仅捕获具体业务异常，避免吞未预期错误。

        V1.17.11：改用 thread-safe 事件订阅替代 500ms 轮询。先订阅再
        start_pipeline，避免任务在订阅前已终态导致错过 _notify。subscriber_queue.get
        阻塞等待事件，timeout 时防御性回查状态兜底极端竞态。线程在等待期间阻塞，
        故每个 leaf 占用本线程池一个线程直到 TaskManager 任务结束。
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

            # V1.17.11：先订阅再 start_pipeline，避免任务在订阅前已终态导致错过 _notify。
            # 线程安全 queue 由 TaskManager._notify 直接 put，子线程无需 loop 引用。
            subscriber_queue = self._task_manager.subscribe_threadsafe(leaf_path)
            try:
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

                # 等待终态事件；paused 也视为终态（阶段暂停是预期行为，前端可触发后续阶段）。
                # timeout 时回查状态防御极端竞态（_notify 在 subscribe 与 get 之间已触发）。
                task_status = None
                while True:
                    try:
                        snapshot = subscriber_queue.get(timeout=self._poll_interval)
                        if snapshot is None:
                            # clear_status 哨兵：项目记录被删除，视为终止
                            task_status = self._task_manager.get_status(leaf_path)
                            break
                        if snapshot["task_status"] in (
                            "done", "failed", "cancelled", "paused",
                        ):
                            task_status = self._task_manager.get_status(leaf_path)
                            break
                    except thread_queue.Empty:
                        # 防御性回查：极端竞态下 _notify 可能在订阅前已触发，
                        # 此时队列永远不会有事件，必须主动查状态跳出。
                        current = self._task_manager.get_status(leaf_path)
                        if current.status in (
                            "done", "failed", "cancelled", "paused",
                        ):
                            task_status = current
                            break
            finally:
                self._task_manager.unsubscribe_threadsafe(leaf_path, subscriber_queue)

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
