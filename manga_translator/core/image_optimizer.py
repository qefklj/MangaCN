"""图像输出优化器：调用外部工具压缩图片。

沿用既有图像压缩工具 modules/compressor.py 的命令参数与设计：
    - jpegoptim（MozJPEG）：JPEG 有损压缩，输出到 stdout 后写回原文件
    - pngquant + oxipng：PNG 有损调色板压缩 + 无损二次优化
    - oxipng：PNG 无损压缩（默认 auto/lossless 模式仅此步）
    - cwebp：WebP 有损压缩

设计要点：
    - 5 步工具发现顺序：custom_paths → shutil.which → tools_dir/{name}.exe
      → tools_dir/{name} → cwd/tools/{name}.exe → cwd/tools/{name}
    - 失败容忍：任何工具失败/超时返回原路径，不抛异常
    - alpha 预检：JPEG 优化前检查图片模式，RGBA/LA/P 跳过 jpegoptim
    - Windows 隐藏窗口：subprocess.CREATE_NO_WINDOW
    - mode 语义：
        off       → 直接返回原路径
        lossless  → PNG 仅 oxipng；JPEG/WebP 跳过
        lossy     → PNG pngquant+oxipng；JPEG jpegoptim；WebP cwebp
        auto      → PNG lossless + JPEG/WebP lossy（默认）
"""

from __future__ import annotations

import logging
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from shutil import which as shutil_which
from typing import Optional

from PIL import Image

from ..config import AppConfig

logger = logging.getLogger(__name__)

# mode 常量（与 config.OPTIMIZER_* 一致，独立定义以避免循环引用）
MODE_AUTO = "auto"
MODE_OFF = "off"
MODE_LOSSLESS = "lossless"
MODE_LOSSY = "lossy"

# 工具发现候选后缀（Windows 优先 .exe）
_TOOL_EXE_CANDIDATES = (
    ("{name}.exe", "{name}") if sys.platform == "win32" else ("{name}",)
)


@dataclass
class OptimizerConfig:
    """图像优化器配置。

    Attributes:
        mode: 优化模式（auto / off / lossless / lossy）
        tools_dir: 外部工具所在目录（S0-1：默认空 Path，需用户在 config.toml 或设置页配置；
            为空时 ImageOptimizer 在 __init__ 记录 warning 并跳过所有优化）
        custom_paths: 工具名 → 显式路径映射，优先级最高
        jpeg_quality: JPEG 质量（jpegoptim --max=N，1-100）
        webp_quality: WebP 质量（cwebp -q N，1-100）
        png_lossy_quality: PNG 有损质量范围（pngquant --quality=MIN-MAX）
    """

    mode: str = MODE_AUTO
    tools_dir: Path = field(default_factory=lambda: Path(""))
    custom_paths: dict[str, str] = field(default_factory=dict)
    jpeg_quality: int = 100  # S2-6：与 AppConfig.jpeg_quality 对齐（默认最高质量）
    webp_quality: int = 100  # 与 embed._save_with_pillow 对齐
    png_lossy_quality: str = "90-99"


