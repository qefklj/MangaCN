"""V1.1.3 Task 4：项目详情页 #review-layout 分屏布局 HTML 断言测试。

覆盖 spec v1.1.3 Task 4 重构后 project.html 的关键容器存在性：
- #review-layout：分屏布局根容器（上半区缩略图条带 + 下半区左大图/右块表）
- #review-canvas：左侧大图画布，JS 绘制当前选中图片
- #review-sidebar：右侧块表侧边栏，JS 渲染块列表
- #review-page-size：单页缩略图数量输入框

测试策略与 test_root_manager.py 一致：通过 FastAPI TestClient 拉取
/projects/{leaf} HTML，对关键 id 做字符串断言。需先持久化一个项目，
否则模板渲染 {% if not project %} 分支（引导卡片），不含 #review-layout。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from manga_translator.models.project import ImageRecord, Project
from manga_translator.models.text_block import (
    ORIENTATION_HORIZONTAL,
    STATUS_REVIEWED,
    TextBlock,
)
from manga_translator.storage.project_store import save_project


@pytest.fixture
def extracted_leaf(test_root: Path) -> str:
    """在 ch1 下创建已提取的 project，返回 leaf 名。

    项目详情页 /projects/{leaf} 在 project.json 存在时才渲染
    {% else %} 分支含 #review-layout，故需提前持久化一个项目。
    复用 tests/integration/test_web_e2e_v11.py 中 extracted_leaf 的构造方式。
    """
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
    return "ch1"


def test_review_layout_container_exists(client, extracted_leaf):
    """GET /projects/{leaf} 返回 HTML 含 id="review-layout"。

    Task 4 用 #review-layout 分屏布局替换旧 .image-grid + table.blocks-table，
    断言根容器存在以确保后续 Task 5（CSS）与 Task 6+（JS）有挂载点。
    """
    resp = client.get(f"/projects/{extracted_leaf}")
    assert resp.status_code == 200
    assert 'id="review-layout"' in resp.text


def test_review_canvas_exists(client, extracted_leaf):
    """HTML 含 id="review-canvas" 供 JS 绘制当前选中图片大图。"""
    resp = client.get(f"/projects/{extracted_leaf}")
    assert resp.status_code == 200
    assert 'id="review-canvas"' in resp.text


def test_review_sidebar_exists(client, extracted_leaf):
    """HTML 含 id="review-sidebar" 容纳右侧块列表。"""
    resp = client.get(f"/projects/{extracted_leaf}")
    assert resp.status_code == 200
    assert 'id="review-sidebar"' in resp.text


def test_review_page_size_input_exists(client, extracted_leaf):
    """HTML 含 id="review-page-size" 输入框控制单页缩略图数量。"""
    resp = client.get(f"/projects/{extracted_leaf}")
    assert resp.status_code == 200
    assert 'id="review-page-size"' in resp.text


def test_review_batch_buttons_exist(client, extracted_leaf):
    """v1.1.5：文字块列表右上角含「全部重新 OCR」「全部重新翻译」按钮。"""
    resp = client.get(f"/projects/{extracted_leaf}")
    assert resp.status_code == 200
    assert 'id="batch-reocr-btn"' in resp.text
    assert 'id="batch-retranslate-btn"' in resp.text


def test_review_context_menu_exists(client, extracted_leaf):
    """v1.1.5：HTML 含 canvas 自定义右键菜单容器。"""
    resp = client.get(f"/projects/{extracted_leaf}")
    assert resp.status_code == 200
    assert 'id="review-context-menu"' in resp.text
    assert 'id="context-menu-create-block"' in resp.text


def test_create_block_modal_has_id_input(client, extracted_leaf):
    """v1.1.5：创建块弹窗含编号输入框，用于输入/修改 block_id。"""
    resp = client.get(f"/projects/{extracted_leaf}")
    assert resp.status_code == 200
    assert 'id="create-block-id-input"' in resp.text
    assert 'create-block-confirm-btn' in resp.text
    assert 'create-block-cancel-btn' in resp.text
