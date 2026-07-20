"""测试 FastAPI app 基础设施。"""
from __future__ import annotations


def test_health_check(client):
    """GET /api/health 返回 ok。"""
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_root_page_returns_html(client):
    """GET / 返回 HTML（即使暂无项目列表内容）。

    本任务先返回占位 HTML，Task 4 实现完整列表页后此测试仍应通过。
    """
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers.get("content-type", "")


def test_app_state_has_root(client, test_root):
    """app.state.root 已设置。"""
    assert client.app.state.root == test_root


def test_app_state_has_task_manager(client):
    """app.state.task_manager 已设置。"""
    assert client.app.state.task_manager is not None
