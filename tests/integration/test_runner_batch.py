"""run_batch 与 run_full_pipeline 异常路径测试。

覆盖目标（runner.py 未覆盖行）：
    - 行 91-98: extract 阶段 except 分支
    - 行 117-119: translate 阶段 generic Exception 分支
    - 行 144-149: embed 阶段 except 分支
    - 行 165: _record_pipeline_error 中 project is None 分支
    - 行 216-253: run_batch 完整流程
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image, ImageDraw

from manga_translator.core.detector import Detector, TextRegion
from manga_translator.core.manga_ocr import OCR
from manga_translator.core.translator import OllamaTranslator
from manga_translator.exceptions import MangaTranslatorError
from manga_translator.models.text_block import (
    ORIENTATION_HORIZONTAL,
    STATUS_EMBEDDED,
    STAGE_EMBEDDED,
)


def _create_test_manga(folder: Path, count: int = 1) -> None:
    """创建测试用漫画图：白色背景 + 黑色矩形（模拟文字区域）。"""
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(count):
        img = Image.new("RGB", (300, 400), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.rectangle([80, 100, 220, 140], fill=(0, 0, 0))
        img.save(folder / f"page_{i+1:03d}.jpg", "JPEG")


def _install_success_mocks(monkeypatch) -> None:
    """mock Detector / OCR / OllamaTranslator 为成功路径。"""
    monkeypatch.setattr(Detector, "detect", lambda self, img: [
        TextRegion(bbox=(80, 100, 220, 140), orientation=ORIENTATION_HORIZONTAL)
    ])
    monkeypatch.setattr(OCR, "recognize", lambda self, img, mask=None, dilate=0: "こんにちは")
    monkeypatch.setattr(OllamaTranslator, "health_check", lambda self: True)
    monkeypatch.setattr(
        OllamaTranslator, "translate_batch",
        lambda self, chunk, previous_summary="": {b.id: "你好" for b in chunk.blocks},
    )
    monkeypatch.setattr(OllamaTranslator, "summarize", lambda self, c, t: "摘要")


def _mock_embed_success(project, _opts=None, **_kwargs):
    """mock embed：标记所有块为 embedded 并持久化。"""
    from manga_translator.storage.project_store import save_project
    for img in project.images:
        for b in img.blocks:
            b.status = STATUS_EMBEDDED
    project.stage = STAGE_EMBEDDED
    save_project(project, project.root_path)
    return project


def test_run_batch_processes_multiple_leaves(tmp_path: Path, monkeypatch):
    """run_batch 处理多个叶子文件夹，返回成功项目列表。"""
    _install_success_mocks(monkeypatch)
    _create_test_manga(tmp_path / "manga1")
    _create_test_manga(tmp_path / "manga2")
    monkeypatch.setattr("manga_translator.pipeline.runner.embed", _mock_embed_success)

    from manga_translator.pipeline.runner import run_batch
    projects = run_batch(
        tmp_path,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        font_path="",
        resume=False,
    )

    assert len(projects) == 2
    for p in projects:
        assert p.stage == "embedded"


def test_run_batch_skips_empty_root(tmp_path: Path):
    """run_batch 空根目录返回空列表。"""
    from manga_translator.pipeline.runner import run_batch
    result = run_batch(
        tmp_path,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        font_path="",
    )
    assert result == []


def test_run_batch_continues_on_single_failure(tmp_path: Path, monkeypatch):
    """run_batch 单个叶子失败不阻塞其他，返回仅含成功项目。"""
    _install_success_mocks(monkeypatch)
    _create_test_manga(tmp_path / "good1")
    _create_test_manga(tmp_path / "good2")
    monkeypatch.setattr("manga_translator.pipeline.runner.embed", _mock_embed_success)

    # 让第一次 translate_batch 抛业务异常，第二次正常返回
    call_count = {"n": 0}

    def fail_first(self, chunk, previous_summary=""):
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise MangaTranslatorError("first fails")
        return {b.id: "你好" for b in chunk.blocks}

    monkeypatch.setattr(OllamaTranslator, "translate_batch", fail_first)

    from manga_translator.pipeline.runner import run_batch
    projects = run_batch(
        tmp_path,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        font_path="",
        resume=False,
    )

    # 第一个叶子失败被吞掉，仅成功的项目进入列表
    assert len(projects) == 1
    assert projects[0].stage == "embedded"


def test_run_batch_records_progress(tmp_path: Path, monkeypatch):
    """run_batch 传入 progress 时调用 update / increment。"""
    _install_success_mocks(monkeypatch)
    _create_test_manga(tmp_path / "manga1")
    monkeypatch.setattr("manga_translator.pipeline.runner.embed", _mock_embed_success)

    progress = MagicMock()
    from manga_translator.pipeline.runner import run_batch
    run_batch(
        tmp_path,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        font_path="",
        resume=False,
        progress=progress,
    )

    # 至少调用过 update（开始 + 结束）
    assert progress.update.called


def test_run_full_pipeline_extract_failure_persists_error(
    tmp_path: Path, monkeypatch, available_font_path
):
    """extract 阶段抛异常时记录到 project.errors 并重新抛出（project is None 分支）。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    leaf = tmp_path / "extract_fail"
    leaf.mkdir()
    _create_test_manga(leaf, count=1)

    # mock extract 抛非业务异常（覆盖 generic Exception 分支）
    def boom(_leaf, **_kwargs):
        raise RuntimeError("detector model missing")

    monkeypatch.setattr("manga_translator.pipeline.runner.extract", boom)

    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline.runner import run_full_pipeline
    from manga_translator.storage.project_store import load_project, project_json_path

    with pytest.raises(RuntimeError):
        options = PipelineOptions(
            ollama_url="http://localhost:11434",
            model="test",
            context_size=4096,
            font_path=available_font_path,
            resume=False,
        )
        run_full_pipeline(leaf, options)

    # project.json 已创建（_record_pipeline_error 中 project is None 时新建空项目）
    assert project_json_path(leaf).exists()
    reloaded = load_project(leaf)
    assert reloaded is not None
    assert any("[extracting]" in err and "RuntimeError" in err for err in reloaded.errors)


