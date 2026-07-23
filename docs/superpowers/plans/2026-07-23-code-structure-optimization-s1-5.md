# 代码结构优化 S1-5 批次（except Exception 消除）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 落地 S1-5 消除 11 处 `except Exception as e:` 兜底（违反 AGENTS.md「禁止兜底」约定）。8 处改为具体异常类型组合，3 处 runner.py「记录后 re-raise」合并冗余 except 块并加注释标注为合理例外。

**Architecture:** 三个 Task 串行执行，每个走 TDD。Task 1 改 core 层 5 处异常转换；Task 2 改 pipeline 层 4 处（含 3 处合理例外标注 + 1 处吞异常改具体类型）；Task 3 改 web 层 2 处 HTTP 错误转换。每个 Task 独立 commit。

**Tech Stack:** Python 3.10+ / pytest。

**环境约定：**
- Windows + PowerShell：`git add` 与 `git commit` 必须分两条命令执行。
- 测试分层执行：日常跑相关模块，Task 末尾跑相关模块全量。
- 同一文件多次 Edit 必须串行调用，不能并行（避免竞态覆盖）。

**Spec 引用：** `docs/superpowers/specs/2026-07-23-code-structure-optimization-design.md` 的 S1-5 小节。

**范围说明：** 实际扫描发现 11 处 `except Exception as e:`（extract.py:298 是注释不算）。8 处可改为具体异常类型，3 处 runner.py 记录后 re-raise 保留 Exception 但合并冗余块 + 加注释。

---

## 11 处分布总览

| # | 文件 | 行号 | 类型 | 处理方式 |
|---|------|------|------|----------|
| 1 | core/ocr.py | 148 | A 异常转换 | 改具体类型 |
| 2 | core/ocr.py | 159 | A 异常转换 | 改具体类型 |
| 3 | core/detector.py | 83 | A 异常转换 | 改具体类型 |
| 4 | core/detector.py | 110 | B 下载重试 | 改具体类型 |
| 5 | core/detector.py | 144 | A 异常转换 | 改具体类型 |
| 6 | pipeline/runner.py | 177 | C 记录后re-raise | 合并冗余+注释（合理例外） |
| 7 | pipeline/runner.py | 229 | C 记录后re-raise | 合并冗余+注释（合理例外） |
| 8 | pipeline/runner.py | 282 | C 记录后re-raise | 合并冗余+注释（合理例外） |
| 9 | pipeline/runner.py | 459 | D 吞异常 | 改具体类型 |
| 10 | web/routes/blocks.py | 175 | E 转 HTTP 500 | 改具体类型 |
| 11 | web/routes/config.py | 511 | E 转错误响应 | 改具体类型 |

**类型说明：**
- **A 异常转换**：`except Exception → raise SpecificError`，底层库异常包装为业务异常
- **B 下载重试**：循环内捕获异常继续下一个 URL
- **C 记录后 re-raise**：`except Exception → 记录日志 → raise`，非吞异常，是日志记录标准模式
- **D 吞异常**：`except Exception → 记录日志 → 不 raise`，批处理循环跳过失败项
- **E 转 HTTP 错误**：`except Exception → raise HTTPException(500)` 或返回错误响应

**决策点（runner.py 3 处类型 C）：**
保留 `except Exception` 的理由：
1. "记录后 re-raise"不吞异常，是日志记录的标准模式
2. 未预期异常类型不可枚举，强行用具体类型会丢失部分异常的记录
3. 当前代码有冗余（`except MangaTranslatorError` 与 `except Exception` 逻辑完全相同），合并后只剩 1 个 except 块
处理方式：删除冗余的 `except MangaTranslatorError` 块，保留 `except Exception` 加注释说明为 AGENTS.md 合理例外。

---

## 文件结构总览

