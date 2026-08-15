"""Qwen3-VL OCR 后端：整图检测+识别一体化（通过 Ollama 调用）。

V2.0.4.4：用户下载 Huihui-Qwen3-VL-4B-Instruct-abliterated 模型，
希望让 VLM 独立完成检测+识别（不走 comic-text-detector），用于对比效果。

V2.0.4.7：qwen3_vl_* 后端改为混合模式（comic-text-detector 检测 + Qwen3-VL 识别），
新增 recognize(crop_image) 方法供 _extract_image_hybrid 逐块识别调用。
detect_and_recognize（整图检测+识别）保留为备选方案，主流程不再调用。

工作流程（V2.0.4.7 混合模式）：
1. comic-text-detector 检测 bbox + mask
2. 对每个 bbox 扩边裁剪 → recognize(crop) 识别文字
3. 识别为空 → 回退 manga-ocr（与其他 VL 后端一致）

整图模式（detect_and_recognize，备选）：
1. 将整张漫画图 base64 编码，作为 vision 输入
2. prompt 要求模型输出 JSON 数组：[{"bbox": [x1,y1,x2,y2], "text": "..."}]
3. 解析 JSON，构造 TextRegion-like 结果

注意：混合模式下 mask 来自 comic-text-detector（与 manga_ocr 后端一致）；
整图模式下不输出 mask，填回时用 bbox + fill_expand_ratio 作为范围。
"""
from __future__ import annotations

import base64
import io
import json
import logging
import re
from collections import Counter
from dataclasses import dataclass
from typing import Protocol

import httpx
from PIL import Image

from ..exceptions import OCRError
from .japanese_validator import (
    ValidationResult,
    validate_japanese,
)
from .route_prompts import (
    DIALOGUE_PROMPT,
    ROUTE_PARAMS,
    ROUTE_PROMPTS,
    SFX_PROMPT,
)

logger = logging.getLogger(__name__)


# V2.0.4.5：OCR 后端 → 默认 Ollama 模型名映射
# qwen_vl_model 配置为空时，由 ocr_backend 自动绑定默认模型
# 高级用户可在 config.toml 的 qwen_vl_model 覆盖
# V2.0.4.5+：8B 改用官方 huihui_ai/qwen3-vl-abliterated:8b（自建 8B 复用 4B 投影器维度不匹配）
_QWEN_VL_DEFAULT_MODELS: dict[str, str] = {
    "qwen3_vl_4b": "feadxus/Huihui-Qwen3-VL-4B-Instruct-abliterated:Q6_K",
    "qwen3_vl_8b": "huihui_ai/qwen3-vl-abliterated:8b",
}


def get_default_model_for_backend(ocr_backend: str) -> str:
    """V2.0.4.5：根据 OCR 后端名返回默认 Ollama 模型名。

    Args:
        ocr_backend: OCR 后端名（qwen3_vl_4b / qwen3_vl_8b）

    Returns:
        默认模型名；未知后端回退到 4B 模型
    """
    return _QWEN_VL_DEFAULT_MODELS.get(ocr_backend, _QWEN_VL_DEFAULT_MODELS["qwen3_vl_4b"])


class VLOCREngine(Protocol):
    """VL OCR 引擎协议（V2.3.0）。

    QwenVLOCR（Ollama 模式）和 OpenAICompatibleVLOCR（API 模式）均实现此协议。
    pipeline/extract.py 通过此协议调用 recognize_fn，不关心具体后端实现。

    实现类只需提供 recognize(crop) -> str 方法。
    """

    def recognize(self, crop: Image.Image) -> str:
        """对裁剪文字区域识别文字，返回纯文字字符串（无文字返回空字符串）。"""
        ...


@dataclass(frozen=True)
class QwenVLResult:
    """Qwen3-VL 检测+识别结果。"""

    bbox: tuple[int, int, int, int]  # (x1, y1, x2, y2) 像素坐标
    text: str
    orientation: str = "horizontal"  # 默认横排，由 extract 层根据 bbox 长宽比修正


