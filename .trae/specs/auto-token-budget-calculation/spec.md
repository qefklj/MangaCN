# 自动 Token 预算计算 Spec

## Why

V1.1 之前 `num_predict` / `chunk_input_budget` / `summary_reserve` 三个参数各自独立，配置脱钩：
- `MAX_OUTPUT_TOKENS=4096` 写死在 `translator.py`，与用户设置的 `context_size` 无关联
- `chunker.py` 用固定比例 0.8/0.6 分块，完全没考虑输出 token 占用
- 摘要预留 250 tokens 固定值，与上下文窗口大小无关

实际表现：8K 上下文用户只能用到 4K 输出（浪费），2K 上下文用户输出被截断（译文丢失），35 块漫画译文全失败的根因之一。

需要一套精准算法：用户设置 `context_size` 后，自动计算 `num_predict` / `chunk_input_budget` / `summary_budget` 并保存到 AppConfig，翻译时根据实际块数微调分块边界。

## What Changes

- 新增 `TokenCounterProtocol`（domain 层抽象）+ `AutoTokenizerCounter` / `RoughEstimateCounter`（infrastructure 层实现），符合 AGENTS.md 分层约定
- 新增 `TokenBudgetCalculator`（core/budget.py，纯算法无外部依赖）
- AppConfig 新增字段：`num_predict` / `chunk_input_budget` / `output_input_ratio` / `safety_margin_ratio`（算法结果与可调参数，持久化保存）
- Translator 改造：构造时通过依赖注入接收 TokenCounter，翻译时用实测 token 数微调分块边界
- Web 设置页：`context_size` 输入框旁加「保存并重算预算」按钮，触发算法重算
- 移除 `translator.py` 中写死的 `MAX_OUTPUT_TOKENS=4096`，改用 AppConfig 的 `num_predict`
- 移除 `chunker.py` 中写死的 `SUMMARY_RESERVE_TOKENS=250`，改用动态计算的 `summary_budget`

## Impact

- Affected specs: 无（独立新功能）
- Affected code:
  - `manga_translator/core/budget.py`（新增，纯算法 + Protocol）
  - `manga_translator/infrastructure/tokenizer_adapter.py`（新增，AutoTokenizer 实现）
  - `manga_translator/core/translator.py`（移除写死常量，改用 AppConfig + 注入 TokenCounter）
  - `manga_translator/core/chunker.py`（动态接收 summary_budget，使用 TokenCounter）
  - `manga_translator/config.py`（AppConfig 新字段）
  - `manga_translator/web/schemas.py`（ConfigResponse 暴露新字段）
  - `manga_translator/web/routes/config.py`（新增 POST /api/config/recalc-budget 端点，接受可选参数）
  - `manga_translator/web/templates/settings.html`（保存按钮 + 失败提示）
  - `manga_translator/web/static/app.js`（保存按钮逻辑 + 失败 toast）
  - `manga_translator/pipeline/translate.py`（传递预算参数 + TokenCounter）
  - `manga_translator/cli/main.py`（CLI 调用方适配新参数）

## ADDED Requirements

### Requirement: 分层架构 - TokenCounter 抽象与实现分离

系统 SHALL 按 AGENTS.md 分层约定，将 token 计数能力分离为 domain 层抽象 + infrastructure 层实现：

- `core/budget.py` 定义 `TokenCounterProtocol`（抽象接口）与 `TokenBudgetCalculator`（纯算法）
- `infrastructure/tokenizer_adapter.py` 实现两个具体类：
  - `AutoTokenizerCounter`：使用 `transformers.AutoTokenizer` 精确计数
  - `RoughEstimateCounter`：CJK 1字符≈1 token，ASCII 4字符≈1 token
- core 层不直接 import transformers，通过 Protocol 解耦

#### Scenario: AutoTokenizer 可用时精确计数

- **WHEN** infrastructure 层尝试加载 AutoTokenizer 成功
- **THEN** `AutoTokenizerCounter` 实例注入到 Translator
- **AND** 翻译时每块 token 数用精确计数
- **AND** `tokenizer_available: true` 标记返回给 UI

#### Scenario: AutoTokenizer 不可用时回退

- **WHEN** AutoTokenizer 加载失败（模型未下载、网络超时、不支持的模型名）
- **THEN** 回退到 `RoughEstimateCounter`
- **AND** 在返回结果中标记 `tokenizer_available: false`
- **AND** 前端 toast 警告「精确 tokenizer 不可用，使用粗略估算，建议预下载模型」
- **AND** 不阻断计算流程
- **AND** 异常捕获必须用具体异常类型（`OSError` / `httpx.NetworkError` / `ValueError` / `EnvironmentError`），禁止 `except Exception`

### Requirement: Token 预算自动计算

