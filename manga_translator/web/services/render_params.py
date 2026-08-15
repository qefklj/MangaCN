"""嵌字渲染参数解析：字体路径、描边参数。

从 ``web/task_manager.py`` 迁出（L2），提供公开函数供路由层与 task_manager 共同引用。

Usage:
    from ..services.render_params import resolve_font, resolve_stroke_params
    font = resolve_font(font_path_override)
    stroke_width, stroke_color = resolve_stroke_params(stroke_width_override)
"""
from __future__ import annotations

import logging
from pathlib import Path

from ...config import load_config, resolve_font_path
from ...exceptions import MangaTranslatorError

logger = logging.getLogger(__name__)


def resolve_font(font_path: str | None) -> Path:
    """将请求体中的 font_path 解析为真实路径。

    font_path 为 None / 空字符串时回退到 AppConfig.font_path，
    再回退到内置字体（与 CLI embed / run 命令一致）。
    显式指定但不存在时抛 MangaTranslatorError，避免静默回退掩盖配置错误。
    """
    cfg = load_config()
    if not font_path:
        # 透传给 resolve_font_path：它会在 cfg.font_path 也为空时尝试内置字体
        return resolve_font_path(cfg)
    p = Path(font_path)
    if not p.exists():
        raise MangaTranslatorError(f"请求指定的字体不存在: {p}")
    return p


def resolve_stroke_params(
    stroke_width_override: int | None,
) -> tuple[int, tuple[int, int, int]]:
    """V1.16：解析嵌字描边参数。

    优先使用请求体传入的 stroke_width（非 None），否则回退到 AppConfig.embed_stroke_width。
    颜色统一从 AppConfig.embed_stroke_color 读取，避免请求体与配置页两处颜色配置冲突。

    Args:
        stroke_width_override: 请求体传入的描边宽度，None 表示用 AppConfig 默认值

    Returns:
        (stroke_width, stroke_color) 元组，stroke_color 为 (R, G, B) 整数 tuple
    """
    cfg = load_config()
    width = (
        stroke_width_override
        if stroke_width_override is not None
        else cfg.embed_stroke_width
    )
    # 解析 "R,G,B" 字符串为 tuple；格式非法时回退白色并记录 warning
    color_str = cfg.embed_stroke_color or "255,255,255"
    try:
        parts = [int(c.strip()) for c in color_str.split(",")]
        if len(parts) != 3 or any(not 0 <= v <= 255 for v in parts):
            raise ValueError("RGB 各分量需在 0-255 范围内")
        color = (parts[0], parts[1], parts[2])
    except ValueError as e:
        logger.warning(
            "embed_stroke_color 配置非法 '%s'，回退白色 (255,255,255): %s",
            color_str,
            e,
        )
        color = (255, 255, 255)
    return max(0, int(width)), color