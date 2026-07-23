# Tasks

## 改动 1：后端块增删端点与 Project 模型扩展（P0）

- [ ] Task 1: Project 模型新增 add_block / remove_block 方法
  - [ ] SubTask 1.1: `manga_translator/models/project.py` 的 `Project` 类新增 `add_block(image_path: str, bbox: tuple[int,int,int,int], text: str = "", orientation: str = ORIENTATION_HORIZONTAL) -> TextBlock` 方法
  - [ ] SubTask 1.2: `add_block` 内部查找对应 `ImageRecord`（按 image_path 匹配），找不到抛 `MangaTranslatorError`
  - [ ] SubTask 1.3: `add_block` 自动生成 block_id：遍历该图现有 blocks 取最大 block_idx + 1，格式 `blk_{img_idx:03d}_{new_block_idx:03d}`
  - [ ] SubTask 1.4: `add_block` 构造 `TextBlock(id, image_path, bbox, text, orientation, status=STATUS_EXTRACTED, translation=None)`，追加到 `image.blocks` 末尾，返回该 block
  - [ ] SubTask 1.5: `Project` 类新增 `remove_block(block_id: str) -> bool` 方法：遍历所有 image.blocks 找匹配 id，找到则 `image.blocks.remove(block)` 返回 True，否则返回 False
  - [ ] SubTask 1.6: 补充 `tests/models/test_project.py` 4 个测试：add_block 成功 / image 不存在抛错 / remove_block 成功 / remove_block 不存在返回 False

- [ ] Task 2: 后端创建块端点
  - [ ] SubTask 2.1: `manga_translator/web/schemas.py` 新增 `CreateBlockRequest(BaseModel)`：`image_path: str` / `bbox: list[int]`（长度 4）/ `text: str = ""` / `orientation: str = "horizontal"`
  - [ ] SubTask 2.2: `manga_translator/web/routes/blocks.py` 新增 `POST /{leaf}/blocks` 端点：接收 `CreateBlockRequest`，调用 `Project.add_block` → `save_project` → 返回 201 + `BlockResponse`
  - [ ] SubTask 2.3: 端点检查项目存在（404）/ 任务运行中（409，调 `TaskManager.is_running`）/ bbox 校验（x2>x1+10, y2>y1+10，422）
  - [ ] SubTask 2.4: 端点校验 image_path 在项目 images 中（422 + "图片不存在"）
  - [ ] SubTask 2.5: 端点校验 bbox 不超出图片边界（x2≤width, y2≤height，422）
  - [ ] SubTask 2.6: 补充 `tests/web/test_routes_blocks.py` 6 个测试：成功创建 / 项目不存在 404 / 任务运行中 409 / image_path 不存在 422 / bbox 非法 422 / bbox 超出边界 422

- [ ] Task 3: 后端删除块端点
  - [ ] SubTask 3.1: `manga_translator/web/routes/blocks.py` 新增 `DELETE /{leaf}/blocks/{block_id}` 端点：调用 `Project.remove_block`，返回 True 则 `save_project` + 204，返回 False 则 404
  - [ ] SubTask 3.2: 端点检查任务运行中（409）
  - [ ] SubTask 3.3: 补充 `tests/web/test_routes_blocks.py` 3 个测试：成功删除 204 / 块不存在 404 / 任务运行中 409

## 改动 2：校正界面分屏布局重构（P0）

- [ ] Task 4: HTML 模板重构
  - [ ] SubTask 4.1: `manga_translator/web/templates/project.html` 移除现有 `.image-grid` 与全量 `table.blocks-table` 结构（保留 `.stage-switches-panel` / `#action-area` / `.errors` / `#bbox-modal` / `#compare-modal` / `#ocr-review-modal`）
  - [ ] SubTask 4.2: 新增 `#review-layout` 容器，含三部分：
    - `#review-thumbnails`（上半区缩略图条带 + 单页数量输入框 + 分页控件）
    - `#review-main`（左侧大图区域，含 `<canvas id="review-canvas">` + 块信息栏）
    - `#review-sidebar`（右侧块表，固定宽度 480px）
  - [ ] SubTask 4.3: 缩略图条带用 Jinja2 `{% for img in images %}` 渲染，每个缩略图含 `data-img-path` / `data-page-idx` 属性
  - [ ] SubTask 4.4: 右侧块表初始为空（JS 渲染），含「+ 新增块」提示按钮（仅提示用户在左侧大图画框）
  - [ ] SubTask 4.5: 右侧块表每行结构：缩略图（80×80）+ 块 ID + OCR textarea + 译文 textarea + 状态 badge + 红色「删除」按钮
  - [ ] SubTask 4.6: 补充 `tests/web/test_review_layout_html.py` 4 个 HTML 断言：`#review-layout` 存在 / `#review-canvas` 存在 / `#review-sidebar` 存在 / 单页数量输入框存在

