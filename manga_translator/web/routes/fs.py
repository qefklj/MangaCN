"""文件系统浏览 API（Task 1：无 root 启动模式下供浏览器选择目录）。

提供：
- GET /api/fs/list?path=<dir>：列出指定目录下的子项
- GET /api/fs/roots：列出系统可用的根（Windows 盘符 / POSIX 根目录）

设计选择：
- 不依赖 app.state.root：fs 路由本身在「未选择 root」时即需可用，
  否则用户无法在浏览器内浏览并选择目录。
- 路径规范化使用 Path.resolve()，对不存在/非目录/无权限分别返回 404/400/403，
  让前端能据状态码给用户清晰提示。
- 隐藏文件（. 开头）跳过，避免 .git/.venv 等干扰目录选择器。
- V2.0.1：Windows 开发 + WSL 运行模式下，前端传入的 Windows 路径（e:\\... 或 E:\\...）
  需自动转换为 WSL 路径（/mnt/e/...），否则 WSL 后端 Path() 解析失败。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from ..schemas import FsEntry, FsListResponse, FsRootsResponse
from ._shared import _normalize_path_for_wsl

router = APIRouter(prefix="/api/fs", tags=["fs"])

# S2-9：Windows 盘符遍历范围常量。
# C-Z 遍历，跳过 A/B（软盘保留盘符常存在但无意义），故不能用 string.ascii_uppercase（含 A/B）。
_WINDOWS_DRIVE_LETTERS = "CDEFGHIJKLMNOPQRSTUVWXYZ"


def _build_entry(child: Path) -> FsEntry:
    """根据子路径构造 FsEntry。

    is_accessible 仅对目录计算（用 os.access 检测 R_OK），
    文件统一返回 True（文件浏览不在本工具的用途范围内）。
    """
    is_dir = child.is_dir()
    is_accessible = bool(os.access(child, os.R_OK)) if is_dir else True
    return FsEntry(
        name=child.name,
        path=str(child.resolve()),
        is_dir=is_dir,
        is_accessible=is_accessible,
    )


@router.get("/list", response_model=FsListResponse)
def list_dir(path: str = Query(..., description="要列出的目录绝对路径")):
    """列出指定目录的子项。

    - 不存在 → 404
    - 不是目录 → 400
    - 无权限 → 403
    - 子项排序：目录在前 + 名称升序
    - 跳过 . 开头的隐藏文件/目录
    - parent 为 path 的父目录（path 为根时为 None）
    - V2.0.1：自动把 Windows 路径转为 WSL 路径（/mnt/<drive>/...）
    """
    # V2.0.1：Windows 路径自动转 WSL 路径
    normalized = _normalize_path_for_wsl(path)
    target = Path(normalized).resolve()
    if not target.exists():
        raise HTTPException(status_code=404, detail="目录不存在")
    if not target.is_dir():
        raise HTTPException(status_code=400, detail="路径不是目录")

    try:
        children = list(target.iterdir())
    except PermissionError:
        raise HTTPException(status_code=403, detail="无访问权限")

    # 跳过隐藏文件（. 开头）；保留目录与非目录文件以备前端展示
    visible = [c for c in children if not c.name.startswith(".")]
    # 排序：目录在前，名称升序（不区分大小写）
    visible.sort(key=lambda c: (not c.is_dir(), c.name.lower()))

    entries = [_build_entry(c) for c in visible]

    parent = str(target.parent) if target.parent != target else None
    return FsListResponse(entries=entries, current=str(target), parent=parent)


@router.get("/roots", response_model=FsRootsResponse)
def list_roots():
    """列出系统可用的根。

    - Windows：遍历盘符 C-Z，os.path.exists 检测存在的盘符
    - POSIX：返回单一 "/" 根
    """
    if sys.platform.startswith("win"):
        roots: list[FsEntry] = []
        for letter in _WINDOWS_DRIVE_LETTERS:
            drive = f"{letter}:\\"
            if os.path.exists(drive):
                roots.append(FsEntry(
                    name=f"{letter}:",
                    path=drive,
                    is_dir=True,
                    is_accessible=bool(os.access(drive, os.R_OK)),
                ))
        return FsRootsResponse(roots=roots)

    # POSIX：单一根
    return FsRootsResponse(roots=[FsEntry(
        name="/",
        path="/",
        is_dir=True,
        is_accessible=bool(os.access("/", os.R_OK)),
    )])
