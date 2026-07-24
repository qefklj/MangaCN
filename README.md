# 漫画汉化工具 (manga-translator)

日文漫画本地化汉化工具：**OCR 提取 → Ollama 翻译 → 嵌字回填**，支持批量处理与本地 LLM。

## 功能特性

- **OCR 提取**：基于 comic-text-detector 自定义 TextDetector 实现的文字检测 + manga-ocr 的文字识别，支持竖排/横排自动检测
- **LLM 翻译**：通过 Ollama 调用本地大模型翻译，故事级上下文 + 分块摘要保证连贯
- **嵌字回填**：修复背景 + 渲染译文，支持块级位置/字体调整；V1.17.10 起改为整图修复（合并所有 bbox 单次推理，消除逐块接缝）
- **无字版项目嵌字（V1.16 新增）**：选择无字版项目作为嵌字底图，按文件名对应原图嵌字，跳过背景修复
- **保留无字版中间产物（V1.17.10 新增）**：勾选设置后嵌字时将修复后的无字版底图保存到导出目录 clean/ 子目录，可后续作为无字版项目嵌字底图
- **描边字体（V1.16 新增）**：嵌字文字支持黑白双层描边，无背景修复也能在任何底色上清晰可读
- **Web 工作台**：
  - 目录树浏览 + 检索 + 批量处理（V1.1 新增）
  - 流程模块化（3 阶段开关 + 暂停校对）（V1.1 新增，V1.17.5 合并嵌字+导出为单一阶段）
  - 重新提取 + 嵌字调整（V1.1 新增）
  - 翻译校对 + 块级编辑 + bbox 调整
  - 导出命名自定义（V1.1 新增）
  - 多根目录管理 modal（V1.3 新增：列表化切换/删除/添加漫画库）
  - 创建块后实时刷新 + 批量重新 OCR/翻译（v1.1.5 修复：selectedImage 引用同步）
  - 日志页内弹窗查看 + Del 键快捷删除选中块（v1.1.5 新增）
- **多修复后端**：white 纯白填充零依赖 / lama_mpe 漫画文字擦除首选 / lama_large 复杂背景兜底 / manga 漫画线稿还原
- **图像输出优化**：集成 jpegoptim/oxipng/pngquant/cwebp，保留 ICC 色彩配置 + 4:4:4 色度采样
- **断点续做**：每阶段状态写入 `project.json`，中断后可从上次位置继续
- **CLI**：extract / translate / embed / run / config / web 命令
- **快捷启动脚本**：Windows + POSIX 双平台（V1.1 新增）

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
# comic-text-detector 内嵌于 manga_translator.core，无需单独安装
pip install -e ".[ocr]"

# ⚠️ 重要：torch 必须单独安装以匹配 CUDA 版本，否则会装到 CPU 版导致 GPU 不可用
#    且 torch >= 2.6 用于规避 CVE-2025-32434（torch.load 漏洞），
#    torch < 2.6 加载 manga-ocr 的 pytorch_model.bin 会失败
#    配套 torchvision/torchaudio 需匹配 torch 版本（CUDA 12.4 示例）：
pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu124

# 安装开发与测试依赖
pip install -e ".[dev]"

# 修复后端（按需选一）
pip install -e ".[onnx]"      # LaMa 系列修复后端（CPU 推理，52-200MB 权重）
pip install -e ".[gpu]"       # LaMa 系列 + GPU 加速（与 onnx 二选一）
pip install -e ".[manga]"     # manga_inpaintor 后端（需 PyTorch）
```

> 注：onnx 与 gpu 互斥，GPU 用户请改装 `[gpu]`；manga 后端独立于 LaMa 系列，可单独安装。
>
> **CUDA 版本对应表**：CUDA 11.8 → `--index-url https://download.pytorch.org/whl/cu118`；
> CUDA 12.1 → `cu121`（torch 最高 2.5.1，**不满足 CVE 修复要求**）；
> CUDA 12.4 → `cu124`（torch 2.6.0+，推荐）；CUDA 12.6 → `cu126`。
> 显卡驱动较新建议直接用 cu124。
>
> 自 0.1.0 起，`manga-ocr` 与文字检测拆分为可选 `[ocr]` 依赖（原先在必装依赖中）。`comic-text-detector` 内嵌于 `manga_translator.core.comic_text_detector`，无需单独安装。Web 工作台本身不需要这两项，仅在调用「开始」按钮启动流水线时懒加载。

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
| `--optimizer-tools-dir PATH` | 外部优化工具目录（默认空，需在 config.toml 或设置页配置；未配置则跳过优化） |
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
7. 点击「开始」按钮启动流水线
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

