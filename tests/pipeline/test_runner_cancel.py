"""测试 pipeline/embed.py 的 embed_block 单块重新嵌字功能与 PipelineCancelled 取消信号。

步骤 5 补充：
- embed_block：成功路径、块不存在、块无译文、图片不存在
- run_full_pipeline 取消信号：cancel_event 设置后各阶段抛 PipelineCancelled 并持久化 stage=cancelled
"""
from __future__ import annotations

import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from manga_translator.exceptions import EmbeddingError, PipelineCancelled
from manga_translator.models.options import EmbedOptions


# === embed_block 单元测试 ===


@pytest.fixture
def project_with_translated_block(tmp_path: Path):
    """含 1 张图 1 个 reviewed 块的项目，原图已创建。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_REVIEWED,
        TextBlock,
    )
    from manga_translator.storage.project_store import save_project

    img_path = tmp_path / "page_001.jpg"
    Image.new("RGB", (200, 300), (255, 255, 255)).save(img_path, "JPEG")

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 30, 120, 90),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_REVIEWED,
    )
    img_record = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    project = Project(
        root_path=str(tmp_path),
        stage="awaiting_review",
        images=[img_record],
    )
    save_project(project, tmp_path)
    return project


def test_embed_block_success(project_with_translated_block, tmp_path: Path):
    """embed_block 成功：返回输出路径，文件存在。"""
    from manga_translator.pipeline.embed import embed_block

    mock_inpainter = MagicMock()
    mock_inpainter.fill.side_effect = lambda image, bbox: image
    mock_renderer = MagicMock()
    mock_renderer.render.side_effect = lambda image, *a, **kw: image

    result = embed_block(
        project_with_translated_block,
        block_id="blk_000_000",
        options=EmbedOptions(font_path="dummy.ttf"),
        inpainter=mock_inpainter,
        renderer=mock_renderer,
    )

    assert result.exists()
    assert result.parent == tmp_path
    mock_inpainter.fill.assert_called_once()
    mock_renderer.render.assert_called_once()


def test_embed_block_raises_when_block_missing(project_with_translated_block):
    """embed_block 块不存在抛 EmbeddingError。"""
    from manga_translator.pipeline.embed import embed_block

    with pytest.raises(EmbeddingError, match="块不存在"):
        embed_block(
            project_with_translated_block,
            block_id="blk_999_999",
            options=EmbedOptions(font_path="dummy.ttf"),
        )


def test_embed_block_raises_when_no_translation(tmp_path: Path):
    """embed_block 块无译文抛 EmbeddingError。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_EXTRACTED,
        TextBlock,
    )
    from manga_translator.pipeline.embed import embed_block

    img_path = tmp_path / "page_001.jpg"
    Image.new("RGB", (200, 300), (255, 255, 255)).save(img_path, "JPEG")
    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 30, 120, 90),
        text="こんにちは",
        translation="",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_EXTRACTED,
    )
    img_record = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    project = Project(root_path=str(tmp_path), stage="extracted", images=[img_record])

    with pytest.raises(EmbeddingError, match="无译文"):
        embed_block(project, block_id="blk_000_000", options=EmbedOptions(font_path="dummy.ttf"))


def test_embed_block_raises_when_image_missing(tmp_path: Path):
    """embed_block 原图文件被删除抛 EmbeddingError。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_REVIEWED,
        TextBlock,
    )
    from manga_translator.pipeline.embed import embed_block

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 30, 120, 90),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_REVIEWED,
    )
    img_record = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    project = Project(root_path=str(tmp_path), stage="awaiting_review", images=[img_record])
    # 不创建原图文件

    with pytest.raises(EmbeddingError, match="原图不存在"):
        embed_block(project, block_id="blk_000_000", options=EmbedOptions(font_path="dummy.ttf"))


# === run_full_pipeline 取消信号测试 ===


def test_run_full_pipeline_raises_cancelled_when_event_set_extract(tmp_path: Path):
    """cancel_event 在 extract 阶段设置后应抛 PipelineCancelled，且 stage=cancelled 持久化。

    resume=True 且预置 project.json 让 project 在 extract 异常前已加载，
    避免 runner 在 except PipelineCancelled 中访问 None.stage。
    """
    from manga_translator.models.project import Project
    from manga_translator.pipeline import runner
    from manga_translator.pipeline.utils import ProgressTracker
    from manga_translator.storage.project_store import load_project, save_project

    # 预置空 project（无 blocks），使 extract 真正被调用且 project 不为 None
    proj = Project(root_path=str(tmp_path), stage="", images=[])
    save_project(proj, tmp_path)

    cancel_event = threading.Event()
    progress = ProgressTracker()

    # mock extract 在调用前先设置 cancel_event，让循环检查点抛 PipelineCancelled
    def fake_extract(*args, **kwargs):
        cancel_event.set()
        raise PipelineCancelled("用户取消")

    with patch.object(runner, "extract", side_effect=fake_extract):
        with pytest.raises(PipelineCancelled):
            from manga_translator.models.options import PipelineOptions
            options = PipelineOptions(
                ollama_url="http://x",
                model="x",
                context_size=4096,
                font_path="dummy.ttf",
                resume=True,
            )
            runner.run_full_pipeline(
                tmp_path,
                options,
                progress=progress,
                cancel_event=cancel_event,
            )

    # 验证 project.stage 持久化为 cancelled
    proj2 = load_project(tmp_path)
    assert proj2.stage == "cancelled"


def test_run_full_pipeline_raises_cancelled_in_translate(tmp_path: Path):
    """cancel_event 在 translate 阶段设置后应抛 PipelineCancelled，stage=cancelled 持久化。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_EXTRACTED,
        TextBlock,
    )
    from manga_translator.pipeline import runner
    from manga_translator.pipeline.utils import ProgressTracker
    from manga_translator.storage.project_store import load_project, save_project

    # 预置已提取 project，使跳过 extract 直接进 translate
    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 30, 120, 90),
        text="こんにちは",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_EXTRACTED,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(tmp_path), stage="extracted", images=[img])
    save_project(proj, tmp_path)

    cancel_event = threading.Event()
    progress = ProgressTracker()

    def fake_translate(*args, **kwargs):
        cancel_event.set()
        raise PipelineCancelled("用户取消")

    with patch.object(runner, "translate", side_effect=fake_translate):
        with pytest.raises(PipelineCancelled):
            from manga_translator.models.options import PipelineOptions
            options = PipelineOptions(
                ollama_url="http://x",
                model="x",
                context_size=4096,
                font_path="dummy.ttf",
                resume=True,
            )
            runner.run_full_pipeline(
                tmp_path,
                options,
                progress=progress,
                cancel_event=cancel_event,
            )

    proj2 = load_project(tmp_path)
    assert proj2.stage == "cancelled"


