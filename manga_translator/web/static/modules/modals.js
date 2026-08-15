// 所有 modal 与编辑器 class
// 依赖 utils.js（state/工具）, polling.js（refreshProject）, project-tree.js（reloadTree）。
import { state, showToast, formatError } from './utils.js';
import { refreshProject } from './polling.js';
import { reloadTree } from './project-tree.js';

// === bbox modal（V1.19.0：BboxEditor 已移除，openBboxModal 为空操作） ===
export function openBboxModal(leaf, imgPath) {
    // 此前调用 openBboxEditor，BboxEditor 已删除，此处留空避免调用处报错
}

export function closeBboxModal() {
    // V1.19.0：bbox-modal 已删除，留空避免调用处报错
}

// V2.1.7.2：日志弹窗打开 — SSE 实时流
let _logEventSource = null;

export function openLogsModal() {
    const modal = document.getElementById('logs-modal');
    const content = document.getElementById('logs-content');
    if (!modal || !content) return;
    if (!state.currentLeaf) {
        showToast('未选定项目，无法查看日志', 'error');
        return;
    }
    // 先清空 + 显示加载态
    content.textContent = '加载中...';
    modal.style.display = 'flex';

    // 关闭旧的 SSE 连接
    if (_logEventSource) {
        _logEventSource.close();
        _logEventSource = null;
    }

    // V2.1.7.2：通过 SSE 实时推送日志
    const url = `/api/projects/${state.currentLeaf}/logs/stream`;
    _logEventSource = new EventSource(url);
    let firstChunk = true;

    _logEventSource.onmessage = function(event) {
        if (firstChunk) {
            content.textContent = '';
            firstChunk = false;
        }
        try {
            const line = JSON.parse(event.data);
            content.textContent += line;
            // 自动滚动到底部
            content.scrollTop = content.scrollHeight;
        } catch (e) {
            // 忽略解析错误
        }
    };

    _logEventSource.onerror = function() {
        if (firstChunk) {
            content.textContent = '（日志连接失败，请检查项目是否在运行）';
        }
        _logEventSource.close();
        _logEventSource = null;
    };
}

// v1.1.5：日志弹窗关闭
export function closeLogsModal() {
    const modal = document.getElementById('logs-modal');
    if (modal) modal.style.display = 'none';
    // V2.1.7.2：断开 SSE 连接
    if (_logEventSource) {
        _logEventSource.close();
        _logEventSource = null;
    }
}



// === OCR 校对模式 ===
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

// OcrReview.saveCurrent / reocr 使用 patchBlock（来自 polling.js），延迟导入避免循环
import { patchBlock } from './polling.js';

export function openOcrReview() {
    if (!state.currentLeaf) return;
    state.ocrReview = new OcrReview(state.currentLeaf);
    state.ocrReview.open();
}

export function closeOcrReview() {
    if (state.ocrReview) {
        state.ocrReview.close();
        state.ocrReview = null;
    }
}

export { OcrReview };

