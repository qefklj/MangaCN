# 自动修复 chat template 设计

日期：2026-07-22

## 背景

用户使用第三方 GGUF 模型（如 `zfujicute/OmniCoder-Qwen3.5-9B-Claude-4.6-Opus-Uncensored-v2-GGUF:latest`）时，模型内嵌的 chat template 含复杂 Jinja2 语法（`raise_exception`、`content.startswith` 等 CallExpression），Ollama 无法生成解析器，`/api/chat` 返回 400 + "Unable to generate parser for this template"。

当前已通过回退到 `/api/generate`（raw prompt 模式）绕过，但 raw prompt 不走 chat template，缺少特殊 token（如 `<|im_start|>`）分隔角色，可能影响翻译质量。

## 方案

检测到 template 解析失败时，自动用标准 ChatML Modelfile 创建修复版模型，后续走标准 `/api/chat` 保证质量。

## 流程

1. `_call_ollama` 调用 `/api/chat` → 返回 400 + "generate parser"
2. 检查 `self._chatml_fixed_model`：
   - **None**：调用 `_ensure_chatml_fixed_model()` 创建修复版 → 赋值缓存
   - **有值**：直接用修复版模型名
3. 用修复版模型重试 `/api/chat`
4. 修复版仍失败 → 回退到 `/api/generate`（现有逻辑保底）

## 修复版模型创建

### 命名
`{清洗后的模型名}-chatml-fixed`
- 去掉 `:latest` 等 tag 后缀
- `/` 替换为 `-`，转小写
- 截断到 50 字符

### Modelfile 内容（标准 Qwen3 ChatML）
```
FROM {原模型名}
TEMPLATE """{{ if .System }}<|im_start|>system
{{ .System }}<|im_end|>
{{ end }}{{ if .Prompt }}<|im_start|>user
{{ .Prompt }}<|im_end|>
{{ end }}<|im_start|>assistant
"""
```

### 创建方式
`subprocess.run(["ollama", "create", name, "-f", modelfile_path], timeout=60)`
- 用 `tempfile.NamedTemporaryFile` 写 Modelfile，用完即删
- 超时 60 秒（ollama create 只写 manifest，不重新量化，很快）

## 缓存
- `self._chatml_fixed_model: str | None = None`（实例级）
- 首次创建后赋值，后续复用，不重复创建

## 错误处理
- `ollama` CLI 不在 PATH → `FileNotFoundError`，回退 `/api/generate`
- `ollama create` 超时 → `subprocess.TimeoutExpired`，回退 `/api/generate`
- 修复版 `/api/chat` 仍 400 → 回退 `/api/generate`
- 所有回退打 WARNING 日志，不抛异常

## 影响文件
- `manga_translator/core/translator.py`：`__init__` + `_call_ollama` + 新增 `_ensure_chatml_fixed_model` / `_create_chatml_fixed_model`
- `tests/core/test_translator.py`：新增测试覆盖创建逻辑和回退

## 测试
- `test_ensure_chatml_fixed_model_creates_model_on_template_error`
- `test_ensure_chatml_fixed_model_caches_after_first_creation`
- `test_call_ollama_falls_back_to_generate_when_create_fails`
- `test_clean_model_name_for_ollama_create`
