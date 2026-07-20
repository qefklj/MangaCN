# Checklist — Web 工作台独立运行模式

> change-id: `enhance-web-workbench-standalone`
> 用法：每个检查点验证后勾选；失败则在新 tasks.md 中追加修复任务

---

## Task 1: 后端 - 文件系统浏览 API + 无 root 启动

### CLI 与 create_app 改造
- [x] `cli/main.py` 的 `web` 命令 `root` 参数改为 `Optional[Path]`，默认 None
- [x] `web` 命令未提供 root 时从 `AppConfig.web_root` 恢复
- [x] `web` 命令未提供 root 时打印「请在浏览器内选择漫画目录」提示
- [x] `create_app(root: Path | None = None)` 签名生效
- [x] `create_app` root=None 时从 `AppConfig.web_root` 恢复
- [x] `app.state.root` 允许 None

### get_root 依赖与 AppConfig
- [x] `get_root` 在 root 为 None 时抛 `MangaTranslatorError("尚未选择漫画目录...")`
- [x] `AppConfig` 新增 `web_root: str | None = None` 字段
- [x] `AppConfig.to_dict()` 含 `web_root`
- [x] `AppConfig.from_dict()` 兼容旧 config.json（无 web_root 字段时默认 None）

### 文件系统浏览 API
- [x] `web/routes/fs.py` 存在
- [x] `GET /api/fs/list?path=<dir>` 返回 `FsListResponse`
- [x] entries 按「目录在前 + 名称升序」排列
- [x] 隐藏文件（`.` 开头）默认不显示
- [x] `GET /api/fs/roots` 返回 Windows 盘符 / POSIX `/`
- [x] 路径规范化（`Path(path).resolve()`）生效
- [x] 不存在路径返回 404
- [x] 权限不足返回 403
- [x] `fs_router` 已注册到 `app.py`

### 项目列表兼容 root=None
- [x] `ProjectListResponse` 新增 `root_configured: bool = True` 字段
- [x] `list_projects` root=None 时返回 `root_configured=false` + 空列表
- [x] `pages.py` 的 `index` 路由 root=None 时渲染引导态

## Task 2: 后端 - 配置管理 + root 切换 + 测试 API

### 路由与 schema
- [x] `web/routes/config.py` 存在
- [x] `GET /api/root` 返回 `RootResponse`
- [x] `POST /api/root` 校验目录存在 + 可读，更新 `app.state.root` + 持久化
- [x] `POST /api/root` 路径不存在返回 400
- [x] `GET /api/config` 返回 `ConfigResponse`
- [x] `PATCH /api/config` 部分更新 + 持久化 + 返回完整配置
- [x] `PATCH /api/config` 未知字段被忽略
- [x] `POST /api/config/test-ollama` 后端代理调用 Ollama `/api/tags`
- [x] `POST /api/config/test-ollama` 超时 5 秒
- [x] `POST /api/config/test-font` 后端用 `PIL.ImageFont.truetype()` 加载
- [x] `config_router` 已注册到 `app.py`

### Schema 新增
- [x] `FsEntry` / `FsListResponse` / `FsRootsResponse` 定义
- [x] `RootUpdate` / `RootResponse` 定义
- [x] `ConfigResponse` / `ConfigUpdate` 定义（所有字段 Optional）
- [x] `OllamaTestRequest` / `OllamaTestResponse` 定义
- [x] `FontTestRequest` / `FontTestResponse` 定义

### AppConfig 字段扩展
- [x] `font_path: str | None = None` 字段
- [x] `inpainter_name: str = "white"` 字段
- [x] `inpainter_device: str = "auto"` 字段
- [x] `output_format: str = "keep"` 字段
- [x] `orientation_override: str | None = None` 字段
- [x] `to_dict()` / `from_dict()` 同步处理新字段

## Task 3: 前端 - 目录浏览器 + 设置页 + 动态配置

### 模板
- [x] `base.html` 导航栏含「设置」链接 + 「切换目录」按钮
- [x] `index.html` 含 `{% if not root_configured %}` 引导态分支
- [x] `index.html` 含顶部「当前目录: {{ root }} [切换]」条
- [x] `_directory_browser.html` 片段存在（modal 骨架 + 面包屑 + 列表区 + 选定按钮）
- [x] `settings.html` 存在（表单 + 测试按钮 + 结果区）
- [x] `project.html` 移除硬编码 `#pipeline-config` data 属性

### CSS
- [x] `#directory-browser-modal` 样式（modal 宽度 + 列表区）
- [x] `.fs-list` 列表样式（图标 + 名称 + hover）
- [x] `.settings-form` 表单样式（label + input + 按钮组）
- [x] `.root-bar` 顶部当前目录条样式
- [x] `.guide-card` 引导卡片样式

