# Web 工作台与校对检查点 Spec

> change-id: `add-web-workbench-and-proofreading`
> 阶段：Phase 3
> 状态：待用户审核

---

## Why

Phase 1/2 完成了核心引擎与 CLI，但用户只能通过命令行驱动流水线，且翻译完成后无法人工干预 OCR/译文质量。Phase 2 路线图明确指出 Phase 3 需提供 Web 界面与校对检查点：用户在浏览器中查看项目、预览 bbox、修正 OCR 文字与译文，确认无误后再触发嵌字，避免错误译文被永久嵌入图片。

## What Changes

### 新增能力
- **FastAPI Web 工作台**：`manga_translator/web/` 新模块，提供 HTTP 服务列出/打开/启动项目
- **后台流水线执行器**：基于 `concurrent.futures.ThreadPoolExecutor` 在独立线程运行 `run_full_pipeline`，主进程不阻塞
- **进度轮询 API**：`GET /api/projects/{leaf}/progress` 返回当前阶段、进度比、消息
- **bbox 叠加预览图**：`GET /api/projects/{leaf}/images/{img}/preview` 返回原图 + bbox 框 + 块 id 标注的 PNG
- **块编辑 API**：`PATCH /api/projects/{leaf}/blocks/{block_id}` 修改 `text` / `translation` / `status`
- **校对检查点模式**：`run_full_pipeline(review_checkpoint=True)` 在翻译完成后暂停（stage=`awaiting_review`），等待 Web 端人工校对
- **校对通过触发嵌字**：`POST /api/projects/{leaf}/approve` 将 stage 推进到 `approved`，自动触发后台 `embed()` 任务
- **错误与日志展示**：流水线失败时记录到 `Project.errors`，Web 显示错误详情与最近日志行

### 修改能力
- `Project.stage` 状态机扩展：新增中间态 `awaiting_review` 与 `approved`
- `TextBlock.status` 扩展：新增 `reviewed`（校对通过的单个块）
- `run_full_pipeline()` 新增 `review_checkpoint: bool = False` 参数
- `pipeline/embed.py` 的 `embed()` 入口接受 `only_reviewed: bool = False`（仅嵌字已 reviewed 的块，未 reviewed 的保留原图）

### 不在范围
- 多用户与权限系统（单用户本地工具）
- WebSocket 实时推送（用轮询足够，避免引入复杂度）
- 在线 OCR 重跑（用户可手工编辑 OCR 文字，已足够；批量重跑留给 CLI）
- PDF/Epub 打包输出（后期单独 spec）
- 翻译术语表与翻译记忆库（后期单独 spec）
- feather 边界融合（后期优化）

### **BREAKING** 变更
无。所有新字段均有默认值，旧 `project.json` 可正常加载；CLI 不传 `review_checkpoint` 时行为不变。

---

## Impact

### 受影响代码
- 新增：`manga_translator/web/` 整个目录
- 修改：`manga_translator/models/project.py`（stage 常量与校对状态）
- 修改：`manga_translator/models/text_block.py`（新增 `STATUS_REVIEWED` 常量）
- 修改：`manga_translator/pipeline/runner.py`（`review_checkpoint` 参数 + 暂停逻辑）
- 修改：`manga_translator/pipeline/embed.py`（`only_reviewed` 参数）
- 修改：`manga_translator/cli/main.py`（新增 `--review-checkpoint` 选项 + `manga-translator web` 命令）
- 修改：`manga_translator/__main__.py`（注册 web 子命令）
- 修改：`pyproject.toml`（确认 `web` extras 含 `fastapi` / `uvicorn` / `jinja2` / `python-multipart`，已存在无需新增）
- 修改：`README.md`（Web 章节与校对流程说明）

### 受影响测试
- 新增：`tests/web/test_app.py` / `test_routes_projects.py` / `test_routes_blocks.py` / `test_routes_images.py` / `test_tasks.py`
- 修改：`tests/integration/test_full_pipeline.py`（追加 `review_checkpoint=True` 路径用例）
- 修改：`tests/test_models.py`（新状态枚举）

