"""测试 LaMa_mpe ONNX 修复后端。

不依赖真实 onnxruntime 或权重下载，所有外部调用通过 mock 验证。
重点验证：
- 推理流程编排正确（mask 构造、缩放、推理、贴回）
- 不修改原图
- bbox 越界自动 clamp
- 权重懒加载 + 重复调用不重复下载
- close() 释放会话
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image

from manga_translator.infrastructure.inpainter._lama_base import _OnnxLaMaInpainter
from manga_translator.infrastructure.inpainter.lama_mpe import LaMaMpeInpainter


# ---------- 辅助函数 ----------

def _make_mock_session(output_shape=(1, 3, 1024, 1024)):
    """构造 mock ONNX 会话，run() 返回固定形状的全红图。"""
    session = MagicMock()
    # 输入：image (N,3,H,W) + mask (N,1,H,W)
    img_input = MagicMock()
    img_input.name = "image"
    mask_input = MagicMock()
    mask_input.name = "mask"
    session.get_inputs.return_value = [img_input, mask_input]
    # 输出：全红 (1,3,H,W)
    red_arr = np.zeros(output_shape, dtype=np.float32)
    red_arr[0, 0] = 1.0  # R 通道全 1
    session.run.return_value = [red_arr]
    return session


# ---------- 基本属性 ----------

def test_lama_mpe_name():
    """name 应为 'lama_mpe'。"""
    inpainter = LaMaMpeInpainter(models_dir=Path("/tmp/models"))
    assert inpainter.name == "lama_mpe"


def test_lama_mpe_model_constants():
    """MODEL_FILENAME 应指向 lama_fp32.onnx，URL 保留原始下载地址。"""
    assert LaMaMpeInpainter.MODEL_FILENAME == "lama_fp32.onnx"
    assert "lama_mpe" in LaMaMpeInpainter.MODEL_URL
    assert LaMaMpeInpainter.MODEL_URL.endswith("lama_mpe.onnx")


def test_lama_mpe_inherits_from_base():
    """LaMaMpeInpainter 应继承 _OnnxLaMaInpainter。"""
    assert issubclass(LaMaMpeInpainter, _OnnxLaMaInpainter)


# ---------- _ensure_model ----------

def test_lama_mpe_ensure_model_skips_existing(tmp_path: Path):
    """权重已存在时不重复下载。"""
    models_dir = tmp_path / "models"
    inpainting_dir = models_dir / "inpainting"
    inpainting_dir.mkdir(parents=True)
    weight_path = inpainting_dir / "lama_fp32.onnx"
    weight_path.write_bytes(b"fake-onnx-bytes")

    inpainter = LaMaMpeInpainter(models_dir=models_dir)

    with patch("manga_translator.infrastructure.inpainter._lama_base.download_weight") as mock_dl:
        result = inpainter._ensure_model()
        mock_dl.assert_not_called()

    assert result == weight_path


def test_lama_mpe_ensure_model_downloads_when_missing(tmp_path: Path):
    """权重不存在时调用 download_weight。"""
    models_dir = tmp_path / "models"
    inpainter = LaMaMpeInpainter(models_dir=models_dir)
    expected_path = models_dir / "inpainting" / "lama_fp32.onnx"

    def _fake_download(url, dest, sha256=None):
        """模拟下载：创建文件并返回路径。"""
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"fake-onnx-bytes")
        return dest

    with patch("manga_translator.infrastructure.inpainter._lama_base.download_weight", side_effect=_fake_download) as mock_dl:
        result = inpainter._ensure_model()

    mock_dl.assert_called_once()
    # 验证传入的 URL 与 dest 路径正确
    call_args = mock_dl.call_args
    assert call_args[0][0] == LaMaMpeInpainter.MODEL_URL
    assert call_args[0][1] == expected_path
    assert result == expected_path
    assert expected_path.exists()


# ---------- fill ----------

def test_lama_mpe_fill_invokes_session(tmp_path: Path):
    """fill() 应调用 ONNX 会话的 run() 方法。"""
    inpainter = LaMaMpeInpainter(models_dir=tmp_path, device="cpu")
    mock_session = _make_mock_session()

    with patch.object(inpainter, "_get_session", return_value=mock_session):
        img = Image.new("RGB", (200, 200), (0, 0, 0))
        result = inpainter.fill(img, (50, 50, 150, 150))

    mock_session.run.assert_called_once()
    # 验证传入的 feed dict 含 image 与 mask
    feed = mock_session.run.call_args[0][1]
    assert "image" in feed
    assert "mask" in feed
    # image shape: (1, 3, H, W)
    assert feed["image"].shape[0] == 1
    assert feed["image"].shape[1] == 3
    # mask shape: (1, 1, H, W)
    assert feed["mask"].shape[0] == 1
    assert feed["mask"].shape[1] == 1
    # 结果应为 RGB 模式
    assert result.mode == "RGB"
    assert result.size == (200, 200)


def test_lama_mpe_fill_does_not_modify_original(tmp_path: Path):
    """fill() 不应修改原图。"""
    inpainter = LaMaMpeInpainter(models_dir=tmp_path, device="cpu")
    mock_session = _make_mock_session()

    original = Image.new("RGB", (200, 200), (0, 0, 0))
    original_pixel = original.getpixel((100, 100))

    with patch.object(inpainter, "_get_session", return_value=mock_session):
        inpainter.fill(original, (50, 50, 150, 150))

    assert original.getpixel((100, 100)) == original_pixel


def test_lama_mpe_fill_clamps_out_of_bounds_bbox(tmp_path: Path):
    """bbox 越界时自动 clamp，不抛异常。"""
    inpainter = LaMaMpeInpainter(models_dir=tmp_path, device="cpu")
    mock_session = _make_mock_session()

    img = Image.new("RGB", (100, 100), (0, 0, 0))

    with patch.object(inpainter, "_get_session", return_value=mock_session):
        # 不应抛异常
        result = inpainter.fill(img, (-50, -50, 200, 200))

    assert result.size == (100, 100)


def test_lama_mpe_fill_composites_only_bbox_region(tmp_path: Path):
    """仅 bbox 区域被替换，其他区域保留原图。"""
    inpainter = LaMaMpeInpainter(models_dir=tmp_path, device="cpu")
    # mock 输出全红图，便于验证哪些区域被替换
    mock_session = _make_mock_session()

    # 原图全黑
    img = Image.new("RGB", (200, 200), (0, 0, 0))

    with patch.object(inpainter, "_get_session", return_value=mock_session):
        result = inpainter.fill(img, (50, 50, 150, 150))

    # bbox 中心应被替换（红色，因 mock 输出全红）
    # 注意：composite_inpaint 使用 expanded bbox，可能略大于原 bbox
    center_pixel = result.getpixel((100, 100))
    assert center_pixel[0] > 200  # R 通道应较大（红色）

    # 远离 bbox 的角落应保持黑色
    corner_pixel = result.getpixel((5, 5))
    assert corner_pixel == (0, 0, 0)


def test_lama_mpe_fill_normalizes_input_to_01(tmp_path: Path):
    """验证输入归一化到 [0, 1] 区间。"""
    inpainter = LaMaMpeInpainter(models_dir=tmp_path, device="cpu")
    mock_session = _make_mock_session()

    with patch.object(inpainter, "_get_session", return_value=mock_session):
        img = Image.new("RGB", (200, 200), (255, 255, 255))
        inpainter.fill(img, (50, 50, 150, 150))

    feed = mock_session.run.call_args[0][1]
    # image 数组应在 [0, 1] 区间
    assert feed["image"].min() >= 0.0
    assert feed["image"].max() <= 1.0
    # mask 数组应在 [0, 1] 区间
    assert feed["mask"].min() >= 0.0
    assert feed["mask"].max() <= 1.0


# ---------- close ----------

def test_lama_mpe_close_releases_session(tmp_path: Path):
    """close() 后 session 应为 None，下次 fill 重新创建。"""
    inpainter = LaMaMpeInpainter(models_dir=tmp_path, device="cpu")
    mock_session = _make_mock_session()

    with patch.object(inpainter, "_get_session", return_value=mock_session):
        img = Image.new("RGB", (100, 100), (0, 0, 0))
        inpainter.fill(img, (10, 10, 90, 90))

    # close 释放
    inpainter.close()
    assert inpainter._session is None


# ---------- 设备选择 ----------

def test_lama_mpe_device_passed_to_pick_providers(tmp_path: Path):
    """device 参数应透传给 pick_onnx_providers。"""
    inpainter = LaMaMpeInpainter(models_dir=tmp_path, device="cuda")

    # 预置权重文件避免下载
    weight = tmp_path / "inpainting" / "lama_fp32.onnx"
    weight.parent.mkdir(parents=True, exist_ok=True)
    weight.write_bytes(b"fake")

    with patch("manga_translator.infrastructure.inpainter._lama_base.pick_onnx_providers") as mock_pick:
        with patch("manga_translator.infrastructure.inpainter._lama_base.create_onnx_session") as mock_create:
            mock_pick.return_value = ["CUDAExecutionProvider"]
            mock_create.return_value = _make_mock_session()
            inpainter._get_session()

    mock_pick.assert_called_once_with("cuda")
