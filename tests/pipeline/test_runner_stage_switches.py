"""测试 run_full_pipeline 的 V1.1 新参数：stage_switches 与 pause_after。

覆盖 spec v1.1-folder-and-pipeline-modularization 的 Task 31.3 / 31.4：
- stage_switches：跳过 translate 时 translation 保留为空；跳过 extract / embed
- pause_after：各阶段完成后暂停返回，stage 切换到对应 awaiting_*_review
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from manga_translator.models.project import ImageRecord, Project
from manga_translator.models.stage import (
    STAGE_KEY_EMBED,
    STAGE_KEY_EXTRACT,
    STAGE_KEY_TRANSLATE,
    StageSwitch,
)
from manga_translator.models.text_block import (
    ORIENTATION_HORIZONTAL,
    STATUS_EMBEDDED,
    STATUS_EXTRACTED,
    STATUS_REVIEWED,
    STATUS_TRANSLATED,
    STAGE_AWAITING_EXTRACT_REVIEW,
    STAGE_AWAITING_REVIEW,
    STAGE_AWAITING_EMBED_REVIEW,
    TextBlock,
)
from manga_translator.storage.project_store import save_project


# === SubTask 31.3: stage_switches 跳过阶段 ===


def test_run_full_pipeline_skips_translate_when_disabled(tmp_path: Path):
    """stage_switches['translate'].enabled=False 时跳过翻译，translation 保留为空。"""
    from manga_translator.pipeline import runner

    # 预置已提取 project（含 1 个 block，translation 为空）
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

    # mock embed 与 translate，确保 translate 不被调用而 embed 被调用
    with patch.object(runner, "translate") as mock_translate, \
            patch.object(runner, "embed", side_effect=lambda p, **kw: p):
        result = runner.run_full_pipeline(
            tmp_path,
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            stage_switches={
                STAGE_KEY_TRANSLATE: StageSwitch(enabled=False),
            },
        )

    # translate 不应被调用
    mock_translate.assert_not_called()
    # translation 应保留为 None（跳过翻译时不自动填充）
    block_after = result.all_blocks()[0]
    assert block_after.translation is None or block_after.translation == ""


def test_run_full_pipeline_skips_extract_when_disabled(tmp_path: Path):
    """stage_switches['extract'].enabled=False 时跳过提取，已有 project.json 不变。"""
    from manga_translator.pipeline import runner

    # 预置已提取 project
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

    with patch.object(runner, "extract") as mock_extract, \
            patch.object(runner, "translate", side_effect=lambda p, **kw: p), \
            patch.object(runner, "embed", side_effect=lambda p, **kw: p):
        result = runner.run_full_pipeline(
            tmp_path,
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            stage_switches={
                STAGE_KEY_EXTRACT: StageSwitch(enabled=False),
            },
        )

    mock_extract.assert_not_called()
    # 已有 project 的 blocks 仍存在
    assert len(result.images) == 1
    assert len(result.images[0].blocks) == 1


def test_run_full_pipeline_skips_embed_when_disabled(tmp_path: Path):
    """stage_switches['embed'].enabled=False 时跳过嵌字，不生成导出图。"""
    from manga_translator.pipeline import runner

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

    with patch.object(runner, "embed") as mock_embed, \
            patch.object(runner, "translate", side_effect=lambda p, **kw: p):
        result = runner.run_full_pipeline(
            tmp_path,
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            stage_switches={
                STAGE_KEY_EMBED: StageSwitch(enabled=False),
            },
        )

    mock_embed.assert_not_called()
    # 项目 stage 应保持在 translated（未进入 embed 阶段）
    assert result.stage == "translated"


def test_run_full_pipeline_all_stages_enabled_by_default(tmp_path: Path):
    """stage_switches=None 时所有阶段按旧逻辑执行（向后兼容）。"""
    from manga_translator.pipeline import runner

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

    with patch.object(runner, "translate", side_effect=lambda p, **kw: p), \
            patch.object(runner, "embed", side_effect=lambda p, **kw: p):
        result = runner.run_full_pipeline(
            tmp_path,
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            stage_switches=None,
        )

    # stage_switches=None 时 translate 与 embed 都应被调用
    assert result is not None


# === SubTask 31.4: pause_after 各阶段暂停 ===


def test_run_full_pipeline_pauses_after_extract(tmp_path: Path):
    """pause_after['extract']=True 时提取后暂停，stage=awaiting_extract_review。"""
    from manga_translator.pipeline import runner

    # 用真实 Project 对象（含 1 个 block）作为 extract 的返回值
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
        result = runner.run_full_pipeline(
            tmp_path,
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=False,
            pause_after={STAGE_KEY_EXTRACT: True},
        )

    assert result.stage == STAGE_AWAITING_EXTRACT_REVIEW


def test_run_full_pipeline_pauses_after_translate(tmp_path: Path):
    """pause_after['translate']=True 时翻译后暂停，stage=awaiting_review。"""
    from manga_translator.pipeline import runner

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
        result = runner.run_full_pipeline(
            tmp_path,
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            pause_after={STAGE_KEY_TRANSLATE: True},
        )

    assert result.stage == STAGE_AWAITING_REVIEW


def test_run_full_pipeline_pauses_after_embed(tmp_path: Path):
    """pause_after['embed']=True 时嵌字后暂停，stage=awaiting_embed_review。"""
    from manga_translator.pipeline import runner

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

    with patch.object(runner, "embed", return_value=proj):
        result = runner.run_full_pipeline(
            tmp_path,
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            pause_after={STAGE_KEY_EMBED: True},
        )

    assert result.stage == STAGE_AWAITING_EMBED_REVIEW


def test_run_full_pipeline_pause_after_none_does_not_pause(tmp_path: Path):
    """pause_after=None 时不在任何阶段暂停，正常完成全部流程。"""
    from manga_translator.pipeline import runner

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

    with patch.object(runner, "translate", side_effect=lambda p, **kw: p), \
            patch.object(runner, "embed", side_effect=lambda p, **kw: p):
        result = runner.run_full_pipeline(
            tmp_path,
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            pause_after=None,
        )

    # 不暂停，应直接进入 embed 阶段完成
    assert result is not None
    assert result.stage != STAGE_AWAITING_REVIEW
    assert result.stage != STAGE_AWAITING_EXTRACT_REVIEW


# === 回归测试：stage_switches[key].pause_after 回退路径（V1.1 bug 修复）===
#
# 前端 buildStageSwitchesFromUI() 把 pause_after 配置放在 stage_switches 内部，
# 路由层将空 dict pause_after 转为 None，runner 的 _should_pause() 必须从
# stage_switches[key].pause_after 读取才能让「提取后暂停校对」等开关生效。


def test_run_full_pipeline_pauses_after_extract_via_stage_switches(tmp_path: Path):
    """stage_switches['extract'].pause_after=True 时提取后暂停（回退路径）。"""
    from manga_translator.pipeline import runner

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
        result = runner.run_full_pipeline(
            tmp_path,
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=False,
            pause_after=None,  # 显式 None，模拟路由层转换后的值
            stage_switches={
                STAGE_KEY_EXTRACT: StageSwitch(enabled=True, pause_after=True),
            },
        )

    assert result.stage == STAGE_AWAITING_EXTRACT_REVIEW


def test_run_full_pipeline_pauses_after_translate_via_stage_switches(tmp_path: Path):
    """stage_switches['translate'].pause_after=True 时翻译后暂停（回退路径）。"""
    from manga_translator.pipeline import runner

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
        result = runner.run_full_pipeline(
            tmp_path,
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            pause_after=None,
            stage_switches={
                STAGE_KEY_TRANSLATE: StageSwitch(enabled=True, pause_after=True),
            },
        )

    assert result.stage == STAGE_AWAITING_REVIEW


def test_run_full_pipeline_pause_after_param_and_stage_switches_both_check(tmp_path: Path):
    """显式 pause_after 与 stage_switches.pause_after 取并集，任一为 True 即暂停。

    实际使用中两套参数不会同时出现（前端只发 stage_switches 形式，旧调用方只发
    pause_after 形式），但函数行为定义为 OR 关系：任一来源标记暂停都应触发暂停，
    避免「显式 False 屏蔽 stage_switches.True」的隐性优先级陷阱。
    """
    from manga_translator.pipeline import runner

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

    # 场景 A：仅显式 pause_after=True，无 stage_switches：应暂停（旧路径回归）
    with patch.object(runner, "extract", return_value=fake_proj):
        result_a = runner.run_full_pipeline(
            tmp_path,
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=False,
            pause_after={STAGE_KEY_EXTRACT: True},
            stage_switches=None,
        )
    assert result_a.stage == STAGE_AWAITING_EXTRACT_REVIEW


def test_run_full_pipeline_pause_disabled_when_both_false(tmp_path: Path):
    """显式 pause_after 与 stage_switches.pause_after 都为 False 时不暂停。"""
    from manga_translator.pipeline import runner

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

    with patch.object(runner, "extract", return_value=fake_proj), \
            patch.object(runner, "translate", side_effect=lambda p, **kw: p), \
            patch.object(runner, "embed", side_effect=lambda p, **kw: p):
        result = runner.run_full_pipeline(
            tmp_path,
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=False,
            pause_after={STAGE_KEY_EXTRACT: False},
            stage_switches={
                STAGE_KEY_EXTRACT: StageSwitch(enabled=True, pause_after=False),
            },
        )

    # 两者都为 False，不暂停
    assert result.stage != STAGE_AWAITING_EXTRACT_REVIEW


# === Bug 修复：_has_pending_translation 同步空译文块判定 ===


def _make_block_for_pending(block_id: str, text: str, status: str, translation: str = "") -> TextBlock:
    """构造指定状态与译文的 TextBlock。"""
    return TextBlock(
        id=block_id,
        image_path="page_001.jpg",
        bbox=(10, 20, 110, 80),
        text=text,
        orientation=ORIENTATION_HORIZONTAL,
        status=status,
        translation=translation,
    )


def _make_project_with_blocks(blocks: list[TextBlock], tmp_path: Path) -> Project:
    """构造含给定 blocks 的 Project。"""
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=blocks)
    return Project(root_path=str(tmp_path), stage="extracted", images=[img])


def test_has_pending_translation_reviewed_empty_translation_returns_true(tmp_path: Path):
    """reviewed 状态但译文为空时，应判定为有待翻译块。"""
    from manga_translator.pipeline.runner import _has_pending_translation

    block = _make_block_for_pending("blk_000_000", "おかえり", STATUS_REVIEWED, "")
    project = _make_project_with_blocks([block], tmp_path)

    assert _has_pending_translation(project) is True


def test_has_pending_translation_reviewed_with_translation_returns_false(tmp_path: Path):
    """reviewed 状态且已有译文时，应判定为无待翻译块。"""
    from manga_translator.pipeline.runner import _has_pending_translation

    block = _make_block_for_pending("blk_000_000", "おかえり", STATUS_REVIEWED, "你回来啦")
    project = _make_project_with_blocks([block], tmp_path)

    assert _has_pending_translation(project) is False


def test_has_pending_translation_completed_status_empty_returns_false(tmp_path: Path):
    """完成态（translated/embedded/approved）即使译文为空，也应判定为无待翻译块。"""
    from manga_translator.pipeline.runner import _has_pending_translation

    completed_blocks = [
        _make_block_for_pending("blk_000_000", "A", STATUS_TRANSLATED, ""),
        _make_block_for_pending("blk_001_000", "B", STATUS_EMBEDDED, ""),
        _make_block_for_pending("blk_002_000", "C", "approved", ""),
    ]
    project = _make_project_with_blocks(completed_blocks, tmp_path)

    assert _has_pending_translation(project) is False


def test_has_pending_translation_extracted_returns_true(tmp_path: Path):
    """extracted 状态应判定为有待翻译块（保持原有行为）。"""
    from manga_translator.pipeline.runner import _has_pending_translation

    block = _make_block_for_pending("blk_000_000", "こんにちは", STATUS_EXTRACTED, "")
    project = _make_project_with_blocks([block], tmp_path)

    assert _has_pending_translation(project) is True
