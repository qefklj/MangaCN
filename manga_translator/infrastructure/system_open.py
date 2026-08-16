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


# V2.5.2：打开后置顶资源管理器窗口的 PowerShell 脚本。
# Windows 前台锁会拒绝后台进程直接 SetForegroundWindow，故先模拟 Alt 键
# 释放前台锁，再枚举资源管理器窗口按文件夹名匹配并 SetForegroundWindow，
# 循环重试以覆盖窗口创建延迟，最后用 AppActivate 兜底（其内部模拟 Alt）。
# 注意：脚本含 PowerShell 花括号，不能使用 str.format()（会冲突），
# 占位符 __FOLDER__ 由 _bring_to_foreground 用 replace 替换。
# 匹配用 Contains 而非 -like，避免文件夹名中的 [] 被当作通配符。
_FOREGROUND_PS = (
    "Add-Type -MemberDefinition '[DllImport(\"user32.dll\")] public static extern "
    "bool SetForegroundWindow(IntPtr hWnd);' -Name W -Namespace N; "
    "Add-Type -MemberDefinition '[DllImport(\"user32.dll\")] public static extern "
    "void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);' "
    "-Name K -Namespace N; "
    "[N.K]::keybd_event(0x12,0,0,[UIntPtr]::Zero); "
    "[N.K]::keybd_event(0x12,0,2,[UIntPtr]::Zero); "
    "$sh = New-Object -ComObject Shell.Application; "
    # 无固定初始等待：窗口创建后最快 150ms 内被探测到并置顶
    "for ($i=0; $i -lt 12; $i++) { "
    "$hit = $false; "
    "foreach ($w in $sh.Windows()) { "
    "if ($w.LocationName.Contains('__FOLDER__')) "
    "{ [N.W]::SetForegroundWindow($w.HWND); $hit = $true; break } }; "
    "if ($hit) { break }; Start-Sleep -Milliseconds 150 }; "
    "$ws = New-Object -ComObject WScript.Shell; "
    "$ws.AppActivate('__FOLDER__')"
)


def _bring_to_foreground(folder_name: str) -> None:
    """将资源管理器中指定文件夹名的窗口带到前台（Windows 系环境）。"""
    ps = _FOREGROUND_PS.replace("__FOLDER__", folder_name)
    # Windows 与 WSL 均可调用 powershell.exe（WSL 互操作 PATH 已包含）
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def open_in_file_manager(path: str, *, foreground: bool = True) -> None:
    """在宿主操作系统文件管理器中打开指定路径。

    Args:
        path: 要打开的目录或文件路径（绝对路径）。
        foreground: V2.5.2 新增，True 时打开后尝试将资源管理器窗口置顶（前台显示）。
            仅 Windows / WSL 环境生效；其他平台按系统默认行为打开。

    Raises:
        SystemOpenError: 系统调用失败时抛出（如命令不存在、权限不足等）。
    """
    abs_path = str(os.path.abspath(path))
    folder_name = os.path.basename(abs_path.rstrip("/\\")) or abs_path
    system = platform.system()
    try:
        if system == "Windows":
            os.startfile(abs_path)  # type: ignore[attr-defined]
            if foreground:
                _bring_to_foreground(folder_name)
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
                if foreground:
                    _bring_to_foreground(folder_name)
            else:
                # 普通 Linux：xdg-open
                subprocess.Popen(["xdg-open", abs_path])
    except (OSError, subprocess.SubprocessError) as e:
        raise SystemOpenError(f"无法打开目录 {abs_path}: {e}") from e
