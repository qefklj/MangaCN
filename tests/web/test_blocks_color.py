"""V2.1.10 字体颜色过滤功能测试。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from fastapi.testclient import TestClient


@pytest.fixture
def color_project(tmp_path: Path):
    """创建一个包含 2 张图、每张 2 个块的项目，带 mask。"""
    from manga_translator.models.project import Project
    from manga_translator.models.text_block import TextBlock, STATUS_EXTRACTED
    from manga_translator.storage.project_store import save_project
    from manga_translator.storage.mask_store import save_mask

    proj_dir = tmp_path / "test_proj"
    proj_dir.mkdir()
    mt_dir = proj_dir / ".manga_translator"
    mt_dir.mkdir()

    # 创建 2 张 200x200 的图
    for i in range(2):
        img = Image.new("RGB", (200, 200), (255, 255, 255))
        img.save(proj_dir / f"page_{i}.png")

    proj = Project(root_path=str(tmp_path), images=[])
    from manga_translator.models.project import ImageRecord

    for i in range(2):
        img_info = ImageRecord(
            path=f"page_{i}.png",
            width=200,
            height=200,
            blocks=[],
        )
        for j in range(2):
            block = TextBlock(
                id=f"blk_{i:03d}_{j:03d}",
                image_path=f"page_{i}.png",
                bbox=(10 + j * 80, 10, 70 + j * 80, 50),
                text=f"text_{i}_{j}",
                orientation="horizontal",
                status=STATUS_EXTRACTED,
            )
            # 保存 mask：白色背景上一个矩形区域
            mask = np.zeros((200, 200), dtype=np.uint8)
            mask[10:50, 10 + j * 80 : 70 + j * 80] = 255
            mask_path = save_mask(proj_dir, f"page_{i}.png", block.id, mask)
            block.mask_path = mask_path
            img_info.blocks.append(block)
        proj.images.append(img_info)

    save_project(proj, proj_dir)
    return tmp_path, proj_dir


@pytest.fixture
def client(color_project):
    """创建带项目数据的 TestClient。"""
    from manga_translator.web.app import create_app

    root, _ = color_project
    app = create_app(str(root))
    return TestClient(app), color_project


class TestGetBlockColor:
    """GET /api/projects/{leaf}/blocks/{block_id}/color"""

    def test_returns_color_for_block_with_mask(self, client):
        c, (root, proj_dir) = client
        resp = c.get("/api/projects/test_proj/blocks/blk_000_000/color")
        assert resp.status_code == 200
        data = resp.json()
        assert data["block_id"] == "blk_000_000"
        assert len(data["color"]) == 3
        assert data["color_hex"].startswith("#")

    def test_returns_404_for_nonexistent_block(self, client):
        c, _ = client
        resp = c.get("/api/projects/test_proj/blocks/blk_999_999/color")
        assert resp.status_code == 404

    def test_returns_black_for_block_without_mask(self, client):
        c, (root, proj_dir) = client
        # 修改一个块去掉 mask_path
        from manga_translator.storage.project_store import load_project, save_project

        proj = load_project(proj_dir)
        proj.images[0].blocks[0].mask_path = None
        save_project(proj, proj_dir)

        resp = c.get("/api/projects/test_proj/blocks/blk_000_000/color")
        assert resp.status_code == 200
        data = resp.json()
        assert data["color"] == [0, 0, 0]


class TestMatchColor:
    """POST /api/projects/{leaf}/blocks:match-color"""

    def test_returns_matching_blocks(self, client):
        c, (root, proj_dir) = client
        resp = c.post(
            "/api/projects/test_proj/blocks:match-color",
            json={"block_id": "blk_000_000", "tolerance": 30},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "matching_block_ids" in data
        assert "color" in data
        assert "color_hex" in data
        assert "count" in data
        assert isinstance(data["matching_block_ids"], list)
        # 至少匹配到自己
        assert "blk_000_000" in data["matching_block_ids"]

    def test_tolerance_zero_only_matches_exact(self, client):
        c, _ = client
        resp = c.post(
            "/api/projects/test_proj/blocks:match-color",
            json={"block_id": "blk_000_000", "tolerance": 0},
        )
        assert resp.status_code == 200
        data = resp.json()
        # 所有块都在白色背景上，mask 区域也是白色，颜色相同应全部匹配
        assert data["count"] >= 1

    def test_returns_404_for_nonexistent_block(self, client):
        c, _ = client
        resp = c.post(
            "/api/projects/test_proj/blocks:match-color",
            json={"block_id": "blk_999_999", "tolerance": 30},
        )
        assert resp.status_code == 404

    def test_large_tolerance_matches_all(self, client):
        c, _ = client
        resp = c.post(
            "/api/projects/test_proj/blocks:match-color",
            json={"block_id": "blk_000_000", "tolerance": 500},
        )
        assert resp.status_code == 200
        data = resp.json()
        # tolerance=500 时所有块都应匹配
        assert data["count"] == 4


class TestBatchDeleteBlocks:
    """POST /api/projects/{leaf}/blocks:batch-delete"""

    def test_deletes_multiple_blocks(self, client):
        c, (root, proj_dir) = client
        resp = c.post(
            "/api/projects/test_proj/blocks:batch-delete",
            json={"block_ids": ["blk_000_000", "blk_000_001"]},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["deleted"] == 2

        # 验证块确实被删除
        resp2 = c.get("/api/projects/test_proj/blocks/blk_000_000/color")
        assert resp2.status_code == 404

    def test_partial_delete_with_nonexistent_ids(self, client):
        c, _ = client
        resp = c.post(
            "/api/projects/test_proj/blocks:batch-delete",
            json={"block_ids": ["blk_000_000", "blk_999_999"]},
        )
        assert resp.status_code == 200
        data = resp.json()
        # 只有存在的块被删除
        assert data["deleted"] == 1

    def test_empty_list_returns_zero(self, client):
        c, _ = client
        resp = c.post(
            "/api/projects/test_proj/blocks:batch-delete",
            json={"block_ids": []},
        )
        assert resp.status_code == 200
        assert resp.json()["deleted"] == 0