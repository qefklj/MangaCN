"""批量执行状态持久化：阶段级增量更新。

V2.1.4 新增：存储批量执行的阶段级聚合统计，供项目列表页状态栏展示。

设计要点：
    - 文件路径：~/.manga_translator/batch_status.json
    - 阶段级增量更新：新批量执行覆盖其包含的阶段，保留未包含的阶段
    - 原子写：NamedTemporaryFile + os.replace（参照 project_store.py 模式）
    - 线程安全：threading.Lock 保护 read-modify-write

数据结构：
    {
        "version": 1,
        "last_updated": "2026-08-02T16:45:00",
        "stages": {
            "extract": {
                "batch_id": "20260802_153000_abc123",
                "total": 10,
                "success": 8,
                "started_at": "...",
                "finished_at": "...",
                "results": [
                    {"leaf": "...", "leaf_name": "...", "success": true,
                     "fallback_count": 3, "failed_count": 0}
                ]
            },
            "translate": {...},
            "embed": {...}
        }
    }
"""
from __future__ import annotations

import json
import logging
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# 批量状态文件路径：~/.manga_translator/batch_status.json
DEFAULT_BATCH_STATUS_PATH = Path.home() / ".manga_translator" / "batch_status.json"

# 线程安全锁：保护 read-modify-write 操作
_store_lock = threading.Lock()

# 当前使用的状态文件路径（可被测试覆盖）
_status_path: Path = DEFAULT_BATCH_STATUS_PATH


def set_status_path(path: Path | str | None) -> None:
    """设置状态文件路径（仅供测试使用）。

    传入 None 恢复默认路径。
    """
    global _status_path
    if path is None:
        _status_path = DEFAULT_BATCH_STATUS_PATH
    else:
        _status_path = Path(path)


def _empty_status() -> dict[str, Any]:
    """返回空的状态结构。"""
    return {"version": 1, "last_updated": "", "stages": {}}


def load_batch_status() -> dict[str, Any]:
    """加载批量状态。文件不存在或损坏返回空结构。

    Returns:
        {"version": 1, "last_updated": "...", "stages": {...}}
    """
    if not _status_path.exists():
        return _empty_status()
    try:
        with _status_path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or "stages" not in data:
            logger.warning("批量状态文件结构异常，返回空结构: %s", _status_path)
            return _empty_status()
        return data
    except (json.JSONDecodeError, OSError) as e:
        logger.warning("加载批量状态失败，返回空结构: %s", e)
        return _empty_status()


def save_stage_result(
    stage: str,
    result: dict[str, Any],
) -> None:
    """增量更新某个阶段的结果，保留其他阶段。

    Args:
        stage: 阶段名称（extract / translate / embed）
        result: 阶段结果字典，包含 batch_id / total / success /
                started_at / finished_at / results
    """
    with _store_lock:
        data = load_batch_status()
        data["stages"][stage] = result
        data["last_updated"] = datetime.now().isoformat(timespec="seconds")
        _write_atomic(data)


def clear_batch_status() -> None:
    """清空全部批量状态（写入空结构）。"""
    with _store_lock:
        data = _empty_status()
        data["last_updated"] = datetime.now().isoformat(timespec="seconds")
        _write_atomic(data)


def _write_atomic(data: dict[str, Any]) -> None:
    """原子写入状态文件。

    使用 NamedTemporaryFile + os.replace 模式（参照 project_store.py），
    Windows 上对 os.replace 做重试避免 PermissionError。
    """
    _status_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            dir=str(_status_path.parent),
            prefix=".batch_status.",
            suffix=".tmp",
            delete=False,
            encoding="utf-8",
        ) as tmp:
            json.dump(data, tmp, ensure_ascii=False, indent=2)
            tmp_path = Path(tmp.name)
        atomic_replace(tmp_path, _status_path)
    except OSError as e:
        logger.error("写入批量状态文件失败 %s: %s", _status_path, e)
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


from ._fileutil import atomic_replace  # S3：抽取到 _fileutil.py 共享单一实现
