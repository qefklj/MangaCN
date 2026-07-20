# 漫画汉化工具 设计方案

> 状态：待用户审核
> 日期：2026-07-18
> 类型：全新项目设计

---

## 一、概要 (Summary)

构建一个面向日文漫画的本地化汉化工具，支持：

1. **文字提取**：自动检测漫画气泡/文字区域并 OCR 识别日文（支持竖排/横排）。
2. **故事级翻译**：将整个叶子文件夹内所有图片的文字一次性交给本地 Ollama 翻译，超出上下文窗口时采用「分块 + 前文摘要」策略，保证上下文连贯。
3. **嵌字回填**：将译文按原位置重新嵌入图片（文字底部填白），自动适配气泡大小与排版方向。
4. **批量处理**：以「叶子文件夹」为单位批处理，自动发现嵌套目录中的所有叶子文件夹。
5. **双交互形式**：CLI 负责批处理引擎；简易 Web 界面负责触发任务、查看进度、可选人工校对检查点。

目标用户：个人汉化者 / 漫画爱好者。优先保证图像质量与翻译连贯性，不追求极致速度。

---

## 二、当前状态分析 (Current State Analysis)

- 工作目录 `e:\work\漫画汉化工具` 为空，全新项目。
- 无既有代码、配置或依赖约束。
- 用户偏好：模型优先安装在工作区而非 C 盘；图像质量优先；熟悉 Hugging Face 模型生态。
- 运行环境：Windows（开发机），WSL 可选。

---

## 三、技术选型决策 (Tech Stack)

| 领域 | 选型 | 理由 |
|---|---|---|
| 语言 | Python 3.10+ | HF 模型生态、OCR/图像库支持完善 |
| OCR | `manga-ocr` (kha-white/manga-ocr-base) | 日文漫画专用，准确率高 |
| 文字/气泡检测 | `comic-text-detector` (dtankdung/comic-text-detector) | 同时输出 bbox 与排版方向，专为漫画设计 |
| 翻译后端 | Ollama REST API (`http://localhost:11434`) | 本地部署，用户已指定 |
| 图像处理 | Pillow + NumPy | 文字渲染、图像操作 |
| 文字区域修复 | 多后端可选：`white`（纯白填充）/ `lama_large`（LaMa 通用修复）/ `manga`（erika/manga_inpaintor 漫画专用） | 按场景切换：气泡白底用 white 零成本；效果字/复杂背景用 manga 还原线稿网点 |
| CLI 框架 | Typer | 类型注解友好，自动生成 help |
| Web 框架 | FastAPI + Jinja2 + 原生 JS | 轻量，无需前端构建链 |
| 数据持久化 | JSON 文件（每项目一份） | 可读、可手动编辑、便于版本控制 |
| CJK 字体 | 内置 Noto Sans CJK SC（可覆盖） | 开源、字形完整、支持简体 |
| 模型缓存 | HF_HOME 指向工作区 `.models/hf` | 避免占用 C 盘 |

**不采用**：PyQt/Tkinter（GUI 成本高）；数据库（项目粒度小，JSON 足够）。修复模型按需加载，未选择的后端不强制下载。

---

## 四、架构设计 (Architecture)

### 4.1 模块结构

```
manga_translator/
├── core/                          # 核心处理引擎（无 IO 副作用，纯函数优先）
│   ├── __init__.py
│   ├── detector.py                # comic-text-detector 封装 → List[TextRegion]
│   ├── ocr.py                     # manga-ocr 封装 → str
│   ├── translator.py              # Ollama 客户端 + 重试
│   ├── chunker.py                 # 翻译分块 + 前文摘要策略
│   ├── inpainter/                 # 文字区域修复（多后端）
│   │   ├── __init__.py
│   │   ├── base.py                # InpainterBackend 协议 + 工厂
│   │   ├── white.py               # WhiteFillInpainter（纯白填充）
│   │   ├── lama.py                # LaMaInpainter（LaMa large ONNX）
│   │   └── manga.py               # MangaInpainter（erika/manga_inpaintor）
│   └── text_renderer.py           # CJK 文字渲染（竖排/横排自适应）
├── pipeline/                      # 流水线编排（有状态、有副作用）
│   ├── __init__.py
│   ├── extract.py                 # 阶段1：扫描图片 → 检测 → OCR
│   ├── translate.py               # 阶段2：分块 → 翻译 → 回写
│   ├── embed.py                   # 阶段3：填白 → 渲染 → 输出
│   └── runner.py                  # 全流程编排 + 叶子文件夹发现
├── models/                        # 数据模型（Pydantic / dataclass）
│   ├── __init__.py
│   ├── text_block.py              # TextBlock 数据结构
│   └── project.py                 # Project 状态结构
├── storage/                       # 持久化
│   ├── __init__.py
│   └── project_store.py           # JSON 读写
├── cli/                           # CLI 入口
│   ├── __init__.py
│   └── main.py                    # Typer 命令定义
├── web/                           # Web 界面
│   ├── __init__.py
│   ├── app.py                     # FastAPI app
│   ├── routes.py                  # API 路由
│   ├── templates/                 # Jinja2 模板
│   │   ├── base.html
│   │   ├── index.html             # 项目列表
│   │   ├── project.html           # 项目工作台
│   │   └── review.html            # 校对检查点
│   └── static/                    # JS/CSS
├── fonts/                         # 内置字体
│   └── NotoSansCJKsc-Regular.otf
├── config.py                      # 全局配置 + 默认值
├── exceptions.py                  # 自定义异常
└── main.py                        # 统一入口 (python -m manga_translator)
```

