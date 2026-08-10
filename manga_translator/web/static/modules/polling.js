// 核心流水线控制（含 refreshProject ⇄ pollProgress 循环依赖，必须同模块）
// 依赖 utils.js（state/常量/工具）, error-modal.js, settings.js。
// 注意：settings.js 反向依赖本模块的 refreshProject / patchBlock，
// 因所有交叉调用均在函数体内，ESM live bindings 可安全处理此循环。
import { state, STEP_TARGETS, ACTION_STATE, STAGE_LABELS, STATUS_CN, showToast, formatError, escapeHtml } from './utils.js';
import { unlockAudio, playPauseBeep, showErrorModal } from './error-modal.js';
// settings.js 的 loadConfig / buildStageSwitchesFromUI / setStageSwitchesDisabled /
// bindBlockInputs / initBatchOperations / bindReembedButtons 由 settings.js 提供
import {
    loadConfig,
    buildStageSwitchesFromUI,
    setStageSwitchesDisabled,
    bindBlockInputs,
    initBatchOperations,
    bindReembedButtons,
} from './settings.js';

// 更新 Stepper 阶段指示器
export function updateStepper(stage, taskStatus) {
    const steps = document.querySelectorAll('.step');
    const stepMap = {
        'extracted': 'extract',
        'awaiting_extract_review': 'extract',
        'translating': 'translate',
        'translated': 'translate',
        'awaiting_review': 'review',
        'embedding': 'embed',
        'embedded': 'embed',
        'awaiting_embed_review': 'embed',
        // 以下 stage 无对应 active step：空 / 未处理 / 已取消 / 失败
        '': null,
        'untouched': null,
        'cancelled': null,
        'failed': null,
    };
    // 用 !== undefined 区分「显式映射为 null」与「未在表中」：
    // null 是合法值（表示无 active step），不能用 || 短路把它转成其他值
    const activeStep = stepMap[stage] !== undefined ? stepMap[stage] : null;

    // 空 stage / unknown / cancelled 时无 active step，所有步骤都未开始，
    // 应统一显示 pending（灰色），而非沿用 passed=true 误判为 done（绿色）
    if (activeStep === null) {
        steps.forEach(step => {
            step.classList.remove('done', 'active');
            step.classList.add('pending');
        });
        return;
    }

    // 正常流程：passed 标记已完成步骤，命中 activeStep 后切换为未完成
    let passed = true;
    steps.forEach(step => {
        const stepName = step.dataset.step;
        // 清除所有状态类，再依据当前阶段重新添加
        step.classList.remove('done', 'active', 'pending');
        if (stepName === activeStep) {
            step.classList.add('active');
            passed = false;
        } else if (passed) {
            step.classList.add('done');
        } else {
            // 未到达的步骤标记为 pending，呈现灰色细圈样式
            step.classList.add('pending');
        }
    });
}

// 初始化 Stepper 点击锚点跳转
export function initStepperNavigation() {
    document.querySelectorAll('.step').forEach(step => {
        if (step.dataset.bound === '1') return;
        step.dataset.bound = '1';
        step.addEventListener('click', () => {
            const target = STEP_TARGETS[step.dataset.step];
            if (!target) return;
            const el = document.querySelector(target);
            if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
        });
    });
}

export function setActionState(actionState) {
    const config = ACTION_STATE[actionState] || ACTION_STATE.idle;
    ['start', 'abort', 'approve', 'resume', 'refresh'].forEach(btnName => {
        const btn = document.getElementById(btnName + '-btn');
        if (!btn) return;
        const cfg = config[btnName];
        if (!cfg) return;
        if (cfg.hidden) {
            btn.setAttribute('hidden', '');
        } else {
            btn.removeAttribute('hidden');
        }
        if (cfg.text) btn.textContent = cfg.text;
        if (cfg.disabled !== undefined) btn.disabled = cfg.disabled;
    });
}

