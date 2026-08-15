"""V2.2.0 路由识别 prompt 定义。

新流程根据 BubbleDetector 的 label 分类，使用不同 prompt 策略：
- text_bubble（气泡内文字）：贪心解码，0 温度，单次识别
- text_free（气泡外文字/特效字）：温度 0.6，采样 3 次投票
"""
from __future__ import annotations

# 对话气泡内文字：严格识别，不翻译，保留换行
DIALOGUE_PROMPT = (
    "识别图中气泡内的文字，保持原文不翻译。"
    "仅输出文字内容，多行用换行分隔。"
    "如果图中没有文字，输出空行。"
)

# 气泡外文字/特效字（SFX）：识别象声词、拟声词、拟态词
SFX_PROMPT = (
    "识别图中的文字（通常是象声词、拟声词或特效字），保持原文不翻译。"
    "仅输出文字内容。如果是艺术化变形的文字，尽量辨认。"
    "如果图中没有文字，输出空行。"
)

# 路由 → prompt 映射
ROUTE_PROMPTS: dict[str, str] = {
    "text_bubble": DIALOGUE_PROMPT,
    "text_free": SFX_PROMPT,
}

# 路由 → 采样参数映射
# text_bubble: 贪心（temperature=0），单次
# text_free:  采样（temperature=0.6），3 次投票
ROUTE_PARAMS: dict[str, dict[str, float | int]] = {
    "text_bubble": {
        "temperature": 0.0,
        "num_predict": 512,
        "repeat_penalty": 1.3,
        "sample_count": 1,
    },
    "text_free": {
        "temperature": 0.6,
        "num_predict": 256,
        "repeat_penalty": 1.3,
        "sample_count": 3,
    },
}