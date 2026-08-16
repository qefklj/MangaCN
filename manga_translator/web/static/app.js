// app.js — ESM 入口模块
// 原 4705 行单体已拆分为 modules/ 下 8 个模块，本文件仅负责：
// 1. 导入各模块符号
// 2. DOMContentLoaded 事件绑定（页面初始化）
// 3. window 导出（供 HTML inline onclick / E2E 测试访问）
// 4. window.pollTimer getter/setter 同步 state.pollTimer（E2E 兼容）

import { state, formatError, showToast, bindModalBackdropClick } from './modules/utils.js';
import { closeErrorModal, playPauseBeep } from './modules/error-modal.js';
import {
    startPipeline,
    approveReview,
    calibrateAndResume,
    abortPipeline,
    refreshProject,
    pollProgress,
    initStepperNavigation,
    subscribeProjectEvents,
    unsubscribeProjectEvents,
} from './modules/polling.js';
import {
    loadSettings,
    saveSettings,
    testOllama,
    testFont,
    bindBlockInputs,
    initBatchOperations,
    bindReembedButtons,
    initStageSwitchesPanel,
    bindReextractButtons,
    initReferenceProjectPanel,
    exportConfig,
    importConfig,
    initPresetTabs,
    resetPresetDefaults,
} from './modules/settings.js';
import { initHomePageTree } from './modules/project-tree.js';
import {
    openBboxModal,
    closeBboxModal,
    openLogsModal,
    closeLogsModal,
    openOcrReview,
    closeOcrReview,
    deleteProject,
    openCompareModal,
    closeCompareModal,
    reembedImage,
    openDirectoryBrowser,
    closeDirectoryBrowser,
    navigateToRoots,
    navigateFs,
    gotoPath,
    navigateToParent,
    confirmSelectRoot,
    openRootsManager,
    closeRootsManager,
    loadRoots,
    activateRoot,
    deleteRoot,
    addRootFromBrowser,
    confirmDeleteRoot,
    openDeleteRootModal,
    closeDeleteRootModal,
    executeDeleteRoot,
    initEmbedAdjustMode,
} from './modules/modals.js';
import { ReviewLayout } from './modules/review-layout.js';

// E2E 兼容：window.pollTimer 同步 state.pollTimer
// 原 app.js 顶层 let pollTimer 在 classic script 中非 window 属性，
// ESM 模块作用域后 page.evaluate("pollTimer = null") 会 ReferenceError，
// 故改 E2E 用 window.pollTimer = null，此处用 getter/setter 代理到 state。
Object.defineProperty(window, 'pollTimer', {
    get() { return state.pollTimer; },
    set(v) { state.pollTimer = v; },
    configurable: true,
});

// window 导出：供 HTML inline onclick / E2E 测试访问
window.openBboxModal = openBboxModal;

window.closeBboxModal = closeBboxModal;
window.openDirectoryBrowser = openDirectoryBrowser;
window.closeDirectoryBrowser = closeDirectoryBrowser;
window.navigateFs = navigateFs;
window.navigateToRoots = navigateToRoots;
window.navigateToParent = navigateToParent;
window.confirmSelectRoot = confirmSelectRoot;
window.gotoPath = gotoPath;
window.loadSettings = loadSettings;
window.saveSettings = saveSettings;
window.testOllama = testOllama;
window.testFont = testFont;
window.abortPipeline = abortPipeline;
window.refreshProject = refreshProject;
window.openOcrReview = openOcrReview;
window.closeOcrReview = closeOcrReview;
window.openCompareModal = openCompareModal;
window.closeCompareModal = closeCompareModal;
window.reembedImage = reembedImage;
window.calibrateAndResume = calibrateAndResume;
window.openRootsManager = openRootsManager;
window.closeRootsManager = closeRootsManager;
window.loadRoots = loadRoots;
window.activateRoot = activateRoot;
window.deleteRoot = deleteRoot;
window.addRootFromBrowser = addRootFromBrowser;
window.confirmDeleteRoot = confirmDeleteRoot;
window.openDeleteRootModal = openDeleteRootModal;
window.closeDeleteRootModal = closeDeleteRootModal;
window.executeDeleteRoot = executeDeleteRoot;
window.playPauseBeep = playPauseBeep;
window.resetPresetDefaults = resetPresetDefaults;
window.initPresetTabs = initPresetTabs;
window.exportConfig = exportConfig;
window.importConfig = importConfig;

