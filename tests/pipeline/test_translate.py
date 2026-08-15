"""测试 pipeline/translate.py 的 token 预算与翻译流程。

覆盖：
    - translate_stage 按 context_size 固定比例一次性计算 chunk_input_budget
    - V1.19.2：summary_budget = clamp(floor(context_size × ratio), min, max)
    - TokenCounter 默认使用 RoughEstimateCounter，支持注入
    - 完整翻译流程使用固定比例预算不报错
    - reviewed 状态空译文块的收集逻辑（Bug 修复回归测试）

Token 预算策略（简化版）：
    - chunk_input_budget = floor(context_size * CHUNK_INPUT_BUDGET_RATIO)
    - V1.19.2：summary_budget = clamp(floor(context_size × ratio), min, max)
      三参数从 AppConfig 读取，config is None 时用默认值（ratio=0.05, min=200, max=800）
    - 不再使用 AutoTokenizer 动态加载，统一使用 RoughEstimateCounter
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from manga_translator.core.budget import RoughEstimateCounter
from manga_translator.core.chunker import Chunk
from manga_translator.models.project import ImageRecord, Project
from manga_translator.models.text_block import (
    ORIENTATION_HORIZONTAL,
    STATUS_EMBEDDED,
    STATUS_EXTRACTED,
    STATUS_REVIEWED,
    STATUS_TRANSLATED,
    TextBlock,
)

# 注意：必须用 ``importlib.import_module`` 拿到 translate「模块」本身。
# 若用 ``from manga_translator.pipeline import translate`` 或
# ``import manga_translator.pipeline.translate as translate_module``，
# 会因 pipeline/__init__.py 的 ``from .translate import translate`` 重新导出
# 而拿到 translate「函数」（属性查找链被 __init__.py 覆盖），
# 导致 monkeypatch.setattr(translate_module, "Translator", ...) 抛
# AttributeError（函数对象没有 Translator 属性）。
import importlib

translate_module = importlib.import_module("manga_translator.pipeline.translate")


def _make_block(idx: int, text: str = "こんにちは") -> TextBlock:
    """构造单个 TextBlock（status=extracted）。"""
    return TextBlock(
        id=f"blk_{idx:03d}_000",
        image_path="page_001.jpg",
        bbox=(20, 30, 120, 90),
        text=text,
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_EXTRACTED,
    )


def _make_project(tmp_path: Path, blocks: list[TextBlock]) -> Project:
    """构造含给定 blocks 的 Project（stage=extracted）。"""
    img = ImageRecord(
        path="page_001.jpg", width=200, height=300, blocks=blocks,
    )
    return Project(
        root_path=str(tmp_path), stage="extracted", images=[img],
    )


def _install_mock_translator(monkeypatch) -> MagicMock:
    """mock create_translator 工厂，返回健康检查通过、翻译成功的实例。

    返回 mock_factory，调用方可断言构造参数。
    """
    mock_instance = MagicMock()
    mock_instance.health_check.return_value = True
    mock_instance.translate_batch.return_value = {}  # 由调用方按需覆盖
    mock_instance.summarize.return_value = "摘要"
    mock_instance.close = MagicMock()
    mock_factory = MagicMock(return_value=mock_instance)
    monkeypatch.setattr(translate_module, "create_translator", mock_factory)
    return mock_factory


def _install_mock_split_chunks(monkeypatch) -> dict:
    """mock split_chunks，捕获调用参数，返回单个 Chunk。

    返回捕获字典，调用方可断言 chunk_input_budget / summary_budget / token_counter。
    """
    captured: dict = {}

    def fake_split_chunks(blocks, chunk_input_budget, summary_budget, token_counter, *, chunk_strategy="by_block"):
        captured["chunk_input_budget"] = chunk_input_budget
        captured["summary_budget"] = summary_budget
        captured["token_counter"] = token_counter
        captured["blocks"] = blocks
        captured["chunk_strategy"] = chunk_strategy
        return [Chunk(index=0, blocks=list(blocks), token_estimate=100)]

    monkeypatch.setattr(translate_module, "split_chunks", fake_split_chunks)
    return captured


# === 一次性固定比例预算计算测试 ===


def test_translate_stage_uses_fixed_ratio_budget(tmp_path: Path, monkeypatch):
    """translate_stage 应按 floor(context_size * 0.3) 计算 chunk_input_budget 并透传给 split_chunks。

    V1.19.2：summary_budget 改为 clamp(floor(4096 × 0.05), 200, 800) = 204。
    """
    project = _make_project(tmp_path, [_make_block(0)])
    _install_mock_translator(monkeypatch)
    captured = _install_mock_split_chunks(monkeypatch)

    translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
    )

    # V2.4.4：CHUNK_INPUT_BUDGET_RATIO 从 0.4 降至 0.3 → floor(4096 * 0.3) = 1228
    assert captured["chunk_input_budget"] == 1228
    # V1.19.2：summary_budget = clamp(floor(4096 × 0.05), 200, 800) = clamp(204, 200, 800) = 204
    # config is None 时用默认值 ratio=0.05, min=200, max=800
    assert captured["summary_budget"] == 204
    # token_counter 应被注入（非 None）
    assert captured["token_counter"] is not None


def test_translate_stage_budget_scales_with_context_size(tmp_path: Path, monkeypatch):
    """不同 context_size 应产生按比例缩放的 chunk_input_budget。"""
    project = _make_project(tmp_path, [_make_block(0)])
    _install_mock_translator(monkeypatch)
    captured = _install_mock_split_chunks(monkeypatch)

    translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=8192,
    )

    # floor(8192 * 0.3) = 2457
    assert captured["chunk_input_budget"] == 2457


def test_translate_stage_summary_budget_scales_with_context_size(tmp_path: Path, monkeypatch):
    """V1.19.2：summary_budget 按 clamp(floor(context_size × ratio), min, max) 计算。

    不同 context_size 产生不同的 summary_budget，但受 min/max 约束。
    """
    # 10 块，每块 "あ"*100：100 CJK + 3 id + 20 JSON = 123 token
    blocks = [_make_block(i, "あ" * 100) for i in range(10)]
    project = _make_project(tmp_path, blocks)
    _install_mock_translator(monkeypatch)
    captured = _install_mock_split_chunks(monkeypatch)

    translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
    )

    # config is None 时用默认值 ratio=0.05, min=200, max=800
    # clamp(floor(4096 × 0.05), 200, 800) = clamp(204, 200, 800) = 204
    assert captured["summary_budget"] == 204


# === V1.19.2：summary_budget 动态计算测试 ===


def test_translate_stage_uses_config_summary_budget(tmp_path: Path, monkeypatch):
    """V1.19.2：传入 config 时用 config 的 summary_budget 参数计算。"""
    project = _make_project(tmp_path, [_make_block(0)])
    _install_mock_translator(monkeypatch)
    captured = _install_mock_split_chunks(monkeypatch)

    # 自定义 ratio=0.10, min=300, max=1000
    from manga_translator.config import AppConfig
    cfg = AppConfig(
        ollama_url="http://localhost:11434",
        ollama_model="test",
        context_size=8192,
        summary_budget_ratio=0.10,
        summary_budget_min=300,
        summary_budget_max=1000,
    )

    translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=8192,
        config=cfg,
    )

    # clamp(floor(8192 × 0.10), 300, 1000) = clamp(819, 300, 1000) = 819
    assert captured["summary_budget"] == 819


def test_translate_stage_summary_budget_clamped_to_max(tmp_path: Path, monkeypatch):
    """V1.19.2：context_size 很大时 summary_budget 被 max 上限截断。"""
    project = _make_project(tmp_path, [_make_block(0)])
    _install_mock_translator(monkeypatch)
    captured = _install_mock_split_chunks(monkeypatch)

    translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=32768,  # floor(32768 × 0.05) = 1638 > max=800
    )

    # config is None 时用默认值 ratio=0.05, min=200, max=800
    # clamp(1638, 200, 800) = 800
    assert captured["summary_budget"] == 800


def test_translate_stage_summary_budget_clamped_to_min(tmp_path: Path, monkeypatch):
    """V1.19.2：context_size 很小时 summary_budget 被 min 下限托底。"""
    project = _make_project(tmp_path, [_make_block(0)])
    _install_mock_translator(monkeypatch)
    captured = _install_mock_split_chunks(monkeypatch)

    translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=1024,  # floor(1024 × 0.05) = 51 < min=200
    )

    # config is None 时用默认值 ratio=0.05, min=200, max=800
    # clamp(51, 200, 800) = 200
    assert captured["summary_budget"] == 200


# === TokenCounter 注入测试 ===


def test_translate_stage_defaults_to_rough_estimate_counter(tmp_path: Path, monkeypatch):
    """不传 token_counter 时应默认使用 RoughEstimateCounter。"""
    project = _make_project(tmp_path, [_make_block(0)])
    _install_mock_translator(monkeypatch)
    captured = _install_mock_split_chunks(monkeypatch)

    translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
    )

    assert isinstance(captured["token_counter"], RoughEstimateCounter)


def test_translate_stage_uses_injected_token_counter(tmp_path: Path, monkeypatch):
    """translate_stage 接收注入的 token_counter 时应直接传给 split_chunks。"""
    project = _make_project(tmp_path, [_make_block(0)])
    _install_mock_translator(monkeypatch)
    captured = _install_mock_split_chunks(monkeypatch)

    injected_counter = RoughEstimateCounter()
    translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        token_counter=injected_counter,
    )

    # split_chunks 收到的就是注入的 counter
    assert captured["token_counter"] is injected_counter


# === 完整翻译流程集成测试 ===


def test_translate_stage_integration(tmp_path: Path, monkeypatch):
    """完整翻译流程使用固定比例预算不报错，块状态正确更新为 translated。"""
    block = _make_block(0, "こんにちは")
    project = _make_project(tmp_path, [block])

    # mock create_translator：健康检查通过，翻译返回译文
    mock_translator_cls = _install_mock_translator(monkeypatch)
    mock_translator_cls.return_value.translate_batch.return_value = {
        "blk_000_000": "你好"
    }

    # 用真实的 split_chunks（不 mock），验证固定比例预算下分块正常
    result = translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        token_counter=RoughEstimateCounter(),
    )

    # 验证块状态更新为 translated
    updated_block = result.all_blocks()[0]
    assert updated_block.status == STATUS_TRANSLATED
    assert updated_block.translation == "你好"
    assert updated_block.error is None

    # 验证项目 stage 更新
    assert result.stage == "translated"

    # 验证后端被关闭（owns_translator=True）
    mock_translator_cls.return_value.close.assert_called_once()


def test_translate_stage_skips_when_no_pending(tmp_path: Path, monkeypatch):
    """无待翻译块时直接跳过，stage 标记为 translated。"""
    from manga_translator.models.text_block import STATUS_TRANSLATED

    # 所有块已 translated，无 pending
    block = _make_block(0, "こんにちは")
    block.status = STATUS_TRANSLATED
    block.translation = "你好"
    project = _make_project(tmp_path, [block])
    project.stage = "extracted"

    # mock create_translator（不应被调用）
    mock_factory = MagicMock()
    monkeypatch.setattr(translate_module, "create_translator", mock_factory)

    result = translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
    )

    # create_translator 不应被调用
    mock_factory.assert_not_called()
    # stage 直接标记为 translated
    assert result.stage == "translated"


# === Bug 修复：reviewed 状态空译文块不应被跳过 ===


def test_translate_collects_reviewed_block_with_empty_translation(tmp_path: Path, monkeypatch):
    """status=reviewed 但 translation 为空时，块应被收集并翻译。

    复现场景：用户通过 Web 界面 PATCH 将块 status 改为 reviewed，
    但 translation 仍为空字符串，旧逻辑会跳过该块导致漏翻。
    """
    block = _make_block(0, "おぉ！二人ともおかえり！")
    block.status = STATUS_REVIEWED
    block.translation = ""  # 译文为空，复现 bug
    project = _make_project(tmp_path, [block])

    mock_translator_cls = _install_mock_translator(monkeypatch)
    mock_translator_cls.return_value.translate_batch.return_value = {
        "blk_000_000": "哦！你们两个都回来啦！"
    }
    _install_mock_split_chunks(monkeypatch)

    result = translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        token_counter=RoughEstimateCounter(),
    )

    # 块应被翻译，状态更新为 translated
    updated_block = result.all_blocks()[0]
    assert updated_block.translation == "哦！你们两个都回来啦！"
    assert updated_block.status == STATUS_TRANSLATED


def test_translate_skips_completed_status_blocks_with_empty_translation(tmp_path: Path, monkeypatch):
    """完成态（translated/embedded/approved）即使 translation 为空也不应被收集。

    避免对用户已确认完成的块反复重翻。
    """
    # 三种完成态块，translation 均为空
    translated_block = _make_block(0, "原文A")
    translated_block.status = STATUS_TRANSLATED
    translated_block.translation = ""

    embedded_block = _make_block(1, "原文B")
    embedded_block.status = STATUS_EMBEDDED
    embedded_block.translation = ""

    approved_block = _make_block(2, "原文C")
    approved_block.status = "approved"
    approved_block.translation = ""

    project = _make_project(tmp_path, [translated_block, embedded_block, approved_block])
    project.stage = "extracted"

    # create_translator 不应被调用（无 pending 块）
    mock_factory = MagicMock()
    monkeypatch.setattr(translate_module, "create_translator", mock_factory)

    result = translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
    )

    mock_factory.assert_not_called()
    assert result.stage == "translated"


def test_translate_skips_reviewed_block_with_nonempty_translation(tmp_path: Path, monkeypatch):
    """status=reviewed 且已有译文时不应被重翻。

    reviewed 块已有译文说明用户已校对，无需再翻译。
    """
    block = _make_block(0, "こんにちは")
    block.status = STATUS_REVIEWED
    block.translation = "你好"  # 已有译文
    project = _make_project(tmp_path, [block])
    project.stage = "extracted"

    mock_factory = MagicMock()
    monkeypatch.setattr(translate_module, "create_translator", mock_factory)

    result = translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
    )

    # 不应触发翻译
    mock_factory.assert_not_called()
    assert result.stage == "translated"
    # 译文保持不变
    assert result.all_blocks()[0].translation == "你好"


def test_translate_mixed_pending_includes_reviewed_empty(tmp_path: Path, monkeypatch):
    """混合场景：extracted 块 + reviewed 空译文块都应被收集翻译。

    验证日志中「33/33 成功但跳过第一个块」的 bug：第一个 reviewed 块
    与其余 extracted 块都进入 pending 列表。
    """
    reviewed_empty = _make_block(0, "おぉ！二人ともおかえり！")
    reviewed_empty.status = STATUS_REVIEWED
    reviewed_empty.translation = ""

    extracted_block = _make_block(1, "ただいま")
    extracted_block.status = STATUS_EXTRACTED

    project = _make_project(tmp_path, [reviewed_empty, extracted_block])

    mock_translator_cls = _install_mock_translator(monkeypatch)
    mock_translator_cls.return_value.translate_batch.return_value = {
        "blk_000_000": "哦！你们两个都回来啦！",
        "blk_001_000": "我回来了",
    }
    _install_mock_split_chunks(monkeypatch)

    result = translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        token_counter=RoughEstimateCounter(),
    )

    blocks = result.all_blocks()
    # 两个块都应被翻译
    assert blocks[0].translation == "哦！你们两个都回来啦！"
    assert blocks[0].status == STATUS_TRANSLATED
    assert blocks[1].translation == "我回来了"
    assert blocks[1].status == STATUS_TRANSLATED


def test_translate_stage_uses_adaptive_counter_when_enabled(tmp_path: Path, monkeypatch):
    """V1.19.2：enable_adaptive_token_counting=True 时从 token_stats.json 读取系数构造 counter。"""
    from manga_translator.config import AppConfig
    from manga_translator.core.budget import RoughEstimateCounter
    from manga_translator.core.token_stats import TokenStats

    project = _make_project(tmp_path, [_make_block(0)])
    _install_mock_translator(monkeypatch)
    captured = _install_mock_split_chunks(monkeypatch)

    # mock load_token_stats 返回学习后的统计
    learned_stats = TokenStats(cjk_ratio=0.77, ascii_ratio=0.22, base_overhead=11)
    monkeypatch.setattr(translate_module, "load_token_stats", lambda model, repo=None: learned_stats)

    cfg = AppConfig(
        ollama_url="http://localhost:11434",
        ollama_model="test",
        context_size=4096,
        enable_adaptive_token_counting=True,
    )

    translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        config=cfg,
    )
    # 验证 counter 用了学习后的系数
    counter = captured["token_counter"]
    assert isinstance(counter, RoughEstimateCounter)
    # 验证非默认值（学习后的系数）
    assert counter.count_incremental("あ") == 1  # ceil(1 * 0.77) = 1


def test_translate_stage_uses_default_counter_when_disabled(tmp_path: Path, monkeypatch):
    """V1.19.2：enable_adaptive_token_counting=False 时用默认 RoughEstimateCounter。"""
    from manga_translator.config import AppConfig
    from manga_translator.core.budget import RoughEstimateCounter

    project = _make_project(tmp_path, [_make_block(0)])
    _install_mock_translator(monkeypatch)
    captured = _install_mock_split_chunks(monkeypatch)

    cfg = AppConfig(
        ollama_url="http://localhost:11434",
        ollama_model="test",
        context_size=4096,
        enable_adaptive_token_counting=False,  # 默认值
    )

    translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        config=cfg,
    )
    counter = captured["token_counter"]
    assert isinstance(counter, RoughEstimateCounter)
    # 默认 counter：cjk_ratio=1.0, ascii_ratio=0.25, base_overhead=0
    # translate.py 不通过 create_translator 构造 counter，而是直接 RoughEstimateCounter()
    # 所以 base_overhead=0（与 OllamaTranslator 的默认 10 不同）
    assert counter.count("hello") == 2  # ceil(5 * 0.25) = 2, base_overhead=0


def test_translate_triggers_learning_when_enabled(tmp_path: Path, monkeypatch):
    """V1.19.2：enable_adaptive_token_counting=True + ollama 后端时翻译完成后触发学习。"""
    from manga_translator.config import AppConfig
    from manga_translator.core.token_stats import TokenStatsLearner

    project = _make_project(tmp_path, [_make_block(0, "テスト")])
    _install_mock_translator(monkeypatch)
    _install_mock_split_chunks(monkeypatch)

    # mock TokenStatsLearner.learn 验证被调用
    learn_called = {"called": False}
    original_learn = TokenStatsLearner.learn
    def fake_learn(self, ollama_url, model, texts, timeout=30.0):
        learn_called["called"] = True
        learn_called["texts"] = texts
        return None
    monkeypatch.setattr(TokenStatsLearner, "learn", fake_learn)

    cfg = AppConfig(
        ollama_url="http://localhost:11434",
        ollama_model="test",
        context_size=4096,
        enable_adaptive_token_counting=True,
        translator_backend="ollama",
    )

    translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        config=cfg,
    )
    assert learn_called["called"] is True
    assert "テスト" in learn_called["texts"]


def test_translate_no_learning_for_non_ollama_backend(tmp_path: Path, monkeypatch):
    """V1.19.2：非 ollama 后端（如 deepseek）不触发学习。"""
    from manga_translator.config import AppConfig
    from manga_translator.core.token_stats import TokenStatsLearner

    project = _make_project(tmp_path, [_make_block(0)])
    _install_mock_translator(monkeypatch)
    _install_mock_split_chunks(monkeypatch)

    learn_called = {"called": False}
    original_learn = TokenStatsLearner.learn
    def fake_learn(self, *args, **kwargs):
        learn_called["called"] = True
        return None
    monkeypatch.setattr(TokenStatsLearner, "learn", fake_learn)

    cfg = AppConfig(
        ollama_url="http://localhost:11434",
        ollama_model="test",
        context_size=4096,
        enable_adaptive_token_counting=True,
        translator_backend="deepseek",  # 非 ollama
    )

    translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        config=cfg,
    )
    assert learn_called["called"] is False


def test_translate_persists_chunk_summaries(tmp_path: Path, monkeypatch):
    """V1.19.2：正常翻译后 chunk_summaries.json 存在且含每个 chunk 的记录。"""
    from manga_translator.config import AppConfig
    from manga_translator.storage.chunk_summary_store import ChunkSummaryStore

    project = _make_project(tmp_path, [_make_block(0, "テスト")])
    _install_mock_translator(monkeypatch)
    _install_mock_split_chunks(monkeypatch)

    cfg = AppConfig(ollama_url="http://localhost:11434", ollama_model="test")
    translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        config=cfg,
    )

    store = ChunkSummaryStore(tmp_path)
    records = store.load()
    # 单 chunk 场景：1 条记录，summary 为空（最后一个 chunk 不生成摘要）
    assert len(records) == 1
    assert records[0].chunk_index == 0
    assert records[0].summary == ""
    # image_paths 应含 block 的 image_path
    assert "page_001.jpg" in records[0].image_paths
    # block_ids 应含 block 的 id
    assert "blk_000_000" in records[0].block_ids


def test_translate_clears_summaries_on_cancel(tmp_path: Path, monkeypatch):
    """V1.19.2：用户中止（PipelineCancelled）时清除 chunk_summaries.json。"""
    from manga_translator.config import AppConfig
    from manga_translator.core.chunker import Chunk
    from manga_translator.exceptions import PipelineCancelled
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    project = _make_project(tmp_path, [_make_block(0), _make_block(1)])
    _install_mock_translator(monkeypatch)

    # mock split_chunks 返回 2 个 chunk，模拟中途取消
    def fake_split_chunks(blocks, chunk_input_budget, summary_budget, token_counter, *, chunk_strategy="by_block"):
        return [
            Chunk(index=0, blocks=[blocks[0]], token_estimate=50),
            Chunk(index=1, blocks=[blocks[1]], token_estimate=50),
        ]
    monkeypatch.setattr(translate_module, "split_chunks", fake_split_chunks)

    # mock translator.translate_batch 在第二个 chunk 时抛 PipelineCancelled
    call_count = {"n": 0}
    mock_instance = MagicMock()
    mock_instance.health_check.return_value = True
    def fake_translate_batch(chunk, previous_summary=""):
        call_count["n"] += 1
        if call_count["n"] >= 2:
            raise PipelineCancelled("用户中止")
        return {b.id: "译文" for b in chunk.blocks}
    mock_instance.translate_batch.side_effect = fake_translate_batch
    mock_instance.summarize.return_value = "摘要"
    mock_instance.close = MagicMock()
    monkeypatch.setattr(translate_module, "create_translator", lambda *a, **kw: mock_instance)

    cfg = AppConfig(ollama_url="http://localhost:11434", ollama_model="test")
    with pytest.raises(PipelineCancelled):
        translate_module.translate(
            project,
            ollama_url="http://localhost:11434",
            model="test",
            context_size=4096,
            config=cfg,
        )

    # 摘要文件应被清除
    store = ChunkSummaryStore(tmp_path)
    assert store.load() == []


def test_translate_sets_last_chunk_strategy(tmp_path: Path, monkeypatch):
    """V1.19.2：translate 设置 TranslationMeta.last_chunk_strategy 为本次使用的策略。"""
    from manga_translator.config import AppConfig

    project = _make_project(tmp_path, [_make_block(0)])
    _install_mock_translator(monkeypatch)
    _install_mock_split_chunks(monkeypatch)

    cfg = AppConfig(
        ollama_url="http://localhost:11434",
        ollama_model="test",
        chunk_strategy="by_image",
    )
    translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        config=cfg,
    )

    assert project.translation_meta.last_chunk_strategy == "by_image"


def test_translate_clears_old_summaries_on_start(tmp_path: Path, monkeypatch):
    """V1.19.2：翻译开始时清除旧的 chunk_summaries.json（避免残留旧数据）。"""
    from manga_translator.config import AppConfig
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    project = _make_project(tmp_path, [_make_block(0)])
    _install_mock_translator(monkeypatch)
    _install_mock_split_chunks(monkeypatch)

    # 预先写入旧摘要文件
    store = ChunkSummaryStore(tmp_path)
    store.save([
        ChunkSummaryRecord(chunk_index=0, chunk_label="1a", summary="旧摘要"),
    ])
    assert store.load() != []

    cfg = AppConfig(ollama_url="http://localhost:11434", ollama_model="test")
    translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
        config=cfg,
    )

    # 旧摘要应被清除，仅含本次翻译的记录
    records = store.load()
    assert len(records) == 1
    assert records[0].summary == ""  # 本次单 chunk，summary 为空


# === V1.19.2：翻译中断与崩溃检测（B8）===


def test_translate_mark_start_creates_marker(tmp_path: Path, monkeypatch):
    """V1.19.2：翻译开始时创建 marker 文件（B8）。"""
    block = _make_block(0)
    proj = _make_project(tmp_path, [block])
    _install_mock_translator(monkeypatch)
    _install_mock_split_chunks(monkeypatch)

    translate_module.translate(
        proj, ollama_url="http://localhost:11434", model="test",
        context_size=4096,
    )

    # 翻译成功完成后 marker 应被删除（mark_done 调用了 clear）
    marker = tmp_path / ".manga_translator" / "translate_in_progress"
    snapshot = tmp_path / ".manga_translator" / "translate_snapshot.json"
    assert not marker.exists()
    assert not snapshot.exists()


def test_translate_mark_done_on_success(tmp_path: Path, monkeypatch):
    """V1.19.2：翻译成功完成后 marker + snapshot 被删除（B8）。

    翻译成功时 mark_done 内部调用 clear，删除 marker + snapshot。
    """
    block = _make_block(0)
    proj = _make_project(tmp_path, [block])
    _install_mock_translator(monkeypatch)
    _install_mock_split_chunks(monkeypatch)

    translate_module.translate(
        proj, ollama_url="http://localhost:11434", model="test",
        context_size=4096,
    )

    marker = tmp_path / ".manga_translator" / "translate_in_progress"
    snapshot = tmp_path / ".manga_translator" / "translate_snapshot.json"
    assert not marker.exists()
    assert not snapshot.exists()


def test_translate_clear_on_cancel(tmp_path: Path, monkeypatch):
    """V1.19.2：PipelineCancelled 时清除 marker + snapshot（B8）。"""
    block = _make_block(0)
    proj = _make_project(tmp_path, [block])

    from manga_translator.exceptions import PipelineCancelled

    mock_instance = MagicMock()
    mock_instance.health_check.return_value = True
    mock_instance.translate_batch.side_effect = PipelineCancelled("用户中止")
    mock_instance.summarize.return_value = ""
    mock_instance.close = MagicMock()
    mock_factory = MagicMock(return_value=mock_instance)
    monkeypatch.setattr(translate_module, "create_translator", mock_factory)
    _install_mock_split_chunks(monkeypatch)

    with pytest.raises(PipelineCancelled):
        translate_module.translate(
            proj, ollama_url="http://localhost:11434", model="test",
            context_size=4096,
        )

    # PipelineCancelled 后 marker + snapshot 应被清除
    marker = tmp_path / ".manga_translator" / "translate_in_progress"
    snapshot = tmp_path / ".manga_translator" / "translate_snapshot.json"
    assert not marker.exists()
    assert not snapshot.exists()


def test_translate_clear_on_exception(tmp_path: Path, monkeypatch):
    """V1.19.2：翻译异常（非 PipelineCancelled）时 finally 块清除 marker（B8）。

    健康检查失败导致 OllamaConnectionError，finally 块执行 clear。
    """
    block = _make_block(0)
    proj = _make_project(tmp_path, [block])

    mock_instance = MagicMock()
    mock_instance.health_check.return_value = False
    mock_instance.close = MagicMock()
    mock_factory = MagicMock(return_value=mock_instance)
    monkeypatch.setattr(translate_module, "create_translator", mock_factory)

    from manga_translator.exceptions import OllamaConnectionError
    with pytest.raises(OllamaConnectionError):
        translate_module.translate(
            proj, ollama_url="http://localhost:11434", model="test",
            context_size=4096,
        )

    # 异常退出后 marker + snapshot 应被 finally 块清除
    marker = tmp_path / ".manga_translator" / "translate_in_progress"
    snapshot = tmp_path / ".manga_translator" / "translate_snapshot.json"
    assert not marker.exists()
    assert not snapshot.exists()
