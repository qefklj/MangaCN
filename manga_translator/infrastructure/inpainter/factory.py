"""修复后端工厂：按名称创建实例。

已注册六个后端：solid_fill / dominant_fill / grid_fill / lama_mpe / lama_large / big_lama_manga。
调用方传入配置中选择的名称 + 构造 kwargs（models_dir / device），工厂返回对应实例。

设计要点：
    - 使用函数注册表 + 懒导入（函数内 import 子模块），避免未安装
      onnxruntime / torch 的用户在 `import` 工厂时报错。
    - solid_fill / dominant_fill / grid_fill 后端构造参数为 corner_trim_ratio / ring_ratio 等，
      工厂内 _create_solid_fill / _create_dominant_fill / _create_grid_fill 吞掉其余 kwargs，
      保证上层 embed.py 可以统一 `create_inpainter(name, models_dir=..., device=...)`
      而无需按 name 分支判断。
    - V1.16：非 solid_fill / dominant_fill / grid_fill 后端在 fill() 中首次下载模型，若下载失败
      （国内网络不通 HuggingFace）自动回退到 SolidFillInpainter，避免整个嵌字阶段崩溃。
    - V1.18.1：white 后端重命名为 solid_fill，新增 dominant_fill 后端。
    - V1.18.6：新增 grid_fill 后端（自相关周期检测 + 四方向逐层拷贝）。
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image

from ...exceptions import ConfigError, EmbeddingError, ModelDownloadError
from .base import BBox, InpainterBackend
from .solid_fill import SolidFillInpainter

logger = logging.getLogger("manga_translator")

# 后端名称常量（与 config.INPAINTER_* 一致，但为避免循环引用此处独立定义）
NAME_SOLID_FILL = "solid_fill"
NAME_DOMINANT_FILL = "dominant_fill"
NAME_GRID_FILL = "grid_fill"
NAME_LAMA_MPE = "lama_mpe"
NAME_LAMA_LARGE = "lama_large"
NAME_BIG_LAMA_MANGA = "big_lama_manga"
NAME_LAMA_MANGA = "lama_manga"
NAME_LAMA_MANGA_DYNAMIC = "lama_manga_dynamic"
NAME_SD_INPAINTING = "sd_inpainting"
# V2.6：ComfyUI 工作流后端（Qwen-Image 系去字修复）
NAME_COMFYUI_QFIX = "comfyui_qwen"

# 支持精确文字 mask 的后端：包装器需把这些 kwargs 透传下去，
# 其余后端的 fill/fill_many 签名不接受这些参数。
_MASK_AWARE = frozenset({NAME_SD_INPAINTING, NAME_COMFYUI_QFIX})

# 包装器捕获后回退到 solid_fill 的异常。
# ModelDownloadError：本地后端首次下载权重失败（国内网络不通 HF）。
# EmbeddingError：ComfyUI 连通/执行失败（服务未启动、工作流报错等），
#   不捕获会让整个嵌字阶段中断，而纯色填充至少能产出可用结果。
_FALLBACK_ERRORS = (ModelDownloadError, EmbeddingError)


def _create_solid_fill(
    corner_trim_ratio: float = 0.2,
    ring_ratio: float = 0.05,
    **kwargs,
) -> InpainterBackend:
    """solid_fill 后端：函数内懒导入，吞掉其余 kwargs 以兼容统一调用签名。

    上层可能传 models_dir / device 等参数，solid_fill 后端不需要，直接忽略。
    """
    from .solid_fill import SolidFillInpainter as _SolidFillInpainter
    return _SolidFillInpainter(
        corner_trim_ratio=corner_trim_ratio,
        ring_ratio=ring_ratio,
    )


def _create_dominant_fill(
    corner_trim_ratio: float = 0.2,
    ring_ratio: float = 0.05,
    **kwargs,
) -> InpainterBackend:
    """dominant_fill 后端：函数内懒导入，吞掉其余 kwargs 以兼容统一调用签名。

    上层可能传 models_dir / device 等参数，dominant_fill 后端不需要，直接忽略。
    """
    from .dominant_fill import DominantFillInpainter
    return DominantFillInpainter(
        corner_trim_ratio=corner_trim_ratio,
        ring_ratio=ring_ratio,
    )


def _create_grid_fill(
    corner_trim_ratio: float = 0.2,
    ring_ratio: float = 0.05,
    manual_period: int = 1,  # V1.19.3：哨兵值 1=自动检测
    interval_ratio: float = 1.0,
    **kwargs,
) -> InpainterBackend:
    """grid_fill 后端：函数内懒导入，吞掉其余 kwargs 以兼容统一调用签名。

    上层可能传 models_dir / device 等参数，grid_fill 后端不需要，直接忽略。
    V1.18.6 新增。
    """
    from .grid_fill import GridFillInpainter
    return GridFillInpainter(
        corner_trim_ratio=corner_trim_ratio,
        ring_ratio=ring_ratio,
        manual_period=manual_period,
        interval_ratio=interval_ratio,
    )


def _create_lama_mpe(
    models_dir: Path,
    device: str = "auto",
    large_image_threshold: int = 1048576,
    bbox_side_threshold: int = 683,
    bbox_merge_threshold: int = 720,
    bbox_sum_threshold: int = 1400,
    topaz_exe_path: str = "",
    **kwargs,
) -> InpainterBackend:
    """LaMa fp32 后端：函数内懒导入，避免强制依赖 onnxruntime。

    V2.1.0.3：显式声明 LaMa 系列支持的参数，吞掉 corner_trim_ratio / ring_ratio /
    manual_period / interval_ratio 等仅适用于颜色填充/grid_fill 后端的 kwargs，
    避免 embed.py 统一传参时因 LaMa 构造函数不认识这些参数而抛 TypeError。
    """
    from .lama_mpe import LaMaMpeInpainter
    return LaMaMpeInpainter(
        models_dir=models_dir,
        device=device,
        large_image_threshold=large_image_threshold,
        bbox_side_threshold=bbox_side_threshold,
        bbox_merge_threshold=bbox_merge_threshold,
        bbox_sum_threshold=bbox_sum_threshold,
        topaz_exe_path=topaz_exe_path,
    )


def _create_lama_large(
    models_dir: Path,
    device: str = "auto",
    large_image_threshold: int = 1048576,
    bbox_side_threshold: int = 683,
    bbox_merge_threshold: int = 720,
    bbox_sum_threshold: int = 1400,
    topaz_exe_path: str = "",
    **kwargs,
) -> InpainterBackend:
    """LaMa large 后端：函数内懒导入，避免强制依赖 onnxruntime。

    V2.1.0.3：显式声明 LaMa 系列支持的参数，吞掉无关 kwargs（见 _create_lama_mpe）。
    """
    from .lama_large import LaMaLargeInpainter
    return LaMaLargeInpainter(
        models_dir=models_dir,
        device=device,
        large_image_threshold=large_image_threshold,
        bbox_side_threshold=bbox_side_threshold,
        bbox_merge_threshold=bbox_merge_threshold,
        bbox_sum_threshold=bbox_sum_threshold,
        topaz_exe_path=topaz_exe_path,
    )


def _create_big_lama_manga(
    models_dir: Path,
    device: str = "auto",
    large_image_threshold: int = 1048576,
    bbox_side_threshold: int = 683,
    bbox_merge_threshold: int = 720,
    bbox_sum_threshold: int = 1400,
    topaz_exe_path: str = "",
    **kwargs,
) -> InpainterBackend:
    """big_lama_manga 漫画特化后端：函数内懒导入，避免强制依赖 torch。

    V2.1.0.3：显式声明 LaMa 系列支持的参数，吞掉无关 kwargs（见 _create_lama_mpe）。
    """
    from .big_lama_manga import BigLamaMangaInpainter
    return BigLamaMangaInpainter(
        models_dir=models_dir,
        device=device,
        large_image_threshold=large_image_threshold,
        bbox_side_threshold=bbox_side_threshold,
        bbox_merge_threshold=bbox_merge_threshold,
        bbox_sum_threshold=bbox_sum_threshold,
        topaz_exe_path=topaz_exe_path,
    )


def _create_lama_manga(
    models_dir: Path,
    device: str = "auto",
    large_image_threshold: int = 1048576,
    bbox_side_threshold: int = 683,
    bbox_merge_threshold: int = 720,
    bbox_sum_threshold: int = 1400,
    topaz_exe_path: str = "",
    **kwargs,
) -> InpainterBackend:
    """lama_manga 漫画特化 ONNX 后端：函数内懒导入，避免强制依赖。
    
    与 lama_manga_dynamic 的区别：
    - 固定 512×512 输入，走 LargeImageMixin 大图分块
    - 共享 _OnnxLaMaInpainter 基类，与 lama_mpe / lama_large 一致
    """
    from .lama_manga import LaMaMangaInpainter
    return LaMaMangaInpainter(
        models_dir=models_dir,
        device=device,
        large_image_threshold=large_image_threshold,
        bbox_side_threshold=bbox_side_threshold,
        bbox_merge_threshold=bbox_merge_threshold,
        bbox_sum_threshold=bbox_sum_threshold,
        topaz_exe_path=topaz_exe_path,
    )


def _create_lama_manga_dynamic(
    models_dir: Path,
    device: str = "auto",
    large_image_threshold: int = 1048576,
    **kwargs,
) -> InpainterBackend:
    """lama_manga_dynamic 动态输入 ONNX 后端：函数内懒导入，避免强制依赖。

    与固定尺寸 LaMa 后端的区别：
    - 动态输入，无 resize_with_pad 流程
    - 吞掉 bbox_side_threshold / bbox_merge_threshold 等无关 kwargs
    """
    from .lama_manga_dynamic import LaMaMangaDynamicInpainter
    return LaMaMangaDynamicInpainter(
        models_dir=models_dir,
        device=device,
        large_image_threshold=large_image_threshold,
    )


def _create_sd_inpainting(
    models_dir: Path,
    device: str = "auto",
    large_image_threshold: int = 1048576,
    bbox_side_threshold: int = 341,
    bbox_merge_threshold: int = 720,
    bbox_sum_threshold: int = 1400,
    topaz_exe_path: str = "",
    num_inference_steps: int = 6,
    guidance_scale: float = 1.5,
    prompt: str = "anime background, clean, no text, seamless texture",
    negative_prompt: str = "text, watermark, signature, logo, blurry, low quality",
    denoise: float = 0.8,
    use_lcm_lora: bool = True,
    # V2.3.8.6：SD 蒙版膨胀系数（推理蒙版与贴回蒙版统一使用）
    mask_dilate_mode: str = "ratio",
    mask_dilate_ratio: float = 0.015,
    mask_dilate_px: int = 27,
    # V2.3.9：SD 色块检测与重修复
    color_block_detect: bool = True,
    color_block_guidances: list[float] | None = None,
    color_block_denoises: list[float] | None = None,
    color_block_grad_threshold: float = 10.0,
    color_block_area_ratio: float = 0.7,
    color_block_min_side: int = 32,
    **kwargs,
) -> InpainterBackend:
    """sd_inpainting 后端：anything-4.0 + LCM-LoRA，函数内懒导入避免强制依赖。

    与 LaMa 后端的区别：
    - 扩散模型多步去噪，能生成更丰富背景细节
    - LCM-LoRA 加速至 6 步推理
    - bbox_side_threshold 默认 341（512×2/3，SD 输入为 512²）
    - V2.3.7：denoise 重绘强度（0.1-2.0，默认 0.6）+ mask 环带颜色预填充，
      消除 CG 彩漫大块游离文字上的渐变灰块
    - V2.3.8.2：放弃环带颜色预填充（实测让 SD 结果模糊）；新增
      use_lcm_lora=False 时用模型自带调度器（非 LCM）
    - V2.3.8.6：蒙版膨胀系数（长边比例 0.015 或固定像素），推理/贴回统一
    """
    from .sd_inpainting import SDInpaintingInpainter
    return SDInpaintingInpainter(
        models_dir=models_dir,
        device=device,
        large_image_threshold=large_image_threshold,
        bbox_side_threshold=bbox_side_threshold,
        bbox_merge_threshold=bbox_merge_threshold,
        bbox_sum_threshold=bbox_sum_threshold,
        topaz_exe_path=topaz_exe_path,
        num_inference_steps=num_inference_steps,
        guidance_scale=guidance_scale,
        prompt=prompt,
        negative_prompt=negative_prompt,
        denoise=denoise,
        use_lcm_lora=use_lcm_lora,
        mask_dilate_mode=mask_dilate_mode,
        mask_dilate_ratio=mask_dilate_ratio,
        mask_dilate_px=mask_dilate_px,
        color_block_detect=color_block_detect,
        color_block_guidances=color_block_guidances,
        color_block_denoises=color_block_denoises,
        color_block_grad_threshold=color_block_grad_threshold,
        color_block_area_ratio=color_block_area_ratio,
        color_block_min_side=color_block_min_side,
    )


def _create_comfyui_workflow(
    comfy_base_url: str = "http://127.0.0.1:8188",
    comfy_workflow_path: str = "",
    comfy_prompt: str = "",
    comfy_timeout: float = 300.0,
    comfy_context_ratio: float = 0.6,
    comfy_max_side: int = 1280,
    comfy_steps: int = 0,
    comfy_cfg: float = 0.0,
    comfy_denoise: float = 0.0,
    comfy_seed: int = -1,
    comfy_image_node: str = "",
    comfy_mask_node: str = "",
    comfy_prompt_node: str = "",
    comfy_seed_node: str = "",
    **kwargs,
) -> InpainterBackend:
    """comfyui_qwen 后端：把原图+遮罩送进外部 ComfyUI 工作流。

    与 sd_inpainting 的关键差异：不加载本地权重，模型、采样器与 LoRA 全部由
    工作流文件决定，因此可以直接驱动 Qwen-Image-2.1 / Qwen-Image-Edit 这类
    本地进程装不下的大模型。吞掉 models_dir / device 等无关 kwargs。

    参数全部以 comfy_ 前缀命名：上层 embed 用一套 kwargs 同时喂所有后端，
    SD 后端占用 prompt/denoise/steps，加前缀后可避免两套参数互相串味。
    """
    from .comfyui_workflow_inpainter import (
        DEFAULT_COMFY_PROMPT,
        ComfyUIWorkflowInpainter,
    )
    return ComfyUIWorkflowInpainter(
        comfy_base_url=comfy_base_url,
        comfy_workflow_path=comfy_workflow_path,
        comfy_prompt=comfy_prompt or DEFAULT_COMFY_PROMPT,
        comfy_timeout=comfy_timeout,
        comfy_context_ratio=comfy_context_ratio,
        comfy_max_side=comfy_max_side,
        comfy_steps=comfy_steps,
        comfy_cfg=comfy_cfg,
        comfy_denoise=comfy_denoise,
        comfy_seed=comfy_seed,
        comfy_image_node=comfy_image_node,
        comfy_mask_node=comfy_mask_node,
        comfy_prompt_node=comfy_prompt_node,
        comfy_seed_node=comfy_seed_node,
    )


# 已注册后端（函数注册表 + 懒导入）
_BACKENDS: dict[str, Callable[..., InpainterBackend]] = {
    NAME_SOLID_FILL: _create_solid_fill,
    NAME_DOMINANT_FILL: _create_dominant_fill,
    NAME_GRID_FILL: _create_grid_fill,
    NAME_LAMA_MPE: _create_lama_mpe,
    NAME_LAMA_LARGE: _create_lama_large,
    NAME_BIG_LAMA_MANGA: _create_big_lama_manga,
    NAME_LAMA_MANGA: _create_lama_manga,
    NAME_LAMA_MANGA_DYNAMIC: _create_lama_manga_dynamic,
    NAME_SD_INPAINTING: _create_sd_inpainting,
    NAME_COMFYUI_QFIX: _create_comfyui_workflow,
}


def available_backends() -> list[str]:
    """返回当前可用的后端名称列表。"""
    return list(_BACKENDS.keys())


def is_supported(name: str) -> bool:
    """后端是否已实现（而非仅在配置中声明）。"""
    return name in _BACKENDS


class _InpainterWithFallback:
    """非 solid_fill / dominant_fill 后端的包装器：首次 fill()/fill_many() 下载模型失败时
    自动回退到 SolidFill 纯色填充。

    国内网络无法直连 HuggingFace，lama_* 后端在首次 fill()/fill_many() 时
    调用 download_weight() 会因连接超时抛出 ModelDownloadError。
    包装器捕获该异常后切换为 SolidFillInpainter 继续执行，后续调用
    直接走纯色填充，不再重试下载。

    V1.17.10：新增 fill_many 委托方法，与 fill 保持一致的回退逻辑，
    避免 embed.py 调用 fill_many 时因包装器缺少方法抛 AttributeError
    导致任务卡死（异常不在 embed/task_manager 捕获范围内）。
    V1.18.1：回退对象从 WhiteFillInpainter 改为 SolidFillInpainter。
    """

    def __init__(self, wrapped: InpainterBackend, name: str) -> None:
        self._wrapped = wrapped
        self._fallback: InpainterBackend | None = None
        self._name = name

    @property
    def name(self) -> str:
        """V2.3.8.2：透传被包装后端名称，供调用方判断是否传 mask。"""
        return self._wrapped.name

    def fill(
        self,
        image: Image.Image,
        bbox: BBox,
        mask: np.ndarray | None = None,
        mask_dilate_px: int = 0,
        color_block_report: list[str] | None = None,  # V2.3.9
        report_id: str | None = None,                  # V2.3.9
    ) -> Image.Image:
        """V2.3.8.2：mask 仅透传给支持它的 sd_inpainting 后端，其余后端忽略。
        V2.3.8.3：mask_dilate_px 同步透传，膨胀统一由设置页控制。
        V2.3.9：color_block_report / report_id 仅透传给 sd_inpainting 后端
        （其余后端签名不支持该参数，忽略；SolidFill 回退分支同理忽略）。
        """
        if self._fallback is not None:
            return self._fallback.fill(image, bbox)
        try:
            if self._name in _MASK_AWARE:
                return self._wrapped.fill(
                    image, bbox, mask=mask, mask_dilate_px=mask_dilate_px,
                    color_block_report=color_block_report,
                    report_id=report_id,
                )
            return self._wrapped.fill(image, bbox)
        except _FALLBACK_ERRORS as e:
            logger.warning(
                "%s 修复后端不可用，自动回退到 solid_fill 纯色填充: %s",
                self._name, e,
            )
            self._fallback = SolidFillInpainter()
            return self._fallback.fill(image, bbox)

    def fill_many(
        self,
        image: Image.Image,
        bboxes: list[BBox],
        fill_expand_ratio: float = 0.0,
        mask_paths: list[str | None] | None = None,
        mask_dilate_px: int = 0,
        color_block_report: list[str] | None = None,  # V2.3.9
        report_ids: list[str] | None = None,          # V2.3.9
    ) -> Image.Image:
        """V1.17.10：整图修复委托方法，与 fill 保持一致的回退逻辑。

        V1.18.6：透传 fill_expand_ratio 给被包装后端。
        V1.19.0：透传 mask_paths 给被包装后端。
        V2.1.0.4：透传 mask_dilate_px 给被包装后端。
        V2.3.9：color_block_report / report_ids 仅透传给 sd_inpainting 后端
        （其余后端签名不支持，忽略；SolidFill 回退分支同理忽略）。
        """
        if self._fallback is not None:
            return self._fallback.fill_many(
                image, bboxes, fill_expand_ratio, mask_paths, mask_dilate_px,
            )
        try:
            if self._name in _MASK_AWARE:
                return self._wrapped.fill_many(
                    image, bboxes, fill_expand_ratio, mask_paths, mask_dilate_px,
                    color_block_report=color_block_report, report_ids=report_ids,
                )
            return self._wrapped.fill_many(
                image, bboxes, fill_expand_ratio, mask_paths, mask_dilate_px,
            )
        except _FALLBACK_ERRORS as e:
            logger.warning(
                "%s 修复后端不可用，自动回退到 solid_fill 纯色填充: %s",
                self._name, e,
            )
            self._fallback = SolidFillInpainter()
            return self._fallback.fill_many(
                image, bboxes, fill_expand_ratio, mask_paths, mask_dilate_px,
            )

    def close(self) -> None:
        """释放被包装后端的资源（如有 close 方法）。"""
        if hasattr(self._wrapped, "close"):
            self._wrapped.close()


def create_inpainter(name: str, **kwargs) -> InpainterBackend:
    """按名称创建修复后端实例。

    Args:
        name: 后端名称（solid_fill / dominant_fill / lama_mpe / lama_large / big_lama_manga）
        **kwargs: 透传给后端构造函数。solid_fill / dominant_fill 后端会吞掉
            models_dir / device 等无关 kwargs，仅使用 corner_trim_ratio / ring_ratio；
            lama_mpe / lama_large / big_lama_manga 需要 models_dir + device。

    Raises:
        ConfigError: 未知后端名称。

    V1.16：非 solid_fill / dominant_fill / grid_fill 后端自动包装 _InpainterWithFallback，
    首次 fill() 下载模型失败时自动回退到纯色填充，避免整个嵌字阶段崩溃。
    V1.18.1：white 后端重命名为 solid_fill，新增 dominant_fill 后端。
    V1.18.6：新增 grid_fill 后端（无外部模型依赖，不包装 _InpainterWithFallback）。
    """
    if name not in _BACKENDS:
        raise ConfigError(
            f"未知修复后端: {name}。可用: {available_backends()}"
        )
    backend = _BACKENDS[name](**kwargs)
    # solid_fill / dominant_fill / grid_fill 无外部模型依赖，不包装回退逻辑
    if name not in (NAME_SOLID_FILL, NAME_DOMINANT_FILL, NAME_GRID_FILL):
        backend = _InpainterWithFallback(backend, name)
    return backend


# V2.1.4：inpainter 模块级单例缓存
# 多项目共享同一 inpainter 实例，避免并发嵌字时 VRAM 线性增长
_inpainter_lock = threading.Lock()
_inpainter_cache: dict[str, InpainterBackend] = {}


def get_inpainter(name: str, **kwargs) -> InpainterBackend:
    """模块级 inpainter 单例。多项目共享同一实例。

    首次调用按 name + 参数创建实例（经 create_inpainter 包装 _InpainterWithFallback），
    后续同名调用直接复用缓存实例。

    线程安全说明：
    - onnxruntime.InferenceSession.run() 线程安全，多项目可并发推理同一 session
    - torch.jit.ScriptModule 在 torch.no_grad() 下 forward 线程安全
    - 模型加载（session/model 创建）非线程安全，由各后端内部锁保护

    缓存键为 name：同一进程内同后端只加载一份模型权重。
    不同后端（如 lama_mpe 和 lama_large）各自独立缓存。

    放在 core/inpainter/factory.py 而非 web/task_manager.py，
    保持 pipeline → core 的依赖方向，避免循环依赖。

    Args:
        name: 后端名称（solid_fill / dominant_fill / lama_mpe / lama_large / big_lama_manga）
        **kwargs: 透传给 create_inpainter（仅首次调用生效，后续调用忽略）

    Returns:
        共享的 InpainterBackend 实例（已包装 _InpainterWithFallback）
    """
    with _inpainter_lock:
        if name not in _inpainter_cache:
            logger.info("首次创建 inpainter 单例: %s", name)
            _inpainter_cache[name] = create_inpainter(name, **kwargs)
        else:
            logger.debug("复用 inpainter 单例: %s", name)
        return _inpainter_cache[name]


def clear_inpainter_cache() -> None:
    """清空 inpainter 单例缓存并释放资源。

    仅供测试或进程退出前调用。调用后会 close 所有缓存实例（如有 close 方法）。
    """
    global _inpainter_cache
    with _inpainter_lock:
        for name, inpainter in _inpainter_cache.items():
            if hasattr(inpainter, "close"):
                try:
                    inpainter.close()  # type: ignore[attr-defined]
                except (OSError, ValueError, RuntimeError):
                    logger.debug("close inpainter %s 时异常（已忽略）", name)
        _inpainter_cache = {}
