"""Pydantic v2 模型：Web API 请求体与响应体 schema。

使用 Pydantic 而非 dataclass，因为 FastAPI 自动校验与生成 OpenAPI 文档依赖它。
字段命名与 Project/TextBlock 数据模型保持一致，便于序列化转换。
"""
from __future__ import annotations

from pydantic import BaseModel, Field
from typing import Any


class ProgressResponse(BaseModel):
    """流水线进度轮询响应。

    V1.17 新增 error_detail：失败时携带原始异常 message，供前端按关键词
    分类弹窗（上下文超限 / 模型下载失败 / Ollama 连接失败 等）。
    V2.0.7 新增 stage_stats：各已完成阶段的统计快照，供前端状态框渲染。
    """

    stage: str
    current: int
    total: int
    message: str
    ratio: float
    task_status: str  # running | paused | done | failed | idle
    errors: list[str] = Field(default_factory=list)
    error_detail: str | None = None
    # V2.0.7：阶段统计快照，key 为 extract/translate/embed，value 为统计 dict
    # 未提取时为空 dict；前端按 key 存在性判断是否渲染该阶段
    stage_stats: dict[str, dict[str, Any]] = Field(default_factory=dict)


class BlockUpdate(BaseModel):
    """块编辑请求体，所有字段可选，仅传需要修改的字段。"""

    text: str | None = None
    translation: str | None = None
    status: str | None = None
    bbox: list[int] | None = None  # [x1, y1, x2, y2]
    embed_bbox: list[float] | None = None  # V1.19.0 新增：嵌字时使用的覆盖 bbox


class CreateBlockRequest(BaseModel):
    """V1.1.5 创建新文字块请求体。

    bbox 为像素坐标 [x1, y1, x2, y2]；端点会校验 x2 > x1+10 与 y2 > y1+10，
    以及不超出图片边界。Pydantic v2 用 Field(min_length=4, max_length=4)
    约束 bbox 长度，端点内再次显式校验以返回友好 422 提示。

    block_id 可选：若提供且与已有块冲突，后端将把冲突块及后续块编号 +1 重排；
    支持完整格式 blk_{img_idx:03d}_{block_idx:03d} 或仅编号（如 005）。
    """

    image_path: str
    bbox: list[int] = Field(min_length=4, max_length=4)
    text: str = ""
    orientation: str = "horizontal"
    block_id: str | None = None


class BatchBlockUpdate(BaseModel):
    """批量块更新请求体。"""

    block_ids: list[str]
    status: str | None = None  # 批量设置状态
    translation: str | None = None  # 批量清空时传 ""


class BlockResponse(BaseModel):
    """单个块的响应体。

    V1.1：新增 embed_bbox / font_path 两个可选字段，供前端嵌字调整模式
    读取块级覆盖值；未嵌字调整时为 None，前端回退到 bbox 与全局字体。
    V2.0.4.3：新增 ocr_fallback 字段，标记 VL/PaddleOCR 空识别回退 manga-ocr。
    """

    id: str
    image_path: str
    bbox: list[int]
    text: str
    translation: str | None
    status: str
    orientation: str
    embed_bbox: list[float] | None = None  # [x1, y1, x2, y2]，用户拖拽后的新位置
    font_path: str | None = None           # 块级字体路径覆盖
    ocr_fallback: bool = False  # V2.0.4.3：VL/PaddleOCR 空识别回退 manga-ocr 标记
    review_flag: str | None = None  # V2.1.9：AI 校正标记


class TaskStatusResponse(BaseModel):
    """任务状态响应。"""

    leaf: str
    status: str  # running | paused | done | failed | idle
    stage: str
    started_at: str | None = None


class ErrorResponse(BaseModel):
    """统一错误响应。"""

    error: str
    detail: str | None = None


class ProjectSummary(BaseModel):
    """项目列表中的单行摘要。"""

    leaf: str
    stage: str
    image_count: int
    block_count: int
    has_errors: bool


class ProjectListResponse(BaseModel):
    """项目列表响应。"""

    projects: list[ProjectSummary]
    total: int
    # root 未配置（无 --root 启动且 web_root 为空）时为 False，
    # 前端据此提示用户在浏览器内选择漫画目录
    root_configured: bool = True
    # V1.1：目录树结构，与 projects 扁平列表并存：
    # - tree 用于前端树形 UI 渲染（含父子层级与 leaf_info）
    # - projects 保留扁平结构，向后兼容旧客户端与简单列表场景
    # root 未配置时为 None，与 root_configured=False 一起提示前端渲染目录选择页
    tree: TreeNode | None = None


