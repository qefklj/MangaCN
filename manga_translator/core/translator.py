"""翻译后端抽象与实现。

负责：
    - 定义 ``TranslatorBackend`` 统一接口
    - 提供 ``OllamaTranslator``（本地 Ollama /api/chat）
    - 提供 ``create_translator`` 工厂，根据 ``AppConfig`` 选择后端
    - 翻译批量文字块（日文 → 简中）
    - 生成前文摘要（用于下一块的上下文）
    - 指数退避重试（最多 3 次）
    - 解析 LLM 返回的 JSON 数组

不关心图像，只处理文本。
"""
from __future__ import annotations

import json
import logging
import math
import re
import time
from typing import Any, Protocol

import httpx

from ..config import AppConfig
from ..exceptions import ConfigError, OllamaConnectionError, TranslationError
from ..models.text_block import TextBlock
from .budget import (
    CHUNK_INPUT_BUDGET_RATIO,
    NUM_PREDICT_RATIO,
    RoughEstimateCounter,
    TokenCounterProtocol,
)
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
# 每块在 prompt 中以 {"id": "...", "text": "..."} 形式存在的 JSON 结构开销（与 chunker 对齐）
BLOCK_JSON_OVERHEAD_TOKENS = 20

# 翻译 prompt 模板
# V1.16.8：末尾 /no_think 指令关闭 qwen3 系列模型的 thinking 模式。
# thinking 模式下模型会先输出 <think>...</think> 思考过程，漫画翻译这种简单任务不需要，
# 且思考过程会耗尽 num_predict 额度导致实际翻译内容为空（done_reason=length, content=""）。
# /no_think 对非 qwen3 模型无害（被当作普通文本忽略）。
TRANSLATION_SYSTEM = "你是一位专业的日文漫画翻译，擅长将日文对白翻译为简体中文。"
TRANSLATION_PROMPT_TEMPLATE = """将下列日文对白翻译为简体中文。

要求：
- 保持角色语气与情感
- 译文简洁，适合漫画气泡（避免冗长）
- 考虑上下文连贯性
- 严格输出 JSON 数组，每项 {{"id": "<原id>", "translation": "<译文>"}}
- JSON 中的引号必须使用 ASCII 标准双引号 (")，禁止使用中文引号 (\u201c\u201d)
- 不要输出 JSON 以外的任何内容

{context_section}待翻译文本：
{payload}

/no_think"""

# 摘要 prompt 模板
SUMMARY_SYSTEM = "你是漫画剧情摘要助手。"
SUMMARY_PROMPT_TEMPLATE = """以下是一段漫画的对白原文与译文。请用约 200 字中文概括剧情要点（人物、事件、关键对话），用于帮助翻译后续内容保持连贯。

原文与译文：
{pairs}

直接输出摘要内容，不要加标题或额外说明。

/no_think"""


class TranslatorBackend(Protocol):
    """翻译后端统一接口。

    所有翻译后端（Ollama、OpenAI 兼容 API 等）均须实现此协议，
    以便 ``pipeline/translate.py`` 与 Web 层无差别调用。
    """

    def translate_batch(
        self,
        chunk: Chunk,
        previous_summary: str = "",
    ) -> dict[str, str]:
        """翻译一个 chunk 的所有文字块。

        返回 {block_id: translation} 字典。
        单个 chunk 失败抛 ``TranslationError``（pipeline 层负责标记块为 failed）。
        """
        ...

    def summarize(
        self,
        chunk: Chunk,
        translations: dict[str, str],
        summary_budget: int = 400,
    ) -> str:
        """生成一个 chunk 的剧情摘要，供下一块翻译使用。"""
        ...

    def health_check(self) -> bool:
        """检查翻译服务是否可达。"""
        ...

    def close(self) -> None:
        """关闭底层客户端，释放连接资源。"""
        ...


def _build_payload(blocks: list[TextBlock]) -> str:
    """构造待翻译文本的 JSON 字符串。"""
    items = [{"id": b.id, "text": b.text} for b in blocks]
    return json.dumps(items, ensure_ascii=False, indent=2)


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


