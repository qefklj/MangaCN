"""配置管理 API 兼容 facade。

2.3.15 L3：原 config.py（996 行）已按职责拆分三个子模块：
- `config_crud.py`：配置读写、根目录管理、翻译后端配置、导出配置
- `config_connectivity.py`：连通性测试端点（Ollama/翻译/VL 后端）
- `config_models.py`：字体列表/测试、CUDA 检测

本文件保留为 facade，re-export 原 router 以保持 `app.py` 路由注册不变。
URL 路径完全不变，对前端无影响。
"""
from __future__ import annotations

# Re-export routers from submodules, combine into single router
# Prefix and tags are already set in each submodule, but FastAPI
# will use the parent router's prefix when include_router is called.
# To keep existing URL paths unchanged, we need to combine them properly.

from fastapi import APIRouter

from .config_crud import router as config_crud_router
from .config_connectivity import router as config_connectivity_router
from .config_models import router as config_models_router

# Create the combined router with the same prefix and tags as before
router = APIRouter(prefix="/api", tags=["config"])

# Include all sub-routers
router.include_router(config_crud_router)
router.include_router(config_connectivity_router)
router.include_router(config_models_router)