class PipelineConfig(BaseModel):
    """启动流水线的配置请求体。

    font_path 允许为 None：表示用 AppConfig.font_path 或内置字体，
    由 TaskManager 在执行前调用 resolve_font_path() 解析为真实路径，
    与 CLI 的 embed / run 命令保持一致行为。

    V1.16：新增 stroke_width 字段支持嵌字描边配置；
    无字版项目路径不从请求体读取，而是从 Project.reference_project_path 持久化字段
    读取，避免每次启动流水线都需要前端重传同一个值。
    """

    ollama_url: str
    model: str
    context_size: int = 4096
    font_path: str | None = None
    inpainter_name: str = "solid_fill"
    inpainter_device: str = "auto"
    inpainter_models_dir: str | None = None
    output_format: str = "keep"
    orientation_override: str | None = None
    checkpoints: list[str] = Field(default_factory=list)  # ["extract", "review", "embed"]
    # V1.16：嵌字描边宽度（像素），None 表示用 AppConfig.embed_stroke_width 默认值
    stroke_width: int | None = None
    # V1.17.10：保留无字版中间产物，勾选后嵌字时保存到导出目录 clean/ 子目录
    keep_clean_image: bool = False
    # V1.18.1：SolidFill/DominantFill 共享的避角采样参数，透传给 inpainter 后端
    solid_fill_corner_trim_ratio: float = 0.2
    solid_fill_ring_ratio: float = 0.05
    # V1.18.6：填充扩边比例（仅影响贴回，0=不扩边），消除 bbox 边缘残留文字点
    fill_expand_ratio: float = 0.05
    # V1.18.6：grid_fill 后端配置（V1.19.3：哨兵值 1=自动检测，>1 手动指定）
    grid_fill_period: int = 1
    grid_fill_interval_ratio: float = 1.0
    # V2.3.5：SD inpainting 后端配置（仅 sd_inpainting 后端生效）
    sd_num_steps: int = 6
    sd_guidance_scale: float = 1.5
    sd_prompt: str = "anime background, clean, no text, seamless texture"
    # V2.3.11.1：SD 反向提示词
    sd_negative_prompt: str = "text, watermark, signature, logo, blurry, low quality"
    # V2.3.6：文字类型双后端路由 + SD denoise（仅 sd_inpainting 后端生效）
    dialogue_inpainter: str = "dominant_fill"
    sfx_inpainter: str = ""
    text_type_override: str = "auto"
    sd_denoise: float = 0.8
    # V1.19.0
    ocr_use_mask: bool = True
    ocr_mask_dilate: int = 5
    # V2.1.7.3：PaddleOCR 推理设备
    paddle_device: str = "auto"
    translation_think_mode: bool = False
    translation_timeout: int = 2
    # V2.0.3：OCR 后端选择透传（首次 extract 路径需要）
    # 缺省 None 表示用 AppConfig.ocr_backend，避免前端不传时回退到 manga_ocr
    ocr_backend: str | None = None
    # V2.2.2：倾斜文本检测
    enable_skew_detection: bool | None = None
    skew_angle_threshold: float | None = None
    # V2.2.3：bbox 重叠合并阈值（透传给 Detector，原 V2.0.4.3 抑制策略已改为并集合并）
    bbox_contain_threshold: float = 0.5
    # V2.4.7：微小 bbox 过滤比例（相对图片短边），0=禁用
    bbox_min_side_ratio: float = 0.005
    # V2.0.4.3：VL/PaddleOCR 后端 bbox 扩边比例（透传给 extract）
    vl_expand_ratio: float = 0.1
    # V2.1.13：图像优化器配置透传（与 AppConfig 字段同名同类型）
    optimizer: str | None = None
    optimizer_tools_dir: str | None = None
    jpeg_quality: int | None = None
    webp_quality: int | None = None
    png_lossy_quality: str | None = None
    # V2.3.8.6：SD 蒙版膨胀系数（仅 sd_inpainting 后端生效）。
    # V2.3.10：补入 PipelineConfig——此前缺失导致前端发送的完整配置被
    # Pydantic 忽略，task_manager 回退默认值，设置页修改在 Web 启动路径失效
    sd_mask_dilate_mode: str = "ratio"
    sd_mask_dilate_ratio: float = 0.015
    sd_mask_dilate_px: int = 27
    # V2.3.9：SD 修复色块检测与重修复（仅 sd_inpainting 后端生效）。
    # V2.3.10：补入 PipelineConfig，修复「修复后色块检测重修复」取消勾选不生效
    sd_color_block_detect: bool = True
    sd_color_block_guidances: list[float] = Field(default_factory=lambda: [1.1, 1.5, 1.9])
    sd_color_block_denoises: list[float] = Field(default_factory=lambda: [0.6, 0.8, 1.0])
    sd_color_block_grad_threshold: float = 10.0
    sd_color_block_area_ratio: float = 0.7
    sd_color_block_min_side: int = 32
    # V2.6：ComfyUI 工作流修复后端（comfyui_qwen）
    # 工作流路径与节点绑定属于「服务器侧环境配置」，由设置页写入用户配置；
    # 这里仍需声明，否则 PipelineConfig 会丢弃前端下发的同名字段。
    comfy_base_url: str | None = None
    comfy_workflow_path: str | None = None
    comfy_prompt: str | None = None
    comfy_timeout: float | None = None
    comfy_context_ratio: float | None = None
    comfy_max_side: int | None = None
    comfy_steps: int | None = None
    comfy_cfg: float | None = None
    comfy_denoise: float | None = None
    comfy_seed: int | None = None
    comfy_image_node: str | None = None
    comfy_mask_node: str | None = None
    comfy_prompt_node: str | None = None
    comfy_seed_node: str | None = None