### 依赖
- 复用 Phase 1/2 的全部基础设施（Project / TextBlock / project_store / ProgressTracker / run_full_pipeline / 四修复后端 / image_optimizer）
- 不引入新外部依赖（`web` extras 已声明 FastAPI 等）

---

## ADDED Requirements

### Requirement: Web 工作台启动

系统 SHALL 提供 `manga-translator web --host 0.0.0.0 --port 8000 --root <path>` CLI 命令启动 FastAPI 服务，root 参数为项目根目录（含若干叶子文件夹）。

#### Scenario: 启动 Web 服务
- **WHEN** 用户执行 `manga-translator web --root E:/manga/library --port 8000`
- **THEN** 终端输出 `Uvicorn running on http://0.0.0.0:8000`
- **AND** 浏览器访问 `/` 显示项目列表页

#### Scenario: 未安装 web extras 时友好报错
- **WHEN** 用户执行 `manga-translator web` 但未 `pip install -e ".[web]"`
- **THEN** 输出 `请先安装 web extras: pip install -e ".[web]"`
- **AND** 退出码 1，不抛 ImportError 堆栈

### Requirement: 项目列表与详情

系统 SHALL 提供 `GET /` HTML 页面列出 root 下所有叶子文件夹及其 Project 状态；提供 `GET /projects/{leaf}` HTML 页面显示单项目详情（图片缩略图列表 + 块表 + 进度条）。

#### Scenario: 首次访问空库
- **WHEN** root 目录无任何叶子文件夹
- **THEN** 列表页显示「未发现任何项目」提示
- **AND** 提供一个「重新扫描」按钮

#### Scenario: 显示已有项目
- **WHEN** root 含 3 个叶子文件夹，其中 1 个已 embedded、1 个 awaiting_review、1 个未处理
- **THEN** 列表按自然排序显示 3 行
- **AND** 每行显示状态徽章（颜色区分：未处理灰 / extracted 蓝 / translated 黄 / awaiting_review 橙 / embedded 绿 / failed 红）

### Requirement: 后台流水线执行

系统 SHALL 在 Web 端启动流水线时使用 `ThreadPoolExecutor` 在独立线程运行 `run_full_pipeline`，主进程不阻塞；同时维护 `dict[leaf_folder, TaskStatus]` 任务表供轮询。

#### Scenario: 启动 extract→translate
- **WHEN** 用户在项目详情页点击「开始提取与翻译」按钮
- **THEN** 后端 POST `/api/projects/{leaf}/start` 返回 202 Accepted
- **AND** 后台线程开始执行 `run_full_pipeline(review_checkpoint=True)`
- **AND** 任务表记录 `running` 状态

#### Scenario: 重复启动拒绝
- **WHEN** 项目已在 `running` 状态时再次调用 start
- **THEN** 返回 409 Conflict + `{"error": "任务正在运行"}`

### Requirement: 进度轮询

系统 SHALL 提供 `GET /api/projects/{leaf}/progress` 返回 JSON：`{stage, current, total, message, ratio, task_status, errors}`。

#### Scenario: 任务运行中
- **WHEN** 后台任务正在翻译第 5/10 个块
- **THEN** 接口返回 `{"stage": "translating", "current": 5, "total": 10, "ratio": 0.5, "task_status": "running", "errors": []}`

#### Scenario: 任务暂停在校对点
- **WHEN** 翻译完成且 `review_checkpoint=True`
- **THEN** 接口返回 `{"stage": "awaiting_review", "task_status": "paused", "ratio": 1.0, ...}`

#### Scenario: 任务失败
- **WHEN** Ollama 连接失败导致翻译异常
- **THEN** 接口返回 `{"task_status": "failed", "errors": ["OllamaConnectionError: ..."]}`