> V1.3 起 `AppConfig` 新增 `web_roots`（字符串数组）字段用于支持多根目录挂载。旧配置只写 `web_root` 时，`load_config` 在加载阶段透明迁移：若 `web_roots` 为空且 `web_root` 非空，自动把 `web_root` 补到 `web_roots` 首位，旧 TOML 无需手动改写。

#### 多根目录管理 API（V1.3 Task 2）

Web 工作台支持挂载多个漫画根目录并在其间快速切换，与已有的 `/api/root`（单数，向后兼容）并存：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/roots` | 列出所有挂载根目录，含 `configured`（路径存在且是目录）/ `leaf_count`（叶子文件夹数）/ `is_active`（是否为当前 active） |
| POST | `/api/roots` | 新增根目录并设为 active：路径 resolve 后校验存在与目录类型（400）；加入 `web_roots` 首位并去重；同步 `web_root`；限长 20 项超出截断尾部；持久化到 user 级配置 |
| DELETE | `/api/roots/{path:path}?clear_cache=false` | 移除根目录：path resolve 后按 `os.path.normcase` 与 `web_roots` 匹配（Windows 大小写不敏感），不存在返回 404；`clear_cache=true` 时递归删除该 root 下所有 `.manga_translator/` 子目录（保留原图与 `output/`）；若删除的是 active，自动切换到 `web_roots[0]` 或置空 |
| POST | `/api/roots/{path:path}/activate` | 激活某个根目录：path 必须在 `web_roots` 中（404）；移到首位并设为 `web_root`；持久化到 user 级配置 |

所有写操作同时更新 `request.app.state.root`（运行时生效）与 `AppConfig.web_root`（持久化到 `~/.manga_translator/config.toml`）。`GET /api/roots` 对每个根目录实时调用 `discover_leaf_folders` 扫描叶子数；不存在的路径仍列出（让用户能删除）但 `configured=False` 且 `leaf_count=0`。响应体 `RootListResponse` 含 `roots: list[RootEntry]` 与 `active: str | None`，便于前端列表与高亮渲染。

##### 多根目录管理 modal（V1.3 Task 3）

首页顶部「切换目录」按钮（`#change-root-btn-top`）打开根目录管理 modal（`#roots-manager-modal`），列表化展示所有挂载根目录：

- **active 高亮**：当前 active 根目录左侧绿色边框 + 浅绿背景，meta 显示「N 个项目 · 当前」
- **失效路径标注**：`configured=false` 的路径红色显示并附「路径不存在」tooltip，让用户识别需删除的失效项
- **切换**：非 active 项显示「切换」按钮，调用 `POST /api/roots/{path}/activate`，成功后刷新列表 + 目录树 + root bar
- **删除**：每项显示「删除」按钮，原生 `confirm()` 二选一：「确定」= 删除并清缓存（`clear_cache=true`）/「取消」= 仅从列表移除（保留 `.manga_translator/` 缓存）。删除 active 项后端自动切换到 `web_roots[0]` 或置空（置空时前端 `location.reload()` 回到引导卡片）
- **添加**：modal 内「+ 添加新根目录」按钮打开目录浏览器，选定后统一走 `POST /api/roots`（与首页引导卡片的「选择漫画目录」共用 `addRootFromBrowser`），等价于切换根目录

目录浏览器 z-index 1500 叠加在根目录管理 modal（z-index 1200）之上，添加流程结束后自动回到 modal 列表。

### 校对流程

Web 工作台的核心价值是支持人工校对 OCR 与译文，避免错误译文被永久嵌入图片。

#### 1. 流程阶段指示器

项目详情页顶部有 4 步 Stepper（提取→翻译→校对→嵌字），当前阶段高亮脉冲动画，已完成阶段显示绿色对勾，未到达阶段显示灰色细圈；空状态（未提取 / 已取消 / 未知 stage）下 4 个步骤统一显示为 pending（灰色），避免误判为全部完成。

#### 2. 按钮状态机

按钮根据流水线状态自动切换：
- 空闲：显示「开始」「刷新」「删除记录」
- 运行中：显示「运行中...」「中止」「刷新」
- 暂停在校对点：显示「重新开始」「校正继续」「刷新」（Task 7 新增「校正继续」）
- 完成/失败/中止：显示「重新开始」「刷新」「删除记录」

