# 漫画汉化工具 (manga-translator)

日文漫画本地化汉化工具：**OCR 提取 → Ollama 翻译 → 嵌字回填**，支持批量处理与本地 LLM。

## 功能特性

- **文字提取**：自动检测漫画气泡/文字区域并 OCR 识别日文（支持竖排/横排，可手动覆盖方向）
- **故事级翻译**：以叶子文件夹为单位，将所有图片文字一次性交给本地 Ollama 翻译；超出上下文窗口时自动「分块 + 前文摘要」保证连贯
- **嵌字回填**：将译文按原位置嵌入图片，自动适配气泡大小与排版方向，文字底部填白
- **批量处理**：递归发现嵌套目录中的所有叶子文件夹，独立处理互不干扰
- **断点续做**：每阶段状态写入 `project.json`，中断后可从上次位置继续
- **多修复后端**：支持 4 种修复后端（white 纯白填充零依赖 / lama_mpe 漫画文字擦除首选 / lama_large 复杂背景兜底 / manga 漫画线稿还原）
- **图像输出优化**：集成 jpegoptim/oxipng/pngquant/cwebp 外部工具，保留 ICC 色彩配置 + 4:4:4 色度采样，支持无损/有损/auto 多种优化策略
- **CLI + Web 双交互**：CLI 一键全流程 / 批处理；Web 工作台可视化校对（bbox 预览、译文编辑、校对检查点）

## 安装

### 环境要求

