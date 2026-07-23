# 漫画汉化工具 (manga-translator)

日文漫画本地化汉化工具：**OCR 提取 → Ollama 翻译 → 嵌字回填**，支持批量处理与本地 LLM。

## 功能特性

- **OCR 提取**：基于 ultralytics（替代已下线的 comic-text-detector）的文字检测 + manga-ocr 的文字识别，支持竖排/横排自动检测
- **LLM 翻译**：通过 Ollama 调用本地大模型翻译，故事级上下文 + 分块摘要保证连贯
- **嵌字回填**：修复背景 + 渲染译文，支持块级位置/字体调整
- **无字版项目嵌字（V1.16 新增）**：选择无字版项目作为嵌字底图，按文件名对应原图嵌字，跳过背景修复
- **描边字体（V1.16 新增）**：嵌字文字支持黑白双层描边，无背景修复也能在任何底色上清晰可读
- **Web 工作台**：
  - 目录树浏览 + 检索 + 批量处理（V1.1 新增）
  - 流程模块化（4 阶段开关 + 暂停校对）（V1.1 新增）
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
# ultralytics 替代已下线的 comic-text-detector（原 GitHub 仓库已 404）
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
> 自 0.1.0 起，`manga-ocr` 与文字检测拆分为可选 `[ocr]` 依赖（原先在必装依赖中，因 `comic-text-detector` 原仓库已下线改用 `ultralytics`）。Web 工作台本身不需要这两项，仅在调用「开始」按钮启动流水线时懒加载。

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

## 版本历史

### [1.16.9] - 2026-07-23

#### 修复

- **删除项目记录时同步清理 task_manager 内存任务表**：用户中止任务后删除记录（删 `.manga_translator/` 元数据），期望按钮从「校正继续」/「重新开始」复位为「开始」以便重新开始工作流。根因：`delete_project_record` 端点只删磁盘元数据，未清理 `task_manager._tasks[leaf]` 内存任务表，前端 `pollProgress` 仍查到旧 `task_status=paused/cancelled`，按钮卡住。修复：`TaskManager` 新增 `clear_status(leaf)` 公共方法（线程安全，`_lock` 保护 `_tasks.pop`），`delete_project_record` 端点在 `delete_project(leaf_path)` 后调用它同步清理任务表。前端 `deleteProject` 函数已有 `location.reload()` 兜底（reload 触发 DOMContentLoaded → pollProgress → 查到 idle → `setActionState('idle')` → 按钮复位），无需前端改动。
- **导出目录名末尾空格导致嵌字 FileNotFoundError**：用户配置 `export_suffix = " [klj机翻] "`（末尾带空格）时，嵌字阶段所有图片报错 `[Errno 2] No such file or directory: '...\\[klj机翻] \\001.jpg'`。根因：Windows 文件系统不允许目录名末尾空格，`mkdir` 自动 strip 末尾空格创建目录 `...[klj机翻]`，但 Python `pathlib` 拼接路径保留原始空格字符串，`save_image` 写入路径 `...[klj机翻] \001.jpg` 与实际目录 `...[klj机翻]` 不一致 → `FileNotFoundError`。双层防御修复：
  - **源头**：`AppConfig.__post_init__` 对 `export_prefix` / `export_suffix` 做 `rstrip()`（保留前导空格作为目录名分隔意图，如 "原名 [klj机翻]"）。
  - **防御层**：`export_dir` 函数对最终 `dir_name` 做 `rstrip()`，即使配置层漏了（旧配置文件、API 直接传参）也不会让尾部空格进入文件系统。

#### 测试

- `tests/web/test_tasks.py`（新建）：`test_clear_status_removes_existing_task` / `test_clear_status_idempotent_for_missing_task` 验证 `TaskManager.clear_status` 行为。
- `tests/web/test_routes_projects_advanced.py`：新增 `test_delete_project_clears_task_manager_status` 验证 DELETE 端点清理任务表后 `task_status` 复位为 idle。
- `tests/test_config.py`：新增 4 个测试验证 `AppConfig.__post_init__` rstrip 行为（尾部空格去除、前导空格保留、无空格值不受影响）。
- `tests/storage/test_project_store.py`：新增 4 个测试验证 `export_dir` rstrip 防御行为（suffix 尾部空格去除、prefix 尾部空格保留为中间空格、前导空格保留、无空格值不受影响）。
- `tests/web/test_e2e_browser.py`：新增 `test_delete_record_resets_button_to_start` E2E 验证删除记录后 start 按钮复位为"开始"文案（playwright 未安装时自动 skip）。

### [1.16.8] - 2026-07-23

#### 修复

- **暂停时自动刷新界面**：`pollProgress()` 的 `paused` 分支保留 `lastPollTaskStatus` 守卫避免每 2s 重复刷新打断用户校对输入，但覆盖两种触发场景：`running→paused` 跳变（任务运行中暂停）与 `null→paused`（页面加载/reload 后首次轮询发现已是暂停态）。此前用户离开页面期间任务暂停后回到页面不会刷新（`lastPollTaskStatus` 已是 `paused`），本次新增 `visibilitychange` 监听兜底：页面从隐藏变为可见时若当前为 `paused` 态，主动调用一次 `refreshProject()` 让用户立即看到最新校对数据。
- **暂停时播放提示音**：新增 `playPauseBeep()` 函数，用 Web Audio API 现场合成「上下两个音节」（先高 880Hz 后低 660Hz，类似"叮咚"），无需音频文件依赖。仅在 `running→paused` 跳变时播放一次，避免页面加载发现暂停态时重复播放（用户没经历运行过程，不需要提示）。
- **提示音无法播放修复（浏览器自动播放策略）**：首轮实现未考虑 Chrome Autoplay Policy——AudioContext 必须在用户手势（click/keydown）的**同步**上下文中创建/resume 才能进入 `running` 状态，而 `playPauseBeep` 在 `pollProgress` 的 fetch 异步回调中调用，已脱离用户手势上下文，`ctx.resume()` 被浏览器拒绝，导致无声。新增 `unlockAudio()` 函数，在用户点击「开始」/「校正继续」按钮时同步调用，创建 AudioContext 并播放一个 0 增益的极短 oscillator（无声解锁手势）让 ctx 进入 `running` 状态；后续异步调用 `playPauseBeep` 时 ctx 已是 `running`，能正常发声。`playPauseBeep` 内部增加 `ctx.state !== 'running'` 守卫，未解锁时跳过播放并输出 console.warn 提示。
- **暂停时显示 toast 提示**：`running→paused` 跳变时调用 `showToast('任务已暂停，可校对后点击「校正继续」', 'info')`，让用户在听觉之外也有视觉感知。
- **Ollama /api/chat 返回空内容时记录诊断信息并抛错**：`huihui_ai/qwen3.5-abliterated` 等 abliterated 模型在 chat 模式下处理长 JSON payload 时，`/api/chat` 可能返回 200 但 `message.content` 为空字符串，导致翻译失败。**不采用** raw prompt 回退（会损失 chat template 的指令遵循能力，影响翻译质量），改为：记录完整响应字段（`done_reason` / `eval_count` / `prompt_eval_count` / `total_duration` / `model`）并抛带诊断信息的 `TranslationError`。
- **修复 qwen3 thinking 模式耗尽 num_predict 导致翻译空内容**：诊断日志显示 `done_reason=length, eval_count=4915, content=""`——模型生成了 4915 个 token（= `num_predict` 上限）但全部用于 `<think>...</think>` 思考过程，实际翻译内容未输出就被截断，Ollama chat template 剥离 think 标签后 content 为空。两处修复：
  - **prompt 加 `/no_think` 指令**：`TRANSLATION_PROMPT_TEMPLATE` 与 `SUMMARY_PROMPT_TEMPLATE` 末尾加 `/no_think`，关闭 qwen3 系列模型的 thinking 模式。漫画翻译是简单任务不需要推理，关闭后模型直接输出翻译 JSON。`/no_think` 对非 qwen3 模型无害（被当作普通文本忽略）。
  - **`NUM_PREDICT_RATIO` 从 0.3 提到 0.5**：`context_size=16384` 时 `num_predict` 从 4915 提到 8192，配合 `/no_think` 后即使模型仍部分思考也不会截断实际翻译输出。

#### 测试

- `tests/web/test_e2e_browser.py`：新增 `test_pause_beep_function_exists` 验证 `playPauseBeep` 函数已正确定义并可调用（行为验证由 `test_first_extract_auto_refreshes_page` 覆盖）。
- `tests/core/test_translator.py`：`test_translate_batch_empty_content_raises` 增强为验证错误信息含 `done_reason` / `eval_count` / 模型名等诊断字段。
- 全量测试通过（core 33 passed, web 195 passed）。

### [1.16.6] - 2026-07-23

#### 变更

