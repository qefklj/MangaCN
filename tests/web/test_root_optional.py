"""无 root 启动模式测试（SubTask 4.3）。

覆盖 spec enhance-web-workbench-standalone 的独立运行模式：
- create_app(None) 不报错，首页渲染引导态
- root=None 时 GET /api/projects 返回 root_configured=false
- root=None 时 GET /api/projects/{leaf}/progress 返回 400
  （get_root 抛 MangaTranslatorError，被全局 handler 转 400）
- POST /api/root 设置 root 后功能恢复

测试隔离：使用 client_no_root fixture（内部 mock app.load_config），
POST /api/root 测试额外 mock config 路由的 load_config/save_config。
"""
from __future__ import annotations

from unittest.mock import patch

from manga_translator.config import AppConfig


def test_app_starts_without_root(client_no_root):
    """create_app(None) 不报错，GET / 返回 200 + 引导态（含「选择漫画目录」字样）。"""
    # app.state.root 应为 None
    assert client_no_root.app.state.root is None

    resp = client_no_root.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers.get("content-type", "")
    # 引导卡片含「选择漫画目录」CTA 按钮
    assert "选择漫画目录" in resp.text


def test_list_projects_returns_unconfigured(client_no_root):
    """root=None 时 GET /api/projects 返回 root_configured=false。"""
    resp = client_no_root.get("/api/projects")
    assert resp.status_code == 200
    data = resp.json()
    assert data["root_configured"] is False
    assert data["total"] == 0
    assert data["projects"] == []


def test_progress_returns_400_when_unconfigured(client_no_root):
    """root=None 时 GET /api/projects/foo/progress 返回 400。

    validate_leaf 依赖 get_root，root=None 时 get_root 抛 MangaTranslatorError，
    被全局 handler 捕获转为 400 响应。
    """
    resp = client_no_root.get("/api/projects/foo/progress")
    assert resp.status_code == 400
    data = resp.json()
    # ErrorResponse 格式：error + detail
    assert data["error"] == "MangaTranslatorError"
    assert "选择漫画目录" in data["detail"]


def test_post_root_restores_functionality(client_no_root, tmp_path):
    """POST 设置 root 后 GET /api/projects 正常列出（root_configured=true）。"""
    # 使用一个空目录作为新 root（无叶子文件夹，projects 应为空但 root_configured=true）
    new_root = tmp_path / "restored_library"
    new_root.mkdir()

    # mock config 路由的 load_config/save_config 避免污染用户配置
    with patch("manga_translator.web.routes.config_crud.load_config", return_value=AppConfig()):
        with patch("manga_translator.web.routes.config_crud.save_config"):
            resp = client_no_root.post("/api/root", json={"path": str(new_root)})

    assert resp.status_code == 200
    assert resp.json()["configured"] is True

    # 验证 app.state.root 已更新为新 root
    assert client_no_root.app.state.root == new_root.resolve()

    # GET /api/projects 应返回 root_configured=true（new_root 无叶子，列表为空）
    resp = client_no_root.get("/api/projects")
    assert resp.status_code == 200
    data = resp.json()
    assert data["root_configured"] is True
    assert data["total"] == 0


def test_get_root_endpoint_returns_none_when_unconfigured(client_no_root):
    """root=None 时 GET /api/root 返回 root=null + configured=false。"""
    resp = client_no_root.get("/api/root")
    assert resp.status_code == 200
    data = resp.json()
    assert data["root"] is None
    assert data["configured"] is False


def test_settings_page_accessible_without_root(client_no_root):
    """root=None 时 GET /settings 仍可访问（设置页不依赖 root）。"""
    resp = client_no_root.get("/settings")
    assert resp.status_code == 200
    assert "text/html" in resp.headers.get("content-type", "")
    # 设置页标题
    assert "设置" in resp.text
