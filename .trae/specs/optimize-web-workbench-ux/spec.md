# Web 工作台体验优化 Spec

## Why

当前 Web 工作台仅支持「启动 → 翻译后校对 → 嵌字」的单检查点流程，缺少中止、分阶段暂停、人工矫正、状态刷新等核心交互能力。用户在提取后无法校正 OCR、在嵌字后无法调整位置、运行中无法中止、阶段进度不可见，导致人工干预成本高、返工频繁。

## What Changes

### 第一阶段：架构打底（P0 必须）
- **BREAKING**：`Project.stage` 枚举扩展，新增 `awaiting_extract_review` / `awaiting_embed_review` / `cancelled` 状态
- **BREAKING**：`run_full_pipeline` 签名变更，新增 `extract_checkpoint` / `embed_checkpoint` / `cancel_event` 参数
- **BREAKING**：`/api/projects/{leaf}/approve` 端点泛化为 `/api/projects/{leaf}/resume`，旧端点保留 302 重定向兼容
- TaskManager 增加协作式中止能力（`cancel_event` + `Future` 持有）
- 新增 `POST /api/projects/{leaf}/abort` 中止端点
- 新增 `POST /api/projects/{leaf}/extract` / `/translate` / `/embed` 单阶段触发端点
- `/start` 端点增加 `checkpoints: list[str]` 参数控制暂停点
- `PipelineCancelled` 异常类型，命中后保存已完成阶段

### 第二阶段：UI 骨架（P0 必须）
- 新增 4 步 Stepper 组件（提取→翻译→校对→嵌字），done/active/pending 三态
- 新增「刷新」按钮 + 局部重渲染（不丢失输入焦点）
- 按钮语义化：`primary-button` / `success-button` / `danger-button` / `ghost-button`
- 抽象前端 `setActionState(state)` 状态机，统一管理按钮可见性

### 第三阶段：核心交互（P1 重要）
- `BlockUpdate` schema 增加 `bbox: list[int] | None`
- Canvas bbox 编辑器（拖拽 4 角/4 边/整体移动）
- 翻译结果 input→textarea + 自动高度 + debounce 保存 + saving/saved/error 状态点
- 块表分页/虚拟滚动 + 行内缩略图 + 批量操作工具栏
- 「仅提取」按钮 + OCR 校对模式（左大图+右输入框，j/k 切换，r 重新 OCR）
- bbox 预览叠加 OCR 文字
- `POST /api/projects/{leaf}/blocks/{id}/reocr` 单块重新 OCR 端点
- 嵌字预览对比视图（原图 vs 嵌字后并排 slider）
- `POST /api/projects/{leaf}/blocks/{id}/reembed` 单块重嵌端点

## Impact

- **Affected specs**：
  - `enhance-web-workbench-standalone`（无 root 启动 + 目录浏览器，本 spec 在其基础上扩展交互）
  - `finish-web-workbench-phase3`（Web 工作台 Phase 3，本 spec 扩展其阶段管理能力）
- **Affected code**：
  - 后端：`web/tasks.py`、`web/routes/projects.py`、`web/routes/blocks.py`、`web/routes/images.py`、`web/schemas.py`、`pipeline/runner.py`、`pipeline/extract.py`、`pipeline/translate.py`、`pipeline/embed.py`、`pipeline/utils.py`、`models/text_block.py`、`models/project.py`、`exceptions.py`、`storage/project_store.py`
  - 前端：`web/templates/project.html`、`web/templates/base.html`、`web/static/app.js`、`web/static/style.css`
  - 文档：`README.md`、`docs/web-workbench-guide.md`
- **测试**：`tests/web/test_tasks.py`、`tests/web/test_routes_projects.py`、`tests/web/test_routes_blocks.py`、`tests/pipeline/test_runner.py`、`tests/pipeline/test_embed.py`
- **覆盖率要求**：核心业务（中止、分阶段暂停、bbox 编辑）≥ 90%，整体 ≥ 80%

## ADDED Requirements

### Requirement: 流程中止

系统 SHALL 提供运行中任务的协作式中止能力。

#### Scenario: 用户中止运行中的提取任务
- **WHEN** 用户在任务运行中点击「中止」按钮
- **THEN** 后端设置 `cancel_event`，runner 在下一张图循环开头检测到信号后抛 `PipelineCancelled`
- **AND** 已完成的图片结果被保存到 `project.json`
- **AND** TaskStatus 变为 `cancelled`，前端停止轮询并恢复「重新开始」按钮

#### Scenario: 中止后重新开始
- **WHEN** 用户在中止状态下点击「重新开始」
- **THEN** 系统以 `resume=True` 重新启动流水线，跳过已完成的图片

### Requirement: 分阶段暂停与恢复

系统 SHALL 支持在提取后、翻译后、嵌字后三个检查点暂停，人工校正后恢复。

