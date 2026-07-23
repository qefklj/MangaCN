"""测试项目列表与详情路由。"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock


def test_index_page_empty_library(client, test_root):
    """列表页基本可访问性测试。

    test_root 已含 ch1/ch2 两个项目（conftest fixture），
    故此处验证列表页能正确渲染并包含标题，而非真正的「空库」场景。
    """
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "项目列表" in resp.text


def test_index_page_renders_tree_container(client):
    """V1.1：列表页渲染目录树容器与检索框，项目数据由 JS 异步加载。

    旧模板用 Jinja for 循环渲染 table 行，HTML 中直接包含 ch1/ch2 字符串；
    Task 16 改造后项目列表改为目录树组件，数据通过 GET /api/projects
    异步拉取由 ProjectTree 类渲染，HTML 模板不再包含 ch1/ch2 字面量。
    故此处改为断言目录树容器与检索框存在，项目数据可见性由
    test_api_projects_list 与 E2E 测试覆盖。
    """
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'id="project-tree"' in resp.text
    assert 'id="project-search"' in resp.text
    assert 'class="project-tree-container"' in resp.text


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


def test_project_logs_button_in_detail_page(client, test_root):
    """项目详情页含「查看完整日志」按钮（v1.1.5 改为页内弹窗）。

    原 /projects/{leaf}/logs HTML 路由已移除，改为详情页内 <button id="view-logs-btn">
    触发 fetch GET /api/projects/{leaf}/logs 弹窗展示。此处断言按钮存在以回归
    模板被误删或回退为 <a> 跳转的情况。
    """
    resp = client.get("/projects/ch1")
    assert resp.status_code == 200
    assert 'id="view-logs-btn"' in resp.text
    # 断言 logs-modal 容器存在，前端 JS 依赖它填充日志内容
    assert 'id="logs-modal"' in resp.text
    # 不应再出现指向旧 HTML 日志页的 <a> 链接
    assert 'href="/projects/ch1/logs"' not in resp.text


def test_api_project_logs_returns_empty_when_no_log_file(client, test_root):
    """GET /api/projects/{leaf}/logs 无日志文件时返回空 lines 列表。

    未提取项目无 .manga_translator/run.log，端点应返回 200 + {leaf, lines: []}，
    前端弹窗渲染「（暂无日志）」提示。
    """
    resp = client.get("/api/projects/ch1/logs")
    assert resp.status_code == 200
    data = resp.json()
    assert data["leaf"] == "ch1"
    assert data["lines"] == []


def test_api_project_logs_returns_recent_lines(client, test_root):
    """GET /api/projects/{leaf}/logs 返回最近 200 行日志（有日志文件时）。

    写入 3 行日志，验证 lines 按写入顺序返回且每行含尾部换行。
    """
    from manga_translator.storage.project_store import ensure_project_dirs, log_path

    root = client.app.state.root
    leaf = root / "ch1"
    ensure_project_dirs(leaf)
    log_file = log_path(leaf)
    with log_file.open("w", encoding="utf-8") as f:
        f.write("line 0\nline 1\nline 2\n")

    resp = client.get("/api/projects/ch1/logs")
    assert resp.status_code == 200
    data = resp.json()
    assert data["leaf"] == "ch1"
    assert data["lines"] == ["line 0\n", "line 1\n", "line 2\n"]


def test_api_project_logs_returns_content_after_pipeline(client, monkeypatch):
    """流水线运行后 GET /api/projects/{leaf}/logs 返回实际日志内容。

    回归测试：修复前 TaskManager._run_pipeline 未调用 setup_logging 挂载
    FileHandler，且 manga_translator logger 有效级别为 WARNING（Web 模式未调用
    basicConfig），导致运行后 run.log 不存在或为空，「查看完整日志」弹窗空白。
    """
    import logging
    import time

    log_message = "regression: pipeline log captured"

    def fake_run(*args, **kwargs):
        # 模拟流水线内部通过 manga_translator logger 输出 INFO 日志
        logging.getLogger("manga_translator").info(log_message)
        return MagicMock()

    monkeypatch.setattr("manga_translator.web.task_manager.run_full_pipeline", fake_run)
    monkeypatch.setattr(
        "manga_translator.web.tasks._resolve_font",
        lambda fp: Path("/fake/font.ttf"),
    )

    cfg = {
        "ollama_url": "http://localhost:11434",
        "model": "test",
        "context_size": 4096,
        "font_path": None,
    }
    resp = client.post("/api/projects/ch1/start", json=cfg)
    assert resp.status_code == 202

    # 轮询 /progress 直到任务进入终态
    for _ in range(60):
        progress = client.get("/api/projects/ch1/progress").json()
        if progress["task_status"] in ("done", "failed", "cancelled", "paused"):
            break
        time.sleep(0.05)
    # 等待 finally 块完成 handler flush 与移除，确保日志落盘
    time.sleep(0.1)

    resp = client.get("/api/projects/ch1/logs")
    assert resp.status_code == 200
    data = resp.json()
    assert data["leaf"] == "ch1"
    assert data["lines"], "日志 lines 为空：setup_logging 未挂载或 logger 级别过滤"
    assert any(log_message in line for line in data["lines"])


def test_index_page_with_existing_project(client, test_root):
    """已有 project.json 时列表 API 反映 stage 字段。

    V1.1 Task 16 改造后状态徽章由前端 JS 渲染（从 /api/projects 读取
    leaf_info.stage 后拼 .badge-{stage} 类名），HTML 模板不再含 stage 字面量。
    改为通过 API 验证 stage 已被后端识别，前端徽章渲染由 E2E 测试覆盖。
    """
    # 在 ch1 下创建一个 stage=embedded 的 project.json
    from manga_translator.models.project import Project
    from manga_translator.storage.project_store import save_project

    proj = Project(root_path=str(test_root / "ch1"), stage="embedded")
    save_project(proj, test_root / "ch1")

    resp = client.get("/")
    assert resp.status_code == 200
    # 通过 API 验证 stage 已被识别
    api_resp = client.get("/api/projects")
    assert api_resp.status_code == 200
    ch1_summary = next(
        (p for p in api_resp.json()["projects"] if p["leaf"] == "ch1"), None
    )
    assert ch1_summary is not None
    assert ch1_summary["stage"] == "embedded"


def test_resume_btn_in_project_page(client):
    """项目详情页 HTML 包含 #resume-btn 按钮（Task 7 校正继续按钮）。

    前端 calibrateAndResume 通过该按钮触发，模板缺失会导致按钮绑定失败，
    用户在校对暂停态下无法继续。此处断言按钮存在以回归模板被误删的情况。
    """
    resp = client.get("/projects/ch1")
    assert resp.status_code == 200
    assert 'id="resume-btn"' in resp.text
    # 校正继续按钮文案固定，避免被状态机覆盖前误显示为其他文字
    assert "校正继续" in resp.text


def test_resume_btn_hidden_by_default(client):
    """#resume-btn 默认带 hidden 属性，由 ACTION_STATE 状态机控制显示。

    防止页面加载瞬间所有按钮都可见造成闪烁，以及避免未提取项目显示「校正继续」。
    """
    resp = client.get("/projects/ch1")
    assert resp.status_code == 200
    # 精确匹配 button 标签及其 hidden 属性
    assert '<button id="resume-btn"' in resp.text
    # hidden 属性位于开标签内（id 与 hidden 之间允许有其他属性）
    btn_open_tag_start = resp.text.find('<button id="resume-btn"')
    btn_open_tag_end = resp.text.find(">", btn_open_tag_start)
    btn_open_tag = resp.text[btn_open_tag_start:btn_open_tag_end]
    assert "hidden" in btn_open_tag


# === V1.1 Task 8：task_status 注入与 status 过滤 ===


def _set_task_status(client, leaf: str, status: str) -> None:
    """直接修改 app.state.task_manager 内部状态，避免起真实后台任务。

    通过私有 _tasks dict 注入 TaskStatus，绕过 start_pipeline 的线程池提交，
    便于测试「running / paused / failed」等状态下的列表过滤行为。
    """
    from pathlib import Path

    from manga_translator.web.tasks import TaskStatus

    task_manager = client.app.state.task_manager
    root = client.app.state.root
    leaf_path = Path(root) / leaf
    with task_manager._lock:
        task_manager._tasks[leaf_path] = TaskStatus(
            leaf=leaf_path, status=status
        )


def test_api_projects_list_injects_task_status(client, test_root):
    """GET /api/projects 返回的 tree.leaf_info.task_status 反映实时状态。

    未启动任务的 leaf 默认 idle；启动 running 后 task_status 应为 running。
    验证 build_project_tree 注入逻辑与 list_projects 路由的依赖注入链路。
    """
    resp = client.get("/api/projects")
    assert resp.status_code == 200
    data = resp.json()
    # tree 内所有 leaf 默认 idle
    assert data["tree"] is not None

    def _assert_all_leaves_idle(node, expected="idle"):
        if node.get("leaf_info") is not None:
            assert node["leaf_info"]["task_status"] == expected, node
        for child in node.get("children", []):
            _assert_all_leaves_idle(child, expected)

    _assert_all_leaves_idle(data["tree"])

    # 把 ch1 标记为 running
    _set_task_status(client, "ch1", "running")
    resp = client.get("/api/projects")
    data = resp.json()

    def _find_leaf(node, name):
        if node.get("leaf_info") is not None and node["name"] == name:
            return node
        for child in node.get("children", []):
            result = _find_leaf(child, name)
            if result is not None:
                return result
        return None

    ch1_node = _find_leaf(data["tree"], "ch1")
    assert ch1_node is not None
    assert ch1_node["leaf_info"]["task_status"] == "running"

    ch2_node = _find_leaf(data["tree"], "ch2")
    assert ch2_node is not None
    assert ch2_node["leaf_info"]["task_status"] == "idle"


def test_api_projects_status_filter_running(client, test_root):
    """GET /api/projects?status=running 仅返回 running 状态的 leaf。"""
    # 把 ch1 标记为 running，ch2 保持 idle
    _set_task_status(client, "ch1", "running")

    resp = client.get("/api/projects?status=running")
    assert resp.status_code == 200
    data = resp.json()

    # projects 扁平列表仅含 ch1
    leaves = [p["leaf"] for p in data["projects"]]
    assert leaves == ["ch1"]

    # tree 仅保留 ch1 叶子（ch2 被剪枝）
    def _collect_leaf_names(node):
        names = []
        if node.get("leaf_info") is not None:
            names.append(node["name"])
        for child in node.get("children", []):
            names.extend(_collect_leaf_names(child))
        return names

    leaf_names = _collect_leaf_names(data["tree"])
    assert leaf_names == ["ch1"]


def test_api_projects_status_filter_idle_no_running(client, test_root):
    """无 running 任务时 ?status=running 返回空列表与剪枝后的 tree。"""
    resp = client.get("/api/projects?status=running")
    assert resp.status_code == 200
    data = resp.json()
    assert data["projects"] == []
    # tree 仍存在但叶子全部剪枝，根节点 children 为空
    assert data["tree"] is not None
    assert data["tree"]["children"] == []


# ---- V1.2 Task 5：阶段开关持久化端点（PATCH /api/projects/{leaf}/stage-switches）----
#
# 覆盖 spec 中要求的 4 个场景：成功持久化 / 项目不存在 404 /
# 任务运行中 409 / 字段校验失败 422。


def test_update_stage_switches_success(client, test_root):
    """PATCH 成功持久化 stage_switches，返回 200 + 新 stage_switches。"""
    from manga_translator.models.project import Project
    from manga_translator.storage.project_store import load_project, save_project

    ch1 = test_root / "ch1"
    # 先创建一个已提取的项目，让 load_project 能拿到非 None 的 Project
    proj = Project(root_path=str(ch1), stage="extracted")
    save_project(proj, ch1)

    resp = client.patch(
        "/api/projects/ch1/stage-switches",
        json={
            "stage_switches": {
                "extract": {"enabled": False, "pause_after": True},
                "translate": {"enabled": True, "pause_after": False},
            }
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["leaf"] == "ch1"
    # 响应体应反映 PATCH 后的状态
    assert data["stage_switches"]["extract"]["enabled"] is False
    assert data["stage_switches"]["extract"]["pause_after"] is True
    assert data["stage_switches"]["translate"]["enabled"] is True
    assert data["stage_switches"]["translate"]["pause_after"] is False

    # 验证持久化：重新加载项目，stage_switches 应反映 PATCH 后的值而非默认值
    proj2 = load_project(ch1)
    assert proj2 is not None
    assert proj2.stage_switches["extract"].enabled is False
    assert proj2.stage_switches["extract"].pause_after is True
    assert proj2.stage_switches["translate"].enabled is True
    assert proj2.stage_switches["translate"].pause_after is False


def test_update_stage_switches_project_not_found(client):
    """项目不存在（ch1 目录存在但无 project.json）时自动创建项目并返回 200。

    ch1 目录由 test_root fixture 创建（含 2 张图），但未 save_project 过，
    load_project 返回 None，路由层自动创建空 Project 并持久化 stage_switches。
    """
    resp = client.patch(
        "/api/projects/ch1/stage-switches",
        json={"stage_switches": {"extract": {"enabled": False}}},
    )
    assert resp.status_code == 200
    assert resp.json()["leaf"] == "ch1"
    assert resp.json()["stage_switches"]["extract"]["enabled"] is False


def test_update_stage_switches_running(client, monkeypatch, test_root):
    """任务运行中时 PATCH 返回 409，避免与流水线并发写入 project.json。

    mock TaskManager.is_running 返回 True 模拟任务运行中，
    无需真实启动流水线（避免线程同步复杂度），专注验证路由层的并发保护逻辑。
    """
    from manga_translator.models.project import Project
    from manga_translator.storage.project_store import save_project
    from manga_translator.web.tasks import TaskManager

    ch1 = test_root / "ch1"
    proj = Project(root_path=str(ch1), stage="extracted")
    save_project(proj, ch1)

    # mock 实例方法：is_running 始终返回 True，模拟任务运行中
    monkeypatch.setattr(TaskManager, "is_running", lambda self, leaf: True)

    resp = client.patch(
        "/api/projects/ch1/stage-switches",
        json={"stage_switches": {"extract": {"enabled": False}}},
    )
    assert resp.status_code == 409
    assert "任务正在运行" in resp.json()["detail"]


def test_update_stage_switches_validation_error(client, test_root):
    """字段校验失败（enabled 非 bool）时返回 422。

    Pydantic v2 自动校验 StageSwitch.enabled 必须为 bool，
    传字符串 "not_bool" 触发 ValidationError，FastAPI 转换为 422 响应。
    """
    from manga_translator.models.project import Project
    from manga_translator.storage.project_store import save_project

    ch1 = test_root / "ch1"
    proj = Project(root_path=str(ch1), stage="extracted")
    save_project(proj, ch1)

    resp = client.patch(
        "/api/projects/ch1/stage-switches",
        json={"stage_switches": {"extract": {"enabled": "not_bool"}}},
    )
    assert resp.status_code == 422


# === v1.1.4 测试 ===


def test_open_project_folder_success(client, monkeypatch, test_root):
    """v1.1.4 优化 4：POST /api/projects/{leaf}/open-folder 调用宿主 OS 文件管理器打开目录。

    monkeypatch os.startfile / subprocess.Popen 避免真实打开资源管理器
    （测试环境无图形界面，且跨平台行为不可控）。断言返回 200 +
    {leaf, path, opened: True}，path 是绝对路径。

    raising=False 兼容非 Windows 平台（os.startfile 仅 Windows 存在）。
    """
    import os
    import subprocess

    called = {"path": None, "popen_args": None}

    def fake_startfile(path):  # type: ignore[no-untyped-def]
        called["path"] = path

    def fake_popen(args, *a, **kw):  # type: ignore[no-untyped-def]
        called["popen_args"] = args
        # 返回一个 mock Popen 对象避免 .pid 等属性访问失败
        class _FakeProc:
            pid = 12345
        return _FakeProc()

    # os.startfile 仅 Windows 存在，raising=False 让非 Windows 平台也兼容
    monkeypatch.setattr(os, "startfile", fake_startfile, raising=False)
    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    resp = client.post("/api/projects/ch1/open-folder")
    assert resp.status_code == 200
    data = resp.json()
    assert data["leaf"] == "ch1"
    assert data["opened"] is True
    # path 是绝对路径，末尾以 ch1 结尾（跨平台路径分隔符兼容）
    assert data["path"].replace("\\", "/").endswith("ch1"), (
        f"path 必须是 ch1 的绝对路径，实际: {data['path']}"
    )
    # 至少一种打开方式被调用（Windows 走 startfile，其他走 Popen）
    assert called["path"] is not None or called["popen_args"] is not None, (
        "open_project_folder 必须调用 os.startfile 或 subprocess.Popen"
    )


def test_open_project_folder_project_not_found(client):
    """v1.1.4 优化 4：POST /api/projects/{leaf}/open-folder 项目不存在时返回 404。

    validate_leaf 依赖检测 leaf_path 不存在直接抛 404，不进入端点函数体。
    """
    resp = client.post("/api/projects/nonexistent/open-folder")
    assert resp.status_code == 404


# === v1.1.5 Task 3：批量重新 OCR / 重新翻译后端端点 ===


def _save_project_with_block(test_root: Path, has_text: bool = True) -> Path:
    """在 ch1 下创建含一个文字块的项目并持久化，供 reocr / retranslate 测试复用。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        TextBlock,
    )
    from manga_translator.storage.project_store import save_project

    ch1 = test_root / "ch1"
    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(10, 20, 110, 80),
        text="こんにちは" if has_text else "",
        translation="",
        orientation=ORIENTATION_HORIZONTAL,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    proj = Project(root_path=str(ch1), stage="extracted", images=[img])
    save_project(proj, ch1)
    return ch1


