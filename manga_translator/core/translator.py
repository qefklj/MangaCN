"""Ollama 翻译后端与工厂函数。

共享抽象（``TranslatorBackend``、重试逻辑、prompt 模板）已移至
``translation_base.py``，供 ``api_translator.py`` 无环引用。

负责：
    - 提供 ``OllamaTranslator``（本地 Ollama /api/chat）
    - 提供 ``create_translator`` 工厂，根据 ``AppConfig`` 选择后端
    - 翻译批量文字块（日文 → 简中）
    - 生成前文摘要（用于下一块的上下文）

不关心图像，只处理文本。
"""
from __future__ import annotations

import json
import logging
import math
from typing import Any

import httpx

from ..config import AppConfig
from ..exceptions import ConfigError, OllamaConnectionError, TranslationError
from .api_translator import OpenAICompatibleTranslator
from .budget import (
    CHUNK_INPUT_BUDGET_RATIO,
    NUM_PREDICT_RATIO,
    RoughEstimateCounter,
    TokenCounterProtocol,
)
from .chunker import Chunk
from .translation_base import (
    DEFAULT_TIMEOUT,
    INITIAL_BACKOFF,
    MAX_RETRIES,
    ManagedHttpClient,
    SUMMARY_PROMPT_TEMPLATE,
    SUMMARY_SYSTEM,
    SUMMARY_TEMPERATURE,
    TRANSLATION_PROMPT_TEMPLATE,
    TRANSLATION_SYSTEM,
    TRANSLATION_TEMPERATURE,
    TranslatorBackend,
    _build_payload,
    _parse_translation_json,
    call_with_retry,
)

logger = logging.getLogger(__name__)

# 每块在 prompt 中以 {"id": "...", "text": "..."} 形式存在的 JSON 结构开销（与 chunker 对齐）
BLOCK_JSON_OVERHEAD_TOKENS = 20


