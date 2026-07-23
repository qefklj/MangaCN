# v1.1.2 根目录管理与 UX 修复 Spec

## Why

V1.1.x 与 V1.2.0 上线后用户反馈 4 个高频痛点：

1. **根目录切换繁琐**：用户每次切换漫画库目录都要重新走「目录浏览器」流程，无法保存多个常用根目录并一键切换；删除根目录时也缺少「清缓存」入口（需手动删 `.manga_translator/`）。
2. **Stepper 与阶段开关状态失真**：项目详情页顶部的 4 步 Stepper 在项目「未提取」状态下 4 个步骤全亮成绿色「done」（`updateStepper` 在 `activeStep=null` 时 `passed` 标志永不变 False）；阶段开关面板每次重进就回到 HTML 默认值（全勾选），不反映 `project.json` 中已持久化的 `stage_switches`；缺少一个能根据当前 stage 自动判断下一步动作的「继续」按钮，用户需手动判断该点哪个按钮。
3. **项目列表不反映运行中状态**：用户在详情页启动任务后返回列表页，树节点的 stage badge 仅来自磁盘上的 `project.json`，看不到「运行中」实时状态；返回列表后刷新按钮只重渲染树，但树数据本身没刷新，所以「无效」；任务完成后列表页也不会自动更新。
4. **Modal 只能 ESC 关闭**：图片预览 / bbox 编辑器 / 嵌字对比 / OCR 校对 4 个 modal 都需点击「关闭」按钮或按 ESC，无法点击外侧背景关闭，违反常见 UX 习惯。

本 spec 通过 4 个 P0/P1 改动一次性修复上述问题。

## What Changes

### 改动 1：多根目录管理（P0）

- **BREAKING**：`AppConfig` 新增 `web_roots: list[str]` 字段，原 `web_root` 仍表示「当前激活根目录」，`web_roots` 表示「历史根目录列表」（去重，最多 20 项）
- 数据迁移：首次加载 V1.1.x 配置时若 `web_roots` 为空但 `web_root` 非空，自动把 `web_root` 加入 `web_roots` 首位（透明迁移，用户无感）
- 新增 API：
  - `GET /api/roots`：返回 `{roots: [{path, configured, last_used, leaf_count}], active: str | None}`
  - `POST /api/roots`：请求体 `{path: str}`，添加到 `web_roots` 顶部并切换为 active
  - `DELETE /api/roots/{path:path}`：从 `web_roots` 删除；可选 query `clear_cache=true` 同时递归删除该 root 下所有 `.manga_translator/` 子目录
  - `POST /api/roots/{path:path}/activate`：切换 active 根目录（不重复添加）
- 前端新增「根目录管理」modal（取代 `openDirectoryBrowser` 直跳）：
  - 列出 `web_roots` 中所有根目录，每项显示路径 + leaf 数量 + 「切换」/「删除」按钮
  - 当前 active 根目录高亮（左侧绿色竖条）
  - 顶部「添加新根目录」按钮 → 触发现有的目录浏览器
  - 删除按钮弹出确认：`是否同时清除该目录下的 .manga_translator 缓存？`（带复选框，默认勾选）
- 首页「切换目录」按钮（`#change-root-btn-top`）改为打开「根目录管理」modal
- 首页引导卡片「选择漫画目录」按钮（`#select-root-btn`）保持原行为：直接打开目录浏览器（首次添加后自动加入 `web_roots`）

### 改动 2：Stepper 状态校正 + 阶段开关持久化 + 校正继续按钮（P0）

- **修复 Stepper bug**：`updateStepper(stage, taskStatus)` 在 `activeStep === null`（stage 为空 / unknown / cancelled）时，所有 step 显示 `pending`（灰色）而非 `done`
- **修复阶段开关持久化**：
  - 新增 `PATCH /api/projects/{leaf}/stage-switches` 端点，把 `stage_switches` 写入 `project.json`（不触发流水线）
  - 前端 `initStageSwitchesPanel` 完成回填后，给所有 switch input 绑定 `change` 事件 → debounce 800ms → PATCH 持久化
  - `startPipeline` 仍打包当前 UI 状态到 `start` 请求体（向后兼容，确保启动时与最新 UI 一致）
