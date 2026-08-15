"""V1.19.4 / V2.0.4.5 / M5：路由层 paddleocr_vl_manga 后端 reextract 测试。

覆盖 projects_rework.reextract 路由在 ocr_backend="paddleocr_vl_manga" 下的行为：
- 单张重提取调用 get_engine("paddleocr_vl_manga", cfg) 并透传给 reextract_image
- 全部重提取调用 get_engine("paddleocr_vl_manga", cfg) 并透传给 reextract_all_images

V2.0.4.5：paddleocr_vl 后端已移除（与 paddleocr_vl_manga 重复），测试迁移到 manga 变体。
M5：旧版 get_paddle_vl_engine 已迁移至引擎注册表 get_engine。

mock 策略：patch load_config 返回 ocr_backend="paddleocr_vl_manga"，
patch get_engine 避免真实加载 VLM，patch reextract_image /
reextract_all_images 避免真实执行 OCR。
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from manga_translator.models.project import ImageRecord, Project
from manga_translator.models.text_block import (
    ORIENTATION_HORIZONTAL,
    TextBlock,
)
from manga_translator.storage.project_store import save_project


@pytest.fixture
def extracted_project(test_root: Path) -> Path:
    """在 ch1 下创建已提取的 project，含 1 张图 1 个 block。"""
    ch1 = test_root / "ch1"
    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(10, 20, 110, 80),
        text="こんにちは",
        orientation=ORIENTATION_HORIZONTAL,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(ch1), stage="extracted", images=[img])
    save_project(proj, ch1)
    return ch1


def _patch_paddle_vl_manga_backend():
    """组合 patch：load_config 返回 paddleocr_vl_manga 后端 + 注册表假引擎。

    返回 (patcher_cfg, patcher_engine, fake_engine, cfg) 四元组，调用方用 with 语法激活。
    """
    fake_engine = MagicMock()

    cfg = MagicMock()
    cfg.ocr_backend = "paddleocr_vl_manga"
    cfg.bbox_contain_threshold = 0.8

    patcher_cfg = patch(
        "manga_translator.web.services.rework_service.load_config",
        return_value=cfg,
    )
    patcher_engine = patch(
        "manga_translator.web.services.rework_service.get_engine",
        return_value=fake_engine,
    )
    return patcher_cfg, patcher_engine, fake_engine, cfg


def test_reextract_paddle_vl_manga_single_image_calls_get_engine(
    client, extracted_project
):
    """paddleocr_vl_manga 后端：单张重提取调用 get_engine("paddleocr_vl_manga", cfg) 并透传给 reextract_image。"""
    patcher_cfg, patcher_engine, fake_engine, cfg = _patch_paddle_vl_manga_backend()

    with patcher_cfg, patcher_engine as mock_engine_call:
        with patch(
            "manga_translator.web.services.rework_service.reextract_image"
        ) as mock_reextract:
            # reextract_image 内部会 save_project，返回 project 即可
            mock_reextract.return_value = MagicMock()

            resp = client.post(
                "/api/projects/ch1/reextract",
                json={"image_path": "page_001.jpg"},
            )

    assert resp.status_code == 200
    mock_reextract.assert_called_once()
    # 验证透传了 paddle_vl_engine
    _, kwargs = mock_reextract.call_args
    assert kwargs["ocr_backend"] == "paddleocr_vl_manga"
    assert kwargs["paddle_vl_engine"] is fake_engine
    # M5：通过注册表 get_engine("paddleocr_vl_manga", cfg) 获取
    call_args, _ = mock_engine_call.call_args
    assert call_args[0] == "paddleocr_vl_manga"
    assert call_args[1] is cfg


def test_reextract_paddle_vl_manga_all_images_calls_get_engine(
    client, extracted_project
):
    """paddleocr_vl_manga 后端：全部重提取调用 get_engine("paddleocr_vl_manga", cfg) 并透传给 reextract_all_images。"""
    patcher_cfg, patcher_engine, fake_engine, cfg = _patch_paddle_vl_manga_backend()

    with patcher_cfg, patcher_engine as mock_engine_call:
        with patch(
            "manga_translator.web.services.rework_service.reextract_all_images"
        ) as mock_reextract_all:
            mock_reextract_all.return_value = MagicMock()

            resp = client.post(
                "/api/projects/ch1/reextract",
                json={"all": True},
            )

    assert resp.status_code == 200
    mock_reextract_all.assert_called_once()
    # 验证透传了 paddle_vl_engine
    _, kwargs = mock_reextract_all.call_args
    assert kwargs["ocr_backend"] == "paddleocr_vl_manga"
    assert kwargs["paddle_vl_engine"] is fake_engine
    # M5：通过注册表 get_engine("paddleocr_vl_manga", cfg) 获取
    call_args, _ = mock_engine_call.call_args
    assert call_args[0] == "paddleocr_vl_manga"
    assert call_args[1] is cfg
