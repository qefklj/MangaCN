"""V2.0.4.2 / V2.0.4.3 / V2.0.4.5：PaddleOCR-VL 后端 reextract 单元测试。

覆盖 paddleocr_vl_manga 后端在 reextract_image / reextract_all_images 中的行为：
- reextract_image 替换指定图片的 blocks，并复用传入的 paddle_vl_engine
- reextract_image 找不到图片时抛 MangaTranslatorError
- reextract_image 图片文件缺失时抛 MangaTranslatorError
- reextract_image paddle_vl_engine=None 时内部新建 PaddleOCRVLEngine(variant="manga")
- reextract_all_images 替换所有图片的 blocks
- reextract_all_images 单张失败不阻塞其他图片

V2.0.4.5：paddleocr_vl 后端已移除（与 paddleocr_vl_manga 重复），测试统一使用 manga 变体。

V2.0.4.3 变更：所有非 manga_ocr 后端走 _extract_image_hybrid 混合提取模式，
需要 detector（必填）+ ocr（manga-ocr，用于空识别回退）。

mock 策略：patch _extract_image_hybrid 避免真实加载 VLM（~1.8GB）。
"""
from __future__ import annotations

import importlib

import numpy as np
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


# === reextract_image（paddleocr_vl_manga 后端）===


def test_reextract_image_paddle_vl_replaces_blocks(
    project_with_two_images: Project,
):
    """paddleocr_vl_manga 后端：reextract_image 替换指定图片的 blocks，其他图片不变。"""
    from manga_translator.pipeline.extract import reextract_image

    new_blocks = [
        TextBlock(
            id="blk_000_000",
            image_path="page_001.jpg",
            bbox=(5, 10, 50, 60),
            text="VLM新结果",
            orientation=ORIENTATION_HORIZONTAL,
            status=STATUS_EXTRACTED,
        ),
    ]
    fake_engine = MagicMock()
    fake_detector = MagicMock()
    fake_ocr = MagicMock()
    with patch.object(
        _extract_module,
        "_extract_image_hybrid",
        return_value=new_blocks,
    ) as mock_extract:
        result = reextract_image(
            project_with_two_images,
            "page_001.jpg",
            detector=fake_detector,
            ocr=fake_ocr,
            ocr_backend="paddleocr_vl_manga",
            paddle_vl_engine=fake_engine,
        )

    # _extract_image_hybrid 被调用，且透传了传入的引擎和检测器
    mock_extract.assert_called_once()
    _, kwargs = mock_extract.call_args
    assert kwargs["recognize_fn"] is fake_engine.recognize
    assert kwargs["detector"] is fake_detector

    # page_001 blocks 已替换
    assert result.images[0].blocks[0].text == "VLM新结果"
    # page_002 blocks 不变
    assert result.images[1].blocks[0].text == "原图2文字"


def test_reextract_image_paddle_vl_raises_when_image_not_found(
    project_with_two_images: Project,
):
    """paddleocr_vl_manga 后端：reextract_image 找不到图片时抛 MangaTranslatorError。"""
    from manga_translator.pipeline.extract import reextract_image

    with pytest.raises(MangaTranslatorError, match="图片不在项目中"):
        reextract_image(
            project_with_two_images,
            "not_exist.jpg",
            detector=MagicMock(),
            ocr_backend="paddleocr_vl_manga",
            paddle_vl_engine=MagicMock(),
        )


def test_reextract_image_paddle_vl_raises_when_image_file_missing(
    project_with_two_images: Project, tmp_path: Path
):
    """paddleocr_vl_manga 后端：图片记录存在但文件不存在时抛 MangaTranslatorError。"""
    from manga_translator.pipeline.extract import reextract_image

    (tmp_path / "page_001.jpg").unlink()

    with pytest.raises(MangaTranslatorError, match="图片文件不存在"):
        reextract_image(
            project_with_two_images,
            "page_001.jpg",
            detector=MagicMock(),
            ocr_backend="paddleocr_vl_manga",
            paddle_vl_engine=MagicMock(),
        )


