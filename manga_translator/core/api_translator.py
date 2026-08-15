"""OpenAI 兼容 API 翻译后端。

支持 DeepSeek、Qwen（通义千问）、GPT（OpenAI）、Kimi（月之暗面）等
提供 ``/v1/chat/completions`` 接口的服务商。

共享抽象（prompt 模板、JSON 解析、重试逻辑）来自 ``translation_base.py``，
不再依赖 ``translator.py``，消除了模块级循环依赖。
"""
from __future__ import annotations

import json
import logging
import math
from typing import Any

import httpx

from ..exceptions import TranslationError
from ..models.text_block import TextBlock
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
    _build_payload,
    _parse_translation_json,
    call_with_retry,
)

logger = logging.getLogger(__name__)

# 各服务商默认 base_url（OpenAI 兼容 /v1 前缀）
_DEFAULT_BASE_URLS = {
    "deepseek": "https://api.deepseek.com/v1",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "gpt": "https://api.openai.com/v1",
    "kimi": "https://api.moonshot.cn/v1",
}

# OpenAI 兼容接口健康检查端点
_OPENAI_MODELS_ENDPOINT = "/models"
_OPENAI_CHAT_ENDPOINT = "/chat/completions"


class OpenAICompatibleTranslator(ManagedHttpClient):
    """OpenAI 兼容 API 翻译客户端。

    一次构造，多次调用 translate_batch / summarize。
    token 预算在构造时按 context_size 固定比例一次性计算：
        - num_predict = floor(context_size * NUM_PREDICT_RATIO)
        - chunk_input_budget = floor(context_size * CHUNK_INPUT_BUDGET_RATIO)
    """

    def __init__(
        self,
        backend: str,
        api_key: str,
        api_base_url: str,
        api_model: str,
        timeout: float = DEFAULT_TIMEOUT,
        context_size: int = 4096,
        token_counter: TokenCounterProtocol | None = None,
        health_check_timeout: float = 5.0,
        think_mode: bool = False,  # V1.19.0
        translation_timeout: float = 120.0,  # V1.19.0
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
        """构造 OpenAI 兼容翻译客户端。

        Args:
            backend: 后端标识（deepseek / qwen / gpt / kimi），仅用于日志与默认 URL。
            api_key: API Key。为空时健康检查与翻译调用会失败。
            api_base_url: API 基础地址。为空时使用对应服务商默认地址。
            api_model: 模型名称（如 deepseek-chat、qwen-max、gpt-4o、kimi-latest）。
            timeout: 请求超时（秒）（保留向后兼容，实际使用 translation_timeout）。
            context_size: 模型上下文窗口大小（token 数），用于按固定比例计算
                num_predict 与 chunk_input_budget。
            token_counter: token 计数器（实现 ``TokenCounterProtocol``）。
                为 None 时默认使用 ``RoughEstimateCounter``。
            health_check_timeout: 健康检查请求超时（秒），由 ``create_translator``
                从 ``config.http_timeout`` 传入，避免与翻译请求共用长超时。
            think_mode: 实例默认思考模式（V1.19.0）。
            translation_timeout: 实际翻译请求超时（秒，V1.19.0）。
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
        self._backend = backend
        self._api_key = api_key
        self._base_url = (api_base_url or self._default_base_url(backend)).rstrip("/")
        self._model = api_model
        ManagedHttpClient.__init__(self, timeout=translation_timeout)
        self._context_size = context_size
        # V1.19.0：实例默认思考模式
        self._think_mode = think_mode
        # 一次性全局计算 token 预算（固定比例，无运行时动态计算）
        self._num_predict = math.floor(context_size * NUM_PREDICT_RATIO)
        self._chunk_input_budget = math.floor(context_size * CHUNK_INPUT_BUDGET_RATIO)
        self._token_counter = (
            token_counter if token_counter is not None else RoughEstimateCounter()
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

    @staticmethod
    def _default_base_url(backend: str) -> str:
        """返回后端默认的 OpenAI 兼容 base_url。"""
        return _DEFAULT_BASE_URLS.get(backend, f"https://api.{backend}.com/v1")

    def _ensure_client(self) -> httpx.Client:
        if self._client is None:
            headers: dict[str, str] = {}
            if self._api_key:
                headers["Authorization"] = f"Bearer {self._api_key}"
            self._client = httpx.Client(
                base_url=self._base_url,
                timeout=self._timeout,
                headers=headers,
            )
        return self._client

    def health_check(self) -> bool:
        """检查 API 服务是否可达。

        调用 ``GET /v1/models``，只要能返回 200 即认为连通。
        """
        try:
            resp = self._ensure_client().get(_OPENAI_MODELS_ENDPOINT, timeout=self._health_check_timeout)
            return resp.status_code == 200
        except (httpx.ConnectError, httpx.TimeoutException, httpx.HTTPError) as e:
            logger.warning("%s API 不可达: %s", self._backend, e)
            return False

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
            单个 chunk 失败抛 TranslationError。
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

        chunk_tokens = sum(
            # V1.19.2：改用 count_incremental，与 chunker._count_block_tokens 保持一致
            self._token_counter.count_incremental(b.id)
            + self._token_counter.count_incremental(b.text)
            + 20  # JSON 包装开销，与 chunker 对齐（保留字面量，本批次不统一常量名）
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
        return _parse_translation_json(raw, {b.id for b in chunk.blocks})

    def summarize(
        self,
        chunk: Chunk,
        translations: dict[str, str],
        summary_budget: int = 400,
    ) -> str:
        """生成一个 chunk 的剧情摘要，供下一块翻译使用。"""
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
            max_retries=1,
            max_tokens_override=summary_budget,
        )
        return raw.strip()

    # ---- 内部 ----

    def _call_with_retry(
        self,
        prompt: str,
        system: str,
        temperature: float,
        max_retries: int = MAX_RETRIES,
        max_tokens_override: int | None = None,
        think_mode: bool = False,  # V1.19.0
    ) -> str:
        """调用 OpenAI 兼容 chat completions，带指数退避重试。

        Args:
            think_mode: 是否启用思考模式（V1.19.0）。
        """
        return call_with_retry(
            lambda: self._call_chat_completions(
                prompt, system, temperature, max_tokens_override, think_mode=think_mode
            ),
            max_retries=max_retries,
            operation=f"{self._backend} API",
            retry_logger=logger,
        )

    def _call_chat_completions(
        self,
        prompt: str,
        system: str,
        temperature: float,
        max_tokens_override: int | None = None,
        think_mode: bool = False,  # V1.19.0
    ) -> str:
        """单次调用 OpenAI 兼容 ``/v1/chat/completions``。

        Args:
            think_mode: 是否启用思考模式（V1.19.0）。
        """
        if not self._api_key:
            raise TranslationError(f"{self._backend} API Key 未配置")

        actual_max_tokens = (
            max_tokens_override if max_tokens_override is not None else self._num_predict
        )
        body = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "temperature": temperature,
            "max_tokens": actual_max_tokens,
            "top_p": self._llm_top_p,
        }
        # V2.1.0：非 0 seed 时传递（OpenAI 兼容 API 支持 seed 参数）
        if self._llm_seed != 0:
            body["seed"] = self._llm_seed
        # V1.19.0：思考模式开关
        if think_mode:
            body["reasoning_effort"] = "medium"

        try:
            resp = self._ensure_client().post(
                _OPENAI_CHAT_ENDPOINT,
                json=body,
            )
        except httpx.ConnectError as e:
            raise TranslationError(
                f"无法连接 {self._backend} API {self._base_url}。详情: {e}"
            ) from e
        except httpx.TimeoutException as e:
            raise TranslationError(
                f"{self._backend} API 请求超时（{self._timeout}s）: {e}"
            ) from e
        except httpx.HTTPError as e:
            raise TranslationError(f"{self._backend} API HTTP 错误: {e}") from e

        if resp.status_code != 200:
            raise TranslationError(
                f"{self._backend} API 返回非 200 状态: "
                f"{resp.status_code} {resp.text[:200]}"
            )

        try:
            data = resp.json()
        except json.JSONDecodeError as e:
            raise TranslationError(f"{self._backend} API 返回非 JSON: {e}") from e

        choices = data.get("choices", [])
        if not choices:
            raise TranslationError(f"{self._backend} API 返回 choices 为空")

        content = choices[0].get("message", {}).get("content", "")
        if not content:
            raise TranslationError(f"{self._backend} API 返回内容为空")
        return content