class StartRequest(PipelineConfig):
    """启动流水线请求体，继承 PipelineConfig 并增加 checkpoints / stage_switches / pause_after。

    V1.1：stage_switches 与 pause_after 字段与 BatchStartRequest 对齐，
    支持项目详情页阶段开关面板下发的开关状态。两者缺省为空 dict，
    路由层会把空 dict 视为「未提供」，转换为 None 透传给 TaskManager，
    run_full_pipeline 内部兼容逻辑接管，行为与旧调用方一致。

    V1.17.7：新增 force_rerun 字段，工作流完成后（done/failed/cancelled）
    点「重新开始」时由前端置 True，后端对勾选启用的阶段强制重做
    （传 force=True 给 translate/embed），而非因 stage=embedded 跳过。
    """

    stage_switches: dict[str, StageSwitch] = Field(default_factory=dict)
    pause_after: dict[str, bool] = Field(default_factory=dict)
    force_rerun: bool = False


# ---- 文件系统浏览（Task 1：无 root 启动 + 浏览器内选择目录）----

class FsEntry(BaseModel):
    """文件系统单项：目录或文件。"""

    name: str
    path: str
    is_dir: bool
    is_accessible: bool


class FsListResponse(BaseModel):
    """目录列表响应。"""

    entries: list[FsEntry]
    current: str
    parent: str | None = None


class FsRootsResponse(BaseModel):
    """可用根列表响应（Windows 盘符 / POSIX 根目录）。"""

    roots: list[FsEntry]


# ---- 配置管理（Task 2：root 切换 + 配置读写 + 测试 API）----

class RootUpdate(BaseModel):
    """切换项目根目录请求体。"""

    path: str


class RootResponse(BaseModel):
    """项目根目录响应体。"""

    root: str | None = None
    configured: bool


# ---- V1.3 Task 2：多根目录管理（roots CRUD）----
#
# 以下三个模型服务于 /api/roots 端点族（GET / POST / DELETE / activate），
# 与已有的 /api/root（单数）端点并存：单数端点保持向后兼容，
# 复数端点支持 Web 工作台挂载多个漫画根目录并在其间切换。


class RootEntry(BaseModel):
    """根目录列表中单行项。

    - configured: 路径是否存在且是目录；不存在的路径仍列出（便于用户删除）但置 False。
    - leaf_count: 该根目录下叶子文件夹数量，由 discover_leaf_folders 实时扫描得到。
    - is_active: 是否为当前 active root（AppConfig.web_root），前端据此高亮。
    """

    path: str
    configured: bool
    leaf_count: int
    is_active: bool


class RootListResponse(BaseModel):
    """GET /api/roots 响应体。"""

    roots: list[RootEntry]
    active: str | None = None


class RootCreateRequest(BaseModel):
    """POST /api/roots 请求体。"""

    path: str