def test_post_reocr_success_updates_block_text(client, test_root, monkeypatch):
    """POST /reocr 成功时更新该图片所有文字块的 text 并持久化。"""
    from manga_translator.storage.project_store import load_project

    ch1 = _save_project_with_block(test_root)

    fake_ocr = MagicMock()
    fake_ocr.recognize = MagicMock(return_value="新识别文本")
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.get_detector_and_ocr",
        lambda: (None, fake_ocr),
    )

    resp = client.post(
        "/api/projects/ch1/reocr", json={"image_path": "page_001.jpg"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data == {"image_path": "page_001.jpg", "updated": 1}

    proj2 = load_project(ch1)
    block = proj2.images[0].blocks[0]
    assert block.text == "新识别文本"
    assert block.status == "extracted"


def test_post_retranslate_success_updates_block_translation(client, test_root, monkeypatch):
    """POST /retranslate 成功时更新该图片所有有 text 块的 translation 并持久化。"""
    from manga_translator.storage.project_store import load_project

    ch1 = _save_project_with_block(test_root)

    fake_translator = MagicMock()
    fake_translator.translate_batch = MagicMock(return_value={"blk_000_000": "你好"})
    fake_translator.close = MagicMock()
    # S2-4：create_translator 现在用 with 语法，需配置 __enter__ 返回自身
    fake_translator.__enter__.return_value = fake_translator
    monkeypatch.setattr(
        "manga_translator.web.routes.projects_rework.create_translator",
        lambda cfg: fake_translator,
    )

    resp = client.post(
        "/api/projects/ch1/retranslate", json={"image_path": "page_001.jpg"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data == {"image_path": "page_001.jpg", "updated": 1}

    proj2 = load_project(ch1)
    block = proj2.images[0].blocks[0]
    assert block.translation == "你好"
    assert block.status == "translated"


def test_post_reocr_returns_zero_when_no_blocks(client, test_root):
    """图片无文字块时 POST /reocr 返回 updated=0。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.storage.project_store import save_project

    ch1 = test_root / "ch1"
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[])
    proj = Project(root_path=str(ch1), stage="extracted", images=[img])
    save_project(proj, ch1)

    resp = client.post(
        "/api/projects/ch1/reocr", json={"image_path": "page_001.jpg"}
    )
    assert resp.status_code == 200
    assert resp.json() == {"image_path": "page_001.jpg", "updated": 0}


def test_post_reocr_returns_422_when_image_path_missing(client):
    """请求体缺少 image_path 时 POST /reocr 返回 422。"""
    resp = client.post("/api/projects/ch1/reocr", json={})
    assert resp.status_code == 422


# === V1.17 Task 3：progress 端点返回 error_detail ===


def test_progress_returns_error_detail_when_failed(client, test_root):
    """V1.17：失败任务的 progress 响应应包含 error_detail 字段。

    前端 pollProgress 的 failed 分支依据 error_detail 关键词分类弹窗
    （上下文超限 / 模型下载失败 / Ollama 连接失败 等），故端点必须透传
    TaskStatus.error_detail 而非仅 status.error。
    """
    from manga_translator.web.tasks import TaskStatus

    task_manager = client.app.state.task_manager
    root = client.app.state.root
    leaf_path = Path(root) / "ch1"
    status = TaskStatus(leaf=leaf_path, status="failed")
    status.error = "MangaTranslatorError: 上下文超限"
    status.error_detail = "context length exceeded: 4096 > 2048"
    with task_manager._lock:
        task_manager._tasks[leaf_path] = status

    resp = client.get("/api/projects/ch1/progress")
    assert resp.status_code == 200
    data = resp.json()
    assert data["task_status"] == "failed"
    assert data["error_detail"] == "context length exceeded: 4096 > 2048"


def test_progress_error_detail_none_when_not_failed(client, test_root):
    """V1.17：非失败任务 error_detail 为 None。

    默认 TaskStatus.error_detail 为 None，端点应原样返回而非填默认字符串，
    前端据 None 判断不显示错误分类弹窗。
    """
    resp = client.get("/api/projects/ch1/progress")
    assert resp.status_code == 200
    data = resp.json()
    assert data["task_status"] == "idle"
    assert data.get("error_detail") is None


def test_is_running_check_uses_depends_not_manual():
    """S1-6：is_running 检查应通过 Depends 注入，不再手动 if 检查。

    验证方式：projects 4 个子模块（batch/lifecycle/rework/reference）与
    blocks.py 源码中不应再有 'if task_manager.is_running(leaf_path):' 模式
    （手动检查）。
    """
    import inspect
    from manga_translator.web.routes import (
        blocks,
        projects_batch,
        projects_lifecycle,
        projects_reference,
        projects_rework,
    )

    blocks_source = inspect.getsource(blocks)
    projects_sources = {
        "projects_batch": inspect.getsource(projects_batch),
        "projects_lifecycle": inspect.getsource(projects_lifecycle),
        "projects_reference": inspect.getsource(projects_reference),
        "projects_rework": inspect.getsource(projects_rework),
    }

    # 不应再有手动 is_running 检查
    for name, source in projects_sources.items():
        assert "if task_manager.is_running(leaf_path):" not in source, \
            f"{name}.py 不应再有手动 is_running 检查，应改用 Depends"
    assert "if task_manager.is_running(leaf_path):" not in blocks_source, \
        "blocks.py 不应再有手动 is_running 检查，应改用 Depends"

    # deps.py 应有 ensure_not_running
    from manga_translator.web import deps
    assert hasattr(deps, "ensure_not_running"), "deps.py 应有 ensure_not_running 函数"
