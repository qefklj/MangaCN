# Phase 2 剩余任务执行计划

> 状态：待用户审核
> 日期：2026-07-18
> 类型：续接执行计划（覆盖步骤 4-11，前置任务 1-3 已完成）
> 前置文档：`phase2-continuation-execution-plan.md`（步骤 0-3 已完成）

---

## 一、背景与当前状态

### 1.1 已批准方案（沿用）
- **方案 B 四后端**：white / lama_mpe / lama_large / manga
- **ONNX Runtime 推理**（LaMa 系列）+ torch 可选 extras（manga 后端）
- **输出格式默认 keep**（保留原格式）
- **外部工具路径**：`E:/work/图片压缩工具/tools/`
- **优化策略默认 auto**（无损优先；PNG 用 oxipng，JPEG 用 jpegoptim，WebP 用 cwebp；pngquant 仅显式 lossy 时启用）

### 1.2 已完成（步骤 0-3）
- ✅ 步骤 0：`_onnx_utils.py` + 22 测试全绿
- ✅ 步骤 1：[lama_mpe.py](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/lama_mpe.py) + 12 测试全绿
- ✅ 步骤 2：[lama_large.py](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/lama_large.py) + 6 测试全绿
- ✅ 步骤 3：[manga.py](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/manga.py) + 15 测试全绿
- ✅ 共享基类 [_lama_base.py](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/_lama_base.py)（LaMa 系列避免代码重复）

