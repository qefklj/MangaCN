"""pipeline/correct.py 单元测试：AI 校正阶段。

覆盖：空行去除、review_flag 标记（日文/英文/数字）、空输入、异常传播。
"""
from __future__ import annotations

from pathlib import Path

from manga_translator.models.project import ImageRecord, Project
from manga_translator.models.text_block import (
    STAGE_CORRECTED,
    STATUS_EMBEDDED,
    STATUS_EXTRACTED,
    STATUS_TRANSLATED,
    TextBlock,
)
from manga_translator.pipeline.correct import correct


def _make_project(blocks: list[TextBlock], root_path: Path) -> Project:
    """构造一个含单张图片的 Project，用于测试。"""
    for b in blocks:
        b.image_path = "page001.jpg"
    img = ImageRecord(
        path="page001.jpg",
        width=100,
        height=200,
        blocks=blocks,
    )
    return Project(
        root_path=str(root_path),
        images=[img],
    )


class TestCorrectEmptyLines:
    """空行去除逻辑。"""

    def test_single_newline_preserved(self, tmp_path: Path):
        """单个换行符保持不变。"""
        block = TextBlock(
            id="b1", image_path="page001.jpg", bbox=(0, 0, 10, 10),
            text="原文", translation="行1\n行2", status=STATUS_TRANSLATED,
        )
        project = _make_project([block], tmp_path)
        correct(project)
        assert project.images[0].blocks[0].translation == "行1\n行2"

    def test_double_newline_collapsed(self, tmp_path: Path):
        """连续两个换行符替换为单个。"""
        block = TextBlock(
            id="b1", image_path="page001.jpg", bbox=(0, 0, 10, 10),
            text="原文", translation="行1\n\n行2", status=STATUS_TRANSLATED,
        )
        project = _make_project([block], tmp_path)
        correct(project)
        assert project.images[0].blocks[0].translation == "行1\n行2"

    def test_triple_newline_collapsed(self, tmp_path: Path):
        """连续三个换行符替换为单个。"""
        block = TextBlock(
            id="b1", image_path="page001.jpg", bbox=(0, 0, 10, 10),
            text="原文", translation="行1\n\n\n行2", status=STATUS_TRANSLATED,
        )
        project = _make_project([block], tmp_path)
        correct(project)
        assert project.images[0].blocks[0].translation == "行1\n行2"

    def test_leading_trailing_newlines_preserved(self, tmp_path: Path):
        """首尾换行符不受影响（仅连续换行被折叠）。"""
        block = TextBlock(
            id="b1", image_path="page001.jpg", bbox=(0, 0, 10, 10),
            text="原文", translation="\n行1\n行2\n", status=STATUS_TRANSLATED,
        )
        project = _make_project([block], tmp_path)
        correct(project)
        # 首尾单个换行符保留，中间连续换行只影响中间
        assert project.images[0].blocks[0].translation == "\n行1\n行2\n"


class TestReviewFlag:
    """review_flag 标记逻辑。"""

    def test_japanese_detected(self, tmp_path: Path):
        """含日文标记 '含日文'。"""
        block = TextBlock(
            id="b1", image_path="page001.jpg", bbox=(0, 0, 10, 10),
            text="原文", translation="テスト", status=STATUS_TRANSLATED,
        )
        project = _make_project([block], tmp_path)
        correct(project)
        assert "含日文" in project.images[0].blocks[0].review_flag

    def test_english_detected(self, tmp_path: Path):
        """含英文标记 '含英文'。"""
        block = TextBlock(
            id="b1", image_path="page001.jpg", bbox=(0, 0, 10, 10),
            text="原文", translation="hello world", status=STATUS_TRANSLATED,
        )
        project = _make_project([block], tmp_path)
        correct(project)
        assert "含英文" in project.images[0].blocks[0].review_flag

    def test_digit_detected(self, tmp_path: Path):
        """含数字标记 '含数字'。"""
        block = TextBlock(
            id="b1", image_path="page001.jpg", bbox=(0, 0, 10, 10),
            text="原文", translation="第1章", status=STATUS_TRANSLATED,
        )
        project = _make_project([block], tmp_path)
        correct(project)
        assert "含数字" in project.images[0].blocks[0].review_flag

    def test_multiple_flags_combined(self, tmp_path: Path):
        """同时含日文和英文时标记用逗号分隔。"""
        block = TextBlock(
            id="b1", image_path="page001.jpg", bbox=(0, 0, 10, 10),
            text="原文", translation="テストABC", status=STATUS_TRANSLATED,
        )
        project = _make_project([block], tmp_path)
        correct(project)
        assert "含日文,含英文" in project.images[0].blocks[0].review_flag

    def test_no_suspicious_content_no_flag(self, tmp_path: Path):
        """纯中文无日文/英文/数字时 review_flag 为 None。"""
        block = TextBlock(
            id="b1", image_path="page001.jpg", bbox=(0, 0, 10, 10),
            text="原文", translation="这是一个测试", status=STATUS_TRANSLATED,
        )
        project = _make_project([block], tmp_path)
        correct(project)
        assert project.images[0].blocks[0].review_flag is None

    def test_no_translation_no_flag(self, tmp_path: Path):
        """无翻译内容时 review_flag 为 None。"""
        block = TextBlock(
            id="b1", image_path="page001.jpg", bbox=(0, 0, 10, 10),
            text="原文", translation="", status=STATUS_TRANSLATED,
        )
        project = _make_project([block], tmp_path)
        correct(project)
        assert project.images[0].blocks[0].review_flag is None