class ConfigResponse(BaseModel):
    """应用配置响应体。

    注意：API 字段名 `model` 对应 AppConfig.ollama_model（字段名不一致）。
    """

    ollama_url: str
    model: str
    context_size: int
    font_path: str | None = None
    models_dir: str | None = None
    inpainter_name: str = "solid_fill"
    inpainter_device: str = "auto"
    output_format: str = "keep"
    orientation_override: str | None = None
    # V1.18.1：SolidFill/DominantFill 共享的避角采样参数
    solid_fill_corner_trim_ratio: float = 0.2
    solid_fill_ring_ratio: float = 0.05
    # V1.18.6：填充扩边比例（仅影响贴回，0=不扩边）
    fill_expand_ratio: float = 0.05
    # V1.18.6：grid_fill 后端配置
    grid_fill_period: int = 0
    grid_fill_interval_ratio: float = 1.0
    # V2.3.5：SD inpainting 后端配置
    sd_num_steps: int = 6
    sd_guidance_scale: float = 1.5
    sd_prompt: str = "anime background, clean, no text, seamless texture"
    # V2.3.11.1：SD 反向提示词
    sd_negative_prompt: str = "text, watermark, signature, logo, blurry, low quality"
    # V2.3.6：文字类型双后端路由 + SD denoise
    dialogue_inpainter: str = "dominant_fill"
    sfx_inpainter: str = ""
    text_type_override: str = "auto"
    sd_denoise: float = 0.8
    # V2.3.8.6：SD 蒙版膨胀系数（推理蒙版与贴回蒙版统一使用）
    sd_mask_dilate_mode: str = "ratio"
    sd_mask_dilate_ratio: float = 0.015
    sd_mask_dilate_px: int = 27
    # V2.3.9：SD 修复色块检测与重修复
    sd_color_block_detect: bool = True
    sd_color_block_guidances: list[float] = Field(default_factory=lambda: [1.1, 1.5, 1.9])
    sd_color_block_denoises: list[float] = Field(default_factory=lambda: [0.6, 0.8, 1.0])
    sd_color_block_grad_threshold: float = 10.0
    sd_color_block_area_ratio: float = 0.7
    sd_color_block_min_side: int = 32
    # V2.6：ComfyUI 工作流修复后端（comfyui_qwen）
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
    # V1.17.10：是否保留无字版中间产物
    keep_clean_image: bool = False
    # V1.1：导出命名配置，默认值与 AppConfig 保持一致
    export_prefix: str = ""
    export_suffix: str = " [klj机翻]"
    # V1.1.5：多翻译后端配置（Task 5）
    translator_backend: str = "ollama"
    api_key: str = ""
    api_base_url: str = ""
    api_model: str = ""
    # V1.19.0
    ocr_use_mask: bool = True
    ocr_mask_dilate: int = 5
    # V2.1.7.3：PaddleOCR 推理设备
    paddle_device: str = "auto"
    translation_think_mode: bool = False
    translation_timeout: int = 2
    # V1.19.4：OCR 后端选择
    ocr_backend: str = "manga_ocr"
    # V2.2.2：倾斜文本检测
    enable_skew_detection: bool = True
    skew_angle_threshold: float = 5.0
    # V2.2.3：bbox 重叠合并阈值（原 V2.0.4.3 抑制策略已改为并集合并）
    bbox_contain_threshold: float = 0.5
    # V2.4.7：微小 bbox 过滤比例（相对图片短边），0=禁用
    bbox_min_side_ratio: float = 0.005
    # V2.0.4.3：VL/PaddleOCR 后端 bbox 扩边比例
    vl_expand_ratio: float = 0.1
    # V2.0.4.4：Qwen3-VL OCR 后端使用的 Ollama 模型名
    # V2.0.4.5：默认改为空，由 ocr_backend（qwen3_vl_4b）自动绑定默认模型
    qwen_vl_model: str = ""
    # V2.3.0：VL OCR 后端双模式配置
    vl_backend: str = "ollama"
    vl_ollama_url: str = "http://localhost:11434"
    vl_api_key: str = ""
    vl_api_base_url: str = ""
    vl_api_model: str = ""

    # V1.19.2：摘要预算可调参数
    summary_budget_ratio: float = 0.05
    summary_budget_min: int = 200
    summary_budget_max: int = 800
    # V1.19.2：分块策略
    chunk_strategy: str = "by_image"
    # V1.19.2：自适应 token 计数
    enable_adaptive_token_counting: bool = False
    # V1.19.1：LaMa 大图分块参数
    lama_large_image_threshold: int = 1048576
    lama_bbox_side_threshold: int = 683
    lama_bbox_merge_threshold: int = 720
    lama_bbox_sum_threshold: int = 1400
    topaz_exe_path: str = ""
    # V2.1.0：LLM 翻译预设参数
    llm_system_prompt: str = "你是一位专业的日文漫画翻译，擅长将日文对白翻译为简体中文。"
    llm_user_prompt_template: str = "将下列日文对白翻译为简体中文。\n\n要求：\n- 保持角色语气与情感\n- 译文简洁，适合漫画气泡（避免冗长）\n- 适当本土化翻译，译文自然通顺，贴近中文表达习惯\n- 考虑上下文连贯性\n- 仅保留原文中本来就有的对话框引号（「」「『』」），不要额外添加引号，也不要输出多余的空引号\n- 译文若本身包含 ASCII 双引号，必须转义为 \\\"，保证 JSON 合法\n- 严格输出 JSON 数组，每项 {{\"id\": \"<原id>\", \"translation\": \"<译文>\"}}\n- 必须为输入的每一个 id 输出且仅输出一项，不得遗漏、不得编造额外 id\n- 没有可翻译内容的块输出空字符串 \"\"，禁止输出「空」「无」「略」等占位词\n- JSON 中的引号必须使用 ASCII 标准双引号 (\")，禁止使用中文引号（“ ”）\n- 输出必须是完整 JSON 数组，以 ] 结尾；即使内容较长也不得截断\n- 不要输出 JSON 以外的任何内容\n\n{context_section}待翻译文本：\n{payload}"
    llm_temperature: float = 0.3
    llm_top_p: float = 0.9
    llm_top_k: int = 40
    llm_repeat_penalty: float = 1.1
    llm_seed: int = 0
    # V2.1.0：LLM 摘要预设参数
    llm_summary_system_prompt: str = "你是漫画剧情摘要助手。"
    llm_summary_temperature: float = 0.5
    # V2.1.0：VL OCR 预设参数
    vl_recognize_prompt: str = "识别图中文字，保持原文不翻译。仅输出文字，多行用换行分隔，无文字输出空行。"
    vl_temperature: float = 0.0
    vl_num_predict: int = 512
    vl_repeat_penalty: float = 1.3
    # V2.1.2：字体白边开关（前端用，对应 embed_stroke_width > 0）
    embed_stroke_enabled: bool = False
    # V2.1.4：批量执行项目并发数（1-3）
    task_max_workers: int = 1
    # V2.1.13：图像优化器配置（与 AppConfig 字段同名同类型）
    optimizer: str = "lossless"
    optimizer_tools_dir: str = ""
    jpeg_quality: int = 100
    webp_quality: int = 100
    png_lossy_quality: str = "90-99"
    # V1.17.5: 配置保存时的预检警告（如 CUDA 不可用）
    warning: str | None = None


