// ReviewLayout class（校正界面分屏布局）
// 依赖 utils.js（state/常量/工具）, polling.js（refreshProject, patchBlock）。
import { state, STATUS_CN, showToast, formatError } from './utils.js';
import { refreshProject, patchBlock } from './polling.js';

// ====================================================================
// === V1.1.3 Task 6：校正界面分屏布局 ReviewLayout ===
// ====================================================================
//
// 实现要点：
// - 上半区缩略图条带：分页渲染（pageSize 可调），点击切图
// - 下半区左大图：Canvas 2D 绘制原图 + bbox 矩形（高亮块蓝色，其余红色）
// - 下半区右侧块表：textarea blur 复用 patchBlock 保存 OCR/译文
// - canvas 仅渲染，不绑定交互（画框创建块/拖拽调整 bbox 由 Task 7+ 添加）
// - toolbar 事件用 dataset.bound='1' 去重，避免 render() 多次调用重复绑定

export class ReviewLayout {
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
        // V1.19.0：8-handle resize 状态
        this.resizeHandle = null;  // 当前拖拽的 handle 名称（'tl'|'tr'|'bl'|'br'|'t'|'b'|'l'|'r'）
        this.resizeStartBbox = null;  // resize 起点 bbox
        this.resizeStartMouse = null;  // resize 起点鼠标坐标
    }

    // V1.19.0：8-handle 变换函数与光标映射
    static HANDLES = {
        tl: (b, dx, dy) => [b[0]+dx, b[1]+dy, b[2],     b[3]],
        tr: (b, dx, dy) => [b[0],     b[1]+dy, b[2]+dx, b[3]],
        bl: (b, dx, dy) => [b[0]+dx, b[1],     b[2],     b[3]+dy],
        br: (b, dx, dy) => [b[0],     b[1],     b[2]+dx, b[3]+dy],
        t:  (b, dx, dy) => [b[0],     b[1]+dy, b[2],     b[3]],
        b:  (b, dx, dy) => [b[0],     b[1],     b[2],     b[3]+dy],
        l:  (b, dx, dy) => [b[0]+dx, b[1],     b[2],     b[3]],
        r:  (b, dx, dy) => [b[0],     b[1],     b[2]+dx, b[3]],
    };
    static CURSORS = {
        tl: 'nw-resize', tr: 'ne-resize', bl: 'sw-resize', br: 'se-resize',
        t: 'n-resize', b: 's-resize', l: 'w-resize', r: 'e-resize',
        body: 'move', none: 'default',
    };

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

        // V1.19.0：在选中块上绘制 8 个 handle
        if (this.selectedBlockId) {
            const selBlock = img.blocks.find(b => b.id === this.selectedBlockId);
            if (selBlock) {
                this._drawHandles(this.ctx, selBlock.bbox);
            }
        }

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

    // V1.19.0：按 blockId 查找块
    _findBlockById(blockId) {
        if (!this.selectedImage) return null;
        return this.selectedImage.blocks.find(b => b.id === blockId) || null;
    }

    // V1.19.0：检测鼠标是否命中选中块的 8 个 handle
    _hitTestHandle(mousePos) {
        if (!this.selectedBlockId) return null;
        const block = this._findBlockById(this.selectedBlockId);
        if (!block) return null;
        const [x1, y1, x2, y2] = block.bbox;
        const handles = {
            tl: [x1, y1], tr: [x2, y1], bl: [x1, y2], br: [x2, y2],
            t: [(x1+x2)/2, y1], b: [(x1+x2)/2, y2],
            l: [x1, (y1+y2)/2], r: [x2, (y1+y2)/2],
        };
        const THRESHOLD = 6 / this.scale;
        for (const [name, [hx, hy]] of Object.entries(handles)) {
            if (Math.abs(mousePos.x - hx) < THRESHOLD && Math.abs(mousePos.y - hy) < THRESHOLD) {
                return name;
            }
        }
        return null;
    }

    // V1.19.0：供外部调用选中某块进入编辑模式
    setSelectedBlock(blockId) {
        this.selectedBlockId = blockId;
        this.renderMain();
        this.renderSidebar();
        const block = this._findBlockById(blockId);
        if (block) {
            const [x1, y1, x2, y2] = block.bbox;
            const cx = (x1 + x2) / 2;
            const cy = (y1 + y2) / 2;
            const container = this.container.querySelector('#review-canvas-container');
            if (container) {
                container.scrollTo(cx * this.scale - container.clientWidth / 2, cy * this.scale - container.clientHeight / 2);
            }
        }
    }

    // V1.19.0：绘制选中块的 8 个 handle
    _drawHandles(ctx, bbox) {
        const [x1, y1, x2, y2] = bbox;
        const handles = [
            [x1, y1], [x2, y1], [x1, y2], [x2, y2],
            [(x1+x2)/2, y1], [(x1+x2)/2, y2],
            [x1, (y1+y2)/2], [x2, (y1+y2)/2],
        ];
        ctx.fillStyle = '#fff';
        ctx.strokeStyle = '#000';
        ctx.lineWidth = 1;
        for (const [hx, hy] of handles) {
            ctx.fillRect(hx*this.scale-4, hy*this.scale-4, 8, 8);
            ctx.strokeRect(hx*this.scale-4, hy*this.scale-4, 8, 8);
        }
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

            // V2.1.9：review_flag 校正标记
            const flagBadge = node.querySelector('.review-block-flag');
            if (block.review_flag) {
                flagBadge.textContent = block.review_flag;
                flagBadge.style.display = '';
            } else {
                flagBadge.style.display = 'none';
            }

            // V2.0.4.9：ocr_fallback 黄色横幅（VL/PaddleOCR 退回 manga-ocr）
            const fallbackBanner = node.querySelector('.review-block-fallback-banner');
            if (fallbackBanner) {
                fallbackBanner.style.display = block.ocr_fallback ? '' : 'none';
            }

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
            // V1.17：readonly 状态显式控制 disabled 与 display
            delBtn.disabled = this.readonly;
            delBtn.style.display = this.readonly ? 'none' : '';
            // Task 10：绑定 click 事件，调用抽取出的 _deleteBlock 方法
            delBtn.addEventListener('click', () => this._deleteBlock(block.id));

            // 单块 OCR / 翻译按钮：readonly 模式下与删除按钮一并隐藏
            const reocrBtn = node.querySelector('.reocr-block-btn');
            const retranslateBtn = node.querySelector('.retranslate-block-btn');
            reocrBtn.disabled = this.readonly;
            retranslateBtn.disabled = this.readonly;
            reocrBtn.style.display = this.readonly ? 'none' : '';
            retranslateBtn.style.display = this.readonly ? 'none' : '';
            reocrBtn.addEventListener('click', () => this.reocrBlock(block.id));
            retranslateBtn.addEventListener('click', () => this.retranslateBlock(block.id));

            // Task 7：行 click 事件触发 canvas 高亮联动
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
        this.selectedBlockId = blockId;
        this.renderMain();
        // 可选：滚动 canvas 容器到该块的位置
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
        const mousePos = { x: mx, y: my };

        // V1.19.0：优先检测 handle 命中
        const handle = this._hitTestHandle(mousePos);
        if (handle && this.selectedBlockId) {
            this.resizeHandle = handle;
            this.resizeStartBbox = [...this._findBlockById(this.selectedBlockId).bbox];
            this.resizeStartMouse = { x: mx, y: my };
            this.canvas.style.cursor = ReviewLayout.CURSORS[handle];
            return;
        }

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
        const rect = this.canvas.getBoundingClientRect();
        const mx = (e.clientX - rect.left) / this.scale;
        const my = (e.clientY - rect.top) / this.scale;
        const mousePos = { x: mx, y: my };

        // V1.19.0：resize 模式
        if (this.resizeHandle) {
            const dx = mousePos.x - this.resizeStartMouse.x;
            const dy = mousePos.y - this.resizeStartMouse.y;
            const newBbox = ReviewLayout.HANDLES[this.resizeHandle](this.resizeStartBbox, dx, dy);
            // 确保最小尺寸
            if (newBbox[2] - newBbox[0] < 10 || newBbox[3] - newBbox[1] < 10) return;
            const block = this._findBlockById(this.selectedBlockId);
            if (block) {
                block.bbox = newBbox;
                this.renderMain();
            }
            return;
        }

        if (!this.draggedBlockId) {
            // V1.19.0：悬停 handle 时显示 resize 光标
            if (!this.resizeHandle) {
                const handle = this._hitTestHandle(mousePos);
                if (handle) {
                    this.canvas.style.cursor = ReviewLayout.CURSORS[handle];
                } else {
                    this.canvas.style.cursor = '';
                }
            }
            return;
        }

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
        // V1.19.0：resize 结束，持久化
        if (this.resizeHandle) {
            const block = this._findBlockById(this.selectedBlockId);
            if (block) {
                // 取整避免浮点误差，与后端 int 坐标一致
                const newBbox = block.bbox.map(Math.round);
                block.bbox = newBbox;
                try {
                    await patchBlock(block.id, 'bbox', newBbox);
                    showToast('块大小已保存', 'success');
                } catch (err) {
                    showToast('保存失败: ' + err.message, 'error');
                    block.bbox = this.resizeStartBbox;  // 回滚
                    this.renderMain();
                }
            }
            this.resizeHandle = null;
            this.resizeStartBbox = null;
            this.resizeStartMouse = null;
            this.canvas.style.cursor = '';
            return;
        }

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
        // V2.1.10：区分空白区与块命中，命中块时显示块操作菜单
        if (!this.selectedImage) return;
        if (this.readonly) return;
        e.preventDefault();
        const rect = this.canvas.getBoundingClientRect();
        const mx = (e.clientX - rect.left) / this.scale;
        const my = (e.clientY - rect.top) / this.scale;

        // 检测是否命中已有块
        const hitBlock = this._hitTestBlock(mx, my);

        if (hitBlock) {
            // 命中块：选中该块并显示块操作菜单
            this.selectedBlockId = hitBlock.id;
            this.renderMain();
            this._showBlockContextMenu(e.clientX, e.clientY, hitBlock.id);
        } else {
            // 未命中块：显示原"新建文字块"菜单
            this.pendingCreatePos = { x: mx, y: my };
            this.contextMenuPos = { x: e.clientX, y: e.clientY };
            this._showContextMenu(e.clientX, e.clientY);
        }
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

    // V2.1.10：块操作右键菜单
    _showBlockContextMenu(x, y, blockId) {
        const menu = document.getElementById('review-block-context-menu');
        if (!menu) return;
        menu.style.display = 'block';
        menu.style.left = x + 'px';
        menu.style.top = y + 'px';
        this._contextMenuBlockId = blockId;

        if (!menu.dataset.bound) {
            menu.dataset.bound = '1';

            // 显示提取字体颜色
            menu.querySelector('#context-menu-show-color').addEventListener('click', () => {
                this._hideBlockContextMenu();
                this._showBlockColor(this._contextMenuBlockId);
            });

            // 过滤所有该字体颜色的文本框
            menu.querySelector('#context-menu-filter-color').addEventListener('click', () => {
                this._hideBlockContextMenu();
                this._filterBlocksByColor(this._contextMenuBlockId);
            });

            menu.addEventListener('mouseleave', () => this._hideBlockContextMenu());
        }

        // 点击页面其他区域关闭菜单
        const closeHandler = (evt) => {
            if (!menu.contains(evt.target)) {
                this._hideBlockContextMenu();
                document.removeEventListener('click', closeHandler);
            }
        };
        setTimeout(() => document.addEventListener('click', closeHandler), 0);
    }

    _hideBlockContextMenu() {
        const menu = document.getElementById('review-block-context-menu');
        if (menu) menu.style.display = 'none';
    }

    // V2.1.10：显示块的提取字体颜色
    async _showBlockColor(blockId) {
        if (!this.leaf) return;
        try {
            const resp = await fetch(
                `/api/projects/${encodeURIComponent(this.leaf)}/blocks/${encodeURIComponent(blockId)}/color`,
                { method: 'GET' }
            );
            if (!resp.ok) {
                const err = await resp.json().catch(() => ({}));
                alert(`提取颜色失败: ${err.detail || resp.statusText}`);
                return;
            }
            const data = await resp.json();
            const [r, g, b] = data.color;
            const hex = data.color_hex;

            // 填充弹窗内容
            const popup = document.getElementById('color-display-popup');
            const swatch = document.getElementById('color-popup-swatch');
            const hexEl = document.getElementById('color-popup-hex');
            const rgbEl = document.getElementById('color-popup-rgb');

            if (!popup || !swatch || !hexEl || !rgbEl) return;

            swatch.style.backgroundColor = hex;
            hexEl.textContent = hex;
            rgbEl.textContent = `RGB(${r}, ${g}, ${b})`;

            // 显示弹窗
            popup.style.display = 'block';

            // 绑定关闭事件（一次性）
            const closeBtn = document.getElementById('color-popup-close');
            if (closeBtn && !closeBtn.dataset.bound) {
                closeBtn.dataset.bound = '1';
                closeBtn.addEventListener('click', () => {
                    popup.style.display = 'none';
                });
            }

            // 点击弹窗外部关闭
            const outsideHandler = (evt) => {
                if (!popup.contains(evt.target)) {
                    popup.style.display = 'none';
                    document.removeEventListener('click', outsideHandler);
                }
            };
            setTimeout(() => document.addEventListener('click', outsideHandler), 0);
        } catch (err) {
            alert(`提取颜色失败: ${err.message}`);
        }
    }

    // V2.1.10：过滤所有同色块并删除
    async _filterBlocksByColor(blockId) {
        if (!this.leaf) return;
        try {
            // 第一步：获取匹配块列表
            const matchResp = await fetch(
                `/api/projects/${encodeURIComponent(this.leaf)}/blocks:match-color`,
                {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ block_id: blockId, tolerance: 30 }),
                }
            );
            if (!matchResp.ok) {
                const err = await matchResp.json().catch(() => ({}));
                alert(`颜色匹配失败: ${err.detail || matchResp.statusText}`);
                return;
            }
            const matchData = await matchResp.json();
            const matchingIds = matchData.matching_block_ids;
            const hex = matchData.color_hex;

            // 排除当前选中的块自身
            const toDelete = matchingIds.filter(id => id !== blockId);

            if (toDelete.length === 0) {
                alert('没有找到其他相同字体颜色的文本框');
                return;
            }

            // 第二步：弹窗确认
            const confirmed = confirm(
                `将删除 ${toDelete.length} 个相同字体颜色(${hex})的文本框（不含当前块），确认？`
            );
            if (!confirmed) return;

            // 第三步：批量删除
            const deleteResp = await fetch(
                `/api/projects/${encodeURIComponent(this.leaf)}/blocks:batch-delete`,
                {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ block_ids: toDelete }),
                }
            );
            if (!deleteResp.ok) {
                const err = await deleteResp.json().catch(() => ({}));
                alert(`批量删除失败: ${err.detail || deleteResp.statusText}`);
                return;
            }
            const deleteData = await deleteResp.json();

            // 第四步：刷新视图
            alert(`已删除 ${deleteData.deleted} 个文本框`);
            await refreshProject();

        } catch (err) {
            alert(`过滤失败: ${err.message}`);
        }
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
                    const createResp = await fetch(`/api/projects/${state.currentLeaf}/blocks`, {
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
        // V2.1.8：页码快速跳转
        const jumpInput = this.container.querySelector('#review-page-jump');
        const jumpBtn = this.container.querySelector('#review-jump-page');
        if (jumpInput && !jumpInput.dataset.bound) {
            jumpInput.dataset.bound = '1';
            const doJump = () => {
                const totalPages = Math.ceil(this.images.length / this.pageSize);
                const val = parseInt(jumpInput.value, 10);
                if (val >= 1 && val <= totalPages) {
                    this.currentPage = val - 1;
                    this.renderThumbnails();
                }
            };
            jumpInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') doJump(); });
            if (jumpBtn) jumpBtn.addEventListener('click', doJump);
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
        // V1.19.2：重写摘要按钮（B7）
        const rewriteSummaryBtn = this.container.querySelector('#rewrite-summary-btn');
        if (rewriteSummaryBtn && !rewriteSummaryBtn.dataset.bound) {
            rewriteSummaryBtn.dataset.bound = '1';
            rewriteSummaryBtn.addEventListener('click', () => this.rewriteSummary());
        }
        // V2.1.0.5：顶部保存全部修改按钮
        const saveAllBtn = this.container.querySelector('#save-all-blocks-btn');
        if (saveAllBtn && !saveAllBtn.dataset.bound) {
            saveAllBtn.dataset.bound = '1';
            saveAllBtn.addEventListener('click', () => this.saveAllBlocks());
        }
        // V2.4.1：问题块重做按钮（V2.4.2 移至顶部 action-area，不在侧栏容器内，用全局选择器）
        const reworkExtractBtn = document.getElementById('rework-extract-btn');
        if (reworkExtractBtn && !reworkExtractBtn.dataset.bound) {
            reworkExtractBtn.dataset.bound = '1';
            reworkExtractBtn.addEventListener('click', () => this.reworkTargets('reextract'));
        }
        const reworkRetranslateBtn = document.getElementById('rework-retranslate-btn');
        if (reworkRetranslateBtn && !reworkRetranslateBtn.dataset.bound) {
            reworkRetranslateBtn.dataset.bound = '1';
            reworkRetranslateBtn.addEventListener('click', () => this.reworkTargets('retranslate'));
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
            const resp = await fetch(`/api/projects/${state.currentLeaf}/reocr`, {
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
        // V1.19.2：显示 loading + 差异化 toast（B6）
        if (!this.selectedImage) {
            showToast('未选择图片', 'warning');
            return;
        }
        const blocks = this.selectedImage.blocks;
        if (!blocks.length) {
            showToast('当前图片无文字块', 'warning');
            return;
        }
        // V1.19.2：调用前禁用按钮 + 改文案，避免用户重复点击
        const btn = this.container.querySelector('#batch-retranslate-btn');
        const originalText = btn ? btn.textContent : '';
        if (btn) {
            btn.disabled = true;
            btn.textContent = '重翻中...';
        }
        try {
            const resp = await fetch(`/api/projects/${state.currentLeaf}/retranslate`, {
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
            // V1.19.2：根据 previous_summary_used 字段差异化 toast
            const count = data.updated != null ? data.updated : blocks.length;
            const summaryHint = data.previous_summary_used ? '（使用前文摘要）' : '（无前文摘要）';
            showToast(`已重新翻译 ${count} 个文字块${summaryHint}`, 'success');
        } catch (err) {
            showToast('重新翻译失败: ' + err.message, 'error');
        } finally {
            // V1.19.2：无论成功失败都恢复按钮状态
            if (btn) {
                btn.disabled = false;
                btn.textContent = originalText;
            }
        }
    }

    // V1.19.2：重写当前图片所在 chunk 的摘要（B7）
    // 使用场景：用户修改译文后希望刷新摘要，或 LLM 生成的摘要质量不佳
    async rewriteSummary() {
        if (!this.selectedImage) {
            showToast('未选择图片', 'warning');
            return;
        }
        // V1.19.2：调用前禁用按钮 + 改文案，避免用户重复点击
        const btn = this.container.querySelector('#rewrite-summary-btn');
        const originalText = btn ? btn.textContent : '';
        if (btn) {
            btn.disabled = true;
            btn.textContent = '重写中...';
        }
        try {
            const resp = await fetch(`/api/projects/${state.currentLeaf}/rewrite-summary`, {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({ image_path: this.selectedImage.path })
            });
            if (!resp.ok) {
                const d = await resp.json().catch(() => ({}));
                throw new Error(formatError(d.detail) || '请求失败');
            }
            const data = await resp.json();
            // V1.19.2：重写摘要不改变 block 数据，无需 refreshProject / 重新渲染
            showToast(`已重写摘要（${data.summary_length} 字）`, 'success');
        } catch (err) {
            showToast('重写摘要失败: ' + err.message, 'error');
        } finally {
            // V1.19.2：无论成功失败都恢复按钮状态
            if (btn) {
                btn.disabled = false;
                btn.textContent = originalText;
            }
        }
    }

    // 单块重新 OCR：调用块级 reocr 端点，成功后刷新项目数据并重渲染
    async reocrBlock(blockId) {
        try {
            const resp = await fetch(
                `/api/projects/${state.currentLeaf}/blocks/${blockId}/reocr`,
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
                `/api/projects/${state.currentLeaf}/blocks/${blockId}/retranslate`,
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

    // V2.4.1：问题块重做（问题块重新提取 / 问题块重新翻译），异步任务 + toast 反馈
    async reworkTargets(reworkType) {
        const label = reworkType === 'reextract' ? '问题块重新提取' : '问题块重新翻译';
        const btnId = reworkType === 'reextract' ? 'rework-extract-btn' : 'rework-retranslate-btn';
        const btn = document.getElementById(btnId);
        const originalText = btn ? btn.textContent : '';
        if (btn) {
            btn.disabled = true;
            btn.textContent = '处理中...';
        }
        try {
            const resp = await fetch(`/api/projects/${state.currentLeaf}/rework`, {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({ rework_type: reworkType })
            });
            if (!resp.ok) {
                const d = await resp.json().catch(() => ({}));
                throw new Error(formatError(d.detail) || '请求失败');
            }
            showToast(`${label}：已提交，任务后台执行中`, 'success');
            // 任务完成后轮询刷新项目（复用现有任务状态监听）
            // 详情页已有 pollProgress / SSE 机制，任务终态后 reloadTree/refreshProject 自动刷新
        } catch (err) {
            showToast(`${label}失败: ` + err.message, 'error');
        } finally {
            if (btn) {
                btn.disabled = false;
                btn.textContent = originalText;
            }
        }
    }

    // V2.1.0.5：保存当前图片所有文字块的 OCR 和译文修改
    async saveAllBlocks() {
        if (!this.selectedImage) {
            showToast('未选择图片', 'warning');
            return;
        }
        const blocks = this.selectedImage.blocks;
        if (!blocks.length) {
            showToast('当前图片无文字块', 'warning');
            return;
        }
        const btn = this.container.querySelector('#save-all-blocks-btn');
        const originalText = btn ? btn.textContent : '';
        if (btn) {
            btn.disabled = true;
            btn.textContent = '保存中...';
        }
        let saved = 0;
        const rows = this.container.querySelectorAll('.review-block-row');
        for (const row of rows) {
            const blockId = row.dataset.blockId;
            if (!blockId) continue;
            const ocrTextarea = row.querySelector('.review-block-ocr');
            const transTextarea = row.querySelector('.review-block-translation');
            if (!ocrTextarea && !transTextarea) continue;
            try {
                if (ocrTextarea) {
                    await patchBlock(blockId, 'text', ocrTextarea.value);
                }
                if (transTextarea) {
                    await patchBlock(blockId, 'translation', transTextarea.value);
                }
                saved++;
            } catch (err) {
                showToast(`块 ${blockId} 保存失败: ${err.message}`, 'error');
            }
        }
        if (btn) {
            btn.disabled = false;
            btn.textContent = originalText;
        }
        if (saved > 0) {
            showToast(`已保存 ${saved} 个文字块`, 'success');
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
        const saveAllBtn = this.container.querySelector('#save-all-blocks-btn');
        // V2.4.1：问题块重做按钮在任务运行中同样禁用（V2.4.2 不在侧栏内，用全局选择器）
        const reworkExtractBtn = document.getElementById('rework-extract-btn');
        const reworkRetranslateBtn = document.getElementById('rework-retranslate-btn');
        if (reocrBtn) reocrBtn.disabled = this.readonly;
        if (retranslateBtn) retranslateBtn.disabled = this.readonly;
        if (saveAllBtn) saveAllBtn.disabled = this.readonly;
        if (reworkExtractBtn) reworkExtractBtn.disabled = this.readonly;
        if (reworkRetranslateBtn) reworkRetranslateBtn.disabled = this.readonly;
    }
}
