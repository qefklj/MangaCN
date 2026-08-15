"""V1.1 端到端集成测试：完整流程跳过翻译 / 批量失败隔离 / 自定义导出命名。

覆盖 spec v1.1-folder-and-pipeline-modularization 的 Task 34：
- SubTask 34.1: 完整流程跳过翻译（extract → embed，使用原文作为译文）
- SubTask 34.2: 批量处理 3 个项目，1 个失败不阻塞其他
- SubTask 34.3: 自定义导出命名前后缀生效

测试策略：
    - SubTask 34.1：直接调用 run_full_pipeline，mock detector/ocr 让提取成功，
      设置 stage_switches['translate'].enabled=False 跳过翻译，断言 translation
      保留为空、嵌字阶段跳过空翻译块（images_with_blocks 为空时直接 stage=embedded）
    - SubTask 34.2：构造 BatchTaskManager + 3 个 leaf，mock run_full_pipeline
      让 ch2 抛 MangaTranslatorError，轮询 get_batch_status 直到终态，断言
      ch1/ch3 done、ch2 failed
    - SubTask 34.3：在已嵌字项目基础上调用 export_dir 生成导出路径，复制
      _cn 嵌字图到 export_dir，断言导出目录名含前后缀且文件存在
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image, ImageDraw

from manga_translator.config import AppConfig
from manga_translator.core.detector import Detector, TextRegion
from manga_translator.core.manga_ocr import OCR
from manga_translator.core.translator import OllamaTranslator
from manga_translator.exceptions import MangaTranslatorError
from manga_translator.models.project import ImageRecord, Project
from manga_translator.models.stage import (
    STAGE_KEY_EMBED,
    STAGE_KEY_EXTRACT,
    STAGE_KEY_TRANSLATE,
    StageSwitch,
)
from manga_translator.models.text_block import (
    ORIENTATION_HORIZONTAL,
    STATUS_EXTRACTED,
    STAGE_EMBEDDED,
    TextBlock,
)
from manga_translator.storage.project_store import (
    export_dir,
    save_project,
)


# ---- 共享辅助函数 ----


def _create_test_manga(folder: Path, count: int = 1) -> None:
    """创建测试漫画图：白底 + 黑色矩形（模拟文字区域）。"""
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(count):
        img = Image.new("RGB", (300, 400), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.rectangle([80, 100, 220, 140], fill=(0, 0, 0))
        img.save(folder / f"page_{i+1:03d}.jpg", "JPEG")


def _install_full_pipeline_mocks(monkeypatch: pytest.MonkeyPatch) -> None:
    """mock Detector/OCR/OllamaTranslator 全部成功路径。

    与 tests/integration/test_full_pipeline.py 中的同名函数保持一致，
    确保跨测试 mock 模式统一。
    """
    monkeypatch.setattr(
        Detector,
        "detect",
        lambda self, img: [
            TextRegion(bbox=(80, 100, 220, 140), orientation=ORIENTATION_HORIZONTAL)
        ],
    )
    monkeypatch.setattr(OCR, "recognize", lambda self, img, mask=None, dilate=0: "こんにちは")
    monkeypatch.setattr(OllamaTranslator, "health_check", lambda self: True)
    monkeypatch.setattr(
        OllamaTranslator,
        "translate_batch",
        lambda self, chunk, previous_summary="": {b.id: "你好" for b in chunk.blocks},
    )
    monkeypatch.setattr(OllamaTranslator, "summarize", lambda self, c, t: "摘要")


# === SubTask 34.1: 完整流程跳过翻译（extract → embed，使用原文作为译文）===


def test_e2e_skip_translate_with_stage_switches(
    tmp_path: Path, available_font_path, monkeypatch: pytest.MonkeyPatch
):
    """跳过翻译场景：stage_switches['translate'].enabled=False，translation 保留为空。

    验证：
    1. extract 阶段正常执行，blocks 含 OCR 文字但 translation=None
    2. translate 阶段被跳过，translation 仍为 None
    3. embed 阶段被调用：因 blocks.status=extracted（非 translated），
       images_with_blocks 为空，embed 直接 stage=embedded 跳过实际嵌字
    4. project.stage == STAGE_EMBEDDED
    """
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    leaf = tmp_path / "ch1"
    _create_test_manga(leaf, count=1)

    # mock 提取阶段成功路径
    monkeypatch.setattr(
        Detector,
        "detect",
        lambda self, img: [
            TextRegion(bbox=(80, 100, 220, 140), orientation=ORIENTATION_HORIZONTAL)
        ],
    )
    monkeypatch.setattr(OCR, "recognize", lambda self, img, mask=None, dilate=0: "こんにちは")
    # mock OllamaTranslator.health_check 跳过实际连接；translate_batch 不应被调用
    monkeypatch.setattr(OllamaTranslator, "health_check", lambda self: True)
    monkeypatch.setattr(OllamaTranslator, "summarize", lambda self, c, t: "摘要")

    # 用 MagicMock 替换 translate_batch，断言其未被调用
    mock_translate_batch = MagicMock(
        side_effect=lambda self, chunk, previous_summary="": {b.id: "你好" for b in chunk.blocks}
    )
    monkeypatch.setattr(OllamaTranslator, "translate_batch", mock_translate_batch)

    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline.runner import run_full_pipeline

    options = PipelineOptions(
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        font_path=available_font_path,
        resume=False,
        stage_switches={
            STAGE_KEY_EXTRACT: StageSwitch(enabled=True),
            # 关键：禁用翻译阶段，translation 保留为空
            STAGE_KEY_TRANSLATE: StageSwitch(enabled=False),
            STAGE_KEY_EMBED: StageSwitch(enabled=True),
        },
    )
    project = run_full_pipeline(leaf, options)

    # 1. translate_batch 不应被调用（翻译阶段被跳过）
    mock_translate_batch.assert_not_called()

    # 2. block.translation 应为 None 或空（跳过翻译时不自动填充原文）
    blocks = project.all_blocks()
    assert len(blocks) == 1
    block = blocks[0]
    assert block.translation is None or block.translation == ""
    # OCR 文字应保留
    assert block.text == "こんにちは"

    # 3. project.stage 应为 embedded（embed 阶段被调用但因无 translated 块直接跳过）
    assert project.stage == STAGE_EMBEDDED


# === SubTask 34.2: 批量处理 3 个项目，1 个失败不阻塞其他 ===


def test_e2e_batch_processing_isolates_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """批量 3 个项目，ch2 失败，ch1/ch3 成功完成。

    验证：
    1. BatchTaskManager.start_batch 接受 3 个 leaf_paths
    2. 轮询 get_batch_status 直到 done+failed == total
    3. ch1/ch3 status == 'done'，ch2 status == 'failed'
    4. total=3, done=2, failed=1
    """
    from manga_translator.web.tasks import BatchTaskManager, TaskManager

    # 创建 3 个叶子文件夹
    for name in ("ch1", "ch2", "ch3"):
        _create_test_manga(tmp_path / name, count=1)

    leaf_paths = [str(tmp_path / name) for name in ("ch1", "ch2", "ch3")]

    # mock run_full_pipeline：ch2 抛 MangaTranslatorError，其他正常返回
    def fake_run(leaf, options, **kwargs):
        if "ch2" in str(leaf):
            raise MangaTranslatorError("ch2 模拟失败")
        return MagicMock()

    monkeypatch.setattr(
        "manga_translator.web.tasks.resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )
    monkeypatch.setattr(
        "manga_translator.web.task_manager.run_full_pipeline",
        fake_run,
    )

    task_manager = TaskManager(max_workers=2)
    batch_manager = BatchTaskManager(task_manager, max_workers=2)
    try:
        batch_id = batch_manager.start_batch(
            leaf_paths=leaf_paths,
            pipeline_config={
                "ollama_url": "http://localhost:11434",
                "model": "test",
                "context_size": 4096,
                "font_path": None,
            },
        )

        # 轮询 batch 状态直到终态（done + failed == total）
        deadline = time.time() + 10.0
        status = None
        while time.time() < deadline:
            status = batch_manager.get_batch_status(batch_id)
            if status is None:
                break
            if status.done + status.failed >= status.total:
                break
            time.sleep(0.05)
    finally:
        task_manager.shutdown()
        batch_manager.shutdown()

    # 断言批量结果
    assert status is not None
    assert status.total == 3
    assert status.done == 2
    assert status.failed == 1

    # 各 leaf 子状态正确
    ch1_status = status.leaf_statuses[str(tmp_path / "ch1")]
    ch2_status = status.leaf_statuses[str(tmp_path / "ch2")]
    ch3_status = status.leaf_statuses[str(tmp_path / "ch3")]
    assert ch1_status.status == "done"
    assert ch2_status.status == "failed"
    assert "MangaTranslatorError" in (ch2_status.error or "")
    assert ch3_status.status == "done"


# === SubTask 34.3: 自定义导出命名前后缀生效 ===


def test_e2e_custom_export_naming(
    tmp_path: Path, available_font_path, monkeypatch: pytest.MonkeyPatch
):
    """自定义导出命名：前缀+原名+后缀，生成在同级目录。

    验证：
    1. 传入自定义前后缀的 AppConfig，run_full_pipeline 内部 embed
       按命名规则将嵌字图直接输出到导出目录
    2. export_dir(leaf_path, cfg) 返回 test_root / "汉化_ch1_v2"
    3. 导出目录中文件存在且可打开，文件名保持原名
    """
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    leaf = tmp_path / "ch1"
    _create_test_manga(leaf, count=1)
    _install_full_pipeline_mocks(monkeypatch)

    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline.runner import run_full_pipeline

    cfg = AppConfig(
        export_prefix="汉化_",
        export_suffix="_v2",
    )
    options = PipelineOptions(
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        font_path=available_font_path,
        resume=False,
    )
    project = run_full_pipeline(leaf, options, config=cfg)
    assert project.stage == STAGE_EMBEDDED

    # 计算导出目录路径
    expected_export_path = tmp_path / "汉化_ch1_v2"
    actual_export_path = export_dir(leaf, cfg)
    assert actual_export_path == expected_export_path

    # 断言导出目录中文件存在且可打开，文件名保持原名
    exported_files = list(actual_export_path.iterdir())
    assert len(exported_files) == 1
    export_file = actual_export_path / "page_001.jpg"
    assert export_file.is_file()
    with Image.open(export_file) as img:
        # 输出图尺寸应与原图一致
        assert img.size == (300, 400)


def test_e2e_export_to_sibling_folder_keeps_original_name(
    tmp_path: Path, available_font_path, monkeypatch: pytest.MonkeyPatch
):
    """V1.16.1 导出模式：嵌字结果保存到原项目同层级新建文件夹，文件名保持原名。

    验证嵌字输出文件命名规则：
    - 导出文件夹名 = 前缀 + 原名 + 后缀 = "ch1 [klj机翻]"
    - 导出文件名保持原名 page_001.jpg（不加 _cn）
    - 路径：tmp_path / "ch1 [klj机翻]" / "page_001.jpg"
    """
    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    leaf = tmp_path / "ch1"
    _create_test_manga(leaf, count=1)
    _install_full_pipeline_mocks(monkeypatch)

    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline.runner import run_full_pipeline

    # 传入默认 AppConfig（export_suffix=" [klj机翻]"），让 embed 按命名规则导出
    options = PipelineOptions(
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        font_path=available_font_path,
        resume=False,
    )
    project = run_full_pipeline(leaf, options, config=AppConfig())
    assert project.stage == STAGE_EMBEDDED

    # 导出模式：嵌字结果保存到同层级新建文件夹，文件名保持原名
    export_file = tmp_path / "ch1 [klj机翻]" / "page_001.jpg"
    assert export_file.is_file(), f"导出文件 {export_file} 应存在"
    img = Image.open(export_file)
    assert img.size == (300, 400)
