# tests/pipeline/test_extract.py
"""extract() 保留预配置 reference_project_path 的测试（V2.1.1）。

覆盖场景：
- 项目目录已有 project.json（含 reference_project_path）→ 提取后新 project.json 仍包含该字段
- 项目目录无 project.json 或无 reference_project_path → 提取后 reference_project_path 为 None
"""
import importlib
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from manga_translator.models.project import Project
from manga_translator.storage.project_store import load_project, save_project

# 通过 importlib 获取 extract 模块对象，避免 pipeline/__init__.py 的
# `from .extract import extract` 导致 patch 字符串解析拿到函数而非模块。
extract_module = importlib.import_module("manga_translator.pipeline.extract")


@pytest.fixture
def leaf_folder_with_image(tmp_path: Path) -> Path:
    """创建含一张图片的叶子文件夹。"""
    img = Image.new("RGB", (100, 100), color="white")
    img.save(tmp_path / "page.jpg")
    return tmp_path


def test_extract_preserves_preconfigured_reference_project_path(
    leaf_folder_with_image: Path,
):
    """项目目录已有含 reference_project_path 的 project.json，提取后该字段保留。"""
    # 预先写入一个带 reference_project_path 的 project.json（模拟用户提取前已配置无字版关联）
    preconfigured = Project(
        root_path=str(leaf_folder_with_image),
        reference_project_path="/path/to/reference/project",
    )
    save_project(preconfigured, leaf_folder_with_image)

    fake_detector = MagicMock()
    fake_ocr = MagicMock()

    with patch.object(extract_module, "_extract_image", return_value=[]):
        result = extract_module.extract(
            leaf_folder_with_image,
            detector=fake_detector,
            ocr=fake_ocr,
            ocr_backend="manga_ocr",
        )

    # 返回的 project 保留了预配置的 reference_project_path
    assert result.reference_project_path == "/path/to/reference/project"

    # 重新加载 project.json，验证持久化后字段仍然保留
    reloaded = load_project(leaf_folder_with_image)
    assert reloaded is not None
    assert reloaded.reference_project_path == "/path/to/reference/project"


def test_extract_without_preconfigured_reference_project_path(
    leaf_folder_with_image: Path,
):
    """项目目录无 project.json，提取后 reference_project_path 为 None。"""
    # 确认提取前无 project.json
    assert load_project(leaf_folder_with_image) is None

    fake_detector = MagicMock()
    fake_ocr = MagicMock()

    with patch.object(extract_module, "_extract_image", return_value=[]):
        result = extract_module.extract(
            leaf_folder_with_image,
            detector=fake_detector,
            ocr=fake_ocr,
            ocr_backend="manga_ocr",
        )

    # 无预配置时，reference_project_path 为 None
    assert result.reference_project_path is None
