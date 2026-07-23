"""数据模型：ImageRecord、TranslationMeta、Project。

Project 是一个叶子文件夹的完整状态，生命周期：
    extracted → translated → embedded
每阶段结束写入 project.json，支持断点续做。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from ..exceptions import MangaTranslatorError
from .stage import KNOWN_STAGE_KEYS, StageSwitch
from .text_block import (
    ORIENTATION_HORIZONTAL,
    SOURCE_LANGUAGE,
    STAGE_APPROVED,
    STAGE_AWAITING_EMBED_REVIEW,
    STAGE_AWAITING_EXTRACT_REVIEW,
    STAGE_AWAITING_REVIEW,
    STAGE_CANCELLED,
    STAGE_EMBEDDED,
    STAGE_EXTRACTED,
    STAGE_TRANSLATED,
    STATUS_EXTRACTED,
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

    架构说明：add_block / add_block_with_reorder / _resolve_block_id 等
    BlockId 解析与块管理逻辑较重，当前内聚于 Project 便于状态一致性管理；
    未来若块管理复杂度继续增长，可拆出独立的 BlockIdService / BlockManager
    领域服务，Project 仅保留数据持有职责。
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
    # 项目级默认阶段开关；批量启动请求中的同名开关可覆盖该默认值
    stage_switches: dict[str, StageSwitch] = field(default_factory=dict)
    # V1.16：无字版项目路径（相对 root 或绝对路径），嵌字时从该项目读取同名图片作为底图。
    # None 表示不启用无字版模式，使用本项目原图嵌字（传统流程）。
    reference_project_path: str | None = None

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
            "stage_switches": {
                k: v.to_dict() for k, v in self.stage_switches.items()
            },
            "reference_project_path": self.reference_project_path,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Project:
        raw_stage = data.get("stage", "")
        stage = raw_stage if raw_stage == "" or raw_stage in _KNOWN_STAGES else ""
        # 反序列化阶段开关：仅保留 KNOWN_STAGE_KEYS 中的合法 key，
        # 防止外部输入注入未知阶段导致后续 runner 逻辑误判
        raw_switches = data.get("stage_switches") or {}
        stage_switches: dict[str, StageSwitch] = {}
        if isinstance(raw_switches, dict):
            for key, val in raw_switches.items():
                if key in KNOWN_STAGE_KEYS:
                    stage_switches[key] = StageSwitch.from_dict(
                        val if isinstance(val, dict) else None
                    )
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
            stage_switches=stage_switches,
            # V1.16：向后兼容，旧 project.json 无此字段时返回 None
            reference_project_path=data.get("reference_project_path"),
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

    def add_block(
        self,
        image_path: str,
        bbox: tuple[int, int, int, int],
        text: str = "",
        orientation: str = ORIENTATION_HORIZONTAL,
    ) -> TextBlock:
        """在指定图片上创建新 TextBlock 并追加到 image.blocks 末尾。

        自动生成 block_id（格式 blk_{img_idx:03d}_{new_block_idx:03d}），
        其中 img_idx 为该图片在 self.images 中的索引，
        new_block_idx 为该图现有 blocks 中最大 block_idx + 1。

        Args:
            image_path: 图片路径（与 ImageRecord.path 匹配）
            bbox: 像素坐标 [x1, y1, x2, y2]
            text: OCR 文字，默认空字符串
            orientation: 文字方向，默认 horizontal

        Returns:
            新创建的 TextBlock

        Raises:
            MangaTranslatorError: image_path 在 self.images 中不存在
        """
        # 按 path 查找目标 image 及其索引
        img_idx = -1
        image: ImageRecord | None = None
        for idx, img in enumerate(self.images):
            if img.path == image_path:
                img_idx = idx
                image = img
                break
        if image is None:
            raise MangaTranslatorError(f"图片不存在: {image_path}")

        # 从现有 block.id 解析出最大 block_idx（格式 blk_{img_idx:03d}_{block_idx:03d}）
        # 鲁棒处理：解析失败的 id 视作 0，不抛异常
        max_block_idx = -1
        for block in image.blocks:
            try:
                max_block_idx = max(max_block_idx, int(block.id.split("_")[-1]))
            except (ValueError, AttributeError):
                # id 格式不规范（如手动改过）则跳过，按 0 处理
                continue
        new_block_idx = max_block_idx + 1 if max_block_idx >= 0 else 0
        block_id = f"blk_{img_idx:03d}_{new_block_idx:03d}"

        block = TextBlock(
            id=block_id,
            image_path=image_path,
            bbox=bbox,
            text=text,
            orientation=orientation,
            status=STATUS_EXTRACTED,
            translation=None,
        )
        image.blocks.append(block)
        return block

    @staticmethod
    def _resolve_block_id(block_id: str, img_idx: int) -> str:
        """将 block_id 规范化为 blk_{img_idx:03d}_{block_idx:03d}。

        支持完整格式（如 blk_000_005）或仅编号（如 005）。
        编号必须在 0-999 范围内，以保持三位数补零格式。

        Raises:
            ValueError: 格式非法或编号超出范围
        """
        if not block_id:
            raise ValueError("block_id 不能为空")
        if block_id.startswith("blk_"):
            parts = block_id.split("_")
            if (
                len(parts) != 3
                or not parts[1].isdigit()
                or not parts[2].isdigit()
            ):
                raise ValueError(f"非法 block_id 格式: {block_id}")
            parsed_img_idx = int(parts[1])
            if parsed_img_idx != img_idx:
                raise ValueError(
                    f"block_id 中的图片索引 {parsed_img_idx} 与目标图片索引 {img_idx} 不匹配"
                )
            block_idx = int(parts[2])
        else:
            if not block_id.isdigit():
                raise ValueError(f"非法 block_id 格式: {block_id}")
            block_idx = int(block_id)
        if block_idx < 0 or block_idx > 999:
            raise ValueError(f"block_id 编号超出范围: {block_idx}")
        return f"blk_{img_idx:03d}_{block_idx:03d}"

    def add_block_with_reorder(
        self,
        block: TextBlock,
        image_path: str,
    ) -> TextBlock:
        """插入文字块；若 block.id 与已有块冲突，则将冲突块及后续块编号 +1 重排。

        block.id 为空/None 时自动顺延生成下一个编号；传入编号时支持完整格式
        blk_{img_idx:03d}_{block_idx:03d} 或仅三位数编号。

        Args:
            block: 待插入的文字块
            image_path: 图片路径（与 ImageRecord.path 匹配）

        Returns:
            插入后的 TextBlock（id 可能已被规范化）

        Raises:
            MangaTranslatorError: 图片不存在
            ValueError: block_id 格式非法或编号超出 0-999 范围
        """
        img_idx = -1
        image: ImageRecord | None = None
        for idx, img in enumerate(self.images):
            if img.path == image_path:
                img_idx = idx
                image = img
                break
        if image is None:
            raise MangaTranslatorError(f"图片不存在: {image_path}")

        if not block.id:
            max_block_idx = -1
            for existing in image.blocks:
                try:
                    max_block_idx = max(
                        max_block_idx, int(existing.id.split("_")[-1])
                    )
                except (ValueError, AttributeError):
                    continue
            new_block_idx = max_block_idx + 1 if max_block_idx >= 0 else 0
            if new_block_idx > 999:
                raise ValueError("编号超出范围：已无可用编号")
            block.id = f"blk_{img_idx:03d}_{new_block_idx:03d}"
        else:
            block.id = self._resolve_block_id(block.id, img_idx)
            desired_idx = int(block.id.split("_")[-1])
            for existing in image.blocks:
                try:
                    existing_idx = int(existing.id.split("_")[-1])
                except (ValueError, AttributeError):
                    continue
                if existing_idx >= desired_idx:
                    new_idx = existing_idx + 1
                    if new_idx > 999:
                        raise ValueError("编号超出范围：重排后超过 999")
                    existing.id = f"blk_{img_idx:03d}_{new_idx:03d}"

        block.image_path = image_path
        image.blocks.append(block)
        return block

    def remove_block(self, block_id: str) -> bool:
        """从对应 ImageRecord.blocks 列表移除指定 block。

        Returns:
            True 若找到并移除，False 若 block_id 不存在
        """
        for image in self.images:
            for block in image.blocks:
                if block.id == block_id:
                    image.blocks.remove(block)
                    return True
        return False
