"""流水线共享工具：自然排序、图片扫描、进度回调。"""
from __future__ import annotations

import logging
import re
import threading
from pathlib import Path
from typing import Callable

from ..models.text_block import SUPPORTED_IMAGE_EXTS

logger = logging.getLogger(__name__)

# V2.1.12：TOOL_DIRS 已迁至 config.py（打破 storage → pipeline 反向依赖）
from ..config import TOOL_DIRS

# 进度回调类型：(current, total, message) -> None
ProgressCallback = Callable[[int, int, str], None]


def natural_sort_key(path: str | Path) -> list:
    """自然排序键：page_2 < page_10（而非字典序 page_10 < page_2）。

    将路径中的数字段解析为 int，非数字段保持字符串。
    """
    s = str(path)
    parts = re.split(r"(\d+)", s)
    key = []
    for i, part in enumerate(parts):
        if i % 2 == 1:  # 数字段
            key.append((0, int(part)))
        else:
            key.append((1, part))
    return key


def scan_images(folder: str | Path) -> list[Path]:
    """扫描文件夹下的图片，按自然排序返回路径列表。"""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    images = [
        p for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in SUPPORTED_IMAGE_EXTS
    ]
    images.sort(key=natural_sort_key)
    return images


def discover_leaf_folders(root: str | Path) -> list[Path]:
    """递归发现所有叶子文件夹。

    V2.1.7：统一跳过 output/.manga_translator 目录（与 build_project_tree 一致）。
    """
    root = Path(root)
    if not root.is_dir():
        return []

    leaves: list[Path] = []

    def visit(folder: Path) -> None:
        subdirs = [
            p for p in folder.iterdir()
            if p.is_dir()
            and not p.name.startswith(".")
            and p.name not in TOOL_DIRS
        ]
        if not subdirs:
            if any(p.suffix.lower() in SUPPORTED_IMAGE_EXTS for p in folder.iterdir() if p.is_file()):
                leaves.append(folder)
        else:
            for sub in subdirs:
                visit(sub)

    visit(root)
    leaves.sort(key=natural_sort_key)
    return leaves


class ProgressTracker:
    """进度追踪器：聚合多次回调，便于 Web UI 轮询。"""

    def __init__(self, callback: ProgressCallback | None = None):
        self._callback = callback
        self._cancel_event: threading.Event | None = None
        self.current = 0
        self.total = 0
        self.message = ""
        self.stage = ""

    def update(self, current: int, total: int, message: str = "", stage: str = "") -> None:
        self.current = current
        self.total = total
        self.message = message
        if stage:
            self.stage = stage
        if self._callback:
            self._callback(current, total, message)

    def increment(self, message: str = "") -> None:
        self.current += 1
        if message:
            self.message = message
        if self._callback:
            self._callback(self.current, self.total, self.message)

    @property
    def ratio(self) -> float:
        return self.current / self.total if self.total > 0 else 0.0

    @property
    def is_cancelled(self) -> bool:
        return self._cancel_event is not None and self._cancel_event.is_set()

    def set_cancel_event(self, event: threading.Event) -> None:
        self._cancel_event = event
