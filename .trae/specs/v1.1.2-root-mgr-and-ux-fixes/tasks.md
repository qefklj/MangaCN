# Tasks

## 改动 1：多根目录管理（P0）

- [x] Task 1: AppConfig 增加 web_roots 字段与迁移逻辑
  - [x] SubTask 1.1: `manga_translator/config.py` 的 `AppConfig` 新增 `web_roots: list[str] = field(default_factory=list)` 字段
  - [x] SubTask 1.2: `load_config` 加载后若 `web_roots` 为空但 `web_root` 非空，自动把 `web_root` 加入 `web_roots` 首位（透明迁移）
  - [x] SubTask 1.3: `AppConfig.to_dict` / `_dict_to_config` 兼容 list 类型序列化（TOML 原生支持 array of string）
  - [x] SubTask 1.4: 补充 `tests/test_config.py` 4 个测试：web_roots 读写 / 旧配置迁移 / 空值兜底 / 去重

- [x] Task 2: 后端 roots CRUD 端点
  - [x] SubTask 2.1: `web/schemas.py` 新增 `RootEntry`（path/configured/last_used/leaf_count）、`RootListResponse`（roots/active）、`RootCreateRequest`（path）
  - [x] SubTask 2.2: `web/routes/config.py` 新增 `GET /api/roots` 返回 `RootListResponse`，遍历 `web_roots` 计算 `leaf_count`（用 `discover_leaf_folders`）
  - [x] SubTask 2.3: 新增 `POST /api/roots` 接收 `RootCreateRequest`，去重后加入 `web_roots` 首位，同步更新 `web_root`，持久化
  - [x] SubTask 2.4: 新增 `DELETE /api/roots/{path:path}` 接收 query `clear_cache: bool = False`，从 `web_roots` 移除；`clear_cache=True` 时递归删除该 root 下所有 `.manga_translator/` 子目录
  - [x] SubTask 2.5: 新增 `POST /api/roots/{path:path}/activate` 把路径移至 `web_roots` 首位并设为 `web_root`，更新 `app.state.root`
  - [x] SubTask 2.6: 补充 `tests/web/test_routes_config.py` 8 个测试：列表空 / 列表含 3 项 / 添加去重 / 添加不存在路径返回 400 / 删除 / 删除并清缓存 / 激活 / 激活不存在路径返回 404

- [x] Task 3: 前端「根目录管理」modal
  - [x] SubTask 3.1: `web/templates/index.html` 新增 `<div id="roots-manager-modal" class="modal-overlay" hidden>` 容器与列表 / 添加 / 关闭按钮结构
  - [x] SubTask 3.2: `web/static/style.css` 新增 `.roots-manager-modal` / `.roots-list` / `.root-item` / `.root-item-active` / `.root-item-actions` 样式
  - [x] SubTask 3.3: `web/static/app.js` 新增 `openRootsManager()` / `closeRootsManager()` / `loadRoots()` / `addRootFromBrowser()` / `deleteRoot(path, clearCache)` / `activateRoot(path)` 函数
  - [x] SubTask 3.4: `#change-root-btn-top` 事件改为 `openRootsManager`（保留目录浏览器作为「添加新根目录」子入口）
  - [x] SubTask 3.5: 删除按钮弹出确认 dialog 含「同时清缓存」复选框，默认勾选
  - [x] SubTask 3.6: 切换 / 删除 / 添加成功后调用 `loadRoots()` 刷新 modal 内列表 + `reloadTree('')` 刷新首页树
  - [x] SubTask 3.7: 补充 `tests/web/test_root_manager.py` 5 个 HTML 断言测试：modal 存在 / 列表渲染 / 添加按钮 / 删除按钮 / 当前激活项高亮

## 改动 2：Stepper 修复 + 阶段开关持久化 + 校正继续按钮（P0）

- [x] Task 4: 修复 Stepper 空状态 bug
  - [x] SubTask 4.1: `web/static/app.js` 的 `updateStepper(stage, taskStatus)` 在 `activeStep === null` 时，所有 step 添加 `pending` 类并直接 return（不进入 passed 标记逻辑）
  - [x] SubTask 4.2: `stepMap` 中显式映射 `''` / `'untouched'` / unknown stage 为 `null`
  - [x] SubTask 4.3: 在 `project.html` 模板的 stepper div 上加初始 `pending` 类，避免首次渲染闪烁
  - [x] SubTask 4.4: 补充 `tests/web/test_app.py` HTML 断言：未提取项目 stepper 4 个 step 均含 `pending` 类

