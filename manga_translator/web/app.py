"""FastAPI 应用工厂：创建 Web 工作台 app 实例。

本模块负责：
- create_app 工厂函数
- /api/health 健康检查
- 通过 include_router 注册业务路由（pages / projects 等）
- 模板与静态文件挂载
- 全局异常 handler 与访问日志 middleware 占位（Task 10 完善）

具体业务路由在 web/routes/ 子模块（Task 4-7 实现）。
"""
from __future__ import annotations

import logging
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.types import Scope

from ..config import load_config
from ..exceptions import MangaTranslatorError
from .routes.blocks import router as blocks_router
from .routes.config import router as config_router
from .routes.fs import router as fs_router
from .routes.images import router as images_router
from .routes.pages import router as pages_router
from .routes.projects_batch import router as projects_batch_router
from .routes.projects_lifecycle import router as projects_lifecycle_router
from .routes.projects_reference import router as projects_reference_router
from .routes.projects_rework import router as projects_rework_router
from .tasks import BatchTaskManager, TaskManager

logger = logging.getLogger(__name__)

# 模块文件所在目录，用于定位 templates/ 与 static/
_MODULE_DIR = Path(__file__).resolve().parent
_TEMPLATES_DIR = _MODULE_DIR / "templates"
_STATIC_DIR = _MODULE_DIR / "static"


class NoCacheStaticFiles(StaticFiles):
    """禁止浏览器启发式缓存的 StaticFiles。

    重写 get_response 给所有静态响应加 ``Cache-Control: no-cache, must-revalidate``，
    让浏览器每次使用前必须向服务器验证资源是否更新（304 协商）。

    V2.0.6.1 修复：StaticFiles 默认不设置 Cache-Control，浏览器对 ESM 模块
    启发式缓存（基于 Last-Modified），导致修改 JS/CSS 后浏览器仍用旧缓存，
    典型现象如 V2.0.4.9 的 ocr_fallback 黄标前端不显示。配合用户硬刷新一次
    清掉旧缓存后，后续静态资源修改可即时生效。
    """

    async def get_response(self, path: str, scope: Scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
        return response


@asynccontextmanager
async def _lifespan(app: FastAPI):
    """应用生命周期：V2.1.7 启动时重建跨项目索引；关闭时回收线程池。

    V2.1.7.1：关闭顺序改为先 BatchTaskManager 后 TaskManager，
    确保批量调度线程先停止，再取消 leaf 级任务。
    """
    # V2.1.7：启动时重建索引
    _rebuild_project_index(app)

    yield
    # V2.1.7.1：先关闭 BatchTaskManager（取消批量调度 + 其线程池）
    batch_task_manager: BatchTaskManager | None = getattr(
        app.state, "batch_task_manager", None
    )
    if batch_task_manager is not None:
        batch_task_manager.shutdown()
    # 再关闭 TaskManager（取消 leaf 任务 + 其线程池）
    task_manager: TaskManager | None = getattr(app.state, "task_manager", None)
    if task_manager is not None:
        task_manager.shutdown()


def create_app(root: Path | None = None) -> FastAPI:
    """创建 FastAPI 应用实例。

    Args:
        root: 项目根目录，包含若干叶子文件夹。为 None 时表示「独立运行模式」：
            启动后用户在浏览器内通过 /api/fs + POST /api/root 选择目录。
            尝试从 AppConfig.web_root 恢复；仍为空则保持 None，等待用户切换。

    Returns:
        配置好路由、模板、静态文件、中间件的 FastAPI 实例。
    """
    app = FastAPI(title="Manga Translator Web", lifespan=_lifespan)

    # app.state 持有运行时共享对象：项目根目录与后台任务管理器
    # root 为 None 时尝试从用户配置恢复（无 --root 启动场景）
    resolved_root = _resolve_initial_root(root)
    app.state.root = resolved_root
    # S2-9：max_workers 从配置读取，不再硬编码
    cfg = load_config()
    app.state.task_manager = TaskManager(max_workers=cfg.task_max_workers)
    # V1.1：BatchTaskManager 包装 TaskManager 提供批量任务队列
    app.state.batch_task_manager = BatchTaskManager(
        app.state.task_manager,
        max_workers=cfg.task_max_workers,
        poll_interval=cfg.batch_poll_interval,
    )

    # 模板引擎：Jinja2 渲染 HTML 页面（Task 4 起使用）
    app.state.templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))

    # 静态文件挂载：CSS/JS/图片等
    # V2.0.6.1：用 NoCacheStaticFiles 替代原生 StaticFiles，给所有静态响应加
    # Cache-Control: no-cache, must-revalidate，避免浏览器启发式缓存导致前端
    # 修改不生效（V2.0.4.9 ocr_fallback 黄标不显示的根因）
    app.mount("/static", NoCacheStaticFiles(directory=str(_STATIC_DIR)), name="static")

    _register_routes(app)
    _register_exception_handlers(app)
    _register_access_log_middleware(app)

    return app