// 局部刷新项目数据（不重载页面）
export async function refreshProject() {
    if (!state.currentLeaf) return;
    try {
        const resp = await fetch(`/api/projects/${state.currentLeaf}`);
        const data = await resp.json();

        // V1.19.2：检测翻译中断回滚，toast 通知用户（B8）
        if (data && data.interrupted_at) {
            showToast('上次翻译中断，已自动回滚待翻译块', 'warning');
        }

        // V2.0.7：渲染阶段统计状态框（refreshProject 数据源含 stage_stats）
        if (data && data.stage_stats) {
            renderStageStats(data.stage_stats);
        }

        // v1.1.5 修复：同步全局 window.projectImages，供 ReviewLayout 在创建块 /
        // 批量 OCR / 批量翻译后重新引用最新数组，避免 selectedImage 指向旧引用
        if (data && data.images) {
            window.projectImages = data.images;
        }

        // V1.16.6 修复：首次提取完成后，页面服务端渲染时项目尚未提取（显示引导卡片），
        // #review-layout 不存在、window.reviewLayout 未初始化，无法动态创建 ReviewLayout。
        // 此时直接 reload 整页，让服务端用最新 project 重新渲染校正界面。
        if (data.images && data.images.length > 0
            && !document.getElementById('review-layout')) {
            location.reload();
            return;
        }

        // V1.16.6 修复：刷新 ReviewLayout（缩略图 + 大图 + 块表）。
        if (window.reviewLayout && data.images) {
            window.reviewLayout.images = data.images;
            const currentPath = window.reviewLayout.selectedImage
                ? window.reviewLayout.selectedImage.path : null;
            window.reviewLayout.selectedImage =
                data.images.find(i => i.path === currentPath) || data.images[0] || null;
            // V1.17：render() 前同步 readonly 状态
            const isRunning = data.task_status === 'running';
            window.lastReviewReadonly = isRunning;
            window.reviewLayout.setReadonly(isRunning);
            window.reviewLayout.render();
        }

        // 更新 stage badge（V1.16.4 Task 4：徽章中文显示）
        const badge = document.getElementById('stage-badge');
        badge.textContent = STAGE_LABELS[data.stage] || data.stage || '未处理';
        badge.className = 'badge badge-' + (data.stage || 'untouched');

        // V1.17.7：同步 currentStage，供 startPipeline 判断 force_rerun
        state.currentStage = data.stage;

        // 更新 Stepper（V1.16.4 Task 3：用真实 task_status 而非硬编码 idle）
        updateStepper(data.stage, data.task_status || 'idle');

        // V1.16.4 Task 3：根据真实 task_status 恢复按钮状态
        if (data.task_status === 'paused') {
            setActionState('resumable');
        } else if (data.task_status === 'running' && !state.eventSource) {
            // V1.17.11：SSE 替代 setInterval，页面加载时若任务在跑则订阅。
            // 不在此处调 pollProgress——refreshProject 已是数据源，SSE 后续推送接管。
            setActionState('running');
            subscribeProjectEvents(state.currentLeaf);
        } else if (data.task_status === 'failed') {
            setActionState('failed');
        } else if (data.task_status === 'done') {
            setActionState('done');
        } else {
            setActionState('idle');
        }

        // 更新块表
        const tbody = document.getElementById('blocks-tbody');
        if (tbody && data.images) {
            // 保存当前焦点信息以便恢复
            const activeEl = document.activeElement;
            const focusInfo = (activeEl && activeEl.tagName === 'TEXTAREA' && activeEl.dataset.blockId)
                ? {
                    blockId: activeEl.dataset.blockId,
                    field: activeEl.dataset.field,
                    selectionStart: activeEl.selectionStart,
                    selectionEnd: activeEl.selectionEnd,
                    scrollTop: activeEl.scrollTop,
                }
                : null;

            tbody.innerHTML = '';
            data.images.forEach(img => {
                (img.blocks || []).forEach(b => {
                    const tr = document.createElement('tr');
                    tr.dataset.blockId = b.id;
                    tr.dataset.imagePath = img.path;
                    tr.innerHTML = `
                        <td><input type="checkbox" class="block-checkbox" data-block-id="${b.id}"></td>
                        <td><img class="block-thumb" src="/api/projects/${state.currentLeaf}/images/${img.path}/preview?show_bbox=false"
                             alt="缩略图" loading="lazy"
                             onclick="window.reviewLayout &amp;&amp; reviewLayout.setSelectedBlock('${b.id}')"></td>
                        <td class="block-id-cell">${b.id}</td>
                        <td class="block-image-cell">${img.path}</td>
                        <td><textarea class="block-textarea" data-field="text" data-leaf="${state.currentLeaf}" data-block-id="${b.id}" rows="2">${escapeHtml(b.text)}</textarea></td>
                        <td><textarea class="block-textarea" data-field="translation" data-leaf="${state.currentLeaf}" data-block-id="${b.id}" rows="2">${escapeHtml(b.translation || '')}</textarea></td>
                        <td><span class="badge badge-${b.status}">${STATUS_CN[b.status] || b.status}</span>${b.ocr_fallback ? '<span class="fallback-badge" title="VL/PaddleOCR 识别为空，已退回 manga-ocr 识别">退回至manga ocr识别</span>' : ''}${b.review_flag ? `<span class="badge badge-review-flag">${escapeHtml(b.review_flag)}</span>` : ''}
                            <span class="save-status" data-block-id="${b.id}"></span></td>
                    `;
                    tbody.appendChild(tr);
                });
            });
            bindBlockInputs();
            initBatchOperations();

            // 恢复焦点
            if (focusInfo) {
                const newEl = tbody.querySelector(
                    `textarea[data-block-id="${focusInfo.blockId}"][data-field="${focusInfo.field}"]`
                );
                if (newEl) {
                    newEl.focus();
                    try {
                        newEl.setSelectionRange(focusInfo.selectionStart, focusInfo.selectionEnd);
                        newEl.scrollTop = focusInfo.scrollTop;
                    } catch (e) {
                        // setSelectionRange 在某些浏览器对 textarea 可能失败，忽略
                    }
                }
            }
        }

        // 更新图片网格
        const imageGrid = document.querySelector('.image-grid');
        if (imageGrid && data.images) {
            imageGrid.innerHTML = '';
            data.images.forEach(img => {
                const card = document.createElement('div');
                card.className = 'image-card';
                card.innerHTML = `
                    <img src="/api/projects/${state.currentLeaf}/images/${img.path}/preview?show_bbox=false"
                         alt="${img.path}" loading="lazy"
                         >
                    <p>${img.path} (${img.width}x${img.height}, ${(img.blocks || []).length} 块)</p>
                    <button class="ghost-button reembed-btn" data-leaf="${state.currentLeaf}" data-img="${img.path}" style="font-size:11px;padding:2px 8px;">重新嵌字此图</button>
                `;
                imageGrid.appendChild(card);
            });
            // 绑定重新嵌字按钮
            bindReembedButtons();
        }

        // 更新错误区
        const errorsDiv = document.querySelector('.errors');
        if (data.errors && data.errors.length > 0) {
            if (!errorsDiv) {
                const div = document.createElement('div');
                div.className = 'errors';
                document.getElementById('action-area').after(div);
            }
            const errEl = document.querySelector('.errors');
            errEl.innerHTML = '<h3>错误 (' + data.errors.length + ')</h3><ul>' +
                data.errors.map(e => `<li>${e}</li>`).join('') + '</ul>';
        } else if (errorsDiv) {
            errorsDiv.remove();
        }
    } catch (err) {
        console.error('刷新项目失败:', err);
    }
}

