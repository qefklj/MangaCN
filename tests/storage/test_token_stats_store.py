"""V2.1.5：自适应 token 计数学习与持久化测试。

本文件从 tests/core/ 迁移至此，因测试内容同时涵盖：
- core.token_stats（自适应学习逻辑：fit_coefficients、update_token_stats 等）
- storage.token_stats_store（SQLite 读写、迁移）

两类用例高度混杂无法干净拆分，整体移至 storage 层，
core.token_stats 的集成用例在本文件通过 fixture 间接覆盖。
单体测试（fit_coefficients 等纯函数）保留在 core 层。

V2.1.5 迁移：从 JSON 文件改为 SQLite 存储，测试同步适配。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_db(tmp_path: Path):
    """V2.1.5：每个测试自动重定向数据库路径到临时目录。

    替代 V1.19.2 的 monkeypatch.setattr(Path, "home", ...) 方式，
    避免测试写入真实的 ~/.manga_translator/token_stats.db 污染用户数据。
    """
    from manga_translator.storage import token_stats_store

    token_stats_store.set_db_path(tmp_path / "test.db")
    yield
    token_stats_store.set_db_path(None)


def test_token_stats_default():
    """V1.19.2：TokenStats 默认值。"""
    from manga_translator.core.token_stats import TokenStats

    stats = TokenStats()
    assert stats.cjk_ratio == 1.0
    assert stats.ascii_ratio == 0.25
    assert stats.base_overhead == 0
    assert stats.sample_count == 0
    assert stats.last_updated == ""


def test_load_token_stats_file_not_exist(tmp_path):
    """V2.1.5：数据库无记录时返回 None。"""
    from manga_translator.core import token_stats

    result = token_stats.load_token_stats("qwen3.5:9b")
    assert result is None


def test_save_load_token_stats_roundtrip(tmp_path):
    """V2.1.5：save 后 load 能读回相同数据。"""
    from manga_translator.core import token_stats
    from manga_translator.core.token_stats import TokenStats
    from manga_translator.storage.token_stats_store import SQLiteTokenStatsRepository

    repo = SQLiteTokenStatsRepository()
    stats = TokenStats(
        cjk_ratio=0.77,
        ascii_ratio=0.20,
        base_overhead=11,
        sample_count=150,
        last_updated="2026-07-27T00:00:00",
    )
    token_stats.save_token_stats("qwen3.5:9b", stats, repo=repo)

    loaded = token_stats.load_token_stats("qwen3.5:9b", repo=repo)
    assert loaded is not None
    assert loaded.cjk_ratio == 0.77
    assert loaded.ascii_ratio == 0.20
    assert loaded.base_overhead == 11
    assert loaded.sample_count == 150


def test_save_token_stats_multiple_models(tmp_path):
    """V2.1.5：save 多个 model 的统计不互相覆盖。"""
    from manga_translator.core import token_stats
    from manga_translator.core.token_stats import TokenStats
    from manga_translator.storage.token_stats_store import SQLiteTokenStatsRepository

    repo = SQLiteTokenStatsRepository()
    token_stats.save_token_stats("model_a", TokenStats(cjk_ratio=0.7), repo=repo)
    token_stats.save_token_stats("model_b", TokenStats(cjk_ratio=0.8), repo=repo)

    a = token_stats.load_token_stats("model_a", repo=repo)
    b = token_stats.load_token_stats("model_b", repo=repo)
    assert a is not None and a.cjk_ratio == 0.7
    assert b is not None and b.cjk_ratio == 0.8


def test_fit_coefficients_insufficient_samples():
    """V1.19.2：样本数不足时返回 None。"""
    from manga_translator.core.token_stats import MIN_SAMPLES, fit_coefficients

    samples = [(1, 2, 50), (3, 4, 100)]  # 2 个样本 < MIN_SAMPLES
    assert len(samples) < MIN_SAMPLES
    result = fit_coefficients(samples)
    assert result is None


def test_fit_coefficients_basic(tmp_path):
    """V1.19.2：最小二乘法拟合正常数据。"""
    from manga_translator.core.token_stats import fit_coefficients

    # 预设：real = 10 + 3 * cjk + 0.5 * ascii
    # 注意：cjk 和 ascii 独立变化，避免矩阵奇异
    samples = [
        (cjk, ascii_count, 10 + 3 * cjk + 0.5 * ascii_count)
        for cjk in range(1, 8)
        for ascii_count in range(1, 8)
    ]
    result = fit_coefficients(samples)
    assert result is not None
    cjk_ratio, ascii_ratio, base_overhead = result
    assert abs(cjk_ratio - 3.0) < 0.1
    assert abs(ascii_ratio - 0.5) < 0.1
    assert abs(base_overhead - 10) < 1


def test_fit_coefficients_negative_rejected(tmp_path):
    """V1.19.2：负系数被拒绝（返回 None）。"""
    from manga_translator.core.token_stats import MIN_SAMPLES, fit_coefficients

    # 模拟负系数数据：cjk 与 real 负相关
    samples = [
        (cjk, ascii_count, 50 - cjk * 3)
        for cjk in range(1, 6)
        for ascii_count in range(1, 6)
    ]  # 25 个样本，cjk_ratio 应拟合为 -3（负），触发负系数检查
    assert len(samples) >= MIN_SAMPLES
    result = fit_coefficients(samples)
    assert result is None


def test_update_token_stats_first_time(tmp_path):
    """V2.1.5：首次学习（无旧记录）直接用新值乘安全系数。"""
    from manga_translator.core import token_stats

    stats = token_stats.update_token_stats(
        model="qwen3.5:9b",
        new_cjk_ratio=0.7,
        new_ascii_ratio=0.20,
        new_base_overhead=11,
        sample_count=100,
    )
    # 首次学习：直接用新值乘安全系数
    assert abs(stats.cjk_ratio - 0.7 * token_stats.SAFETY_FACTOR) < 0.001
    assert abs(stats.ascii_ratio - 0.20 * token_stats.SAFETY_FACTOR) < 0.001
    # base_overhead 不乘安全系数
    assert stats.base_overhead == 11
    assert stats.sample_count == 100


def test_update_token_stats_sliding_average(tmp_path):
    """V2.1.5：已有旧记录时用滑动平均更新。"""
    from manga_translator.core import token_stats
    from manga_translator.core.token_stats import TokenStats
    from manga_translator.storage.token_stats_store import SQLiteTokenStatsRepository

    repo = SQLiteTokenStatsRepository()

    # 先存一个旧记录（已乘安全系数）
    token_stats.save_token_stats(
        "qwen3.5:9b",
        TokenStats(
            cjk_ratio=0.77,  # 0.7 * 1.1
            ascii_ratio=0.22,  # 0.2 * 1.1
            base_overhead=11,
            sample_count=100,
        ),
        repo=repo,
    )

    # 用新值更新：new_cjk=0.8, new_ascii=0.25, new_overhead=12
    stats = token_stats.update_token_stats(
        model="qwen3.5:9b",
        new_cjk_ratio=0.8,
        new_ascii_ratio=0.25,
        new_base_overhead=12,
        sample_count=200,
        repo=repo,
    )
    # 滑动平均：old(还原) x 0.7 + new x 0.3，再乘安全系数
    expected_cjk = (0.7 * 0.7 + 0.8 * 0.3) * token_stats.SAFETY_FACTOR
    expected_ascii = (0.2 * 0.7 + 0.25 * 0.3) * token_stats.SAFETY_FACTOR
    expected_overhead = round(11 * 0.7 + 12 * 0.3)
    assert abs(stats.cjk_ratio - expected_cjk) < 0.001
    assert abs(stats.ascii_ratio - expected_ascii) < 0.001
    assert stats.base_overhead == expected_overhead
    assert stats.sample_count == 200


def test_measure_real_tokens_success(monkeypatch):
    """V1.19.2：mock ollama /api/generate 返回 prompt_eval_count。"""
    from manga_translator.core import token_stats

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"prompt_eval_count": 42}

    def fake_post(self, url, **kwargs):
        return FakeResponse()

    monkeypatch.setattr("httpx.Client.post", fake_post)

    result = token_stats.measure_real_tokens(
        ollama_url="http://localhost:11434",
        model="qwen3.5:9b",
        text="测试文本",
    )
    assert result == 42


def test_measure_real_tokens_empty_text():
    """V1.19.2：空文本返回 0。"""
    from manga_translator.core import token_stats

    result = token_stats.measure_real_tokens(
        ollama_url="http://localhost:11434",
        model="qwen3.5:9b",
        text="",
    )
    assert result == 0


def test_measure_real_tokens_http_error(monkeypatch):
    """V1.19.2：HTTP 错误返回 None。"""
    from manga_translator.core import token_stats

    def fake_post(self, url, **kwargs):
        raise httpx.ConnectError("connection refused")

    import httpx

    monkeypatch.setattr("httpx.Client.post", fake_post)

    result = token_stats.measure_real_tokens(
        ollama_url="http://localhost:11434",
        model="qwen3.5:9b",
        text="测试文本",
    )
    assert result is None


def test_update_token_stats_concurrent_no_data_loss(tmp_path):
    """V2.1.5：多线程并发 update_token_stats 不丢失样本。

    验证 SQLite 事务保证滑动平均的原子性：
    - 10 个线程并发调用 update_token_stats
    - 每个线程传入不同的 new_cjk_ratio
    - 最终 cjk_ratio 应是某次完整的滑动平均结果（非半截值）
    """
    import threading

    from manga_translator.core import token_stats
    from manga_translator.storage.token_stats_store import SQLiteTokenStatsRepository

    repo = SQLiteTokenStatsRepository()
    results: list[token_stats.TokenStats] = []
    results_lock = threading.Lock()

    def worker(ratio: float):
        stats = token_stats.update_token_stats(
            model="qwen3.5:9b",
            new_cjk_ratio=ratio,
            new_ascii_ratio=0.20,
            new_base_overhead=11,
            sample_count=100,
            repo=repo,
        )
        with results_lock:
            results.append(stats)

    threads = [
        threading.Thread(target=worker, args=(0.7 + i * 0.01,))
        for i in range(10)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # 验证所有线程都成功完成（无异常）
    assert len(results) == 10

    # 验证数据库中最终只有一条记录（model 主键唯一）
    final = token_stats.load_token_stats("qwen3.5:9b", repo=repo)
    assert final is not None
    assert final.sample_count == 100  # 最后一次写入的值
    # cjk_ratio 应在 0.7 ~ 0.79 的滑动平均范围内
    assert 0.7 * token_stats.SAFETY_FACTOR <= final.cjk_ratio <= 0.8 * token_stats.SAFETY_FACTOR


def test_migrate_from_json(tmp_path, monkeypatch):
    """V2.1.5：旧 token_stats.json 自动迁移到 SQLite。

    复用 autouse 的临时路径，用 monkeypatch Path.home 让迁移逻辑读到 fake_home 下的 JSON。
    JSON 路径由迁移逻辑运行时通过 Path.home() 计算，db 路径由 set_db_path 覆盖。
    """
    from manga_translator.storage import token_stats_store

    # 1. 准备 fake_home 下的旧 JSON 文件
    fake_home = tmp_path / "fake_home"
    fake_manga_dir = fake_home / ".manga_translator"
    fake_manga_dir.mkdir(parents=True)
    json_path = fake_manga_dir / "token_stats.json"
    json_path.write_text(
        json.dumps(
            {
                "version": 1,
                "models": {
                    "qwen3.5:9b": {
                        "cjk_ratio": 0.77,
                        "ascii_ratio": 0.22,
                        "base_overhead": 11,
                        "sample_count": 150,
                        "last_updated": "2026-07-27T00:00:00",
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    # 2. monkeypatch Path.home 指向 fake_home（迁移逻辑运行时计算）
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    # 3. 重定向 db 路径到 fake_home 下（覆盖 autouse 的 tmp_path/test.db）
    token_stats_store.set_db_path(fake_manga_dir / "test.db")

    # 4. 触发数据库初始化（首次连接会执行迁移）
    from manga_translator.core import token_stats
    from manga_translator.storage.token_stats_store import SQLiteTokenStatsRepository

    repo = SQLiteTokenStatsRepository()
    loaded = token_stats.load_token_stats("qwen3.5:9b", repo=repo)

    # 5. 验证迁移结果
    assert loaded is not None
    assert loaded.cjk_ratio == 0.77
    assert loaded.sample_count == 150
    # 6. 验证 JSON 已重命名为 .bak
    assert not json_path.exists()
    assert json_path.with_suffix(".json.bak").exists()
    # autouse fixture 会在 yield 后清理 set_db_path，无需手动清理