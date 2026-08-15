"""嵌字阶段子包门面，保持 `from manga_translator.pipeline.embed import ...` 可用。

2.3.15 L3：自 pipeline/embed.py 拆分为三个子模块，本文件重导出所有公开 API。
"""
from .orchestrator import embed, embed_block, _embed_image
from .render import (
    DEFAULT_JPEG_QUALITY,
    REFERENCE_MODE_STROKE_COLOR,
    REFERENCE_MODE_TEXT_COLOR,
    map_images_by_name,
    save_image,
    _resolve_conflict_path,
)
from .mask_prepare import _effective_text_type, _load_block_mask

__all__ = [
    "embed",
    "embed_block",
    "save_image",
    "map_images_by_name",
    "DEFAULT_JPEG_QUALITY",
    "REFERENCE_MODE_TEXT_COLOR",
    "REFERENCE_MODE_STROKE_COLOR",
    # 以下为测试和内部使用
    "_embed_image",
    "_resolve_conflict_path",
    "_effective_text_type",
    "_load_block_mask",
]