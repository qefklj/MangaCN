"""项目生命周期 API 路由。

从 projects.py 拆分而来（S1-3.1），负责项目列表、详情、启动/中止/恢复/删除、
进度查询、阶段开关、日志、打开目录等核心生命周期端点。

路由注册顺序敏感：本模块含 `GET /{leaf:path}` 贪婪路由，**必须最后注册**，
否则会吞掉 batch/rework/reference 子模块的具体子路径。
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, StreamingResponse

from ...models.project import Project
from ...models.stage import StageSwitch as DomainStageSwitch
from ...models.text_block import (
    STAGE_APPROVED,
    STAGE_AWAITING_EMBED_REVIEW,
    STAGE_AWAITING_EXTRACT_REVIEW,
    STAGE_AWAITING_REVIEW,
    STAGE_EMBEDDED,
    STAGE_EXTRACTED,
)
from ...storage.paths import log_path
from ...storage.project_store import (
    delete_project,
    load_project,
    save_project,
)
from ..services import project_query_service
# V1.19.2：翻译中断与崩溃检测（B8）
from ...storage.translate_state_store import TranslateStateStore
from ._shared import _build_images_data
from ..deps import ensure_not_running, get_task_manager, validate_leaf
from ..schemas import (
    PipelineConfig,
    ProjectListResponse,
    ProjectSummary,
    ProgressResponse,
    StageSwitch,
    StageSwitchesUpdate,
    StartRequest,
)
from ..tasks import TaskManager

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

    V2.1.7：优先查跨项目索引（1 次 SQLite 查询），
    索引有数据时跳过 discover_leaf_folders + JSON 读取。
    """
    root = getattr(request.app.state, "root", None)
    if root is None:
        return ProjectListResponse(projects=[], total=0, root_configured=False)

    projects_data, tree = project_query_service.list_projects(
        root, task_manager, q=q, status=status,
    )
    projects = [
        ProjectSummary(**p) for p in projects_data
    ]
    return ProjectListResponse(
        projects=projects,
        total=len(projects),
        tree=tree,
    )


@router.post("/{leaf:path}/start", status_code=202)
def start_pipeline(
    leaf_path: Path = Depends(validate_leaf),
    _check: None = Depends(ensure_not_running),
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
    # V1.17.7：透传 force_rerun，工作流完成后点「重新开始」时强制重做勾选阶段
    cfg_dict["force_rerun"] = cfg.force_rerun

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
    _check: None = Depends(ensure_not_running),
    cfg: PipelineConfig = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """仅执行提取阶段（文字检测+OCR）。

    允许从任何非 running 状态启动，但若已提取且 blocks 非空则返回 409，
    避免误触发覆盖已有 OCR 结果。如需强制重提取，请先删除 project.json。
    """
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
    request: Request = None,
    force: bool = False,
) -> dict:
    """删除项目的元数据目录（.manga_translator/），保留原图与嵌字图。

    用于「重新开始流程」场景：用户对当前提取结果不满意时，可删除记录后
    重新执行 extract→translate→embed 流水线。

    - 任务运行中拒绝删除（409），除非 force=true 强制删除
    - 仅删除 .manga_translator/ 子目录，不删除原图与 _cn 嵌字图
    - 成功返回 200 + {leaf, deleted: true}
    - V2.1.7：从索引中删除该行
    - V2.3.2：支持 force=true 强制删除卡在 paused/running 状态的记录
    """
    if not force:
        ensure_not_running(leaf_path=leaf_path, task_manager=task_manager)
    else:
        # V2.3.2：强制删除时先清理任务状态，避免后台线程访问已删除的目录
        task_manager.clear_status(leaf_path)
    delete_project(leaf_path)
    # V1.16.9：同步清理内存任务表，否则前端 pollProgress 仍查到旧 task_status，
    # 「校正继续」按钮不复位为「开始」
    task_manager.clear_status(leaf_path)

    # V2.1.7：从索引中删除
    root = getattr(request.app.state, "root", None) if request else None
    if root:
        import sqlite3
        from ...storage.project_index_store import delete_project_index

        rel = str(leaf_path.relative_to(root)).replace("\\", "/")
        root_str = str(root).replace("\\", "/")
        try:
            delete_project_index(root_str, rel)
        except sqlite3.Error as e:
            logger.warning("索引删除失败: %s", e)

    return {"leaf": leaf_path.name, "deleted": True}