### 4.2 职责边界（每个模块只做一件事）

- `detector.py`：输入图像 → 输出 `List[TextRegion]`（含 bbox 与方向）。不关心 OCR。
- `ocr.py`：输入图像裁剪块 → 输出日文字符串。不关心位置。
- `translator.py`：输入文本块列表 → 输出译文列表。不关心图像。
- `chunker.py`：输入文本块 + 上下文窗口大小 → 输出 `List[Chunk]`，每块携带前文摘要。
- `inpainter/`：包，输入图像 + bbox + 后端类型 → 输出修复后的图像。统一接口 `InpainterBackend`（`base.py`），三个实现：`WhiteFillInpainter`（`white.py`）/ `LaMaInpainter`（`lama.py`）/ `MangaInpainter`（`manga.py`），`factory.py` 按名称创建实例。
- `text_renderer.py`：输入图像 + bbox + 文本 + 方向 → 输出嵌字后的图像。
- `pipeline/*`：编排上述模块，管理状态流转。
- `storage/project_store.py`：仅负责 JSON 序列化/反序列化。
- `cli/*` 与 `web/*`：仅负责交互层，业务逻辑全部下沉到 `core` 与 `pipeline`。

### 4.3 依赖关系

```
cli/web  →  pipeline  →  core
              ↓
           storage  →  models
```

`core` 不依赖 `pipeline`；`pipeline` 不依赖 `cli/web`。便于单独测试与复用。

---

## 五、数据模型 (Data Model)

### 5.1 TextBlock

```python
@dataclass
class TextBlock:
    id: str                          # 全局唯一，格式 blk_{image_idx}_{block_idx:03d}
    image_path: str                  # 相对项目根的路径
    bbox: tuple[int, int, int, int]  # (x1, y1, x2, y2)，像素坐标
    text: str                        # OCR 原文（日文）
    translation: str | None          # 译文（简中），未翻译时为 None
    orientation: str                 # "vertical" | "horizontal"
    status: str                      # "extracted" | "translated" | "embedded" | "failed"
    error: str | None                # 失败原因
    chunk_id: int | None             # 所属翻译分块编号
```

### 5.2 Project

```python
@dataclass
class Project:
    root_path: str                   # 叶子文件夹绝对路径
    source_language: str             # 固定 "ja"
    target_language: str             # 固定 "zh-CN"
    orientation_override: str | None # None=自动检测, "vertical"/"horizontal"=强制
    created_at: str
    updated_at: str
    stage: str                       # "extracted" | "translated" | "embedded"
    images: list[ImageRecord]        # 按文件名排序
    translation_meta: TranslationMeta
```

### 5.3 存储布局

每个叶子文件夹下生成 `.manga_translator/project.json`：

```
some_manga/
├── page_001.jpg
├── page_002.jpg
├── ...
├── .manga_translator/
│   ├── project.json                # 项目状态
│   ├── ocr_raw/                    # 原始 OCR 输出（调试用）
│   └── cache/                      # 中间产物缓存
└── output/                         # 嵌字后图片（与原图同名）
    ├── page_001.jpg
    └── ...
```

---

## 六、工作流 (Pipeline)

### 6.1 三阶段流水线