| 文件 | 任务 | 责任 |
|------|------|------|
| `manga_translator/core/ocr.py` | T1 | 2 处 except Exception 改具体类型 |
| `manga_translator/core/detector.py` | T1 | 3 处 except Exception 改具体类型 |
| `manga_translator/pipeline/runner.py` | T2 | 3 处合并冗余+注释 + 1 处吞异常改具体类型 |
| `manga_translator/web/routes/blocks.py` | T3 | 1 处 except Exception 改具体类型 |
| `manga_translator/web/routes/config.py` | T3 | 1 处 except Exception 改具体类型 |
| `tests/core/test_ocr.py` | T1 | 验证具体异常类型捕获 |
| `tests/core/test_detector.py` | T1 | 验证具体异常类型捕获 |
| `tests/pipeline/test_runner.py` | T2 | 验证异常记录行为不变 |
| `tests/web/test_routes_blocks.py` | T3 | 验证 500 行为不变 |
| `tests/web/test_routes_config.py` | T3 | 验证错误响应行为不变 |

---

## Task 1：core 层 5 处 except Exception 改具体异常类型

**Files:**
- Modify: `manga_translator/core/ocr.py:148,159`（2 处异常转换）
- Modify: `manga_translator/core/detector.py:83,110,144`（3 处异常转换/下载重试）
- Test: `tests/core/test_ocr.py`（新增异常类型验证）
- Test: `tests/core/test_detector.py`（新增异常类型验证）

**根因回顾：** core 层 5 处 `except Exception as e: raise SpecificError(...)` 是异常转换模式，符合异常包装最佳实践，但 except Exception 过宽会捕获 KeyboardInterrupt 等不应拦截的异常。改为底层库实际可能抛出的具体异常类型组合。

### Step 1：写失败测试

- [ ] **1.1 在 `tests/core/test_ocr.py` 末尾追加异常类型验证测试**

先 Read 该文件确认末尾内容，再 Edit 追加：

```python
def test_ocr_load_catches_specific_exceptions_not_bare_exception():
    """S1-5：OCR 加载应捕获具体异常类型，不应使用 except Exception。

    验证方式：检查 ocr.py 源码中 _ensure_loaded 的 except 子句
    不含 'except Exception'，含具体异常类型。
    """
    import inspect
    from manga_translator.core import ocr

    source = inspect.getsource(ocr)
    # 不应再有 except Exception（ocr.py 有 2 处）
    assert "except Exception" not in source, \
        "ocr.py 不应使用 except Exception，应改为具体异常类型"


def test_ocr_recognize_catches_specific_exceptions():
    """S1-5：OCR recognize 应捕获具体异常类型。"""
    import inspect
    from manga_translator.core import ocr

    source = inspect.getsource(ocr.OCR.recognize)
    assert "except Exception" not in source, \
        "OCR.recognize 不应使用 except Exception"
```

- [ ] **1.2 在 `tests/core/test_detector.py` 末尾追加异常类型验证测试**

先 Read 该文件确认末尾内容，再 Edit 追加：

```python
def test_detector_catches_specific_exceptions_not_bare_exception():
    """S1-5：Detector 应捕获具体异常类型，不应使用 except Exception。

    验证方式：检查 detector.py 源码不含 'except Exception'。
    """
    import inspect
    from manga_translator.core import detector

    source = inspect.getsource(detector)
    # 不应再有 except Exception（detector.py 有 3 处）
    assert "except Exception" not in source, \
        "detector.py 不应使用 except Exception，应改为具体异常类型"
```

### Step 2：运行测试验证失败

- [ ] **2.1 跑测试**

```bash
pytest -q --tb=line tests/core/test_ocr.py::test_ocr_load_catches_specific_exceptions_not_bare_exception tests/core/test_ocr.py::test_ocr_recognize_catches_specific_exceptions tests/core/test_detector.py::test_detector_catches_specific_exceptions_not_bare_exception -v
```

预期：FAIL——ocr.py 与 detector.py 源码仍含 `except Exception`。

### Step 3：实现修复

- [ ] **3.1 修改 `manga_translator/core/ocr.py:148` MangaOcr 初始化异常类型**

当前（line 146-149）：

```python
        try:
            self._mocr = MangaOcr(self._model_name, force_cpu=self._force_cpu)
        except Exception as e:
            raise OCRError(f"加载 manga-ocr 模型失败: {e}") from e
```