### JS
- [x] 移除 `DEFAULT_CONFIG` 硬编码常量
- [x] `loadConfig()` 函数：fetch `GET /api/config`
- [x] `openDirectoryBrowser()` 函数：显示 modal + 调用 `navigateFs`
- [x] `navigateFs(path)` 函数：fetch `GET /api/fs/list?path=` + 渲染列表
- [x] `selectRoot(path)` 函数：fetch `POST /api/root` + 关闭 modal + 刷新
- [x] `loadSettings()` 函数：fetch `GET /api/config` + 填充表单
- [x] `saveSettings()` 函数：collect 表单 + fetch `PATCH /api/config` + toast
- [x] `testOllama()` 函数：fetch `POST /api/config/test-ollama` + 渲染模型列表
- [x] `testFont()` 函数：fetch `POST /api/config/test-font` + 渲染家族名
- [x] `startPipeline()` / `approveReview()` 改用 `await loadConfig()`
- [x] DOMContentLoaded 绑定 `#change-root-btn` / `#select-root-btn` / `#fs-list` 双击 / 设置页按钮

### 路由
- [x] `GET /settings` 路由渲染 `settings.html`
- [x] `index` 路由向模板传入 `root_configured` + `root`

## Task 4: 测试

### test_routes_fs.py
- [x] `test_list_directory_returns_entries` 通过
- [x] `test_list_roots_returns_os_roots` 通过
- [x] `test_list_nonexistent_returns_404` 通过
- [x] `test_list_path_normalization` 通过
- [x] `pytest tests/web/test_routes_fs.py -v` 全绿

### test_routes_config.py
- [x] `test_get_config_returns_defaults` 通过
- [x] `test_patch_config_partial_update` 通过
- [x] `test_patch_config_unknown_field_ignored` 通过
- [x] `test_test_ollama_success` 通过
- [x] `test_test_ollama_failure` 通过
- [x] `test_test_font_success` 通过
- [x] `test_test_font_failure` 通过
- [x] `test_post_root_updates_state` 通过
- [x] `test_post_root_nonexistent_returns_400` 通过
- [x] `pytest tests/web/test_routes_config.py -v` 全绿

### test_root_optional.py
- [x] `test_app_starts_without_root` 通过
- [x] `test_list_projects_returns_unconfigured` 通过
- [x] `test_progress_returns_400_when_unconfigured` 通过
- [x] `test_post_root_restores_functionality` 通过
- [x] `pytest tests/web/test_root_optional.py -v` 全绿

### conftest 与 CLI 测试
- [x] `client_no_root` fixture 已添加
- [x] `test_web_command_accepts_no_root` 通过

## Task 5: 小白文档

### docs/web-workbench-guide.md
- [x] 文件存在
- [x] 含「环境准备」章节（Python / Ollama / 字体）
- [x] 含「安装 manga-translator」章节
- [x] 含「启动 Web 工作台」章节
- [x] 含「选择漫画目录」章节
- [x] 含「配置流水线参数」章节
- [x] 含「完整校对流程」章节
- [x] 含「常见问题排查」章节（端口 / Ollama / 字体 / 模型 / 浏览器）

### README.md
- [x] Web 工作台章节含指向小白文档的链接
- [x] 启动命令改为 `manga-translator web`（不再强制 --root）
- [x] 含「可在浏览器内选择目录与配置参数」说明

## Task 6: 完整测试套件 + 覆盖率

- [x] `python -m pytest tests/ -v` 全绿
- [x] 总测试数 ≥ 233（220 + 13）
- [x] 现有 220 测试无回归
- [x] `web/routes/fs.py` 覆盖率 ≥ 80%
- [x] `web/routes/config.py` 覆盖率 ≥ 80%
- [x] 覆盖率不达标时已补充测试

## 非功能性

- [x] `GET /api/fs/list` 响应 ≤ 200ms（含 1000 文件目录）
- [x] `POST /api/config/test-ollama` 超时 5 秒
- [x] `/api/fs/list` 路径规范化后为绝对路径
- [x] `POST /api/root` 校验目录存在 + 可读
- [x] Windows / macOS / Linux 三平台文件系统浏览正常
- [x] Windows 盘符列表正确
- [x] 配置变更记入 logger.info
- [x] 目录浏览器 JS 模块化（open / navigate / select / close 分函数）
- [x] 设置表单字段使用 data-* 属性映射后端字段名

## 总验收

- [x] 所有 21 项 spec 验收标准满足
- [x] `manga-translator web`（无参数）可正常启动并显示引导态
- [x] 浏览器内可完成：选择目录 → 配置参数 → 启动流水线 → 校对 → 嵌字
- [x] 重启服务后从 AppConfig 恢复上次 root 与配置
- [x] 小白文档可指导新用户在 10 分钟内跑通完整流程
