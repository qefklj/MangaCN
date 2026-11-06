"""测试配置加载与字体解析。"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from manga_translator.config import (
    INPAINTER_SOLID_FILL,
    AppConfig,
    load_config,
    resolve_font_path,
    save_config,
)
from manga_translator.exceptions import ConfigError


def test_default_config():
    cfg = AppConfig()
    assert cfg.ollama_url == "http://localhost:11434"
    assert cfg.context_size == 4096
    assert cfg.inpainter == INPAINTER_SOLID_FILL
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
    assert cfg.webp_quality == 100  # V2.1.11：与 embed._save_with_pillow 的 WebP quality=100 对齐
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
    from manga_translator.config import (
        INPAINTER_GRID_FILL,
        INPAINTER_LAMA_MPE,
        INPAINTER_OPTIONS,
    )
    assert INPAINTER_LAMA_MPE in INPAINTER_OPTIONS
    assert INPAINTER_GRID_FILL in INPAINTER_OPTIONS
    # V1.18.1：white 重命名为 solid_fill 并新增 dominant_fill，共 5 个
    # V1.18.6：新增 grid_fill，共 6 个
    # V2.0.3：新增 big_lama_manga / lama_manga / lama_manga_dynamic，共 9 个
    # V2.3.5：新增 sd_inpainting
    # V2.6：新增 comfyui_qwen，共 10 个
    assert len(INPAINTER_OPTIONS) == 10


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


# ---- V1.18.1：SolidFill 配置字段与 white 旧值拒绝 ----


def test_load_config_rejects_white_inpainter():
    """V1.18.1：旧 "white" 已重命名为 "solid_fill"，配置 inpainter="white" 应被拒绝。

    检测到旧值时直接抛 ConfigError 而非静默回退，引导用户手动修改配置文件，
    避免行为不一致。异常消息需点明新值 "solid_fill" 与版本 "V1.18.1" 便于排查。
    """
    with tempfile.TemporaryDirectory() as tmp_dir:
        config_path = Path(tmp_dir) / ".manga_translator.toml"
        config_path.write_text(
            'inpainter = "white"\n',
            encoding="utf-8",
        )
        with pytest.raises(ConfigError) as exc_info:
            load_config(workspace_override=config_path)
        msg = str(exc_info.value)
        assert "solid_fill" in msg
        assert "V1.18.1" in msg


def test_load_config_rejects_white_inpainter_name():
    """V1.18.1：inpainter_name="white" 同样应被拒绝（Web 工作台并行字段）。"""
    with tempfile.TemporaryDirectory() as tmp_dir:
        config_path = Path(tmp_dir) / ".manga_translator.toml"
        config_path.write_text(
            'inpainter_name = "white"\n',
            encoding="utf-8",
        )
        with pytest.raises(ConfigError) as exc_info:
            load_config(workspace_override=config_path)
        msg = str(exc_info.value)
        assert "solid_fill" in msg
        assert "V1.18.1" in msg


def test_solid_fill_corner_trim_ratio_clamps():
    """V1.19.1：solid_fill_corner_trim_ratio 超范围时自动 clamp 到 [0, 0.5]。

    用 clamp 替代 raise，避免配置错误导致项目无法启动。
    """
    cfg_high = AppConfig(solid_fill_corner_trim_ratio=0.7)
    assert cfg_high.solid_fill_corner_trim_ratio == 0.5
    cfg_low = AppConfig(solid_fill_corner_trim_ratio=-0.1)
    assert cfg_low.solid_fill_corner_trim_ratio == 0.0


def test_solid_fill_default_values():
    """V1.18.1：AppConfig 默认 solid_fill 系列参数与 inpainter 后端。"""
    cfg = AppConfig()
    assert cfg.solid_fill_corner_trim_ratio == 0.2
    assert cfg.solid_fill_ring_ratio == 0.05
    assert cfg.inpainter == "solid_fill"
    assert cfg.inpainter_name == "solid_fill"


def test_solid_fill_fields_toml_roundtrip():
    """V1.18.1：solid_fill 字段经 TOML 写入再加载保持一致。"""
    with tempfile.TemporaryDirectory() as tmp_dir:
        config_path = Path(tmp_dir) / ".manga_translator.toml"
        config_path.write_text(
            'solid_fill_corner_trim_ratio = 0.3\n'
            'solid_fill_ring_ratio = 0.08\n',
            encoding="utf-8",
        )
        cfg = load_config(workspace_override=config_path)
        assert cfg.solid_fill_corner_trim_ratio == 0.3
        assert cfg.solid_fill_ring_ratio == 0.08


# ---- V1.19.1：数值配置全量 clamp ----


def test_clamp_fill_expand_ratio():
    """V1.19.1：fill_expand_ratio 超 0.5 时自动 clamp 到 0.5。"""
    cfg = AppConfig(fill_expand_ratio=1.0)
    assert cfg.fill_expand_ratio == 0.5
    cfg_low = AppConfig(fill_expand_ratio=-0.1)
    assert cfg_low.fill_expand_ratio == 0.0


def test_clamp_grid_fill_period():
    """V1.19.3：grid_fill_period 为负/0 时自动 clamp 到 1（哨兵值=自动检测）。"""
    cfg = AppConfig(grid_fill_period=-1)
    assert cfg.grid_fill_period == 1
    cfg2 = AppConfig(grid_fill_period=0)
    assert cfg2.grid_fill_period == 1


def test_clamp_grid_fill_interval_ratio():
    """V1.19.1：grid_fill_interval_ratio 低于 0.1 时自动 clamp 到 0.1。"""
    cfg = AppConfig(grid_fill_interval_ratio=0.0)
    assert cfg.grid_fill_interval_ratio == 0.1


def test_clamp_lama_thresholds():
    """V1.19.1：LaMa 阈值低于下限时自动 clamp。"""
    cfg = AppConfig(
        lama_large_image_threshold=1,
        lama_bbox_side_threshold=50,
        lama_bbox_merge_threshold=50,
        lama_bbox_sum_threshold=50,
    )
    assert cfg.lama_large_image_threshold == 100_000
    assert cfg.lama_bbox_side_threshold == 100
    assert cfg.lama_bbox_merge_threshold == 100
    assert cfg.lama_bbox_sum_threshold == 100


def test_clamp_context_size():
    """V1.19.1：context_size 超出 [1024, 65536] 时自动 clamp。"""
    cfg_low = AppConfig(context_size=0)
    assert cfg_low.context_size == 1024
    cfg_high = AppConfig(context_size=100_000)
    assert cfg_high.context_size == 65536


def test_no_duplicate_translation_fields():
    """V1.19.1：translation_think_mode / translation_timeout 只定义一次。

    重复定义会导致后定义覆盖前者，使 translation_timeout 类型从 int 变为 float。
    """
    cfg = AppConfig()
    assert isinstance(cfg.translation_think_mode, bool)
    assert isinstance(cfg.translation_timeout, int)
    assert cfg.translation_timeout == 2


# ---- V1.19.2：摘要预算参数 ----

def test_summary_budget_defaults():
    """V1.19.2：AppConfig 默认摘要预算参数正确。"""
    cfg = AppConfig()
    assert cfg.summary_budget_ratio == 0.05
    assert cfg.summary_budget_min == 200
    assert cfg.summary_budget_max == 800


def test_summary_budget_ratio_clamp():
    """V1.19.2：summary_budget_ratio 超出 [0.01, 0.20] 时 clamp 到边界。"""
    cfg = AppConfig(summary_budget_ratio=0.001)
    assert cfg.summary_budget_ratio == 0.01
    cfg = AppConfig(summary_budget_ratio=0.5)
    assert cfg.summary_budget_ratio == 0.20
    cfg = AppConfig(summary_budget_ratio=0.10)
    assert cfg.summary_budget_ratio == 0.10  # 合法值不变


def test_summary_budget_min_max_clamp():
    """V1.19.2：summary_budget_min/max 超出范围时 clamp 到边界。"""
    cfg = AppConfig(summary_budget_min=50)
    assert cfg.summary_budget_min == 100
    # min=3000 clamp 到 2000，但 2000 > max=800（默认），触发 swap → min=800, max=2000
    cfg = AppConfig(summary_budget_min=3000)
    assert cfg.summary_budget_min == 800  # 交换后
    assert cfg.summary_budget_max == 2000
    cfg = AppConfig(summary_budget_max=100)
    assert cfg.summary_budget_max == 200
    cfg = AppConfig(summary_budget_max=5000)
    assert cfg.summary_budget_max == 4000


def test_summary_budget_min_gt_max_swap():
    """V1.19.2：summary_budget_min > max 时交换两者，不抛错。"""
    cfg = AppConfig(summary_budget_min=800, summary_budget_max=200)
    # 交换后 min=200, max=800
    assert cfg.summary_budget_min == 200
    assert cfg.summary_budget_max == 800


def test_summary_budget_toml_roundtrip(tmp_path: Path):
    """V1.19.2：摘要预算参数可序列化到 TOML 并往返读回。"""
    workspace_config = tmp_path / ".manga_translator.toml"
    cfg = AppConfig(
        summary_budget_ratio=0.08,
        summary_budget_min=300,
        summary_budget_max=1000,
    )
    save_config(cfg, target="workspace", workspace_override=workspace_config)
    loaded = load_config(workspace_override=workspace_config)
    assert loaded.summary_budget_ratio == 0.08
    assert loaded.summary_budget_min == 300
    assert loaded.summary_budget_max == 1000


# ---- V1.19.2：chunk_strategy 配置 ----

def test_default_chunk_strategy():
    """V1.19.2：AppConfig 默认 chunk_strategy='by_image'。"""
    cfg = AppConfig()
    assert cfg.chunk_strategy == "by_image"


def test_chunk_strategy_clamp_invalid():
    """V1.19.2：非法 chunk_strategy 在 __post_init__ 中 clamp 到 'by_image'。"""
    cfg = AppConfig(chunk_strategy="invalid")
    assert cfg.chunk_strategy == "by_image"
    # 边界：空字符串也 clamp
    cfg2 = AppConfig(chunk_strategy="")
    assert cfg2.chunk_strategy == "by_image"


def test_chunk_strategy_toml_roundtrip(tmp_path):
    """V1.19.2：chunk_strategy 能通过 TOML 序列化/反序列化往返。"""
    from manga_translator.config import AppConfig, load_config, save_config
    cfg = AppConfig(chunk_strategy="by_block")
    ws_path = tmp_path / ".manga_translator.toml"
    save_config(cfg, target="workspace", workspace_override=ws_path)
    loaded = load_config(workspace_override=ws_path)
    assert loaded.chunk_strategy == "by_block"


def test_default_enable_adaptive_token_counting():
    """V1.19.2：AppConfig 默认 enable_adaptive_token_counting=False。"""
    cfg = AppConfig()
    assert cfg.enable_adaptive_token_counting is False


def test_enable_adaptive_token_counting_toml_roundtrip(tmp_path):
    """V1.19.2：enable_adaptive_token_counting 能通过 TOML 序列化/反序列化往返。"""
    from manga_translator.config import AppConfig, load_config, save_config
    cfg = AppConfig(enable_adaptive_token_counting=True)
    ws_path = tmp_path / ".manga_translator.toml"
    save_config(cfg, target="workspace", workspace_override=ws_path)
    loaded = load_config(workspace_override=ws_path)
    assert loaded.enable_adaptive_token_counting is True


# ---- V1.19.4：OCR 后端选择 ----


def test_default_ocr_backend_is_manga_ocr():
    """V1.19.4：AppConfig 默认 ocr_backend='manga_ocr'，向后兼容旧版。"""
    cfg = AppConfig()
    assert cfg.ocr_backend == "manga_ocr"


def test_ocr_backend_accepts_legal_values():
    """V1.19.4：合法 OCR 后端值均保留不变。
    V2.0.4.3：恢复 paddleocr 后端（仅识别，检测由 comic-text-detector 完成）。
    V2.0.4.5：移除 paddleocr_vl 后端（与 paddleocr_vl_manga 重复）；移除 qwen3_vl_8b（模型已下线）。
    """
    for legal in (
        "manga_ocr", "paddleocr", "paddleocr_vl_manga",
        "qwen3_vl_4b", "ppocrv6",
    ):
        cfg = AppConfig(ocr_backend=legal)
        assert cfg.ocr_backend == legal


def test_ocr_backend_clamps_invalid_value_to_manga_ocr():
    """V1.19.4：非法 ocr_backend 在 __post_init__ 中 clamp 到 'manga_ocr'。

    用 clamp 而非 raise：避免用户配置笔误导致项目卡死无法启动，
    静默回退到最稳后端，让用户感知到行为变化后自查配置。
    """
    cfg = AppConfig(ocr_backend="invalid_backend")
    assert cfg.ocr_backend == "manga_ocr"
    # 边界：空字符串也 clamp
    cfg2 = AppConfig(ocr_backend="")
    assert cfg2.ocr_backend == "manga_ocr"


def test_ocr_backend_paddleocr_vl_migrates_to_manga():
    """V2.0.4.5：旧配置 paddleocr_vl 自动迁移到 paddleocr_vl_manga。

    paddleocr_vl 与 paddleocr_vl_manga 功能重复（仅 variant 不同），
    移除 paddleocr_vl 后旧配置自动迁移，避免项目卡死。
    """
    cfg = AppConfig(ocr_backend="paddleocr_vl")
    assert cfg.ocr_backend == "paddleocr_vl_manga"


def test_ocr_backend_toml_roundtrip(tmp_path):
    """V1.19.4：ocr_backend 能通过 TOML 序列化/反序列化往返。"""
    ws_path = tmp_path / ".manga_translator.toml"
    cfg = AppConfig(ocr_backend="paddleocr_vl_manga")
    save_config(cfg, target="workspace", workspace_override=ws_path)
    loaded = load_config(workspace_override=ws_path)
    assert loaded.ocr_backend == "paddleocr_vl_manga"


# ---------- V2.0.4.3：bbox_contain_threshold ----------


def test_bbox_contain_threshold_default():
    """默认值 0.5。"""
    cfg = AppConfig()
    assert cfg.bbox_contain_threshold == 0.5


def test_bbox_contain_threshold_clamp_below_range():
    """低于 0.5 clamp 到 0.5（不抛错，避免项目卡死）。"""
    cfg = AppConfig(bbox_contain_threshold=0.3)
    assert cfg.bbox_contain_threshold == 0.5


def test_bbox_contain_threshold_clamp_above_range():
    """高于 1.0 clamp 到 0.5。"""
    cfg = AppConfig(bbox_contain_threshold=1.5)
    assert cfg.bbox_contain_threshold == 0.5


def test_bbox_contain_threshold_boundary_values():
    """边界值 0.5 和 1.0 合法。"""
    cfg = AppConfig(bbox_contain_threshold=0.5)
    assert cfg.bbox_contain_threshold == 0.5
    cfg = AppConfig(bbox_contain_threshold=1.0)
    assert cfg.bbox_contain_threshold == 1.0


def test_bbox_contain_threshold_toml_roundtrip(tmp_path):
    """bbox_contain_threshold 能通过 TOML 序列化/反序列化往返。"""
    ws_path = tmp_path / ".manga_translator.toml"
    cfg = AppConfig(bbox_contain_threshold=0.65)
    save_config(cfg, target="workspace", workspace_override=ws_path)
    loaded = load_config(workspace_override=ws_path)
    assert loaded.bbox_contain_threshold == 0.65


# ---------- V2.0.4.3：vl_expand_ratio ----------


def test_vl_expand_ratio_default():
    """默认值 0.1。"""
    cfg = AppConfig()
    assert cfg.vl_expand_ratio == 0.1


def test_vl_expand_ratio_clamp_below_range():
    """低于 0.0 clamp 到 0.1（不抛错，避免项目卡死）。"""
    cfg = AppConfig(vl_expand_ratio=-0.1)
    assert cfg.vl_expand_ratio == 0.1


def test_vl_expand_ratio_clamp_above_range():
    """V2.0.4.7：高于 2.0 clamp 到 0.1（旧版上限 1.0，按短边计算后提至 2.0）。"""
    cfg = AppConfig(vl_expand_ratio=2.5)
    assert cfg.vl_expand_ratio == 0.1


def test_vl_expand_ratio_boundary_values():
    """V2.0.4.7：边界值 0.0 和 2.0 合法（旧版上限 1.0）。"""
    cfg = AppConfig(vl_expand_ratio=0.0)
    assert cfg.vl_expand_ratio == 0.0
    cfg = AppConfig(vl_expand_ratio=2.0)
    assert cfg.vl_expand_ratio == 2.0


def test_vl_expand_ratio_toml_roundtrip(tmp_path):
    """vl_expand_ratio 能通过 TOML 序列化/反序列化往返。"""
    ws_path = tmp_path / ".manga_translator.toml"
    cfg = AppConfig(vl_expand_ratio=0.25)
    save_config(cfg, target="workspace", workspace_override=ws_path)
    loaded = load_config(workspace_override=ws_path)
    assert loaded.vl_expand_ratio == 0.25


# V2.2.2 Spec：enable_skew_detection / skew_angle_threshold 测试
def test_default_enable_skew_detection_is_true():
    """V2.2.2：enable_skew_detection 默认值为 True。"""
    cfg = AppConfig()
    assert cfg.enable_skew_detection is True


def test_default_skew_angle_threshold_is_5():
    """V2.2.2：skew_angle_threshold 默认值为 5.0。"""
    cfg = AppConfig()
    assert cfg.skew_angle_threshold == 5.0


def test_skew_angle_threshold_clamp_invalid_value():
    """V2.2.2：skew_angle_threshold 非法值（超出 [0.0, 45.0]）回退到 5.0。"""
    cfg = AppConfig(skew_angle_threshold=99.0)
    assert cfg.skew_angle_threshold == 5.0


def test_ocr_backend_ppocrv6_is_legal_value():
    """V2.2.0：ocr_backend='ppocrv6' 是合法值，不被回退。"""
    cfg = AppConfig(ocr_backend="ppocrv6")
    assert cfg.ocr_backend == "ppocrv6"


def test_config_save_load_skew_detection(tmp_path: Path):
    """V2.2.2：enable_skew_detection / skew_angle_threshold 可序列化和反序列化。"""
    workspace_config = tmp_path / ".manga_translator.toml"
    cfg = AppConfig(enable_skew_detection=False, skew_angle_threshold=10.0)
    save_config(cfg, target="workspace", workspace_override=workspace_config)
    loaded = load_config(workspace_override=workspace_config)
    assert loaded.enable_skew_detection is False
    assert loaded.skew_angle_threshold == 10.0


# ---------- V2.3.9：SD 修复色块检测与重修复 ----------


def test_sd_color_block_defaults():
    """V2.3.9：SD 色块检测配置默认值。"""
    cfg = AppConfig()
    assert cfg.sd_color_block_detect is True
    assert cfg.sd_color_block_guidances == [1.1, 1.5, 1.9]
    assert cfg.sd_color_block_denoises == [0.6, 0.8, 1.0]
    assert cfg.sd_color_block_grad_threshold == 10.0
    assert cfg.sd_color_block_area_ratio == 0.7
    assert cfg.sd_color_block_min_side == 32


def test_sd_color_block_clamp():
    """V2.3.9：越界值 clamp 到合法范围（中间合法值保持不变）。"""
    cfg = AppConfig(
        sd_color_block_guidances=[0.5, 1.1, 2.5],
        sd_color_block_denoises=[0.05, 0.8, 1.5],
        sd_color_block_grad_threshold=0.1,
        sd_color_block_area_ratio=0.05,
        sd_color_block_min_side=2,
    )
    assert cfg.sd_color_block_guidances == [1.0, 1.1, 2.0]
    assert cfg.sd_color_block_denoises == [0.1, 0.8, 1.0]
    assert cfg.sd_color_block_grad_threshold == 1.0
    assert cfg.sd_color_block_area_ratio == 0.1
    assert cfg.sd_color_block_min_side == 8


def test_sd_color_block_clamp_high_side():
    """V2.3.9：色块检测阈值高侧 clamp 收敛到上限。"""
    cfg = AppConfig(
        sd_color_block_grad_threshold=100.0,
        sd_color_block_area_ratio=2.0,
        sd_color_block_min_side=256,
    )
    assert cfg.sd_color_block_grad_threshold == 50.0
    assert cfg.sd_color_block_area_ratio == 1.0
    assert cfg.sd_color_block_min_side == 128
