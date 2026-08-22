"""S1-5 Task 2：runner.py 异常处理结构验证测试。"""

import inspect
from pathlib import Path
from unittest.mock import MagicMock, patch

from manga_translator.pipeline import runner


def test_runner_no_redundant_except_mangatranslatorerror():
    """S1-5：runner.py 不应有冗余的 except MangaTranslatorError + except Exception 组合。

    验证方式：检查 runner.py 源码中 except MangaTranslatorError 出现次数
    不应与 except Exception 配对出现（同一段 try 块内）。
    简化验证：runner.py 不应再有 'except MangaTranslatorError as e:' 紧跟
    'except Exception as e:' 的模式。
    """
    source = inspect.getsource(runner)
    # 不应有冗余的 except MangaTranslatorError（已合并到 except Exception）
    # runner.py 的 3 处记录后 re-raise 应已合并，不再有单独的 MangaTranslatorError 块
    assert "except MangaTranslatorError as e:" not in source or \
        source.count("except MangaTranslatorError as e:") < 3, \
        "runner.py 3 处记录后 re-raise 应合并冗余 except MangaTranslatorError 块"


def test_runner_batch_loop_catches_specific_exceptions():
    """S1-5：runner.py 批处理循环（run_batch）应捕获具体异常类型，
    不应使用 except Exception 吞掉所有异常。

    注：plan 文档原称 process_all_leaves，实际函数名为 run_batch（plan 笔误）。
    """
    source = inspect.getsource(runner.run_batch)
    # run_batch 内不应有 except Exception（吞异常应改具体类型）
    assert "except Exception" not in source, \
        "run_batch 不应使用 except Exception 吞异常，应改为具体类型"


# ---- V1.17.7：force_rerun 强制重做勾选阶段 ----


def test_runner_force_rerun_calls_embed_with_force_when_stage_embedded(tmp_path: Path):
    """V1.17.7：force_rerun=True 且 stage=embedded 时，embed 应被调用且 force=True。

    验证「重新开始」场景：项目已完成嵌字（stage=embedded），用户勾选嵌字阶段
    点「重新开始」，runner 不应跳过 embed，而应调用 embed(force=True)。
    """
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_EMBEDDED,
        TextBlock,
    )
    from manga_translator.models.stage import StageSwitch
    from manga_translator.pipeline.runner import STAGE_KEY_EMBED

    # 构造已完成嵌字的项目
    img_path = tmp_path / "page_001.jpg"
    from PIL import Image
    Image.new("RGB", (200, 300), (255, 255, 255)).save(img_path, "JPEG")

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 30, 120, 90),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_EMBEDDED,
    )
    img_record = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    project = Project(
        root_path=str(tmp_path),
        stage="embedded",
        images=[img_record],
    )
    # save_project 让 runner resume=True 时能加载
    from manga_translator.storage.project_store import save_project
    save_project(project, tmp_path)

    # 仅启用 embed 阶段
    stage_switches = {STAGE_KEY_EMBED: StageSwitch(enabled=True, pause_after=False)}

    # mock embed 函数，验证 force=True 被传入
    mock_embed = MagicMock(return_value=project)

    with patch.object(runner, "embed", mock_embed), \
         patch.object(runner, "extract", MagicMock()), \
         patch.object(runner, "translate", MagicMock(return_value=project)), \
         patch.object(runner, "correct_stage", lambda p, **kw: p):
        from manga_translator.models.options import PipelineOptions
        options = PipelineOptions(
            ollama_url="http://localhost:11434",
            model="test",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            stage_switches=stage_switches,
            force_rerun=True,
        )
        runner.run_full_pipeline(tmp_path, options)

    # embed 被调用，且 force=True
    mock_embed.assert_called_once()
    call_args = mock_embed.call_args
    # embed(project, options) — force/rename_on_conflict 在 options 内
    opts = call_args.args[1] if len(call_args.args) > 1 else call_args.kwargs.get("options")
    assert opts.force is True
    assert opts.rename_on_conflict is True