改为：

```python
        try:
            self._mocr = MangaOcr(self._model_name, force_cpu=self._force_cpu)
        # MangaOcr 初始化可能抛：ImportError(transformers 缺失)、
        # OSError(模型文件不可读)、RuntimeError(CUDA 初始化失败)、
        # ValueError(模型名无效)
        except (ImportError, OSError, RuntimeError, ValueError) as e:
            raise OCRError(f"加载 manga-ocr 模型失败: {e}") from e
```

- [ ] **3.2 修改 `manga_translator/core/ocr.py:159` manga-ocr 调用异常类型**

当前（line 157-160）：

```python
        try:
            text = self._mocr(rgb)
        except Exception as e:
            raise OCRError(f"OCR 识别失败: {e}") from e
```

改为：

```python
        try:
            text = self._mocr(rgb)
        # manga-ocr 推理可能抛：RuntimeError(torch 推理失败)、
        # ValueError(输入格式错误)、TypeError(类型不匹配)、
        # AttributeError(模型未加载)
        except (RuntimeError, ValueError, TypeError, AttributeError) as e:
            raise OCRError(f"OCR 识别失败: {e}") from e
```

- [ ] **3.3 修改 `manga_translator/core/detector.py:83` TextDetector 初始化异常类型**

当前（line 77-84）：

```python
        try:
            self._model = CTDTextDetector(
                model_path=str(model_path),
                input_size=self._input_size,
                device=device,
                act='leaky',
            )
        except Exception as e:
            raise DetectionError(f"加载检测模型失败: {e}") from e
```

改为：

```python
        try:
            self._model = CTDTextDetector(
                model_path=str(model_path),
                input_size=self._input_size,
                device=device,
                act='leaky',
            )
        # CTDTextDetector 初始化可能抛：OSError(模型文件不可读)、
        # RuntimeError(torch 模型加载失败)、ImportError(依赖缺失)、
        # ValueError(参数无效)
        except (OSError, RuntimeError, ImportError, ValueError) as e:
            raise DetectionError(f"加载检测模型失败: {e}") from e
```

- [ ] **3.4 修改 `manga_translator/core/detector.py:110` 下载重试异常类型**

当前（line 104-113）：

```python
            try:
                logger.info("尝试从 %s 下载", url.split("/")[-2])
                urllib.request.urlretrieve(url, str(local_path))
                logger.info("模型下载完成: %s (%.1f MB)",
                            local_path, local_path.stat().st_size / 1e6)
                return local_path
            except Exception as e:
                last_error = e
                logger.warning("下载失败 (%s): %s，尝试下一个地址", url.split("/")[-2], e)
                continue
```

改为：

```python
            try:
                logger.info("尝试从 %s 下载", url.split("/")[-2])
                urllib.request.urlretrieve(url, str(local_path))
                logger.info("模型下载完成: %s (%.1f MB)",
                            local_path, local_path.stat().st_size / 1e6)
                return local_path
            # urlretrieve 可能抛：URLError(网络错误)、OSError(本地文件写入失败，
            # 也是 URLError/ConnectionError/TimeoutError 的父类)
            except (urllib.error.URLError, OSError) as e:
                last_error = e
                logger.warning("下载失败 (%s): %s，尝试下一个地址", url.split("/")[-2], e)
                continue
```

**注意**：需确认 detector.py 顶部已 `import urllib.request`（line 14 有）。`urllib.error.URLError` 通过 `urllib.error` 访问，需确认是否需额外 import。实际上 `urllib.request` 模块内部已 import `urllib.error`，但显式访问 `urllib.error.URLError` 需确保 `urllib.error` 已加载。保守做法：在 import 区追加 `import urllib.error`（或用 `from urllib.error import URLError`）。

- [ ] **3.5 修改 `manga_translator/core/detector.py:144` 模型推理异常类型**

当前（line 141-145）：

```python
        try:
            _mask, _mask_refined, blk_list = self._model(img_bgr)
        except Exception as e:
            raise DetectionError(f"检测失败: {e}") from e
```

