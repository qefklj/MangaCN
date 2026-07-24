# Tasks

- [x] Task 1: 修复 calibrateAndResume 缺失 setInterval 导致翻译暂停不刷新
  - [x] SubTask 1.1: 修改 polling.js 的 calibrateAndResume，恢复后确保 pollTimer 已启动（参照 approveReview 第 471-475 行模式）
  - [x] SubTask 1.2: 验证：从已暂停项目点校正继续→翻译暂停后页面刷新

- [x] Task 2: 修复所有暂停无叮咚声（响铃条件过严）
  - [x] SubTask 2.1: 修改 polling.js 第 346 行条件 `state.lastPollTaskStatus === 'running'` → `state.lastPollTaskStatus !== 'paused'`
  - [x] SubTask 2.2: 验证：首次轮询即暂停时也响铃

- [x] Task 3: 合并嵌字和导出为单一阶段（前端 UI + 逻辑）
  - [x] SubTask 3.1: 修改 project.html，删除"嵌字后暂停校对"checkbox，合并 embed+export 两行为"嵌字并导出"
  - [x] SubTask 3.2: 修改 index.html，批量阶段 4 checkbox 合并为 3（提取/翻译/嵌字并导出）
  - [x] SubTask 3.3: 修改 utils.js，PROJECT_STAGES 和 BATCH_STAGES 从 ['extract','translate','embed','export'] 改为 ['extract','translate','embed']
  - [x] SubTask 3.4: 修改 settings.js，阶段开关构建/持久化逻辑适配 3 阶段，旧 localStorage 数据迁移（embed+export 合并为 embed）
  - [x] SubTask 3.5: 修改 project-tree.js，批量阶段开关适配 3 阶段，旧 localStorage 数据迁移

- [x] Task 4: 修复 Web 嵌字 only_reviewed=True 导致无 reviewed 块
  - [x] SubTask 4.1: 修改 task_manager.py 第 388 行 only_reviewed=True → False
  - [x] SubTask 4.2: 验证：翻译后未校对直接嵌字能正常嵌字所有 translated 块

- [x] Task 5: 更新 README.md 追加 V1.17.5 版本记录

- [x] Task 6: 全量回归测试

# Task Dependencies
- Task 1 和 Task 2 修改同一文件 polling.js，应顺序执行避免冲突
- Task 3 的前端改动独立于 Task 1/2，可并行
- Task 4 独立于前端改动，可并行
- Task 5 和 Task 6 依赖所有前序任务完成
