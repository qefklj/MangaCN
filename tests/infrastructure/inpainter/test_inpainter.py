"""测试修复后端：solid_fill 实现 + 工厂 + 懒导入。

已注册三个后端：solid_fill / lama_mpe / lama_large。
工厂使用函数注册表 + 懒导入，未安装 onnxruntime 时 import 工厂不报错。
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from manga_translator.infrastructure.inpainter import (
    NAME_BIG_LAMA_MANGA,
    NAME_COMFYUI_QFIX,
    NAME_DOMINANT_FILL,
    NAME_GRID_FILL,
    NAME_LAMA_LARGE,
    NAME_LAMA_MANGA,
    NAME_LAMA_MANGA_DYNAMIC,
    NAME_LAMA_MPE,
    NAME_SD_INPAINTING,
    NAME_SOLID_FILL,
    SolidFillInpainter,
    available_backends,
    clamp_bbox,
    create_inpainter,
    expand_bbox,
    is_supported,
)
from manga_translator.exceptions import ConfigError

# LaMa 系列后端工厂函数的默认额外参数
_COMMON_KWARGS = dict(
    large_image_threshold=1048576,
    bbox_side_threshold=683,
    bbox_merge_threshold=720,
    bbox_sum_threshold=1400,
    topaz_exe_path="",
)


def test_clamp_bbox():
    assert clamp_bbox((10, 20, 110, 80), 100, 100) == (10, 20, 100, 80)
    assert clamp_bbox((-5, -5, 50, 50), 100, 100) == (0, 0, 50, 50)
    assert clamp_bbox((50, 50, 200, 200), 100, 100) == (50, 50, 100, 100)


def test_expand_bbox():
    # 向外扩展 10%，并 clamp
    expanded = expand_bbox((50, 50, 100, 100), 0.1, 200, 200)
    # 原宽 50，扩展 5 → (45, 45, 105, 105)
    assert expanded == (45, 45, 105, 105)


def test_expand_bbox_clamp_to_boundary():
    expanded = expand_bbox((5, 5, 15, 15), 1.0, 100, 100)
    # 大幅扩展并 clamp
    assert expanded[0] >= 0
    assert expanded[1] >= 0
    assert expanded[2] <= 100
    assert expanded[3] <= 100


def test_white_fill_basic():
    """V1.17.9：填充色应与 bbox 外围背景色一致（黑色背景→黑色填充）。"""
    img = Image.new("RGB", (100, 100), (0, 0, 0))
    inpainter = SolidFillInpainter()
    assert inpainter.name == NAME_SOLID_FILL

    result = inpainter.fill(img, (20, 30, 80, 70))
    center_pixel = result.getpixel((50, 50))
    # 背景为黑色，填充色应为黑色（中位数）
    assert center_pixel == (0, 0, 0)
    outside_pixel = result.getpixel((5, 5))
    assert outside_pixel == (0, 0, 0)


def test_white_fill_detects_gray_background():
    """V1.17.9：灰色背景应填充灰色（适配漫画灰底）。"""
    gray = (224, 224, 224)
    img = Image.new("RGB", (100, 100), gray)
    inpainter = SolidFillInpainter()
    result = inpainter.fill(img, (20, 30, 80, 70))
    assert result.getpixel((50, 50)) == gray


def test_white_fill_detects_white_background():
    """V1.17.9：白色背景应填充白色。"""
    img = Image.new("RGB", (100, 100), (255, 255, 255))
    inpainter = SolidFillInpainter()
    result = inpainter.fill(img, (20, 30, 80, 70))
    assert result.getpixel((50, 50)) == (255, 255, 255)


def test_white_fill_does_not_modify_original():
    """fill 不应修改原图。"""
    img = Image.new("RGB", (100, 100), (0, 0, 0))
    original_pixel = img.getpixel((50, 50))
    inpainter = SolidFillInpainter()
    inpainter.fill(img, (20, 30, 80, 70))
    assert img.getpixel((50, 50)) == original_pixel


def test_white_fill_clamp_out_of_bounds():
    """bbox 越界覆盖整图时无外围像素，回退到白色。"""
    img = Image.new("RGB", (100, 100), (0, 0, 0))
    inpainter = SolidFillInpainter()
    result = inpainter.fill(img, (-10, -10, 200, 200))
    # bbox 覆盖整图，无外围环带像素，回退到白色
    assert result.getpixel((50, 50)) == (255, 255, 255)


def test_white_fill_handles_rgba():
    """RGBA 模式应转为 RGB 后处理，填充色与背景一致。"""
    img = Image.new("RGBA", (100, 100), (0, 0, 0, 255))
    inpainter = SolidFillInpainter()
    result = inpainter.fill(img, (20, 20, 80, 80))
    assert result.mode == "RGB"
    # 背景为黑色，填充色应为黑色
    assert result.getpixel((50, 50)) == (0, 0, 0)


# ---------- 工厂：基础 ----------

def test_create_inpainter_white():
    inpainter = create_inpainter(NAME_SOLID_FILL)
    assert inpainter.name == NAME_SOLID_FILL


def test_create_inpainter_white_ignores_kwargs():
    """white 后端吞掉多余 kwargs 不报错。

    设计原因：embed.py 统一调用 create_inpainter(name, models_dir=..., device=...)，
    white 后端无构造参数，工厂内 _create_white 需吞掉 kwargs 保持调用统一。
    """
    inpainter = create_inpainter(
        NAME_SOLID_FILL,
        models_dir=Path("/tmp/models"),
        device="cpu",
    )
    assert inpainter.name == NAME_SOLID_FILL


def test_create_inpainter_unknown():
    with pytest.raises(ConfigError):
        create_inpainter("nonexistent")


def test_available_backends_phase2():
    """十个后端全部可用（V2.6 新增 comfyui_qwen）。"""
    backends = available_backends()
    assert NAME_SOLID_FILL in backends
    assert NAME_DOMINANT_FILL in backends
    assert NAME_GRID_FILL in backends
    assert NAME_LAMA_MPE in backends
    assert NAME_LAMA_LARGE in backends
    assert NAME_BIG_LAMA_MANGA in backends
    assert NAME_LAMA_MANGA in backends
    assert NAME_LAMA_MANGA_DYNAMIC in backends
    assert NAME_SD_INPAINTING in backends
    assert NAME_COMFYUI_QFIX in backends
    assert len(backends) == 10


def test_is_supported():
    assert is_supported(NAME_SOLID_FILL)
    assert is_supported(NAME_LAMA_MPE)
    assert is_supported(NAME_LAMA_LARGE)
    assert is_supported(NAME_BIG_LAMA_MANGA)
    assert not is_supported("nonexistent")


# ---------- 工厂：懒导入 ----------

def test_backends_registry_uses_lazy_factory_functions():
    """_BACKENDS 注册的是工厂函数（含懒导入），而非后端类本身。

    设计原因：注册函数而非类，使得 import factory 时不触发子模块加载，
    未安装 onnxruntime / torch 的用户 import 工厂不会报错。
    """
    from manga_translator.infrastructure.inpainter import factory as factory_mod

    for name, factory_fn in factory_mod._BACKENDS.items():
        assert callable(factory_fn)
        # 工厂函数名应为 _create_*，而非类本身
        assert factory_fn.__name__.startswith("_create_"), (
            f"{name} 后端应注册为 _create_* 工厂函数，实际: {factory_fn.__name__}"
        )


def test_import_factory_does_not_load_optional_submodules():
    """import factory 时不触发 lama_mpe / lama_large / big_lama_manga 子模块加载。

    使用 subprocess 启动全新 Python 进程验证，避免测试间 sys.modules 状态污染。
    """
    import subprocess

    code = (
        "import sys; "
        "from manga_translator.infrastructure.inpainter.factory import create_inpainter, _BACKENDS; "
        "submodules = ["
        "'manga_translator.infrastructure.inpainter.lama_mpe', "
        "'manga_translator.infrastructure.inpainter.lama_large', "
        "'manga_translator.infrastructure.inpainter.big_lama_manga', "
        "]; "
        "missing = [m for m in submodules if m in sys.modules]; "
        "assert not missing, f'不应加载的子模块: {missing}'; "
        "print('OK')"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=str(Path(__file__).resolve().parents[3]),
    )
    assert result.returncode == 0, (
        f"懒导入验证失败 (exit={result.returncode}):\nSTDOUT: {result.stdout}\nSTDERR: {result.stderr}"
    )
    assert "OK" in result.stdout


def test_create_inpainter_passes_kwargs_to_lama_mpe():
    """create_inpainter 应将 kwargs 透传给 LaMaMpeInpainter 构造函数。"""
    fake_instance = object()
    with patch("manga_translator.infrastructure.inpainter.lama_mpe.LaMaMpeInpainter") as mock_cls:
        mock_cls.return_value = fake_instance
        result = create_inpainter(
            NAME_LAMA_MPE,
            models_dir=Path("/tmp/models"),
            device="cpu",
        )
    mock_cls.assert_called_once_with(
        models_dir=Path("/tmp/models"), device="cpu", **_COMMON_KWARGS,
    )
    # V1.16：非 solid_fill 后端被 _InpainterWithFallback 包装，验证内部 wrapped 是预期实例
    from manga_translator.infrastructure.inpainter.factory import _InpainterWithFallback
    assert isinstance(result, _InpainterWithFallback)
    assert result._wrapped is fake_instance


def test_create_inpainter_passes_kwargs_to_lama_large():
    """create_inpainter 应将 kwargs 透传给 LaMaLargeInpainter 构造函数。"""
    fake_instance = object()
    with patch("manga_translator.infrastructure.inpainter.lama_large.LaMaLargeInpainter") as mock_cls:
        mock_cls.return_value = fake_instance
        result = create_inpainter(
            NAME_LAMA_LARGE,
            models_dir=Path("/tmp/models"),
            device="cuda",
        )
    mock_cls.assert_called_once_with(
        models_dir=Path("/tmp/models"), device="cuda", **_COMMON_KWARGS,
    )
    from manga_translator.infrastructure.inpainter.factory import _InpainterWithFallback
    assert isinstance(result, _InpainterWithFallback)
    assert result._wrapped is fake_instance


def test_create_inpainter_passes_kwargs_to_big_lama_manga():
    """create_inpainter 应将 kwargs 透传给 BigLamaMangaInpainter 构造函数。"""
    fake_instance = object()
    with patch("manga_translator.infrastructure.inpainter.big_lama_manga.BigLamaMangaInpainter") as mock_cls:
        mock_cls.return_value = fake_instance
        result = create_inpainter(
            NAME_BIG_LAMA_MANGA,
            models_dir=Path("/tmp/models"),
            device="cpu",
        )
    mock_cls.assert_called_once_with(
        models_dir=Path("/tmp/models"), device="cpu", **_COMMON_KWARGS,
    )
    from manga_translator.infrastructure.inpainter.factory import _InpainterWithFallback
    assert isinstance(result, _InpainterWithFallback)
    assert result._wrapped is fake_instance


# ---------- fallback 包装器 ----------


def test_fallback_fill_many_delegates_to_wrapped():
    """_InpainterWithFallback.fill_many 应委托给被包装后端的 fill_many。"""
    from manga_translator.infrastructure.inpainter.factory import _InpainterWithFallback

    mock_wrapped = MagicMock()
    expected = Image.new("RGB", (10, 10))
    mock_wrapped.fill_many.return_value = expected
    wrapper = _InpainterWithFallback(mock_wrapped, "lama_large")

    img = Image.new("RGB", (10, 10))
    bboxes = [(1, 1, 5, 5)]
    result = wrapper.fill_many(img, bboxes)

    mock_wrapped.fill_many.assert_called_once_with(img, bboxes, 0.0, None, 0)
    assert result is expected


def test_fallback_fill_many_falls_back_to_white_on_model_download_error():
    """_InpainterWithFallback.fill_many 模型下载失败时应回退到 white。"""
    from manga_translator.infrastructure.inpainter.factory import _InpainterWithFallback
    from manga_translator.exceptions import ModelDownloadError

    mock_wrapped = MagicMock()
    mock_wrapped.fill_many.side_effect = ModelDownloadError("download failed")
    wrapper = _InpainterWithFallback(mock_wrapped, "lama_large")

    img = Image.new("RGB", (50, 50), (100, 100, 100))
    bboxes = [(10, 10, 30, 30)]
    result = wrapper.fill_many(img, bboxes)

    # 回退后应调用 white 的 fill_many，返回有效图像
    assert result.size == (50, 50)
    # 后续调用直接走 fallback，不再调用 wrapped
    mock_wrapped.fill_many.reset_mock()
    wrapper.fill_many(img, bboxes)
    mock_wrapped.fill_many.assert_not_called()