改为：

```python
        try:
            _mask, _mask_refined, blk_list = self._model(img_bgr)
        # 模型推理可能抛：RuntimeError(torch 推理失败)、
        # ValueError(输入形状错误)、AttributeError(模型未加载)
        except (RuntimeError, ValueError, AttributeError) as e:
            raise DetectionError(f"检测失败: {e}") from e
```

- [ ] **3.6 确认 detector.py import urllib.error**

用 Grep 搜索 `import urllib` 在 detector.py 中的出现。若仅有 `import urllib.request` 无 `import urllib.error`，需追加 `import urllib.error` 以支持 `urllib.error.URLError` 类型引用。

### Step 4：运行测试验证通过

- [ ] **4.1 跑 Task 1 新增测试**

```bash
pytest -q --tb=line tests/core/test_ocr.py::test_ocr_load_catches_specific_exceptions_not_bare_exception tests/core/test_ocr.py::test_ocr_recognize_catches_specific_exceptions tests/core/test_detector.py::test_detector_catches_specific_exceptions_not_bare_exception -v
```

预期：PASS（3 个测试全过）。

- [ ] **4.2 跑 core 模块全量回归**

```bash
pytest -q --tb=line tests/core -v
```

预期：全部 PASS。重点验证：
- ocr.py 的 OCRError 转换行为不变
- detector.py 的 DetectionError 转换行为不变
- 无 ImportError（urllib.error 未导入会导致 NameError）

- [ ] **4.3 Grep 验证 core 层不再有 except Exception**

用 Grep 工具搜索 `except Exception` 在 `manga_translator/core/` 下应无结果。

### Step 5：提交

- [ ] **5.1 git add**

```bash
git add manga_translator/core/ocr.py manga_translator/core/detector.py tests/core/test_ocr.py tests/core/test_detector.py
```

- [ ] **5.2 git commit**

```bash
git commit -m "refactor(core): S1-5 core 层 5 处 except Exception 改为具体异常类型组合"
```

---

## Task 2：pipeline 层 4 处 except Exception 处理

**Files:**
- Modify: `manga_translator/pipeline/runner.py:177,229,282`（3 处合并冗余 + 注释）
- Modify: `manga_translator/pipeline/runner.py:459`（1 处吞异常改具体类型）
- Test: `tests/pipeline/test_runner.py`（验证异常记录行为不变）

**根因回顾：**
- 3 处类型 C（line 177/229/282）：`except MangaTranslatorError` 与 `except Exception` 逻辑完全相同（都 `_record_pipeline_error + raise`），except Exception 已覆盖 MangaTranslatorError，前者冗余。合并为单个 `except Exception` 块 + 加注释说明为 AGENTS.md 合理例外（记录后 re-raise，非吞异常）。
- 1 处类型 D（line 459）：批处理循环吞异常，`except Exception` 过宽会吞掉 MemoryError 等严重错误。改为具体类型组合，未覆盖的严重异常直接中断批处理。

### Step 1：写失败测试

- [ ] **1.1 在 `tests/pipeline/test_runner.py` 末尾追加验证测试**

先 Read 该文件确认末尾内容，再 Edit 追加：

```python
def test_runner_no_redundant_except_mangatranslatorerror():
    """S1-5：runner.py 不应有冗余的 except MangaTranslatorError + except Exception 组合。

    验证方式：检查 runner.py 源码中 except MangaTranslatorError 出现次数
    不应与 except Exception 配对出现（同一段 try 块内）。
    简化验证：runner.py 不应再有 'except MangaTranslatorError as e:' 紧跟
    'except Exception as e:' 的模式。
    """
    import inspect
    from manga_translator.pipeline import runner

    source = inspect.getsource(runner)
    # 不应有冗余的 except MangaTranslatorError（已合并到 except Exception）
    # runner.py 的 3 处记录后 re-raise 应已合并，不再有单独的 MangaTranslatorError 块
    assert "except MangaTranslatorError as e:" not in source or \
        source.count("except MangaTranslatorError as e:") < 3, \
        "runner.py 3 处记录后 re-raise 应合并冗余 except MangaTranslatorError 块"


def test_runner_batch_loop_catches_specific_exceptions():
    """S1-5：runner.py 批处理循环（process_all_leaves）应捕获具体异常类型，
    不应使用 except Exception 吞掉所有异常。
    """
    import inspect
    from manga_translator.pipeline import runner

    source = inspect.getsource(runner.process_all_leaves)
    # process_all_leaves 内不应有 except Exception（吞异常应改具体类型）
    assert "except Exception" not in source, \
        "process_all_leaves 不应使用 except Exception 吞异常，应改为具体类型"
```

