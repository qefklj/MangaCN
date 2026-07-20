"""数据模型：ImageRecord、TranslationMeta、Project。

Project 是一个叶子文件夹的完整状态，生命周期：
    extracted → translated → embedded
每阶段结束写入 project.json，支持断点续做。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .text_block import (
    SOURCE_LANGUAGE,
    STAGE_APPROVED,
    STAGE_AWAITING_EMBED_REVIEW,
    STAGE_AWAITING_EXTRACT_REVIEW,
    STAGE_AWAITING_REVIEW,
    STAGE_CANCELLED,
    STAGE_EMBEDDED,
    STAGE_EXTRACTED,
    STAGE_TRANSLATED,
    TARGET_LANGUAGE,
    TextBlock,
)

# 默认 Ollama 端点
DEFAULT_OLLAMA_URL = "http://localhost:11434"
DEFAULT_CONTEXT_SIZE = 4096

# 已知的合法 stage 值，用于 from_dict 反序列化时校验
_KNOWN_STAGES = frozenset({
    STAGE_EXTRACTED,
    STAGE_TRANSLATED,
    STAGE_EMBEDDED,
    STAGE_AWAITING_REVIEW,
    STAGE_APPROVED,
    STAGE_AWAITING_EXTRACT_REVIEW,
    STAGE_AWAITING_EMBED_REVIEW,
    STAGE_CANCELLED,
})


@dataclass
class ImageRecord:
    """单张图片的记录，含其上所有 TextBlock。"""

    path: str  # 相对项目根的路径
    width: int = 0
    height: int = 0
    blocks: list[TextBlock] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "width": self.width,
            "height": self.height,
            "blocks": [b.to_dict() for b in self.blocks],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ImageRecord:
        return cls(
            path=data["path"],
            width=data.get("width", 0),
            height=data.get("height", 0),
            blocks=[TextBlock.from_dict(b) for b in data.get("blocks", [])],
        )


@dataclass
class TranslationMeta:
    """翻译过程的元信息，便于复跑与调试。"""

    ollama_url: str = DEFAULT_OLLAMA_URL
    model: str = ""
    context_size: int = DEFAULT_CONTEXT_SIZE
    chunk_count: int = 0
    translated_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TranslationMeta:
        return cls(
            ollama_url=data.get("ollama_url", DEFAULT_OLLAMA_URL),
            model=data.get("model", ""),
            context_size=data.get("context_size", DEFAULT_CONTEXT_SIZE),
            chunk_count=data.get("chunk_count", 0),
            translated_at=data.get("translated_at"),
        )


@dataclass
class Project:
    """一个叶子文件夹对应一个 Project。

    生命周期：extracted → translated → embedded。
    每阶段结束写入 project.json，支持断点续做。

    errors 持久化流水线各阶段捕获的异常信息（如 OllamaConnectionError），
    供 Web 工作台展示失败原因与断点续做使用；默认空列表，旧 project.json
    无该字段时反序列化亦得到空列表，保持向后兼容。
    """

    root_path: str
    source_language: str = SOURCE_LANGUAGE
    target_language: str = TARGET_LANGUAGE
    orientation_override: str | None = None
    created_at: str = ""
    updated_at: str = ""
    stage: str = ""
    images: list[ImageRecord] = field(default_factory=list)
    translation_meta: TranslationMeta = field(default_factory=TranslationMeta)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "root_path": self.root_path,
            "source_language": self.source_language,
            "target_language": self.target_language,
            "orientation_override": self.orientation_override,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "stage": self.stage,
            "images": [img.to_dict() for img in self.images],
            "translation_meta": self.translation_meta.to_dict(),
            "errors": self.errors,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Project:
        raw_stage = data.get("stage", "")
        stage = raw_stage if raw_stage == "" or raw_stage in _KNOWN_STAGES else ""
        return cls(
            root_path=data["root_path"],
            source_language=data.get("source_language", SOURCE_LANGUAGE),
            target_language=data.get("target_language", TARGET_LANGUAGE),
            orientation_override=data.get("orientation_override"),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
            stage=stage,
            images=[ImageRecord.from_dict(img) for img in data.get("images", [])],
            translation_meta=TranslationMeta.from_dict(
                data.get("translation_meta", {})
            ),
            errors=data.get("errors", []),
        )

    def all_blocks(self) -> list[TextBlock]:
        """扁平化所有图片的所有文字块。"""
        return [b for img in self.images for b in img.blocks]

    def block_by_id(self, block_id: str) -> TextBlock | None:
        """按 id 查找文字块。"""
        for img in self.images:
            for b in img.blocks:
                if b.id == block_id:
                    return b
        return None

    def update_block(self, block_id: str, **changes) -> bool:
        """更新指定文字块的字段，返回是否找到。"""
        block = self.block_by_id(block_id)
        if block is None:
            return False
        for k, v in changes.items():
            if hasattr(block, k):
                setattr(block, k, v)
        return True
