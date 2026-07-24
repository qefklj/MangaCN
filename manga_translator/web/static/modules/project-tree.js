// 首页项目树与批量操作
// 依赖 utils.js（state/常量/工具）, settings.js（loadConfig）。
import { state, STAGE_LABELS, PT_COLLAPSED_KEY, BATCH_STAGES, BATCH_STAGE_SWITCHES_KEY, showToast, formatError, debounce } from './utils.js';
import { loadConfig } from './settings.js';
import { playPauseBeep } from './error-modal.js';

// 从 localStorage 读取批量阶段勾选状态
export function loadBatchStageSwitches() {
    try {
        const raw = localStorage.getItem(BATCH_STAGE_SWITCHES_KEY);
        if (!raw) return null;
        const switches = JSON.parse(raw);
        // V1.17.5: 合并 embed+export 为单一阶段
        // 旧数据若同时含 embed 和 export 两个 key，将 export 合并进 embed
        //（enabled 取两者 OR 值），删除 export key 并重新保存迁移后的数据
        if (switches && ('embed' in switches) && ('export' in switches)) {
            switches.embed = !!(switches.embed || switches.export);
            delete switches.export;
            localStorage.setItem(BATCH_STAGE_SWITCHES_KEY, JSON.stringify(switches));
        }
        return switches;
    } catch (e) {
        console.warn('读取批量阶段勾选状态失败:', e);
        return null;
    }
}

// 从 UI 读取 3 个 .batch-stage-checkbox 的 checked 状态并写入 localStorage
export function saveBatchStageSwitches() {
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
export function initBatchStageSwitches() {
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

export { ProjectTree };

// 显示/隐藏检索 loading 指示器
export function setTreeLoading(loading) {
    const el = document.getElementById('project-search-loading');
    if (el) el.hidden = !loading;
}

// 显示/隐藏空状态
export function showEmptyState(show) {
    const el = document.getElementById('empty-state');
    if (el) el.hidden = !show;
}

// 检索框 input 事件回调：debounce 300ms
export const onSearchInput = debounce(async (e) => {
    const q = e.target.value.trim();
    await reloadTree(q);
}, 300);

// 重新加载目录树：q 为空走 /api/projects，非空走 /api/projects?q=xxx
export async function reloadTree(q) {
    if (!state.projectTree) return;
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
        state.projectTree.container.innerHTML = '';
        showEmptyState(true);
        return;
    }

    // 检索模式（q 非空）：强制展开所有父节点；清空时恢复 localStorage 状态
    state.projectTree.searchMode = !!q;
    state.projectTree.render(data.tree);
    showEmptyState((data.total || 0) === 0);
}

// === 批量工具栏（Task 19）===
async function ensurePipelineConfig() {
    if (state.cachedPipelineConfig) return state.cachedPipelineConfig;
    const cfg = await loadConfig();
    state.cachedPipelineConfig = cfg;
    return cfg;
}

// 构造阶段启用的 stage_switches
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
        // V1.17.11：补齐此前遗漏的字段，与 PipelineConfig 字段集对齐
        keep_clean_image: cfg.keep_clean_image || false,
        inpainter_expand_ratio: cfg.inpainter_expand_ratio ?? 0.03,
        stroke_width: cfg.stroke_width ?? null,
        checkpoints: [],
    };
}

// 启动批量任务：调用 POST /api/projects/batch/start
export async function startBatch(enabledStages) {
    if (!state.projectTree) return;
    if (!enabledStages || enabledStages.length === 0) {
        showToast('请至少勾选一个要执行的阶段', 'error');
        return;
    }
    const leafPaths = state.projectTree.getCheckedLeafPaths();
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
    subscribeBatchEvents(data.batch_id, data.total);
}

