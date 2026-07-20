"""修复后端工厂：按名称创建实例。

Phase 2 已注册四个后端：white / lama_mpe / lama_large / manga。
调用方传入配置中选择的名称 + 构造 kwargs（models_dir / device），工厂返回对应实例。

设计要点：
    - 使用函数注册表 + 懒导入（函数内 import 子模块），避免未安装
      onnxruntime / torch 的用户在 `import` 工厂时报错。
    - white 后端无构造参数，工厂内 _create_white 吞掉 kwargs，保证
      上层 embed.py 可以统一 `create_inpainter(name, models_dir=..., device=...)`
      而无需按 name 分支判断。
"""
from __future__ import annotations

from typing import Callable

from ...exceptions import ConfigError
from .base import InpainterBackend
from .white import WhiteFillInpainter

# 后端名称常量（与 config.INPAINTER_* 一致，但为避免循环引用此处独立定义）
NAME_WHITE = "white"
NAME_LAMA_MPE = "lama_mpe"
NAME_LAMA_LARGE = "lama_large"
NAME_MANGA = "manga"


def _create_white(**kwargs) -> InpainterBackend:
    """white 后端无构造参数，吞掉 kwargs 以兼容统一调用签名。

    上层可能传 models_dir / device 等参数，white 后端不需要，直接忽略。
    """
    return WhiteFillInpainter()


def _create_lama_mpe(**kwargs) -> InpainterBackend:
    """LaMa_mpe 后端：函数内懒导入，避免强制依赖 onnxruntime。"""
    from .lama_mpe import LaMaMpeInpainter
    return LaMaMpeInpainter(**kwargs)


def _create_lama_large(**kwargs) -> InpainterBackend:
    """LaMa large 后端：函数内懒导入，避免强制依赖 onnxruntime。"""
    from .lama_large import LaMaLargeInpainter
    return LaMaLargeInpainter(**kwargs)


def _create_manga(**kwargs) -> InpainterBackend:
    """manga 后端：函数内懒导入，避免强制依赖 torch。"""
    from .manga import MangaInpainter
    return MangaInpainter(**kwargs)


# 已注册后端（函数注册表 + 懒导入）
_BACKENDS: dict[str, Callable[..., InpainterBackend]] = {
    NAME_WHITE: _create_white,
    NAME_LAMA_MPE: _create_lama_mpe,
    NAME_LAMA_LARGE: _create_lama_large,
    NAME_MANGA: _create_manga,
}


def available_backends() -> list[str]:
    """返回当前可用的后端名称列表。"""
    return list(_BACKENDS.keys())


def is_supported(name: str) -> bool:
    """后端是否已实现（而非仅在配置中声明）。"""
    return name in _BACKENDS


def create_inpainter(name: str, **kwargs) -> InpainterBackend:
    """按名称创建修复后端实例。

    Args:
        name: 后端名称（white / lama_mpe / lama_large / manga）
        **kwargs: 透传给后端构造函数。white 后端会吞掉所有 kwargs；
            lama_mpe / lama_large / manga 需要 models_dir + device。

    Raises:
        ConfigError: 未知后端名称。
    """
    if name not in _BACKENDS:
        raise ConfigError(
            f"未知修复后端: {name}。可用: {available_backends()}"
        )
    return _BACKENDS[name](**kwargs)
