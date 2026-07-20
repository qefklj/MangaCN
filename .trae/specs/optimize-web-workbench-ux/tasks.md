# Tasks

## 第一阶段：架构打底（P0 必须）

- [ ] Task 1: 扩展 stage 枚举与数据模型
  - [ ] SubTask 1.1: `models/text_block.py` 新增 `STAGE_AWAITING_EXTRACT_REVIEW`、`STAGE_AWAITING_EMBED_REVIEW`、`STAGE_CANCELLED` 常量
  - [ ] SubTask 1.2: `models/project.py` 的 `Project.from_dict` 兼容新 stage（未知 stage 不报错，回退为空）
  - [ ] SubTask 1.3: `storage/project_store.py` 序列化/反序列化测试通过新 stage
  - [ ] SubTask 1.4: 补充 `tests/models/test_project.py` 新 stage 往返测试

- [ ] Task 2: 新增 `PipelineCancelled` 异常与取消信号传递
  - [ ] SubTask 2.1: `exceptions.py` 新增 `PipelineCancelled(MangaTranslatorError)`
  - [ ] SubTask 2.2: `pipeline/utils.py` 的 `ProgressTracker` 增加 `cancel_event: threading.Event` 字段与 `is_cancelled` 属性
  - [ ] SubTask 2.3: `pipeline/extract.py`、`translate.py`、`embed.py` 在每张图循环开头检查 `progress.is_cancelled`，命中抛 `PipelineCancelled`
  - [ ] SubTask 2.4: 补充 `tests/pipeline/test_runner.py` 取消信号测试

- [ ] Task 3: `run_full_pipeline` 支持三检查点与取消
  - [ ] SubTask 3.1: `pipeline/runner.py` 签名新增 `extract_checkpoint: bool = False`、`embed_checkpoint: bool = False`、`cancel_event: threading.Event | None = None`
  - [ ] SubTask 3.2: 提取完成后若 `extract_checkpoint=True`，保存 project 并 `stage=awaiting_extract_review`，return
  - [ ] SubTask 3.3: 嵌字完成后若 `embed_checkpoint=True`，保存 project 并 `stage=awaiting_embed_review`，return
  - [ ] SubTask 3.4: `PipelineCancelled` 捕获后保存已完成阶段，status 标记 cancelled
  - [ ] SubTask 3.5: 补充 `tests/pipeline/test_runner.py` 三检查点暂停测试

- [ ] Task 4: TaskManager 协作式中止能力
  - [ ] SubTask 4.1: `web/tasks.py` 的 `TaskStatus` 增加 `cancel_event`、`future` 字段
  - [ ] SubTask 4.2: `start_pipeline` / `start_embed` 保存 Future 到 TaskStatus，透传 `cancel_event` 给 runner
  - [ ] SubTask 4.3: 新增 `cancel(leaf) -> bool` 方法：`cancel_event.set()` → `future.cancel()` → `status.status = "cancelled"`
  - [ ] SubTask 4.4: `_run_pipeline` / `_run_embed` 捕获 `PipelineCancelled` 后保存已完成阶段
  - [ ] SubTask 4.5: 补充 `tests/web/test_tasks.py` 中止测试（运行中中止、已完成时中止、中止后状态正确）

- [ ] Task 5: 新增 API 端点（中止、单阶段、resume）
  - [ ] SubTask 5.1: `web/schemas.py` 新增 `StartRequest.checkpoints: list[str] = []`、`TaskStatusEnum` Literal 类型
  - [ ] SubTask 5.2: `web/routes/projects.py` 新增 `POST /api/projects/{leaf}/abort` → `task_manager.cancel(leaf)`
  - [ ] SubTask 5.3: 新增 `POST /api/projects/{leaf}/extract` / `/translate` / `/embed` 单阶段端点，校验 stage 前置条件不满足返回 409
  - [ ] SubTask 5.4: 新增 `POST /api/projects/{leaf}/resume`，根据当前 stage 决定执行下一阶段；保留 `/approve` 302 重定向到 `/resume` 30 个自然日兼容
  - [ ] SubTask 5.5: `/start` 端点接收 `checkpoints` 参数透传给 runner
  - [ ] SubTask 5.6: 补充 `tests/web/test_routes_projects.py` 新端点测试

