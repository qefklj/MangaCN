"""测试 CLI 命令的 Phase 2 新选项。"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from manga_translator.cli.main import app


runner = CliRunner()


def test_embed_command_accepts_new_options():
    """embed 命令应接受 --device / --output-format / --optimizer 等新选项。"""
    # mock 依赖避免真实执行
    with patch("manga_translator.cli.main.load_config") as mock_cfg:
        mock_cfg.return_value = MagicMock(
            ollama_url="http://localhost:11434",
            ollama_model="test",
            context_size=4096,
            jpeg_quality=95,
            webp_quality=95,
            png_lossy_quality="90-99",
            optimizer_tools_dir="/tmp/tools",
            font_path="",
        )
        with patch("manga_translator.cli.main.resolve_font_path", return_value=Path("/tmp/font.ttf")):
            with patch("manga_translator.cli.main.load_project", return_value=None):
                # 用一个不存在的文件夹触发"未翻译"错误退出，避免真实嵌字
                result = runner.invoke(app, [
                    "embed", "/nonexistent/folder",
                    "--inpainter", "solid_fill",
                    "--device", "cpu",
                    "--output-format", "png",
                    "--optimizer", "off",
                ])
    # 应该因 load_project 返回 None 而 exit(1)，但参数解析成功
    assert result.exit_code == 1
    assert "未翻译" in result.output or "无效" not in result.output


def test_run_command_accepts_new_options():
    """run 命令应接受新选项。"""
    with patch("manga_translator.cli.main.load_config") as mock_cfg:
        mock_cfg.return_value = MagicMock(
            ollama_url="http://localhost:11434",
            ollama_model="test",
            context_size=4096,
            jpeg_quality=95,
            webp_quality=95,
            png_lossy_quality="90-99",
            optimizer_tools_dir="/tmp/tools",
        )
        with patch("manga_translator.cli.main.resolve_font_path", return_value=Path("/tmp/font.ttf")):
            with patch("manga_translator.cli.main.discover_leaf_folders", return_value=[]):
                result = runner.invoke(app, [
                    "run", "/nonexistent/folder",
                    "--inpainter", "solid_fill",
                    "--device", "cuda",
                    "--output-format", "webp",
                    "--optimizer", "lossless",
                    "--recursive",
                ])
    # 空叶子列表应正常退出或提示
    assert result.exit_code == 0 or "未发现" in result.output


def test_embed_invalid_inpainter_still_rejected():
    """未知修复后端应被拒绝。"""
    result = runner.invoke(app, ["embed", "/tmp", "--inpainter", "unknown_backend"])
    assert result.exit_code == 1
    assert "无效修复后端" in result.output


def test_embed_invalid_output_format_rejected():
    """无效输出格式应被拒绝。"""
    with patch("manga_translator.cli.main.load_config") as mock_cfg:
        mock_cfg.return_value = MagicMock(
            jpeg_quality=95, webp_quality=95, png_lossy_quality="90-99",
            optimizer_tools_dir="/tmp/tools", font_path="",
        )
        with patch("manga_translator.cli.main.resolve_font_path", return_value=Path("/tmp/font.ttf")):
            result = runner.invoke(app, [
                "embed", "/tmp",
                "--inpainter", "solid_fill",
                "--output-format", "invalid_format",
            ])
    assert result.exit_code == 1
    assert "无效输出格式" in result.output


def test_embed_invalid_optimizer_rejected():
    """无效优化策略应被拒绝。"""
    with patch("manga_translator.cli.main.load_config") as mock_cfg:
        mock_cfg.return_value = MagicMock(
            jpeg_quality=95, webp_quality=95, png_lossy_quality="90-99",
            optimizer_tools_dir="/tmp/tools", font_path="",
        )
        with patch("manga_translator.cli.main.resolve_font_path", return_value=Path("/tmp/font.ttf")):
            result = runner.invoke(app, [
                "embed", "/tmp",
                "--inpainter", "solid_fill",
                "--optimizer", "invalid_mode",
            ])
    assert result.exit_code == 1
    assert "无效优化策略" in result.output


def test_embed_constructs_optimizer_when_mode_not_off():
    """optimizer != off 时应构造 ImageOptimizer 实例。"""
    with patch("manga_translator.cli.main.load_config") as mock_cfg:
        mock_cfg.return_value = MagicMock(
            jpeg_quality=95, webp_quality=95, png_lossy_quality="90-99",
            optimizer_tools_dir="/tmp/tools", font_path="",
        )
        with patch("manga_translator.cli.main.resolve_font_path", return_value=Path("/tmp/font.ttf")):
            with patch("manga_translator.cli.main.load_project", return_value=None):
                with patch("manga_translator.core.image_optimizer.ImageOptimizer") as mock_opt_cls:
                    runner.invoke(app, [
                        "embed", "/nonexistent",
                        "--inpainter", "solid_fill",
                        "--optimizer", "auto",
                    ])
    mock_opt_cls.assert_called_once()


def test_web_command_imports_lazily():
    """web 命令在未装 web extras 时友好报错。"""
    import sys
    # 将 uvicorn 标记为不可导入，触发 web 命令内 import 失败分支
    original = sys.modules.get("uvicorn")
    sys.modules["uvicorn"] = None
    try:
        # root 改为 --root 选项后，需显式传 --root 触发后续 import 分支
        result = runner.invoke(app, ["web", "--root", "/tmp/test_lib"])
        assert result.exit_code == 1
        assert "web extras" in result.output or "pip install" in result.output
    finally:
        if original is not None:
            sys.modules["uvicorn"] = original
        else:
            sys.modules.pop("uvicorn", None)


def test_run_command_accepts_review_checkpoint():
    """run 命令接受 --review-checkpoint 选项。"""
    with patch("manga_translator.cli.main.load_config") as mock_cfg:
        mock_cfg.return_value = MagicMock(
            ollama_url="http://localhost:11434",
            ollama_model="test",
            context_size=4096,
            jpeg_quality=95, webp_quality=95, png_lossy_quality="90-99",
            optimizer_tools_dir="/tmp/tools",
        )
        with patch("manga_translator.cli.main.resolve_font_path", return_value=Path("/tmp/font.ttf")):
            with patch("manga_translator.cli.main.discover_leaf_folders", return_value=[]):
                result = runner.invoke(app, [
                    "run", "/tmp/test_lib",
                    "--inpainter", "solid_fill",
                    "--review-checkpoint",
                    "--recursive",
                ])
    # 空叶子列表应正常退出
    assert result.exit_code == 0 or "未发现" in result.output


def test_web_command_help_text():
    """web 命令 --help 含必要参数。"""
    result = runner.invoke(app, ["web", "--help"])
    assert result.exit_code == 0
    assert "--host" in result.output
    assert "--port" in result.output
    assert "--reload" in result.output


def test_web_command_accepts_no_root():
    """web 命令不带 --root 时正常构造（独立运行模式），create_app 以 None 调用。

    SubTask 4.5：验证 root 从位置参数改为 --root 选项后，
    不传 --root 时从 load_config().web_root 恢复；web_root 为空时
    create_app(None) 正常构造，exit_code=0。

    mock 范围：
    - manga_translator.cli.main.load_config：返回 web_root="" 的 AppConfig
    - manga_translator.cli.main.ensure_hf_home：避免真实创建 .models/hf 目录
    - manga_translator.web.app.create_app：捕获调用参数，避免真实创建 app
    - uvicorn.run：避免真实启动服务器
    """
    pytest.importorskip("uvicorn")
    from manga_translator.config import AppConfig

    with patch("manga_translator.cli.main.load_config", return_value=AppConfig(web_root="")):
        with patch("manga_translator.cli.main.ensure_hf_home"):
            with patch("manga_translator.web.app.create_app") as mock_create:
                mock_create.return_value = MagicMock()
                with patch("uvicorn.run") as mock_run:
                    result = runner.invoke(app, ["web"])

    # 命令应正常完成
    assert result.exit_code == 0
    # create_app 应以 None 调用（web_root 为空，未恢复出有效 root）
    mock_create.assert_called_once()
    assert mock_create.call_args.args[0] is None
    # uvicorn.run 应被调用一次（启动服务器，此处为 mock）
    mock_run.assert_called_once()
    # 输出应提示用户在浏览器内选择目录
    assert "选择漫画目录" in result.output


# === V2.0.4.3：CLI --bbox-contain-threshold 选项 ===


def test_extract_cli_has_bbox_contain_threshold_option():
    """extract 命令支持 --bbox-contain-threshold 选项。"""
    result = runner.invoke(app, ["extract", "--help"])
    assert result.exit_code == 0
    assert "--bbox-contain-threshold" in result.stdout


def test_extract_cli_passes_bbox_contain_threshold_to_extract_stage(tmp_path):
    """extract 命令将 --bbox-contain-threshold 透传给 extract_stage。"""
    from manga_translator.models.project import Project

    captured_kwargs: dict = {}

    def fake_extract_stage(leaf, **kwargs):
        captured_kwargs.update(kwargs)
        return Project(root_path=str(leaf), stage="extracted")

    fake_cfg = MagicMock()
    fake_cfg.ocr_backend = "manga_ocr"
    fake_cfg.bbox_contain_threshold = 0.5

    with patch("manga_translator.cli.main.load_config", return_value=fake_cfg), \
         patch("manga_translator.cli.main.extract_stage",
               side_effect=fake_extract_stage):
        result = runner.invoke(app, [
            "extract", str(tmp_path),
            "--bbox-contain-threshold", "0.65",
        ])

    assert result.exit_code == 0
    assert captured_kwargs.get("bbox_contain_threshold") == 0.65


def test_extract_cli_uses_config_default_when_option_not_given(tmp_path):
    """extract 命令未传 --bbox-contain-threshold 时从配置读取默认值。"""
    from manga_translator.models.project import Project

    captured_kwargs: dict = {}

    def fake_extract_stage(leaf, **kwargs):
        captured_kwargs.update(kwargs)
        return Project(root_path=str(leaf), stage="extracted")

    fake_cfg = MagicMock()
    fake_cfg.ocr_backend = "manga_ocr"
    fake_cfg.bbox_contain_threshold = 0.9  # 配置中的非默认值

    with patch("manga_translator.cli.main.load_config", return_value=fake_cfg), \
         patch("manga_translator.cli.main.extract_stage",
               side_effect=fake_extract_stage):
        result = runner.invoke(app, ["extract", str(tmp_path)])

    assert result.exit_code == 0
    assert captured_kwargs.get("bbox_contain_threshold") == 0.9

