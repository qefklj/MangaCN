"""全局配置：CLI 与 Web 共享（facade re-export）。

2.3.15 L3：原 config.py（634 行）已按职责拆分为两个子模块：
- ``config_schema.py``：AppConfig dataclass + 领域常量 + 路径辅助 + 字体解析
- ``config_io.py``：TOML 加载/保存 + 四级优先级合并 + 环境变量

本文件保留为 facade，re-export 所有公开符号，调用方 import 路径完全不变。
"""
from __future__ import annotations

from .config_schema import (
    # AppConfig 数据模型
    AppConfig,
    # 领域常量
    BACKEND_DEEPSEEK,
    BACKEND_GPT,
    BACKEND_KIMI,
    BACKEND_OLLAMA,
    BACKEND_OPTIONS,
    BACKEND_QWEN,
    DEFAULT_FONT_NAME,
    INPAINTER_BIG_LAMA_MANGA,
    INPAINTER_DOMINANT_FILL,
    INPAINTER_GRID_FILL,
    INPAINTER_LAMA_LARGE,
    INPAINTER_LAMA_MANGA,
    INPAINTER_LAMA_MANGA_DYNAMIC,
    INPAINTER_LAMA_MPE,
    INPAINTER_OPTIONS,
    INPAINTER_SD_INPAINTING,
    INPAINTER_SOLID_FILL,
    OPTIMIZER_AUTO,
    OPTIMIZER_LOSSY,
    OPTIMIZER_LOSSLESS,
    OPTIMIZER_OFF,
    OPTIMIZER_OPTIONS,
    OUTPUT_FORMAT_JPEG,
    OUTPUT_FORMAT_KEEP,
    OUTPUT_FORMAT_OPTIONS,
    OUTPUT_FORMAT_PNG,
    OUTPUT_FORMAT_WEBP,
    TOOL_DIRS,
    # 路径辅助
    _default_models_dir,
    _dict_to_config,
    _package_root,
    _user_config_path,
    _workspace_config_path,
    _workspace_root,
    # 字体解析
    _builtin_font_path,
    resolve_font_path,
)
from .config_io import (
    _merge,
    ensure_hf_home,
    load_config,
    save_config,
)