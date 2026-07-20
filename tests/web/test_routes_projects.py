"""测试项目列表与详情路由。"""
from __future__ import annotations


def test_index_page_empty_library(client, test_root):
    """列表页基本可访问性测试。

    test_root 已含 ch1/ch2 两个项目（conftest fixture），
    故此处验证列表页能正确渲染并包含标题，而非真正的「空库」场景。
    """
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "项目列表" in resp.text


def test_index_page_shows_projects(client):
    """列表页显示已有项目。"""
    resp = client.get("/")
    assert "ch1" in resp.text
    assert "ch2" in resp.text


def test_api_projects_list(client):
    """GET /api/projects 返回 JSON 列表。"""
    resp = client.get("/api/projects")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 2
    leaves = [p["leaf"] for p in data["projects"]]
    assert "ch1" in leaves
    assert "ch2" in leaves


def test_api_project_detail_not_extracted(client):
    """未提取的项目 GET /api/projects/{leaf} 返回空状态。"""
    resp = client.get("/api/projects/ch1")
    assert resp.status_code == 200
    data = resp.json()
    assert data["stage"] == ""


def test_project_detail_page_returns_404_for_missing(client):
    """不存在的项目返回 404。

    validate_leaf 检测到 leaf 目录不存在时抛 404。
    """
    resp = client.get("/projects/nonexistent")
    assert resp.status_code == 404


def test_project_logs_page(client, test_root):
    """日志页可访问（即使无日志文件）。

    未提取项目无 .manga_translator/run.log，路由应返回空行列表与 200。
    """
    resp = client.get("/projects/ch1/logs")
    assert resp.status_code == 200
    assert "日志" in resp.text


def test_index_page_with_existing_project(client, test_root):
    """已有 project.json 时列表页显示状态徽章。"""
    # 在 ch1 下创建一个 stage=embedded 的 project.json
    from manga_translator.models.project import Project
    from manga_translator.storage.project_store import save_project

    proj = Project(root_path=str(test_root / "ch1"), stage="embedded")
    save_project(proj, test_root / "ch1")

    resp = client.get("/")
    assert resp.status_code == 200
    assert "embedded" in resp.text
