"""流水线各阶段参数对象：AppConfig 字段的子集视图，消除逐参数透传。

用法：
    opts = PipelineOptions.from_config(load_config(), overrides=request_body_dict)
    run_full_pipeline(leaf, opts, ...)
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import (
    INPAINTER_DOMINANT_FILL,
    INPAINTER_SOLID_FILL,
    OUTPUT_FORMAT_KEEP,
    AppConfig,
)
from ..models.project import DEFAULT_CONTEXT_SIZE, DEFAULT_OLLAMA_URL


@dataclass
class ExtractOptions:
    """提取阶段参数：从 AppConfig 提取检测/OCR 相关字段。"""

    # OCR mask 引导
    ocr_use_mask: bool = True
    ocr_mask_dilate: int = 5          # 对应 extract 参数 dilate_px
    # OCR 后端选择
    ocr_backend: str = "manga_ocr"
    vl_expand_ratio: float = 0.1
    bbox_contain_threshold: float = 0.5
    # V2.4.7：微小 bbox 过滤比例（相对图片短边），0=禁用
    bbox_min_side_ratio: float = 0.005
    # 倾斜文本检测
    enable_skew_detection: bool = True
    skew_angle_threshold: float = 5.0
    # 避角采样（提取阶段 text_type 判定用，与嵌字采样参数共用）
    corner_trim_ratio: float = 0.2    # 对应 AppConfig.solid_fill_corner_trim_ratio

    # ---- 运行时引擎注入（非配置，from_config 不填充）----
    paddle_vl_engine: Any = None
    paddle_engine: Any = None
    qwen_vl_ocr: Any = None
    ppocr_det: Any = None
    ppocr_v6_engine: Any = None

    @classmethod
    def from_config(
        cls, cfg: AppConfig, overrides: Mapping[str, Any] | None = None,
    ) -> ExtractOptions:
        """从 AppConfig 构造，overrides 中同名字段优先。"""
        o = overrides or {}
        return cls(
            ocr_use_mask=o.get("ocr_use_mask", cfg.ocr_use_mask),
            ocr_mask_dilate=o.get("ocr_mask_dilate", cfg.ocr_mask_dilate),
            ocr_backend=o.get("ocr_backend", cfg.ocr_backend),
            vl_expand_ratio=o.get("vl_expand_ratio", cfg.vl_expand_ratio),
            bbox_contain_threshold=o.get("bbox_contain_threshold", cfg.bbox_contain_threshold),
            bbox_min_side_ratio=o.get("bbox_min_side_ratio", cfg.bbox_min_side_ratio),
            enable_skew_detection=o.get("enable_skew_detection", cfg.enable_skew_detection),
            skew_angle_threshold=o.get("skew_angle_threshold", cfg.skew_angle_threshold),
            # AppConfig 字段名 solid_fill_corner_trim_ratio → options 字段名 corner_trim_ratio
            corner_trim_ratio=o.get("solid_fill_corner_trim_ratio", cfg.solid_fill_corner_trim_ratio),
        )


@dataclass
class TranslateOptions:
    """翻译阶段参数：从 AppConfig 提取翻译相关字段。"""

    # 翻译后端连接
    ollama_url: str = DEFAULT_OLLAMA_URL
    model: str = "qwen2.5:7b"          # 对应 AppConfig.ollama_model
    context_size: int = DEFAULT_CONTEXT_SIZE
    # 翻译思考模式
    translation_think_mode: bool = False
    translation_timeout: int = 2
    # LLM 预设参数
    llm_system_prompt: str = (
        "你是一位专业的日文漫画翻译，擅长将日文对白翻译为简体中文。"
    )
    llm_user_prompt_template: str = ""
    llm_temperature: float = 0.3
    llm_top_p: float = 0.9
    llm_top_k: int = 40
    llm_repeat_penalty: float = 1.1
    llm_seed: int = 0
    # 摘要预算
    summary_budget_ratio: float = 0.05
    summary_budget_min: int = 200
    summary_budget_max: int = 800
    # 分块策略
    chunk_strategy: str = "by_image"
    enable_adaptive_token_counting: bool = False

    # ---- 运行时注入 ----
    translator: Any = None

    @classmethod
    def from_config(
        cls, cfg: AppConfig, overrides: Mapping[str, Any] | None = None,
    ) -> TranslateOptions:
        """从 AppConfig 构造，overrides 中同名字段优先。"""
        o = overrides or {}
        return cls(
            # AppConfig 字段名 ollama_url → options 字段名 ollama_url
            ollama_url=o.get("ollama_url", cfg.ollama_url),
            # AppConfig 字段名 ollama_model → options 字段名 model
            model=o.get("model", cfg.ollama_model),
            context_size=o.get("context_size", cfg.context_size),
            translation_think_mode=o.get("translation_think_mode", cfg.translation_think_mode),
            translation_timeout=o.get("translation_timeout", cfg.translation_timeout),
            llm_system_prompt=o.get("llm_system_prompt", cfg.llm_system_prompt),
            llm_user_prompt_template=o.get("llm_user_prompt_template", cfg.llm_user_prompt_template),
            llm_temperature=o.get("llm_temperature", cfg.llm_temperature),
            llm_top_p=o.get("llm_top_p", cfg.llm_top_p),
            llm_top_k=o.get("llm_top_k", cfg.llm_top_k),
            llm_repeat_penalty=o.get("llm_repeat_penalty", cfg.llm_repeat_penalty),
            llm_seed=o.get("llm_seed", cfg.llm_seed),
            summary_budget_ratio=o.get("summary_budget_ratio", cfg.summary_budget_ratio),
            summary_budget_min=o.get("summary_budget_min", cfg.summary_budget_min),
            summary_budget_max=o.get("summary_budget_max", cfg.summary_budget_max),
            chunk_strategy=o.get("chunk_strategy", cfg.chunk_strategy),
            enable_adaptive_token_counting=o.get("enable_adaptive_token_counting", cfg.enable_adaptive_token_counting),
        )


@dataclass
class EmbedOptions:
    """嵌字阶段参数：从 AppConfig 提取修复/渲染/导出相关字段。"""

    # 字体与修复后端
    font_path: str | Path = ""
    inpainter_name: str = INPAINTER_SOLID_FILL
    inpainter_device: str = "auto"
    inpainter_models_dir: Path | None = None
    output_format: str = OUTPUT_FORMAT_KEEP
    # 描边
    stroke_width: int = 0                # 对应 AppConfig.embed_stroke_width
    stroke_color: tuple[int, int, int] = (255, 255, 255)  # 对应 AppConfig.embed_stroke_color
    # 避角采样
    corner_trim_ratio: float = 0.2       # 对应 AppConfig.solid_fill_corner_trim_ratio
    ring_ratio: float = 0.05             # 对应 AppConfig.solid_fill_ring_ratio
    # 无字版中间产物
    keep_clean_image: bool = False
    # LaMa 大图分块修复
    large_image_threshold: int = 1048576        # 对应 AppConfig.lama_large_image_threshold
    bbox_side_threshold: int = 683              # 对应 AppConfig.lama_bbox_side_threshold
    bbox_merge_threshold: int = 720             # 对应 AppConfig.lama_bbox_merge_threshold
    bbox_sum_threshold: int = 1400              # 对应 AppConfig.lama_bbox_sum_threshold
    topaz_exe_path: str = ""
    # 填充扩边
    fill_expand_ratio: float = 0.05
    # grid_fill 后端
    grid_fill_period: int = 1
    grid_fill_interval_ratio: float = 1.0
    # SD inpainting
    sd_num_steps: int = 6
    sd_guidance_scale: float = 1.5
    sd_prompt: str = "anime background, clean, no text, seamless texture"
    # 文字类型路由
    dialogue_inpainter: str = INPAINTER_DOMINANT_FILL
    sfx_inpainter: str = ""
    text_type_override: str = "auto"
    sd_denoise: float = 0.6
    # SD 蒙版膨胀
    sd_mask_dilate_mode: str = "ratio"
    sd_mask_dilate_ratio: float = 0.015
    sd_mask_dilate_px: int = 27
    # SD 色块检测
    sd_color_block_detect: bool = True
    sd_color_block_guidances: list[float] = field(default_factory=lambda: [1.1, 1.5, 1.9])
    sd_color_block_denoises: list[float] = field(default_factory=lambda: [0.6, 0.8, 1.0])
    sd_color_block_grad_threshold: float = 10.0
    sd_color_block_area_ratio: float = 0.7
    sd_color_block_min_side: int = 32
    # mask 膨胀（对应 AppConfig.ocr_mask_dilate）
    mask_dilate_px: int = 0
    # 导出命名
    export_prefix: str = ""
    export_suffix: str = " [klj机翻]"
    # 跳过修复（无字版模式）
    skip_inpaint: bool = False
    # SD 负向提示词（透传给 inpainter 工厂，当前 embed() 未使用，保留供后续启用）
    sd_negative_prompt: str = "text, watermark, signature, logo, blurry, low quality"
    # V2.6：ComfyUI 工作流后端参数（comfyui_qwen 生效，其它后端在工厂吞掉）
    comfy_base_url: str = "http://127.0.0.1:8188"
    comfy_workflow_path: str = ""
    comfy_prompt: str = ""
    comfy_timeout: float = 300.0
    comfy_context_ratio: float = 0.6
    comfy_max_side: int = 1280
    comfy_steps: int = 0
    comfy_cfg: float = 0.0
    comfy_denoise: float = 0.0
    comfy_seed: int = -1
    comfy_image_node: str = ""
    comfy_mask_node: str = ""
    comfy_prompt_node: str = ""
    comfy_seed_node: str = ""
    # 输出 JPEG 质量
    jpeg_quality: int = 100

    # ---- 运行时注入 ----
    optimizer: Any = None
    detector: Any = None
    reference_project: Any = None
    rename_on_conflict: bool = False
    force: bool = False
    only_reviewed: bool = False
    progress: Any = None
    cancel_event: Any = None

    @classmethod
    def from_config(
        cls, cfg: AppConfig, overrides: Mapping[str, Any] | None = None,
    ) -> EmbedOptions:
        """从 AppConfig 构造，overrides 中同名字段优先。"""
        o = overrides or {}
        # stroke_color 字符串→tuple 转换
        sc = None
        if o.get("embed_stroke_color") is not None:
            try:
                parts = [int(c.strip()) for c in str(o["embed_stroke_color"]).split(",")]
                if len(parts) == 3 and all(0 <= v <= 255 for v in parts):
                    sc = (parts[0], parts[1], parts[2])
            except (ValueError, TypeError):
                pass
        if sc is None:
            color_str = cfg.embed_stroke_color or "255,255,255"
            try:
                parts = [int(c.strip()) for c in color_str.split(",")]
                if len(parts) == 3 and all(0 <= v <= 255 for v in parts):
                    sc = (parts[0], parts[1], parts[2])
            except (ValueError, TypeError):
                sc = (255, 255, 255)
        return cls(
            font_path=o.get("font_path", cfg.font_path),
            inpainter_name=o.get("inpainter_name", cfg.inpainter_name),
            inpainter_device=o.get("inpainter_device", cfg.inpainter_device),
            inpainter_models_dir=(
                Path(o["inpainter_models_dir"]) if o.get("inpainter_models_dir")
                else (Path(cfg.models_dir) if cfg.models_dir else None)
            ),
            output_format=o.get("output_format", cfg.output_format),
            # AppConfig 字段名 embed_stroke_width → options 字段名 stroke_width
            stroke_width=o.get("stroke_width", cfg.embed_stroke_width),
            stroke_color=sc,
            corner_trim_ratio=o.get("solid_fill_corner_trim_ratio", cfg.solid_fill_corner_trim_ratio),
            ring_ratio=o.get("solid_fill_ring_ratio", cfg.solid_fill_ring_ratio),
            keep_clean_image=o.get("keep_clean_image", cfg.keep_clean_image),
            large_image_threshold=o.get("lama_large_image_threshold", cfg.lama_large_image_threshold),
            bbox_side_threshold=o.get("lama_bbox_side_threshold", cfg.lama_bbox_side_threshold),
            bbox_merge_threshold=o.get("lama_bbox_merge_threshold", cfg.lama_bbox_merge_threshold),
            bbox_sum_threshold=o.get("lama_bbox_sum_threshold", cfg.lama_bbox_sum_threshold),
            topaz_exe_path=o.get("topaz_exe_path", cfg.topaz_exe_path),
            fill_expand_ratio=o.get("fill_expand_ratio", cfg.fill_expand_ratio),
            grid_fill_period=o.get("grid_fill_period", cfg.grid_fill_period),
            grid_fill_interval_ratio=o.get("grid_fill_interval_ratio", cfg.grid_fill_interval_ratio),
            sd_num_steps=o.get("sd_num_steps", cfg.sd_num_steps),
            sd_guidance_scale=o.get("sd_guidance_scale", cfg.sd_guidance_scale),
            sd_prompt=o.get("sd_prompt", cfg.sd_prompt),
            dialogue_inpainter=o.get("dialogue_inpainter", cfg.dialogue_inpainter),
            sfx_inpainter=o.get("sfx_inpainter", cfg.sfx_inpainter),
            text_type_override=o.get("text_type_override", cfg.text_type_override),
            sd_denoise=o.get("sd_denoise", cfg.sd_denoise),
            sd_mask_dilate_mode=o.get("sd_mask_dilate_mode", cfg.sd_mask_dilate_mode),
            sd_mask_dilate_ratio=o.get("sd_mask_dilate_ratio", cfg.sd_mask_dilate_ratio),
            sd_mask_dilate_px=o.get("sd_mask_dilate_px", cfg.sd_mask_dilate_px),
            sd_color_block_detect=o.get("sd_color_block_detect", cfg.sd_color_block_detect),
            sd_color_block_guidances=o.get("sd_color_block_guidances", cfg.sd_color_block_guidances),
            sd_color_block_denoises=o.get("sd_color_block_denoises", cfg.sd_color_block_denoises),
            sd_color_block_grad_threshold=o.get("sd_color_block_grad_threshold", cfg.sd_color_block_grad_threshold),
            sd_color_block_area_ratio=o.get("sd_color_block_area_ratio", cfg.sd_color_block_area_ratio),
            sd_color_block_min_side=o.get("sd_color_block_min_side", cfg.sd_color_block_min_side),
            # 对应 AppConfig.ocr_mask_dilate
            mask_dilate_px=o.get("ocr_mask_dilate", cfg.ocr_mask_dilate),
            export_prefix=o.get("export_prefix", cfg.export_prefix),
            export_suffix=o.get("export_suffix", cfg.export_suffix),
            sd_negative_prompt=o.get("sd_negative_prompt", cfg.sd_negative_prompt),
            # V2.6：ComfyUI 工作流后端参数
            comfy_base_url=o.get("comfy_base_url", cfg.comfy_base_url),
            comfy_workflow_path=o.get("comfy_workflow_path", cfg.comfy_workflow_path),
            comfy_prompt=o.get("comfy_prompt", cfg.comfy_prompt),
            comfy_timeout=o.get("comfy_timeout", cfg.comfy_timeout),
            comfy_context_ratio=o.get("comfy_context_ratio", cfg.comfy_context_ratio),
            comfy_max_side=o.get("comfy_max_side", cfg.comfy_max_side),
            comfy_steps=o.get("comfy_steps", cfg.comfy_steps),
            comfy_cfg=o.get("comfy_cfg", cfg.comfy_cfg),
            comfy_denoise=o.get("comfy_denoise", cfg.comfy_denoise),
            comfy_seed=o.get("comfy_seed", cfg.comfy_seed),
            comfy_image_node=o.get("comfy_image_node", cfg.comfy_image_node),
            comfy_mask_node=o.get("comfy_mask_node", cfg.comfy_mask_node),
            comfy_prompt_node=o.get("comfy_prompt_node", cfg.comfy_prompt_node),
            comfy_seed_node=o.get("comfy_seed_node", cfg.comfy_seed_node),
            jpeg_quality=o.get("jpeg_quality", cfg.jpeg_quality),
        )


@dataclass
class PipelineOptions:
    """全流程参数：聚合三阶段子选项 + 流程控制开关。

    用法：
        opts = PipelineOptions.from_config(load_config(), overrides=cfg_dict)
        run_full_pipeline(leaf, opts, ...)
    """

    extract: ExtractOptions = field(default_factory=ExtractOptions)
    translate: TranslateOptions = field(default_factory=TranslateOptions)
    embed: EmbedOptions = field(default_factory=EmbedOptions)

    # 流程级公共参数（顶层快捷访问，方便 CLI 等简单调用方）
    # 这些字段在 from_config 中与子选项同步填充，也可直接设置
    ollama_url: str = DEFAULT_OLLAMA_URL
    model: str = "qwen2.5:7b"
    context_size: int = DEFAULT_CONTEXT_SIZE
    font_path: str | Path = ""
    inpainter_name: str = INPAINTER_SOLID_FILL
    inpainter_device: str = "auto"
    output_format: str = OUTPUT_FORMAT_KEEP
    orientation_override: str | None = None

    # 流程控制
    resume: bool = True
    force_rerun: bool = False
    stage_switches: Any = None       # dict[str, StageSwitch] | None
    pause_after: Any = None          # dict[str, bool] | None

    # 运行时依赖
    detector: Any = None
    ocr: Any = None
    translator: Any = None
    progress: Any = None
    cancel_event: Any = None
    optimizer: Any = None
    config: Any = None

    def __post_init__(self) -> None:
        """同步顶层快捷字段到子选项，确保 embed/translate 能读取到正确值。

        直接构造 PipelineOptions(font_path=...) 时，子选项（如 embed.font_path）
        仍为默认值 ""，导致 embed() 向 TextRenderer 传入空路径。此方法在构造后
        自动同步，使 from_config / minimal / 直接构造三种方式行为一致。

        from_config 和 minimal 已显式设置子选项，__post_init__ 对其是幂等的。
        """
        self.embed.font_path = self.font_path
        self.embed.inpainter_name = self.inpainter_name
        self.embed.inpainter_device = self.inpainter_device
        self.embed.output_format = self.output_format
        self.translate.ollama_url = self.ollama_url
        self.translate.model = self.model
        self.translate.context_size = self.context_size

    @classmethod
    def from_config(
        cls, cfg: AppConfig, overrides: Mapping[str, Any] | None = None,
    ) -> PipelineOptions:
        """从 AppConfig 构造，overrides 中同名字段优先。"""
        o = overrides or {}
        extract_opts = ExtractOptions.from_config(cfg, o)
        translate_opts = TranslateOptions.from_config(cfg, o)
        embed_opts = EmbedOptions.from_config(cfg, o)
        return cls(
            extract=extract_opts,
            translate=translate_opts,
            embed=embed_opts,
            # 顶层快捷字段
            ollama_url=translate_opts.ollama_url,
            model=translate_opts.model,
            context_size=translate_opts.context_size,
            font_path=embed_opts.font_path,
            inpainter_name=embed_opts.inpainter_name,
            inpainter_device=embed_opts.inpainter_device,
            output_format=embed_opts.output_format,
            orientation_override=o.get("orientation_override", cfg.orientation_override),
            # 流程控制
            resume=o.get("resume", True),
            force_rerun=o.get("force_rerun", False),
            stage_switches=o.get("stage_switches"),
            pause_after=o.get("pause_after"),
        )

    @classmethod
    def minimal(
        cls,
        ollama_url: str = DEFAULT_OLLAMA_URL,
        model: str = "qwen2.5:7b",
        context_size: int = DEFAULT_CONTEXT_SIZE,
        font_path: str | Path = "",
        inpainter_name: str = INPAINTER_SOLID_FILL,
        **kwargs: Any,
    ) -> PipelineOptions:
        """为 CLI 等简单调用方构造最小选项，仅需翻译+嵌字核心参数。"""
        opts = cls.from_config(AppConfig())
        opts.ollama_url = ollama_url
        opts.model = model
        opts.context_size = context_size
        opts.font_path = font_path
        opts.inpainter_name = inpainter_name
        # 同步子选项
        opts.translate.ollama_url = ollama_url
        opts.translate.model = model
        opts.translate.context_size = context_size
        opts.embed.font_path = font_path
        opts.embed.inpainter_name = inpainter_name
        for k, v in kwargs.items():
            if hasattr(opts, k):
                setattr(opts, k, v)
        return opts