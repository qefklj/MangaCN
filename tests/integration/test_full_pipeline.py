"""集成测试：mock OCR/检测/翻译，验证完整流水线。

测试策略：
    - 用 monkeypatch 替换 Detector.detect / OCR.recognize / OllamaTranslator.translate_batch
    - 创建真实图片文件 + 真实 project.json 持久化
    - 验证最终输出图存在、project.json 状态正确
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image, ImageDraw

from manga_translator.core.detector import TextRegion
from manga_translator.models.text_block import (
    ORIENTATION_HORIZONTAL,
    STATUS_EMBEDDED,
    STATUS_TRANSLATED,
)


def _create_test_manga(folder: Path, count: int = 2) -> list[Path]:
    """创建测试用漫画图：白色背景 + 黑色矩形（模拟文字区域）。"""
    paths = []
    for i in range(count):
        img = Image.new("RGB", (300, 400), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        # 绘制一个黑色矩形作为"文字"
        draw.rectangle([80, 100, 220, 140], fill=(0, 0, 0))
        path = folder / f"page_{i+1:03d}.jpg"
        img.save(path, "JPEG")
        paths.append(path)
    return paths


def test_full_pipeline_with_mocks(
    tmp_path: Path,
    available_font_path,
    monkeypatch,
):
    """完整流水线：提取（mock）→ 翻译（mock）→ 嵌字（真实）。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    # 准备测试漫画
    leaf = tmp_path / "test_manga"
    leaf.mkdir()
    _create_test_manga(leaf, count=2)

    # ---- mock Detector ----
    def mock_detect(self, image):
        # 返回 1 个文字区域（图片中间的黑色矩形）
        return [TextRegion(bbox=(80, 100, 220, 140), orientation=ORIENTATION_HORIZONTAL)]

    from manga_translator.core.detector import Detector
    monkeypatch.setattr(Detector, "detect", mock_detect)

    # ---- mock OCR ----
    def mock_recognize(self, image, mask=None, dilate=0):
        return "こんにちは"

    from manga_translator.core.manga_ocr import OCR
    monkeypatch.setattr(OCR, "recognize", mock_recognize)

    # ---- mock OllamaTranslator ----
    from manga_translator.core.translator import OllamaTranslator

    def mock_health_check(self):
        return True

    def mock_translate_batch(self, chunk, previous_summary=""):
        return {b.id: "你好" for b in chunk.blocks}

    def mock_summarize(self, chunk, translations):
        return "测试摘要"

    monkeypatch.setattr(OllamaTranslator, "health_check", mock_health_check)
    monkeypatch.setattr(OllamaTranslator, "translate_batch", mock_translate_batch)
    monkeypatch.setattr(OllamaTranslator, "summarize", mock_summarize)

    # ---- 运行全流程 ----
    from manga_translator.config import AppConfig
    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline.runner import run_full_pipeline

    options = PipelineOptions(
        ollama_url="http://localhost:11434",
        model="test-model",
        context_size=4096,
        font_path=available_font_path,
        inpainter_name="solid_fill",
        resume=False,
    )
    project = run_full_pipeline(
        leaf,
        options,
        config=AppConfig(
            ollama_url="http://localhost:11434",
            ollama_model="test-model",
            context_size=4096,
        ),
    )

    # ---- 验证 ----
    # 1. 项目状态
    assert project.stage == "embedded"
    assert len(project.images) == 2

    # 2. 所有块都已 embedded
    for img_record in project.images:
        assert len(img_record.blocks) == 1
        block = img_record.blocks[0]
        assert block.status == STATUS_EMBEDDED
        assert block.text == "こんにちは"
        assert block.translation == "你好"

    # 3. project.json 已写入
    from manga_translator.storage.project_store import load_project
    loaded = load_project(leaf)
    assert loaded is not None
    assert loaded.stage == "embedded"

    # 4. 输出图片存在（导出到同层级文件夹，文件名保持原名）
    export_dir = leaf.parent / f"{leaf.name} [klj机翻]"
    for i in range(2):
        out_path = export_dir / f"page_{i+1:03d}.jpg"
        assert out_path.exists(), f"输出图片不存在: {out_path}"
        # 输出图应可正常打开
        with Image.open(out_path) as out_img:
            assert out_img.size == (300, 400)