class ConfigUpdate(BaseModel):
    """应用配置更新请求体，所有字段可选。"""

    ollama_url: str | None = None
    model: str | None = None
    context_size: int | None = None
    font_path: str | None = None
    models_dir: str | None = None
    inpainter_name: str | None = None
    inpainter_device: str | None = None
    output_format: str | None = None
    orientation_override: str | None = None
    # V1.18.1：SolidFill/DominantFill 共享的避角采样参数，None 表示不更新
    solid_fill_corner_trim_ratio: float | None = None
    solid_fill_ring_ratio: float | None = None
    # V1.18.6：填充扩边比例，None 表示不更新
    fill_expand_ratio: float | None = None
    # V1.18.6：grid_fill 后端配置，None 表示不更新
    grid_fill_period: int | None = None
    grid_fill_interval_ratio: float | None = None
    # V2.3.5：SD inpainting 后端配置，None 表示不更新
    sd_num_steps: int | None = None
    sd_guidance_scale: float | None = None
    sd_prompt: str | None = None
    # V2.3.11.1：SD 反向提示词
    sd_negative_prompt: str | None = None
    # V2.3.6：文字类型双后端路由 + SD denoise，None 表示不更新
    dialogue_inpainter: str | None = None
    sfx_inpainter: str | None = None
    text_type_override: str | None = None
    sd_denoise: float | None = None
    # V2.3.8.6：SD 蒙版膨胀系数（推理蒙版与贴回蒙版统一使用），None 表示不更新
    sd_mask_dilate_mode: str | None = None
    sd_mask_dilate_ratio: float | None = None
    sd_mask_dilate_px: int | None = None
    # V2.3.9：SD 修复色块检测与重修复，None 表示不更新
    sd_color_block_detect: bool | None = None
    sd_color_block_guidances: list[float] | None = None
    sd_color_block_denoises: list[float] | None = None
    sd_color_block_grad_threshold: float | None = None
    sd_color_block_area_ratio: float | None = None
    sd_color_block_min_side: int | None = None
    # V2.6：ComfyUI 工作流修复后端，None 表示不更新
    comfy_base_url: str | None = None
    comfy_workflow_path: str | None = None
    comfy_prompt: str | None = None
    comfy_timeout: float | None = None
    comfy_context_ratio: float | None = None
    comfy_max_side: int | None = None
    comfy_steps: int | None = None
    comfy_cfg: float | None = None
    comfy_denoise: float | None = None
    comfy_seed: int | None = None
    comfy_image_node: str | None = None
    comfy_mask_node: str | None = None
    comfy_prompt_node: str | None = None
    comfy_seed_node: str | None = None
    # V1.17.10：是否保留无字版中间产物，None 表示不更新
    keep_clean_image: bool | None = None
    # V1.1：导出命名配置，None 表示不更新该字段
    export_prefix: str | None = None
    export_suffix: str | None = None
    # V1.1.5：多翻译后端配置（Task 5）
    translator_backend: str | None = None
    api_key: str | None = None
    api_base_url: str | None = None
    api_model: str | None = None
    # V1.19.0
    ocr_use_mask: bool | None = None
    ocr_mask_dilate: int | None = None
    # V2.1.7.3：PaddleOCR 推理设备
    paddle_device: str | None = None
    translation_think_mode: bool | None = None
    translation_timeout: int | None = None
    # V1.19.4：OCR 后端选择，None 表示不更新
    ocr_backend: str | None = None
    # V2.2.2：倾斜文本检测，None 表示不更新
    enable_skew_detection: bool | None = None
    skew_angle_threshold: float | None = None
    # V2.0.4.3：bbox 重叠抑制包含阈值，None 表示不更新
    bbox_contain_threshold: float | None = None
    # V2.4.7：微小 bbox 过滤比例，None 表示不更新
    bbox_min_side_ratio: float | None = None
    # V2.0.4.3：VL/PaddleOCR 后端 bbox 扩边比例，None 表示不更新
    vl_expand_ratio: float | None = None
    # V2.0.4.4：Qwen3-VL OCR 后端使用的 Ollama 模型名，None 表示不更新
    qwen_vl_model: str | None = None
    # V2.3.0：VL OCR 后端双模式配置，None 表示不更新
    vl_backend: str | None = None
    vl_ollama_url: str | None = None
    vl_api_key: str | None = None
    vl_api_base_url: str | None = None
    vl_api_model: str | None = None
    # V1.19.2：摘要预算可调参数，None 表示不更新
    summary_budget_ratio: float | None = None
    summary_budget_min: int | None = None
    summary_budget_max: int | None = None
    # V1.19.2：分块策略，None 表示不更新
    chunk_strategy: str | None = None
    # V1.19.2：自适应 token 计数，None 表示不更新
    enable_adaptive_token_counting: bool | None = None
    # V1.19.1：LaMa 大图分块参数
    lama_large_image_threshold: int | None = None
    lama_bbox_side_threshold: int | None = None
    lama_bbox_merge_threshold: int | None = None
    lama_bbox_sum_threshold: int | None = None
    topaz_exe_path: str | None = None
    # V2.1.0：LLM 翻译预设参数（可选更新）
    llm_system_prompt: str | None = None
    llm_user_prompt_template: str | None = None
    llm_temperature: float | None = None
    llm_top_p: float | None = None
    llm_top_k: int | None = None
    llm_repeat_penalty: float | None = None
    llm_seed: int | None = None
    # V2.1.0：LLM 摘要预设参数（可选更新）
    llm_summary_system_prompt: str | None = None
    llm_summary_temperature: float | None = None
    # V2.1.0：VL OCR 预设参数（可选更新）
    vl_recognize_prompt: str | None = None
    vl_temperature: float | None = None
    vl_num_predict: int | None = None
    vl_repeat_penalty: float | None = None
    # V2.1.2：字体白边开关，None 表示不更新
    embed_stroke_enabled: bool | None = None
    # V2.1.4：批量执行项目并发数（1-3），None 表示不更新
    task_max_workers: int | None = None
    # V2.1.13：图像优化器配置，None 表示不更新
    optimizer: str | None = None
    optimizer_tools_dir: str | None = None
    jpeg_quality: int | None = None
    webp_quality: int | None = None
    png_lossy_quality: str | None = None


