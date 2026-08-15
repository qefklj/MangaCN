#!/usr/bin/env bash
# generate-launcher.sh - 在 WSL 项目目录生成 Windows 启动/停止脚本
#
# 用法：
#   ./generate-launcher.sh [输出目录]
#   ./generate-launcher.sh                         # 输出到当前目录
#   ./generate-launcher.sh /mnt/e/work/MangaCN     # 输出到指定目录
#   WSL_DIST=Debian ./generate-launcher.sh         # 指定 WSL 发行版名
#
# 产物（4 个文件）：
#   start-MangaCN-web.ps1   启动脚本（核心，PowerShell）
#   start-MangaCN-web.bat   双击启动包装
#   stop-MangaCN-web.ps1    停止脚本（PowerShell）
#   stop-MangaCN-web.bat    双击停止包装
#
# 生成后可将这 4 个文件拷贝到 Windows 任意位置双击运行。

set -euo pipefail

# ============================================================
# 推断 WSL 项目目录（脚本所在目录）
# ============================================================
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# WSL 发行版名（用于 wsl -d 参数），默认 Ubuntu，可环境变量覆盖
WSL_DIST="${WSL_DIST:-Ubuntu}"

# 输出目录（默认当前目录）
OUTPUT_DIR="${1:-.}"
mkdir -p "$OUTPUT_DIR"

# 生成时间戳
TIMESTAMP="$(date '+%Y-%m-%d %H:%M:%S')"

# ============================================================
# 检查项目结构
# ============================================================
if [[ ! -d "$PROJECT_DIR/manga_translator" ]]; then
    echo "错误：$PROJECT_DIR 下未找到 manga_translator/ 目录" >&2
    echo "请将此脚本放在项目根目录（包含 manga_translator/ 的目录）" >&2
    exit 1
fi

# 虚拟环境位置：项目目录 .venv 优先，回退到用户目录 ~/.venv
VENV_DIR=""
if [[ -f "$PROJECT_DIR/.venv/bin/activate" ]]; then
    VENV_DIR="$PROJECT_DIR/.venv"
elif [[ -f "$HOME/.venv/bin/activate" ]]; then
    VENV_DIR="$HOME/.venv"
else
    echo "警告：未找到 .venv（检查 $PROJECT_DIR/.venv 和 $HOME/.venv）" >&2
    echo "生成的启动脚本可能无法激活虚拟环境" >&2
fi

# ============================================================
# 生成 start-MangaCN-web.ps1
# ============================================================
START_PS1="$OUTPUT_DIR/start-MangaCN-web.ps1"
cat > "$START_PS1" <<PSEOF
# MangaCN Web 启动脚本（自动生成，请勿手动编辑）
# 生成时间: $TIMESTAMP
# WSL 项目目录: $PROJECT_DIR
# WSL 发行版: $WSL_DIST
#
# 用法：
#   双击运行，或 powershell -ExecutionPolicy Bypass -File start-MangaCN-web.ps1
#   可选参数：-Port 8001
#
# 停止服务：关闭弹出的 "MangaCN WSL Service" 窗口，或运行 stop-MangaCN-web.bat

[CmdletBinding()]
param(
    [int]\$Port = 8000
)

# 定制化参数（生成时写死）
\$WslDist = '$WSL_DIST'
\$WslProjectPath = '$PROJECT_DIR'

\$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

# ============================================================
# Header
# ============================================================
Write-Host ''
Write-Host '============================================' -ForegroundColor Cyan
Write-Host '  MangaCN Web Starter' -ForegroundColor Cyan
Write-Host '============================================' -ForegroundColor Cyan
Write-Host ''
Write-Host "WSL project:   \$WslProjectPath" -ForegroundColor Gray
Write-Host "WSL dist:      \$WslDist" -ForegroundColor Gray
Write-Host "Port:          \$Port" -ForegroundColor Gray
Write-Host ''

# ============================================================
# Step 1: Stop old WSL service
# ============================================================
Write-Host '[1/4] Stopping old WSL service...' -ForegroundColor Yellow
wsl -d \$WslDist -- bash -c 'pkill -f manga-translator 2>/dev/null; pkill -f manga_translator 2>/dev/null; sleep 1; echo done'
Write-Host ''

