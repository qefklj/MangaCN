# Tasks — Web 工作台独立运行模式

> change-id: `enhance-web-workbench-standalone`
> 父 spec：`add-web-workbench-and-proofreading`（Phase 3 已完成）
> 顺序：先后端 API（Task 1+2 并行）→ 前端 UI（Task 3）→ 测试（Task 4）→ 文档（Task 5）→ 全量回归（Task 6）

---

## Task 1: 后端 - 文件系统浏览 API + 无 root 启动

> 依赖：无
> 可与 Task 2 并行

- [x] SubTask 1.1: 修改 [manga_translator/cli/main.py](file:///e:/work/漫画汉化工具/manga_translator/cli/main.py) 的 `web` 命令：
  - `root: Optional[Path] = typer.Option(None, "--root", help="项目根目录（可选，未提供时在浏览器内选择）")`
  - 函数体未提供 root 时从 `load_config().web_root` 恢复
  - 打印提示「请在浏览器内选择漫画目录」（root 仍为 None 时）
- [x] SubTask 1.2: 修改 [manga_translator/web/app.py](file:///e:/work/漫画汉化工具/manga_translator/web/app.py) 的 `create_app`：
  - 签名改为 `create_app(root: Path | None = None)`
  - root 为 None 时尝试从 `load_config().web_root` 恢复
  - `app.state.root` 允许 None
- [x] SubTask 1.3: 修改 [manga_translator/web/deps.py](file:///e:/work/漫画汉化工具/manga_translator/web/deps.py) 的 `get_root`：
  - root 为 None 时抛 `MangaTranslatorError("尚未选择漫画目录，请在首页点击「选择漫画目录」")`
- [x] SubTask 1.4: 修改 [manga_translator/config.py](file:///e:/work/漫画汉化工具/manga_translator/config.py) 的 `AppConfig`：
  - 新增字段 `web_root: str | None = None`
  - `to_dict()` / `from_dict()` / `__post_init__` 同步处理
- [x] SubTask 1.5: 创建 [manga_translator/web/routes/fs.py](file:///e:/work/漫画汉化工具/manga_translator/web/routes/fs.py)：
  - `GET /api/fs/list?path=<dir>`：列出目录子项，返回 `FsListResponse`（含 entries / current / parent）
  - `GET /api/fs/roots`：列出系统根（Windows 盘符 / POSIX `/`）
  - 路径处理：`Path(path).resolve()` 规范化；不存在返回 404；权限不足返回 403
  - 条目排序：目录在前 + 名称升序；隐藏文件（`.` 开头）默认不显示
- [x] SubTask 1.6: 在 [manga_translator/web/schemas.py](file:///e:/work/漫画汉化工具/manga_translator/web/schemas.py) 新增：
  - `FsEntry`：`name: str` / `path: str` / `is_dir: bool` / `is_accessible: bool`
  - `FsListResponse`：`entries: list[FsEntry]` / `current: str` / `parent: str | None`
  - `FsRootsResponse`：`roots: list[FsEntry]`
- [x] SubTask 1.7: 在 [manga_translator/web/app.py](file:///e:/work/漫画汉化工具/manga_translator/web/app.py) 的 `_register_routes` 注册 `fs_router`
- [x] SubTask 1.8: 修改 [manga_translator/web/routes/projects.py](file:///e:/work/漫画汉化工具/manga_translator/web/routes/projects.py) 的 `list_projects`：
  - root 为 None 时返回 `ProjectListResponse(projects=[], total=0, root_configured=False)`
  - 需要扩展 `ProjectListResponse` schema 新增 `root_configured: bool = True` 字段
- [x] SubTask 1.9: 修改 [manga_translator/web/routes/pages.py](file:///e:/work/漫画汉化工具/manga_translator/web/routes/pages.py) 的 `index`：
  - root 为 None 时渲染 `index.html` 的引导态分支（传入 `root_configured=False`）
  - root 已配置时维持原逻辑

## Task 2: 后端 - 配置管理 + root 切换 + Ollama/字体测试 API

> 依赖：Task 1.4（AppConfig.web_root 字段）
> 可与 Task 1 其他子任务并行

- [x] SubTask 2.1: 创建 [manga_translator/web/routes/config.py](file:///e:/work/漫画汉化工具/manga_translator/web/routes/config.py)：
  - `GET /api/root`：返回 `{"root": <path or null>, "configured": <bool>}`
  - `POST /api/root`：body=`{"path": <str>}`，校验目录存在 + 可读，更新 `app.state.root` + 持久化 `AppConfig.web_root`
  - `GET /api/config`：返回当前 AppConfig 关键字段（ollama_url / model / context_size / font_path / inpainter_name / inpainter_device / output_format / orientation_override）
  - `PATCH /api/config`：body=`ConfigUpdate`（所有字段 Optional），部分更新 AppConfig，持久化，返回完整配置
  - `POST /api/config/test-ollama`：body=`{"url": <str>}`，后端 `httpx.get(f"{url}/api/tags", timeout=5)`，返回 `{"ok": bool, "models": [...], "error": str | None}`
  - `POST /api/config/test-font`：body=`{"path": <str>}`，后端 `PIL.ImageFont.truetype(path, 16)`，返回 `{"ok": bool, "family": str | None, "error": str | None}`
- [x] SubTask 2.2: 在 [manga_translator/web/schemas.py](file:///e:/work/漫画汉化工具/manga_translator/web/schemas.py) 新增：
  - `RootUpdate`：`path: str`
  - `RootResponse`：`root: str | None` / `configured: bool`
  - `ConfigResponse` / `ConfigUpdate`：均含 `ollama_url / model / context_size / font_path / inpainter_name / inpainter_device / output_format / orientation_override`，Update 中所有字段 Optional
  - `OllamaTestRequest`：`url: str`
  - `OllamaTestResponse`：`ok: bool` / `models: list[str] = []` / `error: str | None = None`
  - `FontTestRequest`：`path: str`
  - `FontTestResponse`：`ok: bool` / `family: str | None = None` / `error: str | None = None`
- [x] SubTask 2.3: 在 [manga_translator/web/app.py](file:///e:/work/漫画汉化工具/manga_translator/web/app.py) 注册 `config_router`
- [x] SubTask 2.4: 配置字段映射：
  - `ollama_url` ↔ `AppConfig.ollama_url`
  - `model` ↔ `AppConfig.ollama_model`
  - `context_size` ↔ `AppConfig.context_size`
  - `font_path` ↔ `AppConfig.font_path`（若不存在则新增）
  - `inpainter_name` / `inpainter_device` / `output_format` / `orientation_override`：新增到 AppConfig 或仅在 web 层维护（决策：新增到 AppConfig 持久化）
- [x] SubTask 2.5: 修改 [manga_translator/config.py](file:///e:/work/漫画汉化工具/manga_translator/config.py) 视情况新增字段：
  - `font_path: str | None = None`
  - `inpainter_name: str = "white"`
  - `inpainter_device: str = "auto"`
  - `output_format: str = "keep"`
  - `orientation_override: str | None = None`
  - `to_dict()` / `from_dict()` 同步处理

## Task 3: 前端 - 目录浏览器 + 设置页 + 动态配置

> 依赖：Task 1 + Task 2 全部完成

- [x] SubTask 3.1: 修改 [manga_translator/web/templates/base.html](file:///e:/work/漫画汉化工具/manga_translator/web/templates/base.html)：
  - 导航栏新增「设置」链接（`href="/settings"`）
  - 导航栏新增「切换目录」按钮（`id="change-root-btn"`）
- [x] SubTask 3.2: 修改 [manga_translator/web/templates/index.html](file:///e:/work/漫画汉化工具/manga_translator/web/templates/index.html)：
  - `{% if not root_configured %}` 显示引导卡片（含「选择漫画目录」CTA 按钮）
  - `{% else %}` 显示项目列表 + 顶部「当前目录: {{ root }} [切换]」条
- [x] SubTask 3.3: 创建 [manga_translator/web/templates/_directory_browser.html](file:///e:/work/漫画汉化工具/manga_translator/web/templates/_directory_browser.html)：
  - modal 骨架：标题 + 当前路径面包屑 + 「返回上级」按钮 + 列表区 + 「选定此目录」按钮 + 「取消」按钮
  - 列表项模板：文件夹图标 + 名称 + 双击进入提示
- [x] SubTask 3.4: 在 [manga_translator/web/templates/base.html](file:///e:/work/漫画汉化工具/manga_translator/web/templates/base.html) 或 `index.html` 末尾 include `_directory_browser.html`
- [x] SubTask 3.5: 创建 [manga_translator/web/templates/settings.html](file:///e:/work/漫画汉化工具/manga_translator/web/templates/settings.html)：
  - 表单字段：Ollama URL + 「测试」按钮 / Model（select 或 input） / Context Size（number） / Font Path + 「测试」按钮 / Inpainter（select: white/lama_mpe/lama_large/manga） / Device（select: auto/cuda/cpu） / Output Format（select: keep/png/jpeg/webp） / Orientation（select: auto/vertical/horizontal）
  - 「保存」按钮 + 「重置」按钮
  - 测试结果区（显示 Ollama 模型列表 / 字体家族名）
- [x] SubTask 3.6: 修改 [manga_translator/web/static/style.css](file:///e:/work/漫画汉化工具/manga_translator/web/static/style.css)：
  - 新增 `#directory-browser-modal` 样式（类似 bbox-modal 但更宽，含列表区）
  - 新增 `.fs-list` 列表样式（每项含图标 + 名称 + hover 效果）
  - 新增 `.settings-form` 表单样式（label + input + 按钮组）
  - 新增 `.root-bar` 顶部当前目录条样式
  - 新增 `.guide-card` 引导卡片样式
- [x] SubTask 3.7: 修改 [manga_translator/web/static/app.js](file:///e:/work/漫画汉化工具/manga_translator/web/static/app.js)：
  - 移除 `DEFAULT_CONFIG` 硬编码常量
  - 新增 `loadConfig()`：fetch `GET /api/config` 返回 Promise<config>
  - 新增 `openDirectoryBrowser()`：显示 modal + 调用 `navigateFs(currentPath)`
  - 新增 `navigateFs(path)`：fetch `GET /api/fs/list?path=<path>` + 渲染列表
  - 新增 `selectRoot(path)`：fetch `POST /api/root` + 关闭 modal + 刷新首页
  - 新增 `loadSettings()`：fetch `GET /api/config` + 填充表单
  - 新增 `saveSettings()`：collect 表单字段 + fetch `PATCH /api/config` + toast
  - 新增 `testOllama()`：fetch `POST /api/config/test-ollama` + 渲染结果
  - 新增 `testFont()`：fetch `POST /api/config/test-font` + 渲染结果
  - 修改 `startPipeline()` / `approveReview()`：先 `await loadConfig()` 再作为请求体
  - DOMContentLoaded 内绑定 `#change-root-btn` / `#select-root-btn` / `#fs-list` 双击 / 设置页按钮
- [x] SubTask 3.8: 修改 [manga_translator/web/templates/project.html](file:///e:/work/漫画汉化工具/manga_translator/web/templates/project.html)：
  - 移除 `#pipeline-config` data 属性（若存在）
  - 启动按钮 `data-leaf` 保持，配置由 `loadConfig()` 动态获取
- [x] SubTask 3.9: 修改 [manga_translator/web/routes/pages.py](file:///e:/work/漫画汉化工具/manga_translator/web/routes/pages.py)：
  - 新增 `GET /settings` 路由渲染 `settings.html`
  - `index` 路由向模板传入 `root_configured` + `root`（当前路径字符串）

## Task 4: 测试

> 依赖：Task 1 + Task 2 + Task 3 完成

- [x] SubTask 4.1: 创建 [tests/web/test_routes_fs.py](file:///e:/work/漫画汉化工具/tests/web/test_routes_fs.py)，至少 4 个测试：
  - `test_list_directory_returns_entries`：tmp_path 创建子目录 + 文件，GET 返回正确 entries
  - `test_list_roots_returns_os_roots`：GET `/api/fs/roots` 返回非空列表
  - `test_list_nonexistent_returns_404`：GET 不存在路径返回 404
  - `test_list_path_normalization`：GET 含 `..` 的路径被规范化后正常列出
- [x] SubTask 4.2: 创建 [tests/web/test_routes_config.py](file:///e:/work/漫画汉化工具/tests/web/test_routes_config.py)，至少 6 个测试：
  - `test_get_config_returns_defaults`：GET 返回默认配置
  - `test_patch_config_partial_update`：PATCH `{"model": "x"}` 仅更新 model
  - `test_patch_config_unknown_field_ignored`：PATCH 未知字段不影响其他
  - `test_test_ollama_success`：mock httpx 返回 200 + 模型列表，响应 ok=true
  - `test_test_ollama_failure`：mock httpx 抛异常，响应 ok=false + error
  - `test_test_font_success`：tmp_path 创建真实 ttf（或 mock PIL），响应 ok=true
  - `test_test_font_failure`：mock PIL 抛异常，响应 ok=false
  - `test_post_root_updates_state`：POST 设置 root 后 GET 返回新值
  - `test_post_root_nonexistent_returns_400`：POST 不存在路径返回 400
- [x] SubTask 4.3: 创建 [tests/web/test_root_optional.py](file:///e:/work/漫画汉化工具/tests/web/test_root_optional.py)，至少 3 个测试：
  - `test_app_starts_without_root`：`create_app(None)` 不报错，`GET /` 返回 200 + 引导态
  - `test_list_projects_returns_unconfigured`：root=None 时 `GET /api/projects` 返回 `root_configured=false`
  - `test_progress_returns_400_when_unconfigured`：root=None 时 `GET /api/projects/foo/progress` 返回 400
  - `test_post_root_restores_functionality`：POST 设置 root 后 `GET /api/projects` 正常列出
- [x] SubTask 4.4: 修改 [tests/web/conftest.py](file:///e:/work/漫画汉化工具/tests/web/conftest.py)：
  - 新增 fixture `client_no_root`：`create_app(None)` 的 TestClient
  - 现有 `client` fixture 保持不变（仍传入 test_root）
- [x] SubTask 4.5: 修改 [tests/cli/test_main.py](file:///e:/work/漫画汉化工具/tests/cli/test_main.py)：
  - 新增 `test_web_command_accepts_no_root`：调用 `web` 命令不带 root 参数应正常构造（mock uvicorn.run）

## Task 5: 小白文档

> 依赖：Task 3 完成（功能完成后才能准确描述 UI）

- [x] SubTask 5.1: 创建 [docs/web-workbench-guide.md](file:///e:/work/漫画汉化工具/docs/web-workbench-guide.md) 含 7 个章节：
  - **环境准备**：Python 3.11+ 安装 / Ollama 安装与启动 / 下载推荐模型（qwen2.5:7b） / 中文字体下载（Noto Sans CJK SC）
  - **安装 manga-translator**：`pip install -e ".[web]"` 命令 + 验证 `manga-translator --version`
  - **启动 Web 工作台**：`manga-translator web` 命令 + 浏览器访问 `http://localhost:8000`
  - **选择漫画目录**：点击「选择漫画目录」→ 浏览文件系统 → 选定含漫画图片的文件夹
  - **配置流水线参数**：进入「设置」页 → 填写 Ollama URL → 测试连接 → 选择模型 → 选择字体 → 测试字体 → 保存
  - **完整校对流程**：项目列表 → 进入项目 → 启动提取与翻译 → 等待 paused → bbox 预览 → 编辑块 → 通过校对 → 等待嵌字完成
  - **常见问题排查**：端口被占用（`--port` 换端口）/ Ollama 连接失败（检查服务是否启动）/ 字体错误（路径或格式）/ 模型下载慢（配置 HF 镜像）/ 浏览器兼容性（建议 Chrome/Edge 最新版）
- [x] SubTask 5.2: 更新 [README.md](file:///e:/work/漫画汉化工具/README.md) 的 Web 工作台章节：
  - 在章节开头新增提示：「新手请先阅读 [小白指南](docs/web-workbench-guide.md)」
  - 启动命令说明改为 `manga-translator web`（去掉 `--root` 必填提示）
  - 新增「可在浏览器内选择目录与配置参数」说明

## Task 6: 完整测试套件 + 覆盖率

> 依赖：Task 4 全部完成

- [x] SubTask 6.1: 运行 `python -m pytest tests/ -v --cov=manga_translator --cov-report=term-missing`
- [x] SubTask 6.2: 确认新增 ≥ 13 测试全绿，总测试数 ≥ 233（220 + 13）
- [x] SubTask 6.3: 确认现有 220 测试无回归（无 failed / error）
- [x] SubTask 6.4: 确认 `manga_translator/web/routes/fs.py` / `config.py` 覆盖率 ≥ 80%
- [x] SubTask 6.5: 若覆盖率不达标，补充测试用例

---

# Task Dependencies

- **Task 1**（文件系统 API + 无 root 启动）→ 无依赖
- **Task 2**（配置 API + root 切换）→ 依赖 Task 1.4（AppConfig.web_root）
- **Task 3**（前端 UI）→ 依赖 Task 1 + Task 2
- **Task 4**（测试）→ 依赖 Task 1 + Task 2 + Task 3
- **Task 5**（文档）→ 依赖 Task 3
- **Task 6**（完整回归）→ 依赖全部

## 可并行任务组（Wave）

- **Wave A**（并行）：Task 1（除 1.4 外）+ Task 2（除 2.5 外）+ Task 1.4 / 2.5（串行，先 Task 1.4）
- **Wave B**：Task 3（前端集成所有 API）
- **Wave C**（并行）：Task 4 + Task 5
- **Wave D**：Task 6（全量回归）

## 关键风险与缓解

| 风险 | 缓解措施 |
|---|---|
| AppConfig 新增字段破坏现有配置文件 | `from_dict` 使用 `.get(key, default)` 兼容旧 config.json |
| Windows 盘符列表 API 实现跨平台差异 | 使用 `psutil.disk_partitions()` 或 `string.ascii_uppercase` + `os.path.exists(f"{c}:\\")` 双重校验 |
| 文件系统浏览权限不足导致 500 | `PermissionError` 捕获返回 403；`is_accessible` 字段标记不可进入的目录 |
| Ollama 测试 API 超时阻塞 | `httpx.get(timeout=5.0)`；超时返回 ok=false + error="timeout" |
| 前端动态配置加载失败导致启动按钮无响应 | `loadConfig()` 失败时 toast 提示 + 按钮保持禁用 + 控制台错误 |
| 目录浏览器在深路径下用户体验差 | 提供面包屑导航 + 「返回上级」按钮 + 双击进入 |
| 设置页表单字段与后端 schema 不一致 | 使用 data-* 属性映射后端字段名，避免硬编码 |
