"""V1.1 前端 E2E 测试（降级方案：HTML 结构断言 + 静态资源断言）。

测试策略：
    项目未集成 Playwright / Selenium（pyproject.toml 无相关依赖，
    Grep 全仓无匹配），无法驱动真实浏览器执行 DOM 交互。
    故采用 spec 接受的降级方案：通过 FastAPI TestClient 拉取 HTML /
    JS / CSS 静态资源，对关键容器、id、class 与函数定义做字符串断言，
    覆盖 SubTask 33.1-33.6 对应的前端实现存在性。

覆盖 spec v1.1-folder-and-pipeline-modularization 的 Task 33：
- SubTask 33.1: 目录树展开/折叠 + localStorage 持久化
                 → HTML 含 #project-tree 容器；app.js 含 ProjectTree 类
                   与 PT_COLLAPSED_KEY / saveCollapsedStates 持久化逻辑
- SubTask 33.2: 父节点勾选传染 + 半选状态
                → app.js 含 onCheckboxClick / updateAllParentStates /
                  indeterminate 关键字
- SubTask 33.3: 检索框过滤 + 清空恢复
                → HTML 含 #project-search；app.js 含 onSearchInput 与
                  /api/projects?q= 调用
- SubTask 33.4: 阶段开关切换 + 启动流水线请求体含 stage_switches
                → project.html 含 .stage-switches-panel 与 4 个
                  data-stage 行；app.js 含 buildStageSwitchesFromUI
- SubTask 33.5: bbox 编辑器「重新提取此图」按钮
                → project.html 含 #reextract-current-image-btn
- SubTask 33.6: 嵌字预览块位置拖拽 + 字体选择
                → project.html 含 #embed-adjust-stage；
                  app.js 含 EmbedAdjuster 类
"""
from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from manga_translator.models.project import ImageRecord, Project
from manga_translator.models.text_block import (
    ORIENTATION_HORIZONTAL,
    STATUS_REVIEWED,
    TextBlock,
)
from manga_translator.storage.project_store import save_project


# ---- 共享 fixture：在 ch1 下创建已提取项目，便于项目详情页测试 ----