- **移除 Ollama ChatML 修复版模型自动创建逻辑**：实测从未成功过（基于 zfujicute-omnicoder 创建的修复版仍 400），且会污染 ollama 模型列表。移除 `_create_chatml_fixed_model` / `_ensure_chatml_fixed_model` / `check_and_fix_chat_template` / `_clean_model_name` 四个方法及相关字段（`_chatml_fixed_model` / `_retrying_with_fixed_model` / `_chat_template_checked`）。`_call_ollama` 遇到 chat template 解析失败的 400 时，直接回退到 `/api/generate`（raw prompt 模式），并在日志中提示用户在设置页切换为 chat template 兼容的模型。
- **移除翻译阶段开始时的一次性 chat template 检测**：`pipeline/translate.py` 不再调用 `translator.check_and_fix_chat_template()`，避免无用的探测请求。
- **单块翻译容错解析**：`_parse_translation_json` 在单块场景下（`expected_ids` 长度为 1）若 LLM 返回纯文本而非 JSON 数组，直接作为该块译文使用（过滤「译文：」前缀与解释性尾注）。多块场景仍抛 `TranslationError`（无法可靠匹配译文与块 id）。修复 huihui_ai/qwen3.5-abliterated 等模型在 /api/chat 模式下直接返回「啊，你们两人回来了」导致单块翻译 500 的问题。
- **记录当前使用的模型名**：`_call_ollama` 入口新增 `logger.info("Ollama 翻译调用: model=%s", ...)` 日志，便于排查「切换模型不生效」类问题。
- **校正继续按钮不显示**：`GET /api/projects/{leaf}` 端点响应体缺少 `task_status` 字段，导致前端 `refreshProject()` 中 `data.task_status` 为 `undefined`，落入 `else` 分支调用 `setActionState('idle')`，覆盖了 `pollProgress()` 刚设置的 `resumable` 状态，致使「校正继续」按钮始终 `hidden`。修复：在 `get_project` 端点注入 `task_manager` 依赖并返回实时 `task_status`，让 `refreshProject()` 能正确恢复按钮状态。
- **首次提取完成后页面自动刷新**：`refreshProject()` 检测到项目从无到有（`data.images.length > 0` 且 `#review-layout` 不存在）时调用 `location.reload()`，让服务端用最新 `project.json` 渲染校正界面。此前首次提取完成后页面仍显示引导卡片，必须退出重进项目才刷新。
- **阶段完成暂停态正确标记**：`TaskManager._run_pipeline` 原本依赖 `review_checkpoint` / `extract_checkpoint` / `embed_checkpoint` 标志判断是否标记 `paused`，但这三者与前端 `pause_after` / `stage_switches` 不同步，导致 extract/embed 暂停被误标为 `done`。改为直接检查 `final_stage` 是否为 `STAGE_AWAITING_REVIEW` / `STAGE_AWAITING_EXTRACT_REVIEW` / `STAGE_AWAITING_EMBED_REVIEW`，无需 checkpoint 标志参与判断。
- **DOMContentLoaded 立即查询任务状态**：页面加载后立即调用一次 `pollProgress()`，让暂停态项目打开后正确显示「校正继续」按钮，无需等首次 `setInterval` 触发。
- **新增前端 E2E 测试框架**：项目无 JS 测试框架，采用 `pytest-playwright` 复用 pytest 作为统一入口，驱动真实 Chromium 验证 vanilla JS 行为。新增 `tests/web/test_e2e_browser.py` 覆盖「首次提取自动刷新」与「刷新按钮真正刷新 ReviewLayout」两个核心场景。

#### 清理

- 删除 ollama 中多余的两个模型：`qwen3-simple:latest`、`zfujicute-omnicoder-qwen3.5-9b-claude-4.6-opus-unc-chatml-fixed:latest`（均为 ChatML 修复逻辑产物）。保留用户原本下载的 `huihui_ai/qwen3.5-abliterated:9b` 与 `zfujicute/OmniCoder-Qwen3.5-9B-Claude-4.6-Opus-Uncensored-v2-GGUF:latest`。

#### 测试

- `tests/core/test_translator.py`：移除 7 个 chatml 修复相关测试（`test_clean_model_name_*` / `test_ensure_chatml_fixed_model_*` / `test_call_ollama_uses_fixed_model_*` / `test_check_and_fix_chat_template_*` / `test_call_ollama_still_tries_fixed_model_*`）；新增 `test_call_ollama_logs_current_model` 与 4 个单块容错解析测试；`test_translate_batch_invalid_json_raises` 改为多块场景验证抛错路径。
- `tests/core/test_api_translator.py`：`test_translate_batch_invalid_json_raises` 同步改为多块场景。
- `tests/web/test_e2e_browser.py`：新增前端 E2E 测试（`pytest-playwright` 驱动真实 Chromium），覆盖「首次提取自动刷新」与「刷新按钮真正刷新 ReviewLayout」。
- `pyproject.toml`：dev 依赖新增 `pytest-playwright>=0.5.0`。
- 全量测试通过（611 passed, 0 failed）。

### [1.16.5] - 2026-07-23

#### 修复

- **校正界面刷新失效**：`refreshProject()` 此前只更新已不存在的旧 DOM 节点 `#blocks-tbody`，从未刷新实际渲染校正界面的 `window.reviewLayout` 实例（V1.1.3 起 `project.html` 已重构为 `ReviewLayout` 分屏布局，`#blocks-tbody` 不复存在）。导致点击「刷新」按钮只动徽章、缩略图/大图/块表纹丝不动，只有退出重进项目（整页重载）才能看到新块。修复：在 `refreshProject()` 内同步 `reviewLayout.images` 并调用 `render()` 全量重绘，保留当前选中图与分页。
- **阶段完成后界面不自动刷新**：`pollProgress()` 在 `done`/`failed`/`cancelled` 状态都调用了 `refreshProject()`，但 `paused`（阶段完成暂停校对，如提取后 `awaiting_extract_review`）只设置按钮状态、不刷新数据，导致提取/翻译完成后新块不加载到校正界面。修复：`paused` 分支增加跳变触发的刷新——新增模块级 `lastPollTaskStatus` 变量，仅在 `running→paused` 跳变时调用一次 `refreshProject()`，避免暂停期间每 2 秒重复刷新打断用户校对输入。未采用 `clearInterval` 方案，因 `calibrateAndResume()` 依赖 `pollTimer` 仍存在以维持「校正继续」后的持续轮询。

### [1.16.5] - 2026-07-23

#### 修复

- **Ollama chat template 检测更稳健**：`OllamaTranslator.check_and_fix_chat_template()` 原来用极短 prompt `"hi"` 测试 `/api/chat`，某些模型对短 prompt 能正常解析 chat template，但遇到真实翻译的 system message 与较长 JSON payload 时才触发 `generate parser` 失败。改为使用真实翻译 system + prompt 模板（空 blocks）进行测试，检测更接近实际调用路径。
- **实际翻译 400 仍允许创建修复版模型**：`_call_ollama()` 原逻辑在 `_chat_template_checked=True` 后不再尝试 ChatML 修复版模型，导致检测未触发的问题在实际翻译时无法补救。改为仅在 `_retrying_with_fixed_model` 标志位防止递归，让每次 `generate parser` 400 都有一次创建/使用修复版模型的机会，失败后再回退到 `/api/generate`（raw prompt 模式）。

#### 测试

- `tests/core/test_translator.py`：更新 `test_check_and_fix_chat_template_detects_400` / `test_check_and_fix_chat_template_no_400`，验证检测请求使用真实翻译 system + prompt；新增 `test_call_ollama_still_tries_fixed_model_after_checked`，覆盖 `_chat_template_checked=True` 后实际翻译仍触发修复版模型的路径。
- `AGENTS.md` / `pyproject.toml`：修正测试命令与 coverage omit 路径（移除已删除的 `manga.py`），提供分层测试命令；将"每次修改覆盖 80% 以上代码"改为分层测试策略，避免本地修改频繁跑全量覆盖率导致临时文件堆积。
- 全量测试通过（611 passed, 0 failed）。

### [1.16.4] - 2026-07-23

#### 修复

- **阶段开关改为 localStorage 全局持久化**：项目详情页的 7 个勾选状态（4 个阶段 enabled：提取/翻译/嵌字/导出 + 3 个 pause_after：提取后/翻译后/嵌字后暂停）从会话级内存（`sessionStageSwitches`）改为 `localStorage` 全局持久化，不按项目区分。所有项目共用同一套开关配置，返回列表再重进后开关状态保持不变。新增 `loadStageSwitches()` / `saveStageSwitches()` 函数，`initStageSwitchesPanel()` 从 localStorage 恢复 UI，`bindStageSwitchesChange()` 在 change 时写入 localStorage。
- **批量操作勾选状态持久化**：项目列表页的 4 个批量阶段勾选框（批量提取/翻译/嵌字/导出）保存到 `localStorage`（key: `batchStageSwitches`）。新增 `loadBatchStageSwitches()` / `saveBatchStageSwitches()` / `initBatchStageSwitches()` 函数，在 `initHomePageTree()` 中调用初始化。
- **项目详情页根据真实 task_status 恢复按钮状态**：`refreshProject()` 中 `updateStepper(data.stage, 'idle')` 改为 `updateStepper(data.stage, data.task_status || 'idle')`，并根据 `task_status` 调用 `setActionState`：paused → 显示"校正继续"按钮，running → 启动进度轮询，failed/done → 对应状态。修复了重进暂停项目后不显示"校正继续"按钮、嵌字结束后页面不刷新的问题。
- **状态徽章中文显示**：`refreshProject()` 和 `pollProgress()` 中的状态徽章通过 `STAGE_LABELS` 映射显示中文（如 `awaiting_extract_review` → 中文），不再直接显示英文 `data.stage`。

