"""配置 CRUD 与根目录管理 API。

2.3.15 L3：自 config.py 拆分，存放配置读写、根目录管理、翻译后端配置、
导出命名配置等端点。

提供：
- GET  /api/root：查询当前项目根目录
- POST /api/root：切换项目根目录
- GET  /api/roots：列出所有挂载根目录
- POST /api/roots：新增根目录并设为 active
- DELETE /api/roots/{path}：移除根目录，可选清缓存
- POST /api/roots/{path}/activate：激活某个根目录
- GET  /api/config：读取完整应用配置
- GET  /api/config/defaults：返回预设默认值
- PATCH /api/config：增量更新应用配置
- GET  /api/config/translation-backend：翻译后端配置子集
- POST /api/config/translation-backend：保存翻译后端配置子集
- GET  /api/config/export：读取导出命名配置
- PUT  /api/config/export：更新导出命名配置
"""
from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from ...config import (
    BACKEND_OPTIONS,
    OPTIMIZER_OPTIONS,
    AppConfig,
    load_config,
    save_config,
)
from ...pipeline.utils import discover_leaf_folders
from ..schemas import (
    ConfigResponse,
    ConfigUpdate,
    ExportConfig,
    ExportConfigUpdate,
    RootCreateRequest,
    RootEntry,
    RootListResponse,
    RootResponse,
    RootUpdate,
    TranslationBackendConfig,
    TranslationBackendConfigUpdate,
)
from ._shared import _normalize_path_for_wsl

router = APIRouter()

# API 字段名 → AppConfig 字段名映射
# 多数字段同名，仅 model ↔ ollama_model 需显式映射
_FIELD_MAP: dict[str, str] = {
    "model": "ollama_model",
}

# V2.3.0：VL OCR 后端可选值
_VL_BACKEND_OPTIONS = {"ollama", "api"}

# ---- L1-6：表驱动 ConfigResponse 构建 ----
#
# _CONFIG_RESPONSE_FIELDS: (api_field_name, appconfig_field_name, transform_fn)
# transform_fn 接收 cfg 的字段值，返回 api 字段值；None 表示直接透传。
# 派生字段（embed_stroke_enabled）在 _config_to_response 中单独处理。
# 新增配置项时在此表中添加一行即可，无需再改 _config_to_response 函数体。