def test_run_full_pipeline_translate_generic_exception(
    tmp_path: Path, monkeypatch, available_font_path
):
    """translate 阶段抛非业务异常时同样持久化错误（generic Exception 分支）。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    leaf = tmp_path / "translate_generic_fail"
    leaf.mkdir()
    _create_test_manga(leaf, count=1)

    _install_success_mocks(monkeypatch)
    # 覆盖 translate_batch：抛非 MangaTranslatorError
    monkeypatch.setattr(
        OllamaTranslator, "translate_batch",
        lambda self, chunk, previous_summary="": (_ for _ in ()).throw(ValueError("bad payload")),
    )

    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline.runner import run_full_pipeline
    from manga_translator.storage.project_store import load_project

    with pytest.raises(ValueError):
        options = PipelineOptions(
            ollama_url="http://localhost:11434",
            model="test",
            context_size=4096,
            font_path=available_font_path,
            resume=False,
        )
        run_full_pipeline(leaf, options)

    reloaded = load_project(leaf)
    assert reloaded is not None
    assert any("[translating]" in err and "ValueError" in err for err in reloaded.errors)


def test_run_full_pipeline_embed_failure_persists_error(
    tmp_path: Path, monkeypatch, available_font_path
):
    """embed 阶段抛异常时记录到 project.errors 并重新抛出。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    leaf = tmp_path / "embed_fail"
    leaf.mkdir()
    _create_test_manga(leaf, count=1)

    _install_success_mocks(monkeypatch)

    # mock embed 抛业务异常
    def embed_boom(_project, _opts=None, **_kwargs):
        raise MangaTranslatorError("font not found")

    monkeypatch.setattr("manga_translator.pipeline.runner.embed", embed_boom)

    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline.runner import run_full_pipeline
    from manga_translator.storage.project_store import load_project

    with pytest.raises(MangaTranslatorError):
        options = PipelineOptions(
            ollama_url="http://localhost:11434",
            model="test",
            context_size=4096,
            font_path=available_font_path,
            resume=False,
        )
        run_full_pipeline(leaf, options)

    reloaded = load_project(leaf)
    assert reloaded is not None
    assert any("[embedding]" in err and "MangaTranslatorError" in err for err in reloaded.errors)
