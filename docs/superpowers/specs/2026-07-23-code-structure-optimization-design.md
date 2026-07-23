# 代码结构优化 spec

> **日期**：2026-07-23
> **范围**：S0-S3 全部 22 项结构风险修复
> **方向**：保留现有 7 层结构 + 修订文档对齐 + 修复结构性违规

## 背景

V1.17 完成后对项目做了一次全面代码结构风险排查，发现 22 项问题覆盖部署阻断、可维护性、代码质量三个层面。其中最严重的是：硬编码本地路径导致部署必崩、commit 历史不自洽（已在上一步修复）、storage 反向依赖 web 层、OCR 模型双单例内存翻倍、app.js 188KB 无模块化。

本 spec 定义全部 22 项修复的方案，按优先级分 4 批执行。

## 架构方向（已确认）

- **保留现有 7 层结构**（cli/core/infrastructure/models/pipeline/storage/web），不重构为 AGENTS.md 约定的 4 层
- **修订 AGENTS.md** 使其与实际架构对齐（7 层、dataclass+TOML 配置、pyproject.toml 依赖管理等）
- **app.js 用原生 ESM 拆分**，不引入构建工具
- **comic_text_detector 保留**，修正 README 描述

## 修复清单

### 批次 1：S0 部署阻断（2 项）

#### S0-1 硬编码本地路径 `E:/work/图片压缩工具/tools`

**问题**：`manga_translator/config.py:114` 与 `manga_translator/core/image_optimizer.py:58` 将 `E:/work/图片压缩工具/tools` 作为默认值。`README.md:150` 也把该路径写进文档。部署到任何其他机器必然失败（目录不存在导致 ImageOptimizer 初始化异常）。

**方案**：
1. `config.py`：`image_optimizer_tools_dir: str = ""` 默认空字符串
2. `image_optimizer.py:58`：`__init__` 检查 `tools_dir` 为空时跳过优化并 `logger.warning("未配置图片压缩工具目录，跳过优化")`
3. `README.md`：移除硬编码路径，改为"在设置页或 config.toml 配置图片压缩工具目录"

**影响**：现有测试中调用 ImageOptimizer 的用例需确认 `tools_dir=""` 时行为正确（跳过优化而非崩溃）。

**验收**：
- `config.py` 默认值为空字符串
- `ImageOptimizer("")` 不抛异常，记录 warning
- README 无硬编码本地路径

#### S0-2 README 与 AGENTS.md 全面对齐代码实际

**问题**：多处文档与代码不符：
- README 称"ultralytics 替代 comic-text-detector"，实际仍用 `comic_text_detector/` 目录
- AGENTS.md 称"pydantic-settings 从 .env 加载"，实际用 dataclass + TOML
- AGENTS.md 称"pip install -r requirements.txt"，实际用 pyproject.toml
- AGENTS.md 约定 4 层架构（domain/application/infrastructure/interfaces），实际 7 层
- AGENTS.md 称"核心覆盖率 ≥ 80%"，pyproject.toml 无 `fail_under` 阈值
- AGENTS.md 称"pyproject.toml 已配置 tmp_path_retention_policy = none"，实际未配置

**方案**：
1. **README.md**：修正 OCR 检测器描述为"comic-text-detector 自定义 TextDetector 实现"；移除 ultralytics 相关描述
2. **AGENTS.md**：
   - 项目结构改为实际 7 层（cli/core/infrastructure/models/pipeline/storage/web），注明每层职责
   - 配置管理改为"dataclass + TOML（config.toml）"
   - 常用命令改为 `pip install -e .` + `python -m manga_translator`
   - 覆盖率目标保留但标注"目标值，CI 未强制"
   - 删除 tmp_path_retention_policy 相关描述，改为"在 pyproject.toml `[tool.pytest.ini_options]` 中配置"
3. **pyproject.toml**：补充 `tmp_path_retention_policy = "none"` 到 `[tool.pytest.ini_options]`

**验收**：
- README 无 ultralytics 描述，OCR 部分描述 comic_text_detector
- AGENTS.md 项目结构为 7 层
- pyproject.toml 含 `tmp_path_retention_policy = "none"`

### 批次 2：S1 可维护性（6 项）

#### S1-1 storage 反向依赖 web 层