### Step 2：运行测试验证失败

- [ ] **2.1 跑测试**

```bash
pytest -q --tb=line tests/pipeline/test_runner.py::test_runner_no_redundant_except_mangatranslatorerror tests/pipeline/test_runner.py::test_runner_batch_loop_catches_specific_exceptions -v
```

预期：FAIL——runner.py 仍有冗余 except MangaTranslatorError + process_all_leaves 有 except Exception。

### Step 3：实现修复

- [ ] **3.1 修改 `manga_translator/pipeline/runner.py:177` extracting 阶段合并冗余 except 块**

当前（line 169-180）：

```python
            except PipelineCancelled:
                project.stage = STAGE_CANCELLED
                save_project(project, leaf_folder)
                raise
            except MangaTranslatorError as e:
                # 业务异常：记录到项目错误清单供 Web 端展示，断点续做
                _record_pipeline_error(project, "extracting", e, leaf_folder)
                raise
            except Exception as e:
                # 未预期异常：同样持久化以便排查
                _record_pipeline_error(project, "extracting", e, leaf_folder)
                raise
```

改为：

```python
            except PipelineCancelled:
                project.stage = STAGE_CANCELLED
                save_project(project, leaf_folder)
                raise
            # AGENTS.md 合理例外：记录后立即 re-raise，非吞异常。
            # 未预期异常类型不可枚举，需记录所有异常供排查后重新抛出。
            # 已合并冗余的 except MangaTranslatorError 块（逻辑与 except Exception 完全相同）。
            except Exception as e:
                _record_pipeline_error(project, "extracting", e, leaf_folder)
                raise
```

- [ ] **3.2 修改 `manga_translator/pipeline/runner.py:229` translating 阶段合并冗余 except 块**

当前（line 222-231）：

```python
            except PipelineCancelled:
                project.stage = STAGE_CANCELLED
                save_project(project, leaf_folder)
                raise
            except MangaTranslatorError as e:
                _record_pipeline_error(project, "translating", e, leaf_folder)
                raise
            except Exception as e:
                _record_pipeline_error(project, "translating", e, leaf_folder)
                raise
```

改为：

```python
            except PipelineCancelled:
                project.stage = STAGE_CANCELLED
                save_project(project, leaf_folder)
                raise
            # AGENTS.md 合理例外：记录后立即 re-raise，非吞异常。
            # 已合并冗余的 except MangaTranslatorError 块。
            except Exception as e:
                _record_pipeline_error(project, "translating", e, leaf_folder)
                raise
```

- [ ] **3.3 修改 `manga_translator/pipeline/runner.py:282` embedding 阶段合并冗余 except 块**

当前（line 275-284）：

```python
            except PipelineCancelled:
                project.stage = STAGE_CANCELLED
                save_project(project, leaf_folder)
                raise
            except MangaTranslatorError as e:
                _record_pipeline_error(project, "embedding", e, leaf_folder)
                raise
            except Exception as e:
                _record_pipeline_error(project, "embedding", e, leaf_folder)
                raise
```

改为：

```python
            except PipelineCancelled:
                project.stage = STAGE_CANCELLED
                save_project(project, leaf_folder)
                raise
            # AGENTS.md 合理例外：记录后立即 re-raise，非吞异常。
            # 已合并冗余的 except MangaTranslatorError 块。
            except Exception as e:
                _record_pipeline_error(project, "embedding", e, leaf_folder)
                raise
```