```
┌─────────────┐    ┌──────────────┐    ┌─────────────┐
│  1. EXTRACT │ -> │ 2. TRANSLATE │ -> │  3. EMBED   │
│ 检测+OCR    │    │ 分块+LLM翻译 │    │ 填白+嵌字   │
└─────────────┘    └──────────────┘    └─────────────┘
       ↓                  ↓                   ↓
   写 project.json   更新 translation     输出 output/
```

每阶段**幂等**：根据 `status` 字段跳过已完成项；失败项可重试。每阶段结束立即写盘，支持断点续做。

### 6.2 阶段1：Extract（提取）

输入：叶子文件夹路径 + 方向覆盖设置
处理：
1. 按自然顺序扫描 `*.jpg/jpeg/png/webp`（按文件名数字感知排序）。
2. 对每张图调用 `comic-text-detector` → 得到 `List[TextRegion]`（bbox + orientation）。
3. 若用户设置 `orientation_override`，强制覆盖所有块的方向。
4. 对每个 bbox 裁剪原图，调用 `manga-ocr` → 得到日文文本。
5. 构建 `TextBlock`，`status="extracted"`。
6. OCR 失败的块标记 `status="failed"` 并记录 error，不中断流程。
7. 写入 `project.json`，`stage="extracted"`。

### 6.3 阶段2：Translate（翻译）

输入：项目 + Ollama 配置（url, model, context_size_tokens）
处理：
1. 收集所有 `status in ("extracted", "failed")` 的块（重试 failed）。
2. `chunker` 按 `context_size_tokens` 切分：
   - 估算每块 token 数（日中文字符 ≈ 1 token，简单按字符数估算，可后续接入 tokenizer）。
   - 若全部文本 ≤ context_size 的 80%（留 20% 给 prompt 与摘要）→ 单块翻译。
   - 否则按图片顺序分块，每块携带「前文摘要」（上一块的剧情摘要，由 LLM 生成，约 200 字）。
3. 对每块构造翻译 Prompt（见 6.3.1），调用 `translator.translate_batch()`。
4. LLM 返回 JSON 数组，按 `id` 回填 `translation`，`status="translated"`。
5. 翻译失败的块标记 `status="failed"`，保留原 `text`，不阻塞其他块。
6. 写盘，`stage="translated"`。

#### 6.3.1 翻译 Prompt 模板

```
你是一位专业的日文漫画翻译。将下列日文对白翻译为简体中文。
要求：
- 保持角色语气与情感
- 译文简洁，适合漫画气泡（避免冗长）
- 考虑上下文连贯性
- 严格输出 JSON 数组，每项 {"id": "<原id>", "translation": "<译文>"}

{前文摘要（若有）}

待翻译文本：
[
  {"id": "blk_0_001", "text": "今日は天気がいいね"},
  {"id": "blk_0_002", "text": "散歩に行こうか"}
]
```

#### 6.3.2 Ollama 调用

- 端点：`POST {ollama_url}/api/chat`，`stream: false`
- 参数：`model`, `messages`, `options: {temperature: 0.3}`
- 超时：单块 120s
- 重试：失败后指数退避，最多 3 次

### 6.4 阶段3：Embed（嵌字）

输入：项目 + 输出目录 + 字体路径 + 修复后端（white/lama_large/manga）
处理：
1. 收集所有 `status=="translated"` 的块。
2. 对每张图：
   a. 加载原图。
   b. 对该图所有块按 area 降序处理（先大后小，避免重叠覆盖）。
   c. `inpainter.fill(image, bbox)` → 按所选后端修复该区域（见 6.5）。
   d. `text_renderer.render(image, bbox, translation, orientation)` → 渲染译文。
3. 保存到 `output/{原文件名}`，质量参数 `quality=95`（JPEG）。
4. 块 `status="embedded"`。
5. 写盘，`stage="embedded"`。

### 6.5 文字区域修复后端（inpainter）

统一接口：

```python
class InpainterBackend(Protocol):
    def fill(self, image: PIL.Image, bbox: tuple[int,int,int,int]) -> PIL.Image: ...
```

四个实现（Phase 2 调研后新增 `lama_mpe` 作为 AI 修复首选）：

