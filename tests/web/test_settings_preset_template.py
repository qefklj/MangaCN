"""V2.5.7.1：设置页「SD 修复」tab、右列图像优化区块与预设模板机制的结构校验。"""
from __future__ import annotations

from pathlib import Path

import pytest
from bs4 import BeautifulSoup

WEB_DIR = Path(__file__).resolve().parents[2] / "manga_translator" / "web"
SETTINGS_HTML = WEB_DIR / "templates" / "settings.html"
SETTINGS_JS = WEB_DIR / "static" / "modules" / "settings.js"


@pytest.fixture
def settings_html() -> str:
    return SETTINGS_HTML.read_text(encoding="utf-8")


@pytest.fixture
def settings_js() -> str:
    return SETTINGS_JS.read_text(encoding="utf-8")


def test_left_tabs_llm_vl_sd(settings_html):
    """左列 tab：LLM / VL / SD 修复 / Qwen2.1 修复（V2.6 新增）。"""
    soup = BeautifulSoup(settings_html, "html.parser")
    left_tab_bar = soup.select(".preset-tab-bar")[0]
    left_tab_texts = [b.get_text().strip() for b in left_tab_bar.select(".preset-tab")]
    assert left_tab_texts == ["LLM 翻译预设", "VL OCR 预设", "SD 修复", "Qwen2.1 修复"]


def test_sd_panel_in_left_tabs(settings_html):
    """#preset-sd 位于左列，含 SD 修复参数与模板控件。"""
    soup = BeautifulSoup(settings_html, "html.parser")
    sd_panel = soup.select_one("#preset-sd")
    assert sd_panel is not None
    assert sd_panel.select_one("#cfg-sd-num-steps") is not None
    assert sd_panel.select_one("#sd-preset-select") is not None
    assert sd_panel.select_one('[onclick="savePresetTemplate(\'sd\')"]') is not None
    # 原 optimizer 面板已删除
    assert soup.select("#preset-optimizer") == []


def test_optimizer_as_independent_right_section(settings_html):
    """图像优化参数在右列下方独立区块，含全部优化器字段。"""
    soup = BeautifulSoup(settings_html, "html.parser")
    section = soup.select_one(".image-optimizer-section")
    assert section is not None
    assert section.select_one("#cfg-optimizer") is not None
    assert section.select_one("#cfg-png-lossy-quality") is not None
    assert section.select_one("#cfg-optimizer-tools-dir") is not None
    # 图像优化字段不应出现在左列 tab 面板中
    assert soup.select_one(".settings-col:first-child .image-optimizer-section") is None


def test_sd_params_not_in_embed_panel(settings_html):
    """SD 修复参数不再位于嵌字面板。"""
    soup = BeautifulSoup(settings_html, "html.parser")
    embed = soup.select_one("#preset-embed")
    assert embed is not None
    assert embed.select("#cfg-sd-num-steps") == []
    assert embed.select("#cfg-sd-prompt") == []


def test_llm_preset_control_present(settings_html):
    """LLM 面板含预设模板下拉与另存按钮。"""
    soup = BeautifulSoup(settings_html, "html.parser")
    llm_panel = soup.select_one("#preset-llm")
    assert llm_panel is not None
    assert llm_panel.select_one("#llm-preset-select") is not None
    assert llm_panel.select_one('[onclick="savePresetTemplate(\'llm\')"]') is not None


def test_vl_preset_control_present(settings_html):
    """VL 面板含预设模板下拉与另存按钮（V2.5.7.2：三领域模板全覆盖）。"""
    soup = BeautifulSoup(settings_html, "html.parser")
    vl_panel = soup.select_one("#preset-vl")
    assert vl_panel is not None
    assert vl_panel.select_one("#vl-preset-select") is not None
    assert vl_panel.select_one('[onclick="savePresetTemplate(\'vl\')"]') is not None


def test_preset_templates_constants(settings_js):
    """settings.js 定义内置模板：LLM / VL / SD 各两套。"""
    assert "const PRESET_TEMPLATES" in settings_js
    assert "id: 'llm-qwen'" in settings_js
    assert "id: 'llm-hy-mt'" in settings_js
    assert "id: 'vl-standard'" in settings_js
    assert "id: 'vl-sfx'" in settings_js
    assert "id: 'sd-bw'" in settings_js
    assert "id: 'sd-color'" in settings_js
    assert "manga_translator_preset_templates" in settings_js


def test_preset_templates_fields_scoped_to_panel(settings_js):
    """模板字段必须在对应面板内存在才会被填充：LLM 模板不应引用右侧翻译 tab 的字段。"""
    # context_size / chunk_strategy 位于右侧翻译 tab，不在 #preset-llm 面板内
    assert "context_size:" not in settings_js.split("const PRESET_TEMPLATES")[1].split("};")[0]
    assert "chunk_strategy:" not in settings_js.split("const PRESET_TEMPLATES")[1].split("};")[0]
    # VL 模板引用的面板字段存在
    assert "vl_recognize_prompt:" in settings_js
    assert "vl_temperature:" in settings_js
    assert "vl_num_predict:" in settings_js
    assert "vl_repeat_penalty:" in settings_js


def test_init_preset_template_controls_binds_three_domains(settings_js):
    """initPresetTemplateControls 循环绑定 llm / vl / sd 三块控件。"""
    assert "['llm', 'vl', 'sd'].forEach(panelType" in settings_js
    # 三领域显示名映射存在（savePresetTemplate 命名提示）
    assert "PRESET_PANEL_NAMES" in settings_js
    assert "vl: 'VL OCR'" in settings_js