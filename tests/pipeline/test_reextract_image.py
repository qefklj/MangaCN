"""测试 reextract_image 与 reextract_all_images。

覆盖 spec v1.1-folder-and-pipeline-modularization 的 Task 31.5：
- reextract_image：单张重提替换 blocks、其他图不变、找不到图片抛异常
- reextract_all_images：批量重提所有图片
"""
from __future__ import annotations

import importlib
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from manga_translator.exceptions import MangaTranslatorError
from manga_translator.models.project import ImageRecord, Project
from manga_translator.models.text_block import (
    ORIENTATION_HORIZONTAL,
    STATUS_EXTRACTED,
    TextBlock,
)
from manga_translator.storage.project_store import save_project

# 通过 importlib 获取 extract 模块对象，避免 pipeline/__init__.py 的
# `from .extract import extract` 导致 patch 字符串解析拿到函数而非模块。
_extract_module = importlib.import_module("manga_translator.pipeline.extract")


@pytest.fixture
def project_with_two_images(tmp_path: Path) -> Project:
    """含 2 张图各 1 个块的项目，原图已创建。"""
    for name in ("page_001.jpg", "page_002.jpg"):
        Image.new("RGB", (200, 300), (255, 255, 255)).save(tmp_path / name, "JPEG")

    block1 = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(10, 20, 110, 80),
        text="原图1文字",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_EXTRACTED,
    )
    block2 = TextBlock(
        id="blk_001_000",
        image_path="page_002.jpg",
        bbox=(10, 20, 110, 80),
        text="原图2文字",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_EXTRACTED,
    )
    img1 = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block1])
    img2 = ImageRecord(path="page_002.jpg", width=200, height=300, blocks=[block2])
    proj = Project(
        root_path=str(tmp_path),
        stage="extracted",
        images=[img1, img2],
    )
    save_project(proj, tmp_path)
    return proj


# === SubTask 31.5: reextract_image 单张重提取 ===


def test_reextract_image_replaces_blocks_for_specified_image(
    project_with_two_images: Project, tmp_path: Path
):
    """reextract_image 替换指定图片的 blocks，其他图片不变。"""
    from manga_translator.pipeline.extract import reextract_image

    # mock _extract_image 内部 detector / ocr，返回新的 blocks
    new_blocks = [
        TextBlock(
            id="blk_000_000",
            image_path="page_001.jpg",
            bbox=(5, 10, 50, 60),
            text="新OCR结果",
            orientation=ORIENTATION_HORIZONTAL,
            status=STATUS_EXTRACTED,
        ),
        TextBlock(
            id="blk_000_001",
            image_path="page_001.jpg",
            bbox=(60, 10, 100, 60),
            text="新OCR结果2",
            orientation=ORIENTATION_HORIZONTAL,
            status=STATUS_EXTRACTED,
        ),
    ]
    with patch.object(
        _extract_module,
        "_extract_image",
        return_value=new_blocks,
    ):
        result = reextract_image(
            project_with_two_images,
            "page_001.jpg",
            MagicMock(),
            MagicMock(),
        )

    # page_001 的 blocks 已替换为 2 个新块
    page_001_blocks = result.images[0].blocks
    assert len(page_001_blocks) == 2
    assert page_001_blocks[0].text == "新OCR结果"
    assert page_001_blocks[1].text == "新OCR结果2"
    # page_002 的 blocks 不变（仍是 1 个旧块）
    page_002_blocks = result.images[1].blocks
    assert len(page_002_blocks) == 1
    assert page_002_blocks[0].text == "原图2文字"


def test_reextract_image_raises_when_image_not_found(
    project_with_two_images: Project,
):
    """reextract_image 找不到图片时抛 MangaTranslatorError。"""
    from manga_translator.pipeline.extract import reextract_image

    with pytest.raises(MangaTranslatorError, match="图片不在项目中"):
        reextract_image(
            project_with_two_images,
            "not_exist.jpg",
            MagicMock(),
            MagicMock(),
        )


def test_reextract_image_raises_when_image_file_missing(
    project_with_two_images: Project, tmp_path: Path
):
    """reextract_image 图片记录存在但文件不存在时抛 MangaTranslatorError。"""
    from manga_translator.pipeline.extract import reextract_image

    # 删除 page_001.jpg 文件
    (tmp_path / "page_001.jpg").unlink()

    with pytest.raises(MangaTranslatorError, match="图片文件不存在"):
        reextract_image(
            project_with_two_images,
            "page_001.jpg",
            MagicMock(),
            MagicMock(),
        )