系统 SHALL 在用户保存 `context_size` 时，按以下算法自动计算 token 预算三件套并保存到 AppConfig：
- `num_predict`（最大输出 token 数）
- `chunk_input_budget`（单 chunk 输入 token 上限）
- `summary_budget`（前文摘要 token 预算，翻译时按预期 chunk 数阶梯递增）

#### Scenario: context_size 变更触发重算

- **WHEN** 用户在设置页修改 `context_size` 并点击「保存并重算预算」按钮
- **THEN** 前端先 PUT 新 context_size 到后端，再 POST `/api/config/recalc-budget`
- **AND** 后端调用 `TokenBudgetCalculator.calculate()`，使用注入的 TokenCounter 精确计算 prompt 模板开销
- **AND** 计算结果写入 AppConfig 的 `num_predict` / `chunk_input_budget` 字段
- **AND** 返回 200 + 计算明细（prompt_overhead / safety_margin / chunk_input_budget / num_predict / tokenizer_available）
- **AND** 前端显示计算结果摘要 toast

#### Scenario: AutoTokenizer 加载失败时回退

- **WHEN** AutoTokenizer 加载失败
- **THEN** 系统回退到 `RoughEstimateCounter`（CJK 1字符≈1 token，ASCII 4字符≈1 token）
- **AND** 在返回结果中标记 `tokenizer_available: false`
- **AND** 前端 toast 警告「精确 tokenizer 不可用，使用粗略估算，建议预下载模型」
- **AND** 不阻断计算流程

#### Scenario: 计算失败时返回错误

- **WHEN** 计算过程中抛异常（如 context_size 过小导致 available < 256）
- **THEN** 返回 400 + 错误详情
- **AND** 前端 toast 显示错误信息，AppConfig 不写入

### Requirement: 预算公式（含 JSON 包装开销）

系统 SHALL 按以下公式计算 token 预算：

```
safety_margin = floor(context_size × safety_margin_ratio)    # 默认 0.10
prompt_overhead = TokenCounter.count(TRANSLATION_SYSTEM) + TokenCounter.count(TRANSLATION_PROMPT_TEMPLATE 空 payload)
available = context_size - prompt_overhead - safety_margin
# 输出/输入比默认 1.2（日译中译文通常短于原文，1.2 留 JSON 包装余量）
# 1.15 系数补偿输出侧每块 JSON 包装开销（约 15-20 token/块）
chunk_input_budget = floor(available / (1 + output_input_ratio))
num_predict = floor(chunk_input_budget × output_input_ratio × 1.15)
```

边界条件：
- `available < 256` 时抛 `ConfigError("context_size 过小，available < 256，建议增大 context_size")`
- `context_size < 1024` 时抛 `ConfigError("context_size 过小，建议 ≥ 1024")`

#### Scenario: 8K 上下文默认参数计算

- **WHEN** context_size=8192, output_input_ratio=1.2, safety_margin_ratio=0.10
- **THEN** safety_margin=819, prompt_overhead≈110, available≈7263
- **AND** chunk_input_budget≈3301, num_predict≈4560（含 1.15 JSON 开销补偿）
- **AND** 足以单 chunk 处理约 65 块漫画对白

#### Scenario: 4K 上下文默认参数计算

- **WHEN** context_size=4096, output_input_ratio=1.2, safety_margin_ratio=0.10
- **THEN** safety_margin=409, prompt_overhead≈110, available≈3577
- **AND** chunk_input_budget≈1625, num_predict≈2243
- **AND** 足以单 chunk 处理约 30 块漫画对白

#### Scenario: 2K 上下文默认参数计算

- **WHEN** context_size=2048, output_input_ratio=1.2, safety_margin_ratio=0.10
- **THEN** safety_margin=204, prompt_overhead≈110, available≈1734
- **AND** chunk_input_budget≈788, num_predict≈1087
- **AND** 足以单 chunk 处理约 15 块漫画对白

### Requirement: 翻译时实测微调分块

系统 SHALL 在每次翻译时，用 TokenCounter 实测每个块的 token 数，并根据实际块数动态调整 `summary_budget`：

```
total_input_tokens = sum(TokenCounter.count(block.id) + TokenCounter.count(block.text) + 20 for block in blocks)
expected_chunk_count = ceil(total_input_tokens / chunk_input_budget)
summary_budget = 0  if expected_chunk_count <= 1
summary_budget = 200 if expected_chunk_count <= 3
summary_budget = 400 if expected_chunk_count >= 4
effective_input_budget = chunk_input_budget - summary_budget
贪心分块：每块 input <= effective_input_budget
```

#### Scenario: 单 chunk 翻译无摘要开销

- **WHEN** 总输入 token <= chunk_input_budget，预期 chunk_count=1
- **THEN** summary_budget=0，effective_input_budget=chunk_input_budget
- **AND** 不调用 summarize，节省一次 LLM 调用

#### Scenario: 多 chunk 翻译递增摘要预算

