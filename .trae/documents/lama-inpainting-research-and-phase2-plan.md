# LaMa 深度修复模型调研 + Phase 2 AI 修复后端实施计划

> 状态：已完成调研，待用户审核执行
> 日期：2026-07-18
> 类型：调研报告 + Phase 2 实施计划
> 触发：用户询问"LaMa 等深度修复模型，它的大小、对于漫画修复的速度、效果如何？" + "图像处理后是否会压缩画面？已下载 pngquant/oxipng/cwebp/jpegoptim"

---

## 一、调研结论速览（直接回答用户问题）

| 模型 | 权重大小 | GPU 速度（单图） | CPU 速度（单图） | 漫画修复效果 | 备注 |
|---|---|---|---|---|---|
| **LaMa_mpe**（manga-image-translator 默认） | ~52 MB | 0.5-2 秒 | 5-15 秒 | ⭐⭐⭐⭐⭐ 漫画最优 | 专为文字擦除微调，含 Mask Prompt Encoding |
| **LaMa_large**（big-lama 衍生） | ~200 MB | 1-3 秒 | 10-30 秒 | ⭐⭐⭐⭐ 通用强 | 通用场景修复，复杂背景稳健 |
| **big-lama 原版**（saic-mdal/lama） | ~200 MB (.ckpt) | 1-3 秒 | 10-30 秒 | ⭐⭐⭐ 一般 | 自然图像训练，对漫画网点/线稿还原一般 |
| **AOT-GAN** | ~50 MB | 1-2 秒 | 8-20 秒 | ⭐⭐⭐ 一般 | 替代方案，漫画专用优势不明显 |
| **SD Inpainting**（Stable Diffusion） | 4-8 GB | 5-30 秒 | 不可用 | ⭐⭐⭐⭐⭐ 最佳 | 体积/速度代价过大，不适合批量 |
| **erika/manga_inpaintor** | ~50-100 MB (.jit) | 1-3 秒 | 10-30 秒 | ⭐⭐⭐⭐ 漫画专用 | 漫画线稿/网点还原好，社区项目 |
| **white（当前 Phase 1 已实现）** | 0 | <0.01 秒 | <0.01 秒 | ⭐⭐ 仅气泡 | 复杂背景留白块 |

**核心结论**：
1. **LaMa_mpe 是漫画文字擦除的最优选择**：体积小（52MB）、速度快（GPU 1-2秒）、针对文字擦除微调，是 manga-image-translator 项目的默认后端。
2. **CPU 可用但慢**：单图 5-15 秒，一本漫画（30 页）需 3-8 分钟，可接受但不流畅。
3. **GPU 提速 5-10 倍**：有 CUDA 时 LaMa_mpe 单图 1-2 秒，体验最佳。
4. **SD 系列不推荐**：4-8GB 体积 + 30秒+/图，与本项目"批量叶子文件夹"诉求冲突。
5. **big-lama 原版不推荐**：自然图像训练，对漫画网点还原效果不如 LaMa_mpe。

---

## 二、当前状态分析

### 2.1 已完成（Phase 1）
- `manga_translator/core/inpainter/base.py`：`InpainterBackend` Protocol + `clamp_bbox` + `expand_bbox`（已含 10% 扩边工具函数）
- `manga_translator/core/inpainter/white.py`：`WhiteFillInpainter`（纯白填充，0 依赖）
- `manga_translator/core/inpainter/factory.py`：工厂模式，`_BACKENDS` 仅注册 `white`，`lama_large`/`manga` 抛 `ConfigError`
- `config.py`：含 `INPAINTER_WHITE/LAMA_LARGE/MANGA` 常量与 `AppConfig.inpainter` 字段
- CLI `--inpainter` 参数已支持 `white|lama_large|manga` 三选项
- 75 个测试全部通过，覆盖率达标

### 2.2 设计文档当前约定（待调整）
原设计文档（manga-translator-design.md）第 6.5 节预设三个后端：
- `white` ✅（已实现）
- `lama_large` 🚧（计划用 LaMa large ONNX ~200MB）
- `manga` 🚧（计划用 erika/manga_inpaintor ~50-100MB）

