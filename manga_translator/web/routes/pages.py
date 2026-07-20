"""HTML 页面路由：项目列表 / 项目详情 / 日志查看。

路由注册顺序敏感：
- /projects/{leaf:path}/logs 必须先于 /projects/{leaf:path} 注册，
  否则 Starlette 会把 "ch1/logs" 整体当作 leaf 传给 detail 路由。
- {leaf:path} 允许斜杠，支持嵌套叶子文件夹（如 series/vol1/ch1）。
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from ...pipeline.utils import discover_leaf_folders
from ...storage.project_store import load_project, log_path
from ..deps import validate_leaf

router = APIRouter()
# 模板目录定位：routes/pages.py → ../templates/
templates = Jinja2Templates(directory=str(Path(__file__).parent.parent / "templates"))


def _summarize_project(leaf: Path, root: Path) -> dict:
    """构造单个项目的列表行摘要字典。

    集中构造避免在 index 路由内堆积逻辑；proj 可能为 None（未提取）。
    """
    rel = str(leaf.relative_to(root)).replace("\\", "/")
    proj = load_project(leaf)
    stage = proj.stage if proj else ""
    errors = proj.errors if proj else []
    return {
        "leaf": rel,
        "name": leaf.name,
        "stage": stage,
        "image_count": len(proj.images) if proj else 0,
        "block_count": len(proj.all_blocks()) if proj else 0,
        "has_errors": bool(errors),
        "errors_count": len(errors),
    }


@router.get("/", response_class=HTMLResponse)
def index(request: Request):
    """项目列表页：扫描 root 下所有叶子文件夹并展示状态。

    独立运行模式下 root 可能为 None（用户尚未在浏览器内选择目录），
    此时渲染空列表 + root_configured=False，前端据此显示目录选择入口。
    """
    root = getattr(request.app.state, "root", None)
    if root is None:
        return templates.TemplateResponse(request, "index.html", {
            "projects": [],
            "total": 0,
            "root_configured": False,
            "root": None,
        })

    leaves = discover_leaf_folders(root)
    projects = [_summarize_project(leaf, root) for leaf in leaves]
    # Starlette 1.x 新签名：TemplateResponse(request, name, context)
    # context 无需再放 request，框架自动注入
    return templates.TemplateResponse(request, "index.html", {
        "projects": projects,
        "total": len(projects),
        "root_configured": True,
        "root": str(root),
    })


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    """流水线参数设置页。

    表单初始值由前端 JS 通过 GET /api/config 拉取并填充（见 app.js loadSettings），
    路由本身不传配置上下文，保持模板渲染与配置读取解耦。
    """
    return templates.TemplateResponse(request, "settings.html", {})


@router.get("/projects/{leaf:path}/logs", response_class=HTMLResponse)
def project_logs(leaf: str, request: Request, leaf_path: Path = Depends(validate_leaf)):
    """日志查看页（最近 200 行）。

    截断尾部 200 行避免大日志卡死浏览器；log 文件不存在时返回空列表。
    """
    log_file = log_path(leaf_path)
    lines: list[str] = []
    if log_file.exists():
        # errors=replace 容忍日志中偶发的非 UTF-8 字节，避免渲染崩溃
        with log_file.open("r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()[-200:]
    return templates.TemplateResponse(request, "logs.html", {
        "leaf": leaf,
        "lines": lines,
    })


@router.get("/projects/{leaf:path}", response_class=HTMLResponse)
def project_detail(leaf: str, request: Request, leaf_path: Path = Depends(validate_leaf)):
    """项目详情页：图片缩略图 + 块表 + 错误区。

    未提取项目（无 project.json）渲染「待启动」空状态，
    保留「开始提取与翻译」按钮供用户启动流水线。
    """
    proj = load_project(leaf_path)

    # 未提取项目渲染空状态：project=None 时模板仅显示启动按钮
    if proj is None:
        return templates.TemplateResponse(request, "project.html", {
            "leaf": leaf,
            "project": None,
            "images": [],
            "errors": [],
        })

    images_data = []
    for img in proj.images:
        blocks_data = [{
            "id": b.id,
            "bbox": list(b.bbox),
            "text": b.text,
            "translation": b.translation or "",
            "status": b.status,
            "orientation": b.orientation,
        } for b in img.blocks]
        images_data.append({
            "path": img.path,
            "width": img.width,
            "height": img.height,
            "blocks": blocks_data,
        })

    return templates.TemplateResponse(request, "project.html", {
        "leaf": leaf,
        "project": proj,
        "images": images_data,
        "errors": proj.errors[-10:],  # 最近 10 条错误，避免页面过长
    })
