"""FastAPI 依赖注入函数：从 app.state 获取共享对象，校验请求参数。

依赖注入模式让路由函数签名清晰，便于测试 mock，也便于统一处理跨路由逻辑
（如路径校验、权限检查）。
"""
from __future__ import annotations

from pathlib import Path

from fastapi import Depends, HTTPException, Request

from ..exceptions import MangaTranslatorError
from .tasks import TaskManager


def get_root(request: Request) -> Path:
    """从 app.state 获取项目根目录。

    独立运行模式下 root 可能为 None（用户尚未在浏览器内选择目录），
    此时抛 MangaTranslatorError，由全局 handler 转为 400 响应，
    引导前端跳转目录选择页。
    """
    root = getattr(request.app.state, "root", None)
    if root is None:
        raise MangaTranslatorError("尚未选择漫画目录，请在首页点击「选择漫画目录」")
    return root


def get_task_manager(request: Request) -> TaskManager:
    """从 app.state 获取 TaskManager 实例。"""
    return request.app.state.task_manager


def validate_leaf(leaf: str, root: Path = Depends(get_root)) -> Path:
    """校验 leaf 路径合法并返回绝对路径。

    防路径穿越：拒绝含 .. 的 leaf；拒绝绝对路径；最终路径必须在 root 下。
    leaf 为相对 root 的路径（如 "ch1" 或 "series/vol1/ch1"）。

    Windows 下盘符冒号也作为危险信号拒绝，避免 C:\\ 等绝对路径绕过。
    """
    if ".." in leaf or leaf.startswith("/") or ":" in leaf:
        raise HTTPException(status_code=400, detail="非法路径")
    abs_path = (root / leaf).resolve()
    try:
        # resolve 后路径必须仍在 root 下，防止符号链接等绕过
        abs_path.relative_to(root.resolve())
    except ValueError:
        raise HTTPException(status_code=400, detail="路径越界")
    if not abs_path.exists():
        raise HTTPException(status_code=404, detail="项目不存在")
    return abs_path
