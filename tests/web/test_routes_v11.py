"""测试 V1.1 新增/扩展的 API 路由（SubTask 32.1-32.6）。

覆盖 spec v1.1-folder-and-pipeline-modularization 的 Task 32：
- GET /api/projects：返回 tree + projects 双字段
- GET /api/projects?q=xxx：检索过滤
- POST /api/projects/batch/start：批量启动
- POST /api/projects/{leaf}/reextract：单张/全部重提取
- POST /api/projects/{leaf}/blocks/{id}/reembed：扩展 font_path / embed_bbox 字段
- GET/PUT /api/config/export：导出配置读写
"""
from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from manga_translator.config import AppConfig
from manga_translator.models.project import ImageRecord, Project
from manga_translator.models.text_block import (
    ORIENTATION_HORIZONTAL,
    STATUS_REVIEWED,
    STATUS_TRANSLATED,
    TextBlock,
)
from manga_translator.storage.project_store import save_project


# === SubTask 32.1: GET /api/projects 返回 tree + projects ===


def test_list_projects_returns_tree_and_projects(client, test_root):
    """GET /api/projects 返回 tree + projects 双字段。"""
    resp = client.get("/api/projects")
    assert resp.status_code == 200
    data = resp.json()
    assert "tree" in data
    assert "projects" in data
    # tree 的根节点 name 应等于 test_root.name
    assert data["tree"]["name"] == test_root.name
    # projects 应包含 ch1 / ch2
    leaves = [p["leaf"] for p in data["projects"]]
    assert "ch1" in leaves
    assert "ch2" in leaves


def test_list_projects_tree_contains_leaf_info(client, test_root):
    """GET /api/projects 返回的 tree 含叶子节点的 leaf_info。"""
    resp = client.get("/api/projects")
    data = resp.json()
    tree = data["tree"]
    # 找到 ch1 叶子节点
    ch1_node = next(c for c in tree["children"] if c["name"] == "ch1")
    assert ch1_node["leaf_info"] is not None
    assert ch1_node["leaf_info"]["page_count"] == 2  # conftest 中每个 ch 含 2 张图
    assert ch1_node["leaf_info"]["has_project"] is False
    assert ch1_node["leaf_info"]["stage"] == ""


# === SubTask 32.2: GET /api/projects?q=xxx 检索过滤 ===


def test_list_projects_filters_by_q(client, test_root):
    """q 参数过滤 tree 与 projects。"""
    # conftest 已含 ch1 / ch2 两个项目
    resp = client.get("/api/projects?q=ch1")
    assert resp.status_code == 200
    data = resp.json()
    # projects 中只含 ch1
    leaves = [p["leaf"] for p in data["projects"]]
    assert leaves == ["ch1"]
    # tree 中只含 ch1 节点
    tree = data["tree"]
    child_names = [c["name"] for c in tree["children"]]
    assert "ch1" in child_names
    assert "ch2" not in child_names


def test_list_projects_q_case_insensitive(client, test_root):
    """q 检索大小写不敏感。"""
    resp = client.get("/api/projects?q=CH1")
    data = resp.json()
    leaves = [p["leaf"] for p in data["projects"]]
    assert "ch1" in leaves


def test_list_projects_q_no_match_returns_empty(client, test_root):
    """q 不匹配任何项目时返回空列表与空 children。"""
    resp = client.get("/api/projects?q=nonexistent_xyz")
    data = resp.json()
    assert data["projects"] == []
    assert data["total"] == 0


# === SubTask 32.3: POST /api/projects/batch/start 批量启动 ===


