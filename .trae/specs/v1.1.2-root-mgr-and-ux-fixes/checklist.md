# v1.1.2 根目录管理与 UX 修复 Checklist

## 改动 1：多根目录管理

- [x] `AppConfig.web_roots: list[str]` 字段已添加且默认空列表
- [x] 旧配置加载时若 `web_roots` 为空且 `web_root` 非空，自动迁移 `web_root` 到 `web_roots` 首位
- [x] `GET /api/roots` 返回 `RootListResponse`，含每项的 leaf_count
- [x] `POST /api/roots` 添加新根目录并去重，同步更新 `web_root` 与 `app.state.root`
- [x] `DELETE /api/roots/{path}?clear_cache=true` 递归删除该 root 下所有 `.manga_translator/` 子目录
- [x] `POST /api/roots/{path}/activate` 切换 active 根目录，更新 `web_root` 与 `app.state.root`
- [x] 前端「根目录管理」modal 渲染 roots 列表，当前 active 项高亮
- [x] 首页 `#change-root-btn-top` 点击打开 modal 而非直接打开目录浏览器
- [x] 删除按钮含「同时清缓存」复选框，默认勾选（已改为内嵌 `#delete-root-modal` 含复选框默认 checked + 确认/取消按钮）
- [x] 切换 / 删除 / 添加成功后 modal 列表与首页树自动刷新

## 改动 2：Stepper 修复 + 阶段开关持久化 + 校正继续

- [x] `updateStepper` 在 `activeStep === null` 时所有 step 显示 `pending` 类
- [x] `stepMap` 中 `''` / `'untouched'` / unknown stage 显式映射为 `null`
- [x] 未提取项目（无 `project.json`）首次加载页面时 stepper 4 个步骤均灰色
- [x] `PATCH /api/projects/{leaf}/stage-switches` 端点存在且写入 `project.json`
- [x] 前端 `.stage-switch-row input[type=checkbox]` change 事件 debounce 800ms 调用 PATCH
- [x] 任务运行中所有 switch input 禁用
- [x] 重进详情页时开关状态从 `project.json` 的 `stage_switches` 准确回填
- [x] `#resume-btn` 按钮存在于 `project.html` action-area
- [x] `calibrateAndResume()` 根据 stage 自动调用对应端点（resume / translate / embed）
- [x] `ACTION_STATE.resumable` 状态显示 resume-btn 并隐藏 start-btn（已修正为 `start.hidden = true`）
- [x] `pollProgress` 在 `task_status === 'paused'` 时切换到 `resumable` 状态

## 改动 3：项目列表实时状态 + 自动刷新

- [x] `LeafInfo.task_status: str` 字段已添加
- [x] `build_project_tree(task_manager=...)` 在 leaf_info 中填充 task_status
- [x] `TaskManager.get_running_leaves() -> list[Path]` 方法已实现
- [x] `GET /api/projects?status=running` 仅返回运行中项目
- [x] 前端 `renderNode` 在 `task_status === 'running'` 时添加 `tree-node-running` 类与 `运行中` badge
- [x] 前端 `renderNode` 在 `task_status === 'paused'` 时显示 `已暂停` badge
- [x] `.tree-node-running` 黄色背景 + 左侧黄色竖条样式已添加
- [x] `.badge-running` / `.badge-paused` 样式已添加
- [x] 首页 `pageshow` 事件触发 `reloadTree('')`
- [x] 首页 `storage` 事件监听 `projectListDirty` key 触发 `reloadTree('')`
- [x] 详情页 `pollProgress` 在任务终态时写入 `localStorage.setItem('projectListDirty', Date.now())`
- [x] 首页轻量轮询 `homePagePollTimer` 每 5 秒检查 running 任务，无运行时停止
- [x] `document.hidden` 时暂停轮询，可见时恢复

## 改动 4：Modal 背景点击关闭

- [x] `bindModalBackdropClick(modalId, closeFn)` 通用函数已实现
- [x] `#bbox-modal` 点击背景调用 `closeBboxModal()`
- [x] `#compare-modal` 点击背景调用 `closeCompareModal()`
- [x] `#ocr-review-modal` 点击背景调用 `closeOcrReview()`
- [x] `#directory-browser-modal` 点击背景调用 `closeDirectoryBrowser()`
- [x] `#roots-manager-modal` 点击背景调用 `closeRootsManager()`
- [x] 内层 content 点击不触发关闭（`e.target !== modal`）
- [x] 现有 ESC 关闭行为保留

## 改动 5：文档与测试

- [x] `README.md` 新增 v1.1.2 版本历史条目，覆盖 4 个改动（已在版本历史顶部新增 `[1.1.2] - 2026-07-21` 整合条目）
- [x] `docs/web-workbench-guide.md` 新增 3 个章节：根目录管理 / 校正继续 / Modal 背景关闭
- [x] `pytest tests/ -v` 全量通过
- [x] 整体覆盖率 ≥ 80%
- [x] 核心改动（多根目录 / stage-switches 持久化 / Stepper 修复）覆盖率 ≥ 90%（`storage/project_store.py` 已达 100%；其他核心文件 `config.py` 91% / `web/routes/config.py` 98% / `web/routes/projects.py` 91% / `web/schemas.py` 100% 均达标）
- [ ] 人工验收：完整流程跑通（启动 → 返回列表 → 重进详情 → 校正继续 → 切换根 → 删除根） **待用户在浏览器内启动 `manga-translator web` 实际跑通完整链路后勾选**
