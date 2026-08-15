"""V2.1.5：自适应 token 计数学习与持久化。

学习流程：
    1. 翻译完成后对全量 block 调用 ollama /api/generate + num_predict=1 实测真实 token
    2. 用最小二乘法拟合 cjk_ratio / ascii_ratio / base_overhead
    3. 滑动平均更新（new = old x 0.7 + sample x 0.3）
    4. 持久化到 ~/.manga_translator/token_stats.db（SQLite，按 model 分桶）

V2.1.5 迁移：从 JSON 文件改为 SQLite 存储，解决并发写风险。
滑动平均的 load → compute → save 在 BEGIN IMMEDIATE 事务内原子执行。

仅 ollama 后端支持；学习失败不致命，仅记日志。

2.3.15 L4：core 层去 storage 依赖，通过 TokenStatsRepository Protocol 注入。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

logger = logging.getLogger(__name__)

# 滑动平均权重：new = old x OLD_WEIGHT + sample x (1 - OLD_WEIGHT)
OLD_WEIGHT = 0.7
SAMPLE_WEIGHT = 0.3

# 安全系数：学习后的 cjk_ratio / ascii_ratio 乘以 SAFETY_FACTOR（保守分块）
# 1.1 表示高估 10% 作为余量，避免 LLM 超上下文
SAFETY_FACTOR = 1.1

# 最小样本数：样本数 < MIN_SAMPLES 时更信任旧值（滑动平均权重不变，但记录样本数供诊断）
MIN_SAMPLES = 10


class TokenStatsRepository(Protocol):
    """token 统计持久化接口（core 层定义，storage 层实现，装配层注入）。

    2.3.15 L4：替代 core→storage 的运行时 import 违规。
    """

    def select(self, model: str) -> dict[str, Any] | None:
        """查询指定 model 的统计。返回 dict 或 None。"""
        ...

    def upsert(
        self,
        model: str,
        cjk_ratio: float,
        ascii_ratio: float,
        base_overhead: int,
        sample_count: int,
        last_updated: str,
    ) -> None:
        """插入或更新指定 model 的统计。"""
        ...


@dataclass
class TokenStats:
    """单个 model 的 token 计数学习统计。"""

    cjk_ratio: float = 1.0
    ascii_ratio: float = 0.25
    base_overhead: int = 0
    sample_count: int = 0
    last_updated: str = ""  # ISO 格式时间戳


def load_token_stats(
    model: str,
    repo: TokenStatsRepository | None = None,
) -> TokenStats | None:
    """从 repository 加载指定 model 的 token 统计。

    Args:
        model: 模型名称（如 "qwen3.5-abliterated:9b"）。
        repo: 持久化实现。None 时返回 None（纯内存模式）。

    Returns:
        ``TokenStats`` 或 None（无记录）。
    """
    if repo is None:
        return None
    data = repo.select(model)
    if data is None:
        return None
    return TokenStats(**data)


def save_token_stats(
    model: str,
    stats: TokenStats,
    repo: TokenStatsRepository | None = None,
) -> None:
    """写入 repository 保存指定 model 的 token 统计。

    滑动平均的原子性由 update_token_stats 的事务保证。

    Args:
        model: 模型名称。
        stats: TokenStats 实例。
        repo: 持久化实现。None 时跳过（纯内存模式）。
    """
    if repo is None:
        return
    repo.upsert(
        model,
        stats.cjk_ratio,
        stats.ascii_ratio,
        stats.base_overhead,
        stats.sample_count,
        stats.last_updated,
    )


def measure_real_tokens(
    ollama_url: str,
    model: str,
    text: str,
    timeout: float = 30.0,
) -> int | None:
    """调用 ollama /api/generate + num_predict=1 实测文本的真实 token 数。

    Args:
        ollama_url: Ollama 服务地址。
        model: 模型名称。
        text: 待计数文本。
        timeout: 请求超时（秒）。

    Returns:
        真实 token 数（``prompt_eval_count``），失败时返回 None。
    """
    if not text:
        return 0
    url = ollama_url.rstrip("/") + "/api/generate"
    body = {
        "model": model,
        "prompt": text,
        "stream": False,
        "options": {
            "temperature": 0,
            "num_predict": 1,  # 仅生成 1 token，最小化耗时
        },
    }
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(url, json=body)
    except (httpx.ConnectError, httpx.TimeoutException, httpx.HTTPError) as e:
        logger.warning("ollama tokenize 调用失败（不影响翻译）: %s", e)
        return None

    if resp.status_code != 200:
        logger.warning("ollama /api/generate 返回 %s（不影响翻译）", resp.status_code)
        return None

    try:
        data = resp.json()
    except json.JSONDecodeError as e:
        logger.warning("ollama /api/generate 返回非 JSON: %s", e)
        return None

    # prompt_eval_count 是输入 prompt 的真实 token 数
    return data.get("prompt_eval_count")


def _count_cjk_and_ascii(text: str) -> tuple[int, int]:
    """统计文本中的 CJK 字符数和非 CJK 字符数。

    与 budget.py 的 _is_cjk 保持一致（ord(c) > 0x2E80 粗判）。
    """
    cjk_count = 0
    for char in text:
        if ord(char) > 0x2E80:
            cjk_count += 1
    return cjk_count, len(text) - cjk_count


def fit_coefficients(
    samples: list[tuple[int, int, int]],
) -> tuple[float, float, int] | None:
    """用最小二乘法拟合 cjk_ratio / ascii_ratio / base_overhead。

    模型：real_tokens = base_overhead + cjk_count x cjk_ratio + ascii_count x ascii_ratio

    Args:
        samples: ``[(cjk_count, ascii_count, real_tokens), ...]`` 列表。

    Returns:
        ``(cjk_ratio, ascii_ratio, base_overhead)`` 或 None（样本不足 / 拟合失败）。
    """
    if len(samples) < MIN_SAMPLES:
        logger.info("样本数 %d < %d，跳过拟合", len(samples), MIN_SAMPLES)
        return None

    # 构造线性方程组 Ax=b，x = [cjk_ratio, ascii_ratio, base_overhead]
    # 每个样本：cjk x cjk_ratio + ascii x ascii_ratio + 1 x base_overhead = real
    n = len(samples)
    # 正规方程：A^T A x = A^T b
    # A = [[cjk_i, ascii_i, 1] for i in range(n)]
    # 计算 A^T A 和 A^T b
    sum_cjk_cjk = sum(s[0] * s[0] for s in samples)
    sum_cjk_ascii = sum(s[0] * s[1] for s in samples)
    sum_cjk_1 = sum(s[0] for s in samples)
    sum_ascii_ascii = sum(s[1] * s[1] for s in samples)
    sum_ascii_1 = sum(s[1] for s in samples)
    sum_1_1 = n
    sum_cjk_real = sum(s[0] * s[2] for s in samples)
    sum_ascii_real = sum(s[1] * s[2] for s in samples)
    sum_1_real = sum(s[2] for s in samples)

    # 3x3 矩阵
    ata = [
        [sum_cjk_cjk, sum_cjk_ascii, sum_cjk_1],
        [sum_cjk_ascii, sum_ascii_ascii, sum_ascii_1],
        [sum_cjk_1, sum_ascii_1, sum_1_1],
    ]
    atb = [sum_cjk_real, sum_ascii_real, sum_1_real]

    # 用 Cramer 法则求解 3x3 线性方程组
    det = _det3x3(ata)
    if abs(det) < 1e-10:
        logger.warning("拟合矩阵行列式为 0，无法拟合（样本可能线性相关）")
        return None

    cjk_ratio = _det3x3(_replace_column(ata, atb, 0)) / det
    ascii_ratio = _det3x3(_replace_column(ata, atb, 1)) / det
    base_overhead = _det3x3(_replace_column(ata, atb, 2)) / det

    # 健壮性检查：系数应为非负
    if cjk_ratio < 0 or ascii_ratio < 0 or base_overhead < 0:
        logger.warning(
            "拟合系数为负（cjk_ratio=%.3f, ascii_ratio=%.3f, base_overhead=%.3f），跳过更新",
            cjk_ratio, ascii_ratio, base_overhead,
        )
        return None

    return cjk_ratio, ascii_ratio, int(round(base_overhead))


def _det3x3(m: list[list[float]]) -> float:
    """计算 3x3 矩阵行列式。"""
    return (
        m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
        - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
        + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
    )


def _replace_column(
    m: list[list[float]], col: list[float], idx: int
) -> list[list[float]]:
    """用 col 替换 m 的第 idx 列，返回新矩阵（不修改原矩阵）。"""
    result = [row[:] for row in m]
    for i in range(3):
        result[i][idx] = col[i]
    return result


def update_token_stats(
    model: str,
    new_cjk_ratio: float,
    new_ascii_ratio: float,
    new_base_overhead: int,
    sample_count: int,
    repo: TokenStatsRepository | None = None,
) -> TokenStats:
    """用滑动平均更新 token 统计并持久化。

    Args:
        model: 模型名称。
        new_cjk_ratio: 本次拟合的 CJK 系数（未乘安全系数）。
        new_ascii_ratio: 本次拟合的 ASCII 系数（未乘安全系数）。
        new_base_overhead: 本次拟合的固定开销。
        sample_count: 本次样本数。
        repo: 持久化实现。None 时跳过持久化（纯内存模式）。

    Returns:
        更新后的 ``TokenStats``（已乘安全系数）。
    """
    old_data = repo.select(model) if repo is not None else None
    if old_data is None:
        # 首次学习或纯内存模式：直接用新值
        old_cjk = new_cjk_ratio
        old_ascii = new_ascii_ratio
        old_overhead = new_base_overhead
    else:
        # 滑动平均：new = old x 0.7 + sample x 0.3
        # 注意：old 中存的已是乘过安全系数的值，需先除以安全系数还原
        old_cjk = old_data["cjk_ratio"] / SAFETY_FACTOR
        old_ascii = old_data["ascii_ratio"] / SAFETY_FACTOR
        old_overhead = old_data["base_overhead"]

    blended_cjk = old_cjk * OLD_WEIGHT + new_cjk_ratio * SAMPLE_WEIGHT
    blended_ascii = old_ascii * OLD_WEIGHT + new_ascii_ratio * SAMPLE_WEIGHT
    blended_overhead = int(round(old_overhead * OLD_WEIGHT + new_base_overhead * SAMPLE_WEIGHT))

    # 乘安全系数（保守分块），base_overhead 不乘
    stats = TokenStats(
        cjk_ratio=blended_cjk * SAFETY_FACTOR,
        ascii_ratio=blended_ascii * SAFETY_FACTOR,
        base_overhead=blended_overhead,
        sample_count=sample_count,
        last_updated=_now_iso(),
    )

    if repo is not None:
        repo.upsert(
            model,
            stats.cjk_ratio,
            stats.ascii_ratio,
            stats.base_overhead,
            stats.sample_count,
            stats.last_updated,
        )

    logger.info(
        "token 统计更新：model=%s, cjk_ratio=%.3f, ascii_ratio=%.3f, base_overhead=%d, samples=%d",
        model, stats.cjk_ratio, stats.ascii_ratio, stats.base_overhead, sample_count,
    )
    return stats


def _now_iso() -> str:
    """返回当前时间的 ISO 格式字符串。"""
    from datetime import datetime
    return datetime.now().isoformat(timespec="seconds")


def learn_token_stats(
    ollama_url: str,
    model: str,
    texts: list[str],
    timeout: float = 30.0,
    repo: TokenStatsRepository | None = None,
) -> TokenStats | None:
    """对全量 texts 学习 token 统计并更新持久化。

    Args:
        ollama_url: Ollama 服务地址。
        model: 模型名称。
        texts: 待学习的文本列表（全量，不抽样）。
        timeout: 单次 API 调用超时（秒）。
        repo: 持久化实现。None 时跳过持久化（纯内存模式）。

    Returns:
        更新后的 ``TokenStats`` 或 None（学习失败）。
    """
    if not texts:
        logger.info("无文本可学习，跳过 token 统计更新")
        return None

    # 收集样本：(cjk_count, ascii_count, real_tokens)
    samples: list[tuple[int, int, int]] = []
    for text in texts:
        real = measure_real_tokens(ollama_url, model, text, timeout)
        if real is None:
            continue
        cjk, ascii_count = _count_cjk_and_ascii(text)
        samples.append((cjk, ascii_count, real))

    if not samples:
        logger.warning("所有样本采集失败，跳过 token 统计更新")
        return None

    # 拟合系数
    fitted = fit_coefficients(samples)
    if fitted is None:
        return None

    new_cjk, new_ascii, new_overhead = fitted
    # 滑动平均更新并持久化
    return update_token_stats(
        model=model,
        new_cjk_ratio=new_cjk,
        new_ascii_ratio=new_ascii,
        new_base_overhead=new_overhead,
        sample_count=len(samples),
        repo=repo,
    )


class TokenStatsLearner:
    """自适应 token 计数学习器，封装学习逻辑与持久化注入。

    Args:
        repo: 持久化实现。None 时跳过持久化（纯内存模式）。
    """

    def __init__(self, repo: TokenStatsRepository | None = None):
        self._repo = repo

    def learn(
        self,
        ollama_url: str,
        model: str,
        texts: list[str],
        timeout: float = 30.0,
    ) -> TokenStats | None:
        """对全量 texts 学习 token 统计并更新持久化。

        Args:
            ollama_url: Ollama 服务地址。
            model: 模型名称。
            texts: 待学习的文本列表。
            timeout: 单次 API 调用超时（秒）。

        Returns:
            更新后的 ``TokenStats`` 或 None（学习失败）。
        """
        return learn_token_stats(
            ollama_url=ollama_url,
            model=model,
            texts=texts,
            timeout=timeout,
            repo=self._repo,
        )

    @property
    def repo(self) -> TokenStatsRepository | None:
        """返回当前 repository 实例。"""
        return self._repo