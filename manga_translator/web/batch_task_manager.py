"""批量任务管理器。

V2.1.4：阶段串行+项目并发执行模型。
- 按 extract → translate → embed 固定顺序依次执行各阶段
- 阶段内多项目并发（并发度由 max_workers 控制）
- 同一时刻只执行一个阶段，避免跨阶段 VRAM 叠加
- 每阶段完成后聚合统计写入 batch_status.json，供项目列表页状态栏展示

从 web/tasks.py 拆分而来（S1-3.2），tasks.py 保留为 re-export 入口保持
import 兼容：`from manga_translator.web.tasks import BatchTaskManager` 仍可用。
"""
from __future__ import annotations

import logging
import queue as thread_queue
import threading
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from ..exceptions import (
    MangaTranslatorError,
    PipelineCancelled,
    ProjectCorruptedError,
    ProjectIOError,
)
from ..models.stage import (
    STAGE_KEY_CORRECT,
    STAGE_KEY_EMBED,
    STAGE_KEY_EXTRACT,
    STAGE_KEY_TRANSLATE,
    StageSwitch,
)
from ..storage.batch_status_store import save_stage_result
from ..storage.project_store import load_project
from .schemas import BatchStatus, LeafBatchStatus

if TYPE_CHECKING:
    from .task_manager import TaskManager

logger = logging.getLogger(__name__)

# V1.17.11：事件订阅超时回查间隔。_run_single_stage 已改为 thread-safe 事件订阅，
# 此间隔仅用于 subscriber_queue.get(timeout=) 与防御性状态回查（极端竞态兜底），
# 不再是高频轮询间隔。500ms 平衡响应速度与 CPU 开销。
_BATCH_POLL_INTERVAL_SECONDS = 0.5

# V2.1.4：阶段执行顺序（固定）
# V2.1.9：增加 correct 阶段（翻译后、嵌字前）
_STAGE_ORDER = [STAGE_KEY_EXTRACT, STAGE_KEY_TRANSLATE, STAGE_KEY_CORRECT, STAGE_KEY_EMBED]


@dataclass
class StageExecutionResult:
    """单个项目单个阶段的执行结果。

    用于阶段内并发执行后聚合统计，写入 batch_status.json 供前端状态栏展示。

    Attributes:
        leaf: leaf 路径（相对 root 的 POSIX 风格）
        leaf_name: 项目显示名（leaf 路径最后一段）
        success: 该阶段是否成功（无失败无异常）
        fallback_count: 提取阶段 OCR 回退数（仅 extract 阶段有意义）
        failed_count: 失败数（图片数或块数，取决于阶段）
        error: 异常摘要（失败时携带，供前端展示失败原因）
    """

    leaf: str
    leaf_name: str
    success: bool
    fallback_count: int = 0
    failed_count: int = 0
    error: str | None = None


