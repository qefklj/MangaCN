# Tasks

- [x] Task 1: 阶段开关改为 localStorage 全局持久化（7 个勾选状态）
  - [x] 移除 `sessionStageSwitches` 对象
  - [x] 新增 `loadStageSwitches()` 从 localStorage 读取 7 个状态（4 enabled + 3 pause_after），`saveStageSwitches()` 写入
  - [x] `initStageSwitchesPanel()` 改为从 localStorage 恢复 UI 状态（无 localStorage 时用 HTML 默认值）
  - [x] `buildStageSwitchesFromUI()` 改为从 localStorage 读取（不再写 sessionStageSwitches）
  - [x] `bindStageSwitchesChange()` 改为 change 时写入 localStorage
  - [x] `startPipeline()` 从 localStorage 读取阶段开关状态

- [x] Task 2: 批量操作勾选状态持久化
  - [x] 新增 `loadBatchStageSwitches()` / `saveBatchStageSwitches()` 函数
  - [x] 页面加载时从 localStorage 恢复 4 个 `.batch-stage-checkbox` 的 checked 状态
  - [x] checkbox change 事件时写入 localStorage

- [x] Task 3: 项目详情页初始化恢复按钮状态
  - [x] `refreshProject()` 中 `updateStepper(data.stage, 'idle')` 改为 `updateStepper(data.stage, data.task_status)`
  - [x] 根据 `data.task_status` 调用 `setActionState`（paused → resumable, running → running 并启动轮询）
  - [x] 确保 `resume-btn` 在重进暂停项目时正确显示

- [x] Task 4: 状态徽章中文显示
  - [x] `refreshProject()` 第 374 行：`badge.textContent = STAGE_LABELS[data.stage] || data.stage || '未处理'`
  - [x] `pollProgress()` 第 566 行：同样通过 `STAGE_LABELS` 映射

- [x] Task 5: 嵌字结束后页面刷新修复
  - [x] 确认 `done` 状态下 `refreshProject()` 被正确调用
  - [x] `refreshProject()` 中根据 `data.task_status` 调用 `setActionState` 设置按钮
  - [x] 验证块表、状态徽章、按钮全部刷新

- [x] Task 6: 全量测试 + README 更新
  - [x] 运行 `py -m pytest -q --tb=line`（611 passed, exit 0）
  - [x] 更新 README.md 版本历史