def test_batch_start_returns_202_with_batch_id(client, monkeypatch):
    """POST /api/projects/batch/start 返回 202 + batch_id。"""
    # mock run_full_pipeline 避免真实执行
    monkeypatch.setattr(
        "manga_translator.web.tasks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )
    monkeypatch.setattr(
        "manga_translator.web.task_manager.run_full_pipeline",
        lambda *a, **kw: MagicMock(),
    )
    payload = {
        "leaf_paths": ["ch1", "ch2"],
        "stage_switches": {"extract": {"enabled": True, "pause_after": False}},
        "pause_after": {},
        "ollama_url": "http://localhost:11434",
        "model": "test",
        "context_size": 4096,
        "font_path": None,
    }
    resp = client.post("/api/projects/batch/start", json=payload)
    assert resp.status_code == 202
    data = resp.json()
    assert "batch_id" in data
    assert data["batch_id"].startswith("batch_")
    assert data["total"] == 2


def test_batch_start_returns_422_when_leaf_paths_missing(client):
    """请求体缺少 leaf_paths 字段返回 422。"""
    payload = {
        "ollama_url": "http://localhost:11434",
        "model": "test",
        "context_size": 4096,
        "font_path": None,
    }
    resp = client.post("/api/projects/batch/start", json=payload)
    assert resp.status_code == 422


def test_batch_progress_returns_404_for_unknown_batch(client):
    """GET /api/projects/batch/{unknown}/progress 返回 404。"""
    resp = client.get("/api/projects/batch/nonexistent_batch_id/progress")
    assert resp.status_code == 404
    assert "批量任务不存在" in resp.json()["detail"]


def test_batch_cancel_returns_404_for_unknown_batch(client):
    """POST /api/projects/batch/{unknown}/cancel 返回 404。"""
    resp = client.post("/api/projects/batch/nonexistent_batch_id/cancel")
    assert resp.status_code == 404
    assert "批量任务不存在" in resp.json()["detail"]


def test_batch_start_and_query_progress(client, monkeypatch):
    """批量启动后能查询到进度，最终全部 done。"""
    monkeypatch.setattr(
        "manga_translator.web.tasks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )
    monkeypatch.setattr(
        "manga_translator.web.task_manager.run_full_pipeline",
        lambda *a, **kw: MagicMock(),
    )
    payload = {
        "leaf_paths": ["ch1"],
        "ollama_url": "http://localhost:11434",
        "model": "test",
        "context_size": 4096,
        "font_path": None,
    }
    resp = client.post("/api/projects/batch/start", json=payload)
    batch_id = resp.json()["batch_id"]

    # 轮询直到完成（最多 3 秒）
    deadline = time.time() + 3.0
    final = None
    while time.time() < deadline:
        prog = client.get(f"/api/projects/batch/{batch_id}/progress")
        if prog.status_code == 200:
            data = prog.json()
            if data["done"] + data["failed"] >= data["total"]:
                final = data
                break
        time.sleep(0.05)
    assert final is not None
    assert final["total"] == 1
    assert final["done"] == 1


# === SubTask 32.4: POST /api/projects/{leaf}/reextract 单张/全部 ===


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


def test_reextract_single_image_returns_200(client, extracted_project, monkeypatch):
    """POST /api/projects/{leaf}/reextract with image_path 返回 200。"""
    # mock reextract_image 避免真实 OCR
    new_blocks = [TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(5, 10, 50, 60),
        text="新OCR结果",
        orientation=ORIENTATION_HORIZONTAL,
    )]
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.get_detector_and_ocr",
        lambda: (MagicMock(), MagicMock()),
    )
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.reextract_image",
        lambda proj, img_path, det, ocr, **kw: proj,
    )

    resp = client.post(
        "/api/projects/ch1/reextract",
        json={"image_path": "page_001.jpg"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["leaf"] == "ch1"
    assert "images" in data


def test_reextract_all_images_returns_200(client, extracted_project, monkeypatch):
    """POST /api/projects/{leaf}/reextract with all=true 返回 200。"""
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.get_detector_and_ocr",
        lambda: (MagicMock(), MagicMock()),
    )
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.reextract_all_images",
        lambda proj, det, ocr, **kw: proj,
    )

    resp = client.post(
        "/api/projects/ch1/reextract",
        json={"all": True},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["leaf"] == "ch1"
    assert "images" in data


def test_reextract_returns_422_when_no_params(client, extracted_project):
    """既无 image_path 也无 all=True 时返回 422。"""
    resp = client.post("/api/projects/ch1/reextract", json={})
    assert resp.status_code == 422
    assert "需指定" in resp.json()["detail"]


def test_reextract_returns_422_when_both_params_given(client, extracted_project):
    """image_path 与 all=True 同时给出时返回 422。"""
    resp = client.post(
        "/api/projects/ch1/reextract",
        json={"image_path": "page_001.jpg", "all": True},
    )
    assert resp.status_code == 422
    assert "互斥" in resp.json()["detail"]


def test_reextract_returns_404_when_project_not_found(client):
    """项目不存在（无 project.json）返回 404。"""
    resp = client.post(
        "/api/projects/ch1/reextract",
        json={"image_path": "page_001.jpg"},
    )
    assert resp.status_code == 404
    assert "项目不存在" in resp.json()["detail"]


# === SubTask 32.5: POST /api/projects/{leaf}/blocks/{id}/reembed 扩展字段 ===


@pytest.fixture
def project_with_reviewed_block(test_root: Path) -> Path:
    """在 ch1 下创建含已校对块的项目，原图已存在。"""
    ch1 = test_root / "ch1"
    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(10, 20, 110, 80),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_REVIEWED,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(ch1), stage="awaiting_review", images=[img])
    save_project(proj, ch1)
    return ch1


