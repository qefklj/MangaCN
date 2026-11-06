"""ComfyUI 后端端到端测试：用本地假服务模拟真实 HTTP 链路。

不依赖真机 ComfyUI，但会真的起一个 HTTP 服务、走 /upload/image → /prompt →
/history → /view 全流程，因此能覆盖客户端序列化、轮询与取图逻辑。
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import numpy as np
import pytest
from PIL import Image

from manga_translator.infrastructure.inpainter.comfyui_workflow_inpainter import (
    ComfyUIWorkflowInpainter,
)

_WORKFLOW = {
    "10": {"class_type": "LoadImage", "inputs": {"image": "x.png"}},
    "11": {"class_type": "LoadImage", "inputs": {"image": "y.png"}},
    "20": {
        "class_type": "TextEncodeQwenImage21",
        "inputs": {"prompt": "", "image_1": ["10", 0], "image_2": ["11", 0]},
    },
    "30": {
        "class_type": "KSampler",
        "inputs": {"positive": ["20", 0], "seed": 1, "steps": 25},
    },
    "50": {"class_type": "SaveImage", "inputs": {"images": ["30", 0]}},
}


class _FakeComfy(BaseHTTPRequestHandler):
    """最小假服务：记录最后一次提交的工作流，按遮罩把结果涂成纯绿。"""

    # 类属性在测试间共享，属于故意设计（假服务用它记录最后一次请求）
    uploaded: ClassVar[dict[str, bytes]] = {}
    last_prompt: ClassVar[dict] = {}

    def log_message(self, *args):  # 静音
        pass

    def _send(self, code: int, body: bytes, ctype: str = "application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/system_stats"):
            self._send(200, json.dumps({
                "system": {"comfyui_version": "0.37.0"},
                "devices": [{"name": "FakeGPU", "vram_total": 24 * 1024**3,
                             "vram_free": 20 * 1024**3}],
            }).encode())
        elif self.path.startswith("/history/"):
            prompt_id = self.path.rsplit("/", 1)[-1]
            self._send(200, json.dumps({
                prompt_id: {
                    "status": {"completed": True, "status_str": "success"},
                    "outputs": {"50": {"images": [{
                        "filename": "result.png", "subfolder": "", "type": "output",
                    }]}},
                },
            }).encode())
        elif self.path.startswith("/view"):
            # 用遮罩生成结果：遮罩白区涂绿
            mask = Image.open(__import__("io").BytesIO(
                self.__class__.uploaded.get("mask", b"")
            )).convert("L") if self.__class__.uploaded.get("mask") else None
            src = Image.open(__import__("io").BytesIO(
                self.__class__.uploaded.get("src", b"")
            )).convert("RGB") if self.__class__.uploaded.get("src") else Image.new("RGB", (64, 64))
            arr = np.array(src)
            if mask is not None and mask.size == src.size:
                arr[np.array(mask) > 127] = (0, 255, 0)
            buf = __import__("io").BytesIO()
            Image.fromarray(arr, "RGB").save(buf, format="PNG")
            self._send(200, buf.getvalue(), "image/png")
        else:
            self._send(404, b"{}")

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        if self.path.startswith("/upload/image"):
            # 极简 multipart 解析：靠 filename="..." 与 PNG 魔数定位
            import re

            m = re.search(rb'filename="([^"]+)"', body)
            fname = m.group(1).decode() if m else "unknown.png"
            name = "src" if "_src" in fname else "mask"
            idx = body.find(b"\x89PNG")
            self.__class__.uploaded[name] = body[idx:] if idx >= 0 else b""
            self._send(200, json.dumps({
                "name": fname, "subfolder": "", "type": "input",
            }).encode())
        elif self.path.startswith("/prompt"):
            self.__class__.last_prompt = json.loads(body).get("prompt", {})
            self._send(200, json.dumps({"prompt_id": "pid-1", "node_errors": {}}).encode())
        else:
            self._send(404, b"{}")


@pytest.fixture
def fake_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeComfy)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.fixture
def wf(tmp_path: Path) -> Path:
    p = tmp_path / "wf.json"
    p.write_text(json.dumps(_WORKFLOW), encoding="utf-8")
    return p


def test_run_and_fetch_roundtrip(fake_server, wf):
    inp = ComfyUIWorkflowInpainter(
        comfy_base_url=fake_server, comfy_workflow_path=str(wf),
    )
    img = Image.new("RGB", (400, 400), (255, 255, 255))
    out = inp.fill_many(img, [(100, 100, 150, 150)], mask_dilate_px=0)
    arr = np.array(out)

    # 遮罩内被替换成假服务的绿色
    assert tuple(arr[125, 125]) == (0, 255, 0)
    # 遮罩外保持白色
    assert tuple(arr[5, 5]) == (255, 255, 255)
    inp.close()


def test_prompt_injection_reaches_server(fake_server, wf):
    inp = ComfyUIWorkflowInpainter(
        comfy_base_url=fake_server,
        comfy_workflow_path=str(wf),
        comfy_steps=8,
        comfy_prompt="erase the text",
    )
    img = Image.new("RGB", (300, 300), (200, 200, 200))
    inp.fill_many(img, [(50, 50, 100, 100)])

    sent = _FakeComfy.last_prompt
    assert sent["20"]["inputs"]["prompt"] == "erase the text"
    assert sent["30"]["inputs"]["steps"] == 8
    assert sent["10"]["inputs"]["image"].endswith("_src.png")
    assert sent["11"]["inputs"]["image"].endswith("_mask.png")
    inp.close()


def test_probe_reports_device(fake_server):
    from manga_translator.infrastructure.inpainter.comfyui_client import ComfyUIClient

    client = ComfyUIClient(fake_server, timeout=15)
    info = client.probe()
    assert info["comfyui_version"] == "0.37.0"
    assert info["device"] == "FakeGPU"
    assert info["vram_total_gb"] == 24.0
    client.close()


def test_connection_failure_message(tmp_path: Path):
    from manga_translator.infrastructure.inpainter.comfyui_client import (
        ComfyUIClient,
        ComfyUIError,
    )

    client = ComfyUIClient("http://127.0.0.1:1", timeout=5)
    with pytest.raises(ComfyUIError, match="无法连接"):
        client.probe()
    client.close()