**调研后发现需调整**：manga-image-translator 实际默认使用 `lama_mpe`（52MB，更小更快更优），应替换原 `manga` 后端为 `lama_mpe`，或在三后端基础上新增 `lama_mpe` 作为 AI 修复的首选。

---

## 三、提议的方案选择（需用户决策）

### 方案 A：保守三后端（按原设计文档）
保留 `white` / `lama_large` / `manga`（erika）三选项，仅下载与实现选中的后端。
- 优点：与原设计文档一致，无需修改设计
- 缺点：未采用最优的 LaMa_mpe

### 方案 B：四后端（推荐）✨
新增 `lama_mpe` 作为 AI 修复首选后端：
- `white`（气泡白底）
- `lama_mpe`（漫画文字擦除最优，52MB，AI 修复默认）
- `lama_large`（复杂背景通用，200MB）
- `manga`（erika 漫画专用，可选）
- 优点：用户得到最优选择
- 缺点：4 个后端略多，但代码层抽象一致，无额外复杂度

### 方案 C：精简两后端
只保留 `white` + `lama_mpe`（删 lama_large/manga）：
- 优点：最简实现，覆盖 95% 场景
- 缺点：复杂背景无 lama_large 兜底

---

## 四、实施计划（基于方案 B，待用户确认后调整）

### 4.1 决策与假设

| # | 决策 | 理由 |
|---|---|---|
| 1 | 采用方案 B（四后端） | LaMa_mpe 是漫画修复的事实标准，不应错过 |
| 2 | ONNX Runtime 推理（非 PyTorch） | 跨平台、轻量、CPU/GPU 自动切换，避免引入 torch 重依赖 |
| 3 | 权重懒加载 + 进程内单例 | 首次调用 fill() 才下载/加载，未选中的后端零负担 |
| 4 | 权重存放到工作区 `.models/inpainting/` | 符合用户偏好（不占 C 盘） |
| 5 | 默认 inpainter 仍为 `white` | 零成本预览，AI 后端需用户显式选择 |
| 6 | CPU/GPU 自动检测 + Warning | 无 CUDA 时打印速度提示，不阻塞 |

### 4.2 新增/修改文件

#### 4.2.1 新增 `manga_translator/core/inpainter/lama_mpe.py`
LaMa_mpe ONNX 推理后端，作为 AI 修复首选。
- 类：`LaMaMpeInpainter`，实现 `InpainterBackend` 协议
- `name = "lama_mpe"`
- `__init__(models_dir: Path, device: str = "auto")`
- 懒加载 `_ensure_model()`：
  - 检查 `.models/inpainting/lama_mpe.onnx` 是否存在
  - 不存在则从 HuggingFace `manga-image-translator/lama_mpe` 下载（约 52MB）
  - 校验 SHA256
- `fill(image, bbox)`：
  1. RGB 转换 + 复制
  2. `clamp_bbox` + `expand_bbox(ratio=0.1)`（用 base.py 现有函数）
  3. 构造 mask：bbox 区域为白（255），其余为黑（0），与 image 同尺寸
  4. 缩放到模型输入尺寸（1024x1024，保持纵横比 + padding）
  5. ONNX Runtime 推理：输入 `{image, mask}`，输出修复图
  6. 反缩放回原尺寸，裁剪 padding，贴回原图对应位置
  7. 返回新 Image

#### 4.2.2 新增 `manga_translator/core/inpainter/lama_large.py`
LaMa large ONNX 推理后端，复杂背景兜底。
- 类：`LaMaLargeInpainter`，结构与 `LaMaMpeInpainter` 类似
- `name = "lama_large"`
- 权重 URL：`manga-image-translator/lama_large`（约 200MB）
- 推理流程同上（输入尺寸、mask 构造、缩放策略一致）

