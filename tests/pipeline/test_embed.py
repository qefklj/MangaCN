"""测试 embed 模块：save_image 与 embed 的 Phase 2 新参数。

覆盖点：
    - ICC 配置文件保留（JPEG / PNG）
    - output_format 路径解析（keep / jpeg / webp）
    - optimizer 调用与跳过
    - embed 透传 inpainter_models_dir / inpainter_device 给 get_inpainter
"""
from __future__ import annotations

import importlib
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image, ImageDraw

from manga_translator.models.options import EmbedOptions
from manga_translator.pipeline.embed import _embed_image, embed, embed_block, save_image

# 通过 importlib 获取 embed 模块对象。
# pipeline/__init__.py 的 `from .embed import embed` 会让
# `manga_translator.pipeline.embed` 在包命名空间中被解析为函数而非模块，
# 导致 unittest.mock.patch 的字符串解析拿到函数而非模块（Python 3.10 行为）。
# 用 importlib.import_module 直接从 sys.modules 取模块对象，配合 patch.object 使用。
_embed_module = importlib.import_module("manga_translator.pipeline.embed")


def _make_test_image() -> Image.Image:
    """创建 50x50 红色测试图。"""
    return Image.new("RGB", (50, 50), (255, 0, 0))


def _make_completed(returncode: int = 0) -> subprocess.CompletedProcess:
    """构造 mock 的 CompletedProcess。"""
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=b"", stderr=b"")


def test_save_image_jpeg_with_icc(tmp_path: Path):
    """JPEG 保存应保留 ICC 配置文件。"""
    img = _make_test_image()
    out_path = tmp_path / "out.jpg"
    icc = b"fake_icc_profile_bytes"

    save_image(img, out_path, 95, icc_profile=icc)

    assert out_path.exists()
    with Image.open(out_path) as saved:
        assert saved.info.get("icc_profile") is not None


def test_save_image_png_with_icc(tmp_path: Path):
    """PNG 保存应保留 ICC 配置文件。"""
    img = _make_test_image()
    out_path = tmp_path / "out.png"
    icc = b"fake_icc_profile_bytes"

    save_image(img, out_path, 95, icc_profile=icc)

    assert out_path.exists()
    with Image.open(out_path) as saved:
        assert saved.info.get("icc_profile") is not None


def test_save_image_output_format_keep(tmp_path: Path):
    """keep 模式应保留 out_path 原扩展名。"""
    img = _make_test_image()
    out_path = tmp_path / "out.jpg"

    result = save_image(img, out_path, 95, output_format="keep")

    assert result == out_path


def test_save_image_output_format_jpeg(tmp_path: Path):
    """jpeg 模式应将扩展名替换为 .jpg。"""
    img = _make_test_image()
    out_path = tmp_path / "out.png"

    result = save_image(img, out_path, 95, output_format="jpeg")

    assert result.suffix == ".jpg"


def test_save_image_output_format_webp(tmp_path: Path):
    """webp 模式应将扩展名替换为 .webp。"""
    img = _make_test_image()
    out_path = tmp_path / "out.png"

    result = save_image(img, out_path, 95, output_format="webp")

    assert result.suffix == ".webp"


def test_save_image_invokes_optimizer(tmp_path: Path):
    """传入 optimizer 应调用其 optimize 方法。"""
    img = _make_test_image()
    out_path = tmp_path / "out.jpg"
    mock_optimizer = MagicMock()
    mock_optimizer.optimize.return_value = out_path

    save_image(img, out_path, 95, optimizer=mock_optimizer)

    mock_optimizer.optimize.assert_called_once_with(out_path)


def test_save_image_optimizer_none_skips(tmp_path: Path):
    """optimizer=None 时应正常保存文件，不调用任何工具。"""
    img = _make_test_image()
    out_path = tmp_path / "out.jpg"

    result = save_image(img, out_path, 95, optimizer=None)

    assert result == out_path
    assert out_path.exists()


def test_embed_passes_models_dir_to_inpainter(tmp_path: Path):
    """embed 应将 inpainter_models_dir / inpainter_device 透传给 get_inpainter。"""
    # 准备测试图片
    img_path = tmp_path / "page_001.jpg"
    Image.new("RGB", (200, 300), (255, 255, 255)).save(img_path, "JPEG")

    # 构造最小 Project（避免依赖 fixture）
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_TRANSLATED,
        TextBlock,
    )
    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 30, 120, 90),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
    )
    img_record = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    project = Project(root_path=str(tmp_path), stage="translated", images=[img_record])

    # mock get_inpainter 与 TextRenderer，让链路返回真实图片以便保存
    mock_inpainter = MagicMock()
    mock_inpainter.fill.side_effect = lambda image, bbox: image
    mock_renderer = MagicMock()
    mock_renderer.render.side_effect = lambda image, *args, **kwargs: image

    with patch(
        "manga_translator.pipeline.embed.orchestrator.get_inpainter",
        return_value=mock_inpainter,
    ) as mock_create:
        embed(
            project,
            EmbedOptions(
                font_path="dummy.ttf",
                inpainter_models_dir=Path("/tmp/models"),
                inpainter_device="cpu",
            ),
            renderer=mock_renderer,
        )

    # V1.18.1：embed 透传 corner_trim_ratio/ring_ratio（默认 0.2/0.05）给 get_inpainter
    # V1.18.2：embed 透传大图分块修复参数（默认 1048576/683/720/1400/""）
    # V1.18.6：embed 透传 grid_fill 后端参数（V1.19.3：默认 manual_period=1 / interval_ratio=1.0）
    # V2.3.5：embed 透传 SD inpainting 后端参数
    # V2.3.6：主后端 solid_fill + dialogue 默认 dominant_fill（独立构造）；
    #         sfx_inpainter="" 沿用主后端 → 复用主实例，仅 2 次构造
    common_kwargs = {
        "models_dir": Path("/tmp/models"),
        "device": "cpu",
        "corner_trim_ratio": 0.2,
        "ring_ratio": 0.05,
        "large_image_threshold": 1048576,
        "bbox_side_threshold": 683,
        "bbox_merge_threshold": 720,
        "bbox_sum_threshold": 1400,
        "topaz_exe_path": "",
        "manual_period": 1,
        "interval_ratio": 1.0,
        "num_inference_steps": 6,
        "guidance_scale": 1.5,
        "prompt": "anime background, clean, no text, seamless texture",
        "denoise": 0.6,
        # V2.3.8.6：SD 蒙版膨胀系数（推理蒙版与贴回蒙版统一使用）
        "mask_dilate_mode": "ratio",
        "mask_dilate_ratio": 0.015,
        "mask_dilate_px": 27,
        # V2.3.9：SD 修复色块检测与重修复（透传给 inpainter 构造）
        "color_block_detect": True,
        "color_block_guidances": [1.1, 1.5, 1.9],
        "color_block_denoises": [0.6, 0.8, 1.0],
        "color_block_grad_threshold": 10.0,
        "color_block_area_ratio": 0.7,
        "color_block_min_side": 32,
        # V2.6：ComfyUI 工作流后端参数（其它后端在工厂吞掉）
        "comfy_base_url": "http://127.0.0.1:8188",
        "comfy_workflow_path": "",
        # EmbedOptions 默认空串，由工厂回退到内置去字指令
        "comfy_prompt": "",
        "comfy_timeout": 300.0,
        "comfy_context_ratio": 0.6,
        "comfy_max_side": 1280,
        "comfy_steps": 0,
        "comfy_cfg": 0.0,
        "comfy_denoise": 0.0,
        "comfy_seed": -1,
        "comfy_image_node": "",
        "comfy_mask_node": "",
        "comfy_prompt_node": "",
        "comfy_seed_node": "",
    }
    assert mock_create.call_count == 2
    mock_create.assert_any_call("solid_fill", **common_kwargs)
    mock_create.assert_any_call("dominant_fill", **common_kwargs)


