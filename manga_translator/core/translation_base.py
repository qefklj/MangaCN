"""翻译后端共享抽象：协议、常量、工具函数、重试逻辑与客户端管理。

M4：从 ``translator.py`` 提取，消除 ``translator.py`` ↔ ``api_translator.py``
之间的循环依赖。两个后端均从此模块导入共享符号，不再交叉引用。
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Protocol

import httpx

from ..exceptions import TranslationError
from ..models.text_block import TextBlock
from .chunker import Chunk

logger = logging.getLogger(__name__)

# ---- 常量 ----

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
# V1.19.0：末尾 /think 或 /no_think 由 translate_batch 根据 think_mode 参数动态拼接。
# V1.16.8（历史）：末尾 /no_think 指令关闭 qwen3 系列模型的 thinking 模式。
# thinking 模式下模型会先输出 思考过程，漫画翻译这种简单任务不需要，
# 且思考过程会耗尽 num_predict 额度导致实际翻译内容为空（done_reason=length, content=""）。
# /think 和 /no_think 对非 qwen3 模型无害（被当作普通文本忽略）。
TRANSLATION_SYSTEM = "你是一位专业的日文漫画翻译，擅长将日文对白翻译为简体中文。"
TRANSLATION_PROMPT_TEMPLATE = """将下列日文对白翻译为简体中文。

要求：
- 保持角色语气与情感
- 译文简洁，适合漫画气泡（避免冗长）
- 适当本土化翻译，译文自然通顺，贴近中文表达习惯
- 考虑上下文连贯性
- 仅保留原文中本来就有的对话框引号（「」「『』」），不要额外添加引号，也不要输出多余的空引号
- 译文若本身包含 ASCII 双引号，必须转义为 \\"，保证 JSON 合法
- 严格输出 JSON 数组，每项 {{"id": "<原id>", "translation": "<译文>"}}
- 必须为输入的每一个 id 输出且仅输出一项，不得遗漏、不得编造额外 id
- 没有可翻译内容的块输出空字符串 ""，禁止输出「空」「无」「略」等占位词
- JSON 中的引号必须使用 ASCII 标准双引号 (")，禁止使用中文引号（“ ”）
- 输出必须是完整 JSON 数组，以 ] 结尾；即使内容较长也不得截断
- 不要输出 JSON 以外的任何内容

{context_section}待翻译文本：
{payload}"""

# 摘要 prompt 模板
SUMMARY_SYSTEM = "你是漫画剧情摘要助手。"
SUMMARY_PROMPT_TEMPLATE = """以下是一段漫画的对白原文与译文。请用约 200 字中文概括剧情要点（人物、事件、关键对话），用于帮助翻译后续内容保持连贯。

原文与译文：
{pairs}

直接输出摘要内容，不要加标题或额外说明。

/no_think"""


# ---- 协议 ----

class TranslatorBackend(Protocol):
    """翻译后端统一接口。

    所有翻译后端（Ollama、OpenAI 兼容 API 等）均须实现此协议，
    以便 ``pipeline/translate.py`` 与 Web 层无差别调用。
    """

    def translate_batch(
        self,
        chunk: Chunk,
        previous_summary: str = "",
        *,
        think_mode: bool | None = None,
        temperature: float | None = None,
    ) -> dict[str, str]:
        """翻译一个 chunk 的所有文字块。

        Args:
            think_mode: 是否启用思考模式。None 使用实例默认值（V1.19.0）。
            temperature: 温度参数。None 使用全局默认值（V1.19.0）。

        Returns:
            {block_id: translation} 字典。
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


# ---- 工具函数 ----

def _build_payload(blocks: list[TextBlock]) -> str:
    """构造待翻译文本的 JSON 字符串。"""
    items = [{"id": b.id, "text": b.text} for b in blocks]
    return json.dumps(items, ensure_ascii=False, indent=2)