def test_runner_without_force_rerun_skips_embed_when_stage_embedded(tmp_path: Path):
    """V1.17.7：force_rerun=False 且 stage=embedded 时，embed 应被跳过（保持原行为）。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_EMBEDDED,
        TextBlock,
    )
    from manga_translator.models.stage import StageSwitch
    from manga_translator.pipeline.runner import STAGE_KEY_EMBED

    img_path = tmp_path / "page_001.jpg"
    from PIL import Image
    Image.new("RGB", (200, 300), (255, 255, 255)).save(img_path, "JPEG")

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 30, 120, 90),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_EMBEDDED,
    )
    img_record = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    project = Project(
        root_path=str(tmp_path),
        stage="embedded",
        images=[img_record],
    )
    from manga_translator.storage.project_store import save_project
    save_project(project, tmp_path)

    stage_switches = {STAGE_KEY_EMBED: StageSwitch(enabled=True, pause_after=False)}
    mock_embed = MagicMock(return_value=project)

    with patch.object(runner, "embed", mock_embed), \
         patch.object(runner, "extract", MagicMock()), \
         patch.object(runner, "translate", MagicMock()), \
         patch.object(runner, "correct_stage", lambda p, **kw: p):
        from manga_translator.models.options import PipelineOptions
        options = PipelineOptions(
            ollama_url="http://localhost:11434",
            model="test",
            context_size=4096,
            font_path="dummy.ttf",
            resume=True,
            stage_switches=stage_switches,
            force_rerun=False,
        )
        runner.run_full_pipeline(tmp_path, options)

    # embed 不应被调用（stage=embedded 且无 pending，跳过）
    mock_embed.assert_not_called()


# === V2.0.4.3：paddle_engine / vl_expand_ratio 透传测试 ===


def test_run_full_pipeline_passes_paddle_engine_and_expand_ratio_to_extract():
    """run_full_pipeline 透传 paddle_engine 和 vl_expand_ratio 给 extract。"""
    from unittest.mock import MagicMock, patch

    from manga_translator.pipeline import runner as runner_module

    fake_paddle_engine = MagicMock()
    fake_vl_engine = MagicMock()

    with patch.object(runner_module, "extract") as mock_extract, \
         patch.object(runner_module, "load_project"), \
         patch.object(runner_module, "translate"), \
         patch.object(runner_module, "embed"):
        mock_extract.return_value = MagicMock(
            stage="embedded",
            images=[],
            errors=[],
            root_path="",
        )

        # 模拟 load_project 返回 None 触发 extract
        with patch.object(runner_module, "load_project", return_value=None):
            from manga_translator.models.options import PipelineOptions
            options = PipelineOptions(
                ollama_url="http://x",
                model="m",
                context_size=4096,
                font_path="/tmp/x.ttf",
            )
            options.extract.ocr_backend = "paddleocr"
            options.extract.paddle_engine = fake_paddle_engine
            options.extract.vl_expand_ratio = 0.2
            runner_module.run_full_pipeline("dummy", options)

        _, kwargs = mock_extract.call_args
        assert kwargs["paddle_engine"] is fake_paddle_engine
        assert kwargs["vl_expand_ratio"] == 0.2


# === V2.0.4.3：bbox_contain_threshold 透传测试 ===


def test_run_full_pipeline_passes_bbox_contain_threshold_to_extract():
    """run_full_pipeline 将 bbox_contain_threshold 透传给 extract。"""
    from unittest.mock import MagicMock, patch

    from manga_translator.pipeline import runner as runner_module

    with patch.object(runner_module, "extract") as mock_extract, \
         patch.object(runner_module, "load_project"), \
         patch.object(runner_module, "translate"), \
         patch.object(runner_module, "embed"):
        mock_extract.return_value = MagicMock(
            stage="embedded",
            images=[],
            errors=[],
            root_path="",
        )

        with patch.object(runner_module, "load_project", return_value=None):
            from manga_translator.models.options import PipelineOptions
            options = PipelineOptions(
                ollama_url="http://x",
                model="m",
                context_size=4096,
                font_path="/tmp/x.ttf",
            )
            options.extract.bbox_contain_threshold = 0.75
            runner_module.run_full_pipeline("dummy", options)

        _, kwargs = mock_extract.call_args
        assert kwargs["bbox_contain_threshold"] == 0.75


def test_run_full_pipeline_default_bbox_contain_threshold_0_5():
    """V2.2.3：run_full_pipeline 未传 bbox_contain_threshold 时，extract 收到默认 0.5。"""
    from unittest.mock import MagicMock, patch

    from manga_translator.pipeline import runner as runner_module

    with patch.object(runner_module, "extract") as mock_extract, \
         patch.object(runner_module, "load_project"), \
         patch.object(runner_module, "translate"), \
         patch.object(runner_module, "embed"):
        mock_extract.return_value = MagicMock(
            stage="embedded",
            images=[],
            errors=[],
            root_path="",
        )

        with patch.object(runner_module, "load_project", return_value=None):
            from manga_translator.models.options import PipelineOptions
            options = PipelineOptions(
                ollama_url="http://x",
                model="m",
                context_size=4096,
                font_path="/tmp/x.ttf",
            )
            runner_module.run_full_pipeline("dummy", options)

        _, kwargs = mock_extract.call_args
        assert kwargs["bbox_contain_threshold"] == 0.5


# === V2.1.1：load_reference_project 放宽支持未提取无字版项目 ===


def test_load_reference_project_unextracted_returns_minimal_project(tmp_path: Path):
    """V2.1.1：无字版目录存在图片但无 project.json 时，返回最小 Project 而非 None。

    无字版项目未提取（无 project.json）也应启用无字版模式，
    按 root_path 构造最小 Project 供后续按图片 stem 匹配底图。
    """
    from PIL import Image

    from manga_translator.models.project import Project
    from manga_translator.pipeline.runner import load_reference_project

    # 无字版目录：存在一张图片，但不创建 project.json
    ref_dir = tmp_path / "reference"
    ref_dir.mkdir()
    Image.new("RGB", (200, 300), (255, 255, 255)).save(ref_dir / "page_001.jpg", "JPEG")

    # 当前项目指向无字版目录
    project = Project(
        root_path=str(tmp_path),
        stage="",
        reference_project_path=str(ref_dir),
    )

    result = load_reference_project(project)

    # 返回非 None 的最小 Project，root_path 指向无字版目录
    assert result is not None
    assert isinstance(result, Project)
    assert result.root_path == str(ref_dir)


def test_load_reference_project_nonexistent_dir_returns_none(tmp_path: Path):
    """V2.1.1：无字版目录不存在时，返回 None（回退原图嵌字）。

    目录不存在的分支保持不变。
    """
    from manga_translator.models.project import Project
    from manga_translator.pipeline.runner import load_reference_project

    # reference_project_path 指向不存在的目录
    nonexistent_dir = tmp_path / "does_not_exist"
    project = Project(
        root_path=str(tmp_path),
        stage="",
        reference_project_path=str(nonexistent_dir),
    )

    result = load_reference_project(project)

    assert result is None


# === V2.3.9：sd_color_block_* 全链路透传签名测试 ===


def test_run_full_pipeline_signature_has_color_block_params():
    """V2.3.9：EmbedOptions 包含 6 个 sd_color_block_* 参数。

    防止 runner 透传缺失回归：参数签名必须与 embed() 一致。
    """
    from manga_translator.models.options import EmbedOptions
    params = inspect.signature(EmbedOptions).parameters
    assert "sd_color_block_detect" in params
    assert "sd_color_block_guidances" in params
    assert "sd_color_block_denoises" in params
    assert "sd_color_block_grad_threshold" in params
    assert "sd_color_block_area_ratio" in params
    assert "sd_color_block_min_side" in params


def test_save_success_checkpoint_clears_persisted_errors(tmp_path: Path):
    """V2.5.6.2：成功检查点清空 project.errors 并持久化，历史报错不再永久存在。"""
    from manga_translator.models.project import Project
    from manga_translator.pipeline.runner import _save_success_checkpoint
    from manga_translator.storage.project_store import load_project, save_project

    proj = Project(root_path=str(tmp_path), stage="extracted")
    proj.errors = ["[translate] TranslationError: old failure"]
    save_project(proj, tmp_path)

    _save_success_checkpoint(proj, "translated", tmp_path)

    saved = load_project(tmp_path)
    assert saved is not None
    assert saved.errors == []
    assert saved.stage == "translated"


def test_save_success_checkpoint_skips_save_when_no_change(tmp_path: Path):
    """V2.5.6.2：无 stage 更新且 errors 已空时不触发多余写盘。"""
    from manga_translator.models.project import Project
    from manga_translator.pipeline import runner

    proj = Project(root_path=str(tmp_path), stage="extracted")
    proj.errors = []
    with patch.object(runner, "save_project") as mock_save:
        runner._save_success_checkpoint(proj, None, tmp_path)
    mock_save.assert_not_called()
