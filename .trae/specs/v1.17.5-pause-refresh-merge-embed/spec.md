# V1.17.5 暂停刷新/叮咚声/合并嵌字导出/无reviewed块修复 Spec

## Why

V1.17.4 后用户反馈三个问题：
1. 翻译阶段暂停后页面不刷新，且所有暂停场景都无叮咚声
2. 嵌字后本应暂停校对但直接导出了，"嵌字后暂停校对"勾选项失去意义
3. 嵌字时报"无 reviewed 块，仅复制底图"，导致嵌字完全失败

## What Changes

### 修复 1：暂停后不刷新页面（根因：calibrateAndResume 缺失 setInterval）
- `polling.js` 的 `calibrateAndResume`（第 551-553 行）恢复流水线后只调用一次 `pollProgress()`，未设置 `state.pollTimer = setInterval(pollProgress, 2000)`
- 当页面在任务已暂停状态下打开时（pollTimer 为 null），用户点「校正继续」后前端停止轮询，后续翻译暂停无法被检测
- **修复**：参照 `approveReview`（第 471-475 行）和 `startPipeline`（第 307 行）的模式，在 `calibrateAndResume` 中恢复后确保 pollTimer 已启动

### 修复 2：所有暂停无叮咚声（根因：响铃条件过严）
- `polling.js` 第 346 行 `if (state.lastPollTaskStatus === 'running')` 条件过严
- 任务暂停快于首次轮询时，`lastPollTaskStatus` 为 `null`（非 `'running'`），跳过 `playPauseBeep()`
- **修复**：将条件改为 `state.lastPollTaskStatus !== 'paused'`，即从任何非 paused 状态（含 null）进入 paused 都响铃

### 修复 3：合并嵌字和导出选项（前端 UI 简化）
- 后端 `runner.py` 第 304-308 行 export 阶段是 placeholder，embed 已通过 `export_cfg` 直接输出到导出目录
- **修改**：
  - `project.html`：删除 `embed` 行的"嵌字后暂停校对"checkbox，合并 `embed` 和 `export` 两行为一个"嵌字并导出"
  - `index.html`：批量阶段 4 个 checkbox 合并为 3 个（提取/翻译/嵌字并导出）
  - `utils.js`：`PROJECT_STAGES` 和 `BATCH_STAGES` 从 4 项改为 3 项
  - `settings.js`：阶段开关构建/持久化逻辑适配 3 阶段
  - `project-tree.js`：批量阶段开关适配 3 阶段
  - `stage.py`：`KNOWN_STAGE_KEYS` 保留 `export` key 以向后兼容已存储的 project.json，但前端不再暴露独立 export 开关

### 修复 4：嵌字时无 reviewed 块（根因：Web 嵌字强制 only_reviewed=True）
- `task_manager.py` 第 388 行 Web 嵌字路径强制 `only_reviewed=True`
- 用户翻译后未校对任何块（块仍为 `STATUS_TRANSLATED`），导致 `blocks_to_render` 为空
- **修复**：Web 嵌字路径改为 `only_reviewed=False`，与完整流水线行为一致（嵌字所有 translated 块，已校对的块优先用 reviewed 译文）

## Impact

- Affected specs: `v1.16.4-stage-switches-and-status`（阶段开关从 4 项变 3 项）
- Affected code:
  - `manga_translator/web/static/modules/polling.js`（修复 1+2）
  - `manga_translator/web/static/modules/utils.js`（修复 3：PROJECT_STAGES/BATCH_STAGES）
  - `manga_translator/web/static/modules/settings.js`（修复 3：阶段开关逻辑）
  - `manga_translator/web/static/modules/project-tree.js`（修复 3：批量阶段开关）
  - `manga_translator/web/templates/project.html`（修复 3：UI 合并）
  - `manga_translator/web/templates/index.html`（修复 3：批量 UI 合并）
  - `manga_translator/web/task_manager.py`（修复 4：only_reviewed=False）
  - `README.md`（版本记录）

## ADDED Requirements

### Requirement: 校正继续后持续轮询
`calibrateAndResume` 恢复流水线后 SHALL 启动 `state.pollTimer = setInterval(pollProgress, 2000)`，确保后续阶段暂停能被检测。

#### Scenario: 翻译暂停后页面刷新
- **WHEN** 用户在已暂停项目上点击「校正继续」，翻译完成并暂停
- **THEN** 前端检测到 `running→paused` 跳变，调用 `refreshProject()` 刷新页面显示译文

### Requirement: 所有暂停场景发出叮咚声
`pollProgress` 的 paused 分支 SHALL 在 `state.lastPollTaskStatus !== 'paused'` 时调用 `playPauseBeep()`，覆盖 null→paused 和 running→paused 两种跳变。

#### Scenario: 首次轮询即暂停时响铃
- **WHEN** 任务暂停快于首次轮询，`lastPollTaskStatus` 为 null
- **THEN** 仍发出叮咚声（null !== 'paused' 为 true）

### Requirement: 嵌字并导出合并为单一阶段
前端阶段开关 SHALL 从 4 项（extract/translate/embed/export）合并为 3 项（extract/translate/embed_and_export）。"嵌字后暂停校对"checkbox 删除。

#### Scenario: 用户配置阶段开关
- **WHEN** 用户在项目详情页查看阶段开关
- **THEN** 看到 3 个阶段：提取（含暂停选项）、翻译（含暂停选项）、嵌字并导出（无暂停选项）

### Requirement: Web 嵌字嵌字所有 translated 块
`task_manager._run_embed` SHALL 使用 `only_reviewed=False`，与完整流水线行为一致。

#### Scenario: 未校对直接嵌字
- **WHEN** 用户翻译后未校对任何块，直接点击「嵌字并导出」
- **THEN** 所有 `STATUS_TRANSLATED` 块被嵌字，不报"无 reviewed 块"

## MODIFIED Requirements

### Requirement: 阶段开关持久化
localStorage key `stageSwitches` 和 `batchStageSwitches` 的数据结构从 4 key 改为 3 key。旧数据中的 `embed` 和 `export` key 在加载时合并为 `embed`（取 enabled 的 OR 值）。

#### Scenario: 旧 localStorage 数据迁移
- **WHEN** 加载 stageSwitches 时发现旧格式含 `embed` + `export` 两个 key
- **THEN** 合并为 `embed` key，enabled 取两者 OR，pause_after 删除（嵌字不再暂停）