### Requirement: bbox 叠加预览图

系统 SHALL 提供 `GET /api/projects/{leaf}/images/{img_path}/preview?show_bbox=true` 返回 PNG，在原图上绘制每个 TextBlock 的 bbox 框 + 块 id 标注。

#### Scenario: 显示 bbox
- **WHEN** 用户在项目详情页打开第 3 张图
- **THEN** 返回 200 + `image/png`，图片上每个块用红色矩形框标注，框上方显示块 id 后 4 位

#### Scenario: 不显示 bbox
- **WHEN** 请求 `?show_bbox=false`
- **THEN** 返回原图字节流（按原格式），不绘制任何标注

### Requirement: 校对检查点模式

系统 SHALL 在 `run_full_pipeline(review_checkpoint=True)` 时翻译完成后将 `project.stage` 设为 `awaiting_review` 并写入 project.json，然后返回（不进入嵌字）；用户在 Web 端校对后调用 approve 触发嵌字。

#### Scenario: 翻译完成暂停
- **WHEN** `run_full_pipeline(review_checkpoint=True)` 翻译阶段完成
- **THEN** `project.stage = "awaiting_review"`
- **AND** project.json 已写入磁盘
- **AND** 函数返回 Project，不调用 embed()

#### Scenario: 校对通过后继续嵌字
- **WHEN** 用户在 Web 端点击「通过校对，开始嵌字」
- **THEN** 后端 POST `/api/projects/{leaf}/approve` 返回 202
- **AND** 后台线程调用 `embed(project, ...)` 继续嵌字
- **AND** 嵌字完成后 `project.stage = "embedded"`

### Requirement: 块编辑 API

系统 SHALL 提供 `PATCH /api/projects/{leaf}/blocks/{block_id}` 接受 JSON `{text?, translation?, status?}` 更新块字段，持久化到 project.json。

#### Scenario: 修正 OCR 文字
- **WHEN** 用户编辑块 `blk_000_003` 的 text 字段从「こんにちは」改为「こんばんは」
- **THEN** 接口返回 200 + 更新后的块 JSON
- **AND** project.json 中该块的 text 已更新
- **AND** 该块的 `status` 保持原值不变（除非显式修改）

#### Scenario: 修改译文
- **WHEN** 用户修改 translation 字段
- **THEN** 块的 status 自动设为 `reviewed`

#### Scenario: 块不存在
- **WHEN** block_id 在项目中找不到
- **THEN** 返回 404 + `{"error": "块不存在"}`

### Requirement: 错误处理与日志展示

系统 SHALL 在流水线失败时将异常信息存入 `Project.errors: list[str]` 字段并持久化；Web 端详情页显示最近 10 条错误与最近 50 行 `run.log`。

#### Scenario: 错误持久化
- **WHEN** 翻译阶段抛出 `OllamaConnectionError`
- **THEN** `project.errors` 追加 `"[translating] OllamaConnectionError: ..."` 一条
- **AND** project.json 已写入
- **AND** Web 详情页错误区显示该条

#### Scenario: 日志查看
- **WHEN** 用户点击「查看完整日志」
- **THEN** 跳转 `/projects/{leaf}/logs` 显示 run.log 全文（按行渲染）

---

## MODIFIED Requirements

### Requirement: Project stage 状态机

`Project.stage` 字段状态机扩展为：
```
"" → "extracted" → "translated" → "awaiting_review" → "approved" → "embedded"
                                                      ↑
                                          （仅 review_checkpoint=True 时经过）
```

无 `review_checkpoint` 时维持原路径 `"" → "extracted" → "translated" → "embedded"`，向后兼容。

### Requirement: TextBlock status

`TextBlock.status` 字段新增 `reviewed` 值，表示该块已通过人工校对。其他原值 `extracted` / `translated` / `embedded` / `failed` 保持不变。

### Requirement: run_full_pipeline 签名

