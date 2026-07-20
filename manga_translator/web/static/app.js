let pollTimer = null;
let currentLeaf = null;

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
        'cancelled': null,
    };
    const activeStep = taskStatus === 'cancelled' ? null : (stepMap[stage] || null);

    let passed = true;
    steps.forEach(step => {
        const stepName = step.dataset.step;
        step.classList.remove('done', 'active');
        if (stepName === activeStep) {
            step.classList.add('active');
            passed = false;
        } else if (passed) {
            step.classList.add('done');
        }
    });
}

// 按钮状态机
const ACTION_STATE = {
    idle:      { start: {text: '开始提取与翻译', disabled: false, hidden: false},
                 abort: {hidden: true}, approve: {hidden: true}, refresh: {hidden: false} },
    running:   { start: {text: '运行中...', disabled: true, hidden: false},
                 abort: {hidden: false}, approve: {hidden: true}, refresh: {hidden: false} },
    paused:    { start: {text: '重新开始', disabled: false, hidden: false},
                 abort: {hidden: true}, approve: {hidden: false, text: '通过校对，继续下一阶段'},
                 refresh: {hidden: false} },
    done:      { start: {text: '重新开始', disabled: false, hidden: false},
                 abort: {hidden: true}, approve: {hidden: true}, refresh: {hidden: false} },
    failed:    { start: {text: '重试', disabled: false, hidden: false},
                 abort: {hidden: true}, approve: {hidden: true}, refresh: {hidden: false} },
    cancelled: { start: {text: '重新开始', disabled: false, hidden: false},
                 abort: {hidden: true}, approve: {hidden: true}, refresh: {hidden: false} },
};

