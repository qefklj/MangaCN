"""模型与后端选项管理 API。

2.3.15 L3：自 config.py 拆分，存放字体测试/列表、CUDA 检查等端点。

提供：
- POST /api/config/test-font：测试字体文件可加载性
- GET  /api/config/fonts：返回可用字体列表
- GET  /api/config/cuda-check：检测 CUDA 支持状态
"""
from __future__ import annotations

import sys
from pathlib import Path

from fastapi import APIRouter
from PIL import ImageFont

from ...config import DEFAULT_FONT_NAME, load_config, resolve_font_path
from ...exceptions import ConfigError
from ..schemas import (
    CudaCheckResponse,
    FontListResponse,
    FontTestRequest,
    FontTestResponse,
)

router = APIRouter()

# 字体中文显示名映射
_FONT_DISPLAY_NAMES: dict[str, str] = {
    "NotoSansCJKsc-Regular.ttc": "思源黑体",
    "NotoSansCJKsc-Bold.ttc": "思源黑体 粗体",
    "NotoSerifCJKsc-Regular.ttc": "思源宋体",
    "NotoSerifCJKsc-Bold.ttc": "思源宋体 粗体",
    "LXGWWenKai-Regular.ttf": "霞鹜文楷",
}


@router.post("/config/test-font", response_model=FontTestResponse)
def test_font(payload: FontTestRequest) -> FontTestResponse:
    """测试字体文件可加载性。

    成功时尝试读取 family_name；PIL 旧版本无该属性则 family 为 None。
    空路径：走 resolve_font_path() 解析内置/系统字体，与嵌字实际行为一致。
    """
    if payload.path.strip():
        font_path = Path(payload.path)
        if not font_path.exists():
            return FontTestResponse(ok=False, error="文件不存在")
        resolved = str(font_path)
    else:
        try:
            resolved = str(resolve_font_path())
        except ConfigError as e:
            return FontTestResponse(ok=False, error=str(e))
    try:
        font = ImageFont.truetype(resolved, 16)
    except (OSError, ValueError) as e:
        return FontTestResponse(ok=False, error=f"{type(e).__name__}: {e}")

    family = None
    family_attr = getattr(font, "font", None)
    if family_attr is not None:
        family = getattr(family_attr, "family_name", None)
    return FontTestResponse(ok=True, family=family)


@router.get("/config/fonts", response_model=FontListResponse)
def list_fonts() -> FontListResponse:
    """返回 .models/fonts/ 目录下的可用字体列表。"""
    cfg = load_config()
    fonts_dir = cfg.effective_models_dir() / "fonts"
    if not fonts_dir.is_dir():
        return FontListResponse(fonts=[], default="")

    fonts = sorted(
        str(f.name) for f in fonts_dir.iterdir()
        if f.is_file() and f.suffix.lower() in (".ttf", ".ttc", ".otf")
    )
    return FontListResponse(
        fonts=fonts,
        default=DEFAULT_FONT_NAME,
        display_names=_FONT_DISPLAY_NAMES,
    )


@router.get("/config/cuda-check", response_model=CudaCheckResponse)
def check_cuda() -> CudaCheckResponse:
    """检测当前 Python 环境的 CUDA 支持状态。

    集中收集 onnxruntime / torch / paddle 的 CUDA 可用性信息，供设置页可视化面板
    诊断环境不一致问题。
    """
    response = CudaCheckResponse(python_path=sys.executable)
    try:
        import onnxruntime as ort

        response.onnxruntime_version = ort.__version__
        response.providers = ort.get_available_providers()
        response.cuda_available = "CUDAExecutionProvider" in response.providers
    except ImportError:
        response.error = "未安装 onnxruntime"

    try:
        import torch

        response.torch_cuda_available = torch.cuda.is_available()
        if response.torch_cuda_available and torch.cuda.device_count() > 0:
            response.gpu_name = torch.cuda.get_device_name(0)
    except ImportError:
        pass

    try:
        import paddle

        response.paddle_version = paddle.__version__
        response.paddle_cuda_available = paddle.is_compiled_with_cuda()
        if response.paddle_cuda_available:
            response.paddle_device_count = paddle.device.cuda.device_count()
        else:
            response.paddle_device_count = 0
    except ImportError:
        pass

    return response