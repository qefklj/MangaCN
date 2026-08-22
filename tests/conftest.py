"""pytest 共享 fixture。"""
from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Iterator
from unittest.mock import patch

import pytest
from PIL import Image

# 让 src 可导入（开发模式下）
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _reset_tree_cache():
    """每个测试后清空目录树短 TTL 缓存，避免缓存跨测试串扰（V2.5.3）。"""
    from manga_translator.web.services.project_tree import _reset_tree_cache

    _reset_tree_cache()
    yield
    _reset_tree_cache()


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


@pytest.fixture(autouse=True)
def _isolate_user_config(tmp_path: Path, monkeypatch):
    """隔离用户级配置，避免测试机真实 ~/.manga_translator/config.toml 污染测试。

    V1.18.1 起 load_config 检测旧 "white" 值会抛 ConfigError，若测试机用户配置
    含旧值会导致所有调 load_config 的测试（含 create_app 初始化、task_manager 等）
    失败。将 Path.home 重定向到临时目录，使 _user_config_path() 指向不存在的路径，
    load_config 仅读 workspace_override 或返回默认值。
    """
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "fake_home")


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


# S2-1：以下三个 fixture 原先在 tests/web/conftest.py 和 tests/integration/conftest.py
# 中重复定义，现统一提到顶层 conftest.py，对所有子目录生效。


@pytest.fixture
def test_root(tmp_path: Path) -> Path:
    """临时项目根目录，含 2 个叶子文件夹各 2 张图。

    结构：
        library/
        ├── ch1/  (page_001.jpg, page_002.jpg)
        └── ch2/  (page_001.jpg, page_002.jpg)
    """
    root = tmp_path / "library"
    for ch in ("ch1", "ch2"):
        folder = root / ch
        folder.mkdir(parents=True)
        for i in range(2):
            img = Image.new("RGB", (200, 300), (255, 255, 255))
            img.save(folder / f"page_{i+1:03d}.jpg", "JPEG")
    return root


@pytest.fixture
def client(test_root: Path):
    """FastAPI TestClient。

    懒导入 web 模块，避免未装 fastapi 时其他测试受影响。
    使用 with 上下文确保 lifespan 的 shutdown 钩子被触发，回收线程池。
    """
    try:
        from fastapi.testclient import TestClient
        from manga_translator.web.app import create_app
    except ImportError as e:
        pytest.skip(f"web extras 未安装: {e}")
    app = create_app(test_root)
    with TestClient(app) as c:
        yield c


@pytest.fixture
def client_no_root():
    """无 root 的 TestClient（独立运行模式）。

    mock manga_translator.web.app.load_config 返回 web_root="" 的 AppConfig，
    避免读取用户真实配置文件影响测试。create_app(None) 后 app.state.root 为 None，
    用于测试「未选择漫画目录」的引导态与 root 切换恢复功能。
    """
    try:
        from fastapi.testclient import TestClient
        from manga_translator.web.app import create_app
        from manga_translator.config import AppConfig
    except ImportError as e:
        pytest.skip(f"web extras 未安装: {e}")
    # web_root="" 表示未配置，_resolve_initial_root 返回 None
    cfg = AppConfig(web_root="")
    with patch("manga_translator.web.app.load_config", return_value=cfg):
        app = create_app(None)
    with TestClient(app) as c:
        yield c