function setActionState(state) {
    const config = ACTION_STATE[state] || ACTION_STATE.idle;
    ['start', 'abort', 'approve', 'refresh'].forEach(btnName => {
        const btn = document.getElementById(btnName + '-btn');
        if (!btn) return;
        const cfg = config[btnName];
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

        const saveDebounced = debounce((blockId, field, value) => {
            setSaveStatus(blockId, 'saving');
            patchBlock(blockId, field, value).then(() => {
                setSaveStatus(blockId, 'saved');
            }).catch(() => {
                setSaveStatus(blockId, 'error');
            });
        }, 800);

        newTextarea.addEventListener('input', () => {
            setSaveStatus(newTextarea.dataset.blockId, 'saving');
        });

        newTextarea.addEventListener('blur', () => {
            const val = newTextarea.value;
            saveDebounced(newTextarea.dataset.blockId, newTextarea.dataset.field, val);
        });

        // Ctrl+S 强制保存
        newTextarea.addEventListener('keydown', (e) => {
            if (e.ctrlKey && e.key === 's') {
                e.preventDefault();
                const val = newTextarea.value;
                clearTimeout(saveDebounced._timer);
                setSaveStatus(newTextarea.dataset.blockId, 'saving');
                patchBlock(newTextarea.dataset.blockId, newTextarea.dataset.field, val).then(() => {
                    setSaveStatus(newTextarea.dataset.blockId, 'saved');
                }).catch(() => {
                    setSaveStatus(newTextarea.dataset.blockId, 'error');
                });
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

        // 更新 stage badge
        const badge = document.getElementById('stage-badge');
        badge.textContent = data.stage || '未处理';
        badge.className = 'badge badge-' + (data.stage || 'untouched');

        // 更新 Stepper
        updateStepper(data.stage, 'idle');

        // 更新块表
        const tbody = document.getElementById('blocks-tbody');
        if (tbody && data.images) {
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
                        <td><span class="badge badge-${b.status}">${b.status}</span>
                            <span class="save-status" data-block-id="${b.id}"></span></td>
                    `;
                    tbody.appendChild(tr);
                });
            });
            bindBlockInputs();
            initBatchOperations();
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
    setActionState('running');

    let config;
    try {
        config = await loadConfig();
    } catch (err) {
        setActionState('idle');
        showToast('加载配置失败：' + err.message, 'error');
        return;
    }

    fetch(`/api/projects/${currentLeaf}/start`, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(config)
    })
    .then(resp => {
        if (resp.status === 409) {
            resp.json().then(data => {
                alert('启动失败：' + formatError(data.detail) || '任务正在运行');
                btn.disabled = false;
                btn.textContent = '开始提取与翻译';
            });
            return null;
        }
        if (!resp.ok) {
            resp.json().then(data => {
                alert('启动失败：' + formatError(data.detail) || `HTTP ${resp.status}`);
                btn.disabled = false;
                btn.textContent = '开始提取与翻译';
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
            badge.textContent = data.stage || '未处理';
            badge.className = 'badge badge-' + (data.stage || 'untouched');
            updateStepper(data.stage, data.task_status);

            // 根据状态分支处理
            if (data.task_status === 'running') {
                setActionState('running');
            } else if (data.task_status === 'paused') {
                setActionState('paused');
            } else if (data.task_status === 'failed') {
                clearInterval(pollTimer);
                pollTimer = null;
                setActionState('failed');
                showToast('任务失败', 'error');
                refreshProject();
            } else if (data.task_status === 'done') {
                clearInterval(pollTimer);
                pollTimer = null;
                fill.style.width = '100%';
                text.textContent = '嵌字完成';
                badge.textContent = 'embedded';
                badge.className = 'badge badge-embedded';
                setActionState('done');
                showToast('嵌字完成', 'success');
                refreshProject();
            } else if (data.task_status === 'cancelled') {
                clearInterval(pollTimer);
                pollTimer = null;
                setActionState('cancelled');
                refreshProject();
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

// bbox modal 打开
function openBboxModal(leaf, imgPath) {
    openBboxEditor(leaf, imgPath);
}

// bbox modal 关闭
function closeBboxModal() {
    document.getElementById('bbox-modal').style.display = 'none';
}

// === bbox 可视化编辑器 ===
let bboxEditor = null;

function openBboxEditor(leaf, imgPath) {
    currentLeaf = leaf;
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

            const handles = [
                { x: sx1, y: sy1, cursor: 'nw-resize' },
                { x: sx2, y: sy1, cursor: 'ne-resize' },
                { x: sx1, y: sy2, cursor: 'sw-resize' },
                { x: sx2, y: sy2, cursor: 'se-resize' },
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

            const handles = [
                { name: 'tl', hx: sx1, hy: sy1 },
                { name: 'tr', hx: sx2, hy: sy1 },
                { name: 'bl', hx: sx1, hy: sy2 },
                { name: 'br', hx: sx2, hy: sy2 },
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
            this.canvas.style.cursor = hit ? (hit.handle === 'move' ? 'move' : 'crosshair') : 'default';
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

// 仅提取
async function extractOnly() {
    const btn = document.getElementById('extract-only-btn');
    btn.disabled = true;
    btn.textContent = '提取中...';
    setActionState('running');

    try {
        const resp = await fetch(`/api/projects/${currentLeaf}/extract`, { method: 'POST' });
        if (!resp.ok) {
            const data = await resp.json();
            showToast('提取失败: ' + formatError(data.detail), 'error');
            setActionState('idle');
            btn.disabled = false;
            btn.textContent = '仅提取';
            return;
        }
        showToast('提取完成', 'success');
        setActionState('done');
        refreshProject();
    } catch (err) {
        showToast('提取失败', 'error');
        setActionState('idle');
    }
    btn.disabled = false;
    btn.textContent = '仅提取';
}

// === 嵌字前后对比 ===
let compareSlider = null;

function openCompareModal(leaf, imgPath) {
    currentLeaf = leaf;
    document.getElementById('compare-modal').style.display = 'flex';
    document.getElementById('compare-label').textContent = `嵌字前后对比: ${imgPath}`;

    // 加载原图
    document.getElementById('compare-before-img').src =
        `/api/projects/${leaf}/images/${imgPath}/preview?show_bbox=false`;

    // 加载嵌字后图片（从 output/ 目录）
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
    try {
        const resp = await fetch('/api/root', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({path: dbCurrentPath})
        });
        if (!resp.ok) {
            const data = await resp.json();
            alert('设置根目录失败: ' + (data.detail || resp.status));
            return;
        }
        closeDirectoryBrowser();
        showToast('根目录已设置', 'success');
        // 刷新页面以重新加载项目列表
        window.location.reload();
    } catch (err) {
        console.error('设置根目录失败:', err);
        alert('设置根目录失败: ' + err.message);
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
    if (abortBtn) {
        abortBtn.addEventListener('click', abortPipeline);
    }
    if (refreshBtn) {
        refreshBtn.addEventListener('click', refreshProject);
    }

    // 仅提取按钮
    const extractOnlyBtn = document.getElementById('extract-only-btn');
    if (extractOnlyBtn) {
        extractOnlyBtn.addEventListener('click', extractOnly);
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

    // 重新嵌字按钮
    bindReembedButtons();

    // 目录浏览器按钮（首页引导卡片 + 项目列表顶部的「切换目录」按钮）
    const selectRootBtn = document.getElementById('select-root-btn');
    if (selectRootBtn) selectRootBtn.addEventListener('click', openDirectoryBrowser);
    const changeRootBtnTop = document.getElementById('change-root-btn-top');
    if (changeRootBtnTop) changeRootBtnTop.addEventListener('click', openDirectoryBrowser);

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

    // ESC 关闭 bbox modal 与目录浏览器与 OCR 校对模式
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            closeBboxModal();
            closeDirectoryBrowser();
            closeOcrReview();
        }
    });
});
