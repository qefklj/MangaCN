// 设置页与阶段开关、批量操作、块输入绑定
// 依赖 utils.js（state/常量/工具）；反向被 polling.js 依赖（refreshProject 调用本模块的
// bindBlockInputs/initBatchOperations/bindReembedButtons，startPipeline 调用
// loadConfig/buildStageSwitchesFromUI/setStageSwitchesDisabled）。
// 因所有交叉调用均在函数体内，ESM live bindings 可安全处理此循环。
import { state, STATUS_CN, STAGE_SWITCHES_KEY, PROJECT_STAGES, showToast, formatError, setSaveStatus } from './utils.js';
// polling.js 的 refreshProject / patchBlock 由 polling.js 提供
import { refreshProject, patchBlock } from './polling.js';
// V1.19.0：closeBboxModal 为空操作（bbox-modal 已删除）；reembedImage 由 modals.js 提供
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
                // V1.19.3：用 ?? 替代 ||，避免合法的空字符串被误判
                el.value = value ?? '';
            } else if (el.type === 'number') {
                // V1.19.3：用 ?? 替代 ||，避免合法的 0 被当作 falsy 清空
                // （grid_fill_period / fill_expand_ratio 等 min=0 字段填 0 后重进设置会被清空）
                el.value = value ?? '';
            } else {
                // V1.19.3：用 ?? 替代 ||，避免合法的空字符串被误判
                el.value = value ?? '';
            }
        });
        // V2.3.0：回填值后刷新 VL 后端配置区显隐（函数定义在 settings.html 内联脚本中）
        if (window.updateVlBackendConfigVisibility) {
            window.updateVlBackendConfigVisibility();
        }
        // V2.3.8.6：回填值后刷新 SD 蒙版膨胀系数模式显隐
        if (window.updateSdMaskDilateVisibility) {
            window.updateSdMaskDilateVisibility();
        }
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
            // V1.17.8：step 含小数点的是浮点字段（如 fill_expand_ratio），
            // 用 parseFloat 避免 parseInt 把 0.05 截成 0
            // V1.19.3：用显式空字符串判断替代 truthiness 检查，
            // 避免 "0" 被当作 falsy 存为 null（grid_fill_period=0 等场景）
            const isFloat = el.step && el.step.includes('.');
            value = value === '' ? null : (isFloat ? parseFloat(value) : parseInt(value, 10));
        } else if (value === '' && (field === 'orientation_override' || field === 'font_path' || field === 'models_dir' || field === 'optimizer_tools_dir')) {
            value = null;
        }
        payload[field] = value;
    });
    // V1.19.2：摘要预算参数前端软校验，超限弹 alert 阻止提交
    // 后端 update_config 也会校验，前端校验提供更快的反馈
    const ratio = payload.summary_budget_ratio;
    const sbMin = payload.summary_budget_min;
    const sbMax = payload.summary_budget_max;
    if (ratio != null && (ratio < 0.01 || ratio > 0.20)) {
        alert('摘要预算比例必须在 [0.01, 0.20] 之间');
        return;
    }
    if (sbMin != null && (sbMin < 100 || sbMin > 2000)) {
        alert('摘要预算下限必须在 [100, 2000] 之间');
        return;
    }
    if (sbMax != null && (sbMax < 200 || sbMax > 4000)) {
        alert('摘要预算上限必须在 [200, 4000] 之间');
        return;
    }
    if (sbMin != null && sbMax != null && sbMin > sbMax) {
        alert('摘要预算下限不能大于上限');
        return;
    }
    // V1.19.2：分块策略前端软校验
    const strategy = payload.chunk_strategy;
    if (strategy != null && strategy !== 'by_image' && strategy !== 'by_block') {
        alert('分块策略必须是 "按图切分" 或 "按块切分"');
        return;
    }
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
            // V2.3.11：成功只显示「连接成功」，与翻译后端测试行为一致
            result.className = 'test-result success';
            result.textContent = '连接成功';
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

// ====================================================================
// === V2.1.0：LLM / VL 预设选项卡切换与重置 ===
// ====================================================================

