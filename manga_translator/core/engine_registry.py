"""OCR / 检测引擎统一注册表与进程级单例缓存。

M5：将分散在 4 处调度点的后端 if-elif 分支与 6 个单例 getter 收敛为
一处注册 + 一处查询的模式。新增后端只需注册一行，无需修改四处调度点。

用法：
    register_engine("paddleocr", factory=...)
    engine = get_engine("paddleocr", config)
    invalidate("paddleocr")  # 强制重建（配置变化时）
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..config import AppConfig

logger = logging.getLogger(__name__)

# ---- 内部状态 ----

_ENGINE_FACTORIES: dict[str, Callable[[AppConfig], Any]] = {}
# 缓存键：(name, config_fingerprint) → instance
# config_fingerprint hash 了影响引擎构造的配置字段，配置变化时自动重建
_ENGINE_INSTANCES: dict[tuple[str, int], Any] = {}
_ENGINE_LOCK = threading.Lock()


# ---- 配置指纹 ----

def _config_fingerprint(config: AppConfig) -> int:
    """生成配置指纹，仅 hash 影响引擎构造的字段。

    字段清单从步骤 1 摸底出的构造参数归纳：
    - paddle_device：影响所有 Paddle* 引擎
    - vl_backend / vl_ollama_url / vl_api_* / qwen_vl_model：影响 QwenVL 引擎
    - effective_models_dir()：影响 PPOCRv6Det 等需要模型路径的引擎
    """
    fields = (
        config.paddle_device,
        config.vl_backend,
        config.vl_ollama_url,
        config.vl_api_base_url,
        config.vl_api_model,
        config.qwen_vl_model,
        config.effective_models_dir(),
    )
    return hash(fields)


# ---- 公开 API ----

def register_engine(name: str, factory: Callable[[AppConfig], Any]) -> None:
    """注册一个引擎工厂函数。

    Args:
        name: 引擎名称（backend 标识符），如 ``"paddleocr"``。
        factory: 接受 ``AppConfig`` 返回引擎实例的可调用对象。
            引擎内部懒加载：__init__ 仅创建 Python 对象，首次调用
            recognize() / detect() 时才加载模型权重。
    """
    if name in _ENGINE_FACTORIES:
        logger.warning("引擎 %s 重复注册，覆盖旧工厂", name)
    _ENGINE_FACTORIES[name] = factory


def get_engine(name: str, config: AppConfig) -> Any:
    """获取或创建引擎实例（线程安全单例）。

    缓存键为 ``(name, config_fingerprint)``。配置指纹变化时（如用户
    修改了推理设备或 API 地址），缓存自动失效，下次调用重建实例。

    Args:
        name: 引擎名称。
        config: 应用配置，用于工厂函数与配置指纹。

    Returns:
        引擎实例。

    Raises:
        ValueError: 未知引擎名称（未注册或已卸载）。
    """
    fp = _config_fingerprint(config)
    key = (name, fp)
    with _ENGINE_LOCK:
        if key not in _ENGINE_INSTANCES:
            factory = _ENGINE_FACTORIES.get(name)
            if factory is None:
                raise ValueError(
                    f"未知引擎: {name}。可用引擎: {list(_ENGINE_FACTORIES)}"
                )
            logger.info("创建引擎实例: %s", name)
            _ENGINE_INSTANCES[key] = factory(config)
        return _ENGINE_INSTANCES[key]


def invalidate(name: str | None = None) -> None:
    """使引擎缓存失效，下次 ``get_engine`` 时重建。

    Args:
        name: 引擎名称。为 ``None`` 时使所有引擎缓存失效。
    """
    with _ENGINE_LOCK:
        if name is None:
            _ENGINE_INSTANCES.clear()
            logger.info("已清除所有引擎缓存")
        else:
            keys_to_delete = [k for k in _ENGINE_INSTANCES if k[0] == name]
            for k in keys_to_delete:
                _ENGINE_INSTANCES.pop(k, None)
            logger.info("已清除引擎缓存: %s", name)


# =============================================================================
# 注册现有后端
# =============================================================================

# 延迟导入引擎类，避免注册时加载模型权重
def _create_detector(config: AppConfig) -> Any:
    from ..core.detector import Detector
    from ..infrastructure.detection import CTDDetectorBackend
    backend = CTDDetectorBackend(
        device=None,  # 自动检测 CUDA/CPU
        input_size=1024,
    )
    return Detector(backend=backend)


def _create_ocr(config: AppConfig) -> Any:
    from ..core.manga_ocr import OCR
    return OCR()


def _map_paddle_device(config: AppConfig) -> str | None:
    """将 AppConfig.paddle_device 映射为引擎构造参数。
    - auto → None（PaddleOCR 3.x 自动检测）
    - gpu → "gpu"
    - cpu → "cpu"
    """
    return None if config.paddle_device == "auto" else config.paddle_device


def _create_paddle_engine(config: AppConfig) -> Any:
    from ..core.paddle_ocr_v4 import PaddleOCREngine
    return PaddleOCREngine(device=_map_paddle_device(config))


def _create_paddle_vl_manga(config: AppConfig) -> Any:
    from ..core.paddle_ocr_vl import PaddleOCRVLEngine
    return PaddleOCRVLEngine(variant="manga")


def _create_ppocrv6(config: AppConfig) -> Any:
    from ..core.paddle_ocr_v6 import PaddleOCRV6Engine
    return PaddleOCRV6Engine(device=_map_paddle_device(config))


def _map_paddle_device_to_onnx(config: AppConfig) -> str:
    """将 AppConfig.paddle_device 映射为 ONNX Runtime device 参数。
    - auto → "auto"
    - gpu → "cuda"
    - cpu → "cpu"
    """
    if config.paddle_device == "gpu":
        return "cuda"
    if config.paddle_device == "cpu":
        return "cpu"
    return "auto"


def _create_ppocr_det(config: AppConfig) -> Any:
    from ..infrastructure.detection import PPOCRv6Det
    models_dir = Path(config.effective_models_dir())
    model_path = (
        models_dir
        / "detection"
        / "PP-OCRv6_medium_det"
        / "PP-OCRv6_medium_det.onnx"
    )
    return PPOCRv6Det(
        str(model_path),
        device=_map_paddle_device_to_onnx(config),
        apply_unclip=False,
    )


def _create_qwen_vl_engine(config: AppConfig, ocr_backend: str) -> Any:
    """根据 ``vl_backend`` 配置创建 QwenVL OCR 引擎（Ollama 或 API 模式）。"""
    if config.vl_backend == "api":
        from ..core.qwen_vl_ocr import OpenAICompatibleVLOCR
        return OpenAICompatibleVLOCR(
            api_key=config.vl_api_key,
            api_base_url=config.vl_api_base_url,
            api_model=config.vl_api_model,
            vl_recognize_prompt=config.vl_recognize_prompt,
            vl_temperature=config.vl_temperature,
            vl_num_predict=config.vl_num_predict,
            vl_repeat_penalty=config.vl_repeat_penalty,
        )

    from ..core.qwen_vl_ocr import QwenVLOCR, get_default_model_for_backend
    model = config.qwen_vl_model.strip() if config.qwen_vl_model else ""
    if not model:
        model = get_default_model_for_backend(ocr_backend)
    return QwenVLOCR(
        ollama_url=config.vl_ollama_url,
        model=model,
        vl_recognize_prompt=config.vl_recognize_prompt,
        vl_temperature=config.vl_temperature,
        vl_num_predict=config.vl_num_predict,
        vl_repeat_penalty=config.vl_repeat_penalty,
    )


def _create_qwen3_vl_4b(config: AppConfig) -> Any:
    return _create_qwen_vl_engine(config, "qwen3_vl_4b")


def _create_qwen3_vl_8b(config: AppConfig) -> Any:
    return _create_qwen_vl_engine(config, "qwen3_vl_8b")


# ---- 执行注册 ----

register_engine("detector", _create_detector)
register_engine("ocr", _create_ocr)
register_engine("paddleocr", _create_paddle_engine)
register_engine("paddleocr_vl_manga", _create_paddle_vl_manga)
register_engine("qwen3_vl_4b", _create_qwen3_vl_4b)
register_engine("qwen3_vl_8b", _create_qwen3_vl_8b)
register_engine("ppocrv6", _create_ppocrv6)
register_engine("ppocr_det", _create_ppocr_det)