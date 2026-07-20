# Tasks — 完成 Web 工作台 Phase 3 剩余任务

> change-id: `finish-web-workbench-phase3`
> 父 spec：`add-web-workbench-and-proofreading`（已完成 Task 1-4, 6-7, 9）
> 顺序：先实现后台任务执行器（Task 5）解锁前端依赖，再并行错误处理测试（Task 10），随后前端集成（Task 8），最后端到端测试（Task 11）、完整测试（Task 12）、文档（Task 13）

---

## Task 5: 后台任务执行器实现 + 进度轮询 API

> 依赖：父 spec Task 2（review_checkpoint）+ Task 3（TaskManager 骨架）
> 阻塞：Task 8 / Task 11 依赖此任务的 API 与 TaskManager

- [x] SubTask 5.1: 在 [web/schemas.py](file:///e:/work/漫画汉化工具/manga_translator/web/schemas.py) 新增 `PipelineConfig` Pydantic 模型，字段：`ollama_url: str` / `model: str` / `context_size: int = 4096` / `font_path: str` / `inpainter_name: str = "white"` / `inpainter_device: str = "auto"` / `inpainter_models_dir: str | None = None` / `output_format: str = "keep"` / `orientation_override: str | None = None`
- [x] SubTask 5.2: 在 [web/deps.py](file:///e:/work/漫画汉化工具/manga_translator/web/deps.py) 新增 `get_task_manager(request: Request) -> TaskManager` 依赖注入函数，从 `request.app.state.task_manager` 获取
- [x] SubTask 5.3: 在 [web/tasks.py](file:///e:/work/漫画汉化工具/manga_translator/web/tasks.py) 实现 `TaskManager.start_pipeline(leaf, cfg: dict, review_checkpoint=True) -> bool`：
  - 加锁检查 `is_running`，True 则返回 False
  - 创建 `TaskStatus(status="running", stage="starting", started_at=ISO8601)`，存入 `_tasks[leaf]`
  - 提交 `_executor.submit(self._run_pipeline, leaf, cfg, review_checkpoint, status)`
  - 返回 True
- [x] SubTask 5.4: 实现 `TaskManager._run_pipeline(leaf, cfg, review_checkpoint, status)` 私有方法：
  - `try`: 调用 `run_full_pipeline(leaf, ..., progress=status.progress, resume=True, review_checkpoint=review_checkpoint)`
  - 完成后 `load_project(leaf)` 获取最终 stage；若 `review_checkpoint and stage == STAGE_AWAITING_REVIEW` 则 `status.status = "paused"`，否则 `status.status = "done"`
  - `except Exception as e`: `logger.exception(...)` + `status.status = "failed"` + `status.error = f"{type(e).__name__}: {e}"`
  - `finally`: `status.finished_at = datetime.now().isoformat(timespec="seconds")`
- [x] SubTask 5.5: 实现 `TaskManager.start_embed(leaf, cfg: dict) -> bool`：
  - 加锁检查 `is_running`，True 则返回 False
  - 创建 `TaskStatus(status="running", stage="embedding", started_at=ISO8601)`
  - 提交 `_executor.submit(self._run_embed, leaf, cfg, status)`
  - 返回 True
- [x] SubTask 5.6: 实现 `TaskManager._run_embed(leaf, cfg, status)` 私有方法：
  - `try`: `proj = load_project(leaf)`; 若 None 抛 `MangaTranslatorError("项目不存在")`
  - 调用 `embed(proj, font_path=cfg["font_path"], inpainter_name=cfg.get("inpainter_name", "white"), inpainter_device=cfg.get("inpainter_device", "auto"), inpainter_models_dir=cfg.get("inpainter_models_dir"), output_format=cfg.get("output_format", "keep"), progress=status.progress, only_reviewed=True)`
  - 完成后 `status.status = "done"` / `status.stage = "embedded"`
  - `except Exception`: 同 _run_pipeline 的异常处理
  - `finally`: 设置 `finished_at`
- [x] SubTask 5.7: 在 [web/routes/projects.py](file:///e:/work/漫画汉化工具/manga_translator/web/routes/projects.py) 新增 3 个路由：
  - `POST /{leaf:path}/start`（status_code=202）：依赖注入 `validate_leaf` + `PipelineConfig` + `get_task_manager`；先 `is_running` 检查返回 409；调用 `start_pipeline` 返回 `{"task_status": "running", "leaf": <name>}`
  - `POST /{leaf:path}/approve`（status_code=202）：`load_project` 校验 `stage == STAGE_AWAITING_REVIEW`，否则 409；`is_running` 检查 409；调用 `start_embed` 返回 `{"task_status": "running", "leaf": <name>}`
  - `GET /{leaf:path}/progress`（response_model=ProgressResponse）：获取 `task_manager.get_status(leaf)` + `load_project`，组装 `ProgressResponse`
- [x] SubTask 5.8: 注意路由注册顺序：3 个新路由必须在现有 `GET /{leaf:path}` 之前定义（避免贪婪捕获），具体为 `start` / `approve` / `progress` 在 `get_project` 之上
- [x] SubTask 5.9: 创建 [tests/web/test_tasks.py](file:///e:/work/漫画汉化工具/tests/web/test_tasks.py)，至少 6 个测试：
  - `test_start_pipeline_returns_true_and_status_running`：mock `run_full_pipeline` 立即返回，验证 `_tasks[leaf].status == "running"`（提交瞬间）或 `"done"`（线程完成后）
  - `test_start_pipeline_rejects_duplicate`：先 start 一次，立即第二次 start 返回 False
  - `test_start_pipeline_records_failure`：mock `run_full_pipeline` 抛 `MangaTranslatorError`，等待线程完成后验证 `status.status == "failed"` + `status.error` 含异常名
  - `test_start_embed_transitions_to_done`：mock `embed` 成功，验证 `status.status == "done"` / `stage == "embedded"`
  - `test_post_start_returns_202`：TestClient POST `/api/projects/{leaf}/start` 返回 202
  - `test_post_start_409_when_running`：mock `is_running` 为 True，POST 返回 409
  - `test_post_approve_409_when_not_awaiting_review`：项目 stage 为 `translated`，POST `/approve` 返回 409
  - `test_get_progress_returns_idle_for_new_project`：未启动的项目 GET `/progress` 返回 `task_status=idle`
- [x] SubTask 5.10: 验证 `pytest tests/web/test_tasks.py -v` 全绿

## Task 10: 错误处理与日志展示测试覆盖

> 依赖：父 spec Task 3（异常 handler 已注册）+ Task 4（路由已存在）
> 可与 Task 5 并行（不依赖 TaskManager）

- [x] SubTask 10.1: 确认 [web/app.py](file:///e:/work/漫画汉化工具/manga_translator/web/app.py) 已注册 `MangaTranslatorError` handler（返回 400 + `{"error": <类型名>, "detail": <message>}`）与 `Exception` handler（返回 500 + `{"error": "InternalError", "detail": "服务器内部错误"}`）；若响应格式与 spec 不符则调整
- [x] SubTask 10.2: 确认 [web/routes/pages.py](file:///e:/work/漫画汉化工具/manga_translator/web/routes/pages.py) 的 `GET /projects/{leaf}/logs` 已限制最近 200 行（已实现，验证即可）
- [x] SubTask 10.3: 确认详情页错误区显示 `project.errors[-10:]`（已实现于 pages.py 第 108 行，验证即可）
- [x] SubTask 10.4: 确认 [web/app.py](file:///e:/work/漫画汉化工具/manga_translator/web/app.py) 的访问日志 middleware 输出 `method path -> status`（已实现，验证即可）
- [x] SubTask 10.5: 创建 [tests/web/test_error_handling.py](file:///e:/work/漫画汉化工具/tests/web/test_error_handling.py)，至少 5 个测试：
  - `test_manga_translator_error_returns_400`：添加临时路由抛 `MangaTranslatorError("test")`，请求验证 status_code=400 + `error="MangaTranslatorError"` + `detail="test"`
  - `test_unexpected_exception_returns_500`：添加临时路由抛 `RuntimeError("boom")`，验证 status_code=500 + `error="InternalError"`
  - `test_project_not_found_returns_404`：GET `/api/projects/nonexistent/progress` 返回 404
  - `test_block_update_invalid_returns_422`：PATCH 空体 `{}` 返回 422（FastAPI 自动校验或路由内 422）
  - `test_path_traversal_returns_400`：GET `/api/projects/../etc/passwd/progress` 返回 400
  - `test_logs_route_limits_to_200_lines`：构造 > 200 行 run.log，GET `/projects/{leaf}/logs` 验证渲染行数 ≤ 200
- [x] SubTask 10.6: 验证 `pytest tests/web/test_error_handling.py -v` 全绿

## Task 8: 前端交互（CSS + JS）

> 依赖：Task 5（start/approve/progress API）+ 父 spec Task 4 / 6 / 7（页面/预览/块编辑 API）

- [x] SubTask 8.1: 创建 `manga_translator/web/static/style.css`：
  - 状态徽章 `.badge` 基础样式（圆角、内边距、字号）
  - 8 种状态色：`badge-untouched` 灰 / `badge-extracted` 蓝 / `badge-translated` 黄 / `badge-awaiting_review` 橙 / `badge-approved` 青 / `badge-embedded` 绿 / `badge-failed` 红 / `badge-reviewed` 浅绿
  - 进度条 `.progress-bar` 容器 + `.progress-fill` 填充（过渡动画 `transition: width 0.3s`）
  - 图片网格 `.image-grid` flex 布局 + `.image-card` 卡片样式
  - 块表 `.blocks-table` 表格样式（边框、内边距、hover）
  - 错误区 `.errors` 红色边框 + 浅红背景
  - bbox modal `#bbox-modal` 全屏遮罩 + 居中图片 + 关闭按钮
  - 「已保存」/「保存失败」提示样式 `.toast` + `.toast-success` / `.toast-error`
- [x] SubTask 8.2: 修改 [web/templates/base.html](file:///e:/work/漫画汉化工具/manga_translator/web/templates/base.html) 在 `<head>` 追加 `<link rel="stylesheet" href="/static/style.css">`，在 `</body>` 前追加 `<script src="/static/app.js"></script>`
- [x] SubTask 8.3: 创建 `manga_translator/web/static/app.js`，核心函数：
  - `startPipeline()`：从 `#start-btn` dataset 读 leaf；fetch `POST /api/projects/{leaf}/start` 携带配置 JSON（暂时硬编码默认配置：ollama_url=http://localhost:11434, model=test, context_size=4096, font_path, inpainter_name=white）；成功后禁用按钮 + 启动 `setInterval(pollProgress, 2000)`
  - `pollProgress()`：fetch `GET /api/projects/{leaf}/progress`；根据 `task_status` 分支：
    - `running`：更新进度条宽度 `ratio*100%` + 进度文字 + 状态徽章
    - `paused`：显示 `#approve-btn` + 继续轮询
    - `failed`：`clearInterval` + 显示错误区 + 启用 `#start-btn`
    - `done`：`clearInterval` + 进度条 100% + 显示「嵌字完成」+ 状态徽章 `embedded`
    - `idle`：忽略
  - `approveReview()`：fetch `POST /api/projects/{leaf}/approve`；隐藏 `#approve-btn` + 进度文字「正在嵌字...」
  - `patchBlock(blockId, field, value)`：fetch `PATCH /api/projects/{leaf}/blocks/{blockId}` 携带 `{field: value}`；成功显示绿色「已保存」toast 2 秒；失败显示红色「保存失败」
  - `openBboxModal(leaf, imgPath)`：设置 `#bbox-modal-img` src 为 `/api/projects/{leaf}/images/${imgPath}/preview?show_bbox=true` + 显示 modal
  - `closeBboxModal()`：隐藏 modal
  - `DOMContentLoaded` 监听器：绑定按钮 click + 所有 `input[data-field]` 的 blur 事件
- [x] SubTask 8.4: 修改 [web/templates/project.html](file:///e:/work/漫画汉化工具/manga_translator/web/templates/project.html) 补充：
  - 在 `<head>` block 引用 style.css（若 base.html 未全局引用）
  - 在 `</body>` 前引用 app.js
  - 添加 `#toast` 容器用于显示保存提示
  - 添加隐藏的 `#pipeline-config` data 属性传递默认配置（或前端硬编码）
- [x] SubTask 8.5: 验证：手动启动 `manga-translator web --root <test_library>`，浏览器访问详情页：
  - 点击「开始提取与翻译」按钮触发 POST 请求（用浏览器 DevTools Network 验证）
  - 进度条与状态徽章实时更新
  - 翻译暂停后显示「通过校对」按钮
  - 编辑块输入框 blur 触发 PATCH
  - 点击缩略图弹出 bbox modal
- [x] SubTask 8.6: 在 README 中说明前端无自动化测试，依赖手动浏览器验证（Task 13 落地）

## Task 11: 端到端集成测试

> 依赖：Task 5（start/approve/progress API）+ 父 spec Task 4 / 6 / 7（详情/预览/块编辑）

- [x] SubTask 11.1: 创建 [tests/integration/test_web_e2e.py](file:///e:/work/漫画汉化工具/tests/integration/test_web_e2e.py)，至少 2 个测试：
  - `test_web_e2e_full_review_flow`：
    - 准备：tmp_path 创建 1 个叶子文件夹 + 2 张测试图（mock 漫画）
    - mock：Detector / OCR / Translator 全部 mock 成功路径（复用 `tests/integration/test_full_pipeline.py` 的 `_install_full_pipeline_mocks` 模式）
    - 构造 TestClient + PipelineConfig
    - `GET /` 验证含目标项目
    - `POST /api/projects/{leaf}/start` 返回 202
    - 轮询 `GET /progress`（最多 30 秒，每 0.5 秒一次）直到 `task_status=paused` / `stage=awaiting_review`
    - `PATCH /api/projects/{leaf}/blocks/{block_id}` 修改 translation 返回 200 + `status=reviewed`
    - `POST /api/projects/{leaf}/approve` 返回 202
    - 轮询 `/progress` 直到 `task_status=done` / `stage=embedded`
    - `GET /projects/{leaf}` 详情页 HTML 含 `embedded` 字样
  - `test_web_e2e_failure_recovery`：
    - 第一次 mock 翻译抛 `MangaTranslatorError`，start 后轮询到 `task_status=failed`
    - 重新 mock 翻译成功，第二次 start 返回 202
    - 轮询到 `task_status=done`
- [x] SubTask 11.2: 验证 `pytest tests/integration/test_web_e2e.py -v` 全绿（单测试 ≤ 60 秒）

## Task 12: 完整测试套件 + 覆盖率

> 依赖：Task 5 + Task 10 + Task 11（新增测试全部完成）

- [x] SubTask 12.1: 运行 `python -m pytest tests/ -v --cov=manga_translator --cov-report=term-missing`
- [x] SubTask 12.2: 确认总测试数 ≥ 200（现有 169 + Task 5 ≥ 6 + Task 10 ≥ 5 + Task 11 ≥ 2 + 父 spec 已增 ≥ 30 ≈ 212）
- [x] SubTask 12.3: 确认总覆盖率 ≥ 85%，`manga_translator/web/` 模块覆盖率 ≥ 80%
- [x] SubTask 12.4: 确认现有 169 测试无回归（无 failed / error）
- [x] SubTask 12.5: 若覆盖率不达标，识别未覆盖文件并补充测试用例

## Task 13: 文档更新

> 依赖：Task 5 + Task 8 + Task 11（功能完成才能准确描述）

- [x] SubTask 13.1: 更新 [README.md](file:///e:/work/漫画汉化工具/README.md) 新增「Web 工作台」章节：
  - 启动命令：`manga-translator web --root <path> --host 0.0.0.0 --port 8000`
  - 首次使用流程：安装 web extras → 启动服务 → 打开浏览器 → 选择项目 → 启动流水线 → 校对 → 嵌字
  - 提示：未安装 web extras 时友好报错 `pip install -e ".[web]"`
- [x] SubTask 13.2: 更新 README 新增「校对流程」章节：
  - bbox 预览：点击缩略图查看带框预览
  - 编辑块：修改 OCR 文字或译文，blur 自动保存
  - 通过校对：点击「通过校对，开始嵌字」按钮触发嵌字
  - 嵌字完成：进度条 100% + 状态徽章 embedded
  - 截图占位：文字标注「截图后期补齐」
- [x] SubTask 13.3: 更新 README 实施路线图：
  - Phase 1：✅ 已完成（核心引擎 + CLI）
  - Phase 2：✅ 已完成（修复后端 + 图像优化 + CLI 扩展）
  - Phase 3：⏳ 进行中（Web 工作台 + 校对检查点）
    - ✅ 数据模型 + 流水线检查点
    - ✅ Web 骨架 + 列表详情 + bbox 预览 + 块编辑 + CLI
    - ✅ 后台任务执行 + 进度轮询 + 前端交互
    - ✅ 错误处理 + 端到端测试 + 文档
- [x] SubTask 13.4: 更新 README 项目结构，新增 `web/` 子目录树：
  ```
  manga_translator/
  ├── web/
  │   ├── __init__.py
  │   ├── app.py              # FastAPI 工厂 + 异常 handler + middleware
  │   ├── deps.py             # 依赖注入（root / task_manager / validate_leaf）
  │   ├── schemas.py          # Pydantic 模型（ProgressResponse / BlockUpdate / PipelineConfig ...）
  │   ├── tasks.py            # TaskManager + ThreadPoolExecutor
  │   ├── routes/
  │   │   ├── __init__.py
  │   │   ├── pages.py        # HTML 页面（/ /projects/{leaf} /projects/{leaf}/logs）
  │   │   ├── projects.py     # 项目 JSON API + start/approve/progress
  │   │   ├── images.py       # bbox 预览 API
  │   │   └── blocks.py       # 块编辑 API
  │   ├── templates/
  │   │   ├── base.html
  │   │   ├── index.html
  │   │   ├── project.html
  │   │   └── logs.html
  │   └── static/
  │       ├── style.css
  │       └── app.js
  ```
- [x] SubTask 13.5: 更新 [.trae/documents/manga-translator-design.md](file:///e:/work/漫画汉化工具/.trae/documents/manga-translator-design.md) 新增 Phase 3 设计章节：
  - 架构图（ASCII 或 Mermaid）：Browser ↔ FastAPI ↔ TaskManager ↔ run_full_pipeline ↔ Detector/OCR/Translator/Embed
  - 状态机：`"" → extracted → translated → [awaiting_review → approved] → embedded`（方括号为 review_checkpoint 路径）
  - API 列表表格：方法 / 路径 / 用途 / 响应码
  - 关键设计决策（与 spec.md 设计决策表一致）

---

# Task Dependencies

- **Task 5**（后台任务 + 进度 API）→ 依赖父 spec Task 2 + Task 3；阻塞 Task 8 / Task 11
- **Task 10**（错误处理测试）→ 依赖父 spec Task 3 + Task 4；可与 Task 5 并行
- **Task 8**（前端 JS/CSS）→ 依赖 Task 5 + 父 spec Task 4 / 6 / 7
- **Task 11**（端到端测试）→ 依赖 Task 5 + 父 spec Task 4 / 6 / 7；可与 Task 8 并行
- **Task 12**（完整测试 + 覆盖率）→ 依赖 Task 5 + Task 10 + Task 11
- **Task 13**（文档）→ 依赖 Task 5 + Task 8 + Task 11

## 可并行任务组（Wave）

- **Wave A**（并行）：Task 5 + Task 10（互不依赖）
- **Wave B**（并行）：Task 8 + Task 11（依赖 Task 5 完成后可并行）
- **Wave C**：Task 12（依赖全部新测试完成）
- **Wave D**：Task 13（依赖功能全部完成）

## 关键风险与缓解

| 风险 | 缓解措施 |
|---|---|
| 后台线程异常被 ThreadPoolExecutor 吞掉 | `_run_pipeline` 内 `try/except Exception` 包裹，记入 logger 与 `status.error` |
| 端到端测试因后台线程异步导致时序问题 | 测试内主动轮询 ≤ 30 秒，每次 0.5 秒间隔；不使用 `time.sleep` 硬等待 |
| 路由注册顺序导致 `{leaf:path}` 贪婪捕获 start/approve/progress | SubTask 5.8 明确要求 3 个新路由在 `get_project` 之前定义 |
| 前端 JS 在浏览器无可用字体/配置时报错 | 启动按钮触发时从 data-* 属性读取配置，缺失时使用默认值 + 控制台警告 |
| TaskManager 在测试间状态污染 | 测试使用独立 TestClient fixture，每个 fixture 创建新 app 实例（TaskManager 隔离） |
| 覆盖率不达标 | Task 12 SubTask 12.5 允许补测；优先覆盖 `web/tasks.py` 与 `web/routes/projects.py` |