| 后端 | 实现 | 大小 | 速度 | 适用场景 |
|---|---|---|---|---|
| `white` (默认) | `WhiteFillInpainter`：Pillow 在 bbox 区域填充 `#FFFFFF` | 0 | 瞬间 | 气泡内文字（背景原本为白）；快速预览 |
| `lama_mpe` ⭐ | `LaMaMpeInpainter`：加载 LaMa_mpe ONNX（~52MB），漫画文字擦除微调 | ~52MB | GPU 1-2秒 / CPU 5-15秒 | 漫画文字擦除最优（manga-image-translator 默认） |
| `lama_large` | `LaMaLargeInpainter`：加载 LaMa large ONNX（~200MB），通用修复 | ~200MB | GPU 1-3秒 / CPU 10-30秒 | 通用场景，复杂背景兜底 |
| `manga` | `MangaInpainter`：加载 erika/manga_inpaintor `.jit` 权重（~50-100MB），漫画线稿/网点还原 | ~50-100MB | GPU 1-3秒 / CPU 10-30秒 | 漫画专用，线稿/网点还原好（需 torch 可选依赖） |

**调研依据**（2026-07-18）：LaMa_mpe 是 manga-image-translator 项目的默认后端，专为漫画文字擦除微调（含 Mask Prompt Encoding），体积仅 52MB，GPU 1-2秒/图，是漫画修复的事实标准。SD 系列体积 4-8GB 不适合批量；big-lama 原版对漫画网点还原效果不如 LaMa_mpe。

**后端管理**：
- 首次选择 `lama_mpe` / `lama_large` / `manga` 时自动下载权重到 `.models/inpainting/`。
- 未选择的后端不下载，零负担。
- 推理设备自动检测：优先 CUDA，回退 CPU；CPU 下打印 warning 提示速度较慢。
- 全局配置 `inpainter.default = "white"`，可被 CLI `--inpainter` 或 Web 设置覆盖。
- 模型懒加载：进程内单例，首次调用 `fill()` 时加载，后续复用。
- `manga` 后端需要 `torch` 可选依赖，未安装时抛 `ConfigError` 提示 `pip install manga-translator[manga]`。

**bbox 扩边策略**（AI 后端）：
- 文字区域向外扩展 10% 作为上下文，避免修复边界突兀。
- 扩边后仍 clamp 到图像边界。

**ONNX 推理流程**（lama_mpe / lama_large）：
1. RGB 转换 + 复制
2. `clamp_bbox` + `expand_bbox(ratio=0.1)`
3. 构造 mask：bbox 区域为白（255），其余为黑（0）
4. 等比缩放到 1024×1024 + padding
5. ONNX Runtime 推理：输入 `{image, mask}`，输出修复图
6. 反缩放回原尺寸，裁剪 padding，贴回原图对应位置

### 6.6 文字渲染算法（text_renderer）

输入：image, bbox, text, orientation, font_path
输出：渲染后的 image

横排：
1. 计算可用区域 `W = x2-x1, H = y2-y1`，留 5% padding。
2. 从初始字号 `min(W, H)*0.8` 起，二分查找最大可容纳全部文字（含自动换行）的字号。
3. 换行规则：按字符宽度贪心断行，CJK 字符可在任意字符间断行。
4. 居中绘制。

竖排：
1. 列宽 = 字号，从右往左排列列。
2. 每列从上到下逐字绘制。
3. 同样二分查找最大字号。

字号下限：8px。低于此则强制使用 8px 并允许溢出（罕见情况，记录 warning）。

### 6.7 叶子文件夹发现

`runner.discover_leaf_folders(root)`：
- 递归遍历 root。
- 若某文件夹**不包含子文件夹**且**包含至少 1 张图片** → 视为叶子。
- 返回所有叶子文件夹的绝对路径列表。

批处理命令对每个叶子文件夹独立运行三阶段流水线，互不干扰。

### 6.8 图像输出优化（Phase 2 新增）

嵌字保存阶段支持外部工具后处理，沿用用户已有项目 `E:\work\图片压缩工具` 的调用约定。

**两步流程**：
1. **Pillow 保存**（基础）：`quality=95, optimize=True, subsampling=0`（4:4:4 色度采样），保留 ICC profile
2. **外部工具后处理**（可选）：在 Pillow 输出上运行最优编码器

**默认优化策略**（`optimizer: "auto"`，与用户"质量优先"偏好一致）：

| 输出格式 | 后处理工具 | 参数 | 效果 |
|---|---|---|---|
| JPEG | jpegoptim | `--max=95 --strip-com --strip-exif --all-progressive --stdout` | 去注释+EXIF 保留 ICC，渐进式，质量上限 95 |
| PNG | oxipng | `-o 2 --strip safe` | **无损**压缩（不调用 pngquant，避免减色） |
| WebP | cwebp | `-q 95 -mt -m 6` | 高质量有损，多线程最高努力 |
| PNG（`--optimizer lossy`） | pngquant + oxipng | `--quality=90-99 --skip-if-larger` → oxipng | 显式有损，体积更小 |