**问题**：`manga_translator/storage/project_store.py:30` 有 `from ..web.schemas import TreeNode`，storage（底层）依赖 web（上层），违反 AGENTS.md 分层约定。同文件 `TaskStatusProvider` Protocol 已证明可用协议解耦。

**方案**：
1. 新建 `manga_translator/models/tree.py`，定义 `TreeNode` dataclass
2. `manga_translator/web/schemas.py` 改为 `from ..models.tree import TreeNode`（re-export 保持 API 兼容）
3. `manga_translator/storage/project_store.py` 改为 `from ..models.tree import TreeNode`
4. `manga_translator/storage/__init__.py` 的 `OUTPUT_DIRNAME` 等 export 确认完整（之前 commit 不自洽的根因）

**影响**：`web/schemas.py` 的 `TreeNode` 仍可被外部 import（re-export），API 兼容。

**验收**：
- `storage/project_store.py` 不再 import `web.schemas`
- `web/schemas.py` 的 `TreeNode` re-export 正常
- 所有 web 测试通过

#### S1-2 infrastructure 空层处理

**问题**：`manga_translator/infrastructure/__init__.py` 只有 docstring 描述不存在的层职责，误导性强。

**方案**：
1. `infrastructure/__init__.py` docstring 改为"预留层：未来用于封装外部服务适配器（如远程 OCR API、云存储）。当前外部调用直接在 core 层实现。"
2. AGENTS.md 注明"infrastructure 层为预留占位，当前外部调用在 core 层"

**验收**：docstring 不再误导。

#### S1-3 巨型文件拆分

**问题**：
- `manga_translator/web/routes/projects.py`（1050 行）：25 个路由 + 辅助函数，混合生命周期/阶段开关/重做/批量/系统操作/无字版 6 类职责
- `manga_translator/web/tasks.py`（698 行）：TaskManager + BatchTaskManager + 模块级单例三套机制

**方案**：
1. **projects.py 拆分**为 `web/routes/` 下 4 个子模块：
   - `projects_lifecycle.py`：启动/中止/继续/刷新/删除 等生命周期路由
   - `projects_batch.py`：批量启动/批量进度 等批量任务路由
   - `projects_rework.py`：重新提取/重新翻译/重新嵌字 等重做路由
   - `projects_reference.py`：无字版项目列表/应用/清除 等无字版路由
   - `projects.py` 保留为聚合入口（re-export 所有路由器），或 `web/app.py` 直接 include 4 个子路由器
2. **tasks.py 拆分**为 2 个文件：
   - `web/task_manager.py`：TaskManager + TaskStatus + _run_pipeline + _run_embed
   - `web/batch_task_manager.py`：BatchTaskManager + 模块级单例
   - `web/tasks.py` 保留为 re-export 入口（`from .task_manager import *` + `from .batch_task_manager import *`），保持外部 import 兼容

**影响**：路由前缀必须保持不变（`/api/projects/{leaf}/...`），需仔细处理 router 注册顺序。tasks.py 的 re-export 要覆盖所有公共 API。

**验收**：
- 拆分后所有 web 测试通过
- 路由 URL 不变
- `from manga_translator.web.tasks import TaskManager, TaskStatus, BatchTaskManager` 仍可用

#### S1-4 OCR 模型双单例统一

**问题**：`manga_translator/web/routes/blocks.py:43-50` 的 `_ocr_instance` 与 `manga_translator/web/tasks.py:671-673` 的 `_ocr_singleton` 是两份独立模块级单例，加载同一份 manga-ocr 模型（~200MB+），内存翻倍。

**方案**：
1. `tasks.py` 的 `get_detector_and_ocr()` 作为唯一 OCR 加载入口
2. `blocks.py` 删除 `_ocr_instance`，改为调用 `from ..tasks import get_detector_and_ocr`
3. 确认线程安全：`get_detector_and_ocr()` 已有锁保护（确认后补充注释）

**影响**：`blocks.py` 的 OCR 相关路由行为不变，内存占用减半。

**验收**：
- `blocks.py` 不再有独立的 `_ocr_instance`
- OCR 相关 web 测试通过
- 内存中只有一份 manga-ocr 模型

#### S1-5 `except Exception` 兜底消除

**问题**：AGENTS.md 明确禁止 `except Exception` 兜底，但存在 3 处：
- `manga_translator/pipeline/runner.py:459`：`run_batch` 中 `except Exception as e: logger.exception(...)` 不重抛，吞异常
- `manga_translator/web/routes/blocks.py:185`：把任意异常转 `HTTPException(500)`
- `manga_translator/web/routes/config.py:511`：字体测试端点把所有异常转失败响应