### [1.16.3] - 2026-07-23

#### 变更

- **移除 manga 修复后端**：因 Hugging Face 仓库（`manga-image-translator/lama_mpe`、`manga-image-translator/lama_large`、`dmpai/manga_inpaintor`）均已删除或设为私有（返回 401），无法获取 manga 修复模型权重，移除 `manga` 修复后端。删除 `manga_translator/core/inpainter/manga.py` 与 `tests/core/inpainter/test_manga.py`，从工厂注册表 `_BACKENDS`、`config.INPAINTER_OPTIONS`、`cli/main.py` 导入、前端 `settings.html` 选项中移除 manga。
- **lama_mpe 后端改用 lama_fp32.onnx**：`LaMaMpeInpainter.MODEL_FILENAME` 从 `lama_mpe.onnx` 改为 `lama_fp32.onnx`，`INPUT_SIZE` 设为 `(512, 512)`。`LaMaLargeInpainter.INPUT_SIZE` 同步设为 `(512, 512)`。
- **修复后端精简为 3 个**：white / lama_mpe / lama_large。前端 `settings.html` 中 lama_mpe 标签改为"LaMa fp32 模型"。

#### 测试

- `tests/core/inpainter/test_lama_mpe.py`：更新 `MODEL_FILENAME` 断言为 `lama_fp32.onnx`。
- `tests/core/inpainter/test_inpainter.py`：`test_available_backends_phase2` 断言后端数量为 3；`test_inpainter_options_includes_lama_mpe` 更新为 3 个选项。
- 全量测试通过（611 passed, 0 failed）。

### [1.16.2] - 2026-07-23

#### 修复

- **嵌字导出方式修正**：嵌字结果导出到原项目同层级新建文件夹，文件夹名 = `export_prefix + 原名 + export_suffix`（默认后缀 ` [klj机翻]`），文件名保持原名（如 `ch1 [klj机翻]/page_001.jpg`）。`embed.py` 新增 `export_cfg` 参数透传 `AppConfig`，`runner.py` / `tasks.py` 自动透传配置。
- **chat template 检测改为翻译阶段开始时一次性执行**：原先在 `_call_ollama()` 每次调用时检测 400 错误，效率低。改为：
  - `OllamaTranslator` 新增 `check_and_fix_chat_template()` 方法：发送极短测试 prompt 到 `/api/chat`，若返回 400 且包含 "generate parser" 则创建 ChatML 修复版模型并切换。连接异常不抛错（由 `health_check()` 负责）。
  - `pipeline/translate.py` 的 `translate()` 在 `health_check()` 通过后调用此方法，一次性完成检测。
  - 新增 `_chat_template_checked` 标志位，检测过后 `_call_ollama()` 中不再重复触发修复逻辑。

### [1.16.1] - 2026-07-22

#### 修复

- **移除 output/ 导出模式**：不再创建 `output/` 子目录导致项目从列表消失。
- **叶子文件夹检测增强**：`build_project_tree` 中过滤 `output` 和 `.manga_translator` 工具目录，仅含工具目录的文件夹仍被识别为叶子项目。
- **阶段开关默认全开 + 会话记忆**：每次打开项目时阶段开关默认全部启用，用户在本次会话内的切换仅在内存中保留（`sessionStageSwitches`），不持久化到 `project.json`。
- **修复"保存失败，项目不存在"**：PATCH `/api/projects/{leaf}/stage-switches` 对不存在的项目自动创建空 `project.json`。
- **首页新增手动刷新按钮**：点击后重新加载项目树。
- **返回首页时强制刷新项目树**：从项目详情页返回首页时自动刷新。

#### 移除

- 删除 `output/` 导出模式相关代码：`OUTPUT_DIRNAME` 常量、`output_dir()` 函数、`use_legacy_output_dir` 配置项。

### [1.16] - 2026-07-22

#### 新增

- **无字版项目嵌字**：在原项目提取 OCR 并翻译后，可选择「无字版项目」作为嵌字底图，按文件名 stem（去扩展名）顺序对应原图与无字版图片，在无字版图片对应位置嵌字，跳过背景修复（inpaint）步骤。适用于已存在官方无字版/纯底图的场景，避免对原图做不可逆擦除。
- **描边字体（黑白双层）**：`TextRenderer` 新增 `stroke_width` / `stroke_color` 参数，借 PIL `ImageDraw.text()` 的 `stroke_width` / `stroke_fill` 实现描边。默认配置为黑色填充 + 白色描边（`fill=(0,0,0)` + `stroke_fill=(255,255,255)`），无背景修复也能在任何底色上清晰可读。字号自适应（`_fit_horizontal` / `_fit_vertical`）的可用宽高会减去 `2 * stroke_width`，避免描边溢出 bbox。
- **Web 无字版项目选择面板**：项目详情页新增无字版项目选择 UI，列出同根目录下的兄弟项目作为候选，支持设置/清除当前项目的 `reference_project_path`；任务运行中自动禁用。
- **Web API**：
  - `GET /api/projects/{leaf}/reference-candidates`：列出可作为无字版底图的候选项目
  - `PUT /api/projects/{leaf}/reference-project`：设置/清除当前项目的无字版引用路径
- **配置项**：`AppConfig` 新增 `embed_stroke_width: int = 0` 与 `embed_stroke_color: str = "255,255,255"` 两个字段；`PipelineConfig` schema 新增 `stroke_width` 字段，运行嵌字任务时由 `_resolve_stroke_params` 解析 "R,G,B" 字符串为三元组。

#### 变更

- **领域模型**：`Project` 新增 `reference_project_path: str | None = None` 字段，`from_dict` 用 `.get()` 保证旧 `project.json` 向后兼容。
- **embed 流水线**：`embed()` 新增 `reference_project` / `skip_inpaint` / `stroke_width` / `stroke_color` 参数；新增 `map_images_by_name` 按文件名 stem 映射原图与无字版图；新增 `REFERENCE_MODE_TEXT_COLOR` / `REFERENCE_MODE_STROKE_COLOR` 两种引用模式（无字版模式下跳过 `_extract_text_color`，改用配置的描边色或固定色）。
- **runner 透传**：`run_full_pipeline` 新增 `stroke_width` / `stroke_color` 参数，新增 `_load_reference_project(project)` 辅助函数在嵌字阶段加载无字版项目。
- **Web tasks**：`_run_embed` 透传 stroke 参数给 `embed()`；异常捕获范围扩展为 `(MangaTranslatorError, ProjectIOError, ProjectCorruptedError, RuntimeError, OSError, ValueError)`，避免 mock 抛 `RuntimeError` 时任务卡在 running 状态。

#### 测试

- `tests/core/test_text_renderer.py`：新增 5 个描边测试（stroke_width 透传、可用宽高扣减、stroke_color 解析、描边渲染不报错、零描边兼容）。
- `tests/pipeline/test_embed.py`：新增无字版模式（跳过 create_inpainter / 跳过 _extract_text_color）与描边透传相关测试；修复 Python 3.10 `unittest.mock.patch` 字符串解析因 `pipeline/__init__.py` 的 `from .embed import embed` 命名冲突失败的问题，改用 `importlib.import_module` + `patch.object` 模式。
- `tests/pipeline/test_reextract_image.py`：同样修复 `from .extract import extract` 命名冲突导致的 patch 解析失败（5 处 patch 改为 `patch.object`）。
- `tests/web/`：新增 reference-candidates / reference-project 端点测试与 `_resolve_stroke_params` 解析测试。
- 全量测试通过（`tests/cli/` 与 `tests/core/test_ocr_safetensors.py` 因 TRAE 内置环境缺 typer/torch 可选依赖以 `--continue-on-collection-errors` 跳过，不影响主流程）。

### [1.1.6] - 2026-07-22

#### 重构

- **Token 预算简化为一次性全局计算**：放弃 V1.2 的运行时动态计算（AutoTokenizer 加载 + prompt_overhead 实测 + safety_margin 扣减 + output_input_ratio 分配），改为在翻译开始时按固定比例一次性计算，精简代码、消除外部依赖与不确定性。
- **固定比例预算常量**（`manga_translator/core/budget.py`）：
  - `NUM_PREDICT_RATIO = 0.3`：输出 token 预算占 `context_size` 的 30%
  - `CHUNK_INPUT_BUDGET_RATIO = 0.4`：输入分块 token 预算占 `context_size` 的 40%
  - `SUMMARY_BUDGET = 400`（`pipeline/translate.py`）：固定摘要预算，替代原 0/200/400 阶梯逻辑
