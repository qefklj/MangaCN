# 代码结构优化 spec（S1-3 / S2 / S3 审计修订版）

> **日期**：2026-07-23（审计修订）
> **范围**：S1-3 巨型文件拆分 + S2 代码质量 9 项 + S3 低优先级 5 项
> **方法**：基于 trae-remote-official:brooks-lint:brooks-audit 架构审计 + 逐行事实核实
> **背景**：原 spec（`2026-07-23-code-structure-optimization-design.md`）中 S0/S1-1/S1-2/S1-4/S1-5/S1-6 已完成并提交，剩余 S1-3/S2/S3 共 15 项。原 spec 存在行号过时、文件大小不准、描述错误等问题，导致 subagent 指令偏差。本修订版逐项核实真实事实后重写。

## 审计方法

采用 brooks-audit 六步流程：
1. 模块依赖图（Mermaid）
2. 依赖紊乱扫描
3. 领域模型扭曲扫描
4. 其余四类风险（知识重复/偶然复杂度/变更传播/认知过载）
5. 可测试性接缝评估
6. Conway 定律检查（单人项目，跳过）

每项修复方案前附「事实核实」小节，记录真实的行号、文件大小、函数名、符号位置，subagent 据此操作即可，无需二次探查。

---

## 模块依赖图

```mermaid
graph TD
  subgraph CLI
    cli[cli/main.py 462行]
  end
  subgraph Web
    app[web/app.py 181行]
    projects[routes/projects.py 1035行]
    blocks[routes/blocks.py 401行]
    config_rt[routes/config.py 561行]
    fs[routes/fs.py 103行]
    images[routes/images.py]
    pages[routes/pages.py]
    tasks[web/tasks.py 698行]
    schemas[web/schemas.py 559行]
    deps[web/deps.py 70行]
  end
  subgraph Pipeline
    runner[pipeline/runner.py 492行]
    embed[pipeline/embed.py 639行]
    translate[pipeline/translate.py 227行]
    extract[pipeline/extract.py]
  end
  subgraph Core
    ocr[core/ocr.py]
    detector[core/detector.py]
    translator[core/translator.py 561行]
    api_translator[core/api_translator.py]
    image_optimizer[core/image_optimizer.py 271行]
    ctd[core/comic_text_detector 内嵌]
  end
  subgraph Storage
    project_store[storage/project_store.py 403行]
  end
  subgraph Models
    project_model[models/project.py 365行]
    text_block[models/text_block.py]
    tree[models/tree.py]
    stage[models/stage.py]
  end
  config[config.py 342行]
  exceptions[exceptions.py]

  cli --> config
  cli --> pipeline
  cli --> core
  cli --> storage
  app --> config
  app --> tasks
  app --> projects
  app --> blocks
  app --> config_rt
  app --> fs
  app --> images
  app --> pages
  projects --> tasks
  projects --> storage
  projects --> config
  projects --> pipeline
  projects --> core
  blocks --> tasks
  blocks --> storage
  blocks --> config
  blocks --> pipeline
  config_rt --> config
  config_rt --> core
  tasks --> pipeline
  tasks --> core
  tasks --> config
  runner --> core
  runner --> config
  runner --> storage
  runner --> models
  embed --> core
  embed --> storage
  translate --> core
  translate --> config
  project_store --> models
  project_store --> exceptions

  classDef critical fill:#ff6b6b,stroke:#c92a2a,color:#fff
  classDef warning fill:#ffd43b,stroke:#e67700
  classDef clean fill:#51cf66,stroke:#2b8a3e,color:#fff

  class projects,tasks warning
  class cli,app,blocks,config_rt,fs,images,pages,schemas,deps,runner,embed,translate,extract,ocr,detector,translator,api_translator,image_optimizer,ctd,project_store,project_model,text_block,tree,stage,config,exceptions clean
```

**依赖方向**：web → pipeline → core → models；storage → models（S1-1 已修复反向依赖）。无循环依赖。

