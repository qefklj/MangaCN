"""PP-OCRv6 文本检测 ONNX 适配器。

模型：PP-OCRv6_medium_det.onnx (60MB)
来源：PaddleOCR PP-OCRv6 medium 检测模型
架构：DB (Differentiable Binarization) 文本检测头

V2.2.0 新流程二级精准切分器，在气泡区域内做 DB 文本检测，
输出文本多边形（用于与 YOLOv8m-Seg mask 合并）。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image
from shapely.geometry import Polygon

from manga_translator.config import load_config
from manga_translator.exceptions import DetectionError
from manga_translator.infrastructure.inpainter._onnx_utils import (
    create_onnx_session,
    pick_onnx_providers,
)

logger = logging.getLogger(__name__)

# 归一化参数（PaddleOCR PP-OCRv6 标准，ImageNet 值）
_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)

# 推理尺寸限制
_MIN_SHORT_SIDE = 960
_MAX_LONG_SIDE = 1920


@dataclass(frozen=True)
class TextPolygon:
    """PP-OCRv6 Det 检测到的单个文本多边形。

    Attributes:
        polygon: 多边形顶点，形状 (K, 2) int32 数组，K≥4
                 顶点按顺序排列，坐标为输入子图的像素坐标
                 （若 detect() 传入 offset，则为还原后的全图坐标）
        score: 该多边形区域的平均概率图值 0.0~1.0
    """
    polygon: np.ndarray  # (K, 2) int32
    score: float


class PPOCRv6Det:
    """PP-OCRv6 DB 文本检测器。

    用法：
        det = PPOCRv6Det()
        polygons = det.detect(sub_image)
        # 或传入 offset 还原到全图坐标
        polygons = det.detect(sub_image, offset=(bubble_x1, bubble_y1))
    """

    def __init__(
        self,
        model_path: Path | str | None = None,
        device: str = "auto",
        thresh: float = 0.2,
        box_thresh: float = 0.45,
        unclip_ratio: float = 1.4,
        max_candidates: int = 3000,
        min_area: int = 10,
        apply_unclip: bool = True,
    ) -> None:
        """初始化检测器（懒加载）。

        默认参数对齐官方 inference.yml：
            thresh=0.2, box_thresh=0.45, unclip_ratio=1.4, max_candidates=3000

        Args:
            model_path: ONNX 模型路径。None 则按 config 解析
                        .models/detection/PP-OCRv6_medium_det.onnx
            device: "auto" | "cuda" | "cpu"
            thresh: 二值化阈值（像素级），官方默认 0.2
            box_thresh: 单框平均分阈值，低于此值丢弃，官方默认 0.45
            unclip_ratio: 多边形扩张比例，官方默认 1.4
            max_candidates: contour 最大候选数，官方默认 3000
            min_area: 最小多边形面积过滤，默认 10 像素
            apply_unclip: 是否执行 unclip 扩张。True 用于 OCR 识别（需包含
                          完整字符边缘）；False 用于精准定位（倾斜文本检测
                          等场景，输出原始 contour 不扩张）
        """
        self._device = device
        self._thresh = thresh
        self._box_thresh = box_thresh
        self._unclip_ratio = unclip_ratio
        self._max_candidates = max_candidates
        self._min_area = min_area
        self._apply_unclip = apply_unclip
        self._model_path = self._resolve_model_path(model_path)
        self._sess: Any = None

    @staticmethod
    def _resolve_model_path(model_path: Path | str | None) -> Path:
        """解析模型路径：显式传入 > config 默认。"""
        if model_path is not None:
            return Path(model_path)
        cfg = load_config()
        models_dir = Path(cfg.effective_models_dir())
        return models_dir / "detection" / "PP-OCRv6_medium_det" / "PP-OCRv6_medium_det.onnx"

    def _ensure_loaded(self) -> None:
        """懒加载 ONNX 会话。"""
        if self._sess is not None:
            return
        if not self._model_path.is_file():
            raise DetectionError(
                f"PP-OCRv6 检测模型文件不存在: {self._model_path}。"
                f"请从 PaddleOCR PP-OCRv6 导出 ONNX。"
            )
        providers = pick_onnx_providers(self._device)
        self._sess = create_onnx_session(self._model_path, providers)
        logger.info(
            "PPOCRv6Det 已加载 (device=%s, providers=%s)",
            self._device,
            self._sess.get_providers(),
        )

    def detect(
        self,
        image: Image.Image,
        offset: tuple[int, int] = (0, 0),
    ) -> list[TextPolygon]:
        """检测文本多边形。

        Args:
            image: PIL RGB 子图（通常是气泡区域裁剪图）
            offset: 子图在全图中的左上角偏移 (x_offset, y_offset)，
                    传入后多边形坐标会加上偏移还原到全图坐标系。
                    默认 (0, 0) 表示子图局部坐标。

        Returns:
            List[TextPolygon]，每个多边形已 unclip 扩张。
            空检测返回空列表。

        Raises:
            DetectionError: 模型加载失败或推理失败
        """
        self._ensure_loaded()
        if image.mode != "RGB":
            image = image.convert("RGB")

        orig_w, orig_h = image.size
        input_tensor, ratio = self._preprocess(image, orig_w, orig_h)

        try:
            outputs = self._sess.run(None, {"x": input_tensor})
        except Exception as e:
            raise DetectionError(f"PP-OCRv6 Det 推理失败: {e}") from e

        prob_map = outputs[0][0, 0]  # (H, W) float32
        # resize 概率图回原图尺寸
        prob_map = cv2.resize(prob_map, (orig_w, orig_h), interpolation=cv2.INTER_LINEAR)

        return self._postprocess(prob_map, orig_w, orig_h, offset)

    def _preprocess(
        self, image: Image.Image, orig_w: int, orig_h: int
    ) -> tuple[np.ndarray, float]:
        """预处理：等比缩放到短边 960 + BGR + 标准化。

        官方 inference.yml 要求 BGR 通道顺序（img_mode: BGR），
        配合 RGB 的 mean/std（这是 PP-OCR 训练的"错配"约定）。
        若用 RGB 输入会与训练分布完全不同，导致检测失败。

        Returns:
            input_tensor: (1, 3, H, W) float32，BGR 通道顺序
            ratio: 缩放比例（原图 → 推理图）
        """
        # 等比缩放：短边到 960，长边不超过 1920
        ratio = _MIN_SHORT_SIDE / min(orig_w, orig_h)
        if max(orig_w, orig_h) * ratio > _MAX_LONG_SIDE:
            ratio = _MAX_LONG_SIDE / max(orig_w, orig_h)

        new_w = int(round(orig_w * ratio))
        new_h = int(round(orig_h * ratio))
        # 对齐到 32 倍数（DB 模型下采样 5 次要求）
        new_w = max(32, (new_w // 32) * 32)
        new_h = max(32, (new_h // 32) * 32)

        resized = image.resize((new_w, new_h), Image.BILINEAR)
        arr = np.asarray(resized, dtype=np.float32) / 255.0  # (H, W, 3) RGB
        # RGB → BGR（官方训练约定）
        arr = arr[:, :, ::-1]
        arr = (arr - _MEAN) / _STD  # 标准化
        arr = arr.transpose(2, 0, 1)  # (3, H, W)
        input_tensor = arr[np.newaxis, ...]  # (1, 3, H, W)
        return input_tensor, ratio

    def _postprocess(
        self,
        prob_map: np.ndarray,  # (H, W) float32，已 resize 回原图尺寸
        orig_w: int,
        orig_h: int,
        offset: tuple[int, int],
    ) -> list[TextPolygon]:
        """DB 后处理：二值化 → findContours → unclip → box_thresh 过滤。

        对齐官方 DBPostProcess：thresh=0.2, box_thresh=0.45, unclip_ratio=1.4,
        max_candidates=3000。box_thresh 是关键——对每个 contour 计算扩张前
        区域内的平均 score，低于 box_thresh 丢弃，能有效滤除噪声框。

        注意：PP-OCRv6 ONNX 模型已在末端做了 sigmoid（见 inference.json
        中 /DBHead/Head/ 节点的 1.sigmoid → fetch），输出即为概率值 [0,1]，
        此处无需再做 sigmoid，否则会把所有值压到 ≥0.5 导致全图都是前景。
        """
        # 二值化（prob_map 已是 sigmoid 后的概率）
        binary = (prob_map > self._thresh).astype(np.uint8) * 255

        # findContours
        contours, _ = cv2.findContours(
            binary, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE
        )

        # 官方 max_candidates 限制： contour 数量过多时按面积排序取前 N
        if len(contours) > self._max_candidates:
            contours = sorted(
                contours, key=cv2.contourArea, reverse=True
            )[: self._max_candidates]

        x_offset, y_offset = offset
        polygons: list[TextPolygon] = []

        for contour in contours:
            # 面积过滤
            area = cv2.contourArea(contour)
            if area < self._min_area:
                continue

            # contour 点数过少跳过
            if len(contour) < 3:
                continue

            points = contour.reshape(-1, 2).astype(np.float32)

            # 官方 DBPostProcess 先计算 contour 原始区域的平均 score，
            # 低于 box_thresh 直接丢弃（在 unclip 之前判断）
            raw_score = _compute_region_score(prob_map, points, orig_w, orig_h)
            if raw_score < self._box_thresh:
                continue

            # unclip 扩张（可选，倾斜文本检测场景需关闭以获取精准 contour）
            if self._apply_unclip:
                expanded = _unclip(points, self._unclip_ratio)
                if expanded is None or len(expanded) < 3:
                    continue
            else:
                expanded = points

            # V2.2.0 Spec6：unclip 扩张后多边形可能超出子图边界（负值或 >orig_w/orig_h），
            # 直接加 offset 会导致 sub_bbox 不准确（负值使收紧后 bbox 反而变大）。
            # 先 clamp 到子图边界 [0, orig_w] / [0, orig_h]，再加 offset 还原到全图坐标。
            expanded[:, 0] = np.clip(expanded[:, 0], 0, orig_w)
            expanded[:, 1] = np.clip(expanded[:, 1], 0, orig_h)
            expanded[:, 0] += x_offset
            expanded[:, 1] += y_offset

            polygons.append(
                TextPolygon(
                    polygon=expanded.astype(np.int32),
                    score=raw_score,
                )
            )

        return polygons


def _sigmoid(x: np.ndarray) -> np.ndarray:
    """数值稳定的 sigmoid。"""
    return 1.0 / (1.0 + np.exp(-np.clip(x, -50, 50)))


def _unclip(points: np.ndarray, ratio: float) -> np.ndarray | None:
    """Vatti 多边形扩张。

    Args:
        points: (K, 2) 原始多边形顶点
        ratio: 扩张比例

    Returns:
        (M, 2) 扩张后的多边形顶点，或 None（扩张失败）
    """
    try:
        poly = Polygon(points)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if poly.is_empty or poly.area < 1:
            return None

        # PP-OCR unclip 距离公式: distance = perimeter * ratio / (2 * pi)
        distance = poly.length * ratio / (2 * np.pi)
        expanded = poly.buffer(distance)
        if expanded.is_empty:
            return None

        # 简化顶点（减少后续计算）
        simplified = expanded.simplify(tolerance=2.0)
        if simplified.is_empty or not simplified.exterior:
            return None

        coords = np.array(simplified.exterior.coords[:-1], dtype=np.float32)
        if len(coords) < 3:
            return None
        return coords
    except (ValueError, OSError, TypeError):
        # shapely 几何运算失败（自相交等），返回 None 跳过该 contour
        return None


def _compute_region_score(
    prob_map: np.ndarray,  # (H, W)
    polygon: np.ndarray,   # (K, 2)
    width: int,
    height: int,
) -> float:
    """计算多边形区域内的平均概率值。"""
    mask = np.zeros((height, width), dtype=np.uint8)
    cv2.fillPoly(mask, [polygon.astype(np.int32)], 1)
    if mask.sum() == 0:
        return 0.0
    return float(prob_map[mask > 0].mean())