"""ComfyUI 工作流（API 格式）读取与节点绑定。

设计目标：用户在自己的 ComfyUI 里搭好一条"去字修复"工作流，导出 API 格式 JSON，
本模块负责在运行时把「原图 / 遮罩 / 提示词 / 随机种子」注入到正确的节点上。

为什么不让用户手填节点 ID：
    ComfyUI 官方模板每个版本节点 ID 都会变，手填极易填错且难以排查。
    本模块先按节点 class_type 自动识别（Qwen 编辑编码器 / CLIPTextEncode /
    LoadImage / KSampler / SaveImage），识别不到或识别错时，再由用户用
    "节点ID:输入名" 的形式显式覆盖。

API 格式与 UI 格式的区别：
    UI 导出的 workflow.json 是 {nodes: [...], links: [...]} 的可视化结构，
    /prompt 接口只接受 {node_id: {class_type, inputs}} 的可执行图。
    ComfyUI 里需开启「设置 → 启用开发模式选项」后才出现「导出（API）」按钮。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ...exceptions import ConfigError

logger = logging.getLogger("manga_translator")

# 可承接图片文件名的节点（image 输入是字符串文件名）
_IMAGE_CLASSES = ("LoadImage",)
# 专门读取遮罩的节点（多一个 channel 参数）
_MASK_CLASSES = ("LoadImageMask",)
# 提示词节点 → 提示词所在的输入名
_PROMPT_KEYS: dict[str, str] = {
    "TextEncodeQwenImage21": "prompt",
    "TextEncodeQwenImageEditPlus": "prompt",
    "TextEncodeQwenImageEdit": "prompt",
    "CLIPTextEncode": "text",
}
# 采样器 → 种子所在的输入名（按顺序探测）
_SEED_KEYS: dict[str, tuple[str, ...]] = {
    "KSampler": ("seed", "noise_seed"),
    "KSamplerAdvanced": ("noise_seed",),
    "RandomNoise": ("noise_seed",),
    "SamplerCustom": ("noise_seed",),
}
# 输出节点
_OUTPUT_CLASSES = ("SaveImage", "SaveImageAdvanced", "PreviewImage")


@dataclass(frozen=True)
class NodeRef:
    """一个"节点 + 输入名"的引用。"""

    node_id: str
    key: str

    def __str__(self) -> str:
        return f"{self.node_id}:{self.key}"


def parse_node_spec(spec: str) -> NodeRef | None:
    """解析 "12:image" / "12" 形式的节点指定。

    只给节点 ID 时 key 留空，由调用方按节点类型推断。
    """
    text = (spec or "").strip()
    if not text:
        return None
    if ":" in text:
        node_id, key = text.split(":", 1)
        return NodeRef(node_id.strip(), key.strip())
    return NodeRef(text, "")


def load_workflow(path: str | Path) -> dict[str, Any]:
    """读取 API 格式工作流 JSON。

    同时兼容被包了一层的 {"prompt": {...}} 结构（部分教程给出的示例如此）。
    """
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"ComfyUI 工作流文件不存在: {p}")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ConfigError(f"ComfyUI 工作流 JSON 解析失败 {p}: {e}") from e

    if not isinstance(data, dict):
        raise ConfigError(f"ComfyUI 工作流格式异常（顶层不是对象）: {p}")
    # 兼容 {"prompt": {...}} 包装，以及 UI 格式（含 nodes 数组）
    if isinstance(data.get("prompt"), dict):
        data = data["prompt"]
    if "nodes" in data and isinstance(data["nodes"], list):
        raise ConfigError(
            f"这是 ComfyUI 的 UI 格式工作流，不是 API 格式: {p}\n"
            "请在 ComfyUI 设置中启用「开发模式选项」，再用「导出（API）」重新保存。"
        )
    if not data:
        raise ConfigError(f"ComfyUI 工作流为空: {p}")
    return data


def _class_of(node: Any) -> str:
    return str(node.get("class_type", "")) if isinstance(node, dict) else ""


def _inputs_of(node: Any) -> dict[str, Any]:
    if not isinstance(node, dict):
        return {}
    inputs = node.get("inputs")
    return inputs if isinstance(inputs, dict) else {}


def _is_link(value: Any) -> bool:
    """输入值是否为来自其它节点的连线 [node_id, output_index]。"""
    return (
        isinstance(value, list)
        and len(value) == 2
        and isinstance(value[0], str)
        and isinstance(value[1], int)
    )


def _nodes_of_class(workflow: dict[str, Any], classes: tuple[str, ...]) -> list[str]:
    """按节点 ID 自然序返回指定 class_type 的节点 ID。"""
    ids = [nid for nid, node in workflow.items() if _class_of(node) in classes]
    return sorted(ids, key=_id_sort_key)


def _id_sort_key(node_id: str) -> tuple[int, str]:
    return (int(node_id), "") if node_id.isdigit() else (10**9, node_id)


def _positive_feeder(workflow: dict[str, Any]) -> str | None:
    """找到采样器 positive 输入所连的提示词节点 ID。"""
    for nid in _nodes_of_class(workflow, tuple(_SEED_KEYS)):
        pos = _inputs_of(workflow[nid]).get("positive")
        if _is_link(pos):
            return pos[0]
    return None


def _pick_prompt(workflow: dict[str, Any], explicit: NodeRef | None) -> NodeRef | None:
    if explicit is not None:
        key = explicit.key
        if not key:
            key = _PROMPT_KEYS.get(_class_of(workflow.get(explicit.node_id, {})), "prompt")
        return NodeRef(explicit.node_id, key)

    # 优先取采样器正向条件所连的节点，避免误改负向提示词
    feeder = _positive_feeder(workflow)
    if feeder and feeder in workflow:
        cls = _class_of(workflow[feeder])
        if cls in _PROMPT_KEYS:
            return NodeRef(feeder, _PROMPT_KEYS[cls])

    for nid in _nodes_of_class(workflow, tuple(_PROMPT_KEYS)):
        return NodeRef(nid, _PROMPT_KEYS[_class_of(workflow[nid])])
    return None


def _pick_seed(workflow: dict[str, Any], explicit: NodeRef | None) -> NodeRef | None:
    if explicit is not None:
        key = explicit.key
        if not key:
            keys = _SEED_KEYS.get(_class_of(workflow.get(explicit.node_id, {})), ("seed",))
            inputs = _inputs_of(workflow.get(explicit.node_id, {}))
            key = next((k for k in keys if k in inputs), keys[0])
        return NodeRef(explicit.node_id, key)

    for nid in _nodes_of_class(workflow, tuple(_SEED_KEYS)):
        cls = _class_of(workflow[nid])
        inputs = _inputs_of(workflow[nid])
        for key in _SEED_KEYS.get(cls, ("seed",)):
            if key in inputs:
                return NodeRef(nid, key)
    return None


def _pick_image_nodes(
    workflow: dict[str, Any],
    image_spec: NodeRef | None,
    mask_spec: NodeRef | None,
) -> tuple[NodeRef | None, NodeRef | None]:
    """确定「原图」与「遮罩」分别写进哪个 LoadImage 节点。

    规则：
        1. 显式指定优先；
        2. 工作流里存在 LoadImageMask 时，它天然是遮罩节点，其余第一个 LoadImage 是原图；
        3. 只有 LoadImage 时，按节点 ID 升序取前两个（多数 AI 生成的工作流里
           原图在前、遮罩在后；识别不对时用户用显式指定覆盖）。
        4. 只有一个 LoadImage 时，原图与遮罩写到同一节点会被覆盖，故判定为配置错误。
    """
    mask_ids = _nodes_of_class(workflow, _MASK_CLASSES)
    image_ids = _nodes_of_class(workflow, _IMAGE_CLASSES)

    if mask_spec is not None:
        # 显式指定时按用户给定的输入名，未给则用 LoadImage 约定的 "image"
        mask_ref: NodeRef | None = NodeRef(mask_spec.node_id, mask_spec.key or "image")
    elif mask_ids:
        mask_ref = NodeRef(mask_ids[0], "image")
    else:
        mask_ref = None

    if image_spec is not None:
        image_ref: NodeRef | None = NodeRef(image_spec.node_id, image_spec.key or "image")
    else:
        candidates = [nid for nid in image_ids if mask_ref is None or nid != mask_ref.node_id]
        image_ref = NodeRef(candidates[0], "image") if candidates else None

    # 未显式指定遮罩时，用尚未占用的第一个 LoadImage 作为遮罩
    if mask_ref is None:
        leftovers = [nid for nid in image_ids if image_ref is None or nid != image_ref.node_id]
        if leftovers:
            mask_ref = NodeRef(leftovers[0], "image")
        elif image_ref is not None:
            # 只有一个 LoadImage：指向同节点会互相覆盖输入，交给调用方报"需要两个节点"
            mask_ref = image_ref

    return image_ref, mask_ref


@dataclass(frozen=True)
class WorkflowBinding:
    """一条工作流上需要注入的四类节点。"""

    image: NodeRef
    mask: NodeRef
    prompt: NodeRef | None
    seed: NodeRef | None
    outputs: tuple[str, ...]

    def describe(self) -> str:
        return (
            f"原图={self.image} 遮罩={self.mask} "
            f"提示词={self.prompt or '-'} 种子={self.seed or '-'} "
            f"输出节点={','.join(self.outputs) or '-'}"
        )


def bind_workflow(
    workflow: dict[str, Any],
    image_node: str = "",
    mask_node: str = "",
    prompt_node: str = "",
    seed_node: str = "",
) -> WorkflowBinding:
    """解析工作流并返回节点绑定结果。

    Raises:
        ConfigError: 找不到原图/遮罩节点，或原图与遮罩指向同一节点。
    """
    image_ref, mask_ref = _pick_image_nodes(
        workflow, parse_node_spec(image_node), parse_node_spec(mask_node),
    )
    if image_ref is None:
        raise ConfigError(
            "ComfyUI 工作流中未找到 LoadImage 节点，无法注入原图。"
            "请确认工作流包含「加载图像」节点，或在设置中显式指定节点 ID。"
        )
    if mask_ref is None:
        raise ConfigError(
            "ComfyUI 工作流中未找到可接收遮罩的节点。\n"
            "去字修复需要把文字遮罩送进工作流（Qwen 编辑用第二张参考图，SD 系用 LoadImageMask），"
            "请在工作流中增加一个「加载图像」节点专门接收遮罩，或在设置中显式指定遮罩节点。"
        )
    if image_ref.node_id == mask_ref.node_id:
        raise ConfigError(
            f"原图与遮罩指向了同一个节点 {image_ref.node_id}，"
            "工作流需要两个独立的图像输入节点（一个原图、一个遮罩）。"
        )
    for ref in (image_ref, mask_ref):
        if ref.node_id not in workflow:
            raise ConfigError(f"指定的节点 ID 在工作流中不存在: {ref.node_id}")

    outputs = tuple(_nodes_of_class(workflow, _OUTPUT_CLASSES))
    if not outputs:
        logger.warning(
            "ComfyUI 工作流未找到 SaveImage / PreviewImage 节点，"
            "将改为从 /history 的全部输出里取第一张图",
        )
    return WorkflowBinding(
        image=image_ref,
        mask=mask_ref,
        prompt=_pick_prompt(workflow, parse_node_spec(prompt_node)),
        seed=_pick_seed(workflow, parse_node_spec(seed_node)),
        outputs=outputs,
    )


def inspect_workflow(
    workflow: dict[str, Any],
    image_node: str = "",
    mask_node: str = "",
    prompt_node: str = "",
    seed_node: str = "",
) -> dict[str, Any]:
    """返回可读的节点清单与绑定结果，供设置页「探测节点」按钮展示。"""
    nodes = []
    for nid in sorted(workflow, key=_id_sort_key):
        node = workflow[nid]
        nodes.append({
            "node_id": nid,
            "class_type": _class_of(node),
            "input_keys": sorted(_inputs_of(node)),
        })
    try:
        binding = bind_workflow(workflow, image_node, mask_node, prompt_node, seed_node)
        bound = {
            "image": str(binding.image),
            "mask": str(binding.mask),
            "prompt": str(binding.prompt) if binding.prompt else None,
            "seed": str(binding.seed) if binding.seed else None,
            "outputs": list(binding.outputs),
            "description": binding.describe(),
        }
        error = None
    except ConfigError as e:
        bound = {}
        error = str(e)
    return {"nodes": nodes, "binding": bound, "error": error}