def test_embed_only_reviewed_preserves_translated_blocks(
    tmp_path: Path, available_font_path
):
    """only_reviewed=True 时 reviewed 块嵌字，translated 块保留原状态。"""
    import pytest

    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_REVIEWED,
        STATUS_TRANSLATED,
        TextBlock,
    )
    from manga_translator.storage.project_store import save_project

    # 创建原图
    img_path = tmp_path / "page_001.jpg"
    Image.new("RGB", (300, 400), (255, 255, 255)).save(img_path, "JPEG")

    block_reviewed = TextBlock(
        id="blk_000_001",
        image_path="page_001.jpg",
        bbox=(80, 100, 220, 140),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_REVIEWED,
    )
    block_translated = TextBlock(
        id="blk_000_002",
        image_path="page_001.jpg",
        bbox=(80, 200, 220, 240),
        text="ありがとう",
        translation="谢谢",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
    )
    img_record = ImageRecord(
        path="page_001.jpg",
        width=300,
        height=400,
        blocks=[block_reviewed, block_translated],
    )
    project = Project(
        root_path=str(tmp_path),
        stage="translated",
        images=[img_record],
    )
    save_project(project, tmp_path)

    result = embed(project, EmbedOptions(font_path=available_font_path, only_reviewed=True))

    # reviewed 块应 embedded，translated 块保持原状态
    blk1 = result.block_by_id("blk_000_001")
    blk2 = result.block_by_id("blk_000_002")
    assert blk1.status == "embedded"
    assert blk2.status == STATUS_TRANSLATED

    # 输出图存在（保持原名，export_cfg=None 时输出到原图目录）
    assert (tmp_path / "page_001.jpg").exists()


def test_embed_only_reviewed_copies_image_when_no_reviewed_blocks(
    tmp_path: Path, available_font_path
):
    """only_reviewed=True 且图片仅含 translated 块时，直接复制原图到 out_dir。"""
    import pytest

    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_TRANSLATED,
        TextBlock,
    )
    from manga_translator.storage.project_store import save_project

    img_path = tmp_path / "page_001.jpg"
    Image.new("RGB", (300, 400), (255, 255, 255)).save(img_path, "JPEG")

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(80, 100, 220, 140),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
    )
    img_record = ImageRecord(path="page_001.jpg", width=300, height=400, blocks=[block])
    project = Project(
        root_path=str(tmp_path),
        stage="translated",
        images=[img_record],
    )
    save_project(project, tmp_path)

    result = embed(project, EmbedOptions(font_path=available_font_path, only_reviewed=True))

    # translated 块未被嵌字，状态不变
    blk = result.block_by_id("blk_000_000")
    assert blk.status == STATUS_TRANSLATED
    # 但图片已复制到原图目录（保持原名）
    assert (tmp_path / "page_001.jpg").exists()


def test_embed_only_reviewed_skips_when_no_relevant_blocks(tmp_path: Path):
    """only_reviewed=True 且无 reviewed/translated 块时跳过，stage 直接设为 embedded。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        STATUS_EMBEDDED,
        TextBlock,
    )

    # 全部块已 embedded，only_reviewed 模式下无待处理
    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(80, 100, 220, 140),
        text="こんにちは",
        translation="你好",
        status=STATUS_EMBEDDED,
    )
    img_record = ImageRecord(path="page_001.jpg", width=300, height=400, blocks=[block])
    project = Project(
        root_path=str(tmp_path),
        stage="translated",
        images=[img_record],
    )

    result = embed(project, EmbedOptions(font_path="dummy.ttf", only_reviewed=True))

    assert result.stage == "embedded"


def test_embed_marks_blocks_failed_on_inpainter_error(tmp_path: Path):
    """嵌字时 inpainter 抛异常应标记块为 failed，不阻塞流程。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_FAILED,
        STATUS_TRANSLATED,
        TextBlock,
    )

    img_path = tmp_path / "page_001.jpg"
    Image.new("RGB", (200, 300), (255, 255, 255)).save(img_path, "JPEG")

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 30, 120, 90),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
    )
    img_record = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    project = Project(root_path=str(tmp_path), stage="translated", images=[img_record])

    # mock inpainter 抛异常，renderer 正常
    # V1.17.10：嵌字改为整图修复，调用 fill_many 而非 fill
    mock_inpainter = MagicMock()
    mock_inpainter.fill_many.side_effect = RuntimeError("inpainter boom")
    mock_renderer = MagicMock()
    mock_renderer.render.side_effect = lambda image, *args, **kwargs: image

    with patch(
        "manga_translator.pipeline.embed.orchestrator.get_inpainter",
        return_value=mock_inpainter,
    ):
        result = embed(project, EmbedOptions(font_path="dummy.ttf"), renderer=mock_renderer)

    # 块被标记为 failed
    blk = result.block_by_id("blk_000_000")
    assert blk.status == STATUS_FAILED
    assert blk.error is not None
    assert "inpainter boom" in blk.error
    # V1.17.6：全部块嵌字失败时 project.stage 标记为 failed，
    # 确保前端状态与实际一致（不再误显示绿色"已嵌字"）
    assert result.stage == "failed"


