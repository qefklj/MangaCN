"""OpenAI 兼容 API 翻译后端。

支持 DeepSeek、Qwen（通义千问）、GPT（OpenAI）、Kimi（月之暗面）等
提供 ``/v1/chat/completions`` 接口的服务商。

复用 ``translator.py`` 的 prompt 模板与 JSON 解析逻辑，
仅在网络协议层做 OpenAI 兼容适配。
"""
from __future__ import annotations

import json
import logging
import math
import time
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
from .translator import (
    DEFAULT_TIMEOUT,
    INITIAL_BACKOFF,
    MAX_RETRIES,
    SUMMARY_PROMPT_TEMPLATE,
    SUMMARY_SYSTEM,
    TRANSLATION_PROMPT_TEMPLATE,
    TRANSLATION_SYSTEM,
    TRANSLATION_TEMPERATURE,
    _build_payload,
    _parse_translation_json,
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


class OpenAICompatibleTranslator:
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
    ):
        """构造 OpenAI 兼容翻译客户端。

        Args:
            backend: 后端标识（deepseek / qwen / gpt / kimi），仅用于日志与默认 URL。
            api_key: API Key。为空时健康检查与翻译调用会失败。
            api_base_url: API 基础地址。为空时使用对应服务商默认地址。
            api_model: 模型名称（如 deepseek-chat、qwen-max、gpt-4o、kimi-latest）。
            timeout: 请求超时（秒）。
            context_size: 模型上下文窗口大小（token 数），用于按固定比例计算
                num_predict 与 chunk_input_budget。
            token_counter: token 计数器（实现 ``TokenCounterProtocol``）。
                为 None 时默认使用 ``RoughEstimateCounter``。
            health_check_timeout: 健康检查请求超时（秒），由 ``create_translator``
                从 ``config.http_timeout`` 传入，避免与翻译请求共用长超时。
        """
        self._backend = backend
        self._api_key = api_key
        self._base_url = (api_base_url or self._default_base_url(backend)).rstrip("/")
        self._model = api_model
        self._timeout = timeout
        self._context_size = context_size
        # 一次性全局计算 token 预算（固定比例，无运行时动态计算）
        self._num_predict = math.floor(context_size * NUM_PREDICT_RATIO)
        self._chunk_input_budget = math.floor(context_size * CHUNK_INPUT_BUDGET_RATIO)
        self._token_counter = (
            token_counter if token_counter is not None else RoughEstimateCounter()
        )
        self._client: httpx.Client | None = None
        # S2-9：连接测试超时，由 create_translator 从 config.http_timeout 传入
        self._health_check_timeout = health_check_timeout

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

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def __enter__(self) -> OpenAICompatibleTranslator:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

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
    ) -> dict[str, str]:
        """翻译一个 chunk 的所有文字块。

        返回 {block_id: translation} 字典。
        单个 chunk 失败抛 TranslationError。
        """
        payload = _build_payload(chunk.blocks)
        context_section = ""
        if previous_summary:
            context_section = f"前文摘要：\n{previous_summary}\n\n"

        prompt = TRANSLATION_PROMPT_TEMPLATE.format(
            context_section=context_section,
            payload=payload,
        )

        chunk_tokens = sum(
            self._token_counter.count(b.id)
            + self._token_counter.count(b.text)
            + 20  # JSON 包装开销，与 chunker 对齐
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
            prompt, system=TRANSLATION_SYSTEM, temperature=TRANSLATION_TEMPERATURE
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
            system=SUMMARY_SYSTEM,
            temperature=0.5,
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
    ) -> str:
        """调用 OpenAI 兼容 chat completions，带指数退避重试。"""
        last_error: Exception | None = None
        for attempt in range(max_retries):
            try:
                return self._call_chat_completions(
                    prompt, system, temperature, max_tokens_override
                )
            except (httpx.HTTPError, TranslationError) as e:
                last_error = e
                if attempt < max_retries - 1:
                    backoff = INITIAL_BACKOFF * (2 ** attempt)
                    logger.warning(
                        "%s API 调用失败（第 %d 次），%0.1fs 后重试: %s",
                        self._backend, attempt + 1, backoff, e,
                    )
                    time.sleep(backoff)
                else:
                    logger.error(
                        "%s API 调用失败，已达最大重试次数 %d",
                        self._backend, max_retries,
                    )

        raise TranslationError(
            f"{self._backend} API 调用失败（已重试 {max_retries} 次）: {last_error}"
        ) from last_error

    def _call_chat_completions(
        self,
        prompt: str,
        system: str,
        temperature: float,
        max_tokens_override: int | None = None,
    ) -> str:
        """单次调用 OpenAI 兼容 ``/v1/chat/completions``。"""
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
        }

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