- [ ] Task 5: CSS 分屏布局样式
  - [ ] SubTask 5.1: `manga_translator/web/static/style.css` 新增 `#review-layout` 样式：`display: flex; flex-direction: column; gap: 12px`
  - [ ] SubTask 5.2: 新增 `#review-thumbnails` 样式：水平 flex 布局，缩略图 120px 宽，gap 8px，overflow-x auto
  - [ ] SubTask 5.3: 新增 `#review-main` 样式：`flex: 1; min-width: 0; background: #f0f0f0; border-radius: 4px`，canvas 居中显示
  - [ ] SubTask 5.4: 新增 `#review-sidebar` 样式：`width: 480px; max-height: 75vh; overflow-y: auto; background: white; border: 1px solid var(--color-border); border-radius: 4px`
  - [ ] SubTask 5.5: 新增 `#review-main` 与 `#review-sidebar` 的水平 flex 容器（`#review-content`）：`display: flex; gap: 16px`
  - [ ] SubTask 5.6: 新增 `.review-block-row` 样式：padding 8px，hover 时浅蓝背景，`.highlighted` 类黄色背景
  - [ ] SubTask 5.7: 新增 `.delete-block-btn` 红色按钮样式（与 `.danger-button` 一致）

## 改动 3：前端 ReviewLayout class 与画框交互（P0）

- [ ] Task 6: ReviewLayout class 基础结构
  - [ ] SubTask 6.1: `manga_translator/web/static/app.js` 新增 `class ReviewLayout`：构造函数接收 `leaf` / `images` / `container`，初始化状态 `currentPage=0` / `pageSize=10` / `selectedImage=null` / `selectedBlockId=null`
  - [ ] SubTask 6.2: `render()` 方法：渲染缩略图条带（按 pageSize 分页）+ 主图区 + 块表，首次默认选中第一张图
  - [ ] SubTask 6.3: `renderThumbnails()` 方法：渲染当前页缩略图，绑定 click 事件切换 `selectedImage` → `renderMain()` + `renderSidebar()`
  - [ ] SubTask 6.4: `renderMain()` 方法：加载 `selectedImage` 原图到 `#review-canvas`，按 canvas 实际尺寸计算缩放比例 `scale`，绘制所有 bbox 红框
  - [ ] SubTask 6.5: `renderSidebar()` 方法：渲染 `selectedImage.blocks` 列表，每行含缩略图 + ID + OCR textarea + 译文 textarea + 删除按钮，textarea blur 自动保存（复用现有 `bindBlockInputs` 逻辑）
  - [ ] SubTask 6.6: 补充 `tests/web/test_app.py` 2 个 JS 断言：`class ReviewLayout` 存在 / `render` 方法存在

- [ ] Task 7: 图块双向高亮联动
  - [ ] SubTask 7.1: `ReviewLayout.renderMain()` 给 canvas 绑定 click 事件：检测点击位置是否在某 bbox 内（遍历 blocks 检查 `x1≤mx≤x2 && y1≤my≤y2`）
  - [ ] SubTask 7.2: 点击命中某块：`selectedBlockId = block.id`，重绘 canvas（命中块蓝色边框，其他红色），调用 `highlightSidebarRow(block.id)` 滚动到对应行并加 `.highlighted` 类
  - [ ] SubTask 7.3: 点击空白：`selectedBlockId = null`，所有块恢复红色，移除所有 `.highlighted` 类
  - [ ] SubTask 7.4: `renderSidebar()` 给每行绑定 click 事件（非 textarea 区域）：`selectedBlockId = block.id`，调用 `highlightCanvasBlock(block.id)` 重绘 canvas 蓝色边框，自动滚动 canvas 到该块位置
  - [ ] SubTask 7.5: 补充 `tests/web/test_app.py` 2 个 JS 断言：`highlightSidebarRow` 函数存在 / `highlightCanvasBlock` 函数存在

- [ ] Task 8: 拖拽画框创建新块
  - [ ] SubTask 8.1: `ReviewLayout.renderMain()` 给 canvas 绑定 mousedown 事件：检测起点是否在现有块内，若是则进入拖动模式（Task 9），若否进入画框模式
  - [ ] SubTask 8.2: 画框模式：mousemove 实时绘制虚线矩形（`ctx.setLineDash([5,5])` + `ctx.strokeRect`），mouseup 时若面积 ≥ 100px² 弹出 `#create-block-modal` 确认框
  - [ ] SubTask 8.3: `#create-block-modal` 含：路径提示 / bbox 坐标显示 / 「自动 OCR」按钮 / 「手动输入」按钮 / 「取消」按钮
  - [ ] SubTask 8.4: 「自动 OCR」按钮 click：先 `POST /api/projects/{leaf}/blocks` 创建块（text=""）→ 立即 `POST /api/projects/{leaf}/blocks/{new_id}/reocr` → 关闭 modal → `renderSidebar()` + 高亮新块
  - [ ] SubTask 8.5: 「手动输入」按钮 click：隐藏确认按钮，显示 `<textarea>` + 「确定」按钮；确定后 `POST /api/projects/{leaf}/blocks` 创建块（含 text）→ 关闭 modal → 刷新
  - [ ] SubTask 8.6: 「取消」按钮 / ESC：关闭 modal，虚线矩形消失，不创建
  - [ ] SubTask 8.7: 补充 `tests/web/test_app.py` 2 个 HTML 断言：`#create-block-modal` 存在 / 自动 OCR 按钮 id 为 `#create-block-auto-ocr-btn`

