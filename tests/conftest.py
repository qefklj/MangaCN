"""pytest 共享 fixture。"""
from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Iterator

import pytest
from PIL import Image

# 让 src 可导入（开发模式下）
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _reset_manga_translator_logger():
    """每个测试前后清理 manga_translator logger 的 handler，避免跨测试累积。

    背景：``setup_logging`` 会向 ``manga_translator`` logger 添加 FileHandler，
    每个测试用例的 ``tmp_path`` 不同导致幂等性检查（按路径比对）无法命中，
    handler 在测试间累积，使一条日志被写入多个文件并冒泡到 stderr。
    本 fixture 在测试结束后清空 handler，下一次 ``setup_logging`` 重新添加，
    既保证日志写入功能正常，又消除「测试时工作台大量重复输出」的问题。
    """
    logger = logging.getLogger("manga_translator")
    saved_handlers = list(logger.handlers)
    saved_propagate = logger.propagate
    # 测试开始前清空：上一轮测试可能已添加 handler 未被清理
    for h in list(logger.handlers):
        logger.removeHandler(h)
    yield
    # 测试结束后清空：避免本测试添加的 handler 影响后续测试
    for h in list(logger.handlers):
        try:
            h.close()
        except OSError:
            pass
        logger.removeHandler(h)
    # 恢复初始 handler 与 propagate 状态（多数情况下都是空 + True）
    logger.handlers = saved_handlers
    logger.propagate = saved_propagate


@pytest.fixture
def tmp_leaf_folder(tmp_path: Path) -> Path:
    """临时叶子文件夹（含 2 张测试图）。"""
    folder = tmp_path / "sample_manga"
    folder.mkdir()
    # 创建 2 张 200x300 的纯白图片
    for i in range(2):
        img = Image.new("RGB", (200, 300), (255, 255, 255))
        img.save(folder / f"page_{i+1:03d}.jpg", "JPEG")
    return folder


@pytest.fixture
def tmp_nested_root(tmp_path: Path) -> Path:
    """嵌套目录：root/ch1, root/ch2 各为叶子文件夹。"""
    root = tmp_path / "manga_root"
    for ch in ("ch1", "ch2"):
        folder = root / ch
        folder.mkdir(parents=True)
        img = Image.new("RGB", (100, 100), (255, 255, 255))
        img.save(folder / "p001.jpg", "JPEG")
    return root


@pytest.fixture
def sample_text_block():
    """单个 TextBlock 样例。"""
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_EXTRACTED,
        TextBlock,
    )
    return TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(10, 20, 110, 80),
        text="今日は天気がいいね",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_EXTRACTED,
    )


@pytest.fixture
def sample_project(tmp_leaf_folder: Path):
    """含 1 张图 1 个块的样例 Project。"""
    from manga_translator.models.project import ImageRecord, Project
    from manga_translator.models.text_block import (
        ORIENTATION_HORIZONTAL,
        STATUS_TRANSLATED,
        TextBlock,
    )
    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(20, 30, 120, 90),
        text="こんにちは",
        translation="你好",
        orientation=ORIENTATION_HORIZONTAL,
        status=STATUS_TRANSLATED,
    )
    img = ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])
    return Project(
        root_path=str(tmp_leaf_folder),
        stage="translated",
        images=[img],
    )


@pytest.fixture
def available_font_path() -> Path | None:
    """返回可用的 CJK 字体路径，无则返回 None。"""
    from manga_translator.config import resolve_font_path
    try:
        return resolve_font_path(None)
    except Exception:
        return None



