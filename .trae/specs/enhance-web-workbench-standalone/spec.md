# Web 工作台独立运行模式 Spec

> change-id: `enhance-web-workbench-standalone`
> 父能力：`add-web-workbench-and-proofreading`（Phase 3 已完成）
> 阶段：Phase 3.1 体验优化
> 状态：待用户审核

---

## Why

当前 Web 工作台必须通过 `manga-translator web --root <path>` 启动，用户需要在命令行先指定漫画目录。这与「打开浏览器即可完成全部操作」的产品预期不符：小白用户不熟悉命令行路径参数，且切换漫画目录需要重启服务。

本 spec 让 Web 工作台支持「无 root 启动 + 浏览器内选择目录 + 浏览器内配置全部流水线参数」，并产出一份面向小白的安装/启动/使用文档，使新用户能在 10 分钟内从零跑通完整汉化流程。

## What Changes

### 新增能力

- **无 root 启动模式**：`manga-translator web` 不再强制 `--root` 参数；未提供时进入「待选择目录」引导态
- **文件系统浏览 API**：`GET /api/fs/list?path=<dir>` 列出目录子项；`GET /api/fs/roots` 列出可访问根（Windows 盘符 / POSIX `/`）
- **根目录切换 API**：`GET /api/root` / `POST /api/root`，运行时切换 `app.state.root` 并持久化到 AppConfig
- **配置管理 API**：`GET /api/config` / `PATCH /api/config` 读写 AppConfig 关键字段（ollama_url / model / context_size / font_path / inpainter_name / inpainter_device / output_format / orientation_override）
- **Ollama 连通性测试 API**：`POST /api/config/test-ollama` 后端调用 Ollama `/api/tags` 验证连接
- **字体文件校验 API**：`POST /api/config/test-font` 验证字体文件可读且为合法字体
- **前端目录浏览器**：modal 形式展示目录列表，支持返回上级、进入子目录、选定当前目录
- **前端设置页 `/settings`**：表单化配置流水线参数，支持测试 Ollama / 字体、保存到后端 + localStorage 缓存
- **首页引导态**：未配置 root 时显示「选择漫画目录」CTA 卡片，配置后显示项目列表 + 顶部「当前目录: <path> [切换]」按钮
- **小白文档**：`docs/web-workbench-guide.md` 面向新手的安装/启动/使用完整指南

### 修改能力

- `manga_translator/web/app.py`：`create_app(root: Path | None = None)`，root=None 时进入待配置态；`app.state.root` 改为可变属性
- `manga_translator/cli/main.py`：`web` 命令的 `root` 参数改为 `Optional[Path]`，默认 `None`；未提供时打印提示「请在浏览器内选择漫画目录」
- `manga_translator/web/deps.py`：`get_root` 依赖在 `app.state.root is None` 时抛 `MangaTranslatorError("尚未选择漫画目录")`（路由层捕获返回 400 + 引导提示）
- `manga_translator/web/routes/pages.py`：`index` 路由在 `root is None` 时渲染引导卡片模板
- `manga_translator/web/templates/base.html`：导航栏新增「设置」链接 + 「切换目录」按钮
- `manga_translator/web/templates/index.html`：增加 root 未配置分支 + 顶部 root 显示条
- `manga_translator/web/templates/project.html`：启动按钮配置从 `/api/config` 动态加载，移除前端硬编码 `DEFAULT_CONFIG`
- `manga_translator/web/static/app.js`：新增 `openDirectoryBrowser` / `selectRoot` / `loadSettings` / `saveSettings` / `testOllama` / `testFont` 函数；`startPipeline` / `approveReview` 改用动态加载的配置
- `manga_translator/web/static/style.css`：新增目录浏览器 modal + 设置表单 + 引导卡片样式
- `README.md`：在 Web 工作台章节增加指向小白文档的链接 + 说明可无 root 启动

### 不在范围