@dataclass(frozen=True)
class RoutedRecognitionResult:
    """路由识别结果（V2.2.0）。

    Attributes:
        text: 最终识别文字（校验通过且清理后的文字，校验失败为 "[UNCLEAR]"）
        text_type: 文字类型，"dialogue" 或 "sfx"
        confidence: 置信度 0.0~1.0
                    - 对话路由：1.0（单次识别，校验通过）
                    - SFX 路由：3 次投票一致率
                    - 校验失败：0.0
        valid: 是否通过日文校验
    """
    text: str
    text_type: str  # "dialogue" | "sfx"
    confidence: float
    valid: bool


class QwenVLOCR:
    """Qwen3-VL 视觉语言模型 OCR 后端（通过 Ollama /api/chat 调用）。

    整图检测+识别一体化：不走 comic-text-detector，直接让 VLM 输出 bbox + text。
    """

    # V2.0.4.6：prompt 从静态类属性改为动态方法，注入图片尺寸提升 bbox 精度
    # 核心改进：告知模型图片尺寸避免归一化坐标、要求先观察四条边界再输出、强调紧贴文字
    @staticmethod
    def _build_prompt(img_w: int, img_h: int) -> str:
        """V2.0.4.6：动态构造 prompt，注入图片尺寸以提升 bbox 坐标准确度。

        旧版 prompt 未告知图片尺寸，模型可能输出归一化坐标（0-1）或位置完全错乱。
        新版明确图片像素尺寸范围，并要求模型先观察文字区域四条边界再输出坐标。
        """
        return (
            f"图片尺寸：宽 {img_w} 像素 × 高 {img_h} 像素。\n"
            "请仔细观察这张漫画图片，找出所有文字区域（包括对白气泡、旁白、拟声词等）。\n\n"
            "任务要求：\n"
            "1. 对每个独立的文字区域，输出其外接边界框 [x1, y1, x2, y2] 和该区域内的全部文字\n"
            f"2. 坐标是像素值，范围：x∈[0, {img_w}]，y∈[0, {img_h}]（不是 0-1 归一化小数）\n"
            "3. (x1,y1) 是文字区域左上角像素坐标，(x2,y2) 是右下角像素坐标\n"
            "4. bbox 必须紧贴文字边界，刚好包围所有文字像素，不要包含过多空白或气泡边框\n\n"
            "输出格式（只输出 JSON 数组，不要任何其他内容）：\n"
            '[{"bbox": [x1, y1, x2, y2], "text": "识别到的文字"}, ...]\n\n'
            "注意事项：\n"
            "1. 坐标必须是整数像素值，不要输出 0-1 的小数（归一化坐标）\n"
            "2. 先观察每个文字区域的四条边界（上、下、左、右各到哪个像素位置），再输出坐标\n"
            "3. 同一气泡内的多行文字合并为一条 text（用换行符分隔）\n"
            "4. 文字内容保持原文（日文/中文/英文），不要翻译\n"
            "5. 如果图片中没有文字，输出空数组 []"
        )

    def __init__(
        self,
        ollama_url: str = "http://localhost:11434",
        model: str = "feadxus/Huihui-Qwen3-VL-4B-Instruct-abliterated:Q6_K",
        timeout: float = 120.0,
        # V2.1.0：VL OCR 预设参数
        vl_recognize_prompt: str = "",
        vl_temperature: float = 0.0,
        vl_num_predict: int = 512,
        vl_repeat_penalty: float = 1.3,
    ):
        """初始化 Qwen3-VL OCR 后端。

        Args:
            ollama_url: Ollama 服务地址
            model: Ollama 中已注册的 vision 模型名
                V2.0.4.5：通常由 get_default_model_for_backend(ocr_backend) 推导，
                高级用户可在 config.toml 的 qwen_vl_model 覆盖
            timeout: HTTP 请求超时秒数（整图 VLM 推理较慢，默认 120s）
            vl_recognize_prompt: VL 识别提示词，空字符串使用内置默认（V2.1.0）
            vl_temperature: VL 识别温度（V2.1.0）
            vl_num_predict: VL 识别最大输出 token 数（V2.1.0）
            vl_repeat_penalty: VL 识别重复惩罚系数（V2.1.0）
        """
        self._url = ollama_url.rstrip("/")
        self._model = model
        self._timeout = timeout
        self._client: httpx.Client | None = None
        # V2.1.0：VL OCR 预设参数
        # 空字符串使用内置默认（_RECOGNIZE_PROMPT），非空时覆盖
        self._vl_recognize_prompt = vl_recognize_prompt or self._RECOGNIZE_PROMPT
        self._vl_temperature = vl_temperature
        self._vl_num_predict = vl_num_predict
        self._vl_repeat_penalty = vl_repeat_penalty

    def _ensure_client(self) -> httpx.Client:
        """懒加载 HTTP 客户端。"""
        if self._client is None:
            self._client = httpx.Client(timeout=self._timeout)
        return self._client

    def detect_and_recognize(self, img: Image.Image) -> list[QwenVLResult]:
        """整图检测+识别，返回所有文字块。

        Args:
            img: PIL Image（RGB）

        Returns:
            文字块列表，每项含 bbox + text + orientation

        Raises:
            OCRError: Ollama 连接失败 / 响应解析失败
        """
        img_w, img_h = img.size
        logger.info(
            "QwenVLOCR 整图检测+识别：model=%s, 图片尺寸=%dx%d",
            self._model, img_w, img_h,
        )

        # 图片转 base64
        buf = io.BytesIO()
        img_to_save = img.convert("RGB") if img.mode != "RGB" else img
        img_to_save.save(buf, format="JPEG", quality=95)
        img_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        body = {
            "model": self._model,
            "messages": [
                {
                    "role": "user",
                    "content": self._build_prompt(img_w, img_h),
                    "images": [img_b64],
                }
            ],
            "stream": False,
            "think": False,
            # V2.0.4.6：format=json 强制 Ollama 返回合法 JSON，避免模型输出说明文字干扰解析
            "format": "json",
            "options": {
                # V2.0.4.6：temperature 0.1→0，提升坐标输出的确定性（bbox 精度优先于多样性）
                "temperature": 0,
                "num_predict": 4096,
            },
        }

        try:
            resp = self._ensure_client().post(
                f"{self._url}/api/chat",
                json=body,
            )
        except httpx.ConnectError as e:
            raise OCRError(
                f"无法连接 Ollama 服务 {self._url}。请确认 Ollama 已启动。详情: {e}"
            ) from e
        except httpx.TimeoutException as e:
            raise OCRError(f"Ollama 请求超时（{self._timeout}s）: {e}") from e
        except httpx.HTTPError as e:
            raise OCRError(f"Ollama HTTP 错误: {e}") from e

        if resp.status_code != 200:
            raise OCRError(
                f"Ollama /api/chat 返回非 200 状态: {resp.status_code} {resp.text[:300]}"
            )

        try:
            data = resp.json()
        except json.JSONDecodeError as e:
            raise OCRError(f"Ollama 返回非 JSON: {e}") from e

        content = data.get("message", {}).get("content", "")
        if not content:
            raise OCRError(
                f"Ollama 返回空 content: done_reason={data.get('done_reason')}, "
                f"eval_count={data.get('eval_count')}"
            )

        logger.info(
            "QwenVLOCR 响应：eval_count=%s, done_reason=%s, content_len=%d",
            data.get("eval_count"),
            data.get("done_reason"),
            len(content),
        )

        return self._parse_response(content, img_w, img_h)

    # V2.0.4.8：极简化 prompt，避免模型困惑导致重复输出
    # 旧版 4 条要求过于啰嗦，模型易陷入 self-reinforcing loop（如"あぁぁぁ..."）
    _RECOGNIZE_PROMPT = (
        "识别图中文字，保持原文不翻译。"
        "仅输出文字，多行用换行分隔，无文字输出空行。"
    )

    def recognize(self, crop: Image.Image) -> str:
        """V2.0.4.7：对单个裁剪文字区域识别文字（混合模式用）。

        与 paddleocr_vl_manga 的 recognize 方法签名一致，
        供 _extract_image_hybrid 作为 recognize_fn 调用。

        V2.2.0：重构为调用 _recognize_single()，行为不变。

        Args:
            crop: PIL Image（已裁剪的文字区域，可能带扩边上下文）

        Returns:
            识别的文字字符串；无文字返回空字符串

        Raises:
            OCRError: Ollama 连接失败 / 响应异常
        """
        return self._recognize_single(
            crop,
            prompt=self._vl_recognize_prompt or self._RECOGNIZE_PROMPT,
            temperature=self._vl_temperature,
            num_predict=self._vl_num_predict,
            repeat_penalty=self._vl_repeat_penalty,
        )

    def _recognize_single(
        self,
        crop: Image.Image,
        prompt: str,
        temperature: float,
        num_predict: int,
        repeat_penalty: float,
    ) -> str:
        """单次识别（内部方法，供 recognize 和 recognize_with_route 复用）。

        与 recognize() 的区别：prompt 和采样参数可自定义。
        """
        img_w, img_h = crop.size
        logger.debug(
            "QwenVLOCR _recognize_single：model=%s, 裁剪图尺寸=%dx%d",
            self._model, img_w, img_h,
        )

        buf = io.BytesIO()
        img_to_save = crop.convert("RGB") if crop.mode != "RGB" else crop
        img_to_save.save(buf, format="JPEG", quality=95)
        img_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        body = {
            "model": self._model,
            "messages": [
                {
                    "role": "user",
                    "content": prompt,
                    "images": [img_b64],
                }
            ],
            "stream": False,
            "think": False,
            "options": {
                "temperature": temperature,
                "num_predict": num_predict,
                "repeat_penalty": repeat_penalty,
            },
        }

        try:
            resp = self._ensure_client().post(
                f"{self._url}/api/chat",
                json=body,
            )
        except httpx.ConnectError as e:
            raise OCRError(
                f"无法连接 Ollama 服务 {self._url}。请确认 Ollama 已启动。详情: {e}"
            ) from e
        except httpx.TimeoutException as e:
            raise OCRError(f"Ollama 请求超时（{self._timeout}s）: {e}") from e
        except httpx.HTTPError as e:
            raise OCRError(f"Ollama HTTP 错误: {e}") from e

        if resp.status_code != 200:
            raise OCRError(
                f"Ollama /api/chat 返回非 200 状态: {resp.status_code} {resp.text[:300]}"
            )

        try:
            data = resp.json()
        except json.JSONDecodeError as e:
            raise OCRError(f"Ollama 返回非 JSON: {e}") from e

        content = data.get("message", {}).get("content", "")
        if not content:
            logger.warning(
                "QwenVLOCR _recognize_single 返回空 content: done_reason=%s, eval_count=%s",
                data.get("done_reason"), data.get("eval_count"),
            )
            return ""

        text = self._clean_recognize_text(content)
        logger.debug(
            "QwenVLOCR _recognize_single 完成：eval_count=%s, text_len=%d",
            data.get("eval_count"), len(text),
        )
        return text

    def recognize_with_route(
        self,
        crop: Image.Image,
        route: str,
    ) -> RoutedRecognitionResult:
        """按路由策略识别文字（V2.2.0 新流程用）。

        根据 BubbleDetector 的 label 分类，使用不同 prompt + 采样参数：
        - text_bubble → DIALOGUE_PROMPT, temp=0, 贪心, 1 次
        - text_free  → SFX_PROMPT, temp=0.6, 采样 3 次投票

        识别后自动调用 validate_japanese() 校验。

        Args:
            crop: PIL Image（已裁剪的文字区域，通常是 make_clean_crop 的输出）
            route: 路由标签，"text_bubble" 或 "text_free"

        Returns:
            RoutedRecognitionResult，校验失败时 text="[UNCLEAR]", confidence=0.0

        Raises:
            OCRError: Ollama 连接失败 / 响应异常
            ValueError: route 不是 "text_bubble" 或 "text_free"
        """
        # 1. 参数校验
        if route not in ("text_bubble", "text_free"):
            raise ValueError(f"未知路由: {route}，期望 'text_bubble' 或 'text_free'")

        prompt = ROUTE_PROMPTS[route]
        params = ROUTE_PARAMS[route]
        sample_count: int = params["sample_count"]  # type: ignore[assignment]
        text_type = "dialogue" if route == "text_bubble" else "sfx"

        # 2. 采样识别
        results: list[str] = []
        for _ in range(sample_count):
            text = self._recognize_single(
                crop,
                prompt=prompt,
                temperature=params["temperature"],
                num_predict=params["num_predict"],
                repeat_penalty=params["repeat_penalty"],
            )
            results.append(text)

        # 3. 投票/选择
        if sample_count == 1:
            best_text = results[0]
            confidence = 1.0
        else:
            counter = Counter(results)
            best_text, count = counter.most_common(1)[0]
            confidence = count / sample_count

        # 4. 日文校验
        validation = validate_japanese(best_text, route=route)
        if not validation.valid:
            return RoutedRecognitionResult(
                text="[UNCLEAR]",
                text_type=text_type,
                confidence=0.0,
                valid=False,
            )

        return RoutedRecognitionResult(
            text=validation.text,
            text_type=text_type,
            confidence=confidence,
            valid=True,
        )

    @staticmethod
    def _clean_recognize_text(content: str) -> str:
        """V2.0.4.7：清理 recognize 响应，提取纯文字。

        模型偶尔会输出以下格式（即使 prompt 要求纯文字）：
        - ```json\n"文字"\n```（JSON 字符串包裹）
        - ```\n文字\n```（代码块包裹）
        - "文字"（引号包裹）
        - 前后多余空白
        - V2.0.4.8：连续重复字符（如"あぁぁぁ..."几百次），需截断

        策略：先去代码块，再去引号，再截断连续重复字符，最后 strip。
        """
        text = content.strip()

        # 去掉 ```json ... ``` 或 ``` ... ``` 包裹
        code_match = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
        if code_match:
            text = code_match.group(1).strip()

        # 去掉首尾引号（"..." 或 '...'）
        if len(text) >= 2 and text[0] in ('"', "'") and text[-1] == text[0]:
            text = text[1:-1]

        # V2.0.4.8：截断连续重复字符（>15 次截断到 15 次）
        # 模型抽风时可能输出"あぁぁぁ..."几百次，原文实际仅 20 字
        # 只截断不丢弃：保留前 15 个重复字符（够识别，不触发 manga-ocr 回退）
        text = QwenVLOCR._truncate_repeated_chars(text, max_repeat=15)

        return text

    @staticmethod
    def _truncate_repeated_chars(text: str, max_repeat: int = 15) -> str:
        """V2.0.4.8：截断连续重复字符。

        检测同一字符连续出现 > max_repeat 次的模式，截断到 max_repeat 次。
        - "あぁぁぁ...（100 个）" → "あ" + "ぁ" * 15
        - 正常文字（如"ハハハ"笑声）不受影响（3 < 15）
        - 换行符重复也截断（避免 100 个空行）

        Args:
            text: 原始文本
            max_repeat: 单字符最大连续重复次数，超过则截断

        Returns:
            截断后的文本
        """
        # (.) 匹配任意字符（含换行，需 re.DOTALL），\1{max_repeat,} 匹配该字符再重复 max_repeat 次以上
        # 替换为该字符重复 max_repeat 次
        pattern = re.compile(rf"(.)\1{{{max_repeat},}}", re.DOTALL)
        return pattern.sub(r"\1" * max_repeat, text)

    def _parse_response(
        self,
        content: str,
        img_w: int,
        img_h: int,
    ) -> list[QwenVLResult]:
        """解析 VLM 输出的 JSON 数组为 QwenVLResult 列表。

        容错处理：
        - 提取 JSON 数组（模型可能在 JSON 前后输出说明文字）
        - clamp bbox 到图片边界
        - 过滤无效 bbox（宽或高 <= 0）
        - 过滤空 text
        """
        # 尝试提取 JSON 数组（模型可能输出 ```json ... ``` 包裹）
        json_str = self._extract_json_array(content)
        if json_str is None:
            logger.warning("QwenVLOCR 响应未找到 JSON 数组，原始内容: %s", content[:500])
            return []

        try:
            items = json.loads(json_str)
        except json.JSONDecodeError as e:
            logger.warning("QwenVLOCR JSON 解析失败: %s，原始: %s", e, json_str[:500])
            return []

        if not isinstance(items, list):
            logger.warning("QwenVLOCR 响应非 JSON 数组: %s", type(items).__name__)
            return []

        results: list[QwenVLResult] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            bbox_raw = item.get("bbox")
            text = item.get("text", "")
            if not isinstance(bbox_raw, (list, tuple)) or len(bbox_raw) != 4:
                continue
            if not isinstance(text, str) or not text.strip():
                continue

            try:
                x1, y1, x2, y2 = [int(v) for v in bbox_raw]
            except (ValueError, TypeError):
                continue

            # clamp 到图片边界
            x1 = max(0, min(x1, img_w))
            y1 = max(0, min(y1, img_h))
            x2 = max(0, min(x2, img_w))
            y2 = max(0, min(y2, img_h))

            # 确保 x1<x2, y1<y2
            if x1 > x2:
                x1, x2 = x2, x1
            if y1 > y2:
                y1, y2 = y2, y1

            # 过滤无效或过小 bbox
            # V2.0.4.6：宽度或高度 < 3 像素的 bbox 视为 VLM 误报（噪声/小点），
            # 旧版仅过滤 <=0，仍会残留 1-2 像素的误报小框
            if x2 - x1 < 3 or y2 - y1 < 3:
                continue

            # 启发式方向判断（与 detector.py 一致）
            w = x2 - x1
            h = y2 - y1
            orientation = "vertical" if h > w * 1.2 else "horizontal"

            results.append(QwenVLResult(
                bbox=(x1, y1, x2, y2),
                text=text.strip(),
                orientation=orientation,
            ))

        logger.info("QwenVLOCR 解析完成：%d 个文字块", len(results))
        return results

    @staticmethod
    def _extract_json_array(content: str) -> str | None:
        """从模型输出中提取 JSON 数组字符串。

        模型可能输出：
        1. 纯 JSON 数组：[...]
        2. ```json ... ``` 包裹
        3. 前后有说明文字
        """
        # 先尝试找 ```json ... ``` 块
        match = re.search(r"```(?:json)?\s*(\[.*?\])\s*```", content, re.DOTALL)
        if match:
            return match.group(1)

        # 找第一个 [ 到最后一个 ]（处理 JSON 数组前后有文字的情况）
        first = content.find("[")
        last = content.rfind("]")
        if first != -1 and last != -1 and last > first:
            return content[first:last + 1]

        return None

    def close(self) -> None:
        """关闭 HTTP 客户端。"""
        if self._client is not None:
            self._client.close()
            self._client = None