_CONFIG_RESPONSE_FIELDS: list[tuple[str, str, Callable[[Any], Any] | None]] = [
    ("ollama_url", "ollama_url", None),
    ("model", "ollama_model", None),
    ("context_size", "context_size", None),
    ("font_path", "font_path", lambda v: v or None),
    ("models_dir", "models_dir", lambda v: v or None),
    ("inpainter_name", "inpainter_name", None),
    ("inpainter_device", "inpainter_device", None),
    ("output_format", "output_format", None),
    ("orientation_override", "orientation_override", None),
    ("solid_fill_corner_trim_ratio", "solid_fill_corner_trim_ratio", None),
    ("solid_fill_ring_ratio", "solid_fill_ring_ratio", None),
    ("fill_expand_ratio", "fill_expand_ratio", None),
    ("grid_fill_period", "grid_fill_period", None),
    ("grid_fill_interval_ratio", "grid_fill_interval_ratio", None),
    ("sd_num_steps", "sd_num_steps", None),
    ("sd_guidance_scale", "sd_guidance_scale", None),
    ("sd_prompt", "sd_prompt", None),
    ("sd_negative_prompt", "sd_negative_prompt", None),
    ("dialogue_inpainter", "dialogue_inpainter", None),
    ("sfx_inpainter", "sfx_inpainter", None),
    ("text_type_override", "text_type_override", None),
    ("sd_denoise", "sd_denoise", None),
    ("sd_mask_dilate_mode", "sd_mask_dilate_mode", None),
    ("sd_mask_dilate_ratio", "sd_mask_dilate_ratio", None),
    ("sd_mask_dilate_px", "sd_mask_dilate_px", None),
    ("sd_color_block_detect", "sd_color_block_detect", None),
    ("sd_color_block_guidances", "sd_color_block_guidances", None),
    ("sd_color_block_denoises", "sd_color_block_denoises", None),
    ("sd_color_block_grad_threshold", "sd_color_block_grad_threshold", None),
    ("sd_color_block_area_ratio", "sd_color_block_area_ratio", None),
    ("sd_color_block_min_side", "sd_color_block_min_side", None),
    # V2.6：ComfyUI 工作流修复后端
    ("comfy_base_url", "comfy_base_url", None),
    ("comfy_workflow_path", "comfy_workflow_path", None),
    ("comfy_prompt", "comfy_prompt", None),
    ("comfy_timeout", "comfy_timeout", None),
    ("comfy_context_ratio", "comfy_context_ratio", None),
    ("comfy_max_side", "comfy_max_side", None),
    ("comfy_steps", "comfy_steps", None),
    ("comfy_cfg", "comfy_cfg", None),
    ("comfy_denoise", "comfy_denoise", None),
    ("comfy_seed", "comfy_seed", None),
    ("comfy_image_node", "comfy_image_node", None),
    ("comfy_mask_node", "comfy_mask_node", None),
    ("comfy_prompt_node", "comfy_prompt_node", None),
    ("comfy_seed_node", "comfy_seed_node", None),
    ("keep_clean_image", "keep_clean_image", None),
    ("export_prefix", "export_prefix", None),
    ("export_suffix", "export_suffix", None),
    ("translator_backend", "translator_backend", None),
    ("api_key", "api_key", None),
    ("api_base_url", "api_base_url", None),
    ("api_model", "api_model", None),
    ("ocr_use_mask", "ocr_use_mask", None),
    ("ocr_mask_dilate", "ocr_mask_dilate", None),
    ("paddle_device", "paddle_device", None),
    ("translation_think_mode", "translation_think_mode", None),
    ("translation_timeout", "translation_timeout", None),
    ("ocr_backend", "ocr_backend", None),
    ("enable_skew_detection", "enable_skew_detection", None),
    ("skew_angle_threshold", "skew_angle_threshold", None),
    ("bbox_contain_threshold", "bbox_contain_threshold", None),
    ("bbox_min_side_ratio", "bbox_min_side_ratio", None),
    ("vl_expand_ratio", "vl_expand_ratio", None),
    ("qwen_vl_model", "qwen_vl_model", None),
    ("vl_backend", "vl_backend", None),
    ("vl_ollama_url", "vl_ollama_url", None),
    ("vl_api_key", "vl_api_key", None),
    ("vl_api_base_url", "vl_api_base_url", None),
    ("vl_api_model", "vl_api_model", None),
    ("summary_budget_ratio", "summary_budget_ratio", None),
    ("summary_budget_min", "summary_budget_min", None),
    ("summary_budget_max", "summary_budget_max", None),
    ("chunk_strategy", "chunk_strategy", None),
    ("enable_adaptive_token_counting", "enable_adaptive_token_counting", None),
    ("lama_large_image_threshold", "lama_large_image_threshold", None),
    ("lama_bbox_side_threshold", "lama_bbox_side_threshold", None),
    ("lama_bbox_merge_threshold", "lama_bbox_merge_threshold", None),
    ("lama_bbox_sum_threshold", "lama_bbox_sum_threshold", None),
    ("topaz_exe_path", "topaz_exe_path", None),
    ("llm_system_prompt", "llm_system_prompt", None),
    ("llm_user_prompt_template", "llm_user_prompt_template", None),
    ("llm_temperature", "llm_temperature", None),
    ("llm_top_p", "llm_top_p", None),
    ("llm_top_k", "llm_top_k", None),
    ("llm_repeat_penalty", "llm_repeat_penalty", None),
    ("llm_seed", "llm_seed", None),
    ("llm_summary_system_prompt", "llm_summary_system_prompt", None),
    ("llm_summary_temperature", "llm_summary_temperature", None),
    ("vl_recognize_prompt", "vl_recognize_prompt", None),
    ("vl_temperature", "vl_temperature", None),
    ("vl_num_predict", "vl_num_predict", None),
    ("vl_repeat_penalty", "vl_repeat_penalty", None),
    ("task_max_workers", "task_max_workers", None),
    ("optimizer", "optimizer", None),
    ("optimizer_tools_dir", "optimizer_tools_dir", None),
    ("jpeg_quality", "jpeg_quality", None),
    ("webp_quality", "webp_quality", None),
    ("png_lossy_quality", "png_lossy_quality", None),
]


