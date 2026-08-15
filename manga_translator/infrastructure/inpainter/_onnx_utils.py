"""ONNX 推理共享工具：LaMa 系列修复后端共用。

提供：
- 设备/Provider 选择（CUDA 优先，CPU 回退）
- 权重下载与 SHA256 校验
- 等比缩放 + padding（推理前）与还原（推理后）
- 二值 mask 构造
- ONNX 会话懒加载
- Windows 下自动复用 PyTorch 自带的 CUDA/cuDNN DLL

设计原则：本模块不依赖具体后端的权重 URL 或输入尺寸，
这些由调用方（LaMaMpeInpainter / LaMaLargeInpainter）传入。
"""
from __future__ import annotations

import hashlib
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from PIL import Image

from ...exceptions import ModelDownloadError

logger = logging.getLogger(__name__)

# 默认推理超时（秒）
DEFAULT_INFERENCE_TIMEOUT = 120

# 模型输入默认尺寸（LaMa 系列常用 1024×1024）
DEFAULT_INPUT_SIZE = (1024, 1024)

# Windows 下 torch/lib DLL 是否已加入搜索路径（进程内只加一次）
_torch_cuda_dlls_added = False


def _ensure_torch_cuda_dlls() -> None:
    """确保 onnxruntime-gpu 能加载 CUDA 共享库。

    Windows：把 PyTorch 自带的 CUDA/cuDNN DLL 目录加入搜索路径，
    免装系统级 CUDA Toolkit。
    Linux/WSL2：初始化 PyTorch CUDA 上下文，让 onnxruntime 能通过
    cudaSetDevice 找到 GPU 设备（WSL2 GPU-PV 驱动需要预热 CUDA 上下文）。

    进程内只执行一次（_torch_cuda_dlls_added 标志位）。
    """
    global _torch_cuda_dlls_added
    if _torch_cuda_dlls_added:
        return
    _torch_cuda_dlls_added = True
    try:
        import torch  # type: ignore[import]
    except ImportError:
        # 未安装 torch，跳过（onnxruntime 会回退 CPU）
        return

    if sys.platform == "win32":
        torch_lib = Path(torch.__file__).parent / "lib"
        if torch_lib.is_dir():
            os.add_dll_directory(str(torch_lib))
            logger.info("已将 torch/lib 加入 DLL 搜索路径: %s", torch_lib)
    else:
        # Linux/WSL2：初始化 CUDA 上下文，让 onnxruntime 能通过
        # cudaSetDevice 找到 GPU 设备（WSL2 GPU-PV 需要预热）
        if torch.cuda.is_available():
            torch.cuda.init()
            logger.info(
                "已初始化 PyTorch CUDA 上下文 (device_count=%d)",
                torch.cuda.device_count(),
            )
        else:
            logger.debug("CUDA 不可用，跳过上下文初始化")


@dataclass
class PadInfo:
    """等比缩放 + padding 的元信息，用于推理后还原。

    Attributes:
        original_size: 原图 (width, height)
        target_size: 目标尺寸 (width, height)
        pad_left: 左侧 padding 像素
        pad_top: 上方 padding 像素
        scale: 缩放比例（原 → 目标）
    """
    original_size: tuple[int, int]
    target_size: tuple[int, int]
    pad_left: int
    pad_top: int
    scale: float


def pick_onnx_providers(device: str = "auto") -> list[str]:
    """按 device 选择 ONNX Runtime Provider。

    Args:
        device: "auto" | "cuda" | "cpu"
            - auto: 优先 CUDA，回退 CPU
            - cuda: 强制 CUDA，不可用则抛 RuntimeError
            - cpu: 强制 CPU

    Returns:
        Provider 列表，如 ["CUDAExecutionProvider", "CPUExecutionProvider"]
    """
    if device == "cpu":
        return ["CPUExecutionProvider"]

    # auto / cuda：尝试 CUDA
    try:
        import onnxruntime as ort  # type: ignore[import]
    except ImportError as e:
        raise RuntimeError(
            "未安装 onnxruntime。请：pip install onnxruntime"
            "（GPU 用户安装 onnxruntime-gpu）"
        ) from e

    available = ort.get_available_providers()
    has_cuda = "CUDAExecutionProvider" in available

    if device == "cuda" and not has_cuda:
        raise RuntimeError(
            "强制要求 CUDA 但 onnxruntime 未提供 CUDAExecutionProvider。"
            "请安装 onnxruntime-gpu 并确认 CUDA 环境。"
        )

    if has_cuda:
        logger.info("ONNX Runtime 使用 CUDA 推理")
        return ["CUDAExecutionProvider", "CPUExecutionProvider"]

    logger.warning(
        "ONNX Runtime 仅 CPU 可用，推理速度较慢（单图 5-30 秒）。"
        "如需加速请安装 onnxruntime-gpu。"
    )
    return ["CPUExecutionProvider"]


