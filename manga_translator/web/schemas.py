"""Pydantic v2 模型：Web API 请求体与响应体 schema。

使用 Pydantic 而非 dataclass，因为 FastAPI 自动校验与生成 OpenAPI 文档依赖它。
字段命名与 Project/TextBlock 数据模型保持一致，便于序列化转换。
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class ProgressResponse(BaseModel):
    """流水线进度轮询响应。"""

    stage: str
    current: int
    total: int
    message: str
    ratio: float
    task_status: str  # running | paused | done | failed | idle
    errors: list[str] = Field(default_factory=list)


class BlockUpdate(BaseModel):
    """块编辑请求体，所有字段可选，仅传需要修改的字段。"""

    text: str | None = None
    translation: str | None = None
    status: str | None = None
    bbox: list[int] | None = None  # [x1, y1, x2, y2]


class BatchBlockUpdate(BaseModel):
    """批量块更新请求体。"""

    block_ids: list[str]
    status: str | None = None  # 批量设置状态
    translation: str | None = None  # 批量清空时传 ""


class BlockResponse(BaseModel):
    """单个块的响应体。"""

    id: str
    image_path: str
    bbox: list[int]
    text: str
    translation: str | None
    status: str
    orientation: str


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


class PipelineConfig(BaseModel):
    """启动流水线的配置请求体。

    font_path 允许为 None：表示用 AppConfig.font_path 或内置字体，
    由 TaskManager 在执行前调用 resolve_font_path() 解析为真实路径，
    与 CLI 的 embed / run 命令保持一致行为。
    """

    ollama_url: str
    model: str
    context_size: int = 4096
    font_path: str | None = None
    inpainter_name: str = "white"
    inpainter_device: str = "auto"
    inpainter_models_dir: str | None = None
    output_format: str = "keep"
    orientation_override: str | None = None
    checkpoints: list[str] = Field(default_factory=list)  # ["extract", "review", "embed"]


class StartRequest(PipelineConfig):
    """启动流水线请求体，继承 PipelineConfig 并增加 checkpoints。"""

    pass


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


class ConfigResponse(BaseModel):
    """应用配置响应体。

    注意：API 字段名 `model` 对应 AppConfig.ollama_model（字段名不一致）。
    """

    ollama_url: str
    model: str
    context_size: int
    font_path: str | None = None
    models_dir: str | None = None
    inpainter_name: str = "white"
    inpainter_device: str = "auto"
    output_format: str = "keep"
    orientation_override: str | None = None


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


class OllamaTestRequest(BaseModel):
    """Ollama 连通性测试请求体。"""

    url: str


class OllamaTestResponse(BaseModel):
    """Ollama 连通性测试响应体。"""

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