class TestEdgeCases:
    """边界情况。"""

    def test_no_translated_blocks(self, tmp_path: Path):
        """无 STATUS_TRANSLATED 块时跳过所有处理，stage 保持原样（V2.4.4）。"""
        block = TextBlock(
            id="b1", image_path="page001.jpg", bbox=(0, 0, 10, 10),
            text="原文", translation="译文", status=STATUS_EXTRACTED,
        )
        project = _make_project([block], tmp_path)
        project.stage = "extracted"
        result = correct(project)
        # V2.4.4：无可校正块时不进入校正暂停态，stage 不应被误设为 corrected
        assert result.stage == "extracted"
        assert result.images[0].blocks[0].review_flag is None

    def test_empty_project(self, tmp_path: Path):
        """空图片列表的 Project 不报错，stage 保持原样（V2.4.4）。"""
        project = Project(root_path=str(tmp_path), images=[])
        project.stage = "translated"
        result = correct(project)
        assert result.stage == "translated"
        assert result.stage_stats["correct"]["corrected_count"] == 0

    def test_multiple_blocks_all_processed(self, tmp_path: Path):
        """多张图片多个块全部处理。"""
        blocks = [
            TextBlock(
                id=f"b{i}", image_path="page001.jpg", bbox=(0, 0, 10, 10),
                text="原文", translation=f"译{i}文", status=STATUS_TRANSLATED,
            )
            for i in range(5)
        ]
        project = _make_project(blocks, tmp_path)
        result = correct(project)
        assert result.stage_stats["correct"]["corrected_count"] == 5

    def test_stage_stats_recorded(self, tmp_path: Path):
        """stage_stats 正确记录校正数和标记块 ID。"""
        block = TextBlock(
            id="b1", image_path="page001.jpg", bbox=(0, 0, 10, 10),
            text="原文", translation="テストhello", status=STATUS_TRANSLATED,
        )
        project = _make_project([block], tmp_path)
        result = correct(project)
        stats = result.stage_stats["correct"]
        assert stats["corrected_count"] == 1
        assert "b1" in stats["flagged_block_ids"]


def test_correct_updates_project_stage(tmp_path: Path):
    """校正后 project.stage 更新为 STAGE_CORRECTED。"""
    block = TextBlock(
        id="b1", image_path="page001.jpg", bbox=(0, 0, 10, 10),
        text="原文", translation="译文", status=STATUS_TRANSLATED,
    )
    project = _make_project([block], tmp_path)
    project.stage = "translated"
    result = correct(project)
    assert result.stage == STAGE_CORRECTED


# === V2.4.4：force 重新校正（已完成嵌字项目重新开始只勾自动校正）===


def test_correct_force_processes_embedded_blocks(tmp_path: Path):
    """force=True 时校正已嵌字（STATUS_EMBEDDED）的块并标记残留英文。"""
    block = TextBlock(
        id="b1", image_path="page001.jpg", bbox=(0, 0, 10, 10),
        text="原文", translation="hello world", status=STATUS_EMBEDDED,
    )
    project = _make_project([block], tmp_path)
    project.stage = "embedded"
    result = correct(project, force=True)
    assert result.images[0].blocks[0].review_flag == "含英文"
    assert result.stage_stats["correct"]["corrected_count"] == 1
    assert result.stage_stats["correct"]["flagged_block_ids"] == ["b1"]
    assert result.stage == STAGE_CORRECTED


def test_correct_default_skips_embedded_blocks(tmp_path: Path):
    """默认（force=False）不处理已嵌字块，保持原有行为。"""
    block = TextBlock(
        id="b1", image_path="page001.jpg", bbox=(0, 0, 10, 10),
        text="原文", translation="hello world", status=STATUS_EMBEDDED,
    )
    project = _make_project([block], tmp_path)
    project.stage = "embedded"
    result = correct(project)
    assert result.images[0].blocks[0].review_flag is None
    assert result.stage_stats["correct"]["corrected_count"] == 0
    # 0 块时不误设 corrected stage
    assert result.stage == "embedded"


def test_correct_force_skips_blocks_without_translation(tmp_path: Path):
    """force=True 仍跳过无译文的块（extracted/failed），不计入校正数。"""
    extracted = TextBlock(
        id="b1", image_path="page001.jpg", bbox=(0, 0, 10, 10),
        text="原文", translation=None, status=STATUS_EXTRACTED,
    )
    translated = TextBlock(
        id="b2", image_path="page001.jpg", bbox=(0, 10, 10, 20),
        text="原文", translation="你好", status=STATUS_TRANSLATED,
    )
    project = _make_project([extracted, translated], tmp_path)
    project.stage = "extracted"
    result = correct(project, force=True)
    assert result.stage_stats["correct"]["corrected_count"] == 1
    assert result.images[0].blocks[0].review_flag is None
    assert result.images[0].blocks[1].review_flag is None
    assert result.stage == STAGE_CORRECTED
