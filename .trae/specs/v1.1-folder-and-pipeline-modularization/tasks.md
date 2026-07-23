# Tasks

按依赖顺序组织为 6 个阶段。每个阶段内部任务尽量可并行。

## Phase 1: 后端基础设施（schemas + 配置 + 存储）

- [ ] Task 1: 新增 schemas 与数据模型
  - [ ] SubTask 1.1: 在 `manga_translator/web/schemas.py` 新增 `TreeNode`（name/path/children/leaf_info）、`StageSwitch`（enabled/pause_after）、`ExportConfig`（prefix/suffix/use_legacy_output_dir）、`BatchStartRequest`（leaf_paths/stage_switches/pause_after）
  - [ ] SubTask 1.2: 在 `manga_translator/models/text_block.py` 新增 `embed_bbox` 与 `font_path` 可选字段（用于块级嵌字调整）
  - [ ] SubTask 1.3: 在 `manga_translator/models/project.py` 新增 `stage_switches: dict[str, StageSwitch]` 字段持久化（项目级默认）
- [x] Task 2: 项目列表 API 改造为目录树结构
  - [x] SubTask 2.1: 在 `manga_translator/storage/project_store.py` 新增 `build_project_tree(root)` 函数，递归扫描目录构建 TreeNode 嵌套结构
  - [x] SubTask 2.2: 改造 `GET /api/projects` 端点，同时返回 `tree` 与 `projects`（保留兼容）
  - [x] SubTask 2.3: 新增 `q` 查询参数支持模糊检索（按文件夹名匹配）
- [x] Task 3: 全局配置增加导出命名字段
  - [x] SubTask 3.1: 在 `manga_translator/config.py` 的 `AppConfig` 增加 `export_prefix: str = ""`、`export_suffix: str = " (lkj机翻)"`、`use_legacy_output_dir: bool = False`
  - [x] SubTask 3.2: 配置 schema 同步更新到 `ConfigResponse` 与 `ConfigUpdate`
- [x] Task 4: 项目存储层新增导出目录命名函数
  - [x] SubTask 4.1: 在 `manga_translator/storage/project_store.py` 新增 `export_dir(leaf_path, cfg)` 函数，按命名规则生成导出路径
  - [x] SubTask 4.2: 保留 `output_dir()` 函数作为 legacy 模式实现

## Phase 2: 流程模块化（runner + extract + embed + 批量任务）

- [x] Task 5: runner.py 支持 stage_switches 与 pause_after 参数
  - [x] SubTask 5.1: 在 `run_full_pipeline` 增加 `stage_switches: dict[str, StageSwitch] | None` 与 `pause_after: dict[str, bool] | None` 参数
  - [x] SubTask 5.2: 根据 stage_switches 跳过对应阶段（如 `translate.enabled=False` 则跳过翻译，原文作为译文）
  - [x] SubTask 5.3: 根据 pause_after 决定阶段完成后是否暂停（取代当前 `extract_checkpoint`/`review_checkpoint`/`embed_checkpoint`，向后兼容）
  - [x] SubTask 5.4: 兼容旧 `checkpoints` 参数：自动转换为 `pause_after`
- [x] Task 6: extract.py 新增 reextract_image() 函数
  - [x] SubTask 6.1: 在 `manga_translator/pipeline/extract.py` 新增 `reextract_image(project, image_path, detector, ocr)` 函数
  - [x] SubTask 6.2: 函数逻辑：找到 image_record → 重新检测 → 重新 OCR → 替换该图的 blocks → save_project
  - [x] SubTask 6.3: 新增 `reextract_all_images(project, detector, ocr)` 批量重提取函数
- [x] Task 7: embed.py 扩展支持块级 font_path 与 embed_bbox
  - [x] SubTask 7.1: 在 `embed_block()` 函数增加 `block_font_path: str | None` 与 `block_embed_bbox: tuple | None` 参数
  - [x] SubTask 7.2: 嵌字时优先使用 block 级参数，回退到全局 font_path 与 block.bbox
  - [x] SubTask 7.3: 同步修改 `_embed_image()` 内部逻辑
