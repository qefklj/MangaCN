"""全局配置：CLI 与 Web 共享。

配置来源优先级（高到低）：
    1. CLI / Web 调用时显式传入的参数
    2. 工作区 `.manga_translator.toml`
    3. 用户目录 `~/.manga_translator/config.toml`
    4. 内置默认值

模型缓存默认放在工作区 `.models/` 下，避免占用 C 盘。
"""
from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

try:
    import tomllib  # Python 3.11+
    _HAS_TOMLIB = True
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]
    _HAS_TOMLIB = False

import tomli_w

from .exceptions import ConfigError
from .models.project import DEFAULT_CONTEXT_SIZE, DEFAULT_OLLAMA_URL

# 修复后端选项
INPAINTER_WHITE = "white"
INPAINTER_LAMA_MPE = "lama_mpe"
INPAINTER_LAMA_LARGE = "lama_large"
INPAINTER_BIG_LAMA_MANGA = "big_lama_manga"
INPAINTER_OPTIONS = (INPAINTER_WHITE, INPAINTER_LAMA_MPE, INPAINTER_LAMA_LARGE, INPAINTER_BIG_LAMA_MANGA)

# 输出格式
OUTPUT_FORMAT_KEEP = "keep"
OUTPUT_FORMAT_PNG = "png"
OUTPUT_FORMAT_JPEG = "jpeg"
OUTPUT_FORMAT_WEBP = "webp"
OUTPUT_FORMAT_OPTIONS = (OUTPUT_FORMAT_KEEP, OUTPUT_FORMAT_PNG, OUTPUT_FORMAT_JPEG, OUTPUT_FORMAT_WEBP)

# 优化器模式
OPTIMIZER_AUTO = "auto"
OPTIMIZER_OFF = "off"
OPTIMIZER_LOSSLESS = "lossless"
OPTIMIZER_LOSSY = "lossy"
OPTIMIZER_OPTIONS = (OPTIMIZER_AUTO, OPTIMIZER_OFF, OPTIMIZER_LOSSLESS, OPTIMIZER_LOSSY)

# 翻译后端
BACKEND_OLLAMA = "ollama"
BACKEND_DEEPSEEK = "deepseek"
BACKEND_QWEN = "qwen"
BACKEND_GPT = "gpt"
BACKEND_KIMI = "kimi"
BACKEND_OPTIONS = (BACKEND_OLLAMA, BACKEND_DEEPSEEK, BACKEND_QWEN, BACKEND_GPT, BACKEND_KIMI)

# 默认字体（包内内置）
DEFAULT_FONT_NAME = "NotoSansCJKsc-Regular.otf"


def _workspace_root() -> Path:
    """当前工作目录。"""
    return Path.cwd()


def _package_root() -> Path:
    """manga_translator 包安装目录（项目根）。"""
    return Path(__file__).resolve().parent.parent


def _user_config_path() -> Path:
    """用户级配置路径：~/.manga_translator/config.toml。"""
    return Path.home() / ".manga_translator" / "config.toml"


def _workspace_config_path() -> Path:
    """工作区级配置路径：./.manga_translator.toml。"""
    return _workspace_root() / ".manga_translator.toml"


def _default_models_dir() -> Path:
    """模型缓存默认目录：包安装目录 .models/（不受 CWD 影响）。"""
    return _package_root() / ".models"