**配置项**：
- `output_format: "keep" | "png" | "jpeg" | "webp"`（默认 `keep` 保留原格式）
- `optimizer: "auto" | "off" | "lossless" | "lossy"`（默认 `auto` 无损优先）
- `optimizer_tools_dir: "E:/work/图片压缩工具/tools"`（默认指向用户已有工具）
- `optimizer_tools: dict`（覆盖单个工具路径）
- `jpeg_quality: 95` / `webp_quality: 95` / `png_lossy_quality: "90-99"`

**工具发现顺序**：
1. `optimizer_tools[name]` 配置项 → 显式路径
2. `shutil.which(name)` → PATH 查找
3. `optimizer_tools_dir/<name>.exe` → 默认工具目录
4. `<workspace>/tools/<name>(.exe)` → 工作区 tools/ 目录
5. 跳过该工具，仅 Pillow 保存

**子进程封装**：Windows 用 `subprocess.CREATE_NO_WINDOW` 隐藏控制台弹窗，超时 120 秒，异常不阻塞回退 Pillow。

---

## 七、CLI 接口 (CLI)

使用 Typer，命令前缀 `manga-translator`（pyproject.toml 注册入口）。

```
manga-translator extract <folder>
    [--orientation auto|vertical|horizontal]
    [--recursive]              # 自动发现所有叶子文件夹

manga-translator translate <folder>
    [--ollama-url http://localhost:11434]
    [--model qwen2.5:7b]
    [--context-size 4096]      # tokens
    [--recursive]

manga-translator embed <folder>
    [--output ./output]
    [--font <path>]
    [--inpainter white|lama_large|manga]   # 默认 white
    [--recursive]

manga-translator run <folder>  # 全流程
    [--orientation auto]
    [--ollama-url ...]
    [--model ...]
    [--context-size 4096]
    [--output ./output]
    [--inpainter white|lama_large|manga]   # 默认 white
    [--recursive]
    [--skip-review]            # 跳过校对检查点（纯自动）

manga-translator web
    [--host 0.0.0.0]
    [--port 8000]
    [--root <默认工作目录>]

manga-translator config show
manga-translator config set <key> <value>
```

全局配置文件：`~/.manga_translator/config.toml`（或工作区 `.manga_translator.toml`），Web 与 CLI 共享。

---

## 八、Web 界面 (Web UI)

FastAPI + Jinja2 + 原生 JS（无构建步骤）。仅本地运行。

### 8.1 页面

| 路由 | 页面 | 功能 |
|---|---|---|
| `GET /` | 首页 | 显示 root 下所有叶子文件夹（项目）列表 + 状态徽章 |
| `GET /project/{path}` | 项目工作台 | 显示图片缩略图列表 + 三阶段按钮 + 全局设置面板 |
| `GET /project/{path}/review` | 校对检查点 | 双栏：左原图叠加 bbox，右 OCR 原文 + 译文可编辑 |
| `GET /settings` | 设置 | Ollama URL、模型、上下文大小、字体、默认方向、修复后端 |

### 8.2 API

| 方法 | 路径 | 功能 |
|---|---|---|
| `GET` | `/api/projects` | 列出所有叶子文件夹项目 |
| `GET` | `/api/projects/{path}` | 获取项目详情（含所有 TextBlock） |
| `POST` | `/api/projects/{path}/extract` | 触发提取阶段（异步） |
| `POST` | `/api/projects/{path}/translate` | 触发翻译阶段 |
| `POST` | `/api/projects/{path}/embed` | 触发嵌字阶段 |
| `POST` | `/api/projects/{path}/run` | 触发全流程 |
| `GET` | `/api/projects/{path}/status` | 轮询任务进度（当前阶段、完成数/总数） |
| `PUT` | `/api/blocks/{path}/{block_id}` | 修改单个 TextBlock（text 或 translation） |
| `GET` | `/api/settings` / `PUT` | 读写全局设置 |
| `GET` | `/api/projects/{path}/image/{name}` | 获取原图（带 bbox 叠加参数 `?overlay=1`） |

任务异步执行：FastAPI `BackgroundTasks` + 内存任务队列（单机够用，不引入 Celery）。前端轮询 `/status` 更新进度条。

### 8.3 校对检查点流程