**审计结论**：
- 🟡 Warning：projects.py（1035 行，23 路由混合 6 类职责，变更传播热点）、tasks.py（698 行，TaskManager + BatchTaskManager + 模块级单例三套机制，认知过载）
- 其余模块职责单一，依赖方向清晰，无 Critical 发现

---

## S1-3 巨型文件拆分

### 事实核实（审计实测）

| 断言 | 原 spec | 实际 | 偏差 |
|------|---------|------|------|
| projects.py 行数 | 1050 | **1035** | -15 |
| projects.py 路由数 | 25 | **23**（@router 装饰器） | -2 |
| tasks.py 行数 | 698 | 698 | ✓ |
| tasks.py 结构 | TaskManager+BatchTaskManager+单例 | TaskManager(L136)+BatchTaskManager(L431)+模块级单例(L667-698)+get_detector_and_ocr(L676) | ✓ |

**projects.py 23 个路由真实分布（按行号）：**

| 类别 | 路由 | 行号 |
|------|------|------|
| 列表/详情 | `GET ""` `GET "/"` | 76, 77 |
| 批量 | `POST /batch/start` | 228 |
| 批量 | `GET /batch/{batch_id}` | 272 |
| 批量 | `POST /batch/{batch_id}/cancel` | 289 |
| 生命周期 | `POST /{leaf}/start` | 306 |
| 生命周期 | `POST /{leaf}/abort` | 354 |
| 生命周期 | `POST /{leaf}/extract` | 368 |
| 生命周期 | `DELETE /{leaf}` | 394 |
| 重做 | `POST /{leaf}/reextract` | 416 |
| 重做 | `POST /{leaf}/translate` | 499 |
| 重做 | `POST /{leaf}/embed` | 521 |
| 生命周期 | `POST /{leaf}/resume` | 540 |
| 生命周期 | `POST /{leaf}/approve` | 579 |
| 生命周期 | `GET /{leaf}/progress` | 593 |
| 阶段开关 | `PATCH /{leaf}/stage-switches` | 618 |
| 生命周期 | `POST /{leaf}/open-folder` | 657 |
| 重做 | `POST /{leaf}/reocr` | 696 |
| 重做 | `POST /{leaf}/retranslate` | 761 |
| 生命周期 | `GET /{leaf}/logs` | 816 |
| 生命周期 | `GET /{leaf}/...` (export 下载) | 848 |
| 无字版 | `PUT /{leaf}/reference-project` | 886 |
| 详情 | `GET /{leaf}` | 928 |

**路由注册关键约束**（web/app.py:110-132）：projects_router 含 `/{leaf:path}` 贪婪路由，**必须最后注册**，images_router/blocks_router 先注册。拆分后子路由器的注册顺序必须保持此约束。

### 修订方案

**projects.py 拆分**为 `web/routes/` 下 4 个子模块（按上表分类）：

1. `projects_lifecycle.py`：start/abort/extract/delete/resume/approve/progress/open-folder/logs/export-download/get-leaf（12 路由）
2. `projects_batch.py`：batch/start, batch/progress, batch/cancel（3 路由）
3. `projects_rework.py`：reextract/translate/embed/reocr/retranslate（5 路由）
4. `projects_reference.py`：reference-project（1 路由）
5. `projects.py` 保留为聚合入口：`from .projects_lifecycle import router as lifecycle_router` 等，re-export 所有子路由器；或 `web/app.py` 直接 include 4 个子路由器

**推荐方案**：`web/app.py` 直接 include 4 个子路由器（避免 projects.py 聚合层的间接性）。修改 `web/app.py:30` 的 `from .routes.projects import router as projects_router` 为：

```python
from .routes.projects_batch import router as projects_batch_router
from .routes.projects_lifecycle import router as projects_lifecycle_router
from .routes.projects_reference import router as projects_reference_router
from .routes.projects_rework import router as projects_rework_router
```

并在 `_register_routes` 中按顺序 include（lifecycle_router 含 `/{leaf:path}` 必须最后）。

