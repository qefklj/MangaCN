"""Topaz Gigapixel AI CLI 封装：档 3 超分回原像素。

V1.18.2：bbox 长+宽 > 1400 时，整数比例缩放后送 LaMa 推理，
修复后用 Topaz Gigapixel AI 超分回原始 bbox 尺寸。

像素保持约束：用 --width / --height 精确指定输出尺寸，强制零误差。
工具路径来自 config.topaz_exe_path，默认 C:\\APP\\Topaz Gigapixel AI 8.4.2\\gigapixel.exe。
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

logger = logging.getLogger(__name__)

# Topaz CLI 默认超时（秒）：大图超分可能较慢
DEFAULT_TOPAZ_TIMEOUT = 300


def upscale_image(
    image: Image.Image,
    target_width: int,
    target_height: int,
    exe_path: str,
    timeout: int = DEFAULT_TOPAZ_TIMEOUT,
) -> Image.Image:
    """调用 Topaz Gigapixel AI CLI 超分图像到精确尺寸。

    V1.18.2 档 3：缩放推理后，用 Topaz 超分回原始 bbox 尺寸。
    用 --width / --height 精确指定输出，保证零像素误差。

    Args:
        image: 待超分的 PIL 图像（RGB）
        target_width: 目标宽度（像素）
        target_height: 目标高度（像素）
        exe_path: gigapixel.exe 路径
        timeout: 超时秒数（默认 300）

    Returns:
        超分后的 PIL Image（RGB），尺寸精确等于 (target_width, target_height)

    Raises:
        FileNotFoundError: gigapixel.exe 不存在
        RuntimeError: Topaz 执行失败或未生成输出
        subprocess.TimeoutExpired: 超时
    """
    if not Path(exe_path).exists():
        raise FileNotFoundError(
            f"Topaz Gigapixel AI 可执行文件不存在: {exe_path}"
        )

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        input_path = tmp / "input.png"
        output_dir = tmp / "output"

        image.convert("RGB").save(input_path, "PNG")

        cmd = [
            exe_path,
            "-i", str(input_path),
            "-o", str(output_dir),
            "--cf",
            "--width", str(target_width),
            "--height", str(target_height),
            "-f", "png",
            "-q",
        ]
        logger.info("Topaz 超分: %dx%d -> %dx%d",
                    image.width, image.height, target_width, target_height)

        result = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        if result.returncode != 0:
            stderr = result.stderr.decode("utf-8", errors="replace")
            raise RuntimeError(
                f"Topaz Gigapixel AI 执行失败 (exit={result.returncode}): {stderr}"
            )

        output_files = list(output_dir.glob("*.png"))
        if not output_files:
            stderr = result.stderr.decode("utf-8", errors="replace")
            raise RuntimeError(
                f"Topaz 未生成输出文件，stderr: {stderr}"
            )

        # 立即加载到内存（TemporaryDirectory 退出后文件会被删除）
        with Image.open(output_files[0]) as upscaled:
            return upscaled.convert("RGB").copy()


def is_available(exe_path: str) -> bool:
    """检查 Topaz Gigapixel AI 是否可用（路径存在 + Windows 平台）。"""
    return sys.platform == "win32" and Path(exe_path).exists()