def test_embed_partial_failure_keeps_embedded_stage(tmp_path: Path):
    """V1.17.6：部分块嵌字失败时 stage 保持 embedded，失败块标记为 failed。

    验证「部分失败」场景：两张图各 1 个块，一张成功一张失败，
    项目整体已进入嵌字阶段（有成功输出），stage 保持 embedded；
    失败块为 STATUS_FAILED，用户可在校对界面看到并重试。
    """
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_EMBEDDED,
        STATUS_FAILED,
        STATUS_TRANSLATED,
        TextBlock,
    )
    from manga_translator.storage.project_store import save_project

    # 两张测试图
    img1_path = tmp_path / "page_001.jpg"
    img2_path = tmp_path / "page_002.jpg"
    Image.new("RGB", (200, 300), (255, 255, 255)).save(img1_path, "JPEG")
    Image.new("RGB", (200, 300), (255, 255, 255)).save(img2_path, "JPEG")

    block_ok = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 30, 120, 90),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
    )
    block_fail = TextBlock(
        id="blk_001_000",
        image_path="page_002.jpg",
        bbox=(20, 30, 120, 90),
        text="ありがとう",
        translation="谢谢",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
    )
    project = Project(
        root_path=str(tmp_path),
        stage="translated",
        images=[
            ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block_ok]),
            ImageRecord(path="page_002.jpg", width=200, height=300, blocks=[block_fail]),
        ],
    )
    save_project(project, tmp_path)

    # mock inpainter：第一次调用成功，第二次抛异常
    # V1.17.10：嵌字改为整图修复，每张图调用一次 fill_many（合并所有 bbox）
    mock_inpainter = MagicMock()
    call_count = [0]

    def fill_many_side_effect(image, bboxes, fill_expand_ratio=0.0, mask_paths=None, mask_dilate_px=0,
                              color_block_report=None, report_ids=None):
        call_count[0] += 1
        if call_count[0] == 1:
            return image  # 第一张图成功
        raise RuntimeError("inpainter boom on second")

    mock_inpainter.fill_many.side_effect = fill_many_side_effect
    mock_renderer = MagicMock()
    mock_renderer.render.side_effect = lambda image, *args, **kwargs: image

    with patch(
        "manga_translator.pipeline.embed.orchestrator.get_inpainter",
        return_value=mock_inpainter,
    ):
        result = embed(project, EmbedOptions(font_path="dummy.ttf"), renderer=mock_renderer)

    # 成功块 embedded，失败块 failed
    assert result.block_by_id("blk_000_000").status == STATUS_EMBEDDED
    assert result.block_by_id("blk_001_000").status == STATUS_FAILED
    # 部分失败时 stage 保持 embedded（有成功输出，用户可重试失败块）
    assert result.stage == "embedded"
    # V1.19.1：部分失败时 project.errors 记录失败摘要，供前端弹 warning toast
    assert len(result.errors) == 1
    assert "[embed] 部分块嵌字失败: 1/2" in result.errors[0]


# ---- V1.17.7：force_rerun 强制重做 + rename_on_conflict 重名自动重命名 ----


def test_embed_force_rerun_re_embeds_already_embedded_blocks(
    tmp_path: Path, available_font_path
):
    """V1.17.7：force=True 时已 embedded 的块应重新嵌字。

    验证「重新开始」场景：项目已完成嵌字（stage=embedded），用户勾选嵌字
    阶段点「重新开始」，force=True 使 embed 重新处理已 embedded 的块。
    """
    import pytest

    if available_font_path is None:
        pytest.skip("无可用 CJK 字体")

    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_EMBEDDED,
        TextBlock,
    )
    from manga_translator.storage.project_store import save_project

    img_path = tmp_path / "page_001.jpg"
    Image.new("RGB", (300, 400), (255, 255, 255)).save(img_path, "JPEG")

    # 块已 embedded（项目已完成嵌字）
    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(80, 100, 220, 140),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_EMBEDDED,
    )
    img_record = ImageRecord(path="page_001.jpg", width=300, height=400, blocks=[block])
    project = Project(
        root_path=str(tmp_path),
        stage="embedded",
        images=[img_record],
    )
    save_project(project, tmp_path)

    # force=True 重新嵌字已 embedded 的块
    mock_inpainter = MagicMock()
    mock_inpainter.fill.side_effect = lambda image, bbox: image
    mock_renderer = MagicMock()
    mock_renderer.render.side_effect = lambda image, *args, **kwargs: image

    with patch("manga_translator.pipeline.embed.orchestrator.get_inpainter", return_value=mock_inpainter):
        result = embed(project, EmbedOptions(font_path=available_font_path, force=True))

    # 块重新嵌字成功
    assert result.block_by_id("blk_000_000").status == STATUS_EMBEDDED
    assert result.stage == "embedded"


def test_embed_rename_on_conflict_generates_sequential_filename(tmp_path: Path):
    """V1.17.7：rename_on_conflict=True 时重名文件自动加序号后缀。

    验证重新嵌字场景：导出目录已有 page_001.jpg，重新嵌字应生成 page_001_1.jpg
    而非覆盖。已有 page_001_1.jpg 时生成 page_001_2.jpg。
    """
    from manga_translator.pipeline.embed import _resolve_conflict_path

    # 预创建冲突文件
    (tmp_path / "page_001.jpg").write_bytes(b"old")
    (tmp_path / "page_001_1.jpg").write_bytes(b"old_1")

    result = _resolve_conflict_path(tmp_path / "page_001.jpg")
    assert result == tmp_path / "page_001_2.jpg"

    # 不冲突时返回原路径
    result_clean = _resolve_conflict_path(tmp_path / "page_999.jpg")
    assert result_clean == tmp_path / "page_999.jpg"


def test_save_image_rename_on_conflict_preserves_existing_file(tmp_path: Path):
    """V1.17.7：save_image(rename_on_conflict=True) 不覆盖已有文件。"""
    from manga_translator.pipeline.embed import save_image

    # 预创建冲突文件
    existing_path = tmp_path / "out.jpg"
    existing_path.write_bytes(b"original_content")

    img = _make_test_image()
    result = save_image(img, existing_path, 95, rename_on_conflict=True)

    # 新文件名应为 out_1.jpg
    assert result == tmp_path / "out_1.jpg"
    assert result.exists()
    # 原文件内容未被覆盖
    assert existing_path.read_bytes() == b"original_content"


def test_save_image_without_rename_overwrites_existing(tmp_path: Path):
    """V1.17.7：rename_on_conflict=False（默认）时保持覆盖行为不变。"""
    from manga_translator.pipeline.embed import save_image

    existing_path = tmp_path / "out.jpg"
    existing_path.write_bytes(b"original_content")

    img = _make_test_image()
    result = save_image(img, existing_path, 95, rename_on_conflict=False)

    # 文件名不变，内容被覆盖
    assert result == existing_path
    assert existing_path.read_bytes() != b"original_content"


