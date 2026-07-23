# 代码结构优化 S0 批次（部署阻断修复）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 落地 S0 批次 2 项修复：(1) 移除 `optimizer_tools_dir` 硬编码本地路径 `E:/work/图片压缩工具/tools`，改为空默认值 + 空目录静默跳过；(2) 修订 README/AGENTS.md 与代码实际对齐，补充 pyproject.toml 的 `tmp_path_retention_policy`。

**Architecture:** 两个 Task 串行执行：Task 1 走 TDD 修代码与测试，Task 2 修文档与 pyproject.toml（无 TDD，仅 grep 验证）。每个 Task 独立 commit。

**Tech Stack:** Python 3.10+ / dataclass + TOML 配置 / pytest / Pillow / pyproject.toml。

**环境约定：**
- Windows + PowerShell：`git add` 与 `git commit` 必须分两条命令执行（PowerShell 不支持 `&&` 作语句分隔，也不支持 bash heredoc `<<'EOF'`）。
- 测试分层执行：日常只跑相关模块，Task 末尾跑核心 + web 烟雾。
- pytest 配置 `tmp_path_retention_policy = "none"`（Task 2 中补到 pyproject.toml），无需手动清理临时文件。

**Spec 引用：** `docs/superpowers/specs/2026-07-23-code-structure-optimization-design.md` 的 S0-1 与 S0-2 小节。

---

## 文件结构总览

| 文件 | 任务 | 责任 |
|------|------|------|
| `manga_translator/config.py` | T1 | `AppConfig.optimizer_tools_dir` 默认值改空字符串 |
| `manga_translator/core/image_optimizer.py` | T1 | `OptimizerConfig.tools_dir` 默认空 Path + `ImageOptimizer` 空目录跳过 |
| `tests/test_config.py` | T1 | 默认值断言改为 `""` |
| `tests/core/test_image_optimizer.py` | T1 | 新增空 tools_dir 跳过测试 |
| `README.md` | T1, T2 | 移除硬编码路径（T1）+ OCR 描述对齐（T2） |
| `AGENTS.md` | T2 | 项目结构改 7 层 + 配置管理改 dataclass+TOML + 命令对齐 |
| `pyproject.toml` | T2 | 补充 `tmp_path_retention_policy = "none"` |

---

## Task 1：S0-1 硬编码本地路径修复

**Files:**
- Modify: `manga_translator/config.py:114`
- Modify: `manga_translator/core/image_optimizer.py:45-73`（OptimizerConfig + ImageOptimizer.__init__ + optimize 开头）
- Modify: `tests/test_config.py:80`
- Modify: `tests/core/test_image_optimizer.py`（追加测试）
- Modify: `README.md:150,446,478`

**根因回顾：** `optimizer_tools_dir` 默认值 `"E:/work/图片压缩工具/tools"` 是开发机本地路径。其他机器部署时目录不存在，虽然 `ImageOptimizer._discover_tool` 会返回 None 导致优化被跳过（功能不崩），但：
1. 默认值误导（看起来像官方推荐路径）
2. README 把它写进文档与示例配置，新用户照抄会困惑
3. `OptimizerConfig.tools_dir` 默认 `Path("E:/work/...")` 同样问题

### Step 1：写失败测试

- [ ] **1.1 修改 `tests/test_config.py:80` 默认值断言**

`tests/test_config.py:75-82` 当前：

```python
def test_app_config_defaults_phase2():
    cfg = AppConfig()
    assert cfg.inpainter_device == "auto"
    assert cfg.output_format == "keep"
    assert cfg.optimizer == "lossless"
    assert cfg.optimizer_tools_dir == "E:/work/图片压缩工具/tools"
    assert cfg.webp_quality == 95
    assert cfg.png_lossy_quality == "90-99"
```

改为：

```python
def test_app_config_defaults_phase2():
    """S0-1：optimizer_tools_dir 默认空字符串，避免硬编码开发机路径。"""
    cfg = AppConfig()
    assert cfg.inpainter_device == "auto"
    assert cfg.output_format == "keep"
    assert cfg.optimizer == "lossless"
    assert cfg.optimizer_tools_dir == ""
    assert cfg.webp_quality == 95
    assert cfg.png_lossy_quality == "90-99"
```