**方案**：
1. `runner.py:459`：改为捕获具体业务异常（`PipelineError`, `OSError`, `ValueError`, `RuntimeError`），记录后重抛或按业务逻辑处理
2. `blocks.py:185`：移除 try/except，让全局 handler（`web/app.py:157`）处理
3. `config.py:511`：缩窄为 `(OSError, ValueError, RuntimeError)`，字体测试的常见异常

**验收**：
- grep `except Exception` 在 manga_translator/ 下无结果（或仅保留有充分注释说明的特例）
- 相关测试通过

#### S1-6 `is_running` 检查重复消除

**问题**：`projects.py` 17 处、`blocks.py` 多处复制粘贴同一段 `if task_manager.is_running(leaf): raise HTTPException(409, "任务正在运行")` 检查。

**方案**：
1. 新建 `manga_translator/web/deps.py`（若已有则追加）中的 `ensure_not_running` FastAPI Depends：
   ```python
   def ensure_not_running(leaf: str, task_manager: TaskManager = Depends(get_task_manager)):
       if task_manager.is_running(leaf):
           raise HTTPException(status_code=409, detail="任务正在运行")
   ```
2. 路由签名注入 `ensure_not_running: None = Depends(ensure_not_running)` 替代手动检查

**影响**：路由函数签名变化（增加 Depends 参数），但 URL 和行为不变。

**验收**：
- `is_running` 手动检查从路由中消失
- 409 行为测试通过

### 批次 3：S2 代码质量（9 项）

#### S2-1 conftest 重复消除

**问题**：`tests/web/conftest.py` 与 `tests/integration/conftest.py` 的 `test_root`/`client`/`client_no_root` fixture 实现完全相同（70+ 行）。

**方案**：
1. 将共享 fixture 提到 `tests/conftest.py`
2. `tests/web/conftest.py` 与 `tests/integration/conftest.py` 只保留各自特有的 fixture
3. 确认 fixture 作用域正确（`session` 级 `test_root` 提到顶层后不影响其他测试）

**验收**：两个子 conftest 不再有重复代码，所有测试通过。

#### S2-2 app.js 原生 ESM 拆分

**问题**：`manga_translator/web/static/app.js` 188KB 单文件，所有函数在全局作用域，无模块化。

**方案**：
1. `project.html` / `index.html` / `settings.html` 的 `<script src="app.js">` 改为 `<script type="module" src="app.js">`
2. app.js 拆分为 `web/static/modules/` 下多个 ESM 模块：
   - `api.js`：fetch 封装 + 所有 API 调用函数
   - `review-layout.js`：ReviewLayout 类 + 校正布局逻辑
   - `project-tree.js`：ProjectTree 类 + 项目树逻辑
   - `modals.js`：所有 modal（错误/对比/OCR/日志）逻辑
   - `polling.js`：pollProgress + 状态轮询
   - `error-modal.js`：V1.17 错误分类 modal
   - `utils.js`：showToast / 工具函数
3. `app.js` 保留为入口模块（`import` 各子模块 + DOMContentLoaded 初始化）
4. 确认 ESM 的 CORS 限制（同源不受影响，`type="module"` 默认 `defer`）

**影响**：前端加载方式变化，但功能不变。需确认浏览器兼容性（Chrome 61+ / Firefox 60+ 支持 ESM）。

**验收**：
- app.js 拆分为 ≤5 个主模块，每个 ≤50KB
- E2E 测试全部通过
- 无全局变量污染（所有变量在模块作用域内）

#### S2-3 style.css 拆分

**问题**：`manga_translator/web/static/style.css` 2351 行单文件。

**方案**：
1. 拆分为 `web/static/styles/` 下多个 CSS 文件：
   - `base.css`：reset + 变量 + 排版
   - `layout.css`：布局 + 网格
   - `components.css`：按钮 + 表单 + 卡片
   - `modals.css`：所有 modal 样式
2. `base.html` 的 `<link>` 改为按顺序引入 4 个 CSS 文件（或用 `@import` 合并）

**验收**：CSS 拆分后页面渲染不变。

#### S2-4 translator 统一 with 语法

