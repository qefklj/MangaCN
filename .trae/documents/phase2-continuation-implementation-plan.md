# Phase 2 续接实施计划

> 状态：待用户审核
> 日期：2026-07-18
> 类型：续接实施计划（基于已批准的 `phase2-remaining-execution-plan.md`）
> 范围：验证步骤 2 成果 + 执行步骤 3-9

---

## 一、背景与当前状态

### 1.1 已批准方案（沿用）
- **方案 B 四后端**：white / lama_mpe / lama_large / manga
- **ONNX Runtime 推理**（LaMa 系列）+ torch 可选 extras（manga 后端）
- **输出格式默认 keep**（保留原格式）
- **外部工具路径**：`E:/work/图片压缩工具/tools/`
- **优化策略默认 auto**（无损优先）

### 1.2 已完成
- ✅ 步骤 1：[factory.py](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/factory.py)（函数注册表 + 懒导入）+ [__init__.py](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/__init__.py)（导出 NAME_LAMA_MPE）+ [test_inpainter.py](file:///e:/work/漫画汉化工具/tests/core/inpainter/test_inpainter.py)（17 测试就绪）
- ✅ 步骤 2 文件创建：[image_optimizer.py](file:///e:/work/漫画汉化工具/manga_translator/core/image_optimizer.py)（259 行）+ [test_image_optimizer.py](file:///e:/work/漫画汉化工具/tests/core/test_image_optimizer.py)（15 测试就绪）
  - OptimizerConfig dataclass + ImageOptimizer 类
  - 5 步工具发现 + 失败容忍 + alpha 预检 + CREATE_NO_WINDOW
  - 四种 mode：off / lossless / lossy / auto

### 1.3 待执行（本次范围）
1. **验证步骤 2 测试通过**
2. 步骤 3：[embed.py](file:///e:/work/漫画汉化工具/manga_translator/pipeline/embed.py) 集成优化器 + 新建 [tests/pipeline/test_embed.py](file:///e:/work/漫画汉化工具/tests/pipeline/test_embed.py)
3. 步骤 4：[config.py](file:///e:/work/漫画汉化工具/manga_translator/config.py) 新增配置字段 + [tests/test_config.py](file:///e:/work/漫画汉化工具/tests/test_config.py) 追加测试
4. 步骤 5：[runner.py](file:///e:/work/漫画汉化工具/manga_translator/pipeline/runner.py) 透传新参数
5. 步骤 6：[cli/main.py](file:///e:/work/漫画汉化工具/manga_translator/cli/main.py) 新增选项 + 新建 [tests/cli/test_main.py](file:///e:/work/漫画汉化工具/tests/cli/test_main.py)
6. 步骤 7：[pyproject.toml](file:///e:/work/漫画汉化工具/pyproject.toml) 新增 onnx/gpu/manga extras
7. 步骤 8：运行完整测试套件 + 覆盖率
8. 步骤 9：[README.md](file:///e:/work/漫画汉化工具/README.md) 更新

### 1.4 Phase 1 探索发现（关键）
- 当前 [embed.py](file:///e:/work/漫画汉化工具/manga_translator/pipeline/embed.py) 第 83 行 `inpainter = inpainter or create_inpainter(inpainter_name)` **不传 models_dir/device** → 新后端构造失败，必须修复
- 当前 [embed.py](file:///e:/work/漫画汉化工具/manga_translator/pipeline/embed.py) 第 160-172 行 `save_image()` **仅 Pillow 保存**，无 ICC、无 4:4:4、无 optimizer 集成
- 当前 [cli/main.py](file:///e:/work/漫画汉化工具/manga_translator/cli/main.py) 第 167-169、227-229 行仍含"回退 white"逻辑（`if inpainter not in available_backends()`），需移除
- 当前 [cli/main.py](file:///e:/work/漫画汉化工具/manga_translator/cli/main.py) `--inpainter` 帮助文本仅含 `{white,lama_large,manga}`，缺 lama_mpe
- 当前 [config.py](file:///e:/work/漫画汉化工具/manga_translator/config.py) 第 31-34 行 `INPAINTER_OPTIONS = (WHITE, LAMA_LARGE, MANGA)` 缺 lama_mpe
- **`tests/cli/` 目录不存在**，需创建 `__init__.py` + `test_main.py`
- **`tests/pipeline/` 目录已存在**（含 `test_utils.py` 与 `__init__.py`），仅需新建 `test_embed.py`
- [test_full_pipeline.py](file:///e:/work/漫画汉化工具/tests/integration/test_full_pipeline.py) 第 86-94 行调用 `run_full_pipeline(..., inpainter_name="white", resume=False)` 不传新参数 → 通过默认值应仍工作

---

## 二、执行步骤

### 步骤 0：验证 image_optimizer 测试
**操作**：运行 `python -m pytest tests/core/test_image_optimizer.py -v`
**预期**：15 测试全绿
**回退**：若失败，按"行为不变"原则修复 image_optimizer.py 或测试

---

### 步骤 1：更新 pipeline/embed.py + 新建 test_embed.py

**文件**：
- 修改 [manga_translator/pipeline/embed.py](file:///e:/work/漫画汉化工具/manga_translator/pipeline/embed.py)
- 新建 [tests/pipeline/test_embed.py](file:///e:/work/漫画汉化工具/tests/pipeline/test_embed.py)

**embed.py 修改要点**：

1. **新增 import**：
   ```python
   from ..core.image_optimizer import ImageOptimizer
   from ..config import _default_models_dir, OUTPUT_FORMAT_KEEP
   ```

2. **`embed()` 签名扩展**（向后兼容，新增参数均有默认值）：
   ```python
   def embed(
       project: Project,
       font_path: str | Path,
       inpainter_name: str = "white",
       inpainter: InpainterBackend | None = None,
       renderer: TextRenderer | None = None,
       jpeg_quality: int = DEFAULT_JPEG_QUALITY,
       progress: ProgressTracker | None = None,
       force: bool = False,
       # 新增 Phase 2 参数
       inpainter_models_dir: Path | None = None,
       inpainter_device: str = "auto",
       optimizer: ImageOptimizer | None = None,
       output_format: str = OUTPUT_FORMAT_KEEP,
   ) -> Project:
   ```

3. **`create_inpainter` 调用统一化**（第 83 行附近）：
   ```python
   if inpainter is None:
       models_dir = inpainter_models_dir or _default_models_dir()
       inpainter = create_inpainter(
           inpainter_name,
           models_dir=models_dir,
           device=inpainter_device,
       )
   ```
   **决策**：white 后端在工厂 `_create_white(**kwargs)` 中吞掉 kwargs，无需 if/else 分支

4. **`_embed_image()` 签名扩展**：
   ```python
   def _embed_image(
       img_path: Path,
       blocks: list,
       inpainter: InpainterBackend,
       renderer: TextRenderer,
       out_dir: Path,
       jpeg_quality: int,
       optimizer: ImageOptimizer | None,
       output_format: str,
   ) -> None:
   ```
   - 在 `Image.open(img_path)` 后读取 `icc_profile = img.info.get('icc_profile')`
   - 传递 `source_ext = img_path.suffix` 给 `save_image`
   - 调用 `save_image(working, out_path, jpeg_quality, optimizer, output_format, source_ext, icc_profile)`

5. **`save_image()` 重构**：
   ```python
   def save_image(
       image: Image.Image,
       out_path: Path,
       jpeg_quality: int,
       optimizer: ImageOptimizer | None = None,
       output_format: str = "keep",
       source_ext: str | None = None,
       icc_profile: bytes | None = None,
   ) -> Path:
       final_path = _resolve_output_path(out_path, output_format, source_ext)
       _save_with_pillow(image, final_path, jpeg_quality, icc_profile)
       if optimizer is not None:
           final_path = optimizer.optimize(final_path)
       return final_path
   ```

6. **新增 `_resolve_output_path()`**：
   - `output_format == "keep"` → 用 out_path 原扩展名（或 source_ext）
   - `output_format in {"png", "jpeg", "webp"}` → 用 `out_path.with_suffix(f".{output_format}")`
   - `"jpeg"` 同时映射 `.jpg`

7. **新增 `_save_with_pillow()`**：按扩展名分发，关键参数：
   - JPEG：`quality=jpeg_quality, subsampling=0, progressive=True, optimize=True, icc_profile=icc_profile`
   - PNG：`optimize=True, icc_profile=icc_profile`
   - WebP：`quality=jpeg_quality, method=6, icc_profile=icc_profile`
   - 默认（未知扩展名）：回退 JPEG

8. **`embed()` 调用 `_embed_image()` 透传新参数**（第 95 行附近）

**test_embed.py 测试用例**（约 8 个）：
1. `test_save_image_jpeg_with_icc`：传入 icc_profile，验证输出 JPEG 含 ICC
2. `test_save_image_png_with_icc`：PNG 保留 ICC
3. `test_save_image_output_format_keep`：保留原扩展名
4. `test_save_image_output_format_jpeg`：PNG → JPEG 转换
5. `test_save_image_output_format_webp`：转 WebP
6. `test_save_image_invokes_optimizer`：mock optimizer.optimize 验证调用
7. `test_save_image_optimizer_none_skips`：optimizer=None 不调用任何工具
8. `test_embed_passes_models_dir_to_inpainter`：mock create_inpainter 验证 kwargs 透传

**验证命令**：`python -m pytest tests/pipeline/test_embed.py -v`

---

### 步骤 2：更新 config.py + 追加 test_config.py 测试

**文件**：
- 修改 [manga_translator/config.py](file:///e:/work/漫画汉化工具/manga_translator/config.py)
- 修改 [tests/test_config.py](file:///e:/work/漫画汉化工具/tests/test_config.py)

**config.py 修改要点**：

1. **新增常量**（在现有 `INPAINTER_*` 后）：
   ```python
   INPAINTER_LAMA_MPE = "lama_mpe"
   INPAINTER_OPTIONS = (INPAINTER_WHITE, INPAINTER_LAMA_MPE, INPAINTER_LAMA_LARGE, INPAINTER_MANGA)

   # 输出格式
   OUTPUT_FORMAT_KEEP = "keep"
   OUTPUT_FORMAT_PNG = "png"
   OUTPUT_FORMAT_JPEG = "jpeg"
   OUTPUT_FORMAT_WEBP = "webp"
   OUTPUT_FORMAT_OPTIONS = (OUTPUT_FORMAT_KEEP, OUTPUT_FORMAT_PNG, OUTPUT_FORMAT_JPEG, OUTPUT_FORMAT_WEBP)

   # 优化器模式
   OPTIMIZER_AUTO = "auto"
   OPTIMIZER_OFF = "off"
   OPTIMIZER_LOSSLESS = "lossless"
   OPTIMIZER_LOSSY = "lossy"
   OPTIMIZER_OPTIONS = (OPTIMIZER_AUTO, OPTIMIZER_OFF, OPTIMIZER_LOSSLESS, OPTIMIZER_LOSSY)
   ```

2. **AppConfig 新增字段**（在 `jpeg_quality` 之后，`models_dir` 之前）：
   ```python
   # Phase 2 嵌字增强
   inpainter_device: str = "auto"              # auto | cuda | cpu
   output_format: str = OUTPUT_FORMAT_KEEP
   optimizer: str = OPTIMIZER_AUTO
   optimizer_tools_dir: str = "E:/work/图片压缩工具/tools"
   webp_quality: int = 95
   png_lossy_quality: str = "90-99"
   ```

3. **不重命名 `jpeg_quality`**（保持向后兼容现有 TOML）
4. **不新增 `inpainting_models_dir`**（复用 `models_dir`，新后端内部追加 `inpainting` 子目录）

**test_config.py 新增测试**：
1. `test_app_config_defaults_phase2`：新字段默认值正确
2. `test_app_config_loads_phase2_fields_from_toml`：TOML 含新字段时正确加载
3. `test_inpainter_options_includes_lama_mpe`：四后端全在
4. `test_output_format_options_complete`
5. `test_optimizer_options_complete`

**验证命令**：`python -m pytest tests/test_config.py -v`

---

### 步骤 3：更新 runner.py 透传新参数

**文件**：修改 [manga_translator/pipeline/runner.py](file:///e:/work/漫画汉化工具/manga_translator/pipeline/runner.py)

**修改要点**：
1. `run_full_pipeline()` 签名新增：
   - `inpainter_device: str = "auto"`
   - `inpainter_models_dir: Path | None = None`
   - `optimizer: ImageOptimizer | None = None`
   - `output_format: str = "keep"`
2. `run_batch()` 同样新增上述参数
3. 第 96-101 行 `embed()` 调用透传新参数：
   ```python
   project = embed(
       project,
       font_path=font_path,
       inpainter_name=inpainter_name,
       progress=progress,
       inpainter_device=inpainter_device,
       inpainter_models_dir=inpainter_models_dir,
       optimizer=optimizer,
       output_format=output_format,
   )
   ```
4. `run_batch` 第 143-155 行 `run_full_pipeline()` 调用透传新参数

**验证**：现有 [test_full_pipeline.py](file:///e:/work/漫画汉化工具/tests/integration/test_full_pipeline.py) 用 `inpainter_name="white"` 不传新参数，通过默认值应仍工作

---

### 步骤 4：更新 cli/main.py + 新建 test_main.py

**文件**：
- 修改 [manga_translator/cli/main.py](file:///e:/work/漫画汉化工具/manga_translator/cli/main.py)
- 新建 [tests/cli/__init__.py](file:///e:/work/漫画汉化工具/tests/cli/__init__.py)
- 新建 [tests/cli/test_main.py](file:///e:/work/漫画汉化工具/tests/cli/test_main.py)

**cli/main.py 修改要点**：

1. **新增 import**：
   ```python
   from ..config import (
       INPAINTER_OPTIONS,
       OPTIMIZER_OPTIONS,
       OUTPUT_FORMAT_OPTIONS,
       OUTPUT_FORMAT_KEEP,
       OPTIMIZER_AUTO,
       ...
   )
   from ..core.image_optimizer import ImageOptimizer, OptimizerConfig
   ```

2. **`embed` 命令新增选项**（在现有 `--inpainter` 之后）：
   - `--device {auto,cuda,cpu}`（默认 auto）
   - `--output-format {keep,png,jpeg,webp}`（默认 keep）
   - `--optimizer {auto,off,lossless,lossy}`（默认 auto）
   - `--optimizer-tools-dir PATH`（默认 None，从 config 读取）
   - `--webp-quality INT`（默认 None，从 config 读取）

3. **`run` 命令同步新增上述选项**

4. **移除回退 white 逻辑**（第 167-169、227-229 行）：
   ```python
   # 删除：
   # if inpainter not in available_backends():
   #     console.print(f"[yellow]警告：后端 '{inpainter}' 尚未实现，回退到 white[/yellow]")
   #     inpainter = INPAINTER_WHITE
   ```

5. **构造 ImageOptimizer**（embed/run 命令内部）：
   ```python
   optimizer_mode = optimizer or cfg.optimizer  # CLI 优先
   optimizer_tools_dir = optimizer_tools_dir or cfg.optimizer_tools_dir
   optimizer_cfg = OptimizerConfig(
       mode=optimizer_mode,
       tools_dir=Path(optimizer_tools_dir),
       jpeg_quality=cfg.jpeg_quality,
       webp_quality=webp_quality or cfg.webp_quality,
       png_lossy_quality=cfg.png_lossy_quality,
   )
   optimizer_instance = ImageOptimizer(optimizer_cfg) if optimizer_mode != "off" else None
   ```

6. **`embed_stage()` 调用透传新参数**

7. **`--inpainter` 帮助文本更新**：含 lama_mpe

**test_main.py 测试用例**（约 6 个）：
1. `test_embed_command_accepts_new_options`：Typer CliRunner 调用 `embed --device cpu --output-format png`
2. `test_run_command_accepts_new_options`
3. `test_embed_invalid_inpainter_still_rejected`：未知后端报错
4. `test_embed_invalid_output_format_rejected`
5. `test_embed_invalid_optimizer_rejected`
6. `test_embed_constructs_optimizer_when_mode_not_off`：mock ImageOptimizer 验证构造

**验证命令**：`python -m pytest tests/cli/test_main.py -v`

---

### 步骤 5：更新 pyproject.toml

**文件**：修改 [pyproject.toml](file:///e:/work/漫画汉化工具/pyproject.toml)

**修改**：
```toml
[project.optional-dependencies]
# 现有 web / dev 保留
onnx = ["onnxruntime>=1.16.0"]              # LaMa 系列修复后端（CPU）
gpu = ["onnxruntime-gpu>=1.16.0"]            # GPU 用户改装此 extras（与 onnx 二选一）
manga = ["torch>=2.0.0"]                     # manga 后端需要
```

**不修改主 dependencies**：保持 onnxruntime/torch 为可选

---

### 步骤 6：运行完整测试套件 + 覆盖率

**操作**：
```bash
# 1. 仅 inpainter 模块
python -m pytest tests/core/inpainter/ -v --cov=manga_translator/core/inpainter --cov-report=term-missing

# 2. 仅 image_optimizer
python -m pytest tests/core/test_image_optimizer.py -v --cov=manga_translator/core/image_optimizer --cov-report=term-missing

# 3. 全部测试
python -m pytest tests/ -v --cov=manga_translator --cov-report=term-missing
```

**预期**：
- inpainter 模块覆盖率 ≥ 85%
- image_optimizer 覆盖率 ≥ 85%
- 总测试数 ≥ 100（现有 75 + 新增 25+）
- 全部绿色
- 现有集成测试 `test_full_pipeline.py` 无回归

---

### 步骤 7：更新 README.md

**文件**：修改 [README.md](file:///e:/work/漫画汉化工具/README.md)

**修改要点**：

1. **功能特性**（第 12 行）：移除"Phase 2 将加入"，改为"支持 4 种修复后端（white/lama_mpe/lama_large/manga）+ 图像输出优化"

2. **安装步骤**（第 25-38 行）：新增三种 extras 安装方式
   ```bash
   # 基础（仅 white 后端）
   pip install -e .

   # LaMa 修复后端（CPU）
   pip install -e ".[onnx]"

   # LaMa 修复后端（GPU）
   pip install -e ".[gpu]"

   # manga 修复后端
   pip install -e ".[manga]"
   ```
   说明 onnxruntime 与 onnxruntime-gpu 二选一

3. **常用选项表**（第 92-103 行）：新增
   - `--device {auto,cuda,cpu}`
   - `--output-format {keep,png,jpeg,webp}`
   - `--optimizer {auto,off,lossless,lossy}`
   - `--optimizer-tools-dir PATH`
   - `--webp-quality INT`
   - 更新 `--inpainter` 选项含 lama_mpe

4. **新增章节"修复后端选择指南"**：
   ```
   | 后端 | 体积 | 速度(GPU/CPU) | 适用场景 | 依赖 |
   |---|---|---|---|---|
   | white | 0 | 瞬时 | 气泡白底文字 | 无 |
   | lama_mpe | 52MB | 1-2s / 5-15s | 漫画文字擦除首选 | onnxruntime |
   | lama_large | 200MB | 1-3s / 10-30s | 复杂背景兜底 | onnxruntime |
   | manga | ~100MB | 1-3s / 10-30s | 漫画线稿/网点还原 | torch |
   ```

5. **新增章节"图像输出优化"**：说明 optimizer 模式 + 工具配置 + ICC 保留 + 4:4:4 色度采样

6. **项目结构**（第 211-216 行）：更新 `inpainter/` 子目录列出实际文件
   ```
   ├── inpainter/
   │   ├── base.py
   │   ├── white.py
   │   ├── _lama_base.py       # LaMa 共享基类
   │   ├── lama_mpe.py         # LaMa_mpe ONNX
   │   ├── lama_large.py       # LaMa large ONNX
   │   ├── manga.py            # manga_inpaintor (torch)
   │   ├── _onnx_utils.py      # ONNX 共享工具
   │   └── factory.py
   ├── image_optimizer.py      # 图像输出优化器
   ```

7. **实施路线图**（第 268-280 行）：将 Phase 2 修复后端部分从"待办"改为"已完成"

8. **配置示例**（第 184-191 行）：新增 Phase 2 字段
   ```toml
   inpainter = "lama_mpe"
   inpainter_device = "auto"
   output_format = "keep"
   optimizer = "auto"
   optimizer_tools_dir = "E:/work/图片压缩工具/tools"
   webp_quality = 95
   ```

---

## 三、决策与假设（沿用 + 本次确认）

| # | 决策项 | 选择 | 说明 |
|---|---|---|---|
| 1 | 修复后端方案 | 方案 B（四后端） | 沿用 |
| 2 | 输出格式默认 | keep | 沿用 |
| 3 | 优化策略默认 | auto（无损优先） | 沿用 |
| 4 | 工厂懒导入 | 函数内 import 子模块 | 已实现 |
| 5 | LaMa 共享基类 | `_OnnxLaMaInpainter` | 已实现 |
| 6 | ICC profile 保留 | embed 阶段从原图读取传给 Pillow | 本次实现 |
| 7 | 4:4:4 色度采样 | JPEG `subsampling=0` | 本次实现 |
| 8 | manga 后端 torch 检查 | `_check_torch_available()` 懒检查 | 已实现 |
| 9 | white 后端 kwargs 吞掉 | 工厂内 `_create_white(**kwargs)` 忽略参数 | 已实现 |
| 10 | optimizer_tools_dir 默认值 | 硬编码 `E:/work/图片压缩工具/tools` | 用户机器路径；其他用户通过 TOML 覆盖 |
| 11 | 不新增 inpainting_models_dir 配置 | 复用 `models_dir` | 新后端内部追加 `inpainting` 子目录 |
| 12 | 不重命名 jpeg_quality | 保留兼容现有 TOML | 新增 webp_quality / png_lossy_quality |
| 13 | CLI 移除回退 white 逻辑 | 所有四后端都可用 | 不再需要"未实现回退" |
| 14 | embed.py 向后兼容 | 新增参数均有默认值 | 现有 test_full_pipeline.py 不需修改 |
| 15 | tests/cli/ 目录 | 本次新建 __init__.py + test_main.py | 目录不存在 |

---

## 四、验收标准

1. **测试**：`python -m pytest tests/ -v` 全绿，新增测试 ≥ 19 个（image_optimizer 15 + embed 8 + config 5 + main 6 - 部分已有），总测试数 ≥ 100，core 模块覆盖率 ≥ 85%
2. **回归**：现有 75 个测试全绿，[test_full_pipeline.py](file:///e:/work/漫画汉化工具/tests/integration/test_full_pipeline.py) 无回归
3. **CLI 烟雾测试**（不依赖真实模型下载）：
   - `manga-translator embed <folder> --inpainter white` 仍正常工作（零依赖）
   - `manga-translator embed <folder> --inpainter lama_mpe --device cpu` 首次运行触发下载提示
   - `manga-translator embed <folder> --optimizer off` 仅 Pillow 保存
   - `manga-translator embed <folder> --output-format webp --webp-quality 95` 转格式
   - 未安装 torch 时 `manga-translator embed <folder> --inpainter manga` 抛清晰 ConfigError
4. **代码质量**：
   - 无未使用的 import
   - 函数单一职责，超过 20 行的函数考虑抽象
   - 中文注释解释"为什么"而非"做什么"
   - 工厂懒导入确保 `from manga_translator.core.inpainter import create_inpainter` 在未装 onnxruntime/torch 时不报错

---

## 五、执行顺序与多 Agent 并行策略

### 5.1 依赖关系图

```
步骤0 验证 image_optimizer 测试（前置门控）
  ↓
步骤1 embed.py + test_embed.py（依赖 image_optimizer）
步骤2 config.py + test_config.py（独立）                ← 可与步骤1并行
步骤5 pyproject.toml（独立）                            ← 可与步骤1并行
步骤7 README.md 更新（独立，仅依赖文件现状）            ← 可与步骤1并行
  ↓
步骤3 runner.py（依赖 embed + config）
  ↓
步骤4 cli/main.py + test_main.py（依赖 config + factory + image_optimizer + runner）
  ↓
步骤6 运行完整测试套件（门控，依赖所有）
```

### 5.2 多 Agent 并行执行波次

主 agent 负责门控与最终汇总，子 agent 负责具体实现。每个子 agent 接收明确的文件清单、修改要点、验收命令，独立完成后返回结果。

#### Wave 0（主 agent 串行）：门控验证
**主 agent 直接执行**：运行 `python -m pytest tests/core/test_image_optimizer.py -v`
- **目的**：确认步骤 2（image_optimizer）15 测试全绿，作为后续步骤的前置条件
- **失败处理**：若失败，主 agent 修复后重试，不进入 Wave 1

#### Wave 1（4 个子 agent 并行）：独立模块改造
启动 4 个 `general_purpose_task` 子 agent **同时**执行：

| Agent | 任务 | 输入文件 | 输出文件 | 验收命令 |
|---|---|---|---|---|
| **Agent A** | embed.py 集成优化器 + ICC + 4:4:4 + 新建 test_embed.py | `manga_translator/pipeline/embed.py`（修改）、`tests/pipeline/test_embed.py`（新建 8 测试） | 修改后两文件 | `python -m pytest tests/pipeline/test_embed.py -v` |
| **Agent B** | config.py 新增 Phase 2 字段 + test_config.py 追加 5 测试 | `manga_translator/config.py`（修改）、`tests/test_config.py`（修改） | 修改后两文件 | `python -m pytest tests/test_config.py -v` |
| **Agent C** | pyproject.toml 新增 onnx/gpu/manga extras | `pyproject.toml`（修改） | 修改后文件 | `python -c "import tomllib; tomllib.loads(open('pyproject.toml','rb').read().decode())"` |
| **Agent D** | README.md 全面更新（功能/安装/选项/后端指南/优化章节/路线图/项目结构） | `README.md`（修改） | 修改后文件 | 主 agent 人工 review |

**并行理由**：四任务文件无交集，无写冲突
- Agent A 改 `embed.py` + 新建 `test_embed.py`
- Agent B 改 `config.py` + `test_config.py`
- Agent C 改 `pyproject.toml`
- Agent D 改 `README.md`

#### Wave 2（1 个子 agent，依赖 Wave 1 Agent A + B）：runner.py 透传
**Agent E**：修改 `manga_translator/pipeline/runner.py`
- **依赖**：Wave 1 Agent A（embed 新签名）+ Agent B（config 新字段）必须先完成
- **任务**：`run_full_pipeline()` 与 `run_batch()` 签名新增 `inpainter_device` / `inpainter_models_dir` / `optimizer` / `output_format` 参数，并透传给 `embed()`
- **验收**：`python -m pytest tests/integration/test_full_pipeline.py -v`（无回归）

#### Wave 3（1 个子 agent，依赖 Wave 1 + Wave 2）：cli/main.py 改造
**Agent F**：修改 `manga_translator/cli/main.py` + 新建 `tests/cli/__init__.py` + `tests/cli/test_main.py`
- **依赖**：Wave 1 Agent B（config 常量）+ Wave 2 Agent E（runner 新签名）必须先完成
- **任务**：
  1. 新增 `--device` / `--output-format` / `--optimizer` / `--optimizer-tools-dir` / `--webp-quality` 选项
  2. 移除"回退 white"逻辑
  3. 构造 `ImageOptimizer` 实例并透传
  4. 新建 6 个 CLI 测试
- **验收**：`python -m pytest tests/cli/test_main.py -v`

#### Wave 4（主 agent 串行）：完整测试 + 覆盖率
**主 agent 直接执行**：
```bash
python -m pytest tests/ -v --cov=manga_translator --cov-report=term-missing
```
- **验收**：全绿，总测试数 ≥ 100，core 覆盖率 ≥ 85%
- **失败处理**：主 agent 定位失败用例，按需启动修复子 agent

### 5.3 子 Agent 任务模板

每个子 agent 任务描述必须包含：
1. **角色**：明确告知是实现而非研究
2. **输入文件清单**：明确绝对路径
3. **修改要点**：从本计划对应章节复制
4. **约束**：保持向后兼容；不修改未列出文件；中文注释解释"为什么"；函数超过 20 行考虑抽象
5. **验收命令**：明确给出 pytest 命令
6. **返回内容**：修改文件列表 + 测试通过数 + 任何设计决策偏离

### 5.4 并行风险与缓解

| 风险 | 缓解 |
|---|---|
| Wave 1 多 agent 同时改 tests/ 目录下不同文件 → 无冲突 | 各 agent 操作文件无交集 |
| Wave 2 Agent E 启动时 Wave 1 未完成 | 主 agent 等待 Wave 1 全部返回后再启动 Wave 2 |
| 子 agent 偏离设计决策 | 任务描述中明确"严格遵循计划，不引入新功能"；返回时报告任何偏离 |
| 子 agent 间不可见对方修改 | 主 agent 在 Wave 切换时刷新上下文（重新读取关键文件） |
| 完整测试时跨模块失败 | 主 agent 在 Wave 4 统一排查，定位责任模块后启动定向修复 |

---

## 六、风险与缓解

| 风险 | 缓解 |
|---|---|
| embed.py 调用 create_inpainter 不传 kwargs 导致新后端构造失败 | 工厂内 _create_white 吞 kwargs；embed.py 统一传 models_dir+device |
| 集成测试 test_full_pipeline.py 用 inpainter_name="white" 无 kwargs | white 工厂吞 kwargs，应仍工作；步骤 6 验证 |
| optimizer_tools_dir 硬编码路径在其他机器不存在 | 5 步工具发现 + TOML 覆盖；缺失时各 _optimize_* 返回原路径不抛错 |
| onnxruntime/torch 未装时 import 工厂报错 | 懒导入（函数内 import）确保仅在选择该后端时才 import |
| CLI 新增选项后 typer 选项顺序变化导致现有 --help 输出变更 | 步骤 4 验证 --help 输出，新选项追加在末尾 |
| 4:4:4 色度采样导致 JPEG 体积增大 | 用户偏好质量优先；optimizer 可在 auto 模式下用 jpegoptim 二次压缩 |
| 现有 test_config.py 测试用 `AppConfig()` 默认构造 | 新增字段均有默认值，现有测试不需修改 |
| tests/cli/ 目录不存在 | 步骤 4 先创建 __init__.py |

---

## 七、不在本次范围

- 真实图片端到端测试（需用户提供漫画图，列为后续单独任务）
- Web 界面（Phase 3）
- 校对检查点（Phase 3）
- bbox 叠加预览（Phase 3）
- feather 边界融合（后期优化）
- 翻译术语表、翻译记忆库
- PDF 打包输出

---

## 八、执行模式说明

本计划经用户审核通过后，将立即按上述顺序执行，不再进行二次确认。执行过程中：
- 每完成一个步骤运行对应测试验证
- 出现预期外的设计决策点时，记录在计划文件末尾的"执行日志"并继续
- 全部完成后返回最终总结报告
