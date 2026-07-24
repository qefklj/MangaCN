"""配置管理 API 测试（SubTask 4.2）。

覆盖 spec enhance-web-workbench-standalone 的 Task 2.1：
- GET  /api/root：查询当前项目根目录
- POST /api/root：切换项目根目录（持久化到 AppConfig.web_root）
- GET  /api/config：读取完整应用配置
- PATCH /api/config：增量更新应用配置（model_dump exclude_unset）
- POST /api/config/test-ollama：测试 Ollama 连通性
- POST /api/config/test-font：测试字体可加载性

测试隔离：每个测试用独立 mock 拦截 load_config/save_config，避免读写用户真实配置文件。
字段映射：API `model` ↔ AppConfig `ollama_model`（_FIELD_MAP）。
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import httpx

from manga_translator.config import AppConfig


def test_get_config_returns_defaults(client):
    """GET /api/config 返回默认配置。"""
    with patch("manga_translator.web.routes.config.load_config", return_value=AppConfig()):
        resp = client.get("/api/config")

    assert resp.status_code == 200
    data = resp.json()
    # 默认值与 AppConfig 字段一致
    assert data["ollama_url"] == "http://localhost:11434"
    assert data["model"] == "qwen2.5:7b"
    assert data["context_size"] == 4096
    # font_path 空字符串在响应中转为 None
    assert data["font_path"] is None
    assert data["inpainter_name"] == "white"
    assert data["inpainter_device"] == "auto"
    assert data["output_format"] == "keep"
    assert data["orientation_override"] is None
    # V1.1.5：多翻译后端默认字段
    assert data["translator_backend"] == "ollama"
    assert data["api_key"] == ""
    assert data["api_base_url"] == ""
    assert data["api_model"] == ""


def test_patch_config_partial_update(client):
    """PATCH {"model": "x"} 仅更新 model 字段，其他保持默认。"""
    cfg = AppConfig()
    with patch("manga_translator.web.routes.config.load_config", return_value=cfg):
        with patch("manga_translator.web.routes.config.save_config") as mock_save:
            resp = client.patch("/api/config", json={"model": "x"})

    assert resp.status_code == 200
    data = resp.json()
    # model 经 _FIELD_MAP 映射到 ollama_model，已更新为 "x"
    assert data["model"] == "x"
    # 其他字段保持默认
    assert data["ollama_url"] == "http://localhost:11434"
    assert data["context_size"] == 4096
    # save_config 应以被更新后的 cfg 调用一次
    mock_save.assert_called_once()
    saved_cfg = mock_save.call_args.args[0]
    assert saved_cfg.ollama_model == "x"


def test_patch_config_unknown_field_ignored(client):
    """PATCH 未知字段不影响其他（Pydantic 默认忽略未知字段）。"""
    cfg = AppConfig()
    with patch("manga_translator.web.routes.config.load_config", return_value=cfg):
        with patch("manga_translator.web.routes.config.save_config"):
            resp = client.patch("/api/config", json={"unknown_field": "x"})

    assert resp.status_code == 200
    data = resp.json()
    # 所有字段保持默认，未知字段被忽略
    assert data["model"] == "qwen2.5:7b"
    assert data["ollama_url"] == "http://localhost:11434"
    assert data["context_size"] == 4096


def test_test_ollama_success(client):
    """V1.17：POST /api/config/test-ollama 成功只返回 ok=true + message（不再返回 models）。"""
    mock_translator = MagicMock()
    mock_translator.__enter__.return_value = mock_translator
    mock_translator.__exit__.return_value = None
    mock_translator.health_check.return_value = True

    with patch("manga_translator.web.routes.config.OllamaTranslator", return_value=mock_translator):
        resp = client.post(
            "/api/config/test-ollama",
            json={"url": "http://localhost:11434"},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    # V1.17：只返回 message，不返回 models 列表
    assert "成功" in data["message"]
    assert "models" not in data or data.get("models") == []


def test_test_ollama_failure(client):
    """V1.17：POST /api/config/test-ollama 失败返回 ok=false + message。"""
    mock_translator = MagicMock()
    mock_translator.__enter__.return_value = mock_translator
    mock_translator.__exit__.return_value = None
    mock_translator.health_check.return_value = False

    with patch("manga_translator.web.routes.config.OllamaTranslator", return_value=mock_translator):
        resp = client.post(
            "/api/config/test-ollama",
            json={"url": "http://localhost:99999"},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "失败" in data["message"]


def test_test_font_success(client, tmp_path):
    """POST /api/config/test-font 成功返回 ok=true + family。"""
    # 创建一个真实文件让 font_path.exists() 通过
    fake_font = tmp_path / "fake.ttf"
    fake_font.write_bytes(b"fake font data")

    # mock ImageFont.truetype 返回含 font.family_name 的对象
    mock_font = MagicMock()
    mock_font.font.family_name = "TestFamily"

    with patch("manga_translator.web.routes.config.ImageFont") as mock_imagefont:
        mock_imagefont.truetype.return_value = mock_font
        resp = client.post(
            "/api/config/test-font",
            json={"path": str(fake_font)},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["family"] == "TestFamily"
    assert data["error"] is None
    mock_imagefont.truetype.assert_called_once_with(str(fake_font), 16)


def test_test_font_failure(client, tmp_path):
    """POST /api/config/test-font 失败返回 ok=false + error。"""
    fake_font = tmp_path / "bad.ttf"
    fake_font.write_bytes(b"bad font data")

    with patch("manga_translator.web.routes.config.ImageFont") as mock_imagefont:
        mock_imagefont.truetype.side_effect = OSError("invalid font file")
        resp = client.post(
            "/api/config/test-font",
            json={"path": str(fake_font)},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert data["family"] is None
    assert "OSError" in data["error"]


def test_test_font_nonexistent_returns_error(client, tmp_path):
    """POST /api/config/test-font 文件不存在时返回 ok=false。"""
    nonexistent = tmp_path / "missing.ttf"

    resp = client.post(
        "/api/config/test-font",
        json={"path": str(nonexistent)},
    )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "文件不存在" in data["error"]


def test_post_root_updates_state(client, tmp_path):
    """POST /api/root 设置 root 后 GET /api/root 返回新值。"""
    new_root = tmp_path / "new_library"
    new_root.mkdir()

    with patch("manga_translator.web.routes.config.load_config", return_value=AppConfig()):
        with patch("manga_translator.web.routes.config.save_config") as mock_save:
            resp = client.post("/api/root", json={"path": str(new_root)})

    assert resp.status_code == 200
    body = resp.json()
    assert body["configured"] is True
    assert body["root"] == str(new_root.resolve())

    # save_config 应被调用以持久化 web_root
    mock_save.assert_called_once()
    saved_cfg = mock_save.call_args.args[0]
    assert saved_cfg.web_root == str(new_root.resolve())

    # GET 验证 app.state.root 已更新
    resp = client.get("/api/root")
    assert resp.status_code == 200
    data = resp.json()
    assert data["configured"] is True
    assert data["root"] == str(new_root.resolve())


def test_post_root_nonexistent_returns_400(client, tmp_path):
    """POST /api/root 不存在路径返回 400。"""
    nonexistent = tmp_path / "does_not_exist"

    with patch("manga_translator.web.routes.config.load_config", return_value=AppConfig()):
        with patch("manga_translator.web.routes.config.save_config"):
            resp = client.post("/api/root", json={"path": str(nonexistent)})

    assert resp.status_code == 400


def test_post_root_not_a_directory_returns_400(client, tmp_path):
    """POST /api/root 传文件路径（非目录）返回 400。"""
    file_path = tmp_path / "a_file.txt"
    file_path.write_text("not a dir")

    with patch("manga_translator.web.routes.config.load_config", return_value=AppConfig()):
        with patch("manga_translator.web.routes.config.save_config"):
            resp = client.post("/api/root", json={"path": str(file_path)})

    assert resp.status_code == 400


def test_get_root_returns_unconfigured_when_none(client_no_root):
    """GET /api/root 在 root=None 时返回 configured=false。"""
    resp = client_no_root.get("/api/root")
    assert resp.status_code == 200
    data = resp.json()
    assert data["configured"] is False
    assert data["root"] is None


# ---- V1.3 Task 2：多根目录 CRUD 端点测试 ----
#
# 测试覆盖 GET / POST / DELETE / activate 四个端点的核心行为：
# - 列表展示含 leaf_count 与 is_active
# - 添加去重 + 限长 + 设为 active
# - 删除支持 clear_cache 与 active 自动切换
# - 激活会移到首位
# 测试隔离：mock load_config/save_config 避免读写用户真实配置文件；
# 用 tmp_path 构造临时根目录避免污染真实文件系统。


def test_get_roots_empty(client):
    """无 web_roots 时返回空列表，active=None。"""
    cfg = AppConfig()
    cfg.web_roots = []
    cfg.web_root = ""
    with patch("manga_translator.web.routes.config.load_config", return_value=cfg):
        resp = client.get("/api/roots")

    assert resp.status_code == 200
    data = resp.json()
    assert data["roots"] == []
    assert data["active"] is None


def test_get_roots_list(client, tmp_path):
    """3 个根目录时正确返回，含 leaf_count 与 is_active。"""
    # 构造 3 个根目录：r1 含 2 个叶子，r2 含 1 个叶子，r3 不存在
    r1 = tmp_path / "r1"
    (r1 / "ch1").mkdir(parents=True)
    (r1 / "ch2").mkdir(parents=True)
    from PIL import Image

    for ch in ("ch1", "ch2"):
        Image.new("RGB", (10, 10)).save(r1 / ch / "page_001.jpg", "JPEG")

    r2 = tmp_path / "r2"
    (r2 / "leaf").mkdir(parents=True)
    Image.new("RGB", (10, 10)).save(r2 / "leaf" / "page_001.jpg", "JPEG")

    r3 = tmp_path / "nonexistent"

    cfg = AppConfig()
    cfg.web_roots = [str(r1), str(r2), str(r3)]
    cfg.web_root = str(r2)

    with patch("manga_translator.web.routes.config.load_config", return_value=cfg):
        resp = client.get("/api/roots")

    assert resp.status_code == 200
    data = resp.json()
    roots = data["roots"]
    assert len(roots) == 3

    # r1：存在 + 2 叶子 + 非 active
    assert roots[0]["path"] == str(r1)
    assert roots[0]["configured"] is True
    assert roots[0]["leaf_count"] == 2
    assert roots[0]["is_active"] is False

    # r2：存在 + 1 叶子 + active
    assert roots[1]["path"] == str(r2)
    assert roots[1]["configured"] is True
    assert roots[1]["leaf_count"] == 1
    assert roots[1]["is_active"] is True

    # r3：不存在 + 0 叶子 + 非 active
    assert roots[2]["path"] == str(r3)
    assert roots[2]["configured"] is False
    assert roots[2]["leaf_count"] == 0
    assert roots[2]["is_active"] is False

    assert data["active"] == str(r2)


def test_post_roots_add_deduplicate(client, tmp_path):
    """添加已存在的路径应去重，新条目置于首位。"""
    r1 = tmp_path / "r1"
    r1.mkdir()
    r2 = tmp_path / "r2"
    r2.mkdir()

    # 初始 web_roots 已含 r1（位于首位）和 r2
    cfg = AppConfig()
    cfg.web_roots = [str(r1), str(r2)]
    cfg.web_root = str(r1)

    with patch("manga_translator.web.routes.config.load_config", return_value=cfg), \
         patch("manga_translator.web.routes.config.save_config"):
        # 再次添加 r2（已存在），应被移到首位
        resp = client.post("/api/roots", json={"path": str(r2)})

    assert resp.status_code == 200
    data = resp.json()
    roots = data["roots"]
    # r2 移到首位，r1 顺移到第二；总长度仍为 2（已去重）
    assert roots[0]["path"] == str(r2.resolve())
    assert roots[1]["path"] == str(r1.resolve())
    assert len(roots) == 2
    # active 同步为新添加的 r2
    assert data["active"] == str(r2.resolve())


def test_post_roots_invalid_path(client, tmp_path):
    """不存在的路径返回 400。"""
    nonexistent = tmp_path / "does_not_exist"

    cfg = AppConfig()
    with patch("manga_translator.web.routes.config.load_config", return_value=cfg), \
         patch("manga_translator.web.routes.config.save_config"):
        resp = client.post("/api/roots", json={"path": str(nonexistent)})

    assert resp.status_code == 400


def test_delete_root(client, tmp_path):
    """删除一个根目录，列表中相应移除。"""
    r1 = tmp_path / "r1"
    r1.mkdir()
    r2 = tmp_path / "r2"
    r2.mkdir()

    cfg = AppConfig()
    cfg.web_roots = [str(r1), str(r2)]
    cfg.web_root = str(r1)

    with patch("manga_translator.web.routes.config.load_config", return_value=cfg), \
         patch("manga_translator.web.routes.config.save_config"):
        resp = client.delete(f"/api/roots/{r1}")

    assert resp.status_code == 200
    data = resp.json()
    roots = data["roots"]
    # 仅剩 r2，且因删除的是 active 自动切换到 r2
    assert len(roots) == 1
    assert roots[0]["path"] == str(r2)
    assert roots[0]["is_active"] is True
    assert data["active"] == str(r2)


def test_delete_root_with_clear_cache(client, tmp_path):
    """删除并清缓存，验证 .manga_translator/ 子目录被删除但 _cn 嵌字图保留。"""
    r1 = tmp_path / "r1"
    (r1 / "ch1").mkdir(parents=True)
    cache_dir = r1 / "ch1" / ".manga_translator"
    cache_dir.mkdir()
    (cache_dir / "cache.json").write_text("{}")
    cn_file = r1 / "ch1" / "result_cn.jpg"
    cn_file.write_bytes(b"fake")

    cfg = AppConfig()
    cfg.web_roots = [str(r1)]
    cfg.web_root = str(r1)

    with patch("manga_translator.web.routes.config.load_config", return_value=cfg), \
         patch("manga_translator.web.routes.config.save_config"):
        resp = client.delete(f"/api/roots/{r1}?clear_cache=true")

    assert resp.status_code == 200
    # .manga_translator/ 已被删除
    assert not cache_dir.exists()
    # _cn 嵌字图与原图保留
    assert cn_file.exists()


def test_activate_root(client, tmp_path):
    """激活一个根目录，更新 active 状态并移到首位。"""
    r1 = tmp_path / "r1"
    r1.mkdir()
    r2 = tmp_path / "r2"
    r2.mkdir()
    r3 = tmp_path / "r3"
    r3.mkdir()

    cfg = AppConfig()
    cfg.web_roots = [str(r1), str(r2), str(r3)]
    cfg.web_root = str(r1)

    with patch("manga_translator.web.routes.config.load_config", return_value=cfg), \
         patch("manga_translator.web.routes.config.save_config"):
        resp = client.post(f"/api/roots/{r3}/activate")

    assert resp.status_code == 200
    data = resp.json()
    roots = data["roots"]
    # r3 移到首位并设为 active
    assert roots[0]["path"] == str(r3)
    assert roots[0]["is_active"] is True
    assert data["active"] == str(r3)
    # r1 不再是 active
    assert roots[1]["path"] == str(r1)
    assert roots[1]["is_active"] is False
    # 列表长度保持不变（仅重排）
    assert len(roots) == 3


def test_activate_nonexistent_root(client, tmp_path):
    """激活不在列表的路径返回 404。"""
    r1 = tmp_path / "r1"
    r1.mkdir()
    not_listed = tmp_path / "not_listed"
    not_listed.mkdir()

    cfg = AppConfig()
    cfg.web_roots = [str(r1)]
    cfg.web_root = str(r1)

    with patch("manga_translator.web.routes.config.load_config", return_value=cfg), \
         patch("manga_translator.web.routes.config.save_config"):
        resp = client.post(f"/api/roots/{not_listed}/activate")

    assert resp.status_code == 404


# ---- V1.1.5 Task 5：多翻译后端配置 API ----


def test_get_translation_backend_config(client):
    """GET /api/config/translation-backend 返回翻译后端配置子集。"""
    cfg = AppConfig(
        translator_backend="deepseek",
        ollama_url="http://localhost:11434",
        ollama_model="qwen2.5:7b",
        api_key="sk-test",
        api_base_url="https://api.example.com/v1",
        api_model="deepseek-chat",
    )
    with patch("manga_translator.web.routes.config.load_config", return_value=cfg):
        resp = client.get("/api/config/translation-backend")

    assert resp.status_code == 200
    data = resp.json()
    assert data["translator_backend"] == "deepseek"
    assert data["ollama_url"] == "http://localhost:11434"
    assert data["model"] == "qwen2.5:7b"
    assert data["api_key"] == "sk-test"
    assert data["api_base_url"] == "https://api.example.com/v1"
    assert data["api_model"] == "deepseek-chat"


def test_post_translation_backend_config(client):
    """POST /api/config/translation-backend 保存并返回更新后的配置。"""
    cfg = AppConfig()
    with patch("manga_translator.web.routes.config.load_config", return_value=cfg), \
         patch("manga_translator.web.routes.config.save_config") as mock_save:
        resp = client.post(
            "/api/config/translation-backend",
            json={
                "translator_backend": "qwen",
                "ollama_url": "http://127.0.0.1:11434",
                "model": "qwen-max",
                "api_key": "sk-qwen",
                "api_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                "api_model": "qwen-max",
            },
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["translator_backend"] == "qwen"
    assert data["ollama_url"] == "http://127.0.0.1:11434"
    assert data["model"] == "qwen-max"
    assert data["api_key"] == "sk-qwen"
    assert data["api_base_url"] == "https://dashscope.aliyuncs.com/compatible-mode/v1"
    assert data["api_model"] == "qwen-max"

    saved_cfg = mock_save.call_args.args[0]
    assert saved_cfg.translator_backend == "qwen"
    assert saved_cfg.ollama_url == "http://127.0.0.1:11434"
    assert saved_cfg.ollama_model == "qwen-max"
    assert saved_cfg.api_key == "sk-qwen"


def test_post_translation_backend_config_partial_update(client):
    """POST 仅更新部分字段时，其他字段保持原值。"""
    cfg = AppConfig(translator_backend="deepseek", api_key="sk-old")
    with patch("manga_translator.web.routes.config.load_config", return_value=cfg), \
         patch("manga_translator.web.routes.config.save_config"):
        resp = client.post(
            "/api/config/translation-backend",
            json={"api_key": "sk-new"},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["translator_backend"] == "deepseek"
    assert data["api_key"] == "sk-new"


def test_post_translation_backend_config_invalid_backend(client):
    """POST 不支持的 translator_backend 返回 400。"""
    cfg = AppConfig()
    with patch("manga_translator.web.routes.config.load_config", return_value=cfg), \
         patch("manga_translator.web.routes.config.save_config"):
        resp = client.post(
            "/api/config/translation-backend",
            json={"translator_backend": "unknown"},
        )

    assert resp.status_code == 400


def test_patch_config_translator_backend_invalid(client):
    """PATCH /api/config 传不支持的 translator_backend 返回 400。"""
    cfg = AppConfig()
    with patch("manga_translator.web.routes.config.load_config", return_value=cfg), \
         patch("manga_translator.web.routes.config.save_config"):
        resp = client.patch("/api/config", json={"translator_backend": "bad_backend"})

    assert resp.status_code == 400


def test_test_translation_backend_ollama_success(client):
    """POST /api/config/translation-backend/test Ollama 成功返回模型列表。

    S2-7：复用 OllamaTranslator.list_models()，mock translator 而非 httpx。
    """
    mock_translator = MagicMock()
    mock_translator.__enter__.return_value = mock_translator
    mock_translator.__exit__.return_value = None
    mock_translator.list_models.return_value = ["qwen2.5:7b", "llama3:8b"]

    with patch(
        "manga_translator.web.routes.config.OllamaTranslator",
        return_value=mock_translator,
    ):
        resp = client.post(
            "/api/config/translation-backend/test",
            json={"backend": "ollama", "ollama_url": "http://localhost:11434"},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert "qwen2.5:7b" in data["models"]
    assert "llama3:8b" in data["models"]


def test_test_translation_backend_ollama_failure(client):
    """POST /api/config/translation-backend/test Ollama 失败返回错误。

    S2-7：list_models 抛 httpx.HTTPError 时被端点捕获并返回 ok=False。
    """
    mock_translator = MagicMock()
    mock_translator.__enter__.return_value = mock_translator
    mock_translator.__exit__.return_value = None
    mock_translator.list_models.side_effect = httpx.ConnectError("connection refused")

    with patch(
        "manga_translator.web.routes.config.OllamaTranslator",
        return_value=mock_translator,
    ):
        resp = client.post(
            "/api/config/translation-backend/test",
            json={"backend": "ollama", "ollama_url": "http://localhost:99999"},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "ConnectError" in data["error"]


def test_test_translation_backend_openai_success(client):
    """POST /api/config/translation-backend/test OpenAI 兼容 API 成功。

    S2-7：使用 with 语句管理 translator 生命周期，需设置 context manager protocol。
    """
    mock_translator = MagicMock()
    mock_translator.__enter__.return_value = mock_translator
    mock_translator.__exit__.return_value = None
    mock_translator.health_check.return_value = True

    with patch(
        "manga_translator.web.routes.config.OpenAICompatibleTranslator",
        return_value=mock_translator,
    ):
        resp = client.post(
            "/api/config/translation-backend/test",
            json={
                "backend": "deepseek",
                "api_key": "sk-test",
                "api_base_url": "https://api.deepseek.com/v1",
                "api_model": "deepseek-chat",
            },
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    # with 语句退出时调用 __exit__，进而触发 close
    mock_translator.__exit__.assert_called_once()


def test_test_translation_backend_openai_missing_key(client):
    """POST /api/config/translation-backend/test OpenAI 兼容 API 缺 Key 返回错误。"""
    resp = client.post(
        "/api/config/translation-backend/test",
        json={"backend": "deepseek"},
    )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "API Key" in data["error"]


def test_test_translation_backend_invalid_backend(client):
    """POST /api/config/translation-backend/test 不支持的 backend 返回错误。"""
    resp = client.post(
        "/api/config/translation-backend/test",
        json={"backend": "unknown"},
    )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "不支持" in data["error"]


# ---- V1.1.5 Task 5：设置页 HTML 断言 ----


def test_settings_page_has_translation_backend_select(client):
    """GET /settings 渲染的 HTML 含翻译后端下拉框。"""
    resp = client.get("/settings")
    assert resp.status_code == 200
    html = resp.text
    assert 'id="cfg-translator-backend"' in html
    assert 'value="ollama"' in html
    assert 'value="deepseek"' in html


def test_settings_page_has_api_config_section(client):
    """GET /settings 渲染的 HTML 含 API 后端配置区域（默认隐藏）。"""
    resp = client.get("/settings")
    assert resp.status_code == 200
    html = resp.text
    assert 'id="api-config"' in html
    assert 'id="cfg-api-key"' in html
    assert 'id="cfg-api-base-url"' in html
    assert 'id="cfg-api-model"' in html


def test_settings_page_has_test_translation_backend_button(client):
    """GET /settings 渲染的 HTML 含翻译后端测试按钮。"""
    resp = client.get("/settings")
    assert resp.status_code == 200
    html = resp.text
    assert 'id="test-translation-backend-btn"' in html
    assert "测试连接" in html


# ---- V1.17 Task 7：test-ollama 简化 + 模型下拉选择器 ----
#
# 测试覆盖：
# - test-ollama 成功只返回 {ok, message}，不返回 models 列表
# - test-ollama 失败返回 {ok: false, message: '连接失败：...'}
# - 新增 /api/config/ollama-models 端点返回可用模型列表（供下拉选择器）
# 测试隔离：mock OllamaTranslator 避免真实网络调用（S2-7 起改用 translator）。


def test_test_ollama_returns_success_message_only(client):
    """V1.17：test-ollama 只返回 {ok, message}，不返回 models 列表。

    S2-7：复用 OllamaTranslator.health_check()，mock translator 而非 httpx。
    """
    mock_translator = MagicMock()
    mock_translator.__enter__.return_value = mock_translator
    mock_translator.__exit__.return_value = None
    mock_translator.health_check.return_value = True

    with patch(
        "manga_translator.web.routes.config.OllamaTranslator",
        return_value=mock_translator,
    ):
        resp = client.post(
            "/api/config/test-ollama",
            json={"url": "http://localhost:11434"},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert "成功" in data["message"]
    # V1.17：不再返回 models 列表
    assert "models" not in data or data.get("models") == [], \
        f"test-ollama 不应返回 models 列表，实际: {data}"
    mock_translator.health_check.assert_called_once()


def test_test_ollama_returns_failure_message(client):
    """V1.17：test-ollama 失败时返回 {ok: false, message: '连接失败：...'}。

    S2-7：health_check 返回 False 时端点返回 ok=False。
    """
    mock_translator = MagicMock()
    mock_translator.__enter__.return_value = mock_translator
    mock_translator.__exit__.return_value = None
    mock_translator.health_check.return_value = False

    with patch(
        "manga_translator.web.routes.config.OllamaTranslator",
        return_value=mock_translator,
    ):
        resp = client.post(
            "/api/config/test-ollama",
            json={"url": "http://localhost:11434"},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "失败" in data["message"]


def test_ollama_models_endpoint_returns_list(client):
    """V1.17：新增 /api/config/ollama-models 端点返回可用模型列表。

    S2-7：复用 OllamaTranslator.list_models()，mock translator 而非 httpx。
    """
    mock_translator = MagicMock()
    mock_translator.__enter__.return_value = mock_translator
    mock_translator.__exit__.return_value = None
    mock_translator.list_models.return_value = ["qwen2.5:7b", "llama3:8b"]

    with patch(
        "manga_translator.web.routes.config.OllamaTranslator",
        return_value=mock_translator,
    ):
        resp = client.get(
            "/api/config/ollama-models?url=http://localhost:11434"
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["models"] == ["qwen2.5:7b", "llama3:8b"]
    mock_translator.list_models.assert_called_once()


def test_config_test_font_catches_specific_exceptions_not_bare_exception():
    """S1-5：config.py test_font 路由应捕获具体异常类型，不应使用 except Exception。"""
    import inspect
    from manga_translator.web.routes import config

    source = inspect.getsource(config.test_font)
    assert "except Exception" not in source, \
        "test_font 不应使用 except Exception，应改为具体异常类型"


# ---- V1.17.6：CUDA 环境诊断 API + 可视化面板 ----


def test_cuda_check_returns_python_path(client):
    """GET /api/config/cuda-check 返回当前 Python 路径。"""
    resp = client.get("/api/config/cuda-check")
    assert resp.status_code == 200
    data = resp.json()
    assert "python_path" in data
    assert data["python_path"]


def test_cuda_check_detects_cuda_provider(client):
    """onnxruntime 含 CUDAExecutionProvider 时 cuda_available 为 True。"""
    mock_ort = MagicMock()
    mock_ort.__version__ = "1.23.2"
    mock_ort.get_available_providers.return_value = [
        "CUDAExecutionProvider",
        "CPUExecutionProvider",
    ]

    with patch.dict("sys.modules", {"onnxruntime": mock_ort}):
        resp = client.get("/api/config/cuda-check")

    assert resp.status_code == 200
    data = resp.json()
    assert data["onnxruntime_version"] == "1.23.2"
    assert "CUDAExecutionProvider" in data["providers"]
    assert data["cuda_available"] is True
    assert data["error"] is None


def test_cuda_check_without_cuda_provider(client):
    """onnxruntime 不含 CUDAExecutionProvider 时 cuda_available 为 False。"""
    mock_ort = MagicMock()
    mock_ort.__version__ = "1.20.0"
    mock_ort.get_available_providers.return_value = ["CPUExecutionProvider"]

    with patch.dict("sys.modules", {"onnxruntime": mock_ort}):
        resp = client.get("/api/config/cuda-check")

    assert resp.status_code == 200
    data = resp.json()
    assert data["cuda_available"] is False
    assert "CUDAExecutionProvider" not in data["providers"]


def test_cuda_check_onnxruntime_not_installed(client):
    """未安装 onnxruntime 时返回 error 且 version 为 None。"""
    with patch.dict("sys.modules", {"onnxruntime": None}):
        resp = client.get("/api/config/cuda-check")

    assert resp.status_code == 200
    data = resp.json()
    assert data["onnxruntime_version"] is None
    assert data["cuda_available"] is False
    assert data["error"] is not None


def test_settings_page_has_cuda_diagnostic_panel(client):
    """GET /settings 渲染的 HTML 含 CUDA 诊断面板元素。"""
    resp = client.get("/settings")
    assert resp.status_code == 200
    html = resp.text
    assert 'id="cuda-check-btn"' in html
    assert 'id="cuda-diagnostic-panel"' in html
    assert 'id="cuda-status-banner"' in html
    assert 'id="cuda-providers"' in html
    assert "检测 CUDA 环境" in html