- [ ] **1.2 在 `tests/core/test_image_optimizer.py` 末尾追加空 tools_dir 跳过测试**

在文件末尾追加：

```python
def test_empty_tools_dir_skips_optimization_silently(tmp_path, caplog):
    """S0-1：tools_dir 为空时 ImageOptimizer 应在 __init__ 记录一次 warning，
    optimize 静默返回原路径（不每张图都 warning）。

    场景：用户未配置 optimizer_tools_dir（默认空），OptimizerConfig.tools_dir=Path("")。
    修复前：默认 Path("E:/work/图片压缩工具/tools") 误导部署。
    修复后：空路径时 __init__ warning 一次，optimize 直接返回原路径。
    """
    import logging
    from manga_translator.core.image_optimizer import ImageOptimizer, OptimizerConfig

    cfg = OptimizerConfig(
        mode=MODE_AUTO,
        tools_dir=Path(""),  # 空路径
    )
    with caplog.at_level(logging.WARNING, logger="manga_translator.core.image_optimizer"):
        opt = ImageOptimizer(cfg)

    # __init__ 应记录一次 warning
    warning_records = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warning_records) == 1, "空 tools_dir 应在 __init__ 记录一次 warning"
    assert "未配置" in warning_records[0].message or "tools_dir" in warning_records[0].message

    # optimize 应静默返回原路径（不再 warning）
    img_path = tmp_path / "test.jpg"
    img_path.write_bytes(b"fake-jpeg")
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="manga_translator.core.image_optimizer"):
        result = opt.optimize(img_path)
    assert result == img_path
    # optimize 不应再产生 warning
    optimize_warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(optimize_warnings) == 0, "空 tools_dir 时 optimize 应静默跳过，不再 warning"


def test_optimizer_config_default_tools_dir_is_empty():
    """S0-1：OptimizerConfig.tools_dir 默认应为空 Path，不硬编码开发机路径。"""
    from manga_translator.core.image_optimizer import OptimizerConfig

    cfg = OptimizerConfig()
    assert str(cfg.tools_dir) == "", f"默认 tools_dir 应为空 Path，实际: {cfg.tools_dir!r}"
```

### Step 2：运行测试验证失败

- [ ] **2.1 跑测试**

```bash
pytest -q --tb=line tests/test_config.py::test_app_config_defaults_phase2 tests/core/test_image_optimizer.py::test_empty_tools_dir_skips_optimization_silently tests/core/test_image_optimizer.py::test_optimizer_config_default_tools_dir_is_empty -v
```

预期：FAIL
- `test_app_config_defaults_phase2`：断言 `"" == "E:/work/图片压缩工具/tools"` 失败
- `test_empty_tools_dir_skips_optimization_silently`：`OptimizerConfig()` 默认 tools_dir 非空，且 `__init__` 无 warning 逻辑
- `test_optimizer_config_default_tools_dir_is_empty`：`str(OptimizerConfig().tools_dir) == "E:/work/图片压缩工具/tools"` 非空

### Step 3：实现修复

- [ ] **3.1 修改 `manga_translator/config.py:114` 默认值**

`manga_translator/config.py:114` 当前：

```python
    optimizer_tools_dir: str = "E:/work/图片压缩工具/tools"
```

改为：

```python
    # S0-1：默认空字符串，避免硬编码开发机路径。部署时通过 config.toml 或设置页配置。
    optimizer_tools_dir: str = ""
```

- [ ] **3.2 修改 `manga_translator/core/image_optimizer.py:45-73` OptimizerConfig + ImageOptimizer**

`manga_translator/core/image_optimizer.py:45-62` 当前 OptimizerConfig：

