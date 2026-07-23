let pollTimer = null;
// V1.1.2 Task 10：首页轻量轮询定时器，仅当存在 running 项目时启动
let homePagePollTimer = null;
// V1.1.2 Task 10：initHomePageTree 事件去重标记，避免重复绑定 pageshow/storage/visibilitychange
let homePageEventsBound = false;
let currentLeaf = null;
// V1.1 Task 21/23：当前打开的图片路径，供 reextract / EmbedAdjuster 复用
let currentImagePath = null;
// V1.16.6：记录上次轮询的 task_status，用于检测 running→paused 跳变，
// 仅在进入暂停时刷新一次，避免暂停期间每 2s 重复刷新打断用户校对。
let lastPollTaskStatus = null;

// 格式化后端错误 detail（FastAPI 422 的 detail 是数组，需要展开为可读字符串）
function formatError(detail) {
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

// Stepper 步骤到页面锚点的映射（点击步骤滚动到对应区域）
const STEP_TARGETS = {
    extract: '#action-area',
    translate: '#action-area',
    review: '#section-blocks',
    embed: '#section-images',
};

// 文字块状态英文 → 中文映射，渲染状态徽章时统一通过本表转中文显示
// 未知状态回退为原始 status 字符串，避免前端渲染空白
const STATUS_CN = {
    'extracted': '已提取',
    'translated': '已翻译',
    'reviewed': '已校对',
    'failed': '失败',
    'embedded': '已嵌字',
    'approved': '已通过',
    'pending': '待处理',
};

// 更新 Stepper 阶段指示器
function updateStepper(stage, taskStatus) {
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
        // 以下 stage 无对应 active step：空 / 未处理 / 已取消
        '': null,
        'untouched': null,
        'cancelled': null,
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
function initStepperNavigation() {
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

// 按钮状态机
const ACTION_STATE = {
    idle:      { start: {text: '开始', disabled: false, hidden: false},
                 abort: {hidden: true}, approve: {hidden: true},
                 resume: {hidden: true},
                 refresh: {hidden: false} },
    running:   { start: {text: '运行中...', disabled: true, hidden: false},
                 abort: {hidden: false}, approve: {hidden: true},
                 resume: {hidden: true},
                 refresh: {hidden: false} },
    paused:    { start: {text: '重新开始', disabled: false, hidden: false},
                 abort: {hidden: true}, approve: {hidden: false, text: '通过校对，继续下一阶段'},
                 resume: {hidden: false, text: '校正继续'},
                 refresh: {hidden: false} },
    // resumable：校对暂停态用「校正继续」替代「通过校对」按钮，
    // 用户无需记住该点 approve 还是 translate，由 calibrateAndResume 读 stage 后自动选择端点
    // spec：resumable 状态下 start-btn 必须隐藏，仅显示 resume-btn，避免用户误点「重新开始」丢失校对进度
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

function setActionState(state) {
    const config = ACTION_STATE[state] || ACTION_STATE.idle;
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

function escapeHtml(str) {
    const div = document.createElement('div');
    div.textContent = str;
    return div.innerHTML;
}

// V1.1.2 Task 11：通用 modal 背景点击关闭绑定
// 为什么需要：点击外侧背景关闭 modal 是常见 UX 习惯，与 ESC 键互补，降低用户操作成本。
// 判断 e.target === modal 自身（背景层）时才调用 closeFn；
// 点击内层 content 或其子元素时 e.target 是被点击的具体元素，不触发关闭。
// 用 dataset.backdropBound 防止重复绑定（多次调用 DOMContentLoaded 或重复初始化时幂等）。
function bindModalBackdropClick(modalId, closeFn) {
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
function debounce(fn, delay) {
    let timer = null;
    return function(...args) {
        clearTimeout(timer);
        timer = setTimeout(() => fn.apply(this, args), delay);
    };
}

// 更新保存状态指示器
function setSaveStatus(blockId, status) {
    const el = document.querySelector(`.save-status[data-block-id="${blockId}"]`);
    if (!el) return;
    el.className = 'save-status save-status-' + status;
}

// 绑定 textarea 输入事件（debounce 自动保存）
function bindBlockInputs() {
    document.querySelectorAll('textarea[data-field][data-block-id]').forEach(textarea => {
        // 移除旧事件（防止重复绑定）
        const newTextarea = textarea.cloneNode(true);
        textarea.parentNode.replaceChild(newTextarea, textarea);

        // 真正的 debounce：input 事件触发，800ms 后保存；期间再次 input 重置计时
        let saveTimer = null;
        const triggerSave = () => {
            const blockId = newTextarea.dataset.blockId;
            const field = newTextarea.dataset.field;
            const value = newTextarea.value;
            setSaveStatus(blockId, 'saving');
            patchBlock(blockId, field, value).then(updated => {
                setSaveStatus(blockId, 'saved');
                // 2 秒后清除状态点
                setTimeout(() => setSaveStatus(blockId, ''), 2000);
                // 修改 translation 时后端会自动将 status 置为 reviewed，
                // 同步更新该行的状态 badge，让用户立刻看到「已校正」标记
                if (updated && updated.status && field === 'translation') {
                    const row = document.querySelector(`tr[data-block-id="${blockId}"]`);
                    if (row) {
                        const badge = row.querySelector('td:nth-child(7) .badge');
                        if (badge) {
                            badge.className = 'badge badge-' + updated.status;
                            badge.textContent = STATUS_CN[updated.status] || updated.status;
                        }
                    }
                }
            }).catch(() => {
                setSaveStatus(blockId, 'error');
            });
        };

        newTextarea.addEventListener('input', () => {
            setSaveStatus(newTextarea.dataset.blockId, 'saving');
            if (saveTimer) clearTimeout(saveTimer);
            saveTimer = setTimeout(triggerSave, 800);
        });

        // blur 时若有未保存的输入立即保存
        newTextarea.addEventListener('blur', () => {
            if (saveTimer) {
                clearTimeout(saveTimer);
                saveTimer = null;
                triggerSave();
            }
        });

        // Ctrl+S 强制保存
        newTextarea.addEventListener('keydown', (e) => {
            if (e.ctrlKey && e.key === 's') {
                e.preventDefault();
                if (saveTimer) {
                    clearTimeout(saveTimer);
                    saveTimer = null;
                }
                triggerSave();
            }
            // Tab 跳转到下一个 textarea
            if (e.key === 'Tab' && !e.shiftKey && !e.ctrlKey) {
                e.preventDefault();
                const allAreas = [...document.querySelectorAll('textarea[data-field][data-block-id]')];
                const idx = allAreas.indexOf(newTextarea);
                if (idx >= 0 && idx < allAreas.length - 1) {
                    allAreas[idx + 1].focus();
                    allAreas[idx + 1].select();
                }
            }
        });
    });
}

// 批量操作逻辑
function initBatchOperations() {
    const selectAll = document.getElementById('select-all-checkbox');
    const toolbar = document.getElementById('batch-toolbar');
    const batchCount = document.getElementById('batch-count');
    const markReviewed = document.getElementById('batch-mark-reviewed');
    const clearTranslation = document.getElementById('batch-clear-translation');
    const cancelBtn = document.getElementById('batch-cancel');

    if (!selectAll || !toolbar) return;

    function getChecked() {
        return [...document.querySelectorAll('.block-checkbox:checked')];
    }

    function updateToolbar() {
        const checked = getChecked();
        if (checked.length > 0) {
            toolbar.removeAttribute('hidden');
            batchCount.textContent = `已选 ${checked.length} 项`;
        } else {
            toolbar.setAttribute('hidden', '');
        }
    }

    selectAll.addEventListener('change', () => {
        document.querySelectorAll('.block-checkbox').forEach(cb => {
            cb.checked = selectAll.checked;
        });
        updateToolbar();
    });

    document.querySelectorAll('.block-checkbox').forEach(cb => {
        cb.addEventListener('change', updateToolbar);
    });

    cancelBtn.addEventListener('click', () => {
        document.querySelectorAll('.block-checkbox').forEach(cb => cb.checked = false);
        selectAll.checked = false;
        updateToolbar();
    });

    markReviewed.addEventListener('click', async () => {
        const ids = getChecked().map(cb => cb.dataset.blockId);
        if (ids.length === 0) return;
        try {
            const resp = await fetch(`/api/projects/${currentLeaf}/blocks`, {
                method: 'PATCH',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({ block_ids: ids, status: 'reviewed' })
            });
            if (resp.ok) {
                showToast(`已标记 ${ids.length} 项为已校对`, 'success');
                refreshProject();
            } else {
                const d = await resp.json();
                showToast('批量操作失败: ' + formatError(d.detail), 'error');
            }
        } catch (err) {
            showToast('批量操作失败', 'error');
        }
    });

    clearTranslation.addEventListener('click', async () => {
        const ids = getChecked().map(cb => cb.dataset.blockId);
        if (ids.length === 0) return;
        if (!confirm(`确定清空 ${ids.length} 项的译文？`)) return;
        try {
            const resp = await fetch(`/api/projects/${currentLeaf}/blocks`, {
                method: 'PATCH',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({ block_ids: ids, translation: '' })
            });
            if (resp.ok) {
                showToast(`已清空 ${ids.length} 项译文`, 'success');
                refreshProject();
            } else {
                const d = await resp.json();
                showToast('批量操作失败: ' + formatError(d.detail), 'error');
            }
        } catch (err) {
            showToast('批量操作失败', 'error');
        }
    });
}

// 局部刷新项目数据（不重载页面）
async function refreshProject() {
    if (!currentLeaf) return;
    try {
        const resp = await fetch(`/api/projects/${currentLeaf}`);
        const data = await resp.json();

        // v1.1.5 修复：同步全局 window.projectImages，供 ReviewLayout 在创建块 /
        // 批量 OCR / 批量翻译后重新引用最新数组，避免 selectedImage 指向旧引用
        if (data && data.images) {
            window.projectImages = data.images;
        }

        // V1.16.6 修复：首次提取完成后，页面服务端渲染时项目尚未提取（显示引导卡片），
        // #review-layout 不存在、window.reviewLayout 未初始化，无法动态创建 ReviewLayout
        // （依赖 Jinja 注入的模板与 projectImages）。此时直接 reload 整页，让服务端用最新
        // project 重新渲染校正界面。覆盖「提取后暂停/done/failed」等所有项目从无到有的场景。
        // 安全性：pollProgress 仅在状态跳变时调用 refreshProject（paused 有 lastPollTaskStatus
        // 守卫，done/failed/cancelled 会 clearInterval），running 分支不调用，故不会 reload 循环。
        if (data.images && data.images.length > 0
            && !document.getElementById('review-layout')) {
            location.reload();
            return;
        }

        // V1.16.6 修复：刷新 ReviewLayout（缩略图 + 大图 + 块表）。
        // 此前 refreshProject 只更新已不存在的 #blocks-tbody，window.reviewLayout 从未被刷新，
        // 导致刷新按钮无效、阶段完成后只有退出重进才能看到新块。
        // render() 内部已保留 selectedImage 与 currentPage，不会丢失当前选中图与分页。
        if (window.reviewLayout && data.images) {
            window.reviewLayout.images = data.images;
            const currentPath = window.reviewLayout.selectedImage
                ? window.reviewLayout.selectedImage.path : null;
            window.reviewLayout.selectedImage =
                data.images.find(i => i.path === currentPath) || data.images[0] || null;
            // V1.17：render() 前同步 readonly 状态，避免用陈旧 this.readonly 渲染
            // 导致单块按钮显隐与 task_status 不一致（翻译暂停后点刷新按钮按钮消失）。
            // 复用已获取的 data.task_status，无需二次请求 /progress；不走
            // lastReviewReadonly 缓存，保证每次刷新都按后端真实状态校正。
            // setReadonly 内部会 renderSidebar()，随后的 render() 再渲染一次；
            // 双重渲染开销可忽略（块行数通常很少），优先保证正确性。
            const isRunning = data.task_status === 'running';
            window.lastReviewReadonly = isRunning;
            window.reviewLayout.setReadonly(isRunning);
            window.reviewLayout.render();
        }

        // 更新 stage badge（V1.16.4 Task 4：徽章中文显示）
        const badge = document.getElementById('stage-badge');
        badge.textContent = STAGE_LABELS[data.stage] || data.stage || '未处理';
        badge.className = 'badge badge-' + (data.stage || 'untouched');

        // 更新 Stepper（V1.16.4 Task 3：用真实 task_status 而非硬编码 idle）
        updateStepper(data.stage, data.task_status || 'idle');

        // V1.16.4 Task 3：根据真实 task_status 恢复按钮状态
        // 页面加载或刷新后，按后端真实状态恢复 start/abort/resume 按钮可见性与文案
        if (data.task_status === 'paused') {
            setActionState('resumable');
        } else if (data.task_status === 'running' && !pollTimer) {
            // 任务运行中但前端尚未轮询（如刚打开页面），启动轮询
            setActionState('running');
            pollTimer = setInterval(pollProgress, 2000);
            pollProgress();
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
                        <td><img class="block-thumb" src="/api/projects/${currentLeaf}/images/${img.path}/preview?show_bbox=false"
                             alt="缩略图" loading="lazy"
                             onclick="openBboxEditor('${currentLeaf}', '${img.path}')"></td>
                        <td class="block-id-cell">${b.id}</td>
                        <td class="block-image-cell">${img.path}</td>
                        <td><textarea class="block-textarea" data-field="text" data-leaf="${currentLeaf}" data-block-id="${b.id}" rows="2">${escapeHtml(b.text)}</textarea></td>
                        <td><textarea class="block-textarea" data-field="translation" data-leaf="${currentLeaf}" data-block-id="${b.id}" rows="2">${escapeHtml(b.translation || '')}</textarea></td>
                        <td><span class="badge badge-${b.status}">${STATUS_CN[b.status] || b.status}</span>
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
                    <img src="/api/projects/${currentLeaf}/images/${img.path}/preview?show_bbox=false"
                         alt="${img.path}" loading="lazy"
                         onclick="openBboxEditor('${currentLeaf}', '${img.path}')">
                    <p>${img.path} (${img.width}x${img.height}, ${(img.blocks || []).length} 块)</p>
                    <button class="ghost-button reembed-btn" data-leaf="${currentLeaf}" data-img="${img.path}" style="font-size:11px;padding:2px 8px;">重新嵌字此图</button>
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
async function startPipeline() {
    const btn = document.getElementById('start-btn');
    currentLeaf = btn.dataset.leaf;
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
    const payload = {
        ...config,
        stage_switches: buildStageSwitchesFromUI(),
        pause_after: {},  // 已合并到 stage_switches.pause_after，留空 dict 兼容
    };

    fetch(`/api/projects/${currentLeaf}/start`, {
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
        // 启动 2 秒轮询
        pollTimer = setInterval(pollProgress, 2000);
        // 立即第一次轮询
        pollProgress();
    })
    .catch(err => {
        console.error('启动失败:', err);
        setActionState('idle');
        showToast('启动失败', 'error');
    });
}

// 轮询进度
function pollProgress() {
    fetch(`/api/projects/${currentLeaf}/progress`)
        .then(resp => resp.json())
        .then(data => {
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
            } else if (data.task_status === 'paused') {
                // 校对暂停态展示「校正继续」按钮（resumable 状态），
                // 由 calibrateAndResume 读取真实 stage 后自动选择 resume/translate/embed 端点
                setActionState('resumable');
                // V1.16.8 修复：暂停时自动刷新 + 提示音。
                // refreshProject 用 lastPollTaskStatus !== 'paused' 守卫，覆盖两种场景：
                //   1. running→paused 跳变（lastPollTaskStatus='running'）→ 刷新
                //   2. 页面加载/reload 后首次轮询发现 paused（lastPollTaskStatus=null）→ 刷新
                // 提示音与 toast 仅在 running→paused 跳变时触发（lastPollTaskStatus='running'），
                // 避免页面加载发现 paused 时重复播放（用户没经历运行过程，不需要提示）。
                // 用户离开页面期间任务暂停后回到页面，由 visibilitychange 监听兜底补刷。
                if (lastPollTaskStatus !== 'paused') {
                    refreshProject();
                    if (lastPollTaskStatus === 'running') {
                        showToast('任务已暂停，可校对后点击「校正继续」', 'info');
                        playPauseBeep();
                    }
                }
            } else if (data.task_status === 'failed') {
                clearInterval(pollTimer);
                pollTimer = null;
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
                clearInterval(pollTimer);
                pollTimer = null;
                fill.style.width = '100%';
                text.textContent = '嵌字完成';
                badge.textContent = STAGE_LABELS['embedded'] || '已嵌字';
                badge.className = 'badge badge-embedded';
                setActionState('done');
                // V1.1.2 Task 6：任务结束恢复开关可用
                setStageSwitchesDisabled(false);
                showToast('嵌字完成', 'success');
                // V1.1.2 Task 10：通知首页刷新项目列表（跨标签页通过 storage 事件感知）
                localStorage.setItem('projectListDirty', Date.now());
                refreshProject();
            } else if (data.task_status === 'cancelled') {
                clearInterval(pollTimer);
                pollTimer = null;
                setActionState('cancelled');
                // V1.1.2 Task 6：任务结束恢复开关可用
                setStageSwitchesDisabled(false);
                // V1.1.2 Task 10：通知首页刷新项目列表（跨标签页通过 storage 事件感知）
                localStorage.setItem('projectListDirty', Date.now());
                refreshProject();
            }
            // V1.16.6：记录本次 task_status，供下次轮询检测跳变
            lastPollTaskStatus = data.task_status;
            // Task 11：任务运行中禁用画框/拖动/删除，非运行态恢复
            // 用 window.lastReviewReadonly 缓存上次状态，仅在变化时调用 setReadonly，
            // 避免每 2 秒轮询都重渲染 sidebar
            if (typeof window.reviewLayout !== 'undefined' && window.reviewLayout) {
                const isRunning = data.task_status === 'running';
                if (window.lastReviewReadonly !== isRunning) {
                    window.lastReviewReadonly = isRunning;
                    window.reviewLayout.setReadonly(isRunning);
                }
            }
            // idle 状态：忽略
        })
        .catch(err => console.error('轮询失败:', err));
}

// 创建错误区（若不存在）
function createErrorsDiv() {
    const div = document.createElement('div');
    div.className = 'errors';
    document.getElementById('action-area').after(div);
    return div;
}

// 中止流水线
async function abortPipeline() {
    const btn = document.getElementById('abort-btn');
    btn.disabled = true;
    btn.textContent = '中止中...';

    try {
        const resp = await fetch(`/api/projects/${currentLeaf}/abort`, { method: 'POST' });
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
async function approveReview() {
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

    fetch(`/api/projects/${currentLeaf}/approve`, {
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
        // 继续/启动轮询观察嵌字进度
        if (!pollTimer) {
            pollTimer = setInterval(pollProgress, 2000);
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
async function calibrateAndResume() {
    const btn = document.getElementById('resume-btn');
    if (!btn) return;
    currentLeaf = btn.dataset.leaf;
    if (!currentLeaf) return;
    // V1.16.8：在用户点击手势同步上下文中解锁 AudioContext，
    // 让后续 pollProgress 异步回调中的 playPauseBeep 能正常发声。
    unlockAudio();

    btn.disabled = true;
    btn.textContent = '校正中...';

    try {
        // 1. 读取真实 stage，避免依赖前端缓存的状态推断
        const resp = await fetch(`/api/projects/${encodeURIComponent(currentLeaf)}`);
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
        const startResp = await fetch(`/api/projects/${encodeURIComponent(currentLeaf)}/${endpoint}`, {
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
        pollProgress();
    } catch (err) {
        showToast('校正继续失败: ' + err.message, 'error');
    } finally {
        btn.disabled = false;
        btn.textContent = '校正继续';
    }
}

// 编辑块（返回 Promise 以便链式处理）
function patchBlock(blockId, field, value) {
    const payload = {};
    payload[field] = value;

    return fetch(`/api/projects/${currentLeaf}/blocks/${blockId}`, {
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

// toast 提示
function showToast(message, type) {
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

// V1.17：错误分类与提示 modal
const ERROR_CLASSIFICATIONS = [
    {
        title: '上下文超限',
        keywords: ['context length', 'token limit', 'context window'],
        suggestion: '请降低设置中的「上下文数」，或减少单次翻译的图片数量。',
    },
    {
        title: '模型下载失败',
        keywords: ['download', 'hf', 'huggingface', 'connectionerror', 'resolve'],
        suggestion: '请检查网络连接，或手动下载模型到 .models/ 目录后重启服务。',
    },
    {
        title: 'Ollama 连接失败',
        keywords: ['connectionrefused', 'ollama', '11434', 'connection refused'],
        suggestion: '请确认 Ollama 服务已启动（命令：ollama serve）。',
    },
    {
        title: '翻译返回空内容',
        keywords: ['empty content', 'done_reason=length', 'empty response'],
        suggestion: '请尝试在模型设置中关闭 thinking 模式，或更换为非 thinking 模型。',
    },
    {
        title: '嵌字路径不存在',
        keywords: ['filenotfounderror', 'no such file', 'no such file or directory'],
        suggestion: '请检查导出目录配置，确保前后缀无多余空格。',
    },
];

function classifyError(errorDetail) {
    if (!errorDetail) return { title: '任务失败', suggestion: '请查看完整日志排查原因。' };
    const lower = errorDetail.toLowerCase();
    for (const cls of ERROR_CLASSIFICATIONS) {
        if (cls.keywords.some(kw => lower.includes(kw))) {
            return { title: cls.title, suggestion: cls.suggestion };
        }
    }
    return { title: '任务失败', suggestion: '请查看完整日志排查原因。' };
}

function showErrorModal(errorDetail) {
    const modal = document.getElementById('error-modal');
    if (!modal) return;
    const { title, suggestion } = classifyError(errorDetail);
    document.getElementById('error-modal-title').textContent = title;
    document.getElementById('error-modal-suggestion').textContent = suggestion;
    document.getElementById('error-modal-detail').textContent = errorDetail || '(无详情)';
    modal.style.display = 'flex';
}

function closeErrorModal() {
    const modal = document.getElementById('error-modal');
    if (modal) modal.style.display = 'none';
}

// V1.16.8：暂停提示音——播放「上下两个音节」(先高后低，类似"叮咚")。
// 使用 Web Audio API 现场合成，无需音频文件依赖。
// 浏览器自动播放策略：AudioContext 必须在用户手势（click/keydown）的同步上下文中
// 创建/resume 才能进入 running 状态。playPauseBeep 在 pollProgress 的 fetch 异步回调中
// 调用，已脱离用户手势上下文，此时 ctx.resume() 会被浏览器拒绝。
// 解决：unlockAudio() 在用户点击「开始」/「校正继续」按钮时同步调用，创建 ctx 并
// 播放一个 0 增益的极短 oscillator（解锁 gesture），让 ctx 进入 running 状态；
// 后续异步调用 playPauseBeep 时 ctx 已是 running，能正常发声。
let _pauseBeepAudioCtx = null;

function unlockAudio() {
    try {
        if (!_pauseBeepAudioCtx) {
            const Ctx = window.AudioContext || window.webkitAudioContext;
            if (!Ctx) return;
            _pauseBeepAudioCtx = new Ctx();
        }
        const ctx = _pauseBeepAudioCtx;
        if (ctx.state === 'suspended') {
            ctx.resume();
        }
        // 播放一个 0 增益的极短 oscillator 完成解锁手势（无声，仅触发 ctx 进入 running）
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        gain.gain.value = 0;
        osc.connect(gain).connect(ctx.destination);
        osc.start();
        osc.stop(ctx.currentTime + 0.01);
    } catch (err) {
        console.warn('解锁 AudioContext 失败:', err);
    }
}

function playPauseBeep() {
    try {
        if (!_pauseBeepAudioCtx) {
            // 兜底：若用户从未点过按钮（如直接打开已暂停项目），此处创建 ctx。
            // 此时 ctx 可能是 suspended 状态，提示音无法播放，但不会报错。
            const Ctx = window.AudioContext || window.webkitAudioContext;
            if (!Ctx) return;
            _pauseBeepAudioCtx = new Ctx();
        }
        const ctx = _pauseBeepAudioCtx;
        if (ctx.state === 'suspended') {
            // 异步上下文中 resume 可能被浏览器拒绝，尝试一次无妨
            ctx.resume();
        }
        // ctx 不是 running 时跳过播放（避免静默失败被误判为成功）
        if (ctx.state !== 'running') {
            console.warn('AudioContext 未处于 running 状态，提示音无法播放。请先点击页面按钮解锁。');
            return;
        }

        const now = ctx.currentTime;
        // 第一个音节（上/高）：880Hz，持续 150ms
        const osc1 = ctx.createOscillator();
        const gain1 = ctx.createGain();
        osc1.type = 'sine';
        osc1.frequency.value = 880;
        gain1.gain.setValueAtTime(0, now);
        gain1.gain.linearRampToValueAtTime(0.3, now + 0.01);   // 10ms 起音避免爆音
        gain1.gain.exponentialRampToValueAtTime(0.001, now + 0.15);
        osc1.connect(gain1).connect(ctx.destination);
        osc1.start(now);
        osc1.stop(now + 0.15);

        // 第二个音节（下/低）：660Hz，持续 250ms，间隔 50ms
        const start2 = now + 0.20;
        const osc2 = ctx.createOscillator();
        const gain2 = ctx.createGain();
        osc2.type = 'sine';
        osc2.frequency.value = 660;
        gain2.gain.setValueAtTime(0, start2);
        gain2.gain.linearRampToValueAtTime(0.3, start2 + 0.01);
        gain2.gain.exponentialRampToValueAtTime(0.001, start2 + 0.25);
        osc2.connect(gain2).connect(ctx.destination);
        osc2.start(start2);
        osc2.stop(start2 + 0.25);
    } catch (err) {
        console.warn('播放提示音失败:', err);
    }
}

// bbox modal 打开
function openBboxModal(leaf, imgPath) {
    openBboxEditor(leaf, imgPath);
}

// bbox modal 关闭
function closeBboxModal() {
    document.getElementById('bbox-modal').style.display = 'none';
}

// v1.1.5：日志弹窗打开——fetch /api/projects/{leaf}/logs 后填充 <pre> 并显示
// 改为页内弹窗避免跳转中断校对流程；失败时 toast 提示且不弹窗
function openLogsModal() {
    const modal = document.getElementById('logs-modal');
    const content = document.getElementById('logs-content');
    if (!modal || !content) return;
    // 先清空 + 显示加载态，避免用户看到上一次日志残留
    content.textContent = '加载中...';
    modal.style.display = 'flex';
    fetch(`/api/projects/${currentLeaf}/logs`)
        .then(resp => {
            if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
            return resp.json();
        })
        .then(data => {
            // lines 为字符串数组（每行含尾部换行），join 后保留原始换行结构
            const lines = Array.isArray(data.lines) ? data.lines : [];
            content.textContent = lines.length ? lines.join('') : '（暂无日志）';
        })
        .catch(err => {
            content.textContent = '';
            modal.style.display = 'none';
            showToast('加载日志失败: ' + err.message, 'error');
        });
}

// v1.1.5：日志弹窗关闭
function closeLogsModal() {
    const modal = document.getElementById('logs-modal');
    if (modal) modal.style.display = 'none';
}

// === bbox 可视化编辑器 ===
let bboxEditor = null;

function openBboxEditor(leaf, imgPath) {
    currentLeaf = leaf;
    currentImagePath = imgPath;
    fetch(`/api/projects/${leaf}`)
        .then(resp => resp.json())
        .then(data => {
            const imgData = data.images.find(i => i.path === imgPath);
            if (!imgData) {
                showToast('图片数据不存在', 'error');
                return;
            }
            bboxEditor = new BboxEditor(leaf, imgPath, imgData);
            bboxEditor.open();
        })
        .catch(err => {
            console.error('加载图片数据失败:', err);
            showToast('加载失败', 'error');
        });
}

class BboxEditor {
    constructor(leaf, imgPath, imgData) {
        this.leaf = leaf;
        this.imgPath = imgPath;
        this.imgData = imgData;
        this.canvas = document.getElementById('bbox-editor-canvas');
        this.ctx = this.canvas.getContext('2d');
        this.blocks = imgData.blocks || [];
        this.img = new Image();
        this.scale = 1;
        this.dragging = null;
        this.dragStart = null;
        this.originalBbox = null;
    }

    open() {
        const modal = document.getElementById('bbox-modal');
        modal.style.display = 'flex';
        this.img.onload = () => this._resizeAndDraw();
        this.img.src = `/api/projects/${this.leaf}/images/${this.imgPath}/preview?show_bbox=false`;
        this._bindEvents();
    }

    _resizeAndDraw() {
        const maxW = Math.min(window.innerWidth * 0.85, 1200);
        const maxH = window.innerHeight * 0.8;
        this.scale = Math.min(maxW / this.img.width, maxH / this.img.height, 1);
        this.canvas.width = this.img.width * this.scale;
        this.canvas.height = this.img.height * this.scale;
        this._draw();
    }

    _draw() {
        const ctx = this.ctx;
        ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
        ctx.drawImage(this.img, 0, 0, this.canvas.width, this.canvas.height);

        this.blocks.forEach(block => {
            const [x1, y1, x2, y2] = block.bbox;
            const sx1 = x1 * this.scale, sy1 = y1 * this.scale;
            const sx2 = x2 * this.scale, sy2 = y2 * this.scale;

            ctx.strokeStyle = '#ff0000';
            ctx.lineWidth = 2;
            ctx.strokeRect(sx1, sy1, sx2 - sx1, sy2 - sy1);

            // 4 角 + 4 边中点 共 8 个 handle
            const mx = (sx1 + sx2) / 2, my = (sy1 + sy2) / 2;
            const handles = [
                { x: sx1, y: sy1, cursor: 'nw-resize' },
                { x: sx2, y: sy1, cursor: 'ne-resize' },
                { x: sx1, y: sy2, cursor: 'sw-resize' },
                { x: sx2, y: sy2, cursor: 'se-resize' },
                { x: mx, y: sy1, cursor: 'n-resize' },
                { x: mx, y: sy2, cursor: 's-resize' },
                { x: sx1, y: my, cursor: 'w-resize' },
                { x: sx2, y: my, cursor: 'e-resize' },
            ];
            handles.forEach(h => {
                ctx.fillStyle = '#ff0000';
                ctx.fillRect(h.x - 4, h.y - 4, 8, 8);
            });

            ctx.fillStyle = '#ff0000';
            ctx.font = '12px monospace';
            const label = block.id.slice(-4);
            ctx.fillText(label, sx1 + 2, sy1 > 18 ? sy1 - 4 : sy1 + 14);
        });
    }

    _bindEvents() {
        this.canvas.onmousedown = (e) => this._onMouseDown(e);
        this.canvas.onmousemove = (e) => this._onMouseMove(e);
        this.canvas.onmouseup = (e) => this._onMouseUp(e);
        this.canvas.onmouseleave = (e) => this._onMouseUp(e);
    }

    _findHandle(mx, my) {
        const threshold = 8;
        for (const block of this.blocks) {
            const [x1, y1, x2, y2] = block.bbox;
            const sx1 = x1 * this.scale, sy1 = y1 * this.scale;
            const sx2 = x2 * this.scale, sy2 = y2 * this.scale;
            const cx = (sx1 + sx2) / 2, cy = (sy1 + sy2) / 2;

            // 优先匹配 4 角，再匹配 4 边中点（角更精确，先判定避免与边重叠时误触）
            const handles = [
                { name: 'tl', hx: sx1, hy: sy1 },
                { name: 'tr', hx: sx2, hy: sy1 },
                { name: 'bl', hx: sx1, hy: sy2 },
                { name: 'br', hx: sx2, hy: sy2 },
                { name: 't',  hx: cx,  hy: sy1 },
                { name: 'b',  hx: cx,  hy: sy2 },
                { name: 'l',  hx: sx1, hy: cy  },
                { name: 'r',  hx: sx2, hy: cy  },
            ];
            for (const h of handles) {
                if (Math.abs(mx - h.hx) <= threshold && Math.abs(my - h.hy) <= threshold) {
                    return { block, handle: h.name };
                }
            }
            if (mx >= sx1 && mx <= sx2 && my >= sy1 && my <= sy2) {
                return { block, handle: 'move' };
            }
        }
        return null;
    }

    _onMouseDown(e) {
        const rect = this.canvas.getBoundingClientRect();
        const mx = e.clientX - rect.left, my = e.clientY - rect.top;
        const hit = this._findHandle(mx, my);
        if (hit) {
            this.dragging = hit;
            this.dragStart = { mx, my };
            this.originalBbox = [...hit.block.bbox];
            document.getElementById('bbox-editor-block-id').textContent = hit.block.id;
        }
    }

    _onMouseMove(e) {
        if (!this.dragging) {
            const rect = this.canvas.getBoundingClientRect();
            const mx = e.clientX - rect.left, my = e.clientY - rect.top;
            const hit = this._findHandle(mx, my);
            // 边中点用对应方向的 resize 光标，角点用 crosshair，整体用 move
            const CURSOR_MAP = {
                t: 'n-resize', b: 's-resize', l: 'w-resize', r: 'e-resize',
            };
            if (!hit) {
                this.canvas.style.cursor = 'default';
            } else if (hit.handle === 'move') {
                this.canvas.style.cursor = 'move';
            } else if (CURSOR_MAP[hit.handle]) {
                this.canvas.style.cursor = CURSOR_MAP[hit.handle];
            } else {
                this.canvas.style.cursor = 'crosshair';
            }
            return;
        }

        const rect = this.canvas.getBoundingClientRect();
        const mx = e.clientX - rect.left, my = e.clientY - rect.top;
        const dx = (mx - this.dragStart.mx) / this.scale;
        const dy = (my - this.dragStart.my) / this.scale;
        const [ox1, oy1, ox2, oy2] = this.originalBbox;

        let nx1 = ox1, ny1 = oy1, nx2 = ox2, ny2 = oy2;
        switch (this.dragging.handle) {
            case 'tl': nx1 = ox1 + dx; ny1 = oy1 + dy; break;
            case 'tr': nx2 = ox2 + dx; ny1 = oy1 + dy; break;
            case 'bl': nx1 = ox1 + dx; ny2 = oy2 + dy; break;
            case 'br': nx2 = ox2 + dx; ny2 = oy2 + dy; break;
            // 4 边中点：仅修改对应方向上的两条边
            case 't':  ny1 = oy1 + dy; break;
            case 'b':  ny2 = oy2 + dy; break;
            case 'l':  nx1 = ox1 + dx; break;
            case 'r':  nx2 = ox2 + dx; break;
            case 'move':
                nx1 = ox1 + dx; ny1 = oy1 + dy;
                nx2 = ox2 + dx; ny2 = oy2 + dy;
                break;
        }

        nx1 = Math.max(0, Math.min(nx1, this.img.width - 10));
        ny1 = Math.max(0, Math.min(ny1, this.img.height - 10));
        nx2 = Math.max(nx1 + 10, Math.min(nx2, this.img.width));
        ny2 = Math.max(ny1 + 10, Math.min(ny2, this.img.height));

        this.dragging.block.bbox = [Math.round(nx1), Math.round(ny1), Math.round(nx2), Math.round(ny2)];
        this._draw();
    }

    _onMouseUp(e) {
        if (!this.dragging) return;
        const block = this.dragging.block;
        const oldBbox = this.originalBbox;
        const newBbox = block.bbox;

        this.dragging = null;
        this.dragStart = null;
        this.originalBbox = null;

        if (oldBbox[0] !== newBbox[0] || oldBbox[1] !== newBbox[1] ||
            oldBbox[2] !== newBbox[2] || oldBbox[3] !== newBbox[3]) {
            fetch(`/api/projects/${this.leaf}/blocks/${block.id}`, {
                method: 'PATCH',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({ bbox: newBbox })
            })
            .then(resp => {
                if (resp.ok) {
                    showToast('bbox 已保存', 'success');
                } else {
                    resp.json().then(d => showToast('保存失败: ' + formatError(d.detail), 'error'));
                }
            })
            .catch(err => showToast('保存失败', 'error'));
        }
    }
}

// === OCR 校对模式 ===
let ocrReview = null;

class OcrReview {
    constructor(leaf) {
        this.leaf = leaf;
        this.blocks = [];
        this.images = [];
        this.currentIdx = -1;
        this.canvas = document.getElementById('ocr-review-canvas');
        this.ctx = this.canvas.getContext('2d');
        this.img = new Image();
        this.scale = 1;
        this.currentImagePath = null;
    }

    async open() {
        try {
            const resp = await fetch(`/api/projects/${this.leaf}`);
            const data = await resp.json();
            this.images = data.images || [];

            // 收集所有 block（扁平化）
            this.blocks = [];
            this.images.forEach(img => {
                (img.blocks || []).forEach(b => {
                    this.blocks.push({ ...b, imagePath: img.path, imgWidth: img.width, imgHeight: img.height });
                });
            });

            if (this.blocks.length === 0) {
                showToast('没有可校对的内容块', 'error');
                return;
            }

            document.getElementById('ocr-review-modal').style.display = 'flex';
            this.currentIdx = 0;
            await this._showBlock(0);
            this._bindKeyboard();
        } catch (err) {
            console.error('打开 OCR 校对模式失败:', err);
            showToast('打开失败', 'error');
        }
    }

    close() {
        document.getElementById('ocr-review-modal').style.display = 'none';
        this._unbindKeyboard();
        refreshProject();
    }

    async _showBlock(idx) {
        if (idx < 0 || idx >= this.blocks.length) return;
        this.currentIdx = idx;
        const block = this.blocks[idx];

        // 更新信息显示
        document.getElementById('ocr-review-block-id').textContent = block.id;
        document.getElementById('ocr-review-block-img').textContent = block.imagePath;
        document.getElementById('ocr-review-textarea').value = block.text || '';
        document.getElementById('ocr-review-save-status').className = 'save-status';

        // 如果图片变了，重新加载
        if (block.imagePath !== this.currentImagePath) {
            this.currentImagePath = block.imagePath;
            await this._loadImage(block.imagePath);
        }
        this._drawCanvas(block);
    }

    _loadImage(imgPath) {
        return new Promise((resolve, reject) => {
            this.img.onload = () => {
                this._resizeCanvas();
                resolve();
            };
            this.img.onerror = reject;
            this.img.src = `/api/projects/${this.leaf}/images/${imgPath}/preview?show_bbox=true`;
        });
    }

    _resizeCanvas() {
        const maxW = Math.min(window.innerWidth * 0.55, 900);
        const maxH = window.innerHeight * 0.75;
        this.scale = Math.min(maxW / this.img.width, maxH / this.img.height, 1);
        this.canvas.width = this.img.width * this.scale;
        this.canvas.height = this.img.height * this.scale;
    }

    _drawCanvas(currentBlock) {
        const ctx = this.ctx;
        ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);

        // 如果图片没变化就用缓存的，否则重新加载
        if (this.img.complete && this.img.naturalWidth > 0) {
            ctx.drawImage(this.img, 0, 0, this.canvas.width, this.canvas.height);
        }

        // 高亮当前块
        if (currentBlock) {
            const [x1, y1, x2, y2] = currentBlock.bbox;
            const sx1 = x1 * this.scale, sy1 = y1 * this.scale;
            const sx2 = x2 * this.scale, sy2 = y2 * this.scale;

            // 半透明蓝色高亮
            ctx.fillStyle = 'rgba(33, 150, 243, 0.3)';
            ctx.fillRect(sx1, sy1, sx2 - sx1, sy2 - sy1);

            // 蓝色边框
            ctx.strokeStyle = '#2196f3';
            ctx.lineWidth = 3;
            ctx.strokeRect(sx1, sy1, sx2 - sx1, sy2 - sy1);

            // 标签
            ctx.fillStyle = '#2196f3';
            ctx.font = 'bold 14px monospace';
            const label = currentBlock.id.slice(-4);
            ctx.fillText(label, sx1 + 2, sy1 > 18 ? sy1 - 4 : sy1 + 16);
        }
    }

    async next() {
        if (this.currentIdx < this.blocks.length - 1) {
            await this._showBlock(this.currentIdx + 1);
        }
    }

    async prev() {
        if (this.currentIdx > 0) {
            await this._showBlock(this.currentIdx - 1);
        }
    }

    async saveCurrent() {
        const block = this.blocks[this.currentIdx];
        const newText = document.getElementById('ocr-review-textarea').value;
        const statusEl = document.getElementById('ocr-review-save-status');

        if (newText === block.text) {
            statusEl.className = 'save-status save-status-saved';
            setTimeout(() => { statusEl.className = 'save-status'; }, 2000);
            return;
        }

        statusEl.className = 'save-status save-status-saving';
        try {
            await patchBlock(block.id, 'text', newText);
            block.text = newText;
            statusEl.className = 'save-status save-status-saved';
            setTimeout(() => { statusEl.className = 'save-status'; }, 2000);
        } catch (err) {
            statusEl.className = 'save-status save-status-error';
        }
    }

    async reocr() {
        const block = this.blocks[this.currentIdx];
        const statusEl = document.getElementById('ocr-review-save-status');
        statusEl.className = 'save-status save-status-saving';

        try {
            const resp = await fetch(`/api/projects/${this.leaf}/blocks/${block.id}/reocr`, { method: 'POST' });
            if (!resp.ok) {
                const d = await resp.json();
                throw new Error(formatError(d.detail) || 'OCR 失败');
            }
            const data = await resp.json();
            block.text = data.text;
            document.getElementById('ocr-review-textarea').value = data.text;
            statusEl.className = 'save-status save-status-saved';
            setTimeout(() => { statusEl.className = 'save-status'; }, 2000);
            showToast('OCR 完成', 'success');
        } catch (err) {
            statusEl.className = 'save-status save-status-error';
            showToast('OCR 失败: ' + err.message, 'error');
        }
    }

    _bindKeyboard() {
        this._keyHandler = (e) => {
            if (document.getElementById('ocr-review-modal').style.display !== 'flex') return;
            switch (e.key) {
                case 'j':
                case 'ArrowDown':
                    e.preventDefault();
                    this.next();
                    break;
                case 'k':
                case 'ArrowUp':
                    e.preventDefault();
                    this.prev();
                    break;
                case 'r':
                    if (!e.ctrlKey && !e.metaKey) {
                        e.preventDefault();
                        this.reocr();
                    }
                    break;
                case 's':
                    if (e.ctrlKey) {
                        e.preventDefault();
                        this.saveCurrent();
                    }
                    break;
                case 'Escape':
                    e.preventDefault();
                    this.close();
                    break;
            }
        };
        document.addEventListener('keydown', this._keyHandler);
    }

    _unbindKeyboard() {
        if (this._keyHandler) {
            document.removeEventListener('keydown', this._keyHandler);
            this._keyHandler = null;
        }
    }
}

function openOcrReview() {
    if (!currentLeaf) return;
    ocrReview = new OcrReview(currentLeaf);
    ocrReview.open();
}

function closeOcrReview() {
    if (ocrReview) {
        ocrReview.close();
        ocrReview = null;
    }
}

// 删除项目记录：调用 DELETE /api/projects/{leaf}，删除 .manga_translator/ 元数据目录
// 不删除原图与嵌字图，便于保留已嵌字成果；删除后刷新页面回到未提取状态
async function deleteProject() {
    if (!currentLeaf) {
        showToast('未选定项目', 'error');
        return;
    }
    // 任务运行中禁止删除，避免与后台线程竞争 .manga_translator/ 目录
    if (pollTimer) {
        showToast('任务运行中，请先中止再删除', 'error');
        return;
    }
    if (!confirm(`确认删除「${currentLeaf}」的提取记录？\n\n将删除 .manga_translator/ 元数据目录（含 project.json、run.log），原图与嵌字图保留。\n删除后可重新开始流程。`)) {
        return;
    }
    try {
        const resp = await fetch(`/api/projects/${currentLeaf}`, { method: 'DELETE' });
        if (!resp.ok) {
            const data = await resp.json().catch(() => ({}));
            showToast('删除失败: ' + formatError(data.detail), 'error');
            return;
        }
        showToast('记录已删除，即将刷新', 'success');
        // 删除成功后刷新当前页面，回到「该项目尚未提取」初始状态
        setTimeout(() => location.reload(), 600);
    } catch (err) {
        showToast('删除失败: ' + err.message, 'error');
    }
}

// === 嵌字前后对比 ===
let compareSlider = null;

function openCompareModal(leaf, imgPath) {
    currentLeaf = leaf;
    currentImagePath = imgPath;
    document.getElementById('compare-modal').style.display = 'flex';
    document.getElementById('compare-label').textContent = `嵌字前后对比: ${imgPath}`;

    // 加载原图
    document.getElementById('compare-before-img').src =
        `/api/projects/${leaf}/images/${imgPath}/preview?show_bbox=false`;

    // 加载嵌字后图片（原图同目录 _cn 后缀文件）
    document.getElementById('compare-after-img').src =
        `/api/projects/${leaf}/images/${imgPath}/embedded`;

    compareSlider = new CompareSlider();
    compareSlider.init();
}

function closeCompareModal() {
    document.getElementById('compare-modal').style.display = 'none';
    if (compareSlider) {
        compareSlider.destroy();
        compareSlider = null;
    }
}

class CompareSlider {
    constructor() {
        this.container = document.getElementById('compare-slider-container');
        this.divider = document.getElementById('compare-divider');
        this.before = document.getElementById('compare-before');
        this.dragging = false;
    }

    init() {
        this.divider.style.left = '50%';
        this.before.style.width = '50%';
        this._bindEvents();
    }

    _bindEvents() {
        this._onDown = (e) => {
            this.dragging = true;
            e.preventDefault();
        };
        this._onMove = (e) => {
            if (!this.dragging) return;
            const rect = this.container.getBoundingClientRect();
            const x = (e.touches ? e.touches[0].clientX : e.clientX) - rect.left;
            const pct = Math.max(5, Math.min(95, (x / rect.width) * 100));
            this.divider.style.left = pct + '%';
            this.before.style.width = pct + '%';
        };
        this._onUp = () => {
            this.dragging = false;
        };

        this.divider.addEventListener('mousedown', this._onDown);
        this.divider.addEventListener('touchstart', this._onDown);
        document.addEventListener('mousemove', this._onMove);
        document.addEventListener('touchmove', this._onMove);
        document.addEventListener('mouseup', this._onUp);
        document.addEventListener('touchend', this._onUp);
    }

    destroy() {
        this.divider.removeEventListener('mousedown', this._onDown);
        this.divider.removeEventListener('touchstart', this._onDown);
        document.removeEventListener('mousemove', this._onMove);
        document.removeEventListener('touchmove', this._onMove);
        document.removeEventListener('mouseup', this._onUp);
        document.removeEventListener('touchend', this._onUp);
    }
}

// 重新嵌字此图
async function reembedImage(leaf, imgPath) {
    // 获取该图片的所有块 ID
    try {
        const resp = await fetch(`/api/projects/${leaf}`);
        const data = await resp.json();
        const imgData = data.images.find(i => i.path === imgPath);
        if (!imgData || !imgData.blocks || imgData.blocks.length === 0) {
            showToast('该图片没有文字块', 'error');
            return;
        }

        const blocks = imgData.blocks.filter(b => b.translation);
        if (blocks.length === 0) {
            showToast('没有可嵌字的块（无译文）', 'error');
            return;
        }

        showToast(`正在重新嵌字 ${blocks.length} 个块...`, 'success');

        let done = 0;
        for (const block of blocks) {
            try {
                await fetch(`/api/projects/${leaf}/blocks/${block.id}/reembed`, { method: 'POST' });
                done++;
            } catch (err) {
                console.error(`块 ${block.id} 嵌字失败:`, err);
            }
        }
        showToast(`嵌字完成: ${done}/${blocks.length}`, 'success');
        refreshProject();
    } catch (err) {
        showToast('重新嵌字失败', 'error');
    }
}
async function loadConfig() {
    const resp = await fetch('/api/config');
    if (!resp.ok) throw new Error('加载配置失败');
    return await resp.json();
}

// === 目录浏览器 ===
let dbCurrentPath = null;

async function openDirectoryBrowser() {
    document.getElementById('directory-browser-modal').style.display = 'flex';
    // 初始路径：若已配置 root 则从 root 开始，否则从系统根开始
    try {
        const rootResp = await fetch('/api/root');
        const rootData = await rootResp.json();
        if (rootData.configured && rootData.root) {
            await navigateFs(rootData.root);
        } else {
            await navigateToRoots();
        }
    } catch (err) {
        console.error('打开目录浏览器失败:', err);
        await navigateToRoots();
    }
}

function closeDirectoryBrowser() {
    document.getElementById('directory-browser-modal').style.display = 'none';
}

async function navigateToRoots() {
    try {
        const resp = await fetch('/api/fs/roots');
        const data = await resp.json();
        dbCurrentPath = null;
        document.getElementById('db-current-path').textContent = '系统根';
        document.getElementById('db-parent-btn').disabled = true;
        // 系统根状态下清空路径输入框
        const pathInput = document.getElementById('db-path-input');
        if (pathInput) pathInput.value = '';
        const list = document.getElementById('db-fs-list');
        list.innerHTML = '';
        data.roots.forEach(entry => {
            const li = document.createElement('li');
            li.className = 'directory';
            li.innerHTML = '<span class="fs-icon"></span>' + entry.name;
            if (entry.is_accessible) {
                li.addEventListener('click', () => navigateFs(entry.path));
                li.addEventListener('dblclick', () => navigateFs(entry.path));
            } else {
                li.classList.add('inaccessible');
            }
            list.appendChild(li);
        });
    } catch (err) {
        console.error('加载系统根失败:', err);
    }
}

async function navigateFs(path) {
    try {
        const resp = await fetch('/api/fs/list?path=' + encodeURIComponent(path));
        if (!resp.ok) {
            const data = await resp.json();
            alert('无法打开目录: ' + (data.detail || resp.status));
            return;
        }
        const data = await resp.json();
        dbCurrentPath = data.current;
        document.getElementById('db-current-path').textContent = data.current;
        document.getElementById('db-parent-btn').disabled = !data.parent;
        // 同步路径输入框为当前目录，便于用户在此基础上编辑
        const pathInput = document.getElementById('db-path-input');
        if (pathInput) pathInput.value = data.current;
        const list = document.getElementById('db-fs-list');
        list.innerHTML = '';
        data.entries.forEach(entry => {
            const li = document.createElement('li');
            li.className = entry.is_dir ? 'directory' : 'file';
            li.innerHTML = '<span class="fs-icon"></span>' + entry.name;
            if (entry.is_dir && entry.is_accessible) {
                li.addEventListener('click', () => navigateFs(entry.path));
                li.addEventListener('dblclick', () => navigateFs(entry.path));
            } else if (!entry.is_accessible) {
                li.classList.add('inaccessible');
            }
            list.appendChild(li);
        });
    } catch (err) {
        console.error('浏览目录失败:', err);
        alert('浏览目录失败: ' + err.message);
    }
}

// 通过输入框直接跳转到指定路径
async function gotoPath() {
    const input = document.getElementById('db-path-input');
    if (!input) return;
    const path = input.value.trim();
    if (!path) {
        alert('请输入路径');
        return;
    }
    await navigateFs(path);
}

async function navigateToParent() {
    if (!dbCurrentPath) return;
    try {
        // 通过当前路径的父目录调用 navigateFs
        const resp = await fetch('/api/fs/list?path=' + encodeURIComponent(dbCurrentPath));
        const data = await resp.json();
        if (data.parent) {
            await navigateFs(data.parent);
        }
    } catch (err) {
        console.error('返回上级失败:', err);
    }
}

async function confirmSelectRoot() {
    if (!dbCurrentPath) {
        alert('请先选择一个目录');
        return;
    }
    // V1.1.2 Task 3：统一走 POST /api/roots（多根目录管理），
    // 与根目录管理 modal 的「添加新根目录」流程共用 addRootFromBrowser，
    // 避免维护两条「设置根目录」链路
    closeDirectoryBrowser();
    await addRootFromBrowser(dbCurrentPath);
    // 引导卡片场景下页面无 project-tree 元素，reloadTree 为空操作；
    // 需刷新整个页面以从引导态切换到项目列表态
    if (!document.getElementById('project-tree')) {
        window.location.reload();
    }
}

// === V1.1.2 Task 3：根目录管理 modal ===
// 为什么独立于目录浏览器：目录浏览器只负责「选一个目录」，
// 根目录管理 modal 负责「列出所有已保存根目录 + 一键激活/删除」，
// 让用户在多个漫画库间切换无需反复逐层浏览文件系统

function openRootsManager() {
    const modal = document.getElementById('roots-manager-modal');
    if (!modal) return;
    modal.removeAttribute('hidden');
    loadRoots();
}

function closeRootsManager() {
    const modal = document.getElementById('roots-manager-modal');
    if (!modal) return;
    modal.setAttribute('hidden', '');
}

// 拉取 /api/roots 并渲染列表；空列表时显示 empty 提示
async function loadRoots() {
    const list = document.getElementById('roots-list');
    const emptyHint = document.getElementById('roots-empty');
    if (!list) return;
    list.innerHTML = '';

    try {
        const resp = await fetch('/api/roots');
        if (!resp.ok) {
            showToast('加载根目录列表失败', 'error');
            return;
        }
        const data = await resp.json();
        const roots = data.roots || [];

        if (roots.length === 0) {
            if (emptyHint) emptyHint.hidden = false;
            return;
        }
        if (emptyHint) emptyHint.hidden = true;

        roots.forEach(root => {
            const li = document.createElement('li');
            li.className = 'root-item' + (root.is_active ? ' root-item-active' : '');

            const pathEl = document.createElement('span');
            pathEl.className = 'root-item-path';
            pathEl.textContent = root.path;
            // 路径不存在时红色标注，让用户识别失效的挂载项
            if (!root.configured) {
                pathEl.style.color = '#dc2626';
                pathEl.title = '路径不存在';
            }

            const metaEl = document.createElement('span');
            metaEl.className = 'root-item-meta';
            metaEl.textContent = `${root.leaf_count} 个项目${root.is_active ? ' · 当前' : ''}`;

            const actions = document.createElement('div');
            actions.className = 'root-item-actions';

            // 非 active 根目录才显示「切换」按钮，避免冗余操作
            if (!root.is_active) {
                const activateBtn = document.createElement('button');
                activateBtn.className = 'ghost-button';
                activateBtn.textContent = '切换';
                activateBtn.addEventListener('click', () => activateRoot(root.path));
                actions.appendChild(activateBtn);
            }

            const deleteBtn = document.createElement('button');
            deleteBtn.className = 'danger-button';
            deleteBtn.textContent = '删除';
            deleteBtn.addEventListener('click', () => confirmDeleteRoot(root.path));
            actions.appendChild(deleteBtn);

            li.appendChild(pathEl);
            li.appendChild(metaEl);
            li.appendChild(actions);
            list.appendChild(li);
        });
    } catch (err) {
        showToast('加载根目录列表失败: ' + err.message, 'error');
    }
}

// V1.1.2 修复 1：删除根目录改用内嵌 modal（复选框 + 默认勾选）替代浏览器原生 confirm
// 为什么改：原生 confirm 不支持复选框，无法表达「同时清缓存」的可选项；
//     spec 要求默认勾选清缓存，且需提供标题/路径显示/警告文本/红色确认按钮/取消按钮，
//     关闭逻辑统一为「取消按钮 + 点击外侧背景 + ESC」三路关闭。
// 模块级 _pendingDeleteRootPath 暂存待删除路径，modal 关闭时清空避免状态残留。
let _pendingDeleteRootPath = null;

function openDeleteRootModal(path) {
    const modal = document.getElementById('delete-root-modal');
    if (!modal) return;
    _pendingDeleteRootPath = path;
    const pathEl = document.getElementById('delete-root-path');
    if (pathEl) pathEl.textContent = path;
    // 默认勾选清缓存复选框（与 spec 一致），每次打开都重置为 checked
    const checkbox = document.getElementById('delete-root-clear-cache');
    if (checkbox) checkbox.checked = true;
    modal.removeAttribute('hidden');
}

function closeDeleteRootModal() {
    const modal = document.getElementById('delete-root-modal');
    if (!modal) return;
    modal.setAttribute('hidden', '');
    _pendingDeleteRootPath = null;
}

function confirmDeleteRoot(path) {
    openDeleteRootModal(path);
}

async function executeDeleteRoot() {
    const path = _pendingDeleteRootPath;
    if (!path) {
        closeDeleteRootModal();
        return;
    }
    const checkbox = document.getElementById('delete-root-clear-cache');
    const clearCache = checkbox ? checkbox.checked : true;
    // 先关闭 modal 再执行删除，避免删除请求期间用户重复点击确认按钮
    closeDeleteRootModal();
    await deleteRoot(path, clearCache);
}

async function deleteRoot(path, clearCache) {
    try {
        const resp = await fetch(
            `/api/roots/${encodeURIComponent(path)}?clear_cache=${clearCache}`,
            { method: 'DELETE' }
        );
        if (!resp.ok) {
            const d = await resp.json().catch(() => ({}));
            showToast('删除失败: ' + formatError(d.detail), 'error');
            return;
        }
        showToast(clearCache ? '已删除并清缓存' : '已从列表移除', 'success');
        loadRoots();
        reloadTree('');
        // 更新首页 root bar；无 active root 时刷新页面回到引导卡片
        const data = await resp.json();
        if (data.active) {
            const rootBar = document.querySelector('.root-bar code');
            if (rootBar) rootBar.textContent = data.active;
        } else {
            location.reload();
        }
    } catch (err) {
        showToast('删除失败: ' + err.message, 'error');
    }
}

async function activateRoot(path) {
    try {
        const resp = await fetch(
            `/api/roots/${encodeURIComponent(path)}/activate`,
            { method: 'POST' }
        );
        if (!resp.ok) {
            const d = await resp.json().catch(() => ({}));
            showToast('切换失败: ' + formatError(d.detail), 'error');
            return;
        }
        showToast('已切换根目录', 'success');
        loadRoots();
        reloadTree('');
        // 同步首页 root bar 显示
        const data = await resp.json();
        if (data.active) {
            const rootBar = document.querySelector('.root-bar code');
            if (rootBar) rootBar.textContent = data.active;
        }
    } catch (err) {
        showToast('切换失败: ' + err.message, 'error');
    }
}

// 「添加新根目录」按钮触发目录浏览器，选择后由 confirmSelectRoot 调用本函数
// POST /api/roots 会把新目录加入 web_roots 首位并设为 active，等价于切换根目录
async function addRootFromBrowser(path) {
    try {
        const resp = await fetch('/api/roots', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({ path: path }),
        });
        if (!resp.ok) {
            const d = await resp.json().catch(() => ({}));
            showToast('添加失败: ' + formatError(d.detail), 'error');
            return;
        }
        showToast('已添加并切换为新根目录', 'success');
        loadRoots();
        reloadTree('');
        // 同步首页 root bar 显示
        const data = await resp.json();
        if (data.active) {
            const rootBar = document.querySelector('.root-bar code');
            if (rootBar) rootBar.textContent = data.active;
        }
    } catch (err) {
        showToast('添加失败: ' + err.message, 'error');
    }
}

// === 设置页 ===
async function loadSettings() {
    try {
        const cfg = await loadConfig();
        document.querySelectorAll('[data-field]').forEach(el => {
            const field = el.dataset.field;
            const value = cfg[field];
            if (el.tagName === 'SELECT') {
                el.value = value || '';
            } else if (el.type === 'number') {
                el.value = value || '';
            } else {
                el.value = value || '';
            }
        });
    } catch (err) {
        console.error('加载配置失败:', err);
        showToast('加载配置失败', 'error');
    }
}

async function saveSettings() {
    const payload = {};
    document.querySelectorAll('[data-field]').forEach(el => {
        const field = el.dataset.field;
        let value = el.value;
        if (el.type === 'number') {
            value = value ? parseInt(value, 10) : null;
        } else if (value === '' && (field === 'orientation_override' || field === 'font_path' || field === 'models_dir')) {
            value = null;
        }
        payload[field] = value;
    });
    try {
        const resp = await fetch('/api/config', {
            method: 'PATCH',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(payload)
        });
        if (!resp.ok) {
            const data = await resp.json();
            alert('保存失败: ' + (data.detail || resp.status));
            return;
        }
        showToast('已保存', 'success');
    } catch (err) {
        console.error('保存配置失败:', err);
        showToast('保存配置失败', 'error');
    }
}

async function testOllama() {
    const url = document.getElementById('cfg-ollama-url').value;
    const result = document.getElementById('ollama-test-result');
    result.className = 'test-result';
    result.textContent = '测试中...';
    try {
        const resp = await fetch('/api/config/test-ollama', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({url: url})
        });
        const data = await resp.json();
        if (data.ok) {
            result.className = 'test-result success';
            result.textContent = `连接成功，可用模型: ${data.models.join(', ') || '(无)'}`;
            // 填充模型下拉提示
            const datalist = document.getElementById('ollama-models');
            datalist.innerHTML = '';
            data.models.forEach(m => {
                const opt = document.createElement('option');
                opt.value = m;
                datalist.appendChild(opt);
            });
        } else {
            result.className = 'test-result error';
            result.textContent = '连接失败: ' + (data.error || '未知错误');
        }
    } catch (err) {
        result.className = 'test-result error';
        result.textContent = '请求失败: ' + err.message;
    }
}

async function testFont() {
    const path = document.getElementById('cfg-font-path').value;
    const result = document.getElementById('font-test-result');
    result.className = 'test-result';
    result.textContent = '测试中...';
    try {
        const resp = await fetch('/api/config/test-font', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({path: path})
        });
        const data = await resp.json();
        if (data.ok) {
            result.className = 'test-result success';
            result.textContent = '字体可用' + (data.family ? `（${data.family}）` : '');
        } else {
            result.className = 'test-result error';
            result.textContent = '字体不可用: ' + (data.error || '未知错误');
        }
    } catch (err) {
        result.className = 'test-result error';
        result.textContent = '请求失败: ' + err.message;
    }
}

// 全局暴露给 onclick 调用
window.openBboxModal = openBboxModal;
window.openBboxEditor = openBboxEditor;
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
// V1.1.2 Task 3：根目录管理 modal 导出
window.openRootsManager = openRootsManager;
window.closeRootsManager = closeRootsManager;
window.loadRoots = loadRoots;
window.activateRoot = activateRoot;
window.deleteRoot = deleteRoot;
window.addRootFromBrowser = addRootFromBrowser;
// V1.1.2 修复 1：删除根目录确认 modal 导出（供测试与 inline onclick 调用）
window.confirmDeleteRoot = confirmDeleteRoot;
window.openDeleteRootModal = openDeleteRootModal;
window.closeDeleteRootModal = closeDeleteRootModal;
window.executeDeleteRoot = executeDeleteRoot;

// 绑定重新嵌字按钮
function bindReembedButtons() {
    document.querySelectorAll('.reembed-btn').forEach(btn => {
        const newBtn = btn.cloneNode(true);
        btn.parentNode.replaceChild(newBtn, btn);
        newBtn.addEventListener('click', () => {
            reembedImage(newBtn.dataset.leaf, newBtn.dataset.img);
        });
    });
}

// ===================================================================
// === V1.1 Task 16/17/18/19：首页目录树 + 多选 + 检索 + 批量工具栏 ===
// ===================================================================
//
// 设计目标：把扁平项目列表改造为可递归展开的目录树，支持 checkbox 多选
// （含父节点传染与 Shift 范围）、检索框实时过滤、批量启动 + 进度轮询。
// 单文件追加（spec 接受该权衡），不引入新 JS 框架，复用现有 debounce /
// showToast / formatError / loadConfig 工具函数。

// 后端 stage → 中文标签映射，叶子节点显示状态 badge 时使用。
// 与 style.css 中 .badge-* 类名对齐（stage 字段直接拼到类名后缀）。
const STAGE_LABELS = {
    '': '未处理',
    'extracted': '已提取',
    'translated': '已翻译',
    'awaiting_review': '待校对',
    'approved': '已校对',
    'embedded': '已嵌字',
    'awaiting_extract_review': '待提取校对',
    'awaiting_embed_review': '待嵌字校对',
    'reviewed': '已校正',
    'failed': '失败',
    'cancelled': '已取消',
    // V1.1.2 Task 9：task_status 状态标签备用映射。
    // renderNode 中 badge 文案直接硬编码，此处仅作字典补全，
    // 便于其他场景（如未来表格视图）按 key 查询中文文案。
    'running': '运行中',
    'paused': '已暂停',
    'idle': '空闲',
};

// localStorage key：目录树折叠状态（true=折叠），值为 {path: bool}。
// 根节点 path === '.' 始终展开，不写入此 key。
const PT_COLLAPSED_KEY = 'pt_collapsed';

// 4 个批量阶段名，与 BatchStartRequest.stage_switches 的 key 对齐。
const BATCH_STAGES = ['extract', 'translate', 'embed', 'export'];

// localStorage key：批量阶段勾选状态（首页 4 个 .batch-stage-checkbox 的 enabled）
const BATCH_STAGE_SWITCHES_KEY = 'batchStageSwitches';

// 从 localStorage 读取批量阶段勾选状态
function loadBatchStageSwitches() {
    try {
        const raw = localStorage.getItem(BATCH_STAGE_SWITCHES_KEY);
        if (!raw) return null;
        return JSON.parse(raw);
    } catch (e) {
        console.warn('读取批量阶段勾选状态失败:', e);
        return null;
    }
}

// 从 UI 读取 4 个 .batch-stage-checkbox 的 checked 状态并写入 localStorage
function saveBatchStageSwitches() {
    const switches = {};
    document.querySelectorAll('.batch-stage-checkbox').forEach(cb => {
        switches[cb.dataset.stage] = cb.checked;
    });
    try {
        localStorage.setItem(BATCH_STAGE_SWITCHES_KEY, JSON.stringify(switches));
    } catch (e) {
        console.warn('保存批量阶段勾选状态失败:', e);
    }
}

// 初始化批量阶段勾选：从 localStorage 恢复 UI，绑定 change 事件
function initBatchStageSwitches() {
    const saved = loadBatchStageSwitches();
    if (saved) {
        document.querySelectorAll('.batch-stage-checkbox').forEach(cb => {
            const stage = cb.dataset.stage;
            if (stage in saved) cb.checked = saved[stage];
        });
    }
    document.querySelectorAll('.batch-stage-checkbox').forEach(cb => {
        cb.addEventListener('change', saveBatchStageSwitches);
    });
}

class ProjectTree {
    // 构造时注入容器节点与回调；onSelect(leafPath) 点击叶子文本时触发，
    // onCheckChange(leafPaths[]) 在勾选集合变化时触发，供工具栏更新。
    constructor(container, onSelect, onCheckChange) {
        this.container = container;
        this.onSelect = onSelect;
        this.onCheckChange = onCheckChange;
        this.collapsedStates = this.loadCollapsedStates();
        this.checkedPaths = new Set();
        this.lastCheckedLeaf = null;  // Shift 范围多选起点
        this.searchMode = false;       // 检索模式下强制展开所有父节点
    }

    // 入口：渲染整棵树。根节点（path === '.'）不显示，直接渲染其 children。
    render(treeNode) {
        this.container.innerHTML = '';
        const root = document.createElement('ul');
        root.className = 'tree-root';
        const children = treeNode.children || [];
        if (children.length === 0) {
            this.container.appendChild(root);
            return;
        }
        for (const child of children) {
            this.renderNode(child, root, 0);
        }
        this.container.appendChild(root);
        this.syncCheckboxes();
        this.updateAllParentStates();
    }

    // 递归渲染单节点。防御性：空目录（无 children 且无 leaf_info）跳过。
    renderNode(node, parent, depth) {
        const hasChildren = (node.children || []).length > 0;
        const isLeaf = !!node.leaf_info;
        if (!hasChildren && !isLeaf) return;  // SubTask 16.5

        const li = document.createElement('li');
        li.className = 'tree-node';
        li.dataset.path = node.path;
        li.dataset.depth = depth;
        if (isLeaf) li.classList.add('tree-leaf');
        else li.classList.add('tree-branch');

        const row = document.createElement('div');
        row.className = 'tree-node-row';

        // checkbox：叶子与父节点都有，父节点用于传染子叶子
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.className = 'tree-checkbox';
        checkbox.dataset.path = node.path;
        checkbox.dataset.isLeaf = isLeaf ? '1' : '0';
        checkbox.addEventListener('click', (e) => {
            // 让 change 事件读取 shiftKey，并阻止默认 toggle（手动管理）
            this.onCheckboxClick(node, checkbox, e);
        });
        row.appendChild(checkbox);

        // 展开/折叠图标：父节点 ▶/▼，叶子占位对齐
        const toggle = document.createElement('span');
        toggle.className = 'tree-toggle';
        if (!isLeaf) {
            toggle.textContent = this.isCollapsed(node.path) ? '▶' : '▼';
            toggle.addEventListener('click', (e) => {
                e.stopPropagation();
                this.toggleCollapse(node.path);
            });
        } else {
            toggle.classList.add('tree-toggle-leaf');
            toggle.textContent = '📄';
        }
        row.appendChild(toggle);

        // 名称 + 页数 + stage badge
        const label = document.createElement('span');
        label.className = 'tree-label';
        if (isLeaf) {
            const info = node.leaf_info;
            label.textContent = `${node.name} (${info.page_count}P)`;
            if (!info.has_project) {
                label.classList.add('tree-label-not-extracted');
            }
            if (info.stage) {
                const badge = document.createElement('span');
                badge.className = `badge badge-${info.stage}`;
                badge.textContent = STAGE_LABELS[info.stage] || info.stage;
                label.appendChild(badge);
            }
            // V1.1.2 Task 9：运行中/已暂停状态视觉强化。
            // 为什么独立于 stage badge：stage 描述「文件处理进度」，
            // task_status 描述「任务执行状态」，后者更需用户立刻感知，
            // 因此在 stage badge 之后再追加运行/暂停 badge，并给整行
            // 染色（黄/灰），让用户一眼定位正在跑的项目。
            if (info.task_status === 'running') {
                row.classList.add('tree-node-running');
                const runningBadge = document.createElement('span');
                runningBadge.className = 'badge badge-running';
                runningBadge.textContent = '运行中';
                label.appendChild(runningBadge);
            } else if (info.task_status === 'paused') {
                row.classList.add('tree-node-paused');
                const pausedBadge = document.createElement('span');
                pausedBadge.className = 'badge badge-paused';
                pausedBadge.textContent = '已暂停';
                label.appendChild(pausedBadge);
            }
            // 单击叶子名称跳转详情页（保留原有行为）
            label.addEventListener('click', () => {
                if (this.onSelect) this.onSelect(info.path);
            });
        } else {
            label.textContent = node.name;
            // 父节点行单击也展开/折叠，更符合直觉
            label.addEventListener('click', (e) => {
                e.stopPropagation();
                this.toggleCollapse(node.path);
            });
        }
        row.appendChild(label);

        li.appendChild(row);

        if (!isLeaf) {
            const childContainer = document.createElement('ul');
            childContainer.className = 'tree-children';
            if (this.isCollapsed(node.path)) {
                childContainer.style.display = 'none';
            }
            for (const child of (node.children || [])) {
                this.renderNode(child, childContainer, depth + 1);
            }
            li.appendChild(childContainer);
        }

        parent.appendChild(li);
    }

    // checkbox 点击统一入口：处理 Shift 范围与父节点传染。
    // v1.1.4 Bug 1 修复：原实现用 click + preventDefault 手动管理 checked，
    // 但在某些浏览器中 click 事件中 preventDefault 不能阻止 toggle 完成，
    // 导致视觉勾选状态与 checkedPaths 集合脱节，用户看到「无法勾选」。
    // 改为让浏览器默认 toggle，在事件处理中读取 checkbox.checked 新值。
    // 仍用 click 而非 change，因为需要在事件中读取 shiftKey 支持范围多选。
    onCheckboxClick(node, checkbox, e) {
        const isLeaf = !!node.leaf_info;
        // 不再 preventDefault：让浏览器默认 toggle，checkbox.checked 已是新值
        const checked = checkbox.checked;

        if (isLeaf) {
            const leafPath = node.leaf_info.path;
            if (e.shiftKey && this.lastCheckedLeaf && this.lastCheckedLeaf !== leafPath) {
                this.selectRange(this.lastCheckedLeaf, leafPath);
            } else {
                if (checked) {
                    this.checkedPaths.add(leafPath);
                } else {
                    this.checkedPaths.delete(leafPath);
                }
                this.lastCheckedLeaf = leafPath;
            }
        } else {
            // 父节点：传染所有子叶子
            const leaves = this.collectLeafPaths(node);
            if (checked) {
                leaves.forEach(p => this.checkedPaths.add(p));
            } else {
                leaves.forEach(p => this.checkedPaths.delete(p));
            }
            this.lastCheckedLeaf = null;
        }

        this.syncCheckboxes();
        this.updateAllParentStates();
        this.notifyCheckChange();
    }

    // 递归收集节点下的所有叶子 path（含多层嵌套）
    collectLeafPaths(node) {
        if (node.leaf_info) return [node.leaf_info.path];
        const paths = [];
        for (const child of (node.children || [])) {
            paths.push(...this.collectLeafPaths(child));
        }
        return paths;
    }

    // 同步所有叶子 checkbox 的 checked 状态到 checkedPaths
    syncCheckboxes() {
        this.container.querySelectorAll('.tree-checkbox[data-is-leaf="1"]').forEach(cb => {
            cb.checked = this.checkedPaths.has(cb.dataset.path);
            cb.indeterminate = false;
        });
    }

    // 按可见 DOM 顺序收集叶子 path，用于 Shift 范围多选
    collectVisibleLeafPaths() {
        return [...this.container.querySelectorAll('.tree-checkbox[data-is-leaf="1"]')]
            .map(cb => cb.dataset.path);
    }

    // Shift 范围多选：选中 startPath 到 endPath 之间所有叶子
    selectRange(startPath, endPath) {
        const leaves = this.collectVisibleLeafPaths();
        const startIdx = leaves.indexOf(startPath);
        const endIdx = leaves.indexOf(endPath);
        if (startIdx === -1 || endIdx === -1) return;
        const [from, to] = startIdx < endIdx ? [startIdx, endIdx] : [endIdx, startIdx];
        for (let i = from; i <= to; i++) {
            this.checkedPaths.add(leaves[i]);
        }
    }

    // 遍历所有父节点 checkbox，根据子叶子勾选数更新 indeterminate / checked。
    // 全部勾选 → checked；全部未勾 → unchecked；部分勾选 → indeterminate。
    updateAllParentStates() {
        // 自底而上更新：先深度大的父节点先计算
        const branches = [...this.container.querySelectorAll('.tree-checkbox[data-is-leaf="0"]')];
        // 按深度倒序（深层先处理，确保父节点读取时子父节点已稳定）
        branches.sort((a, b) => {
            const da = parseInt(a.closest('.tree-node').dataset.depth, 10);
            const db = parseInt(b.closest('.tree-node').dataset.depth, 10);
            return db - da;
        });
        for (const cb of branches) {
            const li = cb.closest('.tree-node');
            const leafCbs = li.querySelectorAll(':scope > .tree-children .tree-checkbox[data-is-leaf="1"]');
            if (leafCbs.length === 0) {
                cb.checked = false;
                cb.indeterminate = false;
                continue;
            }
            let checked = 0;
            leafCbs.forEach(lcb => {
                if (this.checkedPaths.has(lcb.dataset.path)) checked++;
            });
            cb.checked = (checked === leafCbs.length);
            cb.indeterminate = (checked > 0 && checked < leafCbs.length);
        }
    }

    notifyCheckChange() {
        if (this.onCheckChange) this.onCheckChange([...this.checkedPaths]);
    }

    // 根节点（path === '.'）始终展开；检索模式（searchMode=true）强制展开所有；
    // 其他节点从 localStorage 读取，默认未配置视为展开。
    // SubTask 16.3 要求「默认根节点展开，子节点折叠」——但若全部子节点默认折叠，
    // 首屏用户体验不佳。这里改为「默认展开」，让用户首屏即见叶子；
    // 用户主动折叠过的路径才记为 collapsed=true。这样既满足「状态持久化」，
    // 又不会因初始全折叠导致用户每次都要点开。
    isCollapsed(path) {
        if (path === '.') return false;
        if (this.searchMode) return false;
        return this.collapsedStates[path] === true;
    }

    // 切换展开/折叠，更新 UI 与 localStorage
    toggleCollapse(path) {
        const newCollapsed = !this.isCollapsed(path);
        this.collapsedStates[path] = newCollapsed;
        const li = this.container.querySelector(`.tree-node[data-path="${CSS.escape(path)}"]`);
        if (li) {
            const toggle = li.querySelector(':scope > .tree-node-row > .tree-toggle');
            const childContainer = li.querySelector(':scope > .tree-children');
            if (toggle && !toggle.classList.contains('tree-toggle-leaf')) {
                toggle.textContent = newCollapsed ? '▶' : '▼';
            }
            if (childContainer) {
                childContainer.style.display = newCollapsed ? 'none' : '';
            }
        }
        this.saveCollapsedStates();
    }

    loadCollapsedStates() {
        try {
            const raw = localStorage.getItem(PT_COLLAPSED_KEY);
            return raw ? JSON.parse(raw) : {};
        } catch (err) {
            // localStorage 不可用或 JSON 损坏：退化为空对象，不阻塞渲染
            console.warn('加载折叠状态失败，使用默认值:', err);
            return {};
        }
    }

    saveCollapsedStates() {
        try {
            localStorage.setItem(PT_COLLAPSED_KEY, JSON.stringify(this.collapsedStates));
        } catch (err) {
            // 静默失败：隐私模式或配额满，折叠状态不持久化但不影响当次使用
            console.warn('保存折叠状态失败:', err);
        }
    }

    getCheckedLeafPaths() {
        return [...this.checkedPaths];
    }

    clearChecks() {
        this.checkedPaths.clear();
        this.lastCheckedLeaf = null;
        this.syncCheckboxes();
        this.updateAllParentStates();
        this.notifyCheckChange();
    }
}

// === 检索框：debounce 300ms + 调用 /api/projects?q=xxx 重渲染 ===
//
// 全局单例：在首页 DOMContentLoaded 时初始化。
let projectTree = null;
let currentBatchId = null;
let batchPollTimer = null;
let cachedPipelineConfig = null;

// 显示/隐藏检索 loading 指示器
function setTreeLoading(loading) {
    const el = document.getElementById('project-search-loading');
    if (el) el.hidden = !loading;
}

// 显示/隐藏空状态
function showEmptyState(show) {
    const el = document.getElementById('empty-state');
    if (el) el.hidden = !show;
}

// 检索框 input 事件回调：debounce 300ms
const onSearchInput = debounce(async (e) => {
    const q = e.target.value.trim();
    await reloadTree(q);
}, 300);

// 重新加载目录树：q 为空走 /api/projects，非空走 /api/projects?q=xxx
// SubTask 18.3：检索模式下所有父节点自动展开；清空检索恢复用户折叠状态。
async function reloadTree(q) {
    if (!projectTree) return;
    setTreeLoading(true);
    const url = q ? `/api/projects?q=${encodeURIComponent(q)}` : '/api/projects';
    let resp;
    try {
        resp = await fetch(url);
    } catch (err) {
        setTreeLoading(false);
        showToast('加载项目失败: ' + err.message, 'error');
        return;
    }
    if (!resp.ok) {
        setTreeLoading(false);
        const d = await resp.json().catch(() => ({}));
        showToast('加载项目失败: ' + formatError(d.detail), 'error');
        return;
    }
    const data = await resp.json();
    setTreeLoading(false);

    if (!data.tree) {
        projectTree.container.innerHTML = '';
        showEmptyState(true);
        return;
    }

    // 检索模式（q 非空）：强制展开所有父节点；清空时恢复 localStorage 状态
    projectTree.searchMode = !!q;
    projectTree.render(data.tree);
    showEmptyState((data.total || 0) === 0);
}

// === 批量工具栏（Task 19）===
//
// 选中 ≥1 项时显示工具栏，4 个按钮分别对应不同 stage_switches。
// PipelineConfig 字段（ollama_url / model / context_size / font_path 等）
// 从 GET /api/config 读取，缓存避免每次启动批量都拉取。
async function ensurePipelineConfig() {
    if (cachedPipelineConfig) return cachedPipelineConfig;
    const cfg = await loadConfig();
    cachedPipelineConfig = cfg;
    return cfg;
}

// 构造阶段启用的 stage_switches
// v1.1.4 Bug 1 重构：从单个 enabledStage 字符串改为 enabledStages 数组，
// 让前端一次性启用多个阶段（用户在工具栏勾选哪些阶段就启用哪些），
// 与单个项目内的 stage-switches 面板交互风格保持一致。
function buildStageSwitches(enabledStages) {
    const switches = {};
    const enabledSet = new Set(enabledStages);
    for (const stage of BATCH_STAGES) {
        switches[stage] = {
            enabled: enabledSet.has(stage),
            pause_after: false,
        };
    }
    return switches;
}

// 构造 BatchStartRequest 请求体
function buildBatchPayload(leafPaths, enabledStages, cfg) {
    return {
        leaf_paths: leafPaths,
        stage_switches: buildStageSwitches(enabledStages),
        pause_after: {},
        // PipelineConfig 字段（从 ConfigResponse 读取，字段名映射）
        ollama_url: cfg.ollama_url,
        model: cfg.model,
        context_size: cfg.context_size,
        font_path: cfg.font_path,
        inpainter_name: cfg.inpainter_name || 'white',
        inpainter_device: cfg.inpainter_device || 'auto',
        inpainter_models_dir: cfg.models_dir || null,
        output_format: cfg.output_format || 'keep',
        orientation_override: cfg.orientation_override || null,
        checkpoints: [],
    };
}

// 启动批量任务：调用 POST /api/projects/batch/start
// v1.1.4 Bug 1 重构：接收 enabledStages 数组，一次性启用多个阶段
async function startBatch(enabledStages) {
    if (!projectTree) return;
    if (!enabledStages || enabledStages.length === 0) {
        showToast('请至少勾选一个要执行的阶段', 'error');
        return;
    }
    const leafPaths = projectTree.getCheckedLeafPaths();
    if (leafPaths.length === 0) {
        showToast('请先选择至少一个项目', 'error');
        return;
    }
    let cfg;
    try {
        cfg = await ensurePipelineConfig();
    } catch (err) {
        showToast('加载配置失败：' + err.message, 'error');
        return;
    }
    const payload = buildBatchPayload(leafPaths, enabledStages, cfg);
    let resp;
    try {
        resp = await fetch('/api/projects/batch/start', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
    } catch (err) {
        showToast('批量启动失败: ' + err.message, 'error');
        return;
    }
    if (!resp.ok) {
        const d = await resp.json().catch(() => ({}));
        showToast('批量启动失败: ' + formatError(d.detail), 'error');
        return;
    }
    const data = await resp.json();
    showToast(`批量任务已启动：共 ${data.total} 项`, 'success');
    startBatchPolling(data.batch_id, data.total);
}

// 启动批量进度轮询：每 2 秒拉一次进度，全部终态时停止
function startBatchPolling(batchId, total) {
    currentBatchId = batchId;
    const container = document.getElementById('batch-progress-container');
    const fill = document.getElementById('batch-progress-fill');
    const text = document.getElementById('batch-progress-text');
    const failedEl = document.getElementById('batch-progress-failed');
    if (!container || !fill || !text) return;
    container.hidden = false;
    fill.style.width = '0%';
    text.textContent = `0/${total} 完成`;
    if (failedEl) failedEl.hidden = true;

    if (batchPollTimer) clearInterval(batchPollTimer);

    const poll = async () => {
        let resp;
        try {
            resp = await fetch(`/api/projects/batch/${batchId}/progress`);
        } catch (err) {
            console.error('批量进度轮询失败:', err);
            return;
        }
        if (resp.status === 404) {
            clearInterval(batchPollTimer);
            batchPollTimer = null;
            currentBatchId = null;
            container.hidden = true;
            showToast('批量任务不存在或已过期', 'error');
            return;
        }
        if (!resp.ok) return;
        const status = await resp.json();
        const completed = status.done + status.failed;
        const pct = total > 0 ? (completed / total * 100) : 0;
        fill.style.width = pct + '%';
        text.textContent = `${completed}/${total} 完成（运行 ${status.running} / 排队 ${status.pending}）`;
        if (failedEl) {
            if (status.failed > 0) {
                failedEl.hidden = false;
                failedEl.textContent = `失败 ${status.failed} 项`;
            } else {
                failedEl.hidden = true;
            }
        }

        if (completed >= total) {
            clearInterval(batchPollTimer);
            batchPollTimer = null;
            const msg = `批量任务完成：成功 ${status.done}，失败 ${status.failed}`;
            showToast(msg, status.failed > 0 ? 'error' : 'success');
            currentBatchId = null;
            // 完成后刷新树以反映新 stage 状态（保留当前检索词）
            const searchInput = document.getElementById('project-search');
            reloadTree(searchInput ? searchInput.value.trim() : '');
        }
    };

    poll();  // 立即首次轮询
    batchPollTimer = setInterval(poll, 2000);
}

// 取消批量任务
async function cancelBatch() {
    if (!currentBatchId) return;
    let resp;
    try {
        resp = await fetch(`/api/projects/batch/${currentBatchId}/cancel`, { method: 'POST' });
    } catch (err) {
        showToast('取消失败: ' + err.message, 'error');
        return;
    }
    if (!resp.ok) {
        const d = await resp.json().catch(() => ({}));
        showToast('取消失败: ' + formatError(d.detail), 'error');
        return;
    }
    showToast('已发送取消信号', 'success');
}

// === 首页目录树初始化 ===
//
// 仅在首页（含 #project-tree 容器）执行，其他页面忽略。
// 与项目详情页共用 app.js，故所有新元素都通过存在性检查守卫。
function initHomePageTree() {
    const treeContainer = document.getElementById('project-tree');
    if (!treeContainer) return;

    projectTree = new ProjectTree(
        treeContainer,
        // onSelect：点击叶子文本跳转详情页
        (leafPath) => {
            window.location.href = `/projects/${encodeURIComponent(leafPath)}`;
        },
        // onCheckChange：勾选集合变化时更新工具栏
        (leafPaths) => {
            const toolbar = document.getElementById('batch-toolbar');
            const countEl = document.getElementById('batch-count-leaves');
            if (!toolbar || !countEl) return;
            if (leafPaths.length > 0) {
                toolbar.hidden = false;
                countEl.textContent = `已选 ${leafPaths.length} 项`;
            } else {
                toolbar.hidden = true;
                countEl.textContent = '已选 0 项';
            }
        },
    );

    // V1.16.4 Task 2：恢复批量阶段勾选状态（localStorage 持久化）
    initBatchStageSwitches();

    // 刷新按钮：手动刷新项目树
    const refreshTreeBtn = document.getElementById('refresh-tree-btn');
    if (refreshTreeBtn) {
        refreshTreeBtn.addEventListener('click', () => reloadTree(''));
    }

    // 检索框 input 事件
    const searchInput = document.getElementById('project-search');
    if (searchInput) {
        searchInput.addEventListener('input', onSearchInput);
    }

    // v1.1.4 Bug 1 重构：批量工具栏改为「阶段勾选框 + 执行按钮」形式
    // 用户勾选要执行哪些阶段（默认全勾），点「执行批量」一次性提交 stage_switches
    const batchExecuteBtn = document.getElementById('batch-execute-btn');
    if (batchExecuteBtn) {
        batchExecuteBtn.addEventListener('click', () => {
            const checkedStages = [...document.querySelectorAll('.batch-stage-checkbox:checked')]
                .map(cb => cb.dataset.stage)
                .filter(stage => BATCH_STAGES.includes(stage));
            startBatch(checkedStages);
        });
    }

    // 取消选择按钮：清空所有勾选
    const clearBtn = document.getElementById('batch-clear-btn');
    if (clearBtn) {
        clearBtn.addEventListener('click', () => {
            if (projectTree) projectTree.clearChecks();
        });
    }

    // 取消批量按钮
    const cancelBatchBtn = document.getElementById('batch-cancel-btn');
    if (cancelBatchBtn) {
        cancelBatchBtn.addEventListener('click', cancelBatch);
    }

    // V1.1.2 Task 10：首页自动刷新机制（去重保护，避免 bfcache 恢复时重复绑定）
    if (!homePageEventsBound) {
        homePageEventsBound = true;
        // SubTask 10.1：pageshow 覆盖 bfcache 与常规加载
        // e.persisted === true 表示从 bfcache 恢复，仍需 reloadTree
        window.addEventListener('pageshow', (e) => {
            reloadTree('');
            startHomePagePolling();
        });
        // 浏览器后退/前进时强制刷新项目树（popstate 在 pageshow 之前触发，双保险）
        window.addEventListener('popstate', () => {
            reloadTree('');
        });
        // SubTask 10.2：storage 跨标签页同步脏标记，只对 projectListDirty 反应
        window.addEventListener('storage', (e) => {
            if (e.key === 'projectListDirty') reloadTree('');
        });
        // SubTask 10.5：页面隐藏暂停轮询，可见时若仍在首页则恢复
        document.addEventListener('visibilitychange', () => {
            if (document.hidden) {
                stopHomePagePolling();
            } else if (document.getElementById('project-tree')) {
                startHomePagePolling();
            }
        });
    }

    // 首次加载完整树
    reloadTree('');
    // SubTask 10.4：启动轻量轮询（页面隐藏或无 running 项目时内部自动处理）
    startHomePagePolling();
}

// V1.1.2 Task 10：首页轻量轮询 - 每 5 秒检查 running 项目，无则停止避免空转
function startHomePagePolling() {
    if (homePagePollTimer) return;                          // 已在轮询
    if (document.hidden) return;                             // 页面隐藏不启动
    if (!document.getElementById('project-tree')) return;    // 离开首页不启动
    homePagePollTimer = setInterval(async () => {
        if (!document.getElementById('project-tree')) {
            stopHomePagePolling();
            return;
        }
        try {
            const resp = await fetch('/api/projects?status=running');
            if (!resp.ok) return;
            const data = await resp.json();
            if ((data.total || 0) > 0) {
                reloadTree('');
            } else {
                // 无运行中项目，停止避免空转
                stopHomePagePolling();
            }
        } catch (err) {
            console.error('首页轮询失败:', err);
        }
    }, 5000);
}

function stopHomePagePolling() {
    if (homePagePollTimer) {
        clearInterval(homePagePollTimer);
        homePagePollTimer = null;
    }
}

// 初始化绑定
document.addEventListener('DOMContentLoaded', () => {
    const startBtn = document.getElementById('start-btn');
    const approveBtn = document.getElementById('approve-btn');
    const abortBtn = document.getElementById('abort-btn');
    const refreshBtn = document.getElementById('refresh-btn');

    if (startBtn) {
        currentLeaf = startBtn.dataset.leaf;
        startBtn.addEventListener('click', startPipeline);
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
    if (ocrReviewPrev) ocrReviewPrev.addEventListener('click', () => ocrReview && ocrReview.prev());
    if (ocrReviewNext) ocrReviewNext.addEventListener('click', () => ocrReview && ocrReview.next());
    if (ocrReviewReocr) ocrReviewReocr.addEventListener('click', () => ocrReview && ocrReview.reocr());
    if (ocrReviewSave) ocrReviewSave.addEventListener('click', () => ocrReview && ocrReview.saveCurrent());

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

    // V1.1 Task 24：设置页导出命名配置表单初始化
    // 函数内部用元素存在性守卫，非设置页直接 return
    initExportConfigForm();

    // V1.1.3 Task 6：ReviewLayout 初始化（仅详情页含 #review-layout 时）
    // project.html 通过 Jinja2 注入 window.projectImages；currentLeaf 由 start-btn.dataset.leaf
    // 在上文已设置。reviewLayout 实例挂到 window 供 pollProgress / Task 7+ 访问。
    const reviewLayoutContainer = document.getElementById('review-layout');
    if (reviewLayoutContainer && typeof window.projectImages !== 'undefined') {
        try {
            const reviewLayout = new ReviewLayout(currentLeaf, window.projectImages, reviewLayoutContainer);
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
    if (currentLeaf) {
        pollProgress();
    }

    // V1.16.8 修复：用户离开页面期间任务可能已暂停，此时 lastPollTaskStatus 已变 paused，
    // 回到页面时 pollProgress 的 paused 分支被守卫挡住不会刷新。
    // 监听 visibilitychange：页面从隐藏变为可见时，若当前是 paused 状态，主动刷新一次
    // 让用户立即看到最新校对数据；同时播放提示音提醒用户任务已暂停等待校对。
    // 用 dataset 防止 DOMContentLoaded 多次触发时重复绑定。
    if (!document.dataset.v1_16_8_visibility_bound) {
        document.dataset.v1_16_8_visibility_bound = '1';
        document.addEventListener('visibilitychange', () => {
            if (document.visibilityState !== 'visible') return;
            if (!currentLeaf) return;
            // 仅在 paused 态补刷：running 态 pollTimer 仍在轮询无需补刷，
            // done/failed/cancelled 是终态数据不会变化。
            if (lastPollTaskStatus !== 'paused') return;
            refreshProject();
            playPauseBeep();
        });
    }

    // ESC 关闭 bbox modal 与目录浏览器与 OCR 校对模式
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            closeBboxModal();
            closeDirectoryBrowser();
            closeOcrReview();
            // V1.1.2 修复 1：ESC 关闭删除根目录确认 modal
            if (typeof closeDeleteRootModal === 'function') {
                closeDeleteRootModal();
            }
            // v1.1.5：ESC 关闭日志弹窗
            closeLogsModal();
        }
    });

    // V1.1.2 Task 11：点击外侧背景关闭 modal
    // 与 ESC 键互补，覆盖 5 个 modal：bbox / compare / ocr-review / directory-browser / roots-manager。
    // closeRootsManager 由 Task 3 提供，若 Task 3 尚未合并则跳过该行，避免 ReferenceError 阻断其余绑定。
    bindModalBackdropClick('bbox-modal', closeBboxModal);
    bindModalBackdropClick('compare-modal', closeCompareModal);
    bindModalBackdropClick('ocr-review-modal', closeOcrReview);
    bindModalBackdropClick('directory-browser-modal', closeDirectoryBrowser);
    if (typeof closeRootsManager === 'function') {
        bindModalBackdropClick('roots-manager-modal', closeRootsManager);
    }
    // V1.1.2 修复 1：删除根目录确认 modal 背景点击关闭
    if (typeof closeDeleteRootModal === 'function') {
        bindModalBackdropClick('delete-root-modal', closeDeleteRootModal);
    }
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

// ====================================================================
// === V1.1 Task 20/21/22/23：项目详情页阶段开关 / 重提取 / 嵌字调整 ===
// ====================================================================
//
// 实现要点：
// - 阶段开关面板（Task 20）：localStorage 全局持久化，不按项目区分。
//   7 个勾选状态（4 个 enabled + 3 个 pause_after）写入 localStorage，
//   打开项目时从 localStorage 恢复 UI，启动流水线时从 UI 读取。
// - 重提取（Task 21/22）：调用 POST /api/projects/{leaf}/reextract，单张传
//   image_path，全部传 all=true。成功后 refreshProject() 刷新块表。
// - 嵌字调整模式（Task 23）：在 compare-modal 内增加模式切换，「嵌字调整」
//   模式下叠加可拖拽 div 表示译文位置，拖拽结束调用 reembed 端点保存
//   embed_bbox；字体选择用文本输入（无 GET /api/fonts 端点）。

// 4 个流水线阶段 key，与后端 stage_switches 字典 key 对齐
const PROJECT_STAGES = ['extract', 'translate', 'embed', 'export'];

// localStorage key：阶段开关状态（全局，不按项目区分）
const STAGE_SWITCHES_KEY = 'stageSwitches';

// 从 localStorage 读取阶段开关状态（全局，不按项目区分）
function loadStageSwitches() {
    try {
        const raw = localStorage.getItem(STAGE_SWITCHES_KEY);
        if (!raw) return null;
        return JSON.parse(raw);
    } catch (e) {
        console.warn('读取阶段开关状态失败:', e);
        return null;
    }
}

// 保存阶段开关状态到 localStorage
function saveStageSwitches(switches) {
    try {
        localStorage.setItem(STAGE_SWITCHES_KEY, JSON.stringify(switches));
    } catch (e) {
        console.warn('保存阶段开关状态失败:', e);
    }
}

// 从 UI 读取阶段开关状态，构造 {stage: {enabled, pause_after}} 字典
function buildStageSwitchesFromUI() {
    const switches = {};
    document.querySelectorAll('.stage-switch-row').forEach(row => {
        const stage = row.dataset.stage;
        if (!stage) return;
        const enabledEl = row.querySelector('[data-field="enabled"]');
        const pauseEl = row.querySelector('[data-field="pause_after"]');
        switches[stage] = {
            enabled: enabledEl ? enabledEl.checked : true,
            pause_after: pauseEl ? pauseEl.checked : false,
        };
    });
    return switches;
}

// 初始化阶段开关面板：从 localStorage 恢复 UI 状态，绑定 change 事件
function initStageSwitchesPanel() {
    const panel = document.querySelector('.stage-switches-panel');
    if (!panel) return;  // 非项目详情页
    const startBtn = document.getElementById('start-btn');
    if (!startBtn) return;
    const leaf = startBtn.dataset.leaf;
    if (!leaf) return;
    currentLeaf = leaf;

    // 从 localStorage 恢复 UI 状态（无记录时用 HTML 默认值即不改）
    const saved = loadStageSwitches();
    if (saved) {
        document.querySelectorAll('.stage-switch-row').forEach(row => {
            const stage = row.dataset.stage;
            if (!stage || !saved[stage]) return;
            const enabledEl = row.querySelector('[data-field="enabled"]');
            const pauseEl = row.querySelector('[data-field="pause_after"]');
            if (enabledEl) enabledEl.checked = saved[stage].enabled;
            if (pauseEl) pauseEl.checked = saved[stage].pause_after;
        });
    }

    bindStageSwitchesChange(leaf);
}

// 绑定阶段开关 change 事件：切换后写入 localStorage 持久化
// 为什么独立函数：避免重复绑定（dataset.bound 标记，与 bindReextractButtons 一致），
// 并在任务运行中禁用，避免与流水线并发写入 project.json
function bindStageSwitchesChange(leaf) {
    const switches = document.querySelectorAll('.stage-switch-row input[type=checkbox]');
    if (switches.length === 0) return;

    // 任务运行中禁用
    if (pollTimer) {
        switches.forEach(sw => { sw.disabled = true; });
        return;
    }

    switches.forEach(sw => {
        // 用 dataset 标记已绑定，避免重复
        if (sw.dataset.bound === '1') return;
        sw.dataset.bound = '1';
        sw.addEventListener('change', () => {
            saveStageSwitches(buildStageSwitchesFromUI());
        });
    });
}

// 切换阶段开关禁用状态：任务运行中禁用，任务结束启用
// 为什么独立函数：pollProgress 内多处状态分支需要复用
function setStageSwitchesDisabled(disabled) {
    document.querySelectorAll('.stage-switch-row input[type=checkbox]').forEach(sw => {
        sw.disabled = disabled;
    });
}

// ====================================================================
// === V1.16：无字版项目嵌字面板 ===
// ====================================================================
//
// 实现要点：
// - 页面加载时调用 GET /api/projects/{leaf}/reference-candidates 拉取候选列表
//   填充下拉框，并根据响应体 current 字段回显已选中的无字版项目
// - 用户点击「应用」按钮：PUT /api/projects/{leaf}/reference-project 持久化
// - 用户点击「清除」按钮：PUT 同端点传 leaf=null 清除关联
// - 任务运行中禁用下拉框与按钮，避免与流水线并发写入 project.json
function initReferenceProjectPanel() {
    const panel = document.querySelector('.reference-project-panel');
    if (!panel) return;  // 非项目详情页
    const startBtn = document.getElementById('start-btn');
    if (!startBtn) return;
    const leaf = startBtn.dataset.leaf;
    if (!leaf) return;

    const selectEl = document.getElementById('reference-project-select');
    const applyBtn = document.getElementById('reference-project-apply');
    const clearBtn = document.getElementById('reference-project-clear');
    const statusEl = document.getElementById('reference-project-status');
    if (!selectEl || !applyBtn || !clearBtn || !statusEl) return;

    // 加载候选列表并回显当前选择
    const loadCandidates = async () => {
        try {
            const resp = await fetch(
                `/api/projects/${encodeURIComponent(leaf)}/reference-candidates`,
            );
            if (!resp.ok) {
                statusEl.textContent = '加载失败：' + resp.status;
                statusEl.className = 'reference-project-tip';
                selectEl.disabled = true;
                applyBtn.disabled = true;
                clearBtn.disabled = true;
                return;
            }
            const data = await resp.json();
            // 清空旧选项（保留占位）
            selectEl.innerHTML = '';
            // 占位项：未选择
            const placeholder = document.createElement('option');
            placeholder.value = '';
            placeholder.textContent = '（未选择）';
            selectEl.appendChild(placeholder);
            // 候选项
            (data.candidates || []).forEach(c => {
                const opt = document.createElement('option');
                opt.value = c.leaf;
                opt.textContent = `${c.leaf} (${c.image_count} 张${c.block_count ? `，${c.block_count} 块` : ''})`;
                selectEl.appendChild(opt);
            });
            // 回显当前已设置项
            if (data.current) {
                selectEl.value = data.current;
                statusEl.textContent = `已设置：${data.current}`;
                statusEl.className = 'reference-project-tip active';
            } else {
                selectEl.value = '';
                statusEl.textContent = data.candidates && data.candidates.length > 0
                    ? '未设置（选择后嵌字将从该项目读取底图）'
                    : '无可用候选项目';
                statusEl.className = 'reference-project-tip';
            }
            selectEl.disabled = false;
            applyBtn.disabled = false;
            clearBtn.disabled = !data.current;  // 无关联时禁用清除
        } catch (err) {
            statusEl.textContent = '加载失败：' + err.message;
            statusEl.className = 'reference-project-tip';
        }
    };

    applyBtn.addEventListener('click', async () => {
        const selected = selectEl.value;
        if (!selected) {
            showToast('请先选择无字版项目', 'warning');
            return;
        }
        applyBtn.disabled = true;
        try {
            const resp = await fetch(
                `/api/projects/${encodeURIComponent(leaf)}/reference-project`,
                {
                    method: 'PUT',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({leaf: selected}),
                },
            );
            if (resp.ok) {
                showToast(`已设置无字版项目：${selected}`, 'success');
                await loadCandidates();  // 重新加载以更新状态文本
            } else {
                const d = await resp.json().catch(() => ({}));
                showToast('设置失败: ' + formatError(d.detail), 'error');
            }
        } catch (err) {
            showToast('设置请求失败: ' + err.message, 'error');
        } finally {
            applyBtn.disabled = false;
        }
    });

    clearBtn.addEventListener('click', async () => {
        if (!confirm('确定清除无字版项目关联？后续嵌字将使用本项目原图。')) return;
        clearBtn.disabled = true;
        try {
            const resp = await fetch(
                `/api/projects/${encodeURIComponent(leaf)}/reference-project`,
                {
                    method: 'PUT',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({leaf: null}),
                },
            );
            if (resp.ok) {
                showToast('已清除无字版项目关联', 'success');
                await loadCandidates();
            } else {
                const d = await resp.json().catch(() => ({}));
                showToast('清除失败: ' + formatError(d.detail), 'error');
            }
        } catch (err) {
            showToast('清除请求失败: ' + err.message, 'error');
        } finally {
            clearBtn.disabled = false;
        }
    });

    loadCandidates();
}

// V1.16：任务运行中禁用无字版面板（与 setStageSwitchesDisabled 配合使用）
function setReferenceProjectPanelDisabled(disabled) {
    const selectEl = document.getElementById('reference-project-select');
    const applyBtn = document.getElementById('reference-project-apply');
    const clearBtn = document.getElementById('reference-project-clear');
    if (selectEl) selectEl.disabled = disabled;
    if (applyBtn) applyBtn.disabled = disabled;
    if (clearBtn) clearBtn.disabled = disabled;
}

// 绑定「重新提取此图」与「重新提取所有」按钮
function bindReextractButtons() {
    const singleBtn = document.getElementById('reextract-current-image-btn');
    if (singleBtn && singleBtn.dataset.bound !== '1') {
        singleBtn.dataset.bound = '1';
        singleBtn.addEventListener('click', async () => {
            if (!currentLeaf || !currentImagePath) {
                showToast('未指定图片', 'error');
                return;
            }
            if (!confirm('确定重新提取此图？当前图片的所有文字块将被替换。')) return;
            singleBtn.disabled = true;
            singleBtn.textContent = '提取中...';
            try {
                const resp = await fetch(
                    `/api/projects/${encodeURIComponent(currentLeaf)}/reextract`,
                    {
                        method: 'POST',
                        headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({image_path: currentImagePath}),
                    },
                );
                if (resp.ok) {
                    showToast('已重新提取', 'success');
                    closeBboxModal();
                    refreshProject();
                } else {
                    const d = await resp.json().catch(() => ({}));
                    showToast('重提取失败: ' + formatError(d.detail), 'error');
                }
            } catch (err) {
                showToast('重提取请求失败: ' + err.message, 'error');
            } finally {
                singleBtn.disabled = false;
                singleBtn.textContent = '重新提取此图';
            }
        });
    }

    const allBtn = document.getElementById('reextract-all-btn');
    if (allBtn && allBtn.dataset.bound !== '1') {
        allBtn.dataset.bound = '1';
        allBtn.addEventListener('click', async () => {
            if (!currentLeaf) {
                const startBtn = document.getElementById('start-btn');
                if (startBtn) currentLeaf = startBtn.dataset.leaf;
            }
            if (!currentLeaf) {
                showToast('未指定项目', 'error');
                return;
            }
            if (!confirm('确定重新提取所有图片？所有文字块将被替换，此操作可能较慢。')) return;
            allBtn.disabled = true;
            allBtn.textContent = '提取中...';
            showToast('正在重新提取所有图片...', 'info');
            try {
                const resp = await fetch(
                    `/api/projects/${encodeURIComponent(currentLeaf)}/reextract`,
                    {
                        method: 'POST',
                        headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({all: true}),
                    },
                );
                if (resp.ok) {
                    showToast('已重新提取所有图片', 'success');
                    refreshProject();
                } else {
                    const d = await resp.json().catch(() => ({}));
                    showToast('批量重提取失败: ' + formatError(d.detail), 'error');
                }
            } catch (err) {
                showToast('批量重提取请求失败: ' + err.message, 'error');
            } finally {
                allBtn.disabled = false;
                allBtn.textContent = '重新提取所有';
            }
        });
    }
}

// === 嵌字调整模式（Task 23）===
//
// 在 compare-modal 内增加「对比模式 / 嵌字调整模式」切换。嵌字调整模式下：
// - 显示嵌字后图片作为背景
// - 叠加可拖拽 div 表示每个 block 的译文位置（block.embed_bbox 优先，回退 bbox）
// - 拖拽结束后计算新 bbox（按图片原始像素坐标），调用 reembed 端点保存
// - 字体选择用文本输入（无 GET /api/fonts 端点，简化方案）
let embedAdjuster = null;

class EmbedAdjuster {
    constructor(leaf, imgPath) {
        this.leaf = leaf;
        this.imgPath = imgPath;
        this.stage = document.getElementById('embed-adjust-stage');
        this.emptyHint = document.getElementById('embed-adjust-empty');
        this.blocks = [];      // [{id, bbox, embed_bbox, translation}]
        this.img = null;       // 嵌字后图片 Image 对象
        this.scale = 1;        // 显示像素 / 原始像素
        this.dragging = null;  // {block, el, startMouse, startBbox}
        this.bound = false;
    }

    async load() {
        // 拉取项目数据，找到当前图片的所有 blocks
        const resp = await fetch(`/api/projects/${encodeURIComponent(this.leaf)}`);
        if (!resp.ok) throw new Error('加载项目失败');
        const data = await resp.json();
        const imgData = (data.images || []).find(i => i.path === this.imgPath);
        if (!imgData) {
            this._showEmpty('图片数据不存在');
            return;
        }
        this.blocks = (imgData.blocks || []).filter(b => b.translation);
        if (this.blocks.length === 0) {
            this._showEmpty('请先嵌字后再调整');
            return;
        }
        this._hideEmpty();
        await this._loadImage();
        this._render();
        this._bindDragEvents();
    }

    _showEmpty(msg) {
        if (this.emptyHint) {
            this.emptyHint.textContent = msg;
            this.emptyHint.style.display = 'block';
        }
        this.stage.innerHTML = '';
    }

    _hideEmpty() {
        if (this.emptyHint) this.emptyHint.style.display = 'none';
    }

    _loadImage() {
        return new Promise((resolve, reject) => {
            this.img = new Image();
            this.img.onload = () => resolve();
            this.img.onerror = () => reject(new Error('嵌字后图片加载失败'));
            // 嵌字后图片端点；若图片未嵌字会 404，调用方应保证在嵌字后调用
            this.img.src = `/api/projects/${encodeURIComponent(this.leaf)}/images/${encodeURIComponent(this.imgPath)}/embedded`;
        });
    }

    _render() {
        this.stage.innerHTML = '';
        // 计算缩放：最大宽 1000px / 最大高 70vh，保持宽高比
        const maxW = Math.min(window.innerWidth * 0.9, 1000);
        const maxH = window.innerHeight * 0.7;
        this.scale = Math.min(maxW / this.img.naturalWidth, maxH / this.img.naturalHeight, 1);
        const dispW = this.img.naturalWidth * this.scale;
        const dispH = this.img.naturalHeight * this.scale;

        const wrapper = document.createElement('div');
        wrapper.className = 'embed-adjust-wrapper';
        wrapper.style.position = 'relative';
        wrapper.style.width = dispW + 'px';
        wrapper.style.height = dispH + 'px';

        const bgImg = document.createElement('img');
        bgImg.src = this.img.src;
        bgImg.className = 'embed-adjust-bg';
        bgImg.style.width = dispW + 'px';
        bgImg.style.height = dispH + 'px';
        bgImg.draggable = false;
        wrapper.appendChild(bgImg);

        // 每个 block 叠加可拖拽 div
        this.blocks.forEach(block => {
            const bbox = block.embed_bbox || block.bbox;
            if (!bbox || bbox.length !== 4) return;
            const [x1, y1, x2, y2] = bbox;
            const div = document.createElement('div');
            div.className = 'embed-adjust-block';
            div.style.left = (x1 * this.scale) + 'px';
            div.style.top = (y1 * this.scale) + 'px';
            div.style.width = ((x2 - x1) * this.scale) + 'px';
            div.style.height = ((y2 - y1) * this.scale) + 'px';
            div.dataset.blockId = block.id;
            div.title = block.translation;

            // 块 ID 标签
            const label = document.createElement('span');
            label.className = 'embed-adjust-block-label';
            label.textContent = block.id.slice(-4);
            div.appendChild(label);

            // 字体路径输入（hover 显示）
            const fontInput = document.createElement('input');
            fontInput.type = 'text';
            fontInput.className = 'embed-adjust-font-input';
            fontInput.placeholder = '字体路径（可选）';
            fontInput.value = block.font_path || '';
            fontInput.title = '填写字体文件路径，回车提交';
            // 阻止 input 的 mousedown 冒泡到拖拽逻辑，避免点击输入框触发拖拽
            fontInput.addEventListener('mousedown', e => e.stopPropagation());
            fontInput.addEventListener('keydown', e => {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    this._saveFont(block, fontInput.value.trim());
                }
            });
            div.appendChild(fontInput);

            wrapper.appendChild(div);
        });

        this.stage.appendChild(wrapper);
    }

    _bindDragEvents() {
        if (this.bound) return;
        this.bound = true;
        // 事件挂在 stage 上做事件委托，避免每个 div 单独绑定
        this.stage.addEventListener('mousedown', (e) => this._onMouseDown(e));
        document.addEventListener('mousemove', (e) => this._onMouseMove(e));
        document.addEventListener('mouseup', (e) => this._onMouseUp(e));
    }

    _onMouseDown(e) {
        const target = e.target.closest('.embed-adjust-block');
        if (!target) return;
        // 点击 input 时不触发拖拽
        if (e.target.tagName === 'INPUT') return;
        const blockId = target.dataset.blockId;
        const block = this.blocks.find(b => b.id === blockId);
        if (!block) return;
        const bbox = block.embed_bbox || block.bbox;
        this.dragging = {
            block,
            el: target,
            startMouse: {x: e.clientX, y: e.clientY},
            startBbox: [...bbox],
        };
        target.classList.add('dragging');
        document.body.style.cursor = 'move';
        e.preventDefault();
    }

    _onMouseMove(e) {
        if (!this.dragging) return;
        const dx = (e.clientX - this.dragging.startMouse.x) / this.scale;
        const dy = (e.clientY - this.dragging.startMouse.y) / this.scale;
        const [ox1, oy1, ox2, oy2] = this.dragging.startBbox;
        // 限制拖拽范围在图片内
        let nx1 = ox1 + dx, ny1 = oy1 + dy;
        let nx2 = ox2 + dx, ny2 = oy2 + dy;
        const w = ox2 - ox1, h = oy2 - oy1;
        if (nx1 < 0) { nx1 = 0; nx2 = w; }
        if (ny1 < 0) { ny1 = 0; ny2 = h; }
        if (nx2 > this.img.naturalWidth) { nx2 = this.img.naturalWidth; nx1 = nx2 - w; }
        if (ny2 > this.img.naturalHeight) { ny2 = this.img.naturalHeight; ny1 = ny2 - h; }
        this.dragging.el.style.left = (nx1 * this.scale) + 'px';
        this.dragging.el.style.top = (ny1 * this.scale) + 'px';
        // 暂存新 bbox（整数像素），mouseup 时提交
        this.dragging.newBbox = [Math.round(nx1), Math.round(ny1), Math.round(nx2), Math.round(ny2)];
    }

    _onMouseUp(e) {
        if (!this.dragging) return;
        const {block, el, newBbox} = this.dragging;
        el.classList.remove('dragging');
        document.body.style.cursor = '';
        this.dragging = null;
        if (!newBbox) return;
        // 提交新 embed_bbox 到后端
        this._saveBbox(block, newBbox);
    }

    async _saveBbox(block, bbox) {
        try {
            const resp = await fetch(
                `/api/projects/${encodeURIComponent(this.leaf)}/blocks/${block.id}/reembed`,
                {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({embed_bbox: bbox}),
                },
            );
            if (resp.ok) {
                showToast(`块 ${block.id.slice(-4)} 位置已保存`, 'success');
                // 更新本地缓存，避免下次拖拽从旧位置开始
                block.embed_bbox = bbox;
            } else {
                const d = await resp.json().catch(() => ({}));
                showToast('保存失败: ' + formatError(d.detail), 'error');
            }
        } catch (err) {
            showToast('保存请求失败: ' + err.message, 'error');
        }
    }

    async _saveFont(block, fontPath) {
        if (!fontPath) {
            showToast('请输入字体路径', 'error');
            return;
        }
        try {
            const resp = await fetch(
                `/api/projects/${encodeURIComponent(this.leaf)}/blocks/${block.id}/reembed`,
                {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({font_path: fontPath}),
                },
            );
            if (resp.ok) {
                showToast(`块 ${block.id.slice(-4)} 字体已更新`, 'success');
                block.font_path = fontPath;
            } else {
                const d = await resp.json().catch(() => ({}));
                showToast('字体保存失败: ' + formatError(d.detail), 'error');
            }
        } catch (err) {
            showToast('字体保存请求失败: ' + err.message, 'error');
        }
    }

    destroy() {
        // stage 内事件随元素一起被 innerHTML='' 清空，无需手动解绑
        // document 级 mousemove/mouseup 监听在实例销毁后仍会触发，
        // 但 this.dragging 为 null 时直接 return，无副作用
        this.stage.innerHTML = '';
        this.bound = false;
    }
}

// 初始化嵌字调整模式切换
function initEmbedAdjustMode() {
    const compareBtn = document.getElementById('preview-mode-compare-btn');
    const adjustBtn = document.getElementById('preview-mode-adjust-btn');
    if (!compareBtn || !adjustBtn) return;  // 非项目详情页

    compareBtn.addEventListener('click', () => switchPreviewMode('compare'));
    adjustBtn.addEventListener('click', () => switchPreviewMode('adjust'));

    // 包装 closeCompareModal：关闭时重置为对比模式并销毁 EmbedAdjuster
    const origClose = window.closeCompareModal;
    window.closeCompareModal = function() {
        if (embedAdjuster) {
            embedAdjuster.destroy();
            embedAdjuster = null;
        }
        switchPreviewMode('compare', /*force*/ true);
        origClose();
    };
}

// 切换预览模式：compare 显示对比滑块，adjust 显示嵌字调整器
function switchPreviewMode(mode, force) {
    const compareBtn = document.getElementById('preview-mode-compare-btn');
    const adjustBtn = document.getElementById('preview-mode-adjust-btn');
    const slider = document.getElementById('compare-slider-container');
    const adjustContainer = document.getElementById('embed-adjust-container');
    if (!compareBtn || !adjustBtn) return;

    // 已是当前模式且非强制重置，跳过
    if (!force && compareBtn.classList.contains('active') && mode === 'compare') return;
    if (!force && adjustBtn.classList.contains('active') && mode === 'adjust') return;

    if (mode === 'compare') {
        compareBtn.classList.add('active');
        adjustBtn.classList.remove('active');
        if (slider) slider.style.display = '';
        if (adjustContainer) adjustContainer.style.display = 'none';
        if (embedAdjuster) {
            embedAdjuster.destroy();
            embedAdjuster = null;
        }
    } else if (mode === 'adjust') {
        compareBtn.classList.remove('active');
        adjustBtn.classList.add('active');
        if (slider) slider.style.display = 'none';
        if (adjustContainer) adjustContainer.style.display = '';
        // 懒加载 EmbedAdjuster
        if (!currentLeaf || !currentImagePath) {
            showToast('未指定图片', 'error');
            return;
        }
        if (embedAdjuster) embedAdjuster.destroy();
        embedAdjuster = new EmbedAdjuster(currentLeaf, currentImagePath);
        embedAdjuster.load().catch(err => {
            showToast('加载嵌字调整失败: ' + err.message, 'error');
            if (embedAdjuster) {
                embedAdjuster.destroy();
                embedAdjuster = null;
            }
        });
    }
}

// ====================================================================
// === V1.1 Task 24：设置页导出命名配置表单 ===
// ====================================================================
//
// 与全局流水线配置分离：导出命名配置走独立的 GET/PUT /api/config/export
// 端点（Task 14）。本函数负责：
// 1. 进入设置页时拉取当前配置并回填两个字段（prefix / suffix）
// 2. 点击「保存导出配置」按钮时 PUT 新值，根据响应更新状态指示器
// 函数内部用 #export-prefix 元素存在性守卫，非设置页直接 return。

async function initExportConfigForm() {
    const prefixInput = document.getElementById('export-prefix');
    const suffixInput = document.getElementById('export-suffix');
    const saveBtn = document.getElementById('save-export-config-btn');
    const statusEl = document.getElementById('export-config-status');

    // 非设置页：元素不存在，直接跳过
    if (!prefixInput || !saveBtn || !statusEl) return;

    // 加载当前配置并回填
    try {
        const resp = await fetch('/api/config/export');
        if (resp.ok) {
            const cfg = await resp.json();
            prefixInput.value = cfg.prefix || '';
            suffixInput.value = cfg.suffix || '';
        }
    } catch (err) {
        // 网络错误不阻塞表单初始化，用户仍可填写后保存
        console.error('加载导出配置失败', err);
    }

    // 保存按钮点击：PUT 新值，根据响应更新状态指示器
    saveBtn.addEventListener('click', async () => {
        const payload = {
            prefix: prefixInput.value,
            suffix: suffixInput.value,
        };
        saveBtn.disabled = true;
        statusEl.textContent = '保存中...';
        statusEl.className = 'save-status save-status-saving';
        try {
            const resp = await fetch('/api/config/export', {
                method: 'PUT',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(payload),
            });
            if (resp.ok) {
                // 用后端返回值回填，确保持久化后的真实值显示给用户
                const cfg = await resp.json();
                prefixInput.value = cfg.prefix || '';
                suffixInput.value = cfg.suffix || '';
                statusEl.textContent = '已保存';
                statusEl.className = 'save-status save-status-saved';
                showToast('导出配置已保存', 'success');
                setTimeout(() => {
                    statusEl.textContent = '';
                    statusEl.className = 'save-status';
                }, 2000);
            } else {
                const d = await resp.json();
                statusEl.textContent = '保存失败: ' + formatError(d.detail);
                statusEl.className = 'save-status save-status-error';
                showToast('保存失败: ' + formatError(d.detail), 'error');
            }
        } catch (err) {
            // fetch 抛错（网络中断等）：显示失败状态
            statusEl.textContent = '保存失败';
            statusEl.className = 'save-status save-status-error';
            showToast('保存失败', 'error');
        } finally {
            saveBtn.disabled = false;
        }
    });
}

// ====================================================================
// === V1.1.3 Task 6：校正界面分屏布局 ReviewLayout ===
// ====================================================================
//
// 实现要点：
// - 上半区缩略图条带：分页渲染（pageSize 可调），点击切图
// - 下半区左大图：Canvas 2D 绘制原图 + bbox 矩形（高亮块蓝色，其余红色）
// - 下半区右侧块表：textarea blur 复用 patchBlock 保存 OCR/译文
// - 图片 URL 复用现有 GET /api/projects/{leaf}/images/{img_path}/preview?show_bbox=false
//   端点（routes/images.py），未引入 ?thumb=true 端点；缩略图由浏览器 CSS 缩放
// - canvas 仅渲染，不绑定交互（画框创建块/拖拽调整 bbox 由 Task 7+ 添加）
// - toolbar 事件用 dataset.bound='1' 去重，避免 render() 多次调用重复绑定

class ReviewLayout {
    constructor(leaf, images, container) {
        this.leaf = leaf;
        this.images = images;  // 后端返回的 images_data 数组，每项含 path/width/height/blocks
        this.container = container;  // #review-layout DOM 元素
        this.currentPage = 0;
        this.pageSize = 10;
        this.selectedImage = null;  // 当前选中的 image 对象
        this.selectedBlockId = null;  // 当前高亮的 block_id
        this.readonly = false;  // 任务运行中为 true
        this.canvas = document.getElementById('review-canvas');
        this.ctx = this.canvas.getContext('2d');
        this.imageCache = new Map();  // image_path -> HTMLImageElement
        this.scale = 1;  // 当前 canvas 缩放比例
        // Task 9：拖动状态。mousedown 分流：命中块→拖动，未命中→忽略
        this.draggedBlockId = null;  // 拖动中的 block_id
        this.dragStartMouse = null;  // 拖动起点鼠标坐标 {x, y}
        this.dragStartBbox = null;   // 拖动起点 bbox（图片像素坐标）
        // v1.1.5：右键新建块状态
        this.pendingCreatePos = null;  // 右键点击位置（图片像素坐标 {x, y}）
        this.contextMenuPos = null;    // 右键菜单显示的视口坐标 {x, y}
    }

    render() {
        if (this.images.length === 0) {
            this.container.querySelector('#review-thumbnails').innerHTML = '<p class="empty-tip">暂无图片</p>';
            this.container.querySelector('#review-blocks-list').innerHTML = '';
            return;
        }
        this.renderThumbnails();
        // 默认选中第一张图（或保持当前选中）
        if (!this.selectedImage || !this.images.find(i => i.path === this.selectedImage.path)) {
            this.selectedImage = this.images[0];
        }
        this.renderMain();
        this.renderSidebar();
        this.bindToolbarEvents();
    }

    renderThumbnails() {
        const container = this.container.querySelector('#review-thumbnails');
        const template = document.getElementById('review-thumb-template');
        const totalPages = Math.ceil(this.images.length / this.pageSize);
        if (this.currentPage >= totalPages) this.currentPage = totalPages - 1;
        if (this.currentPage < 0) this.currentPage = 0;

        const start = this.currentPage * this.pageSize;
        const end = Math.min(start + this.pageSize, this.images.length);
        container.innerHTML = '';

        for (let i = start; i < end; i++) {
            const img = this.images[i];
            const node = template.content.cloneNode(true);
            const thumb = node.querySelector('.review-thumb');
            thumb.dataset.imgPath = img.path;
            thumb.dataset.pageIdx = i;
            if (this.selectedImage && this.selectedImage.path === img.path) {
                thumb.classList.add('active');
            }
            const imgEl = node.querySelector('img');
            // 复用现有 /preview?show_bbox=false 端点（routes/images.py），
            // 浏览器通过 CSS 限制显示尺寸实现缩略图效果
            imgEl.src = `/api/projects/${this.leaf}/images/${img.path}/preview?show_bbox=false`;
            imgEl.alt = img.path;
            node.querySelector('.review-thumb-name').textContent = img.path.split('/').pop();
            node.querySelector('.review-thumb-block-count').textContent = `${img.blocks.length} 块`;
            thumb.addEventListener('click', () => {
                this.selectedImage = img;
                this.renderThumbnails();  // 更新 active 状态
                this.renderMain();
                this.renderSidebar();
            });
            container.appendChild(node);
        }

        // 更新分页信息
        const info = this.container.querySelector('#review-page-info');
        if (info) info.textContent = `第 ${this.currentPage + 1} / ${totalPages} 页`;
    }

    async renderMain() {
        if (!this.selectedImage) return;
        const img = this.selectedImage;
        const infoEl = this.container.querySelector('#review-canvas-info');
        infoEl.textContent = `${img.path} (${img.width}x${img.height}, ${img.blocks.length} 块)`;

        // 加载原图（带缓存）
        const htmlImg = await this._loadImage(img.path);
        const container = this.container.querySelector('#review-canvas-container');
        const maxW = container.clientWidth - 24;  // 减去 padding
        const maxH = container.clientHeight - 24;
        // v1.1.4 优化 3：上限从 1 放宽到 1.2，让原本就较小的图片也能略微放大便于校正
        this.scale = Math.min(maxW / htmlImg.width, maxH / htmlImg.height, 1.2);
        this.canvas.width = htmlImg.width * this.scale;
        this.canvas.height = htmlImg.height * this.scale;
        this.canvas.dataset.scale = this.scale;
        this.canvas.dataset.imgPath = img.path;

        // 绘制
        this.ctx.drawImage(htmlImg, 0, 0, this.canvas.width, this.canvas.height);
        img.blocks.forEach(block => {
            this._drawBlock(block, block.id === this.selectedBlockId ? 'highlight' : 'normal');
        });

        // Task 7：canvas 点击命中块后高亮，并同步联动右侧块表行
        // 用 dataset.boundClick 去重保护，避免 renderMain 多次调用重复绑定导致多次触发
        if (!this.canvas.dataset.boundClick) {
            this.canvas.dataset.boundClick = '1';
            this.canvas.addEventListener('click', (e) => {
                if (!this.selectedImage) return;
                // 用 getBoundingClientRect 计算相对坐标，比 offsetX/Y 跨浏览器更稳定
                const rect = this.canvas.getBoundingClientRect();
                const mx = e.clientX - rect.left;
                const my = e.clientY - rect.top;
                const blocks = this.selectedImage.blocks;
                let hit = null;
                for (const block of blocks) {
                    const [x1, y1, x2, y2] = block.bbox;
                    if (
                        x1 * this.scale <= mx && mx <= x2 * this.scale &&
                        y1 * this.scale <= my && my <= y2 * this.scale
                    ) {
                        hit = block;
                        break;
                    }
                }
                if (hit) {
                    this.selectedBlockId = hit.id;
                    this.renderMain();
                    this.highlightSidebarRow(hit.id);
                } else {
                    this.selectedBlockId = null;
                    this.renderMain();
                    this.container.querySelectorAll('.review-block-row.highlighted')
                        .forEach(row => row.classList.remove('highlighted'));
                }
            });
        }
        // Task 8/9：绑定画框（mousedown 起点未命中块）与拖动（命中块）鼠标事件
        // 放在 click 事件绑定之后，用 dataset.boundMouse 去重保护，仅绑定一次
        this._bindCanvasMouseEvents();
    }

    _loadImage(path) {
        return new Promise((resolve, reject) => {
            if (this.imageCache.has(path)) {
                resolve(this.imageCache.get(path));
                return;
            }
            const img = new Image();
            img.onload = () => {
                this.imageCache.set(path, img);
                resolve(img);
            };
            img.onerror = reject;
            img.src = `/api/projects/${this.leaf}/images/${path}/preview?show_bbox=false`;
        });
    }

    _drawBlock(block, mode) {
        const [x1, y1, x2, y2] = block.bbox;
        const sx1 = x1 * this.scale;
        const sy1 = y1 * this.scale;
        const sw = (x2 - x1) * this.scale;
        const sh = (y2 - y1) * this.scale;
        if (mode === 'highlight') {
            this.ctx.strokeStyle = '#2196f3';
            this.ctx.lineWidth = 3;
            this.ctx.fillStyle = 'rgba(33, 150, 243, 0.2)';
        } else {
            this.ctx.strokeStyle = '#f44336';
            this.ctx.lineWidth = 2;
            this.ctx.fillStyle = 'rgba(244, 67, 54, 0.1)';
        }
        this.ctx.fillRect(sx1, sy1, sw, sh);
        this.ctx.strokeRect(sx1, sy1, sw, sh);
        // 块 ID 标签
        this.ctx.fillStyle = 'rgba(0, 0, 0, 0.7)';
        this.ctx.fillRect(sx1, sy1 - 16, 60, 14);
        this.ctx.fillStyle = 'white';
        this.ctx.font = '10px monospace';
        this.ctx.fillText(block.id, sx1 + 2, sy1 - 4);
    }

    _hitTestBlock(mx, my) {
        // 用途：检测图片像素坐标 (mx, my) 是否命中某块 bbox
        // 参数 mx/my 是图片像素坐标（已除 scale，与 block.bbox 同坐标系）
        // 用于 mousedown 时判断起点是否落在已有块内，以决定进入画框模式或拖动模式
        if (!this.selectedImage) return null;
        for (const block of this.selectedImage.blocks) {
            const [x1, y1, x2, y2] = block.bbox;
            if (x1 <= mx && mx <= x2 && y1 <= my && my <= y2) {
                return block;
            }
        }
        return null;
    }

    renderSidebar() {
        if (!this.selectedImage) {
            this.container.querySelector('#review-blocks-list').innerHTML = '';
            return;
        }
        const blocks = this.selectedImage.blocks;
        const list = this.container.querySelector('#review-blocks-list');
        const template = document.getElementById('review-block-row-template');
        list.innerHTML = '';

        blocks.forEach(block => {
            const node = template.content.cloneNode(true);
            const row = node.querySelector('.review-block-row');
            row.dataset.blockId = block.id;
            if (block.id === this.selectedBlockId) row.classList.add('highlighted');

            node.querySelector('.review-block-id').textContent = block.id;
            const statusBadge = node.querySelector('.review-block-status');
            statusBadge.textContent = STATUS_CN[block.status] || block.status;
            statusBadge.className = 'review-block-status badge badge-' + block.status;

            const ocrTextarea = node.querySelector('.review-block-ocr');
            ocrTextarea.value = block.text || '';
            const transTextarea = node.querySelector('.review-block-translation');
            transTextarea.value = block.translation || '';

            // textarea blur 自动保存（复用现有 patchBlock 逻辑）
            ocrTextarea.addEventListener('blur', () => {
                patchBlock(block.id, 'text', ocrTextarea.value);
            });
            transTextarea.addEventListener('blur', () => {
                patchBlock(block.id, 'translation', transTextarea.value);
            });

            // 删除按钮
            const delBtn = node.querySelector('.delete-block-btn');
            delBtn.dataset.blockId = block.id;
            // V1.17：readonly 状态显式控制 disabled 与 display，避免节点复用或
            // 陈旧 this.readonly 残留导致按钮显隐与 task_status 不一致。
            delBtn.disabled = this.readonly;
            delBtn.style.display = this.readonly ? 'none' : '';
            // Task 10：绑定 click 事件，调用抽取出的 _deleteBlock 方法
            // （与 Del 键快捷删除复用同一逻辑）；delBtn 是 template.content.cloneNode
            // 后的实例，必须在 list.appendChild 前绑定，否则事件丢失
            delBtn.addEventListener('click', () => this._deleteBlock(block.id));

            // 单块 OCR / 翻译按钮：readonly 模式下与删除按钮一并隐藏，
            // 避免任务运行中触发单块重算与流水线竞争
            const reocrBtn = node.querySelector('.reocr-block-btn');
            const retranslateBtn = node.querySelector('.retranslate-block-btn');
            reocrBtn.disabled = this.readonly;
            retranslateBtn.disabled = this.readonly;
            reocrBtn.style.display = this.readonly ? 'none' : '';
            retranslateBtn.style.display = this.readonly ? 'none' : '';
            reocrBtn.addEventListener('click', () => this.reocrBlock(block.id));
            retranslateBtn.addEventListener('click', () => this.retranslateBlock(block.id));

            // Task 7：行 click 事件触发 canvas 高亮联动
            // 排除 textarea/button 区域，避免影响编辑与删除按钮的默认行为
            row.addEventListener('click', (e) => {
                if (e.target.tagName === 'TEXTAREA' || e.target.tagName === 'BUTTON') return;
                this.selectedBlockId = block.id;
                this.highlightCanvasBlock(block.id);
            });

            list.appendChild(node);
        });
    }

    highlightSidebarRow(blockId) {
        // 让右侧块表的指定 block 行高亮 + 自动滚动到可见区域
        // 触发场景：点击 canvas 上的块时，同步高亮对应行
        const rows = this.container.querySelectorAll('.review-block-row');
        rows.forEach(row => row.classList.remove('highlighted'));
        for (const row of rows) {
            if (row.dataset.blockId === String(blockId)) {
                row.classList.add('highlighted');
                // 平滑滚动到可见区域，避免在长列表中手动翻找
                row.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
                break;
            }
        }
    }

    highlightCanvasBlock(blockId) {
        // 重绘 canvas，让指定 block 显示为蓝色高亮边框，其他块红色
        // 触发场景：点击右侧块表行时，同步高亮 canvas 上对应块
        this.selectedBlockId = blockId;
        this.renderMain();
        // 可选：滚动 canvas 容器到该块的位置，便于在长图上立刻看到高亮块
        const img = this.selectedImage;
        if (!img) return;
        const block = img.blocks.find(b => b.id === blockId);
        if (!block) return;
        const [, y1, , y2] = block.bbox;
        const container = this.container.querySelector('#review-canvas-container');
        if (!container) return;
        // canvas 内坐标（已缩放）：用 bbox 中心点作为滚动目标
        const centerY = (y1 + y2) / 2 * this.scale;
        // 仅在容器可滚动时滚动，避免无滚动条场景下的无效操作
        if (container.scrollHeight > container.clientHeight) {
            container.scrollTo({
                top: Math.max(0, centerY - container.clientHeight / 2),
                behavior: 'smooth',
            });
        }
    }

    _bindCanvasMouseEvents() {
        // Task 9：给 canvas 绑定拖动事件；v1.1.5 新增 contextmenu 右键菜单
        // 用 dataset.boundMouse 去重保护，避免 renderMain 多次调用导致重复绑定
        if (this.canvas.dataset.boundMouse) return;
        this.canvas.dataset.boundMouse = '1';
        this.canvas.addEventListener('mousedown', (e) => this.onMouseDown(e));
        this.canvas.addEventListener('mousemove', (e) => this.onMouseMove(e));
        this.canvas.addEventListener('mouseup', (e) => this.onMouseUp(e));
        this.canvas.addEventListener('contextmenu', (e) => this._onContextMenu(e));
    }

    onMouseDown(e) {
        // 任务运行中禁用拖动，避免修改正在处理的块
        if (this.readonly) return;
        if (e.button !== 0) return;  // 仅响应左键
        const rect = this.canvas.getBoundingClientRect();
        // 转换为图片像素坐标（与 block.bbox 同坐标系），便于 _hitTestBlock 命中判断
        const mx = (e.clientX - rect.left) / this.scale;
        const my = (e.clientY - rect.top) / this.scale;
        const hit = this._hitTestBlock(mx, my);
        if (hit) {
            // 进入拖动模式：记录起点鼠标坐标与原 bbox，mousemove 时计算位移
            this.draggedBlockId = hit.id;
            this.dragStartMouse = { x: mx, y: my };
            this.dragStartBbox = [...hit.bbox];
            this.canvas.style.cursor = 'grabbing';
        }
    }

    onMouseMove(e) {
        if (!this.draggedBlockId) return;
        const rect = this.canvas.getBoundingClientRect();
        const mx = (e.clientX - rect.left) / this.scale;
        const my = (e.clientY - rect.top) / this.scale;

        // 拖动模式：计算位移，临时更新本地 block.bbox 让 renderMain 显示新位置
        const dx = mx - this.dragStartMouse.x;
        const dy = my - this.dragStartMouse.y;
        const newBbox = [
            this.dragStartBbox[0] + dx,
            this.dragStartBbox[1] + dy,
            this.dragStartBbox[2] + dx,
            this.dragStartBbox[3] + dy,
        ];
        const block = this.selectedImage.blocks.find(b => b.id === this.draggedBlockId);
        if (block) block.bbox = newBbox;
        this.renderMain();  // 重绘让被拖块视觉跟随鼠标
    }

    async onMouseUp(e) {
        if (!this.draggedBlockId) return;
        const rect = this.canvas.getBoundingClientRect();
        const mx = (e.clientX - rect.left) / this.scale;
        const my = (e.clientY - rect.top) / this.scale;

        // 拖动结束：持久化新 bbox
        const block = this.selectedImage.blocks.find(b => b.id === this.draggedBlockId);
        if (block) {
            const dx = mx - this.dragStartMouse.x;
            const dy = my - this.dragStartMouse.y;
            // 取整避免浮点误差，与后端 int 坐标一致
            const newBbox = [
                Math.round(this.dragStartBbox[0] + dx),
                Math.round(this.dragStartBbox[1] + dy),
                Math.round(this.dragStartBbox[2] + dx),
                Math.round(this.dragStartBbox[3] + dy),
            ];
            // 拖动距离 > 1px 才持久化，避免单击误触发送无效 PATCH
            const moved = Math.abs(dx) > 1 || Math.abs(dy) > 1;
            if (moved) {
                try {
                    await patchBlock(block.id, 'bbox', newBbox);
                    showToast('块位置已保存', 'success');
                } catch (err) {
                    // catch 具体的 fetch reject（patchBlock 内部 reject 的 Error），
                    // 不是兜底吞掉所有异常，而是处理网络/后端校验失败并回滚
                    showToast('保存失败: ' + err.message, 'error');
                    block.bbox = this.dragStartBbox;  // 回滚到拖动前位置
                    this.renderMain();
                }
            }
        }
        this.draggedBlockId = null;
        this.dragStartMouse = null;
        this.dragStartBbox = null;
        this.canvas.style.cursor = '';
    }

    _onContextMenu(e) {
        // v1.1.5：canvas 右键显示自定义菜单，阻止浏览器默认菜单
        if (!this.selectedImage) return;
        if (this.readonly) return;
        e.preventDefault();
        const rect = this.canvas.getBoundingClientRect();
        const mx = (e.clientX - rect.left) / this.scale;
        const my = (e.clientY - rect.top) / this.scale;
        this.pendingCreatePos = { x: mx, y: my };
        this.contextMenuPos = { x: e.clientX, y: e.clientY };
        this._showContextMenu(e.clientX, e.clientY);
    }

    _showContextMenu(x, y) {
        const menu = document.getElementById('review-context-menu');
        if (!menu) return;
        menu.style.display = 'block';
        menu.style.left = x + 'px';
        menu.style.top = y + 'px';
        // 绑定一次性事件：点击「新建文字块」打开 modal，点击其他地方关闭菜单
        if (!menu.dataset.bound) {
            menu.dataset.bound = '1';
            menu.querySelector('#context-menu-create-block').addEventListener('click', () => {
                this._hideContextMenu();
                if (this.pendingCreatePos) {
                    this._showCreateBlockModal(this.pendingCreatePos.x, this.pendingCreatePos.y);
                }
            });
            menu.addEventListener('mouseleave', () => this._hideContextMenu());
        }
        // 点击页面其他区域关闭菜单
        const closeHandler = (evt) => {
            if (!menu.contains(evt.target)) {
                this._hideContextMenu();
                document.removeEventListener('click', closeHandler);
            }
        };
        // 使用 setTimeout 避免当前 click 事件立即触发关闭
        setTimeout(() => document.addEventListener('click', closeHandler), 0);
    }

    _hideContextMenu() {
        const menu = document.getElementById('review-context-menu');
        if (menu) menu.style.display = 'none';
    }

    _computeNextBlockId() {
        // v1.1.5：计算当前图片已有块的最大编号 +1，返回三位数补零字符串
        if (!this.selectedImage || !this.selectedImage.blocks.length) return '001';
        let maxIdx = -1;
        for (const block of this.selectedImage.blocks) {
            try {
                maxIdx = Math.max(maxIdx, parseInt(block.id.split('_').pop(), 10));
            } catch (err) {
                // 解析失败的 id 跳过
            }
        }
        const next = Math.max(0, maxIdx + 1);
        return String(next).padStart(3, '0');
    }

    _showCreateBlockModal(x, y) {
        // v1.1.5：右键菜单触发，弹出编号输入框，默认值为最大编号 +1
        this.pendingCreatePos = { x, y };
        const modal = document.getElementById('create-block-modal');
        if (!modal) return;
        modal.style.display = 'flex';
        const pathEl = document.getElementById('create-block-img-path');
        if (pathEl) pathEl.textContent = this.selectedImage ? this.selectedImage.path : '';
        const idInput = document.getElementById('create-block-id-input');
        if (idInput) idInput.value = this._computeNextBlockId();
        // 自动聚焦编号输入框
        if (idInput) setTimeout(() => idInput.focus(), 0);
        this.bindCreateBlockModalEvents();
    }

    _closeCreateBlockModal() {
        // 关闭 #create-block-modal 并清空待处理位置
        this.pendingCreatePos = null;
        const modal = document.getElementById('create-block-modal');
        if (modal) modal.style.display = 'none';
        const idInput = document.getElementById('create-block-id-input');
        if (idInput) idInput.value = '';
    }

    bindCreateBlockModalEvents() {
        // v1.1.5：给 #create-block-modal 内确定/取消按钮绑定事件，用 dataset.bound 去重保护
        const modal = document.getElementById('create-block-modal');
        if (!modal || modal.dataset.bound) return;
        modal.dataset.bound = '1';

        const confirmBtn = document.getElementById('create-block-confirm-btn');
        if (confirmBtn) {
            confirmBtn.addEventListener('click', async () => {
                if (!this.pendingCreatePos || !this.selectedImage || !this.selectedImage.path) {
                    showToast('创建块失败: 未选择图片', 'error');
                    return;
                }
                const idInput = document.getElementById('create-block-id-input');
                const blockId = idInput ? idInput.value.trim() : '';
                if (!blockId) {
                    showToast('请输入编号', 'error');
                    return;
                }
                const { x, y } = this.pendingCreatePos;
                const img = this.selectedImage;
                const half = 50;
                let x1 = Math.round(x - half);
                let y1 = Math.round(y - half);
                let x2 = Math.round(x + half);
                let y2 = Math.round(y + half);
                // 限制在图片边界内，保证宽度/高度 ≥ 12（后端要求 >10）
                x1 = Math.max(0, x1);
                y1 = Math.max(0, y1);
                x2 = Math.min(img.width, x2);
                y2 = Math.min(img.height, y2);
                if (x2 - x1 <= 10) x2 = Math.min(img.width, x1 + 12);
                if (y2 - y1 <= 10) y2 = Math.min(img.height, y1 + 12);
                try {
                    const createResp = await fetch(`/api/projects/${currentLeaf}/blocks`, {
                        method: 'POST',
                        headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({
                            image_path: this.selectedImage.path,
                            block_id: blockId,
                            bbox: [x1, y1, x2, y2],
                            text: ''
                        })
                    });
                    if (!createResp.ok) {
                        const d = await createResp.json().catch(() => ({}));
                        throw new Error(formatError(d.detail) || '创建块失败');
                    }
                    this._closeCreateBlockModal();
                    showToast('新块已创建', 'success');
                    await refreshProject();
                    // v1.1.5 修复：refreshProject 已更新 window.projectImages，
                    // 这里重新同步 ReviewLayout 的 images / selectedImage 引用，
                    // 否则 selectedImage 仍指向旧对象，renderSidebar 拿不到新块
                    if (window.projectImages) {
                        this.images = window.projectImages;
                        const currentPath = this.selectedImage ? this.selectedImage.path : null;
                        this.selectedImage = this.images.find(i => i.path === currentPath) || this.images[0];
                    }
                    this.renderMain();
                    this.renderSidebar();
                } catch (err) {
                    showToast('创建块失败: ' + err.message, 'error');
                }
            });
        }

        const cancelBtn = document.getElementById('create-block-cancel-btn');
        if (cancelBtn) {
            cancelBtn.addEventListener('click', () => {
                this._closeCreateBlockModal();
            });
        }

        // 回车确认
        const idInput = document.getElementById('create-block-id-input');
        if (idInput) {
            idInput.addEventListener('keydown', (e) => {
                if (e.key === 'Enter') {
                    if (confirmBtn) confirmBtn.click();
                } else if (e.key === 'Escape') {
                    this._closeCreateBlockModal();
                }
            });
        }

        // ESC 关闭 create-block-modal
        if (!modal.dataset.boundEsc) {
            modal.dataset.boundEsc = '1';
            document.addEventListener('keydown', (e) => {
                if (e.key === 'Escape' && modal.style.display !== 'none') {
                    this._closeCreateBlockModal();
                }
            });
        }
    }

    // v1.1.5：抽取删除块逻辑，供 delBtn click 与 Del 键快捷删除复用
    // 流程：confirm 确认 → DELETE 端点 → 本地移除 → 同步 window.projectImages → 重绘
    // blockId 不存在或 selectedImage 缺失时直接返回，避免无效请求
    async _deleteBlock(blockId) {
        if (!blockId || this.readonly || !this.selectedImage) return;
        if (!confirm('确认删除该块？此操作不可撤销')) return;
        try {
            const resp = await fetch(`/api/projects/${this.leaf}/blocks/${blockId}`, { method: 'DELETE' });
            if (!resp.ok) {
                // json 解析失败时回退为空对象，仅此窄场景允许 .catch
                const data = await resp.json().catch(() => ({}));
                throw new Error(data.detail || `HTTP ${resp.status}`);
            }
            // 从本地数据移除并重绘
            const img = this.selectedImage;
            img.blocks = img.blocks.filter(b => b.id !== blockId);
            // 同步全局 window.projectImages 中的对应 image
            const globalImg = window.projectImages.find(i => i.path === img.path);
            if (globalImg) globalImg.blocks = img.blocks;
            // 删除的是当前选中块时清空选中态，避免后续 Del 键重复触发
            if (this.selectedBlockId === blockId) this.selectedBlockId = null;
            this.renderMain();
            this.renderSidebar();
            showToast('块已删除', 'success');
        } catch (err) {
            showToast('删除失败: ' + err.message, 'error');
        }
    }

    bindToolbarEvents() {
        const pageSizeInput = this.container.querySelector('#review-page-size');
        if (pageSizeInput && !pageSizeInput.dataset.bound) {
            pageSizeInput.dataset.bound = '1';
            pageSizeInput.addEventListener('change', () => {
                const v = parseInt(pageSizeInput.value, 10);
                if (v >= 5 && v <= 50) {
                    this.pageSize = v;
                    this.currentPage = 0;
                    this.renderThumbnails();
                }
            });
        }
        const prevBtn = this.container.querySelector('#review-prev-page');
        if (prevBtn && !prevBtn.dataset.bound) {
            prevBtn.dataset.bound = '1';
            prevBtn.addEventListener('click', () => {
                if (this.currentPage > 0) {
                    this.currentPage--;
                    this.renderThumbnails();
                }
            });
        }
        const nextBtn = this.container.querySelector('#review-next-page');
        if (nextBtn && !nextBtn.dataset.bound) {
            nextBtn.dataset.bound = '1';
            nextBtn.addEventListener('click', () => {
                const totalPages = Math.ceil(this.images.length / this.pageSize);
                if (this.currentPage < totalPages - 1) {
                    this.currentPage++;
                    this.renderThumbnails();
                }
            });
        }
        // v1.1.5：批量重新 OCR / 重新翻译按钮
        const reocrBtn = this.container.querySelector('#batch-reocr-btn');
        if (reocrBtn && !reocrBtn.dataset.bound) {
            reocrBtn.dataset.bound = '1';
            reocrBtn.addEventListener('click', () => this.batchReocr());
        }
        const retranslateBtn = this.container.querySelector('#batch-retranslate-btn');
        if (retranslateBtn && !retranslateBtn.dataset.bound) {
            retranslateBtn.dataset.bound = '1';
            retranslateBtn.addEventListener('click', () => this.batchRetranslate());
        }
        // v1.1.5：Del 键删除当前选中块
        // 守卫条件：selectedBlockId 存在 + 焦点不在 textarea/input（避免编辑译文时误删）
        // 用 dataset.boundDel 去重保护，bindToolbarEvents 可能被多次调用
        if (!this.container.dataset.boundDel) {
            this.container.dataset.boundDel = '1';
            document.addEventListener('keydown', (e) => {
                if (e.key !== 'Delete') return;
                if (!this.selectedBlockId) return;
                // 焦点在输入框时跳过，避免编辑译文/编号时按 Del 删文字触发删块
                const tag = document.activeElement ? document.activeElement.tagName : '';
                if (tag === 'TEXTAREA' || tag === 'INPUT') return;
                this._deleteBlock(this.selectedBlockId);
            });
        }
    }

    async batchReocr() {
        // v1.1.5：对当前图片所有文字块触发重新 OCR
        if (!this.selectedImage) {
            showToast('未选择图片', 'warning');
            return;
        }
        const blocks = this.selectedImage.blocks;
        if (!blocks.length) {
            showToast('当前图片无文字块', 'warning');
            return;
        }
        try {
            const resp = await fetch(`/api/projects/${currentLeaf}/reocr`, {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({ image_path: this.selectedImage.path })
            });
            if (!resp.ok) {
                const d = await resp.json().catch(() => ({}));
                throw new Error(formatError(d.detail) || '请求失败');
            }
            const data = await resp.json();
            await refreshProject();
            // v1.1.5 修复：同步 selectedImage 引用，避免拿旧 blocks 渲染
            if (window.projectImages) {
                this.images = window.projectImages;
                const currentPath = this.selectedImage ? this.selectedImage.path : null;
                this.selectedImage = this.images.find(i => i.path === currentPath) || this.images[0];
            }
            this.renderMain();
            this.renderSidebar();
            showToast(`已重新 OCR ${data.count || blocks.length} 个文字块`, 'success');
        } catch (err) {
            showToast('重新 OCR 失败: ' + err.message, 'error');
        }
    }

    async batchRetranslate() {
        // v1.1.5：对当前图片所有文字块触发重新翻译
        if (!this.selectedImage) {
            showToast('未选择图片', 'warning');
            return;
        }
        const blocks = this.selectedImage.blocks;
        if (!blocks.length) {
            showToast('当前图片无文字块', 'warning');
            return;
        }
        try {
            const resp = await fetch(`/api/projects/${currentLeaf}/retranslate`, {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({ image_path: this.selectedImage.path })
            });
            if (!resp.ok) {
                const d = await resp.json().catch(() => ({}));
                throw new Error(formatError(d.detail) || '请求失败');
            }
            const data = await resp.json();
            await refreshProject();
            // v1.1.5 修复：同步 selectedImage 引用，避免拿旧 blocks 渲染
            if (window.projectImages) {
                this.images = window.projectImages;
                const currentPath = this.selectedImage ? this.selectedImage.path : null;
                this.selectedImage = this.images.find(i => i.path === currentPath) || this.images[0];
            }
            this.renderMain();
            this.renderSidebar();
            showToast(`已重新翻译 ${data.count || blocks.length} 个文字块`, 'success');
        } catch (err) {
            showToast('重新翻译失败: ' + err.message, 'error');
        }
    }

    // 单块重新 OCR：调用块级 reocr 端点，成功后刷新项目数据并重渲染
    async reocrBlock(blockId) {
        try {
            const resp = await fetch(
                `/api/projects/${currentLeaf}/blocks/${blockId}/reocr`,
                { method: 'POST' }
            );
            if (!resp.ok) {
                const d = await resp.json().catch(() => ({}));
                throw new Error(formatError(d.detail) || '请求失败');
            }
            await refreshProject();
            // 同步 selectedImage 引用，避免拿旧 blocks 渲染
            if (window.projectImages) {
                this.images = window.projectImages;
                const currentPath = this.selectedImage ? this.selectedImage.path : null;
                this.selectedImage = this.images.find(i => i.path === currentPath) || this.images[0];
            }
            this.renderMain();
            this.renderSidebar();
            showToast(`块 ${blockId} 已重新 OCR`, 'success');
        } catch (err) {
            showToast(`块 ${blockId} OCR 失败: ` + err.message, 'error');
        }
    }

    // 单块重新翻译：调用块级 retranslate 端点，成功后刷新项目数据并重渲染
    async retranslateBlock(blockId) {
        try {
            const resp = await fetch(
                `/api/projects/${currentLeaf}/blocks/${blockId}/retranslate`,
                { method: 'POST' }
            );
            if (!resp.ok) {
                const d = await resp.json().catch(() => ({}));
                throw new Error(formatError(d.detail) || '请求失败');
            }
            await refreshProject();
            // 同步 selectedImage 引用，避免拿旧 blocks 渲染
            if (window.projectImages) {
                this.images = window.projectImages;
                const currentPath = this.selectedImage ? this.selectedImage.path : null;
                this.selectedImage = this.images.find(i => i.path === currentPath) || this.images[0];
            }
            this.renderMain();
            this.renderSidebar();
            showToast(`块 ${blockId} 已重新翻译`, 'success');
        } catch (err) {
            showToast(`块 ${blockId} 翻译失败: ` + err.message, 'error');
        }
    }

    // Task 11：任务运行中调用 setReadonly(true) 禁用拖动/删除/批量操作；
    // 暂停/失败/完成态调用 setReadonly(false) 恢复编辑。
    // 由 pollProgress 在 task_status 变化时触发，避免每 2 秒重渲染 sidebar
    setReadonly(readonly) {
        this.readonly = !!readonly;
        const canvas = this.canvas;
        if (this.readonly) {
            canvas.style.cursor = 'not-allowed';
            canvas.title = '任务运行中，暂不允许编辑';
        } else {
            canvas.style.cursor = '';
            canvas.title = '';
        }
        // 重新渲染 sidebar 让删除按钮 disabled/隐藏状态更新
        this.renderSidebar();
        // v1.1.5：同步禁用/启用批量操作按钮
        const reocrBtn = this.container.querySelector('#batch-reocr-btn');
        const retranslateBtn = this.container.querySelector('#batch-retranslate-btn');
        if (reocrBtn) reocrBtn.disabled = this.readonly;
        if (retranslateBtn) retranslateBtn.disabled = this.readonly;
    }
}