# ============================================================
# Step 2: Ensure ollama service is running (systemd)
# ============================================================
Write-Host '[2/4] Ensuring ollama service is running...' -ForegroundColor Yellow
\$ollamaStatus = wsl -d \$WslDist -- bash -c 'systemctl is-active ollama 2>/dev/null || echo "inactive"'
\$ollamaStatus = \$ollamaStatus.Trim()
if (\$ollamaStatus -eq 'active') {
    Write-Host 'Ollama service: already active' -ForegroundColor Green
} else {
    Write-Host "Ollama service: \$ollamaStatus, starting..." -ForegroundColor Yellow
    wsl -d \$WslDist -- bash -c 'sudo systemctl start ollama 2>&1 || systemctl start ollama 2>&1; sleep 2; systemctl is-active ollama'
}
# Verify ollama reachable on localhost:11434
\$ollamaCheck = wsl -d \$WslDist -- bash -c 'curl -s -o /dev/null -w "%{http_code}" http://localhost:11434/api/tags --max-time 3 2>/dev/null || echo "000"'
if (\$ollamaCheck.Trim() -eq '200') {
    Write-Host 'Ollama API: OK (HTTP 200)' -ForegroundColor Green
} else {
    Write-Host "Ollama API: not reachable (HTTP \$(\$ollamaCheck.Trim()))" -ForegroundColor Red
    Write-Host 'Translation with ollama backend will fail. Check: sudo systemctl status ollama' -ForegroundColor Yellow
}
Write-Host ''

# ============================================================
# Step 3: Get WSL IP
# ============================================================
Write-Host '[3/4] Getting WSL IP...' -ForegroundColor Yellow
\$wslIp = (wsl -d \$WslDist -- hostname -I).Trim().Split()[0]
if (-not \$wslIp) {
    Write-Host 'Error: cannot get WSL IP' -ForegroundColor Red
    Read-Host 'Press Enter to close'
    exit 1
}
Write-Host "Current WSL IP: \$wslIp" -ForegroundColor Green
\$accessUrl = "http://\${wslIp}:\$Port"
Write-Host "Browser URL: \$accessUrl" -ForegroundColor White
Write-Host ''

# ============================================================
# Step 4: Launch WSL service in independent window
# ============================================================
Write-Host '[4/4] Starting WSL service in new window...' -ForegroundColor Yellow

# Build bash command (semicolon-separated for compatibility)
# VENV_DIR 由生成器在脚本顶部注入，回退到 ~/.venv
\$wslCmd = "cd \$WslProjectPath; source ${VENV_DIR:-\$HOME/.venv}/bin/activate; exec manga-translator web --host 0.0.0.0 --port \$Port"

# V2.0.8：直接 Start-Process wsl.exe 创建独立控制台窗口
# 关闭该窗口 = 终止 wsl.exe = 停止 exec 的 manga-translator（exec 已替换 bash 进程）
# 原 cmd /c start 方式在某些环境下不创建可见窗口或窗口随父进程退出而关闭
\$windowTitle = 'MangaCN WSL Service (close to stop)'
\$wslArgs = @('-d', \$WslDist, '--', 'bash', '-c', \$wslCmd)
Start-Process wsl.exe -ArgumentList \$wslArgs -WindowStyle Normal

Write-Host 'WSL service window opened.' -ForegroundColor Green
Write-Host 'Waiting 6s for service to start...' -ForegroundColor Gray
Start-Sleep -Seconds 6

# ============================================================
# Verify service
# ============================================================
Write-Host 'Verifying service...' -ForegroundColor Yellow
\$verifyOk = \$false
try {
    \$resp = Invoke-WebRequest -Uri \$accessUrl -UseBasicParsing -TimeoutSec 5
    Write-Host "Access OK: HTTP \$(\$resp.StatusCode)" -ForegroundColor Green
    \$verifyOk = \$true
} catch {
    Write-Host "Access failed: \$(\$_.Exception.Message)" -ForegroundColor Red
    Write-Host 'Service may still be starting. Try refresh in browser.' -ForegroundColor Yellow
}

