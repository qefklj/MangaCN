# Tasks — Web 工作台与校对检查点

> change-id: `add-web-workbench-and-proofreading`
> 顺序：自下而上，先扩展数据模型与流水线，再建 Web 模块骨架，最后补前端交互与端到端测试

---

## Task 1: 数据模型扩展（Project.errors / TextBlock.STATUS_REVIEWED / stage 常量）

- [x] SubTask 1.1: 在 [models/text_block.py](file:///e:/work/漫画汉化工具/manga_translator/models/text_block.py) 新增 `STATUS_REVIEWED = "reviewed"` 常量
- [x] SubTask 1.2: 在 [models/project.py](file:///e:/work/漫画汉化工具/manga_translator/models/project.py) 新增 stage 常量 `STAGE_AWAITING_REVIEW = "awaiting_review"` 与 `STAGE_APPROVED = "approved"`；新增字段 `errors: list[str] = field(default_factory=list)`；`to_dict()` / `from_dict()` 同步处理
- [x] SubTask 1.3: 修改 [tests/test_models.py](file:///e:/work/漫画汉化工具/tests/test_models.py) 追加新状态枚举与 errors 字段往返测试
- [x] SubTask 1.4: 验证 `pytest tests/test_models.py -v` 全绿（13 测试通过）

## Task 2: 流水线校对检查点支持

- [x] SubTask 2.1: 在 [pipeline/runner.py](file:///e:/work/漫画汉化工具/manga_translator/pipeline/runner.py) 的 `run_full_pipeline()` 新增 `review_checkpoint: bool = False` 参数；翻译阶段完成后若 `review_checkpoint=True` 则设置 `project.stage = STAGE_AWAITING_REVIEW`，调用 `save_project()`，直接返回（跳过 embed）
- [x] SubTask 2.2: 在 [pipeline/embed.py](file:///e:/work/漫画汉化工具/manga_translator/pipeline/embed.py) 的 `embed()` 新增 `only_reviewed: bool = False` 参数；`_embed_image()` 内根据该参数过滤块（True 时仅处理 `status == "reviewed"` 的块，其他保留原图）
- [x] SubTask 2.3: 在 run_full_pipeline 的 except 分支追加 `project.errors.append(f"[{stage}] {type(e).__name__}: {e}")` 并 `save_project()` 持久化
- [x] SubTask 2.4: 修改 [tests/integration/test_full_pipeline.py](file:///e:/work/漫画汉化工具/tests/integration/test_full_pipeline.py) 追加 `test_run_full_pipeline_review_checkpoint_pauses`（验证翻译后 stage=awaiting_review 不进入 embed）与 `test_run_full_pipeline_records_errors`（模拟 Ollama 失败验证 errors 持久化）
- [x] SubTask 2.5: 验证 `pytest tests/integration/test_full_pipeline.py tests/pipeline/test_embed.py -v` 全绿（14 测试通过）

## Task 3: Web 模块骨架（FastAPI app + 路由结构 + 启动入口）

- [x] SubTask 3.1: 创建目录 `manga_translator/web/` 含 `__init__.py`
- [x] SubTask 3.2: 创建 [web/app.py](file:///e:/work/漫画汉化工具/manga_translator/web/app.py)：`create_app(root: Path) -> FastAPI`，注册路由、模板、静态文件、异常 handler；包含 root 路径校验中间件
- [x] SubTask 3.3: 创建 [web/deps.py](file:///e:/work/漫画汉化工具/manga_translator/web/deps.py)：依赖注入函数 `get_root()` / `get_task_manager()` / `validate_leaf(leaf: str) -> Path`（防路径穿越）
- [x] SubTask 3.4: 创建 [web/schemas.py](file:///e:/work/漫画汉化工具/manga_translator/web/schemas.py)：Pydantic 模型 `ProgressResponse` / `BlockUpdate` / `TaskStatusResponse` / `ErrorResponse`
- [x] SubTask 3.5: 创建 [web/tasks.py](file:///e:/work/漫画汉化工具/manga_translator/web/tasks.py)：`TaskManager` 类含 `ThreadPoolExecutor(max_workers=2)` + `dict[Path, TaskStatus]` 任务表；方法 `start_pipeline(leaf, ...)` / `start_embed(leaf, ...)` / `get_status(leaf)` / `is_running(leaf)`
- [x] SubTask 3.6: 创建 `manga_translator/web/templates/` 与 `manga_translator/web/static/` 目录（含 .gitkeep）
- [x] SubTask 3.7: 创建 [tests/web/__init__.py](file:///e:/work/漫画汉化工具/tests/web/__init__.py) + [tests/web/conftest.py](file:///e:/work/漫画汉化工具/tests/web/conftest.py)：fixture `test_root`（tmp_path 含 2 个叶子文件夹）+ `client`（FastAPI TestClient）
- [x] SubTask 3.8: 创建 [tests/web/test_app.py](file:///e:/work/漫画汉化工具/tests/web/test_app.py)：测试 `GET /` 返回 200 + 项目列表；`GET /api/health` 返回 `{"status": "ok"}`
- [x] SubTask 3.9: 验证 `pytest tests/web/test_app.py -v` 全绿（4 测试通过）

## Task 4: 项目列表与详情路由 + Jinja2 模板

- [x] SubTask 4.1: 创建 [web/routes/__init__.py](file:///e:/work/漫画汉化工具/manga_translator/web/routes/__init__.py) + [web/routes/pages.py](file:///e:/work/漫画汉化工具/manga_translator/web/routes/pages.py)：`GET /` 列表页 + `GET /projects/{leaf}` 详情页 + `GET /projects/{leaf}/logs` 日志页
- [x] SubTask 4.2: 创建 [web/routes/projects.py](file:///e:/work/漫画汉化工具/manga_translator/web/routes/projects.py)：API `GET /api/projects` 列表 JSON / `GET /api/projects/{leaf}` 项目详情 JSON
- [x] SubTask 4.3: 创建 `web/templates/base.html`：导航栏 + 内容块 + 静态资源引用
- [x] SubTask 4.4: 创建 `web/templates/index.html`：项目列表表格 + 状态徽章 + 「重新扫描」按钮
- [x] SubTask 4.5: 创建 `web/templates/project.html`：图片缩略图网格 + 块表 + 进度条 + 「开始提取与翻译」/「通过校对，开始嵌字」按钮 + 错误区
- [x] SubTask 4.6: 创建 `web/templates/logs.html`：run.log 全文按行 `<pre>` 渲染
- [x] SubTask 4.7: 创建 [tests/web/test_routes_projects.py](file:///e:/work/漫画汉化工具/tests/web/test_routes_projects.py)：测试列表/详情/日志路由（mock project_store）
- [x] SubTask 4.8: 验证 `pytest tests/web/test_routes_projects.py -v` 全绿（11 测试通过，含 test_app.py）

## Task 5: 后台任务执行与进度轮询 API

- [x] SubTask 5.1: 在 [web/tasks.py](file:///e:/work/漫画汉化工具/manga_translator/web/tasks.py) 实现 `TaskManager.start_pipeline(leaf, cfg, review_checkpoint=True)`：提交到线程池执行 `run_full_pipeline`，捕获异常写入 `project.errors`，更新任务表状态
- [x] SubTask 5.2: 实现 `TaskManager.start_embed(leaf, cfg)`：从 awaiting_review 状态触发 `embed()`，使用 ProgressTracker
- [x] SubTask 5.3: 在 [web/routes/projects.py](file:///e:/work/漫画汉化工具/manga_translator/web/routes/projects.py) 新增 `POST /api/projects/{leaf}/start`（启动流水线，409 拒绝重复）/ `POST /api/projects/{leaf}/approve`（校对通过触发嵌字）/ `GET /api/projects/{leaf}/progress`（轮询）
- [x] SubTask 5.4: 在 [web/tasks.py](file:///e:/work/漫画汉化工具/manga_translator/web/tasks.py) 实现 `ProgressTracker` 与 `TaskManager` 集成：每个 leaf 一个 ProgressTracker，progress API 读取其 current/total/message
- [x] SubTask 5.5: 创建 [tests/web/test_tasks.py](file:///e:/work/漫画汉化工具/tests/web/test_tasks.py)：测试 start_pipeline 启动后任务表为 running；mock run_full_pipeline 抛异常后任务表为 failed 且 project.errors 含异常信息；重复 start 返回 409
- [x] SubTask 5.6: 验证 `pytest tests/web/test_tasks.py -v` 全绿

## Task 6: bbox 叠加预览图 API

- [x] SubTask 6.1: 创建 [web/routes/images.py](file:///e:/work/漫画汉化工具/manga_translator/web/routes/images.py)：`GET /api/projects/{leaf}/images/{img_path}/preview?show_bbox=true` 返回 PNG
- [x] SubTask 6.2: 实现 `_render_bbox_preview(img_path, blocks) -> bytes`：用 Pillow ImageDraw 绘制红色矩形框 + 块 id 后 4 位文字标注，导出 PNG 字节流
- [x] SubTask 6.3: `show_bbox=false` 时直接返回原图片字节流（按原 Content-Type）
- [x] SubTask 6.4: 路径穿越校验：img_path 必须为 leaf 下的合法文件，禁止 `..`
- [x] SubTask 6.5: 创建 [tests/web/test_routes_images.py](file:///e:/work/漫画汉化工具/tests/web/test_routes_images.py)：测试 show_bbox=true 返回 PNG + 200；show_bbox=false 返回原 JPEG；非法路径返回 400
- [x] SubTask 6.6: 验证 `pytest tests/web/test_routes_images.py -v` 全绿（5 测试通过）

## Task 7: 块编辑 API

- [x] SubTask 7.1: 创建 [web/routes/blocks.py](file:///e:/work/漫画汉化工具/manga_translator/web/routes/blocks.py)：`PATCH /api/projects/{leaf}/blocks/{block_id}` 接受 `BlockUpdate` schema
- [x] SubTask 7.2: 实现编辑逻辑：`load_project` → `project.update_block(id, **changes)`；若 `translation` 被修改则自动 `status=STATUS_REVIEWED`；`save_project` 持久化；返回更新后的块 JSON
- [x] SubTask 7.3: 错误处理：项目不存在 404；块不存在 404；字段非法 422
- [x] SubTask 7.4: 创建 [tests/web/test_routes_blocks.py](file:///e:/work/漫画汉化工具/tests/web/test_routes_blocks.py)：测试 PATCH 修改 text、修改 translation 自动设 reviewed、块不存在 404、字段非法 422
- [x] SubTask 7.5: 验证 `pytest tests/web/test_routes_blocks.py -v` 全绿（7 测试通过）

## Task 8: 前端交互（原生 JS）

- [x] SubTask 8.1: 创建 `web/static/style.css`：状态徽章配色（灰/蓝/黄/橙/绿/红）+ 项目卡片网格 + 进度条样式
- [x] SubTask 8.2: 创建 `web/static/app.js`：项目详情页主交互
  - 启动按钮 → POST `/api/projects/{leaf}/start` → 启动 2 秒轮询 `/progress`
  - 轮询更新进度条与状态徽章；task_status=paused 时显示「通过校对」按钮
  - 点击「通过校对」→ POST `/api/projects/{leaf}/approve` → 继续轮询
  - task_status=failed 时停止轮询并显示错误区
  - task_status=done 时停止轮询并显示「嵌字完成」
- [x] SubTask 8.3: 块编辑交互：每行块表含 text/translation 输入框，blur 时 PATCH 保存，显示「已保存」提示
- [x] SubTask 8.4: bbox 预览交互：点击缩略图弹出 modal 显示 `?show_bbox=true` 大图
- [x] SubTask 8.5: 验证手动浏览器测试（无自动化测试，子任务 8.5 在 README 中说明）

## Task 9: CLI web 子命令 + --review-checkpoint 选项

- [x] SubTask 9.1: 在 [cli/main.py](file:///e:/work/漫画汉化工具/manga_translator/cli/main.py) 新增 `web` 命令：参数 `root: Path` / `--host` / `--port` / `--reload`；函数内 `import uvicorn` + `from ..web.app import create_app`，懒导入避免未装 web extras 时报错
- [x] SubTask 9.2: web 命令 try-import 失败时友好提示 `请先安装 web extras: pip install -e ".[web]"`，退出码 1
- [x] SubTask 9.3: 在 `run` 命令新增 `--review-checkpoint` 选项（默认 False），透传给 `run_full_pipeline`
- [x] SubTask 9.4: 修改 [tests/cli/test_main.py](file:///e:/work/漫画汉化工具/tests/cli/test_main.py) 追加 `test_web_command_imports_lazily`（未装 web extras 时友好报错）与 `test_run_command_accepts_review_checkpoint`
- [x] SubTask 9.5: 验证 `pytest tests/cli/test_main.py -v` 全绿（9 测试通过）

## Task 10: 错误处理与日志展示完善

- [x] SubTask 10.1: 在 [web/app.py](file:///e:/work/漫画汉化工具/manga_translator/web/app.py) 注册全局异常 handler：捕获 `MangaTranslatorError` 返回 400 + ErrorResponse；捕获未预期异常返回 500 + 通用错误信息
- [x] SubTask 10.2: 在 [web/routes/pages.py](file:///e:/work/漫画汉化工具/manga_translator/web/routes/pages.py) 的 `GET /projects/{leaf}/logs` 读取 run.log 最近 200 行渲染（避免大日志卡死）
- [x] SubTask 10.3: 项目详情页错误区显示 `project.errors` 最近 10 条
- [x] SubTask 10.4: 在 [web/app.py](file:///e:/work/漫画汉化工具/manga_translator/web/app.py) 添加访问日志 middleware：每个请求记入 `manga_translator.web` logger
- [x] SubTask 10.5: 创建 [tests/web/test_error_handling.py](file:///e:/work/漫画汉化工具/tests/web/test_error_handling.py)：测试 404 项目 / 404 块 / 422 字段非法 / 500 未预期异常的响应格式
- [x] SubTask 10.6: 验证 `pytest tests/web/test_error_handling.py -v` 全绿

## Task 11: 端到端集成测试

- [x] SubTask 11.1: 创建 [tests/integration/test_web_e2e.py](file:///e:/work/漫画汉化工具/tests/integration/test_web_e2e.py)：使用 TestClient + mock OCR/翻译，验证完整流程：列表页 → 启动 → 轮询到 paused → PATCH 块 → approve → 轮询到 done → 详情页显示 embedded
- [x] SubTask 11.2: 验证 `pytest tests/integration/test_web_e2e.py -v` 全绿

## Task 12: 完整测试套件 + 覆盖率

- [x] SubTask 12.1: 运行 `python -m pytest tests/ -v --cov=manga_translator --cov-report=term-missing`
- [x] SubTask 12.2: 确认总测试数 ≥ 200（现有 169 + 新增 ≥ 30），覆盖率 ≥ 85%
- [x] SubTask 12.3: 确认现有 169 测试无回归

## Task 13: 文档更新

- [x] SubTask 13.1: 更新 [README.md](file:///e:/work/漫画汉化工具/README.md) 新增「Web 工作台」章节：启动命令、端口、首次使用流程
- [x] SubTask 13.2: 更新 README「校对流程」章节：bbox 预览 → 编辑块 → 通过校对 → 嵌字 的截图说明（截图后期补，先用文字描述）
- [x] SubTask 13.3: 更新 README 实施路线图：Phase 3 标记为「进行中」并打 ✅/⏳ 进度
- [x] SubTask 13.4: 更新 README 项目结构：新增 `web/` 子目录树
- [x] SubTask 13.5: 更新 [manga-translator-design.md](file:///e:/work/漫画汉化工具/.trae/documents/manga-translator-design.md) 新增 Phase 3 设计章节（架构图 + 状态机 + API 列表）

---

# Task Dependencies

- **Task 1**（数据模型）→ 无依赖，最先执行
- **Task 2**（流水线检查点）→ 依赖 Task 1（新 stage 常量）
- **Task 3**（Web 骨架）→ 依赖 Task 1（errors 字段）；可与 Task 2 部分并行
- **Task 4**（列表与详情路由）→ 依赖 Task 3
- **Task 5**（后台任务与进度）→ 依赖 Task 2 + Task 3
- **Task 6**（bbox 预览）→ 依赖 Task 3
- **Task 7**（块编辑）→ 依赖 Task 1（STATUS_REVIEWED）+ Task 3
- **Task 8**（前端 JS）→ 依赖 Task 4 + Task 5 + Task 6 + Task 7
- **Task 9**（CLI web 命令）→ 依赖 Task 3（create_app）
- **Task 10**（错误与日志）→ 依赖 Task 3 + Task 4
- **Task 11**（端到端）→ 依赖 Task 4 + Task 5 + Task 6 + Task 7
- **Task 12**（完整测试）→ 依赖全部
- **Task 13**（文档）→ 依赖全部

## 可并行任务组

- **Wave A**：Task 1（数据模型）
- **Wave B**（并行）：Task 2（流水线）+ Task 3（Web 骨架）
- **Wave C**（并行）：Task 4 + Task 6 + Task 7 + Task 9（互不依赖）
- **Wave D**（并行）：Task 5 + Task 10
- **Wave E**：Task 8（前端集成所有 API）
- **Wave F**：Task 11（端到端）
- **Wave G**（并行）：Task 12 + Task 13