- [x] Task 5: 阶段开关持久化端点
  - [x] SubTask 5.1: `web/schemas.py` 新增 `StageSwitchesUpdate`（stage_switches: dict[str, StageSwitch]）
  - [x] SubTask 5.2: `storage/project_store.py` 新增 `save_stage_switches(leaf: Path, stage_switches: dict) -> None`，仅更新 `project.json` 的 `stage_switches` 字段（其他字段不动）
  - [x] SubTask 5.3: `web/routes/projects.py` 新增 `PATCH /api/projects/{leaf}/stage-switches` 端点，接收 `StageSwitchesUpdate`，调用 `save_stage_switches` 持久化
  - [x] SubTask 5.4: 补充 `tests/web/test_routes_projects.py` 4 个测试：成功持久化 / 404 项目不存在 / 409 任务运行中 / 字段校验失败返回 422

- [x] Task 6: 阶段开关 change 事件绑定
  - [x] SubTask 6.1: `web/static/app.js` 的 `initStageSwitchesPanel` 完成回填后，遍历 `.stage-switch-row input[type=checkbox]` 绑定 `change` 事件
  - [x] SubTask 6.2: `change` 事件内 debounce 800ms 后调用 `PATCH /api/projects/{leaf}/stage-switches`，body 为 `buildStageSwitchesFromUI()` 结果
  - [x] SubTask 6.3: 保存成功 toast 显示 `阶段开关已保存`；失败 toast 显示 `保存失败: <error>`
  - [x] SubTask 6.4: 任务运行中（`pollTimer` 非 null）禁用所有 switch input，避免与流水线竞争

- [x] Task 7: 校正继续按钮
  - [x] SubTask 7.1: `web/templates/project.html` action-area 新增 `<button id="resume-btn" class="primary-button" data-leaf="{{ leaf }}" hidden>校正继续</button>`
  - [x] SubTask 7.2: `web/static/style.css` 新增 `#resume-btn` 样式（继承 `.primary-button` 颜色，与 `#start-btn` 区分用绿色 `#16a34a`）
  - [x] SubTask 7.3: `web/static/app.js` 新增 `calibrateAndResume()` 函数：先 `GET /api/projects/{leaf}` 读取真实 stage，按 stage 调用对应端点（resume / translate / embed），完成后 `refreshProject()` + 重新启动 `pollProgress()`
  - [x] SubTask 7.4: `ACTION_STATE` 新增 `resumable` 状态：显示 `resume-btn`（其它按钮 hidden），用于 `awaiting_*_review` / `extracted` / `translated` 等
  - [x] SubTask 7.5: `pollProgress` 在 `task_status === 'paused'` 时调用 `setActionState('resumable')`
  - [x] SubTask 7.6: `DOMContentLoaded` 绑定 `#resume-btn` click 事件 → `calibrateAndResume()`
  - [x] SubTask 7.7: 补充 `tests/web/test_routes_projects.py` 3 个测试：`calibrateAndResume` 在不同 stage 下调用对应端点（用 mock fetch 验证）

## 改动 3：项目列表实时状态显示 + 自动刷新（P0）

- [x] Task 8: 后端 task_status 注入到 leaf_info
  - [x] SubTask 8.1: `web/schemas.py` 的 `LeafInfo` 新增 `task_status: str = "idle"` 字段
  - [x] SubTask 8.2: `storage/project_store.py` 的 `build_project_tree` 签名增加 `task_manager: TaskManager | None = None` 可选参数，遍历叶子时若 `task_manager` 非 None 则调用 `get_status(leaf).status` 填充 `task_status`
  - [x] SubTask 8.3: `web/routes/projects.py` 的 `list_projects` 把 `task_manager`（通过 `Depends(get_task_manager)`）传入 `build_project_tree`
  - [x] SubTask 8.4: `web/routes/pages.py` 的 `index` 路由同样注入 `task_manager` 给 `build_project_tree`（首页 HTML 也需要显示运行中 badge）
  - [x] SubTask 8.5: `web/tasks.py` 的 `TaskManager` 新增 `get_running_leaves() -> list[Path]` 方法返回所有 `status == 'running'` 的 leaf
  - [x] SubTask 8.6: `list_projects` 支持 `status: str | None = None` query 参数，按 `task_manager.get_status(leaf).status` 过滤（仅当传 status 时过滤）
  - [x] SubTask 8.7: 补充 `tests/storage/test_build_project_tree.py` 3 个测试：task_manager 为 None / 注入后 running leaf 显示正确 / status query 过滤

