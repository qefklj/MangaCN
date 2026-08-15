"""流水线编排：三阶段（提取/翻译/嵌字）+ 批处理。

2.3.15 L3：from .embed import embed 会与 embed/ 子包名冲突（Python 属性查找优先
于子模块解析），导致 `import mango_translator.pipeline.embed.orchestrator` 失败。
改为先导入子包模块，再从中取出 embed 函数，避免名称冲突。
"""
from . import embed as _embed_mod
from .extract import extract
from .runner import run_batch, run_full_pipeline
from .translate import translate

embed = _embed_mod.embed
from .utils import (
    ProgressTracker,
    ProgressCallback,
    discover_leaf_folders,
    natural_sort_key,
    scan_images,
)

__all__ = [
    "extract",
    "translate",
    "embed",
    "run_full_pipeline",
    "run_batch",
    "ProgressTracker",
    "ProgressCallback",
    "discover_leaf_folders",
    "natural_sort_key",
    "scan_images",
]