class OpenAICompatibleVLOCR:
    """OpenAI 兼容 API VL OCR 后端（V2.3.0）。

    通过 /v1/chat/completions 调用支持 vision 的 OpenAI 兼容 API
    （如 Qwen-VL DashScope、OpenAI GPT-4o、Gemini OpenAI 兼容层等）。

    与 QwenVLOCR 的区别：
    - 网络协议：OpenAI /v1/chat/completions（非 Ollama /api/chat）
    - 图片传输：data URL（data:image/jpeg;base64,...）而非 Ollama images 字段
    - 消息格式：content 为数组 [{type:text}, {type:image_url}]，非纯字符串
    - 认证：Authorization: Bearer <api_key>
    - repeat_penalty：OpenAI API 不支持此参数，API 模式下忽略（仅 Ollama 模式生效）
    - num_predict：映射为 OpenAI max_tokens

    recognize(crop) 签名与 QwenVLOCR.recognize 完全一致，供 extract.py 作为 recognize_fn 回调。
    """

    # OpenAI 兼容接口端点
    _CHAT_ENDPOINT = "/chat/completions"
    _MODELS_ENDPOINT = "/models"

    # 复用 QwenVLOCR 的默认识别提示词与文本清理逻辑
    _DEFAULT_RECOGNIZE_PROMPT = QwenVLOCR._RECOGNIZE_PROMPT

    def __init__(
        self,
        api_key: str,
        api_base_url: str,
        api_model: str,
        timeout: float = 120.0,
        vl_recognize_prompt: str = "",
        vl_temperature: float = 0.0,
        vl_num_predict: int = 512,
        vl_repeat_penalty: float = 1.3,
        health_check_timeout: float = 5.0,
    ):
        """初始化 OpenAI 兼容 VL OCR 后端。

        Args:
            api_key: API Key（必填，空字符串时调用会抛 OCRError）
            api_base_url: API 基础地址（如 https://dashscope.aliyuncs.com/compatible-mode/v1）
            api_model: 模型名（如 qwen-vl-max、gpt-4o）
            timeout: 识别请求超时秒数（VL 推理较慢，默认 120s）
            vl_recognize_prompt: VL 识别提示词，空字符串使用内置默认
            vl_temperature: VL 识别温度（映射为 OpenAI temperature）
            vl_num_predict: VL 识别最大输出 token 数（映射为 OpenAI max_tokens）
            vl_repeat_penalty: 重复惩罚系数（OpenAI API 不支持，API 模式忽略，仅日志记录）
            health_check_timeout: 健康检查请求超时秒数
        """
        if not api_base_url:
            raise OCRError("VL API 模式必须配置 api_base_url")
        self._api_key = api_key
        self._base_url = api_base_url.rstrip("/")
        self._model = api_model
        self._timeout = timeout
        self._health_check_timeout = health_check_timeout
        self._client: httpx.Client | None = None
        # VL OCR 预设参数
        self._vl_recognize_prompt = vl_recognize_prompt or self._DEFAULT_RECOGNIZE_PROMPT
        self._vl_temperature = vl_temperature
        self._vl_num_predict = vl_num_predict
        self._vl_repeat_penalty = vl_repeat_penalty  # API 模式忽略，保留供日志

    def _ensure_client(self) -> httpx.Client:
        """懒加载 HTTP 客户端，带 Authorization 头。"""
        if self._client is None:
            headers: dict[str, str] = {}
            if self._api_key:
                headers["Authorization"] = f"Bearer {self._api_key}"
            self._client = httpx.Client(
                base_url=self._base_url,
                timeout=self._timeout,
                headers=headers,
            )
        return self._client

    def recognize(self, crop: Image.Image) -> str:
        """对单个裁剪文字区域识别文字（与 QwenVLOCR.recognize 签名一致）。

        Args:
            crop: PIL Image（已裁剪的文字区域，可能带扩边上下文）

        Returns:
            识别的文字字符串；无文字返回空字符串

        Raises:
            OCRError: API 连接失败 / 响应异常 / API Key 未配置
        """
        if not self._api_key:
            raise OCRError("VL API 模式 API Key 未配置")
        if not self._model:
            raise OCRError("VL API 模式模型名未配置")

        img_w, img_h = crop.size
        logger.debug(
            "OpenAICompatibleVLOCR recognize：model=%s, 裁剪图尺寸=%dx%d",
            self._model, img_w, img_h,
        )

        # PIL Image → base64 data URL
        buf = io.BytesIO()
        img_to_save = crop.convert("RGB") if crop.mode != "RGB" else crop
        img_to_save.save(buf, format="JPEG", quality=95)
        img_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        data_url = f"data:image/jpeg;base64,{img_b64}"

        # OpenAI Vision 消息格式：content 为数组
        body = {
            "model": self._model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": self._vl_recognize_prompt},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                }
            ],
            "temperature": self._vl_temperature,
            "max_tokens": self._vl_num_predict,
        }

        try:
            resp = self._ensure_client().post(self._CHAT_ENDPOINT, json=body)
        except httpx.ConnectError as e:
            raise OCRError(
                f"无法连接 VL API 服务 {self._base_url}。详情: {e}"
            ) from e
        except httpx.TimeoutException as e:
            raise OCRError(f"VL API 请求超时（{self._timeout}s）: {e}") from e
        except httpx.HTTPError as e:
            raise OCRError(f"VL API HTTP 错误: {e}") from e

        if resp.status_code != 200:
            raise OCRError(
                f"VL API /chat/completions 返回非 200 状态: "
                f"{resp.status_code} {resp.text[:300]}"
            )

        try:
            data = resp.json()
        except json.JSONDecodeError as e:
            raise OCRError(f"VL API 返回非 JSON: {e}") from e

        choices = data.get("choices", [])
        if not choices:
            logger.warning("VL API 返回 choices 为空: %s", data)
            return ""

        content = choices[0].get("message", {}).get("content", "")
        if not content:
            logger.warning("VL API 返回空 content")
            return ""

        # 复用 QwenVLOCR 的文本清理逻辑（去代码块/引号/截断重复字符）
        text = QwenVLOCR._clean_recognize_text(content)
        logger.debug(
            "OpenAICompatibleVLOCR recognize 完成：text_len=%d", len(text),
        )
        return text

    def health_check(self) -> bool:
        """检查 VL API 服务是否可达。

        调用 GET /v1/models，返回 200 即认为连通。
        不验证模型是否支持 vision（OpenAI /models 不返回能力信息）。
        """
        if not self._api_key:
            return False
        try:
            resp = self._ensure_client().get(
                self._MODELS_ENDPOINT, timeout=self._health_check_timeout
            )
            return resp.status_code == 200
        except (httpx.ConnectError, httpx.TimeoutException, httpx.HTTPError) as e:
            logger.warning("VL API 不可达: %s", e)
            return False

    def close(self) -> None:
        """关闭 HTTP 客户端。"""
        if self._client is not None:
            self._client.close()
            self._client = None