- [x] Task 8: BatchTaskManager 批量任务队列
  - [x] SubTask 8.1: 在 `manga_translator/web/tasks.py` 新增 `BatchTaskManager` 类，包装 `TaskManager`
  - [x] SubTask 8.2: 支持批量提交多个 leaf 任务，按 `max_workers` 排队执行
  - [x] SubTask 8.3: 维护 `BatchStatus`（total/done/failed/running），供批量进度总览查询
  - [x] SubTask 8.4: 单个任务失败不阻塞队列中其他任务

## Phase 3: API 端点（批量/检索/重提取/导出配置/块级嵌字扩展）

- [x] Task 9: 新增 `POST /api/projects/batch/start` 批量启动端点
  - [x] SubTask 9.1: 接受 `BatchStartRequest` 请求体（leaf_paths + stage_switches + pause_after）
  - [x] SubTask 9.2: 调用 BatchTaskManager 排队执行
  - [x] SubTask 9.3: 返回 `batch_id` 供前端轮询批量进度
- [x] Task 10: 新增 `GET /api/projects/batch/{batch_id}/progress` 批量进度端点
  - [x] SubTask 10.1: 返回 BatchStatus（total/done/failed/running + 各 leaf 的子状态）
- [ ] Task 11: 检索功能复用列表 API
  - [ ] SubTask 11.1: `GET /api/projects?q=xxx` 已在 Task 2.3 实现
  - [ ] SubTask 11.2: 前端检索框对接该参数
- [x] Task 12: 新增 `POST /api/projects/{leaf}/reextract` 单张/全部重提取端点
  - [x] SubTask 12.1: 接受 `{"image_path": "page_001.jpg"}` 单张重提取
  - [x] SubTask 12.2: 接受 `{"all": true}` 全部重提取
  - [x] SubTask 12.3: 调用 `reextract_image()` 或 `reextract_all_images()`
- [x] Task 13: 扩展 `POST /api/projects/{leaf}/blocks/{id}/reembed` 端点
  - [x] SubTask 13.1: 请求体增加 `font_path` 与 `embed_bbox` 可选字段
  - [x] SubTask 13.2: 调用 `embed_block()` 时透传块级参数
- [x] Task 14: 新增 `GET / PUT /api/config/export` 导出配置读写端点
  - [x] SubTask 14.1: GET 返回当前 export_prefix / export_suffix / use_legacy_output_dir
  - [x] SubTask 14.2: PUT 更新配置并持久化到 `~/.manga_translator/config.toml`
- [x] Task 15: 项目详情页 `GET /api/projects/{leaf}` 增加 `stage_switches` 字段返回

## Phase 4: 前端 UI（目录树 + 多选 + 检索 + 阶段开关 + 嵌字调整 + 设置）

- [x] Task 16: 首页改为目录树组件
  - [x] SubTask 16.1: 在 `index.html` 增加 `<div class="project-tree">` 容器与顶部检索框
  - [x] SubTask 16.2: 在 `app.js` 新增 `ProjectTree` 类，递归渲染 TreeNode
  - [x] SubTask 16.3: 支持点击展开/折叠父节点，状态持久化到 `localStorage`
  - [x] SubTask 16.4: 叶子节点显示页数 `NP`（已提取从 project.json 读，未提取实时扫描）
  - [x] SubTask 16.5: 空目录（无图片子叶子）不显示
- [x] Task 17: 目录树多选交互
  - [x] SubTask 17.1: 每个节点前增加 checkbox
  - [x] SubTask 17.2: 父节点勾选传染所有子叶子节点
  - [x] SubTask 17.3: 部分子节点勾选时父节点显示 `indeterminate` 半选状态
  - [x] SubTask 17.4: Shift 范围多选（点击 A 后按住 Shift 点击 B）
- [x] Task 18: 检索框实时过滤
  - [x] SubTask 18.1: input 事件 debounce 300ms 触发检索
  - [x] SubTask 18.2: 调用 `GET /api/projects?q=xxx` 重新渲染树
  - [x] SubTask 18.3: 匹配节点自动展开，清空检索恢复完整树