/**
 * 初始化 LLM / VL 预设选项卡切换。
 * 绑定 .preset-tab 按钮的 click 事件，切换 .preset-panel 的显示。
 */
export function initPresetTabs() {
    // V2.5.7.1：初始化预设模板控件（下拉渲染 + change 绑定）
    initPresetTemplateControls();
    // V2.3.11：支持多个 tab-bar（左列 LLM/VL/SD + 右列 OCR/翻译/嵌字）
    document.querySelectorAll('.preset-tab-bar').forEach(tabBar => {
        const container = tabBar.closest('.preset-tabs');
        if (!container) return;
        tabBar.addEventListener('click', (e) => {
            const btn = e.target.closest('.preset-tab');
            if (!btn) return;
            const tab = btn.dataset.tab;
            if (!tab) return;

            // 切换 tab 按钮 active 状态（仅当前 tab-bar 内）
            tabBar.querySelectorAll('.preset-tab').forEach(t => t.classList.remove('active'));
            btn.classList.add('active');

            // 切换面板显示（仅当前 .preset-tabs 容器内）
            container.querySelectorAll('.preset-panel').forEach(p => p.classList.remove('active'));
            const panel = container.querySelector(`#preset-${tab}`);
            if (panel) panel.classList.add('active');
        });
    });
}

/**
 * 重置预设为出厂默认值。
 * 从 /api/config/defaults 获取默认值，仅填充当前面板内的 [data-field] 元素。
 * 不触发保存，用户需手动点击「保存」按钮。
 */
const PANEL_LABELS = { llm: 'LLM', vl: 'VL', sd: 'SD 修复', comfy: 'Qwen2.1 修复' };

export async function resetPresetDefaults(type) {
    const panel = document.getElementById(`preset-${type}`);
    if (!panel) return;
    try {
        const resp = await fetch('/api/config/defaults');
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const defaults = await resp.json();
        panel.querySelectorAll('[data-field]').forEach(el => {
            const field = el.dataset.field;
            const value = defaults[field];
            if (value === undefined) return;
            if (el.type === 'checkbox') {
                el.checked = !!value;
            } else if (el.type === 'number') {
                el.value = value ?? '';
            } else {
                el.value = value ?? '';
            }
        });
        showToast(`${PANEL_LABELS[type] || type} 预设已重置为默认值`, 'success');
    } catch (err) {
        console.error('重置预设失败:', err);
        showToast('重置预设失败: ' + err.message, 'error');
    }
}

// ====================================================================
// === V2.5.7.1：预设模板机制（内置 + 自定义存 localStorage） ===
// ====================================================================

/**
 * 内置预设模板。type ∈ 'llm' | 'vl' | 'sd'。
 * fields 为该模板要覆盖的配置字段（键 = data-field 名）。
 * 注意：fillPresetPanelFields 仅填充 #preset-${type} 面板内的 [data-field]，
 * 模板字段必须是对应面板内真实存在的元素，否则不生效。
 */
