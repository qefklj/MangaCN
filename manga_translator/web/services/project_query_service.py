"""项目列表查询与过滤服务。

将 projects_lifecycle.py 中 list_projects 的业务逻辑（索引查询、磁盘回退扫描、
status/q 双维过滤、树剪枝）下沉到 service 层。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from ...models.tree import TreeNode
from ...pipeline.utils import natural_sort_key
from ...storage.paths import ProjectSummaryData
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
        # 索引为空：单次遍历同时建树并回填摘要（V2.5.3 合并 discover + 预读）。
        # 由 build_project_tree 在遍历到叶节点时按需 load_project_summary，
        # 避免先 discover_leaf_folders 全盘扫一遍再扫一遍建树。
        collected: dict[str, ProjectSummaryData | None] = {}
        tree = build_project_tree(
            root, task_manager=task_manager, summaries={},
            collect_summaries=collected,
        )
        projects = []
        # 按路径自然排序构造项目行（与旧 discover_leaf_folders 排序一致）
        for rel in sorted(collected, key=natural_sort_key):
            s = collected[rel]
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

        # V2.5.6：把本次单次遍历得到的项目摘要持久化到 disk 索引（index.db），
        # 下次切回列表命中索引直接秒回，避免每次 TTL 过期后又全盘扫盘。
        _persist_to_index(root_str, collected)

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


def _persist_to_index(
    root_str: str,
    collected: dict[str, ProjectSummaryData | None],
) -> None:
    """把本次扫描收集到的项目摘要 UPSERT 到磁盘索引（index.db）。

    V2.5.6：列表页索引为空回退全盘扫描时，把单次遍历得到的摘要持久化，
    下次切换/刷新列表直接命中索引，避免重复扫盘。索引写入失败不影响本次
    列表返回（仅记录 warning，下次重新扫描并再试写入）。
    """
    from ...storage.project_index_store import upsert_project_index

    for rel, s in collected.items():
        if s is None:
            stage, image_count, block_count, has_errors, updated_at = "", 0, 0, False, ""
        else:
            stage = s.stage
            image_count = s.image_count
            block_count = s.block_count
            has_errors = s.has_errors
            updated_at = s.updated_at
        try:
            upsert_project_index(
                root_path=root_str,
                leaf_path=rel,
                leaf_name=rel.rsplit("/", 1)[-1],
                stage=stage,
                image_count=image_count,
                block_count=block_count,
                has_errors=has_errors,
                updated_at=updated_at,
            )
        except Exception as e:  # noqa: BLE001 索引写入失败不阻塞列表
            logger.warning("写入项目索引失败 leaf=%s: %s", rel, e)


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