@pytest.fixture
def extracted_leaf(test_root: Path) -> str:
    """在 ch1 下创建已提取的 project，返回 leaf 名。

    项目详情页 /projects/{leaf} 在 project.json 存在时才会渲染
    图片网格、块表、嵌字预览等 V1.1 增强区域，故需提前持久化一个项目。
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


# === SubTask 33.1: 目录树展开/折叠 + localStorage 持久化 ===


def test_index_page_renders_project_tree_container(client):
    """首页 HTML 含 #project-tree 容器与检索框（SubTask 33.1/33.3 前置）。

    断言 index.html 渲染出目录树挂载点与检索输入框，前端 JS 会基于
    这些容器构建 ProjectTree 实例并绑定 localStorage 持久化。
    """
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'id="project-tree"' in resp.text
    assert 'id="project-search"' in resp.text
    # 批量工具栏容器存在（Task 19）
    assert 'id="batch-toolbar"' in resp.text


def test_app_js_contains_project_tree_class_and_localstorage(client):
    """project-tree.js 含 ProjectTree 类与 localStorage 持久化关键调用（SubTask 33.1）。

    覆盖目录树展开/折叠状态持久化的核心实现：
    - class ProjectTree：目录树组件类
    - PT_COLLAPSED_KEY：localStorage key 常量
    - loadCollapsedStates / saveCollapsedStates：读写 localStorage
    - toggleCollapse：切换展开/折叠并持久化
    ESM 拆分后 ProjectTree 类移至 modules/project-tree.js。
    """
    resp = client.get("/static/modules/project-tree.js")
    assert resp.status_code == 200
    assert "class ProjectTree" in resp.text
    assert "PT_COLLAPSED_KEY" in resp.text
    assert "loadCollapsedStates" in resp.text
    assert "saveCollapsedStates" in resp.text
    assert "toggleCollapse" in resp.text
    assert "localStorage" in resp.text


# === SubTask 33.2: 父节点勾选传染 + 半选状态 ===


def test_app_js_contains_checkbox_infects_and_indeterminate(client):
    """project-tree.js 含父节点勾选传染与 indeterminate 半选状态实现（SubTask 33.2）。

    覆盖：
    - onCheckboxClick：处理父/子节点勾选事件，传染到所有子叶子
    - updateAllParentStates / updateParentState：根据子叶子勾选数同步父节点状态
    - indeterminate 关键字：部分子节点勾选时父节点半选
    """
    resp = client.get("/static/modules/project-tree.js")
    assert resp.status_code == 200
    assert "onCheckboxClick" in resp.text
    assert "updateAllParentStates" in resp.text
    assert "indeterminate" in resp.text
    # 父节点 checkbox 应能传染子叶子
    assert "tree-checkbox" in resp.text


# === SubTask 33.3: 检索框过滤 + 清空恢复 ===


def test_app_js_contains_search_box_filter_logic(client):
    """project-tree.js 含检索框 debounce + /api/projects?q= 调用 + 清空恢复（SubTask 33.3）。

    覆盖：
    - onSearchInput：检索框 input 事件回调
    - debounce：300ms 防抖
    - /api/projects?q=：检索 API 调用
    - 清空检索恢复完整树（searchMode 切换）
    """
    resp = client.get("/static/modules/project-tree.js")
    assert resp.status_code == 200
    assert "onSearchInput" in resp.text
    assert "debounce" in resp.text
    assert "/api/projects?q=" in resp.text
    # searchMode 用于清空检索时恢复 localStorage 折叠状态
    assert "searchMode" in resp.text


def test_search_api_filters_tree(client, test_root):
    """检索 API 过滤 tree 与 projects 字段（SubTask 33.3 后端联动）。

    前端检索框调用 GET /api/projects?q=xxx，本断言确保后端按 q 过滤
    tree.children 与 projects 列表，让前端清空后能恢复完整树。
    """
    resp = client.get("/api/projects?q=ch1")
    assert resp.status_code == 200
    data = resp.json()
    leaves = [p["leaf"] for p in data["projects"]]
    assert "ch1" in leaves
    assert "ch2" not in leaves

    # 清空检索（q 为空）应恢复完整树
    resp2 = client.get("/api/projects?q=")
    data2 = resp2.json()
    leaves2 = [p["leaf"] for p in data2["projects"]]
    assert "ch1" in leaves2
    assert "ch2" in leaves2


# === SubTask 33.4: 阶段开关切换 + 启动流水线请求体含 stage_switches ===


def test_project_page_renders_stage_switches_panel(client, extracted_leaf):
    """项目详情页 HTML 含 3 个阶段开关面板（V1.17.5 合并 embed+export）。

    覆盖 project.html 中的 .stage-switches-panel 与 3 个
    data-stage=extract/translate/embed 行，前端通过
    buildStageSwitchesFromUI 读取这些行构造请求体。
    V1.17.5: embed 和 export 合并为单一"嵌字并导出"阶段，不再有独立 export 行。
    """
    resp = client.get(f"/projects/{extracted_leaf}")
    assert resp.status_code == 200
    assert 'class="stage-switches-panel"' in resp.text
    assert 'data-stage="extract"' in resp.text
    assert 'data-stage="translate"' in resp.text
    assert 'data-stage="embed"' in resp.text
    # V1.17.5: export 已合并到 embed，不再有独立 export 行
    assert 'data-stage="export"' not in resp.text
    # pause_after 开关也存在（embed 行不再有 pause_after，但 extract/translate 仍有）
    assert 'data-field="pause_after"' in resp.text
    assert 'data-field="enabled"' in resp.text


def test_app_js_contains_build_stage_switches_function(client):
    """settings.js 含 buildStageSwitchesFromUI 函数，polling.js 构造 stage_switches 请求体（SubTask 33.4）。

    前端在点击「开始提取与翻译」按钮时调用该函数，把面板上的 4 个
    阶段开关状态打包成 stage_switches 字典放入 POST /start 请求体。
    ESM 拆分后：buildStageSwitchesFromUI 定义在 modules/settings.js，
    stage_switches 请求体字段在 modules/polling.js（startPipeline 内构造）。
    """
    settings_resp = client.get("/static/modules/settings.js")
    assert settings_resp.status_code == 200
    assert "buildStageSwitchesFromUI" in settings_resp.text
    polling_resp = client.get("/static/modules/polling.js")
    assert polling_resp.status_code == 200
    assert "stage_switches" in polling_resp.text


def test_start_pipeline_accepts_stage_switches(client, monkeypatch):
    """POST /api/projects/{leaf}/start 接受 stage_switches 字段（SubTask 33.4 后端联动）。

    前端构造的请求体含 stage_switches，后端应透传给 run_full_pipeline。
    在 start_pipeline 层拦截 cfg_dict，验证 stage_switches 已正确转换为
    DomainStageSwitch 并包含在 cfg_dict 中。
    """
    from pathlib import Path as _Path
    from unittest.mock import MagicMock

    from manga_translator.models.stage import StageSwitch as DomainStageSwitch

    captured = {}
    original_start = None

    def capturing_start(self, leaf, cfg, **kwargs):
        captured["cfg"] = cfg
        return original_start(self, leaf, cfg, **kwargs)

    # 获取 TaskManager 实例的 start_pipeline 方法并替换
    from manga_translator.web.task_manager import TaskManager

    original_start = TaskManager.start_pipeline
    monkeypatch.setattr(TaskManager, "start_pipeline", capturing_start)

    # 同样需要阻止 run_full_pipeline 实际执行，避免子线程卡住
    monkeypatch.setattr(
        "manga_translator.web.task_manager.run_full_pipeline",
        lambda *a, **kw: MagicMock(),
    )

    payload = {
        "ollama_url": "http://localhost:11434",
        "model": "test",
        "context_size": 4096,
        "font_path": None,
        "stage_switches": {
            "extract": {"enabled": True, "pause_after": False},
            "translate": {"enabled": False, "pause_after": False},
            "embed": {"enabled": True, "pause_after": False},
            "export": {"enabled": True, "pause_after": False},
        },
    }
    resp = client.post("/api/projects/ch1/start", json=payload)
    assert resp.status_code == 202

    # cfg 应包含 stage_switches，且值为 DomainStageSwitch 对象
    assert "cfg" in captured, "start_pipeline 未被调用"
    cfg = captured["cfg"]
    assert "stage_switches" in cfg
    switches = cfg["stage_switches"]
    assert isinstance(switches, dict)
    # translate 的 enabled 应为 False
    assert switches["translate"].enabled is False
    assert switches["extract"].enabled is True


# === SubTask 33.5: bbox 编辑器「重新提取此图」按钮（V1.19.0 已移除） ===


def test_project_page_has_no_reextract_button(client, extracted_leaf):
    """V1.19.0 bbox-modal 已删除，「重新提取此图」按钮不再存在于项目详情页。"""
    resp = client.get(f"/projects/{extracted_leaf}")
    assert resp.status_code == 200
    assert 'id="reextract-current-image-btn"' not in resp.text


def test_app_js_contains_reextract_button_bindings(client):
    """settings.js 含「重新提取此图」与「重新提取所有」按钮绑定逻辑（SubTask 33.5）。

    覆盖 bindReextractButtons 函数与 /reextract 端点调用。
    ESM 拆分后该函数移至 modules/settings.js。
    """
    resp = client.get("/static/modules/settings.js")
    assert resp.status_code == 200
    assert "bindReextractButtons" in resp.text
    assert "/reextract" in resp.text


# === SubTask 33.6: 嵌字预览块位置拖拽 + 字体选择 ===


def test_project_page_renders_embed_adjust_container(client, extracted_leaf):
    """项目详情页含嵌字调整模式容器与切换按钮（SubTask 33.6）。

    覆盖 project.html 中：
    - #embed-adjust-stage：嵌字调整模式容器（拖拽层）
    - .preview-mode-btn：对比/调整模式切换按钮
    - #preview-mode-adjust-btn：进入嵌字调整模式按钮
    """
    resp = client.get(f"/projects/{extracted_leaf}")
    assert resp.status_code == 200
    assert 'id="embed-adjust-stage"' in resp.text
    assert 'preview-mode-btn' in resp.text
    assert 'id="preview-mode-adjust-btn"' in resp.text
    # 嵌字调整模式提示与空状态元素也存在
    assert 'id="embed-adjust-notice"' in resp.text
    assert 'id="embed-adjust-empty"' in resp.text


def test_app_js_contains_embed_adjuster_class(client):
    """modals.js 含 EmbedAdjuster 类与拖拽实现（SubTask 33.6）。

    覆盖：
    - class EmbedAdjuster：嵌字调整模式组件
    - _bindDragEvents：拖拽事件绑定
    - 字体选择：font_path 字段透传到 reembed 端点
    - /reembed 端点调用
    ESM 拆分后 EmbedAdjuster 类移至 modules/modals.js。
    """
    resp = client.get("/static/modules/modals.js")
    assert resp.status_code == 200
    assert "class EmbedAdjuster" in resp.text
    assert "_bindDragEvents" in resp.text
    assert "/reembed" in resp.text
    # 字体选择通过文本输入或下拉，font_path 字段应在请求体中
    assert "font_path" in resp.text


# === 设置页导出配置（Task 24 配套，原 spec 列入 Task 33 验收范围）===


def test_settings_page_renders_export_config_fields(client):
    """设置页 HTML 含导出命名字段与导出/导入按钮（V2.3.11 更新）。

    覆盖 settings.html 中：
    - #export-prefix / #export-suffix：前缀/后缀文本输入（通过全局保存按钮保存）
    - onclick="exportConfig()" / onclick="importConfig()"：导出/导入按钮
    """
    resp = client.get("/settings")
    assert resp.status_code == 200
    assert 'id="export-prefix"' in resp.text
    assert 'id="export-suffix"' in resp.text
    # V2.3.11：移除独立保存按钮，改用全局保存；新增导出/导入按钮
    assert 'id="save-export-config-btn"' not in resp.text
    assert 'exportConfig()' in resp.text
    assert 'importConfig()' in resp.text


def test_app_js_contains_export_import_config(client):
    """settings.js 含 exportConfig / importConfig 函数（V2.3.11 替换原 initExportConfigForm）。

    前端导出配置通过 GET /api/config 下载 JSON 文件；
    导入配置通过文件选择框读取 JSON 后 PATCH /api/config。
    """
    resp = client.get("/static/modules/settings.js")
    assert resp.status_code == 200
    assert "exportConfig" in resp.text
    assert "importConfig" in resp.text


# === 样式表断言（Task 16-24 前端样式存在性）===


def test_style_css_contains_v11_styles(client):
    """layout.css 含 V1.1 目录树/批量工具栏/阶段开关相关样式。

    覆盖关键 class 定义存在性，确保前端 UI 不缺失样式。
    注：原单文件样式表已拆分为 css/{base,components,layout,modals}.css，
    上述 class 均位于 layout.css。
    """
    resp = client.get("/static/css/layout.css")
    assert resp.status_code == 200
    # 目录树相关样式（Task 16）
    assert ".project-tree" in resp.text
    assert ".tree-node" in resp.text
    # 批量工具栏样式（Task 19）
    assert ".batch-toolbar" in resp.text
    # 阶段开关面板样式（Task 20）
    assert ".stage-switches-panel" in resp.text
