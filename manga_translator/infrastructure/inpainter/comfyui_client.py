"""ComfyUI HTTP 客户端：上传图像、提交工作流、轮询结果、取回图片。

只做通信，不理解业务语义。工作流的节点注入由 comfyui_workflow 负责。

接口约定（ComfyUI 自带，无需插件）：
    POST /upload/image   multipart：image / type / overwrite → {name, subfolder, type}
    POST /prompt         {prompt, client_id} → {prompt_id, node_errors}
    GET  /history/{id}   执行完成后 outputs 里含 images[{filename, subfolder, type}]
    GET  /view           按 filename/subfolder/type 取回图片字节
    GET  /system_stats   连通性与显存信息（用于设置页自检）
"""
from __future__ import annotations

import io
import logging
import time
import uuid
from typing import TYPE_CHECKING, Any

import httpx
from PIL import Image

if TYPE_CHECKING:
    from typing_extensions import Self

from ...exceptions import EmbeddingError

logger = logging.getLogger("manga_translator")


class ComfyUIError(EmbeddingError):
    """ComfyUI 通信或执行失败。"""


class ComfyUIClient:
    """一个 ComfyUI 服务端的最小可用客户端。

    一次性实例，调用结束后用 close() 释放连接池。
    """

    def __init__(
        self,
        base_url: str,
        timeout: float = 300.0,
        connect_timeout: float = 5.0,
    ) -> None:
        url = (base_url or "").strip().rstrip("/")
        if not url:
            raise ComfyUIError("未配置 ComfyUI 地址（comfy_base_url）")
        if "://" not in url:
            url = "http://" + url
        self._base = url
        self._timeout = max(10.0, float(timeout))
        self._client = httpx.Client(
            timeout=httpx.Timeout(self._timeout, connect=connect_timeout),
            follow_redirects=True,
        )
        self._client_id = str(uuid.uuid4())

    # ---------------- 生命周期 ----------------

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:  # pragma: no cover - 关闭失败无补救动作
            logger.debug("关闭 ComfyUI 连接池异常（已忽略）", exc_info=True)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---------------- 基础请求 ----------------

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        url = f"{self._base}{path}"
        try:
            resp = self._client.request(method, url, **kwargs)
        except httpx.HTTPError as e:
            raise ComfyUIError(
                f"无法连接 ComfyUI（{self._base}）：{type(e).__name__}: {e}\n"
                "请确认 ComfyUI 已启动，且启动时带 --listen 0.0.0.0（或地址填写正确）。"
            ) from e
        if resp.status_code >= 400:
            raise ComfyUIError(
                f"ComfyUI 接口 {path} 返回 HTTP {resp.status_code}：{resp.text[:500]}"
            )
        return resp

    def probe(self) -> dict[str, Any]:
        """连通性自检，返回设备与显存摘要。"""
        resp = self._request("GET", "/system_stats")
        try:
            data = resp.json()
        except ValueError as e:
            raise ComfyUIError(f"ComfyUI /system_stats 返回非 JSON：{resp.text[:200]}") from e
        devices = data.get("devices") or []
        first = devices[0] if isinstance(devices, list) and devices else {}
        return {
            "comfyui_version": data.get("system", {}).get("comfyui_version"),
            "python_version": data.get("system", {}).get("python_version"),
            "device": first.get("name"),
            "vram_total_gb": round((first.get("vram_total") or 0) / 1024**3, 2),
            "vram_free_gb": round((first.get("vram_free") or 0) / 1024**3, 2),
        }

    # ---------------- 图像 ----------------

    def upload_image(
        self,
        image: Image.Image,
        filename: str,
        subfolder: str = "",
        overwrite: bool = True,
    ) -> str:
        """上传一张 PNG，返回 ComfyUI 侧的图片名（含子目录时形如 sub/name.png）。"""
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        buf.seek(0)
        data: dict[str, str] = {"type": "input", "overwrite": "true" if overwrite else "false"}
        if subfolder:
            data["subfolder"] = subfolder
        resp = self._request(
            "POST", "/upload/image",
            files={"image": (filename, buf.getvalue(), "image/png")},
            data=data,
        )
        try:
            info = resp.json()
        except ValueError as e:
            raise ComfyUIError(f"ComfyUI 上传返回非 JSON：{resp.text[:200]}") from e
        name = str(info.get("name") or filename)
        sub = str(info.get("subfolder") or "")
        return f"{sub}/{name}" if sub else name

    def view_image(
        self,
        filename: str,
        subfolder: str = "",
        folder_type: str = "output",
    ) -> Image.Image:
        """按文件名取回图片。"""
        resp = self._request(
            "GET", "/view",
            params={"filename": filename, "subfolder": subfolder, "type": folder_type},
        )
        try:
            with Image.open(io.BytesIO(resp.content)) as img:
                img.load()
                return img.convert("RGB")
        except (OSError, ValueError) as e:
            raise ComfyUIError(f"ComfyUI 返回的图片无法解析：{e}") from e

    # ---------------- 工作流 ----------------

    def queue(self, prompt: dict[str, Any]) -> str:
        """提交 API 格式工作流，返回 prompt_id。"""
        resp = self._request(
            "POST", "/prompt",
            json={"prompt": prompt, "client_id": self._client_id},
        )
        try:
            data = resp.json()
        except ValueError as e:
            raise ComfyUIError(f"ComfyUI /prompt 返回非 JSON：{resp.text[:300]}") from e

        node_errors = data.get("node_errors") or {}
        if node_errors:
            raise ComfyUIError(_format_node_errors(node_errors))
        error = data.get("error")
        if error:
            raise ComfyUIError(f"ComfyUI 拒绝执行工作流：{error}")
        prompt_id = data.get("prompt_id")
        if not prompt_id:
            raise ComfyUIError(f"ComfyUI 未返回 prompt_id：{data}")
        return str(prompt_id)

    def wait(self, prompt_id: str, poll_interval: float = 0.5) -> dict[str, Any]:
        """轮询 /history 直到任务完成，返回该 prompt 的 history 条目。"""
        deadline = time.monotonic() + self._timeout
        last_state = ""
        while time.monotonic() < deadline:
            resp = self._request("GET", f"/history/{prompt_id}")
            try:
                history = resp.json()
            except ValueError:
                history = {}
            entry = history.get(prompt_id) if isinstance(history, dict) else None
            if isinstance(entry, dict):
                status = entry.get("status") or {}
                if status.get("status_str") == "error" or status.get("completed") is False:
                    messages = status.get("messages") or []
                    raise ComfyUIError(_format_exec_errors(messages) or "ComfyUI 执行失败")
                if status.get("completed") or entry.get("outputs"):
                    return entry
                last_state = str(status.get("status_str") or "pending")
            time.sleep(poll_interval)

        raise ComfyUIError(
            f"等待 ComfyUI 执行超时（{self._timeout:.0f}s，最后状态 {last_state or 'unknown'}）。"
            "工作流过重时可调大「ComfyUI 超时」设置。"
        )

    def run_and_fetch(
        self,
        prompt: dict[str, Any],
        output_node_ids: tuple[str, ...] = (),
    ) -> Image.Image:
        """提交工作流并取回第一张输出图。

        output_node_ids 为空时回退到 history.outputs 中的第一个图像输出。
        """
        prompt_id = self.queue(prompt)
        entry = self.wait(prompt_id)
        outputs = entry.get("outputs") or {}

        ordered: list[str] = [nid for nid in output_node_ids if nid in outputs]
        ordered += [nid for nid in outputs if nid not in ordered]

        for nid in ordered:
            images = (outputs.get(nid) or {}).get("images") or []
            for item in images:
                if not isinstance(item, dict) or not item.get("filename"):
                    continue
                return self.view_image(
                    str(item["filename"]),
                    str(item.get("subfolder") or ""),
                    str(item.get("type") or "output"),
                )
        raise ComfyUIError(
            "ComfyUI 执行完成但没有产出图片。请确认工作流包含「保存图像」节点，"
            "且该节点已连到采样结果。"
        )


def _format_node_errors(node_errors: dict[str, Any]) -> str:
    """把 /prompt 的 node_errors 转成可读文本（常见于模型文件名不符）。"""
    lines: list[str] = ["ComfyUI 校验工作流失败："]
    for nid, info in node_errors.items():
        cls = (info or {}).get("class_type", "?")
        for err in (info or {}).get("errors") or []:
            msg = err.get("message") or err.get("type") or "未知错误"
            details = err.get("details") or ""
            lines.append(f"  节点 {nid}（{cls}）：{msg}{(' — ' + details) if details else ''}")
    return "\n".join(lines)


def _format_exec_errors(messages: list[Any]) -> str:
    """提取执行事件里的异常信息。"""
    for item in messages:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        event, payload = item[0], item[1]
        if event == "execution_error" and isinstance(payload, dict):
            node = payload.get("node_type") or payload.get("node_id") or "?"
            exc = payload.get("exception_message") or payload.get("exception_type") or ""
            return f"ComfyUI 节点执行异常（{node}）：{exc}"
    return ""
