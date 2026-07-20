"""数据模型：TextBlock（单个文字块）与全局常量。

使用 dataclass 而非 pydantic，因为这些结构字段稳定、无外部验证需求，
且 dataclass 序列化更直观可控（适配 JSON 持久化）。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

# ---- 文字块状态机 ----
STATUS_EXTRACTED = "extracted"
STATUS_TRANSLATED = "translated"
STATUS_EMBEDDED = "embedded"
STATUS_FAILED = "failed"
STATUS_REVIEWED = "reviewed"   # 人工校对通过的单个块

# ---- 排版方向 ----
ORIENTATION_VERTICAL = "vertical"
ORIENTATION_HORIZONTAL = "horizontal"
ORIENTATION_AUTO = "auto"

# ---- 项目阶段 ----
STAGE_EXTRACTED = "extracted"
STAGE_TRANSLATED = "translated"
STAGE_EMBEDDED = "embedded"
STAGE_AWAITING_REVIEW = "awaiting_review"  # 翻译完成等待人工校对
STAGE_APPROVED = "approved"  # 校对通过，待嵌字
STAGE_AWAITING_EXTRACT_REVIEW = "awaiting_extract_review"  # 提取后暂停
STAGE_AWAITING_EMBED_REVIEW = "awaiting_embed_review"      # 嵌字后暂停
STAGE_CANCELLED = "cancelled"                              # 已取消

# 支持的图片扩展名
SUPPORTED_IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp"})

# 默认源/目标语言
SOURCE_LANGUAGE = "ja"
TARGET_LANGUAGE = "zh-CN"


@dataclass
class TextBlock:
    """单个文字块：一段原文 + 译文 + 在某张图上的位置。

    id 全局唯一，格式 blk_{image_idx}_{block_idx:03d}，便于排序与翻译回填。
    bbox 为像素坐标 (x1, y1, x2, y2)，左上角原点。
    """

    id: str
    image_path: str
    bbox: tuple[int, int, int, int]
    text: str
    orientation: str = ORIENTATION_HORIZONTAL
    translation: str | None = None
    status: str = STATUS_EXTRACTED
    error: str | None = None
    chunk_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """序列化为可 JSON 化的 dict（bbox 转 list）。"""
        d = asdict(self)
        d["bbox"] = list(self.bbox)
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TextBlock:
        """从 dict 反序列化（兼容 bbox 为 list 或 tuple）。"""
        bbox = data.get("bbox")
        if isinstance(bbox, list):
            bbox = tuple(bbox)
        return cls(
            id=data["id"],
            image_path=data["image_path"],
            bbox=tuple(bbox) if bbox else (0, 0, 0, 0),
            text=data.get("text", ""),
            orientation=data.get("orientation", ORIENTATION_HORIZONTAL),
            translation=data.get("translation"),
            status=data.get("status", STATUS_EXTRACTED),
            error=data.get("error"),
            chunk_id=data.get("chunk_id"),
        )

    @property
    def area(self) -> int:
        """文字块面积，嵌字时按面积降序处理避免重叠覆盖。"""
        x1, y1, x2, y2 = self.bbox
        return max(0, x2 - x1) * max(0, y2 - y1)
