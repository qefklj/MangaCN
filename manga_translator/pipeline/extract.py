"""阶段1：Extract（提取）。

扫描叶子文件夹的所有图片 → 检测文字区域 → OCR 识别 → 构建 TextBlock。
幂等：已有 project.json 且 stage="extracted" 时跳过（除非 force=True）。
单块 OCR 失败不中断流程，标记 status="failed"。
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Callable

import cv2
import numpy as np
from PIL import Image

from ..core.clean_crop import make_clean_crop
from ..core.detector import Detector, TextRegion
from ..core.manga_ocr import OCR
from ..core.paddle_ocr_v4 import PaddleOCREngine
from ..core.paddle_ocr_v6 import PaddleOCRV6Engine  # V2.2.0 Spec 4 新增
from ..core.paddle_ocr_vl import PaddleOCRVLEngine
from ..core.qwen_vl_ocr import QwenVLOCR, QwenVLResult, RoutedRecognitionResult
from ..core.text_type_judger import judge_text_type
from ..infrastructure.detection import (
    PPOCRv6Det,
    TextPolygon,
)
from ..storage.mask_store import save_mask, save_mask_to_db
from ..exceptions import (
    DetectionError,
    MangaTranslatorError,
    OCRError,
    PipelineCancelled,
)
from ..models.project import ImageRecord, Project
from ..models.text_block import (
    ORIENTATION_AUTO,
    ORIENTATION_HORIZONTAL,
    ORIENTATION_VERTICAL,
    STATUS_EXTRACTED,
    STATUS_FAILED,
    STAGE_EXTRACTED,
    TextBlock,
)
from ..storage.project_store import load_project, save_project
from .utils import ProgressTracker, scan_images

logger = logging.getLogger(__name__)


def expand_bbox(
    bbox: tuple[int, int, int, int] | list[int],
    img_w: int,
    img_h: int,
    expand_ratio: float,
) -> tuple[int, int, int, int]:
    """按短边比例向外扩边，clamp 到图像边界（碰边停止）。

    V2.0.4.3：公开函数，供 extract.py 内部和 reocr 路由（web 层）共同使用。
    V2.0.4.7：扩边算法改为按短边计算（旧版按各自边长计算）。
    bbox 接受 tuple 或 list（block.bbox 是 list，TextRegion.bbox 是 tuple）。

    扩边仅影响识别裁剪范围，不影响 TextBlock.bbox 和 mask 贴回。
    扩边后的 bbox 用于 img.crop() 传给识别引擎；TextBlock.bbox 仍用原始 bbox。

    算法（V2.0.4.7 按短边）：
    - 取 bbox 短边 short = min(w, h)
    - 扩边量 pad = int(short * expand_ratio)
    - 四条边各扩 pad 像素（x1/x2 各减/加 pad，y1/y2 各减/加 pad）
    - 示例：50×200 bbox，expand_ratio=1.0 → short=50，pad=50 → 150×300

    Args:
        bbox: (x1, y1, x2, y2) 像素坐标，接受 tuple 或 list
        img_w: 图像宽度（用于 clamp 右边界）
        img_h: 图像高度（用于 clamp 下边界）
        expand_ratio: 扩边比例（按短边），0=不扩边，1.0=每边扩 1 倍短边

    Returns:
        扩边后的 (x1, y1, x2, y2) tuple，clamp 到 [0, img_w] / [0, img_h]
    """
    if expand_ratio <= 0:
        return tuple(bbox)  # type: ignore[return-value]
    x1, y1, x2, y2 = bbox
    w = x2 - x1
    h = y2 - y1
    # V2.0.4.7：按短边计算扩边量（旧版 dx=int(w*ratio), dy=int(h*ratio)）
    # 短边对齐扩边保证竖排窄框也能获得足够的上下文宽度
    short = min(w, h)
    pad = int(short * expand_ratio)
    return (
        max(0, x1 - pad),
        max(0, y1 - pad),
        min(img_w, x2 + pad),
        min(img_h, y2 + pad),
    )


def extract(
    leaf_folder: str | Path,
    orientation_override: str | None = None,
    detector: Detector | None = None,
    ocr: OCR | None = None,
    progress: ProgressTracker | None = None,
    force: bool = False,
    dilate_px: int = 5,
    ocr_use_mask: bool = True,  # V1.19.0：是否使用 mask 引导 OCR
    ocr_backend: str = "manga_ocr",  # V1.19.4：OCR 后端选择
    paddle_vl_engine: PaddleOCRVLEngine | None = None,  # V1.19.4：PaddleOCR-VL 引擎
    paddle_engine: PaddleOCREngine | None = None,  # V2.0.4.3 新增
    vl_expand_ratio: float = 0.1,                  # V2.0.4.3 新增
    # V2.2.3：bbox 重叠合并阈值，透传给 Detector（原 V2.0.4.3 抑制策略已改为并集合并）
    bbox_contain_threshold: float = 0.5,
    # V2.4.7：微小 bbox 过滤比例（相对图片短边），透传给 Detector，0=禁用
    bbox_min_side_ratio: float = 0.005,
    # V2.0.4.4：Qwen3-VL OCR 后端（整图检测+识别，不走 comic-text-detector）
    qwen_vl_ocr: QwenVLOCR | None = None,
    ppocr_v6_engine: PaddleOCRV6Engine | None = None,
    # V2.2.2：classic 流程倾斜文本检测
    ppocr_det: PPOCRv6Det | None = None,
    enable_skew_detection: bool = False,
    skew_angle_threshold: float = 5.0,
    # V2.3.6：文字类型判定去四角比例（透传 judge_text_type）
    corner_trim_ratio: float = 0.2,
) -> Project:
    """对叶子文件夹执行提取阶段。

    Args:
        leaf_folder: 叶子文件夹路径
        orientation_override: 强制方向（None=自动检测，"vertical"/"horizontal"=强制）
        detector: 已构造的检测器（None 则内部新建；qwen3_vl_4b 后端不使用）
        ocr: 已构造的 OCR（None 则内部新建；manga_ocr 后端使用，VL/PaddleOCR 后端用于回退）
        progress: 进度追踪器
        force: True 则忽略已有 project.json 重新提取
        ocr_backend: OCR 后端
            "manga_ocr"=comic-text-detector 检测 + manga-ocr 识别
            "paddleocr"=comic-text-detector 检测 + PaddleOCR PP-OCRv4 识别
            "paddleocr_vl_manga"=comic-text-detector 检测 + PaddleOCR-VL 漫画特化识别
            "qwen3_vl_4b"=Qwen3-VL 整图检测+识别（不走 comic-text-detector，无 mask）
            "qwen3_vl_8b"=Qwen3-VL 8B 整图检测+识别（复用 4B 视觉投影器）
        paddle_vl_engine: 已构造的 PaddleOCR-VL 引擎（VL 后端且 None 时内部新建）
        paddle_engine: 已构造的 PaddleOCR 引擎（paddleocr 后端且 None 时内部新建）
        vl_expand_ratio: VL/PaddleOCR 后端 bbox 扩边比例（0=不扩边，0.1=每边扩10%）
        qwen_vl_ocr: 已构造的 QwenVLOCR 实例（qwen3_vl_4b / qwen3_vl_8b 后端且 None 时内部新建）
        ppocr_det: PP-OCRv6 DB 文本检测器实例（启用倾斜检测时必填）
        enable_skew_detection: 是否启用倾斜文本检测，默认 False
        skew_angle_threshold: 倾斜角度阈值（度），默认 5.0
        ppocr_v6_engine: PP-OCRv6 识别引擎实例（ocr_backend='ppocrv6' 时必填）

    Returns:
        更新后的 Project
    """
    leaf_folder = Path(leaf_folder)
    images = scan_images(leaf_folder)
    if not images:
        raise OCRError(f"叶子文件夹无图片: {leaf_folder}")

    if progress:
        progress.update(0, len(images), "开始提取", stage="extract")

    # V2.0.4.3：所有后端恒定使用 comic-text-detector 检测，区别仅在识别引擎
    # - manga_ocr：comic-text-detector 检测 + manga-ocr 识别（原有 mask 引导路径）
    # - paddleocr / paddleocr_vl_manga：comic-text-detector 检测 + VL/PP-OCRv4 识别
    #   空识别回退 manga-ocr（混合提取模式）
    # V2.0.4.7：qwen3_vl_4b / qwen3_vl_8b 改为混合模式（CT 检测 + Qwen3-VL 识别）
    #   旧版整图检测+识别（detect_and_recognize）bbox 不准，改为 CT 提供准确 bbox
    # V2.0.4.5：移除 paddleocr_vl 后端（与 manga 重复）
    use_hybrid = ocr_backend in ("paddleocr", "paddleocr_vl_manga", "qwen3_vl_4b", "qwen3_vl_8b", "ppocrv6")
    logger.info(
        "extract 开始：ocr_backend=%s, use_hybrid=%s, 图片数=%d",
        ocr_backend, use_hybrid, len(images),
    )

    # V2.0.4.7：所有后端统一需要 detector 和 ocr（manga-ocr 用于混合模式回退）
    # detector 若外部传入则不覆盖其 contain_threshold / min_side_ratio；
    # 否则内部新建时传入 bbox_contain_threshold / bbox_min_side_ratio
    if detector is None:
        from ..infrastructure.detection import CTDDetectorBackend
        backend = CTDDetectorBackend(device=None, input_size=1024)
        detector = Detector(
            backend=backend,
            contain_threshold=bbox_contain_threshold,
            min_side_ratio=bbox_min_side_ratio,
        )
    else:
        detector._contain_threshold = bbox_contain_threshold
        detector._min_side_ratio = bbox_min_side_ratio
    ocr = ocr or OCR()

    if use_hybrid:
        if ocr_backend == "paddleocr":
            # 优先用传入的 engine，None 时内部新建
            paddle_engine = paddle_engine or PaddleOCREngine()
        elif ocr_backend == "paddleocr_vl_manga":
            # V2.0.4.5：paddleocr_vl 已移除（与 manga 重复），仅保留 manga 变体
            paddle_vl_engine = paddle_vl_engine or PaddleOCRVLEngine(variant="manga")
        elif ocr_backend in ("qwen3_vl_4b", "qwen3_vl_8b"):
            # V2.0.4.7：qwen3_vl_* 改为混合模式，需要 qwen_vl_ocr 实例
            if qwen_vl_ocr is None:
                raise MangaTranslatorError(f"{ocr_backend} 后端需要 qwen_vl_ocr 实例")
        elif ocr_backend == "ppocrv6":
            # V2.2.0 Spec 4：PP-OCRv6 识别引擎
            if ppocr_v6_engine is None:
                raise MangaTranslatorError("ppocrv6 后端需要 ppocr_v6_engine 实例")

    # V2.1.1：保留预配置的 reference_project_path（未提取时用户可能已设置无字版关联）
    existing = load_project(leaf_folder)
    project = Project(
        root_path=str(leaf_folder),
        orientation_override=orientation_override,
        created_at=datetime.now().isoformat(timespec="seconds"),
        updated_at="",
        stage="",
        reference_project_path=existing.reference_project_path if existing else None,
    )

    for idx, img_path in enumerate(images):
        if progress and progress.is_cancelled:
            raise PipelineCancelled("用户中止")
        rel_path = img_path.name  # 叶子文件夹内直接存放图片
        logger.info("提取 [%d/%d] %s", idx + 1, len(images), rel_path)
        try:
            if use_hybrid:
                # V2.0.4.3：混合提取模式（CT 检测 + 任意识别引擎 + 空回退 manga-ocr）
                # V2.0.4.7：qwen3_vl_* 也走此路径，recognize_fn 用 qwen_vl_ocr.recognize
                if ocr_backend == "paddleocr":
                    recognize_fn = paddle_engine.recognize  # type: ignore[union-attr]
                elif ocr_backend == "paddleocr_vl_manga":
                    recognize_fn = paddle_vl_engine.recognize  # type: ignore[union-attr]
                elif ocr_backend == "ppocrv6":
                    recognize_fn = ppocr_v6_engine.recognize  # type: ignore[union-attr]
                else:  # qwen3_vl_4b / qwen3_vl_8b
                    recognize_fn = qwen_vl_ocr.recognize  # type: ignore[union-attr]

                blocks = _extract_image_hybrid(
                    img_path,
                    image_idx=idx,
                    rel_path=rel_path,
                    detector=detector,
                    ocr=ocr,
                    recognize_fn=recognize_fn,
                    orientation_override=orientation_override,
                    expand_ratio=vl_expand_ratio,
                    backend_name=ocr_backend,
                    dilate_px=dilate_px,
                    ppocr_det=ppocr_det,
                    enable_skew_detection=enable_skew_detection,
                    skew_angle_threshold=skew_angle_threshold,
                    corner_trim_ratio=corner_trim_ratio,
                )
            else:
                blocks = _extract_image(
                    img_path,
                    image_idx=idx,
                    rel_path=rel_path,
                    detector=detector,
                    ocr=ocr,
                    orientation_override=orientation_override,
                    dilate_px=dilate_px,
                    ppocr_det=ppocr_det,
                    enable_skew_detection=enable_skew_detection,
                    skew_angle_threshold=skew_angle_threshold,
                    corner_trim_ratio=corner_trim_ratio,
                )
            with Image.open(img_path) as img:
                width, height = img.size
            record = ImageRecord(path=rel_path, width=width, height=height, blocks=blocks)
        except (DetectionError, OCRError) as e:
            logger.error("图片 %s 提取失败: %s", rel_path, e)
            # V2.0.7：标记整图失败，供 stage_stats 统计失败图片编号
            record = ImageRecord(path=rel_path, blocks=[], failed=True)

        project.images.append(record)
        if progress:
            progress.increment(f"已提取 {idx + 1}/{len(images)} 张")

    project.stage = STAGE_EXTRACTED
    # V2.0.7：计算提取阶段统计并写入 stage_stats
    from ..models.project import compute_extract_stats
    project.stage_stats["extract"] = compute_extract_stats(project)
    save_project(project)
    if progress:
        progress.update(len(images), len(images), "提取完成", stage="extract")
    return project


def _detect_skew_centers(
    ppocr_det: PPOCRv6Det,
    image: Image.Image,
    skew_angle_threshold: float = 5.0,
) -> list[tuple[float, float]]:
    """用 PP-OCRv6Det 检测倾斜文本中心坐标。

    对每个检测到的文本多边形计算最小外接矩形（minAreaRect），
    若角度在 [5°, 85°] 之间（即既不水平也不竖排），则视为倾斜文本。

    Args:
        ppocr_det: PP-OCRv6Det 实例（建议 apply_unclip=False）
        image: PIL RGB 图像
        skew_angle_threshold: 角度阈值（度），默认 5.0
            水平文本角度接近 0°，竖排文本角度接近 -90°（即 |angle| 接近 90），
            |angle| 在 [threshold, 90-threshold] 范围内的文本视为倾斜。

    Returns:
        倾斜文本中心坐标列表 [(cx, cy), ...]，原图坐标系
    """
    polygons = ppocr_det.detect(image)
    skew_centers: list[tuple[float, float]] = []
    for poly in polygons:
        pts = poly.polygon.astype(np.float32).reshape(-1, 1, 2)
        rect = cv2.minAreaRect(pts)  # ((cx, cy), (w, h), angle)
        (cx, cy), (w, h), angle = rect
        # angle 范围 [-90, 0)
        # |angle| 接近 0：水平；|angle| 接近 90：竖排
        # |angle| 在 [5, 85] 范围内：倾斜
        abs_angle = abs(angle)
        if abs_angle >= skew_angle_threshold and abs_angle <= (90.0 - skew_angle_threshold):
            skew_centers.append((float(cx), float(cy)))
    return skew_centers


def _is_bbox_contains_any_center(
    bbox: tuple[int, int, int, int],
    centers: list[tuple[float, float]],
) -> bool:
    """判断 bbox 是否包含任意一个中心坐标。"""
    if not centers:
        return False
    x1, y1, x2, y2 = bbox
    for cx, cy in centers:
        if x1 <= cx <= x2 and y1 <= cy <= y2:
            return True
    return False


def _extract_image(
    img_path: Path,
    image_idx: int,
    rel_path: str,
    detector: Detector,
    ocr: OCR,
    orientation_override: str | None,
    dilate_px: int = 5,
    # V2.2.2：倾斜文本检测
    ppocr_det: PPOCRv6Det | None = None,
    enable_skew_detection: bool = False,
    skew_angle_threshold: float = 5.0,
    # V2.3.6：文字类型判定去四角比例
    corner_trim_ratio: float = 0.2,
) -> list[TextBlock]:
    """提取单张图片的所有文字块。"""
    with Image.open(img_path) as img:
        img.load()  # 确保数据加载
        img_w, img_h = img.size
        regions = detector.detect(img)
        # V2.3.6：整图 RGB 数组，用于 text_type 判定（每块共享一次转换）
        img_arr = np.array(img.convert("RGB"))

        # V2.2.2：倾斜文本检测
        skew_centers: list[tuple[float, float]] = []
        if enable_skew_detection and ppocr_det is not None:
            skew_centers = _detect_skew_centers(
                ppocr_det, img, skew_angle_threshold,
            )
            if skew_centers:
                before = len(regions)
                regions = [
                    r for r in regions
                    if not _is_bbox_contains_any_center(r.bbox, skew_centers)
                ]
                logger.info(
                    "倾斜检测：%d 个倾斜中心，过滤 %d/%d 个 bbox",
                    len(skew_centers), before - len(regions), before,
                )

        blocks: list[TextBlock] = []
        for block_idx, region in enumerate(regions):
            block_id = f"blk_{image_idx:03d}_{block_idx:03d}"
            # 裁剪 bbox 区域用于 OCR
            x1, y1, x2, y2 = region.bbox
            crop = img.crop((x1, y1, x2, y2))

            # V1.19.0：裁剪 mask 子区域用于 OCR 引导
            mask_crop = region.mask[y1:y2, x1:x2] if region.mask is not None else None

            try:
                text = ocr.recognize(crop, mask=mask_crop, dilate=dilate_px)
            except OCRError as e:
                logger.warning("块 %s OCR 失败: %s", block_id, e)
                blocks.append(TextBlock(
                    id=block_id,
                    image_path=rel_path,
                    bbox=region.bbox,
                    text="",
                    orientation=region.orientation,
                    status=STATUS_FAILED,
                    error=str(e),
                ))
                continue

            # 方向处理：override 优先，否则用检测器推断
            orientation = region.orientation
            if orientation_override and orientation_override != ORIENTATION_AUTO:
                orientation = orientation_override

            # V1.19.0：持久化 mask
            mask_path: str | None = None
            if region.mask is not None:
                leaf_folder = img_path.parent
                mask_path = save_mask(leaf_folder, rel_path, block_id, region.mask)
                save_mask_to_db(
                    leaf_folder,
                    rel_path,
                    block_id,
                    mask_path,
                    img_w,
                    img_h,
                    region.bbox,
                )

            # V2.3.6：文字类型判定（气泡内 dialogue / 游离 sfx），
            # 判定失败（背景像素不足）时保持 None，由嵌字阶段按 sfx 处理
            text_type = judge_text_type(
                img_arr, region.bbox, region.mask, corner_trim_ratio,
            )

            blocks.append(TextBlock(
                id=block_id,
                image_path=rel_path,
                bbox=region.bbox,
                text=text,
                orientation=orientation,
                status=STATUS_EXTRACTED,
                mask_path=mask_path,
                text_type=text_type,
            ))

        return blocks


def _extract_image_hybrid(
    img_path: Path,
    image_idx: int,
    rel_path: str,
    detector: Detector,
    ocr: OCR,
    recognize_fn: Callable[[Image.Image], str],
    orientation_override: str | None,
    expand_ratio: float,
    backend_name: str,
    dilate_px: int = 5,
    # V2.2.2：倾斜文本检测
    ppocr_det: PPOCRv6Det | None = None,
    enable_skew_detection: bool = False,
    skew_angle_threshold: float = 5.0,
    # V2.3.6：文字类型判定去四角比例
    corner_trim_ratio: float = 0.2,
) -> list[TextBlock]:
    """V2.0.4.3：CT 检测 + 任意识别引擎的混合提取。

    服务 paddleocr / paddleocr_vl_manga / qwen3_vl_* / ppocrv6 后端。
    流程：
    1. CT 或 YOLOv8m-Seg 检测 bbox + mask
    2. 对每个 bbox 按比例扩边（clamp 到图像边界）
    3. 裁剪扩边后区域 → recognize_fn 识别
    4. 识别为空 → 回退到 manga-ocr 识别（标记 ocr_fallback=True）
    5. 持久化 mask（所有后端统一来自 CT 或 YOLOv8m-Seg）

    Args:
        img_path: 图片路径
        image_idx: 图片在项目中的索引（用于 block_id 命名）
        rel_path: 相对路径（用于 mask 持久化）
        detector: comic-text-detector 实例
        ocr: manga-ocr 实例（用于空识别回退）
        recognize_fn: 识别函数（VL 或 PaddleOCR 的 recognize 方法）
        orientation_override: 强制方向
        expand_ratio: bbox 扩边比例（0=不扩边，0.1=每边扩10%）
        backend_name: 后端名称（用于日志）
        dilate_px: 回退 manga-ocr 时的 mask 膨胀像素

    Returns:
        TextBlock 列表
    """
    with Image.open(img_path) as img:
        img.load()
        img_w, img_h = img.size
        regions = detector.detect(img)
        # V2.3.6：整图 RGB 数组，用于 text_type 判定（每块共享一次转换）
        img_arr = np.array(img.convert("RGB"))
        logger.info(
            "%s 混合提取：CT 检测到 %d 个区域", backend_name, len(regions),
        )

        # V2.2.2：倾斜文本检测
        skew_centers: list[tuple[float, float]] = []
        if enable_skew_detection and ppocr_det is not None:
            skew_centers = _detect_skew_centers(
                ppocr_det, img, skew_angle_threshold,
            )
            if skew_centers:
                before = len(regions)
                regions = [
                    r for r in regions
                    if not _is_bbox_contains_any_center(r.bbox, skew_centers)
                ]
                logger.info(
                    "倾斜检测：%d 个倾斜中心，过滤 %d/%d 个 bbox",
                    len(skew_centers), before - len(regions), before,
                )

        blocks: list[TextBlock] = []
        for block_idx, region in enumerate(regions):
            block_id = f"blk_{image_idx:03d}_{block_idx:03d}"
            x1, y1, x2, y2 = region.bbox

            # 扩边后的裁剪区域（仅用于识别，不影响 TextBlock.bbox）
            ex1, ey1, ex2, ey2 = expand_bbox(
                region.bbox, img_w, img_h, expand_ratio,
            )
            expanded_crop = img.crop((ex1, ey1, ex2, ey2))

            # 原始 bbox 裁剪（回退 manga-ocr 时使用，带 mask 引导）
            original_crop = img.crop((x1, y1, x2, y2))
            mask_crop = (
                region.mask[y1:y2, x1:x2]
                if region.mask is not None
                else None
            )

            ocr_fallback = False
            error_msg: str | None = None
            try:
                text = recognize_fn(expanded_crop)
            except OCRError as e:
                logger.warning(
                    "块 %s %s 识别失败，回退 manga-ocr: %s",
                    block_id, backend_name, e,
                )
                text = ""

            if not text:
                # VL/PaddleOCR 识别为空 → 回退 manga-ocr
                try:
                    text = ocr.recognize(
                        original_crop, mask=mask_crop, dilate=dilate_px,
                    )
                    if text:
                        ocr_fallback = True
                        logger.info("块 %s 回退 manga-ocr 成功", block_id)
                except OCRError as e:
                    logger.warning("块 %s manga-ocr 回退也失败: %s", block_id, e)
                    error_msg = str(e)

            # 方向处理：override 优先，否则用检测器推断
            orientation = region.orientation
            if orientation_override and orientation_override != ORIENTATION_AUTO:
                orientation = orientation_override

            # 持久化 mask（与 manga_ocr 路径一致，所有后端统一来自 CT）
            mask_path: str | None = None
            if region.mask is not None:
                mask_path = save_mask(
                    img_path.parent, rel_path, block_id, region.mask,
                )
                save_mask_to_db(
                    img_path.parent, rel_path, block_id,
                    mask_path, img_w, img_h, region.bbox,
                )

            blocks.append(TextBlock(
                id=block_id,
                image_path=rel_path,
                bbox=region.bbox,
                text=text,
                orientation=orientation,
                status=STATUS_EXTRACTED if text else STATUS_FAILED,
                mask_path=mask_path,
                ocr_fallback=ocr_fallback,
                error=error_msg,
                # V2.3.6：文字类型判定（判定失败保持 None，由嵌字阶段按 sfx 处理）
                text_type=judge_text_type(
                    img_arr, region.bbox, region.mask, corner_trim_ratio,
                ),
            ))

        return blocks


def reextract_image(
    project: Project,
    image_path: str,
    detector: Detector | None = None,
    ocr: OCR | None = None,
    *,
    orientation_override: str | None = None,
    progress: ProgressTracker | None = None,
    ocr_backend: str = "manga_ocr",
    paddle_vl_engine: PaddleOCRVLEngine | None = None,
    paddle_engine: PaddleOCREngine | None = None,  # V2.0.4.3 新增
    vl_expand_ratio: float = 0.1,                  # V2.0.4.3 新增
    bbox_contain_threshold: float = 0.5,           # V2.2.3 改默认 0.5（原 V2.0.4.3 = 0.8）
    bbox_min_side_ratio: float = 0.005,            # V2.4.7：微小 bbox 过滤比例，0=禁用
    qwen_vl_ocr: QwenVLOCR | None = None,          # V2.0.4.4 新增
    ppocr_v6_engine: PaddleOCRV6Engine | None = None,
    # V2.2.2：classic 流程倾斜文本检测
    ppocr_det: PPOCRv6Det | None = None,
    enable_skew_detection: bool = False,
    skew_angle_threshold: float = 5.0,
    # V2.3.6：文字类型判定去四角比例
    corner_trim_ratio: float = 0.2,
) -> Project:
    """重新提取单张图片的文字块。

    替换该 image 在 project.images 中的 blocks 列表，保留其他 image 不变。
    保存 project 后返回。

    复用 extract() 内的 _extract_image / _extract_image_hybrid
    完成「检测 + OCR + TextBlock 构造」，保证 id 命名规则、方向处理、单块 OCR
    失败降级等行为与首次提取一致，避免 reextract 与 extract 行为漂移。

    Args:
        project: 当前项目状态
        image_path: 相对项目根的图片路径（与 ImageRecord.path 一致）
        detector: 已构造的检测器（manga_ocr 后端必填）
        ocr: 已构造的 OCR（manga_ocr 后端必填；VL/PaddleOCR 后端用于回退）
        orientation_override: 强制方向（None=沿用 project.orientation_override）
        progress: 进度追踪器（仅用于检查取消信号；进度推送由调用方负责）
        ocr_backend: OCR 后端
            "manga_ocr" / "paddleocr" / "paddleocr_vl_manga" / "qwen3_vl_4b" / "qwen3_vl_8b"
        paddle_vl_engine: PaddleOCR-VL 引擎（VL 后端且 None 时内部新建）
        paddle_engine: PaddleOCR 引擎（paddleocr 后端且 None 时内部新建）
        vl_expand_ratio: VL/PaddleOCR 后端 bbox 扩边比例
        qwen_vl_ocr: QwenVLOCR 实例（qwen3_vl_4b / qwen3_vl_8b 后端必填）
        ppocr_det: PP-OCRv6 DB 文本检测器实例（启用倾斜检测时必填）
        enable_skew_detection: 是否启用倾斜文本检测，默认 False
        skew_angle_threshold: 倾斜角度阈值（度），默认 5.0
        ppocr_v6_engine: PP-OCRv6 识别引擎实例（classic 流程 ppocrv6 后端）

    Returns:
        更新后的 Project（已保存）

    Raises:
        MangaTranslatorError: image_path 在 project.images 中找不到或图片文件不存在
        PipelineCancelled: 用户中止
        DetectionError: 检测失败
        OCRError: 图片整体加载失败（单块 OCR 失败已由 _extract_image 内部降级）
        ProjectIOError: 保存失败
    """
    # V2.0.4.3：更新 detector 的重叠抑制阈值（外部传入 detector 时也应用新阈值）
    # V2.4.7：同步更新微小 bbox 过滤比例
    if detector is not None:
        detector._contain_threshold = bbox_contain_threshold
        detector._min_side_ratio = bbox_min_side_ratio
    # 定位要重提取的 ImageRecord；用 enumerate 取 image_idx 以保持 block_id 命名规则
    target_idx: int | None = None
    for idx, record in enumerate(project.images):
        if record.path == image_path:
            target_idx = idx
            break
    if target_idx is None:
        # 抛 MangaTranslatorError 而非 ValueError：与项目异常层次一致，
        # 便于 web/cli 层统一捕获并区分「业务失败」与「编程错误」
        raise MangaTranslatorError(
            f"图片不在项目中: {image_path}（项目根: {project.root_path}）"
        )

    if progress and progress.is_cancelled:
        raise PipelineCancelled("用户中止")

    # 完整路径 = project.root_path / ImageRecord.path；兼容 V1.1 嵌套目录相对路径
    full_path = Path(project.root_path) / image_path
    if not full_path.exists():
        # 提前抛具体异常，避免 Image.open 抛 FileNotFoundError 漏到 reextract_all_images
        # 之外（FileNotFoundError 不是 MangaTranslatorError，无法被批量循环捕获）
        raise MangaTranslatorError(f"图片文件不存在: {full_path}")

    # orientation_override 显式传入时优先；否则沿用 project 上的设置，
    # 让「项目级默认方向」对单张重提取仍然生效（与 extract() 默认行为对齐）
    effective_orientation = (
        orientation_override
        if orientation_override is not None
        else project.orientation_override
    )

    # V2.0.4.3：所有后端恒定使用 comic-text-detector 检测，区别仅在识别引擎
    # - manga_ocr：comic-text-detector 检测 + manga-ocr 识别（原有 mask 引导路径）
    # - paddleocr / paddleocr_vl_manga / qwen3_vl_*：comic-text-detector 检测 + VL/PP-OCRv4/Qwen3-VL 识别
    #   空识别回退 manga-ocr（混合提取模式）
    # V2.0.4.7：qwen3_vl_* 改为混合模式（旧版整图检测+识别 bbox 不准）
    logger.info("reextract_image：ocr_backend=%s, image_path=%s", ocr_backend, image_path)
    if ocr_backend == "manga_ocr":
        # manga_ocr 后端：detector / ocr 必填
        if detector is None or ocr is None:
            raise MangaTranslatorError("manga_ocr 后端需要 detector 和 ocr 实例")
        blocks = _extract_image(
            full_path,
            image_idx=target_idx,
            rel_path=image_path,
            detector=detector,
            ocr=ocr,
            orientation_override=effective_orientation,
            ppocr_det=ppocr_det,
            enable_skew_detection=enable_skew_detection,
            skew_angle_threshold=skew_angle_threshold,
            corner_trim_ratio=corner_trim_ratio,
        )
    else:
        # 混合提取模式（paddleocr / paddleocr_vl_manga / qwen3_vl_4b / qwen3_vl_8b / ppocrv6）
        if detector is None:
            raise MangaTranslatorError("混合提取后端需要 detector 实例（用于文字检测）")
        if ocr is None:
            raise MangaTranslatorError("混合提取后端需要 ocr 实例（manga-ocr 用于回退）")
        if ocr_backend == "paddleocr":
            engine = paddle_engine or PaddleOCREngine()
            recognize_fn = engine.recognize
        elif ocr_backend == "paddleocr_vl_manga":
            engine = paddle_vl_engine or PaddleOCRVLEngine(variant="manga")
            recognize_fn = engine.recognize
        elif ocr_backend == "ppocrv6":
            if ppocr_v6_engine is None:
                raise MangaTranslatorError("ppocrv6 后端需要 ppocr_v6_engine 实例")
            recognize_fn = ppocr_v6_engine.recognize
        elif ocr_backend in ("qwen3_vl_4b", "qwen3_vl_8b"):
            if qwen_vl_ocr is None:
                raise MangaTranslatorError(f"{ocr_backend} 后端需要 qwen_vl_ocr 实例")
            recognize_fn = qwen_vl_ocr.recognize
        else:
            raise MangaTranslatorError(f"未知 ocr_backend: {ocr_backend}")

        blocks = _extract_image_hybrid(
            full_path,
            image_idx=target_idx,
            rel_path=image_path,
            detector=detector,
            ocr=ocr,
            recognize_fn=recognize_fn,
            orientation_override=effective_orientation,
            expand_ratio=vl_expand_ratio,
            backend_name=ocr_backend,
            ppocr_det=ppocr_det,
            enable_skew_detection=enable_skew_detection,
            skew_angle_threshold=skew_angle_threshold,
            corner_trim_ratio=corner_trim_ratio,
        )

    # 仅替换 blocks 字段；保留 width/height/path 等其他字段不变
    project.images[target_idx].blocks = blocks

    save_project(project)
    return project


def reextract_all_images(
    project: Project,
    detector: Detector | None = None,
    ocr: OCR | None = None,
    *,
    orientation_override: str | None = None,
    progress: ProgressTracker | None = None,
    ocr_backend: str = "manga_ocr",
    paddle_vl_engine: PaddleOCRVLEngine | None = None,
    paddle_engine: PaddleOCREngine | None = None,  # V2.0.4.3 新增
    vl_expand_ratio: float = 0.1,                  # V2.0.4.3 新增
    bbox_contain_threshold: float = 0.5,           # V2.2.3 改默认 0.5（原 V2.0.4.3 = 0.8）
    bbox_min_side_ratio: float = 0.005,            # V2.4.7：微小 bbox 过滤比例，0=禁用
    qwen_vl_ocr: QwenVLOCR | None = None,          # V2.0.4.4 新增
    ppocr_v6_engine: PaddleOCRV6Engine | None = None,
    # V2.2.2：classic 流程倾斜文本检测
    ppocr_det: PPOCRv6Det | None = None,
    enable_skew_detection: bool = False,
    skew_angle_threshold: float = 5.0,
    # V2.3.6：文字类型判定去四角比例
    corner_trim_ratio: float = 0.2,
) -> Project:
    """重新提取项目内所有图片的文字块。

    逐张调用 reextract_image，单张失败不阻塞其他图片（记录 warning 后继续）；
    每张完成后通过 progress 推送进度（如有）。

    Args:
        project: 当前项目状态
        detector: 已构造的检测器（manga_ocr 后端必填）
        ocr: 已构造的 OCR（manga_ocr 后端必填；VL/PaddleOCR 后端用于回退）
        orientation_override: 强制方向（None=沿用 project.orientation_override）
        progress: 进度追踪器
        ocr_backend: OCR 后端
            "manga_ocr" / "paddleocr" / "paddleocr_vl_manga" / "qwen3_vl_4b" / "qwen3_vl_8b"
        paddle_vl_engine: PaddleOCR-VL 引擎（VL 后端复用同一实例）
        paddle_engine: PaddleOCR 引擎（paddleocr 后端复用同一实例）
        vl_expand_ratio: VL/PaddleOCR 后端 bbox 扩边比例
        qwen_vl_ocr: Qwen3-VL OCR 实例（qwen3_vl_4b / qwen3_vl_8b 后端复用同一实例）
        ppocr_det: PP-OCRv6 DB 文本检测器实例（启用倾斜检测时必填）
        enable_skew_detection: 是否启用倾斜文本检测，默认 False
        skew_angle_threshold: 倾斜角度阈值（度），默认 5.0
        ppocr_v6_engine: PP-OCRv6 识别引擎实例

    Returns:
        更新后的 Project（每张已增量保存）

    Raises:
        PipelineCancelled: 用户中止
    """
    total = len(project.images)
    if progress:
        progress.update(0, total, "开始重提取", stage="extract")

    # 提前固化 path 列表：reextract_image 内部不会修改 project.images 长度，
    # 但显式 copy 让契约更稳健，避免未来 reextract_image 实现变更时引入迭代异常
    image_paths = [rec.path for rec in project.images]

    for current, image_path in enumerate(image_paths, start=1):
        if progress and progress.is_cancelled:
            raise PipelineCancelled("用户中止")
        try:
            reextract_image(
                project,
                image_path,
                detector,
                ocr,
                orientation_override=orientation_override,
                progress=progress,
                ocr_backend=ocr_backend,
                paddle_vl_engine=paddle_vl_engine,
                paddle_engine=paddle_engine,
                vl_expand_ratio=vl_expand_ratio,
                bbox_contain_threshold=bbox_contain_threshold,
                qwen_vl_ocr=qwen_vl_ocr,
                # V2.2.2：classic 流程倾斜文本检测
                ppocr_det=ppocr_det,
                enable_skew_detection=enable_skew_detection,
                skew_angle_threshold=skew_angle_threshold,
                ppocr_v6_engine=ppocr_v6_engine,
                corner_trim_ratio=corner_trim_ratio,
            )
        except PipelineCancelled:
            # 用户中止：立即向上传播，避免继续后续图片浪费时间
            raise
        except MangaTranslatorError as e:
            # 单张失败不阻塞其他图片：捕获 MangaTranslatorError 子类
            # （DetectionError / OCRError / ProjectIOError / 图片不存在等）
            # 不使用 except Exception 兜底，让未知错误暴露给调用方
            logger.warning("重提取图片 %s 失败，跳过: %s", image_path, e)
        if progress:
            progress.update(current, total, f"已重提取 {current}/{total} 张")

    if progress:
        progress.update(total, total, "重提取完成", stage="extract")
    return project