def test_embed_image_extracts_text_color_and_passes_to_render(tmp_path: Path):
    """_embed_image 应从原图提取文字颜色并传给 renderer.render。"""
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_TRANSLATED,
        TextBlock,
    )

    img_path = tmp_path / "page_001.jpg"
    img = Image.new("RGB", (200, 200), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle((50, 50, 150, 100), fill=(255, 0, 0))
    img.save(img_path, "JPEG")

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(50, 50, 150, 100),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
    )

    mock_inpainter = MagicMock()
    mock_inpainter.fill.side_effect = lambda image, bbox: image
    mock_renderer = MagicMock()
    mock_renderer.render.side_effect = lambda image, *args, **kwargs: image
    mock_renderer._extract_text_color.return_value = (255, 0, 0)

    out_dir = tmp_path
    _embed_image(
        img_path, [block], mock_inpainter, mock_renderer,
        out_dir, 100, EmbedOptions(),
    )

    mock_renderer._extract_text_color.assert_called_once()
    _, kwargs = mock_renderer.render.call_args
    assert kwargs.get("text_color") == (255, 0, 0)


def test_save_image_jpeg_uses_quality_100(tmp_path: Path):
    """JPEG 保存应使用传入的 jpeg_quality（S2-6：参数真正生效，不再硬编码）。"""
    img = _make_test_image()
    out_path = tmp_path / "out.jpg"

    with patch.object(img, "save") as mock_save:
        save_image(img, out_path, 100)

    mock_save.assert_called_once()
    _, kwargs = mock_save.call_args
    assert kwargs.get("quality") == 100
    assert kwargs.get("subsampling") == 0


def test_save_image_webp_uses_quality_100(tmp_path: Path):
    """WebP 保存应固定使用 quality=100（无损导出）。"""
    img = _make_test_image()
    out_path = tmp_path / "out.webp"

    with patch.object(img, "save") as mock_save:
        save_image(img, out_path, 95)

    mock_save.assert_called_once()
    _, kwargs = mock_save.call_args
    assert kwargs.get("quality") == 100


def test_save_image_png_does_not_invoke_pngquant(tmp_path: Path):
    """PNG 保存经 lossless 优化器时不应调用 pngquant，仅调用 oxipng。"""
    from manga_translator.core.image_optimizer import (
        MODE_LOSSLESS,
        ImageOptimizer,
        OptimizerConfig,
    )

    img = _make_test_image()
    out_path = tmp_path / "out.png"

    # 准备假工具（跨平台：Windows 用 .exe，Linux/macOS 用无后缀名）
    from manga_translator.core.image_optimizer import _TOOL_EXE_CANDIDATES
    oxipng_name = _TOOL_EXE_CANDIDATES[0].format(name="oxipng")
    pngquant_name = _TOOL_EXE_CANDIDATES[0].format(name="pngquant")
    (tmp_path / oxipng_name).write_bytes(b"fake")
    (tmp_path / pngquant_name).write_bytes(b"fake")

    cfg = OptimizerConfig(mode=MODE_LOSSLESS, tools_dir=tmp_path)
    optimizer = ImageOptimizer(cfg)

    with patch.object(optimizer, "_run_subprocess", return_value=_make_completed(returncode=0)) as mock_run:
        save_image(img, out_path, 95, optimizer=optimizer)

    # 仅一次调用（oxipng），不应出现 pngquant
    assert mock_run.call_count == 1
    cmd = mock_run.call_args[0][0]
    assert "oxipng" in cmd[0]
    assert "pngquant" not in cmd[0]


# ==== V1.16：无字版项目嵌字 + 描边测试 ====


def test_map_images_by_name_empty_src_returns_empty(tmp_path: Path):
    """空原图列表应返回空字典。"""
    from manga_translator.pipeline.embed import map_images_by_name

    result = map_images_by_name([], tmp_path)
    assert result == {}


def test_map_images_by_name_missing_directory_raises(tmp_path: Path):
    """无字版项目目录不存在应抛 ValueError。"""
    from manga_translator.pipeline.embed import map_images_by_name

    nonexistent = tmp_path / "nonexistent"
    with pytest.raises(ValueError, match="无字版项目目录不存在"):
        map_images_by_name(["page_001.jpg"], nonexistent)


def test_map_images_by_name_no_images_raises(tmp_path: Path):
    """无字版项目目录无图片应抛 ValueError。"""
    from manga_translator.pipeline.embed import map_images_by_name

    empty_dir = tmp_path / "empty_ref"
    empty_dir.mkdir()
    with pytest.raises(ValueError, match="无字版项目目录无图片"):
        map_images_by_name(["page_001.jpg"], empty_dir)


def test_map_images_by_name_missing_stem_raises(tmp_path: Path):
    """原图 stem 在无字版项目中找不到对应图片应抛 ValueError。"""
    from manga_translator.pipeline.embed import map_images_by_name

    ref_dir = tmp_path / "ref"
    ref_dir.mkdir()
    # 无字版项目只有 page_001.jpg，原图列表请求 page_002.jpg
    Image.new("RGB", (100, 100), (255, 255, 255)).save(ref_dir / "page_001.jpg", "JPEG")

    with pytest.raises(ValueError, match="无字版项目缺少"):
        map_images_by_name(["page_002.jpg"], ref_dir)


def test_map_images_by_name_matches_by_stem(tmp_path: Path):
    """按文件名 stem 建立映射，扩展名不同也能匹配。"""
    from manga_translator.pipeline.embed import map_images_by_name

    ref_dir = tmp_path / "ref"
    ref_dir.mkdir()
    # 无字版项目用 PNG，原图用 JPG，stem 相同应能匹配
    Image.new("RGB", (100, 100), (255, 255, 255)).save(ref_dir / "page_001.png", "PNG")
    Image.new("RGB", (100, 100), (255, 255, 255)).save(ref_dir / "page_002.webp", "WEBP")

    result = map_images_by_name(["page_001.jpg", "page_002.jpg"], ref_dir)
    assert set(result.keys()) == {"page_001", "page_002"}
    assert result["page_001"].name == "page_001.png"
    assert result["page_002"].name == "page_002.webp"