- **新增「校正继续」按钮**：
  - `project.html` action-area 新增 `<button id="resume-btn" class="primary-button" hidden>校正继续</button>`
  - `app.js` 新增 `calibrateAndResume()` 函数：先 `GET /api/projects/{leaf}` 读取真实 stage，再根据 stage 决定调用哪个端点：
    - `awaiting_extract_review` → `POST /resume`（继续翻译）
    - `awaiting_review` → `POST /resume`（继续嵌字）
    - `awaiting_embed_review` → `POST /resume`（标记完成）
    - `extracted` → `POST /translate`
    - `translated` / `approved` → `POST /embed`
    - `embedded` → 提示「流程已完成」并禁用按钮
    - 空 / `cancelled` / `failed` → 提示「请点击开始重新启动」
  - `ACTION_STATE` 新增 `resumable` 状态：在校对暂停态显示「校正继续」（替换原「通过校对，继续下一阶段」按钮文案）

### 改动 3：项目列表实时状态显示 + 自动刷新（P0）

- **后端**：`build_project_tree` 返回的 `TreeNode.leaf_info` 新增 `task_status: str` 字段，从 `TaskManager` 读取（`idle` / `running` / `paused` / `done` / `failed` / `cancelled`）
  - `task_manager` 通过依赖注入传入 `build_project_tree`，避免 storage 层反向依赖 web 层
  - `task_status` 仅在 `running` / `paused` 时优先于 stage badge 显示
- **前端 ProjectTree 渲染**：
  - 当 `task_status === 'running'` 时，给 `.tree-node-row` 添加 `tree-node-running` 类（黄色背景 `#fff8e1` + 左侧黄色竖条）
  - 在 leaf 的 label 后追加 `<span class="badge badge-running">运行中</span>` badge
  - 当 `task_status === 'paused'` 时显示「已暂停」badge
- **首页自动刷新机制**：
  - `pageshow` 事件触发时（覆盖 bfcache 与常规后退），调用 `reloadTree('')` 重新拉取
  - 首页加载后启动轻量轮询：每 5 秒检查是否存在 `running` 状态的 leaf（通过 `GET /api/projects?status=running` 端点），若存在则继续轮询，否则停止
  - 新增 `GET /api/projects` query 参数 `status` 支持按 task_status 过滤（仅返回 running/paused 的项目，节省带宽）
- **详情页任务完成时通知首页**：
  - `pollProgress` 在 `task_status` 变为 `done` / `failed` / `cancelled` 时，写入 `localStorage.setItem('projectListDirty', Date.now())`
  - 首页 `pageshow` 事件 + `storage` 事件双触发刷新，确保从详情页返回时立即看到最新状态

### 改动 4：Modal 背景点击关闭（P0）

- 三个 modal 都支持点击外侧背景关闭：
  - `#bbox-modal`：点击 modal 自身（非 `#bbox-modal-content`）→ 调用 `closeBboxModal()`
  - `#compare-modal`：点击 modal 自身（非 `#compare-content`）→ 调用 `closeCompareModal()`
  - `#ocr-review-modal`：点击 modal 自身（非 `#ocr-review-content`）→ 调用 `closeOcrReview()`
- 实现方式：在 `DOMContentLoaded` 时为每个 modal 绑定 `click` 事件，回调内 `if (e.target === modal) closeXxx()`，内层 content 默认事件冒泡不影响（因为判断 `e.target` 是 modal 自身而非 content 内的子元素）
- 目录浏览器 modal（`#directory-browser-modal`）同样支持点击背景关闭
- 现有 ESC 关闭行为保留

## Impact

- **Affected specs**：
  - `enhance-web-workbench-standalone`（独立运行模式 + 目录浏览器，本 spec 扩展多根目录管理）
  - `optimize-web-workbench-ux`（Stepper + 阶段开关 + 刷新按钮，本 spec 修复 Stepper bug 与阶段开关持久化）
  - `v1.1-folder-and-pipeline-modularization`（stage_switches 持久化模型，本 spec 新增独立 PATCH 端点）
