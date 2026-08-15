"""测试 manga (erika/manga_inpaintor) 修复后端。

不依赖真实 torch 或权重下载，所有外部调用通过 mock 验证。
重点验证：
- torch 缺失时抛 ConfigError（关键可选依赖逻辑）
- 推理流程编排正确
- 不修改原图
- bbox 越界自动 clamp
- 权重懒加载
- close() 释放模型
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image

from manga_translator.infrastructure.inpainter.erika_jit_inpainter import MangaInpainter
from manga_translator.exceptions import ConfigError


# ---------- 辅助函数 ----------

def _make_mock_torch_model(output_shape=(1, 3, 512, 512)):
    """构造 mock torch.jit.ScriptModule，forward 返回固定形状全蓝图。"""
    model = MagicMock()
    # .eval() 返回自身（链式调用，模拟 torch.jit.load(...).eval()）
    model.eval.return_value = model
    # parameters() 返回迭代器，next() 取第一个元素的 device
    param = MagicMock()
    param.device = "cpu"
    model.parameters.return_value = iter([param])

    # 构造 result[0].cpu().numpy() 返回真实 numpy 数组（shape (3, H, W)）
    # 后续 .transpose(1,2,0) * 255.0.clip().astype() 均由 numpy 处理
    blue_arr = np.zeros((output_shape[1], output_shape[2], output_shape[3]), dtype=np.float32)
    blue_arr[2] = 1.0  # B 通道全 1

    result_tensor = MagicMock()
    # result[0].cpu().numpy() 返回 blue_arr（真实 numpy 数组）
    result_tensor.__getitem__.return_value.cpu.return_value.numpy.return_value = blue_arr

    # model(img, mask) 与 model.forward(img, mask) 均返回 result_tensor
    model.return_value = result_tensor
    model.forward.return_value = result_tensor
    return model


# ---------- 基本属性 ----------

def test_manga_name():
    """name 应为 'manga'。"""
    inpainter = MangaInpainter(models_dir=Path("/tmp/models"))
    assert inpainter.name == "manga"


def test_manga_model_constants():
    """MODEL_FILENAME 应为 .jit 文件。"""
    assert MangaInpainter.MODEL_FILENAME == "manga_inpaintor.jit"
    assert MangaInpainter.MODEL_FILENAME.endswith(".jit")
    assert "manga_inpaintor" in MangaInpainter.MODEL_URL


def test_manga_input_size_is_512():
    """manga_inpaintor 输入尺寸应为 512×512（区别于 LaMa 的 1024×1024）。"""
    assert MangaInpainter.INPUT_SIZE == (512, 512)


# ---------- torch 缺失场景 ----------

def test_manga_torch_missing_raises_config_error(tmp_path: Path):
    """未安装 torch 时 _check_torch_available 抛 ConfigError。"""
    inpainter = MangaInpainter(models_dir=tmp_path)

    # 模拟 torch 未安装
    with patch.dict(sys.modules, {"torch": None}):
        with pytest.raises(ConfigError, match="torch"):
            inpainter._check_torch_available()


def test_manga_torch_missing_in_get_model_raises_config_error(tmp_path: Path):
    """_get_model 在 torch 缺失时应抛 ConfigError，不调用下载。"""
    inpainter = MangaInpainter(models_dir=tmp_path)

    with patch.dict(sys.modules, {"torch": None}):
        with patch("manga_translator.infrastructure.inpainter.erika_jit_inpainter.download_weight") as mock_dl:
            with pytest.raises(ConfigError, match="manga-translator\\[manga\\]"):
                inpainter._get_model()
            mock_dl.assert_not_called()


# ---------- _ensure_model ----------

def test_manga_ensure_model_skips_existing(tmp_path: Path):
    """权重已存在时不重复下载。"""
    models_dir = tmp_path / "models"
    inpainting_dir = models_dir / "inpainting"
    inpainting_dir.mkdir(parents=True)
    weight_path = inpainting_dir / "manga_inpaintor.jit"
    weight_path.write_bytes(b"fake-jit-bytes")

    inpainter = MangaInpainter(models_dir=models_dir)

    with patch("manga_translator.infrastructure.inpainter.erika_jit_inpainter.download_weight") as mock_dl:
        result = inpainter._ensure_model()
        mock_dl.assert_not_called()

    assert result == weight_path


def test_manga_ensure_model_downloads_when_missing(tmp_path: Path):
    """权重不存在时调用 download_weight。"""
    models_dir = tmp_path / "models"
    inpainter = MangaInpainter(models_dir=models_dir)
    expected_path = models_dir / "inpainting" / "manga_inpaintor.jit"

    def _fake_download(url, dest, sha256=None):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"fake-jit-bytes")
        return dest

    with patch("manga_translator.infrastructure.inpainter.erika_jit_inpainter.download_weight", side_effect=_fake_download) as mock_dl:
        result = inpainter._ensure_model()

    mock_dl.assert_called_once()
    call_args = mock_dl.call_args
    assert call_args[0][0] == MangaInpainter.MODEL_URL
    assert call_args[0][1] == expected_path
    assert result == expected_path


# ---------- fill ----------

def test_manga_fill_invokes_torch_model(tmp_path: Path):
    """fill() 应调用 torch 模型的 forward。"""
    inpainter = MangaInpainter(models_dir=tmp_path, device="cpu")
    mock_model = _make_mock_torch_model()

    # 预置权重避免下载
    weight = tmp_path / "inpainting" / "manga_inpaintor.jit"
    weight.parent.mkdir(parents=True, exist_ok=True)
    weight.write_bytes(b"fake")

    # mock torch 模块
    fake_torch = MagicMock()
    fake_torch.cuda.is_available.return_value = False
    fake_torch.no_grad.return_value.__enter__ = MagicMock(return_value=None)
    fake_torch.no_grad.return_value.__exit__ = MagicMock(return_value=False)
    # from_numpy 返回一个 mock tensor，支持 [...] 索引与 .to()
    mock_tensor = MagicMock()
    mock_tensor.__getitem__ = MagicMock(return_value=mock_tensor)
    mock_tensor.to.return_value = mock_tensor
    mock_tensor.__getitem__ = MagicMock(return_value=mock_tensor)
    fake_torch.from_numpy.return_value = mock_tensor
    fake_torch.jit.load.return_value = mock_model

    with patch.dict(sys.modules, {"torch": fake_torch}):
        img = Image.new("RGB", (200, 200), (0, 0, 0))
        result = inpainter.fill(img, (50, 50, 150, 150))

    # 验证模型被调用（通过 forward 或 __call__）
    assert mock_model.forward.called or mock_model.called
    # 结果应为 RGB 模式
    assert result.mode == "RGB"
    assert result.size == (200, 200)


def test_manga_fill_does_not_modify_original(tmp_path: Path):
    """fill() 不应修改原图。"""
    inpainter = MangaInpainter(models_dir=tmp_path, device="cpu")
    mock_model = _make_mock_torch_model()

    weight = tmp_path / "inpainting" / "manga_inpaintor.jit"
    weight.parent.mkdir(parents=True, exist_ok=True)
    weight.write_bytes(b"fake")

    fake_torch = MagicMock()
    fake_torch.cuda.is_available.return_value = False
    fake_torch.no_grad.return_value.__enter__ = MagicMock(return_value=None)
    fake_torch.no_grad.return_value.__exit__ = MagicMock(return_value=False)
    mock_tensor = MagicMock()
    mock_tensor.__getitem__ = MagicMock(return_value=mock_tensor)
    mock_tensor.to.return_value = mock_tensor
    fake_torch.from_numpy.return_value = mock_tensor
    fake_torch.jit.load.return_value = mock_model

    original = Image.new("RGB", (200, 200), (100, 100, 100))
    original_pixel = original.getpixel((100, 100))

    with patch.dict(sys.modules, {"torch": fake_torch}):
        inpainter.fill(original, (50, 50, 150, 150))

    assert original.getpixel((100, 100)) == original_pixel


def test_manga_fill_clamps_out_of_bounds_bbox(tmp_path: Path):
    """bbox 越界时自动 clamp，不抛异常。"""
    inpainter = MangaInpainter(models_dir=tmp_path, device="cpu")
    mock_model = _make_mock_torch_model()

    weight = tmp_path / "inpainting" / "manga_inpaintor.jit"
    weight.parent.mkdir(parents=True, exist_ok=True)
    weight.write_bytes(b"fake")

    fake_torch = MagicMock()
    fake_torch.cuda.is_available.return_value = False
    fake_torch.no_grad.return_value.__enter__ = MagicMock(return_value=None)
    fake_torch.no_grad.return_value.__exit__ = MagicMock(return_value=False)
    mock_tensor = MagicMock()
    mock_tensor.__getitem__ = MagicMock(return_value=mock_tensor)
    mock_tensor.to.return_value = mock_tensor
    fake_torch.from_numpy.return_value = mock_tensor
    fake_torch.jit.load.return_value = mock_model

    img = Image.new("RGB", (100, 100), (0, 0, 0))

    with patch.dict(sys.modules, {"torch": fake_torch}):
        # 不应抛异常
        result = inpainter.fill(img, (-50, -50, 200, 200))

    assert result.size == (100, 100)


# ---------- close ----------

def test_manga_close_releases_model(tmp_path: Path):
    """close() 后 model 应为 None。"""
    inpainter = MangaInpainter(models_dir=tmp_path, device="cpu")
    mock_model = _make_mock_torch_model()

    weight = tmp_path / "inpainting" / "manga_inpaintor.jit"
    weight.parent.mkdir(parents=True, exist_ok=True)
    weight.write_bytes(b"fake")

    fake_torch = MagicMock()
    fake_torch.cuda.is_available.return_value = False
    fake_torch.no_grad.return_value.__enter__ = MagicMock(return_value=None)
    fake_torch.no_grad.return_value.__exit__ = MagicMock(return_value=False)
    mock_tensor = MagicMock()
    mock_tensor.__getitem__ = MagicMock(return_value=mock_tensor)
    mock_tensor.to.return_value = mock_tensor
    fake_torch.from_numpy.return_value = mock_tensor
    fake_torch.jit.load.return_value = mock_model

    with patch.dict(sys.modules, {"torch": fake_torch}):
        img = Image.new("RGB", (100, 100), (0, 0, 0))
        inpainter.fill(img, (10, 10, 90, 90))

    inpainter.close()
    assert inpainter._model is None


# ---------- 设备解析 ----------

def test_manga_resolve_device_cpu_force(tmp_path: Path):
    """device='cpu' 应直接返回 'cpu'，不查 CUDA。"""
    inpainter = MangaInpainter(models_dir=tmp_path, device="cpu")

    fake_torch = MagicMock()
    # cuda.is_available 不应被调用
    with patch.dict(sys.modules, {"torch": fake_torch}):
        result = inpainter._resolve_device()

    assert result == "cpu"
    fake_torch.cuda.is_available.assert_not_called()


def test_manga_resolve_device_cuda_force_unavailable(tmp_path: Path):
    """device='cuda' 但 CUDA 不可用 → 抛 RuntimeError。"""
    inpainter = MangaInpainter(models_dir=tmp_path, device="cuda")

    fake_torch = MagicMock()
    fake_torch.cuda.is_available.return_value = False

    with patch.dict(sys.modules, {"torch": fake_torch}):
        with pytest.raises(RuntimeError, match="CUDA"):
            inpainter._resolve_device()


def test_manga_resolve_device_auto_with_cuda(tmp_path: Path):
    """device='auto' + CUDA 可用 → 返回 'cuda'。"""
    inpainter = MangaInpainter(models_dir=tmp_path, device="auto")

    fake_torch = MagicMock()
    fake_torch.cuda.is_available.return_value = True

    with patch.dict(sys.modules, {"torch": fake_torch}):
        result = inpainter._resolve_device()

    assert result == "cuda"


def test_manga_resolve_device_auto_without_cuda(tmp_path: Path):
    """device='auto' + CUDA 不可用 → 返回 'cpu' + warning。"""
    inpainter = MangaInpainter(models_dir=tmp_path, device="auto")

    fake_torch = MagicMock()
    fake_torch.cuda.is_available.return_value = False

    with patch.dict(sys.modules, {"torch": fake_torch}):
        result = inpainter._resolve_device()

    assert result == "cpu"