class OllamaTranslator(ManagedHttpClient):
    """Ollama 翻译客户端。

    一次构造，多次调用 translate_batch / summarize。
    token 预算在构造时按 context_size 固定比例一次性计算：
        - num_predict = floor(context_size * NUM_PREDICT_RATIO)
        - chunk_input_budget = floor(context_size * CHUNK_INPUT_BUDGET_RATIO)
    """

    def __init__(
        self,
        ollama_url: str = "http://localhost:11434",
        model: str = "qwen2.5:7b",
        timeout: float = DEFAULT_TIMEOUT,
        context_size: int = 4096,
        token_counter: TokenCounterProtocol | None = None,
        health_check_timeout: float = 5.0,
        think_mode: bool = False,  # V1.19.0
        translation_timeout: float = 120.0,  # V1.19.0
        token_base_overhead: int = 10,  # V1.19.2：qwen3.5 实测固定开销 9-11 token
        # V2.1.0：LLM 预设参数
        llm_system_prompt: str = TRANSLATION_SYSTEM,
        llm_user_prompt_template: str = TRANSLATION_PROMPT_TEMPLATE,
        llm_temperature: float = TRANSLATION_TEMPERATURE,
        llm_top_p: float = 0.9,
        llm_top_k: int = 40,
        llm_repeat_penalty: float = 1.1,
        llm_seed: int = 0,
        llm_summary_system_prompt: str = SUMMARY_SYSTEM,
        llm_summary_temperature: float = SUMMARY_TEMPERATURE,
    ):
        """构造 Ollama 翻译客户端。

        Args:
            ollama_url: Ollama 服务地址。
            model: 模型名称。
            timeout: 请求超时（秒）（保留向后兼容，实际使用 translation_timeout）。
            context_size: 模型上下文窗口大小（token 数），用于按固定比例计算
                num_predict 与 chunk_input_budget。
            token_counter: token 计数器（实现 ``TokenCounterProtocol``）。
                为 None 时默认使用 ``RoughEstimateCounter``（含 ``token_base_overhead``）。
            health_check_timeout: 健康检查请求超时（秒）。
            think_mode: 实例默认思考模式（V1.19.0）。
            translation_timeout: 实际翻译请求超时（秒，V1.19.0）。
            token_base_overhead: 模型 chat template 固定 token 开销（V1.19.2）。
                默认 10（qwen3.5 实测 9-11 token）。仅当 ``token_counter`` 为 None 时生效；
                外部注入 counter 时由注入方决定是否含 overhead。
            llm_system_prompt: 翻译系统提示词（V2.1.0）。
            llm_user_prompt_template: 翻译用户提示词模板（V2.1.0）。
            llm_temperature: 翻译温度（V2.1.0）。
            llm_top_p: top_p 采样参数（V2.1.0）。
            llm_top_k: top_k 采样参数（V2.1.0）。
            llm_repeat_penalty: 重复惩罚系数（V2.1.0）。
            llm_seed: 随机种子，0=随机（V2.1.0）。
            llm_summary_system_prompt: 摘要系统提示词（V2.1.0）。
            llm_summary_temperature: 摘要温度（V2.1.0）。
        """
        ManagedHttpClient.__init__(self, timeout=translation_timeout)
        self._url = ollama_url.rstrip("/")
        self._model = model
        self._context_size = context_size
        # V1.19.0：实例默认思考模式
        self._think_mode = think_mode
        # 一次性全局计算 token 预算（固定比例，无运行时动态计算）
        self._num_predict = math.floor(context_size * NUM_PREDICT_RATIO)
        self._chunk_input_budget = math.floor(context_size * CHUNK_INPUT_BUDGET_RATIO)
        # V1.19.2：token_counter 为 None 时用默认 counter（含 base_overhead）
        # 外部注入 counter 时尊重注入方配置，不覆盖 base_overhead
        self._token_counter = (
            token_counter if token_counter is not None
            else RoughEstimateCounter(base_overhead=token_base_overhead)
        )
        # S2-9：连接测试超时，由 create_translator 从 config.http_timeout 传入
        self._health_check_timeout = health_check_timeout
        # V2.1.0：LLM 预设参数
        self._llm_system_prompt = llm_system_prompt
        self._llm_user_prompt_template = llm_user_prompt_template
        self._llm_temperature = llm_temperature
        self._llm_top_p = llm_top_p
        self._llm_top_k = llm_top_k
        self._llm_repeat_penalty = llm_repeat_penalty
        self._llm_seed = llm_seed
        self._llm_summary_system_prompt = llm_summary_system_prompt
        self._llm_summary_temperature = llm_summary_temperature

    def health_check(self) -> bool:
        """检查 Ollama 服务是否可达。"""
        try:
            resp = self._ensure_client().get(
                f"{self._url}/api/tags", timeout=self._health_check_timeout
            )
            return resp.status_code == 200
        except (httpx.ConnectError, httpx.TimeoutException, httpx.HTTPError) as e:
            logger.warning("Ollama 不可达: %s", e)
            return False

    def list_models(self) -> list[str]:
        """获取 Ollama 可用模型列表。

        S2-7：供 config.py 的 ollama-models / test-translation-backend 端点复用，
        消除路由层直接调用 httpx.get 的需求。失败抛 httpx.HTTPError 由调用方捕获。
        """
        resp = self._ensure_client().get(
            f"{self._url}/api/tags", timeout=self._health_check_timeout
        )
        resp.raise_for_status()
        return [m.get("name", "") for m in resp.json().get("models", [])]

    def translate_batch(
        self,
        chunk: Chunk,
        previous_summary: str = "",
        *,
        think_mode: bool | None = None,  # V1.19.0
        temperature: float | None = None,  # V1.19.0
    ) -> dict[str, str]:
        """翻译一个 chunk 的所有文字块。

        Args:
            chunk: 待翻译分块。
            previous_summary: 前文摘要。
            think_mode: 是否启用思考模式。None 使用实例默认值，否则覆盖（V1.19.0）。
            temperature: 温度参数。None 使用全局默认值，否则覆盖（V1.19.0）。

        Returns:
            {block_id: translation} 字典。
            单个 chunk 失败抛 TranslationError（pipeline 层负责标记块为 failed）。
        """
        actual_think = self._think_mode if think_mode is None else think_mode
        actual_temp = temperature if temperature is not None else self._llm_temperature

        payload = _build_payload(chunk.blocks)
        context_section = ""
        if previous_summary:
            context_section = f"前文摘要：\n{previous_summary}\n\n"

        prompt = self._llm_user_prompt_template.format(
            context_section=context_section,
            payload=payload,
        )
        # V1.19.0：根据 think_mode 动态拼接 /think 或 /no_think
        if actual_think:
            prompt += "\n/think"
        else:
            prompt += "\n/no_think"

        # 用注入的 token_counter 实测当前 chunk 各块的 token 数（含 JSON 包装开销）
        # 用于监控分块质量，便于排查超长 chunk 问题
        # V1.19.2：改用 count_incremental，与 chunker._count_block_tokens 保持一致
        # 避免 counter 含 base_overhead 时每个 block 累加 2×overhead（id + text 各加一次）
        chunk_tokens = sum(
            self._token_counter.count_incremental(b.id)
            + self._token_counter.count_incremental(b.text)
            + BLOCK_JSON_OVERHEAD_TOKENS
            for b in chunk.blocks
        )
        logger.debug(
            "翻译 chunk %d：%d 块，实测输入 %d tokens（chunk_input_budget=%d）",
            chunk.index,
            len(chunk.blocks),
            chunk_tokens,
            self._chunk_input_budget,
        )

        raw = self._call_with_retry(
            prompt, system=self._llm_system_prompt, temperature=actual_temp, think_mode=actual_think,
        )
        # V2.3.2 调试：记录 LLM 原始返回前 300 字符
        logger.info("LLM 原始返回前 300 字符: %s", raw[:300])
        return _parse_translation_json(raw, {b.id for b in chunk.blocks})

    def summarize(
        self,
        chunk: Chunk,
        translations: dict[str, str],
        summary_budget: int = 400,
    ) -> str:
        """生成一个 chunk 的剧情摘要，供下一块翻译使用。

        Args:
            chunk: 待摘要的翻译分块。
            translations: {block_id: translation} 字典。
            summary_budget: 摘要输出 token 上限，作为 ``num_predict_override``
                传入 ``_call_ollama``。默认 400（约 200 字中文摘要）。
        """
        pairs_lines = []
        for block in chunk.blocks:
            t = translations.get(block.id, "")
            pairs_lines.append(f"日：{block.text}\n中：{t}")
        pairs = "\n\n".join(pairs_lines)

        prompt = SUMMARY_PROMPT_TEMPLATE.format(pairs=pairs)
        raw = self._call_with_retry(
            prompt,
            system=self._llm_summary_system_prompt,
            temperature=self._llm_summary_temperature,
            max_retries=1,  # 摘要失败不致命，少重试
            num_predict_override=summary_budget,
        )
        return raw.strip()

    # ---- 内部 ----

    def _call_with_retry(
        self,
        prompt: str,
        system: str,
        temperature: float,
        max_retries: int = MAX_RETRIES,
        num_predict_override: int | None = None,
        think_mode: bool = False,  # V1.19.0
    ) -> str:
        """调用 Ollama chat，带指数退避重试。

        Args:
            num_predict_override: 单次调用输出 token 上限覆盖值。
                为 None 时使用 ``self._num_predict``。
            think_mode: 是否启用思考模式（V1.19.0）。
        """
        return call_with_retry(
            lambda: self._call_ollama(prompt, system, temperature, num_predict_override, think_mode=think_mode),
            max_retries=max_retries,
            operation="Ollama 翻译",
            retry_logger=logger,
            fast_fail_exceptions=(OllamaConnectionError,),
        )

    @staticmethod
    def _log_model_in_use(model: str) -> None:
        """记录当前使用的模型名，便于排查「切换模型不生效」类问题。"""
        logger.info("Ollama 翻译调用: model=%s", model)

    def _call_ollama(
        self,
        prompt: str,
        system: str,
        temperature: float,
        num_predict_override: int | None = None,
        think_mode: bool = False,  # V1.19.0
    ) -> str:
        """单次调用 Ollama /api/chat。

        Args:
            num_predict_override: 输出 token 上限覆盖值。为 None 时使用
                ``self._num_predict``（构造时计算或动态兜底）。
            think_mode: 是否启用思考模式（V1.19.0）。
        """
        actual_num_predict = (
            num_predict_override if num_predict_override is not None else self._num_predict
        )
        self._log_model_in_use(self._model)
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ]
        body = {
            "model": self._model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": temperature,
                "num_predict": actual_num_predict,
                "num_ctx": self._context_size,
                "top_p": self._llm_top_p,
                "top_k": self._llm_top_k,
                "repeat_penalty": self._llm_repeat_penalty,
                "seed": self._llm_seed,
            },
        }
        # V1.19.0：思考模式开关
        # V1.19.3：显式传 think:false 关闭 thinking，避免某些 abliterated 模型
        # 即使 /no_think 指令也把生成内容输出到 thinking 字段，
        # 导致 content 为空 + eval_count 命中 num_predict 上限（done_reason=length）
        if think_mode:
            body["think"] = True
        else:
            body["think"] = False

        try:
            resp = self._ensure_client().post(
                f"{self._url}/api/chat",
                json=body,
            )
        except httpx.ConnectError as e:
            raise OllamaConnectionError(
                f"无法连接 Ollama 服务 {self._url}。请确认 Ollama 已启动。详情: {e}"
            ) from e
        except httpx.TimeoutException as e:
            raise TranslationError(f"Ollama 请求超时（{self._timeout}s）: {e}") from e
        except httpx.HTTPError as e:
            raise TranslationError(f"Ollama HTTP 错误: {e}") from e

        if resp.status_code != 200:
            # 兼容修复：某些第三方 GGUF 模型的 chat template 含复杂 Jinja2 语法
            # （如 raise_exception / content.startswith 等 CallExpression），
            # Ollama 无法生成解析器，/api/chat 返回 400 +
            # "Unable to generate parser for this template"。
            # V1.16.6：移除自动创建 ChatML 修复版模型的逻辑（实测从未成功过），
            # 直接回退到 /api/generate（raw prompt 模式）。
            if resp.status_code == 400 and "generate parser" in resp.text:
                logger.warning(
                    "Ollama /api/chat 因模型 chat template 解析失败返回 400，"
                    "回退到 /api/generate 端点（raw prompt 模式）。"
                    "建议在设置页切换为 chat template 兼容的模型（如 qwen2.5）。"
                )
                return self._call_ollama_generate(prompt, system, temperature, actual_num_predict)
            raise TranslationError(
                f"Ollama 返回非 200 状态: {resp.status_code} {resp.text[:200]}"
            )

        try:
            data = resp.json()
        except json.JSONDecodeError as e:
            raise TranslationError(f"Ollama 返回非 JSON: {e}") from e

        content = data.get("message", {}).get("content", "")
        if not content:
            # V1.16.8：记录完整响应字段便于诊断空 content 的真实原因：
            #   done_reason=stop + eval_count=0 → 模型主动输出 EOS 立即停止（chat template 问题）
            #   done_reason=length + eval_count=0 → num_predict 配置为 0
            #   eval_count>0 但 content 为空 → 内容在别的字段（极少见）
            # 不再回退 /api/generate（raw prompt 损失指令遵循能力，影响翻译质量）。
            done_reason = data.get("done_reason", "")
            eval_count = data.get("eval_count", -1)
            prompt_eval_count = data.get("prompt_eval_count", -1)
            total_duration = data.get("total_duration", -1)
            logger.error(
                "Ollama /api/chat 返回空 content: done_reason=%s, eval_count=%s, "
                "prompt_eval_count=%s, total_duration=%sns, model=%s",
                done_reason, eval_count, prompt_eval_count, total_duration, self._model,
            )
            raise TranslationError(
                f"Ollama 返回内容为空（done_reason={done_reason}, eval_count={eval_count}）。"
                f"模型 {self._model} 在 chat 模式下未生成任何输出，"
                f"建议在设置页切换为 chat template 兼容的模型（如 qwen2.5）。"
            )
        return content

    def _call_ollama_generate(
        self,
        prompt: str,
        system: str,
        temperature: float,
        num_predict: int,
    ) -> str:
        """回退端点：调用 Ollama /api/generate（raw prompt，不走 chat template）。

        当 /api/chat 因模型 chat template 解析失败返回 400 时使用。
        将 system + prompt 拼接为纯文本输入，解析返回的 ``response`` 字段。
        """
        # 拼接 system 与 user prompt 为纯文本，模拟单轮对话
        raw_prompt = f"{system}\n\n{prompt}" if system else prompt
        body = {
            "model": self._model,
            "prompt": raw_prompt,
            "stream": False,
            "options": {
                "temperature": temperature,
                "num_predict": num_predict,
                "num_ctx": self._context_size,
            },
        }

        try:
            resp = self._ensure_client().post(
                f"{self._url}/api/generate",
                json=body,
            )
        except httpx.ConnectError as e:
            raise OllamaConnectionError(
                f"无法连接 Ollama 服务 {self._url}（generate 回退）。详情: {e}"
            ) from e
        except httpx.TimeoutException as e:
            raise TranslationError(f"Ollama generate 请求超时（{self._timeout}s）: {e}") from e
        except httpx.HTTPError as e:
            raise TranslationError(f"Ollama generate HTTP 错误: {e}") from e

        if resp.status_code != 200:
            raise TranslationError(
                f"Ollama /api/generate 返回非 200 状态: {resp.status_code} {resp.text[:200]}"
            )

        try:
            data = resp.json()
        except json.JSONDecodeError as e:
            raise TranslationError(f"Ollama generate 返回非 JSON: {e}") from e

        content = data.get("response", "")
        if not content:
            raise TranslationError("Ollama generate 返回内容为空")
        return content


