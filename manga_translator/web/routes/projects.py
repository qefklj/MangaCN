"""项目 API 路由（JSON）。

提供项目列表与详情的 JSON 接口，供前端 fetch 调用或第三方集成使用。
HTML 页面渲染由 pages.py 提供，本模块只产出数据。

路由注册顺序敏感：start/approve/progress 等具体子路径必须在 `/{leaf:path}`
贪婪匹配之前注册，否则会被吞掉。
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from PIL import Image, UnidentifiedImageError

from ...config import load_config
from ...core.chunker import Chunk
from ...core.translator import create_translator
from ...exceptions import (
    ConfigError,
    DetectionError,
    MangaTranslatorError,
    OCRError,
    PipelineCancelled,
    ProjectIOError,
    TranslationError,
)
from ...models.project import ImageRecord, Project
from ...models.stage import StageSwitch as DomainStageSwitch
from ...models.text_block import (
    STAGE_APPROVED,
    STAGE_AWAITING_EMBED_REVIEW,
    STAGE_AWAITING_EXTRACT_REVIEW,
    STAGE_AWAITING_REVIEW,
    STAGE_EMBEDDED,
    STAGE_EXTRACTED,
    STATUS_EXTRACTED,
    STATUS_FAILED,
    STATUS_TRANSLATED,
)
from ...pipeline.extract import reextract_all_images, reextract_image
from ...pipeline.utils import discover_leaf_folders
from ...storage.project_store import (
    build_project_tree,
    delete_project,
    load_project,
    log_path,
    save_project,
)
from ..deps import get_task_manager, validate_leaf
from ..schemas import (
    BatchStartRequest,
    BatchStatus,
    BlockResponse,
    PipelineConfig,
    ProjectListResponse,
    ProjectSummary,
    ProgressResponse,
    ReextractRequest,
    ReocrRequest,
    ReferenceCandidate,
    ReferenceCandidatesResponse,
    ReferenceProjectUpdate,
    RetranslateRequest,
    StageSwitch,
    StageSwitchesUpdate,
    StartRequest,
    TreeNode,
)
from ..tasks import TaskManager, get_detector_and_ocr

router = APIRouter(prefix="/api/projects", tags=["projects"])


@router.get("", response_model=ProjectListResponse)
@router.get("/", response_model=ProjectListResponse)
def list_projects(
    request: Request,
    q: str | None = None,
    status: str | None = None,
    task_manager: TaskManager = Depends(get_task_manager),
):
    """列出所有项目（JSON），同时返回目录树结构。

    双路由同时注册空路径与斜杠后缀，兼容浏览器与不同客户端的尾斜杠习惯。

    独立运行模式下 root 可能为 None（用户尚未在浏览器内选择目录），
    此时返回空列表 + root_configured=False，前端据此渲染目录选择页。

    V1.1：响应体新增 `tree` 字段（TreeNode 嵌套结构）用于前端树形 UI 渲染，
    `projects` 扁平列表保留以向后兼容旧客户端。

    `q` 查询参数支持按文件夹名模糊检索（大小写不敏感）：
    - tree 仅保留 name 含 q 的节点或其后代有匹配的节点（父节点保留以便展示路径）
    - projects 仅保留 leaf 含 q 的项目

    V1.1 Task 8：注入 task_manager 让 build_project_tree 把实时 task_status
    填充到 leaf_info.task_status（前端区分「磁盘 stage」与「正在运行」）。
    `status` 查询参数支持按 task_status 过滤：仅返回状态匹配的项目与
    树节点，便于前端「仅看运行中」等视图。两者可组合（先按 status 过滤
    再按 q 模糊匹配），无 status 时行为与旧版一致。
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

    # 传 task_manager 让 build_project_tree 把 task_status 注入到 leaf_info
    tree = build_project_tree(root, task_manager=task_manager)

    # status 过滤：仅保留 task_manager.get_status(leaf).status 匹配的项
    if status:
        projects = [
            p for p in projects
            if _matches_status(task_manager, Path(root) / p.leaf, status)
        ]
        filtered_tree = _filter_tree_by_status(tree, task_manager, root, status)
        # 根节点不剪枝：所有叶子都被过滤时仍保留空 tree 供前端渲染「无匹配项目」
        # 与 build_project_tree 「空目录返回根节点」语义一致
        if filtered_tree is None:
            tree = TreeNode(name=tree.name, path=tree.path)
        else:
            tree = filtered_tree

    # q 模糊检索：同时过滤 tree 与 projects，保证两者视图一致
    if q:
        q_lower = q.lower()
        tree = _filter_tree(tree, q_lower)
        projects = [p for p in projects if q_lower in p.leaf.lower()]

    return ProjectListResponse(
        projects=projects,
        total=len(projects),
        tree=tree,
    )


