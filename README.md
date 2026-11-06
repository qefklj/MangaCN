# MangaCN

日文漫画本地化汉化工具：**OCR 提取 → LLM 翻译 → 嵌字回填**。支持批量处理、本地大模型与 OpenAI 兼容 API、Web 工作台可视化校对。

## 概览

以「叶子文件夹」为单位（不含子目录且含图片的目录），每个叶子独立生成 `.manga_translator/project.json` 元数据与 SQLite 数据，三阶段连贯执行：

```
┌─────────────┐    ┌──────────────┐    ┌─────────────┐    ┌────────────┐
│  1. EXTRACT │ →  │ 2. TRANSLATE │ →  │ 3. CORRECT  │ →  │  4. EMBED  │
│ 检测 + OCR  │    │ 分块 + LLM   │    │ AI 自动校正 │    │ 修复 + 嵌字│
└─────────────┘    └──────────────┘    └─────────────┘    └────────────┘
       ↓                  ↓                   ↓                   ↓
   写 project.json   更新 translation   写 review_flag     输出 output/
```

- **断点续做**：每阶段状态写入 `project.json`，中断后从上次位置继续
- **报错不永久残留**（V2.5.6.2）：失败/阶段报错写入 `project.json` 的 errors，但仅反映最近一次运行——流水线成功完成任一阶段（含各暂停检查点）时自动清空历史 errors，重跑成功后旧报错即消失，不再永久挂在项目上
- **阶段可拆**：提取 / 翻译 / 自动校正 / 嵌字可独立执行，也支持翻译后暂停校对再嵌字
- **人工介入**：翻译完成后可停留在校对检查点，在 Web 工作台校对译文后再嵌字

## 功能特性

### 文字提取

- **文字检测**：内嵌 comic-text-detector（ONNX Runtime GPU 加速），输出 bbox + 像素级 mask
- **OCR 识别**：多后端可选 — manga-ocr（日文漫画专用）、PaddleOCR（PP-OCRv4 / PP-OCRv6）、PaddleOCR-VL（漫画特化生成式）、Qwen3-VL 4B（`qwen3_vl_4b`，Ollama 本地多模态 / OpenAI 兼容 API 双模式；V2.5.6.2 移除已下线的 8B 后端）
- **竖排/横排自适应**：自动检测排版方向，OCR 结果按原始方向整理
- **倾斜文本过滤**：检测倾斜特效字（SFX）并自动丢弃，避免翻译后难以嵌字
- **Mask 引导 OCR**：利用检测器输出的文字 mask，识别时将背景置白，减少网点/气泡边缘噪声
- **bbox 重叠合并**：检测后对互相覆盖的文字框取并集合并，避免大框覆盖小框导致文字丢失
- **微小 bbox 过滤**：bbox 短边小于图片短边的一定比例（默认 0.5%）时视为微小 bbox 并过滤，避免极小噪点框被识别成文字块（V2.4.7）
- **文字类型判定**：按背景复杂度区分「气泡内对白（dialogue）」与「游离特效字（sfx）」，供嵌字阶段分组路由

### 翻译

- **后端可选**：
  - `ollama`（默认）：本地大模型，通过 `/api/chat` 调用，chat template 失败自动回退 `/api/generate`
  - `deepseek` / `qwen` / `gpt` / `kimi`：统一 OpenAI 兼容 API 实现
- **故事级上下文**：超出上下文窗口时按图片顺序分块，每块翻译后生成约 200 字前文摘要作为下一块上下文，保证跨页对白、角色语气、术语连贯
- **Token 预算**：一次性全局计算，无外部 tokenizer 依赖；输入分块预算占 `context_size` 的 30%、输出预算占 60%（V2.4.4：输入 40%→30% 减少单 chunk 块数，输出 50%→60% 缓解长 JSON 截断），支持自适应 token 计数（翻译后自动学习字符/token 比例）
- **输出容错**：JSON 解析 5 级容错（直接解析 → 中文引号归一化 → 提取 JSON 数组 → 正则逐项 → 单块容错），指数退避重试
- **JSON 结构解析兼容**（V2.5.3）：解析器同时兼容模型返回「JSON 数组（多块）」与「单个对象（单块）」两种形态；翻译提示词通过 few-shot 示例强约束输出完整 JSON 数组，避免「返回英文/说明文字」与「多块只回单对象」
- **译文噪声清理**：对译文值自动去除末尾多余空引号对（如尾随 `『』`）、并排冗余标点（如 `，。`）、单行整段包裹引号，保留文本内部合法的 `「」``『』` 对白引号（V2.4.5）
- **思考模式**：可选启用 LLM 思考模式（默认关闭），可配置超时分钟数