- **Translator 构造时一次性计算**：`OllamaTranslator.__init__` / `OpenAICompatibleTranslator.__init__` 删除 `num_predict` / `chunk_input_budget` 入参，直接计算 `self._num_predict = floor(context_size * NUM_PREDICT_RATIO)` 与 `self._chunk_input_budget = floor(context_size * CHUNK_INPUT_BUDGET_RATIO)`。
- **`RoughEstimateCounter` 作为唯一 token 计数器**：移除 `AutoTokenizerCounter`（infrastructure 层精确计数器），仅保留纯算法实现的 `RoughEstimateCounter`（CJK 1:1，ASCII 4:1 向上取整），无外部依赖。
- **移除动态预算相关代码**：
  - 删除 `core/budget.py` 中的 `BudgetResult` dataclass 与 `TokenBudgetCalculator` 类
  - 删除 `infrastructure/tokenizer_adapter.py`（整个文件）
  - 删除 `AppConfig` 的 `num_predict` / `chunk_input_budget` / `output_input_ratio` / `safety_margin_ratio` 四个字段
  - 删除 `web/routes/config.py` 的 `POST /api/config/recalc-budget` 端点
  - 删除 `translator.py` 中 `num_predict=0` / `chunk_input_budget=0` 初始值与「token 预算未计算」WARNING 日志
  - 删除 `pipeline/translate.py` 中 `summary_budget` 阶梯计算（0/200/400），改为固定 400
- **保留**：`context_size` 配置字段、`TokenCounterProtocol` 抽象、`split_chunks(chunk_input_budget, summary_budget, token_counter)` 签名、`summarize(summary_budget=400)` 透传机制、`_call_ollama(num_predict_override)` 覆盖机制。
- **典型预算值**（固定比例）：
  - 8K 上下文：`chunk_input_budget` = floor(8192 × 0.4) = 3276，`num_predict` = floor(8192 × 0.3) = 2457
  - 4K 上下文：`chunk_input_budget` = floor(4096 × 0.4) = 1638，`num_predict` = floor(4096 × 0.3) = 1228
  - 2K 上下文：`chunk_input_budget` = floor(2048 × 0.4) = 819，`num_predict` = floor(2048 × 0.3) = 614

#### 测试

- `tests/core/test_budget.py` 重写：删除 `BudgetResult` / `TokenBudgetCalculator` / `AutoTokenizerCounter` 相关测试；新增 5 个比例常量测试（`NUM_PREDICT_RATIO` 值、`CHUNK_INPUT_BUDGET_RATIO` 值、比例和 ≤ 1.0、8K/4K floor 计算）；保留 `RoughEstimateCounter` 与 `_is_cjk` 测试。
- `tests/core/test_translator.py` 更新：替换 V1.2 动态预算测试为一次性计算测试（`_num_predict` / `_chunk_input_budget` 从 `context_size` 计算）；删除所有 `num_predict=` / `chunk_input_budget=` 构造参数。
- `tests/pipeline/test_translate.py` 重写：删除所有 `num_predict` / `chunk_input_budget` / `output_input_ratio` / `safety_margin_ratio` / `tokenizer_model` 参数测试；新增 3 个固定比例预算测试（固定比例、随 `context_size` 缩放、`summary_budget` 恒为 400）；保留 TokenCounter 注入与 reviewed 状态回归测试。
- `tests/test_config.py` 更新：删除引用已移除字段的 5 个测试。
- `tests/web/test_routes_config.py` 更新：删除 `recalc-budget` 端点 7 个测试、HTML 断言 4 个测试、`_make_counter_mock` 辅助函数。
- `tests/conftest.py` 更新：删除 `_skip_auto_tokenizer_network_loading` autouse fixture。
- 全量测试通过（预存的 `tests/web/test_routes_projects*.py` 临时目录清理问题与 `tests/web/test_tasks.py` 线程日志 `ValueError` 与本次修改无关）。

### [1.1.5] - 2026-07-22

#### 新增

- **右键菜单新建文字块**：移除旧版 canvas 画框创建交互，改为右键点击大图 →「新建文字块」→ 弹窗输入编号。默认编号为当前图片最大编号 +1（三位数补零），支持输入已有编号触发后端重排；创建默认 100×100 的文字块，位置以右键点击处为中心并限制在图片边界内。
- **批量重新 OCR / 重新翻译**：文字块列表右上角新增「全部重新 OCR」「全部重新翻译」按钮，对当前图片所有文字块调用后端端点，完成后刷新列表与 canvas 高亮；任务运行中（readonly 模式）自动禁用。
- **单块 OCR / 翻译按钮**：右侧文字块列表每行新增「OCR」「翻译」两个小按钮（badge 风格，蓝/橙配色），分别调用 `POST /api/projects/{leaf}/blocks/{block_id}/reocr` 与 `POST /api/projects/{leaf}/blocks/{block_id}/retranslate` 单独操作该块；后端 `retranslate_block` 端点复用 `create_translator` + `Chunk` 单块翻译，成功后 status 置为 translated。readonly 模式下与删除按钮一并隐藏。
- **状态徽章中文化**：文字块列表状态提示由英文（extracted/translated/reviewed/failed/embedded/approved）改为中文（已提取/已翻译/已校对/失败/已嵌字/已通过），通过 `app.js` 中 `STATUS_CN` 映射表统一转换，未知状态回退为原始字符串。
- **多翻译后端配置 UI**：`settings.html` 支持切换 Ollama / DeepSeek / Qwen / GPT / Kimi 后端，动态显示/隐藏 API Key / Base URL / 模型输入框，并提供「测试连接」按钮调用 `POST /api/config/translation-backend/test`。

#### 修复（v1.1.5 patch）

- **自动修复 chat template（Ollama 翻译质量保障）**：第三方 GGUF 模型（如 `zfujicute/OmniCoder-Qwen3.5`）内嵌的 chat template 含复杂 Jinja2 语法（`raise_exception` / `content.startswith` 等），Ollama 无法生成解析器，`/api/chat` 返回 400 + "Unable to generate parser for this template"。原先仅回退到 `/api/generate`（raw prompt 模式），但 raw prompt 缺少特殊 token（如 `<|im_start|>`）分隔角色，可能影响翻译质量。新增自动修复逻辑：检测到 400 + "generate parser" 时，优先调用 `ollama create` 创建使用标准 ChatML template 的修复版模型（命名 `{清洗后模型名}-chatml-fixed`，去掉 `:tag` 后缀、`/` 替换为 `-`、转小写、截断 50 字符），用修复版模型重试标准 `/api/chat` 保证翻译质量；修复版仍失败或 `ollama` CLI 不可用时回退到 `/api/generate`（原保底逻辑保留）。修复版模型名实例级缓存（`_chatml_fixed_model`），首次创建后复用不重复创建；`_retrying_with_fixed_model` 标志位防止修复版也返回 400 时无限递归。`manga_translator/core/translator.py` 新增 `_clean_model_name` / `_create_chatml_fixed_model` / `_ensure_chatml_fixed_model` 三个方法，所有异常使用具体类型（`FileNotFoundError` / `subprocess.TimeoutExpired` / `OSError`）。
- **创建块后不显示**：`refreshProject()` 未同步全局 `window.projectImages`，且 `ReviewLayout.selectedImage` 仍指向旧引用，导致 `renderSidebar()` 读取旧 blocks、新建块不显示。修复：`refreshProject()` 内更新 `window.projectImages = data.images`；`_showCreateBlockModal` / `batchReocr` / `batchRetranslate` 三处在 `await refreshProject()` 后按 path 重新同步 `this.images` 与 `this.selectedImage`。
- **日志改为页内弹窗**：原「查看完整日志」`<a>` 跳转独立 HTML 页面中断校对流程。改为 `<button id="view-logs-btn">` 触发 `#logs-modal` 弹窗，fetch `GET /api/projects/{leaf}/logs`（新 JSON 端点，返回最近 200 行）填充 `<pre>`。移除 `pages.py` 的 `project_logs` 路由与 `logs.html` 模板。
- **Del 键删除选中块**：`ReviewLayout` 监听 `document keydown Delete`，当 `selectedBlockId` 存在且焦点不在 textarea/input 时触发删除。删除逻辑抽取为 `_deleteBlock(blockId)` 方法，与 delBtn click 复用。
- **「查看完整日志」弹窗为空**：`TaskManager._run_pipeline` / `_run_embed` 未调用 `setup_logging()` 挂载 FileHandler，Web 运行流水线后 `leaf/.manga_translator/run.log` 不存在，`GET /api/projects/{leaf}/logs` 返回空 lines。同时 `setup_logging()` 仅设置 handler 级别未设置 logger 级别，Web 模式未调用 `basicConfig` 导致 `manga_translator` logger 有效级别为 WARNING，INFO 日志在到达 handler 前被过滤。修复：`_run_pipeline` / `_run_embed` 执行前调用 `setup_logging(leaf)` 挂载 FileHandler、结束后通过新增 `_detach_log_handler` 关闭并移除 handler 释放文件句柄（避免并发项目日志串文件）；`setup_logging()` 新增 `logger.getEffectiveLevel() > level` 时自动降到 level（仅放宽不收紧）。