class BatchTaskManager:
    """批量任务管理器：阶段串行+项目并发执行模型。

    V2.1.4 重构：从「项目级并发（每项目独立走完整流水线）」改为
    「阶段串行+项目并发（先所有项目提取，再翻译，再嵌字）」。

    优势：
    - 同一时刻只跑一个阶段，VRAM 模型类型单一，避免跨阶段叠加
    - 阶段边界清晰，统计聚合准确
    - inpainter 单例共享，多项目并发嵌字不重复加载模型

    并发模型：
        调度线程（独立 Thread）→ 阶段内项目并发（ThreadPoolExecutor）
        → 每个项目通过 TaskManager.start_pipeline 执行单阶段
        → 阶段内所有项目完成后，聚合统计 → 进入下一阶段

    调度线程不占用 ThreadPoolExecutor 的 worker slot，确保 max_workers
    完全用于项目并发执行，而非被调度线程阻塞。
    """

    def __init__(
        self,
        task_manager: TaskManager,
        max_workers: int = 2,
        poll_interval: float = _BATCH_POLL_INTERVAL_SECONDS,
    ):
        self._task_manager = task_manager
        self._max_workers = max_workers
        self._poll_interval = poll_interval
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="manga-batch"
        )
        self._batches: dict[str, BatchStatus] = {}
        self._lock = threading.Lock()
        # V2.1.4：已取消的 batch_id 集合，_run_batch_stages 在阶段间检查
        self._cancelled_batches: set[str] = set()
        # V2.1.4：调度线程引用（daemon，进程退出时自动终止）
        self._scheduler_threads: dict[str, threading.Thread] = {}

    def start_batch(
        self,
        leaf_paths: list[str],
        pipeline_config: dict,
        stage_switches: dict | None = None,
        pause_after: dict | None = None,
    ) -> str:
        """排队批量任务，返回 batch_id。

        V2.1.4：阶段串行+项目并发模型。
        提交一个 _run_batch_stages 调度线程，依次执行各阶段（extract → translate → embed），
        阶段内多项目并发。每阶段完成后聚合统计写入 batch_status.json。

        调度线程使用独立 Thread 而非 executor.submit，避免占用 max_workers
        的 worker slot。executor 专用于阶段内项目并发执行。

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
            self._cancelled_batches.discard(batch_id)

        # V2.1.4：确定要执行的阶段（按 extract → translate → embed 固定顺序）
        if stage_switches is not None:
            enabled_stages = [
                s for s in _STAGE_ORDER
                if stage_switches.get(s, StageSwitch()).enabled
            ]
        else:
            enabled_stages = list(_STAGE_ORDER)

        # 提交阶段串行调度线程（独立 Thread，不占用 executor worker slot）
        # executor 专用于阶段内项目并发，确保 max_workers 完全用于项目执行
        thread = threading.Thread(
            target=self._run_batch_stages,
            args=(
                batch_id,
                leaf_paths,
                pipeline_config,
                stage_switches,
                pause_after,
                enabled_stages,
            ),
            name=f"manga-batch-scheduler-{batch_id}",
            daemon=True,
        )
        with self._lock:
            self._scheduler_threads[batch_id] = thread
        thread.start()
        return batch_id

    def _run_batch_stages(
        self,
        batch_id: str,
        leaf_paths: list[str],
        pipeline_config: dict,
        stage_switches: dict | None,
        pause_after: dict | None,
        enabled_stages: list[str],
    ) -> None:
        """阶段串行调度：依次执行每个阶段，阶段内项目并发。

        每个阶段：
        1. 检查取消信号（_cancelled_batches）
        2. 重置 leaf 状态为 pending（保留 failed/cancelled 的 leaf 不重置）
        3. 构造只启用当前阶段的 stage_switches
        4. 阶段内项目并发执行（_run_stage_concurrent）
        5. 聚合统计写入 batch_status.json（_aggregate_and_persist_stage）

        阶段间检查取消信号，已取消时停止后续阶段。
        """
        try:
            for stage in enabled_stages:
                # 检查取消
                with self._lock:
                    if batch_id in self._cancelled_batches:
                        logger.info(
                            "批量任务 %s 已取消，停止后续阶段", batch_id
                        )
                        return

                # 重置 leaf 状态为 pending，准备本阶段执行
                # failed/cancelled 的 leaf 保留状态，不在本阶段执行
                with self._lock:
                    batch = self._batches[batch_id]
                    batch.current_stage = stage
                    for leaf in leaf_paths:
                        ls = batch.leaf_statuses[leaf]
                        if ls.status not in ("failed", "cancelled"):
                            ls.status = "pending"
                            ls.current_stage = stage
                            ls.error = None
                    # 从 leaf_statuses 重新计算计数器
                    batch.pending = sum(
                        1 for ls in batch.leaf_statuses.values()
                        if ls.status == "pending"
                    )
                    batch.running = 0
                    batch.done = 0
                    batch.failed = sum(
                        1 for ls in batch.leaf_statuses.values()
                        if ls.status in ("failed", "cancelled")
                    )

                logger.info(
                    "批量任务 %s 开始阶段: %s（%d 个项目）",
                    batch_id,
                    stage,
                    len(leaf_paths),
                )

                # 构造只启用当前阶段的 stage_switches
                # 其他阶段设为 enabled=False，runner 内部会跳过
                single_stage_switches = {
                    s: StageSwitch(enabled=(s == stage))
                    for s in _STAGE_ORDER
                }

                # 阶段内项目并发
                started_at = datetime.now().isoformat(timespec="seconds")
                stage_results = self._run_stage_concurrent(
                    batch_id,
                    leaf_paths,
                    stage,
                    pipeline_config,
                    single_stage_switches,
                    pause_after,
                )
                finished_at = datetime.now().isoformat(timespec="seconds")

                # 聚合该阶段统计并写入持久化
                self._aggregate_and_persist_stage(
                    batch_id, stage, stage_results, started_at, finished_at
                )

                logger.info(
                    "批量任务 %s 阶段 %s 完成", batch_id, stage
                )
        except Exception as e:
            # AGENTS.md 合理例外：调度线程顶层兜底，防止线程异常退出导致批量卡死。
            # 记录错误后由 finally 清理 current_stage 并标记 finished。
            logger.error(
                "批量任务 %s 调度异常: %s", batch_id, e, exc_info=True
            )
        finally:
            # V2.1.4：无论正常完成、取消还是异常，都标记 finished=True
            # 前端通过 finished 字段判断批量是否结束（不能仅靠 done+failed==total，
            # 因阶段串行模型每阶段重置计数器）
            with self._lock:
                batch = self._batches.get(batch_id)
                if batch is not None:
                    batch.current_stage = ""
                    batch.finished = True

    def _run_stage_concurrent(
        self,
        batch_id: str,
        leaf_paths: list[str],
        stage: str,
        pipeline_config: dict,
        stage_switches: dict[str, StageSwitch],
        pause_after: dict | None,
    ) -> list[StageExecutionResult]:
        """并发执行所有项目的指定阶段，返回每个项目的结果列表。

        跳过已 failed/cancelled 的 leaf（前序阶段失败的 leaf 不再执行后续阶段）。
        使用 ThreadPoolExecutor 并发提交，通过 future.result() 等待全部完成。

        Args:
            batch_id: 批量任务 ID
            leaf_paths: 所有 leaf 路径（已 failed/cancelled 的会被跳过）
            stage: 当前阶段名（extract/translate/embed）
            pipeline_config: 流水线配置字典
            stage_switches: 单阶段开关（仅当前阶段 enabled=True）
            pause_after: 阶段后暂停配置

        Returns:
            每个执行了的 leaf 的 StageExecutionResult 列表
        """
        futures: dict[str, Future[StageExecutionResult]] = {}

        for leaf in leaf_paths:
            with self._lock:
                # 检查取消
                if batch_id in self._cancelled_batches:
                    break
                ls = self._batches[batch_id].leaf_statuses[leaf]
                if ls.status in ("failed", "cancelled"):
                    # 前序阶段失败的 leaf 不执行本阶段
                    continue
            try:
                future = self._executor.submit(
                    self._run_single_stage,
                    batch_id,
                    leaf,
                    stage,
                    pipeline_config,
                    stage_switches,
                    pause_after,
                )
                futures[leaf] = future
            except RuntimeError:
                # executor 已关闭（shutdown 调用后）
                logger.warning(
                    "批量任务 %s 提交 leaf %s 失败：executor 已关闭",
                    batch_id,
                    leaf,
                )
                break

        # 等待所有 future 完成
        results: list[StageExecutionResult] = []
        for leaf, future in futures.items():
            try:
                result = future.result()
                results.append(result)
            except Exception as e:
                # _run_single_stage 内部已捕获业务异常，此处仅防御未预期错误
                results.append(
                    StageExecutionResult(
                        leaf=leaf,
                        leaf_name=Path(leaf).name,
                        success=False,
                        error=f"{type(e).__name__}: {e}",
                    )
                )
        return results

    def _run_single_stage(
        self,
        batch_id: str,
        leaf: str,
        stage: str,
        pipeline_config: dict,
        stage_switches: dict[str, StageSwitch],
        pause_after: dict | None,
    ) -> StageExecutionResult:
        """执行单个项目的指定阶段。

        通过 TaskManager.start_pipeline 提交单阶段任务（stage_switches 仅启用当前阶段），
        然后通过 thread-safe 事件订阅等待终态。终态后从 project.json 采集阶段统计。

        状态机：pending → running → done/failed/cancelled。
        提交失败（已有同名任务在跑）时返回 failed 结果，不阻塞队列其他任务。

        V1.17.11：改用 thread-safe 事件订阅替代 500ms 轮询。先订阅再
        start_pipeline，避免任务在订阅前已终态导致错过 _notify。
        """
        leaf_path = Path(leaf)

        # V2.1.4：检查 leaf 是否已被取消或已失败
        # cancel_batch 可能在任务提交到 executor 后、_run_single_stage 执行前
        # 已将 leaf 标记为 cancelled。此时不应执行，直接返回失败结果。
        with self._lock:
            batch = self._batches[batch_id]
            ls = batch.leaf_statuses[leaf]
            if ls.status in ("failed", "cancelled"):
                return StageExecutionResult(
                    leaf=leaf,
                    leaf_name=leaf_path.name,
                    success=False,
                    error=f"leaf 已 {ls.status}，跳过执行",
                )
            # 标记 running：在锁内同步更新计数，避免与 get_batch_status 竞态
            ls.status = "running"
            ls.current_stage = stage
            ls.error = None
            batch.pending -= 1
            batch.running += 1

        try:
            # 把 stage_switches / pause_after 放入 cfg，由 TaskManager._run_pipeline
            # 透传给 run_full_pipeline；review_checkpoint=False 让 pause_after 接管暂停
            cfg = dict(pipeline_config)
            cfg["stage_switches"] = stage_switches
            if pause_after is not None:
                cfg["pause_after"] = pause_after

            # V1.17.11：先订阅再 start_pipeline，避免任务在订阅前已终态导致错过 _notify。
            subscriber_queue = self._task_manager.subscribe_threadsafe(leaf_path)
            submitted = False
            try:
                submitted = self._task_manager.start_pipeline(
                    leaf_path, cfg, review_checkpoint=False,
                )
                if not submitted:
                    # 已有同名任务在跑：标记 failed 避免阻塞队列其他任务
                    with self._lock:
                        batch = self._batches[batch_id]
                        ls = batch.leaf_statuses[leaf]
                        ls.status = "failed"
                        ls.error = "项目已有任务在运行，未提交"
                        batch.running -= 1
                        batch.failed += 1
                    return StageExecutionResult(
                        leaf=leaf,
                        leaf_name=leaf_path.name,
                        success=False,
                        error="项目已有任务在运行，未提交",
                    )

                # 等待终态事件；paused 也视为终态（阶段暂停是预期行为）。
                while True:
                    try:
                        snapshot = subscriber_queue.get(
                            timeout=self._poll_interval
                        )
                        if snapshot is None:
                            # clear_status 哨兵：项目记录被删除，视为终止
                            break
                        if snapshot["task_status"] in (
                            "done", "failed", "cancelled", "paused",
                        ):
                            break
                    except thread_queue.Empty:
                        # 防御性回查：极端竞态下 _notify 可能在订阅前已触发
                        current = self._task_manager.get_status(leaf_path)
                        if current.status in (
                            "done", "failed", "cancelled", "paused",
                        ):
                            break
            finally:
                self._task_manager.unsubscribe_threadsafe(
                    leaf_path, subscriber_queue
                )

            # 同步最终状态到 LeafBatchStatus
            task_status = self._task_manager.get_status(leaf_path)
            with self._lock:
                batch = self._batches[batch_id]
                ls = batch.leaf_statuses[leaf]
                # V2.1.4：cancel_batch 可能已将 leaf 标记为 cancelled 并更新计数，
                # 此时不重复更新（避免 running 计数变负、failed 重复累加）
                if ls.status == "cancelled":
                    return self._collect_stage_result(
                        leaf, stage, submitted=submitted
                    )
                batch.running -= 1
                if task_status.status == "done":
                    ls.status = "done"
                    batch.done += 1
                elif task_status.status == "paused":
                    # 阶段暂停视为成功完成本阶段调度
                    ls.status = "done"
                    batch.done += 1
                elif task_status.status == "cancelled":
                    ls.status = "cancelled"
                    batch.failed += 1
                else:
                    ls.status = "failed"
                    ls.error = task_status.error
                    batch.failed += 1

            return self._collect_stage_result(leaf, stage, submitted=submitted)
        except (
            MangaTranslatorError, ProjectIOError, ProjectCorruptedError
        ) as e:
            logger.error(
                "批量任务 %s 中 leaf %s 阶段 %s 失败: %s",
                batch_id, leaf, stage, e,
            )
            with self._lock:
                batch = self._batches[batch_id]
                ls = batch.leaf_statuses[leaf]
                if ls.status == "running":
                    batch.running -= 1
                if ls.status != "cancelled":
                    ls.status = "failed"
                    ls.error = f"{type(e).__name__}: {e}"
                    batch.failed += 1
            return StageExecutionResult(
                leaf=leaf,
                leaf_name=leaf_path.name,
                success=False,
                error=f"{type(e).__name__}: {e}",
            )
        except PipelineCancelled:
            logger.info(
                "批量任务 %s 中 leaf %s 阶段 %s 已取消",
                batch_id, leaf, stage,
            )
            with self._lock:
                batch = self._batches[batch_id]
                ls = batch.leaf_statuses[leaf]
                if ls.status == "running":
                    batch.running -= 1
                if ls.status != "cancelled":
                    ls.status = "cancelled"
                    batch.failed += 1
            return StageExecutionResult(
                leaf=leaf,
                leaf_name=leaf_path.name,
                success=False,
                error="cancelled",
            )

    def _collect_stage_result(
        self, leaf: str, stage: str, submitted: bool = True
    ) -> StageExecutionResult:
        """从 project.json 的 stage_stats 采集单个项目该阶段的执行结果。

        阶段统计由 pipeline 函数在阶段完成时写入 project.stage_stats，
        结构示例：
            extract: {"fallback_block_ids": [...], "failed_image_indices": [...]}
            translate: {"failed_block_ids": [...]}
            embed: {"failed_image_indices": [...]}

        Args:
            leaf: leaf 路径
            stage: 阶段名（extract/translate/embed）
            submitted: 任务是否成功提交到 TaskManager

        Returns:
            StageExecutionResult 包含成功/失败/回退统计
        """
        leaf_path = Path(leaf)
        leaf_name = leaf_path.name

        if not submitted:
            return StageExecutionResult(
                leaf=leaf,
                leaf_name=leaf_name,
                success=False,
                error="项目已有任务在运行，未提交",
            )

        try:
            project = load_project(leaf_path)
        except (ProjectIOError, ProjectCorruptedError, OSError) as e:
            return StageExecutionResult(
                leaf=leaf,
                leaf_name=leaf_name,
                success=False,
                error=f"无法加载 project.json: {e}",
            )

        # V2.1.4：load_project 返回 None 表示项目无 project.json（如批量执行中
        # pipeline 异常未持久化）。不能访问 stage_stats，按失败处理。
        if project is None:
            task_status = self._task_manager.get_status(leaf_path)
            return StageExecutionResult(
                leaf=leaf,
                leaf_name=leaf_name,
                success=False,
                error=f"project.json 不存在（task_status={task_status.status})",
            )

        stats = project.stage_stats.get(stage, {})
        task_status = self._task_manager.get_status(leaf_path)
        task_ok = task_status.status == "done"

        if stage == STAGE_KEY_EXTRACT:
            fallback_count = len(stats.get("fallback_block_ids", []))
            failed_count = len(stats.get("failed_image_indices", []))
            # V2.1.7.4：回退的不算成功 — 全部回退时 success=false
            success = task_ok and failed_count == 0 and fallback_count == 0
            return StageExecutionResult(
                leaf=leaf,
                leaf_name=leaf_name,
                success=success,
                fallback_count=fallback_count,
                failed_count=failed_count,
                error=task_status.error if not task_ok else None,
            )
        elif stage == STAGE_KEY_TRANSLATE:
            failed_count = len(stats.get("failed_block_ids", []))
            success = task_ok and failed_count == 0
            return StageExecutionResult(
                leaf=leaf,
                leaf_name=leaf_name,
                success=success,
                failed_count=failed_count,
                error=task_status.error if not task_ok else None,
            )
        elif stage == STAGE_KEY_EMBED:
            failed_count = len(stats.get("failed_image_indices", []))
            success = task_ok and failed_count == 0
            return StageExecutionResult(
                leaf=leaf,
                leaf_name=leaf_name,
                success=success,
                failed_count=failed_count,
                error=task_status.error if not task_ok else None,
            )
        elif stage == STAGE_KEY_CORRECT:
            # V2.1.9：correct 阶段统计
            flagged_count = len(stats.get("flagged_block_ids", []))
            success = task_ok  # correct 阶段无严重失败，仅标记可疑块
            return StageExecutionResult(
                leaf=leaf,
                leaf_name=leaf_name,
                success=success,
                failed_count=flagged_count,
                error=task_status.error if not task_ok else None,
            )
        # 未知阶段（如 export）：仅以 task_status 判断
        return StageExecutionResult(
            leaf=leaf,
            leaf_name=leaf_name,
            success=task_ok,
            error=task_status.error if not task_ok else None,
        )

    def _aggregate_and_persist_stage(
        self,
        batch_id: str,
        stage: str,
        results: list[StageExecutionResult],
        started_at: str,
        finished_at: str,
    ) -> None:
        """聚合阶段结果并写入 batch_status.json 持久化。

        将每个项目的 StageExecutionResult 转为 dict，组装阶段级聚合数据，
        通过 save_stage_result 增量写入（保留其他阶段）。

        Args:
            batch_id: 批量任务 ID
            stage: 阶段名（extract/translate/embed）
            results: 该阶段所有项目的执行结果列表
            started_at: 阶段开始时间 ISO 字符串
            finished_at: 阶段结束时间 ISO 字符串
        """
        success_count = sum(1 for r in results if r.success)
        result_dicts = [
            {
                "leaf": r.leaf,
                "leaf_name": r.leaf_name,
                "success": r.success,
                "fallback_count": r.fallback_count,
                "failed_count": r.failed_count,
                "error": r.error,
            }
            for r in results
        ]
        stage_result = {
            "batch_id": batch_id,
            "total": len(results),
            "success": success_count,
            "started_at": started_at,
            "finished_at": finished_at,
            "results": result_dicts,
        }
        try:
            save_stage_result(stage, stage_result)
        except OSError as e:
            # 持久化失败不影响批量执行，仅记录日志
            logger.error(
                "写入批量状态阶段 %s 失败: %s", stage, e
            )

    def get_batch_status(self, batch_id: str) -> BatchStatus | None:
        """查询批量进度。返回 None 表示 batch_id 不存在（已过期或未创建）。"""
        with self._lock:
            return self._batches.get(batch_id)

    # ============================================================
    # V2.4.1：批量目标块重做（重新提取 / 重新翻译）
    # ============================================================

    def start_rework_batch(
        self,
        leaf_paths: list[str],
        rework_type: str,
    ) -> str:
        """排队批量目标块重做任务，返回 batch_id。

        对所有选中项目的目标块执行同一重做类型（reextract / retranslate）。
        复用 BatchStatus 的 batch_id / leaf_statuses / SSE 进度通道，前端
        与批量流水线一致地通过 GET /api/projects/batch/{batch_id}/events 订阅。

        调度线程遍历 leaf，逐个通过 TaskManager.start_rework 提交并等待终态，
        聚合到 leaf_statuses。与阶段串行流水线不同，rework 无阶段概念，
        current_stage 固定为 rework 类型。
        """
        batch_id = (
            f"rework_{datetime.now().strftime('%Y%m%d%H%M%S')}_"
            f"{uuid.uuid4().hex[:8]}"
        )
        leaf_statuses = {
            leaf: LeafBatchStatus(leaf=leaf, status="pending", current_stage=rework_type)
            for leaf in leaf_paths
        }
        status = BatchStatus(
            batch_id=batch_id,
            total=len(leaf_paths),
            pending=len(leaf_paths),
            leaf_statuses=leaf_statuses,
            current_stage=rework_type,
        )
        with self._lock:
            self._batches[batch_id] = status
            self._cancelled_batches.discard(batch_id)

        thread = threading.Thread(
            target=self._run_rework_batch,
            args=(batch_id, leaf_paths, rework_type),
            name=f"manga-batch-rework-{batch_id}",
            daemon=True,
        )
        with self._lock:
            self._scheduler_threads[batch_id] = thread
        thread.start()
        return batch_id

    def _run_rework_batch(
        self,
        batch_id: str,
        leaf_paths: list[str],
        rework_type: str,
    ) -> None:
        """批量 rework 调度线程：逐个 leaf 提交目标块重做任务并等待终态。

        使用 thread-safe 事件订阅等待 TaskManager 任务的 done/failed/cancelled，
        与 _run_single_stage 的等待逻辑一致。任一步骤对单个 leaf 独立，某 leaf
        失败不影响其他 leaf。取消信号（_cancelled_batches）在遍历间隙检查。
        """
        try:
            for leaf in leaf_paths:
                with self._lock:
                    if batch_id in self._cancelled_batches:
                        # 后续 leaf 标记为 cancelled
                        for remaining in leaf_paths[leaf_paths.index(leaf):]:
                            ls = self._batches[batch_id].leaf_statuses[remaining]
                            if ls.status == "pending":
                                ls.status = "cancelled"
                                self._batches[batch_id].failed += 1
                                self._batches[batch_id].pending -= 1
                        break
                    batch = self._batches[batch_id]
                    ls = batch.leaf_statuses[leaf]
                    ls.status = "running"
                    batch.pending -= 1
                    batch.running += 1

                leaf_path = Path(leaf)
                subscriber_queue = self._task_manager.subscribe_threadsafe(leaf_path)
                submitted = False
                try:
                    submitted = self._task_manager.start_rework(
                        leaf_path, rework_type,
                    )
                    if not submitted:
                        with self._lock:
                            batch = self._batches[batch_id]
                            ls = batch.leaf_statuses[leaf]
                            ls.status = "failed"
                            ls.error = "项目已有任务在运行，未提交"
                            batch.running -= 1
                            batch.failed += 1
                        continue

                    while True:
                        try:
                            snapshot = subscriber_queue.get(
                                timeout=self._poll_interval
                            )
                            if snapshot is None:
                                break
                            if snapshot["task_status"] in ("done", "failed", "cancelled"):
                                break
                        except thread_queue.Empty:
                            current = self._task_manager.get_status(leaf_path)
                            if current.status in ("done", "failed", "cancelled"):
                                break
                finally:
                    self._task_manager.unsubscribe_threadsafe(
                        leaf_path, subscriber_queue
                    )

                task_status = self._task_manager.get_status(leaf_path)
                with self._lock:
                    batch = self._batches[batch_id]
                    ls = batch.leaf_statuses[leaf]
                    if ls.status == "cancelled":
                        continue
                    batch.running -= 1
                    if task_status.status == "done":
                        ls.status = "done"
                        batch.done += 1
                    elif task_status.status == "cancelled":
                        ls.status = "cancelled"
                        batch.failed += 1
                    else:
                        ls.status = "failed"
                        ls.error = task_status.error
                        batch.failed += 1
        except Exception as e:
            logger.error(
                "批量 rework %s 调度异常: %s", batch_id, e, exc_info=True
            )
        finally:
            with self._lock:
                batch = self._batches.get(batch_id)
                if batch is not None:
                    batch.current_stage = ""
                    batch.finished = True

    def cancel_batch(self, batch_id: str) -> bool:
        """取消批量任务（已完成的不可取消）。

        V2.1.4：将 batch_id 加入 _cancelled_batches，_run_batch_stages 在
        阶段间检查并停止后续阶段。同时取消当前阶段中 running/pending 的 leaf。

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
            # V2.1.4：标记批量任务已取消，调度线程在下一阶段间检查
            self._cancelled_batches.add(batch_id)
            # 收集需要取消的 leaf
            leaves_to_cancel = [
                (leaf, ls.status)
                for leaf, ls in batch.leaf_statuses.items()
                if ls.status in ("pending", "running")
            ]
            for leaf, old_status in leaves_to_cancel:
                ls = batch.leaf_statuses[leaf]
                if old_status == "pending":
                    batch.pending -= 1
                elif old_status == "running":
                    batch.running -= 1
                ls.status = "cancelled"
                batch.failed += 1

        # 锁外调用 TaskManager.cancel 避免 IO 持锁
        for leaf, _old in leaves_to_cancel:
            self._task_manager.cancel(Path(leaf))
        return True

    def shutdown(self) -> None:
        """关闭批量线程池，释放后台线程资源。

        V2.1.7.1：先取消所有运行中的批量任务再关闭线程池，
        避免调度线程和工作线程阻塞主进程退出。
        """
        # 取消所有运行中的批量任务
        with self._lock:
            active_batch_ids = [
                bid for bid, batch in self._batches.items()
                if batch.running > 0 or batch.pending > 0
            ]
        for bid in active_batch_ids:
            self.cancel_batch(bid)

        if active_batch_ids:
            logger.info("等待 %d 个批量任务取消...", len(active_batch_ids))
            self._executor.shutdown(wait=True, cancel_futures=True)
        else:
            self._executor.shutdown(wait=False)
