"""S3：文件操作工具函数（storage 包内使用）。

当前包含：
- atomic_replace：Windows 上对 os.replace 做重试的原子替换实现。
"""

from __future__ import annotations

import os
import time
from pathlib import Path


def atomic_replace(src: Path, dst: Path, max_attempts: int = 6, backoff: float = 0.05) -> None:
    """在 Windows 上对 os.replace 做重试，避免文件被并发读取时 PermissionError。

    Windows 上若另一进程/线程正在读取 dst（如 /progress 路由 load_project），
    os.replace 会抛 PermissionError [WinError 5]。短退避后重试通常即可成功，
    总等待上限约 max_attempts * backoff 秒（默认 0.3s），不影响正常路径性能。
    """
    last_err: OSError | None = None
    for attempt in range(max_attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError as e:
            last_err = e
            if attempt < max_attempts - 1:
                time.sleep(backoff)
    assert last_err is not None
    raise last_err