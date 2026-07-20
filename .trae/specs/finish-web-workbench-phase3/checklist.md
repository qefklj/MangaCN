# Checklist — 完成 Web 工作台 Phase 3 剩余任务

> change-id: `finish-web-workbench-phase3`
> 用法：每个检查点验证后勾选；失败则在新 tasks.md 中追加修复任务

---

## Task 5: 后台任务执行器 + 进度轮询 API

### Schema 与依赖注入
- [x] `web/schemas.py` 含 `PipelineConfig` Pydantic 模型，字段含 ollama_url/model/context_size/font_path/inpainter_name/inpainter_device/inpainter_models_dir/output_format/orientation_override
- [x] `web/deps.py` 含 `get_task_manager(request) -> TaskManager` 依赖注入函数

### TaskManager.start_pipeline 实现
- [x] `start_pipeline(leaf, cfg, review_checkpoint=True)` 加锁检查 `is_running`，True 返回 False
- [x] 创建 TaskStatus(status="running", stage="starting", started_at=ISO8601) 存入 `_tasks[leaf]`
- [x] 提交 `_executor.submit(self._run_pipeline, leaf, cfg, review_checkpoint, status)` 异步执行
- [x] 主进程不阻塞，立即返回 True
- [x] `_run_pipeline` 内调用 `run_full_pipeline` 透传 cfg 字段 + `progress=status.progress` + `resume=True` + `review_checkpoint`
- [x] `_run_pipeline` 成功后 `load_project` 获取最终 stage，根据 `review_checkpoint and stage == STAGE_AWAITING_REVIEW` 设置 status 为 paused 或 done
- [x] `_run_pipeline` 异常被捕获：`logger.exception` + `status.status = "failed"` + `status.error = f"{type(e).__name__}: {e}"`
- [x] `_run_pipeline` finally 设置 `status.finished_at`

### TaskManager.start_embed 实现
- [x] `start_embed(leaf, cfg)` 加锁检查 `is_running`，True 返回 False
- [x] 创建 TaskStatus(status="running", stage="embedding", started_at=ISO8601) 存入 `_tasks[leaf]`
- [x] 提交 `_executor.submit(self._run_embed, leaf, cfg, status)` 异步执行
- [x] `_run_embed` 调用 `embed(proj, ..., only_reviewed=True, progress=status.progress)`
- [x] `_run_embed` 成功后 status.status="done" / stage="embedded"
- [x] `_run_embed` 异常处理同 `_run_pipeline`

### 3 个新路由
- [x] `POST /api/projects/{leaf}/start` 返回 202 + `{"task_status": "running", "leaf": <name>}`
- [x] 重复 start 返回 409 + `{"detail": "任务正在运行"}`
- [x] `POST /api/projects/{leaf}/approve` 在 `stage=awaiting_review` 时返回 202
- [x] approve 在非 awaiting_review 状态返回 409 + `{"detail": "当前状态不允许校对通过"}`
- [x] `GET /api/projects/{leaf}/progress` 返回 ProgressResponse（stage/current/total/message/ratio/task_status/errors）
- [x] 路由注册顺序：start/approve/progress 在 `GET /{leaf:path}` 之前定义（避免贪婪捕获）

### Task 5 测试
- [x] `tests/web/test_tasks.py` 含 ≥ 6 测试，覆盖 start_pipeline / start_embed / 重复拒绝 / 异常处理 / 路由 202/409 / progress idle
- [x] `pytest tests/web/test_tasks.py -v` 全绿

## Task 10: 错误处理与日志展示测试覆盖

### 现有实现验证
- [x] `web/app.py` 注册 `MangaTranslatorError` handler 返回 400 + `{"error": <类型名>, "detail": <message>}`
- [x] `web/app.py` 注册 `Exception` handler 返回 500 + `{"error": "InternalError", "detail": "服务器内部错误"}`
- [x] `web/routes/pages.py` 的 `GET /projects/{leaf}/logs` 限制最近 200 行
- [x] 详情页错误区显示 `project.errors[-10:]`
- [x] `web/app.py` 访问日志 middleware 输出 `method path -> status`

### Task 10 测试
- [x] `tests/web/test_error_handling.py` 含 ≥ 5 测试
- [x] 测试 `MangaTranslatorError` 返回 400 + 正确 ErrorResponse 格式
- [x] 测试未预期异常返回 500 + InternalError
- [x] 测试项目不存在返回 404
- [x] 测试块字段非法返回 422
- [x] 测试路径穿越返回 400
- [x] 测试 logs 路由限制 200 行
- [x] `pytest tests/web/test_error_handling.py -v` 全绿

## Task 8: 前端交互（CSS + JS）

### style.css
- [x] `web/static/style.css` 存在
- [x] 含 `.badge` 基础样式（圆角、内边距、字号）
- [x] 含 8 种状态色：untouched/extracted/translated/awaiting_review/approved/embedded/failed/reviewed
- [x] 含 `.progress-bar` + `.progress-fill` 样式（含过渡动画）
- [x] 含 `.image-grid` + `.image-card` 网格布局
- [x] 含 `.blocks-table` 表格样式
- [x] 含 `.errors` 错误区样式（红边框 + 浅红背景）
- [x] 含 `#bbox-modal` 全屏遮罩 + 居中图片样式
- [x] 含 `.toast` + `.toast-success` / `.toast-error` 提示样式

