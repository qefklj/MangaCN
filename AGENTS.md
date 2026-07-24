# AGENTS.md

可视情况选择pwsh7或bash7作为默认shell。
## 项目结构（manga_translator 包布局）

```
manga_translator/
├── cli/            # CLI 入口（typer 命令）
├── core/           # 核心业务：OCR、翻译、图像优化、文字渲染；comic_text_detector 内嵌于此
├── infrastructure/ # 预留层：未来用于封装外部服务适配器；当前外部调用直接在 core 层实现
├── models/         # 数据模型：Project / TextBlock / StageSwitch 等 dataclass
├── pipeline/       # 流水线编排：extract / translate / embed / export 各阶段
├── storage/        # 持久化：project.json 读写、项目树构建
└── web/            # Web 工作台：FastAPI 路由、模板、静态资源、任务管理
```

依赖方向：web → pipeline → core → models；storage 独立读写 project.json，不反向依赖 web。infrastructure 当前为预留占位层。

## 常用命令

```bash
# 环境
python -m venv .venv
.venv\Scripts\activate          # Windows
source .venv/bin/activate       # macOS/Linux
pip install -e ".[web,ocr,dev]"  # 安装 Web + OCR + 开发依赖

# 运行
python -m manga_translator       # CLI
manga-translator web             # Web 工作台（pip install -e . 注册的入口）

# 测试（推荐分层执行，减少临时文件与等待时间）
# 1) 快速冒烟：仅运行核心模块（约 300 个测试，秒级）
pytest -q --tb=line tests/core tests/pipeline tests/storage tests/test_config.py

# 2) 完整覆盖（含 web / 集成测试，约 600 个测试）
pytest -q --tb=line

# 3) 覆盖率报告（按需运行，不用于日常快速验证）
pytest -v --cov=manga_translator --cov-report=term

# 检查
ruff check manga_translator tests
black manga_translator tests
mypy manga_translator
```

## 任务接收：
接收到新任务时，按以下流程执行：
理解任务：分析任务需要执行的关键步骤。调用可用的插件和技能。
查询市场：根据步骤所需能力，查询 MCP市场和技能及插件市场是否有合适的资源能提升效率或质量。
反馈用户：以纯文字简洁列出推荐的 MCP / Skill 名称、一句话用途说明、是否建议安装。无合适资源时简要说明即可。
确认后安装：用户确认后再安装使用，不擅自引入依赖。

## 关键约定

- **中文思考**：请用中文展示你的思考过程和推理步骤‌。
- **添加新功能或原有功能逻辑修改**：同步修改Readme.md。
- **分层依赖**：严格遵守 web → pipeline → core → models 的方向；storage 不反向依赖 web。infrastructure 当前为预留层。
- **配置管理**：用 dataclass + TOML（`config.toml`）加载，生成类型安全的配置对象（`manga_translator/config.py`）。配置来源优先级：CLI/Web 显式参数 > 工作区 `.manga_translator.toml` > 用户目录 `~/.manga_translator/config.toml` > 内置默认值。
- **数据库访问**：本项目无数据库，项目状态持久化通过 `storage/project_store.py` 读写 `project.json`。
- **外部调用**：当前直接在 core 层实现（OCR 用 manga-ocr、翻译用 Ollama/OpenAI 兼容 API、图像优化用外部工具 subprocess）。未来可抽到 infrastructure 层。
- **测试**：采用分层测试策略，避免每次本地修改都跑全量测试导致临时文件堆积与反馈延迟。
  - **日常修改**：仅运行与本次改动相关的单元测试（如 `pytest -q --tb=line tests/相关模块`），确保修改点行为不变。
  - **核心流程/发布前**：运行全量测试（`pytest -q --tb=line`），验证端到端业务流程。
  - **覆盖率目标**：核心模块长期保持 ≥80% 覆盖率，作为 CI/发布前门槛；不强制要求每次本地修改都跑全量覆盖率报告。
- **临时文件管理**：`pyproject.toml` 已配置 `tmp_path_retention_policy = "none"`，确保每次测试会话结束后立即清理临时目录。应用代码必须用 `tempfile.TemporaryDirectory` / `tempfile.NamedTemporaryFile` 等上下文管理器确保自动清理。
- **提交信息**：遵循约定式提交（feat: / fix: / refactor: 等）。
- **文档**：编写清晰的文档，包括项目介绍、使用说明、API 文档等。
- **版本控制**：使用 git 进行版本控制，遵循 git-flow 工作流。
- **禁止兜底**：不允许在代码中使用 `except Exception as e` 等兜底处理，遇到难以解决问题向用户反馈寻求意见。
- **可维护性**：编写易于理解和维护的代码，使用设计模式提高代码的可复用性和可扩展性。

## 临时文件管理
- **永久删除**：所有临时文件（包括测试用）在完成任务后永久删除，不得放入回收站。
- **pytest 临时文件**：pyproject.toml 已配置 `tmp_path_retention_policy = "none"`，确保每次测试会话结束后立即清理临时目录。
- **测试中避免不必要的文件创建**：`test_root` fixture 创建 4 张 JPEG 图片供测试使用，新增 fixture 时应评估是否可复用已有 fixture 而非创建新文件。
- **应用代码临时文件**：不得在代码中使用 `tempfile.mkstemp` / `tempfile.mkdtemp` 等创建临时文件后不清理。必须用 `tempfile.TemporaryDirectory` / `tempfile.NamedTemporaryFile` 等上下文管理器确保自动清理，或使用 `try/finally` 手动清理。
- **日志文件**：`setup_logging()` 创建的 FileHandler 日志文件位于项目 `.manga_translator/` 目录下，测试中 `_reset_manga_translator_logger` autouse fixture 会在每个测试后清理 handler，避免文件句柄泄漏。
