"""目录树构建：递归扫描目录构建 TreeNode 展示树。

从 storage/project_store.py 迁出（M3），原函数体未改动，仅适配 import 路径。
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Protocol

from ...config import TOOL_DIRS
from ...exceptions import ProjectCorruptedError, ProjectIOError
from ...models.text_block import SUPPORTED_IMAGE_EXTS
from ...models.tree import TreeNode
from ...storage.paths import ProjectSummaryData, load_project_summary, project_json_path

logger = logging.getLogger(__name__)

# V2.5.3：目录树短 TTL 缓存。切换/刷新列表时大幅减少重复的磁盘 iterdir 扫盘。
# 缓存 key = (规范化 root 路径, summaries 签名)；缓存值 = 静态树（task_status 全为 "idle"）
# + 该 root 叶子摘要。实时 task_status 在缓存命中后注入，不污染缓存，保证实时性。
_TREE_CACHE: dict[tuple[str, str], tuple[float, TreeNode, dict[str, ProjectSummaryData | None]]] = {}
_TREE_CACHE_TTL = 10.0  # 秒


def _reset_tree_cache() -> None:
    """清空目录树缓存（供测试隔离）。"""
    _TREE_CACHE.clear()


def _cache_key(root: Path, summaries: dict[str, ProjectSummaryData] | None) -> tuple[str, str]:
    """目录树缓存 key：root 规范化路径 + summaries 摘要签名。

    summaries 变化时（索引更新/磁盘 project.json 变更）key 改变，避免返回旧树。
    """
    root_norm = str(root).replace("\\", "/")
    if not summaries:
        return (root_norm, "")
    sig = repr(frozenset(
        (k, s.stage, s.image_count, s.block_count, s.has_errors)
        for k, s in summaries.items()
    ))
    return (root_norm, sig)


def _inject_task_status(
    node: TreeNode,
    root_path: Path,
    task_manager: TaskStatusProvider,
) -> None:
    """递归用 task_manager 实时状态覆盖各叶子节点的 task_status。

    只改内存副本（缓存外的 deepcopy），不污染缓存中的静态树。
    叶子节点 path 为相对 root 的 POSIX 路径，拼回绝对路径作为 get_status 入参。
    """
    for child in node.children:
        if child.leaf_info is not None:
            leaf_abs = root_path / Path(child.path)
            try:
                child.leaf_info.task_status = task_manager.get_status(leaf_abs).status
            except (AttributeError, TypeError) as e:
                logger.warning("task_manager 查询 %s 状态失败，回退 idle: %s", child.path, e)
        else:
            _inject_task_status(child, root_path, task_manager)


class TaskStatusProvider(Protocol):
    """提供 task_status 查询的协议，解耦 web 与 storage 层。"""

    def get_status(self, leaf: Path) -> Any:
        """返回 leaf 对应的 TaskStatus 对象（含 .status 字段）。"""
        ...


def build_project_tree(
    root: str | Path,
    task_manager: TaskStatusProvider | None = None,
    summaries: dict[str, ProjectSummaryData] | None = None,
    collect_summaries: dict[str, ProjectSummaryData | None] | None = None,
) -> TreeNode:
    """递归扫描 root 构建 TreeNode 目录树。

    V2.1.7 新增 summaries 参数：预加载的项目摘要字典。
    传入时 _build_leaf_node 直接使用摘要，不调 load_project。
    不传入时回退到原有 load_project_summary 行为（向后兼容）。

    与 pipeline.utils.discover_leaf_folders 的叶子定义保持一致：
    「无子文件夹且包含至少一张图片」为叶子；空目录被剪枝不进入树，
    避免前端展示大量无意义空节点。

    叶子的 page_count/stage 优先从 project.json 读取（已提取项目），
    未提取时实时扫描图片数；这样前端可基于 has_project 区分
    「待启动」与「断点续做」两种状态，决定渲染按钮与提示文案。

    损坏的 project.json 不会阻塞整棵树加载：捕获 ProjectCorruptedError /
    ProjectIOError 后将 has_project 置为 False 并记录 warning，
    便于运维定位损坏文件而不影响其他项目的展示与操作。

    V2.5.3 优化索引：本函数对该 root 的构建结果做短 TTL 缓存，减少重复的
    磁盘 iterdir 扫盘；实时 task_status 在缓存命中后注入，保证实时性不变。

    collect_summaries（可选）用于合并遍历：递归过程中叶子若在 summaries
    中缺失，会按需 load_project_summary 兜底并写入该字典（value 为该叶的
    摘要或 None）。调用方可据此避免预扫描一遍目录树和预读全部 project.json，
    做到「一次遍历同时建树与取摘要」。

    task_manager 注入让前端能看到实时运行状态而非磁盘上的 stage：
    - 非 None 时调用 get_status(leaf).status 写入 leaf_info.task_status
    - None 时 task_status 保持默认 "idle"，向后兼容旧调用方
    """
    root_path = Path(root)
    key = _cache_key(root_path, summaries)
    now = time.monotonic()
    cached = _TREE_CACHE.get(key)

    if cached is not None and (now - cached[0]) < _TREE_CACHE_TTL:
        # 命中缓存：返回 deepcopy，避免污染缓存中的静态树
        tree = cached[1].model_copy(deep=True)
        collected: dict[str, ProjectSummaryData | None] = cached[2]
    else:
        collected: dict[str, ProjectSummaryData | None] = {}
        node = _build_tree_node(root_path, root_path, summaries, collected)
        if node is None:
            node = TreeNode(name=root_path.name or ".", path=".")
        # 存静态树副本（task_status 全 idle），供后续注入；本身不再被改动
        _TREE_CACHE[key] = (now, node.model_copy(deep=True), dict(collected))
        tree = node

    if collect_summaries is not None and collect_summaries is not collected:
        collect_summaries.update(collected)

    if task_manager is not None:
        _inject_task_status(tree, root_path, task_manager)
    return tree


def _build_tree_node(
    folder: Path,
    root: Path,
    summaries: dict[str, ProjectSummaryData] | None = None,
    collect_summaries: dict[str, ProjectSummaryData | None] | None = None,
) -> TreeNode | None:
    """递归构建单个节点。

    返回 None 表示该节点应被剪枝（既非叶子也无有效子节点）。
    返回 TreeNode 时：分支节点 children 非空、leaf_info 为 None；
    叶子节点 leaf_info 非空、children 为空。

    **V2.5.3**：不再在此注入 task_status（改由 build_project_tree
    缓存后统一注入），task_status 恒为 "idle" 占位。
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
        return _build_leaf_node(folder, path_str, images, summary, collect_summaries)

    children: list[TreeNode] = []
    for sub in real_subdirs:
        child = _build_tree_node(sub, root, summaries, collect_summaries)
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
    summary: ProjectSummaryData | None = None,
    collect_summaries: dict[str, ProjectSummaryData | None] | None = None,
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
        # V2.5.3：改为轻量 load_project_summary（只读 project.json 缓存字段），
        # 既避免 read project 完整对象与 SQLite，也天然支持 merged 遍历回填摘要。
        try:
            summary = load_project_summary(folder)
        except (ProjectCorruptedError, ProjectIOError) as e:
            logger.warning("项目文件损坏，跳过读取 %s: %s", folder, e)
            has_project = False
            summary = None
        else:
            if summary is not None and summary.image_count > 0:
                page_count = summary.image_count
                stage = summary.stage

    if collect_summaries is not None:
        if summary is None:
            # V2.5.3：无 project.json 的项目记录实时扫描的图片数，
            # 供无字版候选等场景直接展示实际文件数，避免二次扫盘。
            summary = ProjectSummaryData(image_count=len(images))
        collect_summaries[path_str] = summary

    return TreeNode(
        name=folder.name,
        path=path_str,
        leaf_info=TreeNode.LeafInfo(
            path=path_str,
            page_count=page_count,
            stage=stage,
            has_project=has_project,
            task_status="idle",
        ),
    )