- **Affected code**：
  - 后端：
    - `config.py`：`AppConfig` 新增 `web_roots: list[str]` 字段 + 迁移逻辑
    - `web/schemas.py`：新增 `RootEntry` / `RootListResponse` / `RootCreateRequest` / `StageSwitchesUpdate` schema；`LeafInfo` / `TreeNode` 增加 `task_status` 字段
    - `web/routes/config.py`：新增 `GET /api/roots` / `POST /api/roots` / `DELETE /api/roots/{path}` / `POST /api/roots/{path}/activate` 端点
    - `web/routes/projects.py`：新增 `PATCH /api/projects/{leaf}/stage-switches` 端点；`list_projects` 支持 `status` query 过滤；`build_project_tree` 接收 `task_manager` 注入
    - `storage/project_store.py`：`build_project_tree` 签名增加 `task_manager` 可选参数；`save_stage_switches` 新函数
    - `web/app.py`：调整 root 切换时同步更新 `web_roots`
  - 前端：
    - `web/templates/index.html`：新增「根目录管理」modal 容器；首页 `change-root-btn-top` 触发改为打开管理 modal
    - `web/templates/project.html`：新增 `<button id="resume-btn">校正继续</button>`
    - `web/static/app.js`：
      - 修复 `updateStepper` 空状态 bug
      - 新增 `initRootsManager()` / `openRootsManager()` / `addRoot()` / `deleteRoot()` / `activateRoot()`
      - 新增 `calibrateAndResume()` + `ACTION_STATE.resumable`
      - 阶段开关 change 事件绑定 + debounce PATCH 持久化
      - ProjectTree 渲染时显示 `task_status` badge + 黄色背景
      - `pageshow` 事件 + 轻量轮询 + `storage` 事件触发 `reloadTree`
      - 4 个 modal 的背景点击关闭绑定
    - `web/static/style.css`：
      - 新增 `.roots-manager-modal` / `.roots-list` / `.root-item` / `.root-item-active` 样式
      - 新增 `.tree-node-running` / `.badge-running` / `.badge-paused` 样式
      - 新增 `#resume-btn` 样式（继承 `.primary-button`）
  - 文档：`README.md` 增加 v1.1.2 版本历史条目；`docs/web-workbench-guide.md` 补充根目录管理 / 校正继续 / Modal 背景点击关闭 操作说明
- **测试**：
  - `tests/test_config.py`：`web_roots` 字段读写 + 迁移逻辑
  - `tests/web/test_routes_config.py`：4 个 roots 端点测试
  - `tests/web/test_routes_projects.py`：stage-switches PATCH 端点 + status query 过滤
  - `tests/storage/test_build_project_tree.py`：task_status 注入测试
  - `tests/web/test_root_manager.py`（新增）：前端集成测试覆盖 modal 渲染 / 切换 / 删除 / 清缓存
  - `tests/web/test_app.py`：modal 背景点击关闭行为断言（通过 HTML class 结构）
- **覆盖率要求**：核心业务（多根目录管理 / stage-switches 持久化 / Stepper 修复）≥ 90%，整体 ≥ 80%

## ADDED Requirements

### Requirement: 多根目录管理

系统 SHALL 支持保存多个常用根目录，并允许用户在管理界面中切换或删除。

#### Scenario: 用户首次添加根目录

- **WHEN** 用户在首页引导卡片点击「选择漫画目录」，在目录浏览器中选定 `/path/to/manga_lib`
- **THEN** 后端把 `/path/to/manga_lib` 加入 `AppConfig.web_roots` 列表首位
- **AND** `AppConfig.web_root` 同步更新为该路径
- **AND** 前端首页渲染项目树

#### Scenario: 用户切换至已有根目录

- **WHEN** 用户在「根目录管理」modal 点击某个历史根目录的「切换」按钮
- **THEN** 后端把该路径移至 `web_roots` 首位并设为 active
- **AND** 前端刷新项目树与 root bar

#### Scenario: 用户删除根目录并清缓存

