"""Ollama 翻译客户端。

负责：
    - 调用 Ollama /api/chat 端点
    - 翻译批量文字块（日文 → 简中）
    - 生成前文摘要（用于下一块的上下文）
    - 指数退避重试（最多 3 次）
    - 解析 LLM 返回的 JSON 数组

不关心图像，只处理文本。
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

import httpx

from ..exceptions import OllamaConnectionError, TranslationError
from ..models.text_block import TextBlock
from .chunker import Chunk

logger = logging.getLogger(__name__)

# 默认请求超时（秒）
DEFAULT_TIMEOUT = 120.0
# 重试次数
MAX_RETRIES = 3
# 重试初始退避（秒）
INITIAL_BACKOFF = 2.0
# 翻译温度（低温度保证稳定性）
TRANSLATION_TEMPERATURE = 0.3
# 摘要温度
SUMMARY_TEMPERATURE = 0.5

# 翻译 prompt 模板
TRANSLATION_SYSTEM = "你是一位专业的日文漫画翻译，擅长将日文对白翻译为简体中文。"
TRANSLATION_PROMPT_TEMPLATE = """将下列日文对白翻译为简体中文。

要求：
- 保持角色语气与情感
- 译文简洁，适合漫画气泡（避免冗长）
- 考虑上下文连贯性
- 严格输出 JSON 数组，每项 {{"id": "<原id>", "translation": "<译文>"}}
- 不要输出 JSON 以外的任何内容

{context_section}待翻译文本：
{payload}
"""

# 摘要 prompt 模板
SUMMARY_SYSTEM = "你是漫画剧情摘要助手。"
SUMMARY_PROMPT_TEMPLATE = """以下是一段漫画的对白原文与译文。请用约 200 字中文概括剧情要点（人物、事件、关键对话），用于帮助翻译后续内容保持连贯。

原文与译文：
{pairs}

直接输出摘要内容，不要加标题或额外说明。
"""


class Translator:
    """Ollama 翻译客户端。

    一次构造，多次调用 translate_batch / summarize。
    """

    def __init__(
        self,
        ollama_url: str = "http://localhost:11434",
        model: str = "qwen2.5:7b",
        timeout: float = DEFAULT_TIMEOUT,
    ):
        self._url = ollama_url.rstrip("/")
        self._model = model
        self._timeout = timeout
        self._client: httpx.Client | None = None

    def _ensure_client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=self._timeout)
        return self._client

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def __enter__(self) -> Translator:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def health_check(self) -> bool:
        """检查 Ollama 服务是否可达。"""
        try:
            resp = self._ensure_client().get(f"{self._url}/api/tags", timeout=5.0)
            return resp.status_code == 200
        except (httpx.ConnectError, httpx.TimeoutException, httpx.HTTPError) as e:
            logger.warning("Ollama 不可达: %s", e)
            return False

    def translate_batch(
        self,
        chunk: Chunk,
        previous_summary: str = "",
    ) -> dict[str, str]:
        """翻译一个 chunk 的所有文字块。

        返回 {block_id: translation} 字典。
        单个 chunk 失败抛 TranslationError（pipeline 层负责标记块为 failed）。
        """
        payload = self._build_payload(chunk.blocks)
        context_section = ""
        if previous_summary:
            context_section = f"前文摘要：\n{previous_summary}\n\n"

        prompt = TRANSLATION_PROMPT_TEMPLATE.format(
            context_section=context_section,
            payload=payload,
        )

        raw = self._call_with_retry(prompt, system=TRANSLATION_SYSTEM, temperature=TRANSLATION_TEMPERATURE)
        return self._parse_translations(raw, chunk.blocks)

    def summarize(self, chunk: Chunk, translations: dict[str, str]) -> str:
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
            temperature=SUMMARY_TEMPERATURE,
            max_retries=1,  # 摘要失败不致命，少重试
        )
        return raw.strip()

    # ---- 内部 ----

    @staticmethod
    def _build_payload(blocks: list[TextBlock]) -> str:
        """构造待翻译文本的 JSON 字符串。"""
        items = [{"id": b.id, "text": b.text} for b in blocks]
        return json.dumps(items, ensure_ascii=False, indent=2)

    def _call_with_retry(
        self,
        prompt: str,
        system: str,
        temperature: float,
        max_retries: int = MAX_RETRIES,
    ) -> str:
        """调用 Ollama chat，带指数退避重试。"""
        last_error: Exception | None = None
        for attempt in range(max_retries):
            try:
                return self._call_ollama(prompt, system, temperature)
            except OllamaConnectionError:
                # 连接错误快速失败，不重试
                raise
            except (httpx.HTTPError, TranslationError) as e:
                last_error = e
                if attempt < max_retries - 1:
                    backoff = INITIAL_BACKOFF * (2 ** attempt)
                    logger.warning(
                        "Ollama 调用失败（第 %d 次），%0.1fs 后重试: %s",
                        attempt + 1, backoff, e,
                    )
                    time.sleep(backoff)
                else:
                    logger.error("Ollama 调用失败，已达最大重试次数 %d", max_retries)

        raise TranslationError(f"Ollama 调用失败（已重试 {max_retries} 次）: {last_error}") from last_error

    def _call_ollama(self, prompt: str, system: str, temperature: float) -> str:
        """单次调用 Ollama /api/chat。"""
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ]
        body = {
            "model": self._model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature},
        }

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
            raise TranslationError(
                f"Ollama 返回非 200 状态: {resp.status_code} {resp.text[:200]}"
            )

        try:
            data = resp.json()
        except json.JSONDecodeError as e:
            raise TranslationError(f"Ollama 返回非 JSON: {e}") from e

        content = data.get("message", {}).get("content", "")
        if not content:
            raise TranslationError("Ollama 返回内容为空")
        return content

    @staticmethod
    def _parse_translations(raw: str, blocks: list[TextBlock]) -> dict[str, str]:
        """从 LLM 输出解析翻译结果。

        容错策略：
        1. 尝试直接 json.loads
        2. 失败则尝试提取 JSON 数组片段
        3. 仍失败则抛 TranslationError
        """
        expected_ids = {b.id for b in blocks}
        result: dict[str, str] = {}

        # 尝试 1：直接解析
        try:
            data = json.loads(raw)
            result = Translator._extract_from_parsed(data, expected_ids)
            if result:
                return result
        except json.JSONDecodeError:
            pass

        # 尝试 2：提取首个 JSON 数组
        match = re.search(r"\[.*\]", raw, re.DOTALL)
        if match:
            try:
                data = json.loads(match.group(0))
                result = Translator._extract_from_parsed(data, expected_ids)
                if result:
                    return result
            except json.JSONDecodeError:
                pass

        raise TranslationError(
            f"无法解析翻译结果。LLM 输出前 200 字符: {raw[:200]}"
        )

    @staticmethod
    def _extract_from_parsed(data: Any, expected_ids: set[str]) -> dict[str, str]:
        """从已解析的 JSON 结构中提取 {id: translation}。"""
        result: dict[str, str] = {}
        if not isinstance(data, list):
            return result
        for item in data:
            if not isinstance(item, dict):
                continue
            item_id = item.get("id")
            translation = item.get("translation")
            if item_id and translation and item_id in expected_ids:
                result[item_id] = str(translation).strip()
        return result
