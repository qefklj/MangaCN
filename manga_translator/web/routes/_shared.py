"""路由间共享的私有辅助函数。

V2.1.14：从 fs.py / projects_lifecycle.py / projects_rework.py 迁入，
消除路由模块间的私有符号耦合（blocks → projects_rework → projects_lifecycle 链式依赖）。

本模块仅包含被多个路由文件复用的辅助函数，不包含路由定义。
依赖方向：所有路由 → _shared（单向，_shared 不反向依赖任何路由）。
"""
from __future__ import annotations

import re
import sys
from collections.abc import Callable
from pathlib import Path

from PIL import Image

from ...config import load_config
from ...core.engine_registry import get_engine
from ...models.project import Project
from ..schemas import BlockResponse

# V2.0.1：Windows 盘符路径正则，匹配 e:\... / E:\... / e:/... / E:/...
# 用于在 WSL 后端自动把前端传入的 Windows 路径转为 /mnt/<drive>/...
_WINDOWS_DRIVE_PATH_RE = re.compile(r"^([A-Za-z]):[\\/](.*)$")


def _normalize_path_for_wsl(path: str) -> str:
    """Windows 开发 + WSL 运行模式下，把 Windows 路径自动转为 WSL 路径。

    - WSL 原生路径（/mnt/...、/home/...、/tmp/...）原样返回
    - Windows 路径 e:\\foo\\bar → /mnt/e/foo/bar
    - Windows 路径 E:/foo/bar → /mnt/e/foo/bar
    - 反斜杠统一转为正斜杠

    仅在 sys.platform == "linux"（WSL 环境）时转换；
    Windows 原生运行时直接返回原路径（Path 自会处理）。
    """
    if not sys.platform.startswith("linux"):
        return path
    m = _WINDOWS_DRIVE_PATH_RE.match(path)
    if not m:
        return path
    drive = m.group(1).lower()
    rest = m.group(2).replace("\\", "/")
    return f"/mnt/{drive}/{rest}"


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
            ocr_fallback=b.ocr_fallback,
            review_flag=b.review_flag,
        ) for b in img.blocks]
        images_data.append({
            "path": img.path,
            "width": img.width,
            "height": img.height,
            "blocks": [b.model_dump() for b in blocks],
        })
    return images_data


def _get_recognize_fn(ocr_backend: str) -> Callable[[Image.Image], str]:
    """V2.0.4.3：按 backend 返回 recognize 可调用对象。

    供 reocr_block / reocr 路由复用，避免重复 if-else 分支。
    所有引擎均为进程级单例（懒加载），首次调用时才加载模型权重。

    V2.0.4.5：paddleocr_vl 已移除（与 paddleocr_vl_manga 重复），仅保留 manga 变体。
    V2.0.4.7：qwen3_vl_* 改为混合模式，新增 qwen3_vl_4b / qwen3_vl_8b 支持。

    Args:
        ocr_backend: OCR 后端名称（paddleocr / paddleocr_vl_manga / qwen3_vl_4b / qwen3_vl_8b）

    Returns:
        recognize 函数，签名为 (image: Image.Image) -> str

    Raises:
        ValueError: 未知后端（manga_ocr 不走此路径，由调用方直接用 manga-ocr）
    """
    if ocr_backend == "paddleocr":
        return get_engine("paddleocr", load_config()).recognize
    if ocr_backend == "paddleocr_vl_manga":
        return get_engine("paddleocr_vl_manga", load_config()).recognize
    # V2.0.4.7：qwen3_vl_* 改为混合模式，recognize 方法供逐块识别
    if ocr_backend in ("qwen3_vl_4b", "qwen3_vl_8b"):
        return get_engine(ocr_backend, load_config()).recognize
    raise ValueError(f"未知后端: {ocr_backend}")