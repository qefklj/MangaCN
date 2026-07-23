#!/usr/bin/env bash
set -e

# ============================================================
# start-open-webui.sh
# 用途：按优先级检测并启动 open-webui 服务（Docker > pip > uv）
#       启动后打开浏览器到 http://localhost:8080/
# ============================================================

# 优先级 1: Docker
if command -v docker >/dev/null 2>&1 && docker ps >/dev/null 2>&1; then
    echo "[信息] 使用 Docker 启动 open-webui..."
    docker run -d -p 3000:8080 --add-host=host.docker.internal:host-gateway \
        -v open-webui:/app/backend/data --name open-webui --restart always \
        ghcr.io/open-webui/open-webui:main
    echo "[信息] open-webui 已在后台启动，等待几秒后访问 http://localhost:8080/"
    sleep 5
    if command -v xdg-open >/dev/null 2>&1; then
        xdg-open http://localhost:8080/ >/dev/null 2>&1 || true
    elif command -v open >/dev/null 2>&1; then
        open http://localhost:8080/ >/dev/null 2>&1 || true
    fi
    exit 0
fi

# 优先级 2: pip
if pip show open-webui >/dev/null 2>&1; then
    echo "[信息] 使用 pip 安装的 open-webui..."
    (
        sleep 2
        if command -v xdg-open >/dev/null 2>&1; then
            xdg-open http://localhost:8080/ >/dev/null 2>&1 || true
        elif command -v open >/dev/null 2>&1; then
            open http://localhost:8080/ >/dev/null 2>&1 || true
        fi
    ) &
    open-webui serve --port 8080
    exit 0
fi

# 优先级 3: uv tool
if command -v uv >/dev/null 2>&1 && uv tool list 2>/dev/null | grep -q "open-webui"; then
    echo "[信息] 使用 uv 安装的 open-webui..."
    (
        sleep 2
        if command -v xdg-open >/dev/null 2>&1; then
            xdg-open http://localhost:8080/ >/dev/null 2>&1 || true
        elif command -v open >/dev/null 2>&1; then
            open http://localhost:8080/ >/dev/null 2>&1 || true
        fi
    ) &
    open-webui serve --port 8080
    exit 0
fi

echo "[错误] 未检测到 open-webui 安装" >&2
echo "请选择以下任一方式安装：" >&2
echo "  1. Docker: docker pull ghcr.io/open-webui/open-webui:main" >&2
echo "  2. pip:    pip install open-webui" >&2
echo "  3. uv:     uv tool install open-webui" >&2
exit 1
