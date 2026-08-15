"""后台任务执行器（re-export 入口）。

# DEPRECATED(2.4.0 移除): S1-3.2 拆分兼容壳，新代码请直接 import
# manga_translator.web.task_manager / batch_task_manager / core.engine_registry。

原 tasks.py 已拆分为两个职责子模块（S1-3.2）：
- task_manager.py：TaskStatus / TaskManager / 辅助函数
- batch_task_manager.py：BatchTaskManager / 批量轮询常量

本文件保留为 re-export 入口，保持常用 import 路径兼容。
注意：旧版 get_paddle_engine / get_paddle_vl_engine / get_qwen_vl_engine /
get_ppocr_det / get_ppocr_v6_engine 等单例 getter 已在 M5 中迁移至
``core.engine_registry``，通过 ``get_engine()`` 统一查询。
"""
from __future__ import annotations

from ..core.engine_registry import get_engine
from .batch_task_manager import BatchTaskManager
from .task_manager import (
    TaskManager,
    TaskStatus,
    _detach_log_handler,
    get_detector_and_ocr,
)
from .services.render_params import resolve_font, resolve_stroke_params

__all__ = [
    "BatchTaskManager",
    "TaskManager",
    "TaskStatus",
    "_detach_log_handler",
    "resolve_font",
    "resolve_stroke_params",
    "get_detector_and_ocr",
    "get_engine",
]