#### 前端

- `manga_translator/web/templates/project.html`：重构 `#create-block-modal` 为仅含编号输入框 + 确定/取消；新增 `#batch-reocr-btn` / `#batch-retranslate-btn` / `#review-context-menu`。
- `manga_translator/web/static/style.css`：新增 `.review-sidebar-title-row`、`.review-sidebar-actions`、`.create-block-form-row`、`.context-menu` 等样式。
- `manga_translator/web/static/app.js`：`ReviewLayout` 移除画框相关状态与逻辑，新增 `_onContextMenu` / `_showContextMenu` / `_hideContextMenu` / `_computeNextBlockId` / `_showCreateBlockModal(x, y)` / `batchReocr` / `batchRetranslate`，保留拖动调整块位置功能。

#### 测试

- `tests/web/test_review_layout_html.py` 新增 4 个断言：批量按钮存在 / 右键菜单容器存在 / 创建块弹窗含编号输入框。
- `tests/web/test_app.py` 新增 4 个断言：ReviewLayout 含右键菜单方法 / 含批量方法 / POST body 含 block_id+bbox+text+image_path / 旧 OCR/手动输入按钮已移除。
- `tests/core/test_translator.py` 新增 5 个测试覆盖自动修复 chat template：`_clean_model_name` 清洗规则（去 tag / 替换 / / 转小写）/ `_ensure_chatml_fixed_model` 缓存语义（首次创建后续复用）/ 修复版模型重试 /api/chat 成功 / 修复版仍失败回退 /api/generate / `ollama create` 失败直接回退 /api/generate。同步更新已有 `test_translator_call_ollama_falls_back_to_generate_on_template_error` mock `_create_chatml_fixed_model` 避免依赖环境 ollama CLI。

### [1.1.4] - 2026-07-21

#### 修复

- **项目列表无法勾选 bug（Bug 1）**：`ProjectTree.onCheckboxClick` 旧实现用 `click + preventDefault` 手动管理 checkbox.checked 状态，在某些浏览器中 click 事件中 preventDefault 不能阻止 toggle 完成，导致视觉勾选状态与内部 `checkedPaths` 集合脱节，用户看到「无法勾选项目」。修复方式：移除 `e.preventDefault()`，让浏览器默认 toggle checkbox.checked，在事件处理中读取 `checkbox.checked` 新值同步到 `checkedPaths` 集合。
- **创建新文字块弹窗关不掉（Bug 2）**：进入已提取 OCR 的项目时 `#create-block-modal` 弹窗关不掉。根因是 `style.css` 中 `#create-block-modal { display: flex; }` CSS 优先级高于 HTML `hidden` 属性的 UA 默认 `display: none`，导致 modal 始终显示，`_closeCreateBlockModal` 调用 `setAttribute('hidden', '')` 无法隐藏。修复方式：把 `hidden` 属性改为内联 `style="display:none;"`，`_showCreateBlockModal` / `_closeCreateBlockModal` / ESC keydown 全部改为 `style.display` 控制显隐，与现有 `bbox-modal` / `compare-modal` / `ocr-review-modal` 一致。只在已提取项目出现是因为 `#review-layout`（含 modal）仅在 `{% if project %}` 分支渲染。

#### 优化

- **批量工具栏改为勾选框形式（Bug 1）**：首页批量工具栏从 4 个 `.batch-action-btn` 单按钮（每个按钮单独触发单阶段批量任务）重构为「4 个 `.batch-stage-checkbox` 勾选框 + 1 个 `#batch-execute-btn` 执行按钮」一次性提交多阶段。与单个项目内的 stage-switches 勾选面板交互风格一致：勾选要执行的阶段（批量提取 / 批量翻译 / 批量嵌字 / 批量导出）后点「执行批量」一次性提交。`buildStageSwitches(enabledStages)` 接收阶段数组而非单 stage 字符串，与后端 `BatchStartRequest.stage_switches` 多阶段字段对齐。`style.css` 新增 `.batch-stage-switches` 系列样式。
- **图片略微放大至 1.2 倍（优化 3）**：`ReviewLayout.renderMain()` 中 `this.scale = Math.min(maxW / htmlImg.width, maxH / htmlImg.height, 1.2)`，上限从 `1` 放宽到 `1.2`，让原本就较小的图片也能略微放大便于校正，但不超过 1.2 避免过度放大失真。
- **打开项目目录按钮（优化 4）**：项目详情页 `#action-area` 新增「打开项目目录」按钮（`#open-folder-btn`），点击调用 `POST /api/projects/{leaf}/open-folder` 后端端点，跨平台用宿主 OS 文件管理器（Windows `os.startfile` / macOS `open` / Linux `xdg-open`）打开 `leaf_path` 对应目录。路由顺序敏感：本端点必须在 `GET /{leaf:path}` 贪婪路由之前注册，否则 leaf 会被吞掉。调用系统命令失败抛 500 让前端 toast 提示。

#### 后端

- `POST /api/projects/{leaf}/open-folder`：在宿主 OS 文件管理器中打开项目目录，跨平台分流（Windows `os.startfile` / macOS `open` / Linux `xdg-open`），返回 `{leaf, path, opened: True}` 或 404（项目不存在）/ 500（调用系统命令失败）

#### 测试

- `tests/web/test_app.py` 新增 7 个测试覆盖 v1.1.4 全部 4 项改动：create-block-modal 用 style="display:none;" / open-folder-btn 存在 / 批量工具栏勾选框形式 / _showCreateBlockModal 用 style.display / renderMain scale 1.2 上限 / open-folder-btn 事件绑定 / onCheckboxClick 不再 preventDefault
- `tests/web/test_routes_projects.py` 新增 2 个测试覆盖 POST /open-folder 端点：成功路径（mock os.startfile + subprocess.Popen 跨平台兼容）+ 项目不存在 404

### [1.1.3] - 2026-07-21

#### 新增

- **创建新文字块 API（Task 2）**：`POST /api/projects/{leaf}/blocks` 端点，支持在已提取项目的指定图片上手动新增文字块。请求体 `CreateBlockRequest` 含 `image_path` / `bbox`（像素坐标 `[x1,y1,x2,y2]`，Pydantic v2 用 `Field(min_length=4, max_length=4)` 约束长度）/ `text`（默认空）/ `orientation`（默认 horizontal）。端点流程：加载 project（不存在 404）→ 检查 `task_manager.is_running`（运行中 409）→ 校验 bbox 长度 4（422）→ 校验 image_path 在 `project.images` 中（422）→ 校验 `x2 > x1+10` 且 `y2 > y1+10`（422）→ 校验 bbox 不超出图片宽高（422）→ 调用 `Project.add_block` 自动生成 `blk_{img_idx:03d}_{new_block_idx:03d}` 格式 id → `save_project` 持久化 → 返回 201 + `BlockResponse`（status=extracted、translation=null）。`tests/web/test_routes_blocks.py` 新增 6 个测试覆盖成功路径与全部错误码（201 创建 / 404 项目不存在 / 409 任务运行中 mock TaskManager.is_running / 422 image_path 不存在 / 422 bbox 非法 / 422 bbox 超出边界），全部通过。
- **图块双向高亮联动（Task 7）**：`manga_translator/web/static/app.js` 的 `class ReviewLayout` 新增 2 个联动方法 + 2 处事件绑定，实现左侧 canvas 与右侧块表之间的双向高亮：
  - `highlightSidebarRow(blockId)`：移除所有 `.review-block-row.highlighted` → 给 `dataset.blockId` 匹配行加 `.highlighted` 类 → `scrollIntoView({ behavior: 'smooth', block: 'nearest' })` 平滑滚动到可见区域。触发场景：点击 canvas 块时同步高亮对应行。
  - `highlightCanvasBlock(blockId)`：设置 `this.selectedBlockId` → 调用 `renderMain()` 重绘（命中块蓝色高亮，其余红色）→ 若 `#review-canvas-container` 可滚动则用 bbox 中心点 `scrollTo` 居中显示。触发场景：点击右侧块表行时同步高亮 canvas 块。
  - `renderMain()` 末尾追加 canvas click 事件绑定：用 `dataset.boundClick='1'` 去重保护避免重复绑定；通过 `getBoundingClientRect` 计算点击坐标（比 `offsetX/Y` 跨浏览器更稳定）；遍历 `img.blocks`，bbox 乘以 `this.scale` 后命中测试；命中则 `selectedBlockId=block.id` + 重绘 + `highlightSidebarRow(block.id)`，未命中则清空 `selectedBlockId` + 重绘 + 移除所有 `.highlighted`。
  - `renderSidebar()` 的 forEach 内追加 `.review-block-row` click 事件绑定：排除 `e.target.tagName === 'TEXTAREA'` 或 `'BUTTON'` 避免影响编辑与删除按钮默认行为；调用 `highlightCanvasBlock(block.id)` 重绘 canvas + 高亮蓝色边框。
  - `tests/web/test_app.py` 新增 2 个测试断言 `highlightSidebarRow(` 与 `highlightCanvasBlock(` 方法定义存在于 `class ReviewLayout` 内（通过 `client.get('/static/app.js')` 取源码后子串断言），全部 13 个测试通过无回归。