### app.js
- [x] `web/static/app.js` 存在
- [x] `startPipeline()` 从 dataset 读 leaf + fetch POST /start + 启动 setInterval(pollProgress, 2000)
- [x] `pollProgress()` fetch GET /progress，根据 task_status 分支处理（running/paused/failed/done/idle）
- [x] running 分支更新进度条宽度 + 进度文字 + 状态徽章
- [x] paused 分支显示 #approve-btn + 继续轮询
- [x] failed 分支 clearInterval + 显示错误区 + 启用 start-btn
- [x] done 分支 clearInterval + 进度条 100% + 显示「嵌字完成」+ 状态徽章 embedded
- [x] `approveReview()` fetch POST /approve + 隐藏 #approve-btn
- [x] `patchBlock(blockId, field, value)` fetch PATCH /blocks/{id} + 显示 toast
- [x] `openBboxModal(leaf, imgPath)` 设置 img src + 显示 modal
- [x] `closeBboxModal()` 隐藏 modal
- [x] DOMContentLoaded 监听器绑定按钮 click + 输入框 blur

### 模板与集成
- [x] `base.html` 或 `project.html` `<head>` 引用 `/static/style.css`
- [x] `base.html` 或 `project.html` `</body>` 前引用 `/static/app.js`
- [x] `project.html` 含 `#toast` 容器
- [x] `project.html` 含 `#start-btn` 与 `#approve-btn` 的 data-leaf 属性

### 手动验证
- [x] 启动 `manga-translator web --root <test_library>` 浏览器访问详情页
- [x] 点击「开始提取与翻译」触发 POST /start（DevTools Network 验证）
- [x] 进度条与状态徽章实时更新
- [x] 翻译暂停后显示「通过校对」按钮
- [x] 编辑块输入框 blur 触发 PATCH
- [x] 点击缩略图弹出 bbox modal
- [x] README 说明前端无自动化测试（Task 13 落地）

## Task 11: 端到端集成测试

- [x] `tests/integration/test_web_e2e.py` 存在
- [x] `test_web_e2e_full_review_flow` 覆盖：列表 → start → 轮询 paused → PATCH → approve → 轮询 done → 详情页 embedded
- [x] 测试内 mock Detector/OCR/Translator/Embed（不依赖真实模型）
- [x] 测试内轮询 ≤ 30 秒，每次 0.5 秒间隔
- [x] `test_web_e2e_failure_recovery` 覆盖：第一次失败 → 第二次成功
- [x] `pytest tests/integration/test_web_e2e.py -v` 全绿
- [x] 单测试执行 ≤ 60 秒

## Task 12: 完整测试套件 + 覆盖率

- [x] `python -m pytest tests/ -v` 全绿
- [x] 总测试数 ≥ 200
- [x] 总覆盖率 ≥ 85%
- [x] `manga_translator/web/` 模块覆盖率 ≥ 80%
- [x] 现有 169 测试无回归（无 failed / error）
- [x] 若覆盖率不达标，已识别未覆盖文件并补充测试

## Task 13: 文档更新

### README.md
- [x] 含「Web 工作台」章节：启动命令 `manga-translator web --root <path> --port 8000`
- [x] 含首次使用流程：安装 web extras → 启动服务 → 浏览器 → 选项目 → 启动 → 校对 → 嵌字
- [x] 含「校对流程」章节：bbox 预览 → 编辑块 → 通过校对 → 嵌字
- [x] 截图占位说明「截图后期补齐」
- [x] 含实施路线图：Phase 1 ✅ / Phase 2 ✅ / Phase 3 ⏳ 进行中（含子项打勾）
- [x] 含项目结构 `web/` 子目录树（app.py / routes/ / templates/ / static/ / tasks.py / schemas.py / deps.py）

### design.md
- [x] 含 Phase 3 设计章节
- [x] 含架构图（Browser ↔ FastAPI ↔ TaskManager ↔ run_full_pipeline）
- [x] 含状态机图（"" → extracted → translated → [awaiting_review → approved] → embedded）
- [x] 含 API 列表表格（方法 / 路径 / 用途 / 响应码）
- [x] 含关键设计决策表（与 spec.md 一致）

## 非功能性

- [x] 单次 `/progress` 响应 ≤ 50ms
- [x] bbox 预览生成 ≤ 500ms
- [x] 同一项目并发启动被拒绝（409）
- [x] 不同项目可并发执行
- [x] 路径穿越校验生效（leaf 必须在 root 下）
- [x] 所有 Web 请求有访问日志
- [x] 后台任务异常 stack trace 记入 logger
- [x] TaskManager 在测试间无状态污染（每个 TestClient 独立 app 实例）
- [x] 前端 JS 模块化（启动 / 轮询 / 块编辑 / modal 分函数）
- [x] CSS 配色变量化（或类名规律化）

## 总验收

- [x] 所有 18 项 spec 验收标准满足
- [x] 父 spec `add-web-workbench-and-proofreading` 剩余 Task 5/8/10/11/12/13 全部勾选完成
- [x] Phase 3 Web 工作台可交付为可用产品（启动 → 浏览器 → 完整校对流程跑通）
