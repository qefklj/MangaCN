"""配置管理 API（Task 2：root 切换 + 配置读写 + 连通性测试）。

提供：
- GET  /api/root：查询当前项目根目录
- POST /api/root：切换项目根目录（同时持久化到用户配置）
- GET  /api/config：读取完整应用配置
- PATCH /api/config：增量更新应用配置
- POST /api/config/test-ollama：测试 Ollama 服务连通性并返回模型列表
- POST /api/config/test-font：测试字体文件可加载性

字段映射（API 字段名 ↔ AppConfig 字段名）：
    ollama_url ↔ ollama_url
    model ↔ ollama_model  （注意：API 与 AppConfig 字段名不一致）
    context_size ↔ context_size
    font_path ↔ font_path
    models_dir ↔ models_dir
    inpainter_name ↔ inpainter_name
    inpainter_device ↔ inpainter_device
    output_format ↔ output_format
    orientation_override ↔ orientation_override
"""
from __future__ import annotations

from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException, Request
from PIL import ImageFont

from ...config import load_config, save_config
from ..schemas import (
    ConfigResponse,
    ConfigUpdate,
    FontTestRequest,
    FontTestResponse,
    OllamaTestRequest,
    OllamaTestResponse,
    RootResponse,
    RootUpdate,
)

router = APIRouter(prefix="/api", tags=["config"])

# API 字段名 → AppConfig 字段名映射
# 多数字段同名，仅 model ↔ ollama_model 需显式映射
_FIELD_MAP: dict[str, str] = {
    "model": "ollama_model",
}


def _config_to_response(cfg) -> ConfigResponse:
    """将 AppConfig 转换为 ConfigResponse。

    font_path 在 AppConfig 中为空字符串表示「使用内置字体」，
    API 层统一转为 None 让前端可识别为「未指定」。
    """
    return ConfigResponse(
        ollama_url=cfg.ollama_url,
        model=cfg.ollama_model,
        context_size=cfg.context_size,
        font_path=cfg.font_path or None,
        models_dir=cfg.models_dir or None,
        inpainter_name=cfg.inpainter_name,
        inpainter_device=cfg.inpainter_device,
        output_format=cfg.output_format,
        orientation_override=cfg.orientation_override,
    )


@router.get("/root", response_model=RootResponse)
def get_root(request: Request) -> RootResponse:
    """返回当前项目根目录。"""
    root = getattr(request.app.state, "root", None)
    return RootResponse(
        root=str(root) if root is not None else None,
        configured=root is not None,
    )


@router.post("/root", response_model=RootResponse)
def set_root(payload: RootUpdate, request: Request) -> RootResponse:
    """切换项目根目录并持久化到用户配置。

    - 路径不存在或不是目录 → 400
    - 同时更新 app.state.root（运行时生效）与 AppConfig.web_root（持久化）
    """
    path = Path(payload.path).resolve()
    if not path.exists() or not path.is_dir():
        raise HTTPException(status_code=400, detail="路径不存在或不是目录")

    request.app.state.root = path

    # 持久化到用户级配置：下次启动 `manga_translator web`（无 --root）时自动恢复
    cfg = load_config()
    cfg.web_root = str(path)
    save_config(cfg, target="user")

    return RootResponse(root=str(path), configured=True)


@router.get("/config", response_model=ConfigResponse)
def get_config() -> ConfigResponse:
    """返回完整应用配置。"""
    cfg = load_config()
    return _config_to_response(cfg)


@router.patch("/config", response_model=ConfigResponse)
def update_config(payload: ConfigUpdate) -> ConfigResponse:
    """增量更新应用配置。

    - 仅更新 payload 中显式提供的字段（exclude_unset=True）
    - 持久化到用户级配置
    - 返回更新后的完整配置
    """
    cfg = load_config()
    data = payload.model_dump(exclude_unset=True)
    for api_field, value in data.items():
        cfg_field = _FIELD_MAP.get(api_field, api_field)
        if hasattr(cfg, cfg_field):
            setattr(cfg, cfg_field, value)
    save_config(cfg, target="user")

    # 重新加载以反映持久化后的真实状态
    return _config_to_response(load_config())


@router.post("/config/test-ollama", response_model=OllamaTestResponse)
def test_ollama(payload: OllamaTestRequest) -> OllamaTestResponse:
    """测试 Ollama 服务连通性。

    调用 {url}/api/tags 接口，成功则返回模型名列表。
    """
    try:
        resp = httpx.get(f"{payload.url}/api/tags", timeout=5.0)
        resp.raise_for_status()
        data = resp.json()
        models = [m.get("name", "") for m in data.get("models", [])]
        return OllamaTestResponse(ok=True, models=models)
    except Exception as e:
        return OllamaTestResponse(ok=False, error=f"{type(e).__name__}: {e}")


@router.post("/config/test-font", response_model=FontTestResponse)
def test_font(payload: FontTestRequest) -> FontTestResponse:
    """测试字体文件可加载性。

    成功时尝试读取 family_name；PIL 旧版本无该属性则 family 为 None。
    """
    font_path = Path(payload.path)
    if not font_path.exists():
        return FontTestResponse(ok=False, error="文件不存在")
    try:
        font = ImageFont.truetype(payload.path, 16)
    except Exception as e:
        return FontTestResponse(ok=False, error=f"{type(e).__name__}: {e}")

    # FreeTypeFont.font.family_name 在新版 PIL 中可用；
    # 旧版无此属性时安全降级为 None
    family = None
    family_attr = getattr(font, "font", None)
    if family_attr is not None:
        family = getattr(family_attr, "family_name", None)
    return FontTestResponse(ok=True, family=family)
