"""ComfyUI 工作流后端的 Web 接口与配置往返测试（V2.6）。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from manga_translator.web.app import create_app

_WORKFLOW = {
    "10": {"class_type": "LoadImage", "inputs": {"image": "a.png"}},
    "11": {"class_type": "LoadImage", "inputs": {"image": "b.png"}},
    "20": {"class_type": "TextEncodeQwenImage21", "inputs": {"prompt": "", "image_1": ["10", 0]}},
    "30": {"class_type": "KSampler", "inputs": {"positive": ["20", 0], "seed": 1, "steps": 25}},
    "50": {"class_type": "SaveImage", "inputs": {"images": ["30", 0]}},
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    return TestClient(create_app())


@pytest.fixture
def workflow_file(tmp_path: Path) -> Path:
    p = tmp_path / "wf.json"
    p.write_text(json.dumps(_WORKFLOW), encoding="utf-8")
    return p


class TestComfyInspect:
    def test_inspect_binds_nodes(self, client, workflow_file: Path):
        resp = client.post("/api/config/comfy-inspect", json={
            "workflow_path": str(workflow_file),
        })
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["binding"]["image"] == "10:image"
        assert data["binding"]["mask"] == "11:image"
        assert any(n["class_type"] == "KSampler" for n in data["nodes"])

    def test_inspect_missing_path_uses_bundled_template(self, client):
        resp = client.post("/api/config/comfy-inspect", json={"workflow_path": ""})
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["binding"]["prompt"] and data["binding"]["mask"]

    def test_inspect_ui_format_explains_api_export(self, client, tmp_path: Path):
        p = tmp_path / "ui.json"
        p.write_text(json.dumps({"nodes": [], "links": []}), encoding="utf-8")
        data = client.post("/api/config/comfy-inspect", json={"workflow_path": str(p)}).json()
        assert data["ok"] is False
        assert "API 格式" in data["error"]


class TestComfyTest:
    def test_unreachable_server_reports_actionable_error(self, client):
        resp = client.post("/api/config/comfy-test", json={
            "base_url": "http://127.0.0.1:1",
        })
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is False
        assert "无法连接" in data["error"]

    def test_empty_url_rejected(self, client):
        data = client.post("/api/config/comfy-test", json={"base_url": ""}).json()
        assert data["ok"] is False

    def test_binding_checked_even_without_server(self, client, workflow_file: Path):
        """服务不可达时也要给出工作流绑定结果，便于区分两类故障。"""
        data = client.post("/api/config/comfy-test", json={
            "base_url": "http://127.0.0.1:1",
            "workflow_path": str(workflow_file),
        }).json()
        assert data["ok"] is False
        assert data["binding"] and "10:image" in data["binding"]


class TestConfigRoundtrip:
    def test_config_response_contains_comfy_fields(self, client):
        data = client.get("/api/config").json()
        assert data["comfy_base_url"] == "http://127.0.0.1:8188"
        assert data["comfy_max_side"] == 1280
        assert data["comfy_seed"] == -1

    def test_patch_persists_comfy_fields(self, client, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        resp = client.patch("/api/config", json={
            "comfy_base_url": "http://192.168.1.9:8188",
            "comfy_workflow_path": "E:/wf.json",
            "comfy_steps": 8,
            "comfy_context_ratio": 0.9,
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["comfy_base_url"] == "http://192.168.1.9:8188"
        assert body["comfy_steps"] == 8
        assert body["comfy_context_ratio"] == 0.9

    def test_comfy_params_clamped(self, client, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        body = client.patch("/api/config", json={
            "comfy_max_side": 99999,
            "comfy_timeout": 1,
            "comfy_denoise": 5.0,
        }).json()
        assert body["comfy_max_side"] == 4096
        assert body["comfy_timeout"] == 10.0
        assert body["comfy_denoise"] == 1.0

    def test_pipeline_config_accepts_comfy_fields(self):
        """PipelineConfig 必须声明 comfy_* 字段，否则前端下发的设置会被 Pydantic 丢弃。"""
        from manga_translator.web.schemas import PipelineConfig

        cfg = PipelineConfig(
            ollama_url="http://localhost:11434",
            model="qwen2.5:7b",
            inpainter_name="comfyui_qwen",
            comfy_workflow_path="E:/wf.json",
        )
        assert cfg.comfy_workflow_path == "E:/wf.json"

    def test_embed_options_from_config_carries_comfy(self):
        from manga_translator.config import AppConfig
        from manga_translator.models.options import EmbedOptions

        cfg = AppConfig(comfy_workflow_path="E:/wf.json", comfy_steps=8)
        opts = EmbedOptions.from_config(cfg)
        assert opts.comfy_workflow_path == "E:/wf.json"
        assert opts.comfy_steps == 8
