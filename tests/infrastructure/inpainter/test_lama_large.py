"""测试 LaMa large ONNX 修复后端。

lama_large 与 lama_mpe 共享 _OnnxLaMaInpainter 基类，推理流程一致，
故仅验证 lama_large 特有的常量与权重路径，避免重复 lama_mpe 的完整测试。
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image

from manga_translator.infrastructure.inpainter._lama_base import _OnnxLaMaInpainter
from manga_translator.infrastructure.inpainter.lama_large import LaMaLargeInpainter


def _make_mock_session(output_shape=(1, 3, 1024, 1024)):
    """构造 mock ONNX 会话。"""
    session = MagicMock()
    img_input = MagicMock()
    img_input.name = "image"
    mask_input = MagicMock()
    mask_input.name = "mask"
    session.get_inputs.return_value = [img_input, mask_input]
    green_arr = np.zeros(output_shape, dtype=np.float32)
    green_arr[0, 1] = 1.0  # G 通道全 1（绿色，区别于 lama_mpe 的红色）
    session.run.return_value = [green_arr]
    return session


# ---------- 基本属性 ----------

def test_lama_large_name():
    """name 应为 'lama_large'。"""
    inpainter = LaMaLargeInpainter(models_dir=Path("/tmp/models"))
    assert inpainter.name == "lama_large"


def test_lama_large_model_constants():
    """MODEL_FILENAME 与 URL 应正确指向 lama_large.onnx（而非 lama_mpe）。"""
    assert LaMaLargeInpainter.MODEL_FILENAME == "lama_large.onnx"
    assert "lama_large" in LaMaLargeInpainter.MODEL_URL
    assert LaMaLargeInpainter.MODEL_URL.endswith("lama_large.onnx")
    # 确保不是 lama_mpe 的常量
    assert LaMaLargeInpainter.MODEL_FILENAME != "lama_mpe.onnx"


def test_lama_large_inherits_from_base():
    """LaMaLargeInpainter 应继承 _OnnxLaMaInpainter。"""
    assert issubclass(LaMaLargeInpainter, _OnnxLaMaInpainter)


# ---------- 权重路径 ----------

def test_lama_large_ensure_model_uses_correct_filename(tmp_path: Path):
    """_ensure_model 应使用 lama_large.onnx 文件名（而非 lama_mpe）。"""
    models_dir = tmp_path / "models"
    expected_path = models_dir / "inpainting" / "lama_large.onnx"

    def _fake_download(url, dest, sha256=None):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"fake-large-onnx")
        return dest

    inpainter = LaMaLargeInpainter(models_dir=models_dir)

    with patch("manga_translator.infrastructure.inpainter._lama_base.download_weight", side_effect=_fake_download) as mock_dl:
        result = inpainter._ensure_model()

    mock_dl.assert_called_once()
    # 关键验证：dest 路径必须是 lama_large.onnx
    call_args = mock_dl.call_args
    assert call_args[0][1].name == "lama_large.onnx"
    assert result.name == "lama_large.onnx"
    assert result == expected_path


# ---------- 行为一致性 ----------

def test_lama_large_fill_invokes_session(tmp_path: Path):
    """fill() 应调用 ONNX 会话，行为与 lama_mpe 一致。"""
    inpainter = LaMaLargeInpainter(models_dir=tmp_path, device="cpu")
    mock_session = _make_mock_session()

    with patch.object(inpainter, "_get_session", return_value=mock_session):
        img = Image.new("RGB", (200, 200), (0, 0, 0))
        result = inpainter.fill(img, (50, 50, 150, 150))

    mock_session.run.assert_called_once()
    feed = mock_session.run.call_args[0][1]
    assert "image" in feed
    assert "mask" in feed
    assert result.mode == "RGB"
    assert result.size == (200, 200)


def test_lama_large_fill_does_not_modify_original(tmp_path: Path):
    """fill() 不应修改原图（与 lama_mpe 行为一致）。"""
    inpainter = LaMaLargeInpainter(models_dir=tmp_path, device="cpu")
    mock_session = _make_mock_session()

    original = Image.new("RGB", (200, 200), (128, 128, 128))
    original_pixel = original.getpixel((100, 100))

    with patch.object(inpainter, "_get_session", return_value=mock_session):
        inpainter.fill(original, (50, 50, 150, 150))

    assert original.getpixel((100, 100)) == original_pixel