// V1.17.11：批量任务 SSE 订阅，替代 setInterval 2s 短轮询。
// 服务端 /api/projects/batch/{id}/events 推送 BatchStatus 全量快照，
// 终态（done+failed>=total）时服务端推一次终态快照后退出，前端收到后 close。
// 错误事件（batch not found）由服务端发 `event: error`，前端 onmessage 不接收，
// 故额外监听 onerror 兜底清理状态。
export function subscribeBatchEvents(batchId, total) {
    state.currentBatchId = batchId;
    const container = document.getElementById('batch-progress-container');
    const fill = document.getElementById('batch-progress-fill');
    const text = document.getElementById('batch-progress-text');
    const failedEl = document.getElementById('batch-progress-failed');
    if (!container || !fill || !text) return;
    container.hidden = false;
    fill.style.width = '0%';
    text.textContent = `0/${total} 完成`;
    if (failedEl) failedEl.hidden = true;

    // 关闭旧连接（如重复启动批量）
    if (state.batchEventSource) {
        state.batchEventSource.close();
        state.batchEventSource = null;
    }
    // 向后兼容：E2E 测试若检查 state.batchPollTimer，仍判定为「在监听」
    state.batchPollTimer = 'sse';

    const es = new EventSource(`/api/projects/batch/${batchId}/events`);
    es.onmessage = (ev) => {
        try {
            const status = JSON.parse(ev.data);
            handleBatchStatus(status, total, { container, fill, text, failedEl, batchId });
        } catch (err) {
            console.error('批量 SSE 数据解析失败:', err);
        }
    };
    es.onerror = () => {
        // 服务端退出后 EventSource 会反复重连，主动 close 避免空转。
        // 重连场景由用户手动重新发起批量任务覆盖（批量任务终态后不会复活）。
        // 若批量尚未终态但连接异常断开，简单退化为停止监听；
        // 用户可刷新页面或重新发起批量任务恢复观察。
        if (state.batchEventSource === es) {
            state.batchEventSource.close();
            state.batchEventSource = null;
            state.batchPollTimer = null;
        }
    };
    state.batchEventSource = es;
}

// 取消批量 SSE 订阅
export function unsubscribeBatchEvents() {
    if (state.batchEventSource) {
        state.batchEventSource.close();
        state.batchEventSource = null;
    }
    state.batchPollTimer = null;
    state.currentBatchId = null;
}

// 处理批量状态快照（从原 startBatchPolling 的 poll 函数抽取）
function handleBatchStatus(status, total, ui) {
    const { container, fill, text, failedEl, batchId } = ui;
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
        // 终态：关闭 SSE 连接，避免服务端退出后 onerror 空转重连
        if (state.batchEventSource) {
            state.batchEventSource.close();
            state.batchEventSource = null;
        }
        state.batchPollTimer = null;
        const msg = `批量任务完成：成功 ${status.done}，失败 ${status.failed}`;
        showToast(msg, status.failed > 0 ? 'error' : 'success');
        // V1.17.9：批量全部完成时播放叮咚提示音
        playPauseBeep();
        state.currentBatchId = null;
        // 完成后刷新树以反映新 stage 状态（保留当前检索词）
        const searchInput = document.getElementById('project-search');
        reloadTree(searchInput ? searchInput.value.trim() : '');
    }
}

// 取消批量任务
export async function cancelBatch() {
    if (!state.currentBatchId) return;
    let resp;
    try {
        resp = await fetch(`/api/projects/batch/${state.currentBatchId}/cancel`, { method: 'POST' });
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
    // V1.17.11：取消后关闭 SSE 监听，避免服务端退出后 onerror 空转重连
    unsubscribeBatchEvents();
}

// === 首页目录树初始化 ===
export function initHomePageTree() {
    const treeContainer = document.getElementById('project-tree');
    if (!treeContainer) return;

    state.projectTree = new ProjectTree(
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
            if (state.projectTree) state.projectTree.clearChecks();
        });
    }

    // 取消批量按钮
    const cancelBatchBtn = document.getElementById('batch-cancel-btn');
    if (cancelBatchBtn) {
        cancelBatchBtn.addEventListener('click', cancelBatch);
    }

    // V1.1.2 Task 10：首页自动刷新机制（去重保护，避免 bfcache 恢复时重复绑定）
    if (!state.homePageEventsBound) {
        state.homePageEventsBound = true;
        // SubTask 10.1：pageshow 覆盖 bfcache 与常规加载
        window.addEventListener('pageshow', (e) => {
            reloadTree('');
            startHomePagePolling();
        });
        // 浏览器后退/前进时强制刷新项目树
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
export function startHomePagePolling() {
    if (state.homePagePollTimer) return;                          // 已在轮询
    if (document.hidden) return;                             // 页面隐藏不启动
    if (!document.getElementById('project-tree')) return;    // 离开首页不启动
    state.homePagePollTimer = setInterval(async () => {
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

export function stopHomePagePolling() {
    if (state.homePagePollTimer) {
        clearInterval(state.homePagePollTimer);
        state.homePagePollTimer = null;
    }
}
