"""自定义异常层次结构。

所有业务异常都继承 MangaTranslatorError，便于 CLI/Web 层统一捕获。
"""


class MangaTranslatorError(Exception):
    """所有漫画汉化工具异常的基类。"""


# ---- 配置与环境 ----
class ConfigError(MangaTranslatorError):
    """配置文件读取或写入失败。"""


class ModelDownloadError(MangaTranslatorError):
    """OCR / 检测 / 修复模型下载失败。"""


# ---- OCR 与检测 ----
class OCRError(MangaTranslatorError):
    """OCR 识别失败。"""


class DetectionError(MangaTranslatorError):
    """文字区域检测失败。"""


# ---- 翻译 ----
class TranslationError(MangaTranslatorError):
    """翻译调用失败（网络、解析等）。"""


class OllamaConnectionError(TranslationError):
    """无法连接 Ollama 服务。"""


# ---- 嵌字 ----
class EmbeddingError(MangaTranslatorError):
    """嵌字渲染失败。"""


class FontLoadError(MangaTranslatorError):
    """字体加载失败。"""


# ---- 持久化 ----
class ProjectIOError(MangaTranslatorError):
    """项目文件读写失败。"""


class ProjectCorruptedError(ProjectIOError):
    """project.json 损坏，无法解析。"""


class PipelineCancelled(MangaTranslatorError):
    """流水线被用户中止。"""


class SystemOpenError(MangaTranslatorError):
    """系统文件管理器打开操作失败。"""
