"""修复后端工厂：按名称创建实例。

已注册四个后端：white / lama_mpe / lama_large / big_lama_manga。
调用方传入配置中选择的名称 + 构造 kwargs（models_dir / device），工厂返回对应实例。

设计要点：
    - 使用函数注册表 + 懒导入（函数内 import 子模块），避免未安装
      onnxruntime / torch 的用户在 `import` 工厂时报错。
    - white 后端无构造参数，工厂内 _create_white 吞掉 kwargs，保证
      上层 embed.py 可以统一 `create_inpainter(name, models_dir=..., device=...)`
      而无需按 name 分支判断。
    - V1.16：非 white 后端在 fill() 中首次下载模型，若下载失败（国内网络
      不通 HuggingFace）自动回退到 WhiteFillInpainter，避免整个嵌字阶段崩溃。
"""
from __future__ import annotations

import logging
from typing import Callable

from PIL import Image

from ...exceptions import ConfigError, ModelDownloadError
from .base import BBox, InpainterBackend
from .white import WhiteFillInpainter

logger = logging.getLogger("manga_translator")

# 后端名称常量（与 config.INPAINTER_* 一致，但为避免循环引用此处独立定义）
NAME_WHITE = "white"
NAME_LAMA_MPE = "lama_mpe"
NAME_LAMA_LARGE = "lama_large"
NAME_BIG_LAMA_MANGA = "big_lama_manga"


def _create_white(**kwargs) -> InpainterBackend:
    """white 后端无构造参数，吞掉 kwargs 以兼容统一调用签名。

    上层可能传 models_dir / device 等参数，white 后端不需要，直接忽略。
    """
    return WhiteFillInpainter()


def _create_lama_mpe(**kwargs) -> InpainterBackend:
    """LaMa fp32 后端：函数内懒导入，避免强制依赖 onnxruntime。"""
    from .lama_mpe import LaMaMpeInpainter
    return LaMaMpeInpainter(**kwargs)


def _create_lama_large(**kwargs) -> InpainterBackend:
    """LaMa large 后端：函数内懒导入，避免强制依赖 onnxruntime。"""
    from .lama_large import LaMaLargeInpainter
    return LaMaLargeInpainter(**kwargs)


def _create_big_lama_manga(**kwargs) -> InpainterBackend:
    """big_lama_manga 漫画特化后端：函数内懒导入，避免强制依赖 torch。"""
    from .big_lama_manga import BigLamaMangaInpainter
    return BigLamaMangaInpainter(**kwargs)


# 已注册后端（函数注册表 + 懒导入）
_BACKENDS: dict[str, Callable[..., InpainterBackend]] = {
    NAME_WHITE: _create_white,
    NAME_LAMA_MPE: _create_lama_mpe,
    NAME_LAMA_LARGE: _create_lama_large,
    NAME_BIG_LAMA_MANGA: _create_big_lama_manga,
}


def available_backends() -> list[str]:
    """返回当前可用的后端名称列表。"""
    return list(_BACKENDS.keys())


def is_supported(name: str) -> bool:
    """后端是否已实现（而非仅在配置中声明）。"""
    return name in _BACKENDS


class _InpainterWithFallback:
    """非 white 后端的包装器：首次 fill()/fill_many() 下载模型失败时自动回退到白填充。

    国内网络无法直连 HuggingFace，lama_* 后端在首次 fill()/fill_many() 时
    调用 download_weight() 会因连接超时抛出 ModelDownloadError。
    包装器捕获该异常后切换为 WhiteFillInpainter 继续执行，后续调用
    直接走白填充，不再重试下载。

    V1.17.10：新增 fill_many 委托方法，与 fill 保持一致的回退逻辑，
    避免 embed.py 调用 fill_many 时因包装器缺少方法抛 AttributeError
    导致任务卡死（异常不在 embed/task_manager 捕获范围内）。
    """

    def __init__(self, wrapped: InpainterBackend, name: str) -> None:
        self._wrapped = wrapped
        self._fallback: InpainterBackend | None = None
        self._name = name

    def fill(self, image: Image.Image, bbox: BBox) -> Image.Image:
        if self._fallback is not None:
            return self._fallback.fill(image, bbox)
        try:
            return self._wrapped.fill(image, bbox)
        except ModelDownloadError as e:
            logger.warning(
                "%s 修复后端模型下载失败，自动回退到 white 白填充: %s",
                self._name, e,
            )
            self._fallback = WhiteFillInpainter()
            return self._fallback.fill(image, bbox)

    def fill_many(self, image: Image.Image, bboxes: list[BBox]) -> Image.Image:
        """V1.17.10：整图修复委托方法，与 fill 保持一致的回退逻辑。"""
        if self._fallback is not None:
            return self._fallback.fill_many(image, bboxes)
        try:
            return self._wrapped.fill_many(image, bboxes)
        except ModelDownloadError as e:
            logger.warning(
                "%s 修复后端模型下载失败，自动回退到 white 白填充: %s",
                self._name, e,
            )
            self._fallback = WhiteFillInpainter()
            return self._fallback.fill_many(image, bboxes)

    def close(self) -> None:
        """释放被包装后端的资源（如有 close 方法）。"""
        if hasattr(self._wrapped, "close"):
            self._wrapped.close()


def create_inpainter(name: str, **kwargs) -> InpainterBackend:
    """按名称创建修复后端实例。

    Args:
        name: 后端名称（white / lama_mpe / lama_large）
        **kwargs: 透传给后端构造函数。white 后端会吞掉所有 kwargs；
            lama_mpe / lama_large 需要 models_dir + device。

    Raises:
        ConfigError: 未知后端名称。

    V1.16：非 white 后端自动包装 _InpainterWithFallback，
    首次 fill() 下载模型失败时自动回退到白填充，避免整个嵌字阶段崩溃。
    """
    if name not in _BACKENDS:
        raise ConfigError(
            f"未知修复后端: {name}。可用: {available_backends()}"
        )
    backend = _BACKENDS[name](**kwargs)
    if name != NAME_WHITE:
        backend = _InpainterWithFallback(backend, name)
    return backend
