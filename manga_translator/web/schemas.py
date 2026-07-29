"""Pydantic v2 模型：Web API 请求体与响应体 schema。

使用 Pydantic 而非 dataclass，因为 FastAPI 自动校验与生成 OpenAPI 文档依赖它。
字段命名与 Project/TextBlock 数据模型保持一致，便于序列化转换。
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class ProgressResponse(BaseModel):
    """流水线进度轮询响应。

    V1.17 新增 error_detail：失败时携带原始异常 message，供前端按关键词
    分类弹窗（上下文超限 / 模型下载失败 / Ollama 连接失败 等）。
    """

    stage: str
    current: int
    total: int
    message: str
    ratio: float
    task_status: str  # running | paused | done | failed | idle
    errors: list[str] = Field(default_factory=list)
    error_detail: str | None = None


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
    # V1.19.0
    ocr_use_mask: bool = True
    ocr_mask_dilate: int = 5
    translation_think_mode: bool = False
    translation_timeout: int = 2
    # V2.0.3：OCR 后端选择透传（首次 extract 路径需要）
    # 缺省 None 表示用 AppConfig.ocr_backend，避免前端不传时回退到 manga_ocr
    ocr_backend: str | None = None
    # V2.0.4.3：bbox 重叠抑制包含阈值（透传给 Detector）
    bbox_contain_threshold: float = 0.8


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
    # V1.17.10：是否保留无字版中间产物
    keep_clean_image: bool = False
    # V1.1：导出命名配置，默认值与 AppConfig 保持一致
    export_prefix: str = ""
    export_suffix: str = " (lkj机翻)"
    # V1.1.5：多翻译后端配置（Task 5）
    translator_backend: str = "ollama"
    api_key: str = ""
    api_base_url: str = ""
    api_model: str = ""
    # V1.19.0
    ocr_use_mask: bool = True
    ocr_mask_dilate: int = 5
    translation_think_mode: bool = False
    translation_timeout: int = 2
    # V1.19.4：OCR 后端选择
    ocr_backend: str = "manga_ocr"
    # V2.0.4.3：bbox 重叠抑制包含阈值
    bbox_contain_threshold: float = 0.8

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
    translation_think_mode: bool | None = None
    translation_timeout: int | None = None
    # V1.19.4：OCR 后端选择，None 表示不更新
    ocr_backend: str | None = None
    # V2.0.4.3：bbox 重叠抑制包含阈值，None 表示不更新
    bbox_contain_threshold: float | None = None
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


class FontTestRequest(BaseModel):
    """字体文件测试请求体。"""

    path: str


class FontTestResponse(BaseModel):
    """字体文件测试响应体。"""

    ok: bool
    family: str | None = None
    error: str | None = None


class CudaCheckResponse(BaseModel):
    """V1.17.6：CUDA 环境诊断响应体。

    供设置页「检测 CUDA 环境」可视化面板使用，集中返回 onnxruntime / torch / paddle
    的 CUDA 支持信息，帮助用户诊断「已装 onnxruntime-gpu 但 Web 服务未检测到」
    的环境不一致问题（通常是 Web 服务使用了不同的 Python 环境）。

    V2.0.3：新增 paddle 字段，检测 paddlepaddle-gpu 是否可用。
    paddleocr_vl 后端依赖 paddlepaddle-gpu，独立于 onnxruntime（LaMa inpainting 用）。
    """

    python_path: str
    onnxruntime_version: str | None = None
    providers: list[str] = []
    cuda_available: bool = False
    torch_cuda_available: bool | None = None
    gpu_name: str | None = None
    error: str | None = None
    # V2.0.3：paddlepaddle-gpu 检测（paddleocr_vl 后端依赖）
    paddle_version: str | None = None
    paddle_cuda_available: bool | None = None
    paddle_device_count: int | None = None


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
    """

    leaf: str
    status: str = "pending"
    error: str | None = None


class BatchStatus(BaseModel):
    """批量任务总体进度。

    done/failed/running/pending 之和应等于 total（取消的 leaf 计入 failed，
    与 LeafBatchStatus.status=cancelled 对应），便于前端直接展示「N/M 完成」。
    leaf_statuses 以 leaf 路径为键，便于前端按目录树位置渲染子状态。
    """

    batch_id: str
    total: int
    done: int = 0
    failed: int = 0
    running: int = 0
    pending: int = 0
    leaf_statuses: dict[str, LeafBatchStatus] = Field(default_factory=dict)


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
