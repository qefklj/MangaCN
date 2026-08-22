"""项目无字版关联 API 路由。

从 projects.py 拆分而来（S1-3.1），负责无字版项目候选列表与关联设置。
路由注册顺序敏感：必须在 lifecycle 的 `/{leaf:path}` 贪婪路由之前注册。
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request

from ...storage.paths import ProjectSummaryData
from ...storage.project_store import load_project, save_project
from ..deps import ensure_not_running, get_task_manager, validate_leaf
from ..schemas import (
    ReferenceCandidate,
    ReferenceCandidatesResponse,
    ReferenceProjectUpdate,
)
from ..services.project_tree import build_project_tree
from ..tasks import TaskManager

router = APIRouter(prefix="/api/projects", tags=["projects"])


# ---- V1.16：无字版项目嵌字 ----
#
# 以下两个端点服务于项目详情页的「无字版项目选择」面板：
# - GET  /{leaf}/reference-candidates 列出当前 root 下其他叶子文件夹作为候选
# - PUT  /{leaf}/reference-project    设置/清除当前项目的无字版项目关联
#
# 路由顺序敏感：本组端点必须在 `GET /{leaf:path}` 贪婪路由之前注册，
# 否则 leaf 会被吞掉。嵌字阶段由 TaskManager._run_embed 从
# Project.reference_project_path 读取并加载无字版项目，自动跳过 inpaint。


@router.get(
    "/{leaf:path}/reference-candidates",
    response_model=ReferenceCandidatesResponse,
)
def list_reference_candidates(
    request: Request,
    leaf_path: Path = Depends(validate_leaf),
) -> ReferenceCandidatesResponse:
    """列出可作为无字版项目源的其他叶子文件夹。

    排除当前项目自身（避免项目选自己作为无字版源导致循环）；
    返回当前已设置的 reference_project_path 便于前端高亮选中项。
    root 未配置时返回空候选列表（独立运行模式下用户尚未选择根目录）。
    """
    root = getattr(request.app.state, "root", None)
    if root is None:
        return ReferenceCandidatesResponse(candidates=[], current=None)

    current_leaf = str(leaf_path.relative_to(root)).replace("\\", "/")

    # V2.5.3：复用 build_project_tree 的目录树缓存与单次遍历收集到的叶子摘要，
    # 避免重复 discover_leaf_folders 全盘扫盘 + 对每个候选 load_project 完整读 JSON。
    # summaries={} 走与列表页一致的缓存 key，多次进入详情页时零额外扫盘。
    collected: dict[str, ProjectSummaryData | None] = {}
    build_project_tree(root, task_manager=None, summaries={}, collect_summaries=collected)

    candidates: list[ReferenceCandidate] = []
    for rel, summary in collected.items():
        if rel == current_leaf:
            continue  # 排除自身
        candidates.append(ReferenceCandidate(
            leaf=rel,
            stage=summary.stage if summary else "",
            # V1.19.1：image_count/block_count 取 project.json 缓存字段
            image_count=summary.image_count if summary else 0,
            block_count=summary.block_count if summary else 0,
        ))

    # 返回当前 project 持久化的 reference_project_path（可能为 None）
    current_proj = load_project(leaf_path)
    current_ref = current_proj.reference_project_path if current_proj else None
    # V1.19.1：如果 current 是绝对路径，转回相对 root 的路径供前端高亮匹配
    if current_ref and root is not None:
        try:
            current_ref = str(Path(current_ref).relative_to(root)).replace("\\", "/")
        except ValueError:
            pass  # 不在 root 下，保持原值
    return ReferenceCandidatesResponse(candidates=candidates, current=current_ref)


@router.put("/{leaf:path}/reference-project", status_code=200)
def set_reference_project(
    request: Request,
    payload: ReferenceProjectUpdate,
    leaf_path: Path = Depends(validate_leaf),
    _check: None = Depends(ensure_not_running),
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """设置或清除当前项目的无字版项目关联。

    payload.leaf 为 None 或空字符串时清除关联（reference_project_path=None）；
    非 None 时持久化为 Project.reference_project_path（相对 root 的 leaf 路径）。
    嵌字阶段由 _load_reference_project 解析路径并加载无字版项目。

    任务运行中拒绝更新（409），避免与流水线并发写入 project.json。
    """
    proj = load_project(leaf_path)
    if proj is None:
        # V2.1.1：允许未提取项目设置无字版关联，创建最小 Project 持久化
        from ...models.project import Project
        proj = Project(root_path=str(leaf_path), stage="")

    # 清除关联：leaf 为 None 或空字符串
    if not payload.leaf:
        proj.reference_project_path = None
        save_project(proj, leaf_path, root_path=getattr(request.app.state, "root", None) if request else None)
        return {"leaf": leaf_path.name, "reference_project_path": None}

    # 校验候选 leaf 非自身：避免用户选自己作为无字版项目导致循环
    # V1.19.1：非自身校验基于 root 计算（而非 leaf_path.parent）
    root = getattr(request.app.state, "root", None)
    leaf_normalized = payload.leaf.replace("\\", "/").strip("/")
    if root is not None:
        current_rel = str(leaf_path.relative_to(root)).replace("\\", "/")
    else:
        # root 未配置时回退到旧逻辑（仅对浅层结构正确）
        current_rel = str(leaf_path.relative_to(leaf_path.parent)).replace("\\", "/")
    if leaf_normalized == current_rel or leaf_normalized == ".":
        raise HTTPException(
            status_code=422,
            detail="不能选择当前项目自身作为无字版项目",
        )

    # V1.19.1：存储绝对路径，避免 _load_reference_project 相对路径解析错误
    if root is not None:
        abs_ref_path = str((Path(root) / leaf_normalized).resolve())
    else:
        abs_ref_path = leaf_normalized  # root 未配置时存相对路径（CLI 回退）
    proj.reference_project_path = abs_ref_path
    save_project(proj, leaf_path, root_path=getattr(request.app.state, "root", None) if request else None)
    return {"leaf": leaf_path.name, "reference_project_path": abs_ref_path}