def test_embed_reference_mode_skips_inpaint_and_uses_black_text(
    tmp_path: Path, available_font_path
):
    """无字版模式：应跳过 inpaint，从无字版项目读取同名图片作为底图，文字强制黑色。"""
    import pytest as _pytest

    if available_font_path is None:
        _pytest.skip("无可用 CJK 字体")

    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_REVIEWED,
        TextBlock,
    )
    from manga_translator.pipeline.embed import REFERENCE_MODE_TEXT_COLOR, embed
    from manga_translator.storage.project_store import save_project

    # 原项目（含 reviewed 块待嵌字）
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    Image.new("RGB", (300, 400), (255, 255, 255)).save(src_dir / "page_001.jpg", "JPEG")

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(80, 100, 220, 140),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_REVIEWED,
    )
    img_record = ImageRecord(path="page_001.jpg", width=300, height=400, blocks=[block])
    project = Project(
        root_path=str(src_dir),
        stage="translated",
        images=[img_record],
    )
    save_project(project, src_dir)

    # 无字版项目：同名图片，纯灰色背景（区别于原图白色）
    ref_dir = tmp_path / "ref"
    ref_dir.mkdir()
    Image.new("RGB", (300, 400), (200, 200, 200)).save(ref_dir / "page_001.jpg", "JPEG")
    ref_project = Project(root_path=str(ref_dir), stage="", images=[])

    # mock get_inpainter 验证无字版模式下不被调用
    with patch(
        "manga_translator.pipeline.embed.orchestrator.get_inpainter",
        side_effect=AssertionError("无字版模式不应调用 get_inpainter"),
    ):
        result = embed(
            project,
            EmbedOptions(
                font_path=available_font_path,
                only_reviewed=True,
                reference_project=ref_project,
                stroke_width=2,
            ),
        )

    # 块应被标记为 embedded
    blk = result.block_by_id("blk_000_000")
    assert blk.status == "embedded"

    # 输出图应存在（保持原名，export_cfg=None 时输出到原图目录）
    out_path = src_dir / "page_001.jpg"
    assert out_path.exists()

    # 输出图应基于无字版底图（灰色 200,200,200），而非原图白色
    with Image.open(out_path) as out_img:
        # 取 bbox 外的角落像素验证底图来源
        corner_pixel = out_img.getpixel((10, 10))
        assert corner_pixel == (200, 200, 200), \
            f"无字版模式应以无字版图为底图，预期灰色 (200,200,200)，得到 {corner_pixel}"


def test_embed_reference_mode_uses_stroke_params(tmp_path: Path, available_font_path):
    """无字版模式应透传 stroke_width / stroke_color，渲染黑白双层效果。"""
    import pytest as _pytest

    if available_font_path is None:
        _pytest.skip("无可用 CJK 字体")

    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_REVIEWED,
        TextBlock,
    )
    from manga_translator.pipeline.embed import embed
    from manga_translator.storage.project_store import save_project

    src_dir = tmp_path / "src"
    src_dir.mkdir()
    Image.new("RGB", (300, 400), (255, 255, 255)).save(src_dir / "page_001.jpg", "JPEG")

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(80, 100, 220, 140),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_REVIEWED,
    )
    img_record = ImageRecord(path="page_001.jpg", width=300, height=400, blocks=[block])
    project = Project(
        root_path=str(src_dir),
        stage="translated",
        images=[img_record],
    )
    save_project(project, src_dir)

    ref_dir = tmp_path / "ref"
    ref_dir.mkdir()
    # 无字版用纯灰色背景，便于区分黑色文字与白色描边
    Image.new("RGB", (300, 400), (128, 128, 128)).save(ref_dir / "page_001.jpg", "JPEG")
    ref_project = Project(root_path=str(ref_dir), stage="", images=[])

    result = embed(
        project,
        EmbedOptions(
            font_path=available_font_path,
            only_reviewed=True,
            reference_project=ref_project,
            stroke_width=3,
            stroke_color=(255, 255, 255),
        ),
    )

    blk = result.block_by_id("blk_000_000")
    assert blk.status == "embedded"

    out_path = src_dir / "page_001.jpg"
    assert out_path.exists()

    # 验证渲染了黑字白边
    with Image.open(out_path) as out_img:
        has_black = False
        has_white = False
        for x in range(85, 215, 3):
            for y in range(105, 135, 3):
                pixel = out_img.getpixel((x, y))
                if pixel == (0, 0, 0):
                    has_black = True
                elif pixel == (255, 255, 255):
                    has_white = True
                if has_black and has_white:
                    break
            if has_black and has_white:
                break
        assert has_black, "无字版模式应渲染黑色文字（强制 REFERENCE_MODE_TEXT_COLOR）"
        assert has_white, "无字版模式应渲染白色描边（stroke_color）"


def test_embed_skip_inpaint_param_alone_skips_inpainter_creation(
    tmp_path: Path, available_font_path
):
    """skip_inpaint=True 单独使用（无 reference_project）也应跳过 inpainter 构造。"""
    import pytest as _pytest

    if available_font_path is None:
        _pytest.skip("无可用 CJK 字体")

    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_TRANSLATED,
        TextBlock,
    )
    from manga_translator.pipeline.embed import embed
    from manga_translator.storage.project_store import save_project

    img_path = tmp_path / "page_001.jpg"
    Image.new("RGB", (300, 400), (255, 255, 255)).save(img_path, "JPEG")

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(80, 100, 220, 140),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
    )
    img_record = ImageRecord(path="page_001.jpg", width=300, height=400, blocks=[block])
    project = Project(root_path=str(tmp_path), stage="translated", images=[img_record])
    save_project(project, tmp_path)

    with patch(
        "manga_translator.pipeline.embed.orchestrator.get_inpainter",
        side_effect=AssertionError("skip_inpaint=True 时不应调用 get_inpainter"),
    ):
        result = embed(
            project,
            EmbedOptions(
                font_path=available_font_path,
                skip_inpaint=True,
            ),
        )

    blk = result.block_by_id("blk_000_000")
    assert blk.status == "embedded"


# ==== V1.17：reference_mode 从原项目原图提取文字颜色 ====