# ---- 工厂函数 ----

_OPENAI_COMPATIBLE_BACKENDS = {"deepseek", "qwen", "gpt", "kimi"}


def create_translator(
    config: AppConfig,
    token_counter: TokenCounterProtocol | None = None,
) -> TranslatorBackend:
    """根据 ``AppConfig`` 创建对应的翻译后端。

    Args:
        config: 应用配置，``translator_backend`` 决定后端类型。
        token_counter: 可选 token 计数器，注入到具体后端实现。

    Returns:
        实现 ``TranslatorBackend`` 的后端实例。

    Raises:
        ConfigError: 当 ``translator_backend`` 不被支持时抛出。
    """
    backend = config.translator_backend
    # V1.19.0：从 config 计算翻译超时秒数
    translation_timeout_sec = config.translation_timeout * 60.0
    if backend == "ollama":
        return OllamaTranslator(
            ollama_url=config.ollama_url,
            model=config.ollama_model,
            context_size=config.context_size,
            token_counter=token_counter,
            health_check_timeout=config.http_timeout,
            think_mode=config.translation_think_mode,  # V1.19.0
            translation_timeout=translation_timeout_sec,  # V1.19.0
            # V2.1.0：LLM 预设参数
            llm_system_prompt=config.llm_system_prompt,
            llm_user_prompt_template=config.llm_user_prompt_template,
            llm_temperature=config.llm_temperature,
            llm_top_p=config.llm_top_p,
            llm_top_k=config.llm_top_k,
            llm_repeat_penalty=config.llm_repeat_penalty,
            llm_seed=config.llm_seed,
            llm_summary_system_prompt=config.llm_summary_system_prompt,
            llm_summary_temperature=config.llm_summary_temperature,
        )

    if backend in _OPENAI_COMPATIBLE_BACKENDS:
        return OpenAICompatibleTranslator(
            backend=backend,
            api_key=config.api_key,
            api_base_url=config.api_base_url,
            api_model=config.api_model,
            context_size=config.context_size,
            token_counter=token_counter,
            health_check_timeout=config.http_timeout,
            think_mode=config.translation_think_mode,  # V1.19.0
            translation_timeout=translation_timeout_sec,  # V1.19.0
            # V2.1.0：LLM 预设参数
            llm_system_prompt=config.llm_system_prompt,
            llm_user_prompt_template=config.llm_user_prompt_template,
            llm_temperature=config.llm_temperature,
            llm_top_p=config.llm_top_p,
            llm_top_k=config.llm_top_k,
            llm_repeat_penalty=config.llm_repeat_penalty,
            llm_seed=config.llm_seed,
            llm_summary_system_prompt=config.llm_summary_system_prompt,
            llm_summary_temperature=config.llm_summary_temperature,
        )

    raise ConfigError(f"不支持的翻译后端: {backend}")
