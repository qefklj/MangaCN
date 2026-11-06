"""ComfyUI 工作流修复后端测试（V2.6）。

覆盖三类关注点：
1. 工作流节点绑定：自动识别原图/遮罩/提示词/种子，显式覆盖，以及各类配置错误；
2. 后端行为：画布外扩、遮罩构建、遮罩外像素不被改写、分批处理；
3. 通信层错误：连通失败与节点校验失败都能给出可操作的中文提示。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from manga_translator.exceptions import ConfigError
from manga_translator.infrastructure.inpainter.comfyui_client import (
    ComfyUIClient,
    ComfyUIError,
)
from manga_translator.infrastructure.inpainter.comfyui_workflow import (
    bind_workflow,
    inspect_workflow,
    load_workflow,
    parse_node_spec,
)
from manga_translator.infrastructure.inpainter.comfyui_workflow_inpainter import (
    ComfyUIWorkflowInpainter,
)

# Qwen-Image-2.1 编辑工作流的最小结构：
# image_1 = 待编辑原图，image_2 = 遮罩参考图
QWEN_WORKFLOW = {
    "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "qwen_image_2.1.safetensors"}},
    "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3vl_8b.safetensors", "type": "qwen_image"}},
    "3": {"class_type": "VAELoader", "inputs": {"vae_name": "qwen_vae.safetensors"}},
    "10": {"class_type": "LoadImage", "inputs": {"image": "placeholder.png"}},
    "11": {"class_type": "LoadImage", "inputs": {"image": "mask.png"}},
    "20": {
        "class_type": "TextEncodeQwenImage21",
        "inputs": {
            "clip": ["2", 0],
            "vae": ["3", 0],
            "prompt": "orig",
            "negative_prompt": "",
            "resolution": 1024,
            "image_1": ["10", 0],
            "image_2": ["11", 0],
        },
    },
    "30": {
        "class_type": "KSampler",
        "inputs": {
            "model": ["1", 0],
            "positive": ["20", 0],
            "negative": ["20", 1],
            "latent_image": ["20", 2],
            "seed": 1,
            "steps": 25,
            "cfg": 1.0,
            "denoise": 1.0,
            "sampler_name": "euler",
            "scheduler": "simple",
        },
    },
    "40": {"class_type": "VAEDecode", "inputs": {"samples": ["30", 0], "vae": ["3", 0]}},
    "50": {"class_type": "SaveImage", "inputs": {"images": ["40", 0], "filename_prefix": "out"}},
}


@pytest.fixture
def workflow_file(tmp_path: Path) -> Path:
    p = tmp_path / "qwen_remove_text.json"
    p.write_text(json.dumps(QWEN_WORKFLOW), encoding="utf-8")
    return p


@pytest.fixture
def inp(workflow_file: Path) -> ComfyUIWorkflowInpainter:
    return ComfyUIWorkflowInpainter(comfy_workflow_path=str(workflow_file))


# ---------------------------------------------------------------------------
# 节点绑定
# ---------------------------------------------------------------------------


def test_bind_auto_detects_nodes():
    binding = bind_workflow(QWEN_WORKFLOW)
    assert binding.image.node_id == "10"
    assert binding.mask.node_id == "11"
    assert binding.prompt.node_id == "20"
    assert binding.prompt.key == "prompt"
    assert binding.seed.node_id == "30"
    assert binding.seed.key == "seed"
    assert binding.outputs == ("50",)


def test_bind_prefers_positive_feeder_over_negative(tmp_path: Path):
    """负向提示词节点 ID 更小时，不应被误当成正向提示词节点。"""
    wf = {
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": "bad"}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": "good"}},
        "9": {"class_type": "LoadImage", "inputs": {"image": "a.png"}},
        "8": {"class_type": "LoadImage", "inputs": {"image": "b.png"}},
        "7": {
            "class_type": "KSampler",
            "inputs": {"positive": ["6", 0], "negative": ["5", 0], "seed": 0},
        },
    }
    binding = bind_workflow(wf)
    assert binding.prompt.node_id == "6"


def test_bind_explicit_override():
    binding = bind_workflow(
        QWEN_WORKFLOW,
        image_node="11",
        mask_node="10",
        prompt_node="20:negative_prompt",
        seed_node="30:seed",
    )
    assert binding.image.node_id == "11"
    assert binding.mask.node_id == "10"
    assert binding.prompt.key == "negative_prompt"


def test_bind_uses_load_image_mask_when_present():
    wf = {
        "1": {"class_type": "LoadImage", "inputs": {"image": "src.png"}},
        "2": {"class_type": "LoadImageMask", "inputs": {"image": "m.png", "channel": "red"}},
        "3": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}},
    }
    binding = bind_workflow(wf)
    assert binding.image.node_id == "1"
    assert binding.mask.node_id == "2"


def test_bind_single_image_node_rejected():
    wf = {
        "1": {"class_type": "LoadImage", "inputs": {"image": "src.png"}},
        "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}},
    }
    with pytest.raises(ConfigError, match="同一个节点"):
        bind_workflow(wf)


def test_bind_missing_image_node_rejected():
    wf = {"1": {"class_type": "KSampler", "inputs": {"seed": 1}}}
    with pytest.raises(ConfigError, match="LoadImage"):
        bind_workflow(wf)


def test_bind_missing_node_id_rejected():
    with pytest.raises(ConfigError, match="不存在"):
        bind_workflow(QWEN_WORKFLOW, image_node="999")


def test_parse_node_spec():
    assert parse_node_spec("") is None
    assert str(parse_node_spec("12")) == "12:"
    ref = parse_node_spec("12:image")
    assert (ref.node_id, ref.key) == ("12", "image")


def test_load_workflow_rejects_ui_format(tmp_path: Path):
    p = tmp_path / "ui.json"
    p.write_text(json.dumps({"nodes": [], "links": []}), encoding="utf-8")
    with pytest.raises(ConfigError, match="API 格式"):
        load_workflow(p)


def test_load_workflow_accepts_prompt_wrapper(tmp_path: Path):
    p = tmp_path / "wrapped.json"
    p.write_text(json.dumps({"prompt": QWEN_WORKFLOW}), encoding="utf-8")
    assert load_workflow(p) == QWEN_WORKFLOW


def test_inspect_reports_binding_and_nodes():
    info = inspect_workflow(QWEN_WORKFLOW)
    assert info["error"] is None
    assert info["binding"]["image"] == "10:image"
    assert info["binding"]["mask"] == "11:image"
    assert any(n["class_type"] == "TextEncodeQwenImage21" for n in info["nodes"])


def test_inp_init_accepts_empty_path_via_bundled_template():
    """留空不再报错：直接绑定内置 Qwen2.1 模板。"""
    inp = ComfyUIWorkflowInpainter(comfy_workflow_path="")
    assert inp._binding.prompt.key == "prompt"


# ---------------------------------------------------------------------------
# 画布与遮罩
# ---------------------------------------------------------------------------


def test_build_canvas_adds_context_and_aligns(inp):
    canvas = inp._build_canvas(1200, 1600, [(400, 500, 600, 700)])
    x1, y1, x2, y2 = canvas
    # 向外扩出上下文
    assert x1 < 400 and y1 < 500 and x2 > 600 and y2 > 700
    # 对齐到 32 的倍数
    assert x1 % 32 == 0 and y1 % 32 == 0
    assert (x2 - x1) % 32 == 0 and (y2 - y1) % 32 == 0
    # 不越界
    assert 0 <= x1 and 0 <= y1 and x2 <= 1200 and y2 <= 1600


def test_build_canvas_respects_image_bounds(inp):
    """整图作为并集时不得越界，且宽高按 32 对齐。"""
    canvas = inp._build_canvas(300, 200, [(0, 0, 300, 200)])
    x1, y1, x2, y2 = canvas
    assert (x1, y1) == (0, 0)
    assert x2 <= 300 and y2 <= 200
    assert (x2 - x1) % 32 == 0 or x2 == 300
    assert (y2 - y1) % 32 == 0 or y2 == 200


def test_text_mask_uses_bbox_when_mask_missing(inp):
    mask = inp._text_mask_array(100, 100, [(10, 20, 30, 40)], [None], 0)
    assert mask[25, 20] == 255
    assert mask[5, 5] == 0
    assert mask.sum() > 0


def test_text_mask_merges_multiple_bboxes(inp):
    mask = inp._text_mask_array(200, 200, [(10, 10, 40, 40), (120, 120, 160, 160)], None, 0)
    assert mask[20, 20] == 255
    assert mask[140, 140] == 255
    assert mask[80, 80] == 0


def test_text_mask_dilates(inp):
    base = inp._text_mask_array(100, 100, [(40, 40, 60, 60)], None, 0)
    grown = inp._text_mask_array(100, 100, [(40, 40, 60, 60)], None, 5)
    assert grown.sum() > base.sum()
    assert grown[38, 50] == 255


# ---------------------------------------------------------------------------
# 修复行为（mock 掉 ComfyUI 通信）
# ---------------------------------------------------------------------------


def _fake_run(self, crop, mask_crop):
    """模拟工作流：把遮罩区域填成纯红，遮罩外保留原样。"""
    arr = np.array(crop, dtype=np.uint8).copy()
    m = np.array(mask_crop.convert("L"))
    arr[m > 127] = (255, 0, 0)
    return Image.fromarray(arr, "RGB")


def test_fill_many_only_replaces_masked_pixels(inp, monkeypatch):
    monkeypatch.setattr(ComfyUIWorkflowInpainter, "_run", _fake_run)
    img = Image.new("RGB", (400, 400), (255, 255, 255))
    out = inp.fill_many(img, [(100, 100, 160, 160)], mask_dilate_px=0)

    arr = np.array(out)
    # bbox 中心被替换
    assert tuple(arr[130, 130]) == (255, 0, 0)
    # 远离 bbox 的角落保持不变
    assert tuple(arr[5, 5]) == (255, 255, 255)


def test_fill_many_returns_copy_when_no_bbox(inp):
    img = Image.new("RGB", (50, 50), (10, 20, 30))
    out = inp.fill_many(img, [])
    assert out is not img
    assert np.array_equal(np.array(out), np.array(img))


def test_fill_single_bbox(inp, monkeypatch):
    monkeypatch.setattr(ComfyUIWorkflowInpainter, "_run", _fake_run)
    img = Image.new("RGB", (200, 200), (0, 0, 0))
    out = inp.fill(img, (50, 50, 100, 100))
    assert tuple(np.array(out)[75, 75]) == (255, 0, 0)
    assert tuple(np.array(out)[5, 5]) == (0, 0, 0)


def test_group_bboxes_splits_when_canvas_too_large(inp):
    """跨越大半张图的两块文字应被拆成两批，避免超出画布预算。"""
    inp._max_side = 512
    groups = inp._group_bboxes([(0, 0, 60, 60), (1800, 1800, 1860, 1860)], 2000, 2000)
    assert len(groups) == 2


def test_build_prompt_injects_inputs(inp):
    binding = inp._binding
    prompt = inp._build_prompt(binding, "src.png", "mask.png")
    assert prompt["10"]["inputs"]["image"] == "src.png"
    assert prompt["11"]["inputs"]["image"] == "mask.png"
    assert prompt["20"]["inputs"]["prompt"] == inp._prompt
    # 模板本身不被修改
    assert QWEN_WORKFLOW["10"]["inputs"]["image"] == "placeholder.png"


def test_build_prompt_overrides_sampler_params(workflow_file: Path, monkeypatch):
    monkeypatch.setattr(ComfyUIWorkflowInpainter, "_run", _fake_run)
    inst = ComfyUIWorkflowInpainter(
        comfy_workflow_path=str(workflow_file),
        comfy_steps=8, comfy_cfg=2.0, comfy_seed=1234,
    )
    prompt = inst._build_prompt(inst._binding, "a.png", "b.png")
    assert prompt["30"]["inputs"]["steps"] == 8
    assert prompt["30"]["inputs"]["cfg"] == 2.0
    assert prompt["30"]["inputs"]["seed"] == 1234


def test_build_prompt_keeps_workflow_params_when_zero(workflow_file: Path):
    inst = ComfyUIWorkflowInpainter(comfy_workflow_path=str(workflow_file))
    prompt = inst._build_prompt(inst._binding, "a.png", "b.png")
    assert prompt["30"]["inputs"]["steps"] == 25
    assert prompt["30"]["inputs"]["cfg"] == 1.0


# ---------------------------------------------------------------------------
# 通信层
# ---------------------------------------------------------------------------


def test_client_requires_base_url():
    with pytest.raises(ComfyUIError, match="未配置"):
        ComfyUIClient("")


def test_client_normalizes_scheme():
    client = ComfyUIClient("127.0.0.1:8188")
    assert client._base == "http://127.0.0.1:8188"
    client.close()


def test_queue_error_includes_node_details(inp):
    client = inp._get_client()
    resp = type("R", (), {
        "status_code": 200,
        "text": "{}",
        "json": lambda self=None: {
            "error": {"type": "prompt_outputs_failed_validation"},
            "node_errors": {
                "1": {
                    "class_type": "UNETLoader",
                    "errors": [{"message": "Value not in list: unet_name", "details": "qwen.safetensors"}],
                },
            },
        },
    })()
    client._request = lambda *a, **k: resp  # type: ignore[assignment]
    with pytest.raises(ComfyUIError) as exc:
        client.queue({})
    assert "UNETLoader" in str(exc.value)
    assert "unet_name" in str(exc.value)


def test_bundled_workflow_binds_all_slots():
    """内置 Qwen2.1 模板必须自带原图/遮罩/提示词/种子四个点位。"""
    from manga_translator.infrastructure.inpainter.comfyui_workflow_inpainter import (
        bundled_workflow_path,
    )

    path = bundled_workflow_path()
    assert path.is_file(), f"内置工作流缺失: {path}"
    wf = load_workflow(path)
    binding = bind_workflow(wf)

    assert wf[binding.image.node_id]["class_type"] == "LoadImage"
    assert wf[binding.mask.node_id]["class_type"] == "LoadImageMask"
    assert wf[binding.prompt.node_id]["class_type"] == "TextEncodeQwenImage21"
    assert wf[binding.seed.node_id]["class_type"] == "KSampler"

    sampler = wf[binding.seed.node_id]["inputs"]
    assert sampler["steps"] == 6 and sampler["cfg"] == 1
    assert any(n["class_type"] == "ViggleTurboLora" for n in wf.values())


def test_empty_workflow_path_falls_back_to_bundled():
    """comfy_workflow_path 留空时使用内置模板，而不是启动即报错。"""
    from manga_translator.infrastructure.inpainter.comfyui_workflow_inpainter import (
        bundled_workflow_path,
    )

    backend = ComfyUIWorkflowInpainter(comfy_workflow_path="")
    assert backend._resolved_workflow_path() == bundled_workflow_path()
    assert backend._prompt == "去掉图片内的文字"
