"""测试路径函数与项目摘要加载。

V2.1.7 新增：覆盖 load_project_summary 的缓存字段读取、旧格式兼容、损坏处理。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from manga_translator.exceptions import ProjectCorruptedError, ProjectIOError
from manga_translator.storage.paths import (
    ProjectSummaryData,
    load_project_summary,
    project_json_path,
)


def test_load_project_summary_returns_cache_fields(tmp_path: Path):
    """返回 ProjectSummaryData 含 image_count / block_count / stage。"""
    leaf = tmp_path / "ch1"
    leaf.mkdir()
    _write_project_json(leaf, "translated", 10, 85)

    summary = load_project_summary(leaf)
    assert summary is not None
    assert isinstance(summary, ProjectSummaryData)
    assert summary.stage == "translated"
    assert summary.image_count == 10
    assert summary.block_count == 85
    assert summary.has_errors is False
    assert summary.updated_at == "2026-01-01T00:00:00"


def test_load_project_summary_no_json_returns_none(tmp_path: Path):
    """project.json 不存在时返回 None。"""
    leaf = tmp_path / "ch1"
    leaf.mkdir()
    summary = load_project_summary(leaf)
    assert summary is None


def test_load_project_summary_corrupted_raises(tmp_path: Path):
    """损坏 JSON 抛 ProjectCorruptedError。"""
    leaf = tmp_path / "ch1"
    leaf.mkdir()
    json_path = project_json_path(leaf)
    json_path.parent.mkdir(parents=True)
    json_path.write_text("{invalid json", encoding="utf-8")

    with pytest.raises(ProjectCorruptedError):
        load_project_summary(leaf)


def test_load_project_summary_no_cache_fields_returns_zero(tmp_path: Path):
    """旧格式无 image_count/block_count 时回退 0。"""
    leaf = tmp_path / "ch1"
    leaf.mkdir()
    json_path = project_json_path(leaf)
    json_path.parent.mkdir(parents=True)
    json_path.write_text(
        json.dumps({"stage": "extracted", "errors": []}),
        encoding="utf-8",
    )

    summary = load_project_summary(leaf)
    assert summary is not None
    assert summary.stage == "extracted"
    assert summary.image_count == 0  # 旧格式回退
    assert summary.block_count == 0  # 旧格式回退
    assert summary.has_errors is False


def test_load_project_summary_has_errors_true(tmp_path: Path):
    """errors 非空时 has_errors 为 True。"""
    leaf = tmp_path / "ch1"
    leaf.mkdir()
    _write_project_json(leaf, "extracted", 5, 20, errors=["OCR 失败"])

    summary = load_project_summary(leaf)
    assert summary is not None
    assert summary.has_errors is True


def test_load_project_summary_no_errors_key(tmp_path: Path):
    """无 errors 键时 has_errors 为 False。"""
    leaf = tmp_path / "ch1"
    leaf.mkdir()
    json_path = project_json_path(leaf)
    json_path.parent.mkdir(parents=True)
    json_path.write_text(
        json.dumps({"stage": "extracted", "image_count": 5}),
        encoding="utf-8",
    )

    summary = load_project_summary(leaf)
    assert summary is not None
    assert summary.has_errors is False


# ── 辅助函数 ──


def _write_project_json(
    leaf: Path, stage: str, image_count: int, block_count: int,
    errors: list[str] | None = None,
) -> None:
    """在叶子下创建 project.json（含缓存字段）。"""
    meta_dir = leaf / ".manga_translator"
    meta_dir.mkdir(parents=True)
    (meta_dir / "project.json").write_text(
        json.dumps({
            "stage": stage,
            "image_count": image_count,
            "block_count": block_count,
            "errors": errors or [],
            "updated_at": "2026-01-01T00:00:00",
        }),
        encoding="utf-8",
    )