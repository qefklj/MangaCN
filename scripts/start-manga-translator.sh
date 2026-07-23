#!/usr/bin/env bash
set -e

# ============================================================
# start-manga-translator.sh
# 用途：快速启动 manga-translator web 服务并打开浏览器
# 用法：./start-manga-translator.sh [项目根目录路径]
#   - 不传参数：使用 manga-translator 默认行为
#   - 传参数：作为 --root 路径传入
# ============================================================

if ! command -v manga-translator >/dev/null 2>&1; then
    echo "[错误] 未找到 manga-translator 命令" >&2
    echo "请先安装：pip install -e ." >&2
    exit 1
fi

ROOT_ARG=""
if [ $# -ge 1 ]; then
    ROOT_ARG="--root \"$1\""
fi

echo "[信息] 启动 manga-translator web 服务..."

# 后台打开浏览器（给服务一点启动时间）
(
    sleep 2
    if command -v xdg-open >/dev/null 2>&1; then
        xdg-open http://localhost:8000/ >/dev/null 2>&1 || true
    elif command -v open >/dev/null 2>&1; then
        open http://localhost:8000/ >/dev/null 2>&1 || true
    fi
) &

eval manga-translator web $ROOT_ARG
