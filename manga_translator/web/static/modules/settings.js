// 设置页与阶段开关、批量操作、块输入绑定
// 依赖 utils.js（state/常量/工具）；反向被 polling.js 依赖（refreshProject 调用本模块的
// bindBlockInputs/initBatchOperations/bindReembedButtons，startPipeline 调用
// loadConfig/buildStageSwitchesFromUI/setStageSwitchesDisabled）。
// 因所有交叉调用均在函数体内，ESM live bindings 可安全处理此循环。
import { state, STATUS_CN, STAGE_SWITCHES_KEY, PROJECT_STAGES, showToast, formatError, setSaveStatus } from './utils.js';
// polling.js 的 refreshProject / patchBlock 由 polling.js 提供
import { refreshProject, patchBlock } from './polling.js';
// modals.js 的 closeBboxModal / reembedImage 由 modals.js 提供
import { closeBboxModal, reembedImage } from './modals.js';

// 加载全局配置
export async function loadConfig() {
    const resp = await fetch('/api/config');
    if (!resp.ok) throw new Error('加载配置失败');
    return await resp.json();
}

// === 设置页 ===
export async function loadSettings() {
    try {
        const cfg = await loadConfig();
        document.querySelectorAll('[data-field]').forEach(el => {
            const field = el.dataset.field;
            const value = cfg[field];
            if (el.type === 'checkbox') {
                // V1.17.10：checkbox 用 checked 属性，值为布尔
                el.checked = !!value;
            } else if (el.tagName === 'SELECT') {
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

export async function saveSettings() {
    const payload = {};
    document.querySelectorAll('[data-field]').forEach(el => {
        const field = el.dataset.field;
        let value = el.value;
        if (el.type === 'checkbox') {
            // V1.17.10：checkbox 直接取 checked 布尔值
            value = el.checked;
        } else if (el.type === 'number') {
            // V1.17.8：step 含小数点的是浮点字段（如 inpainter_expand_ratio），
            // 用 parseFloat 避免 parseInt 把 0.03 截成 0
            const isFloat = el.step && el.step.includes('.');
            value = value ? (isFloat ? parseFloat(value) : parseInt(value, 10)) : null;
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
            const errData = await resp.json();
            alert('保存失败: ' + (errData.detail || resp.status));
            return;
        }
        // V1.17.5: 检查后端预检 warning（如 CUDA 不可用）
        const data = await resp.json();
        showToast('已保存', 'success');
        if (data.warning) {
            showToast(data.warning, 'warning');
        }
    } catch (err) {
        console.error('保存配置失败:', err);
        showToast('保存配置失败', 'error');
    }
}

export async function testOllama() {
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

export async function testFont() {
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

// 绑定 textarea 输入事件（debounce 自动保存）
export function bindBlockInputs() {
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
export function initBatchOperations() {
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
            const resp = await fetch(`/api/projects/${state.currentLeaf}/blocks`, {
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
            const resp = await fetch(`/api/projects/${state.currentLeaf}/blocks`, {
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

// 绑定重新嵌字按钮
export function bindReembedButtons() {
    document.querySelectorAll('.reembed-btn').forEach(btn => {
        const newBtn = btn.cloneNode(true);
        btn.parentNode.replaceChild(newBtn, btn);
        newBtn.addEventListener('click', () => {
            reembedImage(newBtn.dataset.leaf, newBtn.dataset.img);
        });
    });
}

// ====================================================================
// === V1.1 Task 20/21/22/23：项目详情页阶段开关 / 重提取 / 嵌字调整 ===
// ====================================================================

// 从 localStorage 读取阶段开关状态（全局，不按项目区分）
export function loadStageSwitches() {
    try {
        const raw = localStorage.getItem(STAGE_SWITCHES_KEY);
        if (!raw) return null;
        const switches = JSON.parse(raw);
        // V1.17.5: 合并 embed+export 为单一阶段
        // 旧数据若同时含 embed 和 export 两个 key，将 export 合并进 embed
        //（enabled 取两者 OR 值），删除 export key 并重新保存迁移后的数据
        if (switches && switches.embed && switches.export) {
            switches.embed.enabled = !!(switches.embed.enabled || switches.export.enabled);
            delete switches.export;
            saveStageSwitches(switches);
        }
        return switches;
    } catch (e) {
        console.warn('读取阶段开关状态失败:', e);
        return null;
    }
}

// 保存阶段开关状态到 localStorage
export function saveStageSwitches(switches) {
    try {
        localStorage.setItem(STAGE_SWITCHES_KEY, JSON.stringify(switches));
    } catch (e) {
        console.warn('保存阶段开关状态失败:', e);
    }
}

// 从 UI 读取阶段开关状态，构造 {stage: {enabled, pause_after}} 字典
export function buildStageSwitchesFromUI() {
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
export function initStageSwitchesPanel() {
    const panel = document.querySelector('.stage-switches-panel');
    if (!panel) return;  // 非项目详情页
    const startBtn = document.getElementById('start-btn');
    if (!startBtn) return;
    const leaf = startBtn.dataset.leaf;
    if (!leaf) return;
    state.currentLeaf = leaf;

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
export function bindStageSwitchesChange(leaf) {
    const switches = document.querySelectorAll('.stage-switch-row input[type=checkbox]');
    if (switches.length === 0) return;

    // 任务运行中禁用
    if (state.pollTimer) {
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
export function setStageSwitchesDisabled(disabled) {
    document.querySelectorAll('.stage-switch-row input[type=checkbox]').forEach(sw => {
        sw.disabled = disabled;
    });
}

// ====================================================================
// === V1.16：无字版项目嵌字面板 ===
// ====================================================================

export function initReferenceProjectPanel() {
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
export function setReferenceProjectPanelDisabled(disabled) {
    const selectEl = document.getElementById('reference-project-select');
    const applyBtn = document.getElementById('reference-project-apply');
    const clearBtn = document.getElementById('reference-project-clear');
    if (selectEl) selectEl.disabled = disabled;
    if (applyBtn) applyBtn.disabled = disabled;
    if (clearBtn) clearBtn.disabled = disabled;
}

// 绑定「重新提取此图」与「重新提取所有」按钮
export function bindReextractButtons() {
    const singleBtn = document.getElementById('reextract-current-image-btn');
    if (singleBtn && singleBtn.dataset.bound !== '1') {
        singleBtn.dataset.bound = '1';
        singleBtn.addEventListener('click', async () => {
            if (!state.currentLeaf || !state.currentImagePath) {
                showToast('未指定图片', 'error');
                return;
            }
            if (!confirm('确定重新提取此图？当前图片的所有文字块将被替换。')) return;
            singleBtn.disabled = true;
            singleBtn.textContent = '提取中...';
            try {
                const resp = await fetch(
                    `/api/projects/${encodeURIComponent(state.currentLeaf)}/reextract`,
                    {
                        method: 'POST',
                        headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({image_path: state.currentImagePath}),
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
            if (!state.currentLeaf) {
                const startBtn = document.getElementById('start-btn');
                if (startBtn) state.currentLeaf = startBtn.dataset.leaf;
            }
            if (!state.currentLeaf) {
                showToast('未指定项目', 'error');
                return;
            }
            if (!confirm('确定重新提取所有图片？所有文字块将被替换，此操作可能较慢。')) return;
            allBtn.disabled = true;
            allBtn.textContent = '提取中...';
            showToast('正在重新提取所有图片...', 'info');
            try {
                const resp = await fetch(
                    `/api/projects/${encodeURIComponent(state.currentLeaf)}/reextract`,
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

// ====================================================================
// === V1.1 Task 24：设置页导出命名配置表单 ===
// ====================================================================

export async function initExportConfigForm() {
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
