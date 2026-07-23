"""测试 pipeline/translate.py 的 token 预算与翻译流程。

覆盖：
    - translate_stage 按 context_size 固定比例一次性计算 chunk_input_budget
    - summary_budget 固定为 SUMMARY_BUDGET（400）
    - TokenCounter 默认使用 RoughEstimateCounter，支持注入
    - 完整翻译流程使用固定比例预算不报错
    - reviewed 状态空译文块的收集逻辑（Bug 修复回归测试）

Token 预算策略（简化版）：
    - chunk_input_budget = floor(context_size * CHUNK_INPUT_BUDGET_RATIO)
    - summary_budget = SUMMARY_BUDGET = 400
    - 不再使用 AutoTokenizer 动态加载，统一使用 RoughEstimateCounter
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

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

    def fake_split_chunks(blocks, chunk_input_budget, summary_budget, token_counter):
        captured["chunk_input_budget"] = chunk_input_budget
        captured["summary_budget"] = summary_budget
        captured["token_counter"] = token_counter
        captured["blocks"] = blocks
        return [Chunk(index=0, blocks=list(blocks), token_estimate=100)]

    monkeypatch.setattr(translate_module, "split_chunks", fake_split_chunks)
    return captured


# === 一次性固定比例预算计算测试 ===


def test_translate_stage_uses_fixed_ratio_budget(tmp_path: Path, monkeypatch):
    """translate_stage 应按 floor(context_size * 0.4) 计算 chunk_input_budget 并透传给 split_chunks。"""
    project = _make_project(tmp_path, [_make_block(0)])
    _install_mock_translator(monkeypatch)
    captured = _install_mock_split_chunks(monkeypatch)

    translate_module.translate(
        project,
        ollama_url="http://localhost:11434",
        model="test",
        context_size=4096,
    )

    # floor(4096 * 0.4) = 1638
    assert captured["chunk_input_budget"] == 1638
    # summary_budget 固定为 400
    assert captured["summary_budget"] == 400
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

    # floor(8192 * 0.4) = 3276
    assert captured["chunk_input_budget"] == 3276


def test_translate_stage_summary_budget_always_400(tmp_path: Path, monkeypatch):
    """summary_budget 应始终为 SUMMARY_BUDGET=400，不再按分块数阶梯计算。"""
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

    # 无论分块数多少，summary_budget 固定为 400
    assert captured["summary_budget"] == 400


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