def _config_to_response(cfg) -> ConfigResponse:
    """将 AppConfig 转换为 ConfigResponse。

    表驱动循环：从 _CONFIG_RESPONSE_FIELDS 读取 (api字段, cfg字段, 转换函数)，
    新增配置项只需在表里加一行，无需修改函数体。
    font_path 在上表中通过 lambda v: v or None 转换为 None（空串表示内置字体）。
    embed_stroke_enabled 是派生字段，由 cfg.embed_stroke_width > 0 计算得出。
    """
    kwargs: dict[str, Any] = {}
    for api_field, cfg_field, transform in _CONFIG_RESPONSE_FIELDS:
        val = getattr(cfg, cfg_field)
        if transform:
            val = transform(val)
        kwargs[api_field] = val
    # 派生字段：前端白边开关 = embed_stroke_width > 0
    kwargs["embed_stroke_enabled"] = cfg.embed_stroke_width > 0
    return ConfigResponse(**kwargs)


# ---- 根目录管理 ----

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
    """切换项目根目录并持久化到用户配置。"""
    normalized = _normalize_path_for_wsl(payload.path)
    path = Path(normalized).resolve()
    if not path.exists() or not path.is_dir():
        raise HTTPException(status_code=400, detail="路径不存在或不是目录")

    request.app.state.root = path

    cfg = load_config()
    cfg.web_root = str(path)
    save_config(cfg, target="user")

    return RootResponse(root=str(path), configured=True)


# ---- 多根目录 CRUD ----

def _norm_path(p: str | Path) -> str:
    """规范化路径用于比较：resolve + normcase。"""
    return os.path.normcase(str(Path(p).resolve()))


def _build_roots_response(
    web_roots: list[str],
    active: str,
    request: Request,
) -> RootListResponse:
    """根据 AppConfig 的 web_roots / web_root 构造列表响应。"""
    active_norm = _norm_path(active) if active else ""
    entries: list[RootEntry] = []
    for raw in web_roots:
        path = Path(raw)
        if path.is_dir():
            configured = True
            try:
                leaf_count = len(discover_leaf_folders(path))
            except (OSError, PermissionError):
                leaf_count = 0
        else:
            configured = False
            leaf_count = 0
        entries.append(
            RootEntry(
                path=raw,
                configured=configured,
                leaf_count=leaf_count,
                is_active=bool(active_norm) and _norm_path(raw) == active_norm,
            )
        )
    return RootListResponse(roots=entries, active=active or None)


def _persist_roots(
    cfg,
    request: Request,
) -> None:
    """持久化 cfg 到 user 级配置并同步 app.state.root。"""
    save_config(cfg, target="user")
    if cfg.web_root:
        request.app.state.root = Path(cfg.web_root)
    else:
        request.app.state.root = None


@router.get("/roots", response_model=RootListResponse)
def list_roots(request: Request) -> RootListResponse:
    """列出所有挂载的根目录及叶子数量。"""
    cfg = load_config()
    return _build_roots_response(cfg.web_roots, cfg.web_root, request)


@router.post("/roots", response_model=RootListResponse)
def add_root(
    payload: RootCreateRequest,
    request: Request,
) -> RootListResponse:
    """新增根目录并设为 active。"""
    normalized = _normalize_path_for_wsl(payload.path)
    path = Path(normalized).resolve()
    if not path.exists() or not path.is_dir():
        raise HTTPException(status_code=400, detail="路径不存在或不是目录")

    cfg = load_config()
    path_str = str(path)
    path_norm = _norm_path(path)

    cfg.web_roots = [r for r in cfg.web_roots if _norm_path(r) != path_norm]
    cfg.web_roots.insert(0, path_str)
    cfg.web_roots = cfg.web_roots[:cfg.max_web_roots]
    cfg.web_root = path_str

    _persist_roots(cfg, request)
    return _build_roots_response(cfg.web_roots, cfg.web_root, request)