### 嵌字

- **整图修复**：合并所有文字块 bbox 为单个 mask，单次推理修复整图，消除逐块修复的接缝
- **CJK 文字渲染**：竖排/横排自适应、黑白双层描边，无背景修复也能在任何底色上清晰可读
- **块级调整**：位置 / 字体 / 描边可单块覆盖，支持同项目混排多种字体
- **无字版项目嵌字**：选择无字版项目作为嵌字底图，按文件名对应原图嵌字，跳过背景修复
- **保留无字版中间产物**：可选将修复后的无字版底图保存到导出目录 `clean/` 子目录
- **大图分块修复**：大图（总像素超阈值）切换为 bbox 分块修复，避免整图缩放信息损失；高分辨率档位可选 Topaz Gigapixel AI 超分回原像素，保证零像素误差（V2.5.6：修复分块融合累加缓冲按 uint8 导致 float32 权重相加抛 UFuncTypeError，改 float 累加再归一化）
- **色块检测重修复**：SD 修复后检测修复区域是否出现纯色/慢渐变色块，检出则用多组参数依次重修复
- **跳过已导出图片**（V2.5.2）：运行时先扫描导出目录文件名并与源文件夹对比，输出文件已存在的图片直接跳过嵌字（断点续做/增量嵌字，避免重复导出）；强制重做时仍会重新嵌字

#### 修复后端

| 后端 | 体积 | 依赖 | 适用场景 |
|---|---|---|---|
| `solid_fill`（默认） | 0 | 无 | 背景色检测填充，零依赖；避开四角采样，对气泡黑线鲁棒 |
| `dominant_fill` | 0 | 无 | 背景众色填充，32³ 量化众数，适合网点/纹理背景 |
| `grid_fill` | 0 | 无 | 网格背景填充，自相关检测网格周期 + 四方向逐层拷贝，完整保留 screentone 周期 |
| `lama_mpe` | ~52MB | onnxruntime | LaMa fp32，漫画文字擦除首选 |
| `lama_large` | ~200MB | onnxruntime | LaMa large，复杂背景兜底 |
| `big_lama_manga` | ~200MB | torch | 漫画特化 LaMa TorchScript，线稿/网点还原优化 |
| `lama_manga` | ~200MB | onnxruntime | 漫画特化 LaMa ONNX（固定 512×512 输入） |
| `lama_manga_dynamic` | ~200MB | onnxruntime | 漫画特化 LaMa ONNX（动态输入，原图分辨率推理） |
| `sd_inpainting` | ~2.7GB | diffusers + torch | Anything V4.0 + LCM-LoRA 扩散修复，生成更丰富背景细节；可作游离特效字专用后端 |
| `comfyui_qwen` | 0（权重在 ComfyUI 侧） | httpx + 已启动的 ComfyUI | Qwen-Image-2.1 去字：把「原图 + 文字遮罩」送进 ComfyUI，只贴回遮罩区；不填工作流路径时用内置模板 |

权重自动下载到 `.models/inpainting/` 目录，首次使用时联网拉取。非 `solid_fill` 后端首次加载失败时自动回退到 `solid_fill` 并记录 warning。

#### Qwen-Image-2.1 去字修复（`comfyui_qwen`）

把去字这一步交给 ComfyUI 里的 Qwen-Image-2.1 工作流执行，本项目只负责三件事：
裁上下文 → 生成文字遮罩 → 按遮罩把结果贴回原图。模型、采样器、LoRA、量化档位
全部由工作流文件决定，所以本机不必装得下 7B 去噪器 + 8B 文本编码器，也不会把显存
和 OCR 流程抢在一起。

**最快路径（零配置）**