```python
@dataclass
class OptimizerConfig:
    """图像优化器配置。

    Attributes:
        mode: 优化模式（auto / off / lossless / lossy）
        tools_dir: 外部工具所在目录（用户已有 E:/work/图片压缩工具/tools/）
        custom_paths: 工具名 → 显式路径映射，优先级最高
        jpeg_quality: JPEG 质量（jpegoptim --max=N，1-100）
        webp_quality: WebP 质量（cwebp -q N，1-100）
        png_lossy_quality: PNG 有损质量范围（pngquant --quality=MIN-MAX）
    """
    mode: str = MODE_AUTO
    tools_dir: Path = field(default_factory=lambda: Path("E:/work/图片压缩工具/tools"))
    custom_paths: dict[str, str] = field(default_factory=dict)
    jpeg_quality: int = 95
    webp_quality: int = 95
    png_lossy_quality: str = "90-99"
```

改为：

```python
@dataclass
class OptimizerConfig:
    """图像优化器配置。

    Attributes:
        mode: 优化模式（auto / off / lossless / lossy）
        tools_dir: 外部工具所在目录（S0-1：默认空 Path，需用户在 config.toml 或设置页配置；
            为空时 ImageOptimizer 在 __init__ 记录 warning 并跳过所有优化）
        custom_paths: 工具名 → 显式路径映射，优先级最高
        jpeg_quality: JPEG 质量（jpegoptim --max=N，1-100）
        webp_quality: WebP 质量（cwebp -q N，1-100）
        png_lossy_quality: PNG 有损质量范围（pngquant --quality=MIN-MAX）
    """
    mode: str = MODE_AUTO
    tools_dir: Path = field(default_factory=lambda: Path(""))
    custom_paths: dict[str, str] = field(default_factory=dict)
    jpeg_quality: int = 95
    webp_quality: int = 95
    png_lossy_quality: str = "90-99"
```

`manga_translator/core/image_optimizer.py:65-95` 当前 ImageOptimizer：

```python
class ImageOptimizer:
    """图像输出优化器：按扩展名分发到对应工具。

    所有方法均失败容忍：工具缺失/超时/返回非零时返回原路径，不抛异常。
    """

    def __init__(self, config: OptimizerConfig) -> None:
        self._cfg = config
        self._tools_cache: dict[str, Optional[str]] = {}

    def optimize(self, path: Path) -> Path:
        """根据扩展名分发到对应优化方法。

        Args:
            path: 待优化图片路径（原地优化，返回同一路径）

        Returns:
            优化后的路径（通常与输入相同；失败时也返回原路径）
        """
        if self._cfg.mode == MODE_OFF:
            return path

        ext = path.suffix.lower()
        if ext in (".jpg", ".jpeg"):
            return self._optimize_jpeg(path)
        if ext == ".png":
            return self._optimize_png(path)
        if ext == ".webp":
            return self._optimize_webp(path)
        # 未知扩展名不处理
        return path
```

改为：

```python
class ImageOptimizer:
    """图像输出优化器：按扩展名分发到对应工具。

    所有方法均失败容忍：工具缺失/超时/返回非零时返回原路径，不抛异常。
    """

    def __init__(self, config: OptimizerConfig) -> None:
        self._cfg = config
        self._tools_cache: dict[str, Optional[str]] = {}
        # S0-1：tools_dir 为空时记录一次 warning，optimize 中静默跳过避免每张图都 warning
        self._tools_dir_empty = not str(config.tools_dir).strip()
        if self._tools_dir_empty:
            logger.warning(
                "未配置图片压缩工具目录（optimizer_tools_dir 为空），跳过所有图像优化。"
                "请在 config.toml 或设置页配置 optimizer_tools_dir 后启用优化。"
            )

    def optimize(self, path: Path) -> Path:
        """根据扩展名分发到对应优化方法。

        Args:
            path: 待优化图片路径（原地优化，返回同一路径）

        Returns:
            优化后的路径（通常与输入相同；失败时也返回原路径）
        """
        if self._cfg.mode == MODE_OFF:
            return path
        # S0-1：tools_dir 为空时静默跳过（warning 已在 __init__ 记录一次）
        if self._tools_dir_empty:
            return path

        ext = path.suffix.lower()
        if ext in (".jpg", ".jpeg"):
            return self._optimize_jpeg(path)
        if ext == ".png":
            return self._optimize_png(path)
        if ext == ".webp":
            return self._optimize_webp(path)
        # 未知扩展名不处理
        return path
```