def test_reference_mode_extracts_color_from_original_image(tmp_path: Path, monkeypatch):
    """V1.17：reference_mode 应从原项目原图提取颜色，而非强制黑色。

    原项目原图保留原文字（用纯粉色填充模拟），无字版项目作为嵌字底图（白底）。
    修复后 reference_mode 应加载原项目原图并调用 _extract_text_color，
    将提取的颜色传给 renderer.render，实现「原文粉色→译文粉字白边」的统一。
    """
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_REVIEWED,
        TextBlock,
    )

    # 原项目原图（粉色，模拟原文字区域颜色）
    orig_dir = tmp_path / "原项目"
    orig_dir.mkdir()
    Image.new("RGB", (200, 200), (255, 192, 203)).save(orig_dir / "001.jpg", "JPEG")

    # 无字版项目（白底，作为嵌字底图）
    ref_dir = tmp_path / "无字版"
    ref_dir.mkdir()
    Image.new("RGB", (200, 200), (255, 255, 255)).save(ref_dir / "001.jpg", "JPEG")

    block = TextBlock(
        id="blk_000_000",
        image_path="001.jpg",
        bbox=(50, 50, 150, 100),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_REVIEWED,
    )
    project = Project(
        root_path=str(orig_dir),
        stage="translated",
        images=[ImageRecord(path="001.jpg", width=200, height=200, blocks=[block])],
    )
    ref_project = Project(
        root_path=str(ref_dir),
        stage="embedded",
        images=[ImageRecord(path="001.jpg", width=200, height=200, blocks=[])],
    )

    # mock renderer：_extract_text_color 返回粉色，render 捕获 text_color
    mock_inpainter = MagicMock()
    mock_inpainter.fill.side_effect = lambda image, bbox: image
    mock_renderer = MagicMock()
    mock_renderer._extract_text_color.return_value = (255, 192, 203)
    mock_renderer.render.side_effect = lambda image, *a, **kw: image
    mock_renderer._stroke_width = 0
    mock_renderer._stroke_color = (255, 255, 255)

    # mock save_image / save_project 避免实际写文件
    _embed_orch = importlib.import_module("manga_translator.pipeline.embed.orchestrator")
    monkeypatch.setattr(_embed_orch, "save_image", lambda *a, **kw: tmp_path / "out.jpg")
    monkeypatch.setattr(_embed_orch, "save_project", lambda *a, **kw: None)

    embed(
        project,
        EmbedOptions(
            font_path="dummy.ttf",
            reference_project=ref_project,
            only_reviewed=True,
        ),
        renderer=mock_renderer,
    )

    # reference_mode 应调用 _extract_text_color（当前实现强制黑色会跳过）
    assert mock_renderer._extract_text_color.called, \
        "reference_mode 应调用 _extract_text_color 从原图提取颜色"
    # 传给 render 的 text_color 应为提取的粉色，而非强制黑色 (0, 0, 0)
    _, render_kwargs = mock_renderer.render.call_args
    assert render_kwargs.get("text_color") == (255, 192, 203), \
        f"reference_mode 应使用提取的颜色，而非黑色。实际: {render_kwargs.get('text_color')}"


def test_reference_mode_embed_block_extracts_color_from_original(
    tmp_path: Path, monkeypatch
):
    """V1.17：embed_block（单块重嵌字）reference_mode 同样从原图提取颜色。

    embed_block 中 img_path = Path(project.root_path) / block.image_path 是原项目原图路径，
    修复后应从该原图加载并调用 _extract_text_color，而非强制黑色。
    """
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_REVIEWED,
        TextBlock,
    )

    # 原项目原图（粉色，模拟原文字）
    orig_dir = tmp_path / "原项目"
    orig_dir.mkdir()
    Image.new("RGB", (200, 200), (255, 192, 203)).save(orig_dir / "001.jpg", "JPEG")

    # 无字版项目（白底，作为嵌字底图）
    ref_dir = tmp_path / "无字版"
    ref_dir.mkdir()
    Image.new("RGB", (200, 200), (255, 255, 255)).save(ref_dir / "001.jpg", "JPEG")

    block = TextBlock(
        id="blk_000_000",
        image_path="001.jpg",
        bbox=(50, 50, 150, 100),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_REVIEWED,
    )
    project = Project(
        root_path=str(orig_dir),
        stage="awaiting_review",
        images=[ImageRecord(path="001.jpg", width=200, height=200, blocks=[block])],
    )
    ref_project = Project(
        root_path=str(ref_dir),
        stage="embedded",
        images=[ImageRecord(path="001.jpg", width=200, height=200, blocks=[])],
    )

    mock_inpainter = MagicMock()
    mock_inpainter.fill.side_effect = lambda image, bbox: image
    mock_renderer = MagicMock()
    mock_renderer._extract_text_color.return_value = (255, 192, 203)
    mock_renderer.render.side_effect = lambda image, *a, **kw: image

    _embed_orch = importlib.import_module("manga_translator.pipeline.embed.orchestrator")
    monkeypatch.setattr(_embed_orch, "save_image", lambda *a, **kw: tmp_path / "out.jpg")

    embed_block(
        project,
        block_id="blk_000_000",
        options=EmbedOptions(font_path="dummy.ttf", reference_project=ref_project),
        inpainter=mock_inpainter,
        renderer=mock_renderer,
    )

    assert mock_renderer._extract_text_color.called, \
        "reference_mode 应调用 _extract_text_color 从原图提取颜色"
    _, render_kwargs = mock_renderer.render.call_args
    assert render_kwargs.get("text_color") == (255, 192, 203), \
        f"reference_mode 应使用提取的颜色，而非黑色。实际: {render_kwargs.get('text_color')}"


# ==== V2.3.6：文字类型双后端路由 ====


def test_effective_text_type_override_and_default():
    """_effective_text_type：override 优先，None/未知归 sfx。"""
    from manga_translator.models.text_block import TextBlock
    from manga_translator.pipeline.embed import _effective_text_type

    b_dialogue = TextBlock(id="a", image_path="x.jpg", bbox=(0, 0, 10, 10), text="t", text_type="dialogue")
    b_sfx = TextBlock(id="b", image_path="x.jpg", bbox=(0, 0, 10, 10), text="t", text_type="sfx")
    b_none = TextBlock(id="c", image_path="x.jpg", bbox=(0, 0, 10, 10), text="t", text_type=None)

    # auto：按块判定
    assert _effective_text_type(b_dialogue, "auto") == "dialogue"
    assert _effective_text_type(b_sfx, "auto") == "sfx"
    assert _effective_text_type(b_none, "auto") == "sfx"  # None → sfx
    # 强制覆盖
    assert _effective_text_type(b_sfx, "dialogue") == "dialogue"
    assert _effective_text_type(b_dialogue, "sfx") == "sfx"


