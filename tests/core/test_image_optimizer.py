"""测试 ImageOptimizer：所有外部工具调用通过 mock subprocess 验证。

不依赖真实 jpegoptim/pngquant/oxipng/cwebp 工具存在。
工具发现通过 mock shutil.which + 临时文件验证。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

from manga_translator.core.image_optimizer import (
    MODE_AUTO,
    MODE_LOSSLESS,
    MODE_LOSSY,
    MODE_OFF,
    ImageOptimizer,
    OptimizerConfig,
)


def _make_tool_file(tools_dir: Path, name: str) -> Path:
    """创建测试用工具文件，跨平台兼容。

    Windows 下创建 {name}.exe，Linux/macOS 下创建无后缀文件。
    与 image_optimizer._TOOL_EXE_CANDIDATES 的平台分支保持一致。
    """
    suffix = ".exe" if sys.platform == "win32" else ""
    tool_path = tools_dir / f"{name}{suffix}"
    tool_path.write_bytes(b"fake")
    return tool_path


# ---------- 工具发现的辅助 ----------

def _make_config(
    mode: str = MODE_AUTO,
    tools_dir: Path | None = None,
    custom_paths: dict[str, str] | None = None,
    jpeg_quality: int = 95,
    webp_quality: int = 95,
    png_lossy_quality: str = "90-99",
) -> OptimizerConfig:
    """构造测试用 OptimizerConfig，隔离默认路径。"""
    return OptimizerConfig(
        mode=mode,
        tools_dir=tools_dir or Path("/nonexistent_tools_dir"),
        custom_paths=custom_paths or {},
        jpeg_quality=jpeg_quality,
        webp_quality=webp_quality,
        png_lossy_quality=png_lossy_quality,
    )


def _make_completed(stdout: bytes = b"", returncode: int = 0) -> subprocess.CompletedProcess:
    """构造 mock 的 CompletedProcess。"""
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=b"")


# ---------- optimize 分发 ----------

def test_optimizer_off_mode_returns_original(tmp_path: Path):
    """mode=off 直接返回原路径，不调用任何工具。"""
    cfg = _make_config(mode=MODE_OFF)
    opt = ImageOptimizer(cfg)
    img_path = tmp_path / "test.jpg"
    img_path.write_bytes(b"fake-jpeg")

    result = opt.optimize(img_path)
    assert result == img_path


def test_optimizer_unknown_ext_returns_original(tmp_path: Path):
    """未知扩展名不处理。"""
    cfg = _make_config()
    opt = ImageOptimizer(cfg)
    img_path = tmp_path / "test.bmp"
    img_path.write_bytes(b"fake")

    result = opt.optimize(img_path)
    assert result == img_path


# ---------- _discover_tool ----------

def test_discover_tool_finds_in_tools_dir(tmp_path: Path):
    """tools_dir 下存在 .exe（Windows）或无后缀（其他平台）时能找到。"""
    # 创建 fake jpegoptim 可执行文件（跨平台后缀）
    tool_path = _make_tool_file(tmp_path, "jpegoptim")
    cfg = _make_config(tools_dir=tmp_path)

    opt = ImageOptimizer(cfg)
    # mock shutil.which 返回 None（不依赖系统 PATH）
    with patch("manga_translator.core.image_optimizer.shutil_which", return_value=None):
        result = opt._discover_tool("jpegoptim")
    # 应找到对应平台的工具文件
    assert result is not None
    assert "jpegoptim" in result
    assert Path(result) == tool_path


def test_discover_tool_returns_none_when_missing():
    """所有候选路径都不存在时返回 None。"""
    cfg = _make_config(tools_dir=Path("/definitely_nonexistent_dir_xyz"))
    opt = ImageOptimizer(cfg)

    with patch("manga_translator.core.image_optimizer.shutil_which", return_value=None):
        result = opt._discover_tool("jpegoptim")
    assert result is None


def test_discover_tool_uses_custom_path_first(tmp_path: Path):
    """custom_paths 优先级最高。"""
    custom_path = tmp_path / "my_jpegoptim"
    custom_path.write_bytes(b"fake")
    cfg = _make_config(custom_paths={"jpegoptim": str(custom_path)})

    opt = ImageOptimizer(cfg)
    with patch("manga_translator.core.image_optimizer.shutil_which", return_value=None):
        result = opt._discover_tool("jpegoptim")
    assert result == str(custom_path)


def test_discover_tool_uses_shutil_which(tmp_path: Path):
    """shutil.which 返回路径时优先使用（仅次于 custom_paths）。"""
    sys_path = "/usr/bin/jpegoptim"
    cfg = _make_config(tools_dir=Path("/nonexistent"))

    opt = ImageOptimizer(cfg)
    with patch("manga_translator.core.image_optimizer.shutil_which", return_value=sys_path):
        # mock Path.exists 返回 True
        with patch("pathlib.Path.exists", return_value=True):
            result = opt._discover_tool("jpegoptim")
    # 用 Path 比较避免 Windows 路径分隔符差异（Path 会规范化 \ 与 /）
    assert Path(result) == Path(sys_path)


def test_discover_tool_caches_result(tmp_path: Path):
    """第二次调用不重复探测（缓存生效）。"""
    tool_path = _make_tool_file(tmp_path, "oxipng")
    cfg = _make_config(tools_dir=tmp_path)

    opt = ImageOptimizer(cfg)
    with patch("manga_translator.core.image_optimizer.shutil_which", return_value=None):
        first = opt._discover_tool("oxipng")
        # 第二次调用：shutil.which 不应被调用（缓存命中）
        with patch("manga_translator.core.image_optimizer.shutil_which") as mock_which:
            second = opt._discover_tool("oxipng")
            mock_which.assert_not_called()
    assert first == second


# ---------- _optimize_jpeg ----------

def test_optimize_jpeg_invokes_jpegoptim(tmp_path: Path):
    """JPEG 优化应调用 jpegoptim 并写回 stdout。"""
    # 准备测试 JPEG
    img_path = tmp_path / "test.jpg"
    Image.new("RGB", (50, 50), (255, 0, 0)).save(img_path, "JPEG")

    # 准备优化后的字节（mock jpegoptim 输出）
    optimized_bytes = b"optimized-jpeg-bytes"
    tool_path = _make_tool_file(tmp_path, "jpegoptim")

    cfg = _make_config(tools_dir=tmp_path, jpeg_quality=85)
    opt = ImageOptimizer(cfg)

    mock_result = _make_completed(stdout=optimized_bytes, returncode=0)
    with patch.object(opt, "_run_subprocess", return_value=mock_result) as mock_run:
        result = opt.optimize(img_path)

    assert result == img_path
    assert img_path.read_bytes() == optimized_bytes
    mock_run.assert_called_once()
    # 验证命令构造
    cmd = mock_run.call_args[0][0]
    assert "--max=85" in cmd
    assert "--stdout" in cmd
    assert "--all-progressive" in cmd


def test_optimize_jpeg_skips_rgba(tmp_path: Path):
    """RGBA 模式的 JPEG 应跳过 jpegoptim（不支持 alpha）。

    Pillow 不允许直接保存 RGBA 为 JPEG，因此用 mock Image.open 返回 RGBA 模式图片，
    模拟"JPEG 文件实际包含 alpha 通道"的异常场景（如某些工具生成的非标准 JPEG）。
    """
    # 准备一个真实 JPEG 文件（用于触发 _optimize_jpeg 入口）
    img_path = tmp_path / "test.jpg"
    Image.new("RGB", (50, 50), (255, 0, 0)).save(img_path, "JPEG")

    tool_path = _make_tool_file(tmp_path, "jpegoptim")
    cfg = _make_config(tools_dir=tmp_path)
    opt = ImageOptimizer(cfg)

    original_bytes = img_path.read_bytes()

    # mock Image.open 返回 RGBA 模式图片，模拟 alpha 预检命中
    mock_img = MagicMock()
    mock_img.__enter__.return_value = mock_img
    mock_img.mode = "RGBA"
    with patch("manga_translator.core.image_optimizer.Image.open", return_value=mock_img):
        with patch.object(opt, "_run_subprocess") as mock_run:
            result = opt.optimize(img_path)

    assert result == img_path
    # 文件未被修改
    assert img_path.read_bytes() == original_bytes
    # jpegoptim 未被调用
    mock_run.assert_not_called()


# ---------- _optimize_png ----------

def test_optimize_png_lossless_uses_oxipng_only(tmp_path: Path):
    """mode=lossless + PNG → 仅调用 oxipng，不调用 pngquant。"""
    img_path = tmp_path / "test.png"
    Image.new("RGB", (50, 50), (0, 255, 0)).save(img_path, "PNG")

    oxipng_path = _make_tool_file(tmp_path, "oxipng")
    pngquant_path = _make_tool_file(tmp_path, "pngquant")

    cfg = _make_config(mode=MODE_LOSSLESS, tools_dir=tmp_path)
    opt = ImageOptimizer(cfg)

    with patch.object(opt, "_run_subprocess", return_value=_make_completed(returncode=0)) as mock_run:
        result = opt.optimize(img_path)

    assert result == img_path
    # 仅一次调用（oxipng），pngquant 不应被调用
    assert mock_run.call_count == 1
    cmd = mock_run.call_args[0][0]
    assert "oxipng" in cmd[0]
    assert "-o2" in cmd


def test_optimize_png_lossy_uses_pngquant_then_oxipng(tmp_path: Path):
    """mode=lossy + PNG → 先 pngquant 后 oxipng，共两次调用。"""
    img_path = tmp_path / "test.png"
    Image.new("RGB", (50, 50), (0, 255, 0)).save(img_path, "PNG")

    oxipng_path = _make_tool_file(tmp_path, "oxipng")
    pngquant_path = _make_tool_file(tmp_path, "pngquant")

    cfg = _make_config(mode=MODE_LOSSY, tools_dir=tmp_path, png_lossy_quality="85-95")
    opt = ImageOptimizer(cfg)

    with patch.object(opt, "_run_subprocess", return_value=_make_completed(returncode=0)) as mock_run:
        result = opt.optimize(img_path)

    assert result == img_path
    assert mock_run.call_count == 2
    # 第一次：pngquant
    first_cmd = mock_run.call_args_list[0][0][0]
    assert "pngquant" in first_cmd[0]
    assert "--quality" in first_cmd
    assert "85-95" in first_cmd
    # 第二次：oxipng
    second_cmd = mock_run.call_args_list[1][0][0]
    assert "oxipng" in second_cmd[0]


# ---------- _optimize_webp ----------

def test_optimize_webp_invokes_cwebp(tmp_path: Path):
    """WebP 优化应调用 cwebp 输出到临时文件后替换。"""
    img_path = tmp_path / "test.webp"
    Image.new("RGB", (50, 50), (0, 0, 255)).save(img_path, "WEBP")

    tool_path = _make_tool_file(tmp_path, "cwebp")

    cfg = _make_config(tools_dir=tmp_path, webp_quality=90)
    opt = ImageOptimizer(cfg)

    def fake_run(cmd, timeout=120):
        # 模拟 cwebp 写入输出文件
        for arg in cmd:
            if arg.endswith(".tmp"):
                Path(arg).write_bytes(b"fake-optimized-webp")
                break
        return _make_completed(returncode=0)

    with patch.object(opt, "_run_subprocess", side_effect=fake_run) as mock_run:
        result = opt.optimize(img_path)

    assert result == img_path
    assert img_path.read_bytes() == b"fake-optimized-webp"
    mock_run.assert_called_once()
    cmd = mock_run.call_args[0][0]
    assert "-q" in cmd
    assert "90" in cmd


def test_optimize_jpeg_lossless_skips_compression(tmp_path: Path):
    """lossless 模式下 JPEG 应跳过 jpegoptim，直接返回原路径。"""
    img_path = tmp_path / "test.jpg"
    Image.new("RGB", (50, 50), (255, 0, 0)).save(img_path, "JPEG")
    original_bytes = img_path.read_bytes()

    tool_path = _make_tool_file(tmp_path, "jpegoptim")

    cfg = _make_config(mode=MODE_LOSSLESS, tools_dir=tmp_path)
    opt = ImageOptimizer(cfg)

    with patch.object(opt, "_run_subprocess") as mock_run:
        result = opt.optimize(img_path)

    assert result == img_path
    assert img_path.read_bytes() == original_bytes
    mock_run.assert_not_called()


def test_optimize_webp_lossless_skips_compression(tmp_path: Path):
    """lossless 模式下 WebP 应跳过 cwebp，直接返回原路径。"""
    img_path = tmp_path / "test.webp"
    Image.new("RGB", (50, 50), (0, 0, 255)).save(img_path, "WEBP")
    original_bytes = img_path.read_bytes()

    tool_path = _make_tool_file(tmp_path, "cwebp")

    cfg = _make_config(mode=MODE_LOSSLESS, tools_dir=tmp_path)
    opt = ImageOptimizer(cfg)

    with patch.object(opt, "_run_subprocess") as mock_run:
        result = opt.optimize(img_path)

    assert result == img_path
    assert img_path.read_bytes() == original_bytes
    mock_run.assert_not_called()


# ---------- 失败容忍 ----------

def test_optimize_failure_returns_original(tmp_path: Path):
    """subprocess 返回非零/超时 → 返回原路径不抛异常。"""
    img_path = tmp_path / "test.jpg"
    Image.new("RGB", (50, 50), (255, 0, 0)).save(img_path, "JPEG")
    original_bytes = img_path.read_bytes()

    tool_path = _make_tool_file(tmp_path, "jpegoptim")

    cfg = _make_config(tools_dir=tmp_path)
    opt = ImageOptimizer(cfg)

    # 模拟工具失败（returncode=1，stdout 为空）
    with patch.object(opt, "_run_subprocess", return_value=_make_completed(stdout=b"", returncode=1)):
        result = opt.optimize(img_path)

    assert result == img_path
    # 文件未被修改
    assert img_path.read_bytes() == original_bytes


def test_optimize_timeout_returns_original(tmp_path: Path):
    """subprocess 超时 → 返回原路径不抛异常。"""
    img_path = tmp_path / "test.png"
    Image.new("RGB", (50, 50), (0, 255, 0)).save(img_path, "PNG")
    original_bytes = img_path.read_bytes()

    oxipng_path = _make_tool_file(tmp_path, "oxipng")

    cfg = _make_config(mode=MODE_LOSSLESS, tools_dir=tmp_path)
    opt = ImageOptimizer(cfg)

    # _run_subprocess 内部捕获 TimeoutExpired 返回 None
    with patch("manga_translator.core.image_optimizer.subprocess.run", side_effect=subprocess.TimeoutExpired(cmd=["oxipng"], timeout=1)):
        result = opt.optimize(img_path)

    assert result == img_path
    assert img_path.read_bytes() == original_bytes


# ---------- available_tools ----------

def test_available_tools_returns_all_four(tmp_path: Path):
    """available_tools 应返回四个工具的探测结果。"""
    # 创建全部四个工具（跨平台后缀）
    for name in ("jpegoptim", "oxipng", "pngquant", "cwebp"):
        _make_tool_file(tmp_path, name)

    cfg = _make_config(tools_dir=tmp_path)
    opt = ImageOptimizer(cfg)

    with patch("manga_translator.core.image_optimizer.shutil_which", return_value=None):
        tools = opt.available_tools()

    assert set(tools.keys()) == {"jpegoptim", "oxipng", "pngquant", "cwebp"}
    # 应找到对应平台的工具文件
    for name, path in tools.items():
        assert path is not None, f"{name} 工具应被发现"
        assert name in path


# ---------- S0-1：空 tools_dir 静默跳过 ----------

def test_empty_tools_dir_skips_optimization_silently(tmp_path, caplog):
    """S0-1：tools_dir 为空时 ImageOptimizer 应在 __init__ 记录一次 warning，
    optimize 静默返回原路径（不每张图都 warning）。

    场景：用户未配置 optimizer_tools_dir（默认空），OptimizerConfig.tools_dir=Path("")。
    修复前：默认 Path("E:/work/图片压缩工具/tools") 误导部署。
    修复后：空路径时 __init__ warning 一次，optimize 直接返回原路径。
    """
    import logging
    from manga_translator.core.image_optimizer import ImageOptimizer, OptimizerConfig

    cfg = OptimizerConfig(
        mode=MODE_AUTO,
        tools_dir=Path(""),  # 空路径
    )
    with caplog.at_level(logging.WARNING, logger="manga_translator.core.image_optimizer"):
        opt = ImageOptimizer(cfg)

    # __init__ 应记录一次 warning
    warning_records = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warning_records) == 1, "空 tools_dir 应在 __init__ 记录一次 warning"
    assert "未配置" in warning_records[0].message or "tools_dir" in warning_records[0].message

    # optimize 应静默返回原路径（不再 warning）
    img_path = tmp_path / "test.jpg"
    img_path.write_bytes(b"fake-jpeg")
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="manga_translator.core.image_optimizer"):
        result = opt.optimize(img_path)
    assert result == img_path
    # optimize 不应再产生 warning
    optimize_warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(optimize_warnings) == 0, "空 tools_dir 时 optimize 应静默跳过，不再 warning"


def test_optimizer_config_default_tools_dir_is_empty():
    """S0-1：OptimizerConfig.tools_dir 默认应为空 Path，不硬编码开发机路径。"""
    from manga_translator.core.image_optimizer import OptimizerConfig

    cfg = OptimizerConfig()
    # Path("") 在 pathlib 中等同 Path(".")，str() 返回 '.'；二者均视为空（未配置）
    assert str(cfg.tools_dir) in ("", "."), f"默认 tools_dir 应为空 Path，实际: {cfg.tools_dir!r}"
