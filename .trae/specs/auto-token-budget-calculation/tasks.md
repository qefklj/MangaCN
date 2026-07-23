# Tasks

- [x] Task 1: 创建 TokenCounter 抽象与实现（分层架构）
  - [x] SubTask 1.1: `manga_translator/core/budget.py` 定义 `TokenCounterProtocol`（抽象基类，含 `count(text: str) -> int` 方法）
  - [x] SubTask 1.2: `manga_translator/core/budget.py` 定义 `RoughEstimateCounter`（CJK 1字符≈1 token，ASCII 4字符≈1 token，纯算法无依赖）
  - [x] SubTask 1.3: 新建 `manga_translator/infrastructure/__init__.py` 与 `manga_translator/infrastructure/tokenizer_adapter.py`
  - [x] SubTask 1.4: `tokenizer_adapter.py` 实现 `AutoTokenizerCounter`：构造时接收 model_name，懒加载 `transformers.AutoTokenizer`，进程内缓存
  - [x] SubTask 1.5: `AutoTokenizerCounter` 加载失败时只捕获具体异常（`OSError` / `httpx.NetworkError` / `ValueError` / `EnvironmentError`），禁止 `except Exception`
  - [x] SubTask 1.6: 单元测试 `tests/core/test_budget.py`：RoughEstimateCounter 计数正确性 + AutoTokenizerCounter 加载失败回退

- [x] Task 2: 创建 TokenBudgetCalculator 纯算法
  - [x] SubTask 2.1: `core/budget.py` 实现 `BudgetResult` dataclass（prompt_overhead / safety_margin / chunk_input_budget / num_predict / tokenizer_available，不含 expected_chunk_count）
  - [x] SubTask 2.2: 实现 `TokenBudgetCalculator.calculate(context_size, output_input_ratio, safety_margin_ratio, token_counter, prompt_system, prompt_template) -> BudgetResult`
  - [x] SubTask 2.3: 公式实现：含 1.15 JSON 开销补偿系数
  - [x] SubTask 2.4: 边界检查：`context_size < 1024` 抛 ConfigError；`available < 256` 抛 ConfigError
  - [x] SubTask 2.5: 单元测试：8K/4K/2K/128K 默认参数计算 + ratio 极端值（0.1/10.0）+ 边界异常 + AutoTokenizer 不可用回退

- [x] Task 3: 扩展 AppConfig 字段
  - [x] SubTask 3.1: `manga_translator/config.py` AppConfig 新增 4 个字段：`num_predict: int = 0` / `chunk_input_budget: int = 0` / `output_input_ratio: float = 1.2` / `safety_margin_ratio: float = 0.10`
  - [x] SubTask 3.2: 验证 `to_dict()` / `_dict_to_config()` 正确处理新字段
  - [x] SubTask 3.3: 单元测试 `tests/test_config.py`：旧 TOML 无新字段时加载默认值 + 新字段持久化往返 + ratio/margin 异常值处理

- [x] Task 4: 改造 Translator 使用动态预算与依赖注入
  - [x] SubTask 4.1: `Translator.__init__` 新增参数 `num_predict: int = 0` / `chunk_input_budget: int = 0` / `token_counter: TokenCounterProtocol | None = None`
  - [x] SubTask 4.2: 移除 `translator.py` 中写死的 `MAX_OUTPUT_TOKENS=4096`，改用实例属性 `self._num_predict`（=0 时动态兜底 `min(4096, context_size // 2)`）
  - [x] SubTask 4.3: `chunk_input_budget=0` 时动态兜底 `floor(context_size × 0.4)`
  - [x] SubTask 4.4: `_call_ollama` 的 `options.num_predict` 改用 `self._num_predict`
  - [x] SubTask 4.5: `_call_ollama` 新增 `num_predict_override: int | None = None` 参数
  - [x] SubTask 4.6: `summarize()` 调用 `_call_ollama` 时传入 `num_predict_override=summary_budget`
  - [x] SubTask 4.7: `token_counter` 为 None 时默认用 `RoughEstimateCounter()`
  - [x] SubTask 4.8: `translate_batch` 用 token_counter 实测每块 token 数
  - [x] SubTask 4.9: 单元测试：num_predict=0 动态兜底 + num_predict>0 用配置值 + AutoTokenizer 不可用不阻断 + summarize 使用 override + 4K/8K 兜底值正确性