class OllamaTestRequest(BaseModel):
    """Ollama 连通性测试请求体。"""

    url: str


class OllamaTestResponse(BaseModel):
    """V1.17：Ollama 连通性测试响应体（简化）。

    只返回 ok 与 message，不再返回 models 列表（models 改由
    /config/ollama-models 端点单独获取，供模型下拉选择器使用）。
    """

    ok: bool
    message: str


class OllamaModelsResponse(BaseModel):
    """V1.17：Ollama 可用模型列表响应体（供模型下拉选择器）。"""

    ok: bool
    models: list[str] = []
    error: str | None = None


class TranslationBackendConfig(BaseModel):
    """翻译后端配置子资源（Task 5）。"""

    translator_backend: str = "ollama"
    ollama_url: str = "http://localhost:11434"
    model: str = "qwen2.5:7b"
    api_key: str = ""
    api_base_url: str = ""
    api_model: str = ""


class TranslationBackendConfigUpdate(BaseModel):
    """翻译后端配置更新请求体（Task 5），所有字段可选。"""

    translator_backend: str | None = None
    ollama_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    api_base_url: str | None = None
    api_model: str | None = None


class TranslationBackendTestRequest(BaseModel):
    """翻译后端连通性测试请求体（Task 5）。"""

    backend: str = "ollama"
    ollama_url: str | None = None
    api_key: str | None = None
    api_base_url: str | None = None
    api_model: str | None = None


class TranslationBackendTestResponse(BaseModel):
    """翻译后端连通性测试响应体（Task 5）。"""

    ok: bool
    models: list[str] = []
    error: str | None = None


class VLBackendTestRequest(BaseModel):
    """VL OCR 后端连通性测试请求体（V2.3.0）。"""

    backend: str = "ollama"  # ollama | api
    ollama_url: str | None = None  # ollama 模式用
    api_key: str | None = None  # api 模式用
    api_base_url: str | None = None
    api_model: str | None = None


class VLBackendTestResponse(BaseModel):
    """VL OCR 后端连通性测试响应体（V2.3.0）。"""

    ok: bool
    models: list[str] = []  # ollama 模式返回可用模型列表
    error: str | None = None


class FontTestRequest(BaseModel):
    """字体文件测试请求体。"""

    path: str


class FontTestResponse(BaseModel):
    """字体文件测试响应体。"""

    ok: bool
    family: str | None = None
    error: str | None = None


class FontListResponse(BaseModel):
    """V2.1.2：可用字体列表响应体。"""

    fonts: list[str]  # 字体文件名列表
    default: str = ""  # 当前默认字体名
    display_names: dict[str, str] = {}  # 文件名 → 中文显示名映射


class CudaCheckResponse(BaseModel):
    """V1.17.6：CUDA 环境诊断响应体。

    供设置页「检测 CUDA 环境」可视化面板使用，集中返回 onnxruntime / torch / paddle
    的 CUDA 支持信息，帮助用户诊断「已装 onnxruntime-gpu 但 Web 服务未检测到」
    的环境不一致问题（通常是 Web 服务使用了不同的 Python 环境）。

    V2.0.3：新增 paddle 字段，检测 paddlepaddle-gpu 是否可用。
    paddleocr_vl_manga 后端依赖 paddlepaddle-gpu，独立于 onnxruntime（LaMa inpainting 用）。
    V2.0.4.5：paddleocr_vl 已移除（与 paddleocr_vl_manga 重复），仅保留 manga 变体。
    """

    python_path: str
    onnxruntime_version: str | None = None
    providers: list[str] = []
    cuda_available: bool = False
    torch_cuda_available: bool | None = None
    gpu_name: str | None = None
    error: str | None = None
    # V2.0.3：paddlepaddle-gpu 检测（paddleocr_vl_manga 后端依赖）
    paddle_version: str | None = None
    paddle_cuda_available: bool | None = None
    paddle_device_count: int | None = None


# ---- V2.6：ComfyUI 工作流后端（comfyui_qwen）----
#
# 设置页需要两件事：① 确认 ComfyUI 服务在跑；② 确认工作流里的节点能被正确定位。
# 两者分开做成接口，是因为「服务通了但节点绑错」和「服务没起」是完全不同的问题，
# 分开报错用户才知道该改哪里。


class ComfyNodeInfo(BaseModel):
    """工作流里的一个节点。"""

    node_id: str
    class_type: str
    input_keys: list[str] = []


class ComfyInspectRequest(BaseModel):
    """探测工作流节点绑定请求体。四个 node 字段留空时自动识别。"""

    workflow_path: str
    image_node: str = ""
    mask_node: str = ""
    prompt_node: str = ""
    seed_node: str = ""


class ComfyInspectResponse(BaseModel):
    ok: bool
    nodes: list[ComfyNodeInfo] = []
    # key: image / mask / prompt / seed / outputs / description
    binding: dict[str, Any] = {}
    error: str | None = None


class ComfyTestRequest(BaseModel):
    """ComfyUI 连通性测试请求体。"""

    base_url: str
    workflow_path: str = ""


