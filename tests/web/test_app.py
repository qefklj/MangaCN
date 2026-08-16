"""测试 FastAPI app 基础设施。"""
from __future__ import annotations

from pathlib import Path

# app.js 已拆分为 ESM 模块，各模块文件路径常量供断言读取
_STATIC_DIR = (
    Path(__file__).resolve().parents[2]
    / "manga_translator" / "web" / "static"
)
_MODULES_DIR = _STATIC_DIR / "modules"


def test_health_check(client):
    """GET /api/health 返回 ok。"""
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_root_page_returns_html(client):
    """GET / 返回 HTML（即使暂无项目列表内容）。

    本任务先返回占位 HTML，Task 4 实现完整列表页后此测试仍应通过。
    """
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers.get("content-type", "")


def test_app_state_has_root(client, test_root):
    """app.state.root 已设置。"""
    assert client.app.state.root == test_root


def test_app_state_has_task_manager(client):
    """app.state.task_manager 已设置。"""
    assert client.app.state.task_manager is not None


def test_stepper_pending_class_for_unextracted_project(client):
    """未提取项目首次加载，stepper 4 个 step 均含 pending 类。

    test_root fixture 创建 ch1/ch2 两个叶子文件夹（仅含图片，无 project.json），
    访问 /projects/ch1 渲染未提取空状态；模板需为 4 个 step 预置 pending 类，
    避免 JS 未执行前闪现 done（绿色）状态。
    """
    resp = client.get("/projects/ch1")
    assert resp.status_code == 200
    html = resp.text
    # 5 个 step 都含 'step pending' 类（顺序：extract/translate/correct/review/embed）
    assert html.count('class="step pending"') == 5