### 1.3 当前阻塞点（步骤 4 起点）
当前 [factory.py](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/factory.py) 仍使用类注册表 + Phase 1 "尚未实现" 错误分支，与新后端不兼容：
```python
_BACKENDS: dict[str, type[InpainterBackend]] = {NAME_WHITE: WhiteFillInpainter}
# create_inpainter(NAME_LAMA_LARGE) → ConfigError("尚未实现")
```
且 [test_inpainter.py](file:///e:/work/漫画汉化工具/tests/core/inpainter/test_inpainter.py) 中 `test_create_inpainter_unimplemented` / `test_available_backends_phase1` / `test_is_supported` 断言 lama_large/manga 不可用，注册后必须更新。

### 1.4 当前 embed.py 限制
[embed.py](file:///e:/work/漫画汉化工具/manga_translator/pipeline/embed.py) 第 83 行 `inpainter = inpainter or create_inpainter(inpainter_name)` 不传 `models_dir` / `device`，导致新后端无法构造（它们的 `__init__` 需要 `models_dir`）。`save_image()` 仅用 Pillow，无外部优化器、无 ICC 保留、无 4:4:4 采样。

---

## 二、Phase 1 探索结论

### 2.1 关键文件状态（已读取确认）
| 文件 | 当前状态 | 待修改 |
|---|---|---|
| [factory.py](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/factory.py) | 类注册表，仅 white，含 "尚未实现" 分支 | 改为函数注册表 + 懒导入 |
| [__init__.py](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/__init__.py) | 导出 NAME_WHITE/LAMA_LARGE/MANGA | 新增 NAME_LAMA_MPE 导出 |
| [config.py](file:///e:/work/漫画汉化工具/manga_translator/config.py) | INPAINTER_OPTIONS 三项；AppConfig 有 jpeg_quality/models_dir 但无 device/output_format/optimizer | 新增常量与字段 |
| [embed.py](file:///e:/work/漫画汉化工具/manga_translator/pipeline/embed.py) | save_image 仅 Pillow；embed 不传 models_dir | 集成优化器 + ICC + 4:4:4 + 传 models_dir/device |
| [runner.py](file:///e:/work/漫画汉化工具/manga_translator/pipeline/runner.py) | run_full_pipeline/run_batch 不接受 device/optimizer 等参数 | 透传新参数 |
| [cli/main.py](file:///e:/work/漫画汉化工具/manga_translator/cli/main.py) | embed/run 含 --inpainter 但无新选项；含 "回退 white" 逻辑 | 新增 --device/--output-format/--optimizer 等；移除回退逻辑 |
| [pyproject.toml](file:///e:/work/漫画汉化工具/pyproject.toml) | 无 onnxruntime/torch extras | 新增 onnx/gpu/manga extras |
| [test_inpainter.py](file:///e:/work/漫画汉化工具/tests/core/inpainter/test_inpainter.py) | 断言 lama_large/manga "尚未实现" | 反转为正向断言 + 新增懒导入测试 |
| [test_full_pipeline.py](file:///e:/work/漫画汉化工具/tests/integration/test_full_pipeline.py) | 用 `inpainter_name="white"` 无其他参数 | 应仍可工作（white 不需要 models_dir） |

### 2.2 用户已有压缩工具参考（E:/work/图片压缩工具/modules/compressor.py）
- `_run_subprocess(cmd, tool_name, timeout=120)`：Windows 用 `subprocess.CREATE_NO_WINDOW`，超时/OSError 返回 None
- jpegoptim：`--max=N --strip-com --strip-exif --all-progressive --stdout src`（输出到 stdout 后写文件）
- pngquant：`--force --quality=MIN-MAX --output=dst src --skip-if-larger`
- oxipng：`-o4 --strip safe --alpha dst`
- cwebp：`-q N -mt -m 6 src -o dst`
- 关键设计：alpha 通道预检 → Pillow 回退；ICC profile 保留；`subsampling=0` 4:4:4；压后更大则保留原文件

### 2.3 测试基础设施
- `tests/conftest.py`：含 `available_font_path` / `tmp_leaf_folder` / `sample_project` 等 fixture
- 现有测试无 `test_embed.py`（embed.py 仅通过集成测试间接覆盖）
- mock 策略：ONNX 调用通过 `create_onnx_session` 单点 mock；torch 通过 `patch.dict(sys.modules, {"torch": fake_torch})` mock 整个模块

---

## 三、执行步骤（步骤 4-11）

### 步骤 1：更新 factory.py 注册三新后端 + __init__.py 导出

**文件**：
- 修改 [manga_translator/core/inpainter/factory.py](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/factory.py)
- 修改 [manga_translator/core/inpainter/__init__.py](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/__init__.py)
- 修改 [tests/core/inpainter/test_inpainter.py](file:///e:/work/漫画汉化工具/tests/core/inpainter/test_inpainter.py)

**factory.py 修改要点**：
1. 新增常量 `NAME_LAMA_MPE = "lama_mpe"`
2. `_BACKENDS` 类型从 `dict[str, type]` 改为 `dict[str, Callable[..., InpainterBackend]]`
3. 新增三个懒导入工厂函数（**关键：函数内 import 子模块**，避免未安装 onnxruntime/torch 的用户 import 工厂时报错）：
   ```python
   def _create_white(**kwargs):
       # WhiteFillInpainter 无构造参数，吞掉 kwargs 兼容统一调用
       return WhiteFillInpainter()

   def _create_lama_mpe(**kwargs):
       from .lama_mpe import LaMaMpeInpainter
       return LaMaMpeInpainter(**kwargs)

   def _create_lama_large(**kwargs):
       from .lama_large import LaLaLargeInpainter  # 注意：当前文件类名拼写需修正
       return LaLaLargeInpainter(**kwargs)

   def _create_manga(**kwargs):
       from .manga import MangaInpainter
       return MangaInpainter(**kwargs)
   ```
4. 更新 `create_inpainter`：移除 "尚未实现" 分支，统一调用 `_BACKENDS[name](**kwargs)`
5. 名称校验改为 `if name not in _BACKENDS`

**重要修复**：当前 [lama_large.py](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/lama_large.py) 第 13 行类名误写为 `LaLaLargeInpainter`（双 La），需修正为 `LaMaLargeInpainter`，与文件名/文档/测试一致。

**__init__.py 修改**：
- 新增 `NAME_LAMA_MPE` 导出
- 更新 docstring 反映 Phase 2 四后端就绪

**test_inpainter.py 修改**：
- 删除 `test_create_inpainter_unimplemented`（已不抛错）
- 删除 `test_available_backends_phase1` / `test_is_supported` 中的 "not in" 断言，改为正向断言四后端全部可用
- 新增 `test_create_inpainter_lazy_imports_each_backend`：验证 import factory 时未触发 lama_mpe/lama_large/manga 子模块加载（用 `sys.modules` 检查）
- 新增 `test_create_inpainter_passes_kwargs_to_new_backends`：mock LaMaMpeInpainter 构造函数，验证 `create_inpainter("lama_mpe", models_dir=..., device="cpu")` 正确透传 kwargs
- 新增 `test_create_inpainter_white_ignores_kwargs`：white 后端吞掉多余 kwargs 不报错

**验证命令**：`pytest tests/core/inpainter/test_inpainter.py -v`

---

### 步骤 2：新增 image_optimizer.py + 测试

**文件**：
- 新增 [manga_translator/core/image_optimizer.py](file:///e:/work/漫画汉化工具/manga_translator/core/image_optimizer.py)
- 新增 [tests/core/test_image_optimizer.py](file:///e:/work/漫画汉化工具/tests/core/test_image_optimizer.py)

**类设计**（沿用用户已有 compressor.py 命令参数，但适配本项目）：

```python
@dataclass
class OptimizerConfig:
    mode: str = "auto"  # auto | off | lossless | lossy
    tools_dir: Path = Path("E:/work/图片压缩工具/tools")
    custom_paths: dict[str, str] = field(default_factory=dict)
    jpeg_quality: int = 95
    webp_quality: int = 95
    png_lossy_quality: str = "90-99"

class ImageOptimizer:
    def __init__(self, config: OptimizerConfig): ...
    def optimize(self, path: Path) -> Path: ...
    def available_tools(self) -> dict[str, str | None]: ...
    def _discover_tool(self, name: str) -> str | None: ...
    def _run_subprocess(self, cmd: list[str], timeout: int = 120): ...
    def _optimize_jpeg(self, path: Path) -> Path: ...
    def _optimize_png(self, path: Path) -> Path: ...
    def _optimize_png_lossy(self, path: Path) -> Path: ...
    def _optimize_webp(self, path: Path) -> Path: ...
```

**关键设计**：
1. **5 步工具发现顺序**：custom_paths → shutil.which → tools_dir/{name}.exe → tools_dir/{name} → cwd/tools/{name}.exe → cwd/tools/{name}
2. **mode 语义**：
   - `off`：直接返回原路径，不调用任何工具
   - `lossless`：PNG 仅 oxipng；JPEG/WebP 跳过（jpegoptim/cwebp 都是有损）
   - `lossy`：PNG 用 pngquant+oxipng；JPEG 用 jpegoptim；WebP 用 cwebp
   - `auto`（默认）：等价于 lossless + 仅当原文件 ≥ Pillow 直出时启用 JPEG/WebP 优化；行为上 = PNG lossless + JPEG/WebP lossy
3. **失败容忍**：任何工具失败/超时返回 None，optimize() 返回原路径不抛异常
4. **alpha 预检**：JPEG 优化前检查图片模式，RGBA/LA/P 模式跳过 jpegoptim（沿用 compressor.py）
5. **Windows 隐藏窗口**：`subprocess.CREATE_NO_WINDOW`（仅 win32）
6. **不修改原图非优化区域**：所有工具都直接操作完整文件，无 bbox 概念

**测试用例**（12 个）：
1. `test_optimizer_off_mode_returns_original`：mode="off" 直接返回
2. `test_optimizer_unknown_ext_returns_original`：未知扩展名不处理
3. `test_discover_tool_finds_in_tools_dir`：mock 文件存在
4. `test_discover_tool_returns_none_when_missing`：所有候选路径都不存在
5. `test_discover_tool_uses_custom_path_first`：custom_paths 优先
6. `test_discover_tool_uses_shutil_which`：mock shutil.which 返回路径
7. `test_discover_tool_caches_result`：第二次调用不重复探测
8. `test_optimize_jpeg_invokes_jpegoptim`：mock subprocess.run，验证命令构造
9. `test_optimize_jpeg_skips_rgba`：RGBA 模式跳过 jpegoptim
10. `test_optimize_png_lossless_uses_oxipng_only`：mode=lossless + PNG → 仅 oxipng
11. `test_optimize_png_lossy_uses_pngquant_then_oxipng`：mode=lossy + PNG → 两步
12. `test_optimize_failure_returns_original`：subprocess 返回非零/超时 → 返回原路径不抛异常

**验证命令**：`pytest tests/core/test_image_optimizer.py -v`

---

### 步骤 3：更新 pipeline/embed.py 集成优化器

**文件**：修改 [manga_translator/pipeline/embed.py](file:///e:/work/漫画汉化工具/manga_translator/pipeline/embed.py)

**修改要点**：
1. **`save_image()` 重构**：接受 `optimizer` / `output_format` / `icc_profile` 参数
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
       # 1. 根据 output_format 决定最终扩展名
       final_path = _resolve_output_path(out_path, output_format, source_ext)
       # 2. Pillow 保存（含 ICC + 4:4:4 + progressive）
       _save_with_pillow(image, final_path, jpeg_quality, icc_profile)
       # 3. 若有 optimizer，调用优化
       if optimizer is not None:
           final_path = optimizer.optimize(final_path)
       return final_path
   ```

2. **`_save_with_pillow()` 新增**：JPEG 用 `subsampling=0` + `progressive=True` + `optimize=True` + ICC；PNG/WebP 同样保留 ICC

3. **`_embed_image()` 修改**：
   - 从原图读取 `icc_profile = img.info.get('icc_profile')`
   - 传递 `optimizer` / `output_format` / `icc_profile` / `source_ext` 给 `save_image`
   - 签名新增 `optimizer` / `output_format` 参数

4. **`embed()` 函数签名扩展**：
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
       # 新增 ↓
       inpainter_models_dir: Path | None = None,
       inpainter_device: str = "auto",
       optimizer: ImageOptimizer | None = None,
       output_format: str = "keep",
   ) -> Project:
   ```

5. **`create_inpainter` 调用修改**：当 `inpainter is None` 时
   ```python
   if inpainter is None:
       kwargs = {}
       if inpainter_name != NAME_WHITE:
           # 新后端需要 models_dir + device
           from ..config import _default_models_dir  # 或通过参数传入
           kwargs["models_dir"] = inpainter_models_dir or _default_models_dir()
           kwargs["device"] = inpainter_device
       inpainter = create_inpainter(inpainter_name, **kwargs)
   ```
   **决策**：white 后端在工厂中通过 `**kwargs` 吞掉参数，但更稳妥是在 embed.py 中按 name 判断是否传 kwargs（避免 WhiteFillInpainter 收到意外参数）。本计划采用"工厂内 _create_white 吞 kwargs"方案，保持 embed.py 调用统一。

**新增测试**：[tests/pipeline/test_embed.py](file:///e:/work/漫画汉化工具/tests/pipeline/test_embed.py)（新增，约 8 测试）
1. `test_save_image_jpeg_with_icc`：ICC profile 正确保留
2. `test_save_image_png_with_icc`
3. `test_save_image_output_format_keep`：保留原扩展名
4. `test_save_image_output_format_jpeg`：PNG → JPEG 转换
5. `test_save_image_output_format_webp`
6. `test_save_image_invokes_optimizer`：mock optimizer.optimize 验证调用
7. `test_save_image_optimizer_none_skips`：optimizer=None 不调用任何工具
8. `test_embed_passes_models_dir_to_inpainter`：mock create_inpainter 验证 kwargs 透传

**验证命令**：`pytest tests/pipeline/test_embed.py -v`

---

### 步骤 4：更新 config.py 新增配置字段

**文件**：修改 [manga_translator/config.py](file:///e:/work/漫画汉化工具/manga_translator/config.py)

**修改**：
```python
# 新增后端常量
INPAINTER_LAMA_MPE = "lama_mpe"
INPAINTER_OPTIONS = (INPAINTER_WHITE, INPAINTER_LAMA_MPE, INPAINTER_LAMA_LARGE, INPAINTER_MANGA)

# 输出格式选项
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

@dataclass
class AppConfig:
    # ... 现有字段保留 ...
    # 新增 Phase 2 字段
    inpainter_device: str = "auto"              # auto | cuda | cpu
    output_format: str = OUTPUT_FORMAT_KEEP
    optimizer: str = OPTIMIZER_AUTO
    optimizer_tools_dir: str = "E:/work/图片压缩工具/tools"
    webp_quality: int = 95
    png_lossy_quality: str = "90-99"
```

**注意**：
- 不重命名 `jpeg_quality`（避免破坏现有 TOML 配置文件）
- 不新增 `inpainting_models_dir`（直接复用现有 `models_dir`，新后端在工厂中接受 `models_dir` 参数，内部追加 `inpainting` 子目录）
- `optimizer_tools_dir` 默认值硬编码为用户机器路径，但可通过 TOML 覆盖

**新增/更新测试**：[tests/test_config.py](file:///e:/work/漫画汉化工具/tests/test_config.py) 追加
1. `test_app_config_defaults_phase2`：新字段默认值正确
2. `test_app_config_loads_phase2_fields_from_toml`：TOML 中含新字段时正确加载
3. `test_inpainter_options_includes_lama_mpe`
4. `test_output_format_options_complete`
5. `test_optimizer_options_complete`

**验证命令**：`pytest tests/test_config.py -v`

---

### 步骤 5：更新 runner.py 透传新参数

**文件**：修改 [manga_translator/pipeline/runner.py](file:///e:/work/漫画汉化工具/manga_translator/pipeline/runner.py)

**修改要点**：
1. `run_full_pipeline()` 签名新增：
   - `inpainter_device: str = "auto"`
   - `inpainter_models_dir: Path | None = None`
   - `optimizer: ImageOptimizer | None = None`
   - `output_format: str = "keep"`
2. `run_batch()` 同样新增上述参数，并透传给 `run_full_pipeline`
3. 阶段3 调用 `embed()` 时透传所有新参数

**验证**：现有 [test_full_pipeline.py](file:///e:/work/漫画汉化工具/tests/integration/test_full_pipeline.py) 调用 `run_full_pipeline(...)` 不传新参数，应通过默认值正常工作。

---

### 步骤 6：更新 cli/main.py 新增选项

**文件**：修改 [manga_translator/cli/main.py](file:///e:/work/漫画汉化工具/manga_translator/cli/main.py)

**修改要点**：
1. `embed` 命令新增选项：
   - `--device {auto,cuda,cpu}`（透传给 inpainter，默认 auto）
   - `--output-format {keep,png,jpeg,webp}`（默认 keep）
   - `--optimizer {auto,off,lossless,lossy}`（默认 auto）
   - `--optimizer-tools-dir PATH`（默认从 config 读取）
   - `--webp-quality INT`（默认 95）
2. `run` 命令同步新增上述选项
3. **移除回退逻辑**：删除 `if inpainter not in available_backends(): ... 回退 white`（现在所有四后端都可用）
4. 在 `embed`/`run` 命令内部：
   - 用 `load_config()` 读取默认值，CLI 选项覆盖
   - 构造 `OptimizerConfig` + `ImageOptimizer` 实例（仅当 mode != "off"）
   - 调用 `embed_stage(... optimizer=..., output_format=..., inpainter_device=...)`

5. **INPAINTER_OPTIONS 校验**：CLI 校验改为 `if inpainter not in INPAINTER_OPTIONS`（含 lama_mpe）

**新增测试**：[tests/cli/test_main.py](file:///e:/work/漫画汉化工具/tests/cli/test_main.py)（新增，约 6 测试）
1. `test_embed_command_accepts_new_options`：Typer CliRunner 调用 `embed --device cpu --output-format png`
2. `test_run_command_accepts_new_options`
3. `test_embed_invalid_inpainter_still_rejected`
4. `test_embed_invalid_output_format_rejected`
5. `test_embed_invalid_optimizer_rejected`
6. `test_embed_constructs_optimizer_when_mode_not_off`

**验证命令**：`pytest tests/cli/test_main.py -v`

---

### 步骤 7：更新 pyproject.toml 依赖与 extras

**文件**：修改 [pyproject.toml](file:///e:/work/漫画汉化工具/pyproject.toml)

**修改**：
```toml
[project.optional-dependencies]
# 现有 web / dev 保留
onnx = ["onnxruntime>=1.16.0"]              # LaMa 系列修复后端（CPU）
gpu = ["onnxruntime-gpu>=1.16.0"]            # GPU 用户改装此 extras（与 onnx 二选一）
manga = ["torch>=2.0.0"]                     # manga 后端需要
```

**不修改主 dependencies**：保持 onnxruntime/torch 为可选，让用户按需安装。`pick_onnx_providers` / `_check_torch_available` 在运行时抛清晰错误提示安装命令。

**验证**：手动 `pip install -e ".[onnx]"` 与 `pip install -e ".[manga]"` 不报错（不强制执行，文档说明即可）。

---

### 步骤 8：运行完整测试套件 + 覆盖率

**操作**：
```bash
# 1. 仅 inpainter 模块
pytest tests/core/inpainter/ -v --cov=manga_translator/core/inpainter --cov-report=term-missing

# 2. 仅 image_optimizer
pytest tests/core/test_image_optimizer.py -v --cov=manga_translator/core/image_optimizer --cov-report=term-missing

# 3. 全部测试
pytest tests/ -v --cov=manga_translator --cov-report=term-missing
```

**预期**：
- inpainter 模块覆盖率 ≥ 85%
- image_optimizer 覆盖率 ≥ 85%
- 总测试数 ≥ 100（现有 75 + 新增 25+）
- 全部绿色
- 现有集成测试 `test_full_pipeline.py` 无回归

**失败处理**：若覆盖率不达标，针对未覆盖行补充测试；若现有测试失败，按"行为不变"原则修复。

---

### 步骤 9：更新 README.md

**文件**：修改 [README.md](file:///e:/work/漫画汉化工具/README.md)

**修改要点**：
1. **功能特性**：移除 "Phase 2 将加入 LaMa 与漫画专用修复后端"，改为 "支持 4 种修复后端"
2. **安装步骤**：新增三种安装方式（基础 / GPU / manga），说明 onnxruntime 与 onnxruntime-gpu 二选一
3. **常用选项表**：新增 `--device` / `--output-format` / `--optimizer` / `--optimizer-tools-dir` / `--webp-quality`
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
6. **项目结构**：更新 `inpainter/` 子目录列出实际文件
7. **实施路线图**：将 Phase 2 修复后端部分从"待办"改为"已完成"

---

## 四、决策与假设（沿用 + 本次新增）

| # | 决策项 | 选择 | 说明 |
|---|---|---|---|
| 1 | 修复后端方案 | 方案 B（四后端） | 沿用 |
| 2 | 输出格式默认 | keep | 沿用 |
| 3 | 优化策略默认 | auto（无损优先） | 沿用 |
| 4 | 工厂懒导入 | 函数内 import 子模块 | 沿用 |
| 5 | LaMa 共享基类 | `_OnnxLaMaInpainter` | 已实现 |
| 6 | ICC profile 保留 | embed 阶段从原图读取传给 Pillow | 沿用 |
| 7 | 4:4:4 色度采样 | JPEG `subsampling=0` | 沿用 |
| 8 | manga 后端 torch 检查 | `_check_torch_available()` 懒检查 | 已实现 |
| 9 | **white 后端 kwargs 吞掉** | 工厂内 `_create_white(**kwargs)` 忽略参数 | 保证 embed.py 统一调用 `create_inpainter(name, models_dir=..., device=...)` 不需 if/else |
| 10 | **optimizer_tools_dir 默认值** | 硬编码 `E:/work/图片压缩工具/tools` | 用户机器路径；其他用户通过 TOML 覆盖 |
| 11 | **不新增 inpainting_models_dir 配置** | 复用 `models_dir` | 新后端在工厂中接受 models_dir 参数，内部追加 `inpainting` 子目录 |
| 12 | **不重命名 jpeg_quality** | 保留兼容现有 TOML | 新增 webp_quality / png_lossy_quality 而非重构 |
| 13 | **修正 LaLaLargeInpainter 拼写** | 改为 LaMaLargeInpainter | 当前 [lama_large.py](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/lama_large.py) 第 13 行类名误写双 La |
| 14 | **CLI 移除回退 white 逻辑** | 所有四后端都可用 | 不再需要"未实现回退" |

---

## 五、验收标准

1. **测试**：`pytest tests/ -v` 全绿，新增测试 ≥ 25 个，总测试数 ≥ 100，core 模块覆盖率 ≥ 85%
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

## 六、执行顺序与依赖图

```
步骤1 factory.py + __init__.py + test_inpainter.py  ← 当前起点
  ↓
步骤2 image_optimizer.py + test_image_optimizer.py（独立，可与步骤1部分并行）
  ↓
步骤3 embed.py + test_embed.py（依赖 image_optimizer）
步骤4 config.py + test_config.py（独立，可并行）
步骤5 runner.py（依赖 embed + config）
  ↓
步骤6 cli/main.py + test_main.py（依赖 config + factory + image_optimizer）
步骤7 pyproject.toml（独立）
  ↓
步骤8 运行完整测试套件
  ↓
步骤9 README.md 更新
```

**并行机会**：步骤 2/3/4/5 可与步骤 1 部分并行（image_optimizer 独立于 inpainter）。

---

## 七、风险与缓解

| 风险 | 缓解 |
|---|---|
| 工厂切换为函数注册表后现有 test_inpainter.py 断言失败 | 步骤 1 同步更新测试，反转为正向断言 |
| embed.py 调用 create_inpainter 不传 kwargs 导致新后端构造失败 | 工厂内 _create_white 吞 kwargs；embed.py 统一传 models_dir+device |
| 集成测试 test_full_pipeline.py 用 inpainter_name="white" 无 kwargs | white 工厂吞 kwargs，应仍工作；步骤 8 验证 |
| optimizer_tools_dir 硬编码路径在其他机器不存在 | 5 步工具发现 + TOML 覆盖；缺失时各 _optimize_* 返回原路径不抛错 |
| LaLaLargeInpainter 拼写错误导致测试断言失败 | 步骤 1 修正为 LaMaLargeInpainter，同步检查 test_lama_large.py 是否引用类名 |
| onnxruntime/torch 未装时 import 工厂报错 | 懒导入（函数内 import）确保仅在选择该后端时才 import |
| CLI 新增选项后 typer 选项顺序变化导致现有 --help 输出变更 | 步骤 6 验证 --help 输出，新选项追加在末尾 |
| 4:4:4 色度采样导致 JPEG 体积增大 | 用户偏好质量优先；optimizer 可在 auto 模式下用 jpegoptim 二次压缩 |

---

## 八、不在本次范围

- 真实图片端到端测试（需用户提供漫画图，列为后续单独任务）
- Web 界面（Phase 3）
- 校对检查点（Phase 3）
- bbox 叠加预览（Phase 3）
- feather 边界融合（后期优化）
- 翻译术语表、翻译记忆库
- PDF 打包输出

---

## 九、执行模式说明

本计划经用户审核通过后，将立即按上述顺序执行，不再进行二次确认。执行过程中：
- 每完成一个步骤运行对应测试验证
- 出现预期外的设计决策点时，记录在计划文件末尾的"执行日志"并继续
- 全部完成后返回最终总结报告