def test_reextract_image_paddle_vl_raises_when_detector_none(
    project_with_two_images: Project,
):
    """V2.0.4.3：VL 后端 detector=None 时抛 MangaTranslatorError（检测器必填）。"""
    from manga_translator.pipeline.extract import reextract_image

    with pytest.raises(MangaTranslatorError, match="混合提取后端需要 detector 实例"):
        reextract_image(
            project_with_two_images,
            "page_001.jpg",
            detector=None,
            ocr=MagicMock(),
            ocr_backend="paddleocr_vl_manga",
            paddle_vl_engine=MagicMock(),
        )


# === reextract_all_images（paddleocr_vl_manga 后端）===


def test_reextract_all_images_paddle_vl_replaces_all(
    project_with_two_images: Project,
):
    """paddleocr_vl_manga 后端：reextract_all_images 替换所有图片的 blocks。"""
    from manga_translator.pipeline.extract import reextract_all_images

    def fake_extract_hybrid(
        img_path, image_idx, rel_path, detector, ocr, recognize_fn,
        orientation_override, expand_ratio, backend_name, dilate_px=5,
        ppocr_det=None,
        enable_skew_detection=False,
        skew_angle_threshold=5.0,
        corner_trim_ratio=0.2,
    ):
        return [
            TextBlock(
                id=f"blk_{image_idx:03d}_000",
                image_path=rel_path,
                bbox=(1, 2, 3, 4),
                text=f"VLM新结果_{rel_path}",
                orientation=ORIENTATION_HORIZONTAL,
                status=STATUS_EXTRACTED,
            )
        ]

    fake_engine = MagicMock()
    fake_detector = MagicMock()
    fake_ocr = MagicMock()
    with patch.object(
        _extract_module,
        "_extract_image_hybrid",
        side_effect=fake_extract_hybrid,
    ):
        result = reextract_all_images(
            project_with_two_images,
            detector=fake_detector,
            ocr=fake_ocr,
            ocr_backend="paddleocr_vl_manga",
            paddle_vl_engine=fake_engine,
        )

    # 两张图的 blocks 都被替换
    assert result.images[0].blocks[0].text == "VLM新结果_page_001.jpg"
    assert result.images[1].blocks[0].text == "VLM新结果_page_002.jpg"


def test_reextract_all_images_paddle_vl_isolates_single_failure(
    project_with_two_images: Project,
):
    """paddleocr_vl_manga 后端：reextract_all_images 单张失败不阻塞其他图片。"""
    from manga_translator.pipeline.extract import reextract_all_images

    def fake_extract_hybrid(
        img_path, image_idx, rel_path, detector, ocr, recognize_fn,
        orientation_override, expand_ratio, backend_name, dilate_px=5,
        ppocr_det=None,
        enable_skew_detection=False,
        skew_angle_threshold=5.0,
        corner_trim_ratio=0.2,
    ):
        if "page_001" in str(img_path):
            raise MangaTranslatorError("模拟 VLM 失败")
        return [
            TextBlock(
                id=f"blk_{image_idx:03d}_000",
                image_path=rel_path,
                bbox=(1, 2, 3, 4),
                text=f"VLM新结果_{rel_path}",
                orientation=ORIENTATION_HORIZONTAL,
                status=STATUS_EXTRACTED,
            )
        ]

    with patch.object(
        _extract_module,
        "_extract_image_hybrid",
        side_effect=fake_extract_hybrid,
    ):
        result = reextract_all_images(
            project_with_two_images,
            detector=MagicMock(),
            ocr=MagicMock(),
            ocr_backend="paddleocr_vl_manga",
            paddle_vl_engine=MagicMock(),
        )

    # page_001 仍是旧 blocks（重提失败被捕获），page_002 已替换
    assert result.images[0].blocks[0].text == "原图1文字"
    assert result.images[1].blocks[0].text == "VLM新结果_page_002.jpg"


# === V2.0.3：paddleocr_vl_manga 后端（漫画特化微调权重）===