- [x] Task 19: 批量工具栏与进度总览
  - [x] SubTask 19.1: 选中 ≥1 项时显示批量工具栏
  - [x] SubTask 19.2: 工具栏含「批量提取」「批量翻译」「批量嵌字」「批量导出」按钮
  - [x] SubTask 19.3: 点击按钮调用 `POST /api/projects/batch/start`
  - [x] SubTask 19.4: 顶部固定显示批量进度总览「N/M 完成」，失败项标红
- [x] Task 20: 项目详情页阶段开关面板
  - [x] SubTask 20.1: 在 `project.html` 增加 4 个阶段开关（extract/translate/embed/export）+ 4 个「暂停校对」开关
  - [x] SubTask 20.2: 启动流水线时把开关状态打包到 `stage_switches` 与 `pause_after` 请求体
  - [x] SubTask 20.3: 阶段开关状态持久化到 project.json（项目级默认）
- [x] Task 21: bbox 编辑器增加「重新提取此图」按钮
  - [x] SubTask 21.1: 在 BboxEditor modal 底部增加按钮
  - [x] SubTask 21.2: 点击调用 `POST /api/projects/{leaf}/reextract` with `image_path`
  - [x] SubTask 21.3: 成功后刷新该图的 blocks
- [x] Task 22: 块表顶部增加「重新提取所有」按钮
  - [x] SubTask 22.1: 在 `project.html` 块表上方增加按钮
  - [x] SubTask 22.2: 点击调用 `POST /api/projects/{leaf}/reextract` with `all=true`
  - [x] SubTask 22.3: 成功后 refreshProject()
- [x] Task 23: 嵌字预览块级调整
  - [x] SubTask 23.1: 在 CompareSlider 旁新增「嵌字调整」模式
  - [x] SubTask 23.2: 支持拖拽译文块到新位置，保存到 `block.embed_bbox`
  - [x] SubTask 23.3: 支持为单块选择字体（下拉框列出系统字体 + 已上传字体）
  - [x] SubTask 23.4: 字体形变功能隐藏（UI 标注「未来版本支持」）
  - [x] SubTask 23.5: 调整后调用 `POST /api/projects/{leaf}/blocks/{id}/reembed` 重新嵌字
- [x] Task 24: 设置页增加导出配置字段
  - [x] SubTask 24.1: 在 `settings.html` 增加「导出前缀」「导出后缀」「使用旧 output/ 子目录模式」三个字段
  - [x] SubTask 24.2: 保存时调用 `PUT /api/config/export`

## Phase 5: 快捷脚本与文档

- [x] Task 25: 创建 `scripts/start-manga-translator.bat`（Windows）
  - [x] SubTask 25.1: 检测 `manga-translator` 命令是否在 PATH
  - [x] SubTask 25.2: 启动 `manga-translator web` 后用 `start` 打开默认浏览器到 `http://localhost:8000/`
- [x] Task 26: 创建 `scripts/start-manga-translator.sh`（POSIX）
  - [x] SubTask 26.1: 检测 `manga-translator` 命令
  - [x] SubTask 26.2: 启动后用 `xdg-open`（Linux）或 `open`（macOS）打开浏览器
  - [x] SubTask 26.3: `chmod +x` 权限设置
- [x] Task 27: 创建 `scripts/start-open-webui.bat`（Windows）
  - [x] SubTask 27.1: 依次检测 `docker`、`pip show open-webui`、`uv tool list | grep open-webui`
  - [x] SubTask 27.2: 已安装则启动对应方式（docker run / open-webui serve）
  - [x] SubTask 27.3: 打开浏览器到 `http://localhost:8080/`
  - [x] SubTask 27.4: 未安装则输出安装提示并退出
- [x] Task 28: 创建 `scripts/start-open-webui.sh`（POSIX）
  - [x] SubTask 28.1: 同 Task 27 的检测与启动逻辑
  - [x] SubTask 28.2: `chmod +x` 权限设置
- [x] Task 29: 更新 `docs/web-workbench-guide.md` 增加 1.1 新功能章节
  - [x] SubTask 29.1: 新增第 9 章「1.1 版本新功能」（目录树/检索/批量/阶段开关/重提取/嵌字调整/导出命名/快捷脚本）
  - [x] SubTask 29.2: 旧第 8 章「常见问题排查」保留编号不变
