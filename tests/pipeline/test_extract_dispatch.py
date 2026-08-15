# tests/pipeline/test_extract_dispatch.py
"""extract() 分派逻辑测试：按 ocr_backend 选择 _extract_image 或 _extract_image_hybrid。"""
from unittest.mock import ANY, MagicMock, patch

import pytest
from PIL import Image

import importlib

# 通过 importlib 获取 extract 模块对象，避免 pipeline/__init__.py 的
# `from .extract import extract` 导致 patch 字符串解析拿到函数而非模块。
extract_module = importlib.import_module("manga_translator.pipeline.extract")


@pytest.fixture
def leaf_folder_with_image(tmp_path):
    """创建含一张图片的叶子文件夹。"""
    img = Image.new("RGB", (100, 100), color="white")
    img.save(tmp_path / "page.jpg")
    return tmp_path


def test_extract_manga_ocr_backend_calls_extract_image(leaf_folder_with_image):
    """manga_ocr 后端调用 _extract_image（原有路径）。"""
    fake_detector = MagicMock()
    fake_ocr = MagicMock()

    with patch.object(extract_module, "_extract_image") as mock_extract_image, \
         patch.object(extract_module, "_extract_image_hybrid") as mock_extract_hybrid:
        mock_extract_image.return_value = []

        extract_module.extract(
            leaf_folder_with_image,
            detector=fake_detector,
            ocr=fake_ocr,
            ocr_backend="manga_ocr",
        )

        mock_extract_image.assert_called_once()
        mock_extract_hybrid.assert_not_called()


def test_extract_paddleocr_vl_backend_calls_hybrid(leaf_folder_with_image):
    """paddleocr_vl_manga 后端调用 _extract_image_hybrid。"""
    fake_detector = MagicMock()
    fake_ocr = MagicMock()
    fake_vl_engine = MagicMock()

    with patch.object(extract_module, "_extract_image") as mock_extract_image, \
         patch.object(extract_module, "_extract_image_hybrid") as mock_extract_hybrid:
        mock_extract_hybrid.return_value = []

        extract_module.extract(
            leaf_folder_with_image,
            detector=fake_detector,
            ocr=fake_ocr,
            ocr_backend="paddleocr_vl_manga",
            paddle_vl_engine=fake_vl_engine,
            vl_expand_ratio=0.1,
        )

        mock_extract_hybrid.assert_called_once()
        mock_extract_image.assert_not_called()


def test_extract_paddleocr_backend_calls_hybrid(leaf_folder_with_image):
    """paddleocr 后端调用 _extract_image_hybrid。"""
    fake_detector = MagicMock()
    fake_ocr = MagicMock()
    fake_paddle_engine = MagicMock()

    with patch.object(extract_module, "_extract_image") as mock_extract_image, \
         patch.object(extract_module, "_extract_image_hybrid") as mock_extract_hybrid:
        mock_extract_hybrid.return_value = []

        extract_module.extract(
            leaf_folder_with_image,
            detector=fake_detector,
            ocr=fake_ocr,
            ocr_backend="paddleocr",
            paddle_engine=fake_paddle_engine,
            vl_expand_ratio=0.1,
        )

        mock_extract_hybrid.assert_called_once()
        # 验证 recognize_fn 来自 paddle_engine
        _, kwargs = mock_extract_hybrid.call_args
        assert kwargs["backend_name"] == "paddleocr"


def test_extract_vl_backend_uses_recognize_fn_from_engine(leaf_folder_with_image):
    """VL 后端的 recognize_fn 来自传入的 paddle_vl_engine。"""
    fake_detector = MagicMock()
    fake_ocr = MagicMock()
    fake_vl_engine = MagicMock()
    fake_vl_engine.recognize = MagicMock(return_value="VL")

    with patch.object(extract_module, "_extract_image_hybrid") as mock_extract_hybrid:
        mock_extract_hybrid.return_value = []

        extract_module.extract(
            leaf_folder_with_image,
            detector=fake_detector,
            ocr=fake_ocr,
            ocr_backend="paddleocr_vl_manga",
            paddle_vl_engine=fake_vl_engine,
            vl_expand_ratio=0.1,
        )

        _, kwargs = mock_extract_hybrid.call_args
        assert kwargs["recognize_fn"] == fake_vl_engine.recognize


def test_extract_passes_vl_expand_ratio_to_hybrid(leaf_folder_with_image):
    """vl_expand_ratio 透传给 _extract_image_hybrid。"""
    fake_detector = MagicMock()
    fake_ocr = MagicMock()
    fake_vl_engine = MagicMock()

    with patch.object(extract_module, "_extract_image_hybrid") as mock_extract_hybrid:
        mock_extract_hybrid.return_value = []

        extract_module.extract(
            leaf_folder_with_image,
            detector=fake_detector,
            ocr=fake_ocr,
            ocr_backend="paddleocr_vl_manga",
            paddle_vl_engine=fake_vl_engine,
            vl_expand_ratio=0.2,
        )

        _, kwargs = mock_extract_hybrid.call_args
        assert kwargs["expand_ratio"] == 0.2


