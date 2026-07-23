@echo off
chcp 65001 >nul
setlocal

REM ============================================================
REM start-manga-translator.bat
REM 用途：快速启动 manga-translator web 服务并打开浏览器
REM 用法：start-manga-translator.bat [项目根目录路径]
REM   - 不传参数：使用 manga-translator 默认行为
REM   - 传参数：作为 --root 路径传入
REM ============================================================

where manga-translator >nul 2>&1
if %errorlevel% neq 0 (
    echo [错误] 未找到 manga-translator 命令
    echo 请先安装：pip install -e .
    echo 或检查 PATH 环境变量
    pause
    exit /b 1
)

set ROOT_ARG=
if not "%~1"=="" set ROOT_ARG=--root "%~1"

echo [信息] 启动 manga-translator web 服务...
start "" http://localhost:8000/
manga-translator web %ROOT_ARG%