- [x] Task 30: 更新 `README.md` 1.1 版本说明
  - [x] SubTask 30.1: 在版本历史中新增 1.1 条目，列出主要变更
  - [x] SubTask 30.2: 更新功能列表与截图（如有）

## Phase 6: 测试

- [x] Task 31: 后端单元测试
  - [x] SubTask 31.1: 测试 `build_project_tree()` 嵌套结构构建
  - [x] SubTask 31.2: 测试 `export_dir()` 命名规则（默认/自定义前后缀/legacy 模式）
  - [x] SubTask 31.3: 测试 `run_full_pipeline` stage_switches 跳过阶段
  - [x] SubTask 31.4: 测试 `run_full_pipeline` pause_after 各阶段暂停
  - [x] SubTask 31.5: 测试 `reextract_image()` 单张重提取
  - [x] SubTask 31.6: 测试 `BatchTaskManager` 并发与失败隔离
- [x] Task 32: API 路由测试
  - [x] SubTask 32.1: 测试 `GET /api/projects` 返回 tree + projects
  - [x] SubTask 32.2: 测试 `GET /api/projects?q=xxx` 检索过滤
  - [x] SubTask 32.3: 测试 `POST /api/projects/batch/start` 批量启动
  - [x] SubTask 32.4: 测试 `POST /api/projects/{leaf}/reextract` 单张/全部
  - [x] SubTask 32.5: 测试 `POST /api/projects/{leaf}/blocks/{id}/reembed` 扩展字段
  - [x] SubTask 32.6: 测试 `GET/PUT /api/config/export`
- [x] Task 33: 前端 E2E 测试
  - [x] SubTask 33.1: 目录树展开/折叠 + localStorage 持久化
  - [x] SubTask 33.2: 父节点勾选传染 + 半选状态
  - [x] SubTask 33.3: 检索框过滤 + 清空恢复
  - [x] SubTask 33.4: 阶段开关切换 + 启动流水线请求体含 stage_switches
  - [x] SubTask 33.5: bbox 编辑器「重新提取此图」按钮
  - [x] SubTask 33.6: 嵌字预览块位置拖拽 + 字体选择
- [x] Task 34: 端到端集成测试
  - [x] SubTask 34.1: 完整流程跳过翻译（extract → embed，使用原文作为译文）
  - [x] SubTask 34.2: 批量处理 3 个项目，1 个失败不阻塞其他
  - [x] SubTask 34.3: 自定义导出命名前后缀生效

## Phase 7: 手动验证（性能类 checkpoint）

- [ ] Task 35: 手动验证目录树在 500 个叶子节点下首屏渲染 < 1s
  - [ ] SubTask 35.1: 准备含 500+ 叶子文件夹的测试漫画库（每个叶子含 1-4 张图片）
  - [ ] SubTask 35.2: 启动 `manga-translator web --root <test_500_dir>`，访问 http://localhost:8000/
  - [ ] SubTask 35.3: 打开浏览器 DevTools → Performance 面板，录制首页加载，观察 FCP/LCP 是否 < 1s
  - [ ] SubTask 35.4: 如超标，排查 `ProjectTree.render()` 是否用 DocumentFragment 批量插入 DOM，`loadCollapsedStates()` 是否在 render 前完成
  - [ ] SubTask 35.5: 验证完成后手动勾选 checklist.md 中对应 checkpoint

**说明**：此 Task 为人工浏览器性能验证，无法在 CI 中自动化。代码层面已实现 debounce(300ms)、setInterval(2000ms) 轮询、CSS transition 视觉反馈等优化，预期 500 节点首屏渲染可在 1s 内完成（递归 TreeNode 渲染 + 事件委托）。如实际验证超标，可后续优化为虚拟滚动或懒加载子节点。

# Task Dependencies

- Task 2/3/4 依赖 Task 1（schemas）
- Task 5/6/7 依赖 Task 1（schemas）
- Task 8 依赖 Task 5（runner 改造）
- Task 9/10/12/13/14/15 依赖 Task 1-8 后端就绪
- Task 16-24 依赖 Task 1-15 后端 API 就绪
- Task 25-28（脚本）与 Task 1-24 无依赖，可并行
- Task 29-30（文档）依赖 Task 1-28 完成
- Task 31-34（测试）依赖所有功能 Task 完成
