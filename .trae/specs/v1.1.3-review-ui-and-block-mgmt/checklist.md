# v1.1.3 校正界面优化与块增删管理 Checklist

## 改动 1：后端块增删端点与 Project 模型扩展

- [x] `Project.add_block(image_path, bbox, text, orientation) -> TextBlock` 方法已实现
- [x] `add_block` 自动生成 block_id 格式 `blk_{img_idx:03d}_{new_block_idx:03d}`
- [x] `add_block` 在 image_path 不存在时抛 `MangaTranslatorError`
- [x] `Project.remove_block(block_id) -> bool` 方法已实现
- [x] `remove_block` 找到并移除返回 True，块不存在返回 False
- [x] `POST /api/projects/{leaf}/blocks` 端点存在
- [x] 端点接收 `CreateBlockRequest`（image_path / bbox / text / orientation）
- [x] 端点返回 201 Created + `BlockResponse`
- [x] 端点项目不存在返回 404
- [x] 端点任务运行中返回 409
- [x] 端点 image_path 不在项目 images 中返回 422
- [x] 端点 bbox 非法（x2≤x1+10 或 y2≤y1+10）返回 422
- [x] 端点 bbox 超出图片边界返回 422
- [x] `DELETE /api/projects/{leaf}/blocks/{block_id}` 端点存在
- [x] 删除成功返回 204 No Content
- [x] 块不存在返回 404
- [x] 删除任务运行中返回 409
- [x] `tests/models/test_project.py` 4 个测试通过（add 成功 / image 不存在 / remove 成功 / remove 不存在）
- [x] `tests/web/test_routes_blocks.py` 9 个测试通过（6 创建 + 3 删除）

## 改动 2：校正界面分屏布局重构

- [x] `project.html` 移除现有 `.image-grid` 与全量 `table.blocks-table`
- [x] `project.html` 新增 `#review-layout` 容器
- [x] `#review-thumbnails` 缩略图条带含 `data-img-path` / `data-page-idx` 属性
- [x] `#review-main` 含 `<canvas id="review-canvas">` + 块信息栏
- [x] `#review-sidebar` 块表容器，固定宽度 480px
- [x] 单页数量输入框存在（默认 10，可改 5/20/50）
- [x] 分页控件存在（上一页 / 下一页 / 当前页码）
- [x] 右侧块表每行结构：缩略图 + 块 ID + OCR textarea + 译文 textarea + 状态 badge + 删除按钮
- [x] `style.css` `#review-layout` flex column 布局样式已添加
- [x] `#review-thumbnails` 水平 flex + overflow-x auto 样式已添加
- [x] `#review-main` flex 1 + 灰色背景 + canvas 居中样式已添加
- [x] `#review-sidebar` 固定宽度 480px + max-height 75vh + overflow-y auto 样式已添加
- [x] `.review-block-row` padding 8px + hover 浅蓝 + `.highlighted` 黄色背景样式已添加
- [x] `.delete-block-btn` 红色按钮样式已添加
- [x] `tests/web/test_review_layout_html.py` 4 个 HTML 断言通过

## 改动 3：前端 ReviewLayout class 与画框交互

- [x] `class ReviewLayout` 已实现，构造函数接收 leaf / images / container
- [x] `render()` 方法渲染缩略图条带 + 主图 + 块表
- [x] `renderThumbnails()` 按 pageSize 分页渲染缩略图
- [x] 缩略图 click 事件切换 selectedImage → renderMain + renderSidebar
- [x] `renderMain()` 加载原图到 canvas，绘制所有 bbox 红框
- [x] `renderSidebar()` 渲染 selectedImage.blocks 列表
- [x] textarea blur 自动保存（复用现有 `bindBlockInputs` 逻辑）
- [x] canvas click 检测点击位置是否在某 bbox 内
- [x] 点击命中块时 `selectedBlockId` 更新 + 重绘蓝色边框 + `highlightSidebarRow` 滚动到对应行
- [x] 点击空白时所有块恢复红色 + 移除 `.highlighted` 类
- [x] sidebar 行 click 事件触发 `highlightCanvasBlock` 重绘蓝色边框
- [x] canvas 自动滚动到该块位置
- [x] mousedown 检测起点是否在现有块内（拖动 vs 画框）
- [x] 画框模式 mousemove 实时绘制虚线矩形
- [x] 画框面积 ≥ 100px² 时弹出 `#create-block-modal`
- [x] `#create-block-modal` 含 bbox 坐标显示 + 「自动 OCR」/「手动输入」/「取消」三按钮
- [x] 「自动 OCR」按钮 click 调 POST /blocks + POST /blocks/{id}/reocr
- [x] 「手动输入」按钮 click 显示 textarea + 确定按钮
- [x] 「取消」按钮 / ESC 关闭 modal 不创建
- [x] mousedown 命中现有块时进入拖动模式
- [x] mousemove 实时重绘被拖块跟随鼠标
- [x] mouseup 时若 bbox 变化 > 1px 调 PATCH /blocks/{id} 持久化
- [x] 拖动期间禁用 textarea 编辑
- [x] `tests/web/test_app.py` 7 个 JS 断言通过（class 存在 / render / highlightSidebarRow / highlightCanvasBlock / create-block-modal / auto-ocr-btn / draggedBlockId）

## 改动 4：删除块 UI 与阶段限制

- [x] sidebar 每行渲染红色「删除」按钮
- [x] 删除按钮 click 弹出确认 dialog
- [x] 确认后 DELETE /blocks/{id} + 刷新 sidebar + 重绘 canvas
- [x] 失败时 toast 显示错误
- [x] `ReviewLayout` 构造函数接收 `taskStatus` 参数
- [x] `taskStatus === "running"` 时 `readonly = true`
- [x] readonly 时删除按钮 disabled + 隐藏
- [x] readonly 时 canvas 鼠标光标 `not-allowed`
- [x] readonly 时不绑定 mousedown 画框 / 拖动事件
- [x] `pollProgress` 在 task_status 变化时调用 `reviewLayout.setReadonly()`
- [x] 所有暂停阶段（awaiting_extract_review / awaiting_review / awaiting_embed_review）默认 `readonly = false`
- [x] `tests/web/test_app.py` 2 个 JS 断言通过（`.delete-block-btn` / `setReadonly`）

## 改动 5：文档与测试

- [x] `README.md` 新增 v1.1.3 版本历史条目，覆盖 3 个改动
- [x] `docs/web-workbench-guide.md` 新增章节：校正界面分屏布局 / 添加新块 / 删除块 / 拖动调整位置
- [x] `pytest tests/ -v` 全量通过（553 tests passed, 0 errors, 0 failures, 0 skipped）
- [x] 整体覆盖率 ≥ 80%
- [x] 核心改动（blocks 路由 / Project 模型 / ReviewLayout）覆盖率 ≥ 90%
- [ ] 人工验收：完整流程跑通（提取 → 校对阶段画框添加新块 → 自动 OCR → 拖动调整 → 删除误检块 → 通过校对 → 嵌字） **待用户在浏览器内启动 `manga-translator web` 实际跑通完整链路后勾选**
