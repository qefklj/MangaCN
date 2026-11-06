"""ComfyUI 工作流修复后端（Qwen-Image 系 / SD 系通用）。

定位
----
把项目里的「原图 + 文字遮罩」送进一条**用户自己在 ComfyUI 里搭好的工作流**，
取回修复结果，只把遮罩区域贴回原图。模型与采样参数全部由工作流决定，
本后端只负责三件事：裁上下文、注入输入、按遮罩贴回。

与 sd_inpainting 后端的区别
--------------------------
    sd_inpainting：进程内加载 diffusers + SD1.5 权重，固定管线，显存与项目共享。
    comfyui_qwen：不加载任何权重，HTTP 调外部 ComfyUI；可跑 Qwen-Image-2.1 /
                  Qwen-Image-Edit 这类 7B~20B 模型，显存由 ComfyUI 进程管理。

遮罩语义
--------
发给 ComfyUI 的遮罩图：白色（255）= 要擦掉的文字区域，黑色（0）= 保留。
不同工作流怎么用这张图由用户决定：
    - Qwen-Image-2.1 编辑：作为 image_2 参考图，提示词说明"擦除白色区域文字"；
    - SD 系 inpaint：接 LoadImageMask 或 VAEEncodeForInpaint 的 mask 输入；
    - 也可只用原图 + 提示词，遮罩仅用于本地贴回（此时把遮罩接到任意未使用节点）。

贴回策略
--------
推理结果按遮罩羽化贴回，遮罩外像素保持原图不变 —— 避免整图被模型重绘后
背景/线条被"洗"一遍导致与其他图风格不一致。
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageFilter

from ...exceptions import ConfigError
from .base import (
    BBox,
    InpainterMixin,
    clamp_bbox,
)
from .comfyui_client import ComfyUIClient, ComfyUIError
from .comfyui_workflow import WorkflowBinding, bind_workflow, load_workflow

logger = logging.getLogger("manga_translator")

# 内置 Qwen-Image-2.1 去字工作流（未填 comfy_workflow_path 时使用）
_BUNDLED_WORKFLOW = "qwen_image_2.1_remove_text_api.json"
_PROJECT_ROOT = Path(__file__).resolve().parents[3]


def bundled_workflow_path() -> Path:
    """内置 Qwen-Image-2.1 去字工作流的绝对路径。"""
    return _PROJECT_ROOT / "workflows" / _BUNDLED_WORKFLOW

# 默认去字提示词：实测 Qwen-Image-2.1（Turbo 6 步）对这句中文指令的响应最直接，
# 会连带清掉遮罩外的文字，但贴回只取遮罩区域，因此不影响画面其它部分。
DEFAULT_COMFY_PROMPT = "去掉图片内的文字"

# 无字版提示词（纯背景，适合气泡内纯色/网点区域）
DEFAULT_COMFY_PROMPT_DIALOGUE = (
    "Remove all text, letters and speech-bubble lettering inside the white masked area of "
    "<image2>. Fill the area with the surrounding background (paper white, flat color or "
    "screentone) so it becomes an empty speech bubble with no residual strokes. Keep the "
    "bubble outline and everything outside the mask unchanged."
)

# 上下文扩边比例（相对 bbox 长边），给模型足够的背景参考
_DEFAULT_CONTEXT_RATIO = 0.6
# 画布长边上限：超过则等比缩小推理，结果再放回。Qwen-Image-2.1 原生 2K，
# 1024~1536 是"质量/速度"较稳的区间。
_DEFAULT_MAX_SIDE = 1280
# 画布短边下限，避免极小 canvas 被放大推理导致糊
_MIN_SIDE = 256
# 贴回羽化半径
_FEATHER = 3

_workflow_lock = threading.Lock()
_workflow_cache: dict[str, tuple[float, dict[str, Any], WorkflowBinding]] = {}


class ComfyUIWorkflowInpainter(InpainterMixin):
    """通过 ComfyUI 工作流执行去字修复。"""

    name = "comfyui_qwen"

    def __init__(
        self,
        models_dir: Path | None = None,
        device: str = "auto",
        comfy_base_url: str = "http://127.0.0.1:8188",
        comfy_workflow_path: str = "",
        comfy_prompt: str = DEFAULT_COMFY_PROMPT,
        comfy_timeout: float = 300.0,
        comfy_context_ratio: float = _DEFAULT_CONTEXT_RATIO,
        comfy_max_side: int = _DEFAULT_MAX_SIDE,
        comfy_steps: int = 0,
        comfy_cfg: float = 0.0,
        comfy_denoise: float = 0.0,
        comfy_seed: int = -1,
        comfy_image_node: str = "",
        comfy_mask_node: str = "",
        comfy_prompt_node: str = "",
        comfy_seed_node: str = "",
        **kwargs: Any,
    ) -> None:
        """初始化。

        参数统一加 comfy_ 前缀，避免与 sd_inpainting 后端的同义参数
        （prompt / denoise / steps）在工厂统一调用时互相覆盖。

        Args:
            models_dir / device: 与工厂统一签名兼容，本后端不使用（模型在 ComfyUI 侧）。
            comfy_base_url: ComfyUI 服务地址，如 http://127.0.0.1:8188。
            comfy_workflow_path: API 格式工作流 JSON 路径（相对路径按项目根解析）。
            comfy_prompt: 注入到提示词节点的指令。
            comfy_timeout: 单次工作流执行超时（秒）。
            comfy_context_ratio: bbox 外扩比例，越大给模型的背景越多、单次越慢。
            comfy_max_side: 送进 ComfyUI 的画布长边上限。
            comfy_steps / comfy_cfg / comfy_denoise: >0 时覆盖工作流采样参数，0=不覆盖。
            comfy_seed: >=0 时固定种子，-1=每次随机。
            comfy_image_node / comfy_mask_node / comfy_prompt_node / comfy_seed_node:
                留空自动识别，格式 "节点ID" 或 "节点ID:输入名"。
        """
        self._base_url = comfy_base_url
        self._workflow_path = (comfy_workflow_path or "").strip()
        self._prompt = (comfy_prompt or DEFAULT_COMFY_PROMPT).strip() or DEFAULT_COMFY_PROMPT
        self._timeout = max(10.0, float(comfy_timeout))
        self._context_ratio = max(0.0, min(3.0, float(comfy_context_ratio)))
        self._max_side = max(_MIN_SIDE, int(comfy_max_side))
        self._steps = max(0, int(comfy_steps))
        self._cfg = max(0.0, float(comfy_cfg))
        self._denoise = max(0.0, min(1.0, float(comfy_denoise)))
        self._seed = int(comfy_seed)
        self._node_specs = (
            comfy_image_node, comfy_mask_node, comfy_prompt_node, comfy_seed_node,
        )
        self._client: ComfyUIClient | None = None
        self._client_lock = threading.Lock()

        # 启动即校验一次，避免跑完 OCR 才在嵌字阶段报错
        self._binding = self._load_binding()

    # ------------------------------------------------------------------
    # 工作流加载
    # ------------------------------------------------------------------

    def _resolved_workflow_path(self) -> Path:
        if not self._workflow_path:
            bundled = bundled_workflow_path()
            if bundled.is_file():
                return bundled
            raise ConfigError(
                "未指定 ComfyUI 工作流文件，且内置模板缺失: "
                f"{bundled}\n请重新安装项目或在设置页填写自己的 API 格式工作流。"
            )
        p = Path(self._workflow_path)
        if p.is_file():
            return p
        # 相对路径回退到项目根（包安装目录的上一级）与 cwd
        for base in (Path(__file__).resolve().parents[3], Path.cwd()):
            candidate = base / p
            if candidate.is_file():
                return candidate
        raise ConfigError(f"ComfyUI 工作流文件不存在: {self._workflow_path}")

    def _load_binding(self) -> WorkflowBinding:
        """读取并绑定点位；按 mtime 缓存，改完工作流无需重启。"""
        path = self._resolved_workflow_path()
        mtime = path.stat().st_mtime
        key = str(path)
        with _workflow_lock:
            cached = _workflow_cache.get(key)
            if cached and cached[0] == mtime:
                return cached[2]
        workflow = load_workflow(path)
        binding = bind_workflow(workflow, *self._node_specs)
        with _workflow_lock:
            _workflow_cache[key] = (mtime, workflow, binding)
        logger.info("ComfyUI 工作流已绑定：%s（%s）", path.name, binding.describe())
        return binding

    def _workflow_template(self) -> dict[str, Any]:
        """取工作流模板的只读副本源（调用方负责深拷贝）。"""
        self._load_binding()  # 确保缓存已按最新 mtime 刷新
        with _workflow_lock:
            cached = _workflow_cache.get(str(self._resolved_workflow_path()))
            return cached[1] if cached else {}

    def _get_client(self) -> ComfyUIClient:
        with self._client_lock:
            if self._client is None:
                self._client = ComfyUIClient(self._base_url, timeout=self._timeout)
            return self._client

    def close(self) -> None:
        with self._client_lock:
            if self._client is not None:
                self._client.close()
                self._client = None

    # ------------------------------------------------------------------
    # 画布与遮罩
    # ------------------------------------------------------------------

    def _build_canvas(self, img_w: int, img_h: int, bboxes: list[BBox]) -> BBox:
        """按所有 bbox 的并集外扩上下文，得到推理画布（对齐到 32 的倍数）。"""
        x1 = min(b[0] for b in bboxes)
        y1 = min(b[1] for b in bboxes)
        x2 = max(b[2] for b in bboxes)
        y2 = max(b[3] for b in bboxes)

        bw = max(1, x2 - x1)
        bh = max(1, y2 - y1)
        pad = int(max(bw, bh) * self._context_ratio)
        # 小图也至少给一点上下文，否则模型没有可参考的背景
        pad = max(pad, 24)

        cx1 = max(0, x1 - pad)
        cy1 = max(0, y1 - pad)
        cx2 = min(img_w, x2 + pad)
        cy2 = min(img_h, y2 + pad)

        # 短边补足到 _MIN_SIDE（原图更小时以原图边界为准）
        cw = cx2 - cx1
        ch = cy2 - cy1
        if cw < _MIN_SIDE:
            grow = min(_MIN_SIDE - cw, img_w - cw)
            right = min(grow, img_w - cx2)
            cx2 += right
            cx1 -= grow - right
        if ch < _MIN_SIDE:
            grow = min(_MIN_SIDE - ch, img_h - ch)
            bottom = min(grow, img_h - cy2)
            cy2 += bottom
            cy1 -= grow - bottom

        # 对齐到 32 的倍数（Qwen VAE 16×压缩，ComfyUI 建议 32 对齐）
        def _align(v: int, limit: int, up: bool) -> int:
            if up:
                aligned = ((v + 31) // 32) * 32
                return min(limit, aligned)
            aligned = (v // 32) * 32
            return max(0, aligned)

        cx1 = _align(cx1, img_w, up=False)
        cy1 = _align(cy1, img_h, up=False)
        cx2 = _align(cx2, img_w, up=True)
        cy2 = _align(cy2, img_h, up=True)
        if cx2 - cx1 < 32:
            cx2 = min(img_w, cx1 + 32)
        if cy2 - cy1 < 32:
            cy2 = min(img_h, cy1 + 32)
        return (cx1, cy1, cx2, cy2)

    def _text_mask_array(
        self,
        img_w: int,
        img_h: int,
        bboxes: list[BBox],
        mask_paths: list[str | None] | None,
        dilate_px: int,
    ) -> np.ndarray:
        """构建整图文字遮罩（0/255），优先用 OCR 精确 mask，缺失则用 bbox 矩形。"""
        mask = np.zeros((img_h, img_w), dtype=np.uint8)
        for i, bbox in enumerate(bboxes):
            path = mask_paths[i] if mask_paths and i < len(mask_paths) else None
            sub = None
            if path:
                try:
                    with Image.open(path) as m:
                        loaded = m.convert("L")
                    if loaded.size == (img_w, img_h):
                        sub = np.array(loaded, dtype=np.uint8)
                    else:
                        logger.warning(
                            "mask 尺寸 %s 与原图 %s 不一致，回退 bbox 矩形",
                            loaded.size, (img_w, img_h),
                        )
                except (OSError, ValueError, RuntimeError) as e:
                    logger.warning("mask 加载失败，回退 bbox 矩形: %s", e)
            if sub is None:
                sub = np.zeros((img_h, img_w), dtype=np.uint8)
                x1, y1, x2, y2 = clamp_bbox(bbox, img_w, img_h)
                sub[y1:y2, x1:x2] = 255
            mask = np.maximum(mask, sub)

        if dilate_px > 0:
            size = 2 * int(dilate_px) + 1
            mask_img = Image.fromarray(mask, "L").filter(ImageFilter.MaxFilter(size))
            mask = np.array(mask_img, dtype=np.uint8)
        return mask

    # ------------------------------------------------------------------
    # 工作流注入与执行
    # ------------------------------------------------------------------

    def _build_prompt(
        self,
        binding: WorkflowBinding,
        image_name: str,
        mask_name: str,
    ) -> dict[str, Any]:
        """深拷贝模板并写入本次输入。"""
        import copy

        prompt = copy.deepcopy(self._workflow_template())
        prompt[binding.image.node_id].setdefault("inputs", {})[binding.image.key] = image_name
        prompt[binding.mask.node_id].setdefault("inputs", {})[binding.mask.key] = mask_name

        if binding.prompt is not None:
            node = prompt.get(binding.prompt.node_id)
            if isinstance(node, dict):
                node.setdefault("inputs", {})[binding.prompt.key] = self._prompt

        seed = self._seed if self._seed >= 0 else int(time.time() * 1000) % (2**63 - 1)
        if binding.seed is not None:
            node = prompt.get(binding.seed.node_id)
            if isinstance(node, dict):
                node.setdefault("inputs", {})[binding.seed.key] = seed

        # 采样参数覆盖：只改工作流里真实存在的键，避免把 KSampler 变成非法输入
        for nid, node in prompt.items():
            if not isinstance(node, dict):
                continue
            inputs = node.get("inputs")
            if not isinstance(inputs, dict):
                continue
            if "steps" in inputs and self._steps > 0:
                inputs["steps"] = self._steps
            if "cfg" in inputs and self._cfg > 0:
                inputs["cfg"] = self._cfg
            if "denoise" in inputs and self._denoise > 0:
                inputs["denoise"] = self._denoise
            # 未显式绑定种子时，顺手把其它采样器的种子也随机化，避免多次跑出同图
            if (
                "seed" in inputs
                and isinstance(inputs["seed"], int)
                and (binding.seed is None or nid != binding.seed.node_id)
            ):
                inputs["seed"] = (seed + int(nid) if str(nid).isdigit() else seed)
        return prompt

    def _run(
        self,
        crop: Image.Image,
        mask_crop: Image.Image,
    ) -> Image.Image:
        """把裁剪块送进工作流，返回同尺寸的修复结果。"""
        binding = self._load_binding()
        client = self._get_client()
        token = f"{int(time.time() * 1000)}_{id(crop)}"
        image_name = client.upload_image(crop, f"mangacn_{token}_src.png")
        mask_name = client.upload_image(mask_crop, f"mangacn_{token}_mask.png")

        prompt = self._build_prompt(binding, image_name, mask_name)
        started = time.monotonic()
        try:
            result = client.run_and_fetch(prompt, binding.outputs)
        except ComfyUIError:
            # 连接池可能已被服务端重启打断，丢弃后由下次调用重建
            self.close()
            raise
        elapsed = time.monotonic() - started
        logger.info("ComfyUI 修复完成：%dx%d 用时 %.1fs", crop.width, crop.height, elapsed)

        if result.size != crop.size:
            logger.warning(
                "ComfyUI 返回尺寸 %s 与输入 %s 不一致，已缩放对齐",
                result.size, crop.size,
            )
            result = result.resize(crop.size, Image.LANCZOS)
        return result

    # ------------------------------------------------------------------
    # 贴回
    # ------------------------------------------------------------------

    @staticmethod
    def _paste(
        base: Image.Image,
        restored: Image.Image,
        mask: np.ndarray,
        canvas_bbox: BBox,
    ) -> Image.Image:
        """把 restored 中遮罩覆盖的部分羽化贴回 base（整图尺寸）。"""
        x1, y1, x2, y2 = canvas_bbox
        base_arr = np.array(base, dtype=np.float32)
        rest_arr = np.array(restored, dtype=np.float32)

        crop_mask = mask[y1:y2, x1:x2]
        alpha_img = Image.fromarray(crop_mask, "L").filter(
            ImageFilter.GaussianBlur(radius=_FEATHER)
        )
        alpha = np.array(alpha_img, dtype=np.float32) / 255.0
        alpha = np.clip(alpha * 1.35, 0.0, 1.0)  # 略微吃掉羽化边缘，避免文字残影
        alpha3 = np.repeat(alpha[:, :, None], 3, axis=2)

        region = base_arr[y1:y2, x1:x2]
        blended = region * (1 - alpha3) + rest_arr * alpha3
        base_arr[y1:y2, x1:x2] = blended
        return Image.fromarray(np.clip(base_arr, 0, 255).astype(np.uint8), "RGB")

    def _infer_group(
        self,
        img: Image.Image,
        bboxes: list[BBox],
        mask: np.ndarray,
    ) -> Image.Image:
        """对一组 bbox 走一次工作流。"""
        w, h = img.size
        canvas = self._build_canvas(w, h, bboxes)
        crop = img.crop(canvas)
        mask_crop = Image.fromarray(mask[canvas[1]:canvas[3], canvas[0]:canvas[2]], "L").convert("RGB")

        # 大画布等比缩小推理，结果再放大回来
        long_side = max(crop.width, crop.height)
        scale = 1.0
        if long_side > self._max_side:
            scale = self._max_side / long_side
            target = (max(32, int(crop.width * scale)), max(32, int(crop.height * scale)))
            target = ((target[0] + 31) // 32 * 32, (target[1] + 31) // 32 * 32)
            crop_in = crop.resize(target, Image.LANCZOS)
            mask_in = mask_crop.resize(target, Image.LANCZOS)
            logger.info(
                "ComfyUI 画布 %dx%d 超过上限 %d，缩小到 %dx%d 推理",
                crop.width, crop.height, self._max_side, *target,
            )
        else:
            crop_in, mask_in = crop, mask_crop

        restored = self._run(crop_in, mask_in)
        if scale != 1.0:
            restored = restored.resize(crop.size, Image.LANCZOS)
        return self._paste(img, restored, mask, canvas)

    # ------------------------------------------------------------------
    # 后端接口
    # ------------------------------------------------------------------

    def fill(
        self,
        image: Image.Image,
        bbox: BBox,
        mask: np.ndarray | None = None,
        mask_dilate_px: int = 0,
        color_block_report: list[str] | None = None,
        report_id: str | None = None,
    ) -> Image.Image:
        """单块修复。mask 为整图尺寸 0/255 文字遮罩时按精确形状处理。"""
        img = image.convert("RGB").copy()
        w, h = img.size
        clamped = clamp_bbox(bbox, w, h)
        if clamped[2] <= clamped[0] or clamped[3] <= clamped[1]:
            return img

        if mask is not None and mask.shape == (h, w):
            full = np.where(mask > 127, 255, 0).astype(np.uint8)
        else:
            full = np.zeros((h, w), dtype=np.uint8)
            full[clamped[1]:clamped[3], clamped[0]:clamped[2]] = 255

        dilate = int(mask_dilate_px) + max(2, int(max(
            clamped[2] - clamped[0], clamped[3] - clamped[1],
        ) * 0.02))
        if dilate > 0:
            size = 2 * dilate + 1
            full = np.array(
                Image.fromarray(full, "L").filter(ImageFilter.MaxFilter(size)),
                dtype=np.uint8,
            )

        return self._infer_group(img, [clamped], full)

    def fill_many(
        self,
        image: Image.Image,
        bboxes: list[BBox],
        fill_expand_ratio: float = 0.0,
        mask_paths: list[str | None] | None = None,
        mask_dilate_px: int = 0,
        color_block_report: list[str] | None = None,
        report_ids: list[str] | None = None,
    ) -> Image.Image:
        """多块修复：默认合并为一张画布单次推理，画布过大时按空间聚类分批。"""
        img = image.convert("RGB").copy()
        if not bboxes:
            return img
        w, h = img.size
        cleaned = [clamp_bbox(b, w, h) for b in bboxes]
        cleaned = [b for b in cleaned if b[2] > b[0] and b[3] > b[1]]
        if not cleaned:
            return img

        # fill_expand_ratio 转为额外膨胀像素（与其它后端的语义保持一致）
        extra = 0
        if fill_expand_ratio > 0:
            extra = int(max(
                max(b[2] - b[0], b[3] - b[1]) for b in cleaned
            ) * fill_expand_ratio)
        mask = self._text_mask_array(
            w, h, cleaned, mask_paths, int(mask_dilate_px) + extra,
        )

        groups = self._group_bboxes(cleaned, w, h)
        result = img
        for idx, group in enumerate(groups):
            if len(groups) > 1:
                logger.info("ComfyUI 分批修复：第 %d/%d 组（%d 块）", idx + 1, len(groups), len(group))
            try:
                result = self._infer_group(result, group, mask)
            except (ComfyUIError, ConfigError) as e:
                # 分批时单组失败不应整图作废：记录并保留该组原样
                if len(groups) == 1:
                    raise
                logger.error("ComfyUI 第 %d 组修复失败，保留该区域原图: %s", idx + 1, e)
        return result

    def _group_bboxes(self, bboxes: list[BBox], img_w: int, img_h: int) -> list[list[BBox]]:
        """按画布上限把 bbox 分成若干组。

        先整体成组；若并集画布超出 max_side 的平方预算，则按面积预算贪心装箱。
        """
        canvas = self._build_canvas(img_w, img_h, bboxes)
        budget = float(self._max_side) ** 2
        cw = canvas[2] - canvas[0]
        ch = canvas[3] - canvas[1]
        if cw * ch <= budget:
            return [bboxes]

        # 按 bbox 面积降序贪心装箱，每箱并集面积不超过预算
        order = sorted(bboxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True)
        groups: list[list[BBox]] = []
        boxes: list[BBox] = []
        for bbox in order:
            if not boxes:
                boxes = [bbox]
                continue
            trial = self._build_canvas(img_w, img_h, boxes + [bbox])
            if (trial[2] - trial[0]) * (trial[3] - trial[1]) <= budget:
                boxes.append(bbox)
            else:
                groups.append(boxes)
                boxes = [bbox]
        if boxes:
            groups.append(boxes)
        # 保持阅读顺序，便于日志定位
        return [sorted(g, key=lambda b: (b[1], b[0])) for g in groups]

    # ------------------------------------------------------------------
    # 设置页自检
    # ------------------------------------------------------------------

    def self_check(self) -> dict[str, Any]:
        """返回连通性 + 工作流绑定摘要，供设置页「测试 ComfyUI」按钮调用。"""
        info: dict[str, Any] = {"workflow": str(self._resolved_workflow_path())}
        try:
            info.update(self._get_client().probe())
        except ComfyUIError as e:
            info["error"] = str(e)
        try:
            binding = self._load_binding()
            info["binding"] = binding.describe()
        except ConfigError as e:
            info["binding_error"] = str(e)
        return info