def _extract_from_parsed(data: Any, expected_ids: set[str]) -> dict[str, str]:
    """从已解析的 JSON 结构中提取 {id: translation}。

    V2.5.3：兼容 Ollama ``format:json`` 返回的两种形态——数组（多块）
    与单个对象（``{"id":..., "translation":...}``）。``format:json`` 只保证
    输出是合法 JSON 值，不保证一定是数组，部分模型（如 qwen3.5-abliterated）
    在 JSON 模式下偏好输出单个对象，此前仅认 list 导致此类输出被整体丢弃。
    """
    result: dict[str, str] = {}
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        items = [data]  # format:json 可能返回单个对象而非数组
    else:
        return result
    for item in items:
        if not isinstance(item, dict):
            continue
        item_id = item.get("id")
        translation = item.get("translation")
        if item_id and translation and item_id in expected_ids:
            cleaned = _clean_translation_value(str(translation))
            if cleaned:
                result[item_id] = cleaned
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
    # LLM 可能用 " " (U+201C/U+201D) 或 ' ' (U+2018/U+2019) 等弯引号包裹值，
    # json.loads 无法识别。V2.5.3：覆盖 U+201C/D 与 U+2018/19 两族弯引号。
    normalized = (
        raw.replace("\u201c", '"').replace("\u201d", '"')
        .replace("\u2018", "'").replace("\u2019", "'")
    )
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
        missing_ids = expected_ids - set(result.keys())
        if missing_ids:
            # V2.1.0.2：诊断丢失 block——记录未匹配 id 与 LLM 输出片段，
            # 便于定位是 LLM 漏输出、译文含未转义引号、还是输出截断。
            # 排序保持稳定，方便对照 project.json 中的 block 顺序。
            missing_sorted = sorted(missing_ids)
            logger.warning(
                "JSON 解析失败，正则逐项提取 %d/%d 项，未匹配: %s",
                len(result), len(expected_ids), missing_sorted,
            )
            logger.warning(
                "LLM 原始输出前 500 字符: %s", raw[:500],
            )
            logger.warning(
                "LLM 原始输出后 500 字符: %s", raw[-500:] if len(raw) > 500 else "(短于 500 字符)",
            )
        else:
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
        # V2.5.3：优先用值级提取恢复译文（处理整体 JSON 因弯引号 parse 失败，
        # 但仍含 `"translation":` 字段的场景），避免把整段 JSON 当译文。
        extracted = _extract_single_translation_value(normalized)
        if extracted is not None:
            text = extracted
        else:
            # 过滤掉可能的「译文：」「翻译：」前缀，避免污染结果
            text = re.sub(r"^(译文|翻译|结果)[:：]\s*", "", raw_stripped)
            # 过滤掉 LLM 常见的解释性尾注（如「以上是翻译内容」）
            text = text.split("\n\n")[0].strip()
        if text:
            # V2.0.5 起：清理译文值噪声（去除末尾空引号、并排标点、单行包裹引号）
            text = _clean_translation_value(text)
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
    # V2.0.5：正则改进，正确匹配 JSON 转义字符
    # (?:[^"\\]|\\.)* 匹配非引号非反斜杠字符，或转义序列（\" \\ \n 等）
    # 避免译文内含 ASCII " 时被非贪婪 (.*?) 错误截断，导致 "" 残留
    # V2.1.0.2：修复错位匹配——`.*?` 改为负向先行断言版本
    # `(?:(?!"id"\s*:\s*").)*?` 确保 id 与 translation 之间不跨越下一个 `"id"` 字段，
    # 避免某 block 译文含未转义引号时，`.*?` 回溯跨越到下一个 block 的 translation，
    # 导致 id 与译文错位（张冠李戴）。修复后该 block 整体匹配失败（丢失而非错位）。
    pattern = re.compile(
        r'"id"\s*:\s*"(blk_\d+_\d+)"'  # id 字段
        r'(?:(?!"id"\s*:\s*").)*?'  # id 与 translation 之间不含下一个 id 字段（非贪婪）
        r'"translation"\s*:\s*"'  # translation 字段开始
        r'((?:[^"\\]|\\.)*)"'  # 译文值（正确处理 JSON 转义序列）
        r'\s*(?:,|}|\n|$)',  # 值后跟 , } 换行 或文本结束
        re.DOTALL,
    )
    # V2.1.0.2：诊断信息——记录匹配过程中发现的问题
    matched_ids: set[str] = set()
    empty_translation_ids: list[str] = []  # 匹配到 id 但译文为空
    unknown_ids: list[str] = []  # 匹配到 id 但不在 expected_ids 中（LLM 编造 id）
    for match in pattern.finditer(text):
        block_id = match.group(1)
        raw_value = match.group(2)
        # 用 json.loads 还原 JSON 转义（\" → ", \\ → \, \n → 换行等）
        try:
            translation = json.loads(f'"{raw_value}"')
        except json.JSONDecodeError:
            # 转义还原失败（畸形序列），原样使用
            translation = raw_value
        translation = translation.strip()
        if block_id not in expected_ids:
            unknown_ids.append(block_id)
            continue
        matched_ids.add(block_id)
        if not translation:
            empty_translation_ids.append(block_id)
            continue
        cleaned = _clean_translation_value(translation)
        if cleaned:
            result[block_id] = cleaned

    # V2.1.0.2：诊断日志——记录匹配过程中的异常情况
    if empty_translation_ids or unknown_ids:
        logger.warning(
            "正则提取诊断：空译文 id=%s, 未知 id=%s（expected=%d, 匹配=%d, 成功=%d）",
            empty_translation_ids, unknown_ids,
            len(expected_ids), len(matched_ids), len(result),
        )

    # V2.1.0.2：对未匹配的 expected_id，检查是否在文本中出现过 id 但 translation 字段格式错误
    # （如译文含未转义 ASCII 双引号导致正则匹配失败）
    missing_ids = expected_ids - matched_ids
    if missing_ids:
        id_pattern = re.compile(r'"id"\s*:\s*"(blk_\d+_\d+)"')
        all_ids_in_text = set(id_pattern.findall(text))
        ids_in_text_but_not_matched = missing_ids & all_ids_in_text
        if ids_in_text_but_not_matched:
            # 这些 id 在文本中出现了，但 translation 字段匹配失败
            # 典型原因：译文含未转义的 ASCII 双引号，正则在译文内提前截断
            logger.warning(
                "以下 block 的 id 在 LLM 输出中存在但 translation 字段匹配失败"
                "（可能译文含未转义引号）: %s",
                sorted(ids_in_text_but_not_matched),
            )
    return result


