"""翻译提示词模板内容与一致性测试。

覆盖 V2.4.4 提示词强化规则：
    - 适当本土化翻译
    - 禁止输出「空」等占位词
    - 译文内嵌 ASCII 双引号必须转义
    - 必须为每个 id 输出一项，不得遗漏
    - 输出必须是完整 JSON 数组，不得截断

同时保证三处默认模板来源一致（core 常量 / AppConfig / Web ConfigResponse），
避免 config 覆盖后旧模板仍生效导致规则漂移。
"""
from __future__ import annotations

from manga_translator.config_schema import AppConfig
from manga_translator.core.translation_base import TRANSLATION_PROMPT_TEMPLATE
from manga_translator.web.schemas import ConfigResponse


def test_prompt_requires_localization():
    """提示词应包含「适当本土化翻译」要求。"""
    assert "适当本土化翻译，译文自然通顺，贴近中文表达习惯" in TRANSLATION_PROMPT_TEMPLATE


def test_prompt_forbids_placeholder():
    """提示词应禁止输出「空」「无」「略」等占位词。"""
    assert "禁止输出「空」「无」「略」等占位词" in TRANSLATION_PROMPT_TEMPLATE


def test_prompt_requires_escaping_quotes():
    """提示词应要求译文内嵌 ASCII 双引号转义为 \\"。"""
    assert '必须转义为 \\"' in TRANSLATION_PROMPT_TEMPLATE


def test_prompt_requires_complete_array():
    """提示词应要求输出完整 JSON 数组并以 ] 结尾。"""
    assert "输出必须是完整 JSON 数组，以 ] 结尾" in TRANSLATION_PROMPT_TEMPLATE


def test_prompt_requires_no_missing_ids():
    """提示词应要求为每个 id 输出且仅输出一项。"""
    assert "必须为输入的每一个 id 输出且仅输出一项，不得遗漏" in TRANSLATION_PROMPT_TEMPLATE


def test_prompt_template_renders_with_context():
    """模板 format 后仍包含规则，且 context_section/payload 占位符可渲染。"""
    rendered = TRANSLATION_PROMPT_TEMPLATE.format(
        context_section="前文摘要：...\n",
        payload='[{"id": "blk_000_000", "text": "こんにちは"}]',
    )
    assert "前文摘要" in rendered
    assert "禁止输出「空」" in rendered
    assert "こんにちは" in rendered


def test_prompt_templates_consistent_across_sources():
    """core 常量 / AppConfig / Web ConfigResponse 三处默认模板必须一致。"""
    assert AppConfig().llm_user_prompt_template == TRANSLATION_PROMPT_TEMPLATE
    web_default = ConfigResponse.model_fields["llm_user_prompt_template"].default
    assert web_default == TRANSLATION_PROMPT_TEMPLATE