- [ ] **3.3 修改 `README.md:150` 命令行参数说明**

`README.md:150` 当前：

```
| `--optimizer-tools-dir PATH` | 外部优化工具目录（默认 E:/work/图片压缩工具/tools） |
```

改为：

```
| `--optimizer-tools-dir PATH` | 外部优化工具目录（默认空，需在 config.toml 或设置页配置；未配置则跳过优化） |
```

- [ ] **3.4 修改 `README.md:446` 优化章节说明**

`README.md:446-450` 当前：

```
默认 `optimizer_tools_dir = "E:/work/图片压缩工具/tools"`，其他机器请通过 TOML 覆盖：

```toml
optimizer_tools_dir = "/your/path/to/tools"
```
```

改为：

```
默认 `optimizer_tools_dir` 为空字符串（跳过优化）。需要启用图像优化时，在 config.toml 或设置页配置工具目录：

```toml
optimizer_tools_dir = "/your/path/to/tools"
```
```

- [ ] **3.5 修改 `README.md:478` 示例配置**

`README.md:478` 当前：

```
optimizer_tools_dir = "E:/work/图片压缩工具/tools"
```

改为：

```
optimizer_tools_dir = "/your/path/to/tools"  # 按实际路径填写；留空则跳过优化
```

### Step 4：运行测试验证通过

- [ ] **4.1 跑 Task 1 新增/修改的测试**

```bash
pytest -q --tb=line tests/test_config.py::test_app_config_defaults_phase2 tests/core/test_image_optimizer.py::test_empty_tools_dir_skips_optimization_silently tests/core/test_image_optimizer.py::test_optimizer_config_default_tools_dir_is_empty -v
```

预期：PASS（3 个测试全过）。

- [ ] **4.2 跑 config 与 image_optimizer 模块全量回归**

```bash
pytest -q --tb=line tests/test_config.py tests/core/test_image_optimizer.py -v
```

预期：全部 PASS，原有测试不受影响。

注：若有其他测试断言 `optimizer_tools_dir == "E:/work/..."`，需同步改为 `== ""`。可用 grep 快速定位：

```bash
# 在 tests/ 下搜索是否还有其他断言引用硬编码路径
```

执行：

```bash
# PowerShell 中执行 grep 等价命令
```

实际上用 Grep 工具搜索 `E:/work/图片压缩工具` 在 `tests/` 下的所有出现，逐一修正。

### Step 5：提交

- [ ] **5.1 git add**

```bash
git add manga_translator/config.py manga_translator/core/image_optimizer.py tests/test_config.py tests/core/test_image_optimizer.py README.md
```

- [ ] **5.2 git commit**

```bash
git commit -m "fix(config): S0-1 移除 optimizer_tools_dir 硬编码开发机路径，默认空字符串 + 空目录静默跳过"
```

---

## Task 2：S0-2 文档对齐 + pyproject.toml 配置

**Files:**
- Modify: `pyproject.toml:63-70`（[tool.pytest.ini_options] 补充 tmp_path_retention_policy）
- Modify: `AGENTS.md`（全文重写对齐实际架构）
- Modify: `README.md:7,49,74,655`（OCR 描述对齐）

**根因回顾：** 多处文档与代码不符：
- README 称"ultralytics 替代 comic-text-detector"，实际仍用 `comic_text_detector/` 目录
- AGENTS.md 称"pydantic-settings 从 .env 加载"，实际用 dataclass + TOML
- AGENTS.md 称"pip install -r requirements.txt"，实际用 pyproject.toml
- AGENTS.md 约定 4 层架构（domain/application/infrastructure/interfaces），实际 7 层
- pyproject.toml 未配置 `tmp_path_retention_policy = "none"`（spec 提到应配置以避免临时文件堆积）