- [ ] **3.4 修改 `manga_translator/pipeline/runner.py:459` 批处理循环吞异常改具体类型**

当前（line 457-460）：

```python
        except MangaTranslatorError as e:
            logger.error("叶子文件夹 %s 处理失败: %s", leaf, e)
        except Exception as e:
            logger.exception("叶子文件夹 %s 处理异常: %s", leaf, e)
```

改为：

```python
        # 批处理循环：单个叶子失败不中断其他叶子，但限制捕获范围避免吞掉
        # MemoryError 等严重系统异常（应直接中断批处理）。
        # MangaTranslatorError 走 logger.error（预期业务错误，无 traceback）；
        # 其他具体异常走 logger.exception（含 traceback 便于排查）。
        except MangaTranslatorError as e:
            logger.error("叶子文件夹 %s 处理失败: %s", leaf, e)
        except (RuntimeError, OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            logger.exception("叶子文件夹 %s 处理异常: %s", leaf, e)
```

**注意**：合并两个 except 块为单个不可行，因为 MangaTranslatorError 用 logger.error（无 traceback），其他异常用 logger.exception（含 traceback）。保留两个 except 但第二个改为具体类型组合。

### Step 4：运行测试验证通过

- [ ] **4.1 跑 Task 2 新增测试**

```bash
pytest -q --tb=line tests/pipeline/test_runner.py::test_runner_no_redundant_except_mangatranslatorerror tests/pipeline/test_runner.py::test_runner_batch_loop_catches_specific_exceptions -v
```

预期：PASS。

- [ ] **4.2 跑 pipeline 模块全量回归**

```bash
pytest -q --tb=line tests/pipeline -v
```

预期：全部 PASS。重点验证：
- 三阶段异常记录行为不变（业务异常与未预期异常都记录后 re-raise）
- 批处理循环跳过失败叶子行为不变

- [ ] **4.3 Grep 验证 runner.py 的 except 分布**

用 Grep 搜索 `except Exception` 在 `manga_translator/pipeline/runner.py` 中应仅 3 处（合理例外），且每处上方有 "AGENTS.md 合理例外" 注释。
用 Grep 搜索 `except MangaTranslatorError` 应仅 1 处（process_all_leaves 的 line 457）。

### Step 5：提交

- [ ] **5.1 git add**

```bash
git add manga_translator/pipeline/runner.py tests/pipeline/test_runner.py
```

- [ ] **5.2 git commit**

```bash
git commit -m "refactor(pipeline): S1-5 runner.py 合并 3 处冗余 except 块（合理例外标注）+ 批处理循环吞异常改具体类型"
```

---

## Task 3：web 层 2 处 except Exception 改具体异常类型

**Files:**
- Modify: `manga_translator/web/routes/blocks.py:175`（OCR 识别转 HTTP 500）
- Modify: `manga_translator/web/routes/config.py:511`（字体测试转错误响应）
- Test: `tests/web/test_routes_blocks.py`（验证 500 行为不变）
- Test: `tests/web/test_routes_config.py`（验证错误响应行为不变）

**根因回顾：** web 层 2 处 `except Exception` 将底层异常转为 HTTP 错误响应，except Exception 过宽会捕获 KeyboardInterrupt 等。改为具体异常类型组合。

### Step 1：写失败测试

- [ ] **1.1 在 `tests/web/test_routes_blocks.py` 末尾追加验证测试**

先 Read 该文件确认末尾内容，再 Edit 追加：

```python
def test_blocks_reocr_catches_specific_exceptions_not_bare_exception():
    """S1-5：blocks.py reocr 路由应捕获具体异常类型，不应使用 except Exception。"""
    import inspect
    from manga_translator.web.routes import blocks

    source = inspect.getsource(blocks.reocr_block)
    assert "except Exception" not in source, \
        "reocr_block 不应使用 except Exception，应改为具体异常类型"
```

- [ ] **1.2 在 `tests/web/test_routes_config.py` 末尾追加验证测试**