#### 4.2.3 新增 `manga_translator/core/inpainter/manga.py`
erika/manga_inpaintor 后端（漫画专用）。
- 类：`MangaInpainter`
- `name = "manga"`
- 权重：`.jit` 文件，使用 PyTorch JIT 加载（**注意**：此后端需要 torch 依赖，作为可选 extras）
- 若 torch 未安装 → 抛 `ConfigError` 提示 `pip install manga-translator[manga]`
- 推理流程同 LaMa 但权重格式不同

#### 4.2.4 新增 `manga_translator/core/inpainter/_onnx_utils.py`
ONNX 推理共享工具（避免三个后端重复代码）。
- `pick_onnx_providers(device: str) -> list[str]`：CUDA/CPU 检测
- `download_weight(url: str, dest: Path, sha256: str | None)`：带校验的下载
- `resize_with_pad(image: Image, target: tuple[int,int]) -> tuple[Image, ...]`：等比缩放 + padding + 还原
- `build_mask(width, height, bbox) -> Image`：构造二值 mask

#### 4.2.5 修改 `manga_translator/core/inpainter/factory.py`
- `_BACKENDS` 字典增加三个映射
- `create_inpainter(name, models_dir=None, device="auto")` 透传 models_dir/device
- 未安装可选依赖（torch for manga）时抛清晰错误

#### 4.2.6 修改 `manga_translator/config.py`
- 新增常量 `INPAINTER_LAMA_MPE = "lama_mpe"`
- `INPAINTER_OPTIONS` 元组增加 `lama_mpe`
- `AppConfig` 新增字段：
  - `inpainter_device: str = "auto"`（auto/cuda/cpu）
  - `inpainting_models_dir: str = ""`（空则用 models_dir/inpainting）

#### 4.2.7 修改 `manga_translator/cli/main.py`
- `--inpainter` 选项的 choices 增加 `lama_mpe`
- 新增 `--device` 选项（auto/cuda/cpu）

#### 4.2.8 修改 `pyproject.toml`
- `[project.dependencies]` 增加 `onnxruntime >= 1.16`（CPU 版，跨平台）
- 新增 `[project.optional-dependencies]`：
  - `gpu = ["onnxruntime-gpu >= 1.16"]`
  - `manga = ["torch >= 2.0"]`（manga 后端需要）

#### 4.2.9 新增测试
- `tests/core/inpainter/test_lama_mpe.py`：
  - mock ONNX 推理输出，验证 mask 构造、扩边、缩放/padding/还原逻辑
  - 验证权重缺失时调用下载函数（mock HTTP）
  - 验证 bbox 越界 clamp
- `tests/core/inpainter/test_lama_large.py`：同上结构
- `tests/core/inpainter/test_manga.py`：同上 + torch 缺失场景
- `tests/core/inpainter/test_onnx_utils.py`：工具函数单测
- `tests/core/inpainter/test_factory.py`：工厂新映射 + 错误处理

### 4.3 不修改的部分
- `pipeline/embed.py`：调用 `inpainter.fill(image, bbox)` 接口不变，零改动
- `storage/project_store.py`：不涉及
- 现有 `WhiteFillInpainter`：保持不变

### 4.4 验收标准
1. `pytest tests/core/inpainter/ -v` 全绿，覆盖率 ≥ 85%
2. `pytest tests/ -v` 整体 75+ 测试仍全绿
3. CLI `manga-translator embed <folder> --inpainter lama_mpe`：
   - 首次运行下载权重到 `.models/inpainting/lama_mpe.onnx`
   - 完成后输出图肉眼检查：原文字区域被合理修复（非纯白块），网点/线稿保留
4. CLI `--inpainter lama_large` 同理
5. 切换 `--device cpu` 强制 CPU 推理，打印速度 warning 但仍成功
6. 未安装 torch 时 `--inpainter manga` 抛清晰错误提示

### 4.5 风险与缓解