// 初始化绑定
document.addEventListener('DOMContentLoaded', () => {
    const startBtn = document.getElementById('start-btn');
    const approveBtn = document.getElementById('approve-btn');
    const abortBtn = document.getElementById('abort-btn');
    const refreshBtn = document.getElementById('refresh-btn');

    if (startBtn) {
        state.currentLeaf = startBtn.dataset.leaf;
        startBtn.addEventListener('click', startPipeline);
        // V1.17.7：从服务端渲染的 badge 初始化 currentStage，
        // 确保页面加载时点「重新开始」能正确判断 force_rerun
        const badge = document.getElementById('stage-badge');
        if (badge) {
            // badge class 格式：badge badge-<stage>，提取 <stage>
            const match = badge.className.match(/badge-(\S+)/);
            if (match) state.currentStage = match[1];
        }
    }
    if (approveBtn) {
        approveBtn.addEventListener('click', approveReview);
    }
    const resumeBtn = document.getElementById('resume-btn');
    if (resumeBtn) {
        resumeBtn.addEventListener('click', calibrateAndResume);
    }
    if (abortBtn) {
        abortBtn.addEventListener('click', abortPipeline);
    }
    if (refreshBtn) {
        refreshBtn.addEventListener('click', refreshProject);
    }

    // v1.1.4 优化 4：打开项目目录按钮，调用后端 POST /open-folder 端点
    // 让宿主 OS 文件管理器打开 leaf_path，方便用户查看原图与嵌字输出
    const openFolderBtn = document.getElementById('open-folder-btn');
    if (openFolderBtn) {
        openFolderBtn.addEventListener('click', async () => {
            const leaf = openFolderBtn.dataset.leaf;
            try {
                const resp = await fetch(`/api/projects/${leaf}/open-folder`, { method: 'POST' });
                if (!resp.ok) {
                    const d = await resp.json().catch(() => ({}));
                    throw new Error(formatError(d.detail) || `HTTP ${resp.status}`);
                }
                showToast('已打开项目目录', 'success');
            } catch (err) {
                showToast('打开目录失败: ' + err.message, 'error');
            }
        });
    }

    // V2.5.2：打开输出目录按钮，调用后端 POST /open-output-folder 端点
    // 打开按导出命名规则计算的目标目录，并置顶资源管理器窗口
    const openOutputFolderBtn = document.getElementById('open-output-folder-btn');
    if (openOutputFolderBtn) {
        openOutputFolderBtn.addEventListener('click', async () => {
            const leaf = openOutputFolderBtn.dataset.leaf;
            try {
                const resp = await fetch(`/api/projects/${leaf}/open-output-folder`, { method: 'POST' });
                if (!resp.ok) {
                    const d = await resp.json().catch(() => ({}));
                    throw new Error(formatError(d.detail) || `HTTP ${resp.status}`);
                }
                showToast('已打开输出目录', 'success');
            } catch (err) {
                showToast('打开输出目录失败: ' + err.message, 'error');
            }
        });
    }

    // 删除项目记录按钮：删除 .manga_translator/ 元数据目录，便于重新开始流程
    const deleteProjectBtn = document.getElementById('delete-project-btn');
    if (deleteProjectBtn) {
        deleteProjectBtn.addEventListener('click', deleteProject);
    }

    // OCR 校对模式按钮
    const ocrReviewBtn = document.getElementById('ocr-review-btn');
    if (ocrReviewBtn) {
        ocrReviewBtn.addEventListener('click', openOcrReview);
    }

    // OCR 校对模式内部按钮
    const ocrReviewClose = document.getElementById('ocr-review-close');
    const ocrReviewPrev = document.getElementById('ocr-review-prev');
    const ocrReviewNext = document.getElementById('ocr-review-next');
    const ocrReviewReocr = document.getElementById('ocr-review-reocr');
    const ocrReviewSave = document.getElementById('ocr-review-save');
    if (ocrReviewClose) ocrReviewClose.addEventListener('click', closeOcrReview);
    if (ocrReviewPrev) ocrReviewPrev.addEventListener('click', () => state.ocrReview && state.ocrReview.prev());
    if (ocrReviewNext) ocrReviewNext.addEventListener('click', () => state.ocrReview && state.ocrReview.next());
    if (ocrReviewReocr) ocrReviewReocr.addEventListener('click', () => state.ocrReview && state.ocrReview.reocr());
    if (ocrReviewSave) ocrReviewSave.addEventListener('click', () => state.ocrReview && state.ocrReview.saveCurrent());

    // 块编辑 blur 自动保存
    bindBlockInputs();

    // 批量操作
    initBatchOperations();

    // Stepper 点击锚点跳转
    initStepperNavigation();

    // 重新嵌字按钮
    bindReembedButtons();

    // 目录浏览器按钮（首页引导卡片 + 根目录管理 modal 的「添加新根目录」）
    // V1.1.2 Task 3：「切换目录」按钮改为打开根目录管理 modal，列表化切换/删除
    const selectRootBtn = document.getElementById('select-root-btn');
    if (selectRootBtn) selectRootBtn.addEventListener('click', openDirectoryBrowser);
    const changeRootBtnTop = document.getElementById('change-root-btn-top');
    if (changeRootBtnTop) changeRootBtnTop.addEventListener('click', openRootsManager);

    // 根目录管理 modal：关闭按钮 + 「添加新根目录」按钮
    const rootsManagerClose = document.getElementById('roots-manager-close');
    if (rootsManagerClose) rootsManagerClose.addEventListener('click', closeRootsManager);
    const addRootBtn = document.getElementById('add-root-btn');
    if (addRootBtn) addRootBtn.addEventListener('click', openDirectoryBrowser);

    // V1.1.2 修复 1：删除根目录确认 modal 按钮绑定
    // 三路关闭：取消按钮 / 顶部关闭按钮 / ESC / 点击外侧背景（背景关闭由 bindModalBackdropClick 绑定）
    // 确认按钮触发 executeDeleteRoot 读取复选框状态后调用 deleteRoot
    const deleteRootConfirm = document.getElementById('delete-root-confirm');
    if (deleteRootConfirm) deleteRootConfirm.addEventListener('click', executeDeleteRoot);
    const deleteRootCancel = document.getElementById('delete-root-cancel');
    if (deleteRootCancel) deleteRootCancel.addEventListener('click', closeDeleteRootModal);
    const deleteRootClose = document.getElementById('delete-root-close');
    if (deleteRootClose) deleteRootClose.addEventListener('click', closeDeleteRootModal);

    // 目录浏览器路径输入框：回车跳转 + 「跳转」按钮
    const dbPathInput = document.getElementById('db-path-input');
    if (dbPathInput) {
        dbPathInput.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') {
                e.preventDefault();
                gotoPath();
            }
        });
    }
    const dbGotoBtn = document.getElementById('db-goto-btn');
    if (dbGotoBtn) dbGotoBtn.addEventListener('click', gotoPath);

    // 设置页加载配置
    const settingsForm = document.getElementById('settings-form');
    if (settingsForm) loadSettings();

    // V1.1 Task 16/17/18/19：首页目录树 + 检索 + 批量工具栏初始化
    // 仅在首页（含 #project-tree 容器）生效，其他页面忽略
    initHomePageTree();

    // V1.1 Task 20/21/22/23：项目详情页新功能初始化
    // 各 init 函数内部用元素存在性守卫，首页/设置页不会触发
    initStageSwitchesPanel();
    bindReextractButtons();
    initEmbedAdjustMode();
    // V1.16：无字版项目嵌字面板初始化
    initReferenceProjectPanel();

    // V1.1.3 Task 6：ReviewLayout 初始化（仅详情页含 #review-layout 时）
    // project.html 通过 Jinja2 注入 window.projectImages；currentLeaf 由 start-btn.dataset.leaf
    // 在上文已设置。reviewLayout 实例挂到 window 供 pollProgress / Task 7+ 访问。
    const reviewLayoutContainer = document.getElementById('review-layout');
    if (reviewLayoutContainer && typeof window.projectImages !== 'undefined') {
        try {
            const reviewLayout = new ReviewLayout(state.currentLeaf, window.projectImages, reviewLayoutContainer);
            reviewLayout.render();
            window.reviewLayout = reviewLayout;
        } catch (err) {
            // canvas 元素缺失或 getContext 失败时不阻塞页面其余初始化
            console.error('ReviewLayout 初始化失败:', err);
        }
    }

    // V1.16.6 修复：页面加载后立即查询一次任务状态，正确显示按钮（如暂停态显示「校正继续」）。
    // 此前 DOMContentLoaded 不调用 pollProgress，导致 reload 后 resume 按钮不显示、
    // 用户无法继续流程。pollProgress 是一次性查询（不启动 setInterval），安全无副作用：
    // idle/done/failed/cancelled 只设按钮状态，paused 额外触发一次 refreshProject（有
    // lastPollTaskStatus 守卫，review-layout 已存在时不会 reload）。
    if (state.currentLeaf) {
        pollProgress();
    }

    // V1.16.8 修复 + V1.17.11 SSE 改造：
    // - 页面隐藏时关闭 SSE 连接（HTTP/1.1 单域 6 连接限制，节省资源）
    // - 页面恢复可见时：
    //   a) paused 态主动 refreshProject + 提示音（用户离开期间任务可能刚暂停）
    //   b) 重新订阅 SSE，重连后服务端先推一次快照补齐离线期间变化
    // 用 dataset 防止 DOMContentLoaded 多次触发时重复绑定。
    // 注意：Document 对象没有 dataset 属性，必须用 documentElement（<html>）。
    if (!document.documentElement.dataset.v1_16_8_visibility_bound) {
        document.documentElement.dataset.v1_16_8_visibility_bound = '1';
        document.addEventListener('visibilitychange', () => {
            if (!state.currentLeaf) return;
            if (document.visibilityState === 'hidden') {
                // V1.17.11：隐藏时关闭 SSE，重连后由服务端快照补齐
                unsubscribeProjectEvents();
            } else if (document.visibilityState === 'visible') {
                // V1.16.8：paused 态补刷 + 提示音（运行态/终态由 SSE 快照覆盖）
                if (state.lastPollTaskStatus === 'paused') {
                    refreshProject();
                    playPauseBeep();
                }
                // V1.17.11：重新订阅 SSE 接收后续状态变化
                if (!state.eventSource) {
                    subscribeProjectEvents(state.currentLeaf);
                }
            }
        });
    }

    // ESC 关闭目录浏览器与 OCR 校对模式（V1.19.0：bbox-modal 已删除，closeBboxModal 为空操作）
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            closeBboxModal();
            closeDirectoryBrowser();
            closeOcrReview();
            // V1.1.2 修复 1：ESC 关闭删除根目录确认 modal
            closeDeleteRootModal();
            // v1.1.5：ESC 关闭日志弹窗
            closeLogsModal();
            // V1.19.1：ESC 关闭错误弹窗
            closeErrorModal();
        }
    });

    // V1.1.2 Task 11：点击外侧背景关闭 modal
    // 与 ESC 键互补，覆盖 5 个 modal：bbox / compare / ocr-review / directory-browser / roots-manager。
    bindModalBackdropClick('compare-modal', closeCompareModal);
    bindModalBackdropClick('ocr-review-modal', closeOcrReview);
    bindModalBackdropClick('directory-browser-modal', closeDirectoryBrowser);
    bindModalBackdropClick('roots-manager-modal', closeRootsManager);
    // V1.1.2 修复 1：删除根目录确认 modal 背景点击关闭
    bindModalBackdropClick('delete-root-modal', closeDeleteRootModal);
    // v1.1.5：日志弹窗背景点击关闭
    bindModalBackdropClick('logs-modal', closeLogsModal);

    // V1.17：错误提示 modal 背景点击关闭 + 关闭按钮绑定
    bindModalBackdropClick('error-modal', closeErrorModal);
    const errorModalClose = document.getElementById('error-modal-close');
    if (errorModalClose && !errorModalClose.dataset.bound) {
        errorModalClose.dataset.bound = '1';
        errorModalClose.addEventListener('click', closeErrorModal);
    }

    // v1.1.5：日志弹窗按钮绑定（用 dataset.bound 去重保护）
    const viewLogsBtn = document.getElementById('view-logs-btn');
    if (viewLogsBtn && !viewLogsBtn.dataset.bound) {
        viewLogsBtn.dataset.bound = '1';
        viewLogsBtn.addEventListener('click', openLogsModal);
    }
    const logsModalClose = document.getElementById('logs-modal-close');
    if (logsModalClose && !logsModalClose.dataset.bound) {
        logsModalClose.dataset.bound = '1';
        logsModalClose.addEventListener('click', closeLogsModal);
    }
});
