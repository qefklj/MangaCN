"""连通性测试 API。

2.3.15 L3：自 config.py 拆分，存放后端连通性测试端点。

提供：
- POST /api/config/test-ollama：测试 Ollama 服务连通性
- GET  /api/config/ollama-models：获取 Ollama 可用模型列表
- POST /api/config/translation-backend/test：测试翻译后端连通性
- POST /api/config/vl-backend/test：测试 VL OCR 后端连通性
"""
from __future__ import annotations

from fastapi import APIRouter

from ...config import BACKEND_OPTIONS
from ..schemas import (
    OllamaModelsResponse,
    OllamaTestRequest,
    OllamaTestResponse,
    TranslationBackendTestRequest,
    TranslationBackendTestResponse,
    VLBackendTestRequest,
    VLBackendTestResponse,
)

router = APIRouter()

# V2.3.0：VL OCR 后端可选值
_VL_BACKEND_OPTIONS = {"ollama", "api"}


@router.post("/config/test-ollama", response_model=OllamaTestResponse)
def test_ollama(payload: OllamaTestRequest) -> OllamaTestResponse:
    """测试 Ollama 服务连通性（简化）。"""
    from ..services.connectivity_service import test_ollama as _test_ollama

    result = _test_ollama(payload.url)
    return OllamaTestResponse(ok=result.ok, message=result.error or "")


@router.get("/config/ollama-models", response_model=OllamaModelsResponse)
def list_ollama_models(url: str) -> OllamaModelsResponse:
    """获取 Ollama 可用模型列表（供设置页模型下拉选择器）。"""
    from ..services.connectivity_service import list_ollama_models as _list_models

    result = _list_models(url)
    return OllamaModelsResponse(ok=result.ok, models=result.models, error=result.error)


@router.post("/config/translation-backend/test", response_model=TranslationBackendTestResponse)
def test_translation_backend(
    payload: TranslationBackendTestRequest,
) -> TranslationBackendTestResponse:
    """测试翻译后端连通性。"""
    from ..services.connectivity_service import test_translation_backend as _test_backend

    backend = payload.backend
    if backend not in BACKEND_OPTIONS:
        return TranslationBackendTestResponse(
            ok=False, error=f"不支持的翻译后端: {backend}"
        )

    result = _test_backend(
        backend=backend,
        ollama_url=payload.ollama_url,
        api_key=payload.api_key,
        api_base_url=payload.api_base_url,
        api_model=payload.api_model,
    )
    return TranslationBackendTestResponse(ok=result.ok, models=result.models, error=result.error)


@router.post("/config/vl-backend/test", response_model=VLBackendTestResponse)
def test_vl_backend(payload: VLBackendTestRequest) -> VLBackendTestResponse:
    """测试 VL OCR 后端连通性。"""
    from ..services.connectivity_service import test_vl_backend as _test_vl

    backend = payload.backend
    if backend not in _VL_BACKEND_OPTIONS:
        return VLBackendTestResponse(
            ok=False, error=f"不支持的 VL 后端: {backend}"
        )

    result = _test_vl(
        backend=backend,
        ollama_url=payload.ollama_url,
        api_key=payload.api_key,
        api_base_url=payload.api_base_url,
        api_model=payload.api_model,
    )
    return VLBackendTestResponse(ok=result.ok, models=result.models, error=result.error)