@router.delete("/roots/{path:path}", response_model=RootListResponse)
def delete_root(
    path: str,
    request: Request,
    clear_cache: bool = False,
) -> RootListResponse:
    """移除根目录，可选清缓存。"""
    target_norm = _norm_path(path)
    cfg = load_config()

    matched_raw: str | None = None
    for raw in cfg.web_roots:
        if _norm_path(raw) == target_norm:
            matched_raw = raw
            break
    if matched_raw is None:
        raise HTTPException(status_code=404, detail="根目录不在列表中")

    if clear_cache:
        root_path = Path(matched_raw)
        if root_path.is_dir():
            for cache_dir in root_path.rglob(".manga_translator"):
                if cache_dir.is_dir():
                    shutil.rmtree(cache_dir, ignore_errors=False)

    cfg.web_roots = [r for r in cfg.web_roots if r != matched_raw]

    if cfg.web_root and _norm_path(cfg.web_root) == target_norm:
        if cfg.web_roots:
            cfg.web_root = cfg.web_roots[0]
        else:
            cfg.web_root = ""

    _persist_roots(cfg, request)
    return _build_roots_response(cfg.web_roots, cfg.web_root, request)


@router.post("/roots/{path:path}/activate", response_model=RootListResponse)
def activate_root(path: str, request: Request) -> RootListResponse:
    """激活某个根目录（移到首位并设为 active）。"""
    target_norm = _norm_path(path)
    cfg = load_config()

    matched_raw: str | None = None
    for raw in cfg.web_roots:
        if _norm_path(raw) == target_norm:
            matched_raw = raw
            break
    if matched_raw is None:
        raise HTTPException(status_code=404, detail="根目录不在列表中")

    cfg.web_roots = [r for r in cfg.web_roots if r != matched_raw]
    cfg.web_roots.insert(0, matched_raw)
    cfg.web_root = matched_raw

    _persist_roots(cfg, request)
    return _build_roots_response(cfg.web_roots, cfg.web_root, request)


# ---- 配置读写 ----


@router.get("/config", response_model=ConfigResponse)
def get_config() -> ConfigResponse:
    """返回完整应用配置。"""
    cfg = load_config()
    return _config_to_response(cfg)


@router.get("/config/defaults", response_model=ConfigResponse)
def get_config_defaults() -> ConfigResponse:
    """返回 LLM 和 VL 预设的默认值。"""
    default_cfg = AppConfig()
    return _config_to_response(default_cfg)