def test_reembed_with_font_path_persists_to_block(
    client, project_with_reviewed_block, monkeypatch
):
    """reembed 携带 font_path 时持久化到 block.font_path。"""
    from manga_translator.storage.project_store import load_project

    fake_out = Path("/fake/output/page_001.jpg")
    monkeypatch.setattr(
        "manga_translator.web.routes.blocks.embed_block",
        lambda *a, **kw: fake_out,
    )
    monkeypatch.setattr(
        "manga_translator.web.routes.blocks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )

    resp = client.post(
        "/api/projects/ch1/blocks/blk_000_000/reembed",
        json={"font_path": "/custom/font.ttf"},
    )
    assert resp.status_code == 200

    # 验证持久化
    proj = load_project(project_with_reviewed_block)
    block = proj.block_by_id("blk_000_000")
    assert block.font_path == "/custom/font.ttf"


def test_reembed_with_embed_bbox_persists_to_block(
    client, project_with_reviewed_block, monkeypatch
):
    """reembed 携带 embed_bbox 时持久化到 block.embed_bbox。"""
    from manga_translator.storage.project_store import load_project

    fake_out = Path("/fake/output/page_001.jpg")
    monkeypatch.setattr(
        "manga_translator.web.routes.blocks.embed_block",
        lambda *a, **kw: fake_out,
    )
    monkeypatch.setattr(
        "manga_translator.web.routes.blocks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )

    resp = client.post(
        "/api/projects/ch1/blocks/blk_000_000/reembed",
        json={"embed_bbox": [10.0, 20.0, 100.0, 80.0]},
    )
    assert resp.status_code == 200

    # 验证持久化
    proj = load_project(project_with_reviewed_block)
    block = proj.block_by_id("blk_000_000")
    assert block.embed_bbox == (10.0, 20.0, 100.0, 80.0)


def test_reembed_with_both_font_path_and_embed_bbox(
    client, project_with_reviewed_block, monkeypatch
):
    """reembed 同时携带 font_path 与 embed_bbox 时两个字段都持久化。"""
    from manga_translator.storage.project_store import load_project

    fake_out = Path("/fake/output/page_001.jpg")
    monkeypatch.setattr(
        "manga_translator.web.routes.blocks.embed_block",
        lambda *a, **kw: fake_out,
    )
    monkeypatch.setattr(
        "manga_translator.web.routes.blocks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )

    resp = client.post(
        "/api/projects/ch1/blocks/blk_000_000/reembed",
        json={
            "font_path": "/custom/font2.ttf",
            "embed_bbox": [5.0, 10.0, 50.0, 60.0],
        },
    )
    assert resp.status_code == 200

    proj = load_project(project_with_reviewed_block)
    block = proj.block_by_id("blk_000_000")
    assert block.font_path == "/custom/font2.ttf"
    assert block.embed_bbox == (5.0, 10.0, 50.0, 60.0)


def test_reembed_passes_block_level_params_to_embed_block(
    client, project_with_reviewed_block, monkeypatch
):
    """reembed 把 block.font_path / block.embed_bbox 透传给 embed_block。"""
    fake_out = Path("/fake/output/page_001.jpg")
    captured_kwargs = {}

    def fake_embed_block(*args, **kwargs):
        captured_kwargs.update(kwargs)
        return fake_out

    monkeypatch.setattr(
        "manga_translator.web.routes.blocks.embed_block",
        fake_embed_block,
    )
    monkeypatch.setattr(
        "manga_translator.web.routes.blocks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )

    resp = client.post(
        "/api/projects/ch1/blocks/blk_000_000/reembed",
        json={
            "font_path": "/custom/font3.ttf",
            "embed_bbox": [1.0, 2.0, 3.0, 4.0],
        },
    )
    assert resp.status_code == 200
    # embed_block 应收到块级覆盖参数
    assert captured_kwargs.get("block_font_path") == "/custom/font3.ttf"
    assert captured_kwargs.get("block_embed_bbox") == (1.0, 2.0, 3.0, 4.0)


# === SubTask 32.6: GET/PUT /api/config/export ===


def test_get_export_config_returns_defaults(client):
    """GET /api/config/export 返回默认值。"""
    with patch(
        "manga_translator.web.routes.config.load_config",
        return_value=AppConfig(),
    ):
        resp = client.get("/api/config/export")
    assert resp.status_code == 200
    data = resp.json()
    assert data["prefix"] == ""
    assert data["suffix"] == " [klj机翻]"


def test_put_export_config_updates_and_persists(client, monkeypatch):
    """PUT /api/config/export 更新并持久化。"""
    cfg = AppConfig()
    captured_cfg = {"value": None}

    def fake_save_config(c, **kwargs):
        captured_cfg["value"] = c
        return Path("/fake/path")

    with patch(
        "manga_translator.web.routes.config.load_config", return_value=cfg
    ), patch(
        "manga_translator.web.routes.config.save_config",
        side_effect=fake_save_config,
    ):
        resp = client.put(
            "/api/config/export",
            json={"prefix": "汉化_", "suffix": "_v2"},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["prefix"] == "汉化_"
    assert data["suffix"] == "_v2"
    # save_config 应被调用且参数已更新
    assert captured_cfg["value"] is not None
    assert captured_cfg["value"].export_prefix == "汉化_"
    assert captured_cfg["value"].export_suffix == "_v2"


def test_put_export_config_partial_update(client):
    """PUT /api/config/export 部分更新：仅传 prefix，其他保持原值。"""
    cfg = AppConfig(export_prefix="", export_suffix="原后缀")

    with patch(
        "manga_translator.web.routes.config.load_config", return_value=cfg
    ), patch("manga_translator.web.routes.config.save_config"):
        resp = client.put(
            "/api/config/export",
            json={"prefix": "新前缀_"},
        )

    assert resp.status_code == 200
    data = resp.json()
    # 仅 prefix 更新，其他保持原值
    assert data["prefix"] == "新前缀_"
    assert data["suffix"] == "原后缀"


def test_put_export_config_none_value_ignored(client):
    """PUT /api/config/export 传 None 字段视为不更新。"""
    cfg = AppConfig(export_prefix="原前缀", export_suffix="原后缀")

    with patch(
        "manga_translator.web.routes.config.load_config", return_value=cfg
    ), patch("manga_translator.web.routes.config.save_config"):
        # JSON 不传 suffix 字段，相当于 None，应保持原值
        resp = client.put(
            "/api/config/export",
            json={"prefix": "新前缀_"},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["prefix"] == "新前缀_"
    assert data["suffix"] == "原后缀"