def test_reextract_image_clears_mask_dirty(
    project_with_two_images: Project, tmp_path: Path
):
    """V2.0.4.4：reextract 重新生成 blocks，新 blocks 的 mask_dirty 默认 False。"""
    from manga_translator.pipeline.extract import reextract_image

    # 旧块标记 mask_dirty=True（模拟用户曾修改 bbox）
    project_with_two_images.images[0].blocks[0].mask_dirty = True
    save_project(project_with_two_images, tmp_path)

    # mock 新 blocks（默认 mask_dirty=False）
    new_blocks = [
        TextBlock(
            id="blk_000_000",
            image_path="page_001.jpg",
            bbox=(5, 10, 50, 60),
            text="新OCR结果",
            orientation=ORIENTATION_HORIZONTAL,
            status=STATUS_EXTRACTED,
            mask_dirty=False,
        ),
    ]
    with patch.object(_extract_module, "_extract_image", return_value=new_blocks):
        result = reextract_image(
            project_with_two_images,
            "page_001.jpg",
            MagicMock(),
            MagicMock(),
        )

    # 新 blocks 的 mask_dirty 为 False
    assert result.images[0].blocks[0].mask_dirty is False


def test_reextract_image_persists_after_reextract(
    project_with_two_images: Project, tmp_path: Path
):
    """reextract_image 替换 blocks 后立即 save_project 持久化。"""
    from manga_translator.pipeline.extract import reextract_image
    from manga_translator.storage.project_store import load_project

    new_blocks = [
        TextBlock(
            id="blk_000_000",
            image_path="page_001.jpg",
            bbox=(5, 10, 50, 60),
            text="持久化新结果",
            orientation=ORIENTATION_HORIZONTAL,
            status=STATUS_EXTRACTED,
        ),
    ]
    with patch.object(
        _extract_module,
        "_extract_image",
        return_value=new_blocks,
    ):
        reextract_image(
            project_with_two_images,
            "page_001.jpg",
            MagicMock(),
            MagicMock(),
        )

    # 重新加载 project，验证持久化
    reloaded = load_project(tmp_path)
    assert reloaded is not None
    assert reloaded.images[0].blocks[0].text == "持久化新结果"
    assert len(reloaded.images[0].blocks) == 1


def test_reextract_image_uses_project_orientation_override(
    project_with_two_images: Project,
):
    """reextract_image 未传 orientation_override 时沿用 project.orientation_override。"""
    from manga_translator.pipeline.extract import reextract_image

    # 给 project 设置 orientation_override
    project_with_two_images.orientation_override = "vertical"

    with patch.object(
        _extract_module,
        "_extract_image",
    ) as mock_extract:
        mock_extract.return_value = []
        reextract_image(
            project_with_two_images,
            "page_001.jpg",
            MagicMock(),
            MagicMock(),
        )

    # _extract_image 应被调用，且 orientation_override 参数为 "vertical"
    assert mock_extract.called
    _, kwargs = mock_extract.call_args
    assert kwargs.get("orientation_override") == "vertical"


# === reextract_all_images 测试 ===


def test_reextract_all_images_replaces_all_images_blocks(
    project_with_two_images: Project,
):
    """reextract_all_images 替换所有图片的 blocks。"""
    from manga_translator.pipeline.extract import reextract_all_images

    # mock _extract_image，根据 image_path 返回不同新 blocks
    def fake_extract(img_path, image_idx, rel_path, detector, ocr, orientation_override, ppocr_det=None, enable_skew_detection=False, skew_angle_threshold=5.0, corner_trim_ratio=0.2):
        return [
            TextBlock(
                id=f"blk_{image_idx:03d}_000",
                image_path=rel_path,
                bbox=(1, 2, 3, 4),
                text=f"新结果_{rel_path}",
                orientation=ORIENTATION_HORIZONTAL,
                status=STATUS_EXTRACTED,
            )
        ]

    with patch.object(
        _extract_module,
        "_extract_image",
        side_effect=fake_extract,
    ):
        result = reextract_all_images(
            project_with_two_images,
            MagicMock(),
            MagicMock(),
        )

    # 两张图的 blocks 都被替换
    assert result.images[0].blocks[0].text == "新结果_page_001.jpg"
    assert result.images[1].blocks[0].text == "新结果_page_002.jpg"


def test_reextract_all_images_isolates_single_image_failure(
    project_with_two_images: Project,
):
    """reextract_all_images 单张失败不阻塞其他图片。"""
    from manga_translator.pipeline.extract import reextract_all_images

    # mock _extract_image：page_001 抛异常，page_002 正常返回
    def fake_extract(img_path, image_idx, rel_path, detector, ocr, orientation_override, ppocr_det=None, enable_skew_detection=False, skew_angle_threshold=5.0, corner_trim_ratio=0.2):
        if "page_001" in str(img_path):
            raise MangaTranslatorError("模拟 OCR 失败")
        return [
            TextBlock(
                id=f"blk_{image_idx:03d}_000",
                image_path=rel_path,
                bbox=(1, 2, 3, 4),
                text=f"新结果_{rel_path}",
                orientation=ORIENTATION_HORIZONTAL,
                status=STATUS_EXTRACTED,
            )
        ]

    with patch.object(
        _extract_module,
        "_extract_image",
        side_effect=fake_extract,
    ):
        result = reextract_all_images(
            project_with_two_images,
            MagicMock(),
            MagicMock(),
        )

    # page_001 仍是旧 blocks（重提失败被捕获），page_002 已替换为新 blocks
    assert result.images[0].blocks[0].text == "原图1文字"
    assert result.images[1].blocks[0].text == "新结果_page_002.jpg"