class ComfyTestResponse(BaseModel):
    ok: bool
    comfyui_version: str | None = None
    device: str | None = None
    vram_total_gb: float | None = None
    vram_free_gb: float | None = None
    binding: str | None = None
    binding_error: str | None = None
    error: str | None = None


# ---- V1.1：目录树 / 阶段开关 / 批量启动（Task 1）----
#
# 以下四个模型服务于 V1.1 引入的「目录树浏览 + 批量启动 + 阶段暂停」工作流。
# StageSwitch 字段与 domain 层 manga_translator.models.stage.StageSwitch 对齐，
# 由 Web 路由层负责两者间的转换；不直接继承 dataclass，因为 FastAPI 需要
# BaseModel 才能自动校验请求体并生成 OpenAPI 文档。


class StageSwitch(BaseModel):
    """单个流水线阶段的开关：是否启用、完成后是否暂停。"""

    enabled: bool = True
    pause_after: bool = False


class StageSwitchesUpdate(BaseModel):
    """更新项目阶段开关的请求体。

    V1.2 Task 5：用于 PATCH /api/projects/{leaf}/stage-switches 端点，
    让用户在项目详情页切换阶段开关面板时即时持久化到 project.json，
    与「启动流水线时一次性下发开关」分离，避免刷新页面丢失选择。
    复用 StageSwitch schema 字段（enabled / pause_after），不重复定义。
    """

    stage_switches: dict[str, StageSwitch]


class ExportConfig(BaseModel):
    """导出命名配置。

    suffix 默认带一个前导空格，避免导出文件夹名与原名紧贴难以辨认。
    """

    prefix: str = ""
    suffix: str = " (lkj机翻)"


class ExportConfigUpdate(BaseModel):
    """导出配置更新请求体。所有字段可选，None 表示不更新。"""

    prefix: str | None = None
    suffix: str | None = None


# S1-1：TreeNode 与 LeafInfo 已迁移到 models/tree.py，消除 storage→web 反向依赖。
# 此处 re-export 保持外部 API 兼容：from manga_translator.web.schemas import TreeNode 仍可用。
from ..models.tree import TreeNode, LeafInfo  # noqa: F401

# ProjectListResponse.tree 引用了 TreeNode，需在 TreeNode.rebuild 之后
# 同步 rebuild，避免某些 Pydantic 版本下首次实例化时前向引用未解析
ProjectListResponse.model_rebuild()


class BatchStartRequest(PipelineConfig):
    """批量启动请求：一次性提交多个叶子文件夹进入流水线。

    继承 PipelineConfig 复用 ollama_url / model / font_path 等字段，
    避免在请求体中重复定义同名配置；批量执行共享同一份流水线配置，
    若需对单个项目单独配置应改用单项目启动端点。

    stage_switches 的 key 取值 extract/translate/embed/export，
    缺省的 key 视为默认启用且不暂停。
    pause_after 与 stage_switches[key].pause_after 同义，保留两个字段
    以兼容历史 API（pause_after 先于 stage_switches 出现）；
    两者同时给出时，由 runner 决定优先级，本 schema 不做合并。
    """

    leaf_paths: list[str]
    stage_switches: dict[str, StageSwitch] = Field(default_factory=dict)
    pause_after: dict[str, bool] = Field(default_factory=dict)


# ---- V1.1：批量任务进度（Task 8）----
#
# BatchStatus / LeafBatchStatus 服务于批量启动端点（POST /api/projects/batch/start）
# 与批量进度轮询端点（GET /api/projects/batch/{batch_id}/progress）。
# 与 web/tasks.py 的 BatchTaskManager 配套：BatchTaskManager 维护内部状态字典，
# 通过 BatchStatus 暴露给路由层序列化为响应体。


class LeafBatchStatus(BaseModel):
    """批量任务中单个 leaf 的子状态。

    status 取值与 TaskManager.TaskStatus.status 对齐（除 idle）：
    pending（排队中）/ running（执行中）/ done（成功）/ failed（失败）/ cancelled（已取消）。
    failed 时 error 携带异常摘要，供前端展示失败原因。

    V2.1.4：新增 current_stage 字段，标识当前正在执行的阶段（extract/translate/embed）。
    """

    leaf: str
    status: str = "pending"
    error: str | None = None
    current_stage: str = ""


class BatchStatus(BaseModel):
    """批量任务总体进度。

    done/failed/running/pending 之和应等于 total（取消的 leaf 计入 failed，
    与 LeafBatchStatus.status=cancelled 对应），便于前端直接展示「N/M 完成」。
    leaf_statuses 以 leaf 路径为键，便于前端按目录树位置渲染子状态。

    V2.1.4：新增 current_stage / finished 字段，适配阶段串行模型。
    - current_stage：标识当前执行阶段（extract/translate/embed），阶段间切换时更新
    - finished：调度线程是否已结束（正常完成或取消后终止）。
      由于阶段串行模型在每阶段开始时重置 done/failed 计数器，
      前端不能仅靠 done+failed==total 判断完成，需结合 finished 字段。
    """

    batch_id: str
    total: int
    done: int = 0
    failed: int = 0
    running: int = 0
    pending: int = 0
    leaf_statuses: dict[str, LeafBatchStatus] = Field(default_factory=dict)
    current_stage: str = ""
    finished: bool = False


