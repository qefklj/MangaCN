"""测试 ONNX 推理共享工具。

不依赖真实 onnxruntime，所有 ONNX 相关调用通过 mock 验证。
下载函数通过 mock urlopen 验证。
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from manga_translator.infrastructure.inpainter._onnx_utils import (
    DEFAULT_INPUT_SIZE,
    PadInfo,
    build_mask,
    composite_inpaint,
    download_weight,
    pick_onnx_providers,
    resize_with_pad,
    restore_from_pad,
)
from manga_translator.exceptions import ModelDownloadError


# ---------- pick_onnx_providers ----------

def test_pick_providers_cpu_force():
    """强制 CPU 应直接返回 CPUExecutionProvider，不查 onnxruntime。"""
    result = pick_onnx_providers("cpu")
    assert result == ["CPUExecutionProvider"]


def test_pick_providers_auto_with_cuda():
    """auto 模式 + onnxruntime 有 CUDA → 使用 CUDA。"""
    fake_ort = MagicMock()
    fake_ort.get_available_providers.return_value = [
        "CUDAExecutionProvider",
        "CPUExecutionProvider",
    ]
    with patch.dict("sys.modules", {"onnxruntime": fake_ort}):
        result = pick_onnx_providers("auto")
    assert "CUDAExecutionProvider" in result


def test_pick_providers_auto_without_cuda():
    """auto 模式 + onnxruntime 无 CUDA → 回退 CPU + warning。"""
    fake_ort = MagicMock()
    fake_ort.get_available_providers.return_value = ["CPUExecutionProvider"]
    with patch.dict("sys.modules", {"onnxruntime": fake_ort}):
        result = pick_onnx_providers("auto")
    assert result == ["CPUExecutionProvider"]


def test_pick_providers_cuda_force_unavailable():
    """强制 CUDA 但不可用 → 抛 RuntimeError。"""
    fake_ort = MagicMock()
    fake_ort.get_available_providers.return_value = ["CPUExecutionProvider"]
    with patch.dict("sys.modules", {"onnxruntime": fake_ort}):
        with pytest.raises(RuntimeError, match="CUDA"):
            pick_onnx_providers("cuda")


def test_pick_providers_no_onnxruntime():
    """未安装 onnxruntime → 抛 RuntimeError 提示安装。"""
    with patch.dict("sys.modules", {"onnxruntime": None}):
        with pytest.raises(RuntimeError, match="未安装 onnxruntime"):
            pick_onnx_providers("auto")


# ---------- download_weight ----------

def test_download_weight_skips_existing(tmp_path: Path):
    """目标已存在 → 跳过下载。"""
    dest = tmp_path / "model.onnx"
    dest.write_bytes(b"existing")

    with patch("manga_translator.infrastructure.inpainter._onnx_utils.urlopen") as mock_url:
        result = download_weight("http://example.com/model.onnx", dest)
        mock_url.assert_not_called()
    assert result == dest
    assert dest.read_bytes() == b"existing"


def test_download_weight_success(tmp_path: Path):
    """正常下载 → 原子写入目标文件。"""
    dest = tmp_path / "model.onnx"
    payload = b"fake-onnx-bytes"

    mock_resp = MagicMock()
    mock_resp.read.side_effect = [payload, b""]
    mock_resp.__enter__ = MagicMock(return_value=mock_resp)
    mock_resp.__exit__ = MagicMock(return_value=False)

    with patch("manga_translator.infrastructure.inpainter._onnx_utils.urlopen", return_value=mock_resp):
        result = download_weight("http://example.com/model.onnx", dest)

    assert result == dest
    assert dest.read_bytes() == payload
    # .part 临时文件应已清理
    assert not dest.with_suffix(dest.suffix + ".part").exists()


def test_download_weight_sha256_mismatch(tmp_path: Path):
    """SHA256 不匹配 → 抛 ModelDownloadError + 清理 .part。"""
    dest = tmp_path / "model.onnx"
    payload = b"fake-onnx-bytes"

    mock_resp = MagicMock()
    mock_resp.read.side_effect = [payload, b""]
    mock_resp.__enter__ = MagicMock(return_value=mock_resp)
    mock_resp.__exit__ = MagicMock(return_value=False)

    expected_sha = "0" * 64  # 错误的 sha256
    with patch("manga_translator.infrastructure.inpainter._onnx_utils.urlopen", return_value=mock_resp):
        with pytest.raises(ModelDownloadError, match="SHA256"):
            download_weight("http://example.com/model.onnx", dest, sha256=expected_sha)

    assert not dest.exists()
    assert not dest.with_suffix(dest.suffix + ".part").exists()


def test_download_weight_sha256_match(tmp_path: Path):
    """SHA256 匹配 → 正常写入。"""
    dest = tmp_path / "model.onnx"
    payload = b"fake-onnx-bytes"
    expected_sha = hashlib.sha256(payload).hexdigest()

    mock_resp = MagicMock()
    mock_resp.read.side_effect = [payload, b""]
    mock_resp.__enter__ = MagicMock(return_value=mock_resp)
    mock_resp.__exit__ = MagicMock(return_value=False)

    with patch("manga_translator.infrastructure.inpainter._onnx_utils.urlopen", return_value=mock_resp):
        result = download_weight("http://example.com/model.onnx", dest, sha256=expected_sha)

    assert result == dest
    assert dest.read_bytes() == payload


def test_download_weight_network_error(tmp_path: Path):
    """网络错误 → 抛 ModelDownloadError + 清理 .part。"""
    dest = tmp_path / "model.onnx"

    with patch("manga_translator.infrastructure.inpainter._onnx_utils.urlopen") as mock_url:
        mock_url.side_effect = OSError("network down")
        with pytest.raises(ModelDownloadError, match="下载失败"):
            download_weight("http://example.com/model.onnx", dest)

    assert not dest.exists()
    assert not dest.with_suffix(dest.suffix + ".part").exists()


# ---------- resize_with_pad / restore_from_pad ----------

def test_resize_with_pad_landscape():
    """横图缩放到正方形 → 上下 padding。"""
    # 200x100 横图缩放到 100x100
    img = Image.new("RGB", (200, 100), (255, 0, 0))
    resized, info = resize_with_pad(img, (100, 100))

    assert resized.size == (100, 100)
    # scale = min(100/200, 100/100) = 0.5
    assert info.scale == 0.5
    assert info.original_size == (200, 100)
    assert info.target_size == (100, 100)
    # 横图缩放后宽 100 高 50，pad_left=0, pad_top=25
    assert info.pad_left == 0
    assert info.pad_top == 25


def test_resize_with_pad_portrait():
    """竖图缩放到正方形 → 左右 padding。"""
    img = Image.new("RGB", (100, 200), (0, 255, 0))
    resized, info = resize_with_pad(img, (100, 100))

    assert resized.size == (100, 100)
    assert info.scale == 0.5
    # 竖图缩放后宽 50 高 100，pad_left=25, pad_top=0
    assert info.pad_left == 25
    assert info.pad_top == 0


def test_resize_with_pad_default_size():
    """默认目标尺寸 DEFAULT_INPUT_SIZE=(1024,1024)。"""
    img = Image.new("RGB", (512, 512), (0, 0, 255))
    resized, info = resize_with_pad(img)

    assert resized.size == DEFAULT_INPUT_SIZE
    assert info.scale == 2.0  # 1024/512


def test_restore_from_pad_roundtrip():
    """resize → restore 往返应恢复原尺寸。"""
    img = Image.new("RGB", (200, 100), (128, 64, 32))
    # 添加一些图案便于验证
    for x in range(0, 200, 10):
        for y in range(0, 100, 10):
            img.putpixel((x, y), (255, 255, 255))

    resized, info = resize_with_pad(img, (100, 100))
    restored = restore_from_pad(resized, info)

    assert restored.size == (200, 100)


def test_restore_from_pad_clamps_crop_box():
    """裁剪 box 超过目标尺寸时自动 clamp。"""
    info = PadInfo(
        original_size=(200, 200),
        target_size=(100, 100),
        pad_left=0,
        pad_top=0,
        scale=0.5,
    )
    img = Image.new("RGB", (100, 100), (255, 0, 0))
    # 不应抛异常
    restored = restore_from_pad(img, info)
    assert restored.size == (200, 200)


# ---------- build_mask ----------

def test_build_mask_basic():
    """bbox 内白，外黑。"""
    mask = build_mask(100, 100, (20, 30, 80, 70))
    assert mask.mode == "L"
    assert mask.size == (100, 100)
    # bbox 中心应为 255
    assert mask.getpixel((50, 50)) == 255
    # bbox 外应为 0
    assert mask.getpixel((5, 5)) == 0
    assert mask.getpixel((95, 95)) == 0


def test_build_mask_inverted():
    """invert=True：bbox 内黑，外白。"""
    mask = build_mask(100, 100, (20, 30, 80, 70), invert=True)
    assert mask.getpixel((50, 50)) == 0
    assert mask.getpixel((5, 5)) == 255


def test_build_mask_zero_area_bbox():
    """零面积 bbox 不绘制。"""
    mask = build_mask(100, 100, (50, 50, 50, 50))
    # 全黑
    assert mask.getpixel((50, 50)) == 0


# ---------- composite_inpaint ----------

def test_composite_inpaint_basic():
    """仅 bbox 区域被替换，其他保留原图。"""
    original = Image.new("RGB", (100, 100), (0, 0, 0))  # 黑色
    inpainted = Image.new("RGB", (100, 100), (255, 255, 255))  # 白色

    result = composite_inpaint(original, inpainted, (20, 20, 80, 80))

    # bbox 内应为白（来自 inpainted）
    assert result.getpixel((50, 50)) == (255, 255, 255)
    # bbox 外应为黑（保留 original）
    assert result.getpixel((5, 5)) == (0, 0, 0)
    assert result.getpixel((95, 95)) == (0, 0, 0)


def test_composite_inpaint_clamps_bbox():
    """bbox 越界时 clamp 到图像边界。"""
    original = Image.new("RGB", (100, 100), (0, 0, 0))
    inpainted = Image.new("RGB", (100, 100), (255, 0, 0))

    result = composite_inpaint(original, inpainted, (-10, -10, 200, 200))

    # 中心应为红
    assert result.getpixel((50, 50)) == (255, 0, 0)


def test_composite_inpaint_does_not_modify_original():
    """composite 不修改 original 参数。"""
    original = Image.new("RGB", (100, 100), (0, 0, 0))
    inpainted = Image.new("RGB", (100, 100), (255, 255, 255))

    composite_inpaint(original, inpainted, (20, 20, 80, 80))

    # original 应保持纯黑
    assert original.getpixel((50, 50)) == (0, 0, 0)


def test_composite_inpaint_handles_rgba():
    """RGBA 模式自动转 RGB。"""
    original = Image.new("RGBA", (100, 100), (0, 0, 0, 255))
    inpainted = Image.new("RGBA", (100, 100), (255, 255, 255, 255))

    result = composite_inpaint(original, inpainted, (20, 20, 80, 80))

    assert result.mode == "RGB"
    assert result.getpixel((50, 50)) == (255, 255, 255)