**tasks.py 拆分**为 2 个文件：
1. `web/task_manager.py`：`TaskStatus`(L116) + `TaskManager`(L136) + `_run_pipeline`(L236) + `_run_embed`(L359) + 辅助函数 `_resolve_font`(L46)/`_resolve_stroke_params`(L63)/`_detach_log_handler`(L97)
2. `web/batch_task_manager.py`：`BatchTaskManager`(L431) + 模块级单例 `_detector_singleton`/`_ocr_singleton`(L667-672) + `get_detector_and_ocr`(L676) + `_BATCH_POLL_INTERVAL_SECONDS`(L428)
3. `web/tasks.py` 保留为 re-export 入口：`from .task_manager import *` + `from .batch_task_manager import *`，保持 `from manga_translator.web.tasks import TaskManager, TaskStatus, BatchTaskManager, get_detector_and_ocr` 兼容

**注意**：`get_detector_and_ocr` 放在 batch_task_manager.py 还是 task_manager.py？经核实，blocks.py(L35) 与 projects.py 均通过 `from ..tasks import get_detector_and_ocr` 导入。放在任一文件，tasks.py re-export 即可兼容。建议放 task_manager.py（与 OCR 单例语义更近）。

### 验收
- 拆分后所有 web 测试通过
- 路由 URL 不变（23 个路由全保留）
- `from manga_translator.web.tasks import TaskManager, TaskStatus, BatchTaskManager, get_detector_and_ocr` 仍可用
- `web/app.py` 路由注册顺序：batch/rework/reference 先于 lifecycle（lifecycle 含贪婪路由最后）

---

## S2 代码质量（9 项）

### S2-1 conftest 重复消除

**事实核实**：
- `tests/conftest.py`（124 行）**已存在**，含：`_reset_manga_translator_logger`(L17, autouse)、`tmp_leaf_folder`(L47)、`tmp_nested_root`(L59)、`sample_text_block`(L71)、`sample_project`(L89)、`available_font_path`(L115)
- `tests/web/conftest.py`（65 行）含：`test_root`(L13)、`client`(L32)、`client_no_root`(L48)
- `tests/integration/conftest.py`（73 行）含：`test_root`(L21)、`client`(L40)、`client_no_root`(L56)
- **重复确认**：web/conftest 与 integration/conftest 的三个 fixture 逻辑完全相同，仅 docstring 措辞略有差异

**修订方案**（修正原 spec「提到 tests/conftest.py」的模糊描述）：
1. 将 `test_root` / `client` / `client_no_root` 三个 fixture 追加到**已存在**的 `tests/conftest.py`（保留现有 6 个 fixture 不动）
2. `tests/web/conftest.py` 删除这三个 fixture，保留文件头 import（若有特有 fixture 则保留）
3. `tests/integration/conftest.py` 同上

**验收**：两个子 conftest 不再有 test_root/client/client_no_root，所有测试通过。

### S2-2 app.js 原生 ESM 拆分

**事实核实**：
- `manga_translator/web/static/app.js`：**4705 行 / 192 KB**（原 spec 说 188KB，偏差）
- 需确认 `project.html` / `index.html` / `settings.html` 的 `<script>` 标签当前写法

**修订方案**（不变，补充真实数据）：
1. 三个 HTML 的 `<script src="app.js">` 改为 `<script type="module" src="app.js">`
2. app.js 拆分为 `web/static/modules/` 下多个 ESM 模块（api.js / review-layout.js / project-tree.js / modals.js / polling.js / error-modal.js / utils.js）
3. app.js 保留为入口模块

**验收**：app.js 拆分为 ≤7 个主模块，每个 ≤50KB；E2E 测试通过；无全局变量污染。

### S2-3 style.css 拆分

**事实核实**：
- `manga_translator/web/static/style.css`：**2351 行 / 47.5 KB**（原 spec 仅说行数，准确）

**修订方案**（不变）：拆分为 base.css / layout.css / components.css / modals.css，`base.html` 按顺序引入。

**验收**：CSS 拆分后页面渲染不变。

### S2-4 translator 统一 with 语法

