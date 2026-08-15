"""目录树构建：递归扫描目录构建 TreeNode 展示树。

从 storage/project_store.py 迁出（M3），原函数体未改动，仅适配 import 路径。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Protocol

from ...config import TOOL_DIRS
from ...exceptions import ProjectCorruptedError, ProjectIOError
from ...models.text_block import SUPPORTED_IMAGE_EXTS
from ...models.tree import TreeNode
from ...storage.paths import ProjectSummaryData, project_json_path
from ...storage.project_store import load_project

logger = logging.getLogger(__name__)


class TaskStatusProvider(Protocol):
    """提供 task_status 查询的协议，解耦 web 与 storage 层。"""

    def get_status(self, leaf: Path) -> Any:
        """返回 leaf 对应的 TaskStatus 对象（含 .status 字段）。"""
        ...


def build_project_tree(
    root: str | Path,
    task_manager: TaskStatusProvider | None = None,
    summaries: dict[str, ProjectSummaryData] | None = None,
) -> TreeNode:
    """递归扫描 root 构建 TreeNode 目录树。

    V2.1.7 新增 summaries 参数：预加载的项目摘要字典。
    传入时 _build_leaf_node 直接使用摘要，不调 load_project。
    不传入时回退到原有 load_project 行为（向后兼容）。

    与 pipeline.utils.discover_leaf_folders 的叶子定义保持一致：
    「无子文件夹且包含至少一张图片」为叶子；空目录被剪枝不进入树，
    避免前端展示大量无意义空节点。

    叶子的 page_count/stage 优先从 project.json 读取（已提取项目），
    未提取时实时扫描图片数；这样前端可基于 has_project 区分
    「待启动」与「断点续做」两种状态，决定渲染按钮与提示文案。

    损坏的 project.json 不会阻塞整棵树加载：捕获 ProjectCorruptedError /
    ProjectIOError 后将 has_project 置为 False 并记录 warning，
    便于运维定位损坏文件而不影响其他项目的展示与操作。

    task_manager 注入让前端能看到实时运行状态而非磁盘上的 stage：
    - 非 None 时调用 get_status(leaf).status 写入 leaf_info.task_status
    - None 时 task_status 保持默认 "idle"，向后兼容旧调用方
    """
    root_path = Path(root)
    node = _build_tree_node(root_path, root_path, task_manager, summaries)
    if node is None:
        return TreeNode(name=root_path.name or ".", path=".")
    return node


def _build_tree_node(
    folder: Path,
    root: Path,
    task_manager: TaskStatusProvider | None = None,
    summaries: dict[str, ProjectSummaryData] | None = None,
) -> TreeNode | None:
    """递归构建单个节点。

    返回 None 表示该节点应被剪枝（既非叶子也无有效子节点）。
    返回 TreeNode 时：分支节点 children 非空、leaf_info 为 None；
    叶子节点 leaf_info 非空、children 为空。
    """
    real_subdirs = [
        p for p in folder.iterdir()
        if p.is_dir() and p.name not in TOOL_DIRS and not p.name.startswith(".")
    ]
    rel = folder.relative_to(root)
    path_str = "." if str(rel) == "." else str(rel).replace("\\", "/")

    if not real_subdirs:
        images = [
            p for p in folder.iterdir()
            if p.is_file() and p.suffix.lower() in SUPPORTED_IMAGE_EXTS
        ]
        if not images:
            return None
        summary = summaries.get(path_str) if summaries else None
        return _build_leaf_node(folder, path_str, images, task_manager, summary)

    children: list[TreeNode] = []
    for sub in real_subdirs:
        child = _build_tree_node(sub, root, task_manager, summaries)
        if child is not None:
            children.append(child)
    if not children:
        return None
    return TreeNode(
        name=folder.name,
        path=path_str,
        children=children,
    )


def _build_leaf_node(
    folder: Path,
    path_str: str,
    images: list[Path],
    task_manager: TaskStatusProvider | None = None,
    summary: ProjectSummaryData | None = None,
) -> TreeNode:
    """构造叶子节点：从 project.json 读 stage / images 数，回退到实时扫描。"""
    has_project = project_json_path(folder).exists()
    stage = ""
    page_count = len(images)

    if summary is not None:
        stage = summary.stage
        if summary.image_count > 0:
            page_count = summary.image_count
    elif has_project:
        try:
            proj = load_project(folder)
        except (ProjectCorruptedError, ProjectIOError) as e:
            logger.warning("项目文件损坏，跳过读取 %s: %s", folder, e)
            has_project = False
            proj = None
        else:
            if proj is not None and proj.images:
                page_count = len(proj.images)
                stage = proj.stage

    task_status = "idle"
    if task_manager is not None:
        try:
            task_status = task_manager.get_status(folder).status
        except (AttributeError, TypeError) as e:
            logger.warning(
                "task_manager 查询 %s 状态失败，回退 idle: %s", folder, e
            )

    return TreeNode(
        name=folder.name,
        path=path_str,
        leaf_info=TreeNode.LeafInfo(
            path=path_str,
            page_count=page_count,
            stage=stage,
            has_project=has_project,
            task_status=task_status,
        ),
    )