- Python 3.10+
- [Ollama](https://ollama.ai/) 本地服务（用于翻译）
- 可选：CUDA GPU（加速 OCR 与检测）

### 安装步骤

```bash
# 克隆仓库
git clone <repo-url>
cd 漫画汉化工具

# 安装核心依赖（Pillow / numpy / typer / httpx / pydantic / tomli-w 等，不含 OCR 与检测）
pip install -e .

# 安装 Web 工作台依赖（启动 Web 服务必需）
pip install -e ".[web]"

# 安装 OCR 与文字检测依赖（执行提取阶段必需；仅浏览 Web 工作台可不装）
# ultralytics 替代已下线的 comic-text-detector（原 GitHub 仓库已 404）
pip install -e ".[ocr]"

# 安装开发与测试依赖
pip install -e ".[dev]"

# 修复后端（按需选一）
pip install -e ".[onnx]"      # LaMa 系列修复后端（CPU 推理，52-200MB 权重）
pip install -e ".[gpu]"       # LaMa 系列 + GPU 加速（与 onnx 二选一）
pip install -e ".[manga]"     # manga_inpaintor 后端（需 PyTorch）
```

> 注：onnx 与 gpu 互斥，GPU 用户请改装 `[gpu]`；manga 后端独立于 LaMa 系列，可单独安装。
>
> 自 0.1.0 起，`manga-ocr` 与文字检测拆分为可选 `[ocr]` 依赖（原先在必装依赖中，因 `comic-text-detector` 原仓库已下线改用 `ultralytics`）。Web 工作台本身不需要这两项，仅在调用「开始提取与翻译」时懒加载。

### 准备 Ollama 模型

```bash
# 启动 Ollama 服务
ollama serve

# 拉取翻译模型（推荐 qwen2.5，兼顾速度与质量）
ollama pull qwen2.5:7b
```

### 准备字体

工具会按以下顺序查找 CJK 字体：

1. 配置文件中 `font_path` 指定的路径
2. 内置 `manga_translator/fonts/NotoSansCJKsc-Regular.otf`（需自行下载）
3. 系统 CJK 字体（Windows: 微软雅黑/simhei；macOS: PingFang；Linux: Noto CJK）

如需使用 Noto Sans CJK SC，从 [GitHub Releases](https://github.com/notofonts/noto-cjk/releases) 下载 `NotoSansCJKsc-Regular.otf` 放到 `manga_translator/fonts/`。

## 快速开始

### 一键全流程

```bash
# 单个叶子文件夹
manga-translator run /path/to/manga_folder

# 递归处理所有叶子文件夹（多章节批处理）
manga-translator run /path/to/manga_root --recursive
```

输出位于 `{叶子文件夹}/output/`，与原图同名。

### 分阶段执行

```bash
# 1. 提取（检测 + OCR）
manga-translator extract /path/to/manga_folder

# 2. 翻译（调用 Ollama）
manga-translator translate /path/to/manga_folder \
    --model qwen2.5:7b \
    --context-size 4096

# 3. 嵌字（修复 + 渲染）
manga-translator embed /path/to/manga_folder
```

分阶段执行便于在翻译后人工校对 `project.json` 中的译文，再执行嵌字。

### 校对检查点

```bash
# 单叶子文件夹：翻译完成后暂停在 awaiting_review，等待 Web 端校对通过再嵌字
manga-translator run /path/to/manga_folder --review-checkpoint
```

`--review-checkpoint` 用于「翻译 → 人工校对 → 嵌字」的人工介入工作流：翻译完成后项目状态置为 `awaiting_review`，跳过嵌字阶段；用户在 Web 工作台校对译文后，通过 Web 端「校对通过」触发嵌字。

> 注：`--review-checkpoint` 当前仅在单叶子文件夹模式（非 `--recursive`）生效；批处理模式下请通过 Web 工作台逐叶子触发。

### 常用选项

| 选项 | 说明 |
|---|---|
| `--orientation {auto,vertical,horizontal}` | 强制排版方向（默认 auto 自动检测） |
| `--ollama-url URL` | Ollama 服务地址（默认 http://localhost:11434） |
| `--model NAME` | LLM 模型名称（默认 qwen2.5:7b） |
| `--context-size N` | 上下文窗口大小 tokens（默认 4096） |
| `--inpainter {white,lama_mpe,lama_large,manga}` | 修复后端（默认 white） |
| `--device {auto,cuda,cpu}` | 修复后端推理设备（默认 auto） |
| `--output-format {keep,png,jpeg,webp}` | 输出图片格式（默认 keep 保留原格式） |
| `--optimizer {auto,off,lossless,lossy}` | 图像优化策略（默认 auto 无损优先） |
| `--optimizer-tools-dir PATH` | 外部优化工具目录（默认 E:/work/图片压缩工具/tools） |
| `--webp-quality INT` | WebP 输出质量 1-100（默认 95） |
| `--font PATH` | 字体文件路径 |
| `--recursive` | 递归处理所有叶子文件夹 |
| `--no-resume` | 忽略已有 project.json，从头开始 |
| `--review-checkpoint` | 翻译完成后暂停在校对检查点（stage=awaiting_review），等待 Web 端校对（仅单叶子模式生效） |
| `--verbose` | 详细日志输出 |

## 工作流

```
┌─────────────┐    ┌──────────────┐    ┌─────────────┐
│  1. EXTRACT │ -> │ 2. TRANSLATE │ -> │  3. EMBED   │
│ 检测+OCR    │    │ 分块+LLM翻译 │    │ 修复+嵌字   │
└─────────────┘    └──────────────┘    └─────────────┘
       ↓                  ↓                   ↓
   写 project.json   更新 translation     输出 output/
```

### 叶子文件夹结构

工具以「叶子文件夹」为单位处理。叶子定义：**不含子文件夹且至少有 1 张图片**的目录。

```
my_manga/
├── vol1/
│   ├── ch1/          ← 叶子文件夹
│   │   ├── page_001.jpg
│   │   ├── page_002.jpg
│   │   └── ...
│   └── ch2/          ← 叶子文件夹
│       └── ...
└── vol2/
    └── ch3/          ← 叶子文件夹
        └── ...
```

对 `my_manga/` 执行 `--recursive` 会自动发现 ch1、ch2、ch3 并独立处理。

### 项目状态文件

每个叶子文件夹下生成 `.manga_translator/project.json`：

```json
{
  "root_path": "/path/to/ch1",
  "stage": "embedded",
  "images": [
    {
      "path": "page_001.jpg",
      "blocks": [
        {
          "id": "blk_000_000",
          "bbox": [80, 100, 220, 140],
          "text": "こんにちは",
          "translation": "你好",
          "orientation": "horizontal",
          "status": "embedded"
        }
      ]
    }
  ]
}
```

可手动编辑此文件修正译文后重新执行 `embed` 阶段。

### 翻译分块策略

漫画可能数百页，文字量超出 LLM 上下文窗口。处理策略：

1. 用户在 CLI 通过 `--context-size` 指定上下文窗口大小
2. 若所有文字 ≤ 上下文的 80% → 单次翻译
3. 否则按图片顺序分块，每块 ≤ 上下文的 60%
4. 每块翻译完成后，LLM 生成约 200 字前文摘要，作为下一块的上下文

这保证了跨页对白、角色语气、术语的连贯性。

## Web 工作台

> **新手请先阅读 [小白指南](docs/web-workbench-guide.md)**：从安装到使用的完整图文教程。

Phase 3 提供 FastAPI Web 工作台，支持在浏览器中查看项目、启动流水线、人工校对 OCR 与译文、触发嵌字。

### 启动 Web 服务

```bash
manga-translator web
```

参数：
- `--root`（可选）：项目根目录；未指定时在浏览器内通过目录浏览器选择并持久化到用户配置
- `--host`：监听地址，默认 `0.0.0.0`
- `--port`：监听端口，默认 `8000`
- `--reload`：开发模式热重载

不指定 `--root` 时，首页显示「选择漫画目录」按钮，点击后弹出目录浏览器 modal 浏览文件系统。

启动后浏览器访问 `http://localhost:8000/` 即可看到项目列表（或首次进入时的引导卡片）。

### 首次使用流程

1. 安装 web extras：`pip install -e ".[web]"`
2. 启动服务：`manga-translator web`
3. 浏览器访问 `http://localhost:8000/`，首次进入会看到「选择漫画目录」引导卡片
4. 点击「选择漫画目录」按钮，在弹出的目录浏览器中选定漫画库根目录
5. 点击顶部「设置」链接配置 Ollama / 模型 / 字体等参数（详见[小白指南第 5 章](docs/web-workbench-guide.md#5-配置流水线参数)）
6. 在列表页选择项目，进入详情页
7. 点击「开始提取与翻译」按钮启动流水线
8. 翻译完成后页面自动暂停在校对点
9. 校对 OCR 文字与译文（点击缩略图查看 bbox 预览）
10. 点击「通过校对，开始嵌字」按钮触发嵌字
11. 嵌字完成后状态徽章变为 `embedded`

> **提示**：未安装 web extras 时执行 `manga-translator web` 会友好报错，请先 `pip install -e ".[web]"`。

### 独立运行模式

Phase 3.1 新增：`manga-translator web` 命令无需 `--root` 即可启动，用户在浏览器内完成全部操作：
- 选择漫画目录（通过目录浏览器 modal 浏览文件系统）
- 配置流水线参数（Ollama URL / 模型 / 字体 / 修复后端 / 输出格式等）
- 测试 Ollama 连通性与字体可加载性

选定的目录持久化到 `~/.manga_translator/config.toml` 的 `web_root` 字段，下次启动自动恢复。

### 校对流程

Web 工作台的核心价值是支持人工校对 OCR 与译文，避免错误译文被永久嵌入图片。

#### 1. 流程阶段指示器

项目详情页顶部有 4 步 Stepper（提取→翻译→校对→嵌字），当前阶段高亮脉冲动画，已完成阶段显示绿色对勾。

#### 2. 按钮状态机

按钮根据流水线状态自动切换：
- 空闲：显示「开始提取与翻译」「仅提取」「刷新」
- 运行中：显示「运行中...」「中止」「刷新」
- 暂停在校对点：显示「重新开始」「通过校对，继续下一阶段」「刷新」
- 完成/失败/中止：显示「重新开始」「刷新」

#### 3. bbox 可视化编辑

点击缩略图弹出 bbox 编辑器，Canvas 2D 渲染文字区域矩形框，支持：
- 拖拽四角手柄调整区域大小
- 拖拽矩形内部整体移动
- 释放鼠标自动 PATCH 保存新 bbox

#### 4. 翻译结果编辑

块表中每行包含：
- **复选框**：支持批量选择
- **缩略图**：80×80 预览，点击进入 bbox 编辑器
- **ID**：块唯一标识
- **图片**：所属图片路径
- **OCR 文字**：textarea 可编辑，支持多行
- **译文**：textarea 可编辑，支持多行
- **状态**：块当前状态徽章 + 保存状态指示器（黄/绿/红圆点）

编辑 textarea 后自动 debounce 800ms 保存，保存状态指示器显示 saving → saved → error。

#### 5. 批量操作

- 表头复选框全选/取消全选
- 选中后显示批量工具栏（"标记全部已校对" / "清空译文" / "取消选择"）
- 调用 `PATCH /api/projects/{leaf}/blocks` 批量端点

#### 6. 键盘快捷键

- **Tab**：跳转到下一个块编辑区
- **Ctrl+S**：强制保存当前编辑区
- **Esc**：关闭 modal

#### 7. OCR 校对模式

点击「OCR 校对模式」按钮进入左右分栏视图：
- 左侧：大图 canvas 叠加 bbox 框，当前块蓝色高亮
- 右侧：OCR 文字可编辑 + 保存状态 + 操作按钮
- **J** / **↓**：下一块，**K** / **↑**：上一块
- **R**：重新 OCR 当前块（裁剪原图 bbox → manga-ocr 重跑）
- **Ctrl+S**：保存当前块

#### 8. 仅提取

点击「仅提取」按钮只执行 OCR 检测与识别阶段，跳过翻译和嵌字，提取完成后可在 OCR 校对模式中人工校正。

#### 9. 嵌字前后对比

嵌字完成后，点击图片卡片上的「重新嵌字此图」可重新嵌字，拖拽分界线对比原图与嵌字后效果。

#### 10. 通过校对

所有块校对完成后，点击「通过校对，继续下一阶段」按钮触发嵌字阶段。
后端仅嵌字 `reviewed` 状态的块，`translated` 状态的块保留原图（不擦除不嵌字）。

#### 11. 嵌字完成

进度条填满 100% + 状态徽章变为 `embedded` + 显示「嵌字完成」提示。
嵌字后的图片保存在 `<leaf>/output/` 目录下。

> 截图后期补齐。

## 修复后端选择指南

| 后端 | 体积 | 速度(GPU/CPU) | 适用场景 | 依赖 |
|---|---|---|---|---|
| white | 0 | 瞬时 | 气泡白底文字，零依赖首选 | 无 |
| lama_mpe | 52MB | 1-2s / 5-15s | 漫画文字擦除首选（manga-image-translator 默认） | onnxruntime |
| lama_large | 200MB | 1-3s / 10-30s | 复杂背景兜底（big-lama 衍生） | onnxruntime |
| manga | ~100MB | 1-3s / 10-30s | 漫画线稿/网点还原（erika/manga_inpaintor） | torch |

**推荐**：默认 `white` 零依赖即可用；追求质量选 `lama_mpe`；复杂背景场景备选 `lama_large`；线稿还原能力强选 `manga`（需 torch）。

权重自动下载到 `.models/inpainting/` 目录，首次使用时联网拉取。

## 图像输出优化

集成外部工具压缩输出图片，保留画质同时减小体积。

### 优化策略（`--optimizer`）

| 模式 | PNG | JPEG | WebP |
|---|---|---|---|
| off | 不处理 | 不处理 | 不处理 |
| lossless | oxipng 无损 | 跳过（jpegoptim 是有损） | 跳过（cwebp 默认有损） |
| lossy | pngquant + oxipng | jpegoptim | cwebp |
| auto（默认） | oxipng 无损 | jpegoptim | cwebp |

### 工具配置

工具发现顺序（5 步）：

1. 配置文件 `optimizer_tools_dir` 显式指定
2. 系统 PATH（`shutil.which`）
3. `{tools_dir}/{name}.exe`（Windows）或 `{tools_dir}/{name}`（其他平台）
4. `{cwd}/tools/{name}.exe` 或 `{cwd}/tools/{name}`
5. 全部失败则跳过优化，不抛异常

默认 `optimizer_tools_dir = "E:/work/图片压缩工具/tools"`，其他机器请通过 TOML 覆盖：

```toml
optimizer_tools_dir = "/your/path/to/tools"
```

### 质量保障

- **ICC 色彩配置保留**：从原图读取 ICC profile，传递给 Pillow 保存
- **4:4:4 色度采样**：JPEG 使用 `subsampling=0`，避免动漫纯色边缘色差
- **alpha 通道预检**：RGBA/LA/P 模式跳过 jpegoptim（不支持 alpha）
- **失败容忍**：任何工具失败/超时返回原路径，不阻塞流程

## 配置

配置文件位于（按优先级）：

1. `./.manga_translator.toml`（工作区级）
2. `~/.manga_translator/config.toml`（用户级）

示例配置：

```toml
ollama_url = "http://localhost:11434"
ollama_model = "qwen2.5:7b"
context_size = 4096
orientation = "auto"
inpainter = "lama_mpe"
inpainter_device = "auto"
jpeg_quality = 95
output_format = "keep"
optimizer = "auto"
optimizer_tools_dir = "E:/work/图片压缩工具/tools"
webp_quality = 95
png_lossy_quality = "90-99"
```

通过 CLI 管理：

```bash
manga-translator config show
manga-translator config set ollama_model qwen2.5:14b
manga-translator config set context_size 8192 --target user
```

## 项目结构

```
manga_translator/
├── core/                  # 核心引擎（无 IO 副作用）
│   ├── detector.py        # comic-text-detector 封装
│   ├── ocr.py             # manga-ocr 封装
│   ├── translator.py      # Ollama 客户端 + 重试
│   ├── chunker.py         # 翻译分块 + 前文摘要策略
│   ├── text_renderer.py   # CJK 文字渲染（竖排/横排自适应）
│   ├── image_optimizer.py # 图像输出优化器（jpegoptim/oxipng/pngquant/cwebp）
│   └── inpainter/         # 修复后端
│       ├── base.py        # InpainterBackend 协议
│       ├── white.py       # 纯白填充（零依赖）
│       ├── _lama_base.py  # LaMa 共享基类
│       ├── lama_mpe.py    # LaMa_mpe ONNX（漫画文字擦除首选）
│       ├── lama_large.py  # LaMa large ONNX（复杂背景兜底）
│       ├── manga.py       # manga_inpaintor（torch JIT）
│       ├── _onnx_utils.py # ONNX 共享工具
│       └── factory.py     # 后端工厂（函数注册表 + 懒导入）
├── pipeline/              # 流水线编排
│   ├── extract.py         # 阶段1：提取
│   ├── translate.py       # 阶段2：翻译
│   ├── embed.py           # 阶段3：嵌字
│   ├── runner.py          # 全流程 + 叶子文件夹发现
│   └── utils.py           # 自然排序、图片扫描、进度
├── models/                # 数据模型
│   ├── text_block.py      # TextBlock
│   └── project.py         # Project / ImageRecord / TranslationMeta
├── storage/               # JSON 持久化
│   └── project_store.py
├── cli/                   # Typer CLI
│   └── main.py
├── web/                          # Phase 3: FastAPI Web 工作台
│   ├── __init__.py
│   ├── app.py                    # FastAPI 工厂 + 异常 handler + middleware
│   ├── deps.py                   # 依赖注入（root / task_manager / validate_leaf）
│   ├── schemas.py                # Pydantic 模型（ProgressResponse / BlockUpdate / BatchBlockUpdate / PipelineConfig ...）
│   ├── tasks.py                  # TaskManager + ThreadPoolExecutor + 中止能力
│   ├── routes/
│   │   ├── __init__.py
│   │   ├── pages.py              # HTML 页面（/ /projects/{leaf} /projects/{leaf}/logs）
│   │   ├── projects.py           # 项目 JSON API + start/abort/extract/translate/embed/resume/approve/progress
│   │   ├── images.py             # bbox 预览 API + embedded 图片端点
│   │   ├── blocks.py             # 块编辑 API + 批量更新 + reocr + reembed
│   │   ├── config.py             # 配置管理 API + Ollama/字体测试
│   │   └── fs.py                 # 文件系统浏览 API
│   ├── templates/
│   │   ├── base.html
│   │   ├── index.html
│   │   ├── project.html
│   │   └── logs.html
│   └── static/
│       ├── style.css             # 状态徽章 + 进度条 + Stepper + bbox 编辑器 + OCR 校对 + 对比滑块
│       └── app.js                # 启动/轮询/中止/块编辑/bbox 编辑器/OcrReview/CompareSlider
├── fonts/                 # 内置字体（需自行放置）
├── config.py              # 全局配置
├── exceptions.py          # 异常层次
└── main.py                # 统一入口
```

## 测试

```bash
# 运行全部测试
pytest tests/ -v

# 带覆盖率
pytest tests/ --cov=manga_translator --cov-report=term-missing

# 仅运行核心模块测试
pytest tests/core/ -v
```

测试策略：
- 单元测试：mock 外部依赖（manga-ocr、comic-text-detector、Ollama HTTP）
- 集成测试：完整流水线（mock ML 依赖，真实文件 IO）
- 覆盖率目标：core 模块 ≥ 85%（含 inpainter / image_optimizer 单元测试；detector/ocr 因封装外部库，靠集成测试覆盖）

## 技术选型

| 领域 | 选型 | 理由 |
|---|---|---|
| OCR | [manga-ocr](https://github.com/kha-white/manga-ocr) | 日文漫画专用，准确率高 |
| 文字检测 | [comic-text-detector](https://github.com/dtankdung/comic-text-detector) | 专为漫画设计，输出 bbox |
| 翻译 | [Ollama](https://ollama.ai/) REST API | 本地部署，用户可控 |
| 图像处理 | Pillow + NumPy | 文字渲染、修复 |
| CLI | Typer + Rich | 类型注解 + 美化输出 |
| Web | FastAPI + Jinja2 | Phase 2 |
| 字体 | Noto Sans CJK SC | 开源、字形完整 |

## 实施路线图

- **Phase 1（已完成）**：核心引擎 + CLI MVP
  - 三阶段流水线（提取/翻译/嵌字）
  - 多后端修复架构（仅 white 实现）
  - 断点续做 + 批量处理
- **Phase 2（已完成）**：AI 修复后端 + 图像优化 + CLI 扩展
  - ✅ 四修复后端实现（white/lama_mpe/lama_large/manga）
  - ✅ 图像输出优化器（jpegoptim/oxipng/pngquant/cwebp 集成）
  - ✅ ICC 保留 + 4:4:4 色度采样
  - ✅ Web 工作台入口（`manga-translator web` 子命令，懒导入 uvicorn + create_app）
  - ✅ 校对检查点（`run --review-checkpoint` 暂停在 awaiting_review）
- **Phase 3（已完成）**：Web 工作台与校对检查点
  - ✅ 数据模型扩展（Project.errors / STATUS_REVIEWED / stage 常量）
  - ✅ 流水线校对检查点（review_checkpoint / only_reviewed）
  - ✅ FastAPI Web 模块骨架（app.py / deps.py / schemas.py / tasks.py / routes/）
  - ✅ 项目列表与详情路由 + Jinja2 模板
  - ✅ bbox 叠加预览图 API
  - ✅ 块编辑 API（PATCH /blocks/{id}）
  - ✅ CLI web 子命令 + --review-checkpoint 选项
  - ✅ 后台任务执行器（TaskManager + ThreadPoolExecutor）
  - ✅ 进度轮询 API（POST /start / POST /approve / GET /progress）
  - ✅ 前端交互（style.css / app.js）
  - ✅ 错误处理与日志展示
  - ✅ 端到端集成测试
  - ✅ 完整测试套件（273 测试）
  - ✅ 文档更新
  - ✅ 协作式中止（threading.Event + PipelineCancelled + Future.cancel）
  - ✅ 分阶段暂停（extract_checkpoint + embed_checkpoint）
  - ✅ Stepper 阶段指示器 + 按钮状态机
  - ✅ bbox 可视化编辑器（Canvas 2D 四角拖拽）
  - ✅ 翻译结果编辑优化（textarea + debounce + 保存状态指示器 + 批量操作）
  - ✅ OCR 校对模式（左右分栏 + j/k 导航 + reocr 端点）
  - ✅ 嵌字后人工矫正（embed_block 函数 + reembed 端点 + 拖拽对比滑块）
- **Phase 3.1（已完成）**：Web 工作台独立运行模式
  - ✅ 无 `--root` 启动 + 浏览器内选择目录
  - ✅ 文件系统浏览 API（`/api/fs/list` + `/api/fs/roots`）
  - ✅ 配置管理 API（`/api/config` GET/PATCH + Ollama/字体测试）
  - ✅ 设置页 UI（`/settings`）
  - ✅ 目录浏览器 modal + 面包屑导航

## 设计文档

完整设计见 [.trae/documents/manga-translator-design.md](.trae/documents/manga-translator-design.md)。

## 许可证

MIT