**事实核实（关键修正）**：
- `create_translator` 定义位置：`core/translator.py:523`
- `OllamaTranslator` 已实现 `__enter__`(L243) / `__exit__`(L246) / `close`(L238) / `health_check`(L249)
- **三个调用点全部未用 with 语法**（原 spec 称 blocks.py 是"with 范例"是**错的**）：

| 调用点 | 行号 | 当前写法 | 问题 |
|--------|------|----------|------|
| `pipeline/translate.py` | 140 | `translator = create_translator(config, token_counter=counter)` | 无 with，无 close（函数级作用域，依赖 GC） |
| `web/routes/projects.py` | 791 | `translator = create_translator(config)` + `finally: translator.close()`(L801) | finally+close，非 with |
| `web/routes/blocks.py` | 218 | `translator = create_translator(config)` + `finally: translator.close()`(L228) | finally+close，非 with |

**修订方案**：
1. `translate.py:140`：改为 `with create_translator(config, token_counter=counter) as translator:`，后续缩进块整体调整
2. `projects.py:789-801`：合并为 `with create_translator(config) as translator:`，删除 finally close
3. `blocks.py:216-228`：同上
4. 注意：translate.py 的 translator 创建在 try 块内（L135-140 是 config 构造的 try/except），with 语法需嵌套在 ConfigError except 之后，避免 with 吞掉 ConfigError

**验收**：grep `create_translator` 所有调用点均用 with 语法；translate/web 测试通过。

### S2-5 CLI 硬编码 host/port

**事实核实**：
- `cli/main.py:377`：`host: str = typer.Option("0.0.0.0", "--host", ...)`
- `cli/main.py:378`：`port: int = typer.Option(8000, "--port", ...)`
- `config.py:124`：`web_host: str = "127.0.0.1"`
- `config.py:125`：`web_port: int = 8000`
- **确认不一致**：CLI 默认 0.0.0.0（监听所有网卡，安全风险），AppConfig 默认 127.0.0.1

**修订方案**（不变）：`web` 命令默认值改为从 `load_config()` 读取，保留 `--host`/`--port` 覆盖能力。

**验收**：CLI 启动默认监听 127.0.0.1；`--host` 仍可覆盖。

### S2-6 JPEG 质量双源统一

**事实核实（补充遗漏项）**：
- `pipeline/embed.py:44`：`DEFAULT_JPEG_QUALITY = 100`
- `pipeline/embed.py:58`：`embed()` 签名 `jpeg_quality: int = DEFAULT_JPEG_QUALITY`
- `pipeline/embed.py:436`：`embed_block()` 签名 `jpeg_quality: int = DEFAULT_JPEG_QUALITY`
- `pipeline/embed.py:409`：注释"jpeg_quality 参数保留用于向后兼容，但实际输出固定使用最高质量"（JPEG 路径有特殊处理）
- `config.py:109`：`jpeg_quality: int = 95`
- `core/image_optimizer.py:61`：`OptimizerConfig.jpeg_quality: int = 95`（**原 spec 遗漏**）
- `cli/main.py:108`：`jpeg_quality=cfg.jpeg_quality`（CLI 已正确传配置）

**修订方案**：
1. `embed.py:44`：`DEFAULT_JPEG_QUALITY = 95`（与 AppConfig 对齐，原 100 改 95）
2. `embed()` / `embed_block()` 签名改为 `jpeg_quality: int | None = None`，函数体内 `if jpeg_quality is None: jpeg_quality = load_config().jpeg_quality`（或由调用方传入）
3. 确认 `pipeline/runner.py` 调用 embed 时传入 AppConfig.jpeg_quality
4. 注意 embed.py:409 的"固定最高质量"注释，确认逻辑是否冲突

**验收**：embed 输出 JPEG 质量与 AppConfig.jpeg_quality 一致；`DEFAULT_JPEG_QUALITY` 常量为 95。

### S2-7 httpx client 复用