@dataclass
class AppConfig:
    """应用配置。所有字段均可通过 TOML 覆盖。"""

    # Ollama
    ollama_url: str = DEFAULT_OLLAMA_URL
    ollama_model: str = "qwen2.5:7b"
    context_size: int = DEFAULT_CONTEXT_SIZE

    # V1.1.5：多翻译后端（Task 5）
    translator_backend: str = BACKEND_OLLAMA
    api_key: str = ""              # OpenAI 兼容 API Key
    api_base_url: str = ""         # OpenAI 兼容 API 基础地址
    api_model: str = ""            # OpenAI 兼容 API 模型名

    # OCR / 检测
    orientation: str = "auto"  # auto | vertical | horizontal
    manga_ocr_model: str = "kha-white/manga-ocr-base"

    # 嵌字
    inpainter: str = INPAINTER_WHITE
    font_path: str = ""  # 空字符串表示使用内置字体
    jpeg_quality: int = 100  # S2-6：与 embed 实际行为对齐（用户优先质量）
    # Phase 2 嵌字增强
    inpainter_device: str = "auto"              # auto | cuda | cpu
    output_format: str = OUTPUT_FORMAT_KEEP
    optimizer: str = OPTIMIZER_LOSSLESS
    # S0-1：默认空字符串，避免硬编码开发机路径。部署时通过 config.toml 或设置页配置。
    optimizer_tools_dir: str = ""
    webp_quality: int = 95
    png_lossy_quality: str = "90-99"

    # 路径
    models_dir: str = ""  # 空字符串表示使用默认 .models/
    hf_home: str = ""  # 空字符串表示使用 models_dir/hf

    # Web
    web_host: str = "127.0.0.1"
    web_port: int = 8000
    web_root: str = ""  # 空字符串表示使用 cwd
    # S2-9/S3-4：原硬编码在各模块的魔法数统一提到配置层
    task_max_workers: int = 2          # web/app.py TaskManager/BatchTaskManager 线程池大小
    http_timeout: float = 5.0          # translator/config 路由 HTTP 连接测试超时（秒）
    batch_poll_interval: float = 0.5   # BatchTaskManager 轮询间隔（秒）
    max_web_roots: int = 20            # web/routes/config.py 历史根目录列表最大长度
    # 多根目录列表：V1.3 起 Web 工作台支持挂载多个根目录，便于在多个漫画项目间切换。
    # 保留 web_root 用于旧 TOML 向后兼容：load_config 时若 web_roots 为空且 web_root 非空，
    # 会透明迁移 web_root 至 web_roots 首位，旧配置无需手动改写。
    web_roots: list[str] = field(default_factory=list)

    # Phase 3.1：Web 工作台独立运行模式新增字段
    inpainter_name: str = INPAINTER_WHITE  # 默认修复后端（Web 工作台使用，与 CLI 的 inpainter 字段并行）
    orientation_override: str | None = None  # 排版方向覆盖（None/auto/vertical/horizontal）
    # V1.17.8：LaMa 后端 bbox 向外扩展比例（提供上下文，0.03=3%）
    # 原 0.1（10%）导致嵌字后修复区域明显大于实际文字框，降到 0.03 既保留
    # 上下文又避免「背景过大」；前端设置页可调
    inpainter_expand_ratio: float = 0.03
    # V1.17.10：是否保留无字版中间产物（整图修复后、嵌字前的干净底图）
    # True 时保存到导出目录的 clean/ 子目录，供用户检查修复质量或单独使用
    # False 时仅在内存中处理，不落盘
    keep_clean_image: bool = False

    # V1.16：嵌字描边配置（黑白双层效果，无字版模式下尤其有用）
    # embed_stroke_width 默认 0 不描边，向后兼容旧调用方；
    # embed_stroke_color 以 "R,G,B" 字符串存储，便于 TOML 序列化与配置页输入框，
    # 嵌字阶段由 tasks 层解析为 tuple[int, int, int] 传给 TextRenderer。
    embed_stroke_width: int = 0
    embed_stroke_color: str = "255,255,255"

    # V1.1：导出文件夹命名规则（Task 3）
    # 默认后缀带前导空格「 [klj机翻]」是为了与 V1.0 实际使用习惯保持一致，
    # 避免导出目录与原漫画目录同名紧贴导致用户难以辨认
    export_prefix: str = ""
    export_suffix: str = " [klj机翻]"

    # 额外自由字段（透传，不强制 schema）
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """V1.16.10：strip 前缀首尾空格、rstrip 后缀尾部空格。

        两类空格问题：
        1. 后缀尾部空格 → FileNotFoundError：Windows 文件系统不允许目录名末尾
           空格，mkdir 自动 strip 末尾空格创建目录，但 pathlib 拼接路径保留
           原始空格字符串，save_image 写入路径与实际目录不一致。
        2. 前缀开头空格 → 资源管理器不显示：Windows 资源管理器显示目录名时
           会 strip 开头空格，导致 prefix 开头空格不可见，用户体验差
           （看起来前缀没生效）。

        处理策略：
        - export_prefix：strip() 去掉首尾空格（prefix 紧贴原名，无分隔需求）
        - export_suffix：rstrip() 仅去尾部空格，保留前导空格作为目录名分隔
          （如 "原名 [klj机翻]" 中前导空格分隔原名与后缀标记，资源管理器
          正常显示目录名中间空格）
        """
        self.export_prefix = self.export_prefix.strip()
        self.export_suffix = self.export_suffix.rstrip()

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("extra", None)
        d.update(self.extra)
        # 过滤 None 值：TOML 不支持 null，缺失字段在反序列化时使用 dataclass 默认值
        return {k: v for k, v in d.items() if v is not None}

    def to_toml(self) -> str:
        """序列化为 TOML 字符串。"""
        return tomli_w.dumps(self.to_dict())

    def effective_models_dir(self) -> Path:
        """实际使用的模型目录。"""
        return Path(self.models_dir) if self.models_dir else _default_models_dir()

    def effective_hf_home(self) -> Path:
        """Hugging Face 缓存目录。"""
        return Path(self.hf_home) if self.hf_home else self.effective_models_dir() / "hf"

    def effective_font_path(self) -> Path:
        """实际使用的字体路径：用户指定 > 内置字体。"""
        if self.font_path:
            return Path(self.font_path)
        return _builtin_font_path()

    def effective_web_root(self) -> Path:
        return Path(self.web_root) if self.web_root else _workspace_root()