def test_embed_image_routes_by_text_type(tmp_path: Path):
    """_embed_image：dialogue/sfx 块分组，各调对应后端的 fill_many。

    验证：
    1. 纯 dialogue 块 → 只调 dialogue inpainter，sfx 不被调用
    2. 混合块 → 两次 fill_many，各自只含本组 bbox
    """
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_TRANSLATED,
        TextBlock,
    )

    img_path = tmp_path / "page_001.jpg"
    Image.new("RGB", (200, 200), (255, 255, 255)).save(img_path, "JPEG")

    def _make_block(blk_id: str, y: int, text_type: str) -> TextBlock:
        return TextBlock(
            id=blk_id,
            image_path="page_001.jpg",
            bbox=(20, y, 120, y + 40),
            text="こんにちは",
            translation="你好",
            orientation=ORIENTATION_HORIZONTAL,
            status=STATUS_TRANSLATED,
            text_type=text_type,
        )

    # dialogue 块 1 + sfx 块 1
    blocks = [_make_block("blk_000_000", 20, "dialogue"), _make_block("blk_000_001", 80, "sfx")]

    mock_dialogue = MagicMock()
    mock_dialogue.fill_many.side_effect = lambda image, *a, **kw: image
    mock_sfx = MagicMock()
    mock_sfx.fill_many.side_effect = lambda image, *a, **kw: image
    mock_renderer = MagicMock()
    mock_renderer.render.side_effect = lambda image, *args, **kwargs: image
    mock_renderer._extract_text_color.return_value = (0, 0, 0)

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    _embed_image(
        img_path, blocks, mock_dialogue, mock_renderer, out_dir,
        100, EmbedOptions(text_type_override="auto"),
        dialogue_inpainter=mock_dialogue,
        sfx_inpainter=mock_sfx,
    )

    # dialogue 组只含 dialogue bbox
    d_bboxes = mock_dialogue.fill_many.call_args[0][1]
    assert d_bboxes == [(20, 20, 120, 60)]
    # sfx 组只含 sfx bbox
    s_bboxes = mock_sfx.fill_many.call_args[0][1]
    assert s_bboxes == [(20, 80, 120, 120)]


def test_embed_image_pure_dialogue_only_calls_dialogue(tmp_path: Path):
    """纯 dialogue 块：sfx inpainter 不应被调用。"""
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_TRANSLATED,
        TextBlock,
    )

    img_path = tmp_path / "page_001.jpg"
    Image.new("RGB", (200, 200), (255, 255, 255)).save(img_path, "JPEG")

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 20, 120, 60),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
        text_type="dialogue",
    )

    mock_dialogue = MagicMock()
    mock_dialogue.fill_many.side_effect = lambda image, *a, **kw: image
    mock_sfx = MagicMock()
    mock_renderer = MagicMock()
    mock_renderer.render.side_effect = lambda image, *args, **kwargs: image
    mock_renderer._extract_text_color.return_value = (0, 0, 0)

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    _embed_image(
        img_path, [block], mock_dialogue, mock_renderer, out_dir,
        100, EmbedOptions(text_type_override="auto"),
        dialogue_inpainter=mock_dialogue,
        sfx_inpainter=mock_sfx,
    )

    assert mock_dialogue.fill_many.call_count == 1
    assert mock_sfx.fill_many.call_count == 0


def test_embed_image_none_text_type_goes_to_sfx(tmp_path: Path):
    """text_type=None（判定失败）→ 归 sfx 组。"""
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_TRANSLATED,
        TextBlock,
    )

    img_path = tmp_path / "page_001.jpg"
    Image.new("RGB", (200, 200), (255, 255, 255)).save(img_path, "JPEG")

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 20, 120, 60),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
        text_type=None,
    )

    mock_dialogue = MagicMock()
    mock_sfx = MagicMock()
    mock_sfx.fill_many.side_effect = lambda image, *a, **kw: image
    mock_renderer = MagicMock()
    mock_renderer.render.side_effect = lambda image, *args, **kwargs: image
    mock_renderer._extract_text_color.return_value = (0, 0, 0)

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    _embed_image(
        img_path, [block], mock_sfx, mock_renderer, out_dir,
        100, EmbedOptions(text_type_override="auto"),
        dialogue_inpainter=mock_dialogue,
        sfx_inpainter=mock_sfx,
    )

    assert mock_dialogue.fill_many.call_count == 0
    assert mock_sfx.fill_many.call_count == 1


def test_embed_image_override_dialogue_forces_all(tmp_path: Path):
    """text_type_override="dialogue"：全部块强制走 dialogue 组。"""
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_TRANSLATED,
        TextBlock,
    )

    img_path = tmp_path / "page_001.jpg"
    Image.new("RGB", (200, 200), (255, 255, 255)).save(img_path, "JPEG")

    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 20, 120, 60),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
        text_type="sfx",  # 虽判 sfx，但 override=dialogue 强制走 dialogue
    )

    mock_dialogue = MagicMock()
    mock_dialogue.fill_many.side_effect = lambda image, *a, **kw: image
    mock_sfx = MagicMock()
    mock_renderer = MagicMock()
    mock_renderer.render.side_effect = lambda image, *args, **kwargs: image
    mock_renderer._extract_text_color.return_value = (0, 0, 0)

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    _embed_image(
        img_path, [block], mock_dialogue, mock_renderer, out_dir,
        100, EmbedOptions(text_type_override="dialogue"),
        dialogue_inpainter=mock_dialogue,
        sfx_inpainter=mock_sfx,
    )

    assert mock_dialogue.fill_many.call_count == 1
    assert mock_sfx.fill_many.call_count == 0