# V2.0.5：单块容错时过滤的首尾配对引号对
_QUOTE_PAIRS = [
    ('"', '"'),            # ASCII 双引号
    ('\u201c', '\u201d'),  # 中文双引号 “ ”
    ('\u300c', '\u300d'),  # 日式直角引号 「」
    ('\u300e', '\u300f'),  # 日式双直角引号 『』
]


def _strip_paired_quotes(text: str) -> str:
    """仅当首尾恰好是配对引号时去除，中间引号保留。

    单块容错场景下，LLM 可能用引号包裹整个译文（如 ``"你好"`` 或 ``「你好」``），
    此函数去除首尾配对引号，避免译文残留引号。
    """
    if len(text) < 2:
        return text
    for open_q, close_q in _QUOTE_PAIRS:
        if text.startswith(open_q) and text.endswith(close_q):
            return text[1:-1]
    return text


def _extract_single_translation_value(text: str) -> str | None:
    """从含 ``"translation":`` 的文本中宽松提取单个译文值。

    V2.5.3：模型可能在值内混用中文弯引号 / ASCII 引号（含 U+2018/19/1C/1D
    等变体），即使经过中文引号归一化整体 JSON 仍可能 parse 失败。用于单块
    场景兜底：直接抓取 ``"translation"`` 对应的值，剥离可能的引号包裹，返回
    干净译文；抓不到返回 None（由调用方回退到整段原文）。

    Args:
        text: LLM 输出文本（建议传入已做引号归一化的 normalized）。

    Returns:
        清理后的译文值；提取不到返回 None。
    """
    m = re.search(
        r'"translation"\s*[:：]?\s*(?P<val>.+?)\s*(?=[\[,\]}]|$)',
        text,
        re.DOTALL,
    )
    if not m:
        return None
    val = m.group("val").strip()
    # 值内再做一次引号归一化，便于用 _QUOTE_PAIRS 剥离成对包裹
    val = (
        val.replace("\u201c", '"').replace("\u201d", '"')
        .replace("\u2018", "'").replace("\u2019", "'")
    )
    for open_q, close_q in _QUOTE_PAIRS:
        if len(val) >= 2 and val.startswith(open_q) and val.endswith(close_q):
            val = val[1:-1].strip()
            break
    return val or None


