"""日志设施：项目级别的文件日志配置。

与 config.py 平级——日志是横切设施，不属于任何一层。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from .storage.paths import ensure_project_dirs, log_path

if TYPE_CHECKING:
    from typing import Any


def setup_logging(leaf_folder: str | Path, level: int = logging.INFO) -> logging.Handler:
    """为指定项目配置文件日志 handler，返回该 handler。

    调用方负责在结束时 handler.close()，或使用模块级 logger 即可。

    幂等性：重复调用同一路径会先移除旧 handler 再加新的，
    避免测试或断点续做场景下 handler 累积导致日志被重复写入多次。
    """
    ensure_project_dirs(leaf_folder)
    logger = logging.getLogger("manga_translator")
    log_file = log_path(leaf_folder)

    # 放行 level 及以上日志到 handler：logger 默认 NOTSET 时继承 root 的 WARNING，
    # 会过滤掉 INFO 级别记录导致文件日志为空（Web 模式未调用 basicConfig），
    # 故在 logger 当前有效级别更严格时显式降到 level，仅放宽不收紧
    if logger.getEffectiveLevel() > level:
        logger.setLevel(level)

    # 先移除指向同一日志文件的旧 handler，避免累积
    # 累积会导致一条日志被写入多次，并使测试结束后子线程持有已关闭的 stream
    for h in list(logger.handlers):
        if isinstance(h, logging.FileHandler) and getattr(h, "baseFilename", None) == str(log_file):
            try:
                h.close()
            except OSError:
                # 文件已被外部关闭或不可访问：忽略，仍从 logger 移除
                pass
            logger.removeHandler(h)

    handler = logging.FileHandler(log_file, encoding="utf-8")
    handler.setLevel(level)
    handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    logger.addHandler(handler)
    return handler