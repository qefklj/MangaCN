# Checklist

- [x] Inline 导出：嵌字结果保存到原图同目录，文件名加 `_cn` 后缀
- [x] 移除 output/：`output_dir()` 函数已删除，`OUTPUT_DIRNAME` 已删除
- [x] 叶子检测：仅含 `output/` 或 `.manga_translator/` 的目录仍被识别为叶子项目
- [x] 叶子检测：含真实子目录（如 `ch1/`）的目录不被误判为叶子
- [x] 阶段开关：每次打开项目时全部默认启用
- [x] 阶段开关：同会话内切换后在内存中保留，重进页面恢复默认
- [x] 保存失败：PATCH `/api/projects/{leaf}/stage-switches` 对不存在的项目不再返回 404
- [x] 首页刷新按钮：点击后项目树重新加载
- [x] 返回首页：从项目详情页返回时项目树自动刷新
- [x] 全量测试通过：`py -m pytest -q --tb=line` 无失败
- [x] README.md 已更新版本历史