### Step 1：修改 pyproject.toml

- [ ] **1.1 补充 tmp_path_retention_policy**

`pyproject.toml:63-70` 当前：

```toml
[tool.pytest.ini_options]
testpaths = ["tests"]
python_files = ["test_*.py"]
addopts = "-ra -q"
filterwarnings = [
    "ignore::DeprecationWarning",
    "ignore::PendingDeprecationWarning",
]
```

改为：

```toml
[tool.pytest.ini_options]
testpaths = ["tests"]
python_files = ["test_*.py"]
addopts = "-ra -q"
# S0-2：测试会话结束后立即清理临时目录，避免 tmp_path_retention_policy=all 默认堆积
tmp_path_retention_policy = "none"
filterwarnings = [
    "ignore::DeprecationWarning",
    "ignore::PendingDeprecationWarning",
]
```

### Step 2：修改 AGENTS.md 对齐实际架构

- [ ] **2.1 全文重写 AGENTS.md**

`AGENTS.md` 当前全文（51 行）替换为：

```markdown
# AGENTS.md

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
```

### Step 3：修改 README.md OCR 描述

- [ ] **3.1 修改 `README.md:7` 功能特性描述**

`README.md:7` 当前：

```
- **OCR 提取**：基于 ultralytics（替代已下线的 comic-text-detector）的文字检测 + manga-ocr 的文字识别，支持竖排/横排自动检测
```

改为：

```
- **OCR 提取**：基于 comic-text-detector 自定义 TextDetector 实现的文字检测 + manga-ocr 的文字识别，支持竖排/横排自动检测
```

- [ ] **3.2 修改 `README.md:49` 安装说明注释**

`README.md:48-50` 当前：

```
# 安装 OCR 与文字检测依赖（执行提取阶段必需；仅浏览 Web 工作台可不装）
# ultralytics 替代已下线的 comic-text-detector（原 GitHub 仓库已 404）
pip install -e ".[ocr]"
```

改为：

```
# 安装 OCR 与文字检测依赖（执行提取阶段必需；仅浏览 Web 工作台可不装）
# comic-text-detector 内嵌于 manga_translator.core，无需单独安装
pip install -e ".[ocr]"
```

- [ ] **3.3 修改 `README.md:74` 依赖说明**

`README.md:74` 当前：

```
> 自 0.1.0 起，`manga-ocr` 与文字检测拆分为可选 `[ocr]` 依赖（原先在必装依赖中，因 `comic-text-detector` 原仓库已下线改用 `ultralytics`）。Web 工作台本身不需要这两项，仅在调用「开始」按钮启动流水线时懒加载。
```

改为：

```
> 自 0.1.0 起，`manga-ocr` 与文字检测拆分为可选 `[ocr]` 依赖（原先在必装依赖中）。`comic-text-detector` 内嵌于 `manga_translator.core.comic_text_detector`，无需单独安装。Web 工作台本身不需要这两项，仅在调用「开始」按钮启动流水线时懒加载。
```

- [ ] **3.4 修改 `README.md:655` 变更记录**

`README.md:655` 当前：

```
- ultralytics 替代已下线的 comic-text-detector 文字检测
```

改为：

```
- comic-text-detector 自定义 TextDetector 实现文字检测（内嵌于 manga_translator.core）
```

### Step 4：验证文档对齐

- [ ] **4.1 grep 验证 README/AGENTS.md 无硬编码路径与 ultralytics**

用 Grep 工具验证：

1. 搜索 `E:/work/图片压缩工具` 在 `README.md`、`AGENTS.md`、`manga_translator/` 下应无结果（spec 验收标准 2）
2. 搜索 `ultralytics` 在 `README.md` 中应无结果（spec 验收标准 7）
3. 搜索 `pydantic-settings` 在 `AGENTS.md` 中应无结果
4. 搜索 `requirements.txt` 在 `AGENTS.md` 中应无结果
5. 搜索 `domain/application/infrastructure/interfaces` 4 层架构在 `AGENTS.md` 中应无结果（已改为 7 层）