1. ComfyUI 以 `--listen 0.0.0.0` 启动（WSL / 容器访问需要）。
2. Web 设置页左列「Qwen2.1 修复」：填地址 → 点「测试连接」。工作流文件**留空即用
   内置模板** `workflows/qwen_image_2.1_remove_text_api.json`（Qwen-Image-2.1 int8 +
   Turbo LoRA，6 步 / CFG 1 / euler / simple / resolution 1024），点「探测节点」可核对
   四个注入点位。
3. 嵌字面板把「气泡内文字修复」或「游离文字修复」选为 `comfyui_qwen`。

**改用自己的工作流**

1. 在 ComfyUI 里搭一条去字工作流，需要两个图像输入节点：一个接**原图**，一个接
   **文字遮罩**（白色 = 要擦除的区域）。内置模板的做法是 `LoadImage` 接 `image_1`、
   `LoadImageMask` + `MaskToImage` 接 `image_2`；提示词直接用「去掉图片内的文字」即可，
   遮罩作为第二张参考图会一起进编码器。
2. ComfyUI 设置中启用「开发模式选项」，用「导出（API）」保存 JSON（必须是 API 格式，
   UI 格式会被拒绝并提示）。
3. 设置页「Qwen2.1 修复」把工作流文件填成该 JSON 的路径 →「探测节点」确认绑定。

**节点绑定**：原图/遮罩/提示词/种子四个槽位默认按节点类型自动识别，识别不准时在
「高级：节点覆盖」里填 `节点ID` 或 `节点ID:输入名`（如 `10:image`）覆盖。「探测节点」
按钮会列出工作流里所有节点及其输入名，便于核对。

**关键参数**：画布长边上限（默认 1280，超出则缩小推理再放大贴回）、上下文扩边比例
（默认 0.6，给模型更多背景参考）、超时（默认 300s，7B 模型首跑含加载）、
可选的步数/CFG/denoise 覆盖（填 0 表示用工作流原值）。

**注意**：Qwen-Image-2.1 采用 Qwen Research License（仅研究与评估），商用需另行申请；
对商用场景可改用 Apache-2.0 的 Qwen-Image-Edit-2509 / 2511 工作流，本后端同样适用。
连通失败或工作流报错时后端会自动回退到 `solid_fill`，不中断整批嵌字。

### Web 工作台

FastAPI Web 工作台支持在浏览器中查看项目、启动流水线、人工校对 OCR 与译文、触发嵌字。

- **目录树浏览 + 检索 + 批量处理**（多章节并发；V2.5.3：目录树短 TTL 缓存 + 合并遍历，切换/刷新目录及打开「无字版项目」候选时避免重复全盘扫盘与重复读 project.json；V2.5.6：列表页单次遍历的结果持久化到本地 `index.db`，从项目切回列表/重启后直接命中索引秒回，避免反复全盘扫盘）
- **流程模块化**：4 阶段开关（提取 / 翻译 / 自动校正 / 嵌字并导出）+ 阶段间暂停校对；仅勾选「自动校正 + 校正后暂停」重跑时正确执行校正，校正被跳过时不误入校正暂停点
- **AI 自动校正**：翻译后自动折叠连续空行，并标记含日文 / 英文 / 数字残留的块（`review_flag`）供人工核查；「校正后暂停」支持查看标记后再继续嵌字（V2.4.4：已完成项目重新开始只勾「自动校正 + 校正后暂停」时，校正作用于已嵌字块；无可校正块时不误入校正暂停点）
- **校正分屏布局**：缩略图条带 + 大图画布（bbox 可视化编辑）+ 块列表侧边栏，图块双向高亮联动
- **翻译校对 + 块级编辑**：单块重新 OCR / 翻译 / 嵌字，键盘导航
- **问题块重做**：对标记块（`review_flag`）∪ 失败块执行"问题块重新提取 / 问题块重新翻译"，支持单项目与批量（选中多个项目），异步执行 + SSE 进度；重新翻译按 token 预算分块逐块调用，降低单次规模减少模型跑偏，完成后固定执行一次自动校正并刷新"翻译 / 自动校正"状态栏统计
- **嵌字前后对比滑块** + 嵌字调整模式
- **多根目录管理**：列表化切换 / 删除 / 添加漫画库
- **导出命名自定义**：前缀 + 原名 + 后缀
- **SSE 实时推送**：任务状态变化实时推送，延迟接近 0
- **预设模板机制**（V2.5.7.1 / V2.5.7.2 三领域全覆盖）：设置页「LLM 翻译」「VL OCR」「SD 修复」三块预设均支持一键套用内置模板与「另存为模板」。内置模板按领域官方推荐参数调优：LLM 内置「Qwen 翻译适配」（Qwen 结构化任务采样参数 temp 0.2 / top_p 0.8 / top_k 20 / repeat_penalty 1.05）与「HY-MT 翻译适配」（temp 0.3 / top_p 0.95，贴近 Hunyuan-MT 官方推荐，同时强制 JSON 数组 + `translation` 字段保输出稳定）；VL OCR 内置「标准印刷体」（temperature 0 确定性识别、低重复惩罚避免误伤正常重复文本）与「手写艺术字」（temp 0.1 辅助模糊字形识别、repeat_penalty 1.3 抑制循环、num_predict 放宽至 768、逐字转录提示词）；SD 修复内置「黑白漫画」（denoise 0.88、mask 膨胀 0.02 防粗描边残边、反向提示排除灰污残字）与「全彩漫画」（denoise 0.8 保色彩连续、反向提示排除色带褪色）。自定义模板存于浏览器 localStorage，不随配置导出
- **设置页布局**（V2.5.7.1）：左侧预设 tab 第三位由「图像优化」替换为「SD 修复」（原嵌字面板的 SD 修复参数移入并含「重置为默认值」）；「图像优化（外置工具）」移出左 tab，置于右列下方独立区块