const PRESET_TEMPLATES = {
  llm: [
    {
      id: 'llm-qwen',
      name: 'Qwen 翻译适配',
      description: '适配 qwen2.5/qwen3 系列：结构化任务采样参数（temp 0.2 / top_p 0.8 / top_k 20），沉浸式 JSON 提示词',
      fields: {
        llm_system_prompt: '你是一位专业的日文漫画翻译，擅长将日文对白翻译为简体中文。',
        llm_user_prompt_template: '将下列日文对白翻译为简体中文。\n\n要求：\n- 保持角色语气与情感\n- 译文简洁，适合漫画气泡（避免冗长）\n- 适当本土化翻译，译文自然通顺，贴近中文表达习惯\n- 考虑上下文连贯性\n- 仅保留原文中本来就有的对话框引号（「」「『』」），不要额外添加引号，也不要输出多余的空引号\n- 译文若本身包含 ASCII 双引号，必须转义为 \\"，保证 JSON 合法\n- 严格输出 JSON 数组，每项 {"id": "<原id>", "translation": "<译文>"}\n- 必须为输入的每一个 id 输出且仅输出一项，不得遗漏、不得编造额外 id\n- 没有可翻译内容的块输出空字符串 ""，禁止输出「空」「无」「略」等占位词\n- JSON 中的引号必须使用 ASCII 标准双引号 (")，禁止使用中文引号（“ ”）\n- 输出必须是完整 JSON 数组，以 ] 结尾；即使内容较长也不得截断\n- 不要输出 JSON 以外的任何内容\n\n{context_section}待翻译文本：\n{payload}',
        llm_temperature: 0.2,
        llm_top_p: 0.8,
        llm_top_k: 20,
        llm_repeat_penalty: 1.05,
        llm_seed: 0,
        llm_summary_system_prompt: '你是漫画剧情摘要助手。',
        llm_summary_temperature: 0.5,
      },
    },
    {
      id: 'llm-hy-mt',
      name: 'HY-MT 翻译适配',
      description: '适配 HY-MT1.5-7B：强制 JSON 数组 + translation 字段，贴近官方推荐的宽 top_p，温度折中保 JSON 稳定',
      fields: {
        llm_system_prompt: '你是一位专业的日文漫画翻译，将日文对白翻译为简体中文，并严格以 JSON 数组输出（每项含 id 与 translation 两个字段）。',
        llm_user_prompt_template: '将下列日文对白翻译为简体中文。\n\n要求：\n- 保持角色语气与情感\n- 译文简洁，适合漫画气泡（避免冗长）\n- 适当本土化翻译，译文自然通顺，贴近中文表达习惯\n- 考虑上下文连贯性\n- 仅保留原文中本来就有的对话框引号（「」「『』」），不要额外添加引号\n- 译文若本身包含 ASCII 双引号，必须转义为 \\"，保证 JSON 合法\n- 严格输出 JSON 数组，每项 {"id": "<原id>", "translation": "<译文>"}\n- 必须为输入的每一个 id 输出且仅输出一项，不得遗漏、不得编造额外 id\n- 没有可翻译内容的块输出空字符串 ""，禁止输出「空」「无」「略」等占位词\n- JSON 中的引号必须使用 ASCII 标准双引号 (")，禁止使用中文引号（“ ”）\n- 输出必须是完整 JSON 数组，以 ] 结尾；即使内容较长也不得截断\n- 不要输出 JSON 以外的任何内容\n\n再次强调：数组每一项必须使用字段名 "translation" 存放译文，禁止使用 "text" 字段。\n\n{context_section}待翻译文本：\n{payload}',
        llm_temperature: 0.3,
        llm_top_p: 0.95,
        llm_top_k: 40,
        llm_repeat_penalty: 1.1,
        llm_seed: 0,
        llm_summary_system_prompt: '你是漫画剧情摘要助手。',
        llm_summary_temperature: 0.4,
      },
    },
  ],
  vl: [
    {
      id: 'vl-standard',
      name: '标准印刷体',
      description: '印刷体对白：temperature 0 确定性识别，低重复惩罚避免误伤正常重复文本',
      fields: {
        vl_recognize_prompt: '识别图中文字，保持原文不翻译。仅输出文字，多行用换行分隔，无文字输出空行。',
        vl_temperature: 0.0,
        vl_num_predict: 512,
        vl_repeat_penalty: 1.1,
      },
    },
    {
      id: 'vl-sfx',
      name: '手写艺术字',
      description: '手写体/变形艺术字/拟声词：轻微随机辅助模糊字形识别，高重复惩罚抑制循环，放宽输出上限',
      fields: {
        vl_recognize_prompt: '识别图中全部文字（含手写体、变形艺术字、拟声词），保持原文不翻译。逐字转录，不要遗漏，不要纠正或补全拼写。多行用换行分隔，无文字输出空行。',
        vl_temperature: 0.1,
        vl_num_predict: 768,
        vl_repeat_penalty: 1.3,
      },
    },
  ],
  sd: [
    {
      id: 'sd-bw',
      name: '黑白漫画',
      description: '灰度网点背景：denoise 略高压制残字，mask 膨胀加大防粗描边残边，反向提示排除颜色与灰污',
      fields: {
        sd_num_steps: 6,
        sd_guidance_scale: 1.5,
        sd_prompt: 'black and white manga background, clean screentone, no text, seamless halftone texture',
        sd_negative_prompt: 'text, watermark, signature, logo, blurry, low quality, color, gray smudge, ghost text remnants',
        sd_denoise: 0.88,
        sd_mask_dilate_mode: 'ratio',
        sd_mask_dilate_ratio: 0.02,
        sd_mask_dilate_px: 27,
        sd_color_block_detect: true,
        sd_color_block_grad_threshold: 10,
        sd_color_block_area_ratio: 0.7,
        sd_color_block_min_side: 32,
      },
    },
    {
      id: 'sd-color',
      name: '全彩漫画',
      description: '彩色背景：标准 denoise 保色彩连续，提示词强调干净渐变，反向提示排除色带与褪色',
      fields: {
        sd_num_steps: 6,
        sd_guidance_scale: 1.5,
        sd_prompt: 'colorful anime background art, clean gradient, no text, seamless texture',
        sd_negative_prompt: 'text, watermark, signature, logo, blurry, low quality, color banding, washed out',
        sd_denoise: 0.8,
        sd_mask_dilate_mode: 'ratio',
        sd_mask_dilate_ratio: 0.015,
        sd_mask_dilate_px: 27,
        sd_color_block_detect: true,
        sd_color_block_grad_threshold: 10,
        sd_color_block_area_ratio: 0.7,
        sd_color_block_min_side: 32,
      },
    },
  ],
};
const PRESET_TEMPLATES_STORAGE_KEY = 'manga_translator_preset_templates';