def _parse_translation_json(raw: str, expected_ids: set[str]) -> dict[str, str]:
    """从 LLM 输出解析翻译结果。

    容错策略（按优先级）：
    1. 尝试直接 json.loads
    2. 失败则归一化中文引号（U+201C/U+201D → U+0022）后重试 json.loads
    3. 失败则尝试提取 JSON 数组片段 [.*]
    4. 失败则用正则逐项提取 id/translation 对（处理截断 + 中文引号）
    5. 仍失败则：单块场景把整段输出作为该块译文，多块场景抛 TranslationError

    V1.17.6：新增尝试 2（中文引号归一化）和尝试 4（正则逐项提取）。
    根因：某些 LLM（如 qwen3.5-abliterated）在中文语境下倾向用中文引号
    " " (U+201C/U+201D) 包裹 JSON 值，导致 json.loads 报 "Expecting value"。
    单块时尝试 5 容错生效，多块时全部失败。
    """
    raw_stripped = raw.strip()

    # 尝试 1：直接解析
    try:
        data = json.loads(raw_stripped)
        result = _extract_from_parsed(data, expected_ids)
        if result:
            return result
    except json.JSONDecodeError:
        pass

    # 尝试 2：归一化中文引号后解析
    # LLM 可能用 " " (U+201C/U+201D) 包裹值，json.loads 无法识别
    normalized = raw.replace("\u201c", '"').replace("\u201d", '"')
    if normalized != raw:
        try:
            data = json.loads(normalized.strip())
            result = _extract_from_parsed(data, expected_ids)
            if result:
                logger.warning("LLM 输出含中文引号，归一化后解析成功")
                return result
        except json.JSONDecodeError:
            pass

    # 尝试 3：提取首个 JSON 数组（用归一化后的文本，覆盖中文引号场景）
    match = re.search(r"\[.*\]", normalized, re.DOTALL)
    if match:
        try:
            data = json.loads(match.group(0))
            result = _extract_from_parsed(data, expected_ids)
            if result:
                return result
        except json.JSONDecodeError:
            pass

    # 尝试 4：正则逐项提取 id/translation 对
    # 处理输出被截断（无闭合 ]）或中文引号导致 json.loads 失败的场景。
    # 在归一化后的文本上匹配，确保中文引号已转为标准引号。
    result = _extract_items_by_regex(normalized, expected_ids)
    if result:
        logger.warning(
            "JSON 解析失败，正则逐项提取 %d/%d 项",
            len(result), len(expected_ids),
        )
        return result

    # 尝试 5：单块容错——LLM 未按 JSON 格式输出，但返回了译文文本
    # 典型场景：某些模型（如 huihui_ai/qwen3.5-abliterated）在 /api/chat
    # 模式下直接返回「啊，你们两人回来了」这样的纯文本译文。
    # 仅在单块场景下回退，多块场景无法可靠匹配译文与块 id。
    if len(expected_ids) == 1 and raw_stripped:
        block_id = next(iter(expected_ids))
        # 过滤掉可能的「译文：」「翻译：」前缀，避免污染结果
        text = re.sub(r"^(译文|翻译|结果)[:：]\s*", "", raw_stripped)
        # 过滤掉 LLM 常见的解释性尾注（如「以上是翻译内容」）
        text = text.split("\n\n")[0].strip()
        if text:
            logger.warning(
                "LLM 未按 JSON 格式输出，单块容错使用原文作为译文。block_id=%s, 前 100 字符: %s",
                block_id, text[:100],
            )
            return {block_id: text}

    raise TranslationError(
        f"无法解析翻译结果。LLM 输出前 200 字符: {raw[:200]}"
    )