默认 `run` 全流程自动执行，不停顿。若 Web 界面触发且未勾选「跳过校对」：
1. Extract 完成后 → 暂停，进入 `/review` 页面。
2. 用户可修改 OCR 原文或直接编辑译文（译文此时为空，需先翻译）。
3. 用户点击「开始翻译」→ Translate 阶段。
4. Translate 完成后 → 再次暂停在 `/review`，用户可修改译文。
5. 用户点击「开始嵌字」→ Embed 阶段。

CLI 模式下 `--skip-review` 默认为 true（全自动）。Web 模式下默认开启检查点。

---

## 九、错误处理 (Error Handling)

| 场景 | 处理 |
|---|---|
| manga-ocr 模型未下载 | 首次运行自动 `from_pretrained` 下载到工作区 `.models/hf` |
| comic-text-detector 权重缺失 | 内置下载脚本，首次运行自动拉取 |
| Ollama 不可达 | 报错并提示启动命令，不进入翻译阶段 |
| 单块 OCR 失败 | 标记 `failed`，记录 error，继续其他块 |
| 单块翻译失败 | 重试 3 次（指数退避），仍失败则标记 `failed` |
| 嵌字时 bbox 越界 | clamp 到图像边界，记录 warning |
| 字号低于 8px | 强制 8px，允许溢出，记录 warning |
| 图片格式不支持 | 跳过并记录 |
| project.json 损坏 | 提示用户，不自动覆盖（避免丢数据） |

所有 warning 与 error 写入 `.manga_translator/run.log`。

---

## 十、测试策略 (Testing)

遵循「重构前确保有测试，每次修改后运行测试」。

### 10.1 单元测试（pytest）

- `tests/core/test_detector.py`：mock 检测器输出，验证 bbox 解析。
- `tests/core/test_ocr.py`：mock manga-ocr，验证裁剪与调用。
- `tests/core/test_chunker.py`：验证分块逻辑（单块/多块/摘要携带）。
- `tests/core/test_translator.py`：mock Ollama HTTP，验证重试与 JSON 解析。
- `tests/core/test_inpainter.py`：验证填白区域正确。
- `tests/core/test_text_renderer.py`：验证横排/竖排渲染、字号自适应、不溢出（使用固定测试图）。
- `tests/storage/test_project_store.py`：验证 JSON 往返序列化。
- `tests/pipeline/test_runner.py`：验证叶子文件夹发现逻辑。

### 10.2 集成测试

- `tests/integration/test_full_pipeline.py`：用 3 张测试漫画图跑完整流程（mock Ollama），验证输出图存在且 project.json 状态正确。

### 10.3 测试数据

- `tests/fixtures/`：放置 3-5 张小尺寸漫画测试图（含竖排与横排）。
- `tests/fixtures/mock_ollama.py`：返回固定译文的 mock server。

---

## 十一、实施阶段 (Implementation Phases)

按依赖顺序分阶段交付，每阶段可独立验证。

### Phase 1：核心引擎 + CLI（MVP）
- `models/`, `storage/`, `config.py`, `exceptions.py`
- `core/detector.py`, `core/ocr.py`, `core/text_renderer.py`
- `core/inpainter.py`（先实现 `WhiteFillInpainter` + `InpainterBackend` 协议 + 工厂函数）
- `core/translator.py`, `core/chunker.py`
- `pipeline/extract.py`, `pipeline/translate.py`, `pipeline/embed.py`, `pipeline/runner.py`
- `cli/main.py`
- 单元测试 + 1 个集成测试
- 验收：CLI `run` 命令可对单个叶子文件夹完成全流程（默认 white 修复）

### Phase 2：Web 界面 + AI 修复后端
- `web/app.py`, `web/routes.py`, 模板与静态资源
- 异步任务执行 + 进度轮询
- 项目列表页 + 工作台页
- `core/inpainter.py` 扩展：`LaMaInpainter`（ONNX Runtime 推理）+ `MangaInpainter`（erika/manga_inpaintor 权重加载）
- 权重自动下载到 `.models/inpainting/`
- 验收：浏览器可触发全流程；CLI/Web 可切换 `--inpainter manga` 跑通复杂背景修复

### Phase 3：校对检查点 + 打磨
- `web/templates/review.html` + bbox 叠加渲染
- 块编辑 API
- 错误处理完善、日志、文档
- README.md 编写
- 验收：可在 Web 界面完成「提取→校对→翻译→校对→嵌字」全流程

---

## 十二、假设与决策 (Assumptions & Decisions)