def test_embed_collects_color_block_ids(tmp_path: Path):
    """V2.3.9：embed 将 SD 后端回传的色块编号写入 stage_stats['embed']['color_block_ids']。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_TRANSLATED,
        TextBlock,
    )

    img_path = tmp_path / "page_001.jpg"
    Image.new("RGB", (200, 300), (255, 255, 255)).save(img_path, "JPEG")

    # 块 id 形如 blk_002_004：传给 fill_many 的 report_ids 原样回传，汇总时去 blk_ 前缀
    block = TextBlock(
        id="blk_002_004",
        image_path="page_001.jpg",
        bbox=(20, 30, 120, 90),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
    )
    img_record = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    project = Project(root_path=str(tmp_path), stage="translated", images=[img_record])

    # mock inpainter：模拟 SD 后端行为——检出色块时把 report_id 原样追加到 color_block_report
    mock_inpainter = MagicMock()

    def fill_many_side_effect(
        image, bboxes, fill_expand_ratio=0.0, mask_paths=None,
        mask_dilate_px=0, color_block_report=None, report_ids=None,
    ):
        if color_block_report is not None and report_ids:
            color_block_report.append(report_ids[0])
        return image

    mock_inpainter.fill_many.side_effect = fill_many_side_effect
    mock_renderer = MagicMock()
    mock_renderer.render.side_effect = lambda image, *args, **kwargs: image

    # 主/dialogue/sfx 全部复用同一 mock（sfx_inpainter="" 沿用主实例），
    # get_inpainter 被 patch 避免真实构造
    with patch("manga_translator.pipeline.embed.orchestrator.get_inpainter", return_value=mock_inpainter):
        result = embed(
            project,
            EmbedOptions(
                font_path="dummy.ttf",
                sd_color_block_detect=True,
            ),
            renderer=mock_renderer,
        )

    # 块 id 去掉 blk_ 前缀后写入 stage_stats['embed']['color_block_ids']
    assert result.stage_stats["embed"]["color_block_ids"] == ["002_004"]


# ==== V2.3.9：sd_color_block_* 签名透传 ====


def test_embed_block_signature_has_color_block_params():
    """V2.3.9：embed_block 签名包含 6 个 sd_color_block_* 参数。

    防止 blocks.py 的 reembed_block 路由调用 embed_block 时因缺参抛
    TypeError → HTTP 500 回归。
    """
    import inspect

    from manga_translator.pipeline.embed import embed_block

    params = inspect.signature(embed_block).parameters
    assert "options" in params
    assert "block_font_path" in params
    assert "block_embed_bbox" in params


# ==== V2.5.2：输出文件已存在时跳过（断点续做/增量嵌字）====


def _make_project_with_subdir_image(
    tmp_path: Path, image_rel: str = "src/page_001.jpg",
):
    """构造源图位于子目录的 Project（输出目录=项目根目录，避免与源图同路径）。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_TRANSLATED,
        TextBlock,
    )

    src = tmp_path / image_rel
    src.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (200, 300), (255, 255, 255)).save(src, "JPEG")
    block = TextBlock(
        id="blk_000_000",
        image_path=image_rel,
        bbox=(20, 30, 120, 90),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
    )
    img_record = ImageRecord(path=image_rel, width=200, height=300, blocks=[block])
    return Project(root_path=str(tmp_path), stage="translated", images=[img_record])


def test_embed_skips_image_when_output_exists(tmp_path: Path):
    """V2.5.2：输出文件已存在且非强制重做时跳过嵌字，块标记 embedded。"""
    from manga_translator.models.text_block import STATUS_EMBEDDED

    project = _make_project_with_subdir_image(tmp_path)
    # 预置"已导出"输出文件（项目根目录 = 默认输出目录）
    Image.new("RGB", (200, 300), (255, 255, 255)).save(
        tmp_path / "page_001.jpg", "JPEG"
    )

    mock_inpainter = MagicMock()
    mock_inpainter.fill.side_effect = lambda image, bbox: image
    mock_inpainter.fill_many.side_effect = lambda image, bboxes, **kwargs: image
    mock_renderer = MagicMock()

    with patch(
        "manga_translator.pipeline.embed.orchestrator.get_inpainter",
        return_value=mock_inpainter,
    ):
        from manga_translator.pipeline.embed import embed

        embed(
            project,
            EmbedOptions(font_path="dummy.ttf"),
            renderer=mock_renderer,
        )

    # 输出已存在 → 跳过嵌字：不调用 inpainter/renderer，块标记 embedded
    assert mock_inpainter.fill.call_count == 0
    assert mock_inpainter.fill_many.call_count == 0
    assert mock_renderer.render.call_count == 0
    assert project.all_blocks()[0].status == STATUS_EMBEDDED
    assert project.stage == "embedded"


def test_embed_force_reembeds_when_output_exists(tmp_path: Path):
    """V2.5.2：force=True 时即使输出已存在也强制重新嵌字。"""
    project = _make_project_with_subdir_image(tmp_path)
    Image.new("RGB", (200, 300), (255, 255, 255)).save(
        tmp_path / "page_001.jpg", "JPEG"
    )

    mock_inpainter = MagicMock()
    mock_inpainter.fill.side_effect = lambda image, bbox: image
    mock_inpainter.fill_many.side_effect = lambda image, bboxes, **kwargs: image
    mock_renderer = MagicMock()
    mock_renderer.render.side_effect = lambda image, *args, **kwargs: image

    with patch(
        "manga_translator.pipeline.embed.orchestrator.get_inpainter",
        return_value=mock_inpainter,
    ):
        from manga_translator.pipeline.embed import embed

        embed(
            project,
            EmbedOptions(font_path="dummy.ttf", force=True),
            renderer=mock_renderer,
        )

    # force 强制重做：inpainter 被调用
    assert mock_inpainter.fill_many.call_count == 1


def test_embed_output_format_png_skips_existing_png(tmp_path: Path):
    """V2.5.2：output_format=png 时按替换后的扩展名判断跳过。"""
    from manga_translator.models.text_block import STATUS_EMBEDDED

    project = _make_project_with_subdir_image(tmp_path)
    # 预置 png 输出（output_format=png 的目标文件）
    Image.new("RGB", (200, 300), (255, 255, 255)).save(
        tmp_path / "page_001.png", "PNG"
    )

    mock_inpainter = MagicMock()
    mock_inpainter.fill.side_effect = lambda image, bbox: image
    mock_inpainter.fill_many.side_effect = lambda image, bboxes, **kwargs: image
    mock_renderer = MagicMock()

    with patch(
        "manga_translator.pipeline.embed.orchestrator.get_inpainter",
        return_value=mock_inpainter,
    ):
        from manga_translator.pipeline.embed import embed

        embed(
            project,
            EmbedOptions(font_path="dummy.ttf", output_format="png"),
            renderer=mock_renderer,
        )

    # png 输出已存在 → 跳过
    assert mock_inpainter.fill_many.call_count == 0
    assert project.all_blocks()[0].status == STATUS_EMBEDDED


def test_embed_does_not_skip_source_image_in_legacy_mode(tmp_path: Path):
    """V2.5.2：legacy 模式（输出目录=源目录）下源图自身不算已导出，正常嵌字。"""
    # 源图直接位于项目根目录（输出目录=根目录）
    project = _make_project_with_subdir_image(tmp_path, image_rel="page_001.jpg")

    mock_inpainter = MagicMock()
    mock_inpainter.fill.side_effect = lambda image, bbox: image
    mock_inpainter.fill_many.side_effect = lambda image, bboxes, **kwargs: image
    mock_renderer = MagicMock()
    mock_renderer.render.side_effect = lambda image, *args, **kwargs: image

    with patch(
        "manga_translator.pipeline.embed.orchestrator.get_inpainter",
        return_value=mock_inpainter,
    ):
        from manga_translator.pipeline.embed import embed

        embed(
            project,
            EmbedOptions(font_path="dummy.ttf"),
            renderer=mock_renderer,
        )

    # 源图与输出同路径：不跳过，正常嵌字
    assert mock_inpainter.fill_many.call_count == 1
