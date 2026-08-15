"""OCR 识别：封装 manga-ocr。

输入 PIL Image（已裁剪的文字区域），输出日文字符串。
模型懒加载：首次 recognize() 时加载，进程内复用。

V1.19.0：新增 mask 引导参数，支持传入 mask 将背景像素置白以减少噪声。
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from ..exceptions import OCRError

logger = logging.getLogger(__name__)


def _restore_pytorch_bin(model_name: str) -> None:
    """torch >= 2.6 时恢复之前被 _prefer_safetensors 重命名的 .bin.disabled。

    避免 transformers 因找不到 pytorch_model.bin 而重新下载 444MB。
    """
    # S1：HF_HOME 由 config.ensure_hf_home 统一设置，无需双轨回退
    hf_home = os.environ.get("HF_HOME")
    if not hf_home:
        return
    cache_root = Path(hf_home) / "hub"
    org_name = model_name.replace("/", "--")
    snapshots_dir = cache_root / f"models--{org_name}" / "snapshots"
    if not snapshots_dir.exists():
        return
    for snapshot in snapshots_dir.iterdir():
        if not snapshot.is_dir():
            continue
        disabled = snapshot / "pytorch_model.bin.disabled"
        pt_bin = snapshot / "pytorch_model.bin"
        if disabled.exists() and not pt_bin.exists():
            try:
                os.replace(disabled, pt_bin)
                logger.info("已恢复 %s/pytorch_model.bin（torch >= 2.6）", snapshot.name)
            except OSError as e:
                logger.warning("恢复 pytorch_model.bin 失败 %s: %s", snapshot.name, e)


def _prefer_safetensors(model_name: str) -> None:
    """在 HF 缓存中强制优先使用 safetensors，规避 torch.load CVE-2025-32434。

    背景：torch < 2.6 的 ``torch.load`` 存在 CVE-2025-32434 漏洞，transformers
    在加载 ``pytorch_model.bin`` 时会触发 ``check_torch_load_is_safe`` 直接抛错。
    torch >= 2.6 时 CVE 已修复，本函数直接跳过，让 transformers 正常使用缓存。

    仅当 torch < 2.6 且本地有 safetensors 时执行：
    1. **重命名 .bin 为 .bin.disabled**：用 ``os.replace`` 原子覆盖
    2. **清理 ``.no_exist/<commit>/model.safetensors`` 标记**
    """
    try:
        import torch as _torch
        if _torch.__version__ >= "2.6":
            # torch >= 2.6 已修复 CVE，无需特殊处理
            # 但需恢复之前被重命名的 .bin.disabled，避免重复下载 444MB
            _restore_pytorch_bin(model_name)
            return
    except ImportError:
        pass  # torch 未安装，继续尝试 safetensors 路径

    # S1：HF_HOME 由 config.ensure_hf_home 统一设置，无需双轨回退
    hf_home = os.environ.get("HF_HOME")
    if not hf_home:
        return  # 未配置环境变量：交由 transformers 自行处理，避免猜测路径误删

    cache_root = Path(hf_home) / "hub"
    if not cache_root.exists():
        return

    # HF 缓存目录格式：models--<org>--<name>/snapshots/<commit>/
    org_name = model_name.replace("/", "--")
    model_dir = cache_root / f"models--{org_name}"
    snapshots_dir = model_dir / "snapshots"
    if not snapshots_dir.exists():
        return

    no_exist_dir = model_dir / ".no_exist"

    for snapshot in snapshots_dir.iterdir():
        if not snapshot.is_dir():
            continue
        safetensors = snapshot / "model.safetensors"
        pt_bin = snapshot / "pytorch_model.bin"
        disabled = snapshot / "pytorch_model.bin.disabled"
        # 仅当 safetensors 存在且 .bin 未被处理时重命名
        if not (safetensors.exists() and pt_bin.exists()):
            continue

        # os.replace 原子覆盖：Windows 下目标存在时不报错（区别于 Path.rename）
        try:
            os.replace(pt_bin, disabled)
            logger.info(
                "已禁用 %s/pytorch_model.bin 以强制使用 safetensors", snapshot.name
            )
        except OSError as e:
            logger.warning("禁用 pytorch_model.bin 失败 %s: %s", snapshot.name, e)
            continue  # 重命名失败时跳过标记清理，让 transformers 抛原始错误

        # 清理 .no_exist/<commit>/model.safetensors 标记文件
        # transformers 用该标记记忆「main 分支不存在此文件」，不清理则即使
        # 本地有 safetensors 也会被忽略，仍去下载 pytorch_model.bin
        no_exist_marker = no_exist_dir / snapshot.name / "model.safetensors"
        if no_exist_marker.exists():
            try:
                no_exist_marker.unlink()
                logger.info(
                    "已清理 .no_exist/%s/model.safetensors 标记", snapshot.name
                )
            except OSError as e:
                # 标记清理失败不阻断：transformers 可能仍走 .bin 分支并报 CVE 错误
                logger.warning("清理 .no_exist 标记失败 %s: %s", snapshot.name, e)


class OCR:
    """manga-ocr 封装。

    模型默认从 HuggingFace 下载，下载位置由 HF_HOME 环境变量控制
    （config.ensure_hf_home 负责设置）。
    """

    def __init__(self, model_name: str = "kha-white/manga-ocr-base", force_cpu: bool = False):
        self._model_name = model_name
        self._force_cpu = force_cpu
        self._mocr: Any | None = None

    def _ensure_loaded(self) -> None:
        if self._mocr is not None:
            return
        try:
            from manga_ocr import MangaOcr
        except ImportError as e:
            raise OCRError(
                "未安装 manga-ocr。请运行: pip install manga-ocr"
            ) from e

        # 规避 torch.load CVE-2025-32434：torch < 2.6 加载 .bin 会失败，
        # 强制使用 safetensors（前提是仓库已下载 model.safetensors）
        _prefer_safetensors(self._model_name)

        device = "cpu" if self._force_cpu else None  # None 让 manga-ocr 自行选择
        logger.info("加载 manga-ocr 模型 %s（device=%s）", self._model_name, device or "auto")
        try:
            self._mocr = MangaOcr(self._model_name, force_cpu=self._force_cpu)
        # MangaOcr 初始化可能抛：ImportError(transformers 缺失)、
        # OSError(模型文件不可读)、RuntimeError(CUDA 初始化失败)、
        # ValueError(模型名无效)
        except (ImportError, OSError, RuntimeError, ValueError) as e:
            raise OCRError(f"加载 manga-ocr 模型失败: {e}") from e

    def recognize(
        self,
        image: Image.Image,
        mask: np.ndarray | None = None,
        dilate: int = 0,
    ) -> str:
        """识别图片中的文字。

        Args:
            image: PIL Image，通常是 bbox 裁剪后的子图
            mask: 可选，与 image 同尺寸的单通道 mask（255=文字像素，0=背景）
                  传入时会把背景像素置白，仅保留 mask 区域，减少噪声
            dilate: mask 膨胀像素数（0-50），仅 mask 非 None 时生效
        """
        self._ensure_loaded()
        assert self._mocr is not None

        rgb = image.convert("RGB")
        if mask is not None:
            if dilate > 0:
                import cv2
                kernel = np.ones((dilate, dilate), np.uint8)
                mask = cv2.dilate(mask, kernel, iterations=1)
            arr = np.array(rgb)
            white = np.array([255, 255, 255], dtype=np.uint8)
            arr[mask == 0] = white
            rgb = Image.fromarray(arr, "RGB")
        try:
            text = self._mocr(rgb)
        # manga-ocr 推理可能抛：RuntimeError(torch 推理失败)、
        # ValueError(输入格式错误)、TypeError(类型不匹配)、
        # AttributeError(模型未加载)
        except (RuntimeError, ValueError, TypeError, AttributeError) as e:
            raise OCRError(f"OCR 识别失败: {e}") from e

        # manga-ocr 偶尔返回 None
        return (text or "").strip()


def recognize_image(image: Image.Image, ocr: OCR | None = None) -> str:
    """便利函数：识别单张 PIL Image。"""
    ocr = ocr or OCR()
    return ocr.recognize(image)