def test_extract_vl_backend_engine_none_creates_internally(leaf_folder_with_image):
    """VL 后端 paddle_vl_engine=None 时内部新建。"""
    fake_detector = MagicMock()
    fake_ocr = MagicMock()

    with patch.object(extract_module, "_extract_image_hybrid") as mock_extract_hybrid, \
         patch.object(extract_module, "PaddleOCRVLEngine") as mock_engine_cls:
        mock_extract_hybrid.return_value = []
        mock_engine_cls.return_value.recognize = MagicMock(return_value="VL")

        extract_module.extract(
            leaf_folder_with_image,
            detector=fake_detector,
            ocr=fake_ocr,
            ocr_backend="paddleocr_vl_manga",
            paddle_vl_engine=None,
            vl_expand_ratio=0.1,
        )

        # 验证内部新建了 engine（V2.0.4.5：paddleocr_vl_manga 使用 variant="manga"）
        mock_engine_cls.assert_called_once_with(variant="manga")


# ---------- V2.0.4.3：bbox_contain_threshold 透传测试 ----------


def test_extract_passes_contain_threshold_to_internal_detector(leaf_folder_with_image):
    """extract() 未传 detector 时，内部新建 Detector 并传入 bbox_contain_threshold。"""
    with patch.object(extract_module, "Detector") as mock_detector_cls, \
         patch.object(extract_module, "OCR") as mock_ocr_cls, \
         patch.object(extract_module, "_extract_image") as mock_extract_image:
        mock_detector_cls.return_value = MagicMock()
        mock_ocr_cls.return_value = MagicMock()
        mock_extract_image.return_value = []

        extract_module.extract(
            leaf_folder_with_image,
            bbox_contain_threshold=0.65,
        )

        mock_detector_cls.assert_called_once_with(backend=ANY, contain_threshold=0.65, min_side_ratio=0.005)


def test_extract_default_contain_threshold_0_5(leaf_folder_with_image):
    """V2.2.3：extract() 未传 bbox_contain_threshold 时，Detector 用默认 0.5。"""
    with patch.object(extract_module, "Detector") as mock_detector_cls, \
         patch.object(extract_module, "OCR") as mock_ocr_cls, \
         patch.object(extract_module, "_extract_image") as mock_extract_image:
        mock_detector_cls.return_value = MagicMock()
        mock_ocr_cls.return_value = MagicMock()
        mock_extract_image.return_value = []

        extract_module.extract(leaf_folder_with_image)

        mock_detector_cls.assert_called_once_with(backend=ANY, contain_threshold=0.5, min_side_ratio=0.005)


def test_extract_updates_external_detector_threshold(leaf_folder_with_image):
    """extract() 外部传入 detector 时，更新其 _contain_threshold。"""
    fake_detector = MagicMock()
    fake_detector._contain_threshold = 0.5
    fake_ocr = MagicMock()

    with patch.object(extract_module, "_extract_image") as mock_extract_image:
        mock_extract_image.return_value = []

        extract_module.extract(
            leaf_folder_with_image,
            detector=fake_detector,
            ocr=fake_ocr,
            bbox_contain_threshold=0.7,
        )

        assert fake_detector._contain_threshold == 0.7


def test_reextract_image_updates_detector_threshold(tmp_path):
    """reextract_image 更新外部 detector 的 _contain_threshold。"""
    from manga_translator.models.project import Project, ImageRecord
    from manga_translator.models.text_block import TextBlock

    img_dir = tmp_path / "leaf"
    img_dir.mkdir()
    Image.new("RGB", (100, 100), color="white").save(img_dir / "page.jpg")

    block = TextBlock(
        id="blk_000_000",
        image_path="page.jpg",
        bbox=[10, 10, 50, 50],
        text="原文本",
    )
    project = Project(
        root_path=str(img_dir),
        images=[ImageRecord(path="page.jpg", width=100, height=100, blocks=[block])],
        stage="extracted",
    )

    fake_detector = MagicMock()
    fake_detector._contain_threshold = 0.5
    fake_ocr = MagicMock()
    fake_ocr.recognize = MagicMock(return_value="新文本")

    with patch.object(extract_module, "_extract_image") as mock_extract_image, \
         patch.object(extract_module, "save_project"):
        mock_extract_image.return_value = []

        extract_module.reextract_image(
            project,
            image_path="page.jpg",
            detector=fake_detector,
            ocr=fake_ocr,
            bbox_contain_threshold=0.6,
        )

        assert fake_detector._contain_threshold == 0.6


