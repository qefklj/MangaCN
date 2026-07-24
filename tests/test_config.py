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
    assert cfg.jpeg_quality == 100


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
    """S0-1：optimizer_tools_dir 默认空字符串，避免硬编码开发机路径。"""
    cfg = AppConfig()
    assert cfg.inpainter_device == "auto"
    assert cfg.output_format == "keep"
    assert cfg.optimizer == "lossless"
    assert cfg.optimizer_tools_dir == ""
    assert cfg.webp_quality == 95
    assert cfg.png_lossy_quality == "90-99"


def test_default_optimizer_is_lossless():
    """默认 optimizer 应为 lossless（无损导出）。"""
    cfg = AppConfig()
    assert cfg.optimizer == "lossless"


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
    # V1.17.9：新增 big_lama_manga 后端，共 4 个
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


def test_web_roots_empty_default():
    """默认 AppConfig 实例 web_roots 为空列表，避免误用可变默认值。"""
    cfg = AppConfig()
    assert cfg.web_roots == []


def test_web_roots_read_write(tmp_path: Path):
    """web_roots 字段经 save_config -> load_config 往返一致。"""
    workspace_config = tmp_path / ".manga_translator.toml"
    cfg = AppConfig(web_roots=["/path/a", "/path/b"])
    save_config(cfg, target="workspace", workspace_override=workspace_config)

    # 验证 TOML 中确实以 array of string 形式落盘
    # tomli_w 对多元素 list 默认输出多行格式，不依赖具体排版只校验关键内容
    toml_text = workspace_config.read_text(encoding="utf-8")
    assert "web_roots" in toml_text
    assert '"/path/a"' in toml_text
    assert '"/path/b"' in toml_text

    loaded = load_config(workspace_override=workspace_config)
    assert loaded.web_roots == ["/path/a", "/path/b"]


def test_web_roots_migration_from_old_config(tmp_path: Path, monkeypatch):
    """旧版 TOML 只写 web_root，加载时透明迁移到 web_roots 首位。"""
    # 隔离用户级配置，避免测试机真实配置污染断言
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "fake_home")
    workspace_config = tmp_path / ".manga_translator.toml"
    workspace_config.write_text(
        'web_root = "/old/root"\n',
        encoding="utf-8",
    )
    cfg = load_config(workspace_override=workspace_config)
    # web_root 保持原值，向后兼容
    assert cfg.web_root == "/old/root"
    # web_roots 自动补齐首位
    assert cfg.web_roots == ["/old/root"]


def test_web_roots_migration_not_triggered_when_web_roots_present(tmp_path: Path):
    """新配置同时存在 web_root 与 web_roots 时，迁移逻辑不应覆盖 web_roots。"""
    workspace_config = tmp_path / ".manga_translator.toml"
    workspace_config.write_text(
        'web_root = "/old/root"\n'
        'web_roots = ["/new/a", "/new/b"]\n',
        encoding="utf-8",
    )
    cfg = load_config(workspace_override=workspace_config)
    assert cfg.web_roots == ["/new/a", "/new/b"]


def test_web_roots_deduplication():
    """to_dict 不对 web_roots 去重，去重责任留给 API 层。

    保留重复项便于追踪用户原始输入，避免在序列化阶段隐式修改数据。
    """
    cfg = AppConfig(web_roots=["/dup", "/dup", "/other"])
    d = cfg.to_dict()
    assert d["web_roots"] == ["/dup", "/dup", "/other"]


def test_app_config_rstrips_export_suffix_trailing_spaces():
    """V1.16.9：AppConfig 构造时 rstrip export_suffix 尾部空格。

    Windows 目录名末尾空格会被 mkdir 自动 strip，但 pathlib 拼接路径保留
    原始空格，导致 save_image 写入路径与实际目录不一致 → FileNotFoundError。
    保留前导空格（设计意图：与原目录名分隔，如 "原名 [klj机翻]"）。
    """
    cfg = AppConfig(export_suffix=" [klj机翻] ")
    assert cfg.export_suffix == " [klj机翻]", "尾部空格应被 rstrip，前导空格保留"


def test_app_config_rstrips_export_prefix_trailing_spaces():
    """V1.16.9：AppConfig 构造时 rstrip export_prefix 尾部空格。"""
    cfg = AppConfig(export_prefix="prefix ")
    assert cfg.export_prefix == "prefix"


def test_app_config_strips_prefix_and_rstrips_suffix():
    """V1.16.10：prefix strip 首尾空格，suffix rstrip 尾部空格保留前导。

    prefix 无分隔需求，首尾空格全去；suffix 前导空格作为原名与后缀的分隔
    （如 "原名 [klj机翻]"），资源管理器正常显示中间空格，故保留。
    """
    cfg = AppConfig(export_prefix=" lead ", export_suffix=" tail ")
    assert cfg.export_prefix == "lead", "prefix 首尾空格都应去掉"
    assert cfg.export_suffix == " tail", "suffix 仅去尾部空格，前导保留"


def test_app_config_strips_prefix_leading_spaces():
    """V1.16.10：prefix 开头空格也要去掉（资源管理器不显示开头空格）。"""
    cfg = AppConfig(export_prefix=" lead")
    assert cfg.export_prefix == "lead", "prefix 开头空格应被 strip"


def test_app_config_rstrip_no_change_for_clean_values():
    """V1.16.9：无尾部空格的值不受 rstrip 影响。"""
    cfg = AppConfig(export_prefix="", export_suffix=" [klj机翻]")
    assert cfg.export_prefix == ""
    assert cfg.export_suffix == " [klj机翻]"
