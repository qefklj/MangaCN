"""前端 E2E 测试（pytest-playwright 驱动真实 Chromium）。

验证 V1.16.6 刷新修复：
1. 首次提取完成后页面自动刷新显示校正界面（无需退出重进项目）
2. 刷新按钮真正刷新 ReviewLayout 内容（译文 textarea 更新）

测试策略：
    - live_server fixture 用 uvicorn 在子线程启动 FastAPI app，浏览器走真实 HTTP
    - mock Detector.detect / OCR.recognize 让提取快速成功，不依赖真实模型权重
    - 复用 tests/web/conftest.py 的 test_root fixture（2 个叶子各 2 张图）
    - 未安装 playwright 时整模块跳过，不影响纯 Python 测试套件

运行：
    pytest -q --tb=line tests/web/test_e2e_browser.py
"""
from __future__ import annotations

import socket
import threading
import time
from pathlib import Path

import pytest

# 未安装 playwright 时跳过整个模块，避免影响无 chromium 环境的测试套件
pytest.importorskip("playwright")
from playwright.sync_api import expect  # noqa: E402


def _chromium_launchable() -> bool:
    """探测 Chromium 是否可启动（浏览器二进制存在且临时目录可写）。

    V2.5.0：仅安装 playwright Python 包不足以运行 E2E——还需 chromium 二进制
    与可写的临时目录。某些受限环境（如只读挂载的 Windows 临时目录）下
    ``BrowserType.launch`` 会抛 EROFS，导致整个模块 ERROR。此处探测失败时
    将整模块标记 skip，保持纯 Python 测试套件稳定通过。
    """
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            browser.close()
        return True
    except (PlaywrightError, OSError):
        return False


pytestmark = pytest.mark.skipif(
    not _chromium_launchable(),
    reason="Playwright Chromium 不可用（未安装浏览器二进制或临时目录不可写）",
)


# ---- live_server fixture ----


@pytest.fixture
def live_server(test_root: Path):
    """启动真实 uvicorn 服务供浏览器访问。

    在子线程运行（daemon=True 随主进程退出），绑定 127.0.0.1 随机端口。
    yield base_url，测试结束后通过 should_exit 优雅关闭。
    与 tests/web/conftest.py 的 client（TestClient，进程内）不同，浏览器
    需要真实 TCP 端口，故必须起 uvicorn。
    """
    try:
        import uvicorn
        from manga_translator.web.app import create_app
    except ImportError as e:
        pytest.skip(f"web extras 未安装: {e}")

    app = create_app(test_root)

    # 选一个空闲端口，避免并发测试端口冲突
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    # 等待服务就绪（最长 10s）
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                break
        except OSError:
            time.sleep(0.1)
    else:
        server.should_exit = True
        thread.join(timeout=5)
        pytest.fail("uvicorn 启动超时")

    yield base_url

    server.should_exit = True
    thread.join(timeout=5)


# ---- mock 辅助 ----


def _install_extract_mocks(monkeypatch: pytest.MonkeyPatch) -> None:
    """mock Detector.detect / OCR.recognize 让提取快速成功。

    与 tests/integration/test_v11_e2e_flows.py 的 _install_full_pipeline_mocks
    保持一致的 mock 模式。extract-only 测试只需 mock 这两个方法；
    Detector / OCR 构造函数轻量（懒加载，_ensure_loaded 不被调用）。
    monkeypatch 在类级别打补丁，同进程的 uvicorn 线程同样生效。
    """
    from manga_translator.core.detector import Detector, TextRegion
    from manga_translator.core.manga_ocr import OCR
    from manga_translator.models.text_block import ORIENTATION_HORIZONTAL

    monkeypatch.setattr(
        Detector,
        "detect",
        lambda self, img: [
            TextRegion(bbox=(80, 100, 220, 140), orientation=ORIENTATION_HORIZONTAL)
        ],
    )
    monkeypatch.setattr(OCR, "recognize", lambda self, img, mask=None, dilate=0: "こんにちは")


def _start_extract_and_wait_review_layout(page, live_server: str) -> None:
    """公共流程：打开未提取项目 → 勾选提取后暂停 → 开始 → 等待自动 reload 出现校正界面。

    供两个测试复用。extract 含 mock 很快（<1s），但前端轮询间隔 2s，
    故等待 #review-layout 可见时给 30s 余量。
    """
    page.goto(f"{live_server}/projects/ch1")
    page.locator(".guide-card").wait_for(state="visible", timeout=10000)
    assert page.locator("#review-layout").count() == 0

    page.check(
        '.stage-switch-row[data-stage="extract"] input[data-field="pause_after"]'
    )
    page.click("#start-btn")
    page.locator("#review-layout").wait_for(state="visible", timeout=30000)