def download_weight(
    url: str,
    dest: Path,
    sha256: str | None = None,
    timeout: int = 300,
    chunk_size: int = 65536,
) -> Path:
    """下载权重文件到 dest，可选 SHA256 校验。

    原子写入：先下载到 .part 临时文件，校验通过后 rename。
    """
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)

    if dest.exists():
        logger.info("权重已存在，跳过下载: %s", dest)
        return dest

    part_path = dest.with_suffix(dest.suffix + ".part")
    logger.info("下载权重: %s -> %s", url, dest)

    try:
        req = Request(url, headers={"User-Agent": "manga-translator/0.1"})
        with urlopen(req, timeout=timeout) as resp:
            with part_path.open("wb") as f:
                while True:
                    chunk = resp.read(chunk_size)
                    if not chunk:
                        break
                    f.write(chunk)
    except OSError as e:
        part_path.unlink(missing_ok=True)
        raise ModelDownloadError(f"下载失败 {url}: {e}") from e

    # SHA256 校验
    if sha256:
        actual = _sha256_of_file(part_path)
        if actual.lower() != sha256.lower():
            part_path.unlink(missing_ok=True)
            raise ModelDownloadError(
                f"SHA256 校验失败: 预期 {sha256}，实际 {actual}"
            )
        logger.info("SHA256 校验通过")

    # 原子 rename
    part_path.replace(dest)
    return dest


def _sha256_of_file(path: Path, chunk_size: int = 65536) -> str:
    """计算文件 SHA256，返回十六进制字符串。"""
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def resize_with_pad(
    image: Image.Image,
    target_size: tuple[int, int] = DEFAULT_INPUT_SIZE,
    fill: tuple[int, int, int] = (0, 0, 0),
) -> tuple[Image.Image, PadInfo]:
    """等比缩放图片到 target_size，不足部分用 fill 填充。

    返回 (新图像, PadInfo)。PadInfo 用于推理后还原。

    保证图片不变形：按较短边缩放，另一维居中 padding。
    """
    src_w, src_h = image.size
    tgt_w, tgt_h = target_size

    # 计算缩放比例（取较短边）
    scale = min(tgt_w / src_w, tgt_h / src_h)
    new_w = int(round(src_w * scale))
    new_h = int(round(src_h * scale))

    # 缩放（LANCZOS 高质量）
    resized = image.convert("RGB").resize((new_w, new_h), Image.LANCZOS)

    # 创建目标画布并居中 paste
    canvas = Image.new("RGB", (tgt_w, tgt_h), fill)
    pad_left = (tgt_w - new_w) // 2
    pad_top = (tgt_h - new_h) // 2
    canvas.paste(resized, (pad_left, pad_top))

    info = PadInfo(
        original_size=(src_w, src_h),
        target_size=target_size,
        pad_left=pad_left,
        pad_top=pad_top,
        scale=scale,
    )
    return canvas, info


def restore_from_pad(
    image: Image.Image,
    info: PadInfo,
) -> Image.Image:
    """将 resize_with_pad 的输出还原为原始尺寸。

    步骤：
    1. 裁剪掉 padding，得到缩放后的纯内容
    2. 按反向 scale 缩放回原始尺寸
    """
    tgt_w, tgt_h = info.target_size
    src_w, src_h = info.original_size

    # 裁剪 padding
    new_w = int(round(src_w * info.scale))
    new_h = int(round(src_h * info.scale))
    # 防御：clamp 裁剪范围
    crop_box = (
        info.pad_left,
        info.pad_top,
        min(info.pad_left + new_w, tgt_w),
        min(info.pad_top + new_h, tgt_h),
    )
    cropped = image.crop(crop_box)

    # 反向缩放回原尺寸
    restored = cropped.resize((src_w, src_h), Image.LANCZOS)
    return restored