def test_modal_containers_support_backdrop_click(client):
    """V1.1.2 Task 11：4 个 modal 容器结构支持点击外侧背景关闭。

    backdrop click 依赖 modal 容器作为背景层存在；内层 content 子元素不触发关闭
    由 app.js 中 `if (e.target === modal)` 判断保证，无需 HTML 结构断言。
    roots-manager-modal 由 Task 3 提供，尚未合并时跳过该容器断言。
    """
    # 首页含 directory-browser-modal（_directory_browser.html include）
    resp_index = client.get("/")
    assert resp_index.status_code == 200
    assert 'id="directory-browser-modal"' in resp_index.text

    # 项目详情页含 compare-modal / ocr-review-modal
    resp_project = client.get("/projects/ch1")
    assert resp_project.status_code == 200
    project_html = resp_project.text
    assert 'id="compare-modal"' in project_html
    assert 'id="ocr-review-modal"' in project_html

    # utils.js 含 bindModalBackdropClick 函数定义；app.js 入口模块含 5 个 modal 绑定调用
    utils_js = (_MODULES_DIR / "utils.js").read_text(encoding="utf-8")
    assert "function bindModalBackdropClick(modalId, closeFn)" in utils_js
    app_js = (_STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "bindModalBackdropClick('compare-modal', closeCompareModal)" in app_js
    assert "bindModalBackdropClick('ocr-review-modal', closeOcrReview)" in app_js
    assert "bindModalBackdropClick('directory-browser-modal', closeDirectoryBrowser)" in app_js
    # roots-manager-modal 用 typeof 守卫，Task 3 合并后自动生效
    assert "bindModalBackdropClick('roots-manager-modal', closeRootsManager)" in app_js
    # V1.1.2 修复 1：delete-root-modal 也绑定背景点击关闭
    assert "bindModalBackdropClick('delete-root-modal', closeDeleteRootModal)" in app_js


def test_home_page_binds_pageshow_listener_for_auto_refresh():
    """V1.1.2 Task 10：project-tree.js 在 initHomePageTree 内绑定 pageshow 监听。

    用户从项目详情页返回首页时（含 bfcache 恢复）触发 reloadTree，
    立即看到最新运行状态。ESM 拆分后该逻辑移至 modules/project-tree.js。
    """
    project_tree_js = (_MODULES_DIR / "project-tree.js").read_text(encoding="utf-8")
    assert "pageshow" in project_tree_js
    # 监听器需位于 initHomePageTree 内，覆盖 bfcache 与常规加载
    assert "window.addEventListener('pageshow'" in project_tree_js


def test_home_page_poll_timer_variable_declared():
    """V1.1.2 Task 10：utils.js 集中声明 homePagePollTimer 状态字段。

    轻量轮询定时器每 5 秒调用 GET /api/projects?status=running，
    total > 0 时 reloadTree 继续轮询；否则停止避免空转。
    ESM 拆分后原顶层 let 变量集中到 modules/utils.js 的 state 对象
    （state.js 已并入 utils.js 基础设施模块）。
    """
    utils_js = (_MODULES_DIR / "utils.js").read_text(encoding="utf-8")
    assert "homePagePollTimer" in utils_js
    # state 对象内声明（紧邻 pollTimer）
    assert "homePagePollTimer: null" in utils_js


def test_resumable_state_hides_start_button():
    """V1.1.2 修复 2：resumable 状态下 start-btn 必须隐藏。

    spec 要求 resumable 仅显示 resume-btn（校正继续），其他按钮全部 hidden，
    避免用户误点「重新开始」丢失校对进度。ACTION_STATE.resumable.start.hidden = true。
    ESM 拆分后 ACTION_STATE 常量移至 modules/utils.js（state.js 已并入 utils.js）。
    """
    utils_js = (_MODULES_DIR / "utils.js").read_text(encoding="utf-8")
    # 定位 resumable 配置块（注释 + 字面量）
    resumable_start = utils_js.find("resumable: { start:")
    assert resumable_start != -1, "ACTION_STATE.resumable 配置缺失"
    # 截取 resumable 配置块前 200 字符断言 start.hidden = true
    resumable_block = utils_js[resumable_start:resumable_start + 200]
    assert "hidden: true" in resumable_block, (
        "resumable 状态 start-btn 必须隐藏（hidden: true），spec 要求仅显示 resume-btn"
    )


def test_review_layout_class_exists(client):
    """V1.1.3 Task 6：app.js 含 class ReviewLayout 定义。

    ReviewLayout 是校正界面分屏布局的核心渲染类，需在 app.js 全局作用域声明
    （非 IIFE 内），供 DOMContentLoaded 回调中 new ReviewLayout(...) 实例化。
    通过 client.get('/static/modules/review-layout.js') 同时验证静态文件路由挂载正确。
    """
    resp = client.get('/static/modules/review-layout.js')
    assert resp.status_code == 200
    app_js = resp.text
    assert 'class ReviewLayout' in app_js, (
        'app.js 缺少 class ReviewLayout 定义，无法初始化校正分屏布局'
    )


def test_review_layout_render_method_exists(client):
    """V1.1.3 Task 6：ReviewLayout 类含 render() 方法定义。

    render() 是 ReviewLayout 的入口方法，负责协调 renderThumbnails/renderMain/
    renderSidebar/bindToolbarEvents 四个子方法。通过 client.get('/static/modules/review-layout.js')
    获取源码后断言 render() 方法定义存在于 ReviewLayout 类内。
    """
    resp = client.get('/static/modules/review-layout.js')
    assert resp.status_code == 200
    app_js = resp.text
    # 定位 class ReviewLayout 起始位置
    class_start = app_js.find('class ReviewLayout')
    assert class_start != -1, 'class ReviewLayout 定义缺失'
    # 截取 class body 前 3000 字符，覆盖 constructor（含 Task 8/9 状态变量 + V1.19.0 resize 状态）+ render 方法定义
    class_block = app_js[class_start:class_start + 3000]
    assert 'render()' in class_block, (
        'ReviewLayout 类内未找到 render() 方法定义'
    )


def test_review_layout_highlight_sidebar_row_exists(client):
    """V1.1.3 Task 7：ReviewLayout 类含 highlightSidebarRow 方法定义。

    双向高亮联动的右侧块表行高亮方法，点击 canvas 块时同步高亮对应行。
    """
    resp = client.get('/static/modules/review-layout.js')
    assert resp.status_code == 200
    app_js = resp.text
    class_start = app_js.find('class ReviewLayout')
    assert class_start != -1, 'class ReviewLayout 定义缺失'
    class_block = app_js[class_start:]
    assert 'highlightSidebarRow(' in class_block, (
        'ReviewLayout 类内未找到 highlightSidebarRow 方法定义'
    )


def test_review_layout_highlight_canvas_block_exists(client):
    """V1.1.3 Task 7：ReviewLayout 类含 highlightCanvasBlock 方法定义。

    双向高亮联动的左侧 canvas 重绘方法，点击右侧块表行时同步高亮 canvas 块。
    """
    resp = client.get('/static/modules/review-layout.js')
    assert resp.status_code == 200
    app_js = resp.text
    class_start = app_js.find('class ReviewLayout')
    assert class_start != -1, 'class ReviewLayout 定义缺失'
    class_block = app_js[class_start:]
    assert 'highlightCanvasBlock(' in class_block, (
        'ReviewLayout 类内未找到 highlightCanvasBlock 方法定义'
    )


def test_review_layout_dragged_block_id_var_exists(client):
    """V1.1.3 Task 9：ReviewLayout constructor 含 draggedBlockId 变量声明。

    拖动已有块调整位置的状态变量，mousedown 命中现有块时设置该变量进入拖动模式。
    """
    resp = client.get('/static/modules/review-layout.js')
    assert resp.status_code == 200
    app_js = resp.text
    class_start = app_js.find('class ReviewLayout')
    assert class_start != -1
    class_block = app_js[class_start:]
    assert 'this.draggedBlockId' in class_block, (
        'ReviewLayout 类内未找到 this.draggedBlockId 变量声明'
    )


def test_review_layout_bind_canvas_mouse_events_exists(client):
    """V1.1.3 Task 8/9：ReviewLayout 类含 _bindCanvasMouseEvents 方法定义。

    集中绑定 canvas 的 mousedown/mousemove/mouseup 事件，用 dataset.boundMouse 去重保护。
    """
    resp = client.get('/static/modules/review-layout.js')
    assert resp.status_code == 200
    app_js = resp.text
    class_start = app_js.find('class ReviewLayout')
    assert class_start != -1
    class_block = app_js[class_start:]
    assert '_bindCanvasMouseEvents' in class_block, (
        'ReviewLayout 类内未找到 _bindCanvasMouseEvents 方法定义'
    )


def test_review_layout_show_create_block_modal_exists(client):
    """V1.1.3 Task 8：ReviewLayout 类含 _showCreateBlockModal 方法定义。

    画框结束面积 ≥ 100px² 时弹出 #create-block-modal 让用户选择 OCR 方式。
    """
    resp = client.get('/static/modules/review-layout.js')
    assert resp.status_code == 200
    app_js = resp.text
    class_start = app_js.find('class ReviewLayout')
    assert class_start != -1
    class_block = app_js[class_start:]
    assert '_showCreateBlockModal' in class_block, (
        'ReviewLayout 类内未找到 _showCreateBlockModal 方法定义'
    )


def test_create_block_request_includes_image_path(client):
    """创建新块时 POST body 必须包含 image_path，否则后端 CreateBlockRequest 会返回 422。

    修复前 app.js 只传 {bbox, text}，导致用户点击「自动 OCR」或「确定」时弹窗提示
    '创建块失败: body.image_path: Field required'。修复后两处 POST body 都包含
    image_path: this.selectedImage.path，并在未选择图片时 toast 提示。
    """
    resp = client.get('/static/modules/review-layout.js')
    assert resp.status_code == 200
    app_js = resp.text
    class_start = app_js.find('class ReviewLayout')
    assert class_start != -1
    class_block = app_js[class_start:]
    # 两处 POST /blocks 都应包含 image_path 字段
    assert 'image_path: this.selectedImage.path' in class_block, (
        '创建块 POST body 必须包含 image_path: this.selectedImage.path'
    )
    # 未选择图片时的保护提示
    assert "showToast('创建块失败: 未选择图片', 'error')" in class_block, (
        '未选择图片时应 toast 提示用户'
    )


def test_review_layout_delete_block_btn_handler_exists(client):
    """V1.1.3 Task 10：renderSidebar 内 .delete-block-btn click 事件处理存在。

    删除按钮触发 confirm 确认 + DELETE /api/projects/{leaf}/blocks/{id} 端点调用。
    """
    resp = client.get('/static/modules/review-layout.js')
    assert resp.status_code == 200
    app_js = resp.text
    class_start = app_js.find('class ReviewLayout')
    assert class_start != -1
    class_block = app_js[class_start:]
    # DELETE 端点调用存在 + confirm 确认
    assert "method: 'DELETE'" in class_block, 'renderSidebar 内未找到 DELETE 端点调用'
    assert '确认删除该块' in class_block, 'renderSidebar 内未找到删除确认 confirm'


def test_review_layout_set_readonly_method_exists(client):
    """V1.1.3 Task 11：ReviewLayout 类含 setReadonly 方法定义。

    任务运行中调用 setReadonly(true) 禁用画框/拖动/删除；暂停阶段 setReadonly(false)。
    """
    resp = client.get('/static/modules/review-layout.js')
    assert resp.status_code == 200
    app_js = resp.text
    class_start = app_js.find('class ReviewLayout')
    assert class_start != -1
    class_block = app_js[class_start:]
    assert 'setReadonly(' in class_block, 'ReviewLayout 类内未找到 setReadonly 方法定义'


# === v1.1.4 测试 ===


def test_create_block_modal_uses_inline_display_none(client, test_root):
    """v1.1.4 Bug 2：#create-block-modal 初始用内联 style="display:none;" 而非 hidden 属性。

    根因：modals.css 中 #create-block-modal { display: flex } CSS 优先级高于
    HTML hidden 属性的 UA 默认 display:none，导致 modal 始终显示且关不掉。
    修复：改用内联 style="display:none;"，与 compare-modal/ocr-review-modal 一致。

    #create-block-modal 在 project.html 的 {% if project %} 块内，未提取项目不会渲染，
    故此处先 save_project 让项目存在再请求详情页，模拟「进入已提取 OCR 的项目」场景。
    """
    from manga_translator.models.project import Project
    from manga_translator.storage.project_store import save_project

    ch1 = test_root / "ch1"
    save_project(Project(root_path=str(ch1), stage="extracted"), ch1)

    resp = client.get('/projects/ch1')
    assert resp.status_code == 200
    assert 'id="create-block-modal" class="modal-overlay" style="display:none;"' in resp.text, (
        '#create-block-modal 必须用 style="display:none;" 初始隐藏，'
        '否则 CSS display:flex 会覆盖 hidden 属性导致关不掉'
    )


def test_open_folder_button_exists_in_project_page(client):
    """v1.1.4 优化 4：项目详情页含 #open-folder-btn 按钮，data-leaf 注入当前项目 leaf。

    点击后 JS 调用 POST /api/projects/{leaf}/open-folder 让宿主 OS 文件管理器打开目录。
    """
    resp = client.get('/projects/ch1')
    assert resp.status_code == 200
    assert 'id="open-folder-btn"' in resp.text, '项目详情页缺少 #open-folder-btn 按钮'
    assert 'data-leaf="ch1"' in resp.text, '#open-folder-btn 必须注入 data-leaf="ch1"'


def test_batch_toolbar_uses_checkboxes_not_single_buttons(client):
    """v1.1.4 Bug 1：批量工具栏用 .batch-stage-checkbox 勾选框 + #batch-execute-btn 按钮，
    而非旧的 4 个 .batch-action-btn 单按钮（每个按钮单独触发单阶段批量）。

    V1.17.5：合并 embed+export 为单一「嵌字并导出」阶段，勾选框由 4 个减为 3 个。

    与单个项目内的 stage-switches 勾选面板交互风格一致：
    勾选要执行的阶段后点「执行批量」一次性提交多阶段。
    """
    resp = client.get('/')
    assert resp.status_code == 200
    # V1.17.5: 3 个阶段勾选框（data-stage 标识阶段名，export 已并入 embed）
    assert 'class="batch-stage-checkbox" data-stage="extract"' in resp.text
    assert 'class="batch-stage-checkbox" data-stage="translate"' in resp.text
    assert 'class="batch-stage-checkbox" data-stage="embed"' in resp.text
    # export 阶段已合并进 embed，不应再出现
    assert 'class="batch-stage-checkbox" data-stage="export"' not in resp.text
    # 执行批量按钮
    assert 'id="batch-execute-btn"' in resp.text
    # 不应再有旧的 .batch-action-btn 单按钮
    assert 'class="batch-action-btn"' not in resp.text, (
        '旧的 .batch-action-btn 单按钮应已移除，改为勾选框形式'
    )


def test_create_block_modal_show_uses_style_display(client):
    """v1.1.4 Bug 2：app.js _showCreateBlockModal / _closeCreateBlockModal 改用 style.display 控制。

    与 project.html 的 style="display:none;" 配对：show 设 'flex'，close 设 'none'。
    避免 hidden 属性被 CSS display:flex 覆盖。
    """
    resp = client.get('/static/modules/review-layout.js')
    assert resp.status_code == 200
    app_js = resp.text
    # _showCreateBlockModal 设 style.display = 'flex'
    assert "modal.style.display = 'flex'" in app_js, (
        "_showCreateBlockModal 必须用 modal.style.display = 'flex' 显示"
    )
    # _closeCreateBlockModal 设 style.display = 'none'
    assert "modal.style.display = 'none'" in app_js, (
        "_closeCreateBlockModal 必须用 modal.style.display = 'none' 隐藏"
    )


def test_review_layout_render_main_scale_cap_is_1_2(client):
    """v1.1.4 优化 3：renderMain() 的 scale 上限从 1 放宽到 1.2。

    让原本就较小的图片也能略微放大便于校正，但不超过 1.2 避免过度放大失真。
    """
    resp = client.get('/static/modules/review-layout.js')
    assert resp.status_code == 200
    app_js = resp.text
    assert 'Math.min(maxW / htmlImg.width, maxH / htmlImg.height, 1.2)' in app_js, (
        'renderMain 必须用 Math.min(..., 1.2) 作为 scale 上限，让小图也能放大到 1.2 倍'
    )


def test_open_folder_btn_event_bound_in_app_js(client):
    """v1.1.4 优化 4：app.js 入口模块 DOMContentLoaded 中绑定 #open-folder-btn click 事件，
    调用 POST /api/projects/{leaf}/open-folder 后 toast 提示。
    """
    resp = client.get('/static/app.js')
    assert resp.status_code == 200
    app_js = resp.text
    assert "getElementById('open-folder-btn')" in app_js, (
        'app.js 必须用 getElementById("open-folder-btn") 查找按钮'
    )
    assert '/open-folder' in app_js, 'app.js 必须含 /open-folder 端点调用'


def test_open_output_folder_button_exists_in_project_page(client):
    """V2.5.2：项目详情页含 #open-output-folder-btn 按钮，data-leaf 注入当前项目 leaf。"""
    resp = client.get('/projects/ch1')
    assert resp.status_code == 200
    assert 'id="open-output-folder-btn"' in resp.text, (
        '项目详情页缺少 #open-output-folder-btn 按钮'
    )
    assert 'data-leaf="ch1"' in resp.text, (
        '#open-output-folder-btn 必须注入 data-leaf="ch1"'
    )


def test_open_output_folder_btn_event_bound_in_app_js(client):
    """V2.5.2：app.js 绑定 #open-output-folder-btn click，调用 POST /open-output-folder。"""
    resp = client.get('/static/app.js')
    assert resp.status_code == 200
    app_js = resp.text
    assert "getElementById('open-output-folder-btn')" in app_js, (
        'app.js 必须用 getElementById("open-output-folder-btn") 查找按钮'
    )
    assert '/open-output-folder' in app_js, 'app.js 必须含 /open-output-folder 端点调用'


def test_open_output_folder_endpoint_opens_export_dir(client, test_root, monkeypatch):
    """V2.5.2：POST /open-output-folder 计算导出目录并打开（目录不存在时先创建）。"""
    from manga_translator.infrastructure import system_open

    opened: list[str] = []
    monkeypatch.setattr(
        system_open, "open_in_file_manager",
        lambda path, **kwargs: opened.append(path),
    )

    resp = client.post("/api/projects/ch1/open-output-folder")
    assert resp.status_code == 200
    data = resp.json()
    assert data["opened"] is True

    # 导出目录 = ch1 同级 "ch1 [klj机翻]"（默认 export_suffix）
    expected = (test_root / "ch1 [klj机翻]").resolve()
    assert data["path"] == str(expected)
    assert opened == [str(expected)]
    # 目录不存在时被创建
    assert expected.is_dir()


def test_on_checkbox_click_no_prevent_default(client):
    """v1.1.4 Bug 1：onCheckboxClick 移除 e.preventDefault()，让浏览器默认 toggle checkbox.checked。

    旧实现用 click + preventDefault 手动管理 checked 状态，在某些浏览器中
    preventDefault 不能阻止 toggle 完成，导致视觉勾选状态与 checkedPaths 集合脱节，
    用户看到「无法勾选」。ESM 拆分后 ProjectTree 类移至 modules/project-tree.js。
    """
    resp = client.get('/static/modules/project-tree.js')
    assert resp.status_code == 200
    module_js = resp.text
    method_start = module_js.find('onCheckboxClick(')
    assert method_start != -1, 'project-tree.js 缺少 onCheckboxClick 方法定义'
    # 截取方法体前 500 字符断言不含 preventDefault
    method_block = module_js[method_start:method_start + 500]
    assert 'preventDefault' not in method_block, (
        'onCheckboxClick 不应再调用 e.preventDefault()，应让浏览器默认 toggle checkbox.checked'
    )


# === v1.1.5 测试 ===


def test_review_layout_context_menu_methods_exist(client):
    """v1.1.5：ReviewLayout 类含右键菜单相关方法。"""
    resp = client.get('/static/modules/review-layout.js')
    assert resp.status_code == 200
    app_js = resp.text
    class_start = app_js.find('class ReviewLayout')
    assert class_start != -1, 'class ReviewLayout 定义缺失'
    class_block = app_js[class_start:]
    assert '_onContextMenu(' in class_block, '缺少 _onContextMenu 方法'
    assert '_showContextMenu(' in class_block, '缺少 _showContextMenu 方法'
    assert '_hideContextMenu(' in class_block, '缺少 _hideContextMenu 方法'


def test_review_layout_batch_methods_exist(client):
    """v1.1.5：ReviewLayout 类含 batchReocr / batchRetranslate 方法。"""
    resp = client.get('/static/modules/review-layout.js')
    assert resp.status_code == 200
    app_js = resp.text
    class_start = app_js.find('class ReviewLayout')
    assert class_start != -1, 'class ReviewLayout 定义缺失'
    class_block = app_js[class_start:]
    assert 'batchReocr(' in class_block, '缺少 batchReocr 方法'
    assert 'batchRetranslate(' in class_block, '缺少 batchRetranslate 方法'


def test_create_block_request_includes_block_id_and_bbox(client):
    """v1.1.5：创建新块 POST body 包含 block_id / bbox / text / image_path。"""
    resp = client.get('/static/modules/review-layout.js')
    assert resp.status_code == 200
    app_js = resp.text
    class_start = app_js.find('class ReviewLayout')
    assert class_start != -1, 'class ReviewLayout 定义缺失'
    class_block = app_js[class_start:]
    assert 'block_id: blockId' in class_block, 'POST body 必须包含 block_id'
    assert 'bbox: [x1, y1, x2, y2]' in class_block, 'POST body 必须包含 bbox'
    assert "text: ''" in class_block, 'POST body 必须包含空 text'
    assert 'image_path: this.selectedImage.path' in class_block, 'POST body 必须包含 image_path'


def test_create_block_modal_old_ocr_buttons_removed(client):
    """v1.1.5：旧「自动 OCR」「手动输入」按钮已从 modal 中移除。"""
    resp = client.get("/projects/ch1")
    assert resp.status_code == 200
    assert 'id="create-block-auto-ocr-btn"' not in resp.text
    assert 'id="create-block-manual-btn"' not in resp.text
    assert 'id="create-block-text"' not in resp.text