class ImageOptimizer:
    """图像输出优化器：按扩展名分发到对应工具。

    所有方法均失败容忍：工具缺失/超时/返回非零时返回原路径，不抛异常。
    """

    def __init__(self, config: OptimizerConfig) -> None:
        self._cfg = config
        self._tools_cache: dict[str, Optional[str]] = {}
        # S0-1：tools_dir 为空时记录一次 warning，optimize 中静默跳过避免每张图都 warning
        # 注意：Path("") 在 pathlib 中等同 Path(".")，str() 返回 '.'；二者均视为未配置
        self._tools_dir_empty = str(config.tools_dir) in ("", ".")
        if self._tools_dir_empty:
            logger.warning(
                "未配置图片压缩工具目录（optimizer_tools_dir 为空），跳过所有图像优化。"
                "请在 config.toml 或设置页配置 optimizer_tools_dir 后启用优化。"
            )

    def optimize(self, path: Path) -> Path:
        """根据扩展名分发到对应优化方法。

        Args:
            path: 待优化图片路径（原地优化，返回同一路径）

        Returns:
            优化后的路径（通常与输入相同；失败时也返回原路径）
        """
        if self._cfg.mode == MODE_OFF:
            return path
        # S0-1：tools_dir 为空时静默跳过（warning 已在 __init__ 记录一次）
        if self._tools_dir_empty:
            return path

        ext = path.suffix.lower()
        if ext in (".jpg", ".jpeg"):
            return self._optimize_jpeg(path)
        if ext == ".png":
            return self._optimize_png(path)
        if ext == ".webp":
            return self._optimize_webp(path)
        # 未知扩展名不处理
        return path

    def available_tools(self) -> dict[str, Optional[str]]:
        """探测所有工具可用性，返回 {工具名: 路径 or None}。"""
        return {
            name: self._discover_tool(name)
            for name in ("jpegoptim", "oxipng", "pngquant", "cwebp")
        }

    def _discover_tool(self, name: str) -> Optional[str]:
        """5 步发现顺序查找工具路径，结果缓存。

        顺序：
            1. custom_paths[name]（用户显式指定，最高优先级）
            2. shutil.which(name)（系统 PATH）
            3. tools_dir/{name}.exe（Windows）或 tools_dir/{name}（其他平台）
            4. cwd/tools/{name}.exe 或 cwd/tools/{name}
        """
        if name in self._tools_cache:
            return self._tools_cache[name]

        candidates: list[Path] = []

        # 1. custom_paths 优先
        if name in self._cfg.custom_paths:
            candidates.append(Path(self._cfg.custom_paths[name]))

        # 2. 系统 PATH
        sys_path = shutil_which(name)
        if sys_path:
            candidates.append(Path(sys_path))

        # 3. tools_dir 下的候选（.exe + 无后缀）
        for exe_tmpl in _TOOL_EXE_CANDIDATES:
            candidates.append(self._cfg.tools_dir / exe_tmpl.format(name=name))

        # 4. cwd/tools 下的候选
        cwd_tools = Path.cwd() / "tools"
        for exe_tmpl in _TOOL_EXE_CANDIDATES:
            candidates.append(cwd_tools / exe_tmpl.format(name=name))

        for candidate in candidates:
            if candidate.exists():
                self._tools_cache[name] = str(candidate)
                return str(candidate)

        self._tools_cache[name] = None
        return None

    def _run_subprocess(
        self, cmd: list[str], timeout: int = 120
    ) -> Optional[subprocess.CompletedProcess]:
        """运行外部工具子进程，统一处理超时与 OS 错误。

        Windows 下使用 CREATE_NO_WINDOW 隐藏控制台窗口，避免 GUI 模式下频繁弹窗。
        """
        creationflags = 0
        if sys.platform == "win32":
            creationflags = subprocess.CREATE_NO_WINDOW
        try:
            return subprocess.run(
                cmd,
                capture_output=True,
                timeout=timeout,
                creationflags=creationflags,
            )
        except subprocess.TimeoutExpired:
            logger.warning("工具超时（%ds）: %s", timeout, cmd[0])
        except OSError as e:
            logger.warning("工具执行异常: %s - %s", cmd[0], e)
        return None

    def _optimize_jpeg(self, path: Path) -> Path:
        """JPEG 优化：jpegoptim（MozJPEG）。

        alpha 预检：RGBA/LA/P 模式跳过 jpegoptim（不支持 alpha），返回原路径。
        jpegoptim 输出到 stdout，写回原文件。
        """
        # auto/lossy 模式才处理 JPEG；lossless 模式跳过（jpegoptim 是有损）
        if self._cfg.mode == MODE_LOSSLESS:
            return path

        tool = self._discover_tool("jpegoptim")
        if not tool:
            return path

        # alpha 预检
        try:
            with Image.open(path) as img_check:
                if img_check.mode in ("RGBA", "LA", "P"):
                    logger.info("JPEG 含 alpha 通道，跳过 jpegoptim: %s", path)
                    return path
        except (OSError, Image.UnidentifiedImageError) as e:
            logger.warning("jpegoptim 预检失败，跳过: %s - %s", path, e)
            return path

        cmd = [
            tool,
            f"--max={self._cfg.jpeg_quality}",
            "--strip-com",
            "--strip-exif",
            "--all-progressive",
            "--stdout",
            str(path),
        ]
        result = self._run_subprocess(cmd)
        if result and result.returncode == 0 and result.stdout:
            try:
                path.write_bytes(result.stdout)
            except OSError as e:
                logger.warning("jpegoptim 写入失败: %s - %s", path, e)
        return path

    def _optimize_png(self, path: Path) -> Path:
        """PNG 优化：根据 mode 选择 lossless（仅 oxipng）或 lossy（pngquant+oxipng）。"""
        if self._cfg.mode == MODE_LOSSY:
            return self._optimize_png_lossy(path)
        # auto / lossless：仅 oxipng 无损压缩
        tool = self._discover_tool("oxipng")
        if not tool:
            return path
        cmd = [tool, "-o2", "--strip", "safe", str(path)]
        self._run_subprocess(cmd)
        return path

    def _optimize_png_lossy(self, path: Path) -> Path:
        """PNG 有损压缩：pngquant 调色板压缩 → oxipng 二次无损优化。"""
        pngquant = self._discover_tool("pngquant")
        if pngquant:
            cmd = [
                pngquant,
                "--force",
                "--quality",
                self._cfg.png_lossy_quality,
                "--output",
                str(path),
                str(path),
                "--skip-if-larger",
            ]
            self._run_subprocess(cmd)

        oxipng = self._discover_tool("oxipng")
        if oxipng:
            cmd = [oxipng, "-o4", "--strip", "safe", "--alpha", str(path)]
            self._run_subprocess(cmd)
        return path

    def _optimize_webp(self, path: Path) -> Path:
        """WebP 优化：cwebp。

        auto/lossy 模式才处理；lossless 模式跳过（cwebp 默认有损）。
        输出到临时文件，成功后替换原文件。
        """
        if self._cfg.mode == MODE_LOSSLESS:
            return path

        tool = self._discover_tool("cwebp")
        if not tool:
            return path

        tmp_path = path.with_suffix(path.suffix + ".tmp")
        cmd = [
            tool,
            "-q",
            str(self._cfg.webp_quality),
            "-mt",
            "-m",
            "6",
            str(path),
            "-o",
            str(tmp_path),
        ]
        result = self._run_subprocess(cmd)
        if result and result.returncode == 0 and tmp_path.exists():
            try:
                tmp_path.replace(path)
            except OSError as e:
                logger.warning("cwebp 替换失败: %s - %s", path, e)
                tmp_path.unlink(missing_ok=True)
        else:
            tmp_path.unlink(missing_ok=True)
        return path