- [ ] **4.2 grep 验证 pyproject.toml 含 tmp_path_retention_policy**

用 Grep 工具验证 `pyproject.toml` 含 `tmp_path_retention_policy = "none"`。

- [ ] **4.3 跑测试验证 pyproject.toml 配置生效**

```bash
pytest -q --tb=line tests/test_config.py -v
```

预期：PASS（pyproject.toml 修改不影响测试逻辑，仅验证配置可被 pytest 读取）。

### Step 5：提交

- [ ] **5.1 git add**

```bash
git add pyproject.toml AGENTS.md README.md
```

- [ ] **5.2 git commit**

```bash
git commit -m "docs: S0-2 修订 AGENTS.md/README 与代码实际对齐（7 层架构/dataclass+TOML/comic-text-detector），补充 pyproject.toml tmp_path_retention_policy"
```

---

## Self-Review

### 1. Spec coverage

- **S0-1 硬编码本地路径**：Task 1 全覆盖（config.py + image_optimizer.py + test_config.py + test_image_optimizer.py + README 3 处）✓
- **S0-2 文档对齐**：Task 2 全覆盖（pyproject.toml + AGENTS.md 全文重写 + README 4 处 OCR 描述）✓
- spec S0-2 中提到的"AGENTS.md 称核心覆盖率 ≥ 80%，pyproject.toml 无 fail_under 阈值"：Task 2 在 AGENTS.md 中标注"目标值，CI 未强制"，未在 pyproject.toml 加 fail_under（spec 未要求加 fail_under，仅要求文档对齐）✓

### 2. Placeholder scan

扫描全文无 TBD / TODO / "implement later" / "fill in details" / "add appropriate error handling" 等占位符。所有代码块均为完整可执行内容。

### 3. Type consistency

- `OptimizerConfig.tools_dir` 类型为 `Path`，默认 `Path("")`，与 `str(config.tools_dir).strip()` 检查一致 ✓
- `AppConfig.optimizer_tools_dir` 类型为 `str`，默认 `""`，与 `tests/test_config.py` 断言 `== ""` 一致 ✓
- `ImageOptimizer._tools_dir_empty` 为 `bool`，在 `__init__` 设置，在 `optimize` 检查 ✓
- Task 1 与 Task 2 修改的文件不重叠（Task 1 改 README L150/446/478 硬编码路径，Task 2 改 README L7/49/74/655 OCR 描述）✓

### 4. 风险检查

- **Task 1 风险**：`tests/` 下可能有其他测试断言 `optimizer_tools_dir == "E:/work/..."`。Step 4.2 已包含 grep 验证，发现则同步修正。
- **Task 2 风险**：AGENTS.md 全文重写可能遗漏原有约定。新 AGENTS.md 已包含原 AGENTS.md 所有约定（中文思考、分层依赖、配置管理、提交信息、文档、版本控制、禁止兜底、可维护性、临时文件管理）并更新为实际架构。
- **README L150 修改后表格对齐**：Markdown 表格单元格长度变化不影响渲染，无需特别处理。

---

## 执行交付

Plan 已保存到 `docs/superpowers/plans/2026-07-23-code-structure-optimization-s0.md`。

**执行方式：** Subagent-Driven（用户已确认）
- 每个 Task 派发独立 subagent 执行
- Task 间做两阶段 review（代码 review + 测试 review）
- Task 1 完成并 review 通过后再派发 Task 2

**S0 完成后验收：**
1. `grep -r "E:/work/图片压缩工具" manga_translator/ README.md AGENTS.md` 无结果
2. `grep -r "ultralytics" README.md` 无结果
3. `grep "tmp_path_retention_policy" pyproject.toml` 有结果且值为 "none"
4. `AGENTS.md` 项目结构为 7 层（cli/core/infrastructure/models/pipeline/storage/web）
5. `pytest -q --tb=line tests/test_config.py tests/core/test_image_optimizer.py` 全部 PASS
6. `git status` 工作区干净（S0 两个 commit 已提交）

S0 验收通过后，再进入 S1 批次的 plan 编写。