**问题**：`manga_translator/web/routes/projects.py:805` 与 `manga_translator/pipeline/translate.py:140` 的 `create_translator(config)` 未用 with 语法，`OllamaTranslator` 的 `__enter__/__exit__` 未被调用，httpx.Client 依赖 GC 回收。

**方案**：
1. `projects.py:805`：改为 `with create_translator(config) as translator:`
2. `translate.py:140`：改为 `with create_translator(config) as translator:`
3. 确认 `blocks.py:225` 已是正确范例（with 语法 + close）

**验收**：grep `create_translator` 所有调用点均用 with 语法。

#### S2-5 CLI 硬编码 host/port

**问题**：`manga_translator/cli/main.py:377-378` 的 `host: str = "0.0.0.0"` 硬编码监听所有网卡（安全风险），与 `AppConfig.web_host="127.0.0.1"` 默认值不一致。

**方案**：
1. `cli/main.py` 的 `web` 命令默认值改为从 `load_config()` 读取：
   ```python
   config = load_config()
   host: str = config.web_host
   port: int = config.web_port
   ```
2. 保留命令行参数覆盖能力（`--host` / `--port` 优先级高于配置）

**验收**：CLI 启动默认监听 127.0.0.1，与 AppConfig 一致。

#### S2-6 JPEG 质量双源统一

**问题**：`manga_translator/pipeline/embed.py:44` 的 `DEFAULT_JPEG_QUALITY = 100` 与 `config.py:109` 的 `jpeg_quality: int = 95` 不一致，embed 函数签名默认 100 未读 AppConfig。

**方案**：
1. `embed.py` 的 `embed()` 函数签名 `jpeg_quality: int = DEFAULT_JPEG_QUALITY` 改为 `jpeg_quality: int | None = None`
2. 函数体内 `if jpeg_quality is None: jpeg_quality = 95`（或从 AppConfig 读取）
3. 删除 `DEFAULT_JPEG_QUALITY = 100` 常量（或改为 `DEFAULT_JPEG_QUALITY = 95` 与 AppConfig 对齐）
4. 确认 `pipeline/runner.py` 调用 embed 时传入 `AppConfig.jpeg_quality`

**验收**：embed 输出 JPEG 质量与 AppConfig.jpeg_quality 一致。

#### S2-7 httpx client 复用

**问题**：`manga_translator/web/routes/config.py:380,397,470` 的测试连接端点每次新建 httpx client，未复用 `core/translator.py:233` 的 `_ensure_client` 模式。

**方案**：
1. `config.py` 的 `test_ollama` / `test_translation_backend` 改为复用 translator 实例的 `health_check()` 方法
2. 若 translator 实例化代价高，抽公共 `httpx_client` 工具函数复用连接池

**验收**：测试连接端点不再每次新建 client。

#### S2-8 comic_text_detector 全局 warnings 局部化

**问题**：`manga_translator/core/comic_text_detector/utils/db_utils.py:8` 的 `warnings.filterwarnings('ignore')` 在 import 时全局禁用 warnings，影响整个进程。

**方案**：
1. 将 `warnings.filterwarnings('ignore')` 移到函数内，用 `with warnings.catch_warnings():` 上下文管理器局部禁用
2. 或用 `warnings.simplefilter('ignore')` 在特定函数调用前后设置

**验收**：import comic_text_detector 后，进程级 warnings 配置不受影响。

#### S2-9 魔法数提取

**问题**：多处硬编码魔法数：
- `manga_translator/web/app.py:74,78`：`max_workers=2`
- `manga_translator/web/routes/fs.py:86`：`"CDEFGHIJKLMNOPQRSTUVWXYZ"` 盘符遍历
- `manga_translator/core/translator.py:252` / `config.py:380,397,470`：`timeout=5.0`

**方案**：
1. `config.py` 新增 `task_max_workers: int = 2`、`http_timeout: float = 5.0`
2. `app.py` 改为 `TaskManager(max_workers=config.task_max_workers)`
3. `fs.py` 改为 `import string; string.ascii_uppercase`
4. 所有 `timeout=5.0` 改为 `timeout=config.http_timeout`

**验收**：grep `max_workers=2` / `timeout=5.0` / `CDEFGHIJKLMNOPQRSTUVWXYZ` 无硬编码。

### 批次 4：S3 低优先级（5 项）