> 「校正继续」按钮（Task 7 新增）解决用户在校对暂停态下不知道该点哪个按钮的问题：前端 `calibrateAndResume` 先 `GET /api/projects/{leaf}` 读取真实 `stage`，再按 stage 自动调用对应端点（`awaiting_extract_review/awaiting_review/awaiting_embed_review` → `/resume`；`extracted` → `/translate`；`translated/approved` → `/embed`），用户无需记忆状态与端点的对应关系。

> 「删除记录」按钮调用 `DELETE /api/projects/{leaf}` 删除 `.manga_translator/` 元数据目录（保留原图与 `output/`），用于「重新开始流程」场景：对当前提取结果不满意时清空记录后重新执行流水线。任务运行中禁用删除以避免与后台线程竞争。

#### 3. bbox 可视化编辑

通过校正与校对界面的缩略图条带选择图片后，可在左侧大图上操作 bbox 编辑器，Canvas 2D 渲染文字区域矩形框，支持：
- 拖拽四角手柄调整区域大小
- 拖拽矩形内部整体移动
- 释放鼠标自动 PATCH 保存新 bbox

#### 4. 校正与校对分屏布局（V1.1.3 Task 4 重构）

V1.1.3 起，原缩略图网格 + 全量块表已合并为 `#review-layout` 分屏布局：

- **上半区（缩略图条带）**：横向滚动展示所有图片缩略图，支持单页数量调节（`#review-page-size`）与翻页
- **下半区左侧（大图画布）**：`#review-canvas` 渲染当前选中图片，可叠加 bbox 框；在空白处拖拽可画框创建新块（弹出 `#create-block-modal` 确认）
- **下半区右侧（块列表侧边栏）**：`#review-sidebar` 渲染当前图片的所有文字块，每块含 OCR / 译文 textarea + 状态徽章（中文显示：已提取/已翻译/已校对/失败/已嵌字/已通过）+ 单块「OCR」「翻译」按钮 + 删除按钮

> 旧版全量 `table.blocks-table`（含表头全选复选框、批量工具栏）已在 V1.1.3 移除，批量操作能力将在后续任务中以侧边栏内多选形式重新提供。

V1.1.3 Task 6 起，分屏布局的核心渲染逻辑由 `app.js` 中 `class ReviewLayout` 承担：

- `render()`：入口方法，协调缩略图 / 大图 / 侧边栏 / 工具栏四个子方法
- `renderThumbnails()`：分页克隆 `#review-thumb-template`，点击缩略图切换当前图片
- `renderMain()`：Canvas 2D 绘制原图 + bbox 矩形（高亮块蓝色，其余红色），图片带 `imageCache` 避免重复加载
- `renderSidebar()`：克隆 `#review-block-row-template`，textarea blur 复用 `patchBlock()` 自动保存 OCR/译文
- `bindToolbarEvents()`：单页数量调节（5-50）/ 上一页 / 下一页，用 `dataset.bound` 去重
- 初始化在 `DOMContentLoaded` 回调中执行，`project.html` 通过 Jinja2 注入 `window.projectImages`，实例挂到 `window.reviewLayout` 供后续 Task（轮询 / 创建块 / 删除块）访问

##### 图块双向高亮联动（V1.1.3 Task 7）

校正界面分屏布局支持左侧 canvas 与右侧块表之间的双向高亮联动，用户在任一侧点击块时另一侧自动同步高亮：

- **点击 canvas 块**（`renderMain()` 内绑定，用 `dataset.boundClick` 去重避免重复绑定）：
  - 通过 `getBoundingClientRect` 计算点击坐标（比 `offsetX/Y` 跨浏览器更稳定）
  - 遍历 `img.blocks`，bbox 乘以 `this.scale` 后命中测试
  - 命中：设置 `selectedBlockId` → 重绘 canvas（命中块蓝色高亮，其余红色）→ 调用 `highlightSidebarRow()` 高亮右侧行
  - 未命中：清空 `selectedBlockId` → 重绘 canvas → 移除所有右侧行的 `.highlighted` 类
- **点击右侧块表行**（`renderSidebar()` 内 forEach 中绑定到 `.review-block-row`）：
  - 排除 `TEXTAREA` / `BUTTON` 目标，避免影响编辑与删除按钮的默认行为
  - 调用 `highlightCanvasBlock()` 重绘 canvas + 可选滚动 canvas 容器到块位置