// 删除项目记录：调用 DELETE /api/projects/{leaf}
export async function deleteProject() {
    if (!state.currentLeaf) {
        showToast('未选定项目', 'error');
        return;
    }
    if (!confirm(`确认删除「${state.currentLeaf}」的提取记录？\n\n将删除 .manga_translator/ 元数据目录（含 project.json、run.log），原图与嵌字图保留。\n删除后可重新开始流程。`)) {
        return;
    }
    try {
        const resp = await fetch(`/api/projects/${state.currentLeaf}`, { method: 'DELETE' });
        if (resp.status === 409) {
            // V2.3.2：任务卡在 running/paused 时提示强制删除
            if (confirm('任务仍在运行或暂停中，无法常规删除。\n\n是否强制删除记录？\n（强制删除会清理任务状态，可能中断正在运行的后台任务）')) {
                const forceResp = await fetch(`/api/projects/${state.currentLeaf}?force=true`, { method: 'DELETE' });
                if (!forceResp.ok) {
                    const d = await forceResp.json().catch(() => ({}));
                    showToast('强制删除失败: ' + formatError(d.detail), 'error');
                    return;
                }
                showToast('记录已强制删除，即将刷新', 'success');
                setTimeout(() => location.reload(), 600);
                return;
            }
            return;
        }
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
export function openCompareModal(leaf, imgPath) {
    state.currentLeaf = leaf;
    state.currentImagePath = imgPath;
    document.getElementById('compare-modal').style.display = 'flex';
    document.getElementById('compare-label').textContent = `嵌字前后对比: ${imgPath}`;

    // 加载原图
    document.getElementById('compare-before-img').src =
        `/api/projects/${leaf}/images/${imgPath}/preview?show_bbox=false`;

    // 加载嵌字后图片（原图同目录 _cn 后缀文件）
    document.getElementById('compare-after-img').src =
        `/api/projects/${leaf}/images/${imgPath}/embedded`;

    state.compareSlider = new CompareSlider();
    state.compareSlider.init();
}

export function closeCompareModal() {
    document.getElementById('compare-modal').style.display = 'none';
    if (state.compareSlider) {
        state.compareSlider.destroy();
        state.compareSlider = null;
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

export { CompareSlider };

// 重新嵌字此图
export async function reembedImage(leaf, imgPath) {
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

// === 目录浏览器 ===
export async function openDirectoryBrowser() {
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

export function closeDirectoryBrowser() {
    document.getElementById('directory-browser-modal').style.display = 'none';
}

export async function navigateToRoots() {
    try {
        const resp = await fetch('/api/fs/roots');
        const data = await resp.json();
        state.dbCurrentPath = null;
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

export async function navigateFs(path) {
    try {
        const resp = await fetch('/api/fs/list?path=' + encodeURIComponent(path));
        if (!resp.ok) {
            const data = await resp.json();
            alert('无法打开目录: ' + (data.detail || resp.status));
            return;
        }
        const data = await resp.json();
        state.dbCurrentPath = data.current;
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
export async function gotoPath() {
    const input = document.getElementById('db-path-input');
    if (!input) return;
    const path = input.value.trim();
    if (!path) {
        alert('请输入路径');
        return;
    }
    await navigateFs(path);
}

export async function navigateToParent() {
    if (!state.dbCurrentPath) return;
    try {
        // 通过当前路径的父目录调用 navigateFs
        const resp = await fetch('/api/fs/list?path=' + encodeURIComponent(state.dbCurrentPath));
        const data = await resp.json();
        if (data.parent) {
            await navigateFs(data.parent);
        }
    } catch (err) {
        console.error('返回上级失败:', err);
    }
}

export async function confirmSelectRoot() {
    if (!state.dbCurrentPath) {
        alert('请先选择一个目录');
        return;
    }
    // V1.1.2 Task 3：统一走 POST /api/roots（多根目录管理），
    // 与根目录管理 modal 的「添加新根目录」流程共用 addRootFromBrowser，
    // 避免维护两条「设置根目录」链路
    closeDirectoryBrowser();
    await addRootFromBrowser(state.dbCurrentPath);
    // 引导卡片场景下页面无 project-tree 元素，reloadTree 为空操作；
    // 需刷新整个页面以从引导态切换到项目列表态
    if (!document.getElementById('project-tree')) {
        window.location.reload();
    }
}

// === V1.1.2 Task 3：根目录管理 modal ===
export function openRootsManager() {
    const modal = document.getElementById('roots-manager-modal');
    if (!modal) return;
    modal.removeAttribute('hidden');
    loadRoots();
}

export function closeRootsManager() {
    const modal = document.getElementById('roots-manager-modal');
    if (!modal) return;
    modal.setAttribute('hidden', '');
}

// 拉取 /api/roots 并渲染列表；空列表时显示 empty 提示
export async function loadRoots() {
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
export function openDeleteRootModal(path) {
    const modal = document.getElementById('delete-root-modal');
    if (!modal) return;
    state._pendingDeleteRootPath = path;
    const pathEl = document.getElementById('delete-root-path');
    if (pathEl) pathEl.textContent = path;
    // 默认勾选清缓存复选框（与 spec 一致），每次打开都重置为 checked
    const checkbox = document.getElementById('delete-root-clear-cache');
    if (checkbox) checkbox.checked = true;
    modal.removeAttribute('hidden');
}

export function closeDeleteRootModal() {
    const modal = document.getElementById('delete-root-modal');
    if (!modal) return;
    modal.setAttribute('hidden', '');
    state._pendingDeleteRootPath = null;
}

export function confirmDeleteRoot(path) {
    openDeleteRootModal(path);
}

export async function executeDeleteRoot() {
    const path = state._pendingDeleteRootPath;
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

export async function deleteRoot(path, clearCache) {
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

export async function activateRoot(path) {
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
export async function addRootFromBrowser(path) {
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

// === 嵌字调整模式（Task 23）===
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

export { EmbedAdjuster };

// 初始化嵌字调整模式切换
export function initEmbedAdjustMode() {
    const compareBtn = document.getElementById('preview-mode-compare-btn');
    const adjustBtn = document.getElementById('preview-mode-adjust-btn');
    if (!compareBtn || !adjustBtn) return;  // 非项目详情页

    compareBtn.addEventListener('click', () => switchPreviewMode('compare'));
    adjustBtn.addEventListener('click', () => switchPreviewMode('adjust'));

    // 包装 closeCompareModal：关闭时重置为对比模式并销毁 EmbedAdjuster
    const origClose = window.closeCompareModal;
    window.closeCompareModal = function() {
        if (state.embedAdjuster) {
            state.embedAdjuster.destroy();
            state.embedAdjuster = null;
        }
        switchPreviewMode('compare', /*force*/ true);
        origClose();
    };
}

// 切换预览模式：compare 显示对比滑块，adjust 显示嵌字调整器
export function switchPreviewMode(mode, force) {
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
        if (state.embedAdjuster) {
            state.embedAdjuster.destroy();
            state.embedAdjuster = null;
        }
    } else if (mode === 'adjust') {
        compareBtn.classList.remove('active');
        adjustBtn.classList.add('active');
        if (slider) slider.style.display = 'none';
        if (adjustContainer) adjustContainer.style.display = '';
        // 懒加载 EmbedAdjuster
        if (!state.currentLeaf || !state.currentImagePath) {
            showToast('未指定图片', 'error');
            return;
        }
        if (state.embedAdjuster) state.embedAdjuster.destroy();
        state.embedAdjuster = new EmbedAdjuster(state.currentLeaf, state.currentImagePath);
        state.embedAdjuster.load().catch(err => {
            showToast('加载嵌字调整失败: ' + err.message, 'error');
            if (state.embedAdjuster) {
                state.embedAdjuster.destroy();
                state.embedAdjuster = null;
            }
        });
    }
}
