// 基础设施模块：共享可变状态 + 常量 + 纯工具函数
// 所有模块通过 import { state, STEP_TARGETS, formatError, ... } from './utils.js' 访问。
// 原 app.js 顶层 let 变量集中到 state 对象，const 常量与工具函数用命名导出。

// ====================================================================
// === 共享可变状态与常量 ===
// ====================================================================

// 可变状态对象：所有原 let 变量集中于此，通过 state.xxx 访问
export const state = {
    pollTimer: null,                // 轮询定时器（V1.17.11 后仅保留向后兼容，实际由 eventSource 接管）
    eventSource: null,              // V1.17.11：SSE 连接，替代 pollTimer 实时推送任务状态
    homePagePollTimer: null,        // V1.1.2 Task 10：首页轻量轮询定时器
    homePageEventsBound: false,     // V1.1.2 Task 10：initHomePageTree 事件去重标记
    currentLeaf: null,              // 当前项目叶节点
    currentImagePath: null,         // V1.1 Task 21/23：当前打开的图片路径
    lastPollTaskStatus: null,       // V1.16.6：记录上次轮询的 task_status
    currentStage: null,             // V1.17.7：当前 project.stage，用于判断 force_rerun
    _pauseBeepAudioCtx: null,       // V1.16.8：暂停提示音 AudioContext
    // V1.19.0：BboxEditor 已删除
    ocrReview: null,                // OCR 校对实例
    compareSlider: null,            // 嵌字前后对比滑块
    dbCurrentPath: null,            // 目录浏览器当前路径
    _pendingDeleteRootPath: null,   // 待删除根目录路径
    projectTree: null,              // 首页项目树实例
    currentBatchId: null,           // 当前批量任务 ID
    batchPollTimer: null,           // 批量轮询定时器（V1.17.11 后保留向后兼容，实际由 batchEventSource 接管）
    batchEventSource: null,         // V1.17.11：批量 SSE 连接
    cachedPipelineConfig: null,     // 缓存的 PipelineConfig
    embedAdjuster: null,            // 嵌字调整器实例
};

// Stepper 步骤到页面锚点的映射（点击步骤滚动到对应区域）
export const STEP_TARGETS = {
    extract: '#action-area',
    translate: '#action-area',
    review: '#section-blocks',
    embed: '#section-images',
};

// 文字块状态英文 → 中文映射，渲染状态徽章时统一通过本表转中文显示
// 未知状态回退为原始 status 字符串，避免前端渲染空白
export const STATUS_CN = {
    'extracted': '已提取',
    'translated': '已翻译',
    'reviewed': '已校对',
    'failed': '失败',
    'embedded': '已嵌字',
    'approved': '已通过',
    'pending': '待处理',
};

// 按钮状态机
export const ACTION_STATE = {
    idle:      { start: {text: '开始', disabled: false, hidden: false},
                 abort: {hidden: true}, approve: {hidden: true},
                 resume: {hidden: true},
                 refresh: {hidden: false} },
    running:   { start: {text: '运行中...', disabled: true, hidden: false},
                 abort: {hidden: false}, approve: {hidden: true},
                 resume: {hidden: true},
                 refresh: {hidden: false} },
    paused:    { start: {text: '重新开始', disabled: false, hidden: false},
                 abort: {hidden: false}, approve: {hidden: false, text: '通过校对，继续下一阶段'},
                 resume: {hidden: false, text: '校正继续'},
                 refresh: {hidden: false} },
    // resumable：校对暂停态用「校正继续」替代「通过校对」按钮，
    // spec：resumable 状态下 start-btn 必须隐藏，仅显示 resume-btn
    resumable: { start: {text: '重新开始', disabled: false, hidden: true},
                 abort: {hidden: true}, approve: {hidden: true},
                 resume: {hidden: false, text: '校正继续'},
                 refresh: {hidden: false} },
    done:      { start: {text: '重新开始', disabled: false, hidden: false},
                 abort: {hidden: true}, approve: {hidden: true},
                 resume: {hidden: true},
                 refresh: {hidden: false} },
    failed:    { start: {text: '重试', disabled: false, hidden: false},
                 abort: {hidden: true}, approve: {hidden: true},
                 resume: {hidden: true},
                 refresh: {hidden: false} },
    cancelled: { start: {text: '重新开始', disabled: false, hidden: false},
                 abort: {hidden: true}, approve: {hidden: true},
                 resume: {hidden: true},
                 refresh: {hidden: false} },
};