def build_optimizer(
    config: AppConfig, overrides: Mapping | None = None
) -> ImageOptimizer | None:
    """从全局配置构建图像优化器；未启用时返回 None。

    CLI 与 Web 共用的唯一实现（原 cli/main._build_optimizer 与
    web/task_manager._build_optimizer 合并）。

    Args:
        config: AppConfig 实例（load_config() 加载）。
        overrides: 可选的覆盖项 dict，键为 OptimizerConfig 字段名。
            覆盖项优先于 config 中的对应值；覆盖项中未提供的键回退到 config。

    Returns:
        ImageOptimizer 实例，或 None（optimizer == "off" 时跳过）。
    """
    if overrides:
        optimizer_mode = overrides.get("optimizer") or config.optimizer
    else:
        optimizer_mode = config.optimizer
    if optimizer_mode == "off":
        return None

    if overrides:
        tools_dir = overrides.get("optimizer_tools_dir") or config.optimizer_tools_dir
    else:
        tools_dir = config.optimizer_tools_dir
    optimizer_cfg = OptimizerConfig(
        mode=optimizer_mode,
        tools_dir=Path(tools_dir),
        jpeg_quality=(
            overrides.get("jpeg_quality") if overrides else config.jpeg_quality
        ),
        webp_quality=(
            overrides.get("webp_quality") if overrides else config.webp_quality
        ),
        png_lossy_quality=(
            overrides.get("png_lossy_quality")
            if overrides
            else config.png_lossy_quality
        ),
    )
    return ImageOptimizer(optimizer_cfg)