def test_pipeline_resume_skips_completed(
    tmp_path: Path,
    available_font_path,
    monkeypatch,
):
    """resume=True 时应跳过已完成阶段。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    leaf = tmp_path / "resume_manga"
    leaf.mkdir()
    _create_test_manga(leaf, count=1)

    # mock
    from manga_translator.core.detector import Detector, TextRegion
    from manga_translator.core.manga_ocr import OCR
    from manga_translator.core.translator import OllamaTranslator

    call_count = {"detect": 0, "ocr": 0, "translate": 0}

    def mock_detect(self, image):
        call_count["detect"] += 1
        return [TextRegion(bbox=(80, 100, 220, 140), orientation=ORIENTATION_HORIZONTAL)]

    def mock_recognize(self, image, mask=None, dilate=0):
        call_count["ocr"] += 1
        return "こんにちは"

    def mock_health_check(self):
        return True

    def mock_translate_batch(self, chunk, previous_summary=""):
        call_count["translate"] += 1
        return {b.id: "你好" for b in chunk.blocks}

    def mock_summarize(self, chunk, translations):
        return "摘要"

    monkeypatch.setattr(Detector, "detect", mock_detect)
    monkeypatch.setattr(OCR, "recognize", mock_recognize)
    monkeypatch.setattr(OllamaTranslator, "health_check", mock_health_check)
    monkeypatch.setattr(OllamaTranslator, "translate_batch", mock_translate_batch)
    monkeypatch.setattr(OllamaTranslator, "summarize", mock_summarize)

    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline.runner import run_full_pipeline

    # 第一次运行
    options1 = PipelineOptions(
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        font_path=available_font_path,
        resume=False,
    )
    run_full_pipeline(leaf, options1)
    first_counts = dict(call_count)

    # 第二次运行（resume=True）应跳过所有阶段
    options2 = PipelineOptions(
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        font_path=available_font_path,
        resume=True,
    )
    run_full_pipeline(leaf, options2)

    # 检测/OCR/翻译不应被重复调用
    assert call_count["detect"] == first_counts["detect"]
    assert call_count["ocr"] == first_counts["ocr"]
    assert call_count["translate"] == first_counts["translate"]


def test_translate_stage_handles_failure(
    tmp_path: Path,
    monkeypatch,
):
    """翻译阶段：单块失败应标记 failed，不阻塞其他。"""
    leaf = tmp_path / "fail_manga"
    leaf.mkdir()
    _create_test_manga(leaf, count=1)

    # 先跑提取（mock）
    from manga_translator.core.detector import Detector, TextRegion
    from manga_translator.core.manga_ocr import OCR
    from manga_translator.core.translator import OllamaTranslator
    from manga_translator.exceptions import TranslationError

    monkeypatch.setattr(Detector, "detect", lambda self, img: [
        TextRegion(bbox=(80, 100, 220, 140), orientation=ORIENTATION_HORIZONTAL)
    ])
    monkeypatch.setattr(OCR, "recognize", lambda self, img, mask=None, dilate=0: "こんにちは")

    from manga_translator.pipeline.extract import extract
    project = extract(leaf)

    # mock 翻译：抛异常
    monkeypatch.setattr(OllamaTranslator, "health_check", lambda self: True)
    monkeypatch.setattr(
        OllamaTranslator, "translate_batch",
        lambda self, chunk, previous_summary="": (_ for _ in ()).throw(TranslationError("模拟失败"))
    )
    monkeypatch.setattr(OllamaTranslator, "summarize", lambda self, c, t: "摘要")

    from manga_translator.pipeline.translate import translate
    project = translate(project, "http://localhost:11434", "test", 4096)

    # 块应被标记为 failed
    block = project.images[0].blocks[0]
    assert block.status == "failed"
    assert block.error is not None
    assert "模拟失败" in block.error


def _install_full_pipeline_mocks(monkeypatch):
    """复用 mock：Detector / OCR / OllamaTranslator 全部 mock 成功路径。

    集中放置以减少重复，便于新测试用例维护。
    """
    from manga_translator.core.detector import Detector, TextRegion
    from manga_translator.core.manga_ocr import OCR
    from manga_translator.core.translator import OllamaTranslator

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


def test_run_full_pipeline_review_checkpoint_pauses(
    tmp_path: Path,
    available_font_path,
    monkeypatch,
):
    """review_checkpoint=True 时翻译完成应暂停在 awaiting_review，不进入嵌字。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    leaf = tmp_path / "checkpoint_manga"
    leaf.mkdir()
    _create_test_manga(leaf, count=2)

    _install_full_pipeline_mocks(monkeypatch)

    from manga_translator.models.options import PipelineOptions
    from manga_translator.models.stage import STAGE_KEY_TRANSLATE
    from manga_translator.pipeline.runner import run_full_pipeline
    from manga_translator.storage.project_store import (
        load_project,
        project_json_path,
    )

    options = PipelineOptions(
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        font_path=available_font_path,
        resume=False,
        pause_after={STAGE_KEY_TRANSLATE: True},
    )
    project = run_full_pipeline(leaf, options)

    # 翻译完成暂停在校对点，未进入嵌字
    assert project.stage == "awaiting_review"
    # project.json 已写入磁盘
    assert project_json_path(leaf).exists()
    # 重新加载仍可读到 awaiting_review 状态
    reloaded = load_project(leaf)
    assert reloaded is not None
    assert reloaded.stage == "awaiting_review"
    # 未生成嵌字输出（导出文件不存在）
    export_dir = leaf.parent / f"{leaf.name} [klj机翻]"
    assert not (export_dir / "page_001.jpg").exists()