def _matches_status(task_manager: TaskManager, leaf_path: Path, status: str) -> bool:
    """判断 leaf 的实时 task_status 是否匹配查询。

    抽出为独立函数便于在 list_projects 与 _filter_tree_by_status 复用，
    避免在过滤逻辑中分散调用 get_status 造成不一致。
    """
    return task_manager.get_status(leaf_path).status == status


def _filter_tree_by_status(
    node: TreeNode,
    task_manager: TaskManager,
    root: Path,
    status: str,
) -> TreeNode | None:
    """递归过滤目录树，仅保留 task_status 匹配的叶子或其后代有匹配的父节点。

    与 _filter_tree 类似：返回 None 表示剪枝；父节点自身非叶子但后代匹配时
    保留以便展示路径上下文。叶子节点 task_status 由 build_project_tree 已填充，
    直接读取 leaf_info.task_status 即可，无需再次查询 task_manager。
    """
    if node.leaf_info is not None:
        # 叶子节点：tree 已由 build_project_tree 填充 task_status，直接比对
        return node if node.leaf_info.task_status == status else None

    # 分支节点：递归过滤 children，保留后代匹配的子树
    filtered_children: list[TreeNode] = []
    for child in node.children:
        filtered = _filter_tree_by_status(child, task_manager, root, status)
        if filtered is not None:
            filtered_children.append(filtered)
    if not filtered_children:
        return None
    # model_copy 不可变更新：Pydantic v2 默认模型不可变，
    # 用 update 参数构造新实例而非直接赋值 children 字段
    return node.model_copy(update={"children": filtered_children})


def _filter_tree(node: TreeNode, q_lower: str) -> TreeNode | None:
    """递归过滤目录树，保留匹配节点或后代有匹配的节点。

    返回 None 表示该节点应被剪枝。父节点自身不匹配但后代匹配时仍保留，
    以便前端展示完整路径（如搜 "ch1" 时保留 "卷1" 作为路径上下文）。

    分支节点自身匹配时整棵子树保留：用户搜 "卷1" 时能看到卷1 下全部章节，
    避免再对子树做模糊匹配造成结果遗漏。
    """
    self_match = q_lower in node.name.lower()

    if node.leaf_info is not None:
        # 叶子节点：仅当自身 name 匹配才保留
        return node if self_match else None

    if self_match:
        # 分支节点自身匹配：保留整棵子树，让用户看到该文件夹下所有内容
        return node

    # 分支节点自身不匹配：递归过滤 children，保留后代匹配的子树
    filtered_children: list[TreeNode] = []
    for child in node.children:
        filtered = _filter_tree(child, q_lower)
        if filtered is not None:
            filtered_children.append(filtered)
    if not filtered_children:
        return None
    # model_copy 不可变更新：Pydantic v2 默认模型不可变，
    # 用 update 参数构造新实例而非直接赋值 children 字段
    return node.model_copy(update={"children": filtered_children})


# ---- V1.1：批量任务端点（Task 9 / 10）----
#
# 路由注册顺序敏感：`POST /batch/start` 等具体子路径必须先于 `POST /{leaf:path}/start`
# 等贪婪路由注册，否则会被 `/{leaf:path}` 吞掉（leaf 误匹配为 "batch"）。
# 故本组路由显式前置到单项目路由之前。


