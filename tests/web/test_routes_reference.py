"""无字版项目关联路由测试（V1.19.1）。

覆盖点：
- GET /api/projects/{leaf}/reference-candidates 按目录实际图片数统计 image_count
- PUT /api/projects/{leaf}/reference-project 存储绝对路径
- GET 返回的 current 为相对 root 的路径（便于前端高亮）
- 选择自身作为无字版项目应被拒绝
"""
from __future__ import annotations

from pathlib import Path

from manga_translator.models.project import Project
from manga_translator.storage.project_store import load_project, save_project


def _persist_leaf_project(leaf_path: Path) -> Project:
    """在叶子目录下创建并保存一个最小 Project。"""
    proj = Project(root_path=str(leaf_path), stage="extracted", images=[])
    save_project(proj, leaf_path)
    return proj


def test_image_count_counts_actual_files(client, test_root):
    """V1.19.1：候选列表 image_count 应等于目录实际图片文件数，而非 proj.images。"""
    ch1 = test_root / "ch1"
    _persist_leaf_project(ch1)

    resp = client.get("/api/projects/ch1/reference-candidates")
    assert resp.status_code == 200
    data = resp.json()

    # ch2 有 2 张图，且未运行过 extract（proj.images 为空）
    ch2_candidate = next(c for c in data["candidates"] if c["leaf"] == "ch2")
    assert ch2_candidate["image_count"] == 2


def test_set_reference_stores_absolute_path(client, test_root):
    """V1.19.1：设置无字版项目后持久化为绝对路径。"""
    ch1 = test_root / "ch1"
    _persist_leaf_project(ch1)

    resp = client.put(
        "/api/projects/ch1/reference-project",
        json={"leaf": "ch2"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["reference_project_path"] == str((test_root / "ch2").resolve())

    # project.json 中存储的也是绝对路径
    proj = load_project(ch1)
    assert proj is not None
    assert proj.reference_project_path == str((test_root / "ch2").resolve())


def test_list_candidates_returns_relative_current(client, test_root):
    """V1.19.1：即使存储的是绝对路径，GET 返回的 current 也转为相对 root 的路径。"""
    ch1 = test_root / "ch1"
    _persist_leaf_project(ch1)

    client.put("/api/projects/ch1/reference-project", json={"leaf": "ch2"})

    resp = client.get("/api/projects/ch1/reference-candidates")
    assert resp.status_code == 200
    data = resp.json()
    assert data["current"] == "ch2"


def test_set_reference_rejects_self(client, test_root):
    """不能选择当前项目自身作为无字版项目。"""
    ch1 = test_root / "ch1"
    _persist_leaf_project(ch1)

    resp = client.put(
        "/api/projects/ch1/reference-project",
        json={"leaf": "ch1"},
    )
    assert resp.status_code == 422


def test_set_reference_project_unextracted_project(client, test_root):
    """V2.1.1：当前项目目录无 project.json 时，PUT 接口应返回 200 并持久化关联。"""
    ch1 = test_root / "ch1"
    # 不创建 project.json，模拟未提取项目
    # ch2 已由 test_root fixture 创建并放入图片，作为无字版候选

    resp = client.put(
        "/api/projects/ch1/reference-project",
        json={"leaf": "ch2"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["reference_project_path"] == str((test_root / "ch2").resolve())

    # project.json 已自动创建，reference_project_path 为候选绝对路径
    proj = load_project(ch1)
    assert proj is not None
    assert proj.reference_project_path == str((test_root / "ch2").resolve())


def test_clear_reference_project_unextracted_project(client, test_root):
    """V2.1.1：未提取项目预配置 reference_project_path 后，PUT 空叶子清除关联返回 200。"""
    ch1 = test_root / "ch1"
    # 预配置 project.json：仅含 reference_project_path（未提取，stage 为空）
    proj = Project(root_path=str(ch1), stage="")
    proj.reference_project_path = str((test_root / "ch2").resolve())
    save_project(proj, ch1)

    resp = client.put(
        "/api/projects/ch1/reference-project",
        json={"leaf": ""},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["reference_project_path"] is None

    # project.json 中 reference_project_path 已清除
    cleared = load_project(ch1)
    assert cleared is not None
    assert cleared.reference_project_path is None


