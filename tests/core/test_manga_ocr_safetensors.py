"""测试 core/ocr.py 的 _prefer_safetensors 与 _restore_pytorch_bin 函数。

V1.1 bug 修复：torch < 2.6 加载 pytorch_model.bin 触发 CVE-2025-32434 限制，
manga-ocr 实例化前自动把 .bin 重命名为 .bin.disabled，强制 transformers 走 safetensors 分支。
torch >= 2.6 时 CVE 已修复，函数提前返回并恢复被重命名的 .bin。
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
import torch


def _mock_torch_lt_26(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mock torch.__version__ < 2.6，使 _prefer_safetensors 执行重命名逻辑。"""
    monkeypatch.setattr(torch, "__version__", "2.5.1")


def _make_snapshot(snapshot_dir: Path, *, has_safetensors: bool, has_pt_bin: bool) -> None:
    """在 snapshot_dir 下创建模型文件占位（空文件），模拟 HF 缓存结构。"""
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    if has_safetensors:
        (snapshot_dir / "model.safetensors").write_bytes(b"")
    if has_pt_bin:
        (snapshot_dir / "pytorch_model.bin").write_bytes(b"")


# ============================================================
# _prefer_safetensors 测试（需要 torch < 2.6）
# 测试环境 torch 2.5.1 满足条件，无需额外 mock
# ============================================================


def test_prefer_safetensors_renames_pytorch_bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """同时存在 safetensors 与 pytorch_model.bin 时，.bin 应被重命名为 .disabled。"""
    _mock_torch_lt_26(monkeypatch)
    from manga_translator.core.manga_ocr import _prefer_safetensors

    hf_home = tmp_path / "hf"
    cache_root = hf_home / "hub" / "models--kha-white--manga-ocr-base" / "snapshots"
    snapshot = cache_root / "abc1234"
    _make_snapshot(snapshot, has_safetensors=True, has_pt_bin=True)

    monkeypatch.setenv("HF_HOME", str(hf_home))
    _prefer_safetensors("kha-white/manga-ocr-base")

    assert not (snapshot / "pytorch_model.bin").exists()
    assert (snapshot / "pytorch_model.bin.disabled").exists()
    # safetensors 文件应保留
    assert (snapshot / "model.safetensors").exists()


def test_prefer_safetensors_overwrites_existing_disabled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """目标 .disabled 已存在时用 os.replace 原子覆盖，不报 WinError 183。

    复现 V1.1.1 bug：transformers 重新下载 .bin 后，旧的 .disabled 仍在，
    Path.rename 在 Windows 上目标存在时报 WinError 183。os.replace 则覆盖目标。
    """
    _mock_torch_lt_26(monkeypatch)
    from manga_translator.core.manga_ocr import _prefer_safetensors

    hf_home = tmp_path / "hf"
    cache_root = hf_home / "hub" / "models--kha-white--manga-ocr-base" / "snapshots"
    snapshot = cache_root / "abc1234"
    _make_snapshot(snapshot, has_safetensors=True, has_pt_bin=True)
    # 预置已存在的 .disabled 文件（模拟上次重命名后的状态）
    (snapshot / "pytorch_model.bin.disabled").write_bytes(b"old disabled")

    monkeypatch.setenv("HF_HOME", str(hf_home))
    # 不应抛 WinError 183
    _prefer_safetensors("kha-white/manga-ocr-base")

    assert not (snapshot / "pytorch_model.bin").exists()
    assert (snapshot / "pytorch_model.bin.disabled").exists()


def test_prefer_safetensors_clears_no_exist_marker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """重命名 .bin 后清理 .no_exist/<commit>/model.safetensors 标记文件。

    复现 V1.1.1 bug：transformers 用 .no_exist 标记记忆「main 分支不存在此文件」，
    不清理则即使本地有 safetensors 也不会使用，仍去下载 pytorch_model.bin。
    """
    _mock_torch_lt_26(monkeypatch)
    from manga_translator.core.manga_ocr import _prefer_safetensors

    hf_home = tmp_path / "hf"
    model_dir = hf_home / "hub" / "models--kha-white--manga-ocr-base"
    snapshot = model_dir / "snapshots" / "abc1234"
    _make_snapshot(snapshot, has_safetensors=True, has_pt_bin=True)
    # 预置 .no_exist 标记文件
    no_exist_marker = model_dir / ".no_exist" / "abc1234" / "model.safetensors"
    no_exist_marker.parent.mkdir(parents=True, exist_ok=True)
    no_exist_marker.write_bytes(b"")

    monkeypatch.setenv("HF_HOME", str(hf_home))
    _prefer_safetensors("kha-white/manga-ocr-base")

    # 标记文件应被清理
    assert not no_exist_marker.exists()
    # .bin 应被重命名
    assert (snapshot / "pytorch_model.bin.disabled").exists()