- [x] Task 9: 前端 ProjectTree 渲染运行中状态
  - [x] SubTask 9.1: `web/static/app.js` 的 `renderNode` 在 `isLeaf` 分支检查 `info.task_status`，若为 `running` 给 `row` 添加 `tree-node-running` 类，追加 `<span class="badge badge-running">运行中</span>`
  - [x] SubTask 9.2: `web/static/app.js` 的 `renderNode` 在 `task_status === 'paused'` 时追加 `<span class="badge badge-paused">已暂停</span>`
  - [x] SubTask 9.3: `web/static/style.css` 新增 `.tree-node-running`（背景 `#fff8e1` + 左侧黄色竖条 `border-left: 3px solid #fbbf24`） / `.badge-running`（黄底深色字 `#92400e`） / `.badge-paused`（灰底）样式
  - [x] SubTask 9.4: `STAGE_LABELS` 字典补充 `running` / `paused` 标签（备用）

- [x] Task 10: 首页自动刷新机制
  - [x] SubTask 10.1: `web/static/app.js` 在 `initHomePageTree` 内绑定 `window.addEventListener('pageshow', (e) => { reloadTree(''); })` 覆盖 bfcache 与常规加载
  - [x] SubTask 10.2: `initHomePageTree` 内绑定 `window.addEventListener('storage', (e) => { if (e.key === 'projectListDirty') reloadTree(''); })`
  - [x] SubTask 10.3: `pollProgress` 在 `task_status` 转为 `done` / `failed` / `cancelled` 时调用 `localStorage.setItem('projectListDirty', Date.now())`
  - [x] SubTask 10.4: `initHomePageTree` 内启动轻量轮询 `homePagePollTimer`：每 5 秒调用 `GET /api/projects?status=running`，若 `total > 0` 则 `reloadTree('')` 继续轮询；否则停止轮询
  - [x] SubTask 10.5: 切换到其他页面（`document.hidden` 监听）时暂停轮询，可见时恢复
  - [x] SubTask 10.6: 补充 `tests/web/test_app.py` 2 个 HTML / JS 断言：首页含 `pageshow` 监听 / `homePagePollTimer` 变量声明

## 改动 4：Modal 背景点击关闭（P0）

- [x] Task 11: 4 个 modal 绑定背景点击关闭
  - [x] SubTask 11.1: `web/static/app.js` 新增 `bindModalBackdropClick(modalId, closeFn)` 通用函数，绑定 `modal.addEventListener('click', (e) => { if (e.target === modal) closeFn(); })`
  - [x] SubTask 11.2: `DOMContentLoaded` 内对 `#bbox-modal` / `#compare-modal` / `#ocr-review-modal` / `#directory-browser-modal` / `#roots-manager-modal` 分别绑定
  - [x] SubTask 11.3: 验证内层 content 点击不触发关闭（`e.target !== modal` 即跳过）
  - [x] SubTask 11.4: 现有 ESC 关闭行为保留不变
  - [x] SubTask 11.5: 补充 `tests/web/test_app.py` 1 个测试：modal 容器结构支持 backdrop click（HTML 结构断言 `class` 含 `modal-overlay`）

## 改动 5：文档与测试收尾

- [x] Task 12: 文档更新
  - [x] SubTask 12.1: `README.md` 新增 v1.1.2 版本历史条目，覆盖 4 个改动
  - [x] SubTask 12.2: `docs/web-workbench-guide.md` 新增章节：「根目录管理」/「校正继续按钮」/「点击外侧背景关闭 modal」操作说明
- [x] Task 13: 全量测试与回归
  - [x] SubTask 13.1: 运行 `pytest tests/ -v` 确保所有测试通过（527 passed）
  - [x] SubTask 13.2: 运行 `pytest tests/ --cov=manga_translator --cov-report=term-missing` 确认整体覆盖率 ≥ 80%（90.25%），核心改动 ≥ 90%（project_store.py 100%）
  - [ ] SubTask 13.3: 人工验收：用真实漫画目录跑一遍启动 → 返回列表 → 重进详情 → 校正继续 → 切换根目录 → 删除根目录 完整流程（待用户在浏览器内执行）

# Task Dependencies

- Task 1 → Task 2（web_roots 字段先有，roots 端点才能读写）
- Task 2 → Task 3（roots 端点就绪后前端 modal 才能调用）
- Task 4 可与 Task 1 / 5 / 7 并行（前端纯 JS bug 修复，无依赖）
- Task 5 → Task 6（PATCH 端点先有，前端 change 事件才能调用）
- Task 7 依赖 Task 5（resume-btn 需要 GET /api/projects/{leaf} 与现有 resume 端点，无新依赖，可与 Task 5 并行）
- Task 8 → Task 9（task_status 字段先注入 leaf_info，前端才能渲染）
- Task 9 → Task 10（前端渲染就绪后才有「需要刷新」的可见状态）
- Task 11 独立，可与任意任务并行
- Task 12 / 13 依赖所有前序任务
