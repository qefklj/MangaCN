"""测试 Project 模型的新 stage 常量与未知 stage 处理。"""
from __future__ import annotations

from manga_translator.models.project import Project
from manga_translator.models.text_block import (
    STAGE_AWAITING_EMBED_REVIEW,
    STAGE_AWAITING_EXTRACT_REVIEW,
    STAGE_CANCELLED,
)


def test_stage_awaiting_extract_review_constant():
    """STAGE_AWAITING_EXTRACT_REVIEW 表示提取后暂停。"""
    assert STAGE_AWAITING_EXTRACT_REVIEW == "awaiting_extract_review"


def test_stage_awaiting_embed_review_constant():
    """STAGE_AWAITING_EMBED_REVIEW 表示嵌字后暂停。"""
    assert STAGE_AWAITING_EMBED_REVIEW == "awaiting_embed_review"


def test_stage_cancelled_constant():
    """STAGE_CANCELLED 表示已取消。"""
    assert STAGE_CANCELLED == "cancelled"


def test_project_roundtrip_stage_awaiting_extract_review():
    """创建 Project 并设置 stage=STAGE_AWAITING_EXTRACT_REVIEW，保存后加载，确认 stage 正确。"""
    project = Project(
        root_path="/tmp/manga",
        stage=STAGE_AWAITING_EXTRACT_REVIEW,
    )
    restored = Project.from_dict(project.to_dict())
    assert restored.stage == STAGE_AWAITING_EXTRACT_REVIEW


def test_project_roundtrip_stage_awaiting_embed_review():
    """创建 Project 并设置 stage=STAGE_AWAITING_EMBED_REVIEW，保存后加载，确认 stage 正确。"""
    project = Project(
        root_path="/tmp/manga",
        stage=STAGE_AWAITING_EMBED_REVIEW,
    )
    restored = Project.from_dict(project.to_dict())
    assert restored.stage == STAGE_AWAITING_EMBED_REVIEW


def test_project_roundtrip_stage_cancelled():
    """创建 Project 并设置 stage=STAGE_CANCELLED，保存后加载，确认 stage 正确。"""
    project = Project(
        root_path="/tmp/manga",
        stage=STAGE_CANCELLED,
    )
    restored = Project.from_dict(project.to_dict())
    assert restored.stage == STAGE_CANCELLED


def test_project_unknown_stage_falls_back_to_empty():
    """未知 stage 值（如 "unknown_stage"）加载时不报错，回退为空字符串。"""
    data = {
        "root_path": "/tmp/manga",
        "stage": "unknown_stage",
    }
    restored = Project.from_dict(data)
    assert restored.stage == ""