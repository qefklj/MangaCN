# Checklist

- [x] calibrateAndResume 恢复流水线后启动了 state.pollTimer（setInterval）
- [x] pollProgress paused 分支在 lastPollTaskStatus !== 'paused' 时调用 playPauseBeep（覆盖 null→paused）
- [x] project.html 阶段开关从 4 行合并为 3 行（提取/翻译/嵌字并导出），无"嵌字后暂停校对"checkbox
- [x] index.html 批量阶段从 4 个 checkbox 合并为 3 个
- [x] utils.js 的 PROJECT_STAGES 和 BATCH_STAGES 均为 ['extract', 'translate', 'embed']
- [x] settings.js 阶段开关构建/持久化逻辑适配 3 阶段
- [x] settings.js 旧 localStorage 数据（含 embed+export 两个 key）能正确迁移合并
- [x] project-tree.js 批量阶段开关适配 3 阶段
- [x] project-tree.js 旧 localStorage 数据能正确迁移合并
- [x] task_manager.py _run_embed 的 only_reviewed 参数为 False
- [x] 翻译后未校对直接嵌字能正常嵌字所有 STATUS_TRANSLATED 块
- [x] 翻译暂停后页面能自动刷新显示译文
- [x] 所有暂停场景（extract/translate）都发出叮咚声
- [x] README.md 追加 V1.17.5 版本记录
- [x] 全量回归测试通过（665+ 测试）