def _clean_translation_value(text: str) -> str:
    """清理译文值中的常见模型噪声，保留合法内联引号。

    V2.4.5：单块/单图重翻时模型常输出带噪声的译文值，典型噪声：
    - 末尾多余的空引号对（如尾随的 ``『』``、``「」``、``""``、``“”``）
    - 并排冗余标点（如 ``，。``、``。，``）
    - 单行整段被同对引号包裹（由 ``_strip_paired_quotes`` 处理）

    清理原则：只移除明显是模型噪声的内容，保留文本内部正常使用的引号
    （如多行对白中每行各自的 ``『』``），避免破坏合法内容。

    Args:
        text: 待清理的译文值。

    Returns:
        清理后的译文值；若清理后为空返回空串。
    """
    if not text:
        return text
    text = text.strip()
    # 1. 去除末尾空引号对（可重复出现，如 ``\n\n『』`` 的尾随空引号）
    changed = True
    while changed:
        changed = False
        for open_q, close_q in _QUOTE_PAIRS:
            if text.endswith(open_q + close_q):
                text = text[:-2].strip()
                changed = True
                break
    # 2. 合并并排冗余标点（模型常把句末标点重复输出）
    text = text.replace("，。", "，").replace("。，", "。")
    # 3. 去除单行整段包裹引号；多行值保留行内引号，避免误删合法对白引号
    #    （多行值首尾恰好成对时，如 ``『第一行\\n第二行』``，也视为合法整段，保留）
    if "\n" not in text:
        text = _strip_paired_quotes(text)
    return text


# ---- 重试逻辑 ----

def call_with_retry(
    fn,
    *,
    max_retries: int = MAX_RETRIES,
    initial_backoff: float = INITIAL_BACKOFF,
    operation: str = "translation",
    retry_logger: logging.Logger = logger,
    fast_fail_exceptions: tuple[type[Exception], ...] = (),
) -> Any:
    """指数退避重试：``initial_backoff * (2 ** attempt)``。

    供 ``OllamaTranslator`` / ``OpenAICompatibleTranslator`` 共用
    （原两处 ``_call_with_retry`` 合并）。

    Args:
        fn: 无参数可调用对象，执行实际调用。
        max_retries: 最大重试次数（含首次）。
        initial_backoff: 初始退避秒数。
        operation: 操作名称，用于日志。
        retry_logger: 日志记录器。
        fast_fail_exceptions: 这些异常不重试，直接传播。
            注意：如果这些异常是 ``(httpx.HTTPError, TranslationError)`` 的子类，
            必须在此参数中列出，否则会被通用 except 捕获并重试。

    Returns:
        ``fn`` 的返回值。

    Raises:
        TranslationError: 所有重试均失败后抛出。
        fast_fail_exceptions: 指定的异常类型直接传播，不重试。
    """
    last_error: Exception | None = None
    for attempt in range(max_retries):
        try:
            return fn()
        except (httpx.HTTPError, TranslationError) as e:
            if isinstance(e, fast_fail_exceptions):
                raise
            last_error = e
            if attempt < max_retries - 1:
                backoff = initial_backoff * (2 ** attempt)
                retry_logger.warning(
                    "%s 调用失败（第 %d 次），%0.1fs 后重试: %s",
                    operation, attempt + 1, backoff, e,
                )
                time.sleep(backoff)
            else:
                retry_logger.error(
                    "%s 调用失败，已达最大重试次数 %d",
                    operation, max_retries,
                )

    raise TranslationError(
        f"{operation} 调用失败（已重试 {max_retries} 次）: {last_error}"
    ) from last_error


# ---- 客户端管理 mixin ----

class ManagedHttpClient:
    """``httpx.Client`` 懒加载 + 上下文管理 + 关闭的共用样板。

    子类可覆盖 ``_ensure_client`` 实现自定义客户端配置（如 base_url、headers）。
    """

    def __init__(self, timeout: float = DEFAULT_TIMEOUT):
        self._timeout = timeout
        self._client: httpx.Client | None = None

    def _ensure_client(self) -> httpx.Client:
        """获取或创建 httpx.Client。

        子类可覆盖此方法以添加自定义配置（如 base_url、authorization headers）。
        """
        if self._client is None:
            self._client = httpx.Client(timeout=self._timeout)
        return self._client

    def close(self) -> None:
        """关闭 httpx 客户端，释放连接资源。"""
        if self._client is not None:
            self._client.close()
            self._client = None

    def __enter__(self):
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def health_check(self) -> bool:
        """检查翻译服务是否可达。子类必须覆盖。"""
        raise NotImplementedError("Subclasses must implement health_check")