# ---- V1.1：单张/全部重提取（Task 12）----


class ReextractRequest(BaseModel):
    """重提取请求体：单张或全部。

    image_path 与 all 二者互斥：
    - all=True：重提取项目内所有图片（同步阻塞，可能较慢，V1.1 接受此权衡）
    - image_path 非 None：仅重提取指定单张图片

    两者同时给出（all=True 且 image_path 非 None）或同时为空
    （image_path=None 且 all=False）视为参数校验失败，路由层返回 422。
    字段名 all 与 Python 关键字不冲突（属性访问而非位置参数），保持与
    前端 JSON 约定一致。
    """

    image_path: str | None = None
    all: bool = False


class ReocrRequest(BaseModel):
    """V1.19.0：reocr 请求体，可选传 use_mask / dilate。"""

    use_mask: bool = False
    dilate: int | None = None  # 0-50 像素膨胀


class ReocrImageRequest(BaseModel):
    """V1.1.5：对单张图片的所有文字块重新 OCR 识别。"""

    image_path: str


class RetranslateRequest(BaseModel):
    """V1.1.5：对单张图片的所有文字块重新翻译。"""

    image_path: str


# ---- V2.4.1：目标块重做（重新提取 / 重新翻译）----


class ReworkRequest(BaseModel):
    """V2.4.1：单项目目标块重做请求。

    rework_type 取值：
    - "reextract"：对提取失败（无 text）的目标块重新 OCR
    - "retranslate"：对校正标记 + 翻译失败的目标块重新翻译
    """

    rework_type: str  # "reextract" | "retranslate"


class BatchReworkRequest(BaseModel):
    """V2.4.1：批量目标块重做请求（项目列表页选中多项目）。

    对所有选中项目的目标块执行同一重做类型（reextract / retranslate）。
    """

    leaf_paths: list[str]
    rework_type: str  # "reextract" | "retranslate"


class RewriteSummaryRequest(BaseModel):
    """V1.19.2：重写指定图片所在 chunk 的摘要（B7）。

    仅含 image_path 字段，路由层根据 image_path 查找目标图所在 chunk。
    """

    image_path: str


class ReembedRequest(BaseModel):
    """重嵌字请求体：可选携带块级字体与 bbox 覆盖。

    两个字段均为可选，缺省时回退到 TextBlock 已持久化的 font_path / embed_bbox，
    再回退到全局 font_path 与原始 bbox（embed_block 内部回退链）。

    - font_path: 块级字体路径，覆盖全局字体与 block.font_path；非 None 时
      路由层会先持久化到 block.font_path，保证下次重嵌字即使不传参数也能复用。
    - embed_bbox: 用户在校对界面拖拽后的新位置 [x1, y1, x2, y2]；非 None 时
      路由层会先持久化到 block.embed_bbox，保留 OCR 原始 bbox 用于复跑。

    类型与 TextBlock.embed_bbox 对齐，使用 tuple[float, float, float, float]；
    Pydantic v2 会自动把 JSON 数组转为 tuple，前端按 [x1, y1, x2, y2] 传值即可。

    V1.16：无字版模式由 Project.reference_project_path 持久化字段控制，
    不在请求体内重复传递；reembed_block 路由从 project 读取后透传给 embed_block。
    """

    font_path: str | None = None
    embed_bbox: tuple[float, float, float, float] | None = None


# ---- V1.16：无字版项目嵌字 ----


class ReferenceCandidate(BaseModel):
    """无字版项目候选项：可供当前项目选作嵌字底图来源的其他项目。

    与 ProjectSummary 字段对齐，便于前端复用现有项目列表渲染逻辑。
    """

    leaf: str
    stage: str = ""
    image_count: int = 0
    block_count: int = 0


class ReferenceCandidatesResponse(BaseModel):
    """无字版项目候选列表响应。

    candidates 为当前项目 root 下其他叶子文件夹（排除自身）；
    前端展示为下拉选择，让用户指定无字版项目。
    """

    candidates: list[ReferenceCandidate]
    current: str | None = None  # 当前已设置的 reference_project_path（leaf 或绝对路径）


class ReferenceProjectUpdate(BaseModel):
    """设置/清除无字版项目请求体。

    leaf 为 None 或空字符串表示清除当前项目的无字版关联；
    非 None 时被持久化到 Project.reference_project_path。
    嵌字阶段会从该项目读取同名图片作为底图，并自动跳过 inpaint。
    """

    leaf: str | None = None


# ---- V2.1.10：字体颜色过滤 ----

class BlockColorResponse(BaseModel):
    """V2.1.10：单块字体颜色提取响应。"""

    block_id: str
    color: list[int]  # [R, G, B]，0-255
    color_hex: str  # "#RRGGBB" 格式


class MatchColorRequest(BaseModel):
    """V2.1.10：按颜色匹配块请求体。"""

    block_id: str  # 基准块 ID
    tolerance: int = 30  # RGB 欧氏距离容差，默认 30


class MatchColorResponse(BaseModel):
    """V2.1.10：按颜色匹配块响应。"""

    matching_block_ids: list[str]
    color: list[int]  # 基准颜色 [R, G, B]
    color_hex: str
    count: int


class BatchBlockDeleteRequest(BaseModel):
    """V2.1.10：批量删除块请求体。"""

    block_ids: list[str]
