"""配置管理 API 测试（SubTask 4.2）。

覆盖 spec enhance-web-workbench-standalone 的 Task 2.1：
- GET  /api/root：查询当前项目根目录
- POST /api/root：切换项目根目录（持久化到 AppConfig.web_root）
- GET  /api/config：读取完整应用配置
- PATCH /api/config：增量更新应用配置（model_dump exclude_unset）
- POST /api/config/test-ollama：测试 Ollama 连通性
- POST /api/config/test-font：测试字体可加载性

测试隔离：每个测试用独立 mock 拦截 load_config/save_config，避免读写用户真实配置文件。
字段映射：API `model` ↔ AppConfig `ollama_model`（_FIELD_MAP）。
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import httpx

from manga_translator.config import AppConfig


def test_get_config_returns_defaults(client):
    """GET /api/config 返回默认配置。"""
    with patch("manga_translator.web.routes.config.load_config", return_value=AppConfig()):
        resp = client.get("/api/config")

    assert resp.status_code == 200
    data = resp.json()
    # 默认值与 AppConfig 字段一致
    assert data["ollama_url"] == "http://localhost:11434"
    assert data["model"] == "qwen2.5:7b"
    assert data["context_size"] == 4096
    # font_path 空字符串在响应中转为 None
    assert data["font_path"] is None
    assert data["inpainter_name"] == "white"
    assert data["inpainter_device"] == "auto"
    assert data["output_format"] == "keep"
    assert data["orientation_override"] is None


def test_patch_config_partial_update(client):
    """PATCH {"model": "x"} 仅更新 model 字段，其他保持默认。"""
    cfg = AppConfig()
    with patch("manga_translator.web.routes.config.load_config", return_value=cfg):
        with patch("manga_translator.web.routes.config.save_config") as mock_save:
            resp = client.patch("/api/config", json={"model": "x"})

    assert resp.status_code == 200
    data = resp.json()
    # model 经 _FIELD_MAP 映射到 ollama_model，已更新为 "x"
    assert data["model"] == "x"
    # 其他字段保持默认
    assert data["ollama_url"] == "http://localhost:11434"
    assert data["context_size"] == 4096
    # save_config 应以被更新后的 cfg 调用一次
    mock_save.assert_called_once()
    saved_cfg = mock_save.call_args.args[0]
    assert saved_cfg.ollama_model == "x"


def test_patch_config_unknown_field_ignored(client):
    """PATCH 未知字段不影响其他（Pydantic 默认忽略未知字段）。"""
    cfg = AppConfig()
    with patch("manga_translator.web.routes.config.load_config", return_value=cfg):
        with patch("manga_translator.web.routes.config.save_config"):
            resp = client.patch("/api/config", json={"unknown_field": "x"})

    assert resp.status_code == 200
    data = resp.json()
    # 所有字段保持默认，未知字段被忽略
    assert data["model"] == "qwen2.5:7b"
    assert data["ollama_url"] == "http://localhost:11434"
    assert data["context_size"] == 4096


def test_test_ollama_success(client):
    """POST /api/config/test-ollama 成功返回 ok=true + 模型列表。"""
    mock_response = MagicMock()
    mock_response.json.return_value = {
        "models": [
            {"name": "qwen2.5:7b"},
            {"name": "llama3:8b"},
        ]
    }

    with patch("manga_translator.web.routes.config.httpx") as mock_httpx:
        mock_httpx.get.return_value = mock_response
        resp = client.post(
            "/api/config/test-ollama",
            json={"url": "http://localhost:11434"},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert "qwen2.5:7b" in data["models"]
    assert "llama3:8b" in data["models"]
    assert data["error"] is None
    # 应调用 {url}/api/tags
    mock_httpx.get.assert_called_once_with(
        "http://localhost:11434/api/tags", timeout=5.0
    )


def test_test_ollama_failure(client):
    """POST /api/config/test-ollama 失败返回 ok=false + error。"""
    with patch("manga_translator.web.routes.config.httpx") as mock_httpx:
        mock_httpx.get.side_effect = httpx.ConnectError("connection refused")
        resp = client.post(
            "/api/config/test-ollama",
            json={"url": "http://localhost:99999"},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert data["models"] == []
    assert "ConnectError" in data["error"]


def test_test_font_success(client, tmp_path):
    """POST /api/config/test-font 成功返回 ok=true + family。"""
    # 创建一个真实文件让 font_path.exists() 通过
    fake_font = tmp_path / "fake.ttf"
    fake_font.write_bytes(b"fake font data")

    # mock ImageFont.truetype 返回含 font.family_name 的对象
    mock_font = MagicMock()
    mock_font.font.family_name = "TestFamily"

    with patch("manga_translator.web.routes.config.ImageFont") as mock_imagefont:
        mock_imagefont.truetype.return_value = mock_font
        resp = client.post(
            "/api/config/test-font",
            json={"path": str(fake_font)},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["family"] == "TestFamily"
    assert data["error"] is None
    mock_imagefont.truetype.assert_called_once_with(str(fake_font), 16)


def test_test_font_failure(client, tmp_path):
    """POST /api/config/test-font 失败返回 ok=false + error。"""
    fake_font = tmp_path / "bad.ttf"
    fake_font.write_bytes(b"bad font data")

    with patch("manga_translator.web.routes.config.ImageFont") as mock_imagefont:
        mock_imagefont.truetype.side_effect = OSError("invalid font file")
        resp = client.post(
            "/api/config/test-font",
            json={"path": str(fake_font)},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert data["family"] is None
    assert "OSError" in data["error"]


def test_test_font_nonexistent_returns_error(client, tmp_path):
    """POST /api/config/test-font 文件不存在时返回 ok=false。"""
    nonexistent = tmp_path / "missing.ttf"

    resp = client.post(
        "/api/config/test-font",
        json={"path": str(nonexistent)},
    )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "文件不存在" in data["error"]


def test_post_root_updates_state(client, tmp_path):
    """POST /api/root 设置 root 后 GET /api/root 返回新值。"""
    new_root = tmp_path / "new_library"
    new_root.mkdir()

    with patch("manga_translator.web.routes.config.load_config", return_value=AppConfig()):
        with patch("manga_translator.web.routes.config.save_config") as mock_save:
            resp = client.post("/api/root", json={"path": str(new_root)})

    assert resp.status_code == 200
    body = resp.json()
    assert body["configured"] is True
    assert body["root"] == str(new_root.resolve())

    # save_config 应被调用以持久化 web_root
    mock_save.assert_called_once()
    saved_cfg = mock_save.call_args.args[0]
    assert saved_cfg.web_root == str(new_root.resolve())

    # GET 验证 app.state.root 已更新
    resp = client.get("/api/root")
    assert resp.status_code == 200
    data = resp.json()
    assert data["configured"] is True
    assert data["root"] == str(new_root.resolve())


def test_post_root_nonexistent_returns_400(client, tmp_path):
    """POST /api/root 不存在路径返回 400。"""
    nonexistent = tmp_path / "does_not_exist"

    with patch("manga_translator.web.routes.config.load_config", return_value=AppConfig()):
        with patch("manga_translator.web.routes.config.save_config"):
            resp = client.post("/api/root", json={"path": str(nonexistent)})

    assert resp.status_code == 400


def test_post_root_not_a_directory_returns_400(client, tmp_path):
    """POST /api/root 传文件路径（非目录）返回 400。"""
    file_path = tmp_path / "a_file.txt"
    file_path.write_text("not a dir")

    with patch("manga_translator.web.routes.config.load_config", return_value=AppConfig()):
        with patch("manga_translator.web.routes.config.save_config"):
            resp = client.post("/api/root", json={"path": str(file_path)})

    assert resp.status_code == 400


def test_get_root_returns_unconfigured_when_none(client_no_root):
    """GET /api/root 在 root=None 时返回 configured=false。"""
    resp = client_no_root.get("/api/root")
    assert resp.status_code == 200
    data = resp.json()
    assert data["configured"] is False
    assert data["root"] is None
