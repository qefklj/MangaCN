"""StageSwitch 数据模型单元测试。

参照 tests/models/test_project.py 的测试风格：
纯函数测试，无外部依赖，不创建临时文件。
"""
from __future__ import annotations

from manga_translator.models.stage import (
    KNOWN_STAGE_KEYS,
    STAGE_KEY_CORRECT,
    STAGE_KEY_EMBED,
    STAGE_KEY_EXPORT,
    STAGE_KEY_EXTRACT,
    STAGE_KEY_TRANSLATE,
    StageSwitch,
)


class TestStageSwitchDefaults:
    """StageSwitch 默认值。"""

    def test_default_enabled_true(self):
        """默认 enabled=True。"""
        sw = StageSwitch()
        assert sw.enabled is True

    def test_default_pause_after_false(self):
        """默认 pause_after=False。"""
        sw = StageSwitch()
        assert sw.pause_after is False


class TestStageSwitchCustom:
    """StageSwitch 自定义值。"""

    def test_disabled(self):
        """enabled=False。"""
        sw = StageSwitch(enabled=False)
        assert sw.enabled is False

    def test_pause_after_true(self):
        """pause_after=True。"""
        sw = StageSwitch(pause_after=True)
        assert sw.pause_after is True

    def test_both_custom(self):
        """同时设置 enabled=False、pause_after=True。"""
        sw = StageSwitch(enabled=False, pause_after=True)
        assert sw.enabled is False
        assert sw.pause_after is True


class TestStageSwitchSerialization:
    """StageSwitch 序列化/反序列化。"""

    def test_to_dict_default(self):
        """默认值 to_dict。"""
        sw = StageSwitch()
        d = sw.to_dict()
        assert d == {"enabled": True, "pause_after": False}

    def test_to_dict_custom(self):
        """自定义值 to_dict。"""
        sw = StageSwitch(enabled=False, pause_after=True)
        d = sw.to_dict()
        assert d == {"enabled": False, "pause_after": True}

    def test_from_dict_none(self):
        """from_dict(None) 返回默认值。"""
        sw = StageSwitch.from_dict(None)
        assert sw.enabled is True
        assert sw.pause_after is False

    def test_from_dict_empty(self):
        """from_dict({}) 返回默认值。"""
        sw = StageSwitch.from_dict({})
        assert sw.enabled is True
        assert sw.pause_after is False

    def test_from_dict_partial(self):
        """from_dict 只传 enabled=False 时 pause_after 用默认值。"""
        sw = StageSwitch.from_dict({"enabled": False})
        assert sw.enabled is False
        assert sw.pause_after is False

    def test_from_dict_full(self):
        """from_dict 完整字段。"""
        sw = StageSwitch.from_dict({"enabled": False, "pause_after": True})
        assert sw.enabled is False
        assert sw.pause_after is True

    def test_roundtrip(self):
        """to_dict → from_dict 往返一致。"""
        original = StageSwitch(enabled=False, pause_after=True)
        restored = StageSwitch.from_dict(original.to_dict())
        assert restored.enabled == original.enabled
        assert restored.pause_after == original.pause_after


class TestStageKeyConstants:
    """阶段 key 常量。"""

    def test_all_keys_in_known_set(self):
        """所有阶段 key 都在 KNOWN_STAGE_KEYS 中。"""
        all_keys = {
            STAGE_KEY_EXTRACT,
            STAGE_KEY_TRANSLATE,
            STAGE_KEY_CORRECT,
            STAGE_KEY_EMBED,
            STAGE_KEY_EXPORT,
        }
        assert all_keys == KNOWN_STAGE_KEYS

    def test_known_keys_frozen(self):
        """KNOWN_STAGE_KEYS 为 frozenset，不可变。"""
        assert isinstance(KNOWN_STAGE_KEYS, frozenset)