def test_prefer_safetensors_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """已重命名的 .bin 不会被二次处理；重复调用安全。"""
    _mock_torch_lt_26(monkeypatch)
    from manga_translator.core.manga_ocr import _prefer_safetensors

    hf_home = tmp_path / "hf"
    cache_root = hf_home / "hub" / "models--kha-white--manga-ocr-base" / "snapshots"
    snapshot = cache_root / "abc1234"
    _make_snapshot(snapshot, has_safetensors=True, has_pt_bin=True)

    monkeypatch.setenv("HF_HOME", str(hf_home))
    _prefer_safetensors("kha-white/manga-ocr-base")
    # 第二次调用：已无 pytorch_model.bin，不应报错或改动
    _prefer_safetensors("kha-white/manga-ocr-base")

    assert (snapshot / "pytorch_model.bin.disabled").exists()
    assert (snapshot / "model.safetensors").exists()


def test_prefer_safetensors_no_op_when_only_bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """只有 pytorch_model.bin 没有 safetensors 时，不重命名（强制 .bin 会令模型无法加载）。"""
    from manga_translator.core.manga_ocr import _prefer_safetensors

    hf_home = tmp_path / "hf"
    cache_root = hf_home / "hub" / "models--kha-white--manga-ocr-base" / "snapshots"
    snapshot = cache_root / "abc1234"
    _make_snapshot(snapshot, has_safetensors=False, has_pt_bin=True)

    monkeypatch.setenv("HF_HOME", str(hf_home))
    _prefer_safetensors("kha-white/manga-ocr-base")

    # 没有 safetensors 时不应禁用 .bin
    assert (snapshot / "pytorch_model.bin").exists()
    assert not (snapshot / "pytorch_model.bin.disabled").exists()


def test_prefer_safetensors_no_op_when_only_safetensors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """只有 safetensors 没有 .bin 时，函数无操作（已是期望状态）。"""
    from manga_translator.core.manga_ocr import _prefer_safetensors

    hf_home = tmp_path / "hf"
    cache_root = hf_home / "hub" / "models--kha-white--manga-ocr-base" / "snapshots"
    snapshot = cache_root / "abc1234"
    _make_snapshot(snapshot, has_safetensors=True, has_pt_bin=False)

    monkeypatch.setenv("HF_HOME", str(hf_home))
    _prefer_safetensors("kha-white/manga-ocr-base")

    assert (snapshot / "model.safetensors").exists()
    assert not (snapshot / "pytorch_model.bin").exists()