def _extract_items_by_regex(
    text: str, expected_ids: set[str]
) -> dict[str, str]:
    """正则逐项提取 id/translation 对。

    V1.17.6 新增：当 json.loads 全部失败时（中文引号 / 输出截断），
    用正则从文本中逐项提取 ``"id": "blk_xxx"`` 与 ``"translation": "xxx"`` 对，
    尽可能挽救已生成的译文，而非整块丢弃。

    Args:
        text: 已归一化中文引号的 LLM 输出文本。
        expected_ids: 期望的 block id 集合，仅提取这些 id。

    Returns:
        ``{block_id: translation}`` 字典，可能不含全部 expected_ids
        （截断场景下只能提取到前面的项）。
    """
    result: dict[str, str] = {}
    # 匹配 "id": "blk_xxx" ... "translation": "xxx" 对
    # translation 值用非贪婪匹配，以 " 后跟 , } 或换行结束
    pattern = re.compile(
        r'"id"\s*:\s*"(blk_\d+_\d+)"'  # id 字段
        r'.*?'  # id 与 translation 之间的任意内容（非贪婪）
        r'"translation"\s*:\s*"'  # translation 字段开始
        r'(.*?)"'  # 译文值（非贪婪，到第一个 " 结束）
        r'\s*(?:,|}|\n|$)',  # 值后跟 , } 换行 或文本结束
        re.DOTALL,
    )
    for match in pattern.finditer(text):
        block_id = match.group(1)
        translation = match.group(2).strip()
        if block_id in expected_ids and translation:
            result[block_id] = translation
    return result


class OllamaTranslator:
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
    ):
        """构造 Ollama 翻译客户端。

        Args:
            ollama_url: Ollama 服务地址。
            model: 模型名称。
            timeout: 请求超时（秒）。
            context_size: 模型上下文窗口大小（token 数），用于按固定比例计算
                num_predict 与 chunk_input_budget。
            token_counter: token 计数器（实现 ``TokenCounterProtocol``）。
                为 None 时默认使用 ``RoughEstimateCounter``。
        """
        self._url = ollama_url.rstrip("/")
        self._model = model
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

    def _ensure_client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=self._timeout)
        return self._client

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def __enter__(self) -> OllamaTranslator:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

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
    ) -> dict[str, str]:
        """翻译一个 chunk 的所有文字块。

        返回 {block_id: translation} 字典。
        单个 chunk 失败抛 TranslationError（pipeline 层负责标记块为 failed）。
        """
        payload = _build_payload(chunk.blocks)
        context_section = ""
        if previous_summary:
            context_section = f"前文摘要：\n{previous_summary}\n\n"

        prompt = TRANSLATION_PROMPT_TEMPLATE.format(
            context_section=context_section,
            payload=payload,
        )

        # 用注入的 token_counter 实测当前 chunk 各块的 token 数（含 JSON 包装开销）
        # 用于监控分块质量，便于排查超长 chunk 问题
        chunk_tokens = sum(
            self._token_counter.count(b.id)
            + self._token_counter.count(b.text)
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
            prompt, system=TRANSLATION_SYSTEM, temperature=TRANSLATION_TEMPERATURE
        )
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
            system=SUMMARY_SYSTEM,
            temperature=SUMMARY_TEMPERATURE,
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
    ) -> str:
        """调用 Ollama chat，带指数退避重试。

        Args:
            num_predict_override: 单次调用输出 token 上限覆盖值。
                为 None 时使用 ``self._num_predict``。
        """
        last_error: Exception | None = None
        for attempt in range(max_retries):
            try:
                return self._call_ollama(prompt, system, temperature, num_predict_override)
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

        raise TranslationError(
            f"Ollama 调用失败（已重试 {max_retries} 次）: {last_error}"
        ) from last_error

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
    ) -> str:
        """单次调用 Ollama /api/chat。

        Args:
            num_predict_override: 输出 token 上限覆盖值。为 None 时使用
                ``self._num_predict``（构造时计算或动态兜底）。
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
            },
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
    if backend == "ollama":
        return OllamaTranslator(
            ollama_url=config.ollama_url,
            model=config.ollama_model,
            context_size=config.context_size,
            token_counter=token_counter,
            health_check_timeout=config.http_timeout,
        )

    if backend in _OPENAI_COMPATIBLE_BACKENDS:
        # 延迟导入避免循环依赖：api_translator 依赖本模块的模板与工具函数
        from .api_translator import OpenAICompatibleTranslator

        return OpenAICompatibleTranslator(
            backend=backend,
            api_key=config.api_key,
            api_base_url=config.api_base_url,
            api_model=config.api_model,
            context_size=config.context_size,
            token_counter=token_counter,
            health_check_timeout=config.http_timeout,
        )

    raise ConfigError(f"不支持的翻译后端: {backend}")
