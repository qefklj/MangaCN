"""integration 测试共享 fixture。

复用 tests/web/conftest.py 中 client / test_root 的实现：
- test_root：临时项目根目录，含 2 个叶子文件夹各 2 张图
- client：FastAPI TestClient，懒导入 web 模块避免未装 fastapi 时其他测试受影响

V1.1 Task 33 的前端 E2E 降级测试（test_web_e2e_v11.py）与 Task 34 的
端到端集成测试（test_v11_e2e_flows.py）共享这套 fixture。
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image
from fastapi.testclient import TestClient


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
