# Web 工作台体验优化 Checklist

## 第一阶段：架构打底（P0 必须）

- [ ] `STAGE_AWAITING_EXTRACT_REVIEW`、`STAGE_AWAITING_EMBED_REVIEW`、`STAGE_CANCELLED` 常量已定义
- [ ] `Project.from_dict` 对新 stage 往返序列化测试通过
- [ ] `Project.from_dict` 对未知 stage 不报错（向后兼容）
- [ ] `PipelineCancelled` 异常类已定义，继承 `MangaTranslatorError`
- [ ] `ProgressTracker.cancel_event` 字段与 `is_cancelled` 属性可用
- [ ] `extract.py` / `translate.py` / `embed.py` 每张图循环开头检查 `progress.is_cancelled`
- [ ] 命中取消信号后抛 `PipelineCancelled`，已完成图片结果已保存
- [ ] `run_full_pipeline` 签名含 `extract_checkpoint` / `embed_checkpoint` / `cancel_event`
- [ ] `extract_checkpoint=True` 时提取后 stage=`awaiting_extract_review` 并 return
- [ ] `embed_checkpoint=True` 时嵌字后 stage=`awaiting_embed_review` 并 return
- [ ] `PipelineCancelled` 被捕获后保存已完成阶段，status 标记 cancelled
- [ ] `TaskStatus` 含 `cancel_event` 与 `future` 字段
- [ ] `start_pipeline` / `start_embed` 保存 Future 并透传 `cancel_event`
- [ ] `TaskManager.cancel(leaf)` 方法存在且返回 bool
- [ ] `cancel()` 执行顺序：`cancel_event.set()` → `future.cancel()` → `status.status = "cancelled"`
- [ ] `POST /api/projects/{leaf}/abort` 端点存在并返回 `{"task_status": "cancelled"}`
- [ ] `POST /api/projects/{leaf}/extract` / `/translate` / `/embed` 单阶段端点存在
- [ ] 单阶段端点校验 stage 前置条件，不满足返回 409
- [ ] `POST /api/projects/{leaf}/resume` 端点存在，根据当前 stage 决定下一阶段
- [ ] `/approve` 端点保留并 302 重定向到 `/resume`
- [ ] `/start` 端点接收 `checkpoints: list[str]` 参数透传给 runner
- [ ] `tests/web/test_tasks.py` 含运行中中止、已完成时中止、中止后状态正确三类测试
- [ ] `tests/pipeline/test_runner.py` 含三检查点暂停测试与取消信号测试

## 第二阶段：UI 骨架（P0 必须）

- [ ] `project.html` 顶部含 4 步 Stepper（提取→翻译→校对→嵌字）
- [ ] `.step.done` 绿对勾、`.step.active` 蓝脉冲、`.step.pending` 灰色样式已定义
- [ ] `updateStepper(stage, status)` 在 `pollProgress` 内被调用
- [ ] Stepper 点击可锚点跳转到对应块表区域
- [ ] `project.html` h1 旁含 `<button id="refresh-btn">刷新</button>`
- [ ] `refreshProject()` 局部替换 `#blocks-tbody` 与 `.image-grid`，不丢失输入焦点
- [ ] `pollProgress` 在 done/failed/cancelled 时自动调用 `refreshProject()`
- [ ] 块表已抽取为 `<tbody id="blocks-tbody">` 独立模板块
- [ ] `style.css` 含 `.primary-button` / `.success-button` / `.danger-button` / `.ghost-button` 语义类
- [ ] `project.html` 按钮使用 `hidden` 属性替代内联 `style="display:none"`
- [ ] `ACTION_STATE` 状态表定义 idle/running/paused/done/failed/cancelled 六态
- [ ] `setActionState(state)` 统一切换按钮 disabled/hidden/文案
- [ ] `<button id="abort-btn" class="danger-button" hidden>中止</button>` 存在
- [ ] `abortPipeline()` 调用 `/abort`，中止后停止轮询，start-btn 文案改为「重新开始」

## 第三阶段：核心交互（P1 重要）

- [ ] `BlockUpdate` schema 含 `bbox: list[int] | None = None`
- [ ] `_build_changes` 校验 bbox 长度=4、非负、x2>x1 && y2>y1
- [ ] `#bbox-modal` 改造为编辑器容器，含 `<canvas id="bbox-editor-canvas">`
- [ ] `BboxEditor` 支持拖拽 4 角 / 4 边 / 整体移动
- [ ] 拖拽结束调用 PATCH 提交新 bbox 并刷新预览
- [ ] `tests/web/test_routes_blocks.py` 含 bbox 更新测试
- [ ] 块表 input 已改为 textarea，长译文可换行
- [ ] textarea 自动撑高（CSS `field-sizing: content` 或 JS）
- [ ] `debounce(800ms)` 替代 blur 触发保存
- [ ] saving/saved/error 三态状态点样式已定义
- [ ] 块表每行含 80×80 缩略图，点击展开 bbox modal
- [ ] 表头含复选框 + 批量操作工具栏
- [ ] `PATCH /api/projects/{leaf}/blocks` 批量更新端点存在
- [ ] 键盘快捷键 Tab/Ctrl+S/Esc 已实现
- [ ] `<button id="extract-only-btn">仅提取</button>` 存在并调用 `/extract`
- [ ] `_render_bbox_preview` 在框旁绘制 OCR 文字前 20 字
- [ ] `<button id="ocr-review-btn">OCR 校对模式</button>` 切换左右分栏布局
- [ ] OCR 校对模式支持 j/k 切换块、r 重新 OCR
- [ ] `POST /api/projects/{leaf}/blocks/{id}/reocr` 端点存在
- [ ] text 被人工修改后块状态显示「已校正」图标
- [ ] `embed_block(project, block_id, ...)` 函数存在
- [ ] `POST /api/projects/{leaf}/blocks/{id}/reembed` 端点存在
- [ ] 嵌字预览网格含原图 vs 嵌字后并排对比 slider
- [ ] image slider 组件支持拖拽分割线对比
- [ ] 每张预览图下含「重新嵌字此图」按钮
- [ ] `tests/pipeline/test_embed.py` 含单块重嵌测试

## 文档与测试收尾

- [ ] `README.md` Web 工作台章节已更新（新按钮、新流程、新端点）
- [ ] `docs/web-workbench-guide.md` 已更新（三阶段暂停、中止、OCR 校对、bbox 编辑操作指南）
- [ ] 全量测试通过，整体覆盖率 ≥ 80%
- [ ] 核心业务（中止、分阶段暂停、bbox 编辑）覆盖率 ≥ 90%
- [ ] 人工验收：`E:\星月\C2 (9675594)【k站下载异常】\[C2] Execution Story` 完整流程跑通