# === V2.0.4.3：paddleocr/paddleocr_vl_manga 混合提取适配测试 ===
# V2.0.4.5：paddleocr_vl 已移除（与 paddleocr_vl_manga 重复），测试统一使用 manga 变体


def test_reextract_image_paddleocr_vl_manga_calls_hybrid(project_with_two_images):
    """reextract_image 对 VL 后端调用 _extract_image_hybrid。"""
    fake_detector = MagicMock()
    fake_ocr = MagicMock()
    fake_vl_engine = MagicMock()
    fake_vl_engine.recognize = MagicMock(return_value="VL新结果")

    new_blocks = [
        TextBlock(
            id="blk_000_000", image_path="page_001.jpg", bbox=(5, 10, 50, 60),
            text="VL新结果",
        ),
    ]

    with patch.object(
        _extract_module, "_extract_image_hybrid", return_value=new_blocks,
    ) as mock_hybrid:
        result = _extract_module.reextract_image(
            project_with_two_images,
            "page_001.jpg",
            detector=fake_detector,
            ocr=fake_ocr,
            ocr_backend="paddleocr_vl_manga",
            paddle_vl_engine=fake_vl_engine,
            vl_expand_ratio=0.1,
        )

    mock_hybrid.assert_called_once()
    _, kwargs = mock_hybrid.call_args
    assert kwargs["detector"] is fake_detector
    assert result.images[0].blocks[0].text == "VL新结果"
    assert result.images[1].blocks[0].text == "原图2文字"


def test_reextract_image_paddleocr_backend_calls_hybrid(project_with_two_images):
    """reextract_image 对 paddleocr 后端调用 _extract_image_hybrid。"""
    fake_detector = MagicMock()
    fake_ocr = MagicMock()
    fake_paddle_engine = MagicMock()
    fake_paddle_engine.recognize = MagicMock(return_value="Paddle新结果")

    new_blocks = [
        TextBlock(
            id="blk_000_000", image_path="page_001.jpg", bbox=(5, 10, 50, 60),
            text="Paddle新结果",
        ),
    ]

    with patch.object(
        _extract_module, "_extract_image_hybrid", return_value=new_blocks,
    ) as mock_hybrid:
        result = _extract_module.reextract_image(
            project_with_two_images,
            "page_001.jpg",
            detector=fake_detector,
            ocr=fake_ocr,
            ocr_backend="paddleocr",
            paddle_engine=fake_paddle_engine,
            vl_expand_ratio=0.1,
        )

    mock_hybrid.assert_called_once()
    _, kwargs = mock_hybrid.call_args
    assert kwargs["backend_name"] == "paddleocr"
    assert result.images[0].blocks[0].text == "Paddle新结果"


def test_reextract_image_manga_ocr_backend_calls_extract_image(project_with_two_images):
    """reextract_image 对 manga_ocr 后端仍调用 _extract_image（原有路径）。"""
    fake_detector = MagicMock()
    fake_ocr = MagicMock()

    new_blocks = [
        TextBlock(
            id="blk_000_000", image_path="page_001.jpg", bbox=(5, 10, 50, 60),
            text="manga-ocr结果",
        ),
    ]

    with patch.object(
        _extract_module, "_extract_image", return_value=new_blocks,
    ) as mock_extract_image, \
         patch.object(_extract_module, "_extract_image_hybrid") as mock_hybrid:
        result = _extract_module.reextract_image(
            project_with_two_images,
            "page_001.jpg",
            detector=fake_detector,
            ocr=fake_ocr,
            ocr_backend="manga_ocr",
        )

    mock_extract_image.assert_called_once()
    mock_hybrid.assert_not_called()
    assert result.images[0].blocks[0].text == "manga-ocr结果"


def test_reextract_image_vl_passes_vl_expand_ratio(project_with_two_images):
    """reextract_image 透传 vl_expand_ratio。"""
    fake_detector = MagicMock()
    fake_ocr = MagicMock()
    fake_vl_engine = MagicMock()

    with patch.object(
        _extract_module, "_extract_image_hybrid", return_value=[],
    ) as mock_hybrid:
        _extract_module.reextract_image(
            project_with_two_images,
            "page_001.jpg",
            detector=fake_detector,
            ocr=fake_ocr,
            ocr_backend="paddleocr_vl_manga",
            paddle_vl_engine=fake_vl_engine,
            vl_expand_ratio=0.3,
        )

    _, kwargs = mock_hybrid.call_args
    assert kwargs["expand_ratio"] == 0.3