// 后端 stage → 中文标签映射，叶子节点显示状态 badge 时使用
export const STAGE_LABELS = {
    '': '未处理',
    'extracted': '已提取',
    'translated': '已翻译',
    'corrected': '已校正',  // V2.1.9：AI 校正完成
    'awaiting_review': '待校对',
    'approved': '已校对',
    'embedded': '已嵌字',
    'awaiting_extract_review': '待提取校对',
    'awaiting_embed_review': '待嵌字校对',
    'reviewed': '已校正',
    'failed': '失败',
    'cancelled': '已取消',
    'running': '运行中',
    'paused': '已暂停',
    'idle': '空闲',
};

// localStorage key：目录树折叠状态（true=折叠），值为 {path: bool}
export const PT_COLLAPSED_KEY = 'pt_collapsed';

// V1.17.5: 合并 embed+export 为单一阶段，批量阶段由 4 项减为 3 项
// V2.1.9: 增加 correct 阶段（翻译后、嵌字前）
export const BATCH_STAGES = ['extract', 'translate', 'correct', 'embed'];

// localStorage key：批量阶段勾选状态（首页 3 个 .batch-stage-checkbox 的 enabled）
export const BATCH_STAGE_SWITCHES_KEY = 'batchStageSwitches';

// V1.17.5: 合并 embed+export 为单一阶段，流水线阶段由 4 项减为 3 项
// V2.1.9: 增加 correct 阶段（翻译后、嵌字前）
export const PROJECT_STAGES = ['extract', 'translate', 'correct', 'embed'];

// localStorage key：阶段开关状态（全局，不按项目区分）
export const STAGE_SWITCHES_KEY = 'stageSwitches';

// ====================================================================
// === 纯工具函数（无状态依赖） ===
// ====================================================================

// 格式化后端错误 detail（FastAPI 422 的 detail 是数组，需要展开为可读字符串）
export function formatError(detail) {
    if (detail === undefined || detail === null) return '';
    if (typeof detail === 'string') return detail;
    // FastAPI 校验错误：[{loc, msg, type}, ...]
    if (Array.isArray(detail)) {
        return detail.map(e => {
            const loc = (e.loc || []).join('.');
            return `${loc}: ${e.msg || ''}`;
        }).join('; ');
    }
    // 其他对象：尝试序列化
    try { return JSON.stringify(detail); } catch (_) { return String(detail); }
}

export function escapeHtml(str) {
    const div = document.createElement('div');
    div.textContent = str;
    return div.innerHTML;
}

// V1.1.2 Task 11：通用 modal 背景点击关闭绑定
// 为什么需要：点击外侧背景关闭 modal 是常见 UX 习惯，与 ESC 键互补，降低用户操作成本。
// 判断 e.target === modal 自身（背景层）时才调用 closeFn；
// 用 dataset.backdropBound 防止重复绑定。
export function bindModalBackdropClick(modalId, closeFn) {
    const modal = document.getElementById(modalId);
    if (!modal) return;
    if (modal.dataset.backdropBound === '1') return;
    modal.dataset.backdropBound = '1';
    modal.addEventListener('click', (e) => {
        if (e.target === modal) {
            closeFn();
        }
    });
}

// debounce 工具函数
export function debounce(fn, delay) {
    let timer = null;
    return function(...args) {
        clearTimeout(timer);
        timer = setTimeout(() => fn.apply(this, args), delay);
    };
}

// 更新保存状态指示器
export function setSaveStatus(blockId, status) {
    const el = document.querySelector(`.save-status[data-block-id="${blockId}"]`);
    if (!el) return;
    el.className = 'save-status save-status-' + status;
}

// toast 提示
export function showToast(message, type) {
    // 移除现有 toast
    const existing = document.querySelector('.toast');
    if (existing) existing.remove();

    const toast = document.createElement('div');
    toast.className = 'toast toast-' + type;
    toast.textContent = message;
    document.body.appendChild(toast);

    // 2 秒后消失
    setTimeout(() => {
        toast.style.opacity = '0';
        setTimeout(() => toast.remove(), 300);
    }, 2000);
}