def test_run_full_pipeline_records_errors(
    tmp_path: Path,
    available_font_path,
    monkeypatch,
):
    """翻译阶段抛 MangaTranslatorError 时应持久化错误到 project.errors 后重新抛出。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    leaf = tmp_path / "error_manga"
    leaf.mkdir()
    _create_test_manga(leaf, count=1)

    # mock 提取阶段成功，翻译阶段抛业务异常
    from manga_translator.core.detector import Detector, TextRegion
    from manga_translator.core.manga_ocr import OCR
    from manga_translator.core.translator import OllamaTranslator
    from manga_translator.exceptions import MangaTranslatorError

    monkeypatch.setattr(Detector, "detect", lambda self, img: [
        TextRegion(bbox=(80, 100, 220, 140), orientation=ORIENTATION_HORIZONTAL)
    ])
    monkeypatch.setattr(OCR, "recognize", lambda self, img, mask=None, dilate=0: "こんにちは")
    monkeypatch.setattr(OllamaTranslator, "health_check", lambda self: True)

    def _raise(_self, _chunk, *, previous_summary=""):
        raise MangaTranslatorError("Ollama connection refused")

    monkeypatch.setattr(OllamaTranslator, "translate_batch", _raise)
    monkeypatch.setattr(OllamaTranslator, "summarize", lambda self, c, t: "摘要")

    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline.runner import run_full_pipeline
    from manga_translator.storage.project_store import load_project, project_json_path

    # 异常应被重新抛出，调用方仍能看到
    with pytest.raises(MangaTranslatorError):
        options = PipelineOptions(
            ollama_url="http://localhost:11434",
            model="test",
            context_size=4096,
            font_path=available_font_path,
            resume=False,
        )
        run_full_pipeline(leaf, options)

    # project.json 已持久化
    assert project_json_path(leaf).exists()
    # 重新加载后 errors 含翻译阶段错误记录
    reloaded = load_project(leaf)
    assert reloaded is not None
    assert any(
        "[translating] MangaTranslatorError: Ollama connection refused" in err
        for err in reloaded.errors
    ), f"未在 errors 中找到翻译错误，实际：{reloaded.errors}"


def test_run_full_pipeline_without_review_checkpoint_embeds(
    tmp_path: Path,
    available_font_path,
    monkeypatch,
):
    """review_checkpoint=False（默认）时维持原行为：翻译后继续嵌字到 embedded。"""
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    leaf = tmp_path / "no_checkpoint_manga"
    leaf.mkdir()
    _create_test_manga(leaf, count=1)

    _install_full_pipeline_mocks(monkeypatch)

    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline.runner import run_full_pipeline

    options = PipelineOptions(
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        font_path=available_font_path,
        resume=False,
    )
    project = run_full_pipeline(leaf, options)

    # 向后兼容：行为与原版一致，最终进入 embedded
    assert project.stage == "embedded"