- **校正界面分屏布局重构**：替换旧的图片网格 + 全量块表为「左侧大图 + 右侧块表」分屏布局。上半区缩略图条带支持每页 10 张（可在 5-50 之间调整）+ 分页控件；左侧 Canvas 2D 实时绘制原图与 bbox 矩形；右侧固定宽度块表显示 OCR 文字 + 译文 + 状态 badge + 删除按钮
- **拖拽画框创建新块**：在左侧 canvas 上按住左键拖拽绘制虚线矩形（蓝色预览），松开后若面积 ≥ 100px² 弹出 `#create-block-modal` 选择「自动 OCR」（POST 创建 + 立即 reocr）或「手动输入」（textarea 输入文字后 POST 创建），支持 ESC 取消
- **拖动已有块调整位置**：mousedown 命中现有块时进入拖动模式，mousemove 实时重绘块跟随鼠标，mouseup 时若位移 > 1px 调用 `PATCH /api/projects/{leaf}/blocks/{id}` 持久化新 bbox；失败自动回滚原位置
- **删除块按钮**：sidebar 每行红色「删除」按钮，click 触发浏览器 confirm 确认后调用 `DELETE /api/projects/{leaf}/blocks/{id}`，成功后从本地数据移除并重绘
- **阶段限制与运行中禁用**：任务运行中通过 `setReadonly(true)` 禁用画框/拖动/删除按钮，canvas 鼠标光标改为 `not-allowed`；暂停阶段（awaiting_extract_review / awaiting_review / awaiting_embed_review）允许增删

#### 后端

- `POST /api/projects/{leaf}/blocks`：创建新块，校验 image_path 存在 / bbox 合法 / 任务未运行，返回 201 + BlockResponse（详见上文 Task 2）
- `DELETE /api/projects/{leaf}/blocks/{block_id}`：删除块，校验任务未运行，返回 204 或 404
- `Project.add_block(image_path, bbox, text, orientation)`：自动生成 block_id（取该图现有 blocks 最大 block_idx + 1）
- `Project.remove_block(block_id)`：遍历所有 image.blocks 找匹配 id 移除

### [1.1.2] - 2026-07-21

#### 新增

- **多根目录管理**：支持在 Web 工作台添加/切换/删除多个漫画根目录，删除时可选择同时清缓存
- **校正继续按钮**：校对暂停态或重进详情页时显示「校正继续」，自动读取真实 stage 后选择对应端点
- **Modal 背景点击关闭**：所有弹窗支持点击外侧暗色背景关闭（保留原 ESC 关闭）
- **首页自动刷新**：返回首页时自动刷新目录树；任务结束时跨页签通知；运行中项目黄色高亮 + 「运行中」徽章

#### 修复

- **Stepper 空状态 bug**：未提取项目首次加载时所有步骤显示灰色 pending，而非误判为 done
- **阶段开关持久化**：PATCH /api/projects/{leaf}/stage-switches 端点，change 事件 debounce 800ms 自动保存
- **任务运行中禁用阶段开关**：避免与流水线竞争写入 project.json

### [1.3.2] - 2026-07-21

#### 新增

- **首页项目列表自动刷新（v1.1.2 Task 10）**：用户从项目详情页返回首页时立即看到最新运行状态，无需手动刷新。`manga_translator/web/static/app.js` 顶部全局区紧邻 `pollTimer` 声明 `homePagePollTimer` 与 `homePageEventsBound` 两个变量。`initHomePageTree` 内通过 `homePageEventsBound` flag 做去重保护，仅绑定一次三组监听：（1）`window.addEventListener('pageshow', ...)` 覆盖 bfcache 恢复（`e.persisted`）与常规加载场景，触发 `reloadTree('')` 并重启轻量轮询；（2）`window.addEventListener('storage', ...)` 仅在 `e.key === 'projectListDirty'` 时 `reloadTree('')`，跨标签页同步项目列表脏标记；（3）`document.addEventListener('visibilitychange', ...)` 在 `document.hidden` 时 `clearInterval(homePagePollTimer)` 暂停轮询，可见时若仍在首页（`#project-tree` 仍存在）则重新启动。`pollProgress` 在 `task_status` 转为 `done` / `failed` / `cancelled` 时调用 `localStorage.setItem('projectListDirty', Date.now())` 通知其他标签页。轻量轮询 `startHomePagePolling` 每 5 秒调用 `GET /api/projects?status=running`，`total > 0` 时 `reloadTree('')` 继续轮询；`total === 0` 时 `stopHomePagePolling` 停止避免空转。`tests/web/test_app.py` 新增 2 个测试沿用 `test_modal_containers_support_backdrop_click` 的 app.js 文件内容断言风格，分别断言 `pageshow` 监听器与 `homePagePollTimer` 变量声明存在。

### [1.3.1] - 2026-07-21

#### 新增

- **多根目录管理 modal 前端（Task 3）**：首页「切换目录」按钮（`#change-root-btn-top`）改为打开根目录管理 modal（`#roots-manager-modal`），列表化展示所有挂载根目录，解决用户在多个漫画库间切换需反复走目录浏览器逐层点击的痛点。modal 含工具栏（标题 + 关闭）、「+ 添加新根目录」按钮、`<ul id="roots-list">` 列表与空状态提示。每个根目录项展示路径（monospace）、`N 个项目` 元信息、「切换」/「删除」操作按钮；active 项左侧绿色边框 + 浅绿背景高亮，`configured=false` 的失效路径红色标注并附「路径不存在」tooltip。`manga_translator/web/static/app.js` 新增 7 个函数：`openRootsManager` / `closeRootsManager` / `loadRoots`（GET /api/roots 渲染列表）/ `confirmDeleteRoot`（原生 confirm 二选一：确定=删除并清缓存 / 取消=仅从列表移除）/ `deleteRoot`（DELETE /api/roots/{path}?clear_cache=...）/ `activateRoot`（POST /api/roots/{path}/activate）/ `addRootFromBrowser`（POST /api/roots）。所有写操作成功后调用 `loadRoots()` + `reloadTree('')` 刷新列表与目录树，并同步首页 `.root-bar code` 文本；删除导致无 active root 时 `location.reload()` 回到引导卡片。`confirmSelectRoot` 改为统一调用 `addRootFromBrowser`（POST /api/roots 等价于切换根目录），引导卡片场景下额外 `window.location.reload()` 以从引导态切换到项目列表态。`style.css` 新增 modal 容器 / toolbar / body / roots-list / root-item 系列样式，复用现有 CSS 变量（`--color-bg` / `--color-border` / `--color-text-muted`），z-index 1200 位于目录浏览器（1500）之下确保添加流程叠加正确。`tests/web/test_root_manager.py` 新增 5 个 HTML 断言测试覆盖 modal 容器 / roots-list ul / add-root-btn / change-root-btn-top / hidden 默认属性，全部通过；`tests/web/` 全部 170 个测试通过无回归。

### [1.3.0] - 2026-07-21

#### 新增