def test_prefer_safetensors_no_env_vars_no_op(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """未配置 HF_HOME 与 TRANSFORMERS_CACHE 时函数直接返回，不扫描文件系统。"""
    from manga_translator.core.manga_ocr import _prefer_safetensors

    # 清除所有相关环境变量
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.delenv("TRANSFORMERS_CACHE", raising=False)

    # 即使目录存在也不应处理（避免猜测路径误删）
    hf_home = tmp_path / "hf"
    cache_root = hf_home / "hub" / "models--kha-white--manga-ocr-base" / "snapshots"
    snapshot = cache_root / "abc1234"
    _make_snapshot(snapshot, has_safetensors=True, has_pt_bin=True)

    _prefer_safetensors("kha-white/manga-ocr-base")

    # 函数应提前返回，.bin 保留
    assert (snapshot / "pytorch_model.bin").exists()


def test_prefer_safetensors_handles_multiple_snapshots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """HF 缓存可能存在多个 snapshot 目录（refs/main 切换后旧 snapshot 保留），全部处理。"""
    _mock_torch_lt_26(monkeypatch)
    from manga_translator.core.manga_ocr import _prefer_safetensors

    hf_home = tmp_path / "hf"
    cache_root = hf_home / "hub" / "models--kha-white--manga-ocr-base" / "snapshots"
    snap1 = cache_root / "aaaaaaa"
    snap2 = cache_root / "bbbbbbb"
    _make_snapshot(snap1, has_safetensors=True, has_pt_bin=True)
    _make_snapshot(snap2, has_safetensors=True, has_pt_bin=True)

    monkeypatch.setenv("HF_HOME", str(hf_home))
    _prefer_safetensors("kha-white/manga-ocr-base")

    for snap in (snap1, snap2):
        assert not (snap / "pytorch_model.bin").exists()
        assert (snap / "pytorch_model.bin.disabled").exists()


# ============================================================
# _restore_pytorch_bin 测试（torch >= 2.6 恢复路径）
# ============================================================


def test_restore_pytorch_bin_renames_disabled_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """.bin.disabled 存在且 .bin 不存在时，恢复为 .bin。"""
    from manga_translator.core.manga_ocr import _restore_pytorch_bin

    hf_home = tmp_path / "hf"
    cache_root = hf_home / "hub" / "models--kha-white--manga-ocr-base" / "snapshots"
    snapshot = cache_root / "abc1234"
    snapshot.mkdir(parents=True, exist_ok=True)
    (snapshot / "pytorch_model.bin.disabled").write_bytes(b"old data")

    monkeypatch.setenv("HF_HOME", str(hf_home))
    _restore_pytorch_bin("kha-white/manga-ocr-base")

    assert not (snapshot / "pytorch_model.bin.disabled").exists()
    assert (snapshot / "pytorch_model.bin").exists()


def test_restore_pytorch_bin_no_op_when_bin_exists(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """.bin 已存在时 _restore 不操作（避免覆盖已有模型文件）。"""
    from manga_translator.core.manga_ocr import _restore_pytorch_bin

    hf_home = tmp_path / "hf"
    cache_root = hf_home / "hub" / "models--kha-white--manga-ocr-base" / "snapshots"
    snapshot = cache_root / "abc1234"
    _make_snapshot(snapshot, has_safetensors=False, has_pt_bin=True)
    # 同时存在 .bin.disabled（模拟之前重命名后又重新下载了 .bin）
    (snapshot / "pytorch_model.bin.disabled").write_bytes(b"old")

    monkeypatch.setenv("HF_HOME", str(hf_home))
    _restore_pytorch_bin("kha-white/manga-ocr-base")

    # .bin 应保留，.disabled 也保留（不覆盖已有 .bin）
    assert (snapshot / "pytorch_model.bin").exists()
    assert (snapshot / "pytorch_model.bin.disabled").exists()


def test_restore_pytorch_bin_no_op_when_no_disabled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """无 .bin.disabled 时 _restore 无操作。"""
    from manga_translator.core.manga_ocr import _restore_pytorch_bin

    hf_home = tmp_path / "hf"
    cache_root = hf_home / "hub" / "models--kha-white--manga-ocr-base" / "snapshots"
    snapshot = cache_root / "abc1234"
    _make_snapshot(snapshot, has_safetensors=False, has_pt_bin=True)

    monkeypatch.setenv("HF_HOME", str(hf_home))
    _restore_pytorch_bin("kha-white/manga-ocr-base")

    assert (snapshot / "pytorch_model.bin").exists()


def test_restore_pytorch_bin_no_env_vars_no_op(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """未配置 HF_HOME 时 _restore 直接返回。"""
    from manga_translator.core.manga_ocr import _restore_pytorch_bin

    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.delenv("TRANSFORMERS_CACHE", raising=False)

    # 不应抛异常
    _restore_pytorch_bin("kha-white/manga-ocr-base")


# ============================================================
# torch >= 2.6 时 _prefer_safetensors 提前返回的测试
# ============================================================


def test_prefer_safetensors_skips_when_torch_gte_26(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """torch >= 2.6 时 _prefer_safetensors 直接返回，不重命名 .bin。"""
    import torch

    hf_home = tmp_path / "hf"
    cache_root = hf_home / "hub" / "models--kha-white--manga-ocr-base" / "snapshots"
    snapshot = cache_root / "abc1234"
    _make_snapshot(snapshot, has_safetensors=True, has_pt_bin=True)

    monkeypatch.setenv("HF_HOME", str(hf_home))
    # Mock torch.__version__ >= 2.6
    monkeypatch.setattr(torch, "__version__", "2.6.0")

    from manga_translator.core.manga_ocr import _prefer_safetensors
    _prefer_safetensors("kha-white/manga-ocr-base")

    # torch >= 2.6 时不应重命名 .bin
    assert (snapshot / "pytorch_model.bin").exists()
    assert not (snapshot / "pytorch_model.bin.disabled").exists()
