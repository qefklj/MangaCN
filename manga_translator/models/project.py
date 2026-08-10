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
    STAGE_CORRECTED,
    STAGE_EMBEDDED,
    STAGE_EXTRACTED,
    STAGE_TRANSLATED,
    STATUS_EMBEDDED,
    STATUS_EXTRACTED,
    STATUS_FAILED,
    STATUS_TRANSLATED,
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
    STAGE_CORRECTED,
    STAGE_EMBEDDED,
    STAGE_AWAITING_REVIEW,
    STAGE_APPROVED,
    STAGE_AWAITING_EXTRACT_REVIEW,
    STAGE_AWAITING_EMBED_REVIEW,
    STAGE_CANCELLED,
})


@dataclass
class ImageRecord:
    """单张图片的记录，含其上所有 TextBlock。

    V2.0.7：新增 failed 字段，标记整图提取/嵌字失败。提取阶段整图失败时
    （DetectionError/OCRError），该图为 blocks=[] + failed=True；正常无文字
    的图为 blocks=[] + failed=False，两者可通过 failed 字段区分。
    """

    path: str  # 相对项目根的路径
    width: int = 0
    height: int = 0
    blocks: list[TextBlock] = field(default_factory=list)
    # V2.0.7：整图提取/嵌字失败标记。True 表示该图在提取或嵌字阶段整图失败
    # （blocks 为空且非"无文字"场景）；False 表示正常（含成功提取或确实无文字）
    failed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "width": self.width,
            "height": self.height,
            "blocks": [b.to_dict() for b in self.blocks],
            "failed": self.failed,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ImageRecord:
        return cls(
            path=data["path"],
            width=data.get("width", 0),
            height=data.get("height", 0),
            blocks=[TextBlock.from_dict(b) for b in data.get("blocks", [])],
            # V2.0.7：向后兼容，旧 project.json 无此字段时默认 False
            failed=data.get("failed", False),
        )


@dataclass
class TranslationMeta:
    """翻译过程的元信息，便于复跑与调试。"""

    ollama_url: str = DEFAULT_OLLAMA_URL
    model: str = ""
    context_size: int = DEFAULT_CONTEXT_SIZE
    chunk_count: int = 0
    translated_at: str | None = None
    # V1.19.2：记录上次翻译使用的分块策略（B5）
    # 供前端显示与 B6 整图重翻时判断是否复用旧摘要
    # 旧 project.json 无此字段时为空字符串（from_dict 用 get 默认值）
    last_chunk_strategy: str = ""
    # V1.19.2：翻译中断回滚时间戳（B8）
    # 翻译流程崩溃后，下次加载项目时检测到 marker 残留并执行回滚，
    # 回滚完成后记录此时间戳供前端 toast 通知用户。
    # None 表示未发生过中断回滚；旧 project.json 无此字段时为 None（向后兼容）
    interrupted_at: str | None = None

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
            # V1.19.2：旧 project.json 无此字段时为空字符串（向后兼容）
            last_chunk_strategy=data.get("last_chunk_strategy", ""),
            # V1.19.2：旧 project.json 无此字段时为 None（向后兼容）
            interrupted_at=data.get("interrupted_at"),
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
    # V2.0.7：各阶段完成时的统计快照，key 为阶段名（extract/translate/embed），
    # value 为该阶段的统计 dict。每个阶段完成时由 pipeline 函数计算并写入，
    # 重跑该阶段时覆盖。结构示例：
    # {
    #   "extract": {"total_images": 172, "success_images": 170,
    #               "fallback_block_ids": ["blk_016_001", "blk_019_003"],
    #               "failed_image_indices": [17, 23]},
    #   "translate": {"total_blocks": 680, "success_blocks": 678,
    #                 "failed_block_ids": ["blk_006_001", "blk_008_003"]},
    #   "embed": {"total_images": 170, "success_images": 168,
    #             "failed_image_indices": [17, 23]}
    # }
    # 旧 project.json 无此字段时为空 dict（向后兼容）
    stage_stats: dict[str, dict[str, Any]] = field(default_factory=dict)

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
            # V2.1.6：缓存字段，避免列表页展开 all_blocks()
            "image_count": len(self.images),
            "block_count": sum(len(img.blocks) for img in self.images),
            "translation_meta": self.translation_meta.to_dict(),
            "errors": self.errors,
            "stage_switches": {
                k: v.to_dict() for k, v in self.stage_switches.items()
            },
            "reference_project_path": self.reference_project_path,
            # V2.0.7：阶段统计快照
            "stage_stats": self.stage_stats,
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
            # V2.0.7：向后兼容，旧 project.json 无此字段时返回空 dict
            stage_stats=data.get("stage_stats", {}),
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


