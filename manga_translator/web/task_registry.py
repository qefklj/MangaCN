"""任务表数据结构与任务状态管理基础。

2.3.15 L3：自 web/task_manager.py 拆分，存放 TaskStatus 和 _detach_log_handler。
"""
import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..pipeline.utils import ProgressTracker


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
