"""错误处理与日志展示测试。

覆盖：
- 全局 MangaTranslatorError handler 返回 400 + ErrorResponse
- 全局 Exception handler 返回 500 + InternalError
- 项目不存在返回 404（validate_leaf 校验）
- 块 PATCH 空体返回 422（路由内显式 422）
- 路径穿越返回 400（validate_leaf 拒绝含 .. 的 leaf）
- logs API 限制最近 200 行（v1.1.5 改为 JSON 端点）
"""
from __future__ import annotations

from pathlib import Path

from starlette.testclient import TestClient

from manga_translator.exceptions import MangaTranslatorError
from manga_translator.storage.project_store import ensure_project_dirs, log_path


def test_manga_translator_error_returns_400(client):
    """MangaTranslatorError 被 handler 捕获返回 400 + ErrorResponse 格式。

    使用独立 app + 临时路由触发异常，避免污染主 client fixture。
    """
    from manga_translator.web.app import create_app

    app = create_app(Path("."))

    @app.get("/_test/raise_business")
    def raise_business():
        raise MangaTranslatorError("test error")

    with TestClient(app) as c:
        resp = c.get("/_test/raise_business")
        assert resp.status_code == 400
        data = resp.json()
        assert data["error"] == "MangaTranslatorError"
        assert data["detail"] == "test error"


def test_unexpected_exception_returns_500(client):
    """未预期异常被 handler 捕获返回 500 + InternalError。

    使用独立 app + 临时路由触发 RuntimeError，验证通用 Exception handler。
    raise_server_exceptions=False 让 TestClient 将异常交给 handler 而非重新抛出。
    """
    from manga_translator.web.app import create_app

    app = create_app(Path("."))

    @app.get("/_test/raise_unexpected")
    def raise_unexpected():
        raise RuntimeError("boom")

    with TestClient(app, raise_server_exceptions=False) as c:
        resp = c.get("/_test/raise_unexpected")
        assert resp.status_code == 500
        data = resp.json()
        assert data["error"] == "InternalError"
        assert data["detail"] == "服务器内部错误"


def test_project_not_found_returns_404(client):
    """项目不存在返回 404。

    validate_leaf 校验 leaf 路径必须存在于 root 下，不存在的 leaf 返回 404。
    """
    resp = client.get("/api/projects/nonexistent/progress")
    assert resp.status_code == 404


def test_block_update_invalid_returns_422(client):
    """PATCH 块请求体未提供任何更新字段时返回 422。

    需要先创建有效 project.json，否则 load_project 返回 None 触发 404 而非 422。
    BlockUpdate 所有字段可选，空 {} 通过 Pydantic 校验，
    路由内 _build_changes 返回空 dict 时显式 raise 422。
    """
    from manga_translator.models.project import Project
    from manga_translator.storage.project_store import save_project

    root = client.app.state.root
    leaf = root / "ch1"
    save_project(Project(root_path=str(leaf)), leaf)

    resp = client.patch("/api/projects/ch1/blocks/blk_000_001", json={})
    assert resp.status_code == 422


def test_path_traversal_returns_400(client):
    """路径穿越返回 400。

    validate_leaf 拒绝含 .. 的 leaf，防止读取 root 外的文件。
    使用 %2e%2e 编码绕过 HTTP 客户端对字面 .. 的路径规范化，
    starlette 解码后 leaf 含 ..，触发 validate_leaf 的 400 响应。
    """
    resp = client.get("/api/projects/%2e%2e/etc/passwd/progress")
    assert resp.status_code == 400


def test_logs_route_limits_to_200_lines(client):
    """logs API 限制最近 200 行。

    v1.1.5：原 HTML 路由 /projects/{leaf}/logs 已移除，改为 API
    GET /api/projects/{leaf}/logs 返回 JSON {leaf, lines: [...]}。
    写入 300 行日志，验证 lines 仅含最后 200 行（line 100 到 line 299）。
    """
    root = client.app.state.root
    leaf = root / "ch1"
    ensure_project_dirs(leaf)
    log_file = log_path(leaf)
    with log_file.open("w", encoding="utf-8") as f:
        for i in range(300):
            f.write(f"line {i}\n")

    resp = client.get("/api/projects/ch1/logs")
    assert resp.status_code == 200
    data = resp.json()
    assert data["leaf"] == "ch1"
    lines = data["lines"]
    # [-200:] 取最后 200 行：line 100 到 line 299
    assert len(lines) == 200
    assert "line 299" in lines[-1]
    assert "line 100" in lines[0]
    assert all("line 99" not in ln for ln in lines)  # 超出 200 行的早期行不应出现