def build_mask(
    width: int,
    height: int,
    bbox: tuple[int, int, int, int],
    invert: bool = False,
) -> Image.Image:
    """构造二值 mask 图像。

    Args:
        width: 图像宽
        height: 图像高
        bbox: (x1, y1, x2, y2) 待修复区域
        invert: False（默认）= bbox 内白（255）外黑（0）；
                True = 反转

    Returns:
        PIL.Image "L" 模式，单通道 0/255
    """
    from PIL import ImageDraw

    mask = Image.new("L", (width, height), 0 if not invert else 255)
    draw = ImageDraw.Draw(mask)
    x1, y1, x2, y2 = bbox
    fill_val = 255 if not invert else 0
    if x2 > x1 and y2 > y1:
        draw.rectangle([x1, y1, x2 - 1, y2 - 1], fill=fill_val)
    return mask


def build_multi_mask(
    width: int,
    height: int,
    bboxes: list[tuple[int, int, int, int]],
) -> Image.Image:
    """构造多 bbox 合并的二值 mask（V1.17.10 整图修复用）。

    所有 bbox 区域填充为白（255），其余为黑（0）。
    用于整图单次推理：合并多个文字块区域为单个 mask，避免逐块推理。

    Args:
        width: 图像宽
        height: 图像高
        bboxes: 多个 (x1, y1, x2, y2) 待修复区域列表

    Returns:
        PIL.Image "L" 模式，单通道 0/255
    """
    from PIL import ImageDraw

    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    for bbox in bboxes:
        x1, y1, x2, y2 = bbox
        if x2 > x1 and y2 > y1:
            draw.rectangle([x1, y1, x2 - 1, y2 - 1], fill=255)
    return mask


def composite_inpaint(
    original: Image.Image,
    inpainted: Image.Image,
    bbox: tuple[int, int, int, int],
) -> Image.Image:
    """将修复后的区域贴回原图对应位置。

    仅 bbox 区域使用 inpainted，其他区域保留 original。
    这样保证原图非文字区域像素级不变，仅文字区域被修复。

    Args:
        original: 原图（RGB）
        inpainted: 修复后的完整图（同尺寸）
        bbox: (x1, y1, x2, y2) 待替换区域
    """
    original = original.convert("RGB").copy()
    inpainted = inpainted.convert("RGB")
    x1, y1, x2, y2 = bbox
    # 防御：clamp bbox
    w, h = original.size
    x1 = max(0, min(x1, w))
    y1 = max(0, min(y1, h))
    x2 = max(0, min(x2, w))
    y2 = max(0, min(y2, h))
    if x2 > x1 and y2 > y1:
        cropped = inpainted.crop((x1, y1, x2, y2))
        original.paste(cropped, (x1, y1))
    return original


def create_onnx_session(
    model_path: Path,
    providers: list[str] | None = None,
) -> Any:
    """创建 ONNX Runtime 推理会话。

    懒加载 onnxruntime，避免未安装 AI 后端用户被强制安装。
    Windows 下会自动把 torch/lib 加入 DLL 搜索路径（见 _ensure_torch_cuda_dlls），
    让 onnxruntime-gpu 能复用 PyTorch 自带的 CUDA/cuDNN DLL，免装系统级 CUDA。
    """
    # Windows：先把 torch/lib 的 CUDA DLL 加入搜索路径，再创建 session
    _ensure_torch_cuda_dlls()

    try:
        import onnxruntime as ort  # type: ignore[import]
    except ImportError as e:
        raise RuntimeError(
            "未安装 onnxruntime。请：pip install onnxruntime"
            "（GPU 用户安装 onnxruntime-gpu）"
        ) from e

    if providers is None:
        providers = ["CPUExecutionProvider"]

    logger.info("加载 ONNX 模型: %s (providers=%s)", model_path, providers)
    sess_options = ort.SessionOptions()
    # 限制线程数，避免 CPU 模式下过度占用
    sess_options.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
    return ort.InferenceSession(
        str(model_path),
        sess_options=sess_options,
        providers=providers,
    )