def test_reextract_image_paddle_vl_manga_uses_manga_variant(
    project_with_two_images: Project,
):
    """V2.0.3：paddleocr_vl_manga 后端走 VL 提取路径，复用传入的引擎。"""
    from manga_translator.pipeline.extract import reextract_image

    new_blocks = [
        TextBlock(
            id="blk_000_000",
            image_path="page_001.jpg",
            bbox=(5, 10, 50, 60),
            text="manga微调结果",
            orientation=ORIENTATION_HORIZONTAL,
            status=STATUS_EXTRACTED,
        ),
    ]
    fake_engine = MagicMock()
    with patch.object(
        _extract_module,
        "_extract_image_hybrid",
        return_value=new_blocks,
    ) as mock_extract:
        result = reextract_image(
            project_with_two_images,
            "page_001.jpg",
            detector=MagicMock(),
            ocr=MagicMock(),
            ocr_backend="paddleocr_vl_manga",
            paddle_vl_engine=fake_engine,
        )

    # 走了 VL 提取路径，且透传了传入的引擎
    mock_extract.assert_called_once()
    _, kwargs = mock_extract.call_args
    assert kwargs["recognize_fn"] is fake_engine.recognize
    assert result.images[0].blocks[0].text == "manga微调结果"


def test_reextract_image_paddle_vl_manga_auto_creates_manga_engine(
    project_with_two_images: Project,
):
    """V2.0.3：paddle_vl_engine=None 时按 ocr_backend 推断 variant 创建引擎。"""
    from manga_translator.pipeline.extract import reextract_image

    new_blocks = [
        TextBlock(
            id="blk_000_000",
            image_path="page_001.jpg",
            bbox=(5, 10, 50, 60),
            text="自动创建manga引擎",
            orientation=ORIENTATION_HORIZONTAL,
            status=STATUS_EXTRACTED,
        ),
    ]
    fake_engine = MagicMock()
    with patch.object(
        _extract_module,
        "_extract_image_hybrid",
        return_value=new_blocks,
    ), patch.object(
        _extract_module, "PaddleOCRVLEngine", return_value=fake_engine,
    ) as mock_ctor:
        reextract_image(
            project_with_two_images,
            "page_001.jpg",
            detector=MagicMock(),
            ocr=MagicMock(),
            ocr_backend="paddleocr_vl_manga",
            paddle_vl_engine=None,
        )

    # 自动创建了 PaddleOCRVLEngine(variant="manga")
    mock_ctor.assert_called_once_with(variant="manga")


# === _extract_image_hybrid 混合提取测试 ===


@pytest.fixture
def fake_detector_with_two_regions():
    """返回检测到 2 个区域的 mock detector。"""
    detector = MagicMock()
    detector.detect.return_value = [
        _make_text_region((10, 10, 110, 60), mask=np.zeros((50, 100), dtype=np.uint8)),
        _make_text_region((200, 200, 300, 250), mask=np.zeros((50, 100), dtype=np.uint8)),
    ]
    return detector


@pytest.fixture
def fake_manga_ocr():
    """回退用的 manga-ocr mock。"""
    ocr = MagicMock()
    ocr.recognize.return_value = "回退识别"
    return ocr


@pytest.fixture
def sample_image_file(tmp_path):
    """创建测试图片文件。"""
    img = Image.new("RGB", (400, 400), color="white")
    img_path = tmp_path / "page.jpg"
    img.save(img_path)
    return img_path


def _make_text_region(bbox, mask=None, orientation="vertical"):
    """构造 TextRegion。"""
    from manga_translator.core.detector import TextRegion
    return TextRegion(
        bbox=bbox,
        mask=mask,
        orientation=orientation,
    )


def test_hybrid_extract_vl_success_no_fallback(
    fake_detector_with_two_regions, fake_manga_ocr, sample_image_file
):
    """VL 识别成功时不回退 manga-ocr，ocr_fallback=False。"""
    from manga_translator.models.text_block import STATUS_EXTRACTED
    from manga_translator.pipeline.extract import _extract_image_hybrid

    vl_recognize = MagicMock(return_value="VL识别结果")

    blocks = _extract_image_hybrid(
        img_path=sample_image_file,
        image_idx=0,
        rel_path="page.jpg",
        detector=fake_detector_with_two_regions,
        ocr=fake_manga_ocr,
        recognize_fn=vl_recognize,
        orientation_override=None,
        expand_ratio=0.1,
        backend_name="paddleocr_vl_manga",
    )

    assert len(blocks) == 2
    assert all(b.ocr_fallback is False for b in blocks)
    assert all(b.text == "VL识别结果" for b in blocks)
    assert all(b.status == STATUS_EXTRACTED for b in blocks)
    # VL 识别成功，不应调用 manga-ocr
    fake_manga_ocr.recognize.assert_not_called()