# ---- 测试 ----


def test_first_extract_auto_refreshes_page(
    page, live_server: str, monkeypatch: pytest.MonkeyPatch
):
    """V1.16.6：首次提取完成后页面应自动刷新显示校正界面。

    场景：打开未提取项目（显示引导卡片）→ 勾选提取后暂停 → 点击开始 →
    提取完成进入 paused → pollProgress 调 refreshProject → 检测到
    #review-layout 不存在 → location.reload() → 服务端用最新 project 渲染校正界面。

    修复前：extract 完成后页面仍显示引导卡片，必须退出重进项目才刷新。
    """
    _install_extract_mocks(monkeypatch)
    _start_extract_and_wait_review_layout(page, live_server)

    # 验证校正区已加载：2 张缩略图（ch1 有 2 张图）+ 至少 1 个块行（每图 1 块）
    expect(page.locator(".review-thumb")).to_have_count(2)
    expect(page.locator(".review-block-row")).not_to_be_empty()

    # 验证已进入暂停态：校正继续按钮可见（resumable 状态）
    expect(page.locator("#resume-btn")).to_be_visible()


def test_refresh_button_updates_review_layout(
    page, live_server: str, monkeypatch: pytest.MonkeyPatch
):
    """V1.16.6：刷新按钮真正刷新 ReviewLayout 内容。

    场景：提取完成暂停后页面已 reload 显示校正界面（块译文为空）→
    通过 API 给块写入译文 → 点击刷新按钮 → refreshProject 调
    reviewLayout.render() → 译文 textarea 应显示新值。

    修复前：refreshProject 只更新徽章，window.reviewLayout 从不刷新，
    点刷新按钮后译文 textarea 仍为空。
    """
    import httpx

    _install_extract_mocks(monkeypatch)
    _start_extract_and_wait_review_layout(page, live_server)

    # 读取首个块 ID（从 DOM data-block-id 属性）
    first_row = page.locator(".review-block-row").first
    block_id = first_row.get_attribute("data-block-id")
    assert block_id, "未读取到 block_id"

    # 确认当前译文为空（extract-only，未翻译）
    translation_locator = first_row.locator(".review-block-translation")
    assert translation_locator.input_value() == ""

    # 通过 API 写入译文
    resp = httpx.patch(
        f"{live_server}/api/projects/ch1/blocks/{block_id}",
        json={"translation": "测试刷新译文"},
        timeout=10,
    )
    assert resp.status_code == 200, f"PATCH 块失败: {resp.status_code} {resp.text}"

    # 点击刷新按钮
    page.click("#refresh-btn")

    # 轮询译文 textarea 直到更新（refreshProject 异步，可能需要一拍）
    deadline = time.time() + 5
    while time.time() < deadline:
        if translation_locator.input_value() == "测试刷新译文":
            break
        time.sleep(0.2)
    assert translation_locator.input_value() == "测试刷新译文", "刷新后译文未更新"


def test_pause_beep_function_exists(page, live_server: str):
    """V1.16.8：验证 playPauseBeep 提示音函数已正确定义并可调用。

    行为验证（暂停时自动刷新）由 test_first_extract_auto_refreshes_page 覆盖；
    提示音涉及 Web Audio API 真实音频输出，无头浏览器难以可靠断言，
    故此处仅验证函数存在性与可调用性（语法/定义检查）。
    """
    page.goto(f"{live_server}/projects/ch1")
    page.locator(".guide-card").wait_for(state="visible", timeout=10000)

    # app.js 顶层函数在浏览器 <script> 加载后自动挂到 window
    func_type = page.evaluate("typeof window.playPauseBeep")
    assert func_type == "function", f"playPauseBeep 未定义或类型错误: {func_type}"

    # 调用函数不应抛错（AudioContext 在无头浏览器中可能 silent failure，但不报错）
    page.evaluate("window.playPauseBeep()")


