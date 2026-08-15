"""测试块编辑 API。

覆盖 spec 中「块编辑 API」要求的全部场景：
- 修改 text 不影响 status
- 修改 translation 自动设为 reviewed
- 显式修改 status
- 持久化到 project.json
- 块不存在 404
- 项目未提取 404
- 无更新字段 422
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from manga_translator.models.project import ImageRecord, Project
from manga_translator.models.text_block import (
    ORIENTATION_HORIZONTAL,
    STATUS_REVIEWED,
    STATUS_TRANSLATED,
    TextBlock,
)
from manga_translator.storage.project_store import save_project


@pytest.fixture
def project_with_block(test_root: Path) -> Path:
    """在 ch1 下创建一个含已翻译块的项目，返回 ch1 路径。

    使用 STATUS_TRANSLATED 作为初始状态，便于验证「修改 translation → reviewed」
    以及「仅修改 text 不影响 status」两条核心规则。
    """
    ch1 = test_root / "ch1"
    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(10, 20, 110, 80),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(ch1), stage="translated", images=[img])
    save_project(proj, ch1)
    return ch1


def test_patch_block_update_text(client, project_with_block):
    """PATCH 修改 text 字段，status 保持不变。"""
    resp = client.patch(
        "/api/projects/ch1/blocks/blk_000_000", json={"text": "こんばんは"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["text"] == "こんばんは"
    assert data["status"] == STATUS_TRANSLATED


def test_patch_block_update_translation_sets_reviewed(client, project_with_block):
    """PATCH 修改 translation 自动设 status=reviewed。"""
    resp = client.patch(
        "/api/projects/ch1/blocks/blk_000_000", json={"translation": "晚上好"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["translation"] == "晚上好"
    assert data["status"] == STATUS_REVIEWED


def test_patch_block_update_status_explicit(client, project_with_block):
    """PATCH 显式修改 status。"""
    resp = client.patch(
        "/api/projects/ch1/blocks/blk_000_000", json={"status": STATUS_REVIEWED}
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == STATUS_REVIEWED


def test_patch_block_persists_to_project_json(client, project_with_block):
    """PATCH 后 project.json 已更新（重新加载验证）。"""
    client.patch(
        "/api/projects/ch1/blocks/blk_000_000", json={"translation": "晚上好"}
    )

    from manga_translator.storage.project_store import load_project

    proj = load_project(project_with_block)
    block = proj.block_by_id("blk_000_000")
    assert block.translation == "晚上好"
    assert block.status == STATUS_REVIEWED


def test_patch_block_not_found(client, project_with_block):
    """块不存在返回 404。"""
    resp = client.patch(
        "/api/projects/ch1/blocks/blk_999_999", json={"text": "x"}
    )
    assert resp.status_code == 404
    assert "块不存在" in resp.json()["detail"]


def test_patch_block_project_not_extracted(client, test_root):
    """未提取的项目（无 project.json）返回 404。"""
    resp = client.patch(
        "/api/projects/ch1/blocks/blk_000_000", json={"text": "x"}
    )
    assert resp.status_code == 404
    assert "项目不存在" in resp.json()["detail"]


def test_patch_block_no_fields_returns_422(client, project_with_block):
    """无更新字段返回 422。"""
    resp = client.patch("/api/projects/ch1/blocks/blk_000_000", json={})
    assert resp.status_code == 422
    assert "未提供任何更新字段" in resp.json()["detail"]


def test_patch_block_update_bbox(client, project_with_block):
    """PATCH 修改 bbox 字段。"""
    resp = client.patch(
        "/api/projects/ch1/blocks/blk_000_000", json={"bbox": [20, 30, 120, 90]}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["bbox"] == [20, 30, 120, 90]


def test_patch_block_invalid_bbox_length(client, project_with_block):
    """bbox 长度不为 4 返回 422。"""
    resp = client.patch(
        "/api/projects/ch1/blocks/blk_000_000", json={"bbox": [1, 2, 3]}
    )
    assert resp.status_code == 422


def test_patch_block_invalid_bbox_order(client, project_with_block):
    """bbox x2<=x1 返回 422。"""
    resp = client.patch(
        "/api/projects/ch1/blocks/blk_000_000", json={"bbox": [100, 20, 10, 80]}
    )
    assert resp.status_code == 422


def test_batch_update_blocks_mark_reviewed(client, project_with_block):
    """批量标记 reviewed。"""
    # 添加第二个块
    block2 = TextBlock(
        id="blk_000_001",
        image_path="page_001.jpg",
        bbox=(50, 50, 150, 100),
        text="テスト",
        translation="测试",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
    )
    from manga_translator.storage.project_store import load_project

    proj = load_project(project_with_block)
    proj.images[0].blocks.append(block2)
    save_project(proj, project_with_block)

    resp = client.patch(
        "/api/projects/ch1/blocks",
        json={"block_ids": ["blk_000_000", "blk_000_001"], "status": STATUS_REVIEWED},
    )
    assert resp.status_code == 200
    assert resp.json()["updated"] == 2

    # 验证持久化
    proj2 = load_project(project_with_block)
    for b in proj2.images[0].blocks:
        assert b.status == STATUS_REVIEWED


def test_batch_update_blocks_clear_translation(client, project_with_block):
    """批量清空译文。"""
    resp = client.patch(
        "/api/projects/ch1/blocks",
        json={"block_ids": ["blk_000_000"], "translation": ""},
    )
    assert resp.status_code == 200
    assert resp.json()["updated"] == 1


def test_batch_update_blocks_project_not_found(client, test_root):
    """项目不存在时批量更新返回 404。"""
    resp = client.patch(
        "/api/projects/ch1/blocks",
        json={"block_ids": ["blk_000_000"], "status": "reviewed"},
    )
    assert resp.status_code == 404


def test_reocr_block_not_found(client, project_with_block):
    """reocr 块不存在返回 404。"""
    resp = client.post("/api/projects/ch1/blocks/blk_999_999/reocr")
    assert resp.status_code == 404


def test_reembed_block_not_found(client, project_with_block):
    """reembed 块不存在返回 404。"""
    resp = client.post("/api/projects/ch1/blocks/blk_999_999/reembed")
    assert resp.status_code == 404


def test_reembed_block_no_translation(client, project_with_block):
    """reembed 块无译文返回 422。"""
    # 清空译文
    client.patch(
        "/api/projects/ch1/blocks/blk_000_000", json={"translation": ""}
    )
    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reembed")
    assert resp.status_code == 422


# === 步骤 5 补充：reocr / reembed 成功路径 ===


def test_reocr_block_success(client, project_with_block, monkeypatch):
    """reocr 块成功返回 200，text 更新为识别结果，status=extracted。"""
    from manga_translator.web.routes import blocks as blocks_module
    from manga_translator.storage.project_store import load_project

    # mock OCR 单例的 recognize 返回固定文本
    # S1-4：blocks.py 改用 get_detector_and_ocr 统一单例，mock 其返回 (detector, ocr)
    mock_ocr = MagicMock()
    mock_ocr.recognize.return_value = "重新识别的文本"
    monkeypatch.setattr(
        blocks_module, "get_detector_and_ocr", lambda: (MagicMock(), mock_ocr)
    )

    # 初始状态为 translated，reocr 后应回到 extracted
    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reocr")
    assert resp.status_code == 200
    data = resp.json()
    assert data["text"] == "重新识别的文本"
    assert data["status"] == "extracted"

    # 验证持久化
    proj = load_project(project_with_block)
    block = proj.block_by_id("blk_000_000")
    assert block.text == "重新识别的文本"
    assert block.status == "extracted"


def test_reocr_block_project_not_found(client, test_root):
    """reocr 项目不存在返回 404。"""
    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reocr")
    assert resp.status_code == 404
    assert "项目不存在" in resp.json()["detail"]


# === V2.0.4.4：reocr 消耗 mask_dirty 标签 ===


def test_reocr_consumes_mask_dirty(client, project_with_block, monkeypatch):
    """mask_dirty=True 的块 re-OCR 时重生成 mask 并清除标签。"""
    import numpy as np
    from manga_translator.core.detector import TextRegion
    from manga_translator.storage.project_store import load_project

    # 设置块 mask_dirty=True
    proj = load_project(project_with_block)
    block = proj.block_by_id("blk_000_000")
    block.mask_dirty = True
    save_project(proj, project_with_block)

    # mock detector 和 OCR
    mock_detector = MagicMock()
    fake_mask = np.zeros((300, 200), dtype=np.uint8)
    fake_mask[20:80, 10:110] = 255
    mock_detector.detect.return_value = [
        TextRegion(bbox=(10, 20, 110, 80), orientation="horizontal", mask=fake_mask),
    ]
    mock_ocr = MagicMock()
    mock_ocr.recognize.return_value = "新文字"
    monkeypatch.setattr(
        "manga_translator.web.routes.blocks.get_detector_and_ocr",
        lambda: (mock_detector, mock_ocr),
    )
    # mock save_mask / save_mask_to_db 避免写盘
    monkeypatch.setattr(
        "manga_translator.storage.mask_store.save_mask",
        lambda *a, **kw: ".manga_translator/masks/page_001_blk_000_000.png",
    )
    monkeypatch.setattr(
        "manga_translator.storage.mask_store.save_mask_to_db", lambda *a, **kw: None,
    )

    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reocr")
    assert resp.status_code == 200, resp.text

    mock_detector.detect.assert_called_once()
    # 验证 mask_dirty 被清除
    proj = load_project(project_with_block)
    restored = proj.block_by_id("blk_000_000")
    assert restored.mask_dirty is False
    assert restored.mask_path is not None


def test_reocr_mask_dirty_false_skips_detect(client, project_with_block, monkeypatch):
    """mask_dirty=False 的块 re-OCR 不触发 detect。"""
    from manga_translator.storage.project_store import load_project

    proj = load_project(project_with_block)
    block = proj.block_by_id("blk_000_000")
    block.mask_dirty = False
    save_project(proj, project_with_block)

    mock_detector = MagicMock()
    mock_ocr = MagicMock()
    mock_ocr.recognize.return_value = "新文字"
    monkeypatch.setattr(
        "manga_translator.web.routes.blocks.get_detector_and_ocr",
        lambda: (mock_detector, mock_ocr),
    )

    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reocr")
    assert resp.status_code == 200
    mock_detector.detect.assert_not_called()


def test_reocr_block_image_missing_returns_404(client, project_with_block, monkeypatch):
    """reocr 时原图文件被删除返回 404。"""
    from manga_translator.web.routes import blocks as blocks_module

    mock_ocr = MagicMock()
    mock_ocr.recognize.return_value = "x"
    # S1-4：blocks.py 改用 get_detector_and_ocr 统一单例，mock 其返回 (detector, ocr)
    monkeypatch.setattr(
        blocks_module, "get_detector_and_ocr", lambda: (MagicMock(), mock_ocr)
    )
    # 删除原图
    (project_with_block / "page_001.jpg").unlink()

    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reocr")
    assert resp.status_code == 404
    assert "图片不存在" in resp.json()["detail"]


def test_reembed_block_success(client, project_with_block, monkeypatch):
    """reembed 块成功返回 200，包含 output_path 与 block_id。"""
    from manga_translator.web.routes import blocks as blocks_module

    # mock reembed_single_block 返回 dict，避免真实嵌字依赖字体
    fake_out = {"output_path": "/fake/output/page_001.jpg", "block_id": "blk_000_000"}
    monkeypatch.setattr(
        blocks_module, "reembed_single_block", lambda *a, **kw: fake_out
    )

    # 确保有译文
    client.patch(
        "/api/projects/ch1/blocks/blk_000_000", json={"translation": "你好"}
    )

    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reembed")
    assert resp.status_code == 200
    data = resp.json()
    assert data["block_id"] == "blk_000_000"
    assert "page_001.jpg" in data["output_path"]


def test_reembed_block_project_not_found(client, test_root):
    """reembed 项目不存在返回 404。"""
    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reembed")
    assert resp.status_code == 404
    assert "项目不存在" in resp.json()["detail"]


def test_reembed_block_failure_returns_500(client, project_with_block, monkeypatch):
    """reembed 内部异常返回 500。"""
    from manga_translator.web.routes import blocks as blocks_module

    def boom(*a, **kw):
        raise RuntimeError("font load failed")

    monkeypatch.setattr(blocks_module, "reembed_single_block", boom)

    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reembed")
    assert resp.status_code == 500
    assert "嵌字失败" in resp.json()["detail"]
    assert "font load failed" in resp.json()["detail"]


# === 单块重新翻译 (retranslate_block) ===


def test_retranslate_block_success(client, project_with_block, monkeypatch):
    """retranslate 块成功返回 200，translation 更新，status=translated。"""
    from manga_translator.storage.project_store import load_project, save_project
    from manga_translator.web.services.translation_service import TranslationResult

    def mock_translate_single_block(project, block_id, leaf_path, *, request=None):
        project.update_block(block_id, translation="重新翻译的文本", status="translated")
        save_project(project, leaf_path)
        return TranslationResult(block_id=block_id, translation="重新翻译的文本", success=True)

    monkeypatch.setattr(
        "manga_translator.web.services.translation_service.translate_single_block",
        mock_translate_single_block,
    )

    resp = client.post("/api/projects/ch1/blocks/blk_000_000/retranslate")
    assert resp.status_code == 200
    data = resp.json()
    assert data["translation"] == "重新翻译的文本"
    assert data["status"] == "translated"

    # 验证持久化
    proj = load_project(project_with_block)
    block = proj.block_by_id("blk_000_000")
    assert block.translation == "重新翻译的文本"
    assert block.status == "translated"


def test_retranslate_block_not_found(client, project_with_block):
    """retranslate 块不存在返回 404。"""
    resp = client.post("/api/projects/ch1/blocks/blk_999_999/retranslate")
    assert resp.status_code == 404
    assert "块不存在" in resp.json()["detail"]


def test_retranslate_block_project_not_found(client, test_root):
    """retranslate 项目不存在返回 404。"""
    resp = client.post("/api/projects/ch1/blocks/blk_000_000/retranslate")
    assert resp.status_code == 404
    assert "项目不存在" in resp.json()["detail"]


def test_retranslate_block_no_text_returns_422(client, project_with_block):
    """retranslate 块无原文返回 422。"""
    # 先清空 text，使块无可翻译原文
    client.patch("/api/projects/ch1/blocks/blk_000_000", json={"text": ""})

    resp = client.post("/api/projects/ch1/blocks/blk_000_000/retranslate")
    assert resp.status_code == 422
    assert "无原文" in resp.json()["detail"]


# === V1.1.3 Task 2：POST /blocks 创建新块 ===


def test_post_blocks_creates_new_block(client, project_with_block):
    """POST /blocks 成功创建新块，返回 201 + BlockResponse。

    初始 project_with_block 含 1 image 1 block（blk_000_000），先追加
    blk_000_001 凑成 2 blocks，再 POST 创建新块断言 id=blk_000_002。
    """
    from manga_translator.storage.project_store import load_project

    # 补一个 blk_000_001，使新块编号推进到 blk_000_002
    block2 = TextBlock(
        id="blk_000_001",
        image_path="page_001.jpg",
        bbox=(50, 50, 150, 100),
        text="テスト",
        translation="测试",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
    )
    proj = load_project(project_with_block)
    proj.images[0].blocks.append(block2)
    save_project(proj, project_with_block)

    resp = client.post(
        "/api/projects/ch1/blocks",
        json={
            "image_path": "page_001.jpg",
            "bbox": [10, 10, 100, 100],
            "text": "新块",
            "orientation": "horizontal",
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["id"] == "blk_000_002"
    assert data["image_path"] == "page_001.jpg"
    assert data["bbox"] == [10, 10, 100, 100]
    assert data["text"] == "新块"
    assert data["orientation"] == "horizontal"
    assert data["status"] == "extracted"
    assert data["translation"] is None

    # 验证持久化
    proj2 = load_project(project_with_block)
    new_block = proj2.block_by_id("blk_000_002")
    assert new_block is not None
    assert new_block.text == "新块"


def test_post_blocks_404_when_project_missing(client, test_root):
    """项目不存在（无 project.json）返回 404。"""
    resp = client.post(
        "/api/projects/ch1/blocks",
        json={"image_path": "page_001.jpg", "bbox": [10, 10, 100, 100]},
    )
    assert resp.status_code == 404
    assert "项目不存在" in resp.json()["detail"]


def test_post_blocks_409_when_task_running(client, project_with_block, monkeypatch):
    """任务运行中返回 409。"""
    from manga_translator.web.tasks import TaskManager

    monkeypatch.setattr(TaskManager, "is_running", lambda self, leaf: True)

    resp = client.post(
        "/api/projects/ch1/blocks",
        json={"image_path": "page_001.jpg", "bbox": [10, 10, 100, 100]},
    )
    assert resp.status_code == 409
    assert "任务正在运行" in resp.json()["detail"]


def test_post_blocks_422_when_image_path_not_in_project(client, project_with_block):
    """image_path 不在 project.images 中返回 422。"""
    resp = client.post(
        "/api/projects/ch1/blocks",
        json={"image_path": "nonexistent.jpg", "bbox": [10, 10, 100, 100]},
    )
    assert resp.status_code == 422
    assert "图片不存在" in resp.json()["detail"]


def test_post_blocks_422_when_bbox_invalid(client, project_with_block):
    """bbox 非法（x2 <= x1+10）返回 422。"""
    resp = client.post(
        "/api/projects/ch1/blocks",
        json={"image_path": "page_001.jpg", "bbox": [0, 0, 5, 5]},
    )
    assert resp.status_code == 422
    assert "bbox 非法" in resp.json()["detail"]


def test_post_blocks_422_when_bbox_exceeds_image_bounds(client, project_with_block):
    """bbox 超出图片边界返回 422。"""
    resp = client.post(
        "/api/projects/ch1/blocks",
        json={"image_path": "page_001.jpg", "bbox": [0, 0, 99999, 99999]},
    )
    assert resp.status_code == 422
    assert "bbox 超出图片边界" in resp.json()["detail"]


def test_post_blocks_with_block_id_reorders_existing_blocks(client, project_with_block):
    """提供 block_id 与已有块冲突时，后端重排后续块编号。"""
    from manga_translator.storage.project_store import load_project

    # 补全 blk_000_001 到 blk_000_003
    for block_idx in (1, 2, 3):
        block = TextBlock(
            id=f"blk_000_{block_idx:03d}",
            image_path="page_001.jpg",
            bbox=(50, 50, 150, 100),
            text="テスト",
            translation="测试",
            orientation=ORIENTATION_HORIZONTAL,
            status=STATUS_TRANSLATED,
        )
        proj = load_project(project_with_block)
        proj.images[0].blocks.append(block)
        save_project(proj, project_with_block)

    resp = client.post(
        "/api/projects/ch1/blocks",
        json={
            "image_path": "page_001.jpg",
            "bbox": [10, 10, 100, 100],
            "text": "插入块",
            "block_id": "002",
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["id"] == "blk_000_002"
    assert data["text"] == "插入块"

    # 验证持久化：原 002->003, 003->004
    proj2 = load_project(project_with_block)
    ids = {b.id for b in proj2.images[0].blocks}
    assert ids == {
        "blk_000_000",
        "blk_000_001",
        "blk_000_002",  # 新块
        "blk_000_003",  # 原 002
        "blk_000_004",  # 原 003
    }


def test_post_blocks_with_block_id_out_of_range(client, project_with_block):
    """block_id 编号超出 0-999 范围返回 422。"""
    resp = client.post(
        "/api/projects/ch1/blocks",
        json={
            "image_path": "page_001.jpg",
            "bbox": [10, 10, 100, 100],
            "block_id": "1000",
        },
    )
    assert resp.status_code == 422
    assert "编号超出范围" in resp.json()["detail"]


def test_post_blocks_without_image_path_returns_422(client, project_with_block):
    """image_path 为必填字段，缺失时返回 422。"""
    resp = client.post(
        "/api/projects/ch1/blocks",
        json={"bbox": [10, 10, 100, 100]},
    )
    assert resp.status_code == 422


# === V1.1.3 Task 3：DELETE /blocks/{block_id} 删除文字块 ===


def test_delete_block_returns_204(client, project_with_block):
    """DELETE /blocks/{existing_id} 成功返回 204，project.json 中该块已移除。"""
    from manga_translator.storage.project_store import load_project

    # 追加第二个块凑成 2 blocks，便于验证删除后剩 1 个
    block2 = TextBlock(
        id="blk_000_001",
        image_path="page_001.jpg",
        bbox=(50, 50, 150, 100),
        text="テスト",
        translation="测试",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
    )
    proj = load_project(project_with_block)
    proj.images[0].blocks.append(block2)
    save_project(proj, project_with_block)

    resp = client.delete("/api/projects/ch1/blocks/blk_000_000")
    assert resp.status_code == 204
    # 204 无 body
    assert resp.content in (b"", b"null")

    # 验证持久化：删除后剩 1 个块，且不再是 blk_000_000
    proj2 = load_project(project_with_block)
    assert len(proj2.images[0].blocks) == 1
    assert proj2.block_by_id("blk_000_000") is None
    assert proj2.block_by_id("blk_000_001") is not None


def test_delete_block_404_when_block_not_found(client, project_with_block):
    """DELETE /blocks/nonexistent_id 返回 404。"""
    resp = client.delete("/api/projects/ch1/blocks/blk_999_999")
    assert resp.status_code == 404
    assert "块不存在" in resp.json()["detail"]


def test_delete_block_409_when_task_running(client, project_with_block, monkeypatch):
    """任务运行中返回 409。"""
    from manga_translator.web.tasks import TaskManager

    monkeypatch.setattr(TaskManager, "is_running", lambda self, leaf: True)

    resp = client.delete("/api/projects/ch1/blocks/blk_000_000")
    assert resp.status_code == 409
    assert "任务正在运行" in resp.json()["detail"]


# === S1-4：OCR 双单例统一 ===


def test_blocks_uses_unified_ocr_singleton(monkeypatch):
    """S1-4：blocks.py 应使用 tasks.get_detector_and_ocr 统一单例，
    不应保留独立的 _ocr_instance。

    验证方式：
    1. blocks 模块不应有 _ocr_instance 或 _get_ocr 符号
    2. blocks 模块应 import get_detector_and_ocr
    """
    import inspect
    from manga_translator.web.routes import blocks

    # blocks 模块不应有独立单例
    assert not hasattr(blocks, "_ocr_instance"), "blocks 不应保留独立 _ocr_instance"
    assert not hasattr(blocks, "_get_ocr"), "blocks 不应保留独立 _get_ocr 函数"

    # blocks 模块源码应 import get_detector_and_ocr
    source = inspect.getsource(blocks)
    assert "get_detector_and_ocr" in source, "blocks 应使用 get_detector_and_ocr 统一单例"


def test_blocks_reocr_catches_specific_exceptions_not_bare_exception():
    """S1-5：blocks.py reocr 路由应捕获具体异常类型，不应使用 except Exception。"""
    import inspect
    from manga_translator.web.routes import blocks

    source = inspect.getsource(blocks.reocr_block)
    assert "except Exception" not in source, \
        "reocr_block 不应使用 except Exception，应改为具体异常类型"


# === V2.0.4.3 Spec 3：reocr_block 按 ocr_backend 选择引擎 + 回退标记 ===


def _patch_config_for_backend(monkeypatch, ocr_backend: str, vl_expand_ratio: float = 0.1):
    """辅助：patch load_config 返回指定 ocr_backend 与 vl_expand_ratio 的 AppConfig。

    用 monkeypatch 替换 blocks 模块引用的 load_config，避免触达真实文件系统。
    """
    from manga_translator.config import AppConfig
    from manga_translator.web.routes import blocks as blocks_module

    cfg = AppConfig(ocr_backend=ocr_backend, vl_expand_ratio=vl_expand_ratio)
    monkeypatch.setattr(blocks_module, "load_config", lambda: cfg)


def test_reocr_block_response_includes_ocr_fallback_field(client, project_with_block, monkeypatch):
    """BlockResponse 必须包含 ocr_fallback 字段（默认 False）。"""
    from manga_translator.web.routes import blocks as blocks_module

    mock_ocr = MagicMock()
    mock_ocr.recognize.return_value = "x"
    monkeypatch.setattr(
        blocks_module, "get_detector_and_ocr", lambda: (MagicMock(), mock_ocr)
    )
    _patch_config_for_backend(monkeypatch, "manga_ocr")

    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reocr")
    assert resp.status_code == 200
    assert "ocr_fallback" in resp.json()
    assert resp.json()["ocr_fallback"] is False


def test_reocr_block_manga_ocr_backend_does_not_expand_bbox(client, project_with_block, monkeypatch):
    """manga_ocr 后端：直接识别原 bbox 裁剪图，不调用 _get_recognize_fn。"""
    from manga_translator.web.routes import blocks as blocks_module
    from manga_translator.web.routes import _shared as shared_module

    mock_ocr = MagicMock()
    mock_ocr.recognize.return_value = "manga ocr 文本"
    monkeypatch.setattr(
        blocks_module, "get_detector_and_ocr", lambda: (MagicMock(), mock_ocr)
    )
    _patch_config_for_backend(monkeypatch, "manga_ocr", vl_expand_ratio=0.1)

    # _get_recognize_fn 不应被调用：若被调用则抛错使测试失败
    def _should_not_be_called(_backend: str):
        raise AssertionError("manga_ocr 不应调用 _get_recognize_fn")

    monkeypatch.setattr(shared_module, "_get_recognize_fn", _should_not_be_called)

    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reocr")
    assert resp.status_code == 200
    assert resp.json()["text"] == "manga ocr 文本"
    assert resp.json()["ocr_fallback"] is False
    mock_ocr.recognize.assert_called_once()


def test_reocr_block_paddleocr_vl_backend_uses_vl_engine(client, project_with_block, monkeypatch):
    """paddleocr_vl_manga 后端：扩边裁剪 → VL 识别 → 不回退，ocr_fallback=False。"""
    from manga_translator.web.routes import blocks as blocks_module
    from manga_translator.web.routes import _shared as shared_module

    # manga-ocr 单例（回退用，不应被调用）
    mock_manga_ocr = MagicMock()
    mock_manga_ocr.recognize.return_value = "manga fallback"
    monkeypatch.setattr(
        blocks_module, "get_detector_and_ocr", lambda: (MagicMock(), mock_manga_ocr)
    )
    _patch_config_for_backend(monkeypatch, "paddleocr_vl_manga", vl_expand_ratio=0.1)

    # VL recognize_fn mock：返回非空文本
    fake_vl_fn = MagicMock(return_value="VL 识别结果")
    monkeypatch.setattr(shared_module, "_get_recognize_fn", lambda b: fake_vl_fn)

    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reocr")
    assert resp.status_code == 200
    data = resp.json()
    assert data["text"] == "VL 识别结果"
    assert data["ocr_fallback"] is False
    fake_vl_fn.assert_called_once()
    mock_manga_ocr.recognize.assert_not_called()


def test_reocr_block_paddleocr_vl_manga_uses_manga_variant(client, project_with_block, monkeypatch):
    """paddleocr_vl_manga 后端：_get_recognize_fn 接收 'paddleocr_vl_manga'。"""
    from manga_translator.web.routes import blocks as blocks_module
    from manga_translator.web.routes import _shared as shared_module

    mock_manga_ocr = MagicMock()
    mock_manga_ocr.recognize.return_value = "manga fallback"
    monkeypatch.setattr(
        blocks_module, "get_detector_and_ocr", lambda: (MagicMock(), mock_manga_ocr)
    )
    _patch_config_for_backend(monkeypatch, "paddleocr_vl_manga")

    captured_backend = {}

    def fake_get_fn(backend: str):
        captured_backend["value"] = backend
        fn = MagicMock(return_value="漫画特化结果")
        return fn

    monkeypatch.setattr(shared_module, "_get_recognize_fn", fake_get_fn)

    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reocr")
    assert resp.status_code == 200
    assert resp.json()["text"] == "漫画特化结果"
    assert captured_backend["value"] == "paddleocr_vl_manga"


def test_reocr_block_paddleocr_backend_uses_paddle_engine(client, project_with_block, monkeypatch):
    """paddleocr 后端：_get_recognize_fn 接收 'paddleocr' 并使用其结果。"""
    from manga_translator.web.routes import blocks as blocks_module
    from manga_translator.web.routes import _shared as shared_module

    mock_manga_ocr = MagicMock()
    mock_manga_ocr.recognize.return_value = "manga fallback"
    monkeypatch.setattr(
        blocks_module, "get_detector_and_ocr", lambda: (MagicMock(), mock_manga_ocr)
    )
    _patch_config_for_backend(monkeypatch, "paddleocr")

    captured_backend = {}

    def fake_get_fn(backend: str):
        captured_backend["value"] = backend
        return MagicMock(return_value="PP-OCRv4 结果")

    monkeypatch.setattr(shared_module, "_get_recognize_fn", fake_get_fn)

    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reocr")
    assert resp.status_code == 200
    assert resp.json()["text"] == "PP-OCRv4 结果"
    assert captured_backend["value"] == "paddleocr"


def test_reocr_block_vl_empty_falls_back_to_manga_ocr(client, project_with_block, monkeypatch):
    """VL 返回空字符串时回退 manga-ocr，ocr_fallback=True。"""
    from manga_translator.web.routes import blocks as blocks_module
    from manga_translator.web.routes import _shared as shared_module
    from manga_translator.storage.project_store import load_project

    # manga-ocr 回退返回非空文本
    mock_manga_ocr = MagicMock()
    mock_manga_ocr.recognize.return_value = "manga 回退文本"
    monkeypatch.setattr(
        blocks_module, "get_detector_and_ocr", lambda: (MagicMock(), mock_manga_ocr)
    )
    _patch_config_for_backend(monkeypatch, "paddleocr_vl_manga")

    # VL 返回空 → 触发回退
    fake_vl_fn = MagicMock(return_value="")
    monkeypatch.setattr(shared_module, "_get_recognize_fn", lambda b: fake_vl_fn)

    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reocr")
    assert resp.status_code == 200
    data = resp.json()
    assert data["text"] == "manga 回退文本"
    assert data["ocr_fallback"] is True
    fake_vl_fn.assert_called_once()
    mock_manga_ocr.recognize.assert_called_once()

    # 验证持久化
    proj = load_project(project_with_block)
    block = proj.block_by_id("blk_000_000")
    assert block.ocr_fallback is True


def test_reocr_block_vl_error_falls_back_to_manga_ocr(client, project_with_block, monkeypatch):
    """VL 识别抛 OCRError 时回退 manga-ocr，ocr_fallback=True。"""
    from manga_translator.exceptions import OCRError
    from manga_translator.web.routes import blocks as blocks_module
    from manga_translator.web.routes import _shared as shared_module

    mock_manga_ocr = MagicMock()
    mock_manga_ocr.recognize.return_value = "manga 回退文本"
    monkeypatch.setattr(
        blocks_module, "get_detector_and_ocr", lambda: (MagicMock(), mock_manga_ocr)
    )
    _patch_config_for_backend(monkeypatch, "paddleocr_vl_manga")

    def raise_ocr_error(_img):
        raise OCRError("VL 引擎异常")

    fake_vl_fn = MagicMock(side_effect=raise_ocr_error)
    monkeypatch.setattr(shared_module, "_get_recognize_fn", lambda b: fake_vl_fn)

    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reocr")
    assert resp.status_code == 200
    data = resp.json()
    assert data["text"] == "manga 回退文本"
    assert data["ocr_fallback"] is True
    mock_manga_ocr.recognize.assert_called_once()


def test_reocr_block_vl_empty_and_manga_empty_returns_failed(client, project_with_block, monkeypatch):
    """VL 与 manga-ocr 均返回空时，status=failed，ocr_fallback=False。"""
    from manga_translator.web.routes import blocks as blocks_module
    from manga_translator.web.routes import _shared as shared_module

    mock_manga_ocr = MagicMock()
    mock_manga_ocr.recognize.return_value = ""
    monkeypatch.setattr(
        blocks_module, "get_detector_and_ocr", lambda: (MagicMock(), mock_manga_ocr)
    )
    _patch_config_for_backend(monkeypatch, "paddleocr_vl_manga")

    fake_vl_fn = MagicMock(return_value="")
    monkeypatch.setattr(shared_module, "_get_recognize_fn", lambda b: fake_vl_fn)

    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reocr")
    assert resp.status_code == 200
    data = resp.json()
    assert data["text"] == ""
    assert data["status"] == "failed"
    assert data["ocr_fallback"] is False


def test_reocr_block_vl_expand_ratio_zero_does_not_expand(client, project_with_block, monkeypatch):
    """vl_expand_ratio=0 时 expand_bbox 返回原 bbox，VL 仍被调用。"""
    from manga_translator.web.routes import blocks as blocks_module
    from manga_translator.web.routes import _shared as shared_module

    mock_manga_ocr = MagicMock()
    mock_manga_ocr.recognize.return_value = "manga fallback"
    monkeypatch.setattr(
        blocks_module, "get_detector_and_ocr", lambda: (MagicMock(), mock_manga_ocr)
    )
    _patch_config_for_backend(monkeypatch, "paddleocr_vl_manga", vl_expand_ratio=0.0)

    fake_vl_fn = MagicMock(return_value="VL 结果")
    monkeypatch.setattr(shared_module, "_get_recognize_fn", lambda b: fake_vl_fn)

    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reocr")
    assert resp.status_code == 200
    assert resp.json()["text"] == "VL 结果"
    fake_vl_fn.assert_called_once()


# === V2.0.4.4：create/update 打 mask_dirty 标签 ===


def test_create_block_sets_mask_dirty(client, project_with_block):
    """创建新块后 mask_dirty=True（新块无 mask）。"""
    from manga_translator.storage.project_store import load_project

    resp = client.post(
        "/api/projects/ch1/blocks",
        json={
            "image_path": "page_001.jpg",
            "bbox": [20, 20, 100, 100],
            "text": "",
            "orientation": "horizontal",
        },
    )
    assert resp.status_code == 201, resp.text
    new_id = resp.json()["id"]

    proj = load_project(project_with_block)
    new_block = proj.block_by_id(new_id)
    assert new_block.mask_dirty is True


def test_update_block_bbox_sets_mask_dirty(client, project_with_block):
    """修改 bbox → mask_dirty=True。"""
    from manga_translator.storage.project_store import load_project

    # 先确保 mask_dirty=False
    proj = load_project(project_with_block)
    block = proj.block_by_id("blk_000_000")
    block.mask_dirty = False
    save_project(proj, project_with_block)

    resp = client.patch(
        "/api/projects/ch1/blocks/blk_000_000",
        json={"bbox": [10, 10, 120, 90]},
    )
    assert resp.status_code == 200, resp.text

    proj = load_project(project_with_block)
    restored = proj.block_by_id("blk_000_000")
    assert restored.mask_dirty is True


def test_update_block_text_not_set_mask_dirty(client, project_with_block):
    """修改 text 不打 mask_dirty 标签。"""
    from manga_translator.storage.project_store import load_project

    proj = load_project(project_with_block)
    block = proj.block_by_id("blk_000_000")
    block.mask_dirty = False
    save_project(proj, project_with_block)

    resp = client.patch(
        "/api/projects/ch1/blocks/blk_000_000",
        json={"text": "新原文"},
    )
    assert resp.status_code == 200

    proj = load_project(project_with_block)
    restored = proj.block_by_id("blk_000_000")
    assert restored.mask_dirty is False


def test_update_block_embed_bbox_sets_mask_dirty(client, project_with_block):
    """修改 embed_bbox → mask_dirty=True。"""
    from manga_translator.storage.project_store import load_project

    proj = load_project(project_with_block)
    block = proj.block_by_id("blk_000_000")
    block.mask_dirty = False
    save_project(proj, project_with_block)

    resp = client.patch(
        "/api/projects/ch1/blocks/blk_000_000",
        json={"embed_bbox": [10, 10, 120, 90]},
    )
    assert resp.status_code == 200, resp.text

    proj = load_project(project_with_block)
    restored = proj.block_by_id("blk_000_000")
    assert restored.mask_dirty is True