## 第二阶段：UI 骨架（P0 必须）

- [ ] Task 6: Stepper 组件与阶段可视化
  - [ ] SubTask 6.1: `web/templates/project.html` 顶部新增 4 步 Stepper（提取→翻译→校对→嵌字）
  - [ ] SubTask 6.2: `web/static/style.css` 新增 `.stepper` / `.step.done` / `.step.active` / `.step.pending` 样式（绿对勾/蓝脉冲/灰）
  - [ ] SubTask 6.3: `web/static/app.js` 新增 `updateStepper(stage, status)` 函数，在 `pollProgress` 内调用
  - [ ] SubTask 6.4: Stepper 点击可跳转到对应阶段的块表区域（锚点）

- [ ] Task 7: 刷新按钮与局部重渲染
  - [ ] SubTask 7.1: `project.html` 在 h1 旁加 `<button id="refresh-btn" class="ghost-button">刷新</button>`
  - [ ] SubTask 7.2: `app.js` 新增 `refreshProject()`：fetch `/api/projects/{leaf}` JSON，局部替换 `#blocks-tbody` 与 `.image-grid` innerHTML，保留焦点
  - [ ] SubTask 7.3: `pollProgress` 在 `task_status` 变为 done/failed/cancelled 时自动调用 `refreshProject()`
  - [ ] SubTask 7.4: 块表抽取为独立 `<tbody id="blocks-tbody">` 模板块，支持局部替换

- [ ] Task 8: 按钮语义化与状态机
  - [ ] SubTask 8.1: `style.css` 新增 `.primary-button` / `.success-button` / `.danger-button` / `.ghost-button` 语义类
  - [ ] SubTask 8.2: `project.html` 用 `hidden` 属性替代内联 `style="display:none"`，按钮加语义类
  - [ ] SubTask 8.3: `app.js` 抽象 `ACTION_STATE` 状态表 + `setActionState(state)` 函数统一切换按钮
  - [ ] SubTask 8.4: `project.html` 新增 `<button id="abort-btn" class="danger-button" hidden>中止</button>`
  - [ ] SubTask 8.5: `app.js` 新增 `abortPipeline()` 调用 `/abort`，中止后停止轮询恢复 start-btn 文案为「重新开始」

## 第三阶段：核心交互（P1 重要）

- [ ] Task 9: bbox 可视化编辑
  - [ ] SubTask 9.1: `web/schemas.py` 的 `BlockUpdate` 增加 `bbox: list[int] | None = None`
  - [ ] SubTask 9.2: `web/routes/blocks.py` 的 `_build_changes` 处理 bbox 校验（长度=4、非负、x2>x1 && y2>y1）
  - [ ] SubTask 9.3: `project.html` 改造 `#bbox-modal` 为编辑器容器，增加 `<canvas id="bbox-editor-canvas">`
  - [ ] SubTask 9.4: `app.js` 新增 `BboxEditor` 模块：加载图片到 canvas，叠加 block 矩形，支持拖拽 4 角/4 边/整体移动
  - [ ] SubTask 9.5: 拖拽结束调用 `PATCH /api/projects/{leaf}/blocks/{id}` 提交新 bbox，刷新预览
  - [ ] SubTask 9.6: 补充 `tests/web/test_routes_blocks.py` bbox 更新测试

