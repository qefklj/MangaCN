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
STAGE_CORRECTED = "corrected"  # AI 校正完成
STAGE_AWAITING_EXTRACT_REVIEW = "awaiting_extract_review"  # 提取后暂停
STAGE_AWAITING_EMBED_REVIEW = "awaiting_embed_review"      # 嵌字后暂停
STAGE_CANCELLED = "cancelled"                              # 已取消
STAGE_FAILED = "failed"                                    # 嵌字/流水线失败（V1.17.6）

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

    embed_bbox 用于嵌字阶段：当用户在校对界面手动调整了文字块覆盖区域时，
    把调整后的 bbox 持久化到 embed_bbox 而非覆盖原 bbox，既保留原始 OCR 区域
    用于复跑，又让嵌字按用户校正后的位置渲染。

    font_path 用于块级字体覆盖：若非 None，嵌字使用该字体而非全局 font_path，
    支持同一项目内混排多种字体（如对白用宋体、标题用黑体）。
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
    # 嵌字时使用的覆盖 bbox；None 表示沿用原 bbox，避免覆盖 OCR 原始区域
    embed_bbox: tuple[float, float, float, float] | None = None
    # 块级字体路径；None 表示继承全局 font_path
    font_path: str | None = None
    # V1.19.0 新增：mask PNG 相对路径（相对叶子文件夹根目录）
    mask_path: str | None = None
    # V2.0.4.3 新增：VL/PaddleOCR 空识别回退 manga-ocr 标记
    # True 表示该块原后端识别为空，已回退 manga-ocr 识别；False 表示未发生回退
    ocr_fallback: bool = False
    # V2.0.4.4 新增：mask 过期标签
    # True 表示 mask 需重新生成（bbox/embed_bbox 变更或新建块未跑检测）
    # re-OCR 和嵌字阶段检测到 True 时重生成 mask 并清除标签
    mask_dirty: bool = False
    # V2.1.9 新增：AI 校正标记
    # 由 correct 阶段写入，值为 "含日文" / "含英文" / "含数字" 等，多个用逗号分隔
    # None 表示未标记或已通过校正
    review_flag: str | None = None
    # V2.2.0 新增：新流程元数据
    # 文字类型，"dialogue"（对话气泡内）或 "sfx"（气泡外特效字）
    # 旧流程默认 None；新流程由 recognize_with_route 写入
    text_type: str | None = None
    # 一级检测器置信度（RT-DETR score），旧流程默认 None
    detection_confidence: float | None = None
    # OCR 识别置信度（Qwen-VL 投票一致率），旧流程默认 None
    ocr_confidence: float | None = None

    def to_dict(self) -> dict[str, Any]:
        """序列化为可 JSON 化的 dict（bbox / embed_bbox 转 list）。"""
        d = asdict(self)
        d["bbox"] = list(self.bbox)
        if self.embed_bbox is not None:
            d["embed_bbox"] = list(self.embed_bbox)
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TextBlock:
        """从 dict 反序列化（兼容 bbox 为 list 或 tuple）。"""
        bbox = data.get("bbox")
        if isinstance(bbox, list):
            bbox = tuple(bbox)
        # embed_bbox 同样兼容 list / tuple，旧 project.json 无该字段时为 None
        embed_bbox = data.get("embed_bbox")
        if isinstance(embed_bbox, list):
            embed_bbox = tuple(embed_bbox)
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
            embed_bbox=embed_bbox,
            font_path=data.get("font_path"),
            mask_path=data.get("mask_path"),
            ocr_fallback=data.get("ocr_fallback", False),
            mask_dirty=data.get("mask_dirty", False),
            review_flag=data.get("review_flag"),
            # V2.2.0 新增：旧 project.json 无这些字段时默认 None
            text_type=data.get("text_type"),
            detection_confidence=data.get("detection_confidence"),
            ocr_confidence=data.get("ocr_confidence"),
        )

    @property
    def area(self) -> int:
        """文字块面积，嵌字时按面积降序处理避免重叠覆盖。"""
        x1, y1, x2, y2 = self.bbox
        return max(0, x2 - x1) * max(0, y2 - y1)