// 启动流水线
export async function startPipeline() {
    const btn = document.getElementById('start-btn');
    state.currentLeaf = btn.dataset.leaf;
    // V1.16.8：在用户点击手势同步上下文中解锁 AudioContext，
    // 让后续 pollProgress 异步回调中的 playPauseBeep 能正常发声。
    unlockAudio();
    setActionState('running');

    let config;
    try {
        config = await loadConfig();
    } catch (err) {
        setActionState('idle');
        showToast('加载配置失败：' + err.message, 'error');
        return;
    }

    // V1.1 Task 20：从 UI 读取阶段开关状态（localStorage 已在初始化时恢复到 UI）
    // V1.17.7：工作流完成后点「重新开始」时传 force_rerun，后端对勾选启用的阶段
    // 强制重做（传 force=True 给 translate/embed），而非因 stage=embedded 跳过。
    // 判断依据：project.stage 为终态（embedded/failed/cancelled）。
    // 不依赖 task_status，因为任务完成后 task 记录可能已清理，/progress 返回 idle。
    const terminalStages = ['embedded', 'failed', 'cancelled'];
    const forceRerun = terminalStages.includes(state.currentStage);
    const payload = {
        ...config,
        stage_switches: buildStageSwitchesFromUI(),
        pause_after: {},  // 已合并到 stage_switches.pause_after，留空 dict 兼容
        force_rerun: forceRerun,
    };

    fetch(`/api/projects/${state.currentLeaf}/start`, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
    })
    .then(resp => {
        if (resp.status === 409) {
            resp.json().then(data => {
                alert('启动失败：' + formatError(data.detail) || '任务正在运行');
                btn.disabled = false;
                btn.textContent = '开始';
            });
            return null;
        }
        if (!resp.ok) {
            resp.json().then(data => {
                alert('启动失败：' + formatError(data.detail) || `HTTP ${resp.status}`);
                btn.disabled = false;
                btn.textContent = '开始';
            });
            return null;
        }
        return resp.json();
    })
    .then(data => {
        if (data === null) return;
        // 显示进度区
        document.getElementById('progress-area').style.display = 'block';
        // V1.17.11：SSE 替代 setInterval，建立订阅接收后续状态变化；
        // pollProgress 一次性查询补刷初始进度（SSE 建连空窗期数据）。
        subscribeProjectEvents(state.currentLeaf);
        pollProgress();
    })
    .catch(err => {
        console.error('启动失败:', err);
        setActionState('idle');
        showToast('启动失败', 'error');
    });
}

