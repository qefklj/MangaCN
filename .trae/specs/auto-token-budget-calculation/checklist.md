- [x] Task 1: TokenCounter 抽象与实现（分层架构）
  - [x] `core/budget.py` 定义 `TokenCounterProtocol`（抽象基类，含 `count(text: str) -> int`）
  - [x] `core/budget.py` 定义 `RoughEstimateCounter`（CJK 1字符≈1 token，ASCII 4字符≈1 token，纯算法无依赖）
  - [x] 新建 `infrastructure/__init__.py` 与 `infrastructure/tokenizer_adapter.py`
  - [x] `AutoTokenizerCounter`：构造时接收 model_name，懒加载 `transformers.AutoTokenizer`，进程内缓存
  - [x] `AutoTokenizerCounter` 加载失败时只捕获具体异常（`OSError` / `httpx.NetworkError` / `ValueError` / `EnvironmentError`），禁止 `except Exception`
  - [x] `tests/core/test_budget.py`：RoughEstimateCounter 计数正确性 + AutoTokenizerCounter 加载失败回退

- [x] Task 2: TokenBudgetCalculator 纯算法
  - [x] `BudgetResult` dataclass（prompt_overhead / safety_margin / chunk_input_budget / num_predict / tokenizer_available，不含 expected_chunk_count）
  - [x] `TokenBudgetCalculator.calculate()` 函数：接收 context_size / ratio / margin / token_counter / prompt_system / prompt_template
  - [x] 公式实现：含 1.15 JSON 开销补偿系数
  - [x] 边界检查：context_size < 1024 抛 ConfigError；available < 256 抛 ConfigError
  - [x] 测试：8K/4K/2K/128K 默认参数 + ratio 极端值（0.1/10.0）+ 边界异常 + AutoTokenizer 不可用回退

- [x] Task 3: AppConfig 字段扩展
  - [x] AppConfig 新增 `num_predict: int = 0` / `chunk_input_budget: int = 0` / `output_input_ratio: float = 1.2` / `safety_margin_ratio: float = 0.10`
  - [x] `to_dict()` / `_dict_to_config()` 正确处理新字段
  - [x] 旧 TOML 无新字段时加载默认值不报错
  - [x] 测试：旧 TOML 兼容 + 持久化往返 + ratio/margin 异常值

- [x] Task 4: Translator 改造
  - [x] `__init__` 新增参数 `num_predict` / `chunk_input_budget` / `token_counter: TokenCounterProtocol | None`
  - [x] 移除写死 `MAX_OUTPUT_TOKENS=4096`，改用实例属性（=0 时动态兜底 `min(4096, context_size // 2)`）
  - [x] `chunk_input_budget=0` 时动态兜底 `floor(context_size × 0.4)`
  - [x] `_call_ollama` 的 `options.num_predict` 使用实例属性
  - [x] `_call_ollama` 新增 `num_predict_override: int | None = None` 参数
  - [x] `summarize()` 传入 `num_predict_override=summary_budget`
  - [x] `token_counter` 为 None 时默认用 `RoughEstimateCounter()`
  - [x] `translate_batch` 用 token_counter 实测每块 token 数
  - [x] 测试：num_predict=0 动态兜底 + num_predict>0 用配置值 + AutoTokenizer 不可用不阻断 + summarize 使用 override + 4K/8K 兜底值正确性

- [x] Task 5: chunker 改造
  - [x] `split_chunks` 签名改为接收 `chunk_input_budget` / `summary_budget` / `token_counter` 替代 `context_size`
  - [x] 移除 SINGLE_CHUNK_RATIO / MULTI_CHUNK_RATIO / SUMMARY_RESERVE_TOKENS / PROMPT_OVERHEAD_TOKENS 常量
  - [x] 保留 `estimate_tokens` / `estimate_blocks_tokens` 作为 `RoughEstimateCounter` 内部实现
  - [x] 测试：单 chunk summary_budget=0 + 多 chunk summary_budget=400 + chunk_input_budget=0 兜底 + 三档边界（chunk_count=1/3/4）

- [x] Task 6: pipeline 串联预算参数
  - [x] `translate_stage` 从 AppConfig 读取 num_predict / chunk_input_budget / output_input_ratio / safety_margin_ratio
  - [x] 构造 TokenCounter：尝试 AutoTokenizerCounter，失败回退 RoughEstimateCounter
  - [x] 计算总输入 token 后动态算 summary_budget（0/200/400 阶梯）传给 split_chunks
  - [x] Translator 构造时传递预算参数与 TokenCounter
  - [x] 集成测试：完整翻译流程使用动态预算不报错

- [x] Task 7: CLI 调用方适配
  - [x] `cli/main.py` 翻译命令从 AppConfig 读取预算参数传给 `translate_stage`
  - [x] 单元测试：CLI 翻译命令使用动态预算

- [x] Task 8: Web API 端点
  - [x] ConfigResponse 暴露 4 个新字段
  - [x] `RecalcBudgetRequest`（context_size / output_input_ratio / safety_margin_ratio 均为 Optional）
  - [x] `RecalcBudgetResponse`（prompt_overhead / safety_margin / chunk_input_budget / num_predict / tokenizer_available）
  - [x] `POST /api/config/recalc-budget` 端点：接受可选 body，调用 calculate()，写入 AppConfig，返回 RecalcBudgetResponse
  - [x] 端点失败时返回 400 + 错误详情
  - [x] 端点测试：成功计算 + AutoTokenizer 不可用回退 + context_size 过小 400 + 接受可选参数 + 空 body 用当前配置

- [x] Task 9: Web 前端 UI
  - [x] `settings.html` context_size 输入框旁加「保存并重算预算」按钮
  - [x] `app.js` `recalcBudget()` 函数：先 PUT context_size，再 POST /api/config/recalc-budget
  - [x] 成功时显示计算明细 toast（chunk_input_budget / num_predict / tokenizer_available）
  - [x] 失败时显示错误 toast
  - [x] tokenizer_available=false 时显示警告 toast
  - [x] 前端测试：按钮点击触发请求 + 成功/失败/警告 toast

- [x] Task 10: 文档与回归
  - [x] README.md 更新 token 预算自动计算机制说明 + 公式说明
  - [x] 完整测试套件 0 失败
  - [x] 旧配置加载不报错验证
  - [x] 补充测试：128K 大上下文 + ratio 极端值 + summary 三档边界 + tokenizer 误差对比

- [x] 用户验收检查点
  - [x] 设置页修改 context_size 后点击「保存并重算预算」，toast 显示计算明细
  - [x] AutoTokenizer 不可用时 toast 警告但仍保存粗略估算结果
  - [x] 翻译 35 块漫画不再截断（输出 token 充足）
  - [x] 8K 上下文单 chunk 可处理 65+ 块
  - [x] 4K 上下文单 chunk 可处理 30+ 块
  - [x] summarize 调用使用小 num_predict，不占用翻译大额预算
  - [x] 旧 manga_translator.toml 加载不报错，num_predict=0 时动态兜底
  - [x] API 端点接受可选参数（context_size/ratio/margin）