**事实核实（补充遗漏项）**：
- `web/routes/config.py:380`：`httpx.get(f"{payload.url}/api/tags", timeout=5.0)`
- `web/routes/config.py:397`：`httpx.get(f"{url}/api/tags", timeout=5.0)`
- `web/routes/config.py:470`：`httpx.get(f"{url}/api/tags", timeout=5.0)`
- `core/translator.py:233`：`_ensure_client()` 方法（OllamaTranslator 内）
- `core/translator.py:252`：`resp = self._ensure_client().get(..., timeout=5.0)`
- `core/api_translator.py:136`：`resp = self._ensure_client().get(_OPENAI_MODELS_ENDPOINT, timeout=5.0)`（**原 spec 遗漏**）

**修订方案**：
1. `config.py` 的 test_ollama / test_translation_backend 改为复用 translator 实例的 `health_check()` 方法（OllamaTranslator L249 / OpenAICompatibleTranslator 应有对应方法）
2. 抽公共 `httpx_client` 工具函数复用连接池（可选）
3. api_translator.py:136 的 timeout 也纳入统一管理

**验收**：测试连接端点不再每次新建 client；grep `httpx.get` 在 config.py 无结果。

### S2-8 comic_text_detector 全局 warnings 局部化

**事实核实**：
- `core/comic_text_detector/utils/db_utils.py:8`：`warnings.filterwarnings('ignore')`（模块级，import 时执行）
- db_utils.py 共 701 行（内嵌第三方代码，改动需谨慎）

**修订方案**（不变）：将 `warnings.filterwarnings('ignore')` 移到函数内，用 `with warnings.catch_warnings():` 局部禁用。

**验收**：import comic_text_detector 后，进程级 warnings 配置不受影响。

### S2-9 魔法数提取

**事实核实（补充遗漏项）**：
- `web/app.py:74`：`TaskManager(max_workers=2)`
- `web/app.py:78`：`BatchTaskManager(..., max_workers=2)`
- `web/tasks.py:146`：`TaskManager.__init__(self, max_workers: int = 2)`（默认值）
- `web/tasks.py:447`：`BatchTaskManager.__init__(self, ..., max_workers: int = 2)`（默认值）
- `web/routes/fs.py:86`：`for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":`
- `core/translator.py:252`：`timeout=5.0`
- `core/api_translator.py:136`：`timeout=5.0`（**原 spec 遗漏**）
- `web/routes/config.py:380,397,470`：`timeout=5.0`
- `web/routes/config.py:83`：`_MAX_WEB_ROOTS = 20`（**原 spec 误标为 config.py，实际在 web/routes/config.py**）

**修订方案**：
1. `config.py` 新增 `task_max_workers: int = 2`、`http_timeout: float = 5.0`
2. `web/app.py:74,78`：改为 `TaskManager(max_workers=config.task_max_workers)`
3. `web/tasks.py:146,447`：默认值保留 2（构造函数兜底），app.py 传入配置值
4. `fs.py:86`：改为 `import string; for letter in string.ascii_uppercase:`（注意：原代码从 C 开始跳过 A/B，需确认是否故意——原串是 `CDEFGHIJKLMNOPQRSTUVWXYZ` 缺 A/B，`string.ascii_uppercase` 是 `ABCD...Z` 含 A/B。**若非故意，用 ascii_uppercase；若故意跳过 A/B，需保留原串并加注释**）
5. 所有 `timeout=5.0` 改为 `timeout=config.http_timeout`（translator.py/api_translator.py/config.py 共 5 处）

**验收**：grep `max_workers=2` / `timeout=5.0` / `CDEFGHIJKLMNOPQRSTUVWXYZ` 在 manga_translator/ 下无硬编码（fs.py 盘符需单独确认）。

---

## S3 低优先级（5 项）

### S3-1 build_project_tree 位置说明

**事实核实**：`build_project_tree` 在 `storage/project_store.py`（已确认文件 403 行）。

**修订方案**（不变）：保留在 storage 层，docstring 注明"严格来说属 application 层职责，当前放在 storage 层便于与 project_store 协同"。

### S3-2 Project 类业务逻辑

