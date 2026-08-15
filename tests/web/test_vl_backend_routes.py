"""VL 后端配置路由测试（V2.3.0）。"""
from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from manga_translator.web.app import create_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    app = create_app()
    return TestClient(app)


class TestVLBackendTestEndpoint:
    def test_test_vl_backend_ollama_success(self, client):
        """ollama 模式测试成功返回模型列表。"""
        from manga_translator.web.services.connectivity_service import ConnectivityResult

        with patch(
            "manga_translator.web.services.connectivity_service.test_vl_backend",
            return_value=ConnectivityResult(ok=True, models=["qwen3-vl:4b", "minicpm-v"]),
        ):
            resp = client.post("/api/config/vl-backend/test", json={
                "backend": "ollama",
                "ollama_url": "http://localhost:11434",
            })
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert "qwen3-vl:4b" in data["models"]

    def test_test_vl_backend_api_success(self, client):
        """api 模式测试成功。"""
        from manga_translator.web.services.connectivity_service import ConnectivityResult

        with patch(
            "manga_translator.web.services.connectivity_service.test_vl_backend",
            return_value=ConnectivityResult(ok=True),
        ):
            resp = client.post("/api/config/vl-backend/test", json={
                "backend": "api",
                "api_key": "sk-test",
                "api_base_url": "https://api.example.com/v1",
                "api_model": "gpt-4o",
            })
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True

    def test_test_vl_backend_api_no_key(self, client):
        """api 模式未配置 Key 返回失败。"""
        resp = client.post("/api/config/vl-backend/test", json={
            "backend": "api",
            "api_key": "",
            "api_base_url": "https://api.example.com/v1",
        })
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is False
        assert "API Key 未配置" in data["error"]

    def test_test_vl_backend_api_no_base_url(self, client):
        """api 模式未配置 Base URL 返回失败。"""
        resp = client.post("/api/config/vl-backend/test", json={
            "backend": "api",
            "api_key": "sk-test",
            "api_base_url": "",
        })
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is False
        assert "Base URL 未配置" in data["error"]

    def test_test_vl_backend_invalid_backend(self, client):
        """非法 backend 返回失败。"""
        resp = client.post("/api/config/vl-backend/test", json={
            "backend": "invalid",
        })
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is False
        assert "不支持的 VL 后端" in data["error"]


class TestVLConfigPassthrough:
    def test_config_response_contains_vl_fields(self, client):
        """GET /api/config 返回 VL 后端字段。"""
        resp = client.get("/api/config")
        assert resp.status_code == 200
        data = resp.json()
        assert "vl_backend" in data
        assert "vl_ollama_url" in data
        assert "vl_api_key" in data
        assert "vl_api_base_url" in data
        assert "vl_api_model" in data
        assert data["vl_backend"] == "ollama"
        assert data["vl_ollama_url"] == "http://localhost:11434"

    def test_update_config_vl_backend_invalid(self, client):
        """PATCH /api/config 传入非法 vl_backend 返回 400。"""
        resp = client.patch("/api/config", json={"vl_backend": "invalid"})
        assert resp.status_code == 400
        assert "不支持的 VL 后端" in resp.json()["detail"]

    def test_update_config_vl_backend_valid(self, client):
        """PATCH /api/config 合法 vl_backend 更新成功。"""
        resp = client.patch("/api/config", json={"vl_backend": "api", "vl_api_key": "sk-new"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["vl_backend"] == "api"
        assert data["vl_api_key"] == "sk-new"