- **WHEN** 用户在「根目录管理」modal 点击「删除」并勾选「同时清缓存」
- **THEN** 后端从 `web_roots` 移除该路径
- **AND** 递归删除该 root 下所有 `.manga_translator/` 子目录（保留原图与 `output/`）
- **AND** 若删除的是 active root，自动切换到 `web_roots[0]` 或置空（无其他根时）

### Requirement: 流水线阶段开关持久化

系统 SHALL 在用户切换阶段开关时立即持久化到 `project.json`，重进详情页时回填至 UI。

#### Scenario: 用户切换开关后立即持久化

- **WHEN** 用户在项目详情页取消勾选「翻译」阶段开关
- **THEN** 前端 debounce 800ms 后调用 `PATCH /api/projects/{leaf}/stage-switches`
- **AND** 后端把新 `stage_switches` 写入 `project.json`
- **AND** 用户重进详情页时，「翻译」开关保持取消状态

### Requirement: 校正继续按钮

系统 SHALL 提供一个根据当前 stage 自动判断下一步动作的「校正继续」按钮。

#### Scenario: 在校对暂停态点击校正继续

- **WHEN** 项目 stage 为 `awaiting_review` 且用户点击「校正继续」
- **THEN** 前端调用 `POST /api/projects/{leaf}/resume`
- **AND** 后端触发嵌字阶段

#### Scenario: 在已提取态点击校正继续

- **WHEN** 项目 stage 为 `extracted` 且用户点击「校正继续」
- **THEN** 前端调用 `POST /api/projects/{leaf}/translate`
- **AND** 后端拒绝时（如配置缺失）前端 toast 显示错误

### Requirement: 项目列表实时运行状态

系统 SHALL 在项目列表树节点上显示「运行中」状态，并在状态变化时自动刷新。

#### Scenario: 任务运行中返回列表页

- **WHEN** 用户在详情页启动任务后点击浏览器「后退」返回列表页
- **THEN** `pageshow` 事件触发 `reloadTree('')`
- **AND** 树节点显示黄色背景 + `运行中` badge
- **AND** 首页启动 5 秒轮询直到无 running 任务

#### Scenario: 任务完成后列表自动刷新

- **WHEN** 详情页 `pollProgress` 检测到 `task_status` 变为 `done`
- **THEN** 前端写入 `localStorage.setItem('projectListDirty', Date.now())`
- **AND** 若用户已返回列表页，`storage` 事件触发 `reloadTree('')`
- **AND** 列表节点的 `运行中` badge 消失，stage badge 更新为 `embedded`

### Requirement: Modal 背景点击关闭

系统 SHALL 支持点击 modal 外侧背景关闭 4 个 modal（bbox / compare / ocr-review / directory-browser）。

#### Scenario: 点击 bbox modal 背景关闭

- **WHEN** 用户点击 `#bbox-modal` 自身（非 `#bbox-modal-content` 区域）
- **THEN** modal 关闭，canvas 状态重置
- **AND** 内层 content 点击不触发关闭（`e.target !== modal`）

## MODIFIED Requirements

### Requirement: Stepper 阶段指示器

Stepper SHALL 根据当前 stage 准确显示 4 步状态，未提取项目所有步骤显示 pending。

**修改点**：
- `updateStepper(stage, taskStatus)` 在 `activeStep === null` 时所有 step 显示 `pending`
- 新增 `stepMap` 中 `''` / `untouched` / unknown stage 映射为 `null`

### Requirement: TaskManager 状态查询

TaskManager SHALL 暴露批量状态查询接口，供项目列表树渲染运行中状态。

**修改点**：
- 新增 `get_running_leaves() -> list[Path]` 方法返回所有 `status == 'running'` 的 leaf
- `build_project_tree` 接收 `task_manager` 可选参数，调用 `get_running_leaves` 填充 `leaf_info.task_status`

### Requirement: 项目列表 API

`GET /api/projects` SHALL 支持 `status` query 参数过滤。

**修改点**：
- 新增 `status: str | None = None` query 参数，可选值 `running` / `paused` / `idle` / `done` / `failed` / `cancelled`
- 过滤基于 `task_manager.get_status(leaf).status` 而非 `project.stage`
- 未传 `status` 时返回全部项目（保持向后兼容）

## REMOVED Requirements

无移除项。