#### Scenario: 提取后暂停校正 OCR
- **WHEN** 用户以 `checkpoints=["extract"]` 启动流水线
- **THEN** 提取完成后 stage 变为 `awaiting_extract_review`，任务暂停
- **AND** 前端显示 OCR 校对模式入口，用户可修改 OCR 文字
- **WHEN** 用户点击「继续翻译」
- **THEN** 系统从翻译阶段恢复执行

#### Scenario: 嵌字后暂停调整位置
- **WHEN** 用户以 `checkpoints=["embed"]` 启动
- **THEN** 嵌字完成后 stage 变为 `awaiting_embed_review`
- **AND** 前端显示嵌字预览对比视图，用户可调整 bbox 或译文后单块重嵌

### Requirement: 单阶段触发

系统 SHALL 支持单独触发提取、翻译、嵌字三个阶段。

#### Scenario: 仅触发翻译
- **WHEN** 用户调用 `POST /api/projects/{leaf}/translate`
- **THEN** 系统仅执行翻译阶段，不执行提取和嵌字
- **AND** 若项目 stage 不为 `extracted` 或 `awaiting_extract_review`，返回 409

### Requirement: 流程阶段 Stepper 可视化

系统 SHALL 在项目页顶部显示 4 步 Stepper，实时反映当前阶段。

#### Scenario: 任务运行中显示当前阶段
- **WHEN** 任务处于翻译阶段
- **THEN** Stepper 第 1 步「提取」显示绿色对勾，第 2 步「翻译」显示蓝色脉冲，第 3/4 步灰色

### Requirement: 刷新项目状态

系统 SHALL 提供局部刷新能力，不丢失用户正在编辑的输入框焦点。

#### Scenario: 任务完成后自动刷新
- **WHEN** 任务状态变为 `done` / `failed` / `cancelled`
- **THEN** 前端自动调用 `refreshProject()` 局部重渲染块表与图片网格

### Requirement: bbox 可视化编辑

系统 SHALL 提供画布拖拽编辑 bbox 的能力。

#### Scenario: 拖拽调整 bbox
- **WHEN** 用户在 bbox 编辑器中拖拽某个 block 的右下角
- **THEN** 实时更新画布上的矩形位置
- **WHEN** 用户释放鼠标
- **THEN** 调用 `PATCH /api/projects/{leaf}/blocks/{id}` 提交新 bbox
- **AND** 重新拉取预览图刷新显示

### Requirement: 单块重新 OCR

系统 SHALL 支持对单个 block 重新执行 OCR。

#### Scenario: OCR 结果错误时重新识别
- **WHEN** 用户在 OCR 校对模式按 `r` 键
- **THEN** 调用 `POST /api/projects/{leaf}/blocks/{id}/reocr`
- **AND** 后端裁剪原图 bbox 区域，调用 `OCR.recognize` 重跑
- **AND** 返回新 OCR 文字，前端更新输入框

### Requirement: 单块重新嵌字

系统 SHALL 支持对单个 block 重新执行嵌字。

#### Scenario: 调整译文后重新嵌字
- **WHEN** 用户修改某 block 译文后点击「重嵌此块」
- **THEN** 调用 `POST /api/projects/{leaf}/blocks/{id}/reembed`
- **AND** 后端对该 block 所在图片重新执行修复+渲染
- **AND** 返回新嵌字预览图

## MODIFIED Requirements

### Requirement: TaskManager 任务管理

TaskManager SHALL 持有 `Future` 引用并支持协作式中止。

**修改点**：
- `TaskStatus` 增加 `cancel_event: threading.Event`、`future: Future | None` 字段
- `start_pipeline` / `start_embed` 保存 Future 到 TaskStatus
- 新增 `cancel(leaf) -> bool` 方法：先 `cancel_event.set()`，再 `future.cancel()`，最后 `status.status = "cancelled"`
- runner 在每张图循环开头检查 `cancel_event.is_set()`

### Requirement: run_full_pipeline 流水线编排

run_full_pipeline SHALL 支持三个检查点参数和取消信号。

**修改点**：
- 签名新增：`extract_checkpoint: bool = False`、`embed_checkpoint: bool = False`、`cancel_event: threading.Event | None = None`
- 提取完成后若 `extract_checkpoint=True`，保存 project 并 `stage=awaiting_extract_review`，return
- 嵌字完成后若 `embed_checkpoint=True`，保存 project 并 `stage=awaiting_embed_review`，return
- 每张图循环开头检查 `cancel_event`，命中抛 `PipelineCancelled`

### Requirement: 前端按钮状态管理

前端 SHALL 使用状态机统一管理按钮可见性与文案。

**修改点**：
- 抽象 `ACTION_STATE` 状态表（idle/running/paused/done/failed/cancelled）
- `setActionState(state)` 根据表切换按钮 `disabled` / `hidden` / 文案
- 用 `hidden` 属性替代内联 `style="display:none"`

### Requirement: BlockUpdate 块更新

BlockUpdate SHALL 支持 bbox 字段。

**修改点**：
- 新增 `bbox: list[int] | None = None`（4 元素 [x1,y1,x2,y2]）
- `_build_changes` 校验长度=4、非负、x2>x1 && y2>y1