def test_run_full_pipeline_raises_cancelled_in_embed(tmp_path: Path):
    """cancel_event 在 embed 阶段设置后应抛 PipelineCancelled，stage=cancelled 持久化。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_TRANSLATED,
        TextBlock,
    )
    from manga_translator.pipeline import runner
    from manga_translator.pipeline.utils import ProgressTracker
    from manga_translator.storage.project_store import load_project, save_project

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 30, 120, 90),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(tmp_path), stage="translated", images=[img])
    save_project(proj, tmp_path)

    cancel_event = threading.Event()
    progress = ProgressTracker()

    def fake_embed(*args, **kwargs):
        cancel_event.set()
        raise PipelineCancelled("用户取消")

    with patch.object(runner, "embed", side_effect=fake_embed):
        with pytest.raises(PipelineCancelled):
            from manga_translator.models.options import PipelineOptions
            options = PipelineOptions(
                ollama_url="http://x",
                model="x",
                context_size=4096,
                font_path="dummy.ttf",
                resume=True,
            )
            runner.run_full_pipeline(
                tmp_path,
                options,
                progress=progress,
                cancel_event=cancel_event,
            )

    proj2 = load_project(tmp_path)
    assert proj2.stage == "cancelled"


def test_run_full_pipeline_extract_checkpoint_returns_awaiting(tmp_path: Path):
    """extract_checkpoint=True 时 extract 完成后返回 stage=awaiting_extract_review。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_EXTRACTED,
        TextBlock,
    )
    from manga_translator.pipeline import runner
    from manga_translator.storage.project_store import save_project

    # 用真实 Project 对象（含 1 个 block）作为 extract 的返回值，
    # 避免 MagicMock 不可 JSON 序列化导致 save_project 失败
    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(10, 20, 110, 80),
        text="こんにちは",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_EXTRACTED,
    )
    img_record = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    fake_proj = Project(
        root_path=str(tmp_path),
        stage="extracted",
        images=[img_record],
    )

    with patch.object(runner, "extract", return_value=fake_proj):
        from manga_translator.models.options import PipelineOptions
        from manga_translator.models.stage import STAGE_KEY_EXTRACT
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=False,
            pause_after={STAGE_KEY_EXTRACT: True},
        )
        result = runner.run_full_pipeline(tmp_path, options)

    assert result.stage == "awaiting_extract_review"


def test_run_full_pipeline_review_checkpoint_returns_awaiting_review(tmp_path: Path):
    """review_checkpoint=True 时翻译完成后返回 stage=awaiting_review。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_TRANSLATED,
        TextBlock,
    )
    from manga_translator.pipeline import runner
    from manga_translator.storage.project_store import save_project

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 30, 120, 90),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(tmp_path), stage="extracted", images=[img])
    save_project(proj, tmp_path)

    with patch.object(runner, "translate", return_value=proj):
        from manga_translator.models.options import PipelineOptions
        from manga_translator.models.stage import STAGE_KEY_TRANSLATE
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            pause_after={STAGE_KEY_TRANSLATE: True},
        )
        result = runner.run_full_pipeline(tmp_path, options)

    assert result.stage == "awaiting_review"


def test_run_full_pipeline_embed_checkpoint_returns_awaiting_embed_review(tmp_path: Path):
    """embed_checkpoint=True 时嵌字完成后返回 stage=awaiting_embed_review。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_EMBEDDED,
        TextBlock,
    )
    from manga_translator.pipeline import runner
    from manga_translator.storage.project_store import save_project

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 30, 120, 90),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_EMBEDDED,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(tmp_path), stage="translated", images=[img])
    save_project(proj, tmp_path)

    with patch.object(runner, "embed", return_value=proj):
        from manga_translator.models.options import PipelineOptions
        from manga_translator.models.stage import STAGE_KEY_EMBED
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            pause_after={STAGE_KEY_EMBED: True},
        )
        result = runner.run_full_pipeline(tmp_path, options)

    assert result.stage == "awaiting_embed_review"