def test_hybrid_extract_vl_empty_falls_back_to_manga_ocr(
    fake_detector_with_two_regions, fake_manga_ocr, sample_image_file
):
    """VL 识别为空时回退 manga-ocr，ocr_fallback=True。"""
    from manga_translator.pipeline.extract import _extract_image_hybrid

    vl_recognize = MagicMock(return_value="")  # VL 返回空

    blocks = _extract_image_hybrid(
        img_path=sample_image_file,
        image_idx=0,
        rel_path="page.jpg",
        detector=fake_detector_with_two_regions,
        ocr=fake_manga_ocr,
        recognize_fn=vl_recognize,
        orientation_override=None,
        expand_ratio=0.1,
        backend_name="paddleocr_vl_manga",
    )

    assert len(blocks) == 2
    assert all(b.ocr_fallback is True for b in blocks)
    assert all(b.text == "回退识别" for b in blocks)
    # VL 空识别后应调用 manga-ocr 回退
    assert fake_manga_ocr.recognize.call_count == 2


def test_hybrid_extract_vl_error_falls_back_to_manga_ocr(
    fake_detector_with_two_regions, fake_manga_ocr, sample_image_file
):
    """VL 抛 OCRError 时回退 manga-ocr。"""
    from manga_translator.exceptions import OCRError
    from manga_translator.pipeline.extract import _extract_image_hybrid

    vl_recognize = MagicMock(side_effect=OCRError("VL 推理失败"))

    blocks = _extract_image_hybrid(
        img_path=sample_image_file,
        image_idx=0,
        rel_path="page.jpg",
        detector=fake_detector_with_two_regions,
        ocr=fake_manga_ocr,
        recognize_fn=vl_recognize,
        orientation_override=None,
        expand_ratio=0.1,
        backend_name="paddleocr_vl_manga",
    )

    assert len(blocks) == 2
    assert all(b.ocr_fallback is True for b in blocks)
    assert all(b.text == "回退识别" for b in blocks)


def test_hybrid_extract_both_vl_and_manga_ocr_empty_status_failed(
    fake_detector_with_two_regions, sample_image_file
):
    """VL 和 manga-ocr 都返回空时 status=failed，ocr_fallback=False（回退也没成功）。"""
    from manga_translator.models.text_block import STATUS_FAILED
    from manga_translator.pipeline.extract import _extract_image_hybrid

    vl_recognize = MagicMock(return_value="")
    manga_ocr = MagicMock()
    manga_ocr.recognize.return_value = ""

    blocks = _extract_image_hybrid(
        img_path=sample_image_file,
        image_idx=0,
        rel_path="page.jpg",
        detector=fake_detector_with_two_regions,
        ocr=manga_ocr,
        recognize_fn=vl_recognize,
        orientation_override=None,
        expand_ratio=0.1,
        backend_name="paddleocr_vl_manga",
    )

    assert len(blocks) == 2
    assert all(b.ocr_fallback is False for b in blocks)  # 回退没成功不算回退
    assert all(b.status == STATUS_FAILED for b in blocks)
    assert all(b.text == "" for b in blocks)


def test_hybrid_extract_expand_ratio_applied_to_crop(
    fake_detector_with_two_regions, fake_manga_ocr, sample_image_file
):
    """expand_ratio 作用于传给 VL 的裁剪图，不作用于 manga-ocr 回退裁剪。"""
    from manga_translator.pipeline.extract import _extract_image_hybrid

    # bbox (10, 10, 110, 60) 宽 100 高 50，expand_ratio=0.1
    # V2.0.4.7：按短边计算，短边=50，pad=int(50*0.1)=5 → 扩边后 (5, 5, 115, 65)，尺寸 110x60
    # 旧版按各自边长：dx=10, dy=5 → (0, 5, 120, 65)，尺寸 120x60
    vl_recognize = MagicMock(return_value="")

    _extract_image_hybrid(
        img_path=sample_image_file,
        image_idx=0,
        rel_path="page.jpg",
        detector=fake_detector_with_two_regions,
        ocr=fake_manga_ocr,
        recognize_fn=vl_recognize,
        orientation_override=None,
        expand_ratio=0.1,
        backend_name="paddleocr_vl_manga",
    )

    # V2.0.4.7：VL 收到的是按短边扩边后的 crop（尺寸 110x60）
    vl_crop = vl_recognize.call_args_list[0].args[0]
    assert vl_crop.size == (110, 60)