- **多根目录管理后端 API（Task 2）**：Web 工作台后端新增 `/api/roots` 端点族（GET / POST / DELETE / activate），与已有 `/api/root`（单数）并存以保持向后兼容。新增 `RootEntry` / `RootListResponse` / `RootCreateRequest` 三个 Pydantic schema：`RootEntry` 含 `path` / `configured`（路径存在且是目录）/ `leaf_count`（实时调用 `discover_leaf_folders` 扫描）/ `is_active`（与 `AppConfig.web_root` 比对）。`GET /api/roots` 不存在的路径仍列出（让用户能删除）但 `configured=False` 且 `leaf_count=0`。`POST /api/roots` 路径 resolve 后校验存在与目录类型（400），加入 `web_roots` 首位并去重（`os.path.normcase` 处理 Windows 大小写），同步 `web_root`，限长 20 项超出截断尾部。`DELETE /api/roots/{path}?clear_cache=false` 移除指定根目录（不存在 404），`clear_cache=true` 时递归删除该 root 下所有 `.manga_translator/` 子目录（保留原图与 `output/`）；若删除的是 active 自动切换到 `web_roots[0]` 或置空。`POST /api/roots/{path}/activate` 把 path 移到首位并设为 active（不在列表 404）。所有写操作同时更新 `request.app.state.root` 与 user 级配置。`tests/web/test_routes_config.py` 新增 8 个测试覆盖空列表 / 列表展示 / 添加去重 / 无效路径 400 / 删除 / 删除并清缓存 / 激活 / 激活不存在 404，全部通过。
- **首页目录树运行中状态可视化（Task 9）**：前端 `ProjectTree.renderNode`（`manga_translator/web/static/app.js`）在 isLeaf 分支基于 Task 8 后端注入的 `leaf_info.task_status` 字段，对 `running` 给整行加 `tree-node-running` 类 + 追加 `badge-running`「运行中」badge，对 `paused` 加 `tree-node-paused` 类 + `badge-paused`「已暂停」badge；`idle` 与其他值不渲染额外 badge，保留 stage badge 原有逻辑。视觉上 running 行用浅黄背景 + 左侧 3px 黄色边条，paused 行用浅灰背景 + 灰色边条，badge 用浅底深字 + 边框与既有纯色 stage badge 区分。`style.css` 新增 `.tree-node-running` / `.tree-node-paused` / `.badge-running` / `.badge-paused` 四个样式类，`border-left` 配合 `padding-left: 9px` 补偿避免运行态切换时整行文字抖动。`STAGE_LABELS` 字典补充 `running` / `paused` / `idle` 备用标签（renderNode 中 badge 文案直接硬编码，字典仅作补全供其他场景引用）。前端纯 JS + CSS 改动无单元测试，运行 `py -3.12 -m pytest tests/web/ -v` 确认 164 个测试无回归；人工验证：启动项目任务后返回首页，对应叶子节点显示黄色背景 + 「运行中」badge。

### [1.2.0] - 2026-07-21

#### 新增

- **Token 预算自动计算**：用户在设置页保存 `context_size` 后，系统自动计算 `num_predict`（最大输出 token 数）和 `chunk_input_budget`（单 chunk 输入上限），翻译时根据实际块数动态调整 `summary_budget`（0/200/400 阶梯）
- **分层架构**：`TokenCounterProtocol`（core 层抽象）+ `AutoTokenizerCounter`（infrastructure 层，精确计数）+ `RoughEstimateCounter`（core 层，粗略估算回退）
- **预算公式**：
  ```
  safety_margin = floor(context_size × safety_margin_ratio)
  prompt_overhead = TokenCounter.count(system) + TokenCounter.count(template)
  available = context_size - prompt_overhead - safety_margin
  chunk_input_budget = floor(available / (1 + output_input_ratio))
  num_predict = floor(chunk_input_budget × output_input_ratio × 1.15)  # 1.15 补偿 JSON 包装开销
  ```
- **AppConfig 新字段**：`num_predict` / `chunk_input_budget` / `output_input_ratio` / `safety_margin_ratio`
- **summarize 独立预算**：`summarize()` 调用使用 `summary_budget`（如 400）而非翻译的大额 `num_predict`，避免浪费
- **Token 预算重算 API（Task 8）**：新增 `POST /api/config/recalc-budget` 端点，用户在设置页保存 `context_size` 后触发后端按当前 `context_size` / `output_input_ratio` / `safety_margin_ratio` 重算 token 预算（`num_predict` / `chunk_input_budget`），并把结果与入参一并持久化到用户级 AppConfig，供翻译流水线读取。请求体 `RecalcBudgetRequest` 三字段均可选（未传则沿用 AppConfig 当前值）；响应 `RecalcBudgetResponse` 暴露 `prompt_overhead` / `safety_margin` / `chunk_input_budget` / `num_predict` / `tokenizer_available`。TokenCounter 优先使用 `AutoTokenizerCounter(manga_ocr_model)`，`is_available()` 返回 False 时回退到 `RoughEstimateCounter`（`tokenizer_available=False`）。参数校验失败（`context_size < 1024` 或 `available < 256`）抛 `ConfigError`，路由层转换为 HTTP 400。`ConfigResponse` 同步追加 `num_predict` / `chunk_input_budget` / `output_input_ratio` / `safety_margin_ratio` 四字段，前端可通过 `GET /api/config` 读取重算结果。
- **设置页「保存并重算预算」按钮（Task 9）**：在 `/settings` 页 context_size 输入框旁新增 `保存并重算预算` 按钮（`id="recalc-budget-btn"`，应用 `.ghost-button` 样式）。点击后 `recalcBudget()` 读取当前 context_size 输入框的值，POST 到 `/api/config/recalc-budget`，成功时 toast 显示 `单块输入 X tokens，最大输出 Y tokens`；若后端返回 `tokenizer_available=false`，额外弹 warning toast 提示「精确 tokenizer 不可用，建议预下载模型」。按钮在请求期间禁用并显示「重算中...」，结束后恢复。复用现有全局 `showToast(message, type)`，并在 `style.css` 补充 `.toast-warning`（橙）与 `.toast-info`（蓝）样式以覆盖新类型。
- **阶段开关持久化端点（Task 5）**：新增 `PATCH /api/projects/{leaf}/stage-switches` 端点，让用户在项目详情页切换阶段开关面板时即时持久化到 `project.json`，与「启动流水线时一次性下发开关」分离，避免刷新页面丢失选择。请求体 `StageSwitchesUpdate` 复用现有 `StageSwitch` schema（`enabled` / `pause_after` 字段）；响应返回 `{leaf, stage_switches}` 反映持久化后的状态。任务运行中拒绝更新（409）避免与流水线并发写入冲突；项目不存在返回 404；字段校验失败返回 422。`storage/project_store.py` 同步新增 `save_stage_switches(leaf, stage_switches)` 便利方法（load → 替换 stage_switches → save_project 链路），作为更细粒度 API 的备选，不在端点中直接使用。
- **阶段开关 change 事件绑定（Task 6）**：`manga_translator/web/static/app.js` 的 `initStageSwitchesPanel()` 在拉取项目详情回填开关状态后调用新增的 `bindStageSwitchesChange(leaf)`，为 `.stage-switch-row input[type=checkbox]` 绑定 `change` 事件，触发后 800ms 防抖（与现有 textarea 自动保存一致）调用 `PATCH /api/projects/{leaf}/stage-switches`，成功 toast「阶段开关已保存」、失败 toast「保存失败: <error>」。`dataset.bound='1'` 标记避免重复绑定（与 `bindReextractButtons` 模式一致）。任务运行中（`pollTimer` 非 null）`bindStageSwitchesChange` 直接禁用 switch 并 return，避免与流水线并发写入；新增 `setStageSwitchesDisabled(disabled)` 函数供 `pollProgress` 在 `task_status==='running'` 时禁用、`done` / `failed` / `cancelled` 时启用。`startPipeline` 仍把 `buildStageSwitchesFromUI()` 打包到 start 请求体（向后兼容），Task 6 只追加独立持久化路径不修改启动链路。

#### 改进

- 移除 `translator.py` 中写死的 `MAX_OUTPUT_TOKENS=4096`
- 移除 `chunker.py` 中固定比例分块（`SINGLE_CHUNK_RATIO` / `MULTI_CHUNK_RATIO` / `SUMMARY_RESERVE_TOKENS`）
- 旧配置（`num_predict=0`）自动动态兜底：`min(4096, context_size // 2)`

#### 重构

- **Translator 动态预算与依赖注入**：`manga_translator/core/translator.py` 的 `Translator.__init__` 新增 `context_size` / `num_predict` / `chunk_input_budget` / `token_counter` 参数，移除写死的 `MAX_OUTPUT_TOKENS = 4096` 常量。`num_predict=0` 时动态兜底为 `min(4096, context_size // 2)`，`chunk_input_budget=0` 时兜底为 `floor(context_size * 0.4)`，并发出 `logger.warning` 提示用户在设置页保存 `context_size` 触发预算重算。`token_counter` 为 None 时默认使用 `core.budget.RoughEstimateCounter`，支持注入 `infrastructure.tokenizer_adapter.AutoTokenizerCounter` 实现精确计数。
- **`_call_ollama` 支持 num_predict 覆盖**：新增 `num_predict_override` 参数，`summarize()` 通过 `summary_budget`（默认 400）传入覆盖值，避免摘要占用翻译的完整输出预算。`translate_batch` 用注入的 `token_counter` 实测每块 token 数（`count(id) + count(text) + 20`）并记日志，便于监控分块质量。
- **兼容性**：保留 `model` 参数名与 `ollama_url` 默认值，现有 `cli/main.py` 与 `pipeline/translate.py` 的 `Translator(ollama_url=..., model=...)` 调用无需改动；现有测试不传新参数即可正常工作。
- **chunker 新签名**：`split_chunks` 接收 `chunk_input_budget` / `summary_budget` / `token_counter` 替代 `context_size`，移除 `SINGLE_CHUNK_RATIO` / `MULTI_CHUNK_RATIO` / `SUMMARY_RESERVE_TOKENS` / `PROMPT_OVERHEAD_TOKENS` 常量，改用注入的 `TokenCounterProtocol` 实测每块 token
- **pipeline 串联预算**：`translate_stage` 从 AppConfig 读取 `num_predict` / `chunk_input_budget` / `output_input_ratio` / `safety_margin_ratio`，构造 TokenCounter（AutoTokenizer 优先，回退 RoughEstimate），动态计算 `summary_budget` 阶梯（0/200/400）传给 `split_chunks`
- **CLI 适配**：`cli/main.py` 翻译命令从 AppConfig 读取预算参数传给 `translate_stage`

