"""端到端集成测试：Web 完整流程（mock OCR/翻译/嵌字）。

测试策略：
    - TestClient 包装 create_app，复用真实路由栈
    - mock Detector / OCR / OllamaTranslator / embed 全部成功路径
    - 主动轮询 /progress 最多 30 秒，每次 0.5 秒
    - 验证：列表 → start → paused → PATCH → approve → done → 详情页

设计动机：
    单元测试已覆盖各路由与 TaskManager，本文件验证「HTTP 调用方 →
    后台线程 → 持久化 → 路由回读」全链路在真实 FastAPI 应用内串联无误。
"""
from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from manga_translator.core.detector import Detector, TextRegion
from manga_translator.core.manga_ocr import OCR
from manga_translator.core.translator import OllamaTranslator
from manga_translator.exceptions import MangaTranslatorError
from manga_translator.models.text_block import (
    ORIENTATION_HORIZONTAL,
    STATUS_EMBEDDED,
    STATUS_REVIEWED,
    STAGE_EMBEDDED,
)
from manga_translator.storage.project_store import save_project


def _create_test_manga(folder: Path, count: int = 2) -> list[Path]:
    """创建测试漫画图：白底 + 黑色矩形（模拟文字区域）。"""
    paths: list[Path] = []
    for i in range(count):
        img = Image.new("RGB", (300, 400), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.rectangle([80, 100, 220, 140], fill=(0, 0, 0))
        path = folder / f"page_{i+1:03d}.jpg"
        img.save(path, "JPEG")
        paths.append(path)
    return paths


def _install_full_mocks(monkeypatch: pytest.MonkeyPatch) -> None:
    """mock Detector/OCR/OllamaTranslator 全部成功路径。

    集中放置以减少重复，便于新测试用例维护。与
    tests/integration/test_full_pipeline.py::_install_full_pipeline_mocks
    行为一致，确保跨测试 mock 模式统一。
    """
    monkeypatch.setattr(
        Detector,
        "detect",
        lambda self, img: [
            TextRegion(bbox=(80, 100, 220, 140), orientation=ORIENTATION_HORIZONTAL)
        ],
    )
    monkeypatch.setattr(OCR, "recognize", lambda self, img, mask=None, dilate=0: "こんにちは")
    monkeypatch.setattr(OllamaTranslator, "health_check", lambda self: True)
    monkeypatch.setattr(
        OllamaTranslator,
        "translate_batch",
        lambda self, chunk, previous_summary="": {b.id: "你好" for b in chunk.blocks},
    )
    monkeypatch.setattr(OllamaTranslator, "summarize", lambda self, c, t: "摘要")

    # ---- 防止 task_manager._run_pipeline 在初始化阶段执行真实 I/O 或解析 ----
    from unittest.mock import MagicMock
    from manga_translator.config import AppConfig
    from manga_translator.core.engine_registry import get_engine
    from manga_translator.core.image_optimizer import build_optimizer

    monkeypatch.setattr(
        "manga_translator.web.task_manager.ensure_hf_home",
        lambda _: None,
    )
    monkeypatch.setattr(
        "manga_translator.web.task_manager.load_config",
        lambda: AppConfig(),
    )
    monkeypatch.setattr(
        "manga_translator.web.task_manager.get_engine",
        lambda *_, **__: None,
    )
    monkeypatch.setattr(
        "manga_translator.web.task_manager.build_optimizer",
        lambda *_, **__: None,
    )


def _poll_until(
    client: TestClient,
    leaf: str,
    expected_status: str,
    timeout: float = 30.0,
    interval: float = 0.5,
) -> dict:
    """轮询 /progress 直到 task_status 等于 expected_status 或超时。

    返回最后一次响应 JSON，便于调用方断言 stage / errors 等字段。
    主动轮询而非硬等待，避免拖慢测试且能容忍后台线程调度抖动。
    """
    deadline = time.time() + timeout
    last_data: dict = {}
    while time.time() < deadline:
        resp = client.get(f"/api/projects/{leaf}/progress")
        if resp.status_code != 200:
            time.sleep(interval)
            continue
        last_data = resp.json()
        if last_data.get("task_status") == expected_status:
            return last_data
        time.sleep(interval)
    raise AssertionError(
        f"轮询超时：期望 task_status={expected_status}，实际 {last_data}"
    )


@pytest.fixture
def e2e_client(tmp_path: Path) -> TestClient:
    """构造带 mock 漫画的 TestClient。

    每个测试用例独立 fixture：独立 tmp_path + 独立 app + 独立 TaskManager，
    避免任务表跨测试污染。
    """
    library = tmp_path / "library"
    leaf = library / "test_manga"
    leaf.mkdir(parents=True)
    _create_test_manga(leaf, count=2)

    from manga_translator.web.app import create_app

    app = create_app(library)
    with TestClient(app) as c:
        yield c


def _make_mock_embed():
    """构造 mock embed 函数：标记 reviewed 块为 embedded 并持久化。

    返回闭包函数，签名兼容 embed(project, **kwargs)。
    主动 save_project 是因为 _run_embed 不会重新保存，需要让 /progress
    路由通过 load_project 读到 stage=embedded。
    """

    def mock_embed(project, options, **kwargs):
        for img in project.images:
            for b in img.blocks:
                if b.status == STATUS_REVIEWED:
                    b.status = STATUS_EMBEDDED
                    b.error = None
        project.stage = STAGE_EMBEDDED
        save_project(project, project.root_path)
        return project

    return mock_embed


def test_web_e2e_full_review_flow(e2e_client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """完整校对流程：列表 → start → paused → PATCH → approve → done → 详情页 embedded。"""
    _install_full_mocks(monkeypatch)

    leaf = "test_manga"
    cfg = {
        "ollama_url": "http://localhost:11434",
        "model": "test",
        "context_size": 4096,
        "font_path": "",  # 嵌字阶段由 mock_embed 替换，不依赖真实字体
        "inpainter_name": "solid_fill",
        "checkpoints": ["review"],  # 翻译完成后暂停在校对检查点
    }

    # 1. GET / 列表页含目标项目
    # V1.1 Task 16 改造后首页改为目录树组件，项目数据由 JS 异步拉取，
    # HTML 模板不再包含 leaf 字面量；改为先验证 HTML 可访问，
    # 再通过 /api/projects 验证目标 leaf 已被后端识别。
    resp = e2e_client.get("/")
    assert resp.status_code == 200
    assert 'id="project-tree"' in resp.text
    resp = e2e_client.get("/api/projects")
    assert resp.status_code == 200
    leaves = [p["leaf"] for p in resp.json()["projects"]]
    assert leaf in leaves

    # 2. POST /start 启动流水线
    resp = e2e_client.post(f"/api/projects/{leaf}/start", json=cfg)
    assert resp.status_code == 202

    # 3. 轮询 /progress 直到 paused（review_checkpoint=True 翻译完成暂停）
    data = _poll_until(e2e_client, leaf, "paused")
    assert data["stage"] == "awaiting_review"

    # 4. GET /api/projects/{leaf} 获取块 id
    resp = e2e_client.get(f"/api/projects/{leaf}")
    assert resp.status_code == 200
    project_data = resp.json()
    assert len(project_data["images"]) > 0
    block_id = project_data["images"][0]["blocks"][0]["id"]

    # 5. PATCH /blocks/{block_id} 修改 translation（路由自动置 status=reviewed）
    resp = e2e_client.patch(
        f"/api/projects/{leaf}/blocks/{block_id}",
        json={"translation": "你好世界"},
    )
    assert resp.status_code == 200
    block_data = resp.json()
    assert block_data["status"] == "reviewed"
    assert block_data["translation"] == "你好世界"

    # 6. mock 嵌字：task_manager.py 通过 `from ..pipeline.embed import embed` 导入，
    #    故 patch 路径为 manga_translator.web.task_manager.embed
    with patch(
        "manga_translator.web.task_manager.embed", side_effect=_make_mock_embed()
    ):
        # 7. POST /approve 触发嵌字
        resp = e2e_client.post(f"/api/projects/{leaf}/approve", json=cfg)
        assert resp.status_code == 202

        # 8. 轮询 /progress 直到 done
        data = _poll_until(e2e_client, leaf, "done")
        assert data["stage"] == "embedded"

    # 9. GET /projects/{leaf} 详情页 HTML 含 embedded 字样
    resp = e2e_client.get(f"/projects/{leaf}")
    assert resp.status_code == 200
    assert "embedded" in resp.text


def test_web_e2e_failure_recovery(e2e_client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """失败恢复流程：第一次翻译抛异常 → 第二次翻译成功。

    验证：
    - failed 状态下可重新 start（is_running 仅拦截 running）
    - 第二次 start 走 resume 路径，跳过已完成的 extract，重跑 translate
    - review_checkpoint=True 时第二次翻译完成后暂停在 awaiting_review
    """
    leaf = "test_manga"
    cfg = {
        "ollama_url": "http://localhost:11434",
        "model": "test",
        "context_size": 4096,
        "font_path": "",
        "inpainter_name": "solid_fill",
        "checkpoints": ["review"],  # 翻译完成后暂停在校对检查点
    }

    # mock 提取阶段成功
    monkeypatch.setattr(
        Detector,
        "detect",
        lambda self, img: [
            TextRegion(bbox=(80, 100, 220, 140), orientation=ORIENTATION_HORIZONTAL)
        ],
    )
    monkeypatch.setattr(OCR, "recognize", lambda self, img, mask=None, dilate=0: "こんにちは")
    monkeypatch.setattr(OllamaTranslator, "health_check", lambda self: True)

    # 翻译：第一次抛业务异常，第二次成功
    call_count = {"translate": 0}

    def fail_then_succeed(self, chunk, previous_summary=""):
        call_count["translate"] += 1
        if call_count["translate"] == 1:
            raise MangaTranslatorError("Ollama connection refused")
        return {b.id: "你好" for b in chunk.blocks}

    monkeypatch.setattr(OllamaTranslator, "translate_batch", fail_then_succeed)
    monkeypatch.setattr(OllamaTranslator, "summarize", lambda self, c, t: "摘要")

    # ---- 防止 task_manager._run_pipeline 初始化阶段执行真实 I/O ----
    from manga_translator.config import AppConfig

    monkeypatch.setattr(
        "manga_translator.web.task_manager.ensure_hf_home", lambda _: None,
    )
    monkeypatch.setattr(
        "manga_translator.web.task_manager.load_config", lambda: AppConfig(),
    )
    monkeypatch.setattr(
        "manga_translator.web.task_manager.get_engine", lambda *_, **__: None,
    )
    monkeypatch.setattr(
        "manga_translator.web.task_manager.build_optimizer", lambda *_, **__: None,
    )

    # 第一次 start：应进入 failed
    resp = e2e_client.post(f"/api/projects/{leaf}/start", json=cfg)
    assert resp.status_code == 202

    data = _poll_until(e2e_client, leaf, "failed")
    # 失败信息应进入 project.errors（/progress 路由透传）
    errors = data.get("errors") or []
    assert any("MangaTranslatorError" in e for e in errors), (
        f"未在 errors 中找到 MangaTranslatorError，实际：{errors}"
    )

    # 第二次 start：failed 状态不阻塞重试，应返回 202
    resp = e2e_client.post(f"/api/projects/{leaf}/start", json=cfg)
    assert resp.status_code == 202

    # 第二次翻译成功，review_checkpoint=True 暂停在校对点
    data = _poll_until(e2e_client, leaf, "paused")
    assert data["stage"] == "awaiting_review"