| # | 决策 | 理由 |
|---|---|---|
| 1 | 目标语言固定为简体中文 | "汉化"语义明确 |
| 2 | 源语言固定为日文 | 用户确认 |
| 3 | 文字区域修复采用多后端可选 | 气泡场景用 white 零成本；复杂背景/效果字可切换 lama_large 或 manga（erika）后端；默认 white，按需下载权重 |
| 4 | 内置 Noto Sans CJK SC 字体 | 开源、字形全、避免依赖系统字体 |
| 5 | JSON 而非数据库 | 项目粒度小，可读可编辑 |
| 6 | Ollama 通过 REST API 调用 | 用户已本地部署，标准接口 |
| 7 | Token 估算用字符数近似 | 日中字符 ≈ 1 token，避免引入 tiktoken 依赖；后续可优化 |
| 8 | 单机内存任务队列 | 不引入 Celery/Redis，单机够用 |
| 9 | comic-text-detector 同时提供方向 | 免去单独的方向检测模块 |
| 10 | 输出图片 quality=95 | 用户偏好图像质量优先 |

---

## 十三、验证步骤 (Verification Steps)

实施完成后，按以下步骤验证：

1. **环境准备**：
   - `pip install -e .` 安装包
   - 确认 Ollama 已运行：`curl http://localhost:11434/api/tags`
   - 准备测试漫画文件夹 `tests/fixtures/sample_manga/` 含 3 张图

2. **CLI 单流程验证**：
   ```bash
   manga-translator run tests/fixtures/sample_manga --model qwen2.5:7b --context-size 4096
   ```
   - 检查 `sample_manga/.manga_translator/project.json` 存在且 stage="embedded"
   - 检查 `sample_manga/output/` 下有 3 张图
   - 肉眼检查嵌字位置与可读性

3. **递归批处理验证**：
   ```bash
   manga-translator run tests/fixtures/multi_chapter --recursive
   ```
   - 检查每个叶子文件夹都生成 output

4. **Web 界面验证**：
   ```bash
   manga-translator web --port 8000
   ```
   - 浏览器访问 `http://localhost:8000`
   - 触发全流程，观察进度条
   - 在 review 页面修改一个译文，重新嵌字，确认修改生效

5. **测试套件**：
   ```bash
   pytest tests/ -v --cov=manga_translator
   ```
   - 覆盖率目标：core 模块 ≥ 80%

6. **断点续做验证**：
   - 在 translate 阶段中途 Ctrl+C
   - 重新运行 `translate`，确认跳过已完成块、仅处理未完成块

7. **修复后端验证**（Phase 2 完成后）：
   ```bash
   manga-translator embed tests/fixtures/complex_bg --inpainter manga
   ```
   - 复杂背景测试图：肉眼检查网点/线稿还原无明显突兀白块
   - 对比 `--inpainter white` 与 `--inpainter manga` 输出差异
   - 确认未下载的权重在选择后才下载到 `.models/inpainting/`

---

## 十四、风险与后续优化 (Risks & Future Work)

**已知风险：**
- comic-text-detector 对复杂背景（非标准气泡）的检测准确率可能下降 → 后续可引入手动框选作为兜底。
- manga-ocr 对艺术字/手写体识别率有限 → 校对检查点可缓解。
- Ollama 大模型翻译速度慢 → 已支持分块并行（后续可优化为多块并发调用）。

**后续可选项（不在本期范围）：**
- 多语言支持（韩文、英文）
- 译文术语表（角色名、地名一致性）
- 翻译记忆库（跨章节复用）
- PDF 打包输出

---

## 十五、文件清单（待创建）

实施阶段将创建以下文件（Phase 1 优先）：

```
manga_translator/
├── __init__.py
├── main.py
├── config.py
├── exceptions.py
├── core/{__init__.py, detector.py, ocr.py, translator.py, chunker.py, text_renderer.py}
├── core/inpainter/{__init__.py, base.py, white.py, lama.py, manga.py, factory.py}  # 修复后端
├── pipeline/{__init__.py, extract.py, translate.py, embed.py, runner.py}
├── models/{__init__.py, text_block.py, project.py}
├── storage/{__init__.py, project_store.py}
├── cli/{__init__.py, main.py}
├── web/{__init__.py, app.py, routes.py, templates/*, static/*}
└── fonts/NotoSansCJKsc-Regular.otf
tests/
├── conftest.py
├── fixtures/{sample_manga/*, mock_ollama.py}
├── core/test_{detector,ocr,translator,chunker,text_renderer}.py
├── core/inpainter/test_{white,lama,manga,factory}.py
├── storage/test_project_store.py
├── pipeline/test_runner.py
└── integration/test_full_pipeline.py
pyproject.toml
README.md
.gitignore
```

