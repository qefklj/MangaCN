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
