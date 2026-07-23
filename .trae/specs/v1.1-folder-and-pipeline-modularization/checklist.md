# V1.1 Spec Checklist

## 文件夹管理

- [x] 首页目录树正确展示原始文件夹层级（含嵌套父节点）
- [x] 父节点折叠/展开状态持久化到 `localStorage`
- [x] 叶子节点显示 `NP` 页数（已提取从 project.json 读，未提取实时扫描）
- [x] 父节点勾选传染所有子叶子节点
- [x] 父节点半选状态（`indeterminate`）正确显示
- [x] Shift 范围多选工作正常
- [x] 检索框模糊匹配过滤目录树
- [x] 清空检索恢复完整树
- [x] 空目录（无图片子叶子）不显示
- [x] 检索时匹配节点自动展开

## 批量处理

- [x] 批量工具栏在选中 ≥1 项时显示
- [x] 批量启动提取/翻译/嵌字/导出按 `max_workers` 排队执行
- [x] 批量进度总览显示「N/M 完成」
- [x] 单个任务失败不阻塞其他
- [x] 失败任务在总览中标红显示
- [x] 批量进度可通过 `batch_id` 轮询

## 流程模块化

- [x] 项目详情页显示 4 个阶段开关（extract/translate/embed/export）
- [x] 项目详情页显示 4 个「暂停校对」开关
- [x] 关闭某阶段开关后流水线跳过该阶段
- [x] 4 个「暂停校对」开关独立工作
- [x] 关闭所有「暂停校对」开关后流水线一路跑到导出
- [x] `checkpoints` 数组向后兼容（自动转为 `pause_after`）
- [x] 阶段开关状态持久化到 project.json

## 提取阶段重做

- [x] bbox 编辑器中「重新提取此图」按钮工作
- [x] 块表顶部「重新提取所有」按钮工作
- [x] 单张重提取不影响其他图的提取结果
- [x] 重提取后块表与 bbox 预览同步刷新
- [x] 重提取后该图旧 blocks 被新 blocks 替换

## 嵌字阶段块级调整

- [x] 嵌字预览支持拖拽译文到新位置
- [x] 嵌字预览支持为单块选择字体
- [x] 调整保存到 `block.embed_bbox` 与 `block.font_path`
- [x] 字体形变功能本期不提供（UI 隐藏或标注未来版本）
- [x] 调整后调用 reembed 端点重新嵌字

## 导出设置

- [x] 默认导出目录为 `原名 (lkj机翻)` 与原叶子同级
- [x] 自定义前缀/后缀生效
- [x] 「使用原 output/ 子目录模式」开关保留 1.0 行为
- [x] 设置页提供前后缀配置字段
- [x] `export_dir()` 函数单元测试覆盖三种场景

## 快捷启动脚本

- [x] `start-manga-translator.bat` 启动并打开浏览器
- [x] `start-manga-translator.sh` 启动并打开浏览器
- [x] `start-open-webui.bat` 检测 open-webui 安装方式（docker/pip/uv）
- [x] `start-open-webui.sh` 检测 open-webui 安装方式
- [x] open-webui 未安装时输出安装提示并退出
- [x] 双平台脚本权限正确（POSIX 可执行）

## API 兼容性

- [x] `GET /api/projects` 同时返回 `tree` 与 `projects` 字段
- [x] `GET /api/projects?q=xxx` 检索过滤生效
- [x] `StartRequest.checkpoints` 标记 deprecated 但仍工作
- [x] 新增 `stage_switches` 与 `pause_after` 字段生效
- [x] `POST /api/projects/batch/start` 返回 batch_id
- [x] `GET /api/projects/batch/{batch_id}/progress` 返回 BatchStatus
- [x] `POST /api/projects/{leaf}/reextract` 支持单张与全部两种模式
- [x] `POST /api/projects/{leaf}/blocks/{id}/reembed` 接受 font_path 与 embed_bbox
- [x] `GET/PUT /api/config/export` 读写导出配置

## 数据模型

- [x] `TreeNode` schema 定义（name/path/children/leaf_info）
- [x] `StageSwitch` schema 定义（enabled/pause_after）
- [x] `ExportConfig` schema 定义（prefix/suffix/use_legacy_output_dir）
- [x] `BatchStartRequest` schema 定义（leaf_paths/stage_switches/pause_after）
- [x] `TextBlock` 新增 `embed_bbox` 与 `font_path` 可选字段
- [x] `Project` 新增 `stage_switches` 字段持久化

## 文档

- [x] `docs/web-workbench-guide.md` 新增第 9 章「1.1 版本新功能」
- [x] `README.md` 1.1 版本说明更新
- [x] 旧第 8 章「常见问题排查」编号不变

## 测试覆盖

- [x] 后端单测覆盖率 ≥ 90%（核心模块：runner/embed/projects/blocks/tasks/extract）
- [x] API 路由测试覆盖所有新端点
- [x] 前端 E2E 测试覆盖目录树/多选/检索/阶段开关
- [x] 端到端集成测试覆盖批量处理与跳过翻译场景
- [x] `build_project_tree()` 单元测试覆盖嵌套与空目录过滤
- [x] `export_dir()` 单元测试覆盖三种命名场景
- [x] `reextract_image()` 单元测试覆盖单张重提取
- [x] `BatchTaskManager` 单元测试覆盖并发与失败隔离

## 性能与体验

- [ ] 目录树在 500 个叶子节点下首屏渲染 < 1s（需手动验证，见 tasks.md Task 35）
- [x] 检索框 debounce 300ms，避免频繁请求
- [x] 批量进度总览每 2s 轮询一次
- [x] 阶段开关切换有视觉反馈（防抖动）