// V1.17.11：SSE 订阅，替代 setInterval(pollProgress, 2000)。
// EventSource 自动重连，重连后服务端先推一次快照补齐状态。
// leaf 路径不编码斜杠，与 pollProgress 直接拼 state.currentLeaf 一致。
export function subscribeProjectEvents(leaf) {
    if (state.eventSource) {
        state.eventSource.close();
    }
    const es = new EventSource(`/api/projects/${leaf}/events`);
    es.onmessage = (ev) => {
        try {
            const data = JSON.parse(ev.data);
            handleProgressData(data);
        } catch (err) {
            console.error('SSE 数据解析失败:', err);
        }
    };
    es.onerror = () => {
        // EventSource 自动重连，无需手动处理
    };
    state.eventSource = es;
    // 向后兼容：E2E 测试通过 state.pollTimer 判断是否在监听
    state.pollTimer = 'sse';
}

export function unsubscribeProjectEvents() {
    if (state.eventSource) {
        state.eventSource.close();
        state.eventSource = null;
    }
    state.pollTimer = null;
}

// 处理进度数据（从 pollProgress 抽取，供 SSE onmessage 与一次性查询复用）。
// running 态仅更新进度条与徽章，不调 refreshProject 避免高频重渲染；
// 跳变（paused/failed/done/cancelled）时调 refreshProject + 提示音。
function handleProgressData(data) {
    // 更新进度条与状态徽章
    const fill = document.getElementById('progress-fill');
    const text = document.getElementById('progress-text');
    const badge = document.getElementById('stage-badge');

    fill.style.width = (data.ratio * 100) + '%';
    text.textContent = data.message || `${data.stage || ''} ${data.current || 0}/${data.total || 0}`;
    badge.textContent = STAGE_LABELS[data.stage] || data.stage || '未处理';
    badge.className = 'badge badge-' + (data.stage || 'untouched');
    updateStepper(data.stage, data.task_status);

    // 根据状态分支处理
    if (data.task_status === 'running') {
        setActionState('running');
        // V1.1.2 Task 6：任务运行中禁用阶段开关，避免并发写入 project.json
        setStageSwitchesDisabled(true);
        // V1.17.11：SSE 替代 setInterval，仅在尚未建立时订阅（避免重复连接）
        if (!state.eventSource) {
            subscribeProjectEvents(state.currentLeaf);
        }
    } else if (data.task_status === 'paused') {
        // 校对暂停态展示「校正继续」按钮（resumable 状态），
        // 由 calibrateAndResume 读取真实 stage 后自动选择 resume/translate/embed 端点
        setActionState('resumable');
        // V1.16.8 修复：暂停时自动刷新 + 提示音。
        if (state.lastPollTaskStatus !== 'paused') {
            refreshProject();
            // V1.17.5 修复：外层已保证非 paused→paused 跳变（含 null→paused），
            // 不再要求 lastPollTaskStatus==='running'，确保所有暂停场景都响铃
            showToast('任务已暂停，可校对后点击「校正继续」', 'info');
            playPauseBeep();
        }
        // V1.17.11：暂停态保持 SSE 连接，用户点「校正继续」后实时推送后续状态变化
        if (!state.eventSource) {
            subscribeProjectEvents(state.currentLeaf);
        }
    } else if (data.task_status === 'failed') {
        unsubscribeProjectEvents();
        setActionState('failed');
        // V1.1.2 Task 6：任务结束恢复开关可用
        setStageSwitchesDisabled(false);
        // V1.17：弹出错误分类 modal（含建议操作），替代短暂 toast
        showErrorModal(data.error_detail);
        showToast('任务失败', 'error');
        // V1.1.2 Task 10：通知首页刷新项目列表（跨标签页通过 storage 事件感知）
        localStorage.setItem('projectListDirty', Date.now());
        refreshProject();
    } else if (data.task_status === 'done') {
        unsubscribeProjectEvents();
        fill.style.width = '100%';
        text.textContent = '嵌字完成';
        // V1.17.6：动态使用 data.stage 渲染徽章，与 refreshProject 保持一致，
        // 避免硬编码 'embedded' 导致后端 stage 非 embedded 时仍显示绿色"已嵌字"
        badge.textContent = STAGE_LABELS[data.stage] || data.stage || '已嵌字';
        badge.className = 'badge badge-' + (data.stage || 'untouched');
        setActionState('done');
        // V1.1.2 Task 6：任务结束恢复开关可用
        setStageSwitchesDisabled(false);
        // V1.19.1：部分块失败时弹 warning 而非 success
        if (data.errors && data.errors.length > 0) {
            showToast('嵌字完成（' + data.errors[0] + '）', 'warning');
        } else {
            showToast('嵌字完成', 'success');
        }
        // V1.17.9：工作流完成时播放叮咚提示音（与暂停提示音同机制）
        playPauseBeep();
        // V1.1.2 Task 10：通知首页刷新项目列表（跨标签页通过 storage 事件感知）
        localStorage.setItem('projectListDirty', Date.now());
        refreshProject();
    } else if (data.task_status === 'cancelled') {
        unsubscribeProjectEvents();
        setActionState('cancelled');
        // V1.1.2 Task 6：任务结束恢复开关可用
        setStageSwitchesDisabled(false);
        // V1.1.2 Task 10：通知首页刷新项目列表（跨标签页通过 storage 事件感知）
        localStorage.setItem('projectListDirty', Date.now());
        refreshProject();
    }
    // V1.16.6：记录本次 task_status，供下次轮询检测跳变
    state.lastPollTaskStatus = data.task_status;
    // V1.17.7：同步 currentStage，供 startPipeline 判断 force_rerun
    state.currentStage = data.stage;
    // V2.0.7：渲染阶段统计状态框
    if (data.stage_stats) {
        renderStageStats(data.stage_stats);
    }
    // Task 11：任务运行中禁用画框/拖动/删除，非运行态恢复
    // 用 window.lastReviewReadonly 缓存上次状态，仅在变化时调用 setReadonly，
    // 避免每次 SSE 事件都重渲染 sidebar
    if (typeof window.reviewLayout !== 'undefined' && window.reviewLayout) {
        const isRunning = data.task_status === 'running';
        if (window.lastReviewReadonly !== isRunning) {
            window.lastReviewReadonly = isRunning;
            window.reviewLayout.setReadonly(isRunning);
        }
    }
    // idle 状态：忽略
}