- **WHEN** 总输入 token 远超 chunk_input_budget，预期 chunk_count=5
- **THEN** summary_budget=400，effective_input_budget=chunk_input_budget - 400
- **AND** 每 chunk 翻译后生成摘要，传给下一个 chunk

### Requirement: summarize 调用使用独立 num_predict

系统 SHALL 在 `summarize()` 调用时传入独立的 `num_predict_override`，避免占用翻译的大额输出预算：

- `_call_ollama` 新增可选参数 `num_predict_override: int | None = None`
- `summarize()` 传入 `num_predict_override=summary_budget`（如 400）
- 翻译调用不传 override，使用 AppConfig 的 `num_predict`

#### Scenario: 摘要调用使用小 num_predict

- **WHEN** 调用 summarize 生成前文摘要
- **THEN** Ollama options.num_predict 使用 summary_budget（如 400）
- **AND** 不使用翻译的大额 num_predict（如 4560）

### Requirement: API 端点接受可选参数

`POST /api/config/recalc-budget` SHALL 接受可选 body 参数，避免「改了没保存就重算」的 UX 陷阱：

```json
{
  "context_size": 8192,           // 可选，未传则用 AppConfig 当前值
  "output_input_ratio": 1.2,      // 可选
  "safety_margin_ratio": 0.10     // 可选
}
```

#### Scenario: 端点接受新 context_size

- **WHEN** 前端 POST `{context_size: 8192}` 到 recalc-budget
- **THEN** 后端用传入的 context_size 计算，而非 AppConfig 旧值
- **AND** 计算结果与新 context_size 一起写入 AppConfig

#### Scenario: 端点不接受 body 时用当前配置

- **WHEN** 前端 POST 空 body 到 recalc-budget
- **THEN** 后端用 AppConfig 当前的 context_size / ratio / margin 计算

## MODIFIED Requirements

### Requirement: AppConfig 配置字段

AppConfig 新增以下字段（持久化保存，便于调试与显式控制）：

| 字段 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `num_predict` | int | 0 | 最大输出 token 数（0 表示未计算，使用动态兜底） |
| `chunk_input_budget` | int | 0 | 单 chunk 输入 token 上限（0 表示未计算，使用动态兜底） |
| `output_input_ratio` | float | 1.2 | 输出/输入 token 预算比（日译中译文通常短于原文） |
| `safety_margin_ratio` | float | 0.10 | 安全余量占 context_size 的比例 |

#### Scenario: 旧配置兼容

- **WHEN** 加载无新字段的旧 manga_translator.toml
- **THEN** 新字段使用默认值（num_predict=0, chunk_input_budget=0, output_input_ratio=1.2, safety_margin_ratio=0.10）
- **AND** 翻译时检测到 num_predict=0 自动用动态兜底值

### Requirement: 翻译流程使用动态预算

Translator.translate_batch 与 split_chunks 改造：

- `Translator.__init__` 接收 `num_predict` / `chunk_input_budget` / `token_counter: TokenCounterProtocol`
- `split_chunks` 接收 `chunk_input_budget` / `summary_budget` / `token_counter` 替代固定比例
- `Translator._call_ollama` 的 `options.num_predict` 使用 AppConfig 中的 `num_predict`
- `Translator._call_ollama` 新增 `num_predict_override` 参数供 summarize 使用
- TokenCounter 在 Translator 构造时注入，进程内缓存

#### Scenario: AppConfig 中 num_predict 已设置

- **WHEN** AppConfig.num_predict > 0
- **THEN** Translator 使用该值作为 Ollama options.num_predict
- **AND** split_chunks 使用 AppConfig.chunk_input_budget 作为分块阈值

#### Scenario: AppConfig 中 num_predict 未设置（=0）动态兜底

- **WHEN** AppConfig.num_predict == 0（旧配置或未触发计算）
- **THEN** Translator 使用动态兜底值 `min(4096, context_size // 2)`
- **AND** split_chunks 使用动态兜底值 `floor(context_size × 0.4)`
- **AND** 日志 warning「token 预算未计算，使用动态兜底值，建议在设置页保存 context_size 触发重算」

## REMOVED Requirements

### Requirement: 写死的 MAX_OUTPUT_TOKENS 常量

**Reason**: 与 context_size 脱钩，无法适应不同上下文窗口大小
**Migration**: 改用 AppConfig.num_predict，旧配置无该字段时动态兜底为 `min(4096, context_size // 2)`

### Requirement: chunker 固定比例分块

**Reason**: 完全没考虑输出 token 占用，导致 35 块漫画译文截断
**Migration**: 改用 chunk_input_budget（按 output_input_ratio 计算）+ 动态 summary_budget

### Requirement: BudgetResult.expected_chunk_count 字段

**Reason**: calculate() 在用户保存 context_size 时触发，此时无待翻译文本，无法计算 total_input_tokens，expected_chunk_count 语义矛盾
**Migration**: 从 BudgetResult 移除该字段，只在翻译时由 pipeline 层基于实际块数计算
