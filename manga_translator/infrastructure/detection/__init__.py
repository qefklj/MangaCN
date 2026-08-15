"""V2.2.2：检测适配器包。

multimodel 流程已废弃，仅保留 PPOCRv6Det 用于 classic 流程的倾斜文本检测。
2.3.15 L4：新增 CTDDetectorBackend（comic-text-detector 适配，移出 core）。
"""
from .ctd_adapter import CTDDetectorBackend
from .ppocr_det import (
    PPOCRv6Det,    # PP-OCRv6 DB 文本检测
    TextPolygon,   # 多边形数据类
)

__all__ = [
    "CTDDetectorBackend", "PPOCRv6Det", "TextPolygon",
]