## 项目结构

```
manga_translator/
├── cli/                          # CLI 入口（Typer 命令）
│   └── main.py                   # extract / translate / embed / run / web / config / version
├── core/                         # 核心业务：OCR、翻译、检测、图像优化、文字渲染
│   ├── detector.py               # comic-text-detector 封装
│   ├── engine_registry.py        # OCR / 检测引擎注册表 + 进程级单例
│   ├── manga_ocr.py              # manga-ocr 日文识别
│   ├── paddle_ocr_v4.py          # PaddleOCR PP-OCRv4 识别
│   ├── paddle_ocr_v6.py          # PaddleOCR PP-OCRv6 识别
│   ├── paddle_ocr_vl.py          # PaddleOCR-VL 漫画特化识别
│   ├── qwen_vl_ocr.py            # Qwen3-VL 识别（Ollama / API 双模式）
│   ├── text_type_judger.py       # dialogue / sfx 文字类型判定
│   ├── translator.py             # Ollama 翻译 + JSON 解析容错
│   ├── api_translator.py         # OpenAI 兼容 API 翻译后端
│   ├── translation_base.py       # 翻译后端共享基类
│   ├── chunker.py                # 翻译分块 + 前文摘要策略
│   ├── budget.py                 # token 预算
│   ├── token_stats.py            # 自适应 token 计数
│   ├── text_renderer.py          # CJK 文字渲染（竖排/横排 + 描边）
│   ├── image_optimizer.py        # 图像输出优化器
│   ├── mask_resolver.py          # mask 引导 OCR 与修复
│   ├── clean_crop.py             # 干净裁剪
│   └── japanese_validator.py     # 日文校验
├── infrastructure/               # 外部适配器 + vendored 代码
│   ├── vendored/comic_text_detector/  # 内嵌的 comic-text-detector
│   ├── detection/                # 检测适配器（CTD / PP-OCRv6 Det）
│   └── inpainter/                # 修复后端（base / factory / solid_fill / dominant_fill /
│                                 #   grid_fill / lama_* / big_lama_manga / sd_inpainting /
│                                 #   comfyui_qwen ...）
├── models/                       # 数据模型
│   ├── project.py                # Project / ImageRecord
│   ├── text_block.py             # TextBlock + 状态常量
│   ├── stage.py                  # StageSwitch
│   ├── tree.py                   # TreeNode
│   └── options.py                # PipelineOptions / ExtractOptions / EmbedOptions 参数对象
├── pipeline/                     # 流水线编排
│   ├── extract.py                # 阶段1：提取
│   ├── translate.py              # 阶段2：翻译
│   ├── embed/                    # 阶段3：嵌字（orchestrator / render / mask_prepare）
│   ├── runner.py                 # 全流程 + 批处理 + 叶子文件夹发现
│   ├── correct.py                # 校对
│   └── utils.py                  # ProgressTracker / discover_leaf_folders
├── storage/                      # 持久化
│   ├── project_store.py          # project.json 读写
│   ├── blocks_store.py           # 图片 + 文字块 SQLite 存储
│   ├── project_index_store.py    # 跨项目元信息索引
│   ├── mask_store.py             # mask PNG + SQLite 元数据
│   ├── token_stats_store.py      # token 统计 SQLite
│   ├── translate_state_store.py  # 中断恢复
│   ├── chunk_summary_store.py    # 分块摘要
│   └── batch_status_store.py     # 批量状态
├── web/                          # Web 工作台
│   ├── app.py                    # FastAPI 工厂 + 异常 handler + middleware
│   ├── deps.py                   # 依赖注入
│   ├── schemas.py                # Pydantic 模型
│   ├── task_manager.py           # 单项目后台任务 + SSE 发布订阅
│   ├── batch_task_manager.py     # 批量任务编排
│   ├── sse_hub.py                # SSE 发布订阅中心
│   ├── task_registry.py          # 任务状态数据类
│   ├── log_sse_handler.py        # 日志 SSE 推送
│   ├── routes/                   # FastAPI 路由子模块
│   │   ├── pages.py              # HTML 页面
│   │   ├── config.py + config_*.py   # 配置管理（CRUD / 连通性 / 模型）
│   │   ├── projects_*.py         # 项目生命周期 / 批量 / 重做 / 无字版
│   │   ├── blocks.py             # 块 CRUD + 单块重做
│   │   ├── fs.py                 # 文件系统浏览
│   │   └── images.py             # 图片预览
│   ├── services/                 # 展示层服务
│   ├── templates/                # Jinja2 模板
│   └── static/                   # CSS + ESM 模块化 JS
├── config.py                     # facade re-export
├── config_schema.py              # AppConfig dataclass + 领域常量
├── config_io.py                  # TOML 加载 / 保存 / 合并
├── exceptions.py                 # 异常层次
├── logging_setup.py              # 日志配置
├── __main__.py                   # python -m manga_translator 入口
└── __init__.py
```

