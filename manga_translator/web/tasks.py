"""后台任务执行器（re-export 入口）。

原 tasks.py 已拆分为两个职责子模块（S1-3.2）：
- task_manager.py：TaskStatus / TaskManager / 辅助函数 / OCR 单例
- batch_task_manager.py：BatchTaskManager / 批量轮询常量

本文件保留为 re-export 入口，保持 `from manga_translator.web.tasks import
TaskManager, BatchTaskManager, TaskStatus, get_detector_and_ocr` 等 import
路径兼容，避免外部调用方与测试因拆分而大面积修改 import 语句。

注意：测试中 patch 路径应指向实际定义模块：
- `manga_translator.web.task_manager.run_full_pipeline`（而非本模块）
- `manga_translator.web.task_manager.embed`
- `manga_translator.web.task_manager.load_project`
"""
from __future__ import annotations

from .batch_task_manager import BatchTaskManager
from .task_manager import (
    TaskManager,
    TaskStatus,
    _detach_log_handler,
    _resolve_font,
    _resolve_stroke_params,
    get_detector_and_ocr,
)

__all__ = [
    "BatchTaskManager",
    "TaskManager",
    "TaskStatus",
    "_detach_log_handler",
    "_resolve_font",
    "_resolve_stroke_params",
    "get_detector_and_ocr",
]