# ---- V2.0.7：阶段统计辅助函数 ----


def compute_extract_stats(project: Project) -> dict[str, Any]:
    """计算提取阶段的统计快照。

    在 extract() 函数尾部调用，基于当前 Project 状态聚合：
    - total_images: project.images 总数
    - success_images: 非失败图片数（failed=False）
    - fallback_block_ids: ocr_fallback=True 的块 ID 列表（完整格式 blk_xxx_xxx）
    - failed_image_indices: failed=True 的图片在 project.images 中的 1-based 索引列表

    Returns:
        统计 dict，写入 project.stage_stats["extract"]
    """
    fallback_block_ids = [b.id for b in project.all_blocks() if b.ocr_fallback]
    failed_image_indices = [
        idx + 1 for idx, img in enumerate(project.images) if img.failed
    ]
    success_images = len(project.images) - len(failed_image_indices)
    return {
        "total_images": len(project.images),
        "success_images": success_images,
        "fallback_block_ids": fallback_block_ids,
        "failed_image_indices": failed_image_indices,
    }


def compute_translate_stats(project: Project) -> dict[str, Any]:
    """计算翻译阶段的统计快照。

    在 translate() 函数尾部调用，基于当前 Project 状态聚合：
    - total_blocks: 全部块数
    - success_blocks: status=translated 的块数
    - failed_block_ids: status=failed 的块 ID 列表（完整格式 blk_xxx_xxx）

    注意：翻译阶段的 failed 块可能包含提取阶段就已 failed 的块（未进入翻译）。
    本函数不做区分，统计所有 status=failed 的块。若需精确区分，可结合
    chunk_id 是否非 None 判断（翻译阶段分配 chunk_id），但当前需求不要求。

    Returns:
        统计 dict，写入 project.stage_stats["translate"]
    """
    blocks = project.all_blocks()
    success_blocks = sum(1 for b in blocks if b.status == STATUS_TRANSLATED)
    failed_block_ids = [b.id for b in blocks if b.status == STATUS_FAILED]
    return {
        "total_blocks": len(blocks),
        "success_blocks": success_blocks,
        "failed_block_ids": failed_block_ids,
    }


def compute_embed_stats(project: Project) -> dict[str, Any]:
    """计算嵌字阶段的统计快照。

    在 embed() 函数尾部调用，基于当前 Project 状态聚合：
    - total_images: 参与嵌字的图片数
    - success_images: 参与嵌字且未整图失败的图片数
    - failed_image_indices: 参与嵌字且 failed=True 的图片 1-based 索引列表

    V2.3.9：color_block_ids（SD 修复后检出色块的编号列表）不在此计算，
    由 embed() 在调用后注入本函数返回的 dict（embed 层收集 fill_many 回传的
    report_id 并去掉 blk_ 前缀）。

    参与嵌字的图片判定（排除翻译阶段失败但未进入嵌字的图片）：
    - 含 STATUS_EMBEDDED 块的图片（嵌字成功），或
    - 含 STATUS_FAILED 块且 img.failed=True 的图片（嵌字整图失败）
    排除：提取阶段整图失败的图片（blocks=[] 不含任何块）；
          翻译阶段失败但未进入嵌字的图片（块 status=STATUS_FAILED 但
          img.failed=False，因为嵌字阶段未处理它不会设置 failed=True）。

    Returns:
        统计 dict，写入 project.stage_stats["embed"]
    """
    embed_images = []
    for idx, img in enumerate(project.images):
        has_embedded = any(b.status == STATUS_EMBEDDED for b in img.blocks)
        has_failed_block = any(b.status == STATUS_FAILED for b in img.blocks)
        # 含嵌字成功块，或（含失败块且整图标记失败）
        # 后者排除翻译阶段失败的图片（img.failed=False）
        if has_embedded or (has_failed_block and img.failed):
            embed_images.append((idx, img))

    failed_image_indices = [
        idx + 1 for idx, img in embed_images if img.failed
    ]
    success_images = len(embed_images) - len(failed_image_indices)
    return {
        "total_images": len(embed_images),
        "success_images": success_images,
        "failed_image_indices": failed_image_indices,
    }