新增可选参数：
```python
def run_full_pipeline(
    ...,
    review_checkpoint: bool = False,  # 翻译完成后暂停在校对点
) -> Project:
```

当 `review_checkpoint=True` 且翻译阶段完成时：
- 设置 `project.stage = "awaiting_review"`
- 调用 `save_project(project)` 持久化
- 直接返回 Project（跳过嵌字阶段）

### Requirement: embed 函数

新增可选参数 `only_reviewed: bool = False`：
- `False`（默认）：嵌字所有 `translated` / `reviewed` 状态的块（向后兼容）
- `True`：仅嵌字 `reviewed` 状态的块，`translated` 状态的块保留原图（不擦除不嵌字）

### Requirement: CLI 新增 web 子命令

`manga_translator.cli.main` 新增 `web` 子命令：
```
manga-translator web --root <path> --host 0.0.0.0 --port 8000 --reload
```

并新增 `--review-checkpoint` 选项到 `run` 命令：
```
manga-translator run <folder> --review-checkpoint
```

---

## REMOVED Requirements

无移除项。

---

## 设计决策

| # | 决策项 | 选择 | 理由 |
|---|---|---|---|
| 1 | Web 框架 | FastAPI | pyproject.toml 已声明；异步性能足够；自动 OpenAPI 文档 |
| 2 | 模板引擎 | Jinja2 | 已声明；服务端渲染避免引入前端构建链 |
| 3 | 前端交互 | 原生 JS + fetch | 项目规模小，不引入 React/Vue；保持零构建 |
| 4 | 后台执行 | ThreadPoolExecutor | 流水线为 IO 密集（OCR/翻译/嵌字），线程足够；不引入 Celery/Redis |
| 5 | 实时推送 | 短轮询（2 秒） | 单用户场景足够；避免 WebSocket 复杂度 |
| 6 | 任务表 | 进程内 dict | 单进程单机部署足够；不持久化任务状态（项目状态已在 project.json） |
| 7 | 校对状态 | 新增 stage=`awaiting_review` | 复用 Project.stage 字段，避免新增字段 |
| 8 | 块级校对 | status=`reviewed` | 复用 TextBlock.status，无需新增字段 |
| 9 | 错误存储 | Project.errors: list[str] | 简单字符串列表，足够 Web 展示；不引入结构化异常表 |
| 10 | bbox 预览 | 服务端 Pillow 绘制 | 避免前端 canvas 跨域图片处理 |
| 11 | 路径标识 | leaf_folder 相对 root 的路径 | URL 安全；避免绝对路径泄露 |
| 12 | 嵌字 only_reviewed | 默认 False | 向后兼容现有 CLI 与 test_full_pipeline.py |

---

## 非功能性要求

- **性能**：单张 2000x3000 图片 bbox 预览生成 ≤ 500ms
- **并发**：同一项目不可并发执行（409 拒绝）；不同项目可并发
- **安全**：仅监听 0.0.0.0:8000，不暴露公网；路径校验防穿越（leaf 必须在 root 下）
- **可观测性**：所有 Web 请求记入 run.log；后台任务异常捕获并写入 project.errors
- **可测试性**：FastAPI TestClient + mock ThreadPoolExecutor；不依赖真实 Ollama/OCR

---

## 验收标准

1. `manga-translator web --root <test_library>` 启动后浏览器访问 `/` 显示项目列表
2. 项目详情页显示原图缩略图 + bbox 叠加预览
3. 可编辑块的 text/translation 并保存（持久化到 project.json）
4. 启动 extract→translate 后进度条实时更新
5. 翻译完成自动暂停在 `awaiting_review`
6. 点击「通过校对」后自动触发嵌字，最终 stage=`embedded`
7. 模拟 Ollama 失败时详情页显示错误信息
8. 单元 + 集成测试全绿，覆盖率 ≥ 85%
9. CLI 现有调用方式（不带 `--review-checkpoint`）行为不变
10. README 含 Web 启动与校对流程说明
