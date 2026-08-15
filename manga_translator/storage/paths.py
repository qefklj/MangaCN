"""V2.1.6：从 project_store.py 提取的路径函数。
V2.1.7：新增 ProjectSummaryData + load_project_summary（打破 project_store ↔ project_index_store 循环依赖）。

消除 blocks_store ↔ project_store 循环依赖（ADP 原则）：
blocks_store 只依赖 paths，project_store 依赖 blocks_store。

V2.1.7：project_index_store 也依赖 paths（调 load_project_summary），
不依赖 project_store，打破 project_store ↔ project_index_store 循环。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from ..exceptions import ProjectCorruptedError, ProjectIOError

# 项目元数据目录名（叶子文件夹下）
PROJECT_DIRNAME = ".manga_translator"
PROJECT_FILENAME = "project.json"
LOG_FILENAME = "run.log"


def project_dir(leaf_folder: str | Path) -> Path:
    """叶子文件夹下的 .manga_translator/ 目录。"""
    return Path(leaf_folder) / PROJECT_DIRNAME


def project_json_path(leaf_folder: str | Path) -> Path:
    """project.json 完整路径。"""
    return project_dir(leaf_folder) / PROJECT_FILENAME


def log_path(leaf_folder: str | Path) -> Path:
    """run.log 完整路径。"""
    return project_dir(leaf_folder) / LOG_FILENAME


def ensure_project_dirs(leaf_folder: str | Path) -> Path:
    """确保 .manga_translator/ 目录存在，返回该路径。"""
    p = project_dir(leaf_folder)
    p.mkdir(parents=True, exist_ok=True)
    return p


# ── V2.1.7 新增：轻量摘要 ──


@dataclass
class ProjectSummaryData:
    """项目摘要（列表页用）：仅含列表展示所需字段，不含 images/blocks。

    由 load_project_summary 从 project.json 缓存字段读取，
    不打开 SQLite，用于列表页和索引重建。
    """

    stage: str = ""
    image_count: int = 0
    block_count: int = 0
    has_errors: bool = False
    updated_at: str = ""


def load_project_summary(leaf_folder: str | Path) -> ProjectSummaryData | None:
    """轻量加载项目摘要：仅读 project.json 的缓存字段，不打开 SQLite。

    返回 ProjectSummaryData，含 stage / image_count / block_count / has_errors / updated_at。

    project.json 不存在时返回 None。
    project.json 损坏时抛 ProjectCorruptedError（与 load_project 一致）。
    project.json 无缓存字段时（V2.1.6 之前的旧格式），image_count/block_count 回退为 0。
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

    return ProjectSummaryData(
        stage=data.get("stage", ""),
        image_count=data.get("image_count", 0),
        block_count=data.get("block_count", 0),
        has_errors=bool(data.get("errors", [])),
        updated_at=data.get("updated_at", ""),
    )