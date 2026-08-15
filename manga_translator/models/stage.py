"""数据模型：StageSwitch（流水线阶段开关）。

使用 dataclass 而非 pydantic，与 TextBlock / Project 风格保持一致：
domain 层不依赖任何 Web 框架，序列化通过 to_dict / from_dict 显式控制。

web/schemas.py 中的 StageSwitch 是该模型的 Pydantic 版本（字段对齐），
由 Web 路由层负责两者间的转换，避免 domain 反向依赖接口层。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

# 流水线阶段 key 常量：作为 stage_switches / pause_after 字典的键。
# 与 web/schemas.StageSwitch 的 key 保持一致，便于跨层透传。
STAGE_KEY_EXTRACT = "extract"
STAGE_KEY_TRANSLATE = "translate"
STAGE_KEY_CORRECT = "correct"  # V2.1.9：AI 校正
STAGE_KEY_EMBED = "embed"
STAGE_KEY_EXPORT = "export"

# 所有合法的阶段 key，用于校验 stage_switches 字典索引
KNOWN_STAGE_KEYS = frozenset({
    STAGE_KEY_EXTRACT,
    STAGE_KEY_TRANSLATE,
    STAGE_KEY_CORRECT,
    STAGE_KEY_EMBED,
    STAGE_KEY_EXPORT,
})


@dataclass
class StageSwitch:
    """单个流水线阶段的开关配置。

    - enabled=False 时该阶段被跳过（如 translate 关闭则原文作为译文直接进入嵌字）
    - pause_after=True 时该阶段完成后流水线暂停，等待人工校正再继续

    持久化到 project.json 作为项目级默认开关；批量启动请求中可覆盖该默认值，
    从而支持「同一项目不同次执行使用不同开关」的临时性需求。
    """

    enabled: bool = True
    pause_after: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> StageSwitch:
        """从 dict 反序列化，兼容旧 project.json 缺失该字段的情况。

        传入 None 或空 dict 时返回默认值（enabled=True / pause_after=False），
        保证旧项目加载后行为与「全阶段启用、无暂停」一致。
        """
        if not data:
            return cls()
        return cls(
            enabled=data.get("enabled", True),
            pause_after=data.get("pause_after", False),
        )