def test_delete_record_resets_button_to_start(
    page, live_server: str, monkeypatch: pytest.MonkeyPatch
):
    """V1.16.9：删除记录后按钮应复位为 idle（start 文案="开始"）。

    场景：提取暂停（resumable，resume 可见）→ 模拟中止（pollTimer=null）→
    点击删除记录 → DELETE 清理 task_manager → reload → pollProgress 查到
    idle → setActionState('idle') → start 按钮显示"开始"。

    修复前：delete_project_record 未清理 task_manager._tasks[leaf]，reload
    后 pollProgress 仍查到 cancelled/paused，按钮卡在"重新开始"或"校正继续"。
    修复后：clear_status 清理任务表，pollProgress 查到 idle，按钮复位为"开始"。

    注：paused 状态下 pollTimer 非 null 会触发 deleteProject 的"任务运行中"
    拦截，故用 page.evaluate 置 pollTimer=null 模拟已中止状态（cancelled 状态
    pollTimer 本就为 null），聚焦验证 DELETE → reload → idle 链路。
    """
    _install_extract_mocks(monkeypatch)
    _start_extract_and_wait_review_layout(page, live_server)

    # 暂停态：resume 可见
    expect(page.locator("#resume-btn")).to_be_visible()

    # 模拟中止后状态（pollTimer=null），让 deleteProject 的 pollTimer 检查通过
    # ESM 模块作用域后 pollTimer 非 window 属性，需通过 window.pollTimer 访问
    # （app.js 入口模块已用 Object.defineProperty 把 window.pollTimer 代理到 state.pollTimer）
    page.evaluate("window.pollTimer = null;")

    # 触发删除记录：点击删除按钮 + 自动 accept confirm
    page.on("dialog", lambda dialog: dialog.accept())
    page.click("#delete-project-btn")

    # 等待 reload 完成（deleteProject setTimeout 600ms 后 location.reload）
    page.wait_for_load_state("networkidle", timeout=10000)

    # 验证按钮复位：start 可见且文案为"开始"（idle 状态）
    start_btn = page.locator("#start-btn")
    expect(start_btn).to_be_visible()
    assert start_btn.text_content() == "开始", \
        f"删除记录后 start 按钮应复位为'开始'，实际: {start_btn.text_content()}"
    # resume 应隐藏
    expect(page.locator("#resume-btn")).to_be_hidden()


def test_failed_task_shows_error_modal(
    page, live_server: str, monkeypatch: pytest.MonkeyPatch
):
    """V1.17：任务失败时弹出错误分类 modal，含标题、详情、建议操作。

    场景：启动流水线 → mock 让其失败（error_detail="context length exceeded"）→
    pollProgress 检测到 failed → classifyError 命中"上下文超限" →
    弹出 #error-modal 显示标题"上下文超限"、建议"请降低设置中的上下文数"。
    """
    from manga_translator.web import task_manager as tasks_mod
    from manga_translator.exceptions import MangaTranslatorError

    def fake_run_pipeline(*args, **kwargs):
        raise MangaTranslatorError("context length exceeded: 4096 > 2048")
    monkeypatch.setattr(tasks_mod, "run_full_pipeline", fake_run_pipeline)

    page.goto(f"{live_server}/projects/ch1")
    page.locator(".guide-card").wait_for(state="visible", timeout=10000)
    page.click("#start-btn")

    page.locator("#error-modal").wait_for(state="visible", timeout=15000)

    title = page.locator("#error-modal-title").text_content()
    assert "上下文超限" in title, f"错误标题应分类为'上下文超限'，实际: {title}"

    suggestion = page.locator("#error-modal-suggestion").text_content()
    assert "降低" in suggestion and "上下文" in suggestion, \
        f"建议应包含'降低上下文'，实际: {suggestion}"

    detail = page.locator("#error-modal-detail").text_content()
    assert "context length exceeded" in detail, \
        f"详情应含原始 message，实际: {detail}"


def test_project_list_uncheck_resets_count_to_zero(
    page, live_server: str
):
    """V1.17：项目列表勾选一个项目后取消勾选，"已选 N 项"应归零。

    场景：首页项目列表 → 勾选一个叶子 checkbox → 顶部显示"已选 1 项" →
    取消勾选同一叶子 → 应显示"已选 0 项"（或工具栏隐藏）。

    修复前：取消勾选后仍显示"已选 1 项"。
    """
    page.goto(live_server)
    page.locator(".tree-checkbox[data-is-leaf='1']").first.wait_for(
        state="visible", timeout=10000
    )

    first_leaf_cb = page.locator(".tree-checkbox[data-is-leaf='1']").first
    first_leaf_cb.check()
    page.wait_for_timeout(300)

    count_el = page.locator("#batch-count-leaves")
    expect(count_el).to_be_visible()
    assert "已选 1 项" in count_el.text_content(), \
        f"勾选后应显示'已选 1 项'，实际: {count_el.text_content()}"

    first_leaf_cb.uncheck()
    page.wait_for_timeout(300)

    toolbar = page.locator("#batch-toolbar")
    if toolbar.is_visible():
        assert "已选 0 项" in count_el.text_content(), \
            f"取消勾选后应归零，实际: {count_el.text_content()}"


