"""项目列表查询与过滤服务。

将 projects_lifecycle.py 中 list_projects 的业务逻辑（索引查询、磁盘回退扫描、
status/q 双维过滤、树剪枝）下沉到 service 层。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from ...exceptions import ProjectCorruptedError, ProjectIOError
from ...models.tree import TreeNode
from ...pipeline.utils import discover_leaf_folders
from ...storage.paths import ProjectSummaryData, load_project_summary
from ...storage.project_index_store import query_project_index
from .project_tree import build_project_tree

logger = logging.getLogger(__name__)


def list_projects(
    root: str | Path,
    task_manager: Any,
    q: str | None = None,
    status: str | None = None,
) -> tuple[list[dict], TreeNode]:
    """查询并过滤项目列表。

    优先查跨项目索引（1 次 SQLite 查询），索引有数据时跳过
    discover_leaf_folders + JSON 读取。

    Returns:
        (projects, tree): projects 为 dict 列表，供路由组装 ProjectSummary；
        tree 为过滤后的目录树 TreeNode。
    """
    root_str = str(root).replace("\\", "/")

    # 优先查索引
    indexed = query_project_index(root_str)

    if indexed:
        import sqlite3

        from ...storage.project_index_store import delete_project_index

        projects: list[dict] = []
        valid_indexed: list[dict] = []
        for row in indexed:
            leaf_path = row["leaf_path"]
            leaf_full = Path(root) / leaf_path
            # 校验磁盘存在性：已删除的 leaf 从索引中清除
            if not leaf_full.is_dir():
                try:
                    delete_project_index(root_str, leaf_path)
                except sqlite3.Error:
                    pass
                continue
            valid_indexed.append(row)
            projects.append({
                "leaf": leaf_path,
                "stage": row["stage"],
                "image_count": row["image_count"],
                "block_count": row["block_count"],
                "has_errors": row["has_errors"],
            })

        # 构造 tree：用索引数据构造 summaries 字典
        summaries = {
            row["leaf_path"]: ProjectSummaryData(
                stage=row["stage"],
                image_count=row["image_count"],
                block_count=row["block_count"],
                has_errors=row["has_errors"],
                updated_at=row["updated_at"],
            )
            for row in valid_indexed
        }
        tree = build_project_tree(root, task_manager=task_manager, summaries=summaries)
    else:
        # 索引为空：回退到磁盘扫描 + load_project_summary
        leaves = discover_leaf_folders(root)
        summaries: dict[str, ProjectSummaryData] = {}
        for leaf in leaves:
            rel = str(leaf.relative_to(root)).replace("\\", "/")
            try:
                summary = load_project_summary(leaf)
            except (ProjectCorruptedError, ProjectIOError) as e:
                logger.warning("项目文件损坏，跳过读取 %s: %s", leaf, e)
                summary = None
            if summary is not None:
                summaries[rel] = summary

        projects = []
        for leaf in leaves:
            rel = str(leaf.relative_to(root)).replace("\\", "/")
            s = summaries.get(rel)
            if s is not None:
                projects.append({
                    "leaf": rel,
                    "stage": s.stage,
                    "image_count": s.image_count,
                    "block_count": s.block_count,
                    "has_errors": s.has_errors,
                })
            else:
                projects.append({
                    "leaf": rel,
                    "stage": "",
                    "image_count": 0,
                    "block_count": 0,
                    "has_errors": False,
                })

        tree = build_project_tree(root, task_manager=task_manager, summaries=summaries)

    # status 过滤
    if status:
        projects = [
            p for p in projects
            if _matches_status(task_manager, Path(root) / p["leaf"], status)
        ]
        filtered_tree = _filter_tree(
            tree,
            lambda n: n.leaf_info is not None and n.leaf_info.task_status == status,
        )
        if filtered_tree is None:
            tree = TreeNode(name=tree.name, path=tree.path)
        else:
            tree = filtered_tree

    # q 模糊检索
    if q:
        q_lower = q.lower()
        tree = _filter_tree(tree, lambda n: q_lower in n.name.lower())
        projects = [p for p in projects if q_lower in p["leaf"].lower()]

    return projects, tree


def _matches_status(task_manager: Any, leaf_path: Path, status: str) -> bool:
    """判断 leaf 的实时 task_status 是否匹配查询。"""
    return task_manager.get_status(leaf_path).status == status


def _filter_tree(node: TreeNode, predicate) -> TreeNode | None:
    """递归过滤目录树，保留匹配节点或后代有匹配的节点。

    predicate 接受 (TreeNode) -> bool 谓词。
    分支节点自身匹配时整棵子树保留（如搜 "卷1" 可见其下全部章节）。
    返回 None 表示该节点应被剪枝。

    合并了原 _filter_tree 与 _filter_tree_by_status 为单一通用函数。
    """
    if node.leaf_info is not None:
        # 叶子节点：仅当自身匹配才保留
        return node if predicate(node) else None

    if predicate(node):
        # 分支节点自身匹配：保留整棵子树
        return node

    # 分支节点自身不匹配：递归过滤 children
    filtered_children: list[TreeNode] = []
    for child in node.children:
        filtered = _filter_tree(child, predicate)
        if filtered is not None:
            filtered_children.append(filtered)
    if not filtered_children:
        return None
    return node.model_copy(update={"children": filtered_children})