**分层依赖方向**：`web → pipeline → core → models`；`pipeline / cli / web → infrastructure`（外部适配器）；`storage` 独立读写 `project.json`，不反向依赖 `web`。`infrastructure` 封装 vendored 代码与外部推理引擎适配器，不反向依赖 `core / pipeline / web`。

## 安装

### 环境要求

- **推荐环境：Linux / WSL**（Windows 下 CUDA 环境易冲突，建议在 Linux 或 WSL 中搭建运行，Windows 浏览器访问）
- Python 3.10+
- [Ollama](https://ollama.ai/) 本地服务（用于本地翻译）或任意 OpenAI 兼容 API 服务商
- 可选：NVIDIA CUDA GPU（加速 OCR 与 LaMa / SD 修复）

### 安装步骤

> 以下命令在 **WSL / Linux** 内执行；Windows 用户通过 [使用指南](使用指南.md) 的 EXE 启动器方式运行。

```bash
# 克隆仓库
git clone git@github.com:qefklj/MangaCN.git
cd MangaCN

# 1. 核心依赖（Pillow / numpy / typer / httpx / pydantic / tomli-w）
pip install -e .

# 2. Web 工作台依赖（启动 Web 服务必需）
pip install -e ".[web]"

# 3. OCR 与文字检测依赖（执行提取阶段必需）
pip install -e ".[ocr]"

# 4. 修复后端（按需选一或多个）
pip install -e ".[onnx]"   # LaMa 系列（CPU 推理）
pip install -e ".[gpu]"    # LaMa 系列 + GPU 加速（与 onnx 二选一，互斥）
pip install -e ".[manga]"  # big_lama_manga 后端（需 PyTorch）
pip install -e ".[sd]"     # sd_inpainting 扩散修复（需先装 PyTorch）
pip install -e ".[comfy]"  # comfyui_qwen 工作流修复（只需 httpx，模型在 ComfyUI 侧）

# 5. PyTorch（big_lama_manga 后端 + manga-ocr safetensors 需要）
#    torch >= 2.6 用于规避 CVE-2025-32434（torch.load 漏洞）
pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu124

# 6. 开发与测试依赖
pip install -e ".[dev]"
```

完整 extras（`pyproject.toml` 中定义）：`web`、`ocr`、`onnx`、`gpu`、`manga`、`sd`、`paddleocr`、`dev`。

> **onnx 与 gpu 互斥**：`onnxruntime`（CPU）与 `onnxruntime-gpu` 安装的模块名均为 `onnxruntime`，同时安装会导致后装者覆盖前者。安装 `[gpu]` 后若再装依赖 onnxruntime 的包，需手动确认 `onnxruntime-gpu` 未被覆盖。Web 设置页「检测 CUDA 环境」可诊断。
>
> **onnxruntime-gpu 版本与 CUDA 对应**：onnxruntime-gpu 1.20+ 需 CUDA 13，1.19.x 兼容 CUDA 12.x。若系统是 CUDA 12.4（torch cu124），应安装 `onnxruntime-gpu==1.19.2`，误装 1.20+ 会因 `libcudart.so.13` 缺失导致 import 失败。

### 准备翻译后端

**Ollama（本地）：**

```bash
ollama serve
ollama pull qwen2.5:7b
```

**OpenAI 兼容 API（云端）：** 在 Web 设置页或配置文件填入 `translator_backend`（`deepseek` / `qwen` / `gpt` / `kimi`）+ `api_key` + `api_base_url`（留空使用服务商默认）+ `api_model`。

### 准备字体

工具按以下顺序查找 CJK 字体：
1. 配置文件 `font_path` 指定的路径
2. 内置 `.models/fonts/NotoSansCJKsc-Regular.ttc`（需自行放入）
3. 系统 CJK 字体（Windows: 微软雅黑/simhei；macOS: PingFang；Linux: Noto CJK）

从 [Noto CJK GitHub Releases](https://github.com/notofonts/noto-cjk/releases) 下载 `NotoSansCJKsc-Regular.ttc` 放入 `.models/fonts/` 即可。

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

# 2. 翻译
manga-translator translate /path/to/manga_folder --model qwen2.5:7b --context-size 4096

# 3. 嵌字（修复 + 渲染）
manga-translator embed /path/to/manga_folder --inpainter lama_mpe
```

### 校对检查点

```bash
# 翻译完成后暂停在 awaiting_review，等待 Web 端校对后嵌字
manga-translator run /path/to/manga_folder --review-checkpoint
```

### CLI 命令参考

| 命令 | 说明 |
|---|---|
| `extract FOLDER` | 阶段1：提取文字（检测 + OCR） |
| `translate FOLDER` | 阶段2：翻译（调用 LLM） |
| `embed FOLDER` | 阶段3：嵌字（修复 + 渲染） |
| `run FOLDER` | 全流程：提取 → 翻译 → 嵌字 |
| `web` | 启动 Web 工作台 |
| `config show` | 显示当前配置 |
| `config set KEY VALUE [--target user\|workspace]` | 设置配置项 |
| `version` | 显示版本号 |

### 常用选项

| 选项 | 说明 |
|---|---|
| `--orientation {auto,vertical,horizontal}` | 强制排版方向（默认 auto） |
| `--model NAME` | LLM 模型名称（默认 qwen2.5:7b） |
| `--context-size N` | 上下文窗口大小 tokens（默认 4096） |
| `--inpainter {solid_fill,dominant_fill,grid_fill,lama_mpe,lama_large,big_lama_manga,lama_manga,lama_manga_dynamic,sd_inpainting,comfyui_qwen}` | 修复后端（默认 solid_fill） |
| `--device {auto,cuda,cpu}` | 修复后端推理设备（默认 auto） |
| `--output-format {keep,png,jpeg,webp}` | 输出图片格式（默认 keep 保留原格式） |
| `--optimizer {auto,off,lossless,lossy}` | 图像优化策略 |
| `--font PATH` | 字体文件路径 |
| `--recursive / -r` | 递归处理所有叶子文件夹 |
| `--no-resume` | 忽略已有 project.json，从头开始 |
| `--review-checkpoint` | 翻译完成后暂停在校对检查点 |
| `--verbose / -v` | 详细日志输出 |

## Web 工作台

> **新手请先阅读 [使用指南](使用指南.md)**：从零开始的环境搭建与启动使用完整教程。

```bash
manga-translator web
```

浏览器访问 `http://localhost:8000/`。首次进入会看到「选择漫画目录」引导卡片，点击后弹出目录浏览器选择漫画库根目录，持久化到 `~/.manga_translator/config.toml` 的 `web_roots` 字段。

未指定 `--root` / `--host` / `--port` 时从配置文件读取（默认 `127.0.0.1:8000`）。不指定 `--root` 时首页显示「选择漫画目录」按钮。

### 首次使用流程

1. 安装 web extras：`pip install -e ".[web]"`
2. 启动服务：`manga-translator web`
3. 浏览器访问 `http://localhost:8000/`，选择漫画目录
4. 点击顶部「设置」链接配置 Ollama / 翻译后端 / 字体 / 修复后端 / 输出格式等
5. 在列表页选择项目，进入详情页
6. 点击「开始」按钮启动流水线
7. 翻译完成后页面自动暂停在校对点
8. 校对 OCR 文字与译文
9. 点击「校正继续」按钮触发嵌字
10. 嵌字完成后状态徽章变为 `embedded`

### 实时状态推送（SSE）

任务状态变化通过 SSE（Server-Sent Events）实时推送，替代短轮询：
- 单项目详情页：`GET /api/projects/{leaf}/events`
- 批量任务：`GET /api/projects/batch/{id}/events`
- 15s 心跳保活 + clear_status 哨兵退出双保险

### 校对流程

- 项目详情页顶部 4 步 Stepper（提取→翻译→校对→嵌字），当前阶段高亮，已完成显示绿色对勾
- 校正分屏布局：上半区缩略图条带，下半区左侧大图画布（bbox 可视化编辑），右侧块列表侧边栏
- 图块双向高亮联动 + 键盘快捷键（Tab 跳转、Ctrl+S 保存、J/K 上下块、R 重新 OCR）

### 多根目录管理

首页顶部「切换目录」按钮打开根目录管理 modal，列表化展示所有挂载根目录，支持切换 / 删除 / 添加。`AppConfig.web_roots` 支持多根目录挂载（限长 20 项）。

## 配置

配置文件来源按优先级从高到低：
1. CLI / Web 显式参数
2. 工作区 `./.manga_translator.toml`
3. 用户目录 `~/.manga_translator/config.toml`
4. 内置默认值

### 配置分组

| 分组 | 关键配置项 |
|---|---|
| 翻译 | `translator_backend`、`ollama_url`、`ollama_model`、`context_size`、`api_key`、`api_base_url`、`api_model`、`llm_temperature`、`llm_top_p`、`llm_top_k`、`llm_repeat_penalty`、`llm_seed`、`llm_system_prompt` |
| OCR / 检测 | `ocr_backend`、`manga_ocr_model`、`orientation`、`enable_skew_detection`、`skew_angle_threshold`、`ocr_use_mask`、`ocr_mask_dilate`、`vl_expand_ratio`、`bbox_contain_threshold`、`bbox_min_side_ratio` |
| VL OCR | `vl_backend`（ollama/api）、`vl_ollama_url`、`vl_api_key`、`vl_api_base_url`、`vl_api_model`、`qwen_vl_model`、`vl_temperature`、`vl_num_predict`、`vl_repeat_penalty`、`vl_recognize_prompt` |
| 嵌字 | `inpainter`、`inpainter_device`、`font_path`、`dialogue_inpainter`、`sfx_inpainter`、`text_type_override`、`fill_expand_ratio`、`keep_clean_image`、`embed_stroke_width`、`embed_stroke_color` |
| Qwen2.1 修复 | `comfy_base_url`、`comfy_workflow_path`、`comfy_prompt`、`comfy_timeout`、`comfy_context_ratio`、`comfy_max_side`、`comfy_steps`、`comfy_cfg`、`comfy_denoise`、`comfy_seed`、`comfy_image_node`、`comfy_mask_node`、`comfy_prompt_node`、`comfy_seed_node` |
| SD 修复 | `sd_num_steps`、`sd_guidance_scale`、`sd_prompt`、`sd_negative_prompt`、`sd_denoise`、`sd_mask_dilate_mode`、`sd_mask_dilate_ratio`、`sd_mask_dilate_px`、`sd_color_block_detect`、`sd_color_block_guidances`、`sd_color_block_denoises`、`sd_color_block_grad_threshold`、`sd_color_block_area_ratio`、`sd_color_block_min_side` |
| 大图修复 | `lama_large_image_threshold`、`lama_bbox_side_threshold`、`lama_bbox_merge_threshold`、`lama_bbox_sum_threshold`、`topaz_exe_path` |
| 图像输出 | `output_format`、`jpeg_quality`、`webp_quality`、`png_lossy_quality`、`optimizer`、`optimizer_tools_dir` |
| 导出命名 | `export_prefix`、`export_suffix` |
| 翻译分块 | `chunk_strategy`、`summary_budget_ratio`、`summary_budget_min`、`summary_budget_max`、`enable_adaptive_token_counting`、`translation_think_mode`、`translation_timeout` |
| 路径 | `models_dir`、`hf_home`、`font_path` |
| Web | `web_host`、`web_port`、`web_roots`、`task_max_workers`、`batch_poll_interval`、`max_web_roots`、`http_timeout` |

### 通过 CLI 管理

```bash
manga-translator config show
manga-translator config set ollama_model qwen2.5:14b
manga-translator config set keep_clean_image true --target user
```

### 翻译分块策略

漫画可能数百页，文字量超出 LLM 上下文窗口。处理策略：
1. 通过 `--context-size` 指定上下文窗口大小
2. 若所有文字 ≤ 上下文的 80% → 单次翻译
3. 否则按图片顺序分块，每块 ≤ 上下文的 60%
4. 每块翻译完成后，LLM 生成约 200 字前文摘要，作为下一块的上下文

### 叶子文件夹结构

叶子定义：**不含子文件夹且至少有 1 张图片**的目录。

```
my_manga/
├── vol1/
│   ├── ch1/          ← 叶子文件夹
│   │   ├── page_001.jpg
│   │   ├── page_002.jpg
│   │   └── ...
```

对 `my_manga/` 执行 `--recursive` 会自动发现各卷各章并独立处理。

## 测试

### 快速冒烟（核心模块）

```bash
pytest -q --tb=line tests/core tests/pipeline tests/storage tests/test_config.py
```

### 完整覆盖（含 web / 集成）

```bash
pytest -q --tb=line
```

### 前端 E2E（pytest-playwright）

首次使用前安装浏览器内核：

```bash
python -m playwright install chromium
```

未安装 playwright 时整模块跳过，不影响纯 Python 测试套件。

### 代码检查

```bash
ruff check manga_translator tests
black manga_translator tests
mypy manga_translator
```

## 技术选型

| 领域 | 选型 | 理由 |
|---|---|---|
| OCR | [manga-ocr](https://github.com/kha-white/manga-ocr) | 日文漫画专用，准确率高 |
| 文字检测 | [comic-text-detector](https://github.com/dtankdung/comic-text-detector) | 专为漫画设计，输出 bbox + mask |
| 翻译（本地） | [Ollama](https://ollama.ai/) REST API | 本地部署，用户可控 |
| 翻译（云端） | OpenAI 兼容 API | 统一协议支持 DeepSeek / Qwen / GPT / Kimi |
| 修复 | LaMa ONNX / LaMa TorchScript / SD 扩散 / 背景色填充 | 多后端可选，零依赖起步 |
| 图像处理 | Pillow + NumPy | 文字渲染、修复、优化 |
| CLI | Typer + Rich | 类型注解 + 美化输出 |
| Web | FastAPI + Jinja2 + vanilla JS | SSE 实时推送、无前端构建链 |
| 字体 | Noto Sans CJK SC | 开源、字形完整 |

## 许可证

MIT