@router.post("/{leaf:path}/resume", status_code=202)
def resume_pipeline(
    leaf_path: Path = Depends(validate_leaf),
    _check: None = Depends(ensure_not_running),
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
    """获取任务进度（一次性查询，页面加载/SSE 连接前补刷用）。

    V1.17.11：改用 TaskManager._build_progress_snapshot 与 SSE 端点复用同一实现，
    避免两处实现漂移。未启动任务时返回 task_status=idle 的默认进度。
    """
    return ProgressResponse(**task_manager._build_progress_snapshot(leaf_path))


@router.get("/{leaf:path}/events")
async def project_events(
    leaf_path: Path = Depends(validate_leaf),
    task_manager: TaskManager = Depends(get_task_manager),
):
    """SSE 端点：推送指定项目的任务状态事件。

    V1.17.11：替代前端 2s 短轮询，状态变化实时推送全量快照。
    clear_status 清理订阅时投递 None 哨兵，端点收到后退出。
    终态（done/failed/cancelled/paused）不退出连接 —— 用户可能点
    「校正继续」/「重新开始」触发后续变化，SSE 应保持连接。
    """
    task_manager._ensure_loop()
    queue = await task_manager.subscribe(leaf_path)

    async def event_stream():
        try:
            # 先推一次当前快照，解决 SSE 连接建立空窗
            snapshot = task_manager._build_progress_snapshot(leaf_path)
            yield f"data: {json.dumps(snapshot, ensure_ascii=False)}\n\n"
            last_ping = time.monotonic()
            while True:
                try:
                    snapshot = await asyncio.wait_for(queue.get(), timeout=1.0)
                    if snapshot is None:
                        break  # clear_status 哨兵，退出
                    yield f"data: {json.dumps(snapshot, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    # 心跳：每 15s 推送注释，防反向代理超时
                    if time.monotonic() - last_ping >= 15:
                        yield ": ping\n\n"
                        last_ping = time.monotonic()
                    # 双重退出保险：clear_status 后 leaf 不在 _tasks，主动退出
                    if task_manager.is_leaf_cleared(leaf_path):
                        break
        finally:
            task_manager.unsubscribe(leaf_path, queue)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.patch("/{leaf:path}/stage-switches", status_code=200)
def update_stage_switches(
    leaf_path: Path = Depends(validate_leaf),
    _check: None = Depends(ensure_not_running),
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
    from ...infrastructure.system_open import open_in_file_manager
    from ...exceptions import SystemOpenError

    abs_path = str(leaf_path.resolve())
    try:
        open_in_file_manager(abs_path)
    except SystemOpenError as e:
        raise HTTPException(status_code=500, detail=str(e)) from e

    return {"leaf": leaf_path.name, "path": abs_path, "opened": True}


@router.post("/{leaf:path}/open-output-folder", status_code=200)
def open_output_folder(leaf_path: Path = Depends(validate_leaf)) -> dict:
    """在宿主操作系统文件管理器中打开导出目录（V2.5.2）。

    与「打开项目目录」对应：按导出命名规则（export_prefix/suffix）计算
    export_dir，目录不存在时先创建再打开，方便用户直接查看嵌字导出结果。
    打开后尝试将资源管理器窗口置顶（前台显示）。
    """
    from ...config import load_config
    from ...exceptions import SystemOpenError
    from ...infrastructure.system_open import open_in_file_manager
    from ...storage.project_store import export_dir

    out_dir = export_dir(leaf_path, load_config())
    out_dir.mkdir(parents=True, exist_ok=True)
    abs_path = str(out_dir.resolve())
    try:
        open_in_file_manager(abs_path)
    except SystemOpenError as e:
        raise HTTPException(status_code=500, detail=str(e)) from e

    return {"leaf": leaf_path.name, "path": abs_path, "opened": True}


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


@router.get("/{leaf:path}/logs/stream")
async def stream_project_logs(
    leaf_path: Path = Depends(validate_leaf),
    task_manager: TaskManager = Depends(get_task_manager),
):
    """SSE 端点：实时推送日志。

    V2.1.7.3：改用 logging.Handler 事件驱动推送，替代每秒轮询 run.log 文件。
    连接时先推送最近 200 行历史日志（从 run.log 读取），然后订阅
    TaskManager 的日志队列，日志产生即推送（延迟 0）。
    任务未运行时队列无数据，靠 15s 心跳防代理超时。
    """
    log_file = log_path(leaf_path)

    async def log_stream():
        # 先发送历史日志（最近 200 行）
        if log_file.exists():
            with log_file.open("r", encoding="utf-8", errors="replace") as f:
                history = f.readlines()[-200:]
                for line in history:
                    yield f"data: {json.dumps(line, ensure_ascii=False)}\n\n"
        else:
            msg = "（日志文件不存在，项目可能未启动过）\n"
            yield f"data: {json.dumps(msg, ensure_ascii=False)}\n\n"

        # V2.1.7.3：订阅 TaskManager 日志队列（事件驱动，无轮询）
        queue = await task_manager.subscribe_logs(leaf_path)
        try:
            while True:
                try:
                    # 队列阻塞等待，超时 15s 用于心跳
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                    if msg is None:
                        # clear_status 哨兵：项目记录被删除，终止连接
                        break
                    yield f"data: {json.dumps(msg, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    # 心跳：防止代理超时
                    yield ": ping\n\n"
        finally:
            task_manager.unsubscribe_logs(leaf_path, queue)

    return StreamingResponse(log_stream(), media_type="text/event-stream")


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

    V1.19.2：响应体新增 `interrupted_at` 字段（B8），翻译崩溃回滚后
    前端据此 toast 通知用户。加载项目时检测 marker 残留（排除 running
    状态），检测到中断时自动回滚 block 状态 + 清除摘要 + 记录时间戳。
    """
    proj = load_project(leaf_path)
    # V1.16.6：从 task_manager 取实时 task_status（未在任务表中返回 idle）
    task_status = task_manager.get_status(leaf_path).status

    # V1.19.2：检测中断的翻译流程（B8）
    # 仅当项目存在且无运行中任务时检测：running 状态说明翻译正在进行，
    # marker 存在是正常的（mark_start 已创建），不应触发回滚
    if proj is not None and task_status != "running":
        state_store = TranslateStateStore(leaf_path)
        if state_store.is_interrupted():
            state_store.rollback(proj)
            proj.translation_meta.interrupted_at = datetime.now().isoformat(
                timespec="seconds"
            )
            save_project(proj, leaf_path)

    if proj is None:
        return {
            "leaf": leaf_path.name,
            "stage": "",
            "images": [],
            "errors": [],
            "stage_switches": {},
            "reference_project_path": None,
            "task_status": task_status,
            "interrupted_at": None,
            "stage_stats": {},  # V2.0.7：未提取项目无阶段统计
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
        "interrupted_at": proj.translation_meta.interrupted_at,
        "stage_stats": proj.stage_stats,  # V2.0.7：阶段统计快照
    }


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