- 多用户权限/账户系统
- WebSocket 实时推送（继续 2 秒短轮询）
- 在线模型管理（下载/切换 Ollama 模型）
- 漫画目录的递归预览（只支持单层目录浏览，进入子目录需点击）
- 历史目录记忆（仅持久化当前 root，不维护历史列表）
- 远程部署的安全加固（仅适用于本地单用户场景）

### **BREAKING** 变更

- `manga-translator web` 命令的 `root` 位置参数改为可选；脚本化使用 `manga-translator web /path/to/manga` 仍兼容，但建议改用 `--root` 显式参数

---

## Impact

### 受影响代码

**修改文件**：
- [manga_translator/cli/main.py](file:///e:/work/漫画汉化工具/manga_translator/cli/main.py)：`web` 命令签名调整
- [manga_translator/web/app.py](file:///e:/work/漫画汉化工具/manga_translator/web/app.py)：`create_app` 签名 + `app.state.root` 可变
- [manga_translator/web/deps.py](file:///e:/work/漫画汉化工具/manga_translator/web/deps.py)：`get_root` 抛业务异常
- [manga_translator/web/routes/pages.py](file:///e:/work/漫画汉化工具/manga_translator/web/routes/pages.py)：`index` 路由未配置态分支
- [manga_translator/web/routes/projects.py](file:///e:/work/漫画汉化工具/manga_translator/web/routes/projects.py)：`list_projects` 兼容 root=None
- [manga_translator/web/schemas.py](file:///e:/work/漫画汉化工具/manga_translator/web/schemas.py)：新增 `FsEntry` / `FsListResponse` / `RootUpdate` / `ConfigUpdate` / `OllamaTestRequest` / `OllamaTestResponse` / `FontTestRequest` / `FontTestResponse`
- [manga_translator/web/templates/base.html](file:///e:/work/漫画汉化工具/manga_translator/web/templates/base.html)：导航栏
- [manga_translator/web/templates/index.html](file:///e:/work/漫画汉化工具/manga_translator/web/templates/index.html)：引导态 + root 显示条
- [manga_translator/web/templates/project.html](file:///e:/work/漫画汉化工具/manga_translator/web/templates/project.html)：移除硬编码配置
- [manga_translator/web/static/app.js](file:///e:/work/漫画汉化工具/manga_translator/web/static/app.js)：新增目录浏览器 + 设置页逻辑
- [manga_translator/web/static/style.css](file:///e:/work/漫画汉化工具/manga_translator/web/static/style.css)：新增样式
- [README.md](file:///e:/work/漫画汉化工具/README.md)：Web 工作台章节增链接

**新增文件**：
- `manga_translator/web/routes/fs.py`：文件系统浏览 API
- `manga_translator/web/routes/config.py`：配置管理 API
- `manga_translator/web/templates/settings.html`：设置页
- `manga_translator/web/templates/_directory_browser.html`：目录浏览器 modal 片段
- `tests/web/test_routes_fs.py`：文件系统 API 测试
- `tests/web/test_routes_config.py`：配置 API 测试
- `tests/web/test_root_optional.py`：root=None 启动测试
- `docs/web-workbench-guide.md`：小白文档

### 受影响测试

新增 3 个测试文件，预计 ≥ 15 个测试用例：
- `tests/web/test_routes_fs.py`：列出目录 / 列出根 / 非法路径 / 不存在路径
- `tests/web/test_routes_config.py`：读取配置 / 更新配置 / 测试 Ollama 成功 / 测试 Ollama 失败 / 测试字体成功 / 测试字体失败
- `tests/web/test_root_optional.py`：root=None 时 /api/projects 返回引导态 / 设置 root 后正常列出 / 未配置 root 时 /progress 返回 400

### 依赖

- 复用 Phase 3 全部 Web 基础设施（TaskManager / 异常 handler / Jinja2 模板）
- 复用 `AppConfig` / `load_config` / `save_config` 配置持久化机制
- 复用 `MangaTranslatorError` 异常体系
- 不引入新外部依赖（Ollama 测试复用 `httpx` 或 `urllib.request`）

---

## ADDED Requirements

### Requirement: 无 root 启动模式

系统 SHALL 允许 `manga-translator web` 命令在未提供 `--root` 参数时启动，进入「待选择目录」引导态；引导态下首页显示「选择漫画目录」CTA，项目列表 API 返回空列表 + `root_configured: false` 标志。

#### Scenario: 命令行无 root 启动
- **WHEN** 用户执行 `manga-translator web --port 8000`（未提供 root）
- **THEN** 服务正常启动，控制台打印「请在浏览器内选择漫画目录」提示
- **AND** 浏览器访问 `http://localhost:8000/` 显示引导卡片而非项目列表
- **AND** `GET /api/projects` 返回 `{"projects": [], "total": 0, "root_configured": false}`

#### Scenario: 命令行带 root 启动（向后兼容）
- **WHEN** 用户执行 `manga-translator web --root /path/to/manga`
- **THEN** 服务正常启动，`app.state.root` 设为该路径
- **AND** 首页直接显示项目列表

#### Scenario: 引导态访问项目详情
- **WHEN** root 未配置时访问 `GET /api/projects/{leaf}/progress`
- **THEN** 返回 400 + `{"error": "MangaTranslatorError", "detail": "尚未选择漫画目录"}`

### Requirement: 文件系统浏览 API

系统 SHALL 提供 `GET /api/fs/list?path=<dir>` 列出指定目录的子项（含 `name` / `path` / `is_dir` / `is_accessible` 字段），以及 `GET /api/fs/roots` 列出当前操作系统可访问的根目录（Windows 盘符列表 / POSIX `/`）。

#### Scenario: 列出目录子项
- **WHEN** `GET /api/fs/list?path=/path/to/dir`
- **THEN** 返回 200 + `{"entries": [{"name": "sub1", "path": "/path/to/dir/sub1", "is_dir": true, "is_accessible": true}, ...], "current": "/path/to/dir", "parent": "/path/to"}`
- **AND** 条目按「目录在前 + 名称升序」排列
- **AND** 隐藏文件（以 `.` 开头）默认不显示

#### Scenario: 列出系统根
- **WHEN** `GET /api/fs/roots`
- **THEN** Windows 返回 `{"roots": [{"name": "C:\\", "path": "C:\\", "is_dir": true}, ...]}`
- **AND** POSIX 返回 `{"roots": [{"name": "/", "path": "/", "is_dir": true}]}`

#### Scenario: 路径穿越被拒绝
- **WHEN** `GET /api/fs/list?path=/foo/../etc/passwd`
- **THEN** 路径被规范化为 `/etc/passwd`，正常列出（不限制浏览范围，但禁止 `..` 字面量绕过校验）

#### Scenario: 不存在路径
- **WHEN** `GET /api/fs/list?path=/nonexistent`
- **THEN** 返回 404 + `{"detail": "目录不存在"}`

#### Scenario: 权限不足
- **WHEN** `GET /api/fs/list?path=/root`（无权限）
- **THEN** 返回 403 + `{"detail": "无访问权限"}`

### Requirement: 根目录切换 API

系统 SHALL 提供 `GET /api/root` 返回当前根目录，`POST /api/root` 设置新根目录并持久化到 AppConfig；切换后 `app.state.root` 立即生效，无需重启服务。

#### Scenario: 读取当前根目录
- **WHEN** `GET /api/root`
- **THEN** 返回 `{"root": "/path/to/manga", "configured": true}`
- **AND** 未配置时返回 `{"root": null, "configured": false}`

#### Scenario: 设置新根目录
- **WHEN** `POST /api/root` body=`{"path": "/new/path"}`
- **THEN** 后端校验路径存在且为目录
- **AND** 更新 `app.state.root = Path("/new/path")`
- **AND** 持久化到 AppConfig（`config.json` 的 `web_root` 字段）
- **AND** 返回 200 + `{"root": "/new/path", "configured": true}`

#### Scenario: 设置不存在的路径
- **WHEN** `POST /api/root` body=`{"path": "/nonexistent"}`
- **THEN** 返回 400 + `{"detail": "路径不存在或不是目录"}`

#### Scenario: 启动时恢复持久化 root
- **WHEN** 用户上次通过 `POST /api/root` 设置过 root，重启服务时未提供 `--root`
- **THEN** `create_app` 从 AppConfig 读取 `web_root` 字段自动恢复

### Requirement: 配置管理 API

系统 SHALL 提供 `GET /api/config` 返回当前流水线配置，`PATCH /api/config` 部分更新配置字段并持久化；前端设置页通过这两个接口完成全部参数配置。

#### Scenario: 读取配置
- **WHEN** `GET /api/config`
- **THEN** 返回 200 + `{"ollama_url": "...", "model": "...", "context_size": 4096, "font_path": "...", "inpainter_name": "white", "inpainter_device": "auto", "output_format": "keep", "orientation_override": null}`

#### Scenario: 部分更新配置
- **WHEN** `PATCH /api/config` body=`{"model": "qwen2.5:7b"}`
- **THEN** 仅更新 `model` 字段，其他字段保持不变
- **AND** 持久化到 AppConfig（`config.json`）
- **AND** 返回 200 + 完整配置

#### Scenario: 字段校验失败
- **WHEN** `PATCH /api/config` body=`{"context_size": -1}`
- **THEN** 返回 422 + Pydantic 校验错误格式

#### Scenario: 未知字段被忽略
- **WHEN** `PATCH /api/config` body=`{"unknown_field": "value"}`
- **THEN** 该字段被忽略，不影响其他字段更新

### Requirement: Ollama 连通性测试 API

系统 SHALL 提供 `POST /api/config/test-ollama` 后端代理调用 Ollama `/api/tags` 验证连接可用，避免前端跨域问题。

#### Scenario: Ollama 可达
- **WHEN** `POST /api/config/test-ollama` body=`{"url": "http://localhost:11434"}`
- **THEN** 后端调用 `GET {url}/api/tags`，2xx 返回时返回 200 + `{"ok": true, "models": ["qwen2.5:7b", ...]}`
- **AND** 列出可用模型供前端下拉选择

#### Scenario: Ollama 不可达
- **WHEN** Ollama 服务未启动
- **THEN** 返回 200 + `{"ok": false, "error": "ConnectionError: <详情>"}`（HTTP 仍 200，错误在 body 内表达）

### Requirement: 字体文件校验 API

系统 SHALL 提供 `POST /api/config/test-font` 验证字体文件路径存在且 PIL 可加载。

#### Scenario: 字体合法
- **WHEN** `POST /api/config/test-font` body=`{"path": "/path/to/font.ttf"}`
- **THEN** 后端用 `PIL.ImageFont.truetype(path, 16)` 加载，成功时返回 200 + `{"ok": true, "family": "Noto Sans CJK SC"}`

#### Scenario: 字体路径不存在
- **WHEN** 路径不存在或非字体文件
- **THEN** 返回 200 + `{"ok": false, "error": "文件不存在或非合法字体"}`

### Requirement: 前端目录浏览器

系统 SHALL 在前端提供目录浏览器 modal，支持浏览文件系统、返回上级、进入子目录、选定当前目录作为 root。

#### Scenario: 打开目录浏览器
- **WHEN** 用户点击首页「选择漫画目录」或「切换目录」按钮
- **THEN** 弹出 modal 显示当前目录的子项列表
- **AND** 显示当前路径面包屑
- **AND** 「返回上级」按钮可点击（已在根目录时禁用）

#### Scenario: 进入子目录
- **WHEN** 用户双击列表中的目录条目
- **THEN** modal 切换到该目录，刷新列表

#### Scenario: 选定当前目录
- **WHEN** 用户点击「选定此目录」按钮
- **THEN** 前端 `POST /api/root` 提交当前路径
- **AND** 成功后关闭 modal + 刷新首页项目列表

### Requirement: 前端设置页

系统 SHALL 在 `/settings` 路由提供设置页，表单化配置全部流水线参数，支持测试 Ollama 与字体。

#### Scenario: 加载设置页
- **WHEN** 用户访问 `/settings`
- **THEN** 显示表单：Ollama URL / Model / Context Size / Font Path / Inpainter / Device / Output Format / Orientation
- **AND** 表单初始值从 `GET /api/config` 加载

#### Scenario: 保存配置
- **WHEN** 用户修改字段后点击「保存」
- **THEN** 前端 `PATCH /api/config` 提交变更
- **AND** 成功时显示「已保存」toast

#### Scenario: 测试 Ollama
- **WHEN** 用户在 Ollama URL 字段旁点击「测试」按钮
- **THEN** 前端 `POST /api/config/test-ollama`
- **AND** 成功时显示绿色提示 + 模型下拉填充返回的模型列表
- **AND** 失败时显示红色错误详情

#### Scenario: 测试字体
- **WHEN** 用户在 Font Path 字段旁点击「测试」按钮
- **THEN** 前端 `POST /api/config/test-font`
- **AND** 成功时显示绿色提示 + 字体家族名
- **AND** 失败时显示红色错误详情

#### Scenario: 项目详情页使用动态配置
- **WHEN** 用户在项目详情页点击「开始提取与翻译」
- **THEN** 前端从 `GET /api/config` 拉取最新配置（不再使用硬编码 DEFAULT_CONFIG）
- **AND** 用动态配置作为 `POST /start` 的请求体

### Requirement: 小白文档

系统 SHALL 在 `docs/web-workbench-guide.md` 提供面向新手的完整指南，覆盖安装/启动/选择目录/配置参数/校对流程/故障排查。

#### Scenario: 文档结构完整
- **WHEN** 用户阅读 `docs/web-workbench-guide.md`
- **THEN** 含以下章节：环境准备（Python / Ollama / 字体）/ 安装 manga-translator / 启动 Web 工作台 / 选择漫画目录 / 配置流水线参数 / 完整校对流程 / 常见问题排查
- **AND** 每个步骤含具体命令或截图占位说明
- **AND** 故障排查章节覆盖：端口被占用 / Ollama 连接失败 / 字体错误 / 模型下载慢 / 浏览器兼容性

---

## MODIFIED Requirements

### Requirement: create_app 签名

```python
def create_app(root: Path | None = None) -> FastAPI:
    """创建 FastAPI 应用实例。

    Args:
        root: 项目根目录。None 时进入待配置态，需通过 POST /api/root 设置。
              若 AppConfig.web_root 已配置则从中恢复。
    """
```

### Requirement: web CLI 命令

```python
@app.command()
def web(
    root: Optional[Path] = typer.Option(
        None, "--root",
        help="项目根目录（可选，未提供时在浏览器内选择）",
    ),
    host: str = typer.Option("0.0.0.0", "--host", help="监听地址"),
    port: int = typer.Option(8000, "--port", help="监听端口"),
    reload: bool = typer.Option(False, "--reload", help="开发模式热重载"),
) -> None:
    """启动 Web 工作台（可在浏览器内选择目录与配置参数）。"""
```

### Requirement: get_root 依赖

```python
def get_root(request: Request) -> Path:
    """获取当前根目录。未配置时抛 MangaTranslatorError。"""
    root = getattr(request.app.state, "root", None)
    if root is None:
        raise MangaTranslatorError("尚未选择漫画目录，请在首页点击「选择漫画目录」")
    return root
```

### Requirement: AppConfig 新增字段

`AppConfig` 新增 `web_root: str | None = None` 字段，用于持久化浏览器内选择的根目录；`to_dict()` / `from_dict()` 同步处理。

---

## REMOVED Requirements

无移除项。

---

## 设计决策

| # | 决策项 | 选择 | 理由 |
|---|---|---|---|
| 1 | root 启动方式 | `--root` 改 Optional + AppConfig.web_root 持久化 | 兼容旧脚本；新用户可裸 `manga-translator web` 启动 |
| 2 | 文件系统浏览范围 | 不限制（允许浏览任意可访问目录） | 单用户本地工具，限制反而妨碍使用；隐私问题由操作系统权限控制 |
| 3 | 路径穿越处理 | 服务端 `Path(path).resolve()` 规范化，禁用字面 `..` | 规范化后正常浏览；字面 `..` 在 URL 中易引发歧义 |
| 4 | 配置持久化位置 | 复用 AppConfig + config.json | 已有配置体系成熟，不引入新存储 |
| 5 | Ollama 测试代理方式 | 后端代理调用 `/api/tags` | 避免前端跨域；后端有 httpx 已可用 |
| 6 | 字体测试方式 | 后端 `PIL.ImageFont.truetype()` 加载 | 复用项目已有 PIL 依赖 |
| 7 | 前端配置缓存 | localStorage 缓存 + 启动时从 `/api/config` 同步 | 离线打开仍可显示上次配置；正式使用时以后端为准 |
| 8 | 设置页路由 | `/settings` 独立页面 | 设置项较多，独立页优于 modal |
| 9 | 目录浏览器交互 | 单层列表 + 双击进入 | 树形组件复杂度高；单层列表小白更易理解 |
| 10 | 隐藏文件显示 | 默认不显示 `.` 开头文件 | 避免误操作；高级用户可未来扩展 |
| 11 | Ollama 测试响应码 | HTTP 200 + body `{"ok": bool}` | 业务成功/失败统一 200，避免前端处理两种状态码 |
| 12 | AppConfig 新字段命名 | `web_root` | 与 Phase 3 `web` 命令对应，语义清晰 |

---

## 非功能性要求

- **性能**：`GET /api/fs/list` 响应 ≤ 200ms（含 1000 个文件目录）；`POST /api/config/test-ollama` 超时 5 秒
- **安全**：`/api/fs/list` 路径规范化后必须为绝对路径；`POST /api/root` 校验目录存在 + 可读
- **兼容性**：Windows / macOS / Linux 三平台均可浏览文件系统；盘符列表正确
- **可观测性**：`/api/fs/list` 与 `/api/config/*` 请求记入访问日志；配置变更记入 logger.info
- **可测试性**：文件系统 API 使用 tmp_path 测试；Ollama/字体测试 API 可 mock
- **可维护性**：目录浏览器 JS 模块化（open / navigate / select / close 分函数）；设置表单字段使用 data-* 属性映射

---

## 验收标准

1. `manga-translator web`（无参数）可正常启动并显示引导态
2. `manga-translator web --root <path>` 向后兼容
3. `GET /api/fs/list?path=<dir>` 返回正确目录列表
4. `GET /api/fs/roots` 返回当前 OS 的根目录列表
5. `POST /api/root` 可切换根目录并持久化
6. `GET /api/config` / `PATCH /api/config` 可读写配置
7. `POST /api/config/test-ollama` 可测试 Ollama 连接
8. `POST /api/config/test-font` 可测试字体可读
9. 首页未配置 root 时显示「选择漫画目录」引导卡片
10. 首页顶部显示当前 root + 「切换目录」按钮
11. 目录浏览器 modal 可浏览 / 进入子目录 / 返回上级 / 选定目录
12. 设置页 `/settings` 可配置全部流水线参数
13. 设置页可测试 Ollama 与字体
14. 项目详情页启动按钮使用动态配置（不再硬编码）
15. 重启服务后从 AppConfig 恢复上次 root 与配置
16. `tests/web/test_routes_fs.py` 全绿（≥ 4 测试）
17. `tests/web/test_routes_config.py` 全绿（≥ 6 测试）
18. `tests/web/test_root_optional.py` 全绿（≥ 3 测试）
19. `python -m pytest tests/ -v` 全绿，现有 220 测试无回归
20. `docs/web-workbench-guide.md` 含完整 7 个章节
21. README.md Web 工作台章节含指向小白文档的链接
