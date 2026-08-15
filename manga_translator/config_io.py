"""配置 IO：TOML 加载/保存 + 四级优先级合并 + 环境变量。

2.3.15 L3：从 config.py 拆分出本模块，与 config_schema.py（AppConfig 数据模型）配合使用。
调用方应通过 `config.py` facade 导入，无需直接引用本模块。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

try:
    import tomllib  # Python 3.11+
    _HAS_TOMLIB = True
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]
    _HAS_TOMLIB = False

import tomli_w

from .config_schema import (
    AppConfig,
    _dict_to_config,
    _user_config_path,
    _workspace_config_path,
)
from .exceptions import ConfigError


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """浅合并：override 覆盖 base。"""
    out = dict(base)
    out.update(override)
    return out


def load_config(workspace_override: Path | None = None) -> AppConfig:
    """加载配置：默认值 < 用户配置 < 工作区配置。

    workspace_override 显式指定工作区配置文件路径（用于测试）。
    """
    data: dict[str, Any] = {}

    user_path = _user_config_path()
    if user_path.exists():
        try:
            with user_path.open("rb") as f:
                data = _merge(data, tomllib.load(f))
        except (OSError, tomllib.TOMLDecodeError) as e:
            raise ConfigError(f"读取用户配置失败 {user_path}: {e}") from e

    ws_path = workspace_override or _workspace_config_path()
    if ws_path.exists():
        try:
            with ws_path.open("rb") as f:
                data = _merge(data, tomllib.load(f))
        except (OSError, tomllib.TOMLDecodeError) as e:
            raise ConfigError(f"读取工作区配置失败 {ws_path}: {e}") from e

    cfg = _dict_to_config(data)
    # V1.18.1：旧版 "white" 已重命名为 "solid_fill"，检测到旧值时直接报错，
    # 引导用户修改配置文件，避免静默回退导致行为不一致
    if cfg.inpainter == "white" or cfg.inpainter_name == "white":
        raise ConfigError(
            '"white" 已在 V1.18.1 重命名为 "solid_fill"，请修改配置文件中的 '
            'inpainter / inpainter_name 字段为 "solid_fill" 或 "dominant_fill"'
        )
    # 透明迁移：旧版 TOML 仅写 web_root，加载时若 web_roots 为空则把 web_root 补到首位，
    # 避免老用户升级后 web_roots 丢失导致 Web 工作台找不到根目录
    if not cfg.web_roots and cfg.web_root:
        cfg.web_roots = [cfg.web_root]
    # V1.19.0：clamp translation_timeout 到合法值
    if cfg.translation_timeout not in (2, 8, 20):
        if cfg.translation_timeout < 5:
            cfg.translation_timeout = 2
        elif cfg.translation_timeout < 15:
            cfg.translation_timeout = 8
        else:
            cfg.translation_timeout = 20
    return cfg


def save_config(
    config: AppConfig,
    target: str = "workspace",
    workspace_override: Path | None = None,
) -> Path:
    """保存配置到指定位置。

    target: "user" | "workspace"
    返回实际写入的路径。
    """
    if target == "user":
        path = _user_config_path()
    elif target == "workspace":
        path = workspace_override or _workspace_config_path()
    else:
        raise ConfigError(f"未知配置目标: {target}")

    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("wb") as f:
            tomli_w.dump(config.to_dict(), f)
    except OSError as e:
        raise ConfigError(f"写入配置失败 {path}: {e}") from e
    return path


def ensure_hf_home(config: AppConfig) -> None:
    """确保 HF_HOME 环境变量指向配置目录（在加载模型前调用）。

    同时设置 HF_ENDPOINT 指向国内镜像，避免直连 huggingface.co 超时。
    仅在未手动设置时覆盖，尊重用户已有环境变量。
    """
    hf_home = config.effective_hf_home()
    hf_home.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("HF_HOME", str(hf_home))
    # 同时设置 TRANSFORMERS_CACHE 兼容旧版
    os.environ.setdefault("TRANSFORMERS_CACHE", str(hf_home / "transformers"))
    # 国内镜像：huggingface.co 直连通常超时，hf-mirror.com 是官方推荐镜像
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")