@router.post("/batch/start", status_code=202)
def start_batch(request_body: BatchStartRequest, request_obj: Request) -> dict:
    """批量启动多个叶子文件夹进入流水线（异步排队）。

    返回 202 表示批量任务已接受并排队执行；前端通过
    GET /api/projects/batch/{batch_id}/progress 轮询各 leaf 子状态。

    pipeline_config 仅含 PipelineConfig 字段（ollama_url / model / font_path 等），
    从 BatchStartRequest 中剥离 leaf_paths / stage_switches / pause_after 后传入，
    避免 BatchTaskManager 把这三项当作流水线配置透传给 run_full_pipeline。

    stage_switches 需要从 web 层 pydantic.StageSwitch 转为 domain 层 dataclass
    StageSwitch，因为 run_full_pipeline 内部通过 `switch.enabled` 属性访问字段，
    直接传 dict 会触发 AttributeError；转换后整条链路 BatchTaskManager →
    TaskManager → run_full_pipeline 透传同一份 dataclass 实例。
    """
    batch_task_manager = request_obj.app.state.batch_task_manager
    # model_dump() 后 BatchStartRequest 全部字段扁平化为 dict：
    # PipelineConfig 字段 + leaf_paths + stage_switches + pause_after
    full_dump = request_body.model_dump()
    pipeline_config = {
        k: v
        for k, v in full_dump.items()
        if k not in ("leaf_paths", "stage_switches", "pause_after")
    }
    # pydantic StageSwitch → domain StageSwitch：用 from_dict 解耦字段变化
    domain_switches: dict[str, DomainStageSwitch] | None = None
    if request_body.stage_switches:
        domain_switches = {
            k: DomainStageSwitch.from_dict(v.model_dump())
            for k, v in request_body.stage_switches.items()
        }
    pause_after_dict: dict[str, bool] | None = (
        dict(request_body.pause_after) if request_body.pause_after else None
    )
    batch_id = batch_task_manager.start_batch(
        leaf_paths=request_body.leaf_paths,
        pipeline_config=pipeline_config,
        stage_switches=domain_switches,
        pause_after=pause_after_dict,
    )
    return {"batch_id": batch_id, "total": len(request_body.leaf_paths)}


@router.get(
    "/batch/{batch_id}/progress",
    response_model=BatchStatus,
)
def get_batch_progress(batch_id: str, request: Request) -> BatchStatus:
    """查询批量任务进度。

    返回 BatchStatus（total / done / failed / running / pending + leaf_statuses）。
    batch_id 不存在（已过期或从未创建）返回 404。
    """
    batch_task_manager = request.app.state.batch_task_manager
    status = batch_task_manager.get_batch_status(batch_id)
    if status is None:
        raise HTTPException(status_code=404, detail="批量任务不存在")
    return status


@router.post("/batch/{batch_id}/cancel", status_code=200)
def cancel_batch(batch_id: str, request: Request) -> dict:
    """取消批量任务中尚未完成的 leaf。

    遍历 batch 内 pending / running 的 leaf，调用 TaskManager.cancel 协作式中止；
    已 done / failed / cancelled 的 leaf 跳过保留原状态供进度回顾。
    返回 200 + cancelled 数量；batch_id 不存在或已全部终态返回 404。
    """
    batch_task_manager = request.app.state.batch_task_manager
    if batch_task_manager.get_batch_status(batch_id) is None:
        raise HTTPException(status_code=404, detail="批量任务不存在")
    if not batch_task_manager.cancel_batch(batch_id):
        # batch 存在但无 running / pending leaf 可取消：视为冲突
        raise HTTPException(status_code=409, detail="批量任务无可取消的子任务")
    return {"batch_id": batch_id, "status": "cancelling"}