- `highlightSidebarRow(blockId)`：移除所有 `.highlighted` → 给匹配行加类 → `scrollIntoView({ behavior: 'smooth', block: 'nearest' })` 平滑滚动到可见区域
- `highlightCanvasBlock(blockId)`：设置 `selectedBlockId` → 调用 `renderMain()` 重绘 → 若 canvas 容器可滚动则用 bbox 中心点 `scrollTo` 居中显示

#### 5. 键盘快捷键

- **Tab**：跳转到下一个块编辑区
- **Ctrl+S**：强制保存当前编辑区
- **Esc**：关闭 modal
- **点击 modal 外侧背景**：关闭 modal（与 Esc 互补，覆盖 bbox / compare / ocr-review / create-block / directory-browser / roots-manager 6 个 modal）

#### 6. OCR 校对模式

进入左右分栏视图逐块校对 OCR 结果：
- 左侧：大图 canvas 叠加 bbox 框，当前块蓝色高亮
- 右侧：OCR 文字可编辑 + 保存状态 + 操作按钮
- **J** / **↓**：下一块，**K** / **↑**：上一块
- **R**：重新 OCR 当前块（裁剪原图 bbox → manga-ocr 重跑）
- **Ctrl+S**：保存当前块

> V1.1.3 Task 4 移除原 `.image-grid-toolbar` 中的「OCR 校对模式」入口按钮，新入口将由 Task 6+ 在 `#review-layout` 工具栏中重新提供。

#### 7. 仅提取阶段（通过阶段开关）

V1.1 起「仅提取」按钮已移除，改用统一的「开始」按钮 + 流水线阶段开关面板实现同等效果：
- 取消勾选「翻译」与「嵌字」阶段开关
- 勾选「提取后暂停校对」开关
- 点击「开始」即只执行 OCR 检测与识别，跳过翻译和嵌字，提取完成后自动暂停供人工校正

如需删除当前提取记录重新开始流程，点击「删除记录」按钮（删除 `.manga_translator/` 元数据目录，保留原图与 `output/`）。

#### 8. 嵌字前后对比

嵌字完成后，可通过「重新嵌字此图」触发重新嵌字，拖拽分界线对比原图与嵌字后效果。

> V1.1.3 Task 4 移除原图片卡片上的「重新嵌字此图」按钮（`.reembed-btn`），新入口将由 Task 6+ 在 `#review-layout` 中重新提供。

#### 9. 通过校对

校对暂停态下点击「校正继续」按钮（Task 7 新增）即可自动恢复流水线：前端读取 `stage` 后自动选择 `/resume`、`/translate` 或 `/embed` 端点，无需用户判断当前所处的暂停阶段。
后端仅嵌字 `reviewed` 状态的块，`translated` 状态的块保留原图（不擦除不嵌字）。

> Task 7 前「通过校对，继续下一阶段」按钮（approve-btn）保留在状态机 `paused` 分支中作为兜底，但默认轮询进入 `resumable` 态显示「校正继续」。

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

默认 `optimizer_tools_dir` 为空字符串（跳过优化）。需要启用图像优化时，在 config.toml 或设置页配置工具目录：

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
optimizer_tools_dir = "/your/path/to/tools"  # 按实际路径填写；留空则跳过优化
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
│   │   ├── pages.py              # HTML 页面（/ /projects/{leaf}；v1.1.5 日志改为 API + 弹窗）
│   │   ├── projects.py           # 项目 JSON API + start/abort/extract/translate/embed/resume/approve/progress/logs
│   │   ├── images.py             # bbox 预览 API + embedded 图片端点
│   │   ├── blocks.py             # 块编辑 API + 批量更新 + 单块 reocr/retranslate/reembed
│   │   ├── config.py             # 配置管理 API + Ollama/字体测试
│   │   └── fs.py                 # 文件系统浏览 API
│   ├── templates/
│   │   ├── base.html
│   │   ├── index.html
│   │   └── project.html
│   └── static/
│       ├── css/
│       │   ├── base.css          # 全局基础样式与变量 + 按钮基础 + 导航栏
│       │   ├── components.css    # 状态徽章 + 进度条 + toast + 保存状态 + 按钮语义类 + 引导卡片
│       │   ├── layout.css        # 图片网格 + 块表 + 项目树 + 阶段开关 + 嵌字预览 + 校正分屏 + 响应式
│       │   └── modals.css        # bbox 编辑器 + OCR 校对 + 对比滑块 + 目录浏览器 + 根目录管理 + 日志/错误弹窗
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