**事实核实**：`models/project.py` 共 365 行。相关方法行号：
- `add_block`(L198) / `_resolve_block_id`(L259) / `add_block_with_reorder`(L292) / `remove_block`(L354) / `block_by_id`(L180) / `update_block`(L188)
- 业务逻辑集中在 L198-354（原 spec 说 258-352，范围偏小，实际从 198 开始）

**修订方案**（不变）：本轮不拆分，docstring 注明"BlockId 解析逻辑较重，未来可拆出 BlockIdService"。

### S3-3 main.py 入口重复

**事实核实（关键修正）**：
- `manga_translator/main.py`：**10 行**，docstring 详述"支持两种调用方式"
- `manga_translator/__main__.py`：**5 行**，docstring 简短"支持 python -m manga_translator 调用"
- 两者逻辑相同（`from .cli.main import app` + `app()`），但 **docstring 不同，并非"内容完全相同"**（原 spec 描述错误）

**修订方案**：
1. 删除 `main.py`（冗余），保留 `__main__.py`（供 `python -m manga_translator` 调用）
2. grep 确认无代码 `import manga_translator.main`（`from manga_translator.main import app` 形式）
3. 若有外部引用 main.py，改为引用 `manga_translator.cli.main`

**验收**：`python -m manga_translator` 正常运行；无 `import manga_translator.main`。

### S3-4 局部常量集中

**事实核实（修正位置）**：
- `web/tasks.py:428`：`_BATCH_POLL_INTERVAL_SECONDS = 0.5`（原 spec 说 427，偏差 1 行）
- `web/routes/config.py:83`：`_MAX_WEB_ROOTS = 20`（**原 spec 误标为 config.py，实际在 web/routes/config.py**）

**修订方案**：
1. 将可配置常量提到 `config.py`：`batch_poll_interval: float = 0.5`、`max_web_roots: int = 20`
2. `web/tasks.py:428` 改为读取配置
3. `web/routes/config.py:83` 改为读取配置
4. 保留真正私有的常量在原文件

**验收**：可配置常量在 config.py 中；原位置改为引用配置。

### S3-5 空 __init__.py 清理

**事实核实**：`infrastructure/__init__.py` 已在 S1-2 处理。其他空 `__init__.py` 需扫描确认。

**修订方案**（不变）：扫描所有 `__init__.py`，删除误导性 docstring。

---

## 测试策略

### 分层执行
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
- 按修复项独立 commit，message 格式：`refactor(<scope>): <描述>`
- 每个 commit 测试通过
- 批次间可暂停

## 验收标准

1. `projects.py` 拆分为 4 子模块 + 聚合，23 路由 URL 不变
2. `tasks.py` 拆分为 task_manager.py + batch_task_manager.py + re-export，import 兼容
3. `create_translator` 3 调用点全用 with 语法
4. `DEFAULT_JPEG_QUALITY` = 95，与 AppConfig 对齐
5. CLI 默认监听 127.0.0.1
6. grep `max_workers=2` / `timeout=5.0` / `CDEFGHIJKLMNOPQRSTUVWXYZ` 无硬编码
7. app.js 拆分为 ≤7 个 ESM 模块
8. `main.py` 已删除，`python -m manga_translator` 正常
9. conftest 三个 fixture 提到 tests/conftest.py
10. `pytest -q --tb=line` 全量通过
11. `git status` 工作区干净

## 风险与缓解

| 风险 | 缓解 |
|------|------|
| projects.py 拆分后路由 URL 变化 | 拆分前后跑 web 测试 + E2E 验证 23 路由不变 |
| tasks.py 拆分后 import 路径变化 | re-export 保持 API 兼容，grep 确认所有 import 点 |
| app.js ESM 拆分后前端崩溃 | 每个模块拆分后跑 E2E，逐步拆分非一次性 |
| translate.py with 语法改变缩进块 | 仔细调整 try/except 嵌套，ConfigError 不被 with 吞掉 |
| fs.py 盘符 A/B 跳过是否故意 | 拆分前确认 git blame 原因，非故意则用 ascii_uppercase |
| conftest 提到顶层后 fixture 作用域 | 确认 session 级 fixture 不影响其他测试 |
