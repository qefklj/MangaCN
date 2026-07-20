# 完成 Web 工作台 Phase 3 剩余任务 Spec

> change-id: `finish-web-workbench-phase3`
> 父 spec：`add-web-workbench-and-proofreading`（已完成 Task 1-4, 6-7, 9 共 7/13）
> 阶段：Phase 3 收尾
> 状态：待用户审核

---

## Why

父 spec `add-web-workbench-and-proofreading` 已完成 7 项任务（数据模型 / 流水线检查点 / Web 骨架 / 列表详情路由 / bbox 预览 / 块编辑 / CLI 命令），但剩余 6 项任务（Task 5, 8, 10, 11, 12, 13）尚未实现。当前 Web 工作台只能"看"不能"动"——没有后台任务执行器、没有进度轮询、没有前端交互、没有端到端测试，也无法确认错误处理链路完整可用。本 spec 聚焦剩余 6 项任务的实现细节，确保 Phase 3 可交付为可用产品。

## What Changes

### 新增能力
- **后台流水线执行器实现**：填充 `TaskManager.start_pipeline` / `start_embed`（替换现有 NotImplementedError 占位）
- **3 个新 API 路由**：`POST /api/projects/{leaf}/start`（启动）/ `POST /api/projects/{leaf}/approve`（校对通过触发嵌字）/ `GET /api/projects/{leaf}/progress`（进度轮询）
- **前端交互层**：`web/static/style.css`（状态徽章 + 进度条 + 网格布局）+ `web/static/app.js`（启动 / 轮询 / 块编辑 / bbox modal）
- **错误处理测试套件**：`tests/web/test_error_handling.py` 验证现有异常 handler 与日志 middleware
- **端到端集成测试**：`tests/integration/test_web_e2e.py` 覆盖"列表 → 启动 → paused → PATCH → approve → done"完整路径
- **完整测试覆盖率验证**：`pytest --cov` 跑通现有 169 + 新增 ≥ 30 测试，覆盖率 ≥ 85%
- **文档更新**：README 新增 Web 工作台与校对流程章节；design.md 新增 Phase 3 设计章节

### 修改能力
- `web/tasks.py`：实现 `start_pipeline` / `start_embed` 完整执行逻辑（替换 NotImplementedError）
- `web/routes/projects.py`：新增 3 个路由
- `web/app.py`：补全异常 handler 与访问日志 middleware 的细节（大部分已存在，需补充测试覆盖）
- `web/templates/project.html`：补充静态资源引用与初始化数据传递（data-* 属性）
- `README.md`：新增 Web 章节、校对流程、路线图进度、项目结构

### 不在范围
- 多用户与权限系统
- WebSocket 实时推送（继续使用 2 秒短轮询）
- 在线 OCR 重跑
- PDF/Epub 打包输出
- 翻译术语表与翻译记忆库
- 截图素材（README 用文字描述占位，截图由用户后续补齐）

### **BREAKING** 变更
无。所有修改均为新增或完善已有占位实现，对外接口签名不变。

---

## Impact

### 受影响代码