先 Read 该文件确认是否存在；若不存在则新建。追加：

```python
def test_config_test_font_catches_specific_exceptions_not_bare_exception():
    """S1-5：config.py test_font 路由应捕获具体异常类型，不应使用 except Exception。"""
    import inspect
    from manga_translator.web.routes import config

    source = inspect.getsource(config.test_font)
    assert "except Exception" not in source, \
        "test_font 不应使用 except Exception，应改为具体异常类型"
```

### Step 2：运行测试验证失败

- [ ] **2.1 跑测试**

```bash
pytest -q --tb=line tests/web/test_routes_blocks.py::test_blocks_reocr_catches_specific_exceptions_not_bare_exception tests/web/test_routes_config.py::test_config_test_font_catches_specific_exceptions_not_bare_exception -v
```

预期：FAIL——blocks.py 与 config.py 源码仍含 `except Exception`。

### Step 3：实现修复

- [ ] **3.1 修改 `manga_translator/web/routes/blocks.py:175` OCR 识别异常类型**

当前（line 169-176）：

```python
    try:
        with Image.open(img_path) as img:
            x1, y1, x2, y2 = block.bbox
            crop = img.crop((x1, y1, x2, y2))
            _, ocr = get_detector_and_ocr()
            text = ocr.recognize(crop)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"OCR 识别失败: {e}")
```

改为：

```python
    try:
        with Image.open(img_path) as img:
            x1, y1, x2, y2 = block.bbox
            crop = img.crop((x1, y1, x2, y2))
            _, ocr = get_detector_and_ocr()
            text = ocr.recognize(crop)
    # Image.open 可能抛 OSError/FileNotFoundError；ocr.recognize 可能抛 OCRError；
    # crop 可能抛 ValueError/TypeError（bbox 非法时）
    except (OCRError, OSError, ValueError, TypeError) as e:
        raise HTTPException(status_code=500, detail=f"OCR 识别失败: {e}")
```

**注意**：需在 blocks.py 顶部 import 区追加 OCRError。当前有 `from ...exceptions import ConfigError, MangaTranslatorError, TranslationError`，改为 `from ...exceptions import ConfigError, MangaTranslatorError, OCRError, TranslationError`。

- [ ] **3.2 修改 `manga_translator/web/routes/config.py:511` 字体测试异常类型**

当前（line 509-512）：

```python
    try:
        font = ImageFont.truetype(payload.path, 16)
    except Exception as e:
        return FontTestResponse(ok=False, error=f"{type(e).__name__}: {e}")
```

改为：

```python
    try:
        font = ImageFont.truetype(payload.path, 16)
    # ImageFont.truetype 可能抛 OSError(文件不可读/不是有效字体)、
    # ValueError(路径无效)；UnidentifiedImageError 是 OSError 子类已覆盖
    except (OSError, ValueError) as e:
        return FontTestResponse(ok=False, error=f"{type(e).__name__}: {e}")
```

### Step 4：运行测试验证通过

- [ ] **4.1 跑 Task 3 新增测试**

```bash
pytest -q --tb=line tests/web/test_routes_blocks.py::test_blocks_reocr_catches_specific_exceptions_not_bare_exception tests/web/test_routes_config.py::test_config_test_font_catches_specific_exceptions_not_bare_exception -v
```

预期：PASS。

- [ ] **4.2 跑 web 模块全量回归**

```bash
pytest -q --tb=line tests/web -v
```

预期：全部 PASS。重点验证：
- reocr 路由 500 行为不变
- test_font 路由错误响应行为不变

- [ ] **4.3 Grep 验证 web 层不再有 except Exception（runner.py 3 处合理例外除外）**

用 Grep 搜索 `except Exception` 在 `manga_translator/web/` 下应无结果。

### Step 5：提交

- [ ] **5.1 git add**

```bash
git add manga_translator/web/routes/blocks.py manga_translator/web/routes/config.py tests/web/test_routes_blocks.py tests/web/test_routes_config.py
```

- [ ] **5.2 git commit**