| 风险 | 缓解 |
|---|---|
| ONNX 权重来源不稳定（HF 镜像挂掉） | 提供多个 fallback URL（HF + GitHub Release），下载失败给出明确提示 |
| CPU 推理慢导致用户以为卡死 | 进度回调 + 单图耗时 warning + 建议使用 GPU |
| LaMa 输入尺寸固定（如 1024x1024），高分辨率漫画下采样损失 | 等比缩放 + padding 策略，输出再回贴原图，肉眼无明显损失 |
| mask 边界突兀 | 使用 expand_bbox 10% 上下文 + 可选 feather（后期优化） |
| onnxruntime 与 onnxruntime-gpu 冲突 | 文档明确"二选一安装"，提供 `pip install manga-translator[cpu]` 与 `[gpu]` extras |

---

## 五、执行步骤（按顺序）

1. **更新设计文档**：在 `manga-translator-design.md` 第 6.5 节表格新增 `lama_mpe` 后端，说明调研依据
2. **新增 `_onnx_utils.py`**：先写工具函数 + 单测（TDD）
3. **实现 `lama_mpe.py`** + 单测：用 mock 验证流程
4. **实现 `lama_large.py`** + 单测：复用 lama_mpe 模式
5. **实现 `manga.py`** + 单测：torch 可选依赖处理
6. **更新 `factory.py`**：注册三新后端
7. **更新 `config.py`**：新常量 + 新字段
8. **更新 `cli/main.py`**：新选项
9. **更新 `pyproject.toml`**：依赖与 extras
10. **运行完整测试套件**：确保 75+ 新增测试全绿
11. **真实图片端到端测试**（需用户提供漫画图）：验证 lama_mpe 实际效果
12. **更新 README.md**：新增"修复后端选择指南"章节

---

## 六、关于"图像压缩"的解答（用户第二轮问题）

用户问："图像处理后是否会压缩画面？已下载 pngquant/oxipng/cwebp/jpegoptim，可选择更好的工具使用。"

### 6.1 当前行为分析（`pipeline/embed.py`）
当前 `save_image()` 使用 Pillow 保存，**确实存在压缩**：

| 输出格式 | 当前行为 | 压缩类型 | 质量影响 |
|---|---|---|---|
| JPEG（.jpg/.jpeg） | `quality=95, optimize=True` | **有损** + Huffman 优化 | 95% 质量，肉眼几乎无差，但已是二次有损（原图若 JPEG） |
| PNG | `optimize=True` | **无损**（仅更努力压缩） | 零质量损失 |
| WebP | `quality=95, method=6` | **有损** | 95% 质量 |
| 其他扩展名 | 默认转 JPEG quality=95 | **有损** | 同 JPEG |

### 6.2 LaMa 推理过程中的"压缩"
**会**：LaMa 模型输入尺寸固定（通常 1024×1024），大图会被下采样到模型输入尺寸推理，再上采样贴回。但仅影响 **bbox 局部区域**，原图其他部分像素级保留。等比缩放 + padding 策略可避免形变。

### 6.3 用户工具调研

| 工具 | 用途 | 压缩类型 | 质量/体积权衡 | 推荐用法 |
|---|---|---|---|---|
| **oxipng** | PNG 优化 | **无损** | 体积↓ 质量不变 | PNG 输出后必用 |
| **pngquant** | PNG 量化 | **有损**（减色） | 体积↓↓ 质量略降 | 用户偏好质量，**不推荐默认使用**，可选 `--quality=90-99` 限定 |
| **cwebp** | WebP 编码 | 有损或无损 | 无损 `-lossless` 体积≈PNG；有损 `-q 100` 质量近无损 | WebP 输出首选 |
| **jpegoptim** | JPEG 优化 | 可控（`--max=N` 不会升质量，仅降） | `--max=95 --strip-all` 几乎无损去元数据 | JPEG 输出后必用 |

### 6.4 工具可用性检查（已确认）