@router.patch("/config", response_model=ConfigResponse)
def update_config(payload: ConfigUpdate) -> ConfigResponse:
    """增量更新应用配置。"""
    cfg = load_config()
    data = payload.model_dump(exclude_unset=True)

    # 校验 translator_backend 合法性
    if "translator_backend" in data and data["translator_backend"] not in BACKEND_OPTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的翻译后端: {data['translator_backend']}",
        )

    # 校验 vl_backend 合法性
    if "vl_backend" in data and data["vl_backend"] not in _VL_BACKEND_OPTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的 VL 后端: {data['vl_backend']}，可选: {list(_VL_BACKEND_OPTIONS)}",
        )

    # 校验 optimizer 合法性
    if "optimizer" in data and data["optimizer"] not in OPTIMIZER_OPTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的优化模式: {data['optimizer']}，可选: {list(OPTIMIZER_OPTIONS)}",
        )

    # 校验 jpeg_quality / webp_quality 范围
    if "jpeg_quality" in data:
        jpeg_q = data["jpeg_quality"]
        if not (1 <= jpeg_q <= 100):
            raise HTTPException(
                status_code=400,
                detail=f"jpeg_quality 必须在 [1, 100] 之间，当前: {jpeg_q}",
            )
    if "webp_quality" in data:
        webp_q = data["webp_quality"]
        if not (1 <= webp_q <= 100):
            raise HTTPException(
                status_code=400,
                detail=f"webp_quality 必须在 [1, 100] 之间，当前: {webp_q}",
            )

    # 校验摘要预算参数
    if "summary_budget_ratio" in data:
        ratio = data["summary_budget_ratio"]
        if not (0.01 <= ratio <= 0.20):
            raise HTTPException(
                status_code=400,
                detail=f"summary_budget_ratio 必须在 [0.01, 0.20] 之间，当前: {ratio}",
            )
    if "summary_budget_min" in data:
        sb_min = data["summary_budget_min"]
        if not (100 <= sb_min <= 2000):
            raise HTTPException(
                status_code=400,
                detail=f"summary_budget_min 必须在 [100, 2000] 之间，当前: {sb_min}",
            )
    if "summary_budget_max" in data:
        sb_max = data["summary_budget_max"]
        if not (200 <= sb_max <= 4000):
            raise HTTPException(
                status_code=400,
                detail=f"summary_budget_max 必须在 [200, 4000] 之间，当前: {sb_max}",
            )
    effective_min = data.get("summary_budget_min", cfg.summary_budget_min)
    effective_max = data.get("summary_budget_max", cfg.summary_budget_max)
    if effective_min > effective_max:
        raise HTTPException(
            status_code=400,
            detail=(
                f"summary_budget_min({effective_min}) 不能大于 "
                f"summary_budget_max({effective_max})"
            ),
        )

    # 校验 chunk_strategy
    if "chunk_strategy" in data:
        strategy = data["chunk_strategy"]
        if strategy not in ("by_image", "by_block"):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"chunk_strategy 必须是 'by_image' 或 'by_block'，当前: {strategy}"
                ),
            )

    # embed_stroke_enabled 是虚拟字段，映射到 embed_stroke_width
    if "embed_stroke_enabled" in data:
        if data.pop("embed_stroke_enabled"):
            cfg.embed_stroke_width = 2
        else:
            cfg.embed_stroke_width = 0

    # 校验 task_max_workers 范围
    if "task_max_workers" in data:
        workers = data["task_max_workers"]
        if not (1 <= workers <= 3):
            raise HTTPException(
                status_code=400,
                detail=f"task_max_workers 必须在 [1, 3] 之间，当前: {workers}",
            )

    # 校验倾斜角度阈值范围
    if "skew_angle_threshold" in data:
        try:
            v = float(data["skew_angle_threshold"])
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=400,
                detail="skew_angle_threshold 必须是数字",
            )
        if not (0.0 <= v <= 45.0):
            raise HTTPException(
                status_code=400,
                detail=f"skew_angle_threshold 超出范围 [0.0, 45.0]: {v}",
            )

    # 校验 text_type_override 白名单
    if "text_type_override" in data and data["text_type_override"] not in ("auto", "dialogue", "sfx"):
        raise HTTPException(
            status_code=400,
            detail=(
                f"text_type_override 必须是 'auto' / 'dialogue' / 'sfx'，"
                f"当前: {data['text_type_override']}"
            ),
        )

    # 校验 sd_denoise 范围
    if "sd_denoise" in data:
        denoise = data["sd_denoise"]
        if not (0.1 <= denoise <= 2.0):
            raise HTTPException(
                status_code=400,
                detail=f"sd_denoise 必须在 [0.1, 2.0] 之间，当前: {denoise}",
            )

    for api_field, value in data.items():
        cfg_field = _FIELD_MAP.get(api_field, api_field)
        if hasattr(cfg, cfg_field):
            setattr(cfg, cfg_field, value)
    cfg.__post_init__()
    save_config(cfg, target="user")

    # V2.6：修复后端参数变更后必须清空单例缓存，否则旧实例（含旧的 ComfyUI 地址/
    # 工作流路径/节点绑定）会一直被 get_inpainter 复用，设置页改了也不生效。
    _inpainter_fields = {
        "inpainter_name", "inpainter_device", "dialogue_inpainter", "sfx_inpainter",
        "solid_fill_corner_trim_ratio", "solid_fill_ring_ratio",
        "grid_fill_period", "grid_fill_interval_ratio",
        "lama_large_image_threshold", "lama_bbox_side_threshold",
        "lama_bbox_merge_threshold", "lama_bbox_sum_threshold", "topaz_exe_path",
        "sd_num_steps", "sd_guidance_scale", "sd_prompt", "sd_negative_prompt",
        "sd_denoise", "sd_mask_dilate_mode", "sd_mask_dilate_ratio", "sd_mask_dilate_px",
        "sd_color_block_detect", "sd_color_block_guidances", "sd_color_block_denoises",
        "sd_color_block_grad_threshold", "sd_color_block_area_ratio",
        "sd_color_block_min_side",
        "comfy_base_url", "comfy_workflow_path", "comfy_prompt", "comfy_timeout",
        "comfy_context_ratio", "comfy_max_side", "comfy_steps", "comfy_cfg",
        "comfy_denoise", "comfy_seed",
        "comfy_image_node", "comfy_mask_node", "comfy_prompt_node", "comfy_seed_node",
    }
    if _inpainter_fields & set(data):
        from ...infrastructure.inpainter.factory import clear_inpainter_cache

        clear_inpainter_cache()

    response = _config_to_response(load_config())

    # 保存 cuda 配置时预检 CUDA 可用性
    if data.get("inpainter_device") == "cuda":
        try:
            import onnxruntime as ort

            providers = ort.get_available_providers()
            if "CUDAExecutionProvider" not in providers:
                response.warning = (
                    f"已保存 cuda 配置，但当前 Python 未检测到 CUDA 支持。\n"
                    f"Python: {sys.executable}\n"
                    f"onnxruntime {ort.__version__} providers: {providers}\n"
                    f"可能原因：Web 服务使用的 Python 与安装 onnxruntime-gpu 的环境不一致，"
                    f"或未安装 CUDA Toolkit。\n"
                    f"请用同一 Python 执行 pip install onnxruntime-gpu，并重启 Web 服务。"
                )
        except ImportError:
            response.warning = (
                f"未安装 onnxruntime，无法预检 CUDA 可用性。\n"
                f"Python: {sys.executable}"
            )

    return response


