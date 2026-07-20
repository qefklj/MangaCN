"""项目 API 路由（JSON）。

提供项目列表与详情的 JSON 接口，供前端 fetch 调用或第三方集成使用。
HTML 页面渲染由 pages.py 提供，本模块只产出数据。

路由注册顺序敏感：start/approve/progress 等具体子路径必须在 `/{leaf:path}`
贪婪匹配之前注册，否则会被吞掉。
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request

from ...models.text_block import (
    STAGE_APPROVED,
    STAGE_AWAITING_EMBED_REVIEW,
    STAGE_AWAITING_EXTRACT_REVIEW,
    STAGE_AWAITING_REVIEW,
    STAGE_CANCELLED,
    STAGE_EMBEDDED,
    STAGE_EXTRACTED,
    STAGE_TRANSLATED,
)
from ...pipeline.utils import discover_leaf_folders
from ...storage.project_store import load_project
from ..deps import get_task_manager, validate_leaf
from ..schemas import (
    BlockResponse,
    PipelineConfig,
    ProjectListResponse,
    ProjectSummary,
    ProgressResponse,
    StartRequest,
)
from ..tasks import TaskManager

router = APIRouter(prefix="/api/projects", tags=["projects"])


@router.get("", response_model=ProjectListResponse)
@router.get("/", response_model=ProjectListResponse)
def list_projects(request: Request):
    """列出所有项目（JSON）。

    双路由同时注册空路径与斜杠后缀，兼容浏览器与不同客户端的尾斜杠习惯。

    独立运行模式下 root 可能为 None（用户尚未在浏览器内选择目录），
    此时返回空列表 + root_configured=False，前端据此渲染目录选择页。
    """
    root = getattr(request.app.state, "root", None)
    if root is None:
        return ProjectListResponse(projects=[], total=0, root_configured=False)

    leaves = discover_leaf_folders(root)
    projects: list[ProjectSummary] = []
    for leaf in leaves:
        rel = str(leaf.relative_to(root)).replace("\\", "/")
        proj = load_project(leaf)
        projects.append(ProjectSummary(
            leaf=rel,
            stage=proj.stage if proj else "",
            image_count=len(proj.images) if proj else 0,
            block_count=len(proj.all_blocks()) if proj else 0,
            has_errors=bool(proj.errors) if proj else False,
        ))
    return ProjectListResponse(projects=projects, total=len(projects))


@router.post("/{leaf:path}/start", status_code=202)
def start_pipeline(
    leaf_path: Path = Depends(validate_leaf),
    cfg: StartRequest = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """启动 extract→translate 流水线（异步）。

    返回 202 表示任务已接受并在后台执行；前端通过 /progress 轮询进度。
    若该项目已有任务在运行返回 409。
    """
    if task_manager.is_running(leaf_path):
        raise HTTPException(status_code=409, detail="任务正在运行")

    checkpoints = cfg.checkpoints or []
    review_checkpoint = "review" in checkpoints
    extract_checkpoint = "extract" in checkpoints
    embed_checkpoint = "embed" in checkpoints

    if not task_manager.start_pipeline(
        leaf_path, cfg.model_dump(), review_checkpoint=review_checkpoint,
        extract_checkpoint=extract_checkpoint, embed_checkpoint=embed_checkpoint,
    ):
        raise HTTPException(status_code=409, detail="任务正在运行")
    return {"task_status": "running", "leaf": leaf_path.name}


@router.post("/{leaf:path}/abort", status_code=200)
def abort_pipeline(
    leaf_path: Path = Depends(validate_leaf),
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """中止正在运行的任务。

    返回 200 表示已发送中止信号；404 表示无运行中任务。
    """
    if not task_manager.cancel(leaf_path):
        raise HTTPException(status_code=404, detail="无运行中任务")
    return {"task_status": "cancelled", "leaf": leaf_path.name}


@router.post("/{leaf:path}/extract", status_code=202)
def extract_only(
    leaf_path: Path = Depends(validate_leaf),
    cfg: PipelineConfig = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """仅执行提取阶段（文字检测+OCR）。

    允许从任何非 running 状态启动。
    """
    if task_manager.is_running(leaf_path):
        raise HTTPException(status_code=409, detail="任务正在运行")
    if not task_manager.start_pipeline(
        leaf_path, cfg.model_dump(), review_checkpoint=False,
        extract_checkpoint=True, embed_checkpoint=False,
    ):
        raise HTTPException(status_code=409, detail="任务正在运行")
    return {"task_status": "running", "leaf": leaf_path.name}


@router.post("/{leaf:path}/translate", status_code=202)
def translate_only(
    leaf_path: Path = Depends(validate_leaf),
    cfg: PipelineConfig = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """仅执行翻译阶段。

    要求项目 stage 为 extracted 或 awaiting_extract_review，否则返回 409。
    """
    proj = load_project(leaf_path)
    if proj is None or proj.stage not in (STAGE_EXTRACTED, STAGE_AWAITING_EXTRACT_REVIEW):
        raise HTTPException(status_code=409, detail="当前状态不允许翻译（需先完成提取）")
    if task_manager.is_running(leaf_path):
        raise HTTPException(status_code=409, detail="任务正在运行")
    if not task_manager.start_pipeline(
        leaf_path, cfg.model_dump(), review_checkpoint=True,
        extract_checkpoint=False, embed_checkpoint=False,
    ):
        raise HTTPException(status_code=409, detail="任务正在运行")
    return {"task_status": "running", "leaf": leaf_path.name}


@router.post("/{leaf:path}/embed", status_code=202)
def embed_only(
    leaf_path: Path = Depends(validate_leaf),
    cfg: PipelineConfig = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """仅执行嵌字阶段。

    要求项目 stage 为 awaiting_review 或 approved，否则返回 409。
    """
    proj = load_project(leaf_path)
    if proj is None or proj.stage not in (STAGE_AWAITING_REVIEW, STAGE_APPROVED, STAGE_AWAITING_EMBED_REVIEW):
        raise HTTPException(status_code=409, detail="当前状态不允许嵌字（需先完成校对）")
    if task_manager.is_running(leaf_path):
        raise HTTPException(status_code=409, detail="任务正在运行")
    if not task_manager.start_embed(leaf_path, cfg.model_dump()):
        raise HTTPException(status_code=409, detail="任务正在运行")
    return {"task_status": "running", "leaf": leaf_path.name}


@router.post("/{leaf:path}/resume", status_code=202)
def resume_pipeline(
    leaf_path: Path = Depends(validate_leaf),
    cfg: PipelineConfig = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """从当前阶段恢复执行下一阶段。

    根据 project.stage 决定：awaiting_extract_review → translate，
    awaiting_review → embed，awaiting_embed_review → 标记完成。
    """
    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(status_code=409, detail="项目不存在")

    if task_manager.is_running(leaf_path):
        raise HTTPException(status_code=409, detail="任务正在运行")

    if proj.stage == STAGE_AWAITING_EXTRACT_REVIEW:
        # 继续翻译
        if not task_manager.start_pipeline(
            leaf_path, cfg.model_dump(), review_checkpoint=True,
            extract_checkpoint=False, embed_checkpoint=False,
        ):
            raise HTTPException(status_code=409, detail="任务正在运行")
    elif proj.stage == STAGE_AWAITING_REVIEW:
        # 继续嵌字
        if not task_manager.start_embed(leaf_path, cfg.model_dump()):
            raise HTTPException(status_code=409, detail="任务正在运行")
    elif proj.stage == STAGE_AWAITING_EMBED_REVIEW:
        # 标记完成
        proj.stage = STAGE_EMBEDDED
        from ...storage.project_store import save_project
        save_project(proj, leaf_path)
        return {"task_status": "done", "leaf": leaf_path.name}
    else:
        raise HTTPException(status_code=409, detail=f"当前状态 {proj.stage} 不支持恢复")

    return {"task_status": "running", "leaf": leaf_path.name}


@router.post("/{leaf:path}/approve", status_code=202)
def approve_review(
    leaf_path: Path = Depends(validate_leaf),
    cfg: PipelineConfig = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """已废弃：等同 /resume，保留 30 天兼容。"""
    return resume_pipeline(leaf_path, cfg, task_manager)


@router.get("/{leaf:path}/progress", response_model=ProgressResponse)
def get_progress(
    leaf_path: Path = Depends(validate_leaf),
    task_manager: TaskManager = Depends(get_task_manager),
) -> ProgressResponse:
    """获取任务进度（轮询接口）。

    未启动任务时返回 task_status=idle 的默认进度。
    stage 优先取任务表中的 stage，回退到 project.stage。
    """
    status = task_manager.get_status(leaf_path)
    proj = load_project(leaf_path)
    errors = proj.errors if proj else []
    return ProgressResponse(
        stage=status.stage or (proj.stage if proj else ""),
        current=status.progress.current,
        total=status.progress.total,
        message=status.progress.message,
        ratio=status.progress.ratio,
        task_status=status.status,
        errors=errors,
    )


@router.get("/{leaf:path}")
def get_project(leaf_path: Path = Depends(validate_leaf)):
    """获取项目详情（JSON）。

    未提取的项目返回空结构而非 404，便于前端统一渲染「待启动」状态。
    """
    proj = load_project(leaf_path)
    if proj is None:
        return {"leaf": leaf_path.name, "stage": "", "images": [], "errors": []}

    images_data = []
    for img in proj.images:
        # 块字段通过 BlockResponse 序列化保证 schema 稳定
        blocks = [BlockResponse(
            id=b.id,
            image_path=b.image_path,
            bbox=list(b.bbox),
            text=b.text,
            translation=b.translation,
            status=b.status,
            orientation=b.orientation,
        ) for b in img.blocks]
        images_data.append({
            "path": img.path,
            "width": img.width,
            "height": img.height,
            "blocks": [b.model_dump() for b in blocks],
        })

    # leaf 相对父目录的路径用于前端构造图片预览 URL
    return {
        "leaf": leaf_path.name,
        "stage": proj.stage,
        "images": images_data,
        "errors": proj.errors,
    }