def _resolve_initial_root(root: Path | None) -> Path | None:
    """解析启动时的初始 root。

    优先级：
        1. 显式传入的 root（非 None）
        2. AppConfig.web_root（非空字符串）
        3. None（保持未配置状态，等待浏览器内选择）
    """
    if root is not None:
        return Path(root)
    web_root = load_config().web_root
    if web_root:
        return Path(web_root)
    return None


def _register_routes(app: FastAPI) -> None:
    """注册应用路由。

    路由注册顺序敏感：projects 子路由器中 projects_lifecycle_router 含
    `/{leaf:path}` 贪婪路由，会吞掉 `/api/projects/{leaf}/images/...` 与
    `/api/projects/{leaf}/blocks/...` 等更具体的路径，因此 images_router /
    blocks_router 必须先于 projects_lifecycle_router 注册；projects 4 个子
    路由器中 lifecycle 必须最后注册，让 batch / rework / reference 子模块的
    具体子路径优先匹配。

    - /api/health：健康检查
    - fs_router：文件系统浏览 API（Task 1，无 root 启动模式下选择目录）
    - config_router：配置管理 API（Task 2，root 切换 + 配置读写 + 测试 API）
    - pages_router：HTML 页面路由（/ /projects/{leaf}；v1.1.5 日志改为 API + 弹窗）
    - images_router：图像预览 API（Task 6，bbox 叠加预览图）
    - blocks_router：块编辑 API（Task 7）
    - projects_batch_router：批量任务 API（/api/projects/batch/...）
    - projects_rework_router：单图重做 API（reextract / reocr / retranslate / translate-only / embed-only）
    - projects_reference_router：无字版关联 API（reference-candidates / reference-project）
    - projects_lifecycle_router：项目生命周期 API（列表/详情/启动/中止/恢复/删除/进度/开关/日志/目录）
    """
    app.include_router(fs_router)
    app.include_router(config_router)
    app.include_router(pages_router)
    # 具体子路径路由先于 projects_router 的 {leaf:path} 贪婪匹配注册
    app.include_router(images_router)
    app.include_router(blocks_router)
    # projects 子路由器：具体子路径先于 lifecycle 的 {leaf:path} 贪婪匹配注册
    app.include_router(projects_batch_router)
    app.include_router(projects_rework_router)
    app.include_router(projects_reference_router)
    app.include_router(projects_lifecycle_router)

    @app.get("/api/health")
    def health_check() -> dict:
        """健康检查端点，供前端探活与运维监控使用。"""
        return {"status": "ok"}


def _register_exception_handlers(app: FastAPI) -> None:
    """注册全局异常 handler 占位。

    Task 10 将完善 MangaTranslatorError → 400、未预期异常 → 500 的详细响应。
    本任务先注册基础骨架，确保异常响应格式统一为 ErrorResponse。
    """

    @app.exception_handler(MangaTranslatorError)
    async def handle_business_error(
        request: Request, exc: MangaTranslatorError
    ) -> JSONResponse:
        logger.warning("业务异常: %s %s", type(exc).__name__, exc)
        return JSONResponse(
            status_code=400,
            content={"error": type(exc).__name__, "detail": str(exc)},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(
        request: Request, exc: Exception
    ) -> JSONResponse:
        logger.exception("未预期异常: %s", exc)
        return JSONResponse(
            status_code=500,
            content={"error": "InternalError", "detail": "服务器内部错误"},
        )


def _register_access_log_middleware(app: FastAPI) -> None:
    """注册访问日志 middleware 占位。

    Task 10 将完善：将请求写入对应项目的 run.log 文件。
    本任务先实现进程内 logger 输出，确保每个请求都有 trace。
    """

    @app.middleware("http")
    async def access_log(request: Request, call_next):
        response = await call_next(request)
        logger.info(
            "%s %s -> %d", request.method, request.url.path, response.status_code
        )
        return response


# ── V2.1.7：启动时重建跨项目索引 ──


def _rebuild_project_index(app: FastAPI) -> None:
    """V2.1.7：启动时重建跨项目索引。

    遍历所有 web_roots，对每个 root 全盘扫描并重建索引。
    失败时记 warning，不阻塞启动（列表页会回退到磁盘扫描）。
    """
    try:
        cfg = load_config()
    except (OSError, ValueError) as e:
        logger.warning("启动索引重建跳过：配置加载失败 %s", e)
        return

    for root in cfg.web_roots:
        root_path = Path(root)
        if not root_path.is_dir():
            continue
        try:
            from ..pipeline.utils import discover_leaf_folders
            from ..storage.project_index_store import rebuild_index

            leaves = discover_leaf_folders(root_path)
            count = rebuild_index(str(root_path), leaves)
            logger.info("索引重建完成: %s, %d 个项目", root_path, count)
        except (sqlite3.Error, OSError) as e:
            logger.warning("索引重建失败 %s: %s", root_path, e)