// 一次性查询进度（页面加载/SSE 连接前补刷用）。
// V1.17.11：SSE 接管持续监听后，本函数仅用于初始状态获取与 visibilitychange 补刷。
export function pollProgress() {
    fetch(`/api/projects/${state.currentLeaf}/progress`)
        .then(resp => resp.json())
        .then(data => handleProgressData(data))
        .catch(err => console.error('查询进度失败:', err));
}

// 创建错误区（若不存在）
export function createErrorsDiv() {
    const div = document.createElement('div');
    div.className = 'errors';
    document.getElementById('action-area').after(div);
    return div;
}

// 中止流水线
export async function abortPipeline() {
    const btn = document.getElementById('abort-btn');
    btn.disabled = true;
    btn.textContent = '中止中...';

    try {
        const resp = await fetch(`/api/projects/${state.currentLeaf}/abort`, { method: 'POST' });
        if (!resp.ok) {
            const data = await resp.json();
            showToast('中止失败: ' + formatError(data.detail), 'error');
            btn.disabled = false;
            btn.textContent = '中止';
            return;
        }
        showToast('已发送中止信号', 'success');
    } catch (err) {
        console.error('中止失败:', err);
        btn.disabled = false;
        btn.textContent = '中止';
        showToast('中止失败', 'error');
    }
}