def _builtin_font_path() -> Path:
    """内置字体路径：manga_translator/fonts/NotoSansCJKsc-Regular.otf。"""
    return Path(__file__).parent / "fonts" / DEFAULT_FONT_NAME


# 系统常见 CJK 字体回退路径（按优先级）
_SYSTEM_FONT_CANDIDATES = [
    # Windows
    "C:/Windows/Fonts/msyh.ttc",      # 微软雅黑
    "C:/Windows/Fonts/simhei.ttf",    # 黑体
    "C:/Windows/Fonts/simsun.ttc",    # 宋体
    "C:/Windows/Fonts/msyhbd.ttc",    # 微软雅黑粗
    # macOS
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    # Linux
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/wqy-zenhei/wqy-zenhei.ttc",
]


def resolve_font_path(config: AppConfig | None = None) -> Path:
    """解析可用的字体路径。

    优先级：
        1. config 中显式指定的 font_path
        2. 内置 Noto Sans CJK SC
        3. 系统常见 CJK 字体
    返回第一个存在的路径。若都不存在抛 ConfigError。
    """
    if config is not None and config.font_path:
        p = Path(config.font_path)
        if p.exists():
            return p
        # 用户显式指定但不存在，直接报错（不静默回退）
        raise ConfigError(f"配置指定的字体不存在: {p}")

    # 内置字体
    builtin = _builtin_font_path()
    if builtin.exists():
        return builtin

    # 系统字体回退
    for candidate in _SYSTEM_FONT_CANDIDATES:
        if Path(candidate).exists():
            return Path(candidate)

    raise ConfigError(
        "未找到可用的 CJK 字体。请：\n"
        "  1. 下载 Noto Sans CJK SC 放到 manga_translator/fonts/\n"
        "  2. 或在配置中指定 font_path\n"
        "  3. 或安装系统 CJK 字体（如 simhei.ttf）"
    )


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """浅合并：override 覆盖 base。"""
    out = dict(base)
    out.update(override)
    return out


def load_config(workspace_override: Path | None = None) -> AppConfig:
    """加载配置：默认值 < 用户配置 < 工作区配置。

    workspace_override 显式指定工作区配置文件路径（用于测试）。
    """
    data: dict[str, Any] = {}

    user_path = _user_config_path()
    if user_path.exists():
        try:
            with user_path.open("rb") as f:
                data = _merge(data, tomllib.load(f))
        except (OSError, tomllib.TOMLDecodeError) as e:
            raise ConfigError(f"读取用户配置失败 {user_path}: {e}") from e

    ws_path = workspace_override or _workspace_config_path()
    if ws_path.exists():
        try:
            with ws_path.open("rb") as f:
                data = _merge(data, tomllib.load(f))
        except (OSError, tomllib.TOMLDecodeError) as e:
            raise ConfigError(f"读取工作区配置失败 {ws_path}: {e}") from e

    cfg = _dict_to_config(data)
    # 透明迁移：旧版 TOML 仅写 web_root，加载时若 web_roots 为空则把 web_root 补到首位，
    # 避免老用户升级后 web_roots 丢失导致 Web 工作台找不到根目录
    if not cfg.web_roots and cfg.web_root:
        cfg.web_roots = [cfg.web_root]
    return cfg


def save_config(
    config: AppConfig,
    target: str = "workspace",
    workspace_override: Path | None = None,
) -> Path:
    """保存配置到指定位置。

    target: "user" | "workspace"
    返回实际写入的路径。
    """
    if target == "user":
        path = _user_config_path()
    elif target == "workspace":
        path = workspace_override or _workspace_config_path()
    else:
        raise ConfigError(f"未知配置目标: {target}")

    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("wb") as f:
            tomli_w.dump(config.to_dict(), f)
    except OSError as e:
        raise ConfigError(f"写入配置失败 {path}: {e}") from e
    return path


def _dict_to_config(data: dict[str, Any]) -> AppConfig:
    """从 dict 构造 AppConfig，未知字段塞入 extra。"""
    known = {f for f in AppConfig.__dataclass_fields__}
    known_data = {k: v for k, v in data.items() if k in known and k != "extra"}
    extra = {k: v for k, v in data.items() if k not in known}
    return AppConfig(**known_data, extra=extra)


def ensure_hf_home(config: AppConfig) -> None:
    """确保 HF_HOME 环境变量指向配置目录（在加载模型前调用）。

    同时设置 HF_ENDPOINT 指向国内镜像，避免直连 huggingface.co 超时。
    仅在未手动设置时覆盖，尊重用户已有环境变量。
    """
    hf_home = config.effective_hf_home()
    hf_home.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("HF_HOME", str(hf_home))
    # 同时设置 TRANSFORMERS_CACHE 兼容旧版
    os.environ.setdefault("TRANSFORMERS_CACHE", str(hf_home / "transformers"))
    # 国内镜像：huggingface.co 直连通常超时，hf-mirror.com 是官方推荐镜像
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