/**
 * 读取 localStorage 中的自定义模板：{ id, name, type, fields }[]。
 * 越界/解析失败返回空数组。
 */
function loadCustomPresetTemplates() {
  try {
    const raw = localStorage.getItem(PRESET_TEMPLATES_STORAGE_KEY);
    if (!raw) return [];
    const arr = JSON.parse(raw);
    return Array.isArray(arr) ? arr : [];
  } catch (e) {
    console.warn('读取自定义预设模板失败:', e);
    return [];
  }
}

/** 合并内置 + 自定义，返回指定 type 的模板数组。 */
function getAllPresetTemplates(type) {
  const builtin = (PRESET_TEMPLATES[type] || []).map(t => ({ ...t, custom: false }));
  const custom = loadCustomPresetTemplates().filter(t => t.type === type && !builtin.some(b => b.id === t.id))
                                             .map(t => ({ ...t, custom: true }));
  return builtin.concat(custom);
}

/** 用 values 填充面板 #preset-${panelType} 内所有 [data-field]。 */
function fillPresetPanelFields(panelType, values) {
  const panel = document.getElementById(`preset-${panelType}`);
  if (!panel) return;
  panel.querySelectorAll('[data-field]').forEach(el => {
    const field = el.dataset.field;
    if (!(field in values)) return;
    const value = values[field];
    if (el.type === 'checkbox') {
      el.checked = !!value;
    } else if (el.type === 'number') {
      el.value = value ?? '';
    } else {
      el.value = value ?? '';
    }
  });
}

/**
 * 渲染指定 panelType 的模板下拉选项，并回显当前选择。
 * panelType ∈ 'llm' | 'vl' | 'sd'；selectId 为绑定 id。
 */
function renderPresetTemplateSelect(panelType, selectId, currentId) {
  const select = document.getElementById(selectId);
  if (!select) return;
  select.innerHTML = '<option value="">（不应用模板）</option>';
  getAllPresetTemplates(panelType).forEach(t => {
    const opt = document.createElement('option');
    opt.value = t.id;
    opt.textContent = t.name + (t.custom ? '（自定义）' : '');
    opt.title = t.description || '';
    select.appendChild(opt);
  });
  if (currentId) select.value = currentId;
}

/**
 * 应用指定模板：填充面板字段。
 * 触发方式：用户在下拉中选择 or 通过 applyPresetTemplate(id) 直接调用。
 */
