# Phase 2 续接执行计划

> 状态：待用户审核执行
> 日期：2026-07-18
> 类型：续接执行计划（基于已批准的 `lama-inpainting-research-and-phase2-plan.md`）
> 触发：会话重启后 Plan Mode 续接，任务 2 刚完成待验证，需继续执行任务 3-14

---

## 一、背景与当前状态

### 1.1 已批准的总体方案
- **方案 B（四后端）**：white / lama_mpe / lama_large / manga
- **ONNX Runtime 推理**（LaMa 系列）+ torch 可选 extras（manga 后端）
- **输出格式默认 keep**（保留原格式）
- **外部工具路径**：`E:/work/图片压缩工具/tools/`
- **优化策略默认 auto**（无损优先，PNG 用 oxipng，JPEG/WebP 用对应工具，pngquant 仅显式 lossy 时启用）

### 1.2 已完成（任务 1-2）
- ✅ 任务 1：更新设计文档 `manga-translator-design.md`（6.5 节新增 lama_mpe + 6.8 节图像输出优化）
- ✅ 任务 2：创建 [`manga_translator/core/inpainter/_onnx_utils.py`](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/_onnx_utils.py) + 18 个测试
  - 7 个函数 + 1 个 dataclass：`pick_onnx_providers` / `download_weight` / `resize_with_pad` / `restore_from_pad` / `build_mask` / `composite_inpaint` / `create_onnx_session` + `PadInfo`
  - 测试文件：[`tests/core/inpainter/test_onnx_utils.py`](file:///e:/work/漫画汉化工具/tests/core/inpainter/test_onnx_utils.py)
  - **尚未运行测试验证**

### 1.3 待执行（任务 3-14）
按依赖顺序：
1. 验证任务 2 测试通过
2. 实现 `lama_mpe.py` + 测试
3. 实现 `lama_large.py` + 测试
4. 实现 `manga.py` + 测试
5. 更新 `factory.py` 注册三新后端
6. 新增 `image_optimizer.py` + 测试
7. 更新 `pipeline/embed.py` 集成优化器
8. 更新 `config.py` 新增配置字段
9. 更新 `cli/main.py` 新增选项
10. 更新 `pyproject.toml` 依赖与 extras
11. 运行完整测试套件
12. 更新 `README.md`

---

## 二、关键文件探索结论（Phase 1）

### 2.1 现有代码结构
- [`manga_translator/core/inpainter/base.py`](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/base.py)：`InpainterBackend` Protocol（含 `name` 属性 + `fill(image, bbox)` 方法）+ `clamp_bbox` + `expand_bbox(ratio, w, h)`（已含 10% 扩边工具）
- [`manga_translator/core/inpainter/white.py`](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/white.py)：`WhiteFillInpainter.name = "white"`，`fill()` 转 RGB + clamp_bbox + ImageDraw 矩形填充
- [`manga_translator/core/inpainter/factory.py`](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/factory.py)：`_BACKENDS` 字典仅注册 white，`create_inpainter(name, **kwargs)`，未知名抛 `ConfigError`
- [`manga_translator/core/inpainter/__init__.py`](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/__init__.py)：导出 `NAME_WHITE`/`NAME_LAMA_LARGE`/`NAME_MANGA` + `WhiteFillInpainter` + 工厂函数
- [`manga_translator/config.py`](file:///e:/work/漫画汉化工具/manga_translator/config.py)：`INPAINTER_WHITE/LAMA_LARGE/MANGA` 常量 + `INPAINTER_OPTIONS` 元组 + `AppConfig` dataclass（`inpainter` / `font_path` / `jpeg_quality` / `models_dir` 字段）
- [`manga_translator/pipeline/embed.py`](file:///e:/work/漫画汉化工具/manga_translator/pipeline/embed.py)：`embed()` 编排函数 + `_embed_image()` 单图处理 + `save_image(image, out_path, jpeg_quality)` 按扩展名保存
- [`manga_translator/cli/main.py`](file:///e:/work/漫画汉化工具/manga_translator/cli/main.py)：Typer CLI，`embed` / `run` 命令含 `--inpainter` 选项
- [`pyproject.toml`](file:///e:/work/漫画汉化工具/pyproject.toml)：核心依赖 + `[project.optional-dependencies]` 已有 `web` / `dev`

### 2.2 用户已有压缩工具参考（`E:/work/图片压缩工具/modules/compressor.py`）
- `_run_subprocess(cmd, tool_name, timeout=120)`：Windows 用 `subprocess.CREATE_NO_WINDOW`，超时返回 None
- `_compress_jpeg`：jpegoptim `--max=N --strip-com --strip-exif --all-progressive --stdout src`，alpha 通道回退 Pillow，Pillow 回退用 `subsampling=0` + ICC 保留 + progressive
- `_compress_png`：pngquant `--force --quality=MIN-MAX --output=dst --skip-if-larger src` → oxipng `-o4 --strip safe --alpha dst`，Pillow 回退 `optimize=True`
- `_compress_webp`：cwebp `-q N -mt -m 6 src -o dst`，Pillow 回退 `quality=N, method=6`
- `get_tool_path(tools_dir, name)`：硬编码 `.exe` 后缀，仅支持 pngquant/oxipng/cwebp（注意：未含 jpegoptim，需扩展）

### 2.3 测试基础设施
- `tests/conftest.py`：pytest 配置（含 `available_font_path` fixture）
- `tests/core/inpainter/`：现有 `test_inpainter.py`（12 测试）+ `test_onnx_utils.py`（18 测试）
- `tests/integration/test_full_pipeline.py`：mock OCR/检测/翻译的完整流水线测试
- 现有测试无 `test_embed.py`，`save_image()` 当前未被直接单测覆盖（仅通过集成测试间接覆盖）

---

## 三、执行步骤（按依赖顺序）

### 步骤 0：验证任务 2 测试通过
**操作**：运行 `pytest tests/core/inpainter/test_onnx_utils.py -v`
**预期**：18 个测试全绿
**回退**：若有失败，修复 `_onnx_utils.py` 或测试文件后再进入步骤 1

### 步骤 1：实现 `lama_mpe.py` + 单测
**文件**：[`manga_translator/core/inpainter/lama_mpe.py`](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/lama_mpe.py)（新增）
**测试**：[`tests/core/inpainter/test_lama_mpe.py`](file:///e:/work/漫画汉化工具/tests/core/inpainter/test_lama_mpe.py)（新增）

**类设计**：
```python
class LaMaMpeInpainter:
    name = "lama_mpe"
    MODEL_URL = "https://huggingface.co/manga-image-translator/lama_mpe/resolve/main/lama_mpe.onnx"
    MODEL_SHA256 = None  # 留空，首次下载后可填入校验值
    MODEL_FILENAME = "lama_mpe.onnx"
    INPUT_SIZE = (1024, 1024)

    def __init__(self, models_dir: Path, device: str = "auto"):
        self._models_dir = Path(models_dir) / "inpainting"
        self._device = device
        self._session = None  # 懒加载

    def _ensure_model(self) -> Path:
        """检查权重是否存在，不存在则下载。返回权重路径。"""
        dest = self._models_dir / self.MODEL_FILENAME
        if not dest.exists():
            download_weight(self.MODEL_URL, dest, sha256=self.MODEL_SHA256)
        return dest

    def _get_session(self):
        """懒加载 ONNX 会话。"""
        if self._session is None:
            model_path = self._ensure_model()
            providers = pick_onnx_providers(self._device)
            self._session = create_onnx_session(model_path, providers)
        return self._session

    def fill(self, image: Image.Image, bbox: BBox) -> Image.Image:
        """LaMa_mpe 推理修复。"""
        # 1. RGB 转换 + 复制
        img = image.convert("RGB").copy()
        w, h = img.size
        # 2. clamp + expand 10%
        clamped = clamp_bbox(bbox, w, h)
        expanded = expand_bbox(clamped, 0.1, w, h)
        # 3. 构造 mask（bbox 区域白）
        mask = build_mask(w, h, expanded)
        # 4. 缩放 image + mask 到 1024x1024
        img_padded, img_info = resize_with_pad(img, self.INPUT_SIZE)
        mask_padded, _ = resize_with_pad(mask.convert("RGB"), self.INPUT_SIZE)
        mask_padded = mask_padded.convert("L")
        # 5. ONNX 推理
        session = self._get_session()
        input_name_img = session.get_inputs()[0].name
        input_name_mask = session.get_inputs()[1].name
        import numpy as np
        img_arr = np.array(img_padded, dtype=np.float32) / 255.0
        mask_arr = np.array(mask_padded, dtype=np.float32) / 255.0
        # LaMa 输入：image (H,W,3) + mask (H,W,1)
        result = session.run(None, {
            input_name_img: img_arr.transpose(2, 0, 1)[None, ...],
            input_name_mask: mask_arr[None, None, ...],
        })[0]
        # 6. 后处理：反归一化 + 反缩放 + 贴回原图
        result_arr = (result[0].transpose(1, 2, 0) * 255).clip(0, 255).astype(np.uint8)
        inpainted = Image.fromarray(result_arr, "RGB")
        restored = restore_from_pad(inpainted, img_info)
        # 7. 仅替换 expanded bbox 区域，其他保留原图
        return composite_inpaint(img, restored, expanded)

    def close(self):
        """释放 ONNX 会话。"""
        self._session = None
```

**测试用例**（约 8 个）：
1. `test_lama_mpe_name`：验证 `name == "lama_mpe"`
2. `test_lama_mpe_fill_invokes_session`：mock `create_onnx_session`，验证 `fill()` 调用 session.run
3. `test_lama_mpe_fill_does_not_modify_original`：原图不变
4. `test_lama_mpe_fill_clamps_bbox`：bbox 越界自动 clamp
5. `test_lama_mpe_ensure_model_downloads`：权重不存在时调用 `download_weight`（mock）
6. `test_lama_mpe_ensure_model_skips_existing`：权重已存在不重复下载
7. `test_lama_mpe_fill_composites_only_bbox`：仅 bbox 区域被替换
8. `test_lama_mpe_close_releases_session`：close 后 session 为 None

### 步骤 2：实现 `lama_large.py` + 单测
**文件**：[`manga_translator/core/inpainter/lama_large.py`](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/lama_large.py)（新增）
**测试**：[`tests/core/inpainter/test_lama_large.py`](file:///e:/work/漫画汉化工具/tests/core/inpainter/test_lama_large.py)（新增）

**设计**：与 `lama_mpe.py` 结构完全一致，仅以下常量不同：
- `name = "lama_large"`
- `MODEL_URL = "https://huggingface.co/manga-image-translator/lama_large/resolve/main/lama_large.onnx"`
- `MODEL_FILENAME = "lama_large.onnx"`

**实现策略**：考虑提取共享基类 `_OnnxLaMaInpainter`，子类只覆盖 `name` / `MODEL_URL` / `MODEL_FILENAME`，避免重复代码。若子类差异小，可直接复用同一基类。

**测试用例**（约 5 个，比 lama_mpe 少因为逻辑共享基类）：
1. `test_lama_large_name`
2. `test_lama_large_fill_uses_correct_model_path`：验证下载到 `lama_large.onnx` 而非 `lama_mpe.onnx`
3. `test_lama_large_fill_invokes_session`
4. `test_lama_large_ensure_model_downloads`
5. `test_lama_large_inherits_lama_mpe_behavior`：行为一致性

### 步骤 3：实现 `manga.py` + 单测
**文件**：[`manga_translator/core/inpainter/manga.py`](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/manga.py)（新增）
**测试**：[`tests/core/inpainter/test_manga.py`](file:///e:/work/漫画汉化工具/tests/core/inpainter/test_manga.py)（新增）

**设计**：
- 类 `MangaInpainter`，`name = "manga"`
- 权重：`.jit` 文件，使用 PyTorch JIT 加载
- **关键**：torch 为可选依赖，未安装时抛 `ConfigError` 提示 `pip install manga-translator[manga]`
- 推理流程与 LaMa 类似但权重格式不同（.jit vs .onnx）

```python
class MangaInpainter:
    name = "manga"
    MODEL_URL = "https://huggingface.co/dmpai/manga_inpaintor/resolve/main/inpaintor.jit"
    MODEL_FILENAME = "manga_inpaintor.jit"
    INPUT_SIZE = (512, 512)  # manga_inpaintor 常用 512x512

    def __init__(self, models_dir: Path, device: str = "auto"):
        self._models_dir = Path(models_dir) / "inpainting"
        self._device = device
        self._model = None

    def _check_torch_available(self):
        try:
            import torch  # noqa: F401
        except ImportError as e:
            raise ConfigError(
                "manga 后端需要 torch。请：pip install manga-translator[manga]"
            ) from e

    def _ensure_model(self) -> Path:
        dest = self._models_dir / self.MODEL_FILENAME
        if not dest.exists():
            download_weight(self.MODEL_URL, dest)
        return dest

    def _get_model(self):
        if self._model is None:
            self._check_torch_available()
            import torch
            model_path = self._ensure_model()
            device = "cuda" if (self._device in ("auto", "cuda") and torch.cuda.is_available()) else "cpu"
            self._model = torch.jit.load(str(model_path), map_location=device).eval()
        return self._model

    def fill(self, image: Image.Image, bbox: BBox) -> Image.Image:
        # 流程同 LaMa，但用 torch 推理
        ...
```

**测试用例**（约 6 个）：
1. `test_manga_name`
2. `test_manga_torch_missing_raises_config_error`：mock `import torch` 失败，验证抛 `ConfigError`
3. `test_manga_fill_invokes_torch_model`：mock torch.jit.load + model.forward
4. `test_manga_ensure_model_downloads`
5. `test_manga_fill_clamps_bbox`
6. `test_manga_close_releases_model`

### 步骤 4：更新 `factory.py` 注册三新后端
**文件**：[`manga_translator/core/inpainter/factory.py`](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/factory.py)（修改）

**修改**：
```python
NAME_WHITE = "white"
NAME_LAMA_MPE = "lama_mpe"          # 新增
NAME_LAMA_LARGE = "lama_large"
NAME_MANGA = "manga"

# 懒导入避免强制依赖 onnxruntime/torch
def _create_lama_mpe(**kwargs):
    from .lama_mpe import LaMaMpeInpainter
    return LaMaMpeInpainter(**kwargs)

def _create_lama_large(**kwargs):
    from .lama_large import LaMaLargeInpainter
    return LaMaLargeInpainter(**kwargs)

def _create_manga(**kwargs):
    from .manga import MangaInpainter
    return MangaInpainter(**kwargs)

_BACKENDS: dict[str, Callable[..., InpainterBackend]] = {
    NAME_WHITE: lambda **kw: WhiteFillInpainter(),
    NAME_LAMA_MPE: _create_lama_mpe,
    NAME_LAMA_LARGE: _create_lama_large,
    NAME_MANGA: _create_manga,
}

def create_inpainter(name: str, **kwargs) -> InpainterBackend:
    if name not in (NAME_WHITE, NAME_LAMA_MPE, NAME_LAMA_LARGE, NAME_MANGA):
        raise ConfigError(f"未知修复后端: {name}。可用: {list(_BACKENDS.keys())}")
    return _BACKENDS[name](**kwargs)
```

**关键决策**：使用懒导入（函数内 import），避免未安装 onnxruntime/torch 的用户在 `import` 工厂时报错。

### 步骤 5：新增 `image_optimizer.py` + 单测
**文件**：[`manga_translator/core/image_optimizer.py`](file:///e:/work/漫画汉化工具/manga_translator/core/image_optimizer.py)（新增）
**测试**：[`tests/core/test_image_optimizer.py`](file:///e:/work/漫画汉化工具/tests/core/test_image_optimizer.py)（新增）

**设计**（沿用用户已有 `compressor.py` 的子进程封装与命令参数，但适配本项目）：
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
    def __init__(self, config: OptimizerConfig):
        self._cfg = config
        self._tools_cache: dict[str, str | None] = {}

    def optimize(self, path: Path) -> Path:
        """根据扩展名分发。失败不阻塞，返回原路径。"""
        if self._cfg.mode == "off":
            return path
        ext = path.suffix.lower()
        if ext in (".jpg", ".jpeg"):
            return self._optimize_jpeg(path)
        if ext == ".png":
            return self._optimize_png(path)
        if ext == ".webp":
            return self._optimize_webp(path)
        return path

    def available_tools(self) -> dict[str, str | None]:
        """探测所有工具可用性。"""
        return {name: self._discover_tool(name) for name in ("jpegoptim", "oxipng", "pngquant", "cwebp")}

    def _discover_tool(self, name: str) -> str | None:
        if name in self._tools_cache:
            return self._tools_cache[name]
        # 5 步发现顺序
        candidates = []
        if name in self._cfg.custom_paths:
            candidates.append(Path(self._cfg.custom_paths[name]))
        from shutil import which
        sys_path = which(name)
        if sys_path:
            candidates.append(Path(sys_path))
        candidates.append(self._cfg.tools_dir / f"{name}.exe")
        candidates.append(self._cfg.tools_dir / name)
        # 工作区 tools/
        candidates.append(Path.cwd() / "tools" / f"{name}.exe")
        candidates.append(Path.cwd() / "tools" / name)
        for c in candidates:
            if c.exists():
                self._tools_cache[name] = str(c)
                return str(c)
        self._tools_cache[name] = None
        return None

    def _run_subprocess(self, cmd: list[str], timeout: int = 120):
        # Windows CREATE_NO_WINDOW，沿用 compressor.py
        ...

    def _optimize_jpeg(self, path: Path) -> Path:
        tool = self._discover_tool("jpegoptim")
        if not tool:
            return path
        # alpha 预检（RGBA 回退）
        with Image.open(path) as img_check:
            if img_check.mode in ("RGBA", "LA", "P"):
                return path
        cmd = [tool, f"--max={self._cfg.jpeg_quality}", "--strip-com", "--strip-exif",
               "--all-progressive", "--stdout", str(path)]
        result = self._run_subprocess(cmd)
        if result and result.returncode == 0 and result.stdout:
            path.write_bytes(result.stdout)
        return path

    def _optimize_png(self, path: Path) -> Path:
        if self._cfg.mode == "lossy":
            return self._optimize_png_lossy(path)
        # lossless / auto：仅 oxipng
        tool = self._discover_tool("oxipng")
        if not tool:
            return path
        cmd = [tool, "-o2", "--strip", "safe", str(path)]
        self._run_subprocess(cmd)
        return path

    def _optimize_png_lossy(self, path: Path) -> Path:
        pngquant = self._discover_tool("pngquant")
        oxipng = self._discover_tool("oxipng")
        if pngquant:
            cmd = [pngquant, "--force", "--quality", self._cfg.png_lossy_quality,
                   "--output", str(path), str(path), "--skip-if-larger"]
            self._run_subprocess(cmd)
        if oxipng:
            cmd = [oxipng, "-o4", "--strip", "safe", "--alpha", str(path)]
            self._run_subprocess(cmd)
        return path

    def _optimize_webp(self, path: Path) -> Path:
        tool = self._discover_tool("cwebp")
        if not tool:
            return path
        tmp = path.with_suffix(".webp.tmp")
        cmd = [tool, "-q", str(self._cfg.webp_quality), "-mt", "-m", "6", str(path), "-o", str(tmp)]
        result = self._run_subprocess(cmd)
        if result and result.returncode == 0 and tmp.exists():
            tmp.replace(path)
        else:
            tmp.unlink(missing_ok=True)
        return path
```

**测试用例**（约 12 个）：
1. `test_optimizer_off_mode_returns_original`：mode="off" 直接返回
2. `test_optimizer_unknown_ext_returns_original`
3. `test_discover_tool_finds_in_tools_dir`：mock 文件存在
4. `test_discover_tool_returns_none_when_missing`
5. `test_discover_tool_uses_custom_path`：custom_paths 优先
6. `test_discover_tool_uses_path_lookup`：mock shutil.which
7. `test_optimize_jpeg_invokes_jpegoptim`：mock subprocess，验证命令构造
8. `test_optimize_jpeg_skips_rgba`：RGBA 模式回退
9. `test_optimize_png_lossless_uses_oxipng_only`
10. `test_optimize_png_lossy_uses_pngquant_then_oxipng`
11. `test_optimize_webp_invokes_cwebp`
12. `test_optimize_failure_returns_original`：工具失败不阻塞

### 步骤 6：更新 `pipeline/embed.py` 集成优化器
**文件**：[`manga_translator/pipeline/embed.py`](file:///e:/work/漫画汉化工具/manga_translator/pipeline/embed.py)（修改）

**修改**：
1. `_save_with_pillow(image, out_path, jpeg_quality, icc_profile=None)`：新增 `subsampling=0` + ICC 保留 + progressive
2. `save_image(image, out_path, jpeg_quality, optimizer=None, output_format="keep", source_ext=None)`：
   - 根据 `output_format` 决定扩展名（keep 用原扩展名，png/jpeg/webp 强制转换）
   - 先用 Pillow 保存到临时文件
   - 若 optimizer 提供，调用 `optimizer.optimize()`
   - rename 到最终路径
3. `_embed_image()` 签名新增 `optimizer` / `output_format` 参数
4. `embed()` 签名新增 `optimizer: ImageOptimizer | None = None` / `output_format: str = "keep"`

**关键**：保留 ICC profile（从原图读取，传给 Pillow save）
```python
def _save_with_pillow(image, out_path, jpeg_quality, icc_profile=None):
    ext = out_path.suffix.lower()
    if ext in (".jpg", ".jpeg"):
        kwargs = {"quality": jpeg_quality, "optimize": True, "progressive": True, "subsampling": 0}
        if icc_profile:
            kwargs["icc_profile"] = icc_profile
        image.save(out_path, "JPEG", **kwargs)
    elif ext == ".png":
        kwargs = {"optimize": True}
        if icc_profile:
            kwargs["icc_profile"] = icc_profile
        image.save(out_path, "PNG", **kwargs)
    elif ext == ".webp":
        kwargs = {"quality": jpeg_quality, "method": 6}
        if icc_profile:
            kwargs["icc_profile"] = icc_profile
        image.save(out_path, "WEBP", **kwargs)
    else:
        out_path = out_path.with_suffix(".jpg")
        image.save(out_path, "JPEG", quality=jpeg_quality, optimize=True)
    return out_path
```

### 步骤 7：更新 `config.py` 新增配置字段
**文件**：[`manga_translator/config.py`](file:///e:/work/漫画汉化工具/manga_translator/config.py)（修改）

**修改**：
```python
INPAINTER_LAMA_MPE = "lama_mpe"  # 新增
INPAINTER_OPTIONS = (INPAINTER_WHITE, INPAINTER_LAMA_MPE, INPAINTER_LAMA_LARGE, INPAINTER_MANGA)  # 新增 lama_mpe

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
    # ... 现有字段 ...
    # 新增 Phase 2 字段
    inpainter_device: str = "auto"  # auto | cuda | cpu
    inpainting_models_dir: str = ""  # 空则用 models_dir/inpainting
    output_format: str = OUTPUT_FORMAT_KEEP
    optimizer: str = OPTIMIZER_AUTO
    optimizer_tools_dir: str = "E:/work/图片压缩工具/tools"
    optimizer_tools: dict[str, str] = field(default_factory=dict)
    webp_quality: int = 95
    png_lossy_quality: str = "90-99"

    def effective_inpainting_models_dir(self) -> Path:
        return Path(self.inpainting_models_dir) if self.inpainting_models_dir else self.effective_models_dir() / "inpainting"
```

**注意**：`optimizer_tools` 字段类型为 `dict`，需确认 `_dict_to_config()` 能正确处理（已知逻辑：未知字段塞入 extra，已知字段直接赋值，dict 类型应能直接赋值）。

### 步骤 8：更新 `cli/main.py` 新增选项
**文件**：[`manga_translator/cli/main.py`](file:///e:/work/漫画汉化工具/manga_translator/cli/main.py)（修改）

**修改**：
1. `embed` 命令新增选项：
   - `--device auto|cuda|cpu`（透传给 inpainter）
   - `--output-format keep|png|jpeg|webp`
   - `--optimizer auto|off|lossless|lossy`
   - `--optimizer-tools-dir PATH`
   - `--webp-quality INT`
2. `run` 命令同步新增上述选项
3. 移除 `inpainter not in available_backends()` 时回退到 white 的逻辑（现在所有后端都可用）
4. `embed` / `run` 内部构造 `ImageOptimizer` 并透传给 `embed_stage`

### 步骤 9：更新 `pyproject.toml` 依赖与 extras
**文件**：[`pyproject.toml`](file:///e:/work/漫画汉化工具/pyproject.toml)（修改）

**修改**：
```toml
dependencies = [
    # ... 现有 ...
    "onnxruntime>=1.16.0",  # 新增主依赖（CPU 版，跨平台）
]

[project.optional-dependencies]
# 现有 web / dev 保留
gpu = ["onnxruntime-gpu>=1.16.0"]  # GPU 用户改装此 extras
manga = ["torch>=2.0.0"]  # manga 后端需要
```

**注意**：onnxruntime 与 onnxruntime-gpu 不能同时安装，README 需说明"二选一"。

### 步骤 10：更新 `__init__.py` 导出
**文件**：[`manga_translator/core/inpainter/__init__.py`](file:///e:/work/漫画汉化工具/manga_translator/core/inpainter/__init__.py)（修改）

**修改**：新增 `NAME_LAMA_MPE` 导出，更新 docstring。

### 步骤 11：运行完整测试套件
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

### 步骤 12：更新 `README.md`
**文件**：[`README.md`](file:///e:/work/漫画汉化工具/README.md)（修改）

**新增章节**：
1. **修复后端选择指南**：四后端对比表 + 选择建议 + 安装命令
2. **图像优化指南**：默认行为说明 + 工具配置 + 输出格式选择建议
3. **依赖安装**：区分基础 / GPU / manga 三种安装方式

---

## 四、决策与假设（沿用已批准计划）

| # | 决策项 | 选择 | 说明 |
|---|---|---|---|
| 1 | 修复后端方案 | 方案 B（四后端） | white / lama_mpe / lama_large / manga |
| 2 | ONNX 推理引擎 | onnxruntime（主依赖）+ torch（manga 可选 extras） | 避免重依赖 |
| 3 | 输出格式默认 | keep 保留原格式 | 避免 JPEG→PNG 体积膨胀 |
| 4 | 外部工具路径 | `E:/work/图片压缩工具/tools/` | 复用用户已有工具 |
| 5 | 优化策略默认 | auto（无损优先） | PNG 用 oxipng；JPEG/WebP 用对应工具；pngquant 仅显式 lossy 时启用 |
| 6 | 工厂懒导入 | 函数内 import 子模块 | 避免未安装可选依赖的用户 import 工厂时报错 |
| 7 | LaMa 共享基类 | 提取 `_OnnxLaMaInpainter` 基类 | lama_mpe / lama_large 仅常量不同，避免代码重复 |
| 8 | ICC profile 保留 | 嵌字阶段从原图读取，传给 Pillow save | 避免颜色丢失，与用户已有工具一致 |
| 9 | 4:4:4 色度采样 | JPEG `subsampling=0` | 避免动漫纯色边缘色差 |
| 10 | manga 后端 torch 检查 | 在 `_check_torch_available()` 中懒检查 | 未安装时抛 `ConfigError` 提示 `pip install manga-translator[manga]` |

---

## 五、验收标准

1. **测试**：`pytest tests/ -v` 全绿，新增测试 ≥ 25 个，总测试数 ≥ 100，core 模块覆盖率 ≥ 85%
2. **CLI 烟雾测试**（不依赖真实模型下载）：
   - `manga-translator embed <folder> --inpainter white` 正常工作（零依赖）
   - `manga-translator embed <folder> --inpainter lama_mpe --device cpu` 首次运行触发下载（可手动 Ctrl+C 中断验证下载逻辑）
   - `manga-translator embed <folder> --optimizer off` 仅 Pillow 保存
   - `manga-translator embed <folder> --output-format webp --webp-quality 95` 转格式
   - 未安装 torch 时 `manga-translator embed <folder> --inpainter manga` 抛清晰错误
3. **代码质量**：
   - 无未使用的 import
   - 函数单一职责，超过 20 行的函数考虑抽象
   - 中文注释解释"为什么"而非"做什么"
4. **回归**：现有 75 个测试全绿，无破坏性变更

---

## 六、不在本次范围

- 真实图片端到端测试（需用户提供漫画图，列为后续单独任务）
- Web 界面（Phase 3）
- 校对检查点（Phase 3）
- bbox 叠加预览（Phase 3）
- feather 边界融合（后期优化）
- 翻译术语表、翻译记忆库
- PDF 打包输出

---

## 七、执行顺序与依赖图

```
步骤0 验证 _onnx_utils 测试
  ↓
步骤1 lama_mpe.py + 测试 ──┐
步骤2 lama_large.py + 测试 ┤（依赖 _onnx_utils + 共享基类）
步骤3 manga.py + 测试 ─────┘
  ↓
步骤4 factory.py 注册 ──── __init__.py 导出
  ↓
步骤5 image_optimizer.py + 测试（独立，可并行）
  ↓
步骤6 embed.py 集成优化器（依赖 image_optimizer）
步骤7 config.py 新增字段（独立，可并行）
  ↓
步骤8 cli/main.py 新增选项（依赖 config + factory + image_optimizer）
步骤9 pyproject.toml 依赖（独立）
  ↓
步骤10 运行完整测试
  ↓
步骤11 README.md 更新
```

**并行机会**：步骤 5/6/7 可与步骤 1-4 部分并行（image_optimizer 独立于 inpainter）。

---

## 八、风险与缓解

| 风险 | 缓解 |
|---|---|
| LaMa ONNX 权重 URL 不稳定 | 提供 HuggingFace 主 URL，下载失败给明确错误提示；SHA256 留空（首次下载后可填） |
| ONNX 推理输入维度不匹配 | 测试中用 mock session 验证输入构造，真实模型下载后手动验证一次 |
| 用户未装 onnxruntime 但选 lama_mpe | `pick_onnx_providers` / `create_onnx_session` 抛 RuntimeError 提示安装 |
| torch 未装但选 manga | `_check_torch_available()` 抛 ConfigError 提示 `pip install manga-translator[manga]` |
| 工厂强制 import 导致未装依赖用户报错 | 使用懒导入（函数内 import），仅在选择该后端时才 import |
| image_optimizer 工具路径在不同机器不同 | 5 步发现顺序 + custom_paths 配置覆盖 |
| 4:4:4 色度采样导致 JPEG 体积增大 | 用户已有工具一致行为，质量优先于体积（用户偏好） |
| 测试中 mock onnxruntime 复杂 | 所有 ONNX 调用通过 `create_onnx_session` 单点，mock 此函数即可 |

---

## 九、执行模式说明

本计划经用户审核通过后，将立即按上述顺序执行，不再进行二次确认。执行过程中：
- 每完成一个步骤运行对应测试验证
- 出现预期外的设计决策点时，记录在计划文件末尾的"执行日志"并继续
- 全部完成后返回最终总结报告
