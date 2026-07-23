"""根目录管理 modal 前端 HTML 断言测试（V1.1.2 Task 3）。

覆盖首页渲染的 roots-manager-modal 关键元素：
- modal 容器与 hidden 默认属性
- 根目录列表 <ul> 与「添加新根目录」按钮
- 「切换目录」按钮（change-root-btn-top）在 root_configured 时存在

后端 /api/roots 端点行为由 test_routes_config.py 覆盖，本文件只断言 HTML 结构。
"""
from __future__ import annotations

from pathlib import Path


def test_roots_manager_modal_in_index_page(client):
    """GET / 渲染含 id="roots-manager-modal" 容器。"""
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'id="roots-manager-modal"' in resp.text


def test_roots_list_ul_exists(client):
    """HTML 含 <ul id="roots-list" 元素供 JS 动态填充根目录项。"""
    resp = client.get("/")
    assert resp.status_code == 200
    assert '<ul id="roots-list"' in resp.text


def test_add_root_btn_exists(client):
    """HTML 含 id="add-root-btn" 按钮触发目录浏览器添加新根目录。"""
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'id="add-root-btn"' in resp.text


def test_change_root_btn_top_triggers_roots_manager(client):
    """root_configured 时 HTML 含 id="change-root-btn-top" 按钮。

    client fixture 提供 test_root（真实目录），root_configured=True，
    渲染 {% else %} 分支含「切换目录」按钮，Task 3 改为打开根目录管理 modal。
    """
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'id="change-root-btn-top"' in resp.text


def test_roots_manager_modal_hidden_by_default(client):
    """roots-manager-modal 默认含 hidden 属性，由 JS openRootsManager 移除。"""
    resp = client.get("/")
    assert resp.status_code == 200
    # 精确匹配 modal 容器开头，确认 hidden 属性存在
    assert 'id="roots-manager-modal" class="modal-overlay" hidden' in resp.text


# === V1.1.2 修复 1：删除根目录确认 modal（复选框 + 默认勾选） ===


def test_delete_root_modal_in_index_page(client):
    """GET / 渲染含 id="delete-root-modal" 容器。"""
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'id="delete-root-modal"' in resp.text


def test_delete_root_modal_hidden_by_default(client):
    """delete-root-modal 默认含 hidden 属性，由 JS openDeleteRootModal 移除。"""
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'id="delete-root-modal" class="modal-overlay" hidden' in resp.text


def test_delete_root_clear_cache_checkbox_checked_by_default(client):
    """清缓存复选框默认 checked，与 spec「默认勾选清缓存」一致。"""
    resp = client.get("/")
    assert resp.status_code == 200
    # 精确匹配复选框开标签，确认 checked 属性存在
    assert 'id="delete-root-clear-cache" checked' in resp.text


def test_delete_root_confirm_button_is_danger(client):
    """确认删除按钮应用 danger-button class（红色）。"""
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'id="delete-root-confirm"' in resp.text
    assert 'class="danger-button"' in resp.text


def test_delete_root_cancel_and_close_buttons_exist(client):
    """取消按钮 + 顶部关闭按钮均存在，三路关闭（取消/关闭/ESC/背景）。"""
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'id="delete-root-cancel"' in resp.text
    assert 'id="delete-root-close"' in resp.text


def test_delete_root_modal_js_functions_defined():
    """modals.js 含 openDeleteRootModal / closeDeleteRootModal / executeDeleteRoot 函数。

    修复 1 用内嵌 modal 替代原生 confirm，三个函数分别负责打开/关闭/读取复选框并调用 deleteRoot。
    ESM 拆分后这些函数移至 modules/modals.js。
    """
    modals_js_path = (
        Path(__file__).resolve().parents[2]
        / "manga_translator" / "web" / "static" / "modules" / "modals.js"
    )
    modals_js = modals_js_path.read_text(encoding="utf-8")
    assert "function openDeleteRootModal(path)" in modals_js
    assert "function closeDeleteRootModal()" in modals_js
    assert "async function executeDeleteRoot()" in modals_js
    # 不再使用浏览器原生 confirm
    assert "function confirmDeleteRoot(path)" in modals_js


def test_delete_root_modal_backdrop_and_esc_bound():
    """delete-root-modal 绑定背景点击关闭 + ESC 关闭。"""
    app_js_path = (
        Path(__file__).resolve().parents[2]
        / "manga_translator" / "web" / "static" / "app.js"
    )
    app_js = app_js_path.read_text(encoding="utf-8")
    assert "bindModalBackdropClick('delete-root-modal', closeDeleteRootModal)" in app_js
    assert "closeDeleteRootModal()" in app_js
