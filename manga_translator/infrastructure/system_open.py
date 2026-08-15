"""系统级文件管理器打开操作。

封装平台检测与 subprocess 调用，供 web 路由层使用。
依赖方向：web → infrastructure（单向），符合分层约束。

支持的平台：
- Windows：os.startfile
- macOS：open 命令
- Linux：WSL 环境用 explorer.exe，否则 xdg-open
"""
from __future__ import annotations

import os
import platform
import subprocess

from ..exceptions import SystemOpenError


def open_in_file_manager(path: str) -> None:
    """在宿主操作系统文件管理器中打开指定路径。

    Args:
        path: 要打开的目录或文件路径（绝对路径）。

    Raises:
        SystemOpenError: 系统调用失败时抛出（如命令不存在、权限不足等）。
    """
    abs_path = str(os.path.abspath(path))
    system = platform.system()
    try:
        if system == "Windows":
            os.startfile(abs_path)  # type: ignore[attr-defined]
        elif system == "Darwin":
            subprocess.Popen(["open", abs_path])
        else:
            # Linux：检测 WSL 环境
            wsl_check = subprocess.run(
                ["which", "wslpath"], capture_output=True, text=True
            )
            if wsl_check.returncode == 0:
                # WSL：将 /mnt/e/xxx 转为 E:\xxx 供 explorer.exe 使用
                win_path = subprocess.check_output(
                    ["wslpath", "-w", abs_path], text=True
                ).strip()
                subprocess.Popen(["explorer.exe", win_path])
            else:
                # 普通 Linux：xdg-open
                subprocess.Popen(["xdg-open", abs_path])
    except (OSError, subprocess.SubprocessError) as e:
        raise SystemOpenError(f"无法打开目录 {abs_path}: {e}") from e