"""连通性测试服务。

提供统一的后端连通性测试接口，消除路由层直接 import httpx 与引擎类。
路由层只负责请求解析与响应组装，不处理业务引擎逻辑。

覆盖：
- Ollama 翻译后端连通性 + 模型列表
- OpenAI 兼容 API 翻译后端连通性
- VL OCR 后端连通性（Ollama / OpenAI 兼容 API）
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import httpx

from ...config import load_config
from ...core.api_translator import OpenAICompatibleTranslator
from ...core.qwen_vl_ocr import OpenAICompatibleVLOCR
from ...core.translator import OllamaTranslator
from ...exceptions import ConfigError, OCRError, TranslationError

logger = logging.getLogger(__name__)


@dataclass
class ConnectivityResult:
    """连通性测试统一返回结果。"""
    ok: bool
    models: list[str] = field(default_factory=list)
    error: str | None = None


def test_ollama(url: str) -> ConnectivityResult:
    """测试 Ollama 服务连通性。

    Args:
        url: Ollama 服务 URL。

    Returns:
        ConnectivityResult: ok=True 表示连接成功，message 含成功文案。
    """
    cfg = load_config()
    try:
        with OllamaTranslator(
            ollama_url=url, health_check_timeout=cfg.http_timeout
        ) as translator:
            ok = translator.health_check()
        if ok:
            return ConnectivityResult(ok=True, error="连接成功")
        return ConnectivityResult(ok=False, error="连接失败：服务返回非 200")
    except (httpx.HTTPError, OSError) as e:
        return ConnectivityResult(ok=False, error=f"{type(e).__name__}: {e}")


def list_ollama_models(url: str) -> ConnectivityResult:
    """获取 Ollama 可用模型列表。

    Args:
        url: Ollama 服务 URL。

    Returns:
        ConnectivityResult: ok=True 时 models 为可用模型列表。
    """
    cfg = load_config()
    try:
        with OllamaTranslator(
            ollama_url=url, health_check_timeout=cfg.http_timeout
        ) as translator:
            models = translator.list_models()
        return ConnectivityResult(ok=True, models=models)
    except (httpx.HTTPError, OSError) as e:
        return ConnectivityResult(ok=False, error=f"{type(e).__name__}: {e}")


def test_translation_backend(
    backend: str,
    ollama_url: str | None = None,
    api_key: str | None = None,
    api_base_url: str | None = None,
    api_model: str | None = None,
) -> ConnectivityResult:
    """测试翻译后端连通性。

    Args:
        backend: 后端类型（ollama / openai / ...）。
        ollama_url: Ollama 服务 URL（ollama 模式用）。
        api_key: API Key（api 模式用）。
        api_base_url: API Base URL（api 模式用）。
        api_model: API 模型名（api 模式用）。

    Returns:
        ConnectivityResult: ok=True 时 models 含可用模型列表（ollama 模式）。
    """
    try:
        if backend == "ollama":
            url = (ollama_url or "http://localhost:11434").rstrip("/")
            cfg = load_config()
            with OllamaTranslator(
                ollama_url=url, health_check_timeout=cfg.http_timeout
            ) as translator:
                models = translator.list_models()
            return ConnectivityResult(ok=True, models=models)

        # OpenAI 兼容 API
        key = api_key or ""
        if not key:
            return ConnectivityResult(ok=False, error="API Key 未配置")

        with OpenAICompatibleTranslator(
            backend=backend,
            api_key=key,
            api_base_url=api_base_url or "",
            api_model=api_model or "",
        ) as translator:
            ok = translator.health_check()

        if ok:
            return ConnectivityResult(ok=True)
        return ConnectivityResult(
            ok=False, error="API 连接测试失败，请检查 Key、Base URL 与模型名称"
        )
    except (httpx.HTTPError, TranslationError, ConfigError) as e:
        return ConnectivityResult(ok=False, error=f"{type(e).__name__}: {e}")


def test_vl_backend(
    backend: str,
    ollama_url: str | None = None,
    api_key: str | None = None,
    api_base_url: str | None = None,
    api_model: str | None = None,
) -> ConnectivityResult:
    """测试 VL OCR 后端连通性。

    Args:
        backend: 后端类型（ollama / api）。
        ollama_url: Ollama 服务 URL（ollama 模式用）。
        api_key: API Key（api 模式用）。
        api_base_url: API Base URL（api 模式用）。
        api_model: API 模型名（api 模式用）。

    Returns:
        ConnectivityResult: ok=True 时 models 含可用模型列表（ollama 模式）。
    """
    try:
        if backend == "ollama":
            url = (ollama_url or "http://localhost:11434").rstrip("/")
            cfg = load_config()
            with OllamaTranslator(
                ollama_url=url, health_check_timeout=cfg.http_timeout
            ) as translator:
                models = translator.list_models()
            return ConnectivityResult(ok=True, models=models)

        # OpenAI 兼容 API
        key = api_key or ""
        if not key:
            return ConnectivityResult(ok=False, error="API Key 未配置")
        base_url = api_base_url or ""
        if not base_url:
            return ConnectivityResult(ok=False, error="Base URL 未配置")

        vl_ocr = OpenAICompatibleVLOCR(
            api_key=key,
            api_base_url=base_url,
            api_model=api_model or "",
        )
        try:
            ok = vl_ocr.health_check()
        finally:
            vl_ocr.close()

        if ok:
            return ConnectivityResult(ok=True)
        return ConnectivityResult(
            ok=False, error="VL API 连接测试失败，请检查 Key、Base URL"
        )
    except (httpx.HTTPError, OCRError, ConfigError) as e:
        return ConnectivityResult(ok=False, error=f"{type(e).__name__}: {e}")