# ============================================================
# Open browser
# ============================================================
if (\$verifyOk) {
    Write-Host 'Opening browser...' -ForegroundColor Yellow
    Start-Process \$accessUrl
}

# ============================================================
# Final summary
# ============================================================
Write-Host ''
Write-Host '============================================' -ForegroundColor Cyan
Write-Host '  Started successfully' -ForegroundColor Green
Write-Host '============================================' -ForegroundColor Cyan
Write-Host "Browser URL:    \$accessUrl" -ForegroundColor White
Write-Host "WSL log window: title = '\$windowTitle'" -ForegroundColor White
Write-Host 'Stop service:   close that WSL window, or run stop-MangaCN-web.bat' -ForegroundColor White
Write-Host '============================================' -ForegroundColor Cyan
Write-Host ''
Write-Host 'This launcher window will close in 3s...' -ForegroundColor Gray
Start-Sleep -Seconds 3
PSEOF

# ============================================================
# 生成 start-MangaCN-web.bat（双击启动包装）
# ============================================================
START_BAT="$OUTPUT_DIR/start-MangaCN-web.bat"
cat > "$START_BAT" <<'BATEOF'
@echo off
chcp 65001 >nul
powershell -ExecutionPolicy Bypass -File "%~dp0start-MangaCN-web.ps1" %*
BATEOF

# ============================================================
# 生成 stop-MangaCN-web.ps1
# ============================================================
STOP_PS1="$OUTPUT_DIR/stop-MangaCN-web.ps1"
cat > "$STOP_PS1" <<PSEOF
# MangaCN Web 停止脚本（自动生成，请勿手动编辑）
# 生成时间: $TIMESTAMP
# WSL 项目目录: $PROJECT_DIR
# WSL 发行版: $WSL_DIST

[CmdletBinding()]
\$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

\$WslDist = '$WSL_DIST'

Write-Host ''
Write-Host '============================================' -ForegroundColor Cyan
Write-Host '  MangaCN Web Stopper' -ForegroundColor Cyan
Write-Host '============================================' -ForegroundColor Cyan
Write-Host ''

Write-Host 'Stopping manga-translator...' -ForegroundColor Yellow
wsl -d \$WslDist -- bash -c 'pkill -f manga-translator 2>/dev/null; pkill -f manga_translator 2>/dev/null; sleep 1; echo done'

Write-Host ''
Write-Host 'Note: ollama service is left running (systemd managed, auto-start on boot).' -ForegroundColor Gray
Write-Host '      To stop ollama: wsl -d Ubuntu -- sudo systemctl stop ollama' -ForegroundColor Gray
Write-Host ''
Write-Host '============================================' -ForegroundColor Cyan
Write-Host '  Stopped' -ForegroundColor Green
Write-Host '============================================' -ForegroundColor Cyan
Write-Host ''
Write-Host 'This window will close in 3s...' -ForegroundColor Gray
Start-Sleep -Seconds 3
PSEOF

# ============================================================
# 生成 stop-MangaCN-web.bat（双击停止包装）
# ============================================================
STOP_BAT="$OUTPUT_DIR/stop-MangaCN-web.bat"
cat > "$STOP_BAT" <<'BATEOF'
@echo off
chcp 65001 >nul
powershell -ExecutionPolicy Bypass -File "%~dp0stop-MangaCN-web.ps1" %*
BATEOF

# ============================================================
# 输出结果
# ============================================================
echo ""
echo "============================================"
echo "  启动/停止脚本已生成"
echo "============================================"
echo "  输出目录:      $OUTPUT_DIR"
echo "  WSL 项目目录:  $PROJECT_DIR"
echo "  WSL 发行版:    $WSL_DIST"
echo "============================================"
echo ""
echo "生成的文件（4 个）："
echo "  $START_PS1"
echo "  $START_BAT"
echo "  $STOP_PS1"
echo "  $STOP_BAT"
echo ""
echo "将这 4 个文件拷贝到 Windows 任意位置双击即可运行。"
echo ""
echo "使用说明："
echo "  启动：双击 start-MangaCN-web.bat（或右键 ps1 用 PowerShell 运行）"
echo "  停止：关闭弹出的 WSL 服务窗口，或双击 stop-MangaCN-web.bat"
echo ""