// 校对通过，开始嵌字
export async function approveReview() {
    const btn = document.getElementById('approve-btn');
    btn.style.display = 'none';
    document.getElementById('progress-text').textContent = '正在嵌字...';

    let config;
    try {
        config = await loadConfig();
    } catch (err) {
        btn.style.display = 'inline-block';
        showToast('加载配置失败：' + err.message, 'error');
        return;
    }

    fetch(`/api/projects/${state.currentLeaf}/approve`, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(config)
    })
    .then(resp => {
        if (resp.status === 409) {
            resp.json().then(data => {
                alert('校对通过失败：' + (formatError(data.detail) || '状态不允许'));
                btn.style.display = 'inline-block';
            });
            return;
        }
        if (!resp.ok) {
            resp.json().then(data => {
                alert('校对通过失败：' + (formatError(data.detail) || `HTTP ${resp.status}`));
                btn.style.display = 'inline-block';
            });
            return;
        }
        // V1.17.11：SSE 替代 setInterval，订阅后续嵌字进度
        if (!state.eventSource) {
            subscribeProjectEvents(state.currentLeaf);
            pollProgress();
        }
    })
    .catch(err => {
        console.error('校对通过失败:', err);
        btn.style.display = 'inline-block';
        showToast('校对通过失败', 'error');
    });
}

// 校正继续：解决用户在校对暂停态下不知道该点「通过校对」「翻译」还是「嵌字」的问题
// 先 GET /api/projects/{leaf} 读取真实 stage，再按 stage 自动调用对应端点：
//   awaiting_extract_review / awaiting_review / awaiting_embed_review → resume
//   extracted → translate；translated / approved → embed；embedded → 无需继续
export async function calibrateAndResume() {
    const btn = document.getElementById('resume-btn');
    if (!btn) return;
    state.currentLeaf = btn.dataset.leaf;
    if (!state.currentLeaf) return;
    // V1.16.8：在用户点击手势同步上下文中解锁 AudioContext，
    // 让后续 pollProgress 异步回调中的 playPauseBeep 能正常发声。
    unlockAudio();

    btn.disabled = true;
    btn.textContent = '校正中...';

    try {
        // 1. 读取真实 stage，避免依赖前端缓存的状态推断
        const resp = await fetch(`/api/projects/${encodeURIComponent(state.currentLeaf)}`);
        if (!resp.ok) {
            showToast('读取项目状态失败', 'error');
            return;
        }
        const data = await resp.json();
        const stage = data.stage || '';

        // 2. 根据 stage 决定下一步动作，避免用户记错端点
        let endpoint = null;
        let action = '';
        if (stage === 'awaiting_extract_review' || stage === 'awaiting_review' || stage === 'awaiting_embed_review') {
            endpoint = 'resume';
            action = '继续';
        } else if (stage === 'corrected') {
            // V2.3.1：校正后暂停，继续执行嵌字导出
            endpoint = 'embed';
            action = '嵌字';
        } else if (stage === 'extracted') {
            endpoint = 'translate';
            action = '翻译';
        } else if (stage === 'translated' || stage === 'approved') {
            endpoint = 'embed';
            action = '嵌字';
        } else if (stage === 'embedded') {
            showToast('流程已完成，无需继续', 'info');
            return;
        } else {
            // 空 / cancelled / failed / unknown：让用户改用「开始」按钮重新启动
            showToast('当前状态不支持校正继续，请点击「开始」重新启动', 'info');
            return;
        }

        // 3. 调用对应端点（带最小配置，与 startPipeline/approveReview 一致）
        const cfg = await loadConfig();
        const startResp = await fetch(`/api/projects/${encodeURIComponent(state.currentLeaf)}/${endpoint}`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(cfg),
        });

        if (startResp.status === 409) {
            const d = await startResp.json();
            showToast(`无法${action}: ${formatError(d.detail) || '状态冲突'}`, 'error');
            return;
        }
        if (!startResp.ok) {
            const d = await startResp.json().catch(() => ({}));
            showToast(`无法${action}: ${formatError(d.detail)}`, 'error');
            return;
        }

        showToast(`已触发${action}`, 'success');
        setActionState('running');
        // V1.17.11：SSE 替代 setInterval，校正继续后建立 SSE 接收后续状态变化
        if (!state.eventSource) {
            subscribeProjectEvents(state.currentLeaf);
        }
        pollProgress();
    } catch (err) {
        showToast('校正继续失败: ' + err.message, 'error');
    } finally {
        btn.disabled = false;
        btn.textContent = '校正继续';
    }
}

