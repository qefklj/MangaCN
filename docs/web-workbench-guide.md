# 漫画汉化工具 Web 工作台 小白指南

本指南面向完全不懂命令行的用户，从零开始一步步带你完成漫画汉化工具的安装、启动与使用。全部操作都在浏览器中完成，无需记忆复杂命令。

整个流程分 7 个章节：

1. [环境准备](#1-环境准备)
2. [安装 manga-translator](#2-安装-manga-translator)
3. [启动 Web 工作台](#3-启动-web-工作台)
4. [选择漫画目录](#4-选择漫画目录)
5. [配置流水线参数](#5-配置流水线参数)
6. [完整校对流程](#6-完整校对流程)
7. [常见问题排查](#7-常见问题排查)

---

## 1. 环境准备

本工具依赖 Python、Ollama、中文字体三项基础环境，请按顺序安装。

### 1.1 安装 Python 3.10 或更高版本

1. 打开浏览器访问 Python 官网下载页：<https://www.python.org/downloads/>
2. 下载「Windows installer (64-bit)」，版本号选择 3.10 及以上（推荐 3.11 或 3.12）
3. 双击运行安装包
4. **关键步骤**：在安装向导第一页底部勾选「Add Python to PATH」复选框（不勾选后续命令行无法识别 `python` 与 `pip`）
5. 点击「Install Now」等待安装完成
6. 验证安装：按 `Win + R` 输入 `cmd` 回车打开命令提示符，执行

```bash
python --version
```

应输出形如 `Python 3.11.x` 的版本号。

macOS / Linux 用户使用系统包管理器安装，例如：

```bash
# Ubuntu / Debian
sudo apt install python3 python3-pip python3-venv

# macOS（Homebrew）
brew install python
```

### 1.2 安装 Ollama（本地大模型服务）

Ollama 负责提供翻译用的大语言模型。

1. 浏览器访问 <https://ollama.com/download>
2. 下载对应操作系统的安装包（Windows / macOS / Linux）
3. Windows 用户运行安装包；macOS 用户拖入「应用程序」；Linux 用户按官网脚本执行
4. 启动 Ollama 服务。打开命令提示符执行：

```bash
ollama serve
```

> 提示：Windows / macOS 安装后通常自动启动后台服务；若 `ollama serve` 提示端口被占用，说明服务已在运行，可直接进入下一步。

5. 拉取推荐的中文翻译模型 `qwen2.5:7b`。**新开一个命令提示符窗口**执行（保持上一步 `ollama serve` 不关闭）：

```bash
ollama pull qwen2.5:7b
```

模型体积约 4.7GB，下载时间取决于网络。下载完成后验证：

```bash
ollama list
```

应能看到 `qwen2.5:7b` 出现在列表中。

### 1.3 下载中文字体（可选但推荐）

工具默认尝试加载内置 `Noto Sans CJK SC` 字体。若仓库未附带该字体文件，需要手动下载：

1. 浏览器访问 Noto CJK GitHub Releases：<https://github.com/notofonts/noto-cjk/releases>
2. 找到最新版本，下载文件 `NotoSansCJKsc-Regular.otf`（约 16MB）
3. 将该文件放入仓库的 `manga_translator/fonts/` 目录下

完整路径示例：

```text
Windows:  C:\Users\你的用户名\work\漫画汉化工具\manga_translator\fonts\NotoSansCJKsc-Regular.otf
POSIX:    /home/你的用户名/work/漫画汉化工具/manga_translator/fonts/NotoSansCJKsc-Regular.otf
```

> 提示：如果跳过此步骤，工具会尝试使用系统 CJK 字体（Windows 微软雅黑 / macOS PingFang / Linux Noto CJK）。Web 工作台「设置」页也可手动指定字体路径。

### 1.4 安装 Git（用于克隆代码仓库）

1. 浏览器访问 <https://git-scm.com/downloads>
2. 下载对应操作系统的安装包
3. 一路「下一步」完成安装（默认选项即可）
4. 验证安装，新开命令提示符执行：

```bash
git --version
```

应输出形如 `git version 2.43.0.windows.1` 的版本号。

---

## 2. 安装 manga-translator

### 2.1 克隆代码仓库

打开命令提示符，切换到你想存放代码的目录（例如 `e:\work`），执行：

```bash
cd /d e:\work
git clone <仓库地址> 漫画汉化工具
cd 漫画汉化工具
```

> 提示：`<仓库地址>` 请替换为实际的 Git 仓库 URL。POSIX 系统路径示例：

```text
/home/你的用户名/work/漫画汉化工具
```

### 2.2 安装主程序与 Web 依赖

在仓库根目录执行：

```bash
pip install -e ".[web]"
```

参数解释：

- `-e`：以「可编辑模式」安装，修改源码立即生效，无需重装
- `.[web]`：`.` 表示当前目录（即仓库根目录的 `pyproject.toml`），`[web]` 表示同时安装 `web` 这一组额外依赖（FastAPI / Jinja2 / Uvicorn 等 Web 工作台必需组件）

> 说明：自 0.1.0 起，OCR（`manga-ocr`）与文字检测（`ultralytics`）已拆分为可选依赖，**仅启动 Web 工作台不需要安装**。这两项在真正执行「开始提取与翻译」时才会被调用，届时可按 2.3 节安装。

### 2.3 可选：安装 OCR 与文字检测依赖

**当你准备真正运行「开始提取与翻译」流水线时**，需要安装 OCR 与文字检测依赖：

```bash
pip install -e ".[ocr]"
```

说明：

- `manga-ocr`：从 PyPI 安装，用于漫画文字识别
- `ultralytics`：提供 YOLO 文字检测，替代已下线的 `comic-text-detector`（原 GitHub 仓库 `dtankdung/comic-text-detector` 已 404）

> 提示：只浏览 Web 工作台、配置参数、查看已有项目状态时不需要安装此项。

### 2.4 可选：安装修复后端

修复后端用于擦除原图中的日文文字。默认的 `white` 后端零依赖即可用，但若追求擦除质量建议安装以下任一组：

```bash
# LaMa 系列修复后端（CPU 推理，52-200MB 权重，推荐 lama_mpe）
pip install -e ".[onnx]"

# LaMa 系列 + GPU 加速（与 onnx 互斥，有 NVIDIA 显卡选这个）
pip install -e ".[gpu]"

# manga_inpaintor 后端（线稿还原强，需 PyTorch）
pip install -e ".[manga]"
```

### 2.5 验证安装

执行以下命令确认安装成功：

```bash
manga-translator --help
```

应列出 `extract` / `translate` / `embed` / `run` / `web` / `config` 等子命令且无报错信息。

也可单独验证 `web` 子命令的参数：

```bash
manga-translator web --help
```

应列出 `--root` / `--host` / `--port` / `--reload` 四个选项。

---

## 3. 启动 Web 工作台

### 3.1 启动命令

在仓库根目录（任意目录均可，无需 `cd` 到漫画库）执行：

```bash
manga-translator web
```

注意：**不需要** `--root` 参数。工具会自动启动 Web 服务，你可以在浏览器内选择漫画目录。

启动后控制台会输出类似内容：

```text
INFO:     Uvicorn running on http://0.0.0.0:8000
未指定 --root，请在浏览器内选择漫画目录
```

看到上述信息说明启动成功。请勿关闭该命令提示符窗口（关闭即停止服务）。

### 3.2 可选启动参数

若默认端口被占用或需要远程访问，可附加参数：

```bash
# 指定端口
manga-translator web --port 8001

# 仅本机访问（更安全）
manga-translator web --host 127.0.0.1

# 开发模式（修改源码自动重启，普通用户无需使用）
manga-translator web --reload
```

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--root` | 无 | 项目根目录；未指定时在浏览器内通过目录浏览器选择并持久化到用户配置 |
| `--host` | `0.0.0.0` | 监听地址；`127.0.0.1` 表示仅本机访问 |
| `--port` | `8000` | 监听端口 |
| `--reload` | 关闭 | 开发模式热重载 |

### 3.3 浏览器访问

打开浏览器（推荐 Chrome 或 Edge 最新版），地址栏输入：

```text
http://localhost:8000/
```

首次进入会看到首页中央的「引导卡片」，包含一个「选择漫画目录」按钮。看到该卡片即说明 Web 工作台启动成功。

---

## 4. 选择漫画目录

### 4.1 打开目录浏览器

在首页引导卡片中点击「选择漫画目录」按钮，屏幕中央会弹出「目录浏览器」对话框（modal）。

> 已选择过目录时：再次启动 `manga-translator web` 会自动恢复上次的目录。如需更换，点击页面顶部导航栏的「切换目录」按钮即可重新打开目录浏览器。

### 4.2 浏览文件系统

目录浏览器界面包含以下区域：

- **面包屑导航**（顶部）：显示当前路径，例如 `C:\` > `Users` > `你的用户名`，点击任一段直接跳转到该层级
- **「返回上级」按钮**：逐级返回上一层目录
- **「系统根」按钮**：Windows 下切换盘符（C: / D: / E: 等）；POSIX 下回到 `/`
- **目录列表**（中部）：显示当前目录下的所有子文件夹（隐藏文件夹默认不显示）
- **「选定此目录」按钮**：将当前目录设为漫画库根目录
- **「取消」按钮**：关闭对话框不做更改

操作方式：

- **双击文件夹**：进入该文件夹
- **单击文件夹**：仅选中（不进入），用于选定后点「选定此目录」
- **点击面包屑**：跳转到对应层级
- **点击「返回上级」**：返回上一层
- **点击「系统根」**：切换盘符 / 回到根目录

### 4.3 选定漫画库根目录

逐层进入，直到定位到你的漫画库根目录。例如你的漫画库结构如下：

```text
E:\manga\
├── 火影忍者\
│   ├── 第01话\        <- 叶子文件夹（含漫画图片）
│   ├── 第02话\
│   └── ...
├── 海贼王\
│   ├── 第01话\
│   └── ...
```

那么应该选定 `E:\manga\` 作为根目录（不是叶子文件夹）。选定后点击「选定此目录」按钮。

### 4.4 持久化与下次自动恢复

点击「选定此目录」后，工具会通过 `POST /api/root` 接口将路径写入用户配置文件：

```text
Windows:  C:\Users\你的用户名\.manga_translator\config.toml
POSIX:    /home/你的用户名/.manga_translator/config.toml
```

配置文件中的相关字段：

```toml
web_root = "E:/manga"
```

下次启动 `manga-translator web`（不带 `--root`）会自动恢复该目录，无需重新选择。

### 4.5 切换目录

任何时候想更换漫画库根目录，点击页面顶部导航栏右侧的「切换目录」按钮（`id="change-root-btn"`），即可重新打开目录浏览器。

---

## 5. 配置流水线参数

### 5.1 进入设置页

点击页面顶部导航栏中的「设置」链接，进入设置页（URL 为 `http://localhost:8000/settings`）。

设置页表单包含 8 个字段，每行格式为「字段名 + 输入框 / 下拉框 + 测试按钮（部分字段有）」。

### 5.2 Ollama URL 与模型

**Ollama URL** 字段：

- 默认值 `http://localhost:11434`（Ollama 服务在本机默认端口）
- 若 Ollama 部署在其他机器，填 `http://<IP>:<端口>`，例如 `http://192.168.1.100:11434`
- 点击旁边的「测试」按钮，工具会调用 `POST /api/config/test-ollama` 接口验证连通性
- 测试成功显示 `ok` 与可用模型列表（如 `qwen2.5:7b`、`qwen2.5:14b` 等）
- 测试失败显示错误原因，例如「Connection refused」（Ollama 未启动）

**Model** 字段：

- 从「测试」返回的模型列表中选择一个填入
- 推荐 `qwen2.5:7b`（兼顾速度与质量，需约 8GB 显存 / 16GB 内存）
- 显存充裕可选 `qwen2.5:14b` 提升翻译质量

### 5.3 Context Size（上下文窗口大小）

- 默认值 `4096`
- 单位为 token，约对应 3000-4000 个日文字符
- 漫画文字量较少时保持默认即可
- 若处理单话超过 30 页且翻译时报「context length exceeded」，调大到 `8192`
- 该值越大占用显存越多，请根据模型与硬件调整

### 5.4 Font Path（字体路径）

- **留空**：使用内置 `manga_translator/fonts/NotoSansCJKsc-Regular.otf`，若不存在则回退到系统 CJK 字体
- **填写绝对路径**：使用自定义字体。Windows 示例 `C:/Windows/Fonts/msyh.ttc`（微软雅黑）；POSIX 示例 `/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc`
- 点击「测试」按钮，工具调用 `POST /api/config/test-font` 验证字体文件可加载
- 测试成功显示 `ok` 与字体家族名（family）；失败显示错误原因
- 路径分隔符建议统一用正斜杠 `/`，避免转义

### 5.5 Inpainter（修复后端）

下拉框 4 个选项：

| 选项 | 体积 | 速度 | 适用场景 | 依赖 |
|---|---|---|---|---|
| `white` | 0 | 瞬时 | 气泡白底文字，零依赖首选 | 无 |
| `lama_mpe` | 52MB | 1-2s / 5-15s | 漫画文字擦除首选 | 需安装 `[onnx]` 或 `[gpu]` |
| `lama_large` | 200MB | 1-3s / 10-30s | 复杂背景兜底 | 需安装 `[onnx]` 或 `[gpu]` |
| `manga` | ~100MB | 1-3s / 10-30s | 漫画线稿 / 网点还原 | 需安装 `[manga]` |

- 初次使用建议选 `white`（零依赖、最快）
- 追求擦除质量且已安装 `[onnx]` 或 `[gpu]` 选 `lama_mpe`

### 5.6 Device（推理设备）

下拉框 3 个选项：

- `auto`：自动检测，有 CUDA GPU 用 GPU，否则 CPU（默认）
- `cuda`：强制使用 NVIDIA GPU（无 GPU 会报错）
- `cpu`：强制使用 CPU（速度慢但兼容性最好）

有 NVIDIA 显卡选 `cuda` 或 `auto`；纯 CPU 环境选 `cpu`。

### 5.7 Output Format（输出图片格式）

下拉框 4 个选项：

- `keep`：保留原图格式（默认）
- `png`：转为 PNG（无损，体积大）
- `jpeg`：转为 JPEG（有损，体积小，适合照片式漫画）
- `webp`：转为 WebP（兼顾体积与质量，推荐用于网络分发）

### 5.8 Orientation（文字方向）

下拉框 3 个选项：

- `auto`：自动检测（默认，绝大多数场景适用）
- `vertical`：强制竖排（适用于传统日漫）
- `horizontal`：强制横排（适用于欧美漫画 / 韩漫）

### 5.9 保存与重置

- 点击底部「保存」按钮：调用 `PATCH /api/config` 持久化所有字段到 `~/.manga_translator/config.toml`，页面顶部显示绿色「已保存」提示
- 点击「重置」按钮：将表单恢复为加载时的值（未保存的修改会丢失）
- 字段名通过 `data-field` 属性映射到后端字段名，确保前后端一致

---

## 6. 完整校对流程

本章演示从「漫画库」到「汉化完成」的全流程。假设你已完成第 4、5 章的目录选择与参数配置。

### 6.1 步骤 1：从首页选择项目

回到首页（`http://localhost:8000/`），页面会扫描漫画库根目录下所有「叶子文件夹」（即不包含子文件夹的最底层目录），以项目卡片列表形式展示。

每个项目卡片包含：

- 项目名称（叶子文件夹名）
- 状态徽章（`new` / `extracting` / `translating` / `awaiting_review` / `embedding` / `embedded` / `error`）
- 进入详情的链接

点击任意项目卡片进入该项目详情页。

### 6.2 步骤 2：启动提取与翻译

在项目详情页点击「开始提取与翻译」按钮：

- 工具调用 `POST /api/projects/{leaf}/start` 启动后台流水线
- 按钮变为禁用态，进度条开始动
- 前端每 2 秒轮询 `GET /api/projects/{leaf}/progress` 更新进度条与状态徽章

此阶段会执行：

1. **提取**：检测漫画图片中的文字区域并 OCR 识别日文
2. **翻译**：调用 Ollama 将日文翻译为中文

> 提示：首次运行会自动下载 OCR / 检测模型（约 500MB-1GB）到 `.models/` 目录，需要联网。后续运行直接使用缓存。

### 6.3 步骤 3：等待翻译完成

进度条填满后，状态徽章变为 `awaiting_review`（等待校对）。页面会显示「通过校对」相关按钮。

### 6.4 步骤 4：查看 bbox 预览

在项目详情页点击任意图片缩略图，弹出 bbox 预览 modal：

- 图片上叠加红色矩形框，标注每个文字块的位置
- 每个红框上方显示块 id 的后 4 位（用于与下方块表对应）
- 点击 modal 外部或关闭按钮关闭预览

### 6.5 步骤 5：编辑 OCR 文字与译文

页面下方的「块表」列出该项目所有文字块，每行字段：

- **ID**：块唯一标识（与 bbox 预览中的 id 后 4 位对应）
- **图片**：所属图片路径
- **OCR 文字**：OCR 识别的日文原文，可直接修改
- **译文**：LLM 翻译的中文译文，可直接修改
- **状态**：块当前状态徽章（`translated` / `reviewed` 等）

编辑方式：

1. 点击「OCR 文字」或「译文」输入框进入编辑态
2. 修改内容
3. 点击输入框外部（或按 `Tab` 切换到下一个字段）触发 blur 事件
4. 工具自动调用 `PATCH /api/blocks/{id}` 保存到后端
5. 页面顶部显示绿色「已保存」提示，2 秒后消失
6. 修改译文后该块状态自动设为 `reviewed`（人工校对通过）

### 6.6 步骤 6：通过校对

所有块校对完成后，点击「通过校对，开始嵌字」按钮：

- 工具调用 `POST /api/projects/{leaf}/approve` 触发嵌字阶段
- 后端仅嵌字 `reviewed` 状态的块；`translated` 状态的块保留原图（不擦除不嵌字）
- 进度条再次开始动，状态徽章变为 `embedding`

### 6.7 步骤 7：等待嵌字完成

进度条填满后，状态徽章变为 `embedded`，页面显示「嵌字完成」提示。

### 6.8 步骤 8：查看输出图片

嵌字后的图片保存在原叶子文件夹下的 `output/` 子目录中，与原图同名。

路径示例：

```text
Windows:  E:\manga\火影忍者\第01话\output\001.jpg
POSIX:    /home/你的用户名/manga/火影忍者/第01话/output/001.jpg
```

用文件管理器或图片查看器打开该目录即可查看汉化后的漫画。

---

## 7. 常见问题排查

### 7.1 启动时报「端口被占用」

原因：8000 端口被其他程序占用。解决：换一个端口启动。

```bash
manga-translator web --port 8001
```

然后浏览器访问 `http://localhost:8001/`。

若不确定哪个程序占用了端口，Windows 用户执行：

```bash
netstat -ano | findstr :8000
```

最后一列是进程 PID，可通过任务管理器结束该进程。

### 7.2 设置页 Ollama 测试失败

现象：点击「测试」按钮显示 `ok=false`，错误信息形如「Connection refused」或「timeout」。

排查步骤：

1. 确认 Ollama 服务已启动。命令提示符执行 `ollama serve` 应能正常输出，若提示端口被占用说明已在运行
2. 浏览器直接访问 `http://localhost:11434/api/tags`，应返回形如 `{"models":[...]}` 的 JSON。若无法访问，说明 Ollama 未启动或端口不对
3. 检查「Ollama URL」字段是否填写正确，本机默认 `http://localhost:11434`（不要漏掉 `http://` 前缀）
4. 若 Ollama 部署在其他机器，确认防火墙允许访问 11434 端口

### 7.3 字体测试失败

现象：点击「测试」按钮显示 `ok=false`，错误信息形如「file not found」或「cannot open resource」。

排查步骤：

1. 「Font Path」字段留空，让工具使用内置或系统字体
2. 若必须指定路径，使用绝对路径（不要用相对路径）。Windows 示例 `C:/Windows/Fonts/msyh.ttc`；POSIX 示例 `/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc`
3. 路径分隔符统一用正斜杠 `/`，避免反斜杠转义问题
4. 确认文件确实存在。Windows 用户可在资源管理器地址栏粘贴路径验证
5. 从 [Google Fonts Noto](https://fonts.google.com/noto) 下载 `Noto Sans SC` 字体并使用本地路径

### 7.4 模型下载慢

现象：`ollama pull qwen2.5:7b` 长时间无进展或速度极慢。

解决：配置 HF 镜像加速。Windows 命令提示符执行：

```bash
set HF_ENDPOINT=https://hf-mirror.com
```

PowerShell 用户：

```powershell
$env:HF_ENDPOINT = "https://hf-mirror.com"
```

POSIX 用户：

```bash
export HF_ENDPOINT=https://hf-mirror.com
```

设置后重新执行 `ollama pull`。

### 7.5 浏览器兼容性

本工具使用现代 Web 标准，不支持 Internet Explorer。推荐浏览器：

- Google Chrome 最新版
- Microsoft Edge 最新版（基于 Chromium）
- Mozilla Firefox 最新版

若页面布局错乱或按钮无响应，先升级浏览器到最新版本。

### 7.6 首次启动 OCR / 检测模型下载慢

现象：第一次启动「开始提取与翻译」后长时间停留在 0%，控制台日志显示正在下载模型。

说明：

- 模型缓存在仓库根目录的 `.models/` 文件夹下
- 首次下载约 500MB-1GB（取决于检测 + OCR 模型）
- 后续运行直接使用缓存，无需重复下载
- 网络慢可参考 7.4 节配置 HF 镜像

### 7.7 嵌字后图片模糊

可能原因与排查：

1. **Output Format 设为 jpeg**：JPEG 是有损压缩，会损失细节。若需无损改回 `keep` 或 `png`
2. **jpeg_quality 配置过低**：检查 `~/.manga_translator/config.toml` 中的 `jpeg_quality` 字段（若存在），建议设为 90 以上
3. **原图片分辨率过低**：嵌字不会提升原图分辨率，对比原图确认是否本身就模糊
4. **字体抗锯齿**：默认已开启，无需额外配置

### 7.8 想要重新选择漫画目录

任何时候点击页面顶部导航栏右侧的「切换目录」按钮即可重新打开目录浏览器。选定新目录后首页会自动刷新项目列表。

### 7.9 启动时提示「未指定 --root」

这是正常提示，不是错误。说明你启动时未带 `--root` 参数且配置文件中 `web_root` 也为空。直接在浏览器内点击「选择漫画目录」按钮完成首次配置即可。下次启动会自动恢复。

### 7.10 项目列表为空

现象：已选择目录但首页不显示任何项目。

排查步骤：

1. 确认所选目录下确实有叶子文件夹（即不包含子文件夹的最底层目录，且目录内含图片文件）
2. 工具仅扫描叶子文件夹，中间层目录不会显示为项目
3. 确认图片格式受支持（`.jpg` / `.jpeg` / `.png` / `.webp` / `.bmp`）
4. 点击顶部「切换目录」按钮重新选择正确的漫画库根目录

---

## 附录：命令速查表

| 操作 | 命令 / 路径 |
|---|---|
| 启动 Web 工作台 | `manga-translator web` |
| 指定端口启动 | `manga-translator web --port 8001` |
| 仅本机访问 | `manga-translator web --host 127.0.0.1` |
| 浏览器访问 | `http://localhost:8000/` |
| 设置页 | `http://localhost:8000/settings` |
| 用户配置文件（Windows） | `C:\Users\你的用户名\.manga_translator\config.toml` |
| 用户配置文件（POSIX） | `/home/你的用户名/.manga_translator/config.toml` |
| 启动 Ollama 服务 | `ollama serve` |
| 拉取翻译模型 | `ollama pull qwen2.5:7b` |
| 查看已下载模型 | `ollama list` |
| 验证 Ollama 连通性 | 浏览器访问 `http://localhost:11434/api/tags` |
