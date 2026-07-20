"""测试配置加载与字体解析。"""
from __future__ import annotations

from pathlib import Path

import pytest

from manga_translator.config import (
    AppConfig,
    INPAINTER_WHITE,
    load_config,
    resolve_font_path,
    save_config,
)
from manga_translator.exceptions import ConfigError


def test_default_config():
    cfg = AppConfig()
    assert cfg.ollama_url == "http://localhost:11434"
    assert cfg.context_size == 4096
    assert cfg.inpainter == INPAINTER_WHITE
    assert cfg.jpeg_quality == 95


def test_load_config_no_file(tmp_path: Path):
    """无配置文件时返回默认值。"""
    workspace_config = tmp_path / ".manga_translator.toml"
    cfg = load_config(workspace_override=workspace_config)
    assert cfg.ollama_url == "http://localhost:11434"


def test_save_and_load_config(tmp_path: Path):
    workspace_config = tmp_path / ".manga_translator.toml"
    cfg = AppConfig(ollama_url="http://localhost:9999", ollama_model="my-model", context_size=8192)
    save_config(cfg, target="workspace", workspace_override=workspace_config)
    assert workspace_config.exists()

    loaded = load_config(workspace_override=workspace_config)
    assert loaded.ollama_url == "http://localhost:9999"
    assert loaded.ollama_model == "my-model"
    assert loaded.context_size == 8192


def test_config_to_toml_roundtrip():
    cfg = AppConfig(ollama_model="test-model")
    toml_str = cfg.to_toml()
    assert "test-model" in toml_str


def test_resolve_font_path_with_explicit_path(tmp_path: Path):
    """显式指定字体路径优先。"""
    fake_font = tmp_path / "fake.ttf"
    fake_font.write_bytes(b"fake")
    cfg = AppConfig(font_path=str(fake_font))
    result = resolve_font_path(cfg)
    assert result == fake_font


def test_resolve_font_path_missing_explicit(tmp_path: Path):
    """显式指定但不存在时抛 ConfigError。"""
    cfg = AppConfig(font_path=str(tmp_path / "nonexistent.ttf"))
    with pytest.raises(ConfigError):
        resolve_font_path(cfg)


def test_dict_to_config_unknown_fields():
    """未知字段塞入 extra。"""
    from manga_translator.config import _dict_to_config
    cfg = _dict_to_config({"ollama_model": "x", "unknown_key": "y"})
    assert cfg.ollama_model == "x"
    assert cfg.extra.get("unknown_key") == "y"


def test_app_config_defaults_phase2():
    cfg = AppConfig()
    assert cfg.inpainter_device == "auto"
    assert cfg.output_format == "keep"
    assert cfg.optimizer == "auto"
    assert cfg.optimizer_tools_dir == "E:/work/图片压缩工具/tools"
    assert cfg.webp_quality == 95
    assert cfg.png_lossy_quality == "90-99"


def test_app_config_loads_phase2_fields_from_toml(tmp_path: Path):
    workspace_config = tmp_path / ".manga_translator.toml"
    workspace_config.write_text(
        'inpainter_device = "cuda"\n'
        'output_format = "webp"\n'
        'optimizer = "lossless"\n'
        'optimizer_tools_dir = "/custom/tools"\n'
        'webp_quality = 90\n'
        'png_lossy_quality = "80-90"\n',
        encoding="utf-8",
    )
    cfg = load_config(workspace_override=workspace_config)
    assert cfg.inpainter_device == "cuda"
    assert cfg.output_format == "webp"
    assert cfg.optimizer == "lossless"
    assert cfg.optimizer_tools_dir == "/custom/tools"
    assert cfg.webp_quality == 90
    assert cfg.png_lossy_quality == "80-90"


def test_inpainter_options_includes_lama_mpe():
    from manga_translator.config import INPAINTER_OPTIONS, INPAINTER_LAMA_MPE
    assert INPAINTER_LAMA_MPE in INPAINTER_OPTIONS
    assert len(INPAINTER_OPTIONS) == 4


def test_output_format_options_complete():
    from manga_translator.config import OUTPUT_FORMAT_OPTIONS
    assert "keep" in OUTPUT_FORMAT_OPTIONS
    assert "png" in OUTPUT_FORMAT_OPTIONS
    assert "jpeg" in OUTPUT_FORMAT_OPTIONS
    assert "webp" in OUTPUT_FORMAT_OPTIONS
    assert len(OUTPUT_FORMAT_OPTIONS) == 4


def test_optimizer_options_complete():
    from manga_translator.config import OPTIMIZER_OPTIONS
    assert "auto" in OPTIMIZER_OPTIONS
    assert "off" in OPTIMIZER_OPTIONS
    assert "lossless" in OPTIMIZER_OPTIONS
    assert "lossy" in OPTIMIZER_OPTIONS
    assert len(OPTIMIZER_OPTIONS) == 4