- [ ] Task 10: 翻译结果编辑体验优化
  - [ ] SubTask 10.1: `project.html` 块表 input→textarea，CSS `field-sizing: content` 或 JS 自动撑高
  - [ ] SubTask 10.2: `app.js` 用 `debounce(800ms)` 替代 blur 触发保存，显示 saving/saved/error 状态点
  - [ ] SubTask 10.3: `style.css` 新增 `.save-status.saving` / `.saved` / `.error` 样式（黄/绿/红圆点）
  - [ ] SubTask 10.4: 块表每行增加 80×80 缩略图，点击展开 bbox modal
  - [ ] SubTask 10.5: 表头加复选框 + 批量操作工具栏（标记全部 reviewed / 清空译文）
  - [ ] SubTask 10.6: `web/routes/blocks.py` 新增 `PATCH /api/projects/{leaf}/blocks` 批量更新端点
  - [ ] SubTask 10.7: 键盘快捷键 Tab 跳转下一块、Ctrl+S 强制保存、Esc 取消编辑

- [ ] Task 11: OCR 校对模式
  - [ ] SubTask 11.1: `project.html` 增加 `<button id="extract-only-btn">仅提取</button>`，调用 `/extract` 端点
  - [ ] SubTask 11.2: `web/routes/images.py` 的 `_render_bbox_preview` 在框旁绘制 block.text 前 20 字（黄色）
  - [ ] SubTask 11.3: `project.html` 增加 `<button id="ocr-review-btn">OCR 校对模式</button>`，切换左右分栏布局
  - [ ] SubTask 11.4: `app.js` 新增 OCR 校对模式：左侧大图+bbox 叠加，右侧 text 输入框，j/k 切换块，r 触发重新 OCR
  - [ ] SubTask 11.5: `web/routes/blocks.py` 新增 `POST /api/projects/{leaf}/blocks/{id}/reocr`，裁剪原图 bbox 调用 `OCR.recognize` 重跑
  - [ ] SubTask 11.6: text 被人工修改后块状态显示「已校正」图标

- [ ] Task 12: 嵌字后人工矫正
  - [ ] SubTask 12.1: `pipeline/embed.py` 新增 `embed_block(project, block_id, ...)` 函数，仅重新修复+渲染指定块所在图片
  - [ ] SubTask 12.2: `web/routes/blocks.py` 新增 `POST /api/projects/{leaf}/blocks/{id}/reembed` 端点
  - [ ] SubTask 12.3: `project.html` 增加嵌字预览网格，每张图卡片显示原图 + 嵌字后图并排对比 slider
  - [ ] SubTask 12.4: `app.js` 实现 image slider 组件（拖拽分割线对比前后）
  - [ ] SubTask 12.5: 每张预览图下增加「重新嵌字此图」按钮，调用 `/reembed`
  - [ ] SubTask 12.6: 补充 `tests/pipeline/test_embed.py` 单块重嵌测试

- [ ] Task 13: 文档与测试收尾
  - [ ] SubTask 13.1: 更新 `README.md` Web 工作台章节（新按钮、新流程、新端点）
  - [ ] SubTask 13.2: 更新 `docs/web-workbench-guide.md`（三阶段暂停、中止、OCR 校对、bbox 编辑操作指南）
  - [ ] SubTask 13.3: 运行全量测试，确保覆盖率 ≥ 80%（核心 ≥ 90%）
  - [ ] SubTask 13.4: 人工验收：用 `E:\星月\C2 (9675594)【k站下载异常】\[C2] Execution Story` 跑完整流程

# Task Dependencies

- Task 2 → Task 3（cancel_event 先有异常和信号，runner 才能集成）
- Task 3 → Task 4（runner 支持后 TaskManager 才能透传）
- Task 4 → Task 5（TaskManager.cancel 就绪后 API 才能调用）
- Task 1 可与 Task 2 并行（数据模型与异常独立）
- Task 6/7/8 依赖 Task 5（需要新端点支撑前端状态）
- Task 6/7/8 之间可并行
- Task 9 依赖 Task 8（按钮状态机先就绪）
- Task 10 依赖 Task 7（局部刷新先就绪）
- Task 11 依赖 Task 5（/extract 端点）+ Task 9（bbox 编辑器复用 canvas）
- Task 12 依赖 Task 3（embed_checkpoint）+ Task 9（bbox 编辑）
- Task 13 依赖所有前序任务