function applyPresetTemplate(panelType, id) {
  const tpl = getAllPresetTemplates(panelType).find(t => t.id === id);
  if (!tpl) return;
  fillPresetPanelFields(panelType, tpl.fields);
  showToast(`已应用预设模板「${tpl.name}」`, 'success');
}

/** 预设领域显示名：savePresetTemplate 命名提示与类型标识。 */
const PRESET_PANEL_NAMES = { llm: 'LLM 翻译', vl: 'VL OCR', sd: 'SD 修复' };

/**
 * 另存当前面板字段为自定义模板。
 * 冒泡到 window 供 onclick 调用（settings.html 的 savePresetTemplate('llm') 等）。
 */
function savePresetTemplate(panelType) {
  const panel = document.getElementById(`preset-${panelType}`);
  if (!panel) return;
  const panelName = PRESET_PANEL_NAMES[panelType] || panelType;
  const name = prompt(`为新预设模板命名（${panelName}）:`);
  if (!name) return;
  const fields = {};
  panel.querySelectorAll('[data-field]').forEach(el => {
    const field = el.dataset.field;
    let value = el.value;
    if (el.type === 'checkbox') {
      value = el.checked;
    } else if (el.type === 'number') {
      const isFloat = el.step && el.step.includes('.');
      value = value === '' ? null : (isFloat ? parseFloat(value) : parseInt(value, 10));
    }
    fields[field] = value;
  });
  const templates = loadCustomPresetTemplates();
  const id = `custom-${panelType}-${Date.now()}`;
  templates.push({ id, type: panelType, name, description: '用户自定义', custom: true, fields });
  localStorage.setItem(PRESET_TEMPLATES_STORAGE_KEY, JSON.stringify(templates));
  showToast('自定义模板已保存', 'success');
  renderPresetTemplateSelect(panelType, `${panelType}-preset-select`, id);
}

/**
 * 初始化三块预设模板控件：渲染下拉 + 绑定 change 事件。
 * llm / vl / sd 控件分别位于 #preset-llm、#preset-vl、#preset-sd。
 */
function initPresetTemplateControls() {
  ['llm', 'vl', 'sd'].forEach(panelType => {
    const select = document.getElementById(`${panelType}-preset-select`);
    if (!select) return;
    renderPresetTemplateSelect(panelType, `${panelType}-preset-select`, '');
    select.addEventListener('change', () => {
      if (select.value) applyPresetTemplate(panelType, select.value);
    });
  });
}

// 暴露给 settings.html 内联 onclick
window.savePresetTemplate = savePresetTemplate;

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
// === V2.3.11：配置导出/导入（备份与恢复） ===
// ====================================================================

/**
 * 导出当前配置为 JSON 文件并下载。
 * 文件名格式：manga-translator-config-YYYY-MM-DD-HH-MM-SS.json
 */
export async function exportConfig() {
    try {
        const resp = await fetch('/api/config');
        if (!resp.ok) throw new Error('加载配置失败');
        const cfg = await resp.json();
        const json = JSON.stringify(cfg, null, 2);
        const timestamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-');
        const filename = `manga-translator-config-${timestamp}.json`;
        const blob = new Blob([json], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(url);
        showToast('配置已导出', 'success');
    } catch (err) {
        showToast('导出配置失败: ' + err.message, 'error');
    }
}

/**
 * 导入 JSON 配置文件并应用到后端。
 * 通过文件选择框读取 JSON，PATCH 到 /api/config 后刷新页面表单。
 */
export async function importConfig() {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = '.json';
    input.addEventListener('change', async (e) => {
        const file = e.target.files[0];
        if (!file) return;
        try {
            const text = await file.text();
            const cfg = JSON.parse(text);
            const resp = await fetch('/api/config', {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(cfg)
            });
            if (!resp.ok) {
                const errData = await resp.json();
                showToast('导入失败: ' + (errData.detail || resp.status), 'error');
                return;
            }
            showToast('配置已导入', 'success');
            // 刷新表单以反映导入的值
            loadSettings();
        } catch (err) {
            showToast('导入配置失败: ' + err.message, 'error');
        }
    });
    input.click();
}