@router.post("/{leaf:path}/start", status_code=202)
def start_pipeline(
    leaf_path: Path = Depends(validate_leaf),
    cfg: StartRequest = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """启动 extract→translate 流水线（异步）。

    返回 202 表示任务已接受并在后台执行；前端通过 /progress 轮询进度。
    若该项目已有任务在运行返回 409。

    V1.1：从请求体读取 stage_switches / pause_after，把 web StageSwitch 转为
    domain StageSwitch 后放入 cfg dict 透传给 TaskManager._run_pipeline →
    run_full_pipeline；与 start_batch 端点保持一致的转换链路。
    缺省空 dict 视为「未提供」转为 None，run_full_pipeline 内部兼容旧调用方。
    """
    if task_manager.is_running(leaf_path):
        raise HTTPException(status_code=409, detail="任务正在运行")

    checkpoints = cfg.checkpoints or []
    review_checkpoint = "review" in checkpoints
    extract_checkpoint = "extract" in checkpoints
    embed_checkpoint = "embed" in checkpoints

    # 排除 stage_switches / pause_after 后 dump，避免 model_dump 把
    # pydantic.StageSwitch 序列化为嵌套 dict（run_full_pipeline 期望 dataclass）
    cfg_dict = cfg.model_dump(exclude={"stage_switches", "pause_after"})

    # web StageSwitch → domain StageSwitch：与 start_batch 一致用 from_dict 解耦字段变化
    domain_switches: dict[str, DomainStageSwitch] | None = None
    if cfg.stage_switches:
        domain_switches = {
            k: DomainStageSwitch.from_dict(v.model_dump())
            for k, v in cfg.stage_switches.items()
        }
    cfg_dict["stage_switches"] = domain_switches

    pause_after_dict: dict[str, bool] | None = (
        dict(cfg.pause_after) if cfg.pause_after else None
    )
    cfg_dict["pause_after"] = pause_after_dict

    if not task_manager.start_pipeline(
        leaf_path, cfg_dict, review_checkpoint=review_checkpoint,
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

    允许从任何非 running 状态启动，但若已提取且 blocks 非空则返回 409，
    避免误触发覆盖已有 OCR 结果。如需强制重提取，请先删除 project.json。
    """
    if task_manager.is_running(leaf_path):
        raise HTTPException(status_code=409, detail="任务正在运行")
    proj = load_project(leaf_path)
    if proj is not None and proj.images and any(img.blocks for img in proj.images):
        raise HTTPException(
            status_code=409,
            detail="已存在提取结果，如需重提取请先删除 project.json",
        )
    if not task_manager.start_pipeline(
        leaf_path, cfg.model_dump(), review_checkpoint=False,
        extract_checkpoint=True, embed_checkpoint=False,
    ):
        raise HTTPException(status_code=409, detail="任务正在运行")
    return {"task_status": "running", "leaf": leaf_path.name}


@router.delete("/{leaf:path}", status_code=200)
def delete_project_record(
    leaf_path: Path = Depends(validate_leaf),
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """删除项目的元数据目录（.manga_translator/），保留原图与嵌字图。

    用于「重新开始流程」场景：用户对当前提取结果不满意时，可删除记录后
    重新执行 extract→translate→embed 流水线。

    - 任务运行中拒绝删除（409），避免与后台线程竞争 .manga_translator/ 目录
    - 仅删除 .manga_translator/ 子目录，不删除原图与 _cn 嵌字图
    - 成功返回 200 + {leaf, deleted: true}
    """
    if task_manager.is_running(leaf_path):
        raise HTTPException(status_code=409, detail="任务正在运行，请先中止再删除")
    delete_project(leaf_path)
    # V1.16.9：同步清理内存任务表，否则前端 pollProgress 仍查到旧 task_status，
    # 「校正继续」按钮不复位为「开始」
    task_manager.clear_status(leaf_path)
    return {"leaf": leaf_path.name, "deleted": True}


@router.post("/{leaf:path}/reextract", status_code=200)
def reextract(
    leaf_path: Path = Depends(validate_leaf),
    body: ReextractRequest = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """重提取单张或全部图片（同步阻塞）。

    V1.1：Task 12 实现。同步执行而非异步提交到 TaskManager，理由：
    - 单张重提取通常 <5 秒，同步即可
    - 全部重提取可能较慢，但 TaskManager 当前仅支持 run_full_pipeline / embed
      两种任务类型，扩展支持 reextract 需引入新方法签名；
      V1.1 接受同步阻塞的权衡，避免本任务过度扩张
    - FastAPI 同步路由（def 而非 async def）会在线程池中执行，
      不会阻塞主事件循环；客户端连接超时由前端控制

    请求体：
    - all=True：重提取项目内所有图片
    - image_path 非 None：仅重提取指定单张
    - 两者同时为 True 或同时为空：返回 422

    成功返回 200 + 新的 images 列表（与 GET /{leaf} 同结构），
    便于前端直接刷新块表而无需再次请求项目详情。

    Detector / OCR 复用进程级单例（get_detector_and_ocr），避免每次请求
    重复加载模型（~76MB 检测器 + manga-ocr）。
    """
    # 参数互斥校验：FastAPI 字段级 validator 难以表达跨字段约束，路由内手动校验
    if body.all and body.image_path is not None:
        raise HTTPException(
            status_code=422,
            detail="image_path 与 all 互斥，不可同时给出",
        )
    if not body.all and body.image_path is None:
        raise HTTPException(
            status_code=422,
            detail="需指定 image_path 或 all=true 之一",
        )
    if task_manager.is_running(leaf_path):
        raise HTTPException(status_code=409, detail="任务正在运行")

    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(
            status_code=404,
            detail="项目不存在，请先执行 extract 阶段",
        )

    # 复用进程级 Detector / OCR 单例，避免重复加载模型
    detector, ocr = get_detector_and_ocr()

    try:
        if body.all:
            reextract_all_images(proj, detector, ocr)
        else:
            # image_path 已由上方校验保证非 None；assert 给 mypy 静态检查用
            assert body.image_path is not None
            reextract_image(proj, body.image_path, detector, ocr)
    except PipelineCancelled:
        # 用户中止：返回 409 让前端感知冲突状态，引导用户重新触发
        raise HTTPException(status_code=409, detail="重提取被中止")
    except (DetectionError, OCRError) as e:
        # 检测/OCR 失败属于模型层错误，归 500；前端可提示重试
        raise HTTPException(
            status_code=500,
            detail=f"重提取失败: {type(e).__name__}: {e}",
        )
    except (MangaTranslatorError, ProjectIOError) as e:
        # 业务异常：图片不存在 / 项目 IO 失败等，归 400
        raise HTTPException(
            status_code=400,
            detail=f"{type(e).__name__}: {e}",
        )

    # 重新加载以反映 reextract_* 内部的 save_project 持久化结果
    proj = load_project(leaf_path)
    return {
        "leaf": leaf_path.name,
        "stage": proj.stage if proj else "",
        "images": _build_images_data(proj) if proj else [],
        "errors": proj.errors if proj else [],
    }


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


@router.post("/{leaf:path}/approve", status_code=307)
def approve_review(
    leaf_path: Path = Depends(validate_leaf),
    cfg: PipelineConfig = ...,
    task_manager: TaskManager = Depends(get_task_manager),
):
    """已废弃：307 重定向到 /resume，保留 30 天兼容。

    用 307 而非 302 以保留原始 POST 方法和 body（RFC 7231 §6.4.7）。
    """
    target = f"/api/projects/{leaf_path.name}/resume"
    return RedirectResponse(url=target, status_code=307)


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
        error_detail=status.error_detail,
    )


@router.patch("/{leaf:path}/stage-switches", status_code=200)
def update_stage_switches(
    leaf_path: Path = Depends(validate_leaf),
    payload: StageSwitchesUpdate = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """更新项目阶段开关，立即持久化到 project.json。

    V1.2 Task 5：与「启动流水线时一次性下发开关」分离，让用户在项目详情页
    切换阶段开关面板时即时持久化，避免刷新页面丢失选择；不触发流水线，
    下次启动时由 run_full_pipeline 读取 project.stage_switches 作为默认值。

    任务运行中拒绝更新（409），避免与流水线并发写入 project.json 导致
    一方覆盖另一方对 images / translation_meta 等字段的修改。

    路由顺序敏感：本端点必须在 `GET /{leaf:path}` 贪婪路由之前注册，
    否则 PATCH /ch1/stage-switches 的 leaf 会误匹配为空、路径被吞掉。
    """
    if task_manager.is_running(leaf_path):
        raise HTTPException(status_code=409, detail="任务运行中，无法更新阶段开关")

    proj = load_project(leaf_path)
    if proj is None:
        # 项目尚未初始化（无 project.json），自动创建空项目
        proj = Project(root_path=str(leaf_path))

    # web StageSwitch → domain StageSwitch：与 start_pipeline / start_batch
    # 端点保持一致的转换链，用 from_dict 解耦字段变化
    domain_switches = {
        k: DomainStageSwitch.from_dict(v.model_dump())
        for k, v in payload.stage_switches.items()
    }
    proj.stage_switches = domain_switches
    save_project(proj, leaf_path)

    return {
        "leaf": leaf_path.name,
        "stage_switches": _to_web_stage_switches(proj.stage_switches),
    }


@router.post("/{leaf:path}/open-folder", status_code=200)
def open_project_folder(leaf_path: Path = Depends(validate_leaf)) -> dict:
    """在宿主操作系统文件管理器中打开项目所在目录。

    v1.1.4 优化 4：用户在项目详情页点击「打开项目目录」按钮调用本端点，
    后端用平台原生方式（Windows explorer / macOS open / Linux xdg-open）
    打开 leaf_path 对应的文件夹，方便用户查看原图与嵌字输出。

    路由顺序敏感：本端点必须在 `GET /{leaf:path}` 贪婪路由之前注册，
    否则 POST /ch1/open-folder 的 leaf 会误匹配为空、路径被吞掉。

    不抛复杂业务异常：路径不存在由 validate_leaf 提前 404；
    调用系统命令失败时抛 500 让前端 toast 提示，用户可手动定位目录。
    """
    import os
    import platform
    import subprocess

    abs_path = str(leaf_path.resolve())
    system = platform.system()
    try:
        if system == "Windows":
            # Windows：os.startfile 对文件夹会打开资源管理器
            os.startfile(abs_path)  # type: ignore[attr-defined]
        elif system == "Darwin":
            # macOS：open 命令打开 Finder
            subprocess.Popen(["open", abs_path])
        else:
            # Linux/其他：xdg-open 是 freedesktop 标准文件管理器入口
            subprocess.Popen(["xdg-open", abs_path])
    except (OSError, subprocess.SubprocessError) as e:
        raise HTTPException(
            status_code=500,
            detail=f"无法打开目录 {abs_path}: {e}",
        ) from e

    return {"leaf": leaf_path.name, "path": abs_path, "opened": True}


@router.post("/{leaf:path}/reocr", status_code=200)
def reocr(
    leaf_path: Path = Depends(validate_leaf),
    body: ReocrRequest = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """对指定图片上的所有文字块依次重新 OCR 识别。

    复用 TaskManager 进程级 Detector / OCR 单例，避免重复加载模型。
    单块 OCR 失败时标记该块为 failed 并继续处理其余块，不中断整张图片。
    图片无文字块时返回 200 + updated=0，供前端 toast 提示。
    """
    if task_manager.is_running(leaf_path):
        raise HTTPException(status_code=409, detail="任务正在运行")

    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(
            status_code=404,
            detail="项目不存在，请先执行 extract 阶段",
        )

    image_record = _find_image_record(proj, body.image_path)
    if image_record is None:
        raise HTTPException(status_code=404, detail=f"图片不存在: {body.image_path}")

    blocks = image_record.blocks
    if not blocks:
        return {"image_path": body.image_path, "updated": 0}

    full_path = Path(proj.root_path) / body.image_path
    if not full_path.exists():
        raise HTTPException(
            status_code=400,
            detail=f"图片文件不存在: {body.image_path}",
        )

    # 复用进程级单例；detector 在本端点中无需使用，但工厂返回元组
    _, ocr = get_detector_and_ocr()
    updated = 0

    try:
        with Image.open(full_path) as img:
            img.load()
            for block in blocks:
                x1, y1, x2, y2 = block.bbox
                crop = img.crop((x1, y1, x2, y2))
                try:
                    text = ocr.recognize(crop)
                    block.text = text
                    block.status = STATUS_EXTRACTED
                    block.error = None
                    updated += 1
                except OCRError as e:
                    block.status = STATUS_FAILED
                    block.error = str(e)
    except (OSError, UnidentifiedImageError) as e:
        raise HTTPException(
            status_code=400,
            detail=f"无法打开图片: {e}",
        ) from e

    save_project(proj, leaf_path)
    return {"image_path": body.image_path, "updated": updated}


@router.post("/{leaf:path}/retranslate", status_code=200)
def retranslate(
    leaf_path: Path = Depends(validate_leaf),
    body: RetranslateRequest = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """对指定图片上有 text 的文字块调用当前翻译后端重新翻译。

    通过 create_translator(config) 获取配置指定的翻译后端（Ollama / DeepSeek
    / Qwen / GPT / Kimi），使用 translate_batch 批量翻译后回填 block.translation。
    单块失败由后端内部处理；本端点只更新成功返回的译文。
    """
    if task_manager.is_running(leaf_path):
        raise HTTPException(status_code=409, detail="任务正在运行")

    proj = load_project(leaf_path)
    if proj is None:
        raise HTTPException(
            status_code=404,
            detail="项目不存在，请先执行 extract 阶段",
        )

    image_record = _find_image_record(proj, body.image_path)
    if image_record is None:
        raise HTTPException(status_code=404, detail=f"图片不存在: {body.image_path}")

    blocks = [b for b in image_record.blocks if b.text]
    if not blocks:
        return {"image_path": body.image_path, "updated": 0}

    try:
        config = load_config()
        translator = create_translator(config)
    except ConfigError as e:
        raise HTTPException(status_code=400, detail=f"配置错误: {e}") from e

    try:
        chunk = Chunk(index=0, blocks=blocks)
        translations = translator.translate_batch(chunk)
    except TranslationError as e:
        raise HTTPException(status_code=500, detail=f"翻译失败: {e}") from e
    finally:
        translator.close()

    updated = 0
    for block in blocks:
        if block.id in translations:
            block.translation = translations[block.id]
            block.status = STATUS_TRANSLATED
            block.error = None
            updated += 1

    save_project(proj, leaf_path)
    return {"image_path": body.image_path, "updated": updated}


@router.get("/{leaf:path}/logs")
def get_project_logs(leaf_path: Path = Depends(validate_leaf)) -> dict:
    """获取项目运行日志（JSON），返回最近 200 行。

    v1.1.5：原 HTML 日志页（pages.py 的 project_logs + logs.html）已移除，
    改为前端在项目详情页内通过弹窗 fetch 本端点展示，避免跳转中断校对流程。

    路由顺序敏感：本端点必须在 `GET /{leaf:path}` 贪婪路由之前注册，
    否则 GET /ch1/logs 的 leaf 会误匹配为 "ch1/logs" 整体被吞掉。

    日志文件不存在（项目未提取过）时返回空列表 + 200，前端渲染空弹窗。
    errors=replace 容忍日志中偶发的非 UTF-8 字节，避免读取崩溃。
    """
    log_file = log_path(leaf_path)
    lines: list[str] = []
    if log_file.exists():
        with log_file.open("r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()[-200:]
    return {"leaf": leaf_path.name, "lines": lines}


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
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """设置或清除当前项目的无字版项目关联。

    payload.leaf 为 None 或空字符串时清除关联（reference_project_path=None）；
    非 None 时持久化为 Project.reference_project_path（相对 root 的 leaf 路径）。
    嵌字阶段由 _load_reference_project 解析路径并加载无字版项目。

    任务运行中拒绝更新（409），避免与流水线并发写入 project.json。
    """
    if task_manager.is_running(leaf_path):
        raise HTTPException(status_code=409, detail="任务运行中，无法更新无字版项目")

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


@router.get("/{leaf:path}")
def get_project(
    leaf_path: Path = Depends(validate_leaf),
    task_manager: TaskManager = Depends(get_task_manager),
):
    """获取项目详情（JSON）。

    未提取的项目返回空结构而非 404，便于前端统一渲染「待启动」状态。

    V1.1：响应体新增 `stage_switches` 字段，把项目级阶段开关持久化值
    返回给前端，便于详情页初始化阶段开关面板状态；web 层 StageSwitch
    与 domain 层 StageSwitch 字段一一对应，由 _to_web_stage_switches 完成转换。

    V1.16：响应体新增 `reference_project_path` 字段，让前端详情页能展示
    当前已设置的无字版项目，并据此切换嵌字模式提示。

    V1.16.6：响应体新增 `task_status` 字段，让前端 refreshProject 能根据
    真实任务状态恢复按钮（resume/abort/approve）。此前 refreshProject 中
    data.task_status 为 undefined，落入 else 分支调用 setActionState('idle')，
    覆盖了 pollProgress 刚设置的 resumable 状态，导致「校正继续」按钮不显示。
    """
    proj = load_project(leaf_path)
    # V1.16.6：从 task_manager 取实时 task_status（未在任务表中返回 idle）
    task_status = task_manager.get_status(leaf_path).status
    if proj is None:
        return {
            "leaf": leaf_path.name,
            "stage": "",
            "images": [],
            "errors": [],
            "stage_switches": {},
            "reference_project_path": None,
            "task_status": task_status,
        }

    # leaf 相对父目录的路径用于前端构造图片预览 URL
    return {
        "leaf": leaf_path.name,
        "stage": proj.stage,
        "images": _build_images_data(proj),
        "errors": proj.errors,
        "stage_switches": _to_web_stage_switches(proj.stage_switches),
        "reference_project_path": proj.reference_project_path,
        "task_status": task_status,
    }


# ---- 私有辅助函数 ----


def _find_image_record(proj: Project, image_path: str) -> ImageRecord | None:
    """按 image_path 查找项目中的 ImageRecord。

    path 与 ImageRecord.path 匹配即返回；不存在时返回 None，
    供调用方决定返回 404 还是 400。
    """
    for image in proj.images:
        if image.path == image_path:
            return image
    return None


def _build_images_data(proj: Project) -> list[dict]:
    """构造 images 列表响应数据，复用于 get_project 与 reextract 端点。

    抽取为独立函数避免两处复制粘贴：reextract 端点返回与 GET /{leaf}
    同结构的 images 字段，便于前端统一刷新逻辑。
    块字段通过 BlockResponse 序列化保证 schema 稳定。

    V1.1：embed_bbox / font_path 透传给前端，支持嵌字调整模式读取块级覆盖值；
    TextBlock 上的 tuple 类型由 list() 转为 JSON 友好的数组。
    """
    images_data: list[dict] = []
    for img in proj.images:
        blocks = [BlockResponse(
            id=b.id,
            image_path=b.image_path,
            bbox=list(b.bbox),
            text=b.text,
            translation=b.translation,
            status=b.status,
            orientation=b.orientation,
            embed_bbox=list(b.embed_bbox) if b.embed_bbox else None,
            font_path=b.font_path,
        ) for b in img.blocks]
        images_data.append({
            "path": img.path,
            "width": img.width,
            "height": img.height,
            "blocks": [b.model_dump() for b in blocks],
        })
    return images_data


def _to_web_stage_switches(
    domain_switches: dict[str, DomainStageSwitch],
) -> dict[str, StageSwitch]:
    """domain.StageSwitch → web.StageSwitch。

    domain 层用 dataclass + to_dict/from_dict 控制序列化；
    web 层用 pydantic BaseModel 让 FastAPI 自动生成 OpenAPI 文档与请求校验。
    本函数负责跨层转换，避免 domain 反向依赖接口层。
    缺失字段由 pydantic 默认值兜底（enabled=True / pause_after=False）。
    """
    return {
        k: StageSwitch(enabled=v.enabled, pause_after=v.pause_after)
        for k, v in domain_switches.items()
    }