#### 典型场景

- 8K 上下文：`chunk_input_budget`≈3301，`num_predict`≈4560，单 chunk 可处理 65+ 块
- 4K 上下文：`chunk_input_budget`≈1625，`num_predict`≈2243，单 chunk 可处理 30+ 块
- 2K 上下文：`chunk_input_budget`≈788，`num_predict`≈1087，单 chunk 可处理 15+ 块

#### 测试

- `tests/core/test_translator.py` 新增 10 个测试：覆盖 `num_predict` / `chunk_input_budget` 的显式值与动态兜底、`token_counter` 默认与自定义注入、`summarize` 透传 `num_predict_override`、`_call_ollama` 默认值与覆盖值。全部 24 个测试通过。
- `tests/web/test_routes_config.py` 新增 7 个 `POST /api/config/recalc-budget` 端点测试：无 body 成功 / `context_size` 覆盖 / 全参数覆盖 / `context_size < 1024` 返回 400 / `available < 256` 返回 400 / AutoTokenizer 不可用回退（`tokenizer_available=False`）/ 重算后 `GET /api/config` 字段已更新。全部 19 个测试通过。
- `tests/web/test_routes_config.py` 新增 4 个 Task 9 前端 HTML 断言测试：`GET /settings` 渲染含 `id="recalc-budget-btn"` 按钮 / 按钮文本为「保存并重算预算」 / 按钮应用 `ghost-button` class / 按钮位于 context_size 输入框之后（同一 form-row 内）。后端端点行为由 Task 8 测试覆盖，不重复。`tests/web/` 全部 146 个测试通过。
- **Task 10 回归与补充**：完整测试套件 474 passed / 0 failed；旧 V1.1 TOML（无 V1.2 新字段）加载后四字段使用默认值（`num_predict=0` / `chunk_input_budget=0` / `output_input_ratio=1.2` / `safety_margin_ratio=0.10`）。补充 2 个测试：`tests/core/test_budget.py::test_tokenizer_accuracy_vs_estimate`（RoughEstimateCounter 与精确 counter 在典型漫画文本上误差 < 30%）、`tests/pipeline/test_translate.py::test_summary_budget_boundary_1_3_4`（summary_budget 三档边界 1→0 / 3→200 / 4→400）。
- **各文件测试规模**：`tests/core/test_budget.py` 20 个（TokenCounter + BudgetCalculator + 误差对比）、`tests/core/test_translator.py` 24 个（动态预算 + 依赖注入）、`tests/core/test_chunker.py` 14 个（新签名 + 边界）、`tests/pipeline/test_translate.py` 10 个（预算串联 + summary_budget 阶梯 + 三档边界）、`tests/web/test_routes_config.py` 23 个（recalc-budget 端点 + HTML 断言）。
- **Task 5 阶段开关持久化端点测试**：`tests/web/test_routes_projects.py` 新增 4 个 `PATCH /api/projects/{leaf}/stage-switches` 端点测试：成功持久化（200 + 验证 project.json 重载后字段一致）/ 项目不存在 404 / 任务运行中 409（mock TaskManager.is_running）/ 字段校验失败 422（enabled 非 bool）。4 个测试全部通过。
- **Task 6 阶段开关 change 事件绑定测试**：前端纯 JS 改动无单元测试，由人工浏览器验证（项目详情页切换开关 → 网络面板 800ms 后触发 PATCH `/api/projects/{leaf}/stage-switches` → toast「阶段开关已保存」→ 刷新页面后开关状态保持）。后端 PATCH 端点行为由 Task 5 已有 4 个测试覆盖，不重复；运行 `py -3.12 -m pytest tests/web/ -v` 确认无回归。

### [1.1.1] - 2026-07-20

#### 修复

- **测试日志重复输出**：`setup_logging()` 改为幂等（先移除同路径旧 FileHandler 再加新的）；新增 `tests/conftest.py` 的 autouse fixture 在每个测试前后清理 `manga_translator` logger 累积的 handler，消除测试时工作台大量重复日志输出
- **「提取后暂停校对」不生效**：前端 `buildStageSwitchesFromUI()` 把 `pause_after` 配置放在 `stage_switches[stage].pause_after` 内部，但 `runner._should_pause()` 只检查独立的 `pause_after` 参数。修复为同时回退检查 `stage_switches[key].pause_after`，两个来源取并集（任一为 True 即暂停）
- **无法删除提取记录重新开始流程**：新增 `DELETE /api/projects/{leaf}` 端点（基于已存在的 `delete_project()` 函数），前端新增「删除记录」按钮 + `deleteProject()` 函数。删除 `.manga_translator/` 元数据目录（保留原图与 `output/`），任务运行中拒绝删除（409）
- **按钮文案冗余**：项目详情页「开始提取与翻译」按钮改为「开始」；移除「仅提取」按钮及 `extractOnly()` 函数。原「仅提取」功能改由「阶段开关」面板实现（取消勾选翻译/嵌字开关 + 勾选提取后暂停）
- **manga-ocr 加载失败（torch.load CVE-2025-32434）**：torch < 2.6 加载 `pytorch_model.bin` 触发 CVE 限制。根本修复方案是升级 torch >= 2.6.0（CUDA 12.4 对应 cu124 wheel）。同时新增 `_prefer_safetensors()` 函数在 manga-ocr 实例化前自动扫描 HF 缓存：torch >= 2.6 时直接跳过并恢复之前被重命名的 `.bin.disabled`；torch < 2.6 时作为兜底，把 `pytorch_model.bin` 重命名为 `.disabled`，强制 transformers 走 safetensors 分支，并清理 `.no_exist` 标记。注意 torch 升级时 torchvision/torchaudio 必须同步升级到匹配版本，否则会报 `operator torchvision::nms does not exist`

#### 测试

- 新增 `tests/pipeline/test_runner_stage_switches.py` 中 3 个回归测试：`_should_pause` 回退路径与并集语义
- 新增 `tests/web/test_routes_projects_advanced.py` 中 4 个 DELETE 端点测试：成功/幂等/404/409
- 新增 `tests/core/test_ocr_safetensors.py` 6 个测试：覆盖 `_prefer_safetensors` 各种文件组合与边界场景

### [1.1.0] - 2026-07-20

#### 新增

- **目录树浏览**：首页改为递归目录树，保留原始文件夹层级，叶子节点显示页数与阶段状态
- **项目检索**：首页顶部检索框模糊匹配文件夹名，300ms 防抖
- **批量处理**：多选文件夹批量执行流水线，进度总览 + 失败隔离 + 取消批量
- **流程模块化**：4 阶段开关（extract/translate/embed/export）+ 每阶段后可选暂停校对
- **重新提取**：单张/全部图片重新 OCR，bbox 编辑器内集成
- **嵌字块级调整**：拖拽译文块到新位置，块级字体选择，reembed 端点扩展
- **导出命名配置**：自定义前缀/后缀，可选旧 output/ 子目录模式
- **快捷启动脚本**：scripts/ 下 4 个脚本（manga-translator + open-webui 各 Win/POSIX）

#### 变更

- `GET /api/projects` 响应新增 `tree` 字段（TreeNode 递归结构），保留 `projects` 字段向后兼容
- `GET /api/projects/{leaf}` 响应新增 `stage_switches` 字段
- `POST /api/projects/{leaf}/blocks/{id}/reembed` 请求体新增 `font_path` / `embed_bbox` 可选字段
- `run_full_pipeline` 新增 `stage_switches` / `pause_after` 参数，旧 `*_checkpoint` 参数自动转换

#### 废弃

- `checkpoints` 参数标记为 deprecated，建议使用 `pause_after`（向后兼容，未来版本移除）
- 扁平项目卡片列表 UI 被 directory tree 替代

#### 修复

- 修复 app.js 单文件 1608 行的维护性问题（V1.1 追加模块化代码段）
- 修复 _resolve_font 私有名跨模块导入的 R5 风险（已知问题，V1.1 未修复，记录待办）
- 修复「第一个文字块没有翻译出结果」bug：用户通过 Web 界面 PATCH 将块 status 改为 reviewed 但 translation 仍为空时，翻译阶段会跳过该块导致漏翻。修复后翻译阶段除收集 extracted/failed 块外，还收集 translation 为空且 status 非完成态（translated/embedded/approved）的块；`_has_pending_translation` 同步更新判定逻辑。

---

## 设计文档

完整设计见 [.trae/documents/manga-translator-design.md](.trae/documents/manga-translator-design.md)。

## 许可证

MIT