// 编辑块（返回 Promise 以便链式处理）
export function patchBlock(blockId, field, value) {
    const payload = {};
    payload[field] = value;

    return fetch(`/api/projects/${state.currentLeaf}/blocks/${blockId}`, {
        method: 'PATCH',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
    })
    .then(resp => {
        if (resp.ok) {
            return resp.json();
        } else {
            return resp.json().then(d => Promise.reject(new Error(formatError(d.detail) || '保存失败')));
        }
    })
    .catch(err => {
        console.error('保存失败:', err);
        throw err;
    });
}

// V2.0.7：渲染阶段统计状态框
// stage_stats 结构：{ extract: {...}, translate: {...}, correct: {...}, embed: {...} }
// 每个阶段的统计 dict 由后端 compute_*_stats 函数生成
export function renderStageStats(stageStats) {
    const panel = document.getElementById('stage-stats-panel');
    const content = document.getElementById('stage-stats-content');
    if (!panel || !content) return;

    // 无任何阶段统计时隐藏面板
    const stages = ['extract', 'translate', 'correct', 'embed'];
    const hasStats = stages.some(s => stageStats[s]);
    if (!hasStats) {
        panel.style.display = 'none';
        return;
    }
    panel.style.display = '';

    const lines = [];
    // 提取阶段
    if (stageStats.extract) {
        const s = stageStats.extract;
        const fallbackIds = (s.fallback_block_ids || []).map(shortenBlockId).join(',');
        const failedImgs = (s.failed_image_indices || []).join(',');
        // V2.1.7.4：回退的不算成功，success_images 为 0 时不显示"成功 0 张"
        let line = `提取：共 ${s.total_images} 张图片`;
        if (s.success_images > 0) {
            line += `，成功 ${s.success_images} 张`;
        }
        if (s.fallback_block_ids && s.fallback_block_ids.length > 0) {
            line += `，回退 ${s.fallback_block_ids.length} 张（${fallbackIds}）`;
        }
        if (s.failed_image_indices && s.failed_image_indices.length > 0) {
            line += `，失败 ${s.failed_image_indices.length} 张（${failedImgs}）`;
        }
        lines.push(line);
    }
    // 翻译阶段
    if (stageStats.translate) {
        const s = stageStats.translate;
        const failedIds = (s.failed_block_ids || []).map(shortenBlockId).join(',');
        let line = `翻译：共 ${s.total_blocks} 块，成功 ${s.success_blocks} 块`;
        if (s.failed_block_ids && s.failed_block_ids.length > 0) {
            line += `，失败 ${s.failed_block_ids.length} 块（${failedIds}）`;
        }
        lines.push(line);
    }
    // V2.1.9：自动校正阶段
    if (stageStats.correct) {
        const s = stageStats.correct;
        let line = `自动校正：共 ${s.corrected_count || 0} 块`;
        if (s.flagged_block_ids && s.flagged_block_ids.length > 0) {
            const flaggedIds = s.flagged_block_ids.map(shortenBlockId).join(',');
            line += `，标记 ${s.flagged_block_ids.length} 块（${flaggedIds}）`;
        } else {
            line += '，无标记';
        }
        lines.push(line);
    }
    // 嵌字阶段（V2.3.9：新增「含色块」声明，块编号用 shortenBlockId 保留原始格式）
    if (stageStats.embed) {
        const s = stageStats.embed;
        const colorBlockIds = (s.color_block_ids || []).map(shortenBlockId).join('、');
        const failedImgs = (s.failed_image_indices || []).join(',');
        let line = `嵌字并导出：共 ${s.total_images} 张，成功 ${s.success_images} 张`;
        if (colorBlockIds) {
            line += `，${colorBlockIds} 含色块`;
        }
        if (s.failed_image_indices && s.failed_image_indices.length > 0) {
            line += `，失败 ${s.failed_image_indices.length} 张（${failedImgs}）`;
        }
        lines.push(line);
    }
    content.innerHTML = lines.map(l => `<p class="stage-stats-line">${l}</p>`).join('');
}

// V2.0.7：block_id 简写：blk_002_004 → 002_004
// V2.3.9：保留原始格式（不去前导零），使状态栏所有块编号一致
function shortenBlockId(blockId) {
    if (!blockId || !blockId.startsWith('blk_')) return blockId;
    return blockId.slice(4);
}
