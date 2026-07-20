"""测试 embed 模块：save_image 与 embed 的 Phase 2 新参数。

覆盖点：
    - ICC 配置文件保留（JPEG / PNG）
    - output_format 路径解析（keep / jpeg / webp）
    - optimizer 调用与跳过
    - embed 透传 inpainter_models_dir / inpainter_device 给 create_inpainter
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

from manga_translator.pipeline.embed import embed, save_image


def _make_test_image() -> Image.Image:
    """创建 50x50 红色测试图。"""
    return Image.new("RGB", (50, 50), (255, 0, 0))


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
    """embed 应将 inpainter_models_dir / inpainter_device 透传给 create_inpainter。"""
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

    # mock create_inpainter 与 TextRenderer，让链路返回真实图片以便保存
    mock_inpainter = MagicMock()
    mock_inpainter.fill.side_effect = lambda image, bbox: image
    mock_renderer = MagicMock()
    mock_renderer.render.side_effect = lambda image, *args, **kwargs: image

    with patch(
        "manga_translator.pipeline.embed.create_inpainter",
        return_value=mock_inpainter,
    ) as mock_create:
        embed(
            project,
            font_path="dummy.ttf",
            inpainter_models_dir=Path("/tmp/models"),
            inpainter_device="cpu",
            renderer=mock_renderer,
        )

    mock_create.assert_called_once_with(
        "white",
        models_dir=Path("/tmp/models"),
        device="cpu",
    )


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
    from manga_translator.storage.project_store import output_dir, save_project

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

    result = embed(project, font_path=available_font_path, only_reviewed=True)

    # reviewed 块应 embedded，translated 块保持原状态
    blk1 = result.block_by_id("blk_000_001")
    blk2 = result.block_by_id("blk_000_002")
    assert blk1.status == "embedded"
    assert blk2.status == STATUS_TRANSLATED

    # 输出图存在
    assert (output_dir(tmp_path) / "page_001.jpg").exists()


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
    from manga_translator.storage.project_store import output_dir, save_project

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

    result = embed(project, font_path=available_font_path, only_reviewed=True)

    # translated 块未被嵌字，状态不变
    blk = result.block_by_id("blk_000_000")
    assert blk.status == STATUS_TRANSLATED
    # 但图片已复制到 out_dir
    assert (output_dir(tmp_path) / "page_001.jpg").exists()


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

    result = embed(project, font_path="dummy.ttf", only_reviewed=True)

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
    mock_inpainter = MagicMock()
    mock_inpainter.fill.side_effect = lambda image, bbox: (_ for _ in ()).throw(RuntimeError("inpainter boom"))
    mock_renderer = MagicMock()
    mock_renderer.render.side_effect = lambda image, *args, **kwargs: image

    with patch(
        "manga_translator.pipeline.embed.create_inpainter",
        return_value=mock_inpainter,
    ):
        result = embed(project, font_path="dummy.ttf", renderer=mock_renderer)

    # 块被标记为 failed
    blk = result.block_by_id("blk_000_000")
    assert blk.status == STATUS_FAILED
    assert blk.error is not None
    assert "inpainter boom" in blk.error
    # 但 project.stage 仍推进到 embedded（不阻塞流程）
    assert result.stage == "embedded"
