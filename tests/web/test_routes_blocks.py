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
    from pathlib import Path as _Path

    # mock embed_block 返回路径，避免真实嵌字依赖字体
    fake_out = _Path("/fake/output/page_001.jpg")
    monkeypatch.setattr(
        blocks_module, "embed_block", lambda *a, **kw: fake_out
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

    monkeypatch.setattr(blocks_module, "embed_block", boom)

    resp = client.post("/api/projects/ch1/blocks/blk_000_000/reembed")
    assert resp.status_code == 500
    assert "嵌字失败" in resp.json()["detail"]
    assert "font load failed" in resp.json()["detail"]


# === 单块重新翻译 (retranslate_block) ===


def test_retranslate_block_success(client, project_with_block, monkeypatch):
    """retranslate 块成功返回 200，translation 更新，status=translated。"""
    from manga_translator.storage.project_store import load_project
    from manga_translator.web.routes import blocks as blocks_module

    # mock 翻译器：translate_batch 返回固定译文，close 为空操作
    fake_translator = MagicMock()
    fake_translator.translate_batch = MagicMock(
        return_value={"blk_000_000": "重新翻译的文本"}
    )
    fake_translator.close = MagicMock()
    # S2-4：create_translator 现在用 with 语法，需配置 __enter__ 返回自身
    fake_translator.__enter__.return_value = fake_translator
    monkeypatch.setattr(
        blocks_module, "create_translator", lambda cfg: fake_translator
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