```bash
git commit -m "refactor(web): S1-5 web 层 2 处 except Exception 改为具体异常类型组合"
```

---

## Self-Review

### 1. Spec coverage

- **S1-5 except Exception 消除**：11 处全覆盖
  - 8 处改为具体异常类型组合（Task 1: 5 处 core + Task 3: 2 处 web + Task 2: 1 处 runner.py:459）✓
  - 3 处 runner.py 记录后 re-raise 合并冗余块 + 加注释标注为合理例外 ✓
- **决策点说明**：runner.py 3 处保留 except Exception 的理由已明确（记录后 re-raise 非吞异常，未预期异常不可枚举），合并冗余块减少代码重复 ✓

### 2. Placeholder scan

扫描全文无 TBD / TODO 等占位符。所有代码块均为完整可执行内容。

### 3. 异常类型组合合理性

- **ocr.py MangaOcr 初始化**：ImportError + OSError + RuntimeError + ValueError 覆盖 transformers 依赖缺失、模型文件问题、CUDA 失败、模型名无效 ✓
- **ocr.py manga-ocr 调用**：RuntimeError + ValueError + TypeError + AttributeError 覆盖 torch 推理失败、输入格式错误、类型不匹配、模型未加载 ✓
- **detector.py CTDTextDetector 初始化**：OSError + RuntimeError + ImportError + ValueError 覆盖模型文件、torch 加载、依赖缺失、参数无效 ✓
- **detector.py 下载重试**：urllib.error.URLError + OSError 覆盖网络错误、本地文件错误（URLError 是 OSError 子类，显式列出增强可读性）✓
- **detector.py 模型推理**：RuntimeError + ValueError + AttributeError 覆盖 torch 推理、输入形状、模型未加载 ✓
- **runner.py 批处理循环**：RuntimeError + OSError + ValueError + TypeError + KeyError + AttributeError 覆盖常见运行时异常，MemoryError 等严重异常不被吞 ✓
- **blocks.py reocr**：OCRError + OSError + ValueError + TypeError 覆盖 OCR 失败、文件问题、bbox 非法 ✓
- **config.py test_font**：OSError + ValueError 覆盖文件不可读、路径无效（UnidentifiedImageError 是 OSError 子类）✓

### 4. 风险检查

- **Task 1 风险**：具体异常类型组合可能遗漏某些底层库异常，导致未覆盖的异常直接传播（不被包装为 OCRError/DetectionError）。这是预期行为——未预期异常应暴露而非被包装。
- **Task 2 风险**：runner.py 3 处保留 except Exception 是 AGENTS.md 字面约定的例外，但有明确注释说明理由。合并冗余块减少了代码重复。
- **Task 3 风险**：blocks.py 需追加 OCRError import；config.py 无需额外 import（OSError/ValueError 是内置）。

---

## 执行交付

Plan 已保存到 `docs/superpowers/plans/2026-07-23-code-structure-optimization-s1-5.md`。

**执行方式：** Subagent-Driven（沿用 S1 模式）
- 每个 Task 派发独立 subagent 执行
- Task 间做两阶段 review（代码 + 测试）
- Task 1 完成并 review 通过后再派发 Task 2，以此类推

**S1-5 完成后验收：**
1. `grep -r "except Exception" manga_translator/core/` 无结果
2. `grep "except Exception" manga_translator/web/` 无结果
3. `grep "except Exception" manga_translator/pipeline/runner.py` 仅 3 处，且每处上方有 "AGENTS.md 合理例外" 注释
4. `grep "except MangaTranslatorError" manga_translator/pipeline/runner.py` 仅 1 处（process_all_leaves）
5. `pytest -q --tb=line tests/core tests/pipeline tests/web` 全部 PASS
6. `git status` 工作区干净（S1-5 三个 commit 已提交）
7. `grep "except Exception" manga_translator/ | wc -l` 从 11 降至 3（均为合理例外）

S1-5 验收通过后，再讨论 S1-3（巨型文件拆分）或 S2（代码质量 9 项）的后续批次。
