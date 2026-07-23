@echo off
chcp 65001 >nul
setlocal

REM ============================================================
REM start-open-webui.bat
REM 用途：按优先级检测并启动 open-webui 服务（Docker > pip > uv）
REM       启动后打开浏览器到 http://localhost:8080/
REM ============================================================

REM 优先级 1: Docker
where docker >nul 2>&1
if %errorlevel% equ 0 (
    docker ps >nul 2>&1
    if %errorlevel% equ 0 (
        echo [信息] 使用 Docker 启动 open-webui...
        start "" http://localhost:8080/
        docker run -d -p 3000:8080 --add-host=host.docker.internal:host-gateway -v open-webui:/app/backend/data --name open-webui --restart always ghcr.io/open-webui/open-webui:main
        goto :wait
    )
)

REM 优先级 2: pip 安装
pip show open-webui >nul 2>&1
if %errorlevel% equ 0 (
    echo [信息] 使用 pip 安装的 open-webui...
    start "" http://localhost:8080/
    open-webui serve --port 8080
    goto :end
)

REM 优先级 3: uv tool
where uv >nul 2>&1
if %errorlevel% equ 0 (
    uv tool list 2>nul | findstr /C:"open-webui" >nul 2>&1
    if %errorlevel% equ 0 (
        echo [信息] 使用 uv 安装的 open-webui...
        start "" http://localhost:8080/
        open-webui serve --port 8080
        goto :end
    )
)

echo [错误] 未检测到 open-webui 安装
echo 请选择以下任一方式安装：
echo   1. Docker: docker pull ghcr.io/open-webui/open-webui:main
echo   2. pip:    pip install open-webui
echo   3. uv:     uv tool install open-webui
pause
exit /b 1

:wait
echo [信息] open-webui 已在后台启动，等待几秒后访问 http://localhost:8080/
timeout /t 5 /nobreak >nul
start "" http://localhost:8080/

:end