def test_hybrid_extract_zero_expand_ratio_uses_original_bbox(
    fake_detector_with_two_regions, fake_manga_ocr, sample_image_file
):
    """expand_ratio=0 时 VL 收到原始 bbox 尺寸的 crop。"""
    from manga_translator.pipeline.extract import _extract_image_hybrid

    vl_recognize = MagicMock(return_value="VL")

    _extract_image_hybrid(
        img_path=sample_image_file,
        image_idx=0,
        rel_path="page.jpg",
        detector=fake_detector_with_two_regions,
        ocr=fake_manga_ocr,
        recognize_fn=vl_recognize,
        orientation_override=None,
        expand_ratio=0.0,
        backend_name="paddleocr_vl_manga",
    )

    # VL 收到原始 bbox 尺寸（100x50）
    vl_crop = vl_recognize.call_args_list[0].args[0]
    assert vl_crop.size == (100, 50)


def test_hybrid_extract_mask_persisted(
    fake_detector_with_two_regions, fake_manga_ocr, sample_image_file
):
    """mask 来自 CT，应持久化到磁盘和数据库。"""
    from manga_translator.pipeline.extract import _extract_image_hybrid, save_mask, save_mask_to_db

    vl_recognize = MagicMock(return_value="VL")

    with patch.object(_extract_module, "save_mask") as mock_save_mask, \
         patch.object(_extract_module, "save_mask_to_db") as mock_save_db:
        mock_save_mask.return_value = "masks/page/blk_000_000.png"

        blocks = _extract_image_hybrid(
            img_path=sample_image_file,
            image_idx=0,
            rel_path="page.jpg",
            detector=fake_detector_with_two_regions,
            ocr=fake_manga_ocr,
            recognize_fn=vl_recognize,
            orientation_override=None,
            expand_ratio=0.1,
            backend_name="paddleocr_vl_manga",
        )

        # 2 个区域都应持久化 mask
        assert mock_save_mask.call_count == 2
        assert mock_save_db.call_count == 2
        assert all(b.mask_path is not None for b in blocks)


def test_hybrid_extract_orientation_override_applied(
    fake_detector_with_two_regions, fake_manga_ocr, sample_image_file
):
    """orientation_override 强制覆盖方向。"""
    from manga_translator.pipeline.extract import _extract_image_hybrid

    vl_recognize = MagicMock(return_value="VL")

    blocks = _extract_image_hybrid(
        img_path=sample_image_file,
        image_idx=0,
        rel_path="page.jpg",
        detector=fake_detector_with_two_regions,
        ocr=fake_manga_ocr,
        recognize_fn=vl_recognize,
        orientation_override="horizontal",
        expand_ratio=0.1,
        backend_name="paddleocr_vl_manga",
    )

    assert all(b.orientation == "horizontal" for b in blocks)


def test_hybrid_extract_block_id_naming(
    fake_detector_with_two_regions, fake_manga_ocr, sample_image_file
):
    """block_id 命名规则：blk_{image_idx:03d}_{block_idx:03d}。"""
    from manga_translator.pipeline.extract import _extract_image_hybrid

    vl_recognize = MagicMock(return_value="VL")

    blocks = _extract_image_hybrid(
        img_path=sample_image_file,
        image_idx=5,
        rel_path="page.jpg",
        detector=fake_detector_with_two_regions,
        ocr=fake_manga_ocr,
        recognize_fn=vl_recognize,
        orientation_override=None,
        expand_ratio=0.1,
        backend_name="paddleocr_vl_manga",
    )

    assert blocks[0].id == "blk_005_000"
    assert blocks[1].id == "blk_005_001"
