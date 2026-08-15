"""测试路由 prompt 定义。"""
from manga_translator.core.route_prompts import (
    DIALOGUE_PROMPT,
    ROUTE_PARAMS,
    ROUTE_PROMPTS,
    SFX_PROMPT,
)


def test_dialogue_prompt_not_empty():
    """对话 prompt 不应为空。"""
    assert len(DIALOGUE_PROMPT) > 0


def test_sfx_prompt_not_empty():
    """SFX prompt 不应为空。"""
    assert len(SFX_PROMPT) > 0


def test_route_prompts_keys():
    """ROUTE_PROMPTS 应包含 text_bubble 和 text_free 两个键。"""
    assert set(ROUTE_PROMPTS.keys()) == {"text_bubble", "text_free"}


def test_route_prompts_mapping():
    """路由应映射到正确的 prompt。"""
    assert ROUTE_PROMPTS["text_bubble"] == DIALOGUE_PROMPT
    assert ROUTE_PROMPTS["text_free"] == SFX_PROMPT


def test_route_params_keys():
    """ROUTE_PARAMS 应包含两个路由的参数。"""
    assert set(ROUTE_PARAMS.keys()) == {"text_bubble", "text_free"}


def test_route_params_text_bubble_greedy():
    """对话路由应为贪心解码（temperature=0, sample_count=1）。"""
    params = ROUTE_PARAMS["text_bubble"]
    assert params["temperature"] == 0.0
    assert params["sample_count"] == 1


def test_route_params_text_free_sampling():
    """SFX 路由应为采样解码（temperature>0, sample_count=3）。"""
    params = ROUTE_PARAMS["text_free"]
    assert params["temperature"] > 0.0
    assert params["sample_count"] == 3


def test_route_params_has_required_fields():
    """每个路由参数应包含 temperature, num_predict, repeat_penalty, sample_count。"""
    for route, params in ROUTE_PARAMS.items():
        assert "temperature" in params, f"{route} 缺少 temperature"
        assert "num_predict" in params, f"{route} 缺少 num_predict"
        assert "repeat_penalty" in params, f"{route} 缺少 repeat_penalty"
        assert "sample_count" in params, f"{route} 缺少 sample_count"