- [x] Task 5: 改造 chunker 使用动态预算
  - [x] SubTask 5.1: `split_chunks` 签名改为接收 `chunk_input_budget: int` / `summary_budget: int` / `token_counter: TokenCounterProtocol` 替代 `context_size: int`
  - [x] SubTask 5.2: 移除 `SINGLE_CHUNK_RATIO` / `MULTI_CHUNK_RATIO` / `SUMMARY_RESERVE_TOKENS` / `PROMPT_OVERHEAD_TOKENS` 常量（已移到 budget 模块）
  - [x] SubTask 5.3: 保留 `estimate_tokens` / `estimate_blocks_tokens` 作为 `RoughEstimateCounter` 的内部实现
  - [x] SubTask 5.4: 单元测试：单 chunk summary_budget=0 + 多 chunk summary_budget=400 + chunk_input_budget=0 时兜底 + 三档边界（chunk_count=1/3/4）

- [x] Task 6: pipeline 层串联预算参数
  - [x] SubTask 6.1: `pipeline/translate.py` 的 `translate_stage` 从 AppConfig 读取 num_predict / chunk_input_budget / output_input_ratio / safety_margin_ratio
  - [x] SubTask 6.2: `translate_stage` 构造 TokenCounter：尝试 AutoTokenizerCounter（model_name 来自 AppConfig.manga_ocr_model 或 ollama_model），失败回退 RoughEstimateCounter
  - [x] SubTask 6.3: `translate_stage` 计算总输入 token 后动态算 `summary_budget`（0/200/400 阶梯），传给 `split_chunks`
  - [x] SubTask 6.4: `Translator` 构造时传递预算参数与 TokenCounter
  - [x] SubTask 6.5: 集成测试：完整翻译流程使用动态预算不报错

- [x] Task 7: CLI 调用方适配
  - [x] SubTask 7.1: `cli/main.py` 中翻译命令从 AppConfig 读取预算参数传给 `translate_stage`
  - [x] SubTask 7.2: 单元测试：CLI 翻译命令使用动态预算

- [x] Task 8: Web API 端点
  - [x] SubTask 8.1: `web/schemas.py` ConfigResponse 暴露 4 个新字段
  - [x] SubTask 8.2: `web/schemas.py` 新增 `RecalcBudgetRequest`（context_size / output_input_ratio / safety_margin_ratio 均为 Optional）
  - [x] SubTask 8.3: `web/schemas.py` 新增 `RecalcBudgetResponse`（prompt_overhead / safety_margin / chunk_input_budget / num_predict / tokenizer_available）
  - [x] SubTask 8.4: `web/routes/config.py` 新增 `POST /api/config/recalc-budget` 端点：接受可选 body，调用 `TokenBudgetCalculator.calculate()`，写入 AppConfig，返回 RecalcBudgetResponse
  - [x] SubTask 8.5: 端点失败时返回 400 + 错误详情
  - [x] SubTask 8.6: 端点测试：成功计算 + AutoTokenizer 不可用回退 + context_size 过小 400 + 接受可选参数 + 空 body 用当前配置

- [x] Task 9: Web 前端 UI
  - [x] SubTask 9.1: `settings.html` 在 context_size 输入框旁加「保存并重算预算」按钮
  - [x] SubTask 9.2: `app.js` 新增 `recalcBudget()` 函数：先 PUT context_size，再 POST /api/config/recalc-budget
  - [x] SubTask 9.3: 成功时显示计算明细 toast（chunk_input_budget / num_predict / tokenizer_available）
  - [x] SubTask 9.4: 失败时显示错误 toast
  - [x] SubTask 9.5: tokenizer_available=false 时显示警告 toast
  - [x] SubTask 9.6: 前端测试：按钮点击触发请求 + 成功 toast + 失败 toast + 警告 toast

- [x] Task 10: 文档与回归测试
  - [x] SubTask 10.1: 更新 README.md：说明 token 预算自动计算机制 + 设置页保存按钮 + 公式说明
  - [x] SubTask 10.2: 运行完整测试套件确保 0 失败
  - [x] SubTask 10.3: 验证旧配置（无新字段）加载不报错
  - [x] SubTask 10.4: 补充测试：128K 大上下文不溢出 + ratio 极端值不崩溃 + summary 三档边界 + tokenizer 误差对比

# Task Dependencies

- Task 2 依赖 Task 1（budget 模块依赖 TokenCounterProtocol）
- Task 3 独立（AppConfig 字段扩展）
- Task 4 依赖 Task 1 + Task 2 + Task 3（Translator 使用 TokenCounter + BudgetResult + AppConfig 字段）
- Task 5 依赖 Task 1（chunker 使用 TokenCounterProtocol）
- Task 6 依赖 Task 4 + Task 5（pipeline 串联 Translator 与 chunker）
- Task 7 依赖 Task 6（CLI 调用 translate_stage）
- Task 8 依赖 Task 2 + Task 3（API 端点调用 budget 模块，写入 AppConfig）
- Task 9 依赖 Task 8（前端调用 API 端点）
- Task 10 依赖所有前置任务