# 仅运行 Web 模块测试（含前端 E2E）
pytest tests/web/ -v

# 仅运行前端 E2E 测试（需安装 pytest-playwright + 浏览器内核）
pytest tests/web/test_e2e_browser.py -v
```

测试策略：
- 单元测试：mock 外部依赖（manga-ocr、comic-text-detector、Ollama HTTP）
- 集成测试：完整流水线（mock ML 依赖，真实文件 IO）
- 前端 E2E 测试：pytest-playwright 驱动真实 Chromium 验证 vanilla JS 行为
- 覆盖率目标：core 模块 ≥ 85%（含 inpainter / image_optimizer 单元测试；detector/ocr 因封装外部库，靠集成测试覆盖）

### 前端 E2E 测试（pytest-playwright）

项目前端为 FastAPI + Jinja2 + vanilla JavaScript 架构（无 node_modules / 无 JS 测试框架），
采用 `pytest-playwright` 复用 pytest 作为统一测试入口，驱动真实 Chromium 浏览器验证页面行为。

**首次使用前需安装浏览器内核**（仅一次，安装到系统默认位置）：

```bash
python -m playwright install chromium
```

**测试覆盖场景**（`tests/web/test_e2e_browser.py`）：

- `test_first_extract_auto_refreshes_page`：首次提取完成后页面自动 reload 显示校正界面
- `test_refresh_button_updates_review_layout`：刷新按钮真正刷新 ReviewLayout 内容

**测试原理**：

1. `live_server` fixture 在子线程启动 uvicorn 监听随机端口，浏览器走真实 HTTP
2. `_install_extract_mocks` 用 monkeypatch 替换 `Detector.detect` / `OCR.recognize` 让提取快速成功
3. 复用 `tests/web/conftest.py` 的 `test_root` fixture（2 个叶子各 2 张图）
4. 未安装 playwright 时整模块跳过（`pytest.importorskip`），不影响纯 Python 测试套件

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
  - ✅ 块编辑 API（PATCH /blocks/{id}、POST /blocks 创建新块）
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

## 变更记录

### OCR 与检测
- comic-text-detector 自定义 TextDetector 实现文字检测（内嵌于 manga_translator.core）
- manga-ocr 文字识别，竖排/横排自动检测
- 右键菜单新建文字块（替代原左键拖拽创建）
- 块编号自动顺延，新增块时 Project.add_block 生成 `blk_{img_idx:03d}_{new_block_idx:03d}` 格式 id
- 单张/全部图片重新提取 OCR
- 批量重新 OCR / 重新翻译（当前图片所有块）
- 单块 OCR / 翻译按钮（badge 风格）
- manga-ocr safetensors 强制（规避 torch.load CVE-2025-32434）

### 翻译
- Ollama 本地 LLM 翻译，故事级上下文 + 分块摘要保证连贯
- 多翻译后端支持（Ollama / DeepSeek / Qwen / GPT / Kimi API）
- qwen3 系列 /no_think 关闭 thinking 模式，避免空输出
- Ollama chat template 失败时自动回退 /api/generate（raw prompt）
- num_predict 8192 确保多块翻译输出充足（NUM_PREDICT_RATIO 0.5）
- Token 预算一次性全局计算（固定比例，消除 AutoTokenizer 外部依赖）
- 单块翻译容错解析（LLM 返回纯文本时直接作为译文）
- Ollama /api/chat 返回空内容时记录诊断信息并抛错

### 嵌字
- 无字版项目嵌字模式：按文件名 stem 对应原图嵌字，跳过背景修复
- 描边字体（黑白双层）：无背景修复也能在任何底色上清晰可读
- V1.17：无字嵌字保持原文颜色（原文粉色→译文粉字白边）
- 块级位置/字体调整，支持同项目混排多种字体
- 嵌字前后对比 + 嵌字调整模式
- 嵌字导出到原项目同层级新建文件夹（文件夹名 = export_prefix + 原名 + export_suffix）
- 嵌字导出路径末尾空格 FileNotFoundError 修复（配置层 + 导出层双层 rstrip 防御）

### Web 工作台
- 多根目录管理 modal（列表化切换/删除/添加漫画库）
- 分屏校正布局（缩略图条带 + 大图画布 + 块列表侧边栏）
- 图块双向高亮联动（点击 canvas 块 ↔ 侧边栏行高亮）
- 流程模块化（3 阶段开关 + 暂停校对）
- V1.17.5：合并「嵌字」与「导出」为单一「嵌字并导出」阶段（前端 UI + localStorage 旧数据自动迁移）
- V1.17.5：favicon.ico 图标添加（消除浏览器 404 请求）
- V1.17.5：CUDA 预检 —— 保存 cuda 设备配置时检查 onnxruntime CUDAExecutionProvider 可用性，不可用返回 warning 提示安装环境
- V1.17.5：onnxruntime → onnxruntime-gpu 1.23.2（自带 CUDA 运行时 DLL，RTX 4070 GPU 加速 LaMa 修复）
- V1.17.6：嵌字失败状态一致性修复 —— 全部块嵌字失败时 project.stage 标记为 failed（不再误显示绿色"已嵌字"）；task_manager 读取实际 stage 决定 task_status；前端 polling done 分支动态使用 data.stage 渲染徽章（不再硬编码 embedded）
- V1.17.6：CUDA 预检 warning 改进 —— warning 包含当前 Python 路径与 onnxruntime providers 列表，帮助诊断 Web 服务使用的 Python 与安装 onnxruntime-gpu 的环境不一致问题
- V1.17.6：CUDA 环境诊断可视化面板 —— 设置页「嵌字」区域新增「检测 CUDA 环境」按钮，点击后渲染诊断面板：状态横幅（绿色/红色）、Python 路径、onnxruntime 版本、providers 徽章（CUDAExecutionProvider 绿色高亮）、GPU 名称与 torch.cuda 状态、针对性提示（环境不一致/未安装/CUDA Toolkit 缺失）；后端新增 GET /api/config/cuda-check 端点集中返回 onnxruntime + torch CUDA 检测结果
- V1.17.6：翻译解析中文引号容错 —— LLM（如 qwen3.5-abliterated）在中文语境下倾向用中文引号 " " (U+201C/U+201D) 包裹 JSON 值导致 json.loads 失败（单块时容错生效，多块时全部失败）；_parse_translation_json 新增尝试 2（中文引号归一化）和尝试 4（正则逐项提取，处理截断场景）；翻译 prompt 新增「禁止使用中文引号」约束
- V1.17.6：onnxruntime-gpu 覆盖防护 —— pyproject.toml [gpu] 依赖添加互斥注释，说明 onnxruntime（CPU）与 onnxruntime-gpu 模块名相同，同时安装会导致后装者覆盖前者文件
- V1.17.7：工作流完成后「重新开始」支持按勾选阶段强制重做 —— 前端在 done/failed/cancelled 状态点「重新开始」时传 force_rerun=true；runner 对勾选启用的阶段传 force=True 给 translate/embed（绕过 stage=embedded 跳过判断）；导出图片重名自动重命名（stem_1.ext, stem_2.ext...）保护已有导出文件不被覆盖
- V1.17.8：onnxruntime-gpu CUDA DLL 自动发现 —— Windows 下未安装系统级 CUDA Toolkit 时 onnxruntime-gpu 报 error 126（找不到 cudart64_12.dll / cudnn64_9.dll）。_onnx_utils 新增 _ensure_torch_cuda_dlls()，创建 ONNX session 前自动把 PyTorch 自带的 torch/lib 目录加入 DLL 搜索路径（os.add_dll_directory），复用 torch 2.6+cu124 已有的 CUDA 12 + cuDNN 9 DLL，免装系统级 CUDA；进程内只执行一次，找不到 torch 则静默跳过回退 CPU
- V1.17.8：LaMa bbox 扩边比例可配置 —— 原 _lama_base 硬编码 0.1（10%）导致修复区域明显大于实际文字框。新增 AppConfig.inpainter_expand_ratio（默认 0.03=3%），前端设置页「修复扩边比例」输入框可调（0~0.5）；embed/runner/task_manager/blocks 全链路透传；settings.js 修复 step 含小数点的 number 字段用 parseFloat 避免 0.03 被截为 0
- V1.17.9：工作流完成提示音 —— 单项目 done 状态与批量任务全部完成时播放叮咚提示音（复用 playPauseBeep，与暂停提示音同机制）；project-tree.js 新增 error-modal.js 的 playPauseBeep 导入
- V1.17.9：white 后端改为背景色检测填充 —— 原 WhiteFillInpainter 硬编码纯白填充，对灰底/黑底漫画留下明显白块。改为检测 bbox 外围 5px 环带的中位数 RGB 作为背景色，用该颜色填充 bbox 区域；中位数对少量线稿/网点噪声鲁棒；bbox 覆盖整图无外围像素时回退白色；保留类名兼容已有配置与测试
- V1.17.9：新增 big_lama_manga 漫画特化修复后端 —— 基于 dmMaze/anime-manga-inpainting 的 big-lama 漫画特化版权重（TorchScript .pt 格式），专为漫画线稿/网点还原优化，效果优于通用 LaMa large。需 torch 可选依赖；forward 签名 (image, mask) 与 manga_inpaintor 一致；输入尺寸 1024×1024 保留更多细节。解决 torch.jit.load 不支持中文路径问题：检测到路径含非 ASCII 字符时自动复制到系统临时英文路径加载，close() 时清理
- V1.17.10：嵌字逻辑重构为整图修复 —— 原 _embed_image 逐块调用 inpainter.fill（N 块 = N 次推理），改为合并所有 bbox 为单个 mask 单次调用 inpainter.fill_many（N 块 = 1 次推理），效率提升并消除逐块修复接缝。InpainterBackend 协议新增 fill_many 接口，各后端（white / lama_large / big_lama_manga）实现整图修复逻辑；_embed_image 拆分为预提取颜色 → 整图修复 → 批量渲染三阶段，修复前从原图提取文字颜色避免修复后丢失
- V1.17.10：新增「保留无字版」配置项 —— AppConfig.keep_clean_image（默认 False），前端设置页「修复扩边比例」下方新增复选框。勾选后嵌字时将修复后的无字版底图保存到导出目录 clean/ 子目录，便于后续作为无字版项目嵌字底图使用；settings.js 支持 checkbox 类型配置的加载与保存
- V1.17.10：修复非 white 后端嵌字卡死 —— _InpainterWithFallback 包装器仅实现 fill 未实现 fill_many，V1.17.10 整图修复重构后 embed 调用 fill_many 抛 AttributeError 不在 embed/task_manager 捕获范围内，被 ThreadPoolExecutor 吞掉导致任务永远卡在 running。补全 fill_many 委托方法（与 fill 一致的 ModelDownloadError 回退逻辑）+ close 资源释放；embed.py 异常捕获增补 AttributeError 作为防御
- V1.17.11 Part A：修复 keep_clean_image 与 inpainter_expand_ratio 链路断裂 —— PipelineConfig schema 未声明字段，pydantic v2 extra=ignore 静默丢弃前端配置，导致勾选「保留无字版」后 clean/ 子目录未生成、扩边比例调整不生效。补齐 schema 字段 + buildBatchPayload 枚举字段（含 stroke_width）
- V1.17.11 Part B：SSE 实时推送替换短轮询 —— 单项目详情页与批量任务的前端 2s setInterval 轮询改为 EventSource SSE 订阅，状态变化实时推送（延迟从 2s 降至接近 0）。后端 TaskManager 新增发布订阅机制（asyncio.Queue 供 SSE 端点 + thread-safe queue.Queue 供 BatchTaskManager 子线程），_notify 通过 loop.call_soon_threadsafe 跨线程投递全量快照；ProgressTracker callback 注入实现进度增量自动通知（无需改 runner/embed）；cancel/status 跳变点显式 _notify。新增 GET /api/projects/{leaf}/events 与 GET /api/projects/batch/{id}/events SSE 端点（心跳保活 + clear_status 哨兵退出双保险）；get_progress 端点复用 _build_progress_snapshot 避免实现漂移。BatchTaskManager 内部 500ms 轮询改为 subscribe_threadsafe 事件订阅。前端 polling.js 抽取 handleProgressData（running 态仅更新进度条不调 refreshProject 避免高频重渲染，跳变时才刷新 + 提示音）；visibilitychange 隐藏时关闭 SSE 节省连接。保留 GET /progress 一次性查询（页面加载/SSE 连接前补刷）与首页 5s 轻量轮询（开销小收益低）
- 校正继续按钮（自动读取 stage 选择 resume/translate/embed 端点）
- 阶段开关与批量选择状态全局持久化（localStorage）
- 任务失败弹出错误分类 modal（含建议操作）
- 项目列表勾选取消后计数归零修复
- 翻译暂停刷新后单块按钮显隐修复
- 设置页测试连接简化 + 模型下拉选择器
- 删除记录后按钮复位为「开始」修复（同步清理 task_manager 内存任务表）
- 嵌字导出路径末尾/开头空格 FileNotFoundError 修复
- 跨标签页项目列表刷新（storage 事件）
- 暂停时自动刷新 + 双音节提示音（Web Audio API 现场合成）
- 目录树浏览 + 检索 + 批量处理
- 重新提取 + 嵌字调整
- Modal 背景点击关闭 + ESC 关闭
- 首页自动刷新 + 运行中项目黄色高亮 + 「运行中」徽章
- 阶段开关持久化端点（PATCH /api/projects/{leaf}/stage-switches）
- 项目详情页根据真实 task_status 恢复按钮状态
- 状态徽章中文化（STAGE_LABELS / STATUS_CN 映射）
- 创建/删除文字块 API + 拖动调整块位置
- 校正界面刷新失效修复（同步 reviewLayout.images 并 render）
- 阶段完成后界面自动刷新（running→paused 跳变触发）
- 校正继续按钮不显示修复（GET /api/projects/{leaf} 返回 task_status）
- 首次提取完成后页面自动刷新
- 阶段完成暂停态正确标记（直接检查 final_stage）
- DOMContentLoaded 立即查询任务状态
- 项目列表无法勾选 bug 修复（移除 preventDefault）
- 创建新文字块弹窗关不掉修复（style.display 控制）
- 批量工具栏改为勾选框形式
- 图片略微放大至 1.2 倍便于校正
- 打开项目目录按钮（跨平台文件管理器）
- Stepper 空状态 bug 修复
- 任务运行中禁用阶段开关
- 无法删除提取记录重新开始流程修复（DELETE 端点）
- 按钮文案冗余修复（「开始提取与翻译」→「开始」）
- 创建块后不显示修复（selectedImage 引用同步）
- 日志改为页内弹窗查看 + Del 键快捷删除选中块
- 多翻译后端配置 UI（动态显示 API Key / Base URL / 模型）
- 前端 E2E 测试框架（pytest-playwright 驱动真实 Chromium）

### 配置与基础设施
- pydantic-settings 类型安全配置，从 .env / config.toml 加载
- 仓储模式抽象数据库访问，domain 层不依赖 ORM
- 多修复后端：white / lama_fp32 / lama_large（INPUT_SIZE 512x512，移除已下线的 manga 后端）
- 图像输出优化：jpegoptim/oxipng/pngquant/cwebp + ICC 保留 + 4:4:4
- 断点续做：每阶段状态写入 project.json
- pytest tmp_path_retention_policy = "none" 自动清理临时文件
- HF_HOME 国内镜像 + safetensors 强制（CVE-2025-32434 修复）
- PyTorch / torchvision / torchaudio 版本同步
- 移除 output/ 导出模式 + 叶子文件夹检测增强
- 快捷启动脚本（Windows + POSIX 双平台）
- 代码结构优化（S1-3/S2/S3）：
  - 巨型文件拆分：projects.py 拆为 4 个路由子模块（lifecycle/batch/rework/reference）；tasks.py 拆为 task_manager.py + batch_task_manager.py；app.js（4335 行）拆为 7 个 ESM 模块；style.css（2125 行）拆为 base/components/layout/modals 4 个文件
  - HTTP 客户端复用：config.py 路由层直接 httpx.get 改用 OllamaTranslator.health_check() / list_models()，translator 实例统一 with 语法管理生命周期
  - 魔法数提取：task_max_workers / http_timeout / batch_poll_interval / max_web_roots 提取到 AppConfig，CLI host/port 默认从配置读取
  - warnings 局部化：comic_text_detector 模块级 filterwarnings('ignore') 移到调用边界 with catch_warnings()
  - jpeg_quality 默认值统一为 100（AppConfig / DEFAULT_JPEG_QUALITY / OptimizerConfig 三处对齐），最大限度保证导出质量
  - fs.py 盘符硬编码提取为 _WINDOWS_DRIVE_LETTERS 常量（跳过 A/B 软盘保留盘符）
  - 死代码清理：_MAX_WEB_ROOTS 常量删除（已由 AppConfig.max_web_roots 取代）
  - docstring 补充：build_project_tree / Project 类标注架构位置与未来拆分方向

---

## 设计文档

完整设计见 [.trae/documents/manga-translator-design.md](.trae/documents/manga-translator-design.md)。

## 许可证

MIT
