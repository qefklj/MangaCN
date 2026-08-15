"""PaddleOCR-VL 视觉语言模型 OCR 后端。

输入整图 PIL Image，输出 list[PaddleVLTextRegion]（bbox + text + orientation）。
跳过 comic-text-detector，由 PaddleOCR-VL 的版面分析 + VLM 识别一体化完成，
适合无文字泡的彩色背景竖排日文场景（V1.19.4 引入作为第三种 OCR 后端）。

V2.0.4.2：本模块仅做文字识别（recognize 方法），文字检测由 comic-text-detector 统一完成。
V1.19.4：无 mask 输出，嵌字阶段回退到 bbox + fill_expand_ratio 行为
（V1.19.0 之前的旧行为，mask_path=None 时自动回退）。

import 顺序约束：paddle __init__ 会调用 os.add_dll_directory 注册 libs 路径，
干扰 torch 的 DLL 加载（WinError 127）。本模块顶部显式 import torch 让其先完成
DLL 加载，之后再 import paddle。Linux 下同样需要此顺序以避免 libcuda.so 冲突。

V1.19.4：无 mask 输出，嵌字阶段回退到 bbox + fill_expand_ratio 行为
（V1.19.0 之前的旧行为，mask_path=None 时自动回退）。
V2.0.3：新增 variant="manga" 选项，使用 jzhang533/PaddleOCR-VL-For-Manga 权重
（在 Manga109-s + 150万合成数据上微调，全句准确率 70% vs 原版 27%）。
manga 变体只替换 VL 识别模型，layout 检测复用原版 PP-DocLayoutV2。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from ..exceptions import OCRError
from ..models.text_block import ORIENTATION_HORIZONTAL, ORIENTATION_VERTICAL

logger = logging.getLogger(__name__)

# 竖排判定阈值（与 detector.py 一致）
VERTICAL_ASPECT_THRESHOLD = 1.2

# 模型默认路径（相对于包安装目录）
_DEFAULT_VL_MODEL_DIR = ".models/PaddleOCR-VL"
_DEFAULT_LAYOUT_DIR = ".models/PaddleOCR-VL/PP-DocLayoutV2"
# V2.0.3：manga 特化微调权重（jzhang533/PaddleOCR-VL-For-Manga）
# V2.3.5.2：目录从 .models/ 移至 .models/detection/ 统一管理
_MANGA_VL_MODEL_DIR = ".models/detection/PaddleOCR-VL-For-Manga"


@dataclass(frozen=True)
class PaddleVLTextRegion:
    """PaddleOCR-VL 检测+识别结果。

    与 PaddleTextRegion / detector.TextRegion 字段对齐（bbox / orientation / label / mask），
    额外携带 text 与 score，让 extract 流程无需再调用 OCR 识别。
    mask 恒为 None：PaddleOCR-VL 不做像素级 mask 分割，
    嵌字阶段由 mask_path=None 自动回退到 bbox + fill_expand_ratio。
    """

    bbox: tuple[int, int, int, int]  # (x1, y1, x2, y2) 像素坐标
    text: str
    score: float
    orientation: str
    label: str = "text"
    mask: np.ndarray | None = None


class PaddleOCRVLEngine:
    """PaddleOCR-VL 视觉语言模型封装（版面分析 + VLM 识别一体化）。

    模型懒加载：首次 detect_and_recognize() 时加载，进程内复用。
    设备选择：device='gpu:0' 需安装 paddlepaddle-gpu；CPU 版本用 device='cpu'。

    模型路径默认 .models/PaddleOCR-VL/（含 PP-DocLayoutV2 子目录），
    可通过 vl_model_dir / layout_model_dir 覆盖。

    V1.19.4：PaddleOCR-VL v1（PaddleOCR-VL-0.9B + PP-DocLayoutV2）
    V2.0.3：新增 variant 参数，"manga" 使用漫画特化微调权重
    """

    def __init__(
        self,
        *,
        vl_model_dir: str | Path | None = None,
        layout_model_dir: str | Path | None = None,
        device: str = "gpu:0",
        pipeline_version: str = "v1",
        variant: str = "default",
    ):
        # V2.0.3：variant 选择默认 VL 模型路径，显式 vl_model_dir 优先级最高
        if vl_model_dir:
            self._vl_model_dir = str(vl_model_dir)
        elif variant == "manga":
            self._vl_model_dir = _MANGA_VL_MODEL_DIR
        else:
            self._vl_model_dir = _DEFAULT_VL_MODEL_DIR
        # V2.0.4.9：manga variant 的 layout 模型也用 manga 目录下的 PP-DocLayoutV2
        # 原版 .models/PaddleOCR-VL/ 目录可能未下载，manga 仓库自带 PP-DocLayoutV2
        if layout_model_dir:
            self._layout_model_dir = str(layout_model_dir)
        elif variant == "manga":
            self._layout_model_dir = f"{_MANGA_VL_MODEL_DIR}/PP-DocLayoutV2"
        else:
            self._layout_model_dir = _DEFAULT_LAYOUT_DIR
        self._device = device
        self._pipeline_version = pipeline_version
        self._variant = variant
        self._vl: Any | None = None

    def _ensure_loaded(self) -> None:
        """懒加载 PaddleOCRVL pipeline。

        V2.1.7.1：新增 GPU 可用性诊断。device='gpu:0' 时检查 paddle CUDA 支持，
        不可用则抛出包含诊断信息的 OCRError，避免 bfloat16 等底层错误透传给用户。
        """
        if self._vl is not None:
            return
        try:
            # 关键：先 import torch 让其完成 DLL 加载
            # paddle __init__ 会 os.add_dll_directory 注册 libs 路径，
            # 干扰 torch 的 libiomp5md.dll / shm.dll 加载
            import torch  # noqa: F401
            import paddle  # noqa: F401
            from paddleocr import PaddleOCRVL
        except ImportError as e:
            raise OCRError(
                "未安装 paddleocr 或 paddlepaddle。请运行: "
                "pip install paddlepaddle-gpu paddleocr"
            ) from e

        # V2.1.7.1：GPU 可用性诊断
        if self._device.startswith("gpu"):
            cuda_compiled = paddle.is_compiled_with_cuda()
            device_count = paddle.device.cuda.device_count() if cuda_compiled else 0
            if not cuda_compiled or device_count == 0:
                raise OCRError(
                    f"PaddleOCR-VL 需要 GPU 支持，但当前 paddlepaddle 不可用 GPU。\n"
                    f"  paddle 版本: {paddle.__version__}\n"
                    f"  CUDA 编译: {'是' if cuda_compiled else '否（安装的是 CPU 版 paddlepaddle）'}\n"
                    f"  GPU 设备数: {device_count}\n"
                    f"  诊断: 请安装 paddlepaddle-gpu（pip install paddlepaddle-gpu）"
                )
            logger.info(
                "PaddleOCR-VL GPU 诊断: paddle=%s, CUDA=%s, GPU=%s, device_count=%d",
                paddle.__version__,
                cuda_compiled,
                paddle.device.cuda.get_device_name(0) if device_count > 0 else "N/A",
                device_count,
            )

        # V2.0.3：manga 变体 HF 仓库缺少 inference.yml，从原版目录补齐
        # jzhang533/PaddleOCR-VL-For-Manga 上传时遗漏了此文件，PaddleX 加载时需要
        self._ensure_inference_yml()

        logger.info(
            "加载 PaddleOCR-VL（variant=%s, pipeline_version=%s, device=%s, vl_dir=%s, layout_dir=%s）",
            self._variant,
            self._pipeline_version,
            self._device,
            self._vl_model_dir,
            self._layout_model_dir,
        )
        try:
            self._vl = PaddleOCRVL(
                pipeline_version=self._pipeline_version,
                vl_rec_model_dir=self._vl_model_dir,
                layout_detection_model_dir=self._layout_model_dir,
                vl_rec_backend="native",
                device=self._device,
            )
        # PaddleOCRVL 初始化可能抛：ImportError(依赖缺失)、
        # OSError(模型文件不可读)、RuntimeError(CUDA 初始化失败)、
        # ValueError(参数无效)
        except (ImportError, OSError, RuntimeError, ValueError) as e:
            logger.error(
                "PaddleOCR-VL 加载失败（variant=%s, device=%s, vl_dir=%s）: %s",
                self._variant, self._device, self._vl_model_dir, e,
                exc_info=True,
            )
            raise OCRError(
                f"加载 PaddleOCR-VL 失败（variant={self._variant}, device={self._device}）: {e}"
            ) from e

    def _ensure_inference_yml(self) -> None:
        """V2.0.3：manga 变体 HF 仓库缺少 inference.yml，从原版目录补齐。

        jzhang533/PaddleOCR-VL-For-Manga 上传时遗漏了 inference.yml，
        PaddleX 加载模型时需要此文件（内容仅 2 行 model_name 声明）。
        若 manga 目录缺少此文件且原版目录存在，自动复制；否则跳过不报错
        （让 PaddleOCRVL 自己抛出有意义的错误）。
        """
        import shutil
        from pathlib import Path

        target = Path(self._vl_model_dir) / "inference.yml"
        if target.exists():
            return
        source = Path(_DEFAULT_VL_MODEL_DIR) / "inference.yml"
        if source.exists():
            shutil.copy2(source, target)
            logger.info("已从 %s 补齐 inference.yml 到 manga 目录", source)

    def detect_and_recognize(self, image: Image.Image) -> list[PaddleVLTextRegion]:
        """检测+识别整图，返回按漫画阅读顺序排序的文字区域列表。

        PaddleOCR-VL 的 parsing_res_list 已包含 block_order 字段表示阅读顺序，
        但为与 PaddleOCREngine 行为一致，这里仍按 (y1 升序, -x1 降序) 排序
        （从上到下、从右到左，日文漫画阅读顺序）。

        Args:
            image: PIL Image（整图）

        Returns:
            list[PaddleVLTextRegion]，按漫画阅读顺序排序
        """
        self._ensure_loaded()
        assert self._vl is not None

        try:
            result_iter = self._vl.predict(input=np.array(image.convert("RGB")))
            result_list = list(result_iter)
        # PaddleOCR-VL 推理可能抛：RuntimeError(GPU 推理失败)、
        # ValueError(输入形状错误)、TypeError(类型不匹配)、
        # AttributeError(模型未加载)
        except (RuntimeError, ValueError, TypeError, AttributeError) as e:
            logger.error("PaddleOCR-VL 推理失败（variant=%s）: %s", self._variant, e, exc_info=True)
            raise OCRError(f"PaddleOCR-VL 推理失败: {e}") from e

        if not result_list:
            return []

        r = result_list[0]
        # PaddleOCRVLResult.json 是 dict，键 'res' 对应完整结果
        if not hasattr(r, "json"):
            logger.warning("PaddleOCR-VL 结果对象无 json 属性，跳过")
            return []
        res_dict = r.json
        if not isinstance(res_dict, dict) or "res" not in res_dict:
            logger.warning("PaddleOCR-VL 结果 json 结构异常，跳过")
            return []

        parsing_list = res_dict["res"].get("parsing_res_list", [])
        if not parsing_list:
            logger.info("PaddleOCR-VL 未检测到任何版面元素")
            return []

        logger.info(
            "PaddleOCR-VL 版面分析输出 %d 个 block（variant=%s）",
            len(parsing_list), self._variant,
        )
        # V2.0.4：放宽 label 过滤。PP-DocLayoutV2 会把漫画文字误分类为
        # paragraph_title / figure_title / footer / header 等，
        # 只要有 content 就纳入识别，仅排除明确的非文字类型（image/table/figure）。
        # 这些非文字类型的 content 通常为空，会被下方的 content 空检查过滤。
        NON_TEXT_LABELS = frozenset({"image", "table", "figure", "chart"})
        regions: list[PaddleVLTextRegion] = []
        for block in parsing_list:
            label = block.get("block_label", "")
            if label in NON_TEXT_LABELS:
                continue
            content = block.get("block_content", "")
            if not content:
                # V2.0.4：content 为空时记录 warning，便于发现"检测到但识别为空"的漏检
                logger.warning(
                    "PaddleOCR-VL block label=%s 但 content 为空，bbox=%s",
                    label, block.get("block_bbox"),
                )
                continue
            bbox_list = block.get("block_bbox")
            if not bbox_list or len(bbox_list) != 4:
                logger.warning(
                    "PaddleOCR-VL block label=%s bbox 无效：%s",
                    label, bbox_list,
                )
                continue

            x1, y1, x2, y2 = (int(round(float(v))) for v in bbox_list)
            # clamp 到非负（图像边界由调用方处理）
            if x2 <= x1 or y2 <= y1:
                logger.warning(
                    "PaddleOCR-VL block bbox 非法（x2<=x1 或 y2<=y1）：(%d,%d,%d,%d)",
                    x1, y1, x2, y2,
                )
                continue

            bbox = (x1, y1, x2, y2)
            orientation = self._infer_orientation(bbox)
            # block_order 作为 score 的近似（PaddleOCR-VL 不输出置信度）
            order = block.get("block_order")
            score = float(order) if order is not None else 0.0

            regions.append(PaddleVLTextRegion(
                bbox=bbox,
                text=content.strip(),
                score=score,
                orientation=orientation,
            ))

        # 按从上到下、从右到左（漫画阅读顺序）排序
        regions.sort(key=lambda reg: (reg.bbox[1], -reg.bbox[0]))
        return regions

    def recognize(self, image: Image.Image) -> str:
        """V2.0.4.2：对裁剪后的文字区域做 VLM 识别，返回识别文本。

        与 detect_and_recognize 的区别：本方法假设输入已是文字区域的裁剪图，
        只做识别不做版面分析依赖。PP-DocLayoutV2 仍会运行但对紧致裁剪通常
        只输出一个 block，将所有 block 的 content 拼接返回。

        用于「恒定 comic-text-detector 检测 + VL 仅识别」混合模式：
        extract 层先用 comic-text-detector 检测出 bbox + mask，
        再裁剪每个 bbox 送入本方法获取识别文本。

        Args:
            image: PIL Image（文字区域裁剪图）

        Returns:
            识别文本（多 block 时用换行拼接），无识别结果时返回空字符串

        Raises:
            OCRError: VLM 推理失败
        """
        self._ensure_loaded()
        assert self._vl is not None

        try:
            result_iter = self._vl.predict(input=np.array(image.convert("RGB")))
            result_list = list(result_iter)
        except (RuntimeError, ValueError, TypeError, AttributeError) as e:
            # V2.1.7.1：is_bfloat16_supported 错误的专门诊断
            err_msg = str(e)
            if "is_bfloat16_supported" in err_msg:
                import paddle
                try:
                    place = paddle.amp._current_expected_place()
                    place_info = f"expected_place={place}, type={type(place).__name__}"
                except (ImportError, OSError, RuntimeError):
                    place_info = "无法获取 expected_place"
                logger.error(
                    "PaddleOCR-VL bfloat16 诊断（variant=%s, device=%s）: %s | %s",
                    self._variant, self._device, err_msg, place_info,
                    exc_info=True,
                )
                raise OCRError(
                    f"PaddleOCR-VL 识别失败: paddle 的 is_bfloat16_supported 收到无效 Place。\n"
                    f"  这通常表示 paddle CUDA 上下文未正确初始化。\n"
                    f"  device={self._device}, {place_info}\n"
                    f"  诊断: 尝试重启服务；若持续出现请检查 paddlepaddle-gpu 安装。"
                ) from e
            logger.error(
                "PaddleOCR-VL 识别失败（variant=%s）: %s",
                self._variant, e, exc_info=True,
            )
            raise OCRError(f"PaddleOCR-VL 识别失败: {e}") from e

        if not result_list:
            return ""

        r = result_list[0]
        if not hasattr(r, "json"):
            return ""
        res_dict = r.json
        if not isinstance(res_dict, dict) or "res" not in res_dict:
            return ""

        parsing_list = res_dict["res"].get("parsing_res_list", [])
        if not parsing_list:
            return ""

        texts: list[str] = []
        for block in parsing_list:
            content = block.get("block_content", "")
            if content:
                texts.append(content.strip())

        return "\n".join(texts)

    @staticmethod
    def _infer_orientation(bbox: tuple[int, int, int, int]) -> str:
        """根据 bbox 长宽比推断排版方向（与 detector.py 一致）。

        高 > 宽 * 1.2 视为竖排（日文漫画气泡常为竖长形）。
        用户可在 pipeline 层用 orientation_override 强制覆盖。
        """
        x1, y1, x2, y2 = bbox
        width = x2 - x1
        height = y2 - y1
        if width <= 0:
            return ORIENTATION_HORIZONTAL
        return (
            ORIENTATION_VERTICAL
            if height > width * VERTICAL_ASPECT_THRESHOLD
            else ORIENTATION_HORIZONTAL
        )