def _install_translate_mocks(monkeypatch: pytest.MonkeyPatch) -> None:
    """mock OllamaTranslator 让翻译快速成功。

    与 tests/integration/test_web_e2e.py 的 mock 模式一致：health_check 返回 True
    避免连接真实 Ollama；translate_batch 直接回填译文；summarize 占位（单 chunk
    场景不会被调用，但提供安全签名以防 chunker 拆分多块）。
    """
    from manga_translator.core.translator import OllamaTranslator

    monkeypatch.setattr(OllamaTranslator, "health_check", lambda self: True)
    monkeypatch.setattr(
        OllamaTranslator,
        "translate_batch",
        lambda self, chunk, previous_summary="": {b.id: "你好" for b in chunk.blocks},
    )
    monkeypatch.setattr(
        OllamaTranslator,
        "summarize",
        lambda self, c, t, summary_budget=400: "摘要",
    )


def test_block_buttons_visible_after_translate_pause_and_refresh(
    page, live_server: str, monkeypatch: pytest.MonkeyPatch
):
    """V1.17：翻译阶段结束暂停后，单块 OCR/翻译/删除按钮应可见；

    手动点刷新按钮后按钮仍应可见（不消失）。

    场景：启动翻译（mock 快速完成进入 paused）→ 暂停后按钮应可见 →
    模拟 readonly 卡在 true 的陈旧状态（用户在翻译运行中刷新页面、pollTimer
    未观察到 running→paused 跳变时即出现此状态，正是用户反馈「刷新后按钮消失」
    的真实触发条件）→ 点击 #refresh-btn 刷新 → 按钮仍应可见。

    根因：refreshProject() 不根据 task_status 调用 setReadonly，render() 用陈旧
    this.readonly 值渲染；renderSidebar() 在 readonly=false 时不显式恢复按钮
    display。修复后 refreshProject 据 task_status 同步 readonly，按钮显隐正确。
    """
    _install_extract_mocks(monkeypatch)
    _install_translate_mocks(monkeypatch)

    page.goto(f"{live_server}/projects/ch1")
    page.locator(".guide-card").wait_for(state="visible", timeout=10000)

    # 勾选翻译后暂停，启动流水线
    page.check(
        '.stage-switch-row[data-stage="translate"] input[data-field="pause_after"]'
    )
    page.click("#start-btn")

    # 等待翻译暂停（review-layout 出现 + resume 按钮可见）
    page.locator("#review-layout").wait_for(state="visible", timeout=30000)
    page.locator("#resume-btn").wait_for(state="visible", timeout=10000)

    # 验证单块按钮可见（删除按钮作为代表）
    block_row = page.locator(".review-block-row").first
    expect(block_row).to_be_visible()
    del_btn = block_row.locator("button").filter(has_text="删除")
    expect(del_btn).to_be_visible()

    # 模拟 readonly 卡在 true 的陈旧状态：用户在翻译运行中刷新页面后，pollTimer
    # 未启动，无法观察到 running→paused 跳变，reviewLayout.readonly 停留在 true
    # （pollProgress 一次性查询 running 时 setReadonly(true)）。此即「刷新后按钮
    # 消失」的触发条件：refreshProject 不同步 readonly，render() 用陈旧
    # readonly=true 渲染导致单块按钮被隐藏。
    page.evaluate(
        "() => { if (window.reviewLayout) { window.reviewLayout.readonly = true; }"
        " window.lastReviewReadonly = true; }"
    )

    # 点击刷新按钮
    page.click("#refresh-btn")
    page.wait_for_timeout(1000)

    # 刷新后按钮仍应可见（refreshProject 应据 task_status=paused 同步 readonly=false）
    block_row = page.locator(".review-block-row").first
    del_btn = block_row.locator("button").filter(has_text="删除")
    expect(del_btn).to_be_visible(), "刷新后单块按钮不应消失"

