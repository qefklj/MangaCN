"""项目状态的 JSON 持久化。

每个叶子文件夹下生成 `.manga_translator/project.json`：
    some_manga/
    ├── page_001.jpg
    ├── .manga_translator/
    │   ├── project.json
    │   └── run.log
    └── output/

写入采用原子替换（先写临时文件再 rename），避免崩溃时损坏已有状态。
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path

from ..exceptions import ProjectCorruptedError, ProjectIOError
from ..models.project import Project

logger = logging.getLogger(__name__)

# 项目元数据目录名（叶子文件夹下）
PROJECT_DIRNAME = ".manga_translator"
PROJECT_FILENAME = "project.json"
LOG_FILENAME = "run.log"
OUTPUT_DIRNAME = "output"


def project_dir(leaf_folder: str | Path) -> Path:
    """叶子文件夹下的 .manga_translator/ 目录。"""
    return Path(leaf_folder) / PROJECT_DIRNAME


def project_json_path(leaf_folder: str | Path) -> Path:
    """project.json 完整路径。"""
    return project_dir(leaf_folder) / PROJECT_FILENAME


def log_path(leaf_folder: str | Path) -> Path:
    """run.log 完整路径。"""
    return project_dir(leaf_folder) / LOG_FILENAME


def output_dir(leaf_folder: str | Path) -> Path:
    """嵌字输出目录。"""
    return Path(leaf_folder) / OUTPUT_DIRNAME


def ensure_project_dirs(leaf_folder: str | Path) -> Path:
    """确保 .manga_translator/ 目录存在，返回该路径。"""
    p = project_dir(leaf_folder)
    p.mkdir(parents=True, exist_ok=True)
    return p


def save_project(project: Project, leaf_folder: str | Path | None = None) -> Path:
    """保存项目状态到 project.json。

    leaf_folder 默认使用 project.root_path。
    返回写入的路径。
    """
    folder = Path(leaf_folder) if leaf_folder else Path(project.root_path)
    ensure_project_dirs(folder)
    target = project_json_path(folder)

    # 更新时间戳
    project.updated_at = datetime.now().isoformat(timespec="seconds")

    data = project.to_dict()
    try:
        # 原子写：临时文件 + rename
        with tempfile.NamedTemporaryFile(
            mode="w",
            dir=str(target.parent),
            prefix=".project.",
            suffix=".tmp",
            delete=False,
            encoding="utf-8",
        ) as tmp:
            json.dump(data, tmp, ensure_ascii=False, indent=2)
            tmp_path = Path(tmp.name)
        _atomic_replace(tmp_path, target)
    except OSError as e:
        # 清理临时文件
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise ProjectIOError(f"写入项目文件失败 {target}: {e}") from e

    logger.debug("项目已保存到 %s", target)
    return target


def _atomic_replace(src: Path, dst: Path, max_attempts: int = 6, backoff: float = 0.05) -> None:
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


def load_project(leaf_folder: str | Path) -> Project | None:
    """加载项目状态。

    文件不存在返回 None；存在但损坏抛 ProjectCorruptedError。
    """
    target = project_json_path(leaf_folder)
    if not target.exists():
        return None

    try:
        with target.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        raise ProjectCorruptedError(
            f"项目文件损坏，无法解析 {target}: {e}。"
            f"请手动检查或备份后删除该文件重跑。"
        ) from e
    except OSError as e:
        raise ProjectIOError(f"读取项目文件失败 {target}: {e}") from e

    try:
        return Project.from_dict(data)
    except (KeyError, TypeError) as e:
        raise ProjectCorruptedError(
            f"项目文件结构不合法 {target}: {e}"
        ) from e


def delete_project(leaf_folder: str | Path) -> None:
    """删除项目的元数据目录（不影响原图与 output/）。"""
    p = project_dir(leaf_folder)
    if p.exists():
        import shutil
        shutil.rmtree(p)


def setup_logging(leaf_folder: str | Path, level: int = logging.INFO) -> logging.Handler:
    """为指定项目配置文件日志 handler，返回该 handler。

    调用方负责在结束时 handler.close()，或使用模块级 logger 即可。
    """
    ensure_project_dirs(leaf_folder)
    handler = logging.FileHandler(log_path(leaf_folder), encoding="utf-8")
    handler.setLevel(level)
    handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    logging.getLogger("manga_translator").addHandler(handler)
    return handler