---

## Phase 3：Web 工作台与校对检查点

### 架构图

```
┌─────────────┐     HTTP/JSON      ┌──────────────┐    函数调用    ┌──────────────────┐
│   Browser   │ ─────────────────► │   FastAPI    │ ─────────────► │   TaskManager    │
│  (原生 JS)  │ ◄───────────────── │  (app.py)    │ ◄──────────── │ (ThreadPoolExec) │
└─────────────┘    HTML/CSS/JS     └──────────────┘               └──────────────────┘
       │                                  │                                  │
       │ 2 秒短轮询 /progress             │ validate_leaf                    │ submit(_run_pipeline)
       │                                  │ load_project                     ▼
       │                                  ▼                          ┌──────────────────┐
       │                          ┌──────────────┐                   │ run_full_pipeline│
       │                          │ project.json │                   │  extract→translate│
       │                          │   run.log    │                   │  →[awaiting_rev] │
       │                          └──────────────┘                   │  → embed         │
       │                                                             └──────────────────┘
       │                                                                      │
       │ POST /approve                                                         │
       └──────────────────────────────────────────────────────────────────────┘
```

### 状态机

```
                                ┌──────────────────────────┐
                                │                          │
                                ▼                          │
   "" ──► "extracted" ──► "translated" ──► "awaiting_review" ──► "approved" ──► "embedded"
                                       │           （review_checkpoint=True）       ▲
                                       │                                              │
                                       └──────────────────────────────────────────────┘
                                              （review_checkpoint=False 直接到 embedded）
```

无 `review_checkpoint` 时维持原路径 `"" → extracted → translated → embedded`，向后兼容。

### API 列表

| 方法 | 路径 | 用途 | 响应码 |
|------|------|------|--------|
| GET | `/` | 项目列表 HTML | 200 |
| GET | `/projects/{leaf}` | 项目详情 HTML | 200 / 404 |
| GET | `/projects/{leaf}/logs` | 日志页 HTML（最近 200 行） | 200 |
| GET | `/api/projects` | 项目列表 JSON | 200 |
| GET | `/api/projects/{leaf}` | 项目详情 JSON | 200 |
| GET | `/api/projects/{leaf}/progress` | 进度轮询 JSON | 200 / 404 |
| POST | `/api/projects/{leaf}/start` | 启动流水线 | 202 / 409 |
| POST | `/api/projects/{leaf}/approve` | 校对通过触发嵌字 | 202 / 409 |
| GET | `/api/projects/{leaf}/images/{img}/preview` | 图片预览（含 bbox 选项） | 200 / 404 |
| PATCH | `/api/projects/{leaf}/blocks/{id}` | 编辑块 | 200 / 404 / 422 |
| GET | `/api/health` | 健康检查 | 200 |

### 关键设计决策

| # | 决策项 | 选择 | 理由 |
|---|---|---|---|
| 1 | Web 框架 | FastAPI | 已声明；异步性能足够；自动 OpenAPI 文档 |
| 2 | 模板引擎 | Jinja2 | 已声明；服务端渲染避免前端构建链 |
| 3 | 前端交互 | 原生 JS + fetch | 项目规模小，不引入 React/Vue |
| 4 | 后台执行 | ThreadPoolExecutor | IO 密集场景线程足够；不引入 Celery/Redis |
| 5 | 实时推送 | 短轮询（2 秒） | 单用户场景足够；避免 WebSocket 复杂度 |
| 6 | 任务表 | 进程内 dict | 单进程部署足够；项目状态已在 project.json |
| 7 | 校对状态 | stage=awaiting_review | 复用 Project.stage 字段，避免新增字段 |
| 8 | 块级校对 | status=reviewed | 复用 TextBlock.status，无需新增字段 |
| 9 | 错误存储 | Project.errors: list[str] | 简单字符串列表，足够 Web 展示 |
| 10 | bbox 预览 | 服务端 Pillow 绘制 | 避免前端 canvas 跨域图片处理 |
| 11 | 路径标识 | leaf 相对 root 路径 | URL 安全；避免绝对路径泄露 |
| 12 | 嵌字 only_reviewed | 默认 False | 向后兼容现有 CLI 与 test_full_pipeline.py |