# ---- 翻译后端配置 ----


@router.get("/config/translation-backend", response_model=TranslationBackendConfig)
def get_translation_backend_config() -> TranslationBackendConfig:
    """返回当前翻译后端配置子集。"""
    cfg = load_config()
    return TranslationBackendConfig(
        translator_backend=cfg.translator_backend,
        ollama_url=cfg.ollama_url,
        model=cfg.ollama_model,
        api_key=cfg.api_key,
        api_base_url=cfg.api_base_url,
        api_model=cfg.api_model,
    )


@router.post("/config/translation-backend", response_model=TranslationBackendConfig)
def update_translation_backend_config(
    payload: TranslationBackendConfigUpdate,
) -> TranslationBackendConfig:
    """保存翻译后端配置子集。"""
    cfg = load_config()
    data = payload.model_dump(exclude_unset=True)

    if "translator_backend" in data and data["translator_backend"] not in BACKEND_OPTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的翻译后端: {data['translator_backend']}",
        )

    field_map = {"model": "ollama_model"}
    for api_field, value in data.items():
        cfg_field = field_map.get(api_field, api_field)
        if hasattr(cfg, cfg_field):
            setattr(cfg, cfg_field, value)
    save_config(cfg, target="user")

    return get_translation_backend_config()


# ---- 导出命名配置 ----


@router.get("/config/export", response_model=ExportConfig)
def get_export_config() -> ExportConfig:
    """返回当前导出命名配置（两字段子集）。"""
    cfg = load_config()
    return ExportConfig(
        prefix=cfg.export_prefix,
        suffix=cfg.export_suffix,
    )


@router.put("/config/export", response_model=ExportConfig)
def update_export_config(payload: ExportConfigUpdate) -> ExportConfig:
    """增量更新导出命名配置并持久化到用户级配置。"""
    cfg = load_config()
    if payload.prefix is not None:
        cfg.export_prefix = payload.prefix
    if payload.suffix is not None:
        cfg.export_suffix = payload.suffix
    save_config(cfg, target="user")
    return ExportConfig(
        prefix=cfg.export_prefix,
        suffix=cfg.export_suffix,
    )