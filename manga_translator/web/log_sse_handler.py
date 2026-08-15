"""日志 SSE 推送 handler。

2.3.15 L3：自 web/task_manager.py 拆分，存放 LogSSEHandler。
"""
from __future__ import annotations

import logging
from pathlib import Path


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