**修改文件**：
- [manga_translator/web/tasks.py](file:///e:/work/漫画汉化工具/manga_translator/web/tasks.py)：替换 NotImplementedError 为完整实现
- [manga_translator/web/routes/projects.py](file:///e:/work/漫画汉化工具/manga_translator/web/routes/projects.py)：追加 3 个路由
- [manga_translator/web/app.py](file:///e:/work/漫画汉化工具/manga_translator/web/app.py)：补全异常 handler 测试覆盖（代码已存在）
- [manga_translator/web/templates/project.html](file:///e:/work/漫画汉化工具/manga_translator/web/templates/project.html)：补充 `<link>` / `<script>` 引用与 CSRF/leaf 初始化数据
- [README.md](file:///e:/work/漫画汉化工具/README.md)：新增 Web 章节、校对流程、路线图、项目结构
- [.trae/documents/manga-translator-design.md](file:///e:/work/漫画汉化工具/.trae/documents/manga-translator-design.md)：新增 Phase 3 设计章节

**新增文件**：
- `manga_translator/web/static/style.css`
- `manga_translator/web/static/app.js`
- `tests/web/test_tasks.py`
- `tests/web/test_error_handling.py`
- `tests/integration/test_web_e2e.py`

### 受影响测试

新增 3 个测试文件，预计 ≥ 30 个测试用例：
- `tests/web/test_tasks.py`：TaskManager 启动 / 状态切换 / 异常处理 / 409 拒绝
- `tests/web/test_error_handling.py`：404 / 422 / 400 / 500 响应格式
- `tests/integration/test_web_e2e.py`：完整 Web 流程端到端验证

### 依赖
- 复用父 spec 已完成的 Task 1-4, 6-7, 9 全部基础设施
- 复用 `run_full_pipeline(review_checkpoint=True)` / `embed(only_reviewed=True)` / `ProgressTracker` / `Project.errors`
- 不引入新外部依赖

---

## ADDED Requirements

### Requirement: 后台流水线执行器

系统 SHALL 在 `TaskManager` 中实现 `start_pipeline(leaf, cfg, review_checkpoint=True)` 与 `start_embed(leaf, cfg)` 方法，使用 `ThreadPoolExecutor` 在独立线程执行流水线，主进程不阻塞；维护 `dict[Path, TaskStatus]` 任务表供轮询查询。

#### Scenario: 启动 extract→translate 流水线
- **WHEN** Web 端调用 `POST /api/projects/{leaf}/start`，请求体含 `ollama_url` / `model` / `context_size` / `font_path` / `inpainter_name` / `review_checkpoint`
- **THEN** `TaskManager.start_pipeline()` 提交到线程池执行 `run_full_pipeline(review_checkpoint=True)`
- **AND** 任务表记录 `status=running` / `started_at=ISO8601` / `progress.stage="starting"`
- **AND** HTTP 返回 202 Accepted + `{"task_status": "running", "leaf": "<leaf>"}`
- **AND** 主进程不阻塞，立即返回

#### Scenario: 重复启动被拒绝
- **WHEN** 项目已在 `running` 状态时再次调用 start
- **THEN** HTTP 返回 409 Conflict + `{"error": "ConflictError", "detail": "任务正在运行"}`

#### Scenario: 校对通过触发嵌字
- **WHEN** 项目 `stage=awaiting_review` 且用户调用 `POST /api/projects/{leaf}/approve`
- **THEN** `TaskManager.start_embed()` 提交到线程池执行 `embed(project, only_reviewed=True)`
- **AND** HTTP 返回 202 Accepted
- **AND** 任务表记录 `status=running` / `stage="embedding"`

#### Scenario: approve 在非 awaiting_review 状态被拒绝
- **WHEN** 项目 `stage=translated` 或 `stage=embedded` 时调用 approve
- **THEN** HTTP 返回 409 Conflict + `{"detail": "当前状态不允许校对通过"}`

#### Scenario: 流水线异常被捕获并持久化
- **WHEN** 后台线程执行 `run_full_pipeline` 抛出 `MangaTranslatorError`
- **THEN** 异常被捕获，任务表记录 `status=failed` / `error=str(e)` / `finished_at=ISO8601`
- **AND** `project.errors` 已被 `run_full_pipeline` 内部 `_record_pipeline_error()` 持久化
- **AND** 异常信息记入 `manga_translator.web` logger（不向上抛出到 uvicorn）

#### Scenario: 嵌字完成后任务标记为 done
- **WHEN** `start_embed` 提交的后台线程完成且 `project.stage="embedded"`
- **THEN** 任务表记录 `status=done` / `finished_at=ISO8601`
- **AND** `project.json` 已被 `embed()` 持久化

### Requirement: 进度轮询 API

系统 SHALL 提供 `GET /api/projects/{leaf}/progress` 返回 JSON：`{stage, current, total, message, ratio, task_status, errors}`，前端每 2 秒轮询一次。

#### Scenario: 任务运行中
- **WHEN** 后台任务正在翻译第 5/10 个块
- **THEN** 接口返回 200 + `{"stage": "translating", "current": 5, "total": 10, "ratio": 0.5, "task_status": "running", "message": "翻译块 5/10", "errors": []}`

#### Scenario: 任务暂停在校对点
- **WHEN** 翻译完成且 `review_checkpoint=True`，后台线程已返回
- **THEN** 接口返回 `{"stage": "awaiting_review", "current": 10, "total": 10, "ratio": 1.0, "task_status": "paused", "message": "等待人工校对", "errors": []}`

#### Scenario: 任务失败
- **WHEN** Ollama 连接失败导致翻译异常
- **THEN** 接口返回 `{"stage": "translating", "task_status": "failed", "errors": ["[translating] OllamaConnectionError: ..."], "ratio": 0.5}`

#### Scenario: 任务未启动
- **WHEN** 项目从未启动过流水线
- **THEN** 接口返回 `{"stage": "", "current": 0, "total": 0, "ratio": 0.0, "task_status": "idle", "errors": []}`

### Requirement: 前端交互层

系统 SHALL 提供 `web/static/style.css` 与 `web/static/app.js`，在项目详情页实现：启动按钮、2 秒进度轮询、状态徽章实时更新、校对通过按钮、错误区显示、块编辑 blur 自动保存、bbox 预览 modal。

#### Scenario: 启动按钮触发流水线
- **WHEN** 用户点击「开始提取与翻译」按钮
- **THEN** 前端 fetch `POST /api/projects/{leaf}/start` 携带配置 JSON
- **AND** 按钮变为禁用 + 显示「运行中...」
- **AND** 启动 2 秒间隔的 `setInterval` 轮询 `/progress`

#### Scenario: 轮询更新进度条
- **WHEN** 轮询返回 `task_status=running` / `ratio=0.5`
- **THEN** 进度条宽度更新为 50%
- **AND** 进度文字显示 `翻译块 5/10`
- **AND** 状态徽章更新为当前 stage

#### Scenario: 轮询到 paused 状态
- **WHEN** 轮询返回 `task_status=paused`
- **THEN** 显示「通过校对，开始嵌字」按钮
- **AND** 继续轮询（用户可能正在编辑块）

#### Scenario: 校对通过按钮触发嵌字
- **WHEN** 用户点击「通过校对，开始嵌字」
- **THEN** 前端 fetch `POST /api/projects/{leaf}/approve`
- **AND** 隐藏该按钮
- **AND** 进度文字显示「正在嵌字...」

#### Scenario: 轮询到 failed 状态
- **WHEN** 轮询返回 `task_status=failed`
- **THEN** 停止轮询（clearInterval）
- **AND** 错误区显示 `errors` 列表
- **AND** 重新启用启动按钮（允许重试）

#### Scenario: 轮询到 done 状态
- **WHEN** 轮询返回 `task_status=done`
- **THEN** 停止轮询
- **AND** 进度条填满 100%
- **AND** 显示「嵌字完成」提示
- **AND** 状态徽章变为 `embedded`

#### Scenario: 块编辑 blur 自动保存
- **WHEN** 用户修改块表的 text/translation 输入框并失去焦点
- **THEN** 前端 fetch `PATCH /api/projects/{leaf}/blocks/{block_id}` 携带变更字段
- **AND** 成功时显示「已保存」绿色提示 2 秒后消失
- **AND** 失败时显示「保存失败」红色提示并保留输入框值

#### Scenario: bbox 预览 modal
- **WHEN** 用户点击图片缩略图
- **THEN** 弹出 modal 显示 `/api/projects/{leaf}/images/{img_path}/preview?show_bbox=true` 大图
- **AND** 提供关闭按钮

### Requirement: 错误处理测试覆盖

系统 SHALL 通过 `tests/web/test_error_handling.py` 验证已注册的全局异常 handler 与访问日志 middleware，确保响应格式统一为 `ErrorResponse`。

#### Scenario: MangaTranslatorError 返回 400
- **WHEN** 路由内抛出 `MangaTranslatorError("test error")`
- **THEN** 响应 status_code=400 + `{"error": "MangaTranslatorError", "detail": "test error"}`

#### Scenario: 未预期异常返回 500
- **WHEN** 路由内抛出 `RuntimeError("unexpected")`
- **THEN** 响应 status_code=500 + `{"error": "InternalError", "detail": "服务器内部错误"}`

#### Scenario: 项目不存在返回 404
- **WHEN** GET `/api/projects/nonexistent/progress`
- **THEN** 响应 status_code=404 + `{"detail": "项目不存在"}`

#### Scenario: 块字段非法返回 422
- **WHEN** PATCH 请求体为空 JSON `{}`
- **THEN** 响应 status_code=422 + FastAPI 默认校验错误格式

#### Scenario: 路径穿越返回 400
- **WHEN** GET `/api/projects/../etc/passwd/progress`
- **THEN** 响应 status_code=400 + `{"detail": "非法路径"}` 或 `{"detail": "路径越界"}`

### Requirement: 端到端集成测试

系统 SHALL 通过 `tests/integration/test_web_e2e.py` 验证完整 Web 流程：列表 → 启动 → 轮询到 paused → PATCH 块 → approve → 轮询到 done → 详情页显示 embedded，全部依赖 mock OCR/翻译/嵌字。

#### Scenario: 完整校对流程
- **WHEN** 测试使用 TestClient + mock Detector/OCR/Translator，模拟完整流水线
- **THEN** `GET /` 返回 200 + 含目标项目
- **AND** `POST /api/projects/{leaf}/start` 返回 202
- **AND** 轮询 `/progress` 最终返回 `task_status=paused` / `stage=awaiting_review`
- **AND** `PATCH /api/projects/{leaf}/blocks/{block_id}` 修改 translation 返回 200 + `status=reviewed`
- **AND** `POST /api/projects/{leaf}/approve` 返回 202
- **AND** 轮询 `/progress` 最终返回 `task_status=done` / `stage=embedded`
- **AND** `GET /projects/{leaf}` 详情页含 `stage=embedded`

#### Scenario: 失败恢复流程
- **WHEN** mock 翻译抛出 `MangaTranslatorError`，再次 start 后成功
- **THEN** 第一次 start 后轮询到 `task_status=failed`
- **AND** 第二次 start 返回 202（任务表已重置为 idle）
- **AND** 第二次轮询最终到 `task_status=done`

### Requirement: 完整测试套件与覆盖率

系统 SHALL 通过 `pytest tests/ -v --cov=manga_translator --cov-report=term-missing` 跑通全部测试，总测试数 ≥ 200，覆盖率 ≥ 85%，现有 169 测试无回归。

#### Scenario: 测试全绿
- **WHEN** 执行 `python -m pytest tests/ -v`
- **THEN** 全部测试通过，无 failed / error

#### Scenario: 覆盖率达标
- **WHEN** 执行 `python -m pytest --cov=manga_translator`
- **THEN** 总覆盖率 ≥ 85%
- **AND** `manga_translator/web/` 模块覆盖率 ≥ 80%

### Requirement: 文档更新

系统 SHALL 更新 README.md 与 design.md，包含 Web 工作台启动、校对流程、路线图进度、项目结构与 Phase 3 设计章节。

#### Scenario: README 含 Web 章节
- **WHEN** 用户阅读 README
- **THEN** 含「Web 工作台」章节：`manga-translator web --root <path> --port 8000` 启动命令
- **AND** 含首次使用流程：启动服务 → 打开浏览器 → 选择项目 → 启动流水线 → 校对 → 嵌字

#### Scenario: README 含校对流程
- **WHEN** 用户阅读 README 校对流程章节
- **THEN** 含步骤说明：bbox 预览 → 编辑块 → 通过校对 → 嵌字
- **AND** 含文字描述（截图后期补齐）

#### Scenario: README 含路线图进度
- **WHEN** 用户阅读 README 路线图
- **THEN** Phase 3 标记为「进行中」并标注 ✅ 已完成 / ⏳ 待完成项

#### Scenario: README 含项目结构
- **WHEN** 用户阅读 README 项目结构
- **THEN** 含 `web/` 子目录树（app.py / routes/ / templates/ / static/ / tasks.py / schemas.py / deps.py）

#### Scenario: design.md 含 Phase 3 设计
- **WHEN** 用户阅读 design.md
- **THEN** 含 Phase 3 设计章节：架构图（Web ↔ TaskManager ↔ Pipeline）、状态机（awaiting_review/approved）、API 列表

---

## MODIFIED Requirements

### Requirement: TaskManager.start_pipeline / start_embed 实现

替换现有 NotImplementedError 占位为完整实现：

```python
def start_pipeline(self, leaf: Path, cfg: dict, review_checkpoint: bool = True) -> bool:
    """启动 extract→translate 流水线。

    cfg 字典需含：ollama_url / model / context_size / font_path / inpainter_name /
    inpainter_device / inpainter_models_dir / output_format / orientation_override
    """
    with self._lock:
        if self.is_running(leaf):
            return False
        status = TaskStatus(
            leaf=leaf, status="running", stage="starting",
            started_at=datetime.now().isoformat(timespec="seconds"),
        )
        self._tasks[leaf] = status
    self._executor.submit(self._run_pipeline, leaf, cfg, review_checkpoint, status)
    return True

def _run_pipeline(self, leaf: Path, cfg: dict, review_checkpoint: bool, status: TaskStatus) -> None:
    """后台线程执行 run_full_pipeline，捕获异常并更新任务表。"""
    try:
        run_full_pipeline(
            leaf,
            ollama_url=cfg["ollama_url"],
            model=cfg["model"],
            context_size=cfg["context_size"],
            font_path=cfg["font_path"],
            inpainter_name=cfg.get("inpainter_name", "white"),
            inpainter_device=cfg.get("inpainter_device", "auto"),
            inpainter_models_dir=cfg.get("inpainter_models_dir"),
            output_format=cfg.get("output_format", "keep"),
            orientation_override=cfg.get("orientation_override"),
            progress=status.progress,
            resume=True,
            review_checkpoint=review_checkpoint,
        )
        # 重新加载以获取最终 stage
        proj = load_project(leaf)
        final_stage = proj.stage if proj else ""
        if review_checkpoint and final_stage == STAGE_AWAITING_REVIEW:
            status.status = "paused"
            status.stage = final_stage
        else:
            status.status = "done"
            status.stage = final_stage
    except Exception as e:
        logger.exception("流水线执行失败: %s", e)
        status.status = "failed"
        status.error = f"{type(e).__name__}: {e}"
    finally:
        status.finished_at = datetime.now().isoformat(timespec="seconds")
```

### Requirement: 进度轮询路由

新增 3 个路由到 `web/routes/projects.py`：

```python
@router.post("/{leaf:path}/start", status_code=202)
def start_pipeline(
    leaf_path: Path = Depends(validate_leaf),
    cfg: PipelineConfig = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    if task_manager.is_running(leaf_path):
        raise HTTPException(status_code=409, detail="任务正在运行")
    if not task_manager.start_pipeline(leaf_path, cfg.model_dump(), review_checkpoint=True):
        raise HTTPException(status_code=409, detail="任务正在运行")
    return {"task_status": "running", "leaf": str(leaf_path.relative_to(leaf_path.parent))}

@router.post("/{leaf:path}/approve", status_code=202)
def approve_review(
    leaf_path: Path = Depends(validate_leaf),
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    proj = load_project(leaf_path)
    if proj is None or proj.stage != STAGE_AWAITING_REVIEW:
        raise HTTPException(status_code=409, detail="当前状态不允许校对通过")
    if task_manager.is_running(leaf_path):
        raise HTTPException(status_code=409, detail="任务正在运行")
    if not task_manager.start_embed(leaf_path, ...):
        raise HTTPException(status_code=409, detail="任务正在运行")
    return {"task_status": "running", "leaf": str(leaf_path.relative_to(leaf_path.parent))}

@router.get("/{leaf:path}/progress", response_model=ProgressResponse)
def get_progress(
    leaf_path: Path = Depends(validate_leaf),
    task_manager: TaskManager = Depends(get_task_manager),
) -> ProgressResponse:
    status = task_manager.get_status(leaf_path)
    proj = load_project(leaf_path)
    errors = proj.errors if proj else []
    return ProgressResponse(
        stage=status.stage or (proj.stage if proj else ""),
        current=status.progress.current,
        total=status.progress.total,
        message=status.progress.message,
        ratio=status.progress.ratio,
        task_status=status.status,
        errors=errors,
    )
```

### Requirement: 前端 app.js 与 style.css

`style.css` 配色规则：
- `badge-untouched`：灰色 `#9e9e9e`
- `badge-extracted`：蓝色 `#2196f3`
- `badge-translated`：黄色 `#ff9800`
- `badge-awaiting_review`：橙色 `#ff5722`
- `badge-approved`：青色 `#00bcd4`
- `badge-embedded`：绿色 `#4caf50`
- `badge-failed`：红色 `#f44336`
- `badge-reviewed`：浅绿色 `#8bc34a`

`app.js` 核心结构：
```javascript
const LEAF = document.getElementById('start-btn').dataset.leaf;
let pollTimer = null;

function startPipeline() { /* POST /start, then poll */ }
function pollProgress() { /* GET /progress, update UI, handle status */ }
function approveReview() { /* POST /approve */ }
function patchBlock(blockId, field, value) { /* PATCH /blocks/{id} */ }
function openBboxModal(leaf, imgPath) { /* show modal */ }
function closeBboxModal() { /* hide modal */ }

document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('start-btn').addEventListener('click', startPipeline);
    document.getElementById('approve-btn').addEventListener('click', approveReview);
    document.querySelectorAll('input[data-field]').forEach(input => {
        input.addEventListener('blur', () => patchBlock(
            input.dataset.blockId, input.dataset.field, input.value
        ));
    });
});
```

### Requirement: project.html 引用静态资源

在 `base.html` 或 `project.html` 的 `<head>` 中追加：
```html
<link rel="stylesheet" href="/static/style.css">
```
在 `</body>` 前追加：
```html
<script src="/static/app.js"></script>
```

---

## REMOVED Requirements

无移除项。

---

## 设计决策

| # | 决策项 | 选择 | 理由 |
|---|---|---|---|
| 1 | 配置传递方式 | Pydantic `PipelineConfig` schema | FastAPI 自动校验 + OpenAPI 文档；前端可直接 fetch JSON |
| 2 | 任务表锁粒度 | `threading.Lock` 仅保护 dict 读写 | ProgressTracker 内部字段为原子读写，无需加锁；锁粒度小避免阻塞轮询 |
| 3 | 异常捕获边界 | `try/except Exception` 包裹整个 `_run_pipeline` | 防止线程池吞掉异常；统一更新任务表为 failed 状态 |
| 4 | 进度更新机制 | 复用 `ProgressTracker` 实例传入 `run_full_pipeline` | 已有 ProgressTracker 已支持 current/total/message/stage，零额外开发 |
| 5 | 轮询间隔 | 2 秒 | 单用户场景足够；前端 setInterval 可调；不引入 WebSocket |
| 6 | approve 状态校验 | 必须为 `awaiting_review` 才允许 | 防止重复触发嵌字；保护数据一致性 |
| 7 | 块编辑保存时机 | blur 事件 | 比 keyup 减少请求次数；比 change 更及时 |
| 8 | 错误显示策略 | 详情页最近 10 条 + 日志页最近 200 行 | 避免页面过长；保留历史可追溯 |
| 9 | 测试策略 | mock OCR/翻译/嵌字 + TestClient | 不依赖真实 Ollama/OCR；测试可重复执行 |
| 10 | 端到端测试轮询 | 测试内主动轮询 ≤ 30 秒 | 避免测试卡死；后台线程异步执行 |

---

## 非功能性要求

- **性能**：单次 `/progress` 响应 ≤ 50ms；bbox 预览生成 ≤ 500ms
- **并发**：同一项目不可并发执行（409）；不同项目可并发
- **安全**：路径校验防穿越；start/approve 请求体经 Pydantic 校验
- **可观测性**：所有 Web 请求记入 `manga_translator.web` logger；后台任务异常 stack trace 记入 logger
- **可测试性**：TaskManager 可注入 mock；TestClient 不依赖真实模型
- **可维护性**：前端 JS 模块化（启动 / 轮询 / 块编辑 / modal 分函数）；CSS 配色变量化

---

## 验收标准

1. `POST /api/projects/{leaf}/start` 启动后台流水线，返回 202
2. `GET /api/projects/{leaf}/progress` 返回正确进度与状态
3. `POST /api/projects/{leaf}/approve` 在 `awaiting_review` 状态下触发嵌字
4. 重复 start / 非法 approve 返回 409
5. 前端启动按钮触发流水线 + 2 秒轮询更新进度条
6. 前端轮询到 paused 显示校对通过按钮
7. 前端轮询到 failed 显示错误区并停止轮询
8. 前端轮询到 done 显示完成提示
9. 前端块编辑 blur 自动 PATCH 保存
10. 前端缩略图点击弹出 bbox modal
11. `tests/web/test_tasks.py` 全绿（≥ 6 测试）
12. `tests/web/test_error_handling.py` 全绿（≥ 5 测试）
13. `tests/integration/test_web_e2e.py` 全绿（≥ 2 测试）
14. `python -m pytest tests/ -v` 全绿，总测试数 ≥ 200
15. 覆盖率 ≥ 85%，`web/` 模块 ≥ 80%
16. 现有 169 测试无回归
17. README 含 Web 工作台 + 校对流程 + 路线图 + 项目结构
18. design.md 含 Phase 3 设计章节