#### S3-1 build_project_tree 位置说明

**问题**：`build_project_tree` 放在 storage 层，更像 application 层职责。

**方案**：保留在 storage 层（避免大规模移动），在函数 docstring 注明"严格来说属 application 层职责，当前放在 storage 层便于与 project_store 协同"。

**验收**：docstring 说明清晰。

#### S3-2 Project 类业务逻辑

**问题**：`manga_translator/models/project.py:258-352` 的 `add_block` / `add_block_with_reorder` / `_resolve_block_id` 包含编号解析、重排等业务规则。

**方案**：本轮不拆分（风险大于收益），在 docstring 注明"BlockId 解析逻辑较重，未来可拆出 BlockIdService"。

**验收**：docstring 说明清晰。

#### S3-3 main.py 入口重复

**问题**：`manga_translator/main.py` 与 `manga_translator/__main__.py` 内容完全相同。

**方案**：删除 `main.py`，保留 `__main__.py`（供 `python -m manga_translator` 调用）。确认无代码 import `manga_translator.main`。

**验收**：`python -m manga_translator` 正常运行。

#### S3-4 局部常量集中

**问题**：`web/tasks.py:427` 的 `_BATCH_POLL_INTERVAL_SECONDS = 0.5` / `config.py:83` 的 `_MAX_WEB_ROOTS = 20` 等局部常量分散。

**方案**：将可配置的常量提到 `config.py`（如 `batch_poll_interval`、`max_web_roots`），保留真正私有的常量在原文件。

**验收**：可配置常量在 config.py 中。

#### S3-5 空 __init__.py 清理

**问题**：多个空 `__init__.py` 含误导性 docstring（如 `infrastructure/__init__.py` 描述不存在的层职责）。

**方案**：
1. `infrastructure/__init__.py`：已在 S1-2 处理
2. 其他空 `__init__.py`：保留或删除误导性 docstring

**验收**：无误导性 docstring。

## 测试策略

### 原则
- **每个修复 TDD**：先确认现有测试覆盖，修改后跑相关模块测试
- **不破原则**：任何修改不得破坏现有测试
- **分层执行**：日常跑相关模块，批次完成后跑全量

### 测试命令
```bash
# 日常（相关模块）
pytest -q --tb=line tests/<相关模块>

# 批次完成（核心 + web）
pytest -q --tb=line tests/core tests/pipeline tests/storage tests/web tests/test_config.py

# 全量回归（发布前）
pytest -q --tb=line
```

### 前端验证
- ESM 拆分后必须跑 E2E：`pytest -q --tb=line tests/web/test_e2e_browser.py -v`
- CSS 拆分后手动检查页面渲染

## 提交策略

- **按修复项独立 commit**：每个 S0/S1/S2/S3 项一个 commit
- **commit message 格式**：`refactor(<scope>): <修复项描述>`
- **每个 commit 测试通过**：提交前跑相关模块测试
- **批次间可暂停**：4 个批次可分多次会话完成

## 验收标准

1. `grep -r "except Exception" manga_translator/` 无结果（或仅保留有充分注释的特例）
2. `grep -r "E:/work" manga_translator/ README.md AGENTS.md` 无结果
3. `manga_translator/storage/project_store.py` 不 import `web.schemas`
4. `manga_translator/web/routes/blocks.py` 无独立 `_ocr_instance`
5. `app.js` 拆分为 ≤5 个主模块，每个 ≤50KB
6. AGENTS.md 项目结构为 7 层
7. README 无 ultralytics 描述
8. `python -m pytest -q --tb=line` 全量通过
9. `pytest -q --tb=line tests/web/test_e2e_browser.py` E2E 全通过
10. `git status` 工作区干净（无未提交改动）

## 风险与缓解

| 风险 | 缓解 |
|------|------|
| projects.py 拆分后路由 URL 变化 | 拆分前后跑 web 测试 + E2E 验证 URL 不变 |
| tasks.py 拆分后 import 路径变化 | re-export 保持 API 兼容，grep 确认所有 import 点 |
| app.js ESM 拆分后前端崩溃 | 每个模块拆分后跑 E2E，逐步拆分非一次性 |
| conftest 提到顶层后 fixture 作用域变化 | 确认 session 级 fixture 不影响其他测试 |
| OCR 单例统一后线程安全问题 | 确认 get_detector_and_ocr() 有锁保护 |