- [ ] Task 9: 拖动已有块调整位置
  - [ ] SubTask 9.1: `ReviewLayout.renderMain()` 的 mousedown 检测命中现有块时进入拖动模式：记录 `draggedBlockId` / `dragStartMouse` / `dragStartBbox`
  - [ ] SubTask 9.2: mousemove 时实时重绘：被拖块矩形跟随鼠标移动（`newBbox = dragStartBbox + (mx-dragStartMouse.x)/scale`），其他块保持原位
  - [ ] SubTask 9.3: mouseup 时若 bbox 变化 > 1px：调用 `PATCH /api/projects/{leaf}/blocks/{block_id}` with `{bbox: newBbox}` 持久化，更新 `block.bbox` 本地缓存
  - [ ] SubTask 9.4: 拖动期间禁用 textarea 编辑（`pointer-events: none`），避免误触
  - [ ] SubTask 9.5: 补充 `tests/web/test_app.py` 1 个 JS 断言：`draggedBlockId` 变量声明存在

## 改动 4：删除块 UI 与阶段限制

- [ ] Task 10: 删除块按钮与确认
  - [ ] SubTask 10.1: `ReviewLayout.renderSidebar()` 每行渲染红色「删除」按钮（`.delete-block-btn`），data-block-id 属性
  - [ ] SubTask 10.2: 删除按钮 click：弹出确认 dialog（浏览器原生 confirm 或自定义 modal，二选一）「确认删除该块？此操作不可撤销」
  - [ ] SubTask 10.3: 确认后 `DELETE /api/projects/{leaf}/blocks/{block_id}` → 成功则 `renderSidebar()` 刷新（块表移除该行）+ `renderMain()` 重绘（图中该块消失）；失败 toast 显示错误
  - [ ] SubTask 10.4: 补充 `tests/web/test_app.py` 1 个 HTML 断言：`.delete-block-btn` 类存在

- [ ] Task 11: 阶段限制与运行中禁用
  - [ ] SubTask 11.1: `ReviewLayout` 构造函数接收 `taskStatus` 参数（来自 `/progress` 轮询），`taskStatus === "running"` 时设置 `this.readonly = true`
  - [ ] SubTask 11.2: `readonly === true` 时：删除按钮 disabled + 隐藏 / canvas 鼠标光标 `not-allowed` / 不绑定 mousedown 画框事件 / 不绑定拖动事件
  - [ ] SubTask 11.3: `pollProgress` 在 task_status 变化时调用 `reviewLayout.setReadonly(taskStatus === "running")` 同步状态
  - [ ] SubTask 11.4: 所有暂停阶段（awaiting_extract_review / awaiting_review / awaiting_embed_review）默认 `readonly = false`，允许增删
  - [ ] SubTask 11.5: 补充 `tests/web/test_app.py` 1 个 JS 断言：`setReadonly` 方法存在

## 改动 5：文档与测试收尾

- [ ] Task 12: 文档更新
  - [ ] SubTask 12.1: `README.md` 新增 v1.1.3 版本历史条目，覆盖 3 个改动（分屏布局 / 增删块 / 联动高亮）
  - [ ] SubTask 12.2: `docs/web-workbench-guide.md` 新增章节：「校正界面分屏布局」/「添加新块」/「删除块」/「拖动调整位置」操作说明

- [ ] Task 13: 全量测试与回归
  - [ ] SubTask 13.1: 运行 `pytest tests/ -v` 确保所有测试通过
  - [ ] SubTask 13.2: 运行 `pytest tests/ --cov=manga_translator --cov-report=term-missing` 确认整体覆盖率 ≥ 80%，核心改动（blocks 路由 / Project 模型 / ReviewLayout）覆盖率 ≥ 90%
  - [ ] SubTask 13.3: 人工验收：用真实漫画目录跑一遍 提取 → 校对阶段画框添加新块 → 自动 OCR → 拖动调整 → 删除误检块 → 通过校对 → 嵌字 完整流程

# Task Dependencies

- Task 1 → Task 2 / 3（Project.add_block / remove_block 先有，端点才能调用）
- Task 2 / 3 可并行（POST 与 DELETE 端点独立）
- Task 4 → Task 5（HTML 结构先有，CSS 才能写样式）
- Task 5 → Task 6（CSS 就绪后 ReviewLayout 才能渲染）
- Task 6 → Task 7 / 8 / 9（基础渲染先有，再增加联动 / 画框 / 拖动）
- Task 7 / 8 / 9 可并行（三个独立交互特性）
- Task 10 / 11 依赖 Task 6（删除按钮在 sidebar 内）
- Task 12 / 13 依赖所有前序任务