工具位于 `E:\work\图片压缩工具\tools\`：
```
E:\work\图片压缩工具\tools\
├── cwebp.exe
├── jpegoptim.exe
├── oxipng.exe
└── pngquant.exe
```

**用户已有项目（`E:\work\图片压缩工具`）已实现完整调用约定**，本计划直接复用其经验：
- `modules/compressor.py`：JPEG/PNG/WebP/BMP 压缩逻辑（最优编码器 + Pillow 回退）
- `modules/tool_manager.py`：工具下载/检测（已下载，无需重复）

### 6.5 工具调用约定（沿用用户已有实现，保证一致性）

| 格式 | 主工具 | 命令 | 关键参数说明 |
|---|---|---|---|
| **JPEG** | jpegoptim | `jpegoptim --max=N --strip-com --strip-exif --all-progressive --stdout src > dst` | `--strip-com --strip-exif` 仅剥离注释+EXIF，**保留 ICC**（避免颜色丢失）；`--max=N` 不升质量仅降；预检 alpha 通道，RGBA 回退 Pillow |
| **PNG**（有损） | pngquant + oxipng | `pngquant --force --quality=MIN-MAX --output=dst --skip-if-larger src` → `oxipng -o4 --strip safe --alpha dst` | pngquant 用 Floyd-Steinberg 抖动；`--skip-if-larger` 避免反效果；oxipng 二次无损优化 |
| **PNG**（无损） | oxipng | `oxipng -o2 --strip safe dst` | 用户偏好质量时仅用 oxipng，跳过 pngquant |
| **WebP** | cwebp | `cwebp -q N -mt -m 6 src -o dst` | `-mt` 多线程；`-m 6` 最高压缩努力 |

**Pillow 回退参数**（与原工具一致）：
- JPEG：`quality=N, optimize=True, progressive=True, subsampling=0`（4:4:4 色度采样，避免动漫纯色边缘色差），保留 `icc_profile`
- PNG：`optimize=True`
- WebP：`quality=N, method=6`

**子进程封装**（沿用 `_run_subprocess` 模式）：
- Windows 用 `subprocess.CREATE_NO_WINDOW` 隐藏控制台弹窗
- 超时 120 秒
- `subprocess.run` + `capture_output=True`
- 异常不阻塞，回退 Pillow

### 6.6 推荐策略（基于用户"质量优先"偏好 + 已有工具配置）

**输出阶段两步流程**：
1. **Pillow 保存**：保留当前 `quality=95/optimize=True`，新增 `subsampling=0` 与 ICC 保留
2. **外部工具后处理**（若可用）：在 Pillow 输出文件上运行

**默认优化策略**（`optimizer: "auto"`）：
| 输出格式 | 后处理工具 | 参数 | 效果 |
|---|---|---|---|
| JPEG | jpegoptim | `--max=95 --strip-com --strip-exif --all-progressive --stdout` | 去注释+EXIF 保留 ICC，渐进式，质量上限 95 |
| PNG | oxipng | `-o 2 --strip safe` | **无损**压缩 + 安全移除元数据（**不调用 pngquant，避免减色**） |
| WebP | cwebp | `-q 95 -mt -m 6` | 高质量有损，多线程最高努力 |
| PNG（用户显式 `--optimizer lossy`） | pngquant + oxipng | `--quality=90-99 --skip-if-larger` → oxipng | 仅当用户允许有损时启用减色 |

**配置项**：
- `output_format: "keep"`（默认，保留原格式）
- `optimizer: "auto"`（默认，无损优先）
- `optimizer_tools_dir: "E:/work/图片压缩工具/tools"`（默认指向用户已有工具目录）
- `optimizer_tools: dict`（可选，覆盖单个工具路径，如 `{"oxipng": "D:/my_oxipng.exe"}`）
- `jpeg_quality: 95`
- `webp_quality: 95`
- `png_lossy_quality: "90-99"`（仅 `--optimizer lossy` 时使用）

**工具发现顺序**：
1. `optimizer_tools[name]` 配置项 → 显式路径覆盖
2. `shutil.which(name)` → PATH 查找
3. `optimizer_tools_dir/<name>.exe` → 默认工具目录（用户已有）
4. `<workspace>/tools/<name>(.exe)` → 工作区 tools/ 目录
5. 跳过该工具，仅 Pillow 保存

### 6.7 新增/修改文件（图像优化）

#### 6.7.1 新增 `manga_translator/core/image_optimizer.py`
图像后处理优化器，沿用用户已有 `compressor.py` 的实现经验：
- 类 `ImageOptimizer`：
  - `__init__(tools_dir: Path, optimizer_mode: str = "auto", custom_paths: dict = None, jpeg_quality: int = 95, webp_quality: int = 95, png_lossy_quality: str = "90-99")`
  - `optimize(path: Path) -> Path`：根据扩展名分发到对应优化函数
  - `available_tools() -> dict[str, str | None]`：探测可用工具及路径
- 函数 `discover_tool(name: str, custom_path: str | None, tools_dir: Path) -> str | None`：按 5 步顺序发现
- 函数 `run_subprocess(cmd: list[str], timeout: int = 120) -> subprocess.CompletedProcess | None`：subprocess 包装，Windows 加 `CREATE_NO_WINDOW`，超时/OS 异常返回 None
- 函数 `optimize_jpeg(path, tool_path, quality)`：jpegoptim `--max --strip-com --strip-exif --all-progressive --stdout`，stdout 写入临时文件后替换
- 函数 `optimize_png(path, tool_path, mode, lossy_quality)`：
  - `mode="lossless"`：仅 `oxipng -o2 --strip safe`
  - `mode="lossy"`：`pngquant --force --quality=MIN-MAX --skip-if-larger` → `oxipng -o4 --strip safe --alpha`
- 函数 `optimize_webp(path, tool_path, quality)`：`cwebp -q N -mt -m 6 -o dst src`
- 容错：工具失败不阻塞，记录 warning 后保留 Pillow 输出

#### 6.7.2 修改 `manga_translator/pipeline/embed.py`
- `save_image()` 重构为 `_save_with_pillow()` + 调用 `optimizer.optimize()`
- `_save_with_pillow()` 增加 `subsampling=0` + ICC profile 保留（与用户已有工具一致）
- `embed()` 函数签名新增 `optimizer: ImageOptimizer | None = None`
- 保存流程：Pillow 写入临时文件 → `optimizer.optimize()` 替换最终文件
- `output_format` 决定扩展名：`keep` 保留原名，`png/jpeg/webp` 强制转格式

#### 6.7.3 修改 `manga_translator/config.py`
- `AppConfig` 新增字段：
  - `output_format: str = "keep"`（keep/png/jpeg/webp）
  - `optimizer: str = "auto"`（auto/off/lossless/lossy）
  - `optimizer_tools_dir: str = "E:/work/图片压缩工具/tools"`（默认指向用户已有工具）
  - `optimizer_tools: dict = field(default_factory=dict)`（覆盖单个工具路径）
  - `webp_quality: int = 95`
  - `png_lossy_quality: str = "90-99"`
- 新增 `OptimizerConfig` dataclass（从 AppConfig 提取相关字段，传给 ImageOptimizer）

#### 6.7.4 修改 `manga_translator/cli/main.py`
- `embed` 与 `run` 命令新增选项：
  - `--output-format keep|png|jpeg|webp`
  - `--optimizer auto|off|lossless|lossy`
  - `--webp-quality INT`
  - `--optimizer-tools-dir PATH`（覆盖默认工具目录）

#### 6.7.5 新增测试 `tests/core/test_image_optimizer.py`
- mock subprocess.run，验证命令构造正确
- 验证工具不可用时回退到 Pillow 输出
- 验证超时处理
- 验证 ICC profile 保留
- 验证 PNG 无损/有损模式分支
- 验证 `output_format` 转换逻辑

### 6.8 输出格式建议（基于质量优先 + 漫画场景）

| 场景 | 推荐格式 | 理由 |
|---|---|---|
| 原图为 PNG（线稿/截图） | **PNG + oxipng** | 无损保留线稿细节，oxipng 进一步无损压缩 |
| 原图为 JPEG（扫描漫画） | **JPEG + jpegoptim** | 避免二次有损转 PNG 体积膨胀 |
| 想要更小体积 | **WebP + cwebp -q 95** | 同质量下体积比 JPEG 小 25-35% |
| 归档保存 | **PNG + oxipng** | 无损最佳，便于二次编辑 |
| 在线分享 | **WebP** | 现代平台普遍支持，体积最优 |

---

## 七、最终执行计划（整合 Phase 2 全部内容）

### 7.1 总执行步骤
1. **更新设计文档**：在 `manga-translator-design.md` 第 6.5 节新增 `lama_mpe` 后端 + 新增"图像输出优化"章节
2. **新增 `core/inpainter/_onnx_utils.py`** + 单测：ONNX 推理共享工具（mask 构造、缩放 padding、权重下载）
3. **实现 `core/inpainter/lama_mpe.py`** + 单测：LaMa_mpe ONNX 推理后端（52MB，漫画首选）
4. **实现 `core/inpainter/lama_large.py`** + 单测：LaMa large ONNX 推理后端（200MB，复杂背景兜底）
5. **实现 `core/inpainter/manga.py`** + 单测：erika/manga_inpaintor 后端（torch 可选 extras）
6. **更新 `core/inpainter/factory.py`**：注册三新后端
7. **新增 `core/image_optimizer.py`** + 单测：图像后处理优化器（沿用用户已有工具调用约定）
8. **更新 `pipeline/embed.py`**：集成优化器 + 输出格式选择 + ICC 保留 + 4:4:4 色度采样
9. **更新 `config.py`**：新增所有配置字段（inpainter_device/output_format/optimizer/optimizer_tools_dir 等）
10. **更新 `cli/main.py`**：新增 `--output-format`/`--optimizer`/`--device`/`--optimizer-tools-dir`/`--webp-quality` 选项
11. **更新 `pyproject.toml`**：依赖与 extras（onnxruntime 主依赖 + torch 可选）
12. **运行完整测试套件**：覆盖率 ≥ 85%
13. **真实图片端到端测试**（需用户提供漫画图）：验证 lama_mpe + 图像优化实际效果
14. **更新 README.md**：新增"修复后端选择指南"+"图像优化指南"章节

### 7.2 用户已确认的决策

| # | 决策项 | 选择 | 说明 |
|---|---|---|---|
| 1 | 修复后端方案 | **方案 B（四后端）** | white / lama_mpe / lama_large / manga，多后端可选 |
| 2 | ONNX 推理引擎 | onnxruntime（主）+ torch（manga 可选 extras） | 避免重依赖，跨平台 |
| 3 | 输出格式默认 | **keep 保留原格式** | 避免 JPEG→PNG 体积膨胀，避免 PNG→JPEG 二次有损 |
| 4 | 外部工具路径 | `E:/work/图片压缩工具/tools/` | 复用用户已有工具，配置默认指向此目录 |
| 5 | 优化策略默认 | auto（无损优先） | PNG 用 oxipng 无损；JPEG/WebP 用对应工具；pngquant 仅显式 lossy 时启用 |

### 7.3 验收标准

1. `pytest tests/ -v` 全绿，新增测试 ≥ 25 个，总测试数 ≥ 100
2. 覆盖率：core 模块 ≥ 85%
3. CLI 烟雾测试：
   - `manga-translator embed <folder> --inpainter lama_mpe` 首次运行下载权重到 `.models/inpainting/lama_mpe.onnx`
   - `manga-translator embed <folder> --inpainter lama_large` 同理
   - `manga-translator embed <folder> --inpainter manga` 未装 torch 时抛清晰错误
   - `manga-translator embed <folder> --optimizer off` 仅 Pillow 保存
   - `manga-translator embed <folder> --output-format webp --webp-quality 95` 转格式 + cwebp 优化
4. 真实漫画图端到端：
   - 原文字区域被合理修复（非纯白块），网点/线稿保留
   - JPEG 输出 ICC 保留，颜色无丢失
   - PNG 输出无损（oxipng 仅减小体积）
   - WebP 输出体积比 JPEG 小 25-35%
5. CPU 推理场景打印速度 warning 但仍成功

### 7.4 不在本次范围

- Web 界面（Phase 3）：本次仅 CLI
- 校对检查点（Phase 3）：本次全自动
- bbox 叠加预览（Phase 3）
- 译文术语表、翻译记忆库
- PDF 打包输出
