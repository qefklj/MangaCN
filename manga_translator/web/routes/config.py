"""配置管理 API（Task 2：root 切换 + 配置读写 + 连通性测试）。

提供：
- GET  /api/root：查询当前项目根目录
- POST /api/root：切换项目根目录（同时持久化到用户配置）
- GET  /api/roots：列出所有挂载根目录（V1.3 Task 2）
- POST /api/roots：新增根目录并设为 active（V1.3 Task 2）
- DELETE /api/roots/{path}：移除根目录，可选清缓存（V1.3 Task 2）
- POST /api/roots/{path}/activate：激活某个根目录（V1.3 Task 2）
- GET  /api/config：读取完整应用配置
- PATCH /api/config：增量更新应用配置
- POST /api/config/test-ollama：测试 Ollama 服务连通性并返回模型列表
- POST /api/config/test-font：测试字体文件可加载性
- GET  /api/config/cuda-check：检测当前 Python 环境的 CUDA 支持状态（V1.17.6）
- GET  /api/config/export：读取导出命名配置（Task 14）
- PUT  /api/config/export：更新导出命名配置并持久化（Task 14）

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
    keep_clean_image ↔ keep_clean_image  # V1.17.10
    export_prefix ↔ export_prefix        # V1.1
    export_suffix ↔ export_suffix        # V1.1

ExportConfig 独立子资源字段映射（Task 14）：
    prefix ↔ export_prefix
    suffix ↔ export_suffix
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException, Request
from PIL import ImageFont

from ...config import AppConfig, BACKEND_OPTIONS, OPTIMIZER_OPTIONS, load_config, resolve_font_path, save_config
from ...core.api_translator import OpenAICompatibleTranslator
from ._shared import _normalize_path_for_wsl
from ...core.qwen_vl_ocr import OpenAICompatibleVLOCR  # V2.3.0：VL OCR API 模式
from ...core.translator import (
    OllamaTranslator,
    create_translator,
)
from ...exceptions import ConfigError, OCRError, TranslationError
from ...pipeline.utils import discover_leaf_folders
from ..schemas import (
    ConfigResponse,
    ConfigUpdate,
    CudaCheckResponse,
    ExportConfig,
    ExportConfigUpdate,
    FontListResponse,
    FontTestRequest,
    FontTestResponse,
    OllamaModelsResponse,
    OllamaTestRequest,
    OllamaTestResponse,
    RootCreateRequest,
    RootEntry,
    RootListResponse,
    RootResponse,
    RootUpdate,
    TranslationBackendConfig,
    TranslationBackendConfigUpdate,
    TranslationBackendTestRequest,
    TranslationBackendTestResponse,
    VLBackendTestRequest,  # V2.3.0
    VLBackendTestResponse,  # V2.3.0
)

router = APIRouter(prefix="/api", tags=["config"])

# API 字段名 → AppConfig 字段名映射
# 多数字段同名，仅 model ↔ ollama_model 需显式映射
_FIELD_MAP: dict[str, str] = {
    "model": "ollama_model",
}

# V2.3.0：VL OCR 后端可选值
VL_BACKEND_OPTIONS = {"ollama", "api"}

# web_roots 最大长度由 AppConfig.max_web_roots 控制（默认 20），
# add_root 端点在 L251 引用 cfg.max_web_roots 截断尾部。


def _config_to_response(cfg) -> ConfigResponse:
    """将 AppConfig 转换为 ConfigResponse。

    font_path 在 AppConfig 中为空字符串表示「使用内置字体」，
    API 层统一转为 None 让前端可识别为「未指定」。
    V1.1 导出命名三字段直接透传，AppConfig 与 ConfigResponse 同名同类型。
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
        solid_fill_corner_trim_ratio=cfg.solid_fill_corner_trim_ratio,
        solid_fill_ring_ratio=cfg.solid_fill_ring_ratio,
        # V1.18.6：填充扩边比例 + grid_fill 后端配置
        fill_expand_ratio=cfg.fill_expand_ratio,
        grid_fill_period=cfg.grid_fill_period,
        grid_fill_interval_ratio=cfg.grid_fill_interval_ratio,
        keep_clean_image=cfg.keep_clean_image,
        export_prefix=cfg.export_prefix,
        export_suffix=cfg.export_suffix,
        # V1.1.5：多翻译后端配置
        translator_backend=cfg.translator_backend,
        api_key=cfg.api_key,
        api_base_url=cfg.api_base_url,
        api_model=cfg.api_model,
        # V1.19.0：OCR mask 引导 + 翻译思考模式
        ocr_use_mask=cfg.ocr_use_mask,
        ocr_mask_dilate=cfg.ocr_mask_dilate,
        translation_think_mode=cfg.translation_think_mode,
        translation_timeout=cfg.translation_timeout,
        # V1.19.4：OCR 后端选择
        ocr_backend=cfg.ocr_backend,
        # V2.2.2：倾斜文本检测
        enable_skew_detection=cfg.enable_skew_detection,
        skew_angle_threshold=cfg.skew_angle_threshold,
        # V2.0.4.3：bbox 重叠抑制包含阈值
        bbox_contain_threshold=cfg.bbox_contain_threshold,
        # V2.0.4.3：VL/PaddleOCR 后端 bbox 扩边比例
        vl_expand_ratio=cfg.vl_expand_ratio,
        # V2.0.4.4：Qwen3-VL OCR 后端使用的 Ollama 模型名
        qwen_vl_model=cfg.qwen_vl_model,
        # V2.3.0：VL OCR 后端双模式配置
        vl_backend=cfg.vl_backend,
        vl_ollama_url=cfg.vl_ollama_url,
        vl_api_key=cfg.vl_api_key,
        vl_api_base_url=cfg.vl_api_base_url,
        vl_api_model=cfg.vl_api_model,
        # V1.19.2：摘要预算可调参数
        summary_budget_ratio=cfg.summary_budget_ratio,
        summary_budget_min=cfg.summary_budget_min,
        summary_budget_max=cfg.summary_budget_max,
        # V1.19.2：分块策略
        chunk_strategy=cfg.chunk_strategy,
        # V1.19.2：自适应 token 计数
        enable_adaptive_token_counting=cfg.enable_adaptive_token_counting,
        # V1.19.1：LaMa 大图分块参数
        lama_large_image_threshold=cfg.lama_large_image_threshold,
        lama_bbox_side_threshold=cfg.lama_bbox_side_threshold,
        lama_bbox_merge_threshold=cfg.lama_bbox_merge_threshold,
        lama_bbox_sum_threshold=cfg.lama_bbox_sum_threshold,
        topaz_exe_path=cfg.topaz_exe_path,
        # V2.1.0：LLM 翻译预设参数
        llm_system_prompt=cfg.llm_system_prompt,
        llm_user_prompt_template=cfg.llm_user_prompt_template,
        llm_temperature=cfg.llm_temperature,
        llm_top_p=cfg.llm_top_p,
        llm_top_k=cfg.llm_top_k,
        llm_repeat_penalty=cfg.llm_repeat_penalty,
        llm_seed=cfg.llm_seed,
        # V2.1.0：LLM 摘要预设参数
        llm_summary_system_prompt=cfg.llm_summary_system_prompt,
        llm_summary_temperature=cfg.llm_summary_temperature,
        # V2.1.0：VL OCR 预设参数
        vl_recognize_prompt=cfg.vl_recognize_prompt,
        vl_temperature=cfg.vl_temperature,
        vl_num_predict=cfg.vl_num_predict,
        vl_repeat_penalty=cfg.vl_repeat_penalty,
        # V2.1.2：字体白边开关
        embed_stroke_enabled=cfg.embed_stroke_width > 0,
        # V2.1.4：批量执行项目并发数
        task_max_workers=cfg.task_max_workers,
        # V2.3.5：SD inpainting 后端配置
        sd_num_steps=cfg.sd_num_steps,
        sd_guidance_scale=cfg.sd_guidance_scale,
        sd_prompt=cfg.sd_prompt,
        # V2.3.6：文字类型双后端路由 + SD denoise
        dialogue_inpainter=cfg.dialogue_inpainter,
        sfx_inpainter=cfg.sfx_inpainter,
        text_type_override=cfg.text_type_override,
        sd_denoise=cfg.sd_denoise,
        # V2.3.8.6：SD 蒙版膨胀系数（推理蒙版与贴回蒙版统一使用）
        sd_mask_dilate_mode=cfg.sd_mask_dilate_mode,
        sd_mask_dilate_ratio=cfg.sd_mask_dilate_ratio,
        sd_mask_dilate_px=cfg.sd_mask_dilate_px,
        # V2.3.9：SD 修复色块检测与重修复
        sd_color_block_detect=cfg.sd_color_block_detect,
        sd_color_block_guidances=cfg.sd_color_block_guidances,
        sd_color_block_denoises=cfg.sd_color_block_denoises,
        sd_color_block_grad_threshold=cfg.sd_color_block_grad_threshold,
        sd_color_block_area_ratio=cfg.sd_color_block_area_ratio,
        sd_color_block_min_side=cfg.sd_color_block_min_side,
        # V2.1.13：图像优化器配置透传
        optimizer=cfg.optimizer,
        optimizer_tools_dir=cfg.optimizer_tools_dir,
        jpeg_quality=cfg.jpeg_quality,
        webp_quality=cfg.webp_quality,
        png_lossy_quality=cfg.png_lossy_quality,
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
    - V2.0.1：自动把 Windows 路径转为 WSL 路径
    """
    normalized = _normalize_path_for_wsl(payload.path)
    path = Path(normalized).resolve()
    if not path.exists() or not path.is_dir():
        raise HTTPException(status_code=400, detail="路径不存在或不是目录")

    request.app.state.root = path

    # 持久化到用户级配置：下次启动 `manga_translator web`（无 --root）时自动恢复
    cfg = load_config()
    cfg.web_root = str(path)
    save_config(cfg, target="user")

    return RootResponse(root=str(path), configured=True)


# ---- V1.3 Task 2：多根目录 CRUD（/api/roots）----
#
# 与 /api/root（单数）并存：
# - /api/root 保留向后兼容，仅管理 active root（web_root）
# - /api/roots 管理 web_roots 列表（多根挂载），并自动同步 active root
# 路径比较统一用 os.path.normcase(Path.resolve(...)) 处理 Windows 大小写与
# 相对/绝对路径差异，避免同一目录因大小写或分隔符不同被识别为两个条目。


def _norm_path(p: str | Path) -> str:
    """规范化路径用于比较：resolve + normcase。

    resolve() 解析符号链接与相对路径，normcase 处理 Windows 盘符大小写
    （C:\\ 与 c:\\ 视为同一路径），保证后续列表去重与 active 匹配稳定。
    """
    return os.path.normcase(str(Path(p).resolve()))


def _build_roots_response(
    web_roots: list[str],
    active: str,
    request: Request,
) -> RootListResponse:
    """根据 AppConfig 的 web_roots / web_root 构造列表响应。

    - 不存在的路径仍列出（让用户能删除），但 configured=False 且 leaf_count=0
    - active 为空字符串时响应 active=None，前端据此提示未选择根目录
    - 文件系统扫描可能耗时，由 FastAPI 同步路由 def 自动调度到线程池执行
    """
    active_norm = _norm_path(active) if active else ""
    entries: list[RootEntry] = []
    for raw in web_roots:
        path = Path(raw)
        # 路径存在且是目录才扫描叶子；否则 configured=False 且 leaf_count=0
        if path.is_dir():
            configured = True
            try:
                leaf_count = len(discover_leaf_folders(path))
            except (OSError, PermissionError):
                # 扫描过程中目录可能被删除或无权限，按 0 处理而非中断整列表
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
    """持久化 cfg 到 user 级配置并同步 app.state.root。

    集中此逻辑避免每个端点重复写「保存 + 同步运行时」两步：
    - save_config 写入 ~/.manga_translator/config.toml
    - app.state.root 跟随 cfg.web_root：空字符串 → None（独立运行模式）
    """
    save_config(cfg, target="user")
    if cfg.web_root:
        request.app.state.root = Path(cfg.web_root)
    else:
        request.app.state.root = None


@router.get("/roots", response_model=RootListResponse)
def list_roots(request: Request) -> RootListResponse:
    """列出所有挂载的根目录及叶子数量。

    实时扫描每个根目录计算 leaf_count；不存在的根目录仍列出但 configured=False。
    """
    cfg = load_config()
    return _build_roots_response(cfg.web_roots, cfg.web_root, request)


@router.post("/roots", response_model=RootListResponse)
def add_root(
    payload: RootCreateRequest,
    request: Request,
) -> RootListResponse:
    """新增根目录并设为 active。

    - 路径不存在或不是目录 → 400
    - 加入 web_roots 首位（去重：若已存在先移除）
    - 同步 web_root 为该路径
    - 限长 20 项，超出截断尾部
    - 更新 app.state.root
    - V2.0.1：自动把 Windows 路径转为 WSL 路径
    """
    normalized = _normalize_path_for_wsl(payload.path)
    path = Path(normalized).resolve()
    if not path.exists() or not path.is_dir():
        raise HTTPException(status_code=400, detail="路径不存在或不是目录")

    cfg = load_config()
    path_str = str(path)
    path_norm = _norm_path(path)

    # 去重：移除已存在的同一目录条目（normcase 处理 Windows 大小写）
    cfg.web_roots = [r for r in cfg.web_roots if _norm_path(r) != path_norm]
    cfg.web_roots.insert(0, path_str)
    # 限长截断尾部，保留最近使用的 20 项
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
    """移除根目录，可选清缓存。

    - path resolve 后与 web_roots 中的项匹配（Windows 大小写不敏感）
    - 不存在 → 404
    - clear_cache=True：递归删除该 root 下所有 .manga_translator/ 子目录
      （只删 .manga_translator/，保留原图与 _cn 嵌字图）
    - 若删除的是 active：自动切换到 web_roots[0] 或置空
    - 持久化到 user 级配置并同步 app.state.root
    """
    target_norm = _norm_path(path)
    cfg = load_config()

    # 找到要删除的条目原始字符串（web_roots 中存的是原始路径，可能大小写不同）
    matched_raw: str | None = None
    for raw in cfg.web_roots:
        if _norm_path(raw) == target_norm:
            matched_raw = raw
            break
    if matched_raw is None:
        raise HTTPException(status_code=404, detail="根目录不在列表中")

    # clear_cache：递归遍历该 root，删除所有 .manga_translator/ 子目录
    # 注意只删 .manga_translator/，不删 _cn 嵌字图与原图
    if clear_cache:
        root_path = Path(matched_raw)
        if root_path.is_dir():
            for cache_dir in root_path.rglob(".manga_translator"):
                if cache_dir.is_dir():
                    shutil.rmtree(cache_dir, ignore_errors=False)

    # 从 web_roots 移除
    cfg.web_roots = [r for r in cfg.web_roots if r != matched_raw]

    # 若删除的是 active：自动切换或置空
    if cfg.web_root and _norm_path(cfg.web_root) == target_norm:
        if cfg.web_roots:
            cfg.web_root = cfg.web_roots[0]
        else:
            cfg.web_root = ""

    _persist_roots(cfg, request)
    return _build_roots_response(cfg.web_roots, cfg.web_root, request)


@router.post("/roots/{path:path}/activate", response_model=RootListResponse)
def activate_root(path: str, request: Request) -> RootListResponse:
    """激活某个根目录（移到首位并设为 active）。

    - path 必须在 web_roots 中，否则 404
    - 把 path 移至 web_roots 首位
    - 设为 web_root
    - 持久化到 user 级配置并同步 app.state.root
    """
    target_norm = _norm_path(path)
    cfg = load_config()

    matched_raw: str | None = None
    for raw in cfg.web_roots:
        if _norm_path(raw) == target_norm:
            matched_raw = raw
            break
    if matched_raw is None:
        raise HTTPException(status_code=404, detail="根目录不在列表中")

    # 移到首位：先移除再插入，保留原始路径字符串（用户视角的路径形式）
    cfg.web_roots = [r for r in cfg.web_roots if r != matched_raw]
    cfg.web_roots.insert(0, matched_raw)
    cfg.web_root = matched_raw

    _persist_roots(cfg, request)
    return _build_roots_response(cfg.web_roots, cfg.web_root, request)


@router.get("/config", response_model=ConfigResponse)
def get_config() -> ConfigResponse:
    """返回完整应用配置。"""
    cfg = load_config()
    return _config_to_response(cfg)


@router.get("/config/defaults", response_model=ConfigResponse)
def get_config_defaults() -> ConfigResponse:
    """V2.1.0：返回 LLM 和 VL 预设的默认值。

    前端 LLM/VL 设置页的「重置为默认值」按钮调用此端点，
    获取各个预设参数的出厂默认值，用于局部重置。
    """
    default_cfg = AppConfig()
    return _config_to_response(default_cfg)


@router.patch("/config", response_model=ConfigResponse)
def update_config(payload: ConfigUpdate) -> ConfigResponse:
    """增量更新应用配置。

    - 仅更新 payload 中显式提供的字段（exclude_unset=True）
    - 持久化到用户级配置
    - 返回更新后的完整配置
    """
    cfg = load_config()
    data = payload.model_dump(exclude_unset=True)

    # 校验 translator_backend 合法性
    if "translator_backend" in data and data["translator_backend"] not in BACKEND_OPTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的翻译后端: {data['translator_backend']}",
        )

    # V2.3.0：校验 vl_backend 合法性
    if "vl_backend" in data and data["vl_backend"] not in VL_BACKEND_OPTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的 VL 后端: {data['vl_backend']}，可选: {list(VL_BACKEND_OPTIONS)}",
        )

    # V2.1.13：校验 optimizer 合法性
    if "optimizer" in data and data["optimizer"] not in OPTIMIZER_OPTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的优化模式: {data['optimizer']}，可选: {list(OPTIMIZER_OPTIONS)}",
        )

    # V2.1.13：校验 jpeg_quality / webp_quality 范围（1-100）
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

    # V1.19.2：校验摘要预算参数，超限直接返回 400 不持久化
    # 校验顺序：先各自范围，再 min <= max 关系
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
    # min <= max 关系校验：用 payload 中提供的值覆盖 cfg 中现有值后判断
    # （处理用户同时更新 min 和 max，或只更新其中一个的情况）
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

    # V1.19.2：校验 chunk_strategy，非法值返回 400 不持久化
    if "chunk_strategy" in data:
        strategy = data["chunk_strategy"]
        if strategy not in ("by_image", "by_block"):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"chunk_strategy 必须是 'by_image' 或 'by_block'，当前: {strategy}"
                ),
            )

    # V2.1.2：embed_stroke_enabled 是虚拟字段，映射到 embed_stroke_width
    if "embed_stroke_enabled" in data:
        if data.pop("embed_stroke_enabled"):
            cfg.embed_stroke_width = 2  # 启用白边，默认 2px
        else:
            cfg.embed_stroke_width = 0  # 禁用白边

    # V2.1.4：校验 task_max_workers 范围（1-3）
    if "task_max_workers" in data:
        workers = data["task_max_workers"]
        if not (1 <= workers <= 3):
            raise HTTPException(
                status_code=400,
                detail=f"task_max_workers 必须在 [1, 3] 之间，当前: {workers}",
            )

    # V2.2.2：校验倾斜角度阈值范围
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

    # V2.3.6：校验 text_type_override 白名单
    if "text_type_override" in data:
        if data["text_type_override"] not in ("auto", "dialogue", "sfx"):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"text_type_override 必须是 'auto' / 'dialogue' / 'sfx'，"
                    f"当前: {data['text_type_override']}"
                ),
            )

    # V2.3.7：校验 sd_denoise 范围（0.1-2.0，默认 0.6，>1.0 等同完全重绘）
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
    # V1.19.1：setattr 后重新触发 clamp，确保非法值不会落库
    cfg.__post_init__()
    save_config(cfg, target="user")

    # 重新加载以反映持久化后的真实状态
    response = _config_to_response(load_config())

    # V1.17.5: 保存 cuda 配置时预检 CUDA 可用性
    # V1.17.6: warning 包含 Python 路径与 providers 列表，帮助诊断
    # Web 服务使用的 Python 环境与安装 onnxruntime-gpu 的环境不一致的问题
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


@router.post("/config/test-ollama", response_model=OllamaTestResponse)
def test_ollama(payload: OllamaTestRequest) -> OllamaTestResponse:
    """V1.17：测试 Ollama 服务连通性（简化）。

    只返回 ok 与 message，不返回 models 列表。models 改由
    /config/ollama-models 单独获取，避免测试连接时显示臃肿。

    S2-7：复用 OllamaTranslator.health_check()，消除路由层直接 httpx.get。
    """
    cfg = load_config()
    try:
        with OllamaTranslator(
            ollama_url=payload.url, health_check_timeout=cfg.http_timeout
        ) as translator:
            ok = translator.health_check()
        if ok:
            return OllamaTestResponse(ok=True, message="连接成功")
        return OllamaTestResponse(ok=False, message="连接失败：服务返回非 200")
    except (httpx.HTTPError, OSError) as e:
        return OllamaTestResponse(
            ok=False, message=f"连接失败：{type(e).__name__}: {e}"
        )


@router.get("/config/ollama-models", response_model=OllamaModelsResponse)
def list_ollama_models(url: str) -> OllamaModelsResponse:
    """V1.17：获取 Ollama 可用模型列表（供设置页模型下拉选择器）。

    与 test-ollama 分离：test-ollama 只验证连通性（轻量），
    本端点额外返回 models 列表（供下拉填充）。

    S2-7：复用 OllamaTranslator.list_models()，消除路由层直接 httpx.get。
    """
    cfg = load_config()
    try:
        with OllamaTranslator(
            ollama_url=url, health_check_timeout=cfg.http_timeout
        ) as translator:
            models = translator.list_models()
        return OllamaModelsResponse(ok=True, models=models)
    except (httpx.HTTPError, OSError) as e:
        return OllamaModelsResponse(ok=False, error=f"{type(e).__name__}: {e}")


# ---- V1.1.5 Task 5：多翻译后端配置 ----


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
    """保存翻译后端配置子集。

    - 仅更新 payload 中显式提供的字段（exclude_unset=True）
    - ``model`` 映射到 AppConfig.ollama_model
    - 持久化到用户级配置
    """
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


@router.post("/config/translation-backend/test", response_model=TranslationBackendTestResponse)
def test_translation_backend(
    payload: TranslationBackendTestRequest,
) -> TranslationBackendTestResponse:
    """测试翻译后端连通性。

    - Ollama：调用 ``/api/tags``，返回模型列表
    - OpenAI 兼容 API：调用 ``GET /v1/models`` 验证 Key 与 Base URL
    """
    backend = payload.backend
    if backend not in BACKEND_OPTIONS:
        return TranslationBackendTestResponse(
            ok=False, error=f"不支持的翻译后端: {backend}"
        )

    try:
        if backend == "ollama":
            url = (payload.ollama_url or "http://localhost:11434").rstrip("/")
            cfg = load_config()
            with OllamaTranslator(
                ollama_url=url, health_check_timeout=cfg.http_timeout
            ) as translator:
                models = translator.list_models()
            return TranslationBackendTestResponse(ok=True, models=models)

        # OpenAI 兼容 API
        api_key = payload.api_key or ""
        if not api_key:
            return TranslationBackendTestResponse(ok=False, error="API Key 未配置")

        with OpenAICompatibleTranslator(
            backend=backend,
            api_key=api_key,
            api_base_url=payload.api_base_url or "",
            api_model=payload.api_model or "",
        ) as translator:
            ok = translator.health_check()

        if ok:
            return TranslationBackendTestResponse(ok=True)
        return TranslationBackendTestResponse(
            ok=False, error="API 连接测试失败，请检查 Key、Base URL 与模型名称"
        )
    except (httpx.HTTPError, TranslationError, ConfigError) as e:
        return TranslationBackendTestResponse(ok=False, error=f"{type(e).__name__}: {e}")


@router.post("/config/vl-backend/test", response_model=VLBackendTestResponse)
def test_vl_backend(payload: VLBackendTestRequest) -> VLBackendTestResponse:
    """V2.3.0：测试 VL OCR 后端连通性。

    - ollama：调用 /api/tags 返回模型列表
    - api：调用 GET /v1/models 验证 Key 与 Base URL
    """
    backend = payload.backend
    if backend not in VL_BACKEND_OPTIONS:
        return VLBackendTestResponse(
            ok=False, error=f"不支持的 VL 后端: {backend}"
        )

    try:
        if backend == "ollama":
            url = (payload.ollama_url or "http://localhost:11434").rstrip("/")
            cfg = load_config()
            with OllamaTranslator(
                ollama_url=url, health_check_timeout=cfg.http_timeout
            ) as translator:
                models = translator.list_models()
            return VLBackendTestResponse(ok=True, models=models)

        # OpenAI 兼容 API
        api_key = payload.api_key or ""
        if not api_key:
            return VLBackendTestResponse(ok=False, error="API Key 未配置")
        api_base_url = payload.api_base_url or ""
        if not api_base_url:
            return VLBackendTestResponse(ok=False, error="Base URL 未配置")

        vl_ocr = OpenAICompatibleVLOCR(
            api_key=api_key,
            api_base_url=api_base_url,
            api_model=payload.api_model or "",
        )
        try:
            ok = vl_ocr.health_check()
        finally:
            vl_ocr.close()

        if ok:
            return VLBackendTestResponse(ok=True)
        return VLBackendTestResponse(
            ok=False, error="VL API 连接测试失败，请检查 Key、Base URL"
        )
    except (httpx.HTTPError, OCRError, ConfigError) as e:
        return VLBackendTestResponse(ok=False, error=f"{type(e).__name__}: {e}")


@router.post("/config/test-font", response_model=FontTestResponse)
def test_font(payload: FontTestRequest) -> FontTestResponse:
    """测试字体文件可加载性。

    成功时尝试读取 family_name；PIL 旧版本无该属性则 family 为 None。
    空路径：走 resolve_font_path() 解析内置/系统字体，与嵌字实际行为一致。
    """
    # V2.0：空路径走字体解析流程，与嵌字实际行为一致，避免 Path("") 解析为 CWD
    if payload.path.strip():
        font_path = Path(payload.path)
        if not font_path.exists():
            return FontTestResponse(ok=False, error="文件不存在")
        resolved = str(font_path)
    else:
        try:
            resolved = str(resolve_font_path())
        except ConfigError as e:
            return FontTestResponse(ok=False, error=str(e))
    try:
        font = ImageFont.truetype(resolved, 16)
    # ImageFont.truetype 可能抛 OSError(文件不可读/不是有效字体)、
    # ValueError(路径无效)；UnidentifiedImageError 是 OSError 子类已覆盖
    except (OSError, ValueError) as e:
        return FontTestResponse(ok=False, error=f"{type(e).__name__}: {e}")

    # FreeTypeFont.font.family_name 在新版 PIL 中可用；
    # 旧版无此属性时安全降级为 None
    family = None
    family_attr = getattr(font, "font", None)
    if family_attr is not None:
        family = getattr(family_attr, "family_name", None)
    return FontTestResponse(ok=True, family=family)


@router.get("/config/fonts", response_model=FontListResponse)
def list_fonts() -> FontListResponse:
    """V2.1.2：返回 .models/fonts/ 目录下的可用字体列表。

    扫描模型缓存目录下的 fonts/ 子目录，列出所有字体文件供前端下拉选择。
    同时返回当前默认字体名（内置字体文件名）和中文显示名映射。
    """
    cfg = load_config()
    fonts_dir = cfg.effective_models_dir() / "fonts"
    if not fonts_dir.is_dir():
        return FontListResponse(fonts=[], default="")

    from ...config import DEFAULT_FONT_NAME

    _FONT_DISPLAY_NAMES: dict[str, str] = {
        "NotoSansCJKsc-Regular.ttc": "思源黑体",
        "NotoSansCJKsc-Bold.ttc": "思源黑体 粗体",
        "NotoSerifCJKsc-Regular.ttc": "思源宋体",
        "NotoSerifCJKsc-Bold.ttc": "思源宋体 粗体",
        "LXGWWenKai-Regular.ttf": "霞鹜文楷",
    }

    fonts = sorted(
        str(f.name) for f in fonts_dir.iterdir()
        if f.is_file() and f.suffix.lower() in (".ttf", ".ttc", ".otf")
    )
    return FontListResponse(
        fonts=fonts,
        default=DEFAULT_FONT_NAME,
        display_names=_FONT_DISPLAY_NAMES,
    )


@router.get("/config/cuda-check", response_model=CudaCheckResponse)
def check_cuda() -> CudaCheckResponse:
    """V1.17.6：检测当前 Python 环境的 CUDA 支持状态。

    集中收集 onnxruntime / torch / paddle 的 CUDA 可用性信息，供设置页可视化面板
    诊断「已装 onnxruntime-gpu 但 Web 服务未检测到」的环境不一致问题。

    V2.0.3：新增 paddlepaddle-gpu 检测。paddleocr_vl_manga 后端依赖 paddlepaddle-gpu，
    独立于 onnxruntime（LaMa inpainting 用）。原代码只检测 onnxruntime/torch，
    导致用户选 paddleocr_vl_manga 时无法预先诊断 paddle GPU 可用性。
    V2.0.4.5：paddleocr_vl 已移除（与 paddleocr_vl_manga 重复）。

    返回字段：
    - python_path：当前解释器路径（用于对比 Web 服务与安装包的环境是否一致）
    - onnxruntime_version：onnxruntime 版本，未安装时为 None
    - providers：onnxruntime 可用 ExecutionProvider 列表
    - cuda_available：providers 是否含 CUDAExecutionProvider
    - torch_cuda_available：torch.cuda.is_available()，未安装 torch 时为 None
    - gpu_name：GPU 名称（torch 检测到时返回），否则 None
    - paddle_version：paddlepaddle 版本，未安装时为 None
    - paddle_cuda_available：paddle.is_compiled_with_cuda()，未安装时为 None
    - paddle_device_count：paddle 可用 GPU 数量，未安装或无 GPU 时为 0
    - error：检测过程中的异常信息（非阻断，前端仍可展示已收集的部分信息）
    """
    response = CudaCheckResponse(python_path=sys.executable)
    try:
        import onnxruntime as ort

        response.onnxruntime_version = ort.__version__
        response.providers = ort.get_available_providers()
        response.cuda_available = "CUDAExecutionProvider" in response.providers
    except ImportError:
        response.error = "未安装 onnxruntime"

    # torch CUDA 检测独立于 onnxruntime，两者任一可用即提示用户
    try:
        import torch

        response.torch_cuda_available = torch.cuda.is_available()
        if response.torch_cuda_available and torch.cuda.device_count() > 0:
            response.gpu_name = torch.cuda.get_device_name(0)
    except ImportError:
        # torch 未安装不视为错误（CPU-only 修复后端无需 torch）
        pass

    # V2.0.3：paddlepaddle-gpu 检测（paddleocr_vl_manga 后端依赖）
    # 独立于 onnxruntime：onnxruntime 给 LaMa inpainting 用，paddle 给 OCR VLM 用
    try:
        import paddle

        response.paddle_version = paddle.__version__
        response.paddle_cuda_available = paddle.is_compiled_with_cuda()
        if response.paddle_cuda_available:
            response.paddle_device_count = paddle.device.cuda.device_count()
        else:
            response.paddle_device_count = 0
    except ImportError:
        # paddle 未安装不视为错误（manga_ocr 后端无需 paddle）
        pass

    return response


# ---- V1.1 Task 14：导出命名配置独立子资源 ----
#
# /api/config/export 与 /api/config 是两个独立端点：
# - 前者仅暴露两个导出命名字段（prefix/suffix），
#   供前端「导出设置」面板按需读取与修改，语义聚焦；
# - 后者继续承载完整应用配置的读写，保持 V1.0 行为不变；
# 两者底层共享同一份 AppConfig，互不干扰，互不破坏。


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
    """增量更新导出命名配置并持久化到用户级配置（~/.manga_translator/config.toml）。

    - payload 中 None 字段视为不更新，避免误把字段重置为空；
    - 持久化目标与 PATCH /api/config 一致（user 级），保证两端写入同一份配置文件；
    - 返回更新后的 ExportConfig，便于前端直接刷新表单。
    """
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