def test_reextract_all_images_passes_threshold_to_reextract_image(tmp_path):
    """reextract_all_images 将 bbox_contain_threshold 透传给 reextract_image。"""
    from manga_translator.models.project import Project, ImageRecord
    from manga_translator.models.text_block import TextBlock

    img_dir = tmp_path / "leaf"
    img_dir.mkdir()
    Image.new("RGB", (100, 100), color="white").save(img_dir / "page.jpg")

    block = TextBlock(
        id="blk_000_000",
        image_path="page.jpg",
        bbox=[10, 10, 50, 50],
        text="原文本",
    )
    project = Project(
        root_path=str(img_dir),
        images=[ImageRecord(path="page.jpg", width=100, height=100, blocks=[block])],
        stage="extracted",
    )

    fake_detector = MagicMock()
    fake_detector._contain_threshold = 0.5
    fake_ocr = MagicMock()

    with patch.object(extract_module, "reextract_image") as mock_reextract_image, \
         patch.object(extract_module, "save_project"):
        mock_reextract_image.return_value = project

        extract_module.reextract_all_images(
            project,
            detector=fake_detector,
            ocr=fake_ocr,
            bbox_contain_threshold=0.55,
        )

        # reextract_image 被调用时传入了 bbox_contain_threshold=0.55
        call_kwargs = mock_reextract_image.call_args.kwargs
        assert call_kwargs.get("bbox_contain_threshold") == 0.55


# ---------- V2.0.4.4：qwen3_vl_4b 后端分派测试 ----------
# V2.0.4.7：qwen3_vl_* 改为混合模式，走 _extract_image_hybrid（与 paddleocr_vl_manga 同逻辑）


def test_extract_qwen3_vl_4b_backend_calls_hybrid(leaf_folder_with_image):
    """V2.0.4.7：qwen3_vl_4b 后端调用 _extract_image_hybrid（混合模式，走 comic-text-detector）。"""
    fake_qwen_vl_ocr = MagicMock()

    with patch.object(extract_module, "_extract_image") as mock_extract_image, \
         patch.object(extract_module, "_extract_image_hybrid") as mock_extract_hybrid:
        mock_extract_hybrid.return_value = []

        extract_module.extract(
            leaf_folder_with_image,
            ocr_backend="qwen3_vl_4b",
            qwen_vl_ocr=fake_qwen_vl_ocr,
        )

        mock_extract_hybrid.assert_called_once()
        mock_extract_image.assert_not_called()


def test_extract_qwen3_vl_4b_backend_without_engine_raises(leaf_folder_with_image):
    """qwen3_vl_4b 后端未传 qwen_vl_ocr 时抛 MangaTranslatorError。"""
    from manga_translator.exceptions import MangaTranslatorError

    with pytest.raises(MangaTranslatorError, match="qwen3_vl_4b"):
        extract_module.extract(
            leaf_folder_with_image,
            ocr_backend="qwen3_vl_4b",
            qwen_vl_ocr=None,
        )


def test_extract_qwen3_vl_4b_creates_detector_and_ocr(leaf_folder_with_image):
    """V2.0.4.7：qwen3_vl_4b 后端改为混合模式，需要创建 Detector 和 OCR（manga-ocr 用于回退）。"""
    fake_qwen_vl_ocr = MagicMock()

    with patch.object(extract_module, "Detector") as mock_detector_cls, \
         patch.object(extract_module, "OCR") as mock_ocr_cls, \
         patch.object(extract_module, "_extract_image_hybrid") as mock_extract_hybrid:
        mock_extract_hybrid.return_value = []

        extract_module.extract(
            leaf_folder_with_image,
            ocr_backend="qwen3_vl_4b",
            qwen_vl_ocr=fake_qwen_vl_ocr,
        )

        # V2.0.4.7：混合模式需要 Detector（CT 检测）和 OCR（manga-ocr 回退）
        mock_detector_cls.assert_called_once()
        mock_ocr_cls.assert_called_once()


def test_reextract_all_images_passes_qwen_vl_ocr_to_reextract_image(tmp_path):
    """reextract_all_images 将 qwen_vl_ocr 透传给 reextract_image。"""
    from manga_translator.models.project import Project, ImageRecord
    from manga_translator.models.text_block import TextBlock

    img_dir = tmp_path / "leaf"
    img_dir.mkdir()
    Image.new("RGB", (100, 100), color="white").save(img_dir / "page.jpg")

    block = TextBlock(
        id="blk_000_000",
        image_path="page.jpg",
        bbox=[10, 10, 50, 50],
        text="原文本",
    )
    project = Project(
        root_path=str(img_dir),
        images=[ImageRecord(path="page.jpg", width=100, height=100, blocks=[block])],
        stage="extracted",
    )

    fake_qwen_vl_ocr = MagicMock()

    with patch.object(extract_module, "reextract_image") as mock_reextract_image, \
         patch.object(extract_module, "save_project"):
        mock_reextract_image.return_value = project

        extract_module.reextract_all_images(
            project,
            ocr_backend="qwen3_vl_4b",
            qwen_vl_ocr=fake_qwen_vl_ocr,
        )

        call_kwargs = mock_reextract_image.call_args.kwargs
        assert call_kwargs.get("qwen_vl_ocr") is fake_qwen_vl_ocr
        assert call_kwargs.get("ocr_backend") == "qwen3_vl_4b"