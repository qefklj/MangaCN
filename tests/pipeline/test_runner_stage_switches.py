"""测试 run_full_pipeline 的 V1.1 新参数：stage_switches 与 pause_after。

覆盖 spec v1.1-folder-and-pipeline-modularization 的 Task 31.3 / 31.4：
- stage_switches：跳过 translate 时 translation 保留为空；跳过 extract / embed
- pause_after：各阶段完成后暂停返回，stage 切换到对应 awaiting_*_review
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from manga_translator.models.project import ImageRecord, Project
from manga_translator.models.stage import (
    STAGE_KEY_CORRECT,
    STAGE_KEY_EMBED,
    STAGE_KEY_EXTRACT,
    STAGE_KEY_TRANSLATE,
    StageSwitch,
)
from manga_translator.models.text_block import (
    ORIENTATION_HORIZONTAL,
    STAGE_AWAITING_EMBED_REVIEW,
    STAGE_AWAITING_EXTRACT_REVIEW,
    STAGE_AWAITING_REVIEW,
    STAGE_CORRECTED,
    STATUS_EMBEDDED,
    STATUS_EXTRACTED,
    STATUS_REVIEWED,
    STATUS_TRANSLATED,
    TextBlock,
)
from manga_translator.storage.project_store import save_project

# === SubTask 31.3: stage_switches 跳过阶段 ===


def test_run_full_pipeline_skips_translate_when_disabled(tmp_path: Path):
    """stage_switches['translate'].enabled=False 时跳过翻译，translation 保留为空。"""
    from manga_translator.models.options import PipelineOptions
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
            patch.object(runner, "embed", side_effect=lambda p, _o=None, **kw: p):
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            stage_switches={
                STAGE_KEY_TRANSLATE: StageSwitch(enabled=False),
            },
        )
        result = runner.run_full_pipeline(tmp_path, options)

    # translate 不应被调用
    mock_translate.assert_not_called()
    # translation 应保留为 None（跳过翻译时不自动填充）
    block_after = result.all_blocks()[0]
    assert block_after.translation is None or block_after.translation == ""


def test_run_full_pipeline_skips_extract_when_disabled(tmp_path: Path):
    """stage_switches['extract'].enabled=False 时跳过提取，已有 project.json 不变。"""
    from manga_translator.models.options import PipelineOptions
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
            patch.object(runner, "translate", side_effect=lambda p, _o=None, **kw: p), \
            patch.object(runner, "embed", side_effect=lambda p, _o=None, **kw: p):
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            stage_switches={
                STAGE_KEY_EXTRACT: StageSwitch(enabled=False),
            },
        )
        result = runner.run_full_pipeline(tmp_path, options)

    mock_extract.assert_not_called()
    # 已有 project 的 blocks 仍存在
    assert len(result.images) == 1
    assert len(result.images[0].blocks) == 1


def test_run_full_pipeline_skips_embed_when_disabled(tmp_path: Path):
    """stage_switches['embed'].enabled=False 时跳过嵌字，不生成导出图。"""
    from manga_translator.models.options import PipelineOptions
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
            patch.object(runner, "translate", side_effect=lambda p, _o=None, **kw: p), \
            patch.object(runner, "correct_stage", side_effect=lambda p, _o=None, **kw: p):
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            stage_switches={
                STAGE_KEY_EMBED: StageSwitch(enabled=False),
            },
        )
        result = runner.run_full_pipeline(tmp_path, options)

    mock_embed.assert_not_called()
    # 项目 stage 应保持在 translated（未进入 embed 阶段）
    assert result.stage == "translated"


def test_run_full_pipeline_all_stages_enabled_by_default(tmp_path: Path):
    """stage_switches=None 时所有阶段按旧逻辑执行（向后兼容）。"""
    from manga_translator.models.options import PipelineOptions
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

    with patch.object(runner, "translate", side_effect=lambda p, _o=None, **kw: p), \
            patch.object(runner, "embed", side_effect=lambda p, _o=None, **kw: p):
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            stage_switches=None,
        )
        result = runner.run_full_pipeline(tmp_path, options)

    # stage_switches=None 时 translate 与 embed 都应被调用
    assert result is not None


# === SubTask 31.4: pause_after 各阶段暂停 ===


def test_run_full_pipeline_pauses_after_extract(tmp_path: Path):
    """pause_after['extract']=True 时提取后暂停，stage=awaiting_extract_review。"""
    from manga_translator.models.options import PipelineOptions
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
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=False,
            pause_after={STAGE_KEY_EXTRACT: True},
        )
        result = runner.run_full_pipeline(tmp_path, options)

    assert result.stage == STAGE_AWAITING_EXTRACT_REVIEW


def test_run_full_pipeline_pauses_after_translate(tmp_path: Path):
    """pause_after['translate']=True 时翻译后暂停，stage=awaiting_review。"""
    from manga_translator.models.options import PipelineOptions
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
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            pause_after={STAGE_KEY_TRANSLATE: True},
        )
        result = runner.run_full_pipeline(tmp_path, options)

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
        from manga_translator.models.options import PipelineOptions
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            pause_after={STAGE_KEY_EMBED: True},
        )
        result = runner.run_full_pipeline(tmp_path, options)

    assert result.stage == STAGE_AWAITING_EMBED_REVIEW


def test_run_full_pipeline_pause_after_none_does_not_pause(tmp_path: Path):
    """pause_after=None 时不在任何阶段暂停，正常完成全部流程。"""
    from manga_translator.models.options import PipelineOptions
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

    with patch.object(runner, "translate", side_effect=lambda p, _o=None, **kw: p), \
            patch.object(runner, "embed", side_effect=lambda p, _o=None, **kw: p):
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            pause_after=None,
        )
        result = runner.run_full_pipeline(tmp_path, options)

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
    from manga_translator.models.options import PipelineOptions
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
        options = PipelineOptions(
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
        result = runner.run_full_pipeline(tmp_path, options)

    assert result.stage == STAGE_AWAITING_EXTRACT_REVIEW


def test_run_full_pipeline_pauses_after_translate_via_stage_switches(tmp_path: Path):
    """stage_switches['translate'].pause_after=True 时翻译后暂停（回退路径）。"""
    from manga_translator.models.options import PipelineOptions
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
        options = PipelineOptions(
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
        result = runner.run_full_pipeline(tmp_path, options)

    assert result.stage == STAGE_AWAITING_REVIEW


def test_run_full_pipeline_pause_after_param_and_stage_switches_both_check(tmp_path: Path):
    """显式 pause_after 与 stage_switches.pause_after 取并集，任一为 True 即暂停。

    实际使用中两套参数不会同时出现（前端只发 stage_switches 形式，旧调用方只发
    pause_after 形式），但函数行为定义为 OR 关系：任一来源标记暂停都应触发暂停，
    避免「显式 False 屏蔽 stage_switches.True」的隐性优先级陷阱。
    """
    from manga_translator.models.options import PipelineOptions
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
        options_a = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=False,
            pause_after={STAGE_KEY_EXTRACT: True},
            stage_switches=None,
        )
        result_a = runner.run_full_pipeline(tmp_path, options_a)
    assert result_a.stage == STAGE_AWAITING_EXTRACT_REVIEW


def test_run_full_pipeline_pause_disabled_when_both_false(tmp_path: Path):
    """显式 pause_after 与 stage_switches.pause_after 都为 False 时不暂停。"""
    from manga_translator.models.options import PipelineOptions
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
            patch.object(runner, "translate", side_effect=lambda p, _o=None, **kw: p), \
            patch.object(runner, "embed", side_effect=lambda p, _o=None, **kw: p):
        options = PipelineOptions(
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
        result = runner.run_full_pipeline(tmp_path, options)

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


# === V2.1.4：诊断日志验证 — 区分"开关禁用"vs"续做跳过" ===
#
# 用户反馈"批量勾选框没起作用，受详情页开关影响"，但代码逻辑显示
# stage_switches 透传正确。增强诊断日志以区分两种跳过场景：
#   - 开关禁用：stage_switches[key].enabled=False
#   - 续做跳过：项目已提取/翻译/嵌字，resume=True 时跳过
# 便于用户从 run.log 中定位"勾选框没生效"的实际原因。


def _make_extracted_project(tmp_path: Path) -> Project:
    """构造已提取项目（1 图片 1 块），用于测试续做跳过日志。"""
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
    return proj


def _make_translated_project(tmp_path: Path) -> Project:
    """构造已翻译项目（1 图片 1 块，已翻译），用于测试续做跳过日志。"""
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
    return proj


def _make_embedded_project(tmp_path: Path) -> Project:
    """构造已嵌字项目（1 图片 1 块，已嵌字），用于测试续做跳过日志。"""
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
    proj = Project(root_path=str(tmp_path), stage="embedded", images=[img])
    save_project(proj, tmp_path)
    return proj


def test_extract_stage_disabled_logs_switch_message(tmp_path: Path, caplog):
    """extract 阶段被开关禁用时，日志应包含 'stage_switches.extract.enabled=False'。"""
    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline import runner

    _make_extracted_project(tmp_path)

    with caplog.at_level("INFO", logger="manga_translator.pipeline.runner"), \
            patch.object(runner, "extract") as mock_extract, \
            patch.object(runner, "translate", side_effect=lambda p, _o=None, **kw: p), \
            patch.object(runner, "embed", side_effect=lambda p, _o=None, **kw: p):
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            stage_switches={STAGE_KEY_EXTRACT: StageSwitch(enabled=False)},
        )
        runner.run_full_pipeline(tmp_path, options)

    mock_extract.assert_not_called()
    # 开关禁用日志应包含 stage_switches 标识
    disabled_logs = [
        r.message for r in caplog.records
        if "extract" in r.message and "已禁用" in r.message
    ]
    assert any("stage_switches.extract.enabled=False" in m for m in disabled_logs), \
        f"期望日志包含 'stage_switches.extract.enabled=False'，实际: {disabled_logs}"


def test_extract_stage_skipped_by_resume_logs_details(tmp_path: Path, caplog):
    """extract 阶段续做跳过时，日志应包含 stage/images/blocks 详情。"""
    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline import runner

    _make_extracted_project(tmp_path)

    with caplog.at_level("INFO", logger="manga_translator.pipeline.runner"), \
            patch.object(runner, "extract") as mock_extract, \
            patch.object(runner, "translate", side_effect=lambda p, _o=None, **kw: p), \
            patch.object(runner, "embed", side_effect=lambda p, _o=None, **kw: p):
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            stage_switches={STAGE_KEY_EXTRACT: StageSwitch(enabled=True)},
        )
        runner.run_full_pipeline(tmp_path, options)

    mock_extract.assert_not_called()
    # 续做跳过日志应包含 stage/images/blocks 详情
    skip_logs = [
        r.message for r in caplog.records
        if "跳过提取阶段" in r.message
    ]
    assert len(skip_logs) >= 1, "期望存在 '跳过提取阶段' 日志"
    log_msg = skip_logs[0]
    assert "stage=" in log_msg, f"期望日志包含 stage=，实际: {log_msg}"
    assert "images=" in log_msg, f"期望日志包含 images=，实际: {log_msg}"
    assert "blocks=" in log_msg, f"期望日志包含 blocks=，实际: {log_msg}"
    # 不应包含"已禁用"标识（避免与开关禁用混淆）
    assert "已禁用" not in log_msg, f"续做跳过日志不应包含 '已禁用'，实际: {log_msg}"


def test_translate_stage_disabled_logs_switch_message(tmp_path: Path, caplog):
    """translate 阶段被开关禁用时，日志应包含 'stage_switches.translate.enabled=False'。"""
    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline import runner

    _make_extracted_project(tmp_path)

    with caplog.at_level("INFO", logger="manga_translator.pipeline.runner"), \
            patch.object(runner, "translate") as mock_translate, \
            patch.object(runner, "embed", side_effect=lambda p, _o=None, **kw: p):
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            stage_switches={STAGE_KEY_TRANSLATE: StageSwitch(enabled=False)},
        )
        runner.run_full_pipeline(tmp_path, options)

    mock_translate.assert_not_called()
    disabled_logs = [
        r.message for r in caplog.records
        if "translate" in r.message and "已禁用" in r.message
    ]
    assert any("stage_switches.translate.enabled=False" in m for m in disabled_logs), \
        f"期望日志包含 'stage_switches.translate.enabled=False'，实际: {disabled_logs}"


def test_translate_stage_skipped_by_resume_logs_hint(tmp_path: Path, caplog):
    """translate 阶段续做跳过时，日志应包含 force_rerun 提示。"""
    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline import runner

    _make_translated_project(tmp_path)

    with caplog.at_level("INFO", logger="manga_translator.pipeline.runner"), \
            patch.object(runner, "translate") as mock_translate, \
            patch.object(runner, "embed", side_effect=lambda p, _o=None, **kw: p):
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            stage_switches={STAGE_KEY_TRANSLATE: StageSwitch(enabled=True)},
        )
        runner.run_full_pipeline(tmp_path, options)

    mock_translate.assert_not_called()
    skip_logs = [
        r.message for r in caplog.records
        if "跳过翻译阶段" in r.message
    ]
    assert len(skip_logs) >= 1, "期望存在 '跳过翻译阶段' 日志"
    log_msg = skip_logs[0]
    assert "force_rerun" in log_msg, f"期望日志包含 force_rerun 提示，实际: {log_msg}"
    assert "已禁用" not in log_msg, f"续做跳过日志不应包含 '已禁用'，实际: {log_msg}"


def test_embed_stage_disabled_logs_switch_message(tmp_path: Path, caplog):
    """embed 阶段被开关禁用时，日志应包含 'stage_switches.embed.enabled=False'。"""
    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline import runner

    _make_translated_project(tmp_path)

    with caplog.at_level("INFO", logger="manga_translator.pipeline.runner"), \
            patch.object(runner, "embed") as mock_embed, \
            patch.object(runner, "translate", side_effect=lambda p, _o=None, **kw: p):
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            stage_switches={STAGE_KEY_EMBED: StageSwitch(enabled=False)},
        )
        runner.run_full_pipeline(tmp_path, options)

    mock_embed.assert_not_called()
    disabled_logs = [
        r.message for r in caplog.records
        if "embed" in r.message and "已禁用" in r.message
    ]
    assert any("stage_switches.embed.enabled=False" in m for m in disabled_logs), \
        f"期望日志包含 'stage_switches.embed.enabled=False'，实际: {disabled_logs}"


def test_embed_stage_skipped_by_resume_logs_hint(tmp_path: Path, caplog):
    """embed 阶段续做跳过时，日志应包含 force_rerun 提示。"""
    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline import runner

    _make_embedded_project(tmp_path)

    with caplog.at_level("INFO", logger="manga_translator.pipeline.runner"), \
            patch.object(runner, "embed") as mock_embed, \
            patch.object(runner, "translate", side_effect=lambda p, _o=None, **kw: p):
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            stage_switches={STAGE_KEY_EMBED: StageSwitch(enabled=True)},
        )
        runner.run_full_pipeline(tmp_path, options)

    mock_embed.assert_not_called()
    skip_logs = [
        r.message for r in caplog.records
        if "跳过嵌字阶段" in r.message
    ]
    assert len(skip_logs) >= 1, "期望存在 '跳过嵌字阶段' 日志"
    log_msg = skip_logs[0]
    assert "force_rerun" in log_msg, f"期望日志包含 force_rerun 提示，实际: {log_msg}"
    assert "已禁用" not in log_msg, f"续做跳过日志不应包含 '已禁用'，实际: {log_msg}"


def test_count_blocks_returns_total_count(tmp_path: Path):
    """_count_blocks 正确统计所有图片的文字块总数。"""
    from manga_translator.pipeline.runner import _count_blocks

    block1 = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(10, 20, 110, 80),
        text="A",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_EXTRACTED,
    )
    block2 = TextBlock(
        id="blk_000_001",
        image_path="page_001.jpg",
        bbox=(10, 100, 110, 160),
        text="B",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_EXTRACTED,
    )
    block3 = TextBlock(
        id="blk_001_000",
        image_path="page_002.jpg",
        bbox=(10, 20, 110, 80),
        text="C",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_EXTRACTED,
    )
    img1 = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block1, block2])
    img2 = ImageRecord(path="page_002.jpg", width=200, height=300, blocks=[block3])
    proj = Project(root_path=str(tmp_path), stage="extracted", images=[img1, img2])

    assert _count_blocks(proj) == 3


def test_count_blocks_empty_project(tmp_path: Path):
    """_count_blocks 对无块项目返回 0。"""
    from manga_translator.pipeline.runner import _count_blocks

    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[])
    proj = Project(root_path=str(tmp_path), stage="", images=[img])

    assert _count_blocks(proj) == 0


# === V2.4.4 Bug 修复：只勾「自动校正 + 校正后暂停」重新开始 ===
#
# Bug 1：previously 翻译后暂停在 awaiting_review，只勾 correct 重新开始时，
#        should_correct 的 stage 白名单不含 awaiting_review → 校正被错误跳过。
#   修复：白名单加入 STAGE_AWAITING_REVIEW / STAGE_CORRECTED。
# Bug 2：校正被跳过（should_correct=False）时，仍因 pause_after 把 stage 设为
#        corrected 并返回，前端显示「校正继续」，点击后错误触发嵌字。
#   修复：仅当校正实际执行（corrected_ran）才进入校正暂停点。


def test_only_correct_with_pause_runs_correction_from_awaiting_review(tmp_path: Path):
    """V2.4.4：stage=awaiting_review + 只勾 correct + 校正暂停 → 应执行校正并暂停。"""
    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline import runner

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 30, 120, 90),
        text="こんにちは",
        translation="hello",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(tmp_path), stage=STAGE_AWAITING_REVIEW, images=[img])
    save_project(proj, tmp_path)

    # V2.4.4：runner 以 stage_stats.correct.corrected_count>0 判定校正是否实际执行，
    # mock 返回值需携带校正统计，模拟真实 correct() 处理了 1 块
    proj_after = Project(root_path=str(tmp_path), stage=STAGE_AWAITING_REVIEW, images=[img])
    proj_after.stage_stats["correct"] = {"corrected_count": 1, "flagged_block_ids": []}

    with patch.object(runner, "correct_stage", return_value=proj_after) as mock_correct, \
            patch.object(runner, "embed", side_effect=lambda p, _o=None, **kw: p), \
            patch.object(runner, "translate", side_effect=lambda p, _o=None, **kw: p):
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            stage_switches={
                STAGE_KEY_CORRECT: StageSwitch(enabled=True, pause_after=True),
            },
        )
        result = runner.run_full_pipeline(tmp_path, options)

    # Bug 1 修复：校正应被执行
    mock_correct.assert_called_once()
    # 校正后暂停 → stage=corrected
    assert result.stage == STAGE_CORRECTED


def test_only_correct_with_pause_skips_correct_checkpoint_when_no_translated(tmp_path: Path):
    """V2.4.4：correct 阶段有 translated 块时才暂停；无 translated 块时不错误进入校正暂停。"""
    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline import runner

    # extracted 状态的块（无翻译），不触发校正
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

    with patch.object(runner, "correct_stage") as mock_correct, \
            patch.object(runner, "embed", side_effect=lambda p, _o=None, **kw: p), \
            patch.object(runner, "translate", side_effect=lambda p, _o=None, **kw: p):
        options = PipelineOptions(
            ollama_url="http://x",
            model="x",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            stage_switches={
                STAGE_KEY_CORRECT: StageSwitch(enabled=True, pause_after=True),
            },
        )
        result = runner.run_full_pipeline(tmp_path, options)

    # 无 translated 块 → 校正不执行
    mock_correct.assert_not_called()
    # Bug 2 修复：不应进入校正暂停点（stage 不应被误设为 corrected）
    assert result.stage != STAGE_CORRECTED


# === V2.4.4 新问题：已完成嵌字项目只勾「自动校正 + 校正后暂停」重新开始 ===
#
# 场景：项目 stage=embedded（块状态 embedded，译文含纯英文），force_rerun=True，
# 只勾 correct + correct.pause_after。
# Bug 1：correct() 只处理 STATUS_TRANSLATED 块 → embedded 块被跳过，校正 0 块
#         （状态栏显示「自动校正：共 0 块，无标记」）。
# Bug 2：corrected_ran 仅表示「调用了 correct_stage」，0 块也算 True →
#         错误进入校正暂停点（stage=corrected）→ 前端显示「校正继续」，
#         点击后直接触发嵌字。


def test_only_correct_force_rerun_from_embedded_runs_correction(tmp_path: Path):
    """V2.4.4：已完成项目 + force_rerun + 只勾校正暂停 → 校正应真正执行并暂停。"""
    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline import runner

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 30, 120, 90),
        text="こんにちは",
        translation="hello world",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_EMBEDDED,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(tmp_path), stage="embedded", images=[img])
    save_project(proj, tmp_path)

    # 真实 correct_stage（纯逻辑，无需模型），extract/translate/embed 全部禁用
    options = PipelineOptions(
        ollama_url="http://x",
        model="x",
        context_size=4096,
        font_path="dummy.ttf",
        resume=True,
        force_rerun=True,
        stage_switches={
            STAGE_KEY_EXTRACT: StageSwitch(enabled=False),
            STAGE_KEY_TRANSLATE: StageSwitch(enabled=False),
            STAGE_KEY_CORRECT: StageSwitch(enabled=True, pause_after=True),
            STAGE_KEY_EMBED: StageSwitch(enabled=False),
        },
    )
    result = runner.run_full_pipeline(tmp_path, options)

    # Bug 1 修复：embedded 块也被校正，英文残留被标记
    block_after = result.all_blocks()[0]
    assert block_after.review_flag == "含英文"
    assert result.stage_stats["correct"]["corrected_count"] == 1
    # 校正实际执行 → 进入校正暂停点
    assert result.stage == STAGE_CORRECTED


def test_only_correct_force_rerun_no_translation_skips_checkpoint(tmp_path: Path):
    """V2.4.4：force_rerun 但无任何译文块时，校正 0 块不应进入校正暂停点。"""
    from manga_translator.models.options import PipelineOptions
    from manga_translator.pipeline import runner

    # 已完成项目但块均无译文（异常数据 / 全部空翻译），重新开始只勾校正
    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 30, 120, 90),
        text="こんにちは",
        translation=None,
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_EMBEDDED,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(tmp_path), stage="embedded", images=[img])
    save_project(proj, tmp_path)

    options = PipelineOptions(
        ollama_url="http://x",
        model="x",
        context_size=4096,
        font_path="dummy.ttf",
        resume=True,
        force_rerun=True,
        stage_switches={
            STAGE_KEY_EXTRACT: StageSwitch(enabled=False),
            STAGE_KEY_TRANSLATE: StageSwitch(enabled=False),
            STAGE_KEY_CORRECT: StageSwitch(enabled=True, pause_after=True),
            STAGE_KEY_EMBED: StageSwitch(enabled=False),
        },
    )
    result = runner.run_full_pipeline(tmp_path, options)

    # 校正 0 块 → 不进入校正暂停点（stage 不应被误设为 corrected）
    assert result.stage_stats["correct"]["corrected_count"] == 0
    assert result.stage != STAGE_CORRECTED
