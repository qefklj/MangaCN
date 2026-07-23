"""项目无字版关联 API 路由。

从 projects.py 拆分而来（S1-3.1），负责无字版项目候选列表与关联设置。
路由注册顺序敏感：必须在 lifecycle 的 `/{leaf:path}` 贪婪路由之前注册。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from ...pipeline.utils import discover_leaf_folders
from ...storage.project_store import load_project, save_project
from ..deps import ensure_not_running, get_task_manager, validate_leaf
from ..schemas import (
    ReferenceCandidate,
    ReferenceCandidatesResponse,
    ReferenceProjectUpdate,
)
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
    candidates: list[ReferenceCandidate] = []
    for leaf in discover_leaf_folders(root):
        rel = str(leaf.relative_to(root)).replace("\\", "/")
        if rel == current_leaf:
            continue  # 排除自身
        proj = load_project(leaf)
        candidates.append(ReferenceCandidate(
            leaf=rel,
            stage=proj.stage if proj else "",
            image_count=len(proj.images) if proj else 0,
            block_count=len(proj.all_blocks()) if proj else 0,
        ))

    # 返回当前 project 持久化的 reference_project_path（可能为 None）
    current_proj = load_project(leaf_path)
    current_ref = current_proj.reference_project_path if current_proj else None
    return ReferenceCandidatesResponse(candidates=candidates, current=current_ref)


@router.put("/{leaf:path}/reference-project", status_code=200)
def set_reference_project(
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
        raise HTTPException(status_code=404, detail="项目不存在或尚未提取")

    # 清除关联：leaf 为 None 或空字符串
    if not payload.leaf:
        proj.reference_project_path = None
        save_project(proj, leaf_path)
        return {"leaf": leaf_path.name, "reference_project_path": None}

    # 校验候选 leaf 非自身：避免用户选自己作为无字版项目导致循环
    # leaf_path 已由 validate_leaf 解析为绝对路径，其相对 root 的路径由
    # 前端在调用本端点前从 reference-candidates 列表中选择；
    # 此处仅做基本的非自身校验，实际路径解析交给嵌字阶段的 _load_reference_project
    leaf_normalized = payload.leaf.replace("\\", "/").strip("/")
    current_rel = str(leaf_path.relative_to(leaf_path.parent)).replace("\\", "/")
    if leaf_normalized == current_rel or leaf_normalized == ".":
        raise HTTPException(
            status_code=422,
            detail="不能选择当前项目自身作为无字版项目",
        )

    proj.reference_project_path = leaf_normalized
    save_project(proj, leaf_path)
    return {"leaf": leaf_path.name, "reference_